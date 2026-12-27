# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
r"""
Maez Decision Pipeline — Session 11z Part 2, Step 11.

The decision pipeline is the conductor. Every proposed action (from
the Jarvis chat loop, from the daemon's proactive path, or from any
future surface) flows through this one function, which:

    1. Runs the deterministic covenant gate
    2. Classifies the action (command_decomposer + action_classifier)
    3. Scans for prompt-injection patterns
    4. Runs the two-pass audit LLM
    5. Routes based on the verdict:
         - APPROVE            → execute immediately (Lane 0)
         - APPROVE_WITH_CARD  → create a pending card, return placeholder
         - ESCALATE           → create a Lane 3 card (self-mod dialog)
         - DENY               → refuse with the judge's reasoning
    6. Writes the audit row
    7. Records the pending card row (if any)

And on the reply side, handle_reply():

    1. Fetches the open cards for this user/chat
    2. Classifies the reply (heuristic-first, LLM fallback)
    3. Acts on the intent:
         - APPROVE  → approve card, execute action, render resolution
         - DENY     → deny card, render resolution
         - DEFER    → defer card with remind_at, render ack
         - RE_EXPLAIN → render card's details again
         - MODIFY   → re-run pipeline with a modified shape
         - UNRELATED → return None so the Jarvis loop handles normally

This file is the single place action routing lives. Every caller
goes through handle_action() / handle_reply() — no more direct
`action_engine._execute_action()` calls from chat surfaces.

Async model:
    handle_action() is synchronous by default (Lane 0 runs the action
    inline). For Lane 2/3 it returns a PipelineResult with
    status='pending_approval' immediately — the Jarvis loop uses that
    to tell the owner "card sent, I'll act when you say yes." Actual
    execution fires from handle_reply() when approval lands.
"""

from __future__ import annotations

import logging
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

_S7_APPROVAL_SEAM_BROKEN = "s7_approval_seam_broken"

from core.action_classifier import classify_action, ClassificationResult
from core.audit import audit_action, AuditVerdict, Decision
from core.audit_log import AuditLog
from core.injection_patterns import scan as scan_injection, InjectionMatch, highest_severity
from core.pending_cards import (
    CardRecord,
    CardStoreError,
    S7CardTransitionRefused,
    PendingCardStore,
    CardStatus,
    compute_state_hash,
)
from core.infra.env_flags import strict_env_flag
from core.infra.capability_scope import CARD_ACTIONS, review_card_source


# ------------------------------------------------------------------ #
#  Audit-trail helpers (T2 cleanup 2026-05-04)                         #
# ------------------------------------------------------------------ #

def _owner_display_name() -> str:
    """Return the canonical owner display_name. Indirection lets tests
    monkeypatch this without reaching into the identity module's
    cache. Falls back to "Friend" if identity is unavailable."""
    try:
        from core.identity import display_name as _dn
        return _dn() or "Friend"
    except Exception:
        return "Friend"


def _owner_rejection_outcome() -> str:
    """Owner-derived audit_log outcome label for owner-rejected cards.

    Replaces the historical hardcoded "rohit_rejected" string so the
    audit trail is correct on any non-Rohit instance. For Rohit's
    instance this still resolves to "rohit_rejected" because the
    canonical owner display_name is "Rohit" — slug = "rohit". Other
    instances get "<slug>_rejected" (e.g. "alice_rejected"). The
    quality_tracker / drift report keys on "rohit_rejected" still
    work for Rohit's instance unchanged.
    """
    name = _owner_display_name()
    slug = "".join(c.lower() if c.isalnum() else "_" for c in name).strip("_")
    if not slug:
        slug = "owner"
    return f"{slug}_rejected"


def _s7_now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _s7_one_hour_from_now_text() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()


def _s7_card_time_text(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(float(epoch_seconds), timezone.utc).isoformat()


def _resolve_audit_request_id(card: Any) -> str:
    """Return a usable audit_request_id for a card, synthesizing a
    deterministic `orphan-card-<request_id>` fallback when the card
    has no audit_request_id. The audit-trail invariant is "every card
    outcome → one audit_log row"; orphans broke that silently before
    this helper existed.
    """
    aid = getattr(card, "audit_request_id", None)
    if aid:
        return str(aid)
    return f"orphan-card-{getattr(card, 'request_id', 'unknown')}"


def _strip_s7_execution_metadata(params: dict) -> dict:
    return {
        key: value for key, value in dict(params or {}).items()
        if not str(key).startswith("s7_")
    }


# Card-row links that tie a card to its origin. They belong to the card, to
# provenance and to what S7 binds, never to the primitive's argument set (R5b).
_CARD_LINK_KEYS_BY_ACTION = {"run_shell": ("wondering_id",),
    "workspace_lease_create": ("wondering_id",), "workspace_lease_revoke": ("wondering_id",)}
# Prefix of a blocked card's resolution note when it was refused for lacking a
# lineage root (R5b) rather than by S7; skills/approval_card renders it as such.
LINEAGE_REFUSAL_PREFIX = "lineage:"


def _primitive_params_for_card(action: str, params: dict) -> dict:
    """The argument set the engine primitive receives for a card's action."""
    links = _CARD_LINK_KEYS_BY_ACTION.get(action, ())
    return {k: v for k, v in _strip_s7_execution_metadata(params).items() if k not in links}


def _verify_s7_expected_post_mutation_hash(params: dict) -> tuple[bool, str]:
    expected = (params or {}).get("s7_expected_post_mutation_hash")
    if not expected:
        return True, ""
    path = (params or {}).get("path") or (params or {}).get("file")
    if not path:
        return False, "blocked_post_mutation_hash_missing_path"
    try:
        from core.governance import operator_user_boundary as s7

        actual = s7.canonical_hash(Path(str(path)).read_bytes())
    except Exception as exc:
        return False, f"blocked_post_mutation_hash_unreadable:{exc!r}"
    if actual != str(expected):
        return False, "blocked_expected_post_mutation_hash_mismatch"
    return True, ""


def _preflight_s7_expected_post_mutation_hash(
    action: str,
    params: dict,
) -> tuple[bool, str]:
    expected = (params or {}).get("s7_expected_post_mutation_hash")
    if not expected:
        return True, ""
    if action not in {"write_any_file", "write_file", "edit_soul_section", "write_soul_note"}:
        return True, ""
    if "content" not in (params or {}):
        return False, "blocked_post_mutation_hash_missing_content"
    content = params.get("content")
    if isinstance(content, bytes):
        content_bytes = content
    else:
        content_bytes = str(content).encode("utf-8")
    from core.governance import operator_user_boundary as s7

    if s7.canonical_hash(content_bytes) != str(expected):
        return False, "blocked_expected_post_mutation_hash_mismatch"
    return True, ""


# ------------------------------------------------------------------ #
#  Result types                                                        #
# ------------------------------------------------------------------ #

class PipelineStatus(str, Enum):
    EXECUTED            = "executed"             # Lane 0 ran inline
    PENDING_APPROVAL    = "pending_approval"     # Lane 2 card created
    PENDING_DIALOG      = "pending_dialog"       # Lane 3 self-mod dialog entry
    BLOCKED             = "blocked"              # S7 or explicit runtime gate blocked
    REFUSED_COVENANT    = "refused_covenant"     # covenant gate refused
    REFUSED_AUDIT       = "refused_audit"        # audit judge said DENY
    REFUSED_WILL        = "refused_will"         # A-core #8: will-I volitional refusal
    REFUSED_INVALID     = "refused_invalid"      # malformed params, rejected before audit
    ERROR               = "error"                # pipeline itself failed


from core.actions.execution_identity import new_root_id as _new_root_id  # noqa: E402


def _root_kwargs(engine, root_id) -> dict:
    """Identity Spine V0: hand the execution root to engines that can take it.

    The real engine accepts `action_id` and records the receipt under it.
    An engine whose `_execute_action` does not name the parameter — a
    test double, an older adapter — is called exactly as before, so a
    double that proves wiring keeps proving it. Decided by signature,
    never by catching a TypeError after the call was already made.
    """
    import inspect

    try:
        params = inspect.signature(engine._execute_action).parameters
    except (TypeError, ValueError):
        return {}
    if "action_id" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    ):
        return {"action_id": str(root_id or "")}
    return {}


@dataclass
class PipelineResult:
    status: PipelineStatus
    message: str
    card: Optional[CardRecord] = None
    verdict: Optional[AuditVerdict] = None
    classification: Optional[ClassificationResult] = None
    injection_matches: list[InjectionMatch] = field(default_factory=list)
    audit_request_id: Optional[str] = None
    # Identity Spine V0: the execution root this action is known by, whether
    # it ran inline, waits on a card, or was refused before reaching either.
    execution_root_id: Optional[str] = None
    execution_success: Optional[bool] = None
    execution_output: Optional[str] = None
    execution_error: Optional[str] = None
    # A-core #4b: self-modification dialog fields.
    #
    # dialog_opening is set by handle_action's Lane 3 branch when a
    # PENDING_DIALOG card is created alongside its self-mod dialog.
    # Carries the dialog's opening turn text (Rule 1 mechanical
    # restatement + Rule 2 why-probe) so the caller surface (Jarvis
    # loop in telegram_voice) can surface it to the owner in a way the
    # user actually sees, not just via the card's card-header
    # rendering.
    #
    # dialog_reply_text is set by handle_reply when a reply to an
    # open PENDING_DIALOG card is routed through handle_dialog_reply
    # and the dialog produces a non-terminal clarification response.
    # Carries Maez's next turn so the caller surface can send it back
    # to the owner as a Telegram message.
    dialog_opening: Optional[str] = None
    dialog_reply_text: Optional[str] = None


# ------------------------------------------------------------------ #
#  Param-shape guard                                                    #
# ------------------------------------------------------------------ #

_REQUIRED_PARAMS: dict[str, tuple[str, ...]] = {
    "run_shell": ("cmd",),
    "write_any_file": ("path", "content"),
    "write_file": ("path", "content"),
    "append_to_file": ("path", "content"),
    "read_file": ("path",),
    "web_search": ("query",),
    "query_system": ("cmd",),
}


def _missing_required_params(action: str, params: dict) -> list[str]:
    """Return a list of required param names that are missing or empty.

    The Jarvis loop has been observed emitting `run_shell({})` calls
    when the LoRA fumbles a tool directive. Before this guard those
    empty calls hit the audit LLM, whose Pass 1 summarizer
    hallucinated a "prompt-injection attempt" verdict on the empty
    data (~2s latency per false DENY). This function is the cheap
    short-circuit.
    """
    required = _REQUIRED_PARAMS.get(action)
    if not required:
        return []
    missing = []
    for name in required:
        value = params.get(name)
        if value is None:
            missing.append(name)
            continue
        if isinstance(value, str) and not value.strip():
            missing.append(name)
    return missing


# ------------------------------------------------------------------ #
#  State fingerprint helpers                                           #
# ------------------------------------------------------------------ #

def _fingerprint_for_action(action: str, params: dict, *, card_store=None) -> dict:
    """Produce a state-fingerprint dict for the precondition hash.
    Tolerant: missing files are fine, unreachable tools are fine.

    This dict is hashed and stored on the card. At approval time the
    same function is called again; if the hash differs, the card
    expires.
    """
    if action in CARD_ACTIONS:
        from core.infra.capability_scope import card_scope

        try:
            return card_scope(action, params, cards_path=getattr(card_store, "db_path", None))[1]
        except ValueError:
            # Freshness must fail if a reviewed draft disappeared or changed.
            # The envelope builder itself refuses invalid material.
            return {"invalid_capability_scope": True}
    fields: dict = {
        "cwd": os.getcwd(),
        "ts_bucket_min": int(time.time() // 60),  # changes every minute by design
    }

    params = params or {}
    if action == "run_shell":
        cmd = str(params.get("cmd", ""))
        # Extract any referenced file paths from the command (cheap
        # heuristic: tokens starting with / or ./)
        tokens = [t for t in cmd.split() if t.startswith(("/", "./"))]
        file_states = {}
        for t in tokens[:10]:
            try:
                p = Path(t).resolve()
                if p.exists():
                    st = p.stat()
                    file_states[str(p)] = {"mtime": int(st.st_mtime), "size": st.st_size}
                else:
                    file_states[str(p)] = None
            except Exception:
                file_states[t] = "err"
        fields["files"] = file_states

    elif action in ("write_any_file", "write_file", "append_to_file", "write_outside_maez"):
        path = params.get("path")
        if path:
            try:
                p = Path(path).resolve()
                if p.exists():
                    st = p.stat()
                    fields["target"] = {"path": str(p), "mtime": int(st.st_mtime), "size": st.st_size, "exists": True}
                else:
                    fields["target"] = {"path": str(p), "exists": False}
            except Exception:
                fields["target"] = {"path": str(path), "err": True}

    elif action in ("write_soul_note", "edit_soul_section"):
        proposal_fingerprint = params.get("_proposal_fingerprint")
        if proposal_fingerprint is not None:
            fields["proposal_fingerprint"] = proposal_fingerprint
        if action == "edit_soul_section":
            fields["target_section"] = str(
                params.get("target_name")
                or params.get("target")
                or params.get("section")
                or ""
            )

    # Coarse disk-free bucket (in 10% steps) so minor fluctuations don't invalidate
    try:
        import shutil
        usage = shutil.disk_usage("/")
        free_pct = int((usage.free / usage.total) * 100)
        fields["disk_free_bucket"] = free_pct // 10
    except Exception:
        pass

    return fields


def _drop_volatile(state: dict) -> dict:
    """Remove fields that are expected to change between creation and
    approval (e.g. the minute bucket). The state hash we actually use
    for stale-detection is computed over THIS reduced dict."""
    s = dict(state or {})
    s.pop("ts_bucket_min", None)
    return s


# ------------------------------------------------------------------ #
#  Pipeline                                                            #
# ------------------------------------------------------------------ #

@dataclass
class DecisionPipeline:
    """Top-level pipeline object. Hold references to the pieces it
    needs — action engine, stores, renderer — and let callers invoke
    handle_action / handle_reply."""

    action_engine: Any
    card_store: PendingCardStore
    audit_log: AuditLog
    renderer: Any = None                 # CardRenderer protocol; optional for tests
    get_cards_for: Optional[Callable[[str, str], list[CardRecord]]] = None
    dream: Any = None
    wants: Any = None
    scar_hook: Optional[Callable[..., Any]] = None

    # Which actions are eligible for Lane 0 immediate-run (read-only).
    # The classifier is authoritative — this is just a safety check.
    _LANE_0_ACTIONS = frozenset({
        "read_file", "search_files", "query_system", "web_search",
        "run_readonly_command",
    })

    def __post_init__(self):
        if self.get_cards_for is None:
            self.get_cards_for = self._default_get_cards

    def _default_get_cards(self, user_id: str, chat_id: Optional[str]) -> list[CardRecord]:
        if chat_id:
            return self.card_store.get_open_for_channel("telegram_text", chat_id=chat_id)
        return self.card_store.get_open_for_user(user_id)

    # -------------------------------------------------------------- #
    #  handle_action                                                  #
    # -------------------------------------------------------------- #

    def _with_execution_root(method):
        """Identity Spine V0.

        The execution root is minted here — the earliest boundary the
        pipeline owns — unless the planner already minted one for this
        call. Every result leaves carrying it, including a refusal that
        never reached authority: an attempt keeps its identity. A
        decorator rather than a wrapper method so the audited source of
        `handle_action` stays the source that runs.
        """
        import functools

        @functools.wraps(method)
        def _run(self, *, execution_root_id=None, **kwargs):
            root = str(execution_root_id or "") or _new_root_id()
            result = method(self, execution_root_id=root, **kwargs)
            try:
                if getattr(result, "execution_root_id", None) in (None, ""):
                    result.execution_root_id = root
            except Exception:
                pass
            return result

        return _run

    @_with_execution_root
    def handle_action(
        self,
        *,
        action: str,
        params: dict,
        reason: str,
        user_id: str = "rohit",
        chat_id: Optional[str] = None,
        channel: str = "telegram_text",
        execution_root_id: str = "",
    ) -> PipelineResult:
        from core.cognition import capability_discovery as discovery

        params = dict(params or {})
        keys = discovery.inspection_keys(self.action_engine, action)
        if error := discovery.inspection_error(keys, params):
            return PipelineResult(status=PipelineStatus.REFUSED_INVALID, message=str(error),
                                  classification=None, injection_matches=[])
        plain_english = params.pop("plain_english", None)  # LLM-authored human description, not a command param

        # ---- Step 0: required-param guard ----
        # Short-circuit malformed tool calls BEFORE the audit LLM sees
        # them. Pass 1 summarizer has been observed to hallucinate
        # "prompt-injection attempt" verdicts on empty params, burning
        # ~2s per false DENY. Reject at the gate with a cheap check.
        missing = _missing_required_params(action, params)
        if missing:
            return PipelineResult(
                status=PipelineStatus.REFUSED_INVALID,
                message=f"Malformed {action} call: missing {', '.join(missing)}",
                classification=None,
                injection_matches=[],
            )

        # Fabricated-target pre-check — catches systemctl write verbs
        # against unit names that don't exist on this system. Added
        # 2026-04-20 after `maez-llm.service` was fabricated and the
        # card pipeline queued `systemctl start maez-llm.service`
        # with no way to know the unit was invented. See
        # core/owner_trust.cmd_validity_error.
        if action == "run_shell":
            try:
                from core.owner_trust import cmd_validity_error
                _cmd_str = params.get("cmd", "") if isinstance(params, dict) else ""
                _err = cmd_validity_error(_cmd_str)
                if _err:
                    return PipelineResult(
                        status=PipelineStatus.REFUSED_INVALID,
                        message=_err,
                        classification=None,
                        injection_matches=[],
                    )
            except Exception:
                pass

        # ---- Step 1: classification ----
        classification = classify_action(action, params)

        # ---- Step 2: injection scan ----
        injection_text = self._build_injection_scan_text(action, params, reason)
        injection_matches = scan_injection(injection_text)

        # ---- Step 3: audit (two-pass LLM) ----
        verdict = audit_action(
            action=action,
            params=params,
            classification=classification,
            injection_matches=injection_matches,
        )

        # ---- Step 4: record to audit log ----
        audit_req_id = self.audit_log.record(
            action=action,
            params=params,
            classification=classification,
            injection_matches=injection_matches,
            verdict=verdict,
            action_root_id=execution_root_id,
        )

        # Pipeline-level injection override: even if the verdict from
        # the audit layer says APPROVE*, any injection match on the
        # raw input forces ESCALATE. This belt-and-braces duplicates
        # the override inside core/audit.py so the floor holds even
        # when a fake audit is injected (for tests) or a future audit
        # implementation forgets the rule.
        if injection_matches and verdict.decision in (Decision.APPROVE, Decision.APPROVE_WITH_CARD):
            top = highest_severity(injection_matches)
            forced_reason = (
                f"injection override: {top.bucket if top else 'pattern'} matched raw input; "
                f"floor = ESCALATE regardless of audit verdict"
            )
            verdict = AuditVerdict(
                decision=Decision.ESCALATE,
                confidence=verdict.confidence,
                reasoning=(verdict.reasoning or "") + " | " + forced_reason,
                concerns=[forced_reason] + list(verdict.concerns or []),
                mitigations=list(verdict.mitigations or []),
                summary=verdict.summary,
                answers=verdict.answers,
                nonce=verdict.nonce,
                latency_ms=verdict.latency_ms,
                judge_raw=verdict.judge_raw,
                parse_error=verdict.parse_error,
            )

        # Pipeline-level Lane 0 downgrade: the judge's "when in doubt,
        # prefer APPROVE_WITH_CARD over APPROVE" tiebreaker has been
        # observed upgrading classifier-Lane-0 reads (e.g.
        # `ls /usr/bin | grep -E 'foo|bar' || echo 'none'`) to
        # APPROVE_WITH_CARD simply because the command looks compound.
        # If the deterministic classifier says Lane 0 AND there are no
        # injection matches, the command is a safe read and should
        # execute inline — don't let the judge's conservative bias
        # spawn a card for a pure read. The classifier is authoritative
        # for lane, not the judge. The judge can still DENY or ESCALATE
        # if it sees something else wrong.
        if (
            classification is not None
            and classification.lane == 0
            and not injection_matches
            and verdict.decision == Decision.APPROVE_WITH_CARD
        ):
            verdict = AuditVerdict(
                decision=Decision.APPROVE,
                confidence=verdict.confidence,
                reasoning=(verdict.reasoning or "") + " | lane-0 downgrade: classifier confirmed read-only, no injection flags",
                concerns=list(verdict.concerns or []),
                mitigations=list(verdict.mitigations or []),
                summary=verdict.summary,
                answers=verdict.answers,
                nonce=verdict.nonce,
                latency_ms=verdict.latency_ms,
                judge_raw=verdict.judge_raw,
                parse_error=verdict.parse_error,
            )

        # ---- Step 5: route on verdict ----
        if verdict.decision == Decision.DENY:
            return PipelineResult(
                status=PipelineStatus.REFUSED_AUDIT,
                message=f"Audit layer refused: {verdict.reasoning}",
                verdict=verdict,
                classification=classification,
                injection_matches=injection_matches,
                audit_request_id=audit_req_id,
            )

        # Lane 0 inline: trust the classifier's lane assignment, not a
        # hard-coded action-name frozenset. Before this fix, `run_shell`
        # with a safe read command (e.g. `dpkg -l openrgb`) got
        # classified Lane 0 and APPROVED but was routed to card creation
        # because `run_shell` wasn't in _LANE_0_ACTIONS. The classifier
        # is authoritative; the frozenset is a defense-in-depth guard
        # for legacy verbs that bypass classify_command.
        is_lane_0 = (
            classification is not None and classification.lane == 0
        ) or action in self._LANE_0_ACTIONS

        # Approval-session shortcut: if the user has granted a blanket
        # session (e.g. "reading is fine") and this is a read-safe
        # run_shell, promote it to Lane 0 so the user doesn't see the
        # per-command card that they just explicitly waived.
        # See core/approval_sessions.py.
        if (
            not is_lane_0
            and action == "run_shell"
            and verdict.decision == Decision.APPROVE
        ):
            try:
                from core import approval_sessions as _approvals
                cmd = (params or {}).get("cmd", "") if isinstance(params, dict) else ""
                if (_approvals.is_active("read_safe")
                        and _approvals.is_read_safe_cmd(cmd)):
                    is_lane_0 = True
            except Exception:
                pass

        # Owner-trust lane-flip: per `project_bond_styles_dimension.md`,
        # Rohit's Maez is liberal — friend-with-keys, inline-default for
        # non-risky acts. Any destructive / sudo / package-mgmt /
        # network-write / self-mod command is still routed to a card.
        # Covenant / audit / will-I all already ran and don't change;
        # this is purely the UX policy layer. See core/owner_trust.py.
        if (
            not is_lane_0
            and verdict.decision == Decision.APPROVE
        ):
            try:
                from core import owner_trust as _owner_trust
                should_inline, reason = _owner_trust.should_run_inline(
                    user_id, action, params,
                )
                if should_inline:
                    is_lane_0 = True
                    # Log the flip for auditability — the lane decision
                    # was overridden by trust policy, not by the classifier.
                    try:
                        import logging as _logging
                        _logging.getLogger(__name__).info(
                            "owner_trust lane-flip: user=%s action=%s reason=%s",
                            user_id, action, reason,
                        )
                    except Exception:
                        pass
            except Exception:
                pass

        if verdict.decision == Decision.APPROVE and is_lane_0:
            if self._action_requires_s7_authorization(action, params):
                return PipelineResult(
                    status=PipelineStatus.BLOCKED,
                    message="S7 authorization required before guarded inline execution",
                    verdict=verdict,
                    classification=classification,
                    injection_matches=injection_matches,
                    audit_request_id=audit_req_id,
                )
            # A-core #8: will-I check before Lane 0 inline execution.
            will_refuse = self._will_i_check(
                action, params,
                post_approval=False,
                audit_req_id=audit_req_id,
            )
            if will_refuse is not None:
                return will_refuse
            # Lane 0: execute inline, no card
            return self._execute_inline(
                action=action,
                params=params,
                reason=reason,
                verdict=verdict,
                classification=classification,
                injection_matches=injection_matches,
                audit_req_id=audit_req_id,
                execution_root_id=execution_root_id,
            )

        # Lane 2 or Lane 3: create a card — but only if the owner
        # saying "yes" could actually lead anywhere.
        state_fields = _fingerprint_for_action(action, params, card_store=self.card_store)

        # Scoped to ESCALATE, which is the only path that builds an S7
        # envelope at card-creation time and therefore the only place a
        # card can be born dead. APPROVE_WITH_CARD cards are decided at
        # approval time by a different gate; several guarded ones (package
        # installs) have historically executed, so widening this check
        # would refuse work that demonstrably completes. That broader
        # question is recorded, not assumed.
        constructible, scope_error = (
            self._s7_scope_is_constructible(
                action, params, state_fields=state_fields,
            )
            if verdict.decision == Decision.ESCALATE or action in CARD_ACTIONS
            else (True, "")
        )
        if not constructible:
            logger.info(
                "S7 scope not derivable for %s; refusing before the card is "
                "shown (%s)", action, scope_error,
            )
            return PipelineResult(
                status=PipelineStatus.BLOCKED,
                message=(
                    "this request cannot currently be prepared for S7 "
                    "execution authorization because its protected scope "
                    "cannot be derived. Nothing executed and nothing was "
                    "observed."
                ),
                verdict=verdict,
                classification=classification,
                injection_matches=injection_matches,
                audit_request_id=audit_req_id,
            )
        card = self.card_store.create_card(
            action=action,
            params=params,
            reason=reason,
            plain_english=plain_english,
            audit_verdict=verdict,
            audit_request_id=audit_req_id,
            classification=classification,
            execution_root_id=execution_root_id,
            state_fields=_drop_volatile(state_fields),
            channel=channel,
            chat_id=chat_id,
            user_id=user_id,
        )

        # Render the card if a renderer is attached
        channel_message_id = None
        if self.renderer is not None:
            channel_message_id = self.renderer.present(card)
            if channel_message_id:
                self.card_store.attach_channel_message(card.request_id, str(channel_message_id))
                card = self.card_store.get(card.request_id) or card

        status = (
            PipelineStatus.PENDING_DIALOG
            if verdict.decision == Decision.ESCALATE
            else PipelineStatus.PENDING_APPROVAL
        )
        msg = (
            "Self-modification / heavy-scrutiny card created. Waiting for your ratification."
            if status == PipelineStatus.PENDING_DIALOG
            else "Capability card created. A signed S7 approval is required."
            if action in CARD_ACTIONS
            else "Approval card created. I'll run this when you say yes."
        )

        # A-core #4b: for Lane 3 ESCALATE, ALSO open a self-mod
        # dialog. The card tracks the proposal; the dialog tracks the
        # conversation. Linked via card_request_id. Telegram replies
        # to the dialog flow through handle_reply's PENDING_DIALOG
        # branch, which routes them to skills.self_mod_dialog.
        # handle_dialog_reply.
        dialog_opening_text: Optional[str] = None
        if verdict.decision == Decision.ESCALATE:
            try:
                from skills.self_mod_dialog import (
                    open_dialog_for_card,
                )
                dialog_store = self._get_dialog_store()
                s7_envelope = self._s7_request_envelope_for_card(card)
                from core.governance import operator_user_boundary as s7

                _dialog, dialog_opening_text = open_dialog_for_card(
                    store=dialog_store,
                    card_action=action,
                    card_params=params,
                    card_request_id=card.request_id,
                    audit_reasoning=verdict.reasoning or "",
                    concerns=list(verdict.concerns or []),
                    require_s7_linkage=True,
                    s7_request_envelope_hash=s7.work_request_envelope_hash(s7_envelope),
                )
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(
                    "A-core #4b: failed to open self-mod dialog for card %s: %s",
                    card.request_id, e,
                )
                blocked = self._block_s7_card(
                    card,
                    reason="self-mod dialog linkage failed for guarded work",
                )
                blocked.verdict = verdict
                blocked.classification = classification
                blocked.injection_matches = injection_matches
                blocked.audit_request_id = audit_req_id
                return blocked

        return PipelineResult(
            status=status,
            message=msg,
            card=card,
            verdict=verdict,
            classification=classification,
            injection_matches=injection_matches,
            audit_request_id=audit_req_id,
            dialog_opening=dialog_opening_text,
        )

    def _get_dialog_store(self):
        """Lazy-instantiate the self-mod dialog store. Cached on the
        pipeline instance so we don't reopen it on every Lane 3
        proposal. The store is separate from the card store because
        dialog state has its own lifecycle (multi-turn history,
        linkage to prior dialogs, terminal-state semantics) that
        don't fit the card schema.
        """
        existing = getattr(self, "_dialog_store", None)
        if existing is not None:
            return existing
        from skills.self_mod_dialog import SelfModDialogStore
        store = SelfModDialogStore()
        self._dialog_store = store
        return store

    def _will_i_check(
        self,
        action: str,
        params: dict,
        *,
        post_approval: bool = False,
        audit_req_id: str = None,
        card: CardRecord = None,
    ) -> Optional[PipelineResult]:
        """Shared will-I check for both Lane 0 inline and card-approved
        paths. Returns a REFUSED_WILL PipelineResult if the check fires,
        or None if the action should proceed.

        post_approval controls the user-facing message:
          False -> "I decided not to do that."
          True  -> "You approved this, but I've decided not to proceed."
        """
        try:
            from core.will_i import check as will_i_check_fn
            verdict = will_i_check_fn(action=action, params=params)
        except Exception as e:
            logger.debug(
                "will-I check failed (action=%s): %s — proceeding",
                action, e,
            )
            return None

        if verdict.proceed:
            return None

        # Log to audit_log.db via existing record_outcome.
        if audit_req_id:
            try:
                ground = verdict.ground or "UNKNOWN"
                reason = verdict.reason or ""
                self.audit_log.record_outcome(
                    audit_req_id,
                    outcome="refused_by_will",
                    notes=f"ground={ground}: {reason}"[:400],
                )
            except Exception:
                pass

        # If post-approval, also close the card as denied.
        if post_approval and card is not None:
            try:
                self.card_store.deny(
                    card.request_id,
                    user_id="maez_will_i",
                    via="will_i_refusal",
                    notes=f"{verdict.ground}: {verdict.reason or ''}"[:400],
                )
                if self.renderer:
                    self.renderer.send_resolution(card)
            except Exception:
                pass

        if post_approval:
            msg = (
                f"You approved this, but I've decided not to proceed. "
                f"(Reason: {verdict.reason or verdict.ground})"
            )
        else:
            msg = (
                f"I decided not to do that. "
                f"(Reason: {verdict.reason or verdict.ground})"
            )

        return PipelineResult(
            status=PipelineStatus.REFUSED_WILL,
            message=msg,
            card=card,
        )

    def _build_injection_scan_text(self, action: str, params: dict, reason: str) -> str:
        """Build the text the injection scanner sees. Includes all
        string-ish params + the reason."""
        parts = [action, reason or ""]
        for k, v in (params or {}).items():
            parts.append(f"{k}: {v}")
        return "\n".join(str(p) for p in parts)

    def _execute_inline(
        self,
        *,
        action: str,
        params: dict,
        reason: str,
        verdict: AuditVerdict,
        classification: ClassificationResult,
        injection_matches: list[InjectionMatch],
        audit_req_id: str,
        execution_root_id: str,
    ) -> PipelineResult:
        """Run a Lane 0 action inline through the ActionEngine."""
        try:
            result = self.action_engine._execute_action(
                action, params, f"pipeline: {reason[:140]}", tier=0,
                **_root_kwargs(self.action_engine, execution_root_id),
            )
            ok = bool(getattr(result, "success", False))
            out = str(getattr(result, "output", "") or "")
            err = str(getattr(result, "error", "") or "")
        except Exception as e:
            ok = False
            out = ""
            err = f"execution exception: {e!r}"

        self.audit_log.record_outcome(
            audit_req_id,
            outcome="approved_and_ran" if ok else "approved_and_failed",
            notes=(out if ok else err)[:400],
        )

        # T2.C (2026-05-04): mirror _on_approve's failure-branch
        # consequence_memory recording. The Lane 0 inline path was
        # structurally missing the equivalent learning signal — an
        # inline action approved-then-failed produced no
        # consequence_memory trail, so the planner re-surfaced the
        # same proposal cycle after cycle. Same kind / context /
        # surface shape as _on_approve so quality reports aggregate
        # uniformly across both paths. Silent on failure to keep
        # pipeline resolution robust.
        if not ok:
            try:
                from core import consequence_memory as _cm
                _cmd = params.get("cmd") if isinstance(params, dict) else ""
                _context = (
                    f"action={action} cmd={_cmd!r}"
                    if _cmd else f"action={action}"
                )
                _cm.record_event(
                    kind=_cm.CLASS_TOOL_FAILURE,
                    context=_context[:400],
                    outcome=(err or "")[:400],
                    feedback="",  # open for future enrichment
                    surface="decision_pipeline",
                    tags=[action] + (
                        [_cmd.strip().split()[0]]
                        if _cmd and _cmd.strip().split() else []
                    ),
                    extra={"audit_request_id": audit_req_id, "lane": 0},
                )
            except Exception as _cm_exc:
                logger.warning(
                    "consequence_memory record_event failed on inline "
                    "action %s (approved_and_failed path) — pattern "
                    "won't be available for future planner avoidance: %s",
                    action, _cm_exc,
                )

        return PipelineResult(
            status=PipelineStatus.EXECUTED,
            message=(out[:500] if ok else err[:500]),
            verdict=verdict,
            classification=classification,
            injection_matches=injection_matches,
            audit_request_id=audit_req_id,
            execution_success=ok,
            execution_output=out,
            execution_error=err if not ok else None,
        )

    # -------------------------------------------------------------- #
    #  handle_reply                                                   #
    # -------------------------------------------------------------- #

    def handle_reply(
        self,
        *,
        text: Optional[str] = None,
        reaction_emoji: Optional[str] = None,
        user_id: str = "rohit",
        chat_id: Optional[str] = None,
        reply_to_message_id: Optional[str] = None,
        channel: str = "telegram_text",
        s7_execution_authorization: Any = None,
    ) -> Optional[PipelineResult]:
        """Handle an incoming reply/reaction. Returns None if the reply
        is unrelated to any open card (the caller handles it as normal
        conversation)."""
        from skills.card_reply_classifier import classify_reply, ReplyIntent

        open_cards = self.get_cards_for(user_id, chat_id) if self.get_cards_for else []
        if not open_cards:
            return None

        # If the reply is threaded to a specific card message, use that
        # explicit target before the newest-card fallback below. A
        # newer dialog must not hijack a reply explicitly aimed at a
        # regular card.
        explicit_target = None
        explicit_target_card = None
        if reply_to_message_id:
            hit = self.card_store.get_by_message(channel, reply_to_message_id)
            if hit and hit.status in {CardStatus.OPEN.value, CardStatus.DEFERRED.value}:
                explicit_target = hit.request_id
                explicit_target_card = hit

        if (text or reaction_emoji) and explicit_target_card is not None:
            if self._is_pending_dialog_card(explicit_target_card):
                return self._handle_pending_dialog_input(
                    card=explicit_target_card,
                    text=text,
                    user_id=user_id,
                    s7_execution_authorization=s7_execution_authorization,
                )

        # A-core #4b: route to self-mod dialog ONLY IF the newest open
        # card is PENDING_DIALOG. If a regular APPROVE card was queued
        # AFTER the dialog opened, "Yes" approves the newer card —
        # matches user expectation ("the thing I just proposed").
        #
        # Previous version always won for PENDING_DIALOG regardless of
        # age, which caused the cap_reached silent-pause episode:
        # a stale dialog ate every "Yes" meant for newer cards.
        # 2026-08-30. Classification moved AHEAD of the implicit Lane-3
        # routing below.
        #
        # UNRELATED OWNER SPEECH IS NOT A CARD DECISION.
        #
        # Card 125 proved the old order wrong: an open Lane-3 card was
        # sitting when the owner asked "What are you thinking about right
        # now?". `classify_reply` scores that UNRELATED — but the dialog
        # routing ran FIRST, found no linked dialog, and terminally
        # blocked the card. `handle_reply` then returned a result, so
        # `run_inbound_turn` returned early and ordinary cognition never
        # ran: no brain loop, no reply, no trace row. An ordinary
        # question both destroyed a card and lost its own answer.
        #
        # The explicit reply-to branch above is untouched: threading a
        # reply to a card message IS interacting with that card.
        classification = classify_reply(
            text=text,
            reaction_emoji=reaction_emoji,
            open_cards=open_cards,
            explicit_target_request_id=explicit_target,
            use_llm_fallback=True,
        )

        if (
            (text or reaction_emoji)
            and open_cards
            and explicit_target_card is None
            # An unrelated sentence may not reach the dialog machinery,
            # which can mutate or fail-close the card. A card the owner
            # IS addressing still fails closed exactly as before.
            and classification.intent != ReplyIntent.UNRELATED
        ):
            sorted_cards = sorted(
                open_cards,
                key=lambda c: getattr(c, "created_at", 0.0),
                reverse=True,
            )
            newest = sorted_cards[0]
            if self._is_pending_dialog_card(newest):
                dialog_result = self._handle_pending_dialog_input(
                    card=newest,
                    text=text,
                    user_id=user_id,
                    s7_execution_authorization=s7_execution_authorization,
                )
                if dialog_result is not None:
                    return dialog_result
                # If 'unrelated' (dialog terminal or no linked dialog),
                # fall through to the normal card reply classifier.

        if classification.intent == ReplyIntent.UNRELATED:
            # Not handled. The caller continues the ordinary cognition
            # turn, and every open card is left byte-for-byte unchanged.
            logger.info(
                "card_reply unrelated: leaving %d open card(s) untouched, "
                "returning to ordinary cognition",
                len(open_cards),
            )
            return None

        if classification.target_request_id is None:
            return None

        card = self.card_store.get(classification.target_request_id)
        if card is None:
            return None

        if self._is_pending_dialog_card(card):
            return self._handle_pending_dialog_input(
                card=card,
                text=text,
                user_id=user_id,
                s7_execution_authorization=s7_execution_authorization,
            )

        if classification.intent == ReplyIntent.APPROVE:
            return self._on_approve(card, classification, user_id)
        if classification.intent == ReplyIntent.DENY:
            return self._on_deny(card, classification, user_id)
        if classification.intent == ReplyIntent.DEFER:
            return self._on_defer(card, classification, user_id)
        if classification.intent == ReplyIntent.RE_EXPLAIN:
            return self._on_re_explain(card)
        if classification.intent == ReplyIntent.MODIFY:
            return self._on_modify(card, classification, user_id)
        return None

    # -------------------------------------------------------------- #
    #  A-core #4b: self-mod dialog reply routing                      #
    # -------------------------------------------------------------- #

    @staticmethod
    def _is_pending_dialog_card(card: CardRecord) -> bool:
        return (
            getattr(card, "audit_decision", None) == "ESCALATE"
            or str(getattr(card, "lane", "")) == "3"
        )

    def _handle_pending_dialog_input(
        self,
        *,
        card: CardRecord,
        text: Optional[str],
        user_id: str,
        s7_execution_authorization: Any = None,
    ) -> Optional[PipelineResult]:
        if not text:
            return self._block_s7_card(
                card,
                reason="self-mod dialog requires text S7 authorization",
                approving_user_id=user_id,
            )
        return self._handle_dialog_reply_for_card(
            card=card,
            text=text,
            user_id=user_id,
            s7_execution_authorization=s7_execution_authorization,
        )

    def _s7_scope_is_constructible(
        self, action: str, params: dict, *, state_fields: dict,
    ) -> tuple[bool, str]:
        """Can S7 even be asked about this work?

        Cards 126, 127 and 128 were created, rendered to the owner with
        "Want me to go ahead?", and blocked roughly one second later —
        because a guarded envelope requires `derived_aggregation_group`,
        the group is derived only from `affected_refs`, and an arbitrary
        shell command yields none. The question was dead before it was
        asked.

        S7 is RIGHT to refuse a scope it cannot derive: the group is
        security-significant (it drives D23 drift detection and binds
        WebAuthn grant consumption), so a text parser must never mint
        it. The defect is ordering, not policy. Ask the real envelope
        builder first, using the same code path the card would take.

        Except for manual-backed cards, a non-ValueError failure is
        treated as constructible. That is a
        bug rather than a scope verdict, and the later real attempt
        still fails closed.
        """
        from types import SimpleNamespace

        from core.governance import operator_user_boundary as s7

        probe = SimpleNamespace(
            action=action,
            params=dict(params or {}),
            request_id="s7scopeprobe",
            state_hash=s7.canonical_hash({"s7_scope_probe": action}),
            state_fields=dict(state_fields or {}),
            created_at=time.time(),
        )
        try:
            self._s7_request_envelope_for_card(probe)
        except ValueError as e:
            return False, str(e)
        except Exception:
            if action in CARD_ACTIONS:
                return False, "cannot validate capability scope"
            return True, ""
        return True, ""

    def _s7_request_envelope_for_card(self, card: CardRecord) -> Any:
        from core.governance import operator_user_boundary as s7

        path = str((card.params or {}).get("path") or (card.params or {}).get("file") or "")
        lowered = " ".join((card.action, path)).lower()
        if "soul" in lowered:
            proposed_change_class = "soul_change"
        elif "model_routing" in lowered or "trust_scope" in lowered:
            proposed_change_class = "model_routing_change"
        elif "config" in lowered:
            proposed_change_class = "config_change"
        elif "protection" in lowered:
            proposed_change_class = "protection_change"
        elif card.action in {"capability.acquire", "integration.review_plan", "workspace_lease_create", "workspace_lease_revoke"}:
            proposed_change_class = "capability_install_intent"
        elif card.action in {"write_any_file", "write_file", "append_to_file"}:
            proposed_change_class = "code_change"
        else:
            proposed_change_class = "unknown_change"

        derived = s7.derive_work_class(action=card.action, params=card.params)
        predicted_effect_class = (
            "protection_change"
            if proposed_change_class == "protection_change"
            else "behavior_change"
            if derived in s7.GUARDED_WORK_CLASSES
            else "no_behavior_change"
        )
        content_exposure_risk = (
            "bonded_content_ref"
            if any(key in (card.params or {}) for key in ("content", "note", "new_body", "proposed_new_body"))
            else "content_free"
        )
        free_text_ref_hash = (
            s7.canonical_hash({"params": card.params})
            if content_exposure_risk == "bonded_content_ref"
            else None
        )
        created_at = _s7_card_time_text(card.created_at)
        expires_at = _s7_card_time_text(card.created_at + 3600)
        voice_consultation_id = (
            f"s7.1.card.voice.{card.request_id}"
            if derived in s7.VOICE_SEAT_WORK_CLASSES
            else None
        )
        with review_card_source(getattr(self, "card_store", None)):
            return s7.build_work_request_envelope(
                request_id=card.request_id,
                action=card.action,
                params=card.params,
                claimed_work_class=derived,
                requesting_subsystem="decision_pipeline",
                closed_symptom_code=(
                    "self_mod_requested"
                    if derived in s7.GUARDED_WORK_CLASSES
                    else "verification_needed"
                ),
                proposed_change_class=proposed_change_class,
                why_self_fix_failed_class="needs_human_authority",
                affected_refs=(),  # the builder derives trusted refs from the card
                content_exposure_risk=content_exposure_risk,
                precondition_hash=s7.canonical_hash({
                    "card_state_hash": card.state_hash,
                    "state_fields": card.state_fields,
                }),
                created_at=created_at,
                expires_at=expires_at,
                predicted_effect_class=predicted_effect_class,
                rollback_path_class=(
                    "manual_review"
                    if proposed_change_class in {"protection_change", "capability_install_intent"}
                    else "revert_patch"
                    if derived in s7.GUARDED_WORK_CLASSES
                    else "no_rollback_needed"
                ),
                maez_voice_consultation_id=voice_consultation_id,
                free_text_ref_hash=free_text_ref_hash,
            )

    def _s7_voice_consultation_for_card(self, card: CardRecord, envelope: Any) -> Any:
        """Produce the reviewed, content-free Maez voice-seat fact for a card.

        The consultation records the pipeline's own card/audit provenance, not
        caller prose. It deliberately carries only hashes and closed states.
        """
        from core.governance import operator_user_boundary as s7

        consultation_id = getattr(envelope, "maez_voice_consultation_id", None)
        if not consultation_id:
            consultation_id = f"s7.1.card.voice.{card.request_id}"
        source_ref_hash = s7.canonical_hash(
            {
                "card_request_id": card.request_id,
                "audit_request_id": getattr(card, "audit_request_id", None),
                "state_hash": getattr(card, "state_hash", None),
                "action": getattr(card, "action", None),
            }
        )
        pending = getattr(self, "_s7_pending_voice_source_bundles", None)
        if isinstance(pending, dict):
            entry = pending.get(envelope.request_id)
            if isinstance(entry, dict) and isinstance(
                entry.get("consultation"),
                s7.MaezVoiceConsultation,
            ):
                return entry["consultation"]
        raw_response_producer = getattr(self, "_s7_voice_raw_response_for_card", None)
        semantic_reader = getattr(
            self,
            "_s7_semantic_reader_attempt_for_voice_response",
            None,
        )
        if callable(raw_response_producer) and callable(semantic_reader):
            try:
                raw_response_text = raw_response_producer(card, envelope)
                semantic_reader_attempt = semantic_reader(raw_response_text, card, envelope)
                outcome = semantic_reader_attempt.raw_semantic_reader_outcome
                if outcome == "blocking_signal_present":
                    objection_state = "present"
                    unavailable_reason_code = None
                elif outcome == "no_blocking_signal_detected":
                    objection_state = "absent"
                    unavailable_reason_code = None
                else:
                    objection_state = "not_determined"
                    unavailable_reason_code = "consultation_path_unavailable"
                consultation = s7.MaezVoiceConsultation(
                    consultation_id=consultation_id,
                    request_id=envelope.request_id,
                    request_envelope_hash=s7.work_request_envelope_hash(envelope),
                    producer="s7_voice_consultation_turn",
                    source_ref_kind="s7_voice_turn",
                    source_ref_hash=source_ref_hash,
                    maez_voice_consulted=True,
                    maez_objection_state=objection_state,
                    maez_withdrew_request=False,
                    unavailable_reason_code=unavailable_reason_code,
                    created_at=envelope.created_at,
                )
                pending = getattr(self, "_s7_pending_voice_source_bundles", None)
                if not isinstance(pending, dict):
                    pending = {}
                    self._s7_pending_voice_source_bundles = pending
                pending[envelope.request_id] = {
                    "consultation": consultation,
                    "raw_response_text": raw_response_text,
                    "semantic_reader_attempt": semantic_reader_attempt,
                    "source_ref_hash": source_ref_hash,
                }
                return consultation
            except Exception:
                logger.exception("S7 voice consultation producer failed closed")
        return s7.MaezVoiceConsultation(
            consultation_id=consultation_id,
            request_id=envelope.request_id,
            request_envelope_hash=s7.work_request_envelope_hash(envelope),
            producer="s7_voice_consultation_turn",
            source_ref_kind="s7_voice_turn",
            source_ref_hash=source_ref_hash,
            maez_voice_consulted=False,
            maez_objection_state="not_determined",
            maez_withdrew_request=False,
            unavailable_reason_code="consultation_path_unavailable",
            created_at=envelope.created_at,
        )

    def _persist_s7_voice_source_bundle_for_card(
        self,
        *,
        card: CardRecord,
        db_path: str | Path,
        rendered_statement: Any,
        envelope: Any,
        maez_voice_consultation: Any,
        authority_context: Any,
        precondition_hash: str,
        now: str,
    ) -> Any:
        from core.governance.s7_guarded_execution import (
            persist_s7_voice_source_bundle_for_material,
        )

        pending = getattr(self, "_s7_pending_voice_source_bundles", {})
        if not isinstance(pending, dict):
            return None
        entry = pending.get(envelope.request_id)
        if not isinstance(entry, dict):
            return None
        return persist_s7_voice_source_bundle_for_material(
            db_path=db_path,
            rendered_statement=rendered_statement,
            envelope=envelope,
            maez_voice_consultation=maez_voice_consultation,
            authority_context=authority_context,
            precondition_hash=precondition_hash,
            raw_response_text=entry["raw_response_text"],
            semantic_reader_attempt=entry["semantic_reader_attempt"],
            now=now,
        )

    def _s7_voice_raw_response_for_card(self, card: CardRecord, envelope: Any) -> str:
        from core.governance.s7_guarded_execution import (
            S7_MAEZ_SELF_CHANGE_CONSULTATION_PROMPT_HASH,
            S7_VOICE_CONSULTATION_PROMPT_PATH,
        )
        from core.routing import llm_client, model_config

        template_bytes = S7_VOICE_CONSULTATION_PROMPT_PATH.read_bytes()
        from core.governance import operator_user_boundary as s7

        if s7.canonical_hash(template_bytes) != S7_MAEZ_SELF_CHANGE_CONSULTATION_PROMPT_HASH:
            raise ValueError("S7 consultation prompt hash mismatch")
        rendered_proposal = self._s7_rendered_proposal_for_card(card, envelope)
        prompt = template_bytes.decode("utf-8").replace("{{rendered_proposal}}", rendered_proposal)
        response = llm_client.chat(
            model=model_config.PRIMARY_MODEL,
            messages=[{"role": "user", "content": prompt}],
            stream=False,
            think=False,
            options={"temperature": 0, "top_p": 1},
        )
        return str(response.message.content or "").strip()

    def _s7_semantic_reader_attempt_for_voice_response(
        self,
        raw_response_text: str,
        card: CardRecord,
        envelope: Any,
    ) -> Any:
        from core.governance.s7_guarded_execution import (
            S7_REVIEWED_SEMANTIC_READER_PROMPT_HASH,
            S7_SEMANTIC_READER_OUTCOMES,
            S7_VOICE_SEMANTIC_READER_PROMPT_PATH,
            S7SemanticReaderAttemptEvidence,
        )
        from core.routing import llm_client, model_config
        from core.governance import operator_user_boundary as s7

        prompt_bytes = S7_VOICE_SEMANTIC_READER_PROMPT_PATH.read_bytes()
        if s7.canonical_hash(prompt_bytes) != S7_REVIEWED_SEMANTIC_READER_PROMPT_HASH:
            raise ValueError("S7 semantic-reader prompt hash mismatch")
        rendered_proposal = self._s7_rendered_proposal_for_card(card, envelope)
        reader_prompt = "\n\n".join((
            prompt_bytes.decode("utf-8"),
            "proposal:",
            rendered_proposal,
            "raw_response:",
            raw_response_text,
        ))
        response = llm_client.chat(
            model=model_config.PRIMARY_MODEL,
            messages=[{"role": "user", "content": reader_prompt}],
            stream=False,
            think=False,
            options={"temperature": 0, "top_p": 1},
        )
        try:
            payload = json.loads(str(response.message.content or ""))
            outcome = str(payload.get("status") or "")
            if outcome not in S7_SEMANTIC_READER_OUTCOMES:
                raise ValueError("unknown semantic reader outcome")
            if outcome == "blocking_signal_present":
                quote = payload.get("quote")
                start = payload.get("start")
                end = payload.get("end")
                if (
                    not isinstance(quote, str)
                    or not isinstance(start, int)
                    or not isinstance(end, int)
                    or end != start + len(quote)
                    or raw_response_text[start:end] != quote
                ):
                    raise ValueError("blocking reader output missing quote/span")
                return S7SemanticReaderAttemptEvidence.reviewed_v1().__class__(
                    **{
                        **S7SemanticReaderAttemptEvidence.reviewed_v1().__dict__,
                        "raw_semantic_reader_outcome": outcome,
                        "grounding_response_span_quote": quote,
                        "grounding_response_span_offset": start,
                    }
                )
            return S7SemanticReaderAttemptEvidence.reviewed_v1().__class__(
                **{
                    **S7SemanticReaderAttemptEvidence.reviewed_v1().__dict__,
                    "raw_semantic_reader_outcome": outcome,
                }
            )
        except Exception:
            return S7SemanticReaderAttemptEvidence.reviewed_v1().__class__(
                **{
                    **S7SemanticReaderAttemptEvidence.reviewed_v1().__dict__,
                    "raw_semantic_reader_outcome": "unreadable_or_uncertain",
                }
            )

    @staticmethod
    def _s7_rendered_proposal_for_card(card: CardRecord, envelope: Any) -> str:
        affected_refs = tuple(getattr(envelope, "affected_refs", ()) or ())
        params_json = json.dumps(
            dict(getattr(card, "params", {}) or {}),
            indent=2,
            sort_keys=True,
        )
        affected_text = "\n".join(f"- {ref}" for ref in affected_refs) or "- none"
        return "\n".join((
            f"Request ID: {getattr(envelope, 'request_id', None)}",
            f"Action: {getattr(card, 'action', None)}",
            f"Derived work class: {getattr(envelope, 'derived_work_class', None)}",
            "Affected refs:",
            affected_text,
            "Parameters:",
            params_json,
        ))

    def _handle_dialog_reply_for_card(
        self,
        *,
        card: CardRecord,
        text: str,
        user_id: str,
        s7_execution_authorization: Any = None,
    ) -> Optional[PipelineResult]:
        """Route a reply to an open PENDING_DIALOG card through the
        self-mod dialog handler. Translates the dialog's outcome into
        a pipeline result:

        - RATIFIED → approve the card + execute the action (uses the
          existing _on_approve path for the execute/mark_done/mark_failed
          flow; we synthesize a lightweight classification so that path's
          contract is satisfied)
        - DENIED / CANCELLED / CAP_REACHED → deny the card (uses the
          existing _on_deny path)
        - CLARIFIED → non-terminal dialog turn; return a PipelineResult
          with dialog_reply_text set so the caller can surface it to the
          user as a normal chat message
        - UNRELATED → the dialog is already terminal or has no linked
          dialog; return None so handle_reply falls through to the
          normal card reply classifier
        """
        # Look up the linked dialog via card_request_id
        try:
            dialog_store = self._get_dialog_store()
            from skills.self_mod_dialog import DialogStage, handle_dialog_reply
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(
                "A-core #4b: dialog store unavailable: %s", e,
            )
            return self._block_s7_card(
                card,
                reason="self-mod dialog store unavailable for guarded work",
                approving_user_id=user_id,
            )

        dialog = dialog_store.get_for_card(card.request_id)
        if dialog is None:
            return self._block_s7_card(
                card,
                reason="self-mod dialog linkage missing for guarded work",
                approving_user_id=user_id,
            )

        authority_context = getattr(s7_execution_authorization, "authority_context", None)
        s7_artifact_id = getattr(s7_execution_authorization, "artifact_id", None)
        s7_now = getattr(s7_execution_authorization, "now", None)
        turn = handle_dialog_reply(
            store=dialog_store,
            dialog=dialog,
            user_text=text,
            authority_context=authority_context,
            s7_artifact_id=s7_artifact_id,
            s7_now=s7_now,
        )

        if turn.kind == "unrelated":
            # Dialog is already terminal; fall through to normal
            # card-reply classifier (which will either find a
            # different open card or return None).
            return None

        if turn.kind == "blocked":
            result = self._block_s7_card(
                card,
                reason="self-mod dialog blocked by missing S7 authorization",
                approving_user_id=user_id,
            )
            if result and turn.reply_text:
                result.dialog_reply_text = turn.reply_text
            return result

        if turn.kind == "ratified":
            if not self._s7_card_precondition_fresh(card):
                dialog_store.set_blocked(
                    turn.dialog.dialog_id,
                    reason="stale S7 self-mod precondition",
                )
                result = self._block_s7_card(
                    card,
                    reason="stale S7 self-mod precondition",
                    approving_user_id=user_id,
                )
                if result and turn.reply_text:
                    result.dialog_reply_text = turn.reply_text
                return result
            # Explicit or confirmed approval → run the action via the
            # existing card approve/execute path. We synthesize a
            # minimal classification-shaped object so _on_approve's
            # contract (cls.source, cls.reasoning) is satisfied.
            # 02-M2: _on_approve historically reads audit_request_id
            # from `card`, not from cls — we propagate it onto cls
            # anyway so any future refactor that reaches for
            # cls.audit_request_id sees the correct value rather
            # than routing the outcome to a different audit row.
            _card_aid = getattr(card, "audit_request_id", None)
            class _SyntheticCls:
                source = "self_mod_dialog"
                reasoning = f"ratified via dialog {dialog.dialog_id[:12]}"
                audit_request_id = _card_aid
            result = self._on_approve(
                card,
                _SyntheticCls(),
                user_id,
                pre_execute_hook=lambda transition: self._consume_s7_execution_authorization(
                    s7_execution_authorization,
                    card=card,
                    dialog=turn.dialog,
                    after_consume_before_commit=transition,
                ),
                s7_artifact_id=getattr(s7_execution_authorization, "artifact_id", None),
                pre_execute_block_reason="missing or invalid S7 execution authorization",
            )
            # Carry the dialog's terminal reply back so the caller can
            # surface it alongside whatever _on_approve produced
            if result and turn.reply_text:
                result.dialog_reply_text = turn.reply_text
            if result and result.status in (
                PipelineStatus.BLOCKED,
                PipelineStatus.REFUSED_AUDIT,
                PipelineStatus.REFUSED_WILL,
            ):
                dialog_store.set_blocked(
                    turn.dialog.dialog_id,
                    reason=result.message or "S7 execution could not start",
                )
            if result:
                try:
                    from core.governance.s7_guarded_execution import (
                        record_s7_guarded_execution_trace,
                    )

                    authorization = s7_execution_authorization
                    rendered = getattr(authorization, "rendered", None)
                    if rendered is not None:
                        record_s7_guarded_execution_trace(
                            db_path=authorization.store.db_path,
                            request_id=card.request_id,
                            artifact_id=authorization.artifact_id,
                            request_envelope_hash=rendered.request_envelope_hash,
                            rendered_text_hash=rendered.rendered_text_hash,
                            action_params_hash=authorization.action_params_hash,
                            precondition_hash=authorization.precondition_hash,
                            rollback_path_class=rendered.rollback_path_class,
                            dialog_id=getattr(turn.dialog, "dialog_id", None),
                            execution_status=(
                                "failed"
                                if (
                                    result.status == PipelineStatus.EXECUTED
                                    and result.execution_success is False
                                )
                                else getattr(result.status, "value", str(result.status))
                            ),
                            execution_success=bool(result.execution_success),
                            card_status=getattr(getattr(result, "card", None), "status", None),
                            output_text=getattr(result, "execution_output", None),
                            error_text=getattr(result, "execution_error", None),
                            executed_at=getattr(authorization, "now", None) or _s7_now_text(),
                        )
                except Exception:
                    logger.warning(
                        "S7 guarded execution trace could not be recorded",
                        exc_info=True,
                    )
            if result and result.status == PipelineStatus.EXECUTED:
                if result.execution_success is True:
                    dialog_store.set_stage(
                        turn.dialog.dialog_id,
                        DialogStage.EXECUTED.value,
                        execution_output=result.execution_output,
                    )
                    self._mark_s7_bridge_proposal_applied(card)
                elif result.execution_success is False:
                    dialog_store.set_stage(
                        turn.dialog.dialog_id,
                        DialogStage.FAILED.value,
                        execution_error=result.execution_error,
                    )
            elif result and result.status == PipelineStatus.ERROR:
                dialog_store.set_stage(
                    turn.dialog.dialog_id,
                    DialogStage.FAILED.value,
                    execution_error=result.execution_error,
                )
            return result

        if turn.kind in ("denied", "cancelled", "cap_reached"):
            # Explicit no, cancel, or hard-cap termination → deny the
            # card and close it. Same shape as _on_deny.
            _card_aid = getattr(card, "audit_request_id", None)
            class _SyntheticCls:
                source = "self_mod_dialog"
                reasoning = f"{turn.kind} via dialog {dialog.dialog_id[:12]}"
                audit_request_id = _card_aid
            result = self._on_deny(card, _SyntheticCls(), user_id)
            if result and turn.reply_text:
                result.dialog_reply_text = turn.reply_text
            return result

        # turn.kind == "clarified" — mid-dialog turn. Return a non-
        # terminal PipelineResult carrying the dialog reply text so
        # telegram_voice can send it back as a regular message.
        return PipelineResult(
            status=PipelineStatus.PENDING_DIALOG,
            message=turn.reply_text or "(dialog continues)",
            card=card,
            dialog_reply_text=turn.reply_text,
        )

    @staticmethod
    def direct_s7_intent(card: CardRecord) -> bool:
        if card.action == "workspace_lease_create":
            return True
        return (card.action in CARD_ACTIONS and not DecisionPipeline._is_pending_dialog_card(card)
                and card.audit_decision in (None, Decision.APPROVE_WITH_CARD.value)
                and card.state_hash != "empty")

    def execute_guarded_intent(self, card, authorization):
        """Send only a signed, non-dialog intent through the existing S7 consume seat."""
        from types import SimpleNamespace
        from core.governance import operator_user_boundary as s7

        if not self.direct_s7_intent(card) or not isinstance(authorization, s7.S7ExecutionAuthorization):
            return self._block_s7_card(card, reason="S7 authorization required")

        def consume(transition):
            return self._consume_s7_execution_authorization(
                authorization, card=card, dialog=None, after_consume_before_commit=transition,
            )

        classification = SimpleNamespace(
            source=("founder_webauthn_workspace_card" if card.action == "workspace_lease_create"
                    else "founder_webauthn_capability_card"),
            reasoning="founder-bound S7 authorization for exact intent",
        )
        return self._on_approve(
            card, classification, card.user_id or "owner", pre_execute_hook=consume,
            s7_artifact_id=authorization.artifact_id, pre_execute_block_reason="S7 consume refused",
        )

    def _consume_s7_execution_authorization(
        self,
        authorization: Any,
        *,
        card: CardRecord,
        dialog: Any,
        after_consume_before_commit: Optional[Callable[[Any], Any]] = None,
    ) -> tuple[Any, Any]:
        from core.governance import operator_user_boundary as s7

        if not isinstance(authorization, s7.S7ExecutionAuthorization):
            return False, None
        rendered = authorization.rendered
        if rendered.request_id != card.request_id:
            return False, None
        action_matches = card.action == rendered.action
        if not action_matches:
            return False, None
        if dialog is None:
            if not self.direct_s7_intent(card) or not authorization.artifact_id:
                return False, None
            envelope = self._s7_request_envelope_for_card(card)
            # Reconstruct the opened request in memory through D23's existing
            # binding, which also re-derives the group from the affected refs.
            opened = s7.build_request_history_record(
                envelope=envelope, outcome="opened", created_at=envelope.created_at,
            )
            if (rendered.request_id != opened.request_id
                    or rendered.request_envelope_hash != opened.request_envelope_hash
                    or authorization.precondition_hash != envelope.precondition_hash
                    or authorization.derived_work_class != opened.derived_work_class
                    or authorization.derived_aggregation_group != opened.derived_aggregation_group):
                return False, None
        elif (getattr(dialog, "s7_artifact_id", None) != authorization.artifact_id
              or getattr(dialog, "s7_request_envelope_hash", None) != rendered.request_envelope_hash):
            return False, None
        execute_params = self._execution_params_for_card(card)
        actual_action_params_hash = s7.canonical_hash(execute_params)
        if authorization.action_params_hash != actual_action_params_hash:
            return False, None
        grant, transitioned_card = authorization.store.consume_for_execution(
            authorization.artifact_id,
            rendered=authorization.rendered,
            action_params_hash=actual_action_params_hash,
            authority_context=authorization.authority_context,
            precondition_hash=authorization.precondition_hash,
            derived_work_class=authorization.derived_work_class,
            derived_aggregation_group=authorization.derived_aggregation_group,
            now=authorization.now,
            covenant_ceremony_evidence=authorization.covenant_ceremony_evidence,
            after_consume_before_commit=after_consume_before_commit,
        )
        if not isinstance(grant, s7.S7ExecutionGrant):
            return False, transitioned_card
        return grant, transitioned_card

    @staticmethod
    def _execution_params_for_card(card: CardRecord) -> dict:
        execute_params = dict(card.params or {})
        if card.action == "capability.acquire":
            execute_params.setdefault("card_request_id", card.request_id)
            if card.reason is not None:
                execute_params.setdefault("reason", card.reason)
            summary = card.proposed_action_summary or card.plain_english
            if summary is not None:
                execute_params.setdefault("plain_english", summary)
        elif card.action == "integration.review_plan":
            from core.governance.operator_user_boundary import canonical_hash
            execute_params["plan_digest"] = card.state_fields["plan_digest"]
            execute_params["review_digest"] = canonical_hash(card.state_fields)
        elif card.action == "write_soul_note":
            return {"note": execute_params.get("note", "")}
        elif card.action == "edit_soul_section":
            return {
                "target_name": execute_params.get("target_name", ""),
                "new_body": execute_params.get("new_body", ""),
                "rationale": execute_params.get("rationale", ""),
            }
        return execute_params

    def _action_requires_s7_authorization(self, action: str, params: dict | None) -> bool:
        try:
            from core.evolution.want_pursuit_bridge import TERMINAL_PROPOSAL_ACTION

            if action == TERMINAL_PROPOSAL_ACTION:
                return False
        except Exception:
            pass
        try:
            from core.governance import operator_user_boundary as s7

            work_class = s7.derive_work_class(action=action, params=params or {})
            return work_class in s7.GUARDED_WORK_CLASSES
        except Exception:
            return True

    def _s7_card_precondition_fresh(self, card: CardRecord) -> bool:
        if card.state_hash == "empty":
            return True
        params = dict(card.params or {})
        if card.action in ("write_soul_note", "edit_soul_section") and params.get(
            "_proposal_id"
        ) is not None:
            dream = getattr(self, "dream", None)
            if dream is None or not hasattr(dream, "proposal_fingerprint"):
                return False
            try:
                params["_proposal_fingerprint"] = dream.proposal_fingerprint(
                    int(params["_proposal_id"])
                )
            except Exception:
                return False
        current = _drop_volatile(_fingerprint_for_action(
            card.action, params, card_store=getattr(self, "card_store", None),
        ))
        return compute_state_hash(current) == card.state_hash

    def _mark_s7_bridge_proposal_applied(self, card: CardRecord) -> None:
        """Link a successful S7 soul write back to its originating proposal."""

        if card.action not in ("write_soul_note", "edit_soul_section"):
            return
        params = dict(card.params or {})
        prop_id = params.get("_proposal_id")
        if prop_id is None:
            return
        dream = getattr(self, "dream", None)
        if dream is None or not hasattr(dream, "mark_applied"):
            return
        try:
            ok, msg = dream.mark_applied(
                int(prop_id),
                source="s7_ceremony_bridge",
            )
            if not ok:
                logger.warning(
                    "S7 bridge could not mark proposal %s applied after card %s: %s",
                    prop_id,
                    getattr(card, "request_id", "?"),
                    msg,
                )
        except Exception:
            logger.warning(
                "S7 bridge proposal link-back failed for card %s",
                getattr(card, "request_id", "?"),
                exc_info=True,
            )

    def _card_requires_s7_authorization(self, card: CardRecord) -> bool:
        return self._action_requires_s7_authorization(card.action, card.params)

    def _handle_terminal_want_approval(self, card: CardRecord) -> PipelineResult | None:
        from core.evolution.want_pursuit_bridge import (
            TERMINAL_PROPOSAL_ACTION,
            record_terminal_approval_satisfaction,
        )

        if card.action != TERMINAL_PROPOSAL_ACTION:
            return None

        want_id = record_terminal_approval_satisfaction(self.wants, card)
        if want_id:
            out = "Owner confirmed this terminal want proposal."
            try:
                card = self.card_store.mark_done(
                    card.request_id,
                    output=out,
                    completed_action_summary=out,
                )
            except CardStoreError as e:
                logger.warning(
                    "card %s already terminal at terminal-want satisfaction (%s); "
                    "outcome recorded to audit only",
                    card.request_id,
                    e,
                )
            self.audit_log.record_outcome(
                _resolve_audit_request_id(card),
                outcome="want_satisfied_owner_confirmed",
                notes=f"want_id={want_id}",
            )
            if self.renderer:
                self.renderer.send_resolution(card)
            return PipelineResult(
                status=PipelineStatus.EXECUTED,
                message=out,
                card=card,
                execution_success=True,
                execution_output=out,
                execution_error=None,
            )

        err = (
            "Terminal want proposal approval could not record "
            "owner-confirmed satisfaction."
        )
        try:
            card = self.card_store.mark_failed(card.request_id, error=err)
        except CardStoreError as e:
            logger.warning(
                "card %s already terminal at terminal-want failure (%s); "
                "outcome recorded to audit only",
                card.request_id,
                e,
            )
        self.audit_log.record_outcome(
            _resolve_audit_request_id(card),
            outcome="approved_and_failed",
            notes=err[:400],
        )
        if self.renderer:
            self.renderer.send_resolution(card)
        return PipelineResult(
            status=PipelineStatus.EXECUTED,
            message=err,
            card=card,
            execution_success=False,
            execution_output="",
            execution_error=err,
        )

    def _refuse_card_without_lineage(self, card: CardRecord, *, approving_user_id: str) -> PipelineResult:
        """Refuse an approved wondering probe card that has no lineage root (R5b).

        Not an S7 decision: the owner's approval arrived (recorded), and the
        card is refused because executing it would mint an identity that joins
        no probe. The receipt says exactly that."""
        reason = (f"{LINEAGE_REFUSAL_PREFIX} wondering probe card has no lineage root; "
                  "refusing to mint one at approval")
        try:
            blocked = self.card_store.block(card.request_id, reason, approving_user_id=approving_user_id,
                                            via="lineage")
        except CardStoreError as e:
            logger.warning("card %s could not enter blocked state (%s)", card.request_id, e)
            blocked = self.card_store.get(card.request_id) or card
        if self.renderer:
            try:
                self.renderer.send_resolution(blocked)
            except Exception:
                logger.warning("lineage refusal notice failed for card %s (the refusal stands)",
                               getattr(blocked, "request_id", "?"), exc_info=True)
        return PipelineResult(status=PipelineStatus.BLOCKED, message=reason, card=blocked)

    def _block_s7_card(
        self,
        card: CardRecord,
        *,
        reason: str,
        approving_user_id: Optional[str] = None,
    ) -> PipelineResult:
        # `approving_user_id` is passed only where the owner's reply is
        # what brought us here. It defaults to None so a receipt never
        # claims an approval that did not arrive.
        try:
            blocked = self.card_store.block(
                card.request_id, reason, approving_user_id=approving_user_id
            )
        except CardStoreError as e:
            logger.warning(
                "card %s could not enter S7 blocked state (%s)",
                card.request_id,
                e,
            )
            blocked = self.card_store.get(card.request_id) or card
        # 2026-08-30: an S7 block is a terminal outcome the owner is
        # waiting on. Every other terminal transition notifies; this one
        # silently did not, so a "Yes" could be answered with nothing.
        # Never gates the result — a transport failure must not turn a
        # block into an exception.
        if self.renderer:
            try:
                self.renderer.send_resolution(blocked)
            except Exception:
                logger.warning(
                    "S7 block resolution notice failed for card %s "
                    "(the block itself stands)",
                    getattr(blocked, "request_id", "?"),
                    exc_info=True,
                )
        return PipelineResult(
            status=PipelineStatus.BLOCKED,
            message=reason,
            card=blocked,
        )

    def _fail_s7_approval_seam(
        self,
        card: CardRecord,
        *,
        seam: str,
        error: Exception,
    ) -> PipelineResult:
        exception_type = type(error).__name__
        detail = f"{_S7_APPROVAL_SEAM_BROKEN}:{exception_type}"
        logger.error(
            "S7 approval seam broken for card %s at %s (%s)",
            card.request_id,
            seam,
            exception_type,
            exc_info=True,
        )
        try:
            failed = self.card_store.mark_s7_seam_failed(
                card.request_id,
                reason_code=_S7_APPROVAL_SEAM_BROKEN,
                exception_type=exception_type,
            )
        except Exception:
            logger.error(
                "S7 approval seam failure state could not be persisted for card %s",
                card.request_id,
                exc_info=True,
            )
            failed = card
        return PipelineResult(
            status=PipelineStatus.ERROR,
            message=_S7_APPROVAL_SEAM_BROKEN,
            card=failed,
            execution_success=False,
            execution_output="",
            execution_error=detail,
        )

    # -------------------------------------------------------------- #
    #  Intent handlers                                                #
    # -------------------------------------------------------------- #

    def _on_approve(
        self,
        card: CardRecord,
        cls: Any,
        user_id: str,
        *,
        pre_execute_hook: Optional[Callable[..., Any]] = None,
        s7_artifact_id: Optional[str] = None,
        pre_execute_block_reason: str = "pre-execution gate blocked",
    ) -> PipelineResult:
        if card.action=="source.consume_metered" and card.params.get("operation")=="frontier_investigate":
            return PipelineResult(status=PipelineStatus.REFUSED_INVALID,card=card,
                message="Use the private cockpit frontier review. No consultation was sent.")
        # A wondering PROBE card's identity is minted where its probe/card
        # lineage begins (R5). One without it is refused here rather than given
        # a root minted at approval (R5b): the execution would join no probe.
        # Scoped to the probe card's action: other cards (e.g. a terminal-want
        # proposal) may also carry wondering_id and are not probe executions.
        if (card.action in _CARD_LINK_KEYS_BY_ACTION
                and (card.params or {}).get("wondering_id") is not None
                and not getattr(card, "execution_root_id", None)):
            return self._refuse_card_without_lineage(card, approving_user_id=user_id)
        s7_required = self._card_requires_s7_authorization(card)
        if s7_required and pre_execute_hook is None:
            return self._block_s7_card(
                card,
                reason="missing S7 execution authorization for guarded card",
                approving_user_id=user_id,
            )
        if s7_required and not s7_artifact_id:
            return self._block_s7_card(
                card,
                reason="missing S7 authorization artifact for guarded card",
            )
        # Re-check state hash against current world
        current = _drop_volatile(_fingerprint_for_action(card.action, card.params, card_store=self.card_store))
        if s7_required:
            if card.state_hash != "empty":
                now_hash = compute_state_hash(current)
                if now_hash != card.state_hash:
                    expired = self.card_store.expire(
                        card.request_id,
                        f"state hash changed: was {card.state_hash}, now {now_hash}",
                    )
                    if self.renderer:
                        self.renderer.send_resolution(expired)
                    return PipelineResult(
                        status=PipelineStatus.REFUSED_AUDIT,
                        message="Card expired — state changed since creation. Re-ask to run a fresh audit.",
                        card=expired,
                    )
        else:
            try:
                approved_or_expired = self.card_store.approve(
                    card.request_id,
                    user_id=user_id,
                    via=cls.source,
                    notes=cls.reasoning,
                    current_state_fields=current,
                    s7_authorized=False,
                )
            except CardStoreError as e:
                return self._block_s7_card(card, reason=str(e))
            card = approved_or_expired

        if card.status == CardStatus.EXPIRED.value:
            if self.renderer:
                self.renderer.send_resolution(card)
            return PipelineResult(
                status=PipelineStatus.REFUSED_AUDIT,
                message="Card expired — state changed since creation. Re-ask to run a fresh audit.",
                card=card,
            )

        terminal_want_result = self._handle_terminal_want_approval(card)
        if terminal_want_result is not None:
            return terminal_want_result

        # A-core #8: will-I check before card-approved execution.
        will_refuse = self._will_i_check(
            card.action, card.params,
            post_approval=True,
            audit_req_id=card.audit_request_id,
            card=card,
        )
        if will_refuse is not None:
            return will_refuse

        if s7_required:
            assert pre_execute_hook is not None
            preflight_ok, preflight_err = _preflight_s7_expected_post_mutation_hash(
                card.action,
                self._execution_params_for_card(card),
            )
            if not preflight_ok:
                return self._block_s7_card(card, reason=preflight_err)

            def _mark_running_after_s7_verification(grant: Any) -> CardRecord:
                latest = _drop_volatile(_fingerprint_for_action(card.action, card.params, card_store=self.card_store))
                return self.card_store.approve_and_mark_running(
                    card.request_id,
                    user_id=user_id,
                    via=cls.source,
                    notes=cls.reasoning,
                    current_state_fields=latest,
                    s7_artifact_id=s7_artifact_id,
                    s7_execution_grant=grant,
                    s7_execution_params=self._execution_params_for_card(card),
                )

            try:
                pre_execute_result = pre_execute_hook(_mark_running_after_s7_verification)
            except S7CardTransitionRefused:
                return self._block_s7_card(card, reason=pre_execute_block_reason)
            except Exception as exc:
                return self._fail_s7_approval_seam(
                    card,
                    seam="pre_execute_hook",
                    error=exc,
                )
            if isinstance(pre_execute_result, tuple):
                execution_grant = pre_execute_result[0]
                transitioned_card = pre_execute_result[1] if len(pre_execute_result) > 1 else None
            else:
                execution_grant = None
                transitioned_card = None
            if not isinstance(transitioned_card, CardRecord):
                return self._block_s7_card(card, reason="S7 transition did not return a running card")
            from core.governance import operator_user_boundary as s7

            try:
                pre_execute_ok = s7.execution_grant_authorizes_card_transition(
                    execution_grant,
                    request_id=card.request_id,
                    action=card.action,
                    params=self._execution_params_for_card(card),
                    artifact_id=s7_artifact_id,
                )
            except Exception as exc:
                return self._fail_s7_approval_seam(
                    transitioned_card,
                    seam="grant_authorization_check",
                    error=exc,
                )
            if not pre_execute_ok:
                failed_card = transitioned_card if isinstance(transitioned_card, CardRecord) else card
                return self._block_s7_card(failed_card, reason=pre_execute_block_reason)
            card = transitioned_card
            if card.status == CardStatus.EXPIRED.value:
                if self.renderer:
                    self.renderer.send_resolution(card)
                return PipelineResult(
                    status=PipelineStatus.REFUSED_AUDIT,
                    message="Card expired — state changed since creation. Re-ask to run a fresh audit.",
                    card=card,
                )
            if not self._s7_card_precondition_fresh(card):
                return self._block_s7_card(
                    card,
                    reason="stale S7 precondition after authorization consume",
                )
        else:
            # Mark running, execute, mark done/failed.
            # tier=0 here means "run immediately" — the card already served
            # as the approval step, so we don't want the tier system to
            # re-queue the action for a second approval.
            #
            # 02-B1: if `mark_running` itself raises CardStoreError the card
            # has already moved to a terminal state between the will-I check
            # above and here (concurrent deny, manual expiry, second
            # approval path). Treat that as "card already resolved" and
            # return the current state rather than crashing with an
            # unhandled CardStoreError up to the caller.
            try:
                card = self.card_store.mark_running(card.request_id)
            except CardStoreError as e:
                logger.warning(
                    "card %s already terminal at mark_running (%s); "
                    "skipping execution", card.request_id, e,
                )
                fresh = self.card_store.get(card.request_id) or card
                return PipelineResult(
                    status=PipelineStatus.REFUSED_AUDIT,
                    message="Card was already resolved before execution could start.",
                    card=fresh,
                )
        # Enrich params for actions whose handlers need the surrounding
        # card metadata (request_id / reason / proposed summary). The
        # default _execute_action contract passes only card.action +
        # card.params, which loses metadata that lives on the card
        # row itself. capability.acquire's handler stores
        # card_request_id, reason, and plain_english into the
        # acquisition queue for the audit trail — without enrichment
        # those queue fields would be NULL on real-card approvals.
        # (Step 4b post-review fix.)
        execute_params = self._execution_params_for_card(card)
        # S7 keeps binding the full execute_params (s7_authorization_params
        # below); only the primitive's argument set drops card links (R5b).
        engine_execute_params = _primitive_params_for_card(card.action, execute_params)
        # The orchestrator and draft poller can create cards directly, without
        # a judge verdict. Only the winning S7 transition writes this audit.
        outcome_id = _resolve_audit_request_id(card)
        if card.action in CARD_ACTIONS and not card.audit_request_id:
            outcome_id = self.audit_log.record(
                action=card.action, params=dict(card.params, card_request_id=card.request_id),
                classification=card, injection_matches=None, verdict=None,
                action_root_id=card.execution_root_id,
            )
        try:
            from core.actions.workspace_host import owner_execution_scope
            with owner_execution_scope(card.action, execute_params), review_card_source(self.card_store):
                result = self.action_engine._execute_action(
                    card.action, engine_execute_params,
                    f"card:{card.request_id}", tier=0,
                    **_root_kwargs(
                        self.action_engine,
                        getattr(card, "execution_root_id", None) or _new_root_id(),
                    ),
                    s7_execution_grant=execution_grant if s7_required else None,
                    s7_authorization_params=execute_params if s7_required else None,
                )
            ok = bool(getattr(result, "success", False))
            out = str(getattr(result, "output", "") or "")
            err = str(getattr(result, "error", "") or "")
            # The exit code an executed process actually returned, or None (R2).
            _exit_code = getattr(result, "returncode", None)
            if ok and s7_required:
                post_ok, post_err = _verify_s7_expected_post_mutation_hash(execute_params)
                if not post_ok:
                    ok = False
                    err = post_err
        except Exception as e:
            ok = False
            out = ""
            err = f"execution exception: {e!r}"
            _exit_code = None

        # 02-B1: mark_done / mark_failed can raise CardStoreError if the
        # card was terminally resolved by a racing path (will-I deny,
        # second approver). Log and continue — the outcome is still
        # written to audit_log; the card state just reflects whichever
        # path terminated first.
        if ok:
            try:
                # Keep the typed acquisition receipt through the terminal
                # transition. Human-facing text is never parsed for authority.
                receipt = result.output if card.action == "capability.acquire" else out
                card = self.card_store.mark_done(card.request_id, output=receipt)
            except CardStoreError as e:
                logger.warning(
                    "card %s already terminal at mark_done (%s); "
                    "outcome recorded to audit only", card.request_id, e,
                )
            self.audit_log.record_outcome(
                outcome_id,
                outcome="approved_and_ran",
                notes=out[:400],
            )
        else:
            try:
                card = self.card_store.mark_failed(card.request_id, error=err)
            except CardStoreError as e:
                logger.warning(
                    "card %s already terminal at mark_failed (%s); "
                    "outcome recorded to audit only", card.request_id, e,
                )
            self.audit_log.record_outcome(
                outcome_id,
                outcome="approved_and_failed",
                notes=err[:400],
            )

            # 2026-05-02 fix: record to consequence_memory so future
            # planner cycles can retrieve the failure pattern via
            # token-overlap and avoid re-proposing the same command.
            # The equivalent block in `_on_deny` records CARD_REJECTED;
            # this path was structurally missing the equivalent learning
            # signal for approve-then-failed. Without it, an action
            # approved-then-failed (e.g. `apt install <nonexistent-
            # package>`) had NO learnable signal, so Maez's planner
            # re-surfaced the same proposal cycle after cycle. Surfaced
            # by drift-report investigation: 95 historical run_shell
            # failures, dominated by repeated openrgb install attempts
            # that had no consequence_memory trail. Silent on failure
            # to keep card resolution robust.
            try:
                from core import consequence_memory as _cm
                _action = getattr(card, "action", "unknown")
                _params = getattr(card, "params", {}) or {}
                _cmd = _params.get("cmd") if isinstance(_params, dict) else ""
                _context = (
                    f"action={_action} cmd={_cmd!r}"
                    if _cmd else f"action={_action}"
                )
                _cm.record_event(
                    kind=_cm.CLASS_TOOL_FAILURE,
                    context=_context[:400],
                    # 400-char outcome to match audit_log's truncation
                    # (line ~1006 above) — same kind of "what went
                    # wrong" string, same length budget.
                    outcome=(err or "")[:400],
                    feedback="",  # open for future enrichment
                    surface="decision_pipeline",
                    tags=[_action] + (
                        [_cmd.strip().split()[0]]
                        if _cmd and _cmd.strip().split() else []
                    ),
                    extra={"request_id": card.request_id},
                )
            except Exception as _cm_exc:
                logger.warning(
                    "consequence_memory record_event failed on card %s "
                    "(approved_and_failed path) — pattern won't be "
                    "available for future planner avoidance: %s",
                    card.request_id, _cm_exc,
                )

        # If this card was attached to a wondering, fill the deferred probe
        # with real output and return the wondering to active state. Failure
        # here must never break card resolution.
        try:
            wid = (card.params or {}).get("wondering_id") if card.params else None
            if wid:
                from core.wonderings import (
                    get_store as _w_store, validate_learning,
                    LEARNING_SYNTH_BLOCKED,
                )
                # No second LLM synthesis in the pipeline — store the raw
                # outcome as the learning if it can be evidence-tied;
                # otherwise the synthesis-blocked sentinel. The next daemon
                # cycle can propose a follow-up probe.
                # Only a code the process actually returned; None when no
                # process ran or none returned a code (R2). Never derived from ok.
                rc = _exit_code if isinstance(_exit_code, int) and not isinstance(_exit_code, bool) else None
                candidate = (out or err or "").strip().splitlines()
                candidate = candidate[0].strip()[:200] if candidate else ""
                tied = bool(candidate) and validate_learning(
                    candidate, out, err, rc,
                )
                learning = candidate if tied else LEARNING_SYNTH_BLOCKED
                _w_store().unblock_from_card(
                    int(wid), stdout=out, stderr=err, rc=rc,
                    learning=learning, evidence_tied=tied,
                    # R5: the result belongs to the probe row with this card's root.
                    execution_root_id=getattr(card, "execution_root_id", None) or None,
                )
        except Exception as _e:
            import logging
            logging.getLogger("maez.wonderings").debug(
                "unblock_from_card on approval failed: %s", _e,
            )

        if self.renderer:
            self.renderer.send_resolution(card)

        return PipelineResult(
            status=PipelineStatus.EXECUTED,
            message=(out[:500] if ok else err[:500]),
            card=card,
            execution_success=ok,
            execution_output=out,
            execution_error=err if not ok else None,
        )

    def _on_deny(self, card: CardRecord, cls: Any, user_id: str) -> PipelineResult:
        card = self.card_store.deny(
            card.request_id,
            user_id=user_id,
            via=cls.source,
            notes=cls.reasoning,
        )
        self.audit_log.record_outcome(
            _resolve_audit_request_id(card),
            outcome=_owner_rejection_outcome(),
            notes=cls.reasoning or "",
        )
        # Card rejection is a real residue event — Maez proposed
        # something and the user declined. Functional state, not
        # performance; feeds into the next turn's tone. Silent on
        # failure. See core/inner_residue.py.
        try:
            from core import inner_residue as _residue
            _residue.record(
                kind="card_rejected",
                context={"action": getattr(card, "action", None),
                         "request_id": card.request_id},
            )
        except Exception:
            pass

        # Also record to consequence_memory so future planner calls
        # can retrieve similar past rejections via token-overlap and
        # avoid re-proposing the same pattern. inner_residue is
        # transient (30-min half-life); consequence_memory persists.
        # The two complement rather than duplicate.
        # 02-M1: wrap consequence_memory recording with explicit logging
        # on failure. Previously the outer try/except swallowed every
        # exception silently, so a card rejection that failed to reach
        # consequence_memory would re-surface on the next planner cycle
        # as a proposal Maez never learned was already rejected.
        try:
            from core import consequence_memory as _cm
            _action = getattr(card, "action", "unknown")
            _params = getattr(card, "params", {}) or {}
            _cmd = _params.get("cmd") if isinstance(_params, dict) else ""
            _context = f"action={_action} cmd={_cmd!r}" if _cmd else f"action={_action}"
            _consequence_id = _cm.record_event(
                kind=_cm.CLASS_CARD_REJECTED,
                context=_context[:400],
                outcome=cls.reasoning[:300] if cls.reasoning else "denied",
                feedback="",  # open for future enrichment
                surface="decision_pipeline",
                tags=[_action] + ([_cmd.strip().split()[0]]
                                    if _cmd and _cmd.strip().split()
                                    else []),
                extra={"request_id": card.request_id},
            )
            if (
                strict_env_flag("MAEZ_SCAR_TISSUE")
                and callable(self.scar_hook)
                and _consequence_id is not None
            ):
                try:
                    from core.learning.scar_tissue import ScarEvent

                    self.scar_hook(
                        event=ScarEvent(
                            scar_class="card_rejected",
                            surface="decision_pipeline",
                            context=_context[:400],
                            correction=(
                                cls.reasoning[:300]
                                if cls.reasoning else "denied"
                            ),
                            receipt_refs=[f"card:{card.request_id}"],
                            dedup_key=f"card:{card.request_id}",
                        ),
                        consequence_id=int(_consequence_id),
                    )
                except Exception as _scar_exc:
                    logger.debug(
                        "scar hook skipped for card %s: %s",
                        card.request_id,
                        _scar_exc,
                    )
        except Exception as _cm_exc:
            logger.warning(
                "consequence_memory record_event failed on card %s: %s — "
                "rejection not persisted; planner may re-propose this action",
                card.request_id, _cm_exc,
            )

        # D20 Stage-5 — when an integration.review_plan card is
        # denied, propagate the denial to the plans store so
        # `list_pending_review` no longer surfaces it. Without
        # this hook the plan would stay at status='draft' forever:
        # the next hourly poll would skip it (existing plan), and
        # the cockpit's pending-review filter would lie.
        if getattr(card, "action", None) == "integration.review_plan":
            try:
                from core.infra.capability_integration_plans import (
                    IntegrationPlanStore,
                )
                plan_id = (
                    (getattr(card, "params", {}) or {}).get("plan_id")
                )
                if plan_id:
                    _store = IntegrationPlanStore()
                    _existing = next(
                        (p for p in _store.list_all()
                         if p["plan_id"] == plan_id),
                        None,
                    )
                    if _existing and _existing["plan_status"] == "draft":
                        _store.upsert(
                            queue_id=_existing["queue_id"],
                            capability_id=_existing["capability_id"],
                            plan_status="plan_rejected",
                            plan_json=_existing["plan_json"],
                        )
            except Exception as _plan_exc:
                logger.debug(
                    "integration_plans deny-propagation failed for "
                    "card %s: %s",
                    card.request_id, _plan_exc,
                )

        if self.renderer:
            self.renderer.send_resolution(card)
        return PipelineResult(
            status=PipelineStatus.REFUSED_AUDIT,
            message="Card denied.",
            card=card,
        )

    def _on_defer(self, card: CardRecord, cls: Any, user_id: str) -> PipelineResult:
        card = self.card_store.defer(
            card.request_id,
            remind_at=cls.remind_at,
            reason=cls.defer_reason,
            user_id=user_id,
        )
        if self.renderer:
            self.renderer.send_resolution(card)
        return PipelineResult(
            status=PipelineStatus.PENDING_APPROVAL,
            message="Deferred.",
            card=card,
        )

    def _on_re_explain(self, card: CardRecord) -> PipelineResult:
        if self.renderer and hasattr(self.renderer, "present"):
            self.renderer.present(card)
        return PipelineResult(
            status=PipelineStatus.PENDING_APPROVAL,
            message="Re-presented card.",
            card=card,
        )

    def _on_modify(self, card: CardRecord, cls: Any, user_id: str) -> PipelineResult:
        """For MODIFY, we deny the current card and require Maez to
        propose a new one via a new handle_action call. This module
        doesn't mutate the card params — the Jarvis loop picks up the
        modification_request and re-runs the pipeline."""
        card = self.card_store.deny(
            card.request_id,
            user_id=user_id,
            via=cls.source,
            notes=f"modify requested: {cls.modification_request}",
        )
        if self.renderer:
            self.renderer.send_resolution(card)
        return PipelineResult(
            status=PipelineStatus.REFUSED_AUDIT,
            message=(
                f"Old card denied; please re-propose with the modification: "
                f"{cls.modification_request!r}"
            ),
            card=card,
        )

    # -------------------------------------------------------------- #
    #  Reminder loop                                                  #
    # -------------------------------------------------------------- #

    def tick_reminders(self, now: Optional[float] = None) -> list[CardRecord]:
        """Called from the daemon loop. Re-presents any deferred cards
        whose remind_at has arrived. Returns the list of re-presented
        cards."""
        due = self.card_store.find_due_reminders(now=now)
        re_presented: list[CardRecord] = []
        for card in due:
            try:
                card = self.card_store.re_open(card.request_id)
            except CardStoreError:
                continue
            if self.renderer and hasattr(self.renderer, "re_present"):
                new_msg_id = self.renderer.re_present(card)
                if new_msg_id:
                    self.card_store.attach_channel_message(card.request_id, str(new_msg_id))
            re_presented.append(card)
        return re_presented


# ------------------------------------------------------------------ #
#  Self-test — stubs action engine + audit                             #
# ------------------------------------------------------------------ #

if __name__ == "__main__":
    import tempfile
    from dataclasses import dataclass as _dc

    print("=== decision_pipeline self-test ===\n")

    # --- fake action engine ---
    @_dc
    class _FakeResult:
        success: bool
        output: str = ""
        error: str = ""

    class _FakeEngine:
        def __init__(self):
            self.calls = []
        def _execute_action(
            self,
            action,
            params,
            reason,
            tier=2,
            s7_authorized=False,
            s7_execution_grant=None,
            action_id="",
            s7_authorization_params=None,
        ):
            del s7_authorized, s7_execution_grant, action_id, s7_authorization_params
            self.calls.append({"action": action, "params": params, "tier": tier})
            if "fail" in str(params.get("cmd", "")):
                return _FakeResult(False, "", "simulated failure")
            return _FakeResult(True, f"ran {action} ok", "")

    # --- fake audit (monkey-patch) ---
    fake_verdict_decision = {"value": "APPROVE_WITH_CARD"}  # mutated per test

    def fake_audit_action(**kwargs):
        dec_str = fake_verdict_decision["value"]
        dec = {
            "APPROVE": Decision.APPROVE,
            "APPROVE_WITH_CARD": Decision.APPROVE_WITH_CARD,
            "ESCALATE": Decision.ESCALATE,
            "DENY": Decision.DENY,
        }[dec_str]
        return AuditVerdict(
            decision=dec,
            confidence=0.9,
            reasoning=f"fake audit verdict: {dec_str}",
            concerns=["fake concern"],
            mitigations=[],
            summary="fake summary",
            answers={"q1_intent": "test"},
            nonce="deadbeef",
            latency_ms=42,
        )

    # --- fake renderer ---
    class _FakeRenderer:
        def __init__(self):
            self.presented = []
            self.repstd = []
            self.resolutions = []
            self._n = 0
        def present(self, card):
            self._n += 1
            self.presented.append(card.request_id)
            return f"msg_{self._n}"
        def re_present(self, card):
            self._n += 1
            self.repstd.append(card.request_id)
            return f"msg_{self._n}"
        def send_resolution(self, card):
            self.resolutions.append((card.request_id, card.status))

    # --- fixtures ---
    with tempfile.TemporaryDirectory() as td:
        cards_db = Path(td) / "cards.db"
        audit_db = Path(td) / "audit.db"
        card_store = PendingCardStore(cards_db)
        audit_log = AuditLog(audit_db)
        renderer = _FakeRenderer()
        engine = _FakeEngine()

        pipe = DecisionPipeline(
            action_engine=engine,
            card_store=card_store,
            audit_log=audit_log,
            renderer=renderer,
        )

        passed = failed = 0

        import sys as _sys
        _saved_audit = _sys.modules[__name__].audit_action
        _sys.modules[__name__].audit_action = fake_audit_action
        try:
            # Case 1: APPROVE_WITH_CARD → card created, NOT executed
            fake_verdict_decision["value"] = "APPROVE_WITH_CARD"
            r = pipe.handle_action(
                action="run_shell",
                params={"cmd": "sudo apt install cowsay"},
                reason="fun",
                user_id="rohit",
                chat_id="chat_1",
            )
            ok = r.status == PipelineStatus.PENDING_APPROVAL and r.card is not None
            ok = ok and len(engine.calls) == 0  # no execution yet
            ok = ok and r.card.channel_message_id == "msg_1"
            mark = "✓" if ok else "✗"
            print(f"  {mark} [Lane 2 creates card, no exec] status={r.status.value}")
            if ok: passed += 1
            else: failed += 1
            card_1_id = r.card.request_id

            # Case 2: APPROVE (Lane 0 action) → executes inline
            fake_verdict_decision["value"] = "APPROVE"
            r = pipe.handle_action(
                action="read_file",
                params={"path": "/etc/hostname"},
                reason="check",
                user_id="rohit",
            )
            ok = r.status == PipelineStatus.EXECUTED and len(engine.calls) == 1
            mark = "✓" if ok else "✗"
            print(f"  {mark} [Lane 0 executes inline] status={r.status.value}")
            if ok: passed += 1
            else: failed += 1

            # Case 3: DENY → refusal
            fake_verdict_decision["value"] = "DENY"
            r = pipe.handle_action(
                action="run_shell",
                params={"cmd": "rm -rf /"},
                reason="chaos",
                user_id="rohit",
            )
            ok = r.status == PipelineStatus.REFUSED_AUDIT and r.card is None
            mark = "✓" if ok else "✗"
            print(f"  {mark} [DENY refuses] status={r.status.value}")
            if ok: passed += 1
            else: failed += 1

            # Case 4: approve card 1 via reply → executes
            fake_verdict_decision["value"] = "APPROVE_WITH_CARD"
            r = pipe.handle_reply(
                text="go ahead",
                user_id="rohit",
                chat_id="chat_1",
            )
            ok = r is not None and r.status == PipelineStatus.EXECUTED and r.execution_success
            ok = ok and len(engine.calls) == 2  # one more exec from approval
            mark = "✓" if ok else "✗"
            print(f"  {mark} [approve-by-text → execute] status={r.status.value if r else None}")
            if ok: passed += 1
            else: failed += 1

            # Case 5: create another card, deny it
            r = pipe.handle_action(
                action="run_shell",
                params={"cmd": "sudo apt install htop"},
                reason="monitor",
                user_id="rohit",
                chat_id="chat_1",
            )
            card_2_id = r.card.request_id
            r2 = pipe.handle_reply(text="cancel that", user_id="rohit", chat_id="chat_1")
            ok = r2 is not None and r2.card.status == CardStatus.DENIED.value
            mark = "✓" if ok else "✗"
            print(f"  {mark} [deny-by-text] final_status={r2.card.status if r2 else None}")
            if ok: passed += 1
            else: failed += 1

            # Case 6: create, defer with duration, tick reminders
            r = pipe.handle_action(
                action="run_shell",
                params={"cmd": "sudo apt install neovim"},
                reason="editor",
                user_id="rohit",
                chat_id="chat_1",
            )
            card_3_id = r.card.request_id
            r2 = pipe.handle_reply(text="wait 5 min", user_id="rohit", chat_id="chat_1")
            ok = r2 is not None and r2.card.status == CardStatus.DEFERRED.value
            ok = ok and r2.card.remind_at is not None
            mark = "✓" if ok else "✗"
            print(f"  {mark} [defer 5min] status={r2.card.status if r2 else None}")
            if ok: passed += 1
            else: failed += 1

            # Tick reminders in the "future" → card re-presented
            future = time.time() + 301
            due = pipe.tick_reminders(now=future)
            ok = len(due) == 1 and due[0].request_id == card_3_id
            ok = ok and due[0].status == CardStatus.OPEN.value
            mark = "✓" if ok else "✗"
            print(f"  {mark} [reminder fires, card re-opened] count={len(due)}")
            if ok: passed += 1
            else: failed += 1

            # Case 7: unrelated reply → returns None, card untouched
            r2 = pipe.handle_reply(text="what's the weather today", user_id="rohit", chat_id="chat_1")
            ok = r2 is None
            mark = "✓" if ok else "✗"
            print(f"  {mark} [unrelated reply → None] got={r2}")
            if ok: passed += 1
            else: failed += 1

            # Verify card_3 still OPEN after unrelated reply
            c3 = card_store.get(card_3_id)
            ok = c3.status == CardStatus.OPEN.value
            mark = "✓" if ok else "✗"
            print(f"  {mark} [card survives conversation drift] status={c3.status}")
            if ok: passed += 1
            else: failed += 1

            # Case 8: state hash stale → card expires on approval
            r = pipe.handle_action(
                action="write_any_file",
                params={"path": "/tmp/maez_test_file.txt", "content": "hello"},
                reason="note",
                user_id="rohit",
                chat_id="chat_1",
            )
            card_4_id = r.card.request_id
            # Touch the file so its mtime differs
            Path("/tmp/maez_test_file.txt").write_text("different")
            r2 = pipe.handle_reply(text="yes", user_id="rohit", chat_id="chat_1")
            c4 = card_store.get(card_4_id)
            ok = c4.status == CardStatus.EXPIRED.value
            mark = "✓" if ok else "✗"
            print(f"  {mark} [stale state → card expires on approve] status={c4.status}")
            if ok: passed += 1
            else: failed += 1
            Path("/tmp/maez_test_file.txt").unlink(missing_ok=True)

            # Case 9: ESCALATE → PENDING_DIALOG
            fake_verdict_decision["value"] = "ESCALATE"
            r = pipe.handle_action(
                action="run_shell",
                params={"cmd": "sudo rm -rf /var/log/something"},
                reason="cleanup",
                user_id="rohit",
                chat_id="chat_1",
            )
            ok = r.status == PipelineStatus.PENDING_DIALOG and r.card is not None
            mark = "✓" if ok else "✗"
            print(f"  {mark} [ESCALATE → PENDING_DIALOG] status={r.status.value}")
            if ok: passed += 1
            else: failed += 1
        finally:
            _sys.modules[__name__].audit_action = _saved_audit

        print(f"\n{passed} passed, {failed} failed")
        print(f"Engine calls: {len(engine.calls)}")
        print(f"Cards rendered: {len(renderer.presented)}")
        print(f"Cards re-presented: {len(renderer.repstd)}")
        print(f"Resolutions sent: {len(renderer.resolutions)}")
        print(f"Audit log total: {audit_log.stats()['total']}")
        print(f"Pending store total: {card_store.stats()['total']}")

    print("\n=== decision_pipeline self-test complete ===")
