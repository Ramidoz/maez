# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Current-turn body evidence — the substrate's own record of what this
body attempted this turn, written for the synthesis call.

WHY THIS EXISTS (D1 witness, 2026-08-30 00:21 CDT, trace
3eb8a299d718b095b6a2e930):

The planner selected two real local capabilities. `lookup_proposal` was
refused by S7; `run_shell` created approval card 122. Both facts reached
the JARVIS transcript, and the transcript reached the *legacy* synthesis
message array (system part 4 of 5, 3708 chars).

The owner-facing reply was then produced by the FOCUSED path
(`final_reply_path=focused`) from a 2043-char working set whose only
source_type was `dialogue_anchor`. `focused_cognition._split_blocks`
scans for dispatcher markers (`[fresh evidence]`, `[memory evidence]`,
`[memory context]`); the JARVIS transcript header matches none of them,
so the entire body record was dropped on the floor. The model that
answered the owner had never seen it, and said:

    "I cannot perform any system-level observation... I am a large
     language model, and I do not have the capability to interact with
     your local machine."

That string is nowhere in this repository. It was not a guard, a filter,
or a tool result — it was a model reporting an absent self because the
substrate handed it no body state.

WHAT THIS MODULE IS

A bounded, structured, substrate-authored packet built from real action
results (`brain_loop` tool-call dicts). It is appended LATE — as the tail
of the final user message, immediately before generation — so it cannot
be buried under the ~142KB of memory/state material the D1 witness
measured.

WHAT THIS MODULE IS NOT

It states only what the substrate knows: which capability was attempted,
what the authority layer did, and whether an observation came back. It
never infers personality, intention, values, or conclusions, and it never
grants permission — reading that an action was refused changes no card
and no S7 state.

THE DISTINCTION IT CARRIES

`capability exists` and `authority permitted execution` are different
facts. Conflating them is what produced the D1 reply. A capability that
authority declined to run this turn still exists in this body, and the
packet says so in those words.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

logger = logging.getLogger(__name__)

# Owner-facing status vocabulary. `denied` and `refused` are kept
# distinct: `denied` is the allowlist/covenant gate declining the call
# shape, `refused` is an authority layer (S7) declining execution of a
# real, allowed capability.
STATUS_EXECUTED = "executed"
STATUS_PENDING = "pending"
STATUS_DENIED = "denied"
STATUS_REFUSED = "refused"
STATUS_ERROR = "error"
# 2026-08-30. `error` used to mean both "authority stopped it" and "it
# ran and broke". Those are different body states and now have
# different names.
STATUS_RUNTIME_ERROR = "runtime_error"
STATUS_INPUT_ERROR = "input_error"
STATUS_SUPPRESSED = "suppressed_duplicate"
STATUS_UNAVAILABLE = "route_unavailable"
STATUS_UNCONFIRMED = "unconfirmed"

_VALID_STATUSES = (
    STATUS_EXECUTED,
    STATUS_PENDING,
    STATUS_DENIED,
    STATUS_REFUSED,
    STATUS_ERROR,
    STATUS_RUNTIME_ERROR,
    STATUS_INPUT_ERROR,
)

# Substrate-authored constants emitted by the action/authority layers.
# Matching these is deterministic string identity against text this
# codebase wrote — NOT semantic inference about the model's intent.
#   core/actions/action_engine.py:634   — direct typed-action S7 gate
#   core/decision/decision_pipeline.py:596 — guarded inline execution gate
_S7_AUTHORITY_MARKER = "S7 authorization required"
#   core/brain/brain_loop.py:2951 — approval card created, nothing ran
_CARD_MARKER = "CARD_CREATED"

from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

_MAX_ACTIONS = 8
# The observation IS the planner's percept, not a smaller view of it.
# Until 2026-08-31 this was an independent 700-char bound applied on top
# of an already-bounded 500-char summary, so the voice that wrote the
# reply received ~425 characters of a window the planner had read at
# ~1,433 — one action result perceived at two different apertures, with
# only the planner's stated honestly. Reusing the shared planner budget
# keeps a defensive bound (nothing unbounded reaches the packet) while
# guaranteeing the percept arrives byte-identical.
_MAX_OBSERVATION_CHARS = PLANNER_EVIDENCE_BUDGET
_MAX_REASON_CHARS = 300
_MAX_ARGS_CHARS = 220

_HEADER = "=== CURRENT-TURN BODY STATE (substrate record) ==="
_FOOTER = "=== END CURRENT-TURN BODY STATE ==="


@dataclass(frozen=True)
class BodyEvent:
    """One capability attempt, as the substrate observed it."""

    capability: str
    status: str
    args_summary: str = ""
    authority_reason: str = ""
    observation: str = ""
    # Typed state from the producing organ. `authority_permitted` is
    # None when the producer did not say (legacy 4-tuple results).
    authority_permitted: bool | None = None
    execution_started: bool | None = False
    execution_completed: bool | None = False
    failure_phase: str = ""
    failure_reason: str = ""

    @property
    def observation_returned(self) -> str:
        """"yes" | "limited" | "no".

        `limited` is the state the 2026-08-30 read_file case had no name
        for: the capability ran and produced no usable content, but the
        attempt itself established something. An unsuccessful action can
        still be evidence.
        """
        if self.observation.strip():
            return "yes"
        if self.execution_started and self.failure_reason:
            return "limited"
        return "no"


def _truncate(value: str, limit: int) -> str:
    """Marked truncation (2026-08-30 aperture repair): a bounded view of
    evidence must say it is bounded, with counts, so a reader can
    distinguish "this is everything" from "a slice was taken"."""
    from core.infra.bounded_text import bounded

    return bounded((value or "").strip(), limit)


def _classify(raw_status: str, detail: str) -> tuple[str, str]:
    """Return (status, authority_reason) for one tool-call dict.

    `detail` is the substrate's own error/output text. Authority refusal
    is detected by the constant the authority layer emits, so a call the
    trace schema labels `error` is reported as `refused` when S7 is the
    reason it did not run — the D1 `lookup_proposal` case.
    """
    status = (raw_status or "").strip().lower()
    text = detail or ""

    # Older planner versions used a four-tuple for a route selection miss.
    # Its "denied" trace status was assigned before any authority decision.
    if status in ("denied", "error") and text.startswith("REFUSED_BEFORE_EXECUTION:"):
        return STATUS_UNAVAILABLE, _truncate(text, _MAX_REASON_CHARS)
    if status in ("ok", STATUS_EXECUTED):
        return STATUS_EXECUTED, ""  # observations are not control markers
    if text.startswith((_S7_AUTHORITY_MARKER, "ERROR: " + _S7_AUTHORITY_MARKER)):
        return STATUS_REFUSED, _truncate(text, _MAX_REASON_CHARS)
    if status == "pending" or text.startswith(_CARD_MARKER):
        return (
            STATUS_PENDING,
            "approval card created; awaiting the owner's decision",
        )
    if status == "denied":
        return STATUS_DENIED, _truncate(text, _MAX_REASON_CHARS)
    if status in _VALID_STATUSES and status != STATUS_ERROR:
        return status, _truncate(text, _MAX_REASON_CHARS)
    return STATUS_UNCONFIRMED, _truncate(text, _MAX_REASON_CHARS)


def events_from_tool_calls(tool_calls: Iterable[Any] | None) -> list[BodyEvent]:
    """Build events from `brain_loop` tool-call dicts. Never raises."""
    events: list[BodyEvent] = []
    for call in tool_calls or ():
        if not isinstance(call, dict):
            continue
        try:
            name = str(call.get("name") or "").strip()
            if not name:
                # Not a tool-call dict. Inventing a "?" capability here
                # would fabricate a body event out of malformed input.
                continue
            raw_status = str(call.get("status") or "")
            error_summary = str(call.get("error_summary") or "")
            output_summary = str(call.get("output_summary") or "")
            detail = error_summary or output_summary
            typed = call.get("exec_state")
            if isinstance(typed, dict) and typed:
                event = _event_from_typed_state(
                    name, typed, call, output_summary, detail
                )
            else:
                # Legacy 4-tuple result: no typed state was produced, so
                # fall back to deterministic recognition of the strings
                # this codebase writes. Retained deliberately for older
                # producers; new results carry `exec_state`.
                status, reason = _classify(raw_status, detail)
                gate = status in (STATUS_DENIED, STATUS_REFUSED, STATUS_PENDING)
                unknown = status == STATUS_UNCONFIRMED
                event = BodyEvent(
                    capability=name,
                    status=status,
                    args_summary=_truncate(
                        str(call.get("args_summary") or ""), _MAX_ARGS_CHARS
                    ),
                    authority_reason=reason if gate else "",
                    failure_phase="selection" if status == STATUS_UNAVAILABLE else "",
                    failure_reason="" if gate else reason,
                    observation=(
                        _truncate(output_summary, _MAX_OBSERVATION_CHARS)
                        if status == STATUS_EXECUTED
                        else ""
                    ),
                    authority_permitted=(
                        False if status in (STATUS_REFUSED, STATUS_DENIED)
                        else True if status == STATUS_EXECUTED
                        else None
                    ),
                    execution_started=None if unknown else status in (STATUS_EXECUTED, STATUS_RUNTIME_ERROR),
                    execution_completed=None if unknown else status == STATUS_EXECUTED,
                )
            events.append(event)
        except Exception:
            logger.debug("body_evidence: skipped malformed tool call", exc_info=True)
    return events[:_MAX_ACTIONS]


_TYPED_STATUS = {
    "success": STATUS_EXECUTED,
    "runtime_error": STATUS_RUNTIME_ERROR,
    "input_error": STATUS_INPUT_ERROR,
    "authority_refused": STATUS_REFUSED,
    "route_unavailable": STATUS_UNAVAILABLE,
    "blocked": "blocked",
    "declined": "declined",
    "dispatch_error": STATUS_UNCONFIRMED,
    "unconfirmed": STATUS_UNCONFIRMED,
    "pending": STATUS_PENDING,
    # A request the substrate suppressed before dispatch. It never
    # executed, so it is not evidence of anything having happened — but
    # it IS evidence that cognition tried, which is why it must not be
    # silently dropped from the packet.
    "duplicate_suppressed": STATUS_SUPPRESSED,
}


def _event_from_typed_state(
    name: str, typed: dict, call: dict, output_summary: str, detail: str
) -> BodyEvent:
    """Build an event from the producing organ's own account.

    Nothing is inferred here: authority, execution and failure phase are
    read from what ActionEngine recorded at the moment each boundary was
    crossed. No exception-string parsing, and never elapsed time.
    """
    decision = str(typed.get("authority_decision") or "")
    result_status = str(typed.get("result_status") or "")
    started = typed.get("execution_started")
    completed = typed.get("execution_completed")
    if type(started) is not bool or result_status == "dispatch_error":
        started = None
    if type(completed) is not bool or result_status == "dispatch_error":
        completed = None
    status = _TYPED_STATUS.get(result_status, STATUS_UNCONFIRMED)
    # A successful output is not a failure diagnostic. Copying it here
    # would also repeat untrusted page text outside its evidence envelope.
    failure_reason = _truncate(
        str(typed.get("failure_reason") or (detail if status != STATUS_EXECUTED else "")), _MAX_REASON_CHARS
    )
    if status == STATUS_EXECUTED and not (started and completed and decision == "permitted"):
        status = STATUS_UNCONFIRMED
    if status == STATUS_UNCONFIRMED:
        completed = None
    permitted: bool | None
    if decision == "permitted":
        permitted = True
    elif decision == "refused":
        permitted = False
    else:
        permitted = None
    observation = ""
    if status == STATUS_EXECUTED and output_summary:
        from core.infra.bounded_text import bounded

        # Trailing whitespace counts toward the next document offset.
        text = output_summary if name in ("fetch_url", "read_file", "self_inspect") else output_summary.strip()
        observation = bounded(text, _MAX_OBSERVATION_CHARS)
    if name == "runtime_observe" and observation:
        from core.learning import information_flow
        observation = information_flow.reply_evidence_label(name, typed, observation) + observation
    return BodyEvent(
        capability=name,
        status=status,
        args_summary=_truncate(
            str(call.get("args_summary") or ""), _MAX_ARGS_CHARS
        ),
        authority_reason=(
            failure_reason
            if str(typed.get("failure_phase") or "") == "authority"
            else (
                "approval card created; awaiting the owner's decision"
                if status == STATUS_PENDING
                else ""
            )
        ),
        observation=observation,
        authority_permitted=permitted,
        execution_started=started,
        execution_completed=completed,
        failure_phase=str(typed.get("failure_phase") or ""),
        failure_reason=failure_reason,
    )


def _render_event(index: int, event: BodyEvent) -> list[str]:
    lines = [f"{index}. capability: {event.capability}"]
    if event.args_summary:
        lines.append(f"   arguments: {event.args_summary}")
    exists = "unknown" if event.status in (STATUS_UNAVAILABLE, STATUS_UNCONFIRMED) else "yes"
    lines.append(f"   capability_exists_in_this_body: {exists}")
    if event.authority_permitted is True:
        lines.append("   authority_permitted_execution: yes")
    elif event.authority_permitted is False:
        lines.append("   authority_permitted_execution: no")
    elif event.status == STATUS_PENDING:
        lines.append("   authority_permitted_execution: not yet decided")
    else:
        lines.append("   authority_permitted_execution: unknown")
    truth = {True: "yes", False: "no", None: "unknown"}
    lines.append(f"   execution_started: {truth[event.execution_started]}")
    lines.append(f"   execution_completed_successfully: {truth[event.execution_completed]}")
    lines.append(f"   status: {event.status}")
    if event.authority_reason:
        lines.append(f"   authority_reason: {event.authority_reason}")
    if event.failure_reason and event.failure_phase != "authority":
        lines.append(f"   failure: {event.failure_reason}")
    returned = event.observation_returned
    lines.append(f"   observation_returned: {returned}")
    if returned == "yes":
        from core.routing.web_containment import render_tool_text

        view = render_tool_text(event.capability, event.observation, path="body_evidence")
        lines.append(f"   observation: {view}")
    elif returned == "limited":
        lines.append(
            "   evidence: the attempt itself is the evidence — see "
            "`failure` above for what the capability established before "
            "it stopped."
        )
    return lines


def build_body_evidence_block(
    tool_calls: Iterable[Any] | None = None,
    *,
    events: Sequence[BodyEvent] | None = None,
) -> str:
    """Return the late-bound body-state block, or "" when this turn
    attempted no capability.

    The empty return is load-bearing: an ordinary conversational turn
    where the planner returned DONE must keep its existing prompt shape
    exactly, so nothing is appended.
    """
    try:
        resolved = (
            list(events)
            if events is not None
            else events_from_tool_calls(tool_calls)
        )
    except Exception:
        logger.debug("body_evidence: build failed", exc_info=True)
        return ""
    if not resolved:
        return ""

    any_observation = any(
        event.observation_returned == "yes" for event in resolved
    )
    any_limited = any(
        event.observation_returned == "limited" for event in resolved
    )

    lines = [
        _HEADER,
        "Written by the substrate from this turn's actual action results.",
        "It is not memory, and it is not a claim you made.",
        "",
        "Two separate facts — never merge them:",
        "  capability_exists_in_this_body — the action is real and wired",
        "    into this body.",
        "  authority_permitted_execution — whether the authority layer let",
        "    it run THIS turn.",
        "A capability that authority declined this turn still exists.",
        "",
        f"capabilities attempted this turn: {len(resolved)}",
        "",
    ]
    for index, event in enumerate(resolved, start=1):
        lines.extend(_render_event(index, event))
        lines.append("")

    if any_observation:
        lines.append(
            "At least one action executed and returned content. Anything "
            "you report as observed must come from an `observation:` line "
            "above; everything else you say is inference, and must be "
            "worded as inference."
        )
    elif any_limited:
        lines.append(
            "No action returned usable content, but at least one action "
            "DID run — see `execution_started: yes`. An unsuccessful "
            "action is still evidence: what it established before it "
            "stopped is on its `failure:` line, and you may report that "
            "as something you observed. Do not say nothing happened."
        )
    elif all(event.execution_started is False for event in resolved):
        lines.append("No action executed among the listed tool requests.")
    else:
        lines.append("No usable tool observation. Unconfirmed effects remain unknown.")
    lines.append(
        "Only `executed` confirms tool success. A route_unavailable result "
        "precedes dispatch and has no authority verdict. The listed tools "
        "marked present exist in this body and were attempted this turn. "
        "These results cannot establish whether a separate EXPERIENCE "
        "directive ran or whether anything was saved."
    )
    lines.append(_FOOTER)
    return "\n".join(lines)


def body_evidence_receipt(block: str, events: Sequence[BodyEvent]) -> dict:
    """Local telemetry payload. No store, no Langfuse dependency."""
    return {
        "present": bool(block),
        "block_chars": len(block or ""),
        "event_count": len(events or ()),
        "statuses": ",".join(event.status for event in events or ()) or "none",
        "observations": sum(
            1 for event in events or () if event.observation_returned == "yes"
        ),
        "limited_evidence": sum(
            1 for event in events or ()
            if event.observation_returned == "limited"
        ),
        "executions_started": sum(
            1 for event in events or () if event.execution_started
        ),
    }


def log_body_evidence(
    *,
    surface: str,
    path: str,
    block: str,
    events: Sequence[BodyEvent],
    position: str,
    tail_chars: int,
) -> None:
    """Emit the local trace the D1 witness needed and did not have:
    what body packet reached synthesis, how big it was, where it sat,
    and how much material followed it."""
    receipt = body_evidence_receipt(block, events)
    receipt.update(
        {
            "surface": surface,
            "path": path,
            "position": position,
            "chars_after_block": tail_chars,
        }
    )
    logger.info("body_evidence_packet %s", json.dumps(receipt, sort_keys=True))
