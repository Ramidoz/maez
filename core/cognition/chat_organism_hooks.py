# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Optional owner-chat witnesses. Decision 29 / ADR 0034 and DNS rulings 3–5.

Only opaque IDs, structural counts and outcomes enter the shadow. Predictions
never enter the prompt. Chronology has its own, independent opt-in.
"""

from __future__ import annotations

import atexit
import logging
import os
import stat
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.plastic.competence_shadow_bridge import CompetenceShadowBridge, ShadowTurnTicket

_log = logging.getLogger(__name__)
_lock = threading.Lock()
_bridge: CompetenceShadowBridge | None = None
_key = None


@atexit.register
def _clear_bridge():
    global _bridge, _key
    with _lock:
        if _bridge is not None:
            _bridge.close()
        _bridge = _key = None


def get_chat_bridge() -> CompetenceShadowBridge | None:
    """Share one connection across chat threads. The bridge serializes transactions."""
    global _bridge, _key
    if os.environ.get("MAEZ_COMPETENCE_SHADOW") != "1":
        return None
    try:
        from core.infra import paths
        from core.plastic.competence_shadow_bridge import CompetenceShadowBridge

        directory = paths.data_dir().absolute() / ".organism_shadow"
        key = (os.getpid(), directory)
        with _lock:
            if _key != key:
                # Same private-directory contract as MaezDaemon._competence_shadow_call.
                if directory.resolve() != directory or {"memory", "logs"} & set(directory.parts):
                    return None
                directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                info = directory.lstat()
                if (
                    not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o700
                ):
                    return None
                _bridge = CompetenceShadowBridge(directory / "competence_shadow.db")
                _key = key
            return _bridge
    except Exception:
        _log.debug("Chat competence ledger unavailable")
        return None


def chat_chronology_envelope_kwargs(*, self_events=None, apertures=None) -> dict:
    if os.environ.get("MAEZ_SELF_CHRONOLOGY_ENVELOPE") != "1":
        return {}
    try:
        from core.cognition.envelope_builder import _events
        from core.cognition.self_chronology import ApertureCoverage, SelfChronologySpine

        events = SelfChronologySpine(_events(() if self_events is None else self_events)).events
        scans = tuple(() if apertures is None else apertures)
        if not all(type(scan) is ApertureCoverage for scan in scans):
            return {}
        # Even an empty chronology argument changes the builder's cap arithmetic.
        if not events and not scans:
            return {}
        return dict(self_events=events, apertures=scans)
    except Exception:
        _log.debug("Chat chronology unavailable")
        return {}


def chat_verify_reply_chronology(draft_text, self_events, *, owner_tz=None) -> tuple:
    if os.environ.get("MAEZ_SELF_CHRONOLOGY_ENVELOPE") != "1":
        return ()
    try:
        events = tuple(self_events) if self_events is not None else ()
        if events:
            from core.cognition.envelope_builder import verify_reply_chronology

            return verify_reply_chronology(draft_text, events, owner_tz=owner_tz)
    except Exception:
        _log.debug("Chat chronology check unavailable")
    return ()


def chat_pre_turn(
    turn_id,
    *,
    prompt_tokens,
    n_ctx,
    aperture_observed=1,
    aperture_total=1,
    recall_entropy=0.0,
    multi_hop_density=0.0,
    arithmetic_density=0.0,
    temporal_density=0.0,
    domain_support_count=0,
) -> ShadowTurnTicket | None:
    if os.environ.get("MAEZ_COMPETENCE_SHADOW") != "1":
        return None
    try:
        from core.cognition.self_chronology import ApertureCoverage
        from core.plastic.competence_proprioceptor import StructuralFeatures

        features = StructuralFeatures(
            prompt_tokens,
            n_ctx,
            ApertureCoverage(aperture_observed, aperture_total),
            recall_entropy,
            multi_hop_density,
            arithmetic_density,
            temporal_density,
            domain_support_count,
        )
        bridge = get_chat_bridge()
        return bridge.pre_turn(turn_id, features) if bridge is not None else None
    except Exception:
        _log.debug("Chat forecast unavailable")
        return None


def chat_observe_mechanical(
    turn_id,
    *,
    workshop_error=None,
    stress_failed=None,
    chronology_violations=None,
    parse_failed=None,
    truncated=None,
):
    if os.environ.get("MAEZ_COMPETENCE_SHADOW") != "1":
        return None
    try:
        from core.plastic.competence_proprioceptor import CognitiveOutcome

        outcome = CognitiveOutcome(
            workshop_error=workshop_error,
            stress_failed=stress_failed,
            chronology_violations=chronology_violations,
            parse_failed=parse_failed,
            truncated=truncated,
        )
        if outcome.error is not None and (bridge := get_chat_bridge()) is not None:
            return bridge.observe_mechanical(turn_id, outcome)
    except Exception:
        _log.debug("Chat mechanical check unavailable")
    return None


def chat_observe_testimony(
    turn_id,
    *,
    correction_event=None,
    pick=None,
    pick_seq=None,
    owner_authenticated=False,
    support=None,
):
    """The host supplies the original delivered pick's ticket, never the correcting turn."""
    if os.environ.get("MAEZ_COMPETENCE_SHADOW") != "1":
        return None
    try:
        from core.plastic.competence_proprioceptor import CognitiveOutcome

        if correction_event is not None or pick is not None or pick_seq is not None:
            if support is not None:
                return None
            outcome = CognitiveOutcome.from_correction(
                correction_event,
                pick=pick,
                pick_seq=pick_seq,
                owner_authenticated=owner_authenticated,
            )
            # meaning_grounding.stage_pick binds delivered receipts to this ID.
            if pick.event_id != f"pick:{turn_id}":
                return None
        else:
            outcome = CognitiveOutcome(support=support)
        if outcome.error is not None and (bridge := get_chat_bridge()) is not None:
            return bridge.observe_testimony(turn_id, outcome)
    except Exception:
        _log.debug("Chat testimony unavailable")
    return None


def chat_recall_apertures(receipt) -> tuple:
    """Count distinct rows in this formatter selection only, never lifetime recall."""
    if (
        os.environ.get("MAEZ_COMPETENCE_SHADOW") != "1"
        and os.environ.get("MAEZ_SELF_CHRONOLOGY_ENVELOPE") != "1"
    ):
        return ()
    try:
        from core.cognition.self_chronology import ApertureCoverage

        delivered = set(receipt["delivered_ids"])
        total = delivered.union(receipt["trimmed_ids"])
        return (ApertureCoverage(len(delivered), len(total)),) if total else ()
    except Exception:
        return ()


def chat_generation_ticket(messages, *, turn_id=None, apertures=()) -> ShadowTurnTicket | None:
    """Local structural estimate at the start of generation, with no tokenizer RPC."""
    if os.environ.get("MAEZ_COMPETENCE_SHADOW") != "1":
        return None
    try:
        import sys
        from uuid import uuid4
        from core.routing import prompt_budget as budget

        # planner_estimate's byte bound, without its cold-cache /props probe
        # or model imports. A configured or cached capacity beats the fallback.
        boundary = sys.modules.get("core.routing.generation_boundary")
        capacity = boundary.cached_context_window() if boundary else None
        capacity = capacity or int(os.environ.get("MAEZ_CONTEXT_LIMIT_TOKENS") or 0)
        size = sum(len(m["content"].encode()) for m in messages)
        tokens = (
            budget._TEMPLATE_PRELUDE_TOKENS
            + len(messages) * budget._PER_MESSAGE_OVERHEAD_TOKENS
            + int(size / budget._FALLBACK_CHARS_PER_TOKEN)
        )
        scan = apertures[0] if apertures else None
        return chat_pre_turn(
            turn_id or uuid4().hex,
            prompt_tokens=tokens,
            n_ctx=capacity or budget._CONSERVATIVE_CONTEXT_FALLBACK,
            aperture_observed=scan.observed_count if scan else 0,
            aperture_total=scan.total_count if scan else 0,
            # The organ centers unmeasured densities at 0.5.
            recall_entropy=0.5,
            multi_hop_density=0.5,
            arithmetic_density=0.5,
            temporal_density=0.5,
        )
    except Exception:
        _log.debug("Chat measurements unavailable")
        return None


def chat_observe_reply(ticket, response, draft, *, self_events=(), workshop_error=None):
    """Score a single bundle so a normal stop cannot mask a witnessed error."""
    try:
        violations = chat_verify_reply_chronology(draft, self_events) if draft else ()
        if violations:
            _log.debug("Chat chronology violations count=%d", len(violations))
        if ticket is None:
            return
        truncated = None
        # llm_client only attaches _terminal_confirmed to wake frames.
        # For ordinary chat require an explicit backend finish_reason.
        if getattr(response, "_terminal_confirmed", True) is True:
            reason = getattr(response, "finish_reason", None)
            if reason == "length":
                truncated = True
            elif reason == "stop" and draft:
                truncated = False
        else:
            violations = ()
        chat_observe_mechanical(
            ticket.turn_id,
            workshop_error=workshop_error,
            chronology_violations=violations,
            truncated=truncated,
        )
    except Exception:
        _log.debug("Chat reply observation unavailable")


def chat_observe_audit(ticket, audit):
    """Forward a verified label or a placed semantic judge objection.

    self_claim_audit.audit also reports prefilters, guard substitutions and
    missing judges. None of those or an empty objection list proves support.
    """
    if ticket is None or os.environ.get("MAEZ_COMPETENCE_SHADOW") != "1":
        return
    try:
        support = audit.get("support_verdict")
        if (
            support is None
            and audit.get("mode") in ("sentence", "shortcircuit")
            and audit.get("standing") == "rewritten"
            and audit.get("flag_count", 0) > 0
        ):
            support = "UNSUPPORTED"
        if support in ("SUPPORTED", "UNSUPPORTED"):
            chat_observe_testimony(ticket.turn_id, support=support)
    except Exception:
        _log.debug("Chat audit observation unavailable")


def chat_workshop_evidence(tool_calls) -> tuple:
    """Only typed results from the owner brain loop. Never parse the transcript."""
    shadow = os.environ.get("MAEZ_COMPETENCE_SHADOW") == "1"
    chronology = os.environ.get("MAEZ_SELF_CHRONOLOGY_ENVELOPE") == "1"
    if not shadow and not chronology:
        return None, ()
    error, events = None, []
    try:
        import json
        from core.cognition.self_chronology import SelfEvent

        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            state, name, root = call.get("exec_state"), call.get("name"), call.get("call_id")
            if (
                not isinstance(name, str)
                or not name.startswith("workshop_")
                or not isinstance(root, str)
                or not root.strip()
                or not isinstance(state, dict)
                or root != state.get("execution_root_id")
                or state.get("authority_decision") != "permitted"
                or state.get("execution_started") is not True
            ):
                continue
            if (
                shadow
                and state.get("result_status") == "runtime_error"
                and state.get("execution_completed") is False
                and state.get("failure_phase") == "runtime"
            ):
                error = True
            if (
                not chronology
                or state.get("result_status") != "success"
                or state.get("execution_completed") is not True
                or name not in ("workshop_skill", "workshop_apprentice")
            ):
                continue
            try:
                row = json.loads(call["output_summary"])
                if row.get("ok") is not True:
                    continue
                if name == "workshop_skill" and row["operation"] == "verify":
                    events.append(SelfEvent("skill_attempt", row["attempt_id"], row["recorded_at"]))
                elif name == "workshop_apprentice" and row["operation"] == "solve":
                    events.append(SelfEvent("apprentice_run", row["id"], row["recorded_at"]))
            except (AttributeError, KeyError, TypeError, ValueError):
                continue  # bounded or incomplete producer payload
    except Exception:
        _log.debug("Chat Workshop evidence unavailable")
    return error, tuple(events)
