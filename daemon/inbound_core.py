# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""inbound_core.py — surface-agnostic inbound turn pipeline.

This is the SPINE of the surface-merge. ``run_inbound_turn`` is a faithful,
parameterized extraction of ``MaezMessageHandler.__call__``'s body (the
Telegram inbound pipeline). Every surface-coupled literal that the Telegram
adapter hardcodes becomes an injected keyword parameter so cockpit/web can
later drive the same core with their own labels, channels, and transport
closures.

SLICE 0 contract: this changes NOTHING observable. It is a pure, flag-gated
refactor. With ``MAEZ_INBOUND_CORE_V2`` OFF the adapter runs its untouched
inline body; with it ON the adapter delegates here. The two paths are proven
byte-identical by ``tests/test_inbound_core_equivalence.py`` (a recorded
call-trace must be IDENTICAL across both flag states).

The interceptor order is PRESERVED EXACTLY from the adapter:
  (1) S4 guard_owner_text
  (2) inner-residue + approval pre-detect
  (3) resolve shared refs (action_engine / legacy_tg / get_pipeline / chat_id /
      user_id / reply_to / pipe / has_local_photo_context)
  (4) D20 capability-gap detector
  (5) intake faculty shadow
  (6) card-reply interceptor
  (7) surface-parity proposal intent
  (8) search-commitment intent
  (9) _send_intermediate / _send_progress_receipt closures (passed IN)
  (10) chat_history fetch
  (11) observe_turn { brain_loop -> handle_message -> fallback -> return }

The audit-once / store-once contract is unchanged: ``handle_message`` owns
audit+store; the core only audits the locally-composed interceptor strings via
the injected ``audit_surface_reply`` callable, exactly as the adapter does.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable, Optional

from core.health.shared_executor import get_shared_executor
from core.routing.brain_gateway import (
    BrainPurpose,
    copy_current_context_callable,
    with_purpose,
)
from core.cognition.parity_flag import surface_parity_enabled
from core.infra.env_flags import strict_env_flag
from core.safety.clinical_boundary import (
    PrivateThoughtsCrisisSignalWriter,
    guard_owner_text,
)

logger = logging.getLogger(__name__)


def inbound_core_v2_enabled() -> bool:
    """Return True iff ``MAEZ_INBOUND_CORE_V2`` is set to 1/true/yes/on.

    Strict on/off parser (mirrors ``core.infra.env_flags.strict_env_flag`` and
    ``core.cognition.capability_card``'s flag helpers): ``"0"``, ``false``,
    ``no``, ``off``, empty, unset, or any other value -> False. DEFAULT OFF.
    """
    return strict_env_flag("MAEZ_INBOUND_CORE_V2")


def conversational_consent_enabled() -> bool:
    """Strict DEFAULT-OFF flag for the conversational consent spine."""

    return strict_env_flag("MAEZ_CONVERSATIONAL_CONSENT_ENABLED")


@dataclass(frozen=True)
class OwnerUtteranceExtraction:
    utterance: Any | None
    refusal_code: str | None = None
    binding: Any | None = None


def _surface_kind_for_label(surface_label: str) -> str:
    label = (surface_label or "").strip().lower()
    if label.startswith("telegram"):
        return "telegram"
    return label or "unknown"


def _raw_value(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _raw_id(obj: Any) -> str | None:
    raw = _raw_value(obj, "id")
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


def _truthy_raw(obj: Any, key: str) -> bool:
    return bool(_raw_value(obj, key))


def extract_owner_utterance_from_raw_metadata(
    *,
    surface_label: str,
    text: str,
    reply_to_message_id: str | None,
    raw_platform_metadata: Any,
    binding_registry: Any | None,
) -> OwnerUtteranceExtraction:
    """Construct an OwnerUtterance only from raw platform sender metadata.

    Normalized adapter ``source`` fields are deliberately not accepted here,
    because Telegram can synthesize ``source.user_id`` from chat id when
    ``from_user`` is absent.
    """

    del binding_registry
    surface_kind = _surface_kind_for_label(surface_label)
    if surface_kind != "telegram":
        return OwnerUtteranceExtraction(
            utterance=None,
            refusal_code="surface_identity_unverifiable",
        )
    raw = raw_platform_metadata
    if raw is None:
        return OwnerUtteranceExtraction(
            utterance=None,
            refusal_code="surface_identity_unverifiable",
        )
    raw_message = _raw_value(raw, "message") or raw
    from_user = _raw_value(raw_message, "from_user")
    chat = _raw_value(raw_message, "chat")
    user_id = _raw_id(from_user)
    chat_id = _raw_id(chat)
    if user_id is None or chat_id is None:
        return OwnerUtteranceExtraction(
            utterance=None,
            refusal_code="surface_identity_unverifiable",
        )

    fresh = not any(
        (
            _truthy_raw(raw_message, "forward_origin"),
            _truthy_raw(raw_message, "forward_from"),
            _truthy_raw(raw_message, "forward_date"),
            _truthy_raw(raw_message, "via_bot"),
            _truthy_raw(raw_message, "edit_date"),
            _truthy_raw(raw, "edited_message"),
        )
    )
    try:
        from core.consent.bindings import telegram_surface_identity
        from core.consent.spine import OwnerUtterance
    except Exception:
        return OwnerUtteranceExtraction(
            utterance=None,
            refusal_code="surface_identity_unverifiable",
        )

    return OwnerUtteranceExtraction(
        utterance=OwnerUtterance(
            surface_kind="telegram",
            surface_identity=telegram_surface_identity(user_id, chat_id),
            text=text,
            fresh=fresh,
            reply_to_ref=reply_to_message_id,
            at=datetime.now(UTC).isoformat(),
        )
    )


def _trace_consent(daemon: Any, event: tuple) -> None:
    trace = getattr(daemon, "_trace", None)
    if isinstance(trace, list):
        trace.append(event)


def _content_light_open_cards_fact(open_cards: list[Any]) -> str | None:
    facts = []
    now = datetime.now(UTC).timestamp()
    for card in open_cards[:5]:
        created_at = getattr(card, "created_at", None)
        try:
            age_s = max(0, int(now - float(created_at)))
        except Exception:
            age_s = None
        fact = {
            "action": str(getattr(card, "action", "") or ""),
            "age_s": age_s,
        }
        token = getattr(card, "echo_token", None)
        if token:
            fact["echo_token"] = str(token)
        facts.append(fact)
    if not facts:
        return None
    return f"CONVERSATIONAL CONSENT BODY FACT: {{'open_cards': {facts!r}}}"


def _a3_record_dialog_step(*, surface, owner_text, reply_text, result) -> None:
    """A3 final closure — ONE Lane-3 self-modification dialog step.

    Split at the PROVENANCE boundary, never on ``DialogTurnResult.kind``
    (that kind mixes model-generated clarifications with the canned
    DEFER ack). The generation path exports how the text was produced;
    this call site records it.

    Both branches use the SAME ratified kind, ``self_mod_dialog_step``
    — "one turn within a Lane 3 self-modification dialog" — because the
    kind describes WHAT THE EVENT WAS while the optional model fields
    describe HOW THAT STEP WAS PRODUCED. Model-generated steps carry
    model_id + the exact prompt; canned steps carry neither, and that
    absence is the honest statement.

    NOT model_reply: that kind requires soul_hash, and this generation
    is not soul-bound (its system prompt is a dialog instruction; the
    soul appears only as the dialog's SUBJECT). Hashing the global soul
    to satisfy a mandatory field would claim material that never
    entered the prompt.

    Half-exchange rule: separate try blocks, reply ships regardless,
    and the seam dead-letters durably so a lost row is loud.
    """
    _owner_turn = None
    try:
        from core.ledger.recorder import record_owner_message

        _owner_turn = record_owner_message(surface=surface, raw_text=owner_text)
    except Exception:
        logger.exception(
            "A3 owner record failed on the self-mod dialog path; the "
            "reply ships regardless"
        )
    try:
        from core.ledger.recorder import record_self_mod_dialog_step
        from skills.self_mod_dialog import last_turn_provenance

        prov = last_turn_provenance()
        dialog = getattr(result, "dialog", None)
        raw_id = getattr(dialog, "dialog_id", None)
        try:
            dialog_id = int(raw_id)
            text_debt = None
        except (TypeError, ValueError):
            # TEXT dialog id rides as typed debt inside audit_verdict,
            # never as a type-lying integer (twenty-second round).
            dialog_id = 0
            text_debt = str(raw_id) if raw_id is not None else None
        verdict = {
            "origin": "model_generated" if prov.is_model_generated
                      else "substrate_deterministic",
            "dialog_kind": str(getattr(result, "kind", "") or ""),
        }
        if text_debt is not None:
            verdict["self_mod_dialog_id_text_debt"] = text_debt
        record_self_mod_dialog_step(
            surface=surface,
            raw_text=reply_text,
            self_mod_dialog_id=dialog_id,
            audit_verdict=verdict,
            model_id=prov.model_id,
            prompt_material=prov.prompt_material,
            parent=_owner_turn,
        )
    except Exception:
        logger.exception(
            "A3 dialog-step record failed; the reply ships regardless"
        )


def _s4_record_intercepted_turn(
    *,
    daemon: Any,
    surface: str,
    chat_id: str,
    owner_text: str,
    delivered_text: str,
    s4_result: Any,
    cognition_continues: bool = False,
) -> None:
    """Write the canonical record for a turn cognition never saw.

    THE DEFECT (proven live, 2026-09-02 04:27:50Z, classified in
    docs/superpowers/specs/2026-09-02-medical-false-positive-classification.md)

        A 68-character owner message was intercepted here and answered
        with a 207-character substrate literal. The branch returned
        before ``handle_message``, so the turn was written NOWHERE: no
        trace, no raw-store row, and an A3 ledger that is byte-inert
        until birth. Not just the canned reply — the OWNER'S UTTERANCE
        vanished from Maez's autobiography. Two adapter log lines and a
        content digest were the only witnesses that the turn happened.

    THE INVARIANT

        Interception is still experience. A policy response may replace
        cognition without erasing the turn that caused it.

    Cognition legitimately did not run, so the trace carries
    ``inference_passes=[]``. That empty list is a TRUE STATEMENT about
    this turn — the substrate answered — not a recording gap.

    Authorship: the delivered bytes are stored verbatim (what the owner
    saw is history and is never rewritten) and carry
    ``substrate_canned_reply``, which is already a member of
    ``NON_MAEZ_ORIGINS``. Dialogue history therefore renders this turn
    as a substrate delivery event rather than as Maez speech. No new
    provenance vocabulary is invented for it.

    Half-exchange rule, as everywhere on this seam: separate try blocks,
    and the reply ships regardless of what recording does.
    """
    from core.cognition.delivered_origin import ORIGIN_SUBSTRATE_CANNED_REPLY

    _memory_id = None
    try:
        _memory = getattr(daemon, "memory", None)
        if _memory is not None:
            _memory_id = _memory.store_telegram(
                f"the owner ({surface}): {owner_text}\nMaez: {delivered_text}",
                provenance_source="user_utterance",
                trust_tier="lived",
                origin_surface=surface,
                chat_id=chat_id or surface,
                delivered_text_origin=ORIGIN_SUBSTRATE_CANNED_REPLY,
            )
    except Exception:
        logger.exception(
            "S4 intercept raw-store record failed; the reply ships regardless"
        )

    # The intercepted turn is deliberately NOT offered to M1
    # (``consider_audited_exchange`` is never called on this path), so the
    # clinical event stays unpromotable by never being admitted — not by
    # marking the surrounding window. See the M1 scope repair.
    try:
        from core.turn_traces.trace_schema import Trace
        from core.turn_traces.trace_writer import default_writer

        _trace = Trace.start(surface=surface, user_text=owner_text)
        _trace.terminal_state = "s4_intercept"
        _trace.delivered_text_origin = ORIGIN_SUBSTRATE_CANNED_REPLY
        _trace.inference_passes = []
        if _memory_id:
            _trace.memory_ids = [str(_memory_id)]
        if not cognition_continues:
            _trace.set_final_text(delivered_text)
        else:
            # The owner saw more than this. Recording it as the final text
            # would claim an aperture this trace does not have.
            _trace.set_final_text(delivered_text)
            _trace.terminal_state = "s4_intercept_partial"
        _trace.s4_intercept = {
            "result_kind": str(getattr(s4_result, "result_kind", "") or ""),
            "trigger_class": str(getattr(s4_result, "trigger_class", "") or ""),
            "template_variant_id": str(
                getattr(s4_result, "template_variant_id", "") or ""
            ),
            "promotion_policy": str(
                getattr(s4_result, "promotion_policy", "") or ""
            ),
            "owner_text_chars": len(owner_text or ""),
            "cognition_ran": False,
            # True when the boundary governed only PART of the utterance and
            # the remaining claims went on to cognition. The delivered text
            # is then a composite and this trace covers only its first piece.
            "cognition_continues_on_residual": bool(cognition_continues),
            "residual_chars": len(
                (getattr(s4_result, "residual_text", "") or "").strip()
            ),
        }
        default_writer().write(_trace)
    except Exception:
        logger.exception(
            "S4 intercept trace failed; the reply ships regardless"
        )


def _checkpoint_work_boundary(result, owner_text, raw_message, logger):
    """Post-tool, before synthesis. No transcript, replay state or lease."""
    from core.learning.ordinary_experience import attempt_work_checkpoint

    raw_text = getattr(raw_message, "text", None)
    if type(raw_text) is str and raw_text.strip() == owner_text:
        outcome = attempt_work_checkpoint(owner_text, getattr(result, "checkpoint_findings", ()))
        if outcome is not None:
            logger.info("ordinary_work_checkpoint status=%s", outcome.status)
        return outcome
    return None


def _effect_frontier(observation, report, *args, **kwargs):
    """Tell the optional attention frontier what this stage itself knows.

    Inert without the authenticated adapter's opt-in turn observer. It never alters the
    turn, its tools, its reply or its ordering, and a failure here is ignored.
    """
    if observation is None:
        return
    try:
        getattr(observation, report)(*args, **kwargs)
    except Exception:
        pass


def _accepts_keywords(function, *names: str) -> bool:
    """Check before dispatch. A TypeError inside the call must never cause a retry."""
    from inspect import Parameter, signature

    try:
        params = signature(function).parameters
    except (TypeError, ValueError):
        return False
    return any(p.kind == Parameter.VAR_KEYWORD for p in params.values()) or all(
        name in params
        and params[name].kind in (Parameter.KEYWORD_ONLY, Parameter.POSITIONAL_OR_KEYWORD)
        for name in names
    )


async def run_inbound_turn(
    *,
    daemon: Any,
    # Surface-decoupled turn payload (the adapter resolves these from its event
    # in ``_build_inbound_descriptor`` so the core never touches a surface event):
    text: str,
    event_identity: str = "",
    proposal_entry: "dict | None" = None,
    chat_id: str = "",
    resolved_user_id: str,
    reply_to_message_id: "str | None",
    context_note: Any,
    photo_analysis: "str | None",
    is_photo_turn: bool,
    # Surface-coupled literals (Telegram adapter injects its own values):
    owner_surface_label: str,
    user_id: str,
    channel: str,
    owner_auth_factory: Callable[[], Any],
    # ORGAN 3b: per-descriptor felt-time opt-in. When True, owner_auth_factory()
    # is constructed (granting subjective-duration / felt-time) even if the
    # global surface_parity flag is off. DEFAULT False => byte-identical to
    # today for every caller that omits the key (telegram-V2 and any other):
    # parity off + felt_time_enabled False => factory not called. Lets the
    # cockpit grant felt-time on its OWN flag without flipping global parity.
    felt_time_enabled: bool = False,
    observe_turn_label: str = "telegram_turn",
    chat_history_turns: int,
    # SLICE 2 covenant levers (DEFAULT preserves Telegram byte-identity):
    #   (`mark_s4_promotion_policy` lived here until 2026-09-02. It gated
    #   whether an S4 match marked the SHARED global M1 window s4_ineligible.
    #   No surface does that any more — see the S4 branch below — so the lever
    #   had nothing left to gate and was removed rather than left lying.)
    #   gate_d20_on_pipe: when False (default = Telegram inline body), the D20
    #     capability-gap block fires whenever surface_parity is on, even if pipe
    #     is None (byte-identical to the inline Telegram body). Cockpit passes
    #     True to SKIP D20 when pipe is None (no orphaned card to a default store).
    gate_d20_on_pipe: bool = False,
    raw_platform_metadata: Any = None,
    # The raw sent and received times of this message, whatever the gap
    # (core.body.runtime_presence.message_arrival_fact); None when unknown.
    message_arrival: "dict | None" = None,
    native_inspection_single: bool = False,
    # Step 5B: the ingress saw one plain text message. Absent, the owner's words teach nothing.
    owner_plain_text: bool = False,
    consent_binding_registry: Any = None,
    consent_spine_store: Any = None,
    consent_resolution_paths: Any = None,
    consent_approve_channel: Any = None,
    # Injected pipeline / action handles (adapter resolves daemon-level handles;
    # a future cockpit caller passes its own without going through daemon.telegram):
    action_engine: Any,
    get_pipeline: "Callable[[], Any] | None",
    # Injected dependencies (adapter methods / module helpers become callables):
    chat_history_provider: Callable[[int], Any],
    try_proposal_intent: Callable[..., Awaitable[Optional[str]]],
    try_search_commitment_intent: Callable[..., Awaitable[Any]],
    search_commitment_controller: Callable[[], Any],
    audit_surface_reply: Callable[..., str],
    clean_exchange: Callable[[str], str],
    # Transport closures (adapter builds these capturing its loop/adapter/chat):
    send_intermediate: Callable[[str], None],
    send_progress_receipt: Callable[..., None],
    experience_trusted_owner: bool = False,
    attention_frontier: Any = None,
) -> Optional[str]:
    """Surface-agnostic inbound turn.

    Faithful parameterized copy of ``MaezMessageHandler.__call__``'s body from
    just after the empty-text guard onward. The empty-text guard is included
    here (so a flag-on caller gets the same early-return) but the adapter also
    keeps it in ``__call__`` for the flag-off byte-identical path.
    """
    _owner_typed_this = (
        owner_plain_text is True and type(text) is str
        and text == getattr(raw_platform_metadata, "text", None)
        and getattr(raw_platform_metadata, "external_reply", None) is None
    )
    _original_text = text
    text = (text or "").strip()
    if not text:
        return None
    _inspection_ingress_text = text

    _temporal_packet: str = ""
    _temporal_receipt: dict = {}
    from core.learning.ordinary_experience import QUIET_EXPERIENCE_REPLY, direct_owner as _experience_owner

    _experience_direct = (
        owner_surface_label == "telegram_surface" and _experience_owner(daemon, raw_platform_metadata)
        or owner_surface_label == "cockpit" and experience_trusted_owner is True
    )
    if not (_experience_direct and owner_surface_label == "telegram_surface"):
        attention_frontier = None

    _span_ingress = None
    if (
        strict_env_flag("MAEZ_CORRECTION_SPAN_SHADOW")
        and _experience_direct
        and (_owner_typed_this or owner_surface_label == "cockpit")
        and not is_photo_turn
        and photo_analysis is None
        and not any(
            _truthy_raw(raw_platform_metadata, field)
            for field in (
                "forward_origin",
                "forward_from",
                "forward_from_chat",
                "forward_date",
                "forward_sender_name",
                "is_automatic_forward",
                "via_bot",
            )
        )
    ):
        from uuid import uuid4
        from core.plastic.meaning_grounding import SPEAKER, OwnerTurnSpanContext

        _span_identity = event_identity if (event_identity or "").strip() else f"turn:{uuid4().hex}"
        _span_ingress = OwnerTurnSpanContext(
            event_identity=_span_identity,
            speaker_id=SPEAKER,
            surface=owner_surface_label,
            chat_id=chat_id,
            raw_text=_original_text,
            observed_at=datetime.now(UTC).isoformat(),
            owner_authenticated=True,
        )

    # Step 5B: a reading Maez put to the owner is open for this message only. Every
    # owner message uses it up here, whichever branch below goes on to answer it.
    _meaning_opening = None
    if not strict_env_flag("MAEZ_MEANING_LEDGER"):
        # Switched off while running: what it left behind goes. Never loaded, nothing is there.
        if _meaning := sys.modules.get("core.plastic.meaning_grounding"):
            _meaning.let_go()
    elif _experience_direct and owner_surface_label == "telegram_surface":
        try:
            from core.plastic.meaning_grounding import take_open_pick

            _meaning_opening = take_open_pick(chat_id)
        except Exception as exc:
            logger.warning("open meaning unavailable: %s", type(exc).__name__)

    # Set only when an S4 boundary governed part of a MIXED utterance.
    # None on every ordinary turn, which is therefore byte-identical.
    _s4_boundary_prefix = ""
    _s4_record_text: str | None = None

    # 2026-09-02 cognitive ancestry. The owner turn's EPISODE opens here —
    # the true turn boundary — so the planner pass (below) and every pass
    # inside `daemon.handle_message` share one episode id. Both are
    # dispatched through `copy_current_context_callable`, so the
    # contextvar reaches them. Keyed on the surface's event identity when
    # it has one; never on wall-clock. Off by default; never raises.
    try:
        from core.cognition import cognitive_ancestry as _anc

        if _anc.enabled():
            import uuid as _uuid

            _anc.open_episode(
                episode_id=(event_identity or f"turn:{_uuid.uuid4().hex[:16]}"),
                episode_kind=_anc.EPISODE_OWNER_TURN,
            )
    except Exception:
        pass

    # Phase 2: advance the conversation turn ordinal ONCE at admitted-
    # turn entry, before every interceptor (gate build note 1) --
    # idempotent on event identity; None when the action-lane flags
    # are off (store untouched). Referents assemble read-only here.
    current_turn_seq = None
    action_referents: tuple = ()
    try:
        from core.brain.action_referents import assemble_action_referents
        from core.brain.conversation_turn_seq import (
            advance_and_get,
            action_lane_enabled as _al_on,
            action_lane_shadow_enabled as _al_shadow,
        )

        if not (_al_on() or _al_shadow()):
            raise StopIteration  # flags off: untouched path
        # Store-key convention: cards/receipts are keyed under the
        # legacy channel name, not the surface label (gate blocker 5).
        _ref_channel = "telegram_text" if str(
            owner_surface_label or ""
        ).startswith("telegram") else str(owner_surface_label or "")
        if event_identity:
            current_turn_seq = advance_and_get(
                _ref_channel, chat_id, event_identity
            )
        _pipe_for_ref = None
        try:
            _lt = getattr(daemon, "telegram", None)
            _pipe_for_ref = (
                _lt._get_pipeline() if _lt is not None else None
            )
        except Exception:
            _pipe_for_ref = None
        action_referents = assemble_action_referents(
            channel=_ref_channel,
            chat_id=chat_id,
            user_id=resolved_user_id,
            card_store=getattr(_pipe_for_ref, "card_store", None),
            controller=search_commitment_controller(),
            proposal_entry=proposal_entry,
            current_turn_seq=current_turn_seq,
        )
    except Exception:
        logger.debug("action referent assembly skipped", exc_info=True)


    _s4_result = guard_owner_text(
        text,
        surface=owner_surface_label,
        crisis_signal_writer=PrivateThoughtsCrisisSignalWriter(
            getattr(daemon, "private_thoughts", None)
        ),
    )
    if _s4_result.matched:
        # The care answer is returned regardless of surface.
        #
        # 2026-09-02 M1 SCOPE REPAIR. This branch used to mark the SHARED
        # global M1 promotion window `s4_ineligible`. The intercepted turn
        # is not IN that window — this path returns before
        # `consider_audited_exchange` — so the mark could only ever land on
        # NEIGHBOURING turns. On 2026-09-02 a false positive marked
        # m1-window-1 ineligible and permanently blocked two unrelated
        # exchanges from becoming a lived episode, on the strength of a turn
        # that was itself absent from every store.
        #
        #   A policy intervention may classify the event it governed. It may
        #   not rewrite the epistemic status of neighboring life it did not
        #   govern.
        #
        # The clinical event stays unpromotable structurally — by never being
        # admitted to M1 at all — and is classified on its OWN record: the
        # trace written below carries the promotion policy. Nothing reaches
        # sideways for the neighbours.
        # A3 seam closure (twenty-second round): the crisis exchange is an
        # ORDINARY pair of turns in the record. The guard has already run
        # (ADR 0035 order holds); before this, the whole exchange recorded
        # nothing — this branch returns before handle_message's
        # user_message admission. Byte-inert while MAEZ_LEDGER_WRITES is
        # unset; the reply ships regardless of what recording does.
        # SEPARATE try blocks (twenty-second round, half-exchange rule):
        # a crashing owner record must never withhold the organ record —
        # record what you have, thread what you can.
        _a3_owner_turn = None
        try:
            from core.ledger.recorder import record_owner_message

            _a3_owner_turn = record_owner_message(
                surface=owner_surface_label, raw_text=text
            )
        except Exception:
            logger.exception(
                "A3 owner record failed on the S4 path; the crisis reply "
                "ships regardless"
            )
        try:
            from core.ledger.recorder import (
                OrganProvenance,
                record_organ_event,
            )

            record_organ_event(
                surface=owner_surface_label,
                event_origin="s4_clinical_boundary",
                provenance=OrganProvenance.CANNED,
                raw_text=_s4_result.answer_text,
                parent=_a3_owner_turn,
            )
        except Exception:
            logger.exception(
                "A3 organ record failed on the S4 path; the crisis reply "
                "ships regardless"
            )
        _s4_residual = (getattr(_s4_result, "residual_text", "") or "").strip()
        _s4_record_intercepted_turn(
            daemon=daemon,
            surface=owner_surface_label,
            chat_id=chat_id,
            owner_text=text,
            delivered_text=_s4_result.answer_text or "",
            s4_result=_s4_result,
            cognition_continues=bool(_s4_residual),
        )
        if not _s4_residual:
            return _s4_result.answer_text
        # MIXED UTTERANCE. The boundary governed one claim; the owner also
        # said something ordinary, and that part is still a turn.
        #
        #   A safety classifier may constrain the risky claim in a mixed
        #   utterance; it must not erase unrelated conversational intent.
        #
        # Cognition is handed the claims the boundary did NOT govern —
        # never the governed one, or the guard would be decorative. The
        # RECORD keeps the owner's whole utterance: `record_text` below.
        # Two pieces are delivered, and they do not share an author.
        _s4_boundary_prefix = _s4_result.answer_text or ""
        _s4_record_text = text
        text = _s4_residual

    # Pre-processing — same signals the daemon's own
    # handle_message path picks up. Safe to run here too because
    # both detections are idempotent for a single turn.
    try:
        from core import inner_residue as _residue

        if _residue.detect_user_rejection(text):
            _residue.record(
                kind="user_rejection",
                context={"surface": owner_surface_label},
            )
    except Exception:
        pass

    try:
        from core import approval_sessions as _approvals

        _approvals.detect_and_grant(text)
    except Exception:
        pass

    loop = asyncio.get_event_loop()

    # Pipeline + action engine are INJECTED. The Telegram adapter resolves them
    # from the legacy TelegramVoice instance (it constructs the pipeline lazily
    # in `_get_pipeline`); a future cockpit caller passes daemon-level handles
    # directly. ``action_engine`` and ``get_pipeline`` arrive as params.

    # ``user_id`` (the injected literal param, "rohit") is used verbatim at the
    # handle_reply / observe_turn-metadata / run_brain_loop sites, while the
    # SEPARATELY-RESOLVED ``resolved_user_id`` (the adapter resolved it from
    # ``event.source.user_id`` with a "rohit" fallback) is used at the D20
    # detector and proposal-intent sites. The adapter owns that resolution; the
    # core preserves the literal-vs-resolved split exactly.
    _resolved_user_id = resolved_user_id
    reply_to_msg_id = reply_to_message_id
    pipe = None
    if get_pipeline is not None:
        try:
            pipe = get_pipeline()
        except Exception:
            pipe = None
    has_local_photo_context = bool(is_photo_turn)

    consent_owner_utterance = None
    consent_binding = None
    consent_open_cards_snapshot = None
    consent_flow_state = "IDLE"
    consent_legacy_suppressed = False
    if conversational_consent_enabled():
        try:
            extraction = extract_owner_utterance_from_raw_metadata(
                surface_label=owner_surface_label,
                text=text,
                reply_to_message_id=reply_to_msg_id,
                raw_platform_metadata=raw_platform_metadata,
                binding_registry=consent_binding_registry,
            )
            consent_owner_utterance = extraction.utterance
            if consent_owner_utterance is None:
                _trace_consent(
                    daemon,
                    ("consent.identity_refusal", extraction.refusal_code),
                )
            else:
                from core.consent.bindings import BindingRegistry, ConsentBindingPaths
                from core.consent.spine import ConsentSpineStore

                if consent_binding_registry is not None:
                    registry = consent_binding_registry
                else:
                    binding_paths = ConsentBindingPaths.defaults()
                    registry = (
                        BindingRegistry(binding_paths)
                        if binding_paths.db_path.exists()
                        else None
                    )
                consent_binding = (
                    registry.active_binding_for(
                        consent_owner_utterance.surface_kind,
                        consent_owner_utterance.surface_identity,
                    )
                    if registry is not None
                    else None
                )
                if consent_binding is not None:
                    consent_spine_store = consent_spine_store or ConsentSpineStore()
                    if pipe is not None:
                        try:
                            consent_open_cards_snapshot = pipe.card_store.get_open_for_channel(
                                channel,
                                chat_id=chat_id,
                            )
                        except Exception:
                            consent_open_cards_snapshot = []
                    else:
                        consent_open_cards_snapshot = []
                    consent_flow_state = consent_spine_store.active_flow_state(
                        consent_binding.binding_id
                    )
                    _trace_consent(
                        daemon,
                        (
                            "consent.snapshot",
                            consent_flow_state,
                            len(consent_open_cards_snapshot or []),
                        ),
                    )
        except Exception:
            logger.debug("conversational consent snapshot skipped", exc_info=True)
            consent_owner_utterance = None
            consent_binding = None
            consent_open_cards_snapshot = None
            consent_flow_state = "IDLE"

    # Surface Parity Restoration v0: D20 capability-gap detection.
    # Placement law: after auth, before every early-return interceptor.
    # The helper creates cards through pending_card_store; this path
    # never sends card messages manually.
    #
    # None-safety (SLICE 2): the pipe-gate is OPT-IN via ``gate_d20_on_pipe``.
    # DEFAULT False reproduces the inline Telegram body EXACTLY — D20 fires
    # whenever surface_parity is on, even if pipe is None (the inline body never
    # gated on pipe). The cockpit caller passes gate_d20_on_pipe=True so that
    # when ``pipe`` is None (get_pipeline=None for the minimal S4 + synthesis
    # scope) the D20 block is SKIPPED — with pending_card_store=None,
    # maybe_fire_capability_proposal would construct a default PendingCardStore
    # and could create an orphaned durable card, outside SLICE 2's scope.
    if surface_parity_enabled() and (pipe is not None or not gate_d20_on_pipe):
        try:
            from core.infra.capability_gap_detector import maybe_fire_capability_proposal

            def _fire_gap_detector() -> None:
                try:
                    maybe_fire_capability_proposal(
                        text,
                        pending_card_store=getattr(pipe, "card_store", None) if pipe else None,
                        chat_id=chat_id,
                        user_id=_resolved_user_id,
                    )
                except Exception:
                    logger.debug("d20 gap detection skipped", exc_info=True)

            loop.run_in_executor(get_shared_executor(), _fire_gap_detector)
        except Exception:
            logger.debug("d20 gap detection enqueue failed", exc_info=True)

    # Keep the full record covered, but never send a governed claim back into intake.
    _span_ctx = _span_ingress if _s4_record_text is None else None
    _intake_shadow = strict_env_flag("MAEZ_INTAKE_FACULTY_SHADOW")
    if _intake_shadow:
        try:
            from core.cognition.intake_shadow import observe_owner_turn

            observe_owner_turn(
                text,
                surface=owner_surface_label,
                chat_id=chat_id,
                controller=search_commitment_controller(),
                memory=getattr(daemon, "memory", None),
            )
        except Exception:
            logger.debug("intake faculty shadow enqueue failed", exc_info=_span_ingress is None)

    # Card-reply intent check — if there's an open approval card
    # and this message looks like a yes/no/defer, route through
    # the pipeline's reply handler. The renderer inside the
    # pipeline sends the resolution notice directly, so we return
    # any mid-dialog continuation text (or None if fully handled).
    if pipe is not None:
        consent_scoped = consent_binding is not None and consent_open_cards_snapshot is not None
        if consent_scoped:
            open_cards = list(consent_open_cards_snapshot or [])
            consent_legacy_suppressed = consent_flow_state != "IDLE" or bool(open_cards)
        else:
            try:
                open_cards = pipe.card_store.get_open_for_channel(
                    channel,
                    chat_id=chat_id,
                )
            except Exception:
                open_cards = []
        if open_cards and not consent_legacy_suppressed:
            try:
                result = await loop.run_in_executor(
                    get_shared_executor(),
                    lambda: pipe.handle_reply(
                        text=text,
                        user_id=user_id,
                        chat_id=chat_id,
                        reply_to_message_id=reply_to_msg_id,
                        channel=channel,
                    ),
                )
            except Exception as e:
                logger.warning(
                    "pipe.handle_reply failed on %s: %s",
                    owner_surface_label,
                    e,
                )
                result = None
            if result is not None:
                # Pipeline handled it — resolution was sent by
                # its CardRenderer. Return any mid-dialog
                # continuation text so the adapter sends it
                # as the reply to this message.
                dialog_reply = getattr(
                    result,
                    "dialog_reply_text",
                    None,
                )
                if dialog_reply:
                    # Strip tool-call JSON leaks (e.g. the
                    # {"action": "log", ...} block observed
                    # in a 2026-04-20 dialog reply).
                    try:
                        from core.brain_loop import (
                            strip_tool_call_leaks,
                        )

                        dialog_reply = strip_tool_call_leaks(
                            dialog_reply,
                        )
                    except Exception:
                        pass
                    try:
                        from core.self_claim_audit import (
                            audit as _sc_audit,
                        )

                        r = _sc_audit(
                            dialog_reply,
                            surface=f"{owner_surface_label}_dialog",
                        )
                        dialog_reply = r.text if r.rewritten else dialog_reply
                    except Exception:
                        pass
                    _a3_record_dialog_step(
                        surface=owner_surface_label,
                        owner_text=text,
                        reply_text=dialog_reply,
                        result=result,
                    )
                    return dialog_reply
                return None

    proposal_reply = await try_proposal_intent(
        text=text,
        chat_id=chat_id,
        pipe=pipe,
        user_id=_resolved_user_id,
    )
    if proposal_reply:
        # A3 seam closure: the proposal interceptor answers and returns
        # before the ledger seam, so this exchange recorded nothing.
        # Provenance checked before encoding (twentieth round: not all
        # interceptor text is canned) — every proposal producer was read
        # and none calls a model; the rendered content is Maez's own
        # stored proposals, so {self_generated} is honest and a
        # model_reply row would be six false claims. SEPARATE try blocks
        # per the half-exchange rule; byte-inert while the flag is unset;
        # the reply ships regardless.
        _a3_owner_turn = None
        try:
            from core.ledger.recorder import record_owner_message

            _a3_owner_turn = record_owner_message(
                surface=owner_surface_label, raw_text=text
            )
        except Exception:
            logger.exception(
                "A3 owner record failed on the proposal path; the reply "
                "ships regardless"
            )
        try:
            from core.ledger.recorder import (
                OrganProvenance,
                record_organ_event,
            )

            record_organ_event(
                surface=owner_surface_label,
                event_origin="proposal_interceptor",
                provenance=OrganProvenance.CANNED,
                raw_text=proposal_reply,
                parent=_a3_owner_turn,
            )
        except Exception:
            logger.exception(
                "A3 organ record failed on the proposal path; the reply "
                "ships regardless"
            )
        return proposal_reply

    search_commitment_result = await try_search_commitment_intent(
        text=text,
        chat_id=chat_id,
    )
    if search_commitment_result is not None:
        # A3 seam closure: the search-commitment mouth. It was BLOCKED,
        # not merely open — the producer returned two materially
        # different provenances (canned sentences, and a formatter that
        # embeds LIVE WEB CONTENT) through one `str`, so both fixed
        # labels lied in one branch. It now EXPORTS its shape and the
        # seam binds the taint set (twenty-third round, 3-0).
        #
        # The owner's echoed query inside "Here's what I found for ..."
        # is NOT a provenance component: owner-provenance rides the
        # PARENT EDGE (owner ruling, 2026-08-28), so the frozen taint
        # map is not widened and the web set is one the writer already
        # admits. raw_text is the bytes the interceptor PRODUCED
        # (twenty-fourth round, 3-0). SEPARATE try blocks per the
        # half-exchange rule; byte-inert while the flag is unset; the
        # reply ships regardless.
        _a3_owner_turn = None
        try:
            from core.ledger.recorder import record_owner_message

            _a3_owner_turn = record_owner_message(
                surface=owner_surface_label, raw_text=text
            )
        except Exception:
            logger.exception(
                "A3 owner record failed on the search-commitment path; "
                "the reply ships regardless"
            )
        try:
            from core.ledger.recorder import record_organ_event

            record_organ_event(
                surface=owner_surface_label,
                event_origin="search_commitment",
                provenance=search_commitment_result.provenance,
                raw_text=search_commitment_result.text,
                parent=_a3_owner_turn,
            )
        except Exception:
            logger.exception(
                "A3 organ record failed on the search-commitment path; "
                "the reply ships regardless"
            )
        # A stale producer returning a bare str would raise here and
        # cost the owner the reply (Codex walk M5). The export is the
        # contract; a violation is logged and the text still ships.
        _shipped = getattr(search_commitment_result, "text", None)
        if _shipped is None:
            logger.error(
                "search-commitment producer returned %s, not a "
                "ProducedReply — the typed export contract is broken; "
                "shipping the value unrecorded",
                type(search_commitment_result).__name__,
            )
            return search_commitment_result
        return _shipped

    # Self-mod dialog bridge + recall progress receipt closures are built by
    # the adapter (they capture its loop / _surface_v2_adapter / chat_id) and
    # passed in as ``send_intermediate`` (used by run_brain_loop) and
    # ``send_progress_receipt`` (passed to handle_message as send_intermediate).

    # Fetch the last few exchanges so the brain-loop's tool-planner has
    # conversational context. Without this, the planner sees only the current
    # user message and drifts on follow-up questions. None-safe — fall open if
    # memory is unreachable.
    chat_history = None
    held_now_history = None
    try:
        _mem = getattr(daemon, "memory", None)
        if _mem is not None:
            _raw_exchanges = await loop.run_in_executor(
                get_shared_executor(),
                lambda: chat_history_provider(chat_history_turns),
            )
            # Clean the stored envelope into a tight "Owner: ... / Maez: ..."
            # pair before it reaches run_brain_loop. Preserves other keys
            # (metadata, id) so downstream contracts stay intact; only
            # `content` is rewritten, and only when the envelope prefix matches.
            held_now_history = None
            try:
                from core.routing.focused_cognition import (
                    held_now_enabled as _hn_on,
                    held_now_shadow_enabled as _hn_shadow,
                )

                if (_hn_on() or _hn_shadow()) and str(
                    owner_surface_label or ""
                ).startswith("telegram"):
                    _coalesced = await loop.run_in_executor(
                        get_shared_executor(),
                        lambda: _mem.get_telegram_exchanges_coalesced(
                            limit=chat_history_turns,
                            origin_surface=owner_surface_label,
                            chat_id=chat_id or None,
                        ),
                    )
                    held_now_history = [
                        {
                            "id": _row.get("id"),  # R2: canonical exchange identity
                            "content": clean_exchange(_row.get("content") or ""),
                            "metadata": dict(_row.get("metadata") or {}),
                        }
                        for _row in _coalesced or []
                    ]
            except Exception as _hn_exc:
                logger.warning("held_now history fetch failed (v2): %s", _hn_exc)
                held_now_history = None
            chat_history = []
            for _ex in _raw_exchanges or []:
                if not _ex:
                    continue
                _new = dict(_ex)
                _cleaned = clean_exchange(_new.get("content", ""))
                if not _cleaned:
                    continue
                _new["content"] = _cleaned
                chat_history.append(_new)
    except Exception as e:
        logger.debug("chat_history fetch failed on %s: %s", owner_surface_label, e)
        chat_history = None

    # Step 5B: past S4 and every interceptor, before any generation. A plain correction is
    # committed here, so an answer that is cut off cannot lose it. The result travels by
    # hand to recall and reply; a ContextVar does not reach the recall threads.
    _meaning_kwargs: dict = {}
    if (_meaning_opening is not None and _s4_record_text is None
            and not is_photo_turn and photo_analysis is None):
        try:
            from uuid import uuid4

            from core.plastic.meaning_grounding import open_meaning_turn

            # A message number says which message only together with its chat.
            _answered = getattr(raw_platform_metadata, "reply_to_message", None)
            _quoting = None
            if _answered is not None or reply_to_message_id is not None:
                _quoting = (
                    getattr(getattr(_answered, "chat", None), "id", None),
                    getattr(_answered, "message_id", None),
                )
            _meaning_turn = await loop.run_in_executor(
                get_shared_executor(),
                lambda: open_meaning_turn(
                    text=text,
                    chat_id=chat_id,
                    turn_id=event_identity or f"turn:{uuid4().hex}",
                    opening=_meaning_opening,
                    owner_authenticated=_experience_direct,
                    plain=_owner_typed_this,
                    quoting=_quoting,
                    action_referents=action_referents,
                ),
            )
            if _meaning_turn is not None:
                _meaning_kwargs = {"meaning_turn": _meaning_turn}
        except Exception as exc:
            # The class only: an error may quote what was said.
            logger.warning("meaning turn unavailable: %s", type(exc).__name__)

    if consent_binding is not None and consent_open_cards_snapshot:
        fact = _content_light_open_cards_fact(list(consent_open_cards_snapshot or []))
        if fact:
            context_note = f"{context_note}\n\n{fact}" if context_note else fact

    # Observability: wrap the whole turn in a Langfuse trace so every LLM call
    # + tool dispatch lands in the UI. No-op when LANGFUSE_PUBLIC_KEY isn't set.
    from core.observability import observe_turn
    from core.learning import information_flow as _linux_flow
    from core.learning.ordinary_experience import open_owner_linux_flow
    _linux_flow_book = (
        open_owner_linux_flow(
            daemon, raw_platform_metadata,
            inspection_text=(
                text if native_inspection_single is True and text == _inspection_ingress_text else None
            ),
            single_text_update=native_inspection_single,
        )
        if _experience_direct and owner_surface_label == "telegram_surface"
        else None
    )

    _observed_text, _observed_reply = text, str
    if _span_ingress is not None or _meaning_kwargs:
        # What he says about a phrase is kept in memory, not in a trace.
        from core.plastic.meaning_grounding import withheld

        _observed_text = withheld(text)
        _observed_reply = withheld if _span_ingress is not None else _meaning_kwargs["meaning_turn"].withhold

    with observe_turn(
        observe_turn_label,
        input={"text": _observed_text, "chat_id": chat_id},
        metadata={"user_id": user_id, "surface": owner_surface_label},
        flow_book=_linux_flow_book,
    ) as turn:
        # Brain-loop stage — runs the tool iteration synchronously
        # with the pipeline for card-or-inline decisions.
        # Typed and process-local. Never put consultant text into body receipts.
        _frontier_feedback = [] if _experience_direct and owner_surface_label=="telegram_surface" else None
        checkpoint_outcome = None
        jarvis_transcript = ""
        tool_window_closed_reason = ""
        read_history = None
        dispatcher_transcript = ""
        combined_mode = False
        jarvis_tool_calls: list[dict] = []
        jarvis_recall_items = ()
        consent_intent = None
        brain_failed = False
        try:
            from core import brain_loop as _brain_loop

            if (
                action_engine is not None
                and get_pipeline is not None
                and not has_local_photo_context
            ):
                # Ask for the structured result so we can pass tool_calls into
                # handle_message and the per-turn trace records the actual tool
                # trajectory. Falls back to a string + empty tool_calls if a
                # future change reverts the structured API.
                #
                # ONE turn-scoped temporal packet, built HERE because the
                # planner runs before handle_message. The same artifact goes
                # to brain_loop.tool_planner and to
                # focused_cognition.synthesis, so the stage that chooses
                # action and the stage that speaks cannot hold different
                # facts about the present.
                try:
                    from core.body.runtime_presence import temporal_packet as _tp

                    from core.body.runtime_presence import latest_exchange_timestamp

                    _tp_anchor = latest_exchange_timestamp(chat_history)
                    _temporal_packet, _temporal_receipt = _tp(
                        _tp_anchor, message_arrival=message_arrival
                    )
                except Exception:
                    logger.debug("temporal packet unavailable", exc_info=True)

                # C1-b — recognition at the ACTUAL pre-planner percept.
                #
                # C0 ran this same search DOWNSTREAM of the finalised reply
                # and said so in its own receipt, so it could never show that
                # a search preceded cognition. This runs it here, before the
                # planner below, and stamps the stage honestly.
                #
                # NOMINATION IS STILL SHADOW. C1 chooses the identity and
                # feeds nothing by itself; exhaustive search is not
                # exhaustive exposure.
                #
                # 2026-09-04: Candidate Delivery is authorised and wired
                # BELOW this call, strictly downstream. It consumes the
                # identity C1 already returned — it does not nominate, rank,
                # score or search — and it carries only that artifact's
                # recorded conditions. Which candidate is selected is
                # unchanged; what accompanies it is not.
                _delivery_packet = ""
                try:
                    from pathlib import Path as _C1BPath
                    from datetime import datetime as _c1b_dt, timezone as _c1b_tz

                    from core.infra import paths as _c1b_paths
                    from core.learning.pre_planner_recognition import (
                        PerceptCandidate,
                        enabled_by_env,
                        live_sink,
                        nominate_at_percept,
                    )
                    from core.learning.recovery_aperture import (
                        _CANDIDATE_LOG as _C1B_LOG,
                        _read_candidate_store as _c1b_read,
                    )

                    if enabled_by_env():
                        # D6: revision standing comes from the canonical
                        # mechanism. An unavailable store must surface as
                        # `unknown`, which refuses — never as "no revisions".
                        from core.cognition.nominated_snapshot import (
                            canonical_revision_lookup as _c1b_revision_lookup,
                        )

                        _c1b_rows, _c1b_known = _c1b_read(
                            _C1BPath(_c1b_paths.logs_dir()) / _C1B_LOG
                        )
                        # C2, 2026-09-05. Rows pass the canonical-integrity
                        # gate BEFORE scoring, and the percept text is the
                        # canonical candidate.text. This used to read the outer
                        # `detail` field, which is empty on every producer row,
                        # so recognition scored every candidate against "" and
                        # the resulting score-0 receipts said nothing about
                        # relevance. `detail` is not consulted at all now, and
                        # a row that fails the producer contract is unresolved
                        # rather than scored against a substitute.
                        from core.cognition.nominated_snapshot import (
                            admit_candidates as _c1b_admit,
                        )

                        _c1b_admitted, _c1b_unresolved = _c1b_admit(_c1b_rows or [])
                        _c1b_receipt = nominate_at_percept(
                            percept_text=text,
                            # The canonical inbound identity, not a lookalike and
                            # not a text-hash lookup. The first wiring reached for
                            # turn.trace_id, which does not exist on that object,
                            # so five natural receipts carried an empty id.
                            percept_trace_id=str(event_identity or ""),
                            cutoff=_c1b_dt.now(_c1b_tz.utc).isoformat(),
                            candidates=[
                                PerceptCandidate(
                                    artifact_id=_snap.artifact_id,
                                    ts=str(_r.get("nominated_at") or ""),
                                    text=_snap.text,
                                )
                                for _snap, _r in _c1b_admitted
                            ],
                            unresolved=_c1b_unresolved,
                            # G4 M1: the reader's coverage answer, no longer
                            # discarded at this seam. It was bound here and
                            # never passed, so an incomplete population was
                            # reported as complete.
                            population_known=_c1b_known,
                            # Amendment A: the canonical rows go to the stage
                            # that reads them ONCE and freezes what it selects.
                            canonical_rows=_c1b_rows,
                            enabled=True,
                            # Whatever the running daemon injected at
                            # startup, and None in every other process. The
                            # seam names no destination, so importing it
                            # confers no authority over the evidence.
                            sink_path=live_sink(),
                        )
                        # Candidate Delivery. Strictly downstream: it consumes
                        # the FROZEN SNAPSHOT recognition took during its single
                        # canonical read, and never nominates, ranks, searches,
                        # or reopens the candidate store. The rows are no longer
                        # handed across this seam — passing them was what made a
                        # second read possible at all.
                        try:
                            from core.cognition.delivery_seam import (
                                deliver_nominated as _cd_deliver,
                                enabled_by_env as _cd_enabled,
                                live_sink as _cd_sink,
                            )

                            if _cd_enabled():
                                _cd_out = _cd_deliver(
                                    receipt=_c1b_receipt,
                                    sink_path=_cd_sink(),
                                    revision_lookup=_c1b_revision_lookup,
                                )
                                if _cd_out:
                                    _delivery_packet = _cd_out["packet"]
                                    logger.info(
                                        "candidate_delivery outcome=%s id=%s chars=%d",
                                        _cd_out["receipt"]["outcome"],
                                        _cd_out["receipt"]["nominated_artifact_id"],
                                        len(_delivery_packet),
                                    )
                        except Exception:
                            logger.debug("candidate delivery skipped", exc_info=True)
                except Exception:
                    logger.debug("pre-planner recognition skipped", exc_info=True)

                from core.actions.workspace_host import owner_inbound_scope as _workspace_owner_scope
                from core.actions.workspace_host import workshop_history_owner

                with with_purpose(BrainPurpose.OWNER_REPLY, producer="inbound_core.brain_loop_dispatch"):
                    _result = await loop.run_in_executor(
                        get_shared_executor(),
                        copy_current_context_callable(
                            lambda: _linux_flow.invoke(
                                _linux_flow_book, "planner", _brain_loop.run_brain_loop,
                                text,
                                action_engine=action_engine,
                                get_pipeline=get_pipeline,
                                user_id=user_id,
                                chat_id=chat_id,
                                surface=owner_surface_label,
                                send_intermediate=send_intermediate,
                                chat_history=chat_history,
                                turn=turn,
                                return_structured=True,
                                action_referents=action_referents,
                                temporal_packet=_temporal_packet,
                                delivery_packet=_delivery_packet,
                                experience_owner=_experience_direct,
                                frontier_feedback=_frontier_feedback,
                                workshop_owner=workshop_history_owner(
                                    daemon, owner_surface_label, raw_platform_metadata, text, chat_id),
                                technical_scope=_workspace_owner_scope(
                                    owner_surface_label, raw_platform_metadata),
                                **_meaning_kwargs,
                            )
                        ),
                    )
                if (_experience_direct and owner_surface_label == "telegram_surface"
                        and _s4_record_text is None and not is_photo_turn and photo_analysis is None):
                    checkpoint_outcome = _checkpoint_work_boundary(_result, text, raw_platform_metadata, logger)
                # The planner stage has returned: its tool calls carry the effect
                # owner's own typed state. A legacy string result reports nothing.
                if _experience_direct and owner_surface_label == "telegram_surface":
                    _effect_frontier(attention_frontier, "report_planner", getattr(_result, "tool_calls", None))
                if hasattr(_result, "transcript"):
                    jarvis_transcript = _result.transcript or ""
                    tool_window_closed_reason = getattr(_result, "tool_window_closed_reason", "")
                    read_history = getattr(_result, "read_history", None)
                    jarvis_tool_calls = list(getattr(_result, "tool_calls", []) or [])
                    jarvis_recall_items = tuple(getattr(_result, "recall_items", ()) or ())
                    consent_intent = getattr(_result, "consent_intent", None)
                    dispatcher_transcript = getattr(
                        _result, "dispatcher_transcript", ""
                    ) or ""
                    combined_mode = bool(
                        getattr(_result, "combined_mode", False)
                    )
                else:  # legacy str fallback
                    jarvis_transcript = _result or ""
        except Exception as e:
            logger.warning("brain_loop failed on %s: %s", owner_surface_label, e)
            jarvis_transcript = ""
            tool_window_closed_reason = ""
            read_history = None
            jarvis_tool_calls = []
            jarvis_recall_items = ()
            brain_failed = True
            if _experience_direct and owner_surface_label == "telegram_surface":
                _effect_frontier(attention_frontier, "report_planner", None, failed=True)

        if brain_failed and consent_legacy_suppressed:
            try:
                if consent_binding is not None and consent_spine_store is not None:
                    consent_spine_store.record_refusal(
                        consent_binding.binding_id,
                        "intent_unavailable",
                    )
            except Exception:
                logger.debug("consent intent_unavailable record failed", exc_info=True)
            try:
                turn.update(output="intent_unavailable")
            except Exception:
                pass
            # A3 closure. OWNER RULED 2026-08-28: this IS lived
            # owner-facing speech. The owner spoke, Maez's body answered
            # that a capability is unavailable — that exchange happened
            # and belongs in the biography. Being canned, or being a
            # degradation, does not make it non-lived. Classified
            # honestly as a SUBSTRATE event (system_event), never
            # model_reply: no model produced it.
            _a3_owner_turn = None
            try:
                from core.ledger.recorder import record_owner_message

                _a3_owner_turn = record_owner_message(
                    surface=owner_surface_label, raw_text=text
                )
            except Exception:
                logger.exception(
                    "A3 owner record failed on the intent_unavailable "
                    "path; the reply ships regardless"
                )
            try:
                from core.ledger.recorder import (
                    OrganProvenance,
                    record_organ_event,
                )

                record_organ_event(
                    surface=owner_surface_label,
                    event_origin="intent_unavailable",
                    provenance=OrganProvenance.CANNED,
                    raw_text="intent_unavailable",
                    parent=_a3_owner_turn,
                )
            except Exception:
                logger.exception(
                    "A3 organ record failed on the intent_unavailable "
                    "path; the reply ships regardless"
                )
            return "intent_unavailable"

        if (
            consent_binding is not None
            and consent_owner_utterance is not None
            and consent_spine_store is not None
            and consent_intent is not None
        ):
            try:
                spine_result = consent_spine_store.handle_turn(
                    binding_id=consent_binding.binding_id,
                    utterance=consent_owner_utterance,
                    intent=consent_intent,
                    open_cards=list(consent_open_cards_snapshot or []),
                )
                _trace_consent(
                    daemon,
                    (
                        "consent.spine",
                        spine_result.state,
                        spine_result.card_id,
                        spine_result.refusal_code,
                    ),
                )
                if spine_result.state == "RESOLVING" and spine_result.card_id:
                    from core.consent.resolution import (
                        ConsentResolutionRequest,
                        resolve_consent_decision,
                    )

                    request = ConsentResolutionRequest(
                        utterance=consent_owner_utterance,
                        intent=consent_intent,
                        binding_id=consent_binding.binding_id,
                        card_id=spine_result.card_id,
                        decision=spine_result.decision or consent_intent.kind,
                    )
                    resolve_kwargs = {}
                    if consent_approve_channel is not None:
                        resolve_kwargs["approve_channel"] = consent_approve_channel
                    receipt = resolve_consent_decision(
                        request,
                        card_store=pipe.card_store,
                        binding_registry=registry,
                        paths=consent_resolution_paths,
                        flag_enabled=True,
                        **resolve_kwargs,
                    )
                    if receipt.get("outcome") == "resolved":
                        consent_spine_store.mark_resolved(consent_binding.binding_id)
                    else:
                        consent_spine_store.record_refusal(
                            consent_binding.binding_id,
                            str(
                                receipt.get("reason")
                                or receipt.get("outcome")
                                or "refused"
                            ),
                        )
                    _trace_consent(
                        daemon,
                        (
                            "consent.receipt",
                            receipt.get("outcome"),
                            receipt.get("reason"),
                        ),
                    )
            except Exception:
                logger.debug("conversational consent tap skipped", exc_info=True)

        # Synthesis stage — daemon.handle_message does the final text reply and
        # OWNS the pipeline: strip tool-call leaks, self-claim audit,
        # store_telegram, trace. For photo turns it synthesizes over a BOUNDED
        # working set internally when photo_analysis is present. The audit is
        # owned by handle_message; the core does NOT double-audit.
        subjective_duration_owner_auth = None
        if surface_parity_enabled() or felt_time_enabled:
            try:
                subjective_duration_owner_auth = owner_auth_factory()
            except Exception:
                logger.debug(
                    "subjective duration auth construction failed",
                    exc_info=True,
                )
        _span_dispatch = {}
        if _span_ctx is not None and _accepts_keywords(daemon.handle_message, "event_identity"):
            _span_dispatch["event_identity"] = _span_ctx.event_identity
        try:
            with with_purpose(BrainPurpose.OWNER_REPLY, producer="inbound_core.handle_message_dispatch"):
                reply = await loop.run_in_executor(
                    get_shared_executor(),
                    copy_current_context_callable(
                        lambda: _linux_flow.invoke(
                            _linux_flow_book, "reply", daemon.handle_message,
                            text,
                            owner_surface_label,
                            transcript=jarvis_transcript or "",
                            **({"tool_window_closed_reason": tool_window_closed_reason} if tool_window_closed_reason else {}),
                            **({"read_history": read_history} if read_history is not None else {}),
                            dispatcher_transcript=dispatcher_transcript,
                            combined_mode=combined_mode,
                            context_note=context_note,
                            photo_analysis=photo_analysis,
                            chat_history=chat_history,
                            chat_id=chat_id,
                            tool_calls=jarvis_tool_calls or None,
                            recall_items=jarvis_recall_items,
                            subjective_duration_owner_auth=subjective_duration_owner_auth,
                            held_now_history=held_now_history,
                            send_intermediate=send_progress_receipt,
                            brain_failed=brain_failed,
                            record_text=_s4_record_text,
                            # No packet built above (photo turn, or no
                            # planner): hand over None, not "", so
                            # handle_message builds the one packet itself.
                            temporal_packet=_temporal_packet or None,
                            temporal_receipt=_temporal_receipt,
                            **({"message_arrival": message_arrival} if message_arrival else {}),
                            **_meaning_kwargs,
                            **_span_dispatch,
                            experience_owner=_experience_direct,
                            frontier_feedback=tuple(_frontier_feedback or ()),
                            checkpoint_outcome=checkpoint_outcome,
                        )
                    ),
                )
        except Exception as e:
            logger.warning("daemon dispatch failed on %s: %s", owner_surface_label, e)
            turn.update(output=_observed_reply(f"(internal error: {e})"))
            if _span_dispatch:
                from core.cognition.correction_hearing import release

                release(_span_ctx.event_identity)
            if _experience_direct and owner_surface_label == "telegram_surface":
                _effect_frontier(attention_frontier, "report_reply", "raised")
            return f"(internal error: {e})"

        if _span_dispatch:
            # Only now: the turn is stored and answered, and nothing waits for this.
            try:
                from core.cognition.correction_hearing import schedule

                schedule(_span_ctx, getattr(daemon, "memory", None))
            except Exception as error:
                logger.debug("correction hearing not scheduled: %s", type(error).__name__)

        if reply is QUIET_EXPERIENCE_REPLY:
            turn.update(output=_s4_boundary_prefix or "(quiet)")
            reply, _linux_reply_close = _s4_boundary_prefix or None, "quiet_returned"
        elif not isinstance(reply, str) or not reply.strip():
            fallback = None if tool_window_closed_reason else jarvis_transcript or None
            turn.update(output=_observed_reply(fallback or "(empty)"))
            reply, _linux_reply_close = fallback, "empty_fallback"
        else:
            _linux_reply_close = "reply_returned"
            # handle_message has already stripped, audited and chosen this reply.
            try:
                turn.update(output=_observed_reply(reply))
            except Exception:
                pass

    if _linux_reply_close == "reply_returned" and _s4_boundary_prefix:
        # Two pieces, two authors: the substrate's boundary sentence and
        # Maez's own answer. The composite is what the owner sees; the
        # store keeps Maez's half as Maez's, and the boundary half is
        # recorded on the intercept trace written above.
        reply = f"{_s4_boundary_prefix}\n\n{reply}"
    task = asyncio.current_task()
    if _linux_flow_book is not None and task is not None and not task.cancelling():
        _linux_flow_book.complete(_linux_reply_close, planner_failed=brain_failed)
    if _experience_direct and owner_surface_label == "telegram_surface":
        _effect_frontier(attention_frontier, "report_reply", _linux_reply_close)
    return reply
