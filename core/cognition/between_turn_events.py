# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Card resolutions that happened between cognition turns.

WHY (proven live, 2026-08-30, card 124 / request 1c598df6ca871a3bc3af7bf7)

    14:31  owner asks Maez to keep investigating the judge
    14:32:03  Maez proposes `run_shell` -> Lane 2 card created, pending
              (the turn's body packet correctly reported: authority
               pending, execution_started no, observation no)
    14:32:1x  owner says "Yes"
    14:32:19  S7 resolves the card to BLOCKED — no execution artifact
    ...       execution never starts, actions.log never advances

The originating turn told the truth about the moment it was composed.
What it could not know is the ending, because the ending happened after
it. The body packet covers what occurs WITHIN a turn; card resolution
occurs BETWEEN turns, so the terminal consequence reached no later
cognition at all. The consequence loop broke at the turn boundary.

WHAT THIS DOES

Reads the authoritative card store — `PendingCardStore`, the same rows
the resolver writes — and renders resolutions that landed since the last
turn as typed substrate body events. No new store, no second copy of the
truth, and no writes: this module only ever reads.

WHAT IT IS NOT

It is not Maez speaking, and it is not a memory. It is a substrate
record of something that happened to Maez's body while it was not
thinking. It states only what the card and resolver established, and
never infers motive or conclusion. Reading it grants no permission and
changes no card or authority state.
"""
from __future__ import annotations

import logging
import datetime as _dt
from dataclasses import dataclass
from typing import Any, Sequence

logger = logging.getLogger(__name__)

MAX_EVENTS = 6
MAX_OBSERVATION_CHARS = 500
MAX_REASON_CHARS = 240

_HEADER = "=== BETWEEN-TURN BODY EVENTS (substrate record) ==="
_FOOTER = "=== END BETWEEN-TURN BODY EVENTS ==="

# Terminal card states worth telling later cognition about. `open` and
# `deferred` are excluded: those are still pending and the current-turn
# packet already covers anything proposed this turn.
TERMINAL_STATUSES = ("done", "failed", "blocked", "denied", "expired")


@dataclass(frozen=True)
class BetweenTurnEvent:
    """One card resolution, as the card store recorded it."""

    request_id: str
    capability: str
    previous_state: str
    terminal_state: str
    authority_permitted: str      # "yes" | "no" | "not decided"
    execution_started: bool
    execution_completed: bool
    # Authoritative resolution time from the card record. Together with
    # request_id this makes a re-surfaced event identifiable as the SAME
    # event rather than a new one.
    resolved_at: str = ""
    observation: str = ""
    observation_returned: str = "no"   # "yes" | "limited" | "no"
    authority_reason: str = ""
    args_summary: str = ""
    owner_consent: str | None = None  # past decision about this card only


def _truncate(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _event_from_record(record: Any) -> BetweenTurnEvent | None:
    """Map one CardRecord to a typed event. Facts only."""
    status = str(getattr(record, "status", "") or "").lower()
    if status not in TERMINAL_STATUSES:
        return None
    capability = str(getattr(record, "action", "") or "?")
    params = getattr(record, "params", None)
    args = ""
    if isinstance(params, dict):
        args = _truncate(params.get("cmd") or params, MAX_REASON_CHARS)
    notes = _truncate(getattr(record, "resolution_notes", ""), MAX_REASON_CHARS)
    output = _truncate(getattr(record, "execution_output", ""), MAX_OBSERVATION_CHARS)
    error = _truncate(getattr(record, "execution_error", ""), MAX_REASON_CHARS)

    if status == "done":
        permitted, started, completed = "yes", True, True
        observation = output
        returned = "yes" if output else "no"
        reason = ""
    elif status == "failed":
        permitted, started, completed = "yes", True, False
        observation = ""
        returned = "limited" if error else "no"
        reason = error or notes
    elif status == "blocked":
        permitted, started, completed = "no", False, False
        observation, returned, reason = "", "no", notes
    elif status == "denied":
        permitted, started, completed = "no", False, False
        observation, returned = "", "no"
        reason = notes or "the owner declined this action"
    else:  # expired
        permitted, started, completed = "not decided", False, False
        observation, returned = "", "no"
        reason = notes or "the card expired before it was resolved"

    resolved_at = getattr(record, "resolved_at", None)
    if isinstance(resolved_at, (int, float)) and resolved_at:
        stamp = _dt.datetime.fromtimestamp(
            float(resolved_at), _dt.timezone.utc
        ).isoformat()
    else:
        stamp = str(resolved_at or "")
    # Lane 3 can block before classification, or deny on a dialogue cap.
    # A resolving actor alone is insufficient to attribute a decision.
    actor = getattr(record, "resolved_by_user_id", None)
    via = getattr(record, "resolved_via", None)
    consent = None
    dialog = (str(getattr(record, "lane", "")) == "3"
              or getattr(record, "audit_decision", None) == "ESCALATE")
    if actor and actor == getattr(record, "user_id", None) and not dialog:
        if status in {"denied", "done", "failed"} and via in {
            "button", "keyword", "reaction", "founder_webauthn_workspace_card",
            "founder_webauthn_capability_card",
        }:
            consent = "denied" if status == "denied" else "granted"
        elif status == "blocked" and via in {"s7", "lineage"}:
            consent = "granted"
    return BetweenTurnEvent(
        owner_consent=consent,
        request_id=str(getattr(record, "request_id", "") or "?"),
        capability=capability,
        previous_state="pending (awaiting the owner's decision)",
        terminal_state=status,
        resolved_at=stamp,
        authority_permitted=permitted,
        execution_started=started,
        execution_completed=completed,
        observation=observation,
        observation_returned=returned,
        authority_reason=reason,
        args_summary=args,
    )


def collect_events(
    store: Any,
    *,
    channel: str,
    chat_id: str,
    since_seconds: float,
    limit: int = MAX_EVENTS,
) -> list[BetweenTurnEvent]:
    """Read terminal card resolutions from the authoritative store.

    Read-only. Never raises: a failure here must not cost a reply.
    """
    try:
        records = store.recent_activity_for_chat(
            channel=channel,
            chat_id=str(chat_id),
            since_seconds=float(since_seconds),
            limit=int(limit) * 3,
        )
    except Exception:
        logger.debug("between_turn_events: card lookup failed", exc_info=True)
        return []
    events: list[BetweenTurnEvent] = []
    for record in records or ():
        try:
            event = _event_from_record(record)
        except Exception:
            logger.debug("between_turn_events: bad record skipped", exc_info=True)
            continue
        if event is not None:
            events.append(event)
    return events[-limit:]


def render_events_block(events: Sequence[BetweenTurnEvent]) -> str:
    """Render the late-bound block, or "" when nothing resolved."""
    if not events:
        return ""
    lines = [
        _HEADER,
        "Recent authority/body events available to this cognition. Each",
        "resolved outside a turn, after an action you had proposed. The",
        "substrate recorded them; they are not things you said and not",
        "memories you formed.",
        "",
        "The selection window is process-local, so the SAME event may",
        "appear again in a later turn — for example after a restart.",
        "Identify each by card_id and resolved_at: a repeat of an id you",
        "have already seen is the same single event being shown again,",
        "NOT a second block, denial or expiry.",
        "",
    ]
    for index, event in enumerate(events, start=1):
        lines.append(f"{index}. capability: {event.capability}")
        lines.append(f"   card_id: {event.request_id}")
        if event.resolved_at:
            lines.append(f"   resolved_at: {event.resolved_at}")
        if event.args_summary:
            lines.append(f"   arguments: {event.args_summary}")
        lines.append(f"   previous_state: {event.previous_state}")
        lines.append(f"   terminal_state: {event.terminal_state}")
        if event.owner_consent:
            lines.append(f"   owner_consent: {event.owner_consent} (this card only)")
        lines.append(
            f"   authority_permitted_execution: {event.authority_permitted}"
        )
        lines.append(
            f"   execution_started: {'yes' if event.execution_started else 'no'}"
        )
        lines.append(
            "   execution_completed: "
            f"{'yes' if event.execution_completed else 'no'}"
        )
        lines.append(f"   observation_returned: {event.observation_returned}")
        if event.observation_returned == "yes":
            lines.append(f"   observation: {event.observation}")
        if event.authority_reason:
            lines.append(f"   authority_reason: {event.authority_reason}")
        lines.append("")
    lines.append(
        "An action that was blocked or denied never ran and returned no "
        "observation — say so plainly rather than implying you looked. "
        "The owner agreeing to an action is not the same as authority "
        "permitting it to execute; where they differ, the reason above is "
        "the honest account."
    )
    lines.append(_FOOTER)
    return "\n".join(lines)


def events_receipt(events: Sequence[BetweenTurnEvent]) -> dict:
    """Content-light telemetry. No new store."""
    return {
        "event_count": len(events or ()),
        "resolved_at": [e.resolved_at for e in events or ()][:MAX_EVENTS],
        "terminal_states": ",".join(e.terminal_state for e in events or ()) or "none",
        "request_ids": [e.request_id for e in events or ()][:MAX_EVENTS],
        "executions_started": sum(1 for e in events or () if e.execution_started),
        "observations": sum(
            1 for e in events or () if e.observation_returned == "yes"
        ),
    }
