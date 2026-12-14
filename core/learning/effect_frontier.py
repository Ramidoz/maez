# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Per-turn, process-only observations from the effect owner and gateway."""
from __future__ import annotations

import re
import threading

MAX_CALLS = 8
MAX_GATEWAY = 16
_ROOT = re.compile(r"[a-f0-9]{32}")
_AUTHORITY = ("permitted", "refused", "pending")
_REJECTED_BEFORE_DISPATCH = ("input_error", "authority_refused", "pending", "duplicate_suppressed")
_RESULTS = _REJECTED_BEFORE_DISPATCH + ("success", "runtime_error", "dispatch_error")
_NOT_DISPATCHED = {("permitted", "input_error"), ("refused", "authority_refused"),
                   ("pending", "pending"), ("unknown", "duplicate_suppressed")}
_ENTERED_WITHOUT_COMPLETION = {("permitted", "runtime_error"), ("refused", "authority_refused")}
_REPLY = ("reply_returned", "quiet_returned", "empty_fallback", "raised")


def valid_root(root):
    return type(root) is str and _ROOT.fullmatch(root) is not None


def call_standing(call):
    """The typed primitive result is an owner report, never external settlement."""
    state = call.get("exec_state") if isinstance(call, dict) else None
    row = {"execution_root_id": None, "authority": "unknown", "result": "unknown",
           "standing": "untyped_unknown"}
    if type(state) is not dict:
        return row
    root = state.get("execution_root_id")
    authority, result = state.get("authority_decision"), state.get("result_status")
    started, completed = state.get("execution_started"), state.get("execution_completed")
    row.update(execution_root_id=root if valid_root(root) else None,
               authority=authority if type(authority) is str and authority in _AUTHORITY else "unknown",
               result=result if type(result) is str and result in _RESULTS else "unknown",
               standing="unknown")
    if not valid_root(root):
        return row
    pair = (row["authority"], row["result"])
    if (started is False and completed is False and type(authority) is str
            and authority == pair[0] and pair in _NOT_DISPATCHED):
        row["standing"] = "reported_not_dispatched"
    elif started is True and completed is True and pair == ("permitted", "success"):
        row["standing"] = "primitive_returned_success"
    elif started is True and completed is False and pair in _ENTERED_WITHOUT_COMPLETION:
        row["standing"] = "dispatched_completion_unknown"
    return row


def settle_effects(tool_calls):
    if type(tool_calls) not in (list, tuple):
        return {"standing": "not_reported", "calls": [], "calls_not_shown": 0}
    rows = [call_standing(call) for call in tool_calls[:MAX_CALLS]]
    omitted = len(tool_calls) - len(rows)
    standings = {row["standing"] for row in rows}
    roots = [row["execution_root_id"] for row in rows if row["execution_root_id"] is not None]
    if omitted or len(roots) != len(set(roots)):
        standing = "uncertain"
    elif not rows:
        standing = "no_tool_calls_reported"
    elif standings <= {"reported_not_dispatched"}:
        standing = "none_dispatched_reported"
    elif standings <= {"reported_not_dispatched", "primitive_returned_success"}:
        standing = "primitive_returns_reported"
    else:
        standing = "uncertain"
    return {"standing": standing, "calls": rows, "calls_not_shown": omitted}


class EffectFrontier:
    """Only an authenticated, explicitly opted-in turn owns this object."""

    def __init__(self, turn_root, still_bound):
        if not valid_root(turn_root):
            raise ValueError("attention turn root unbound")
        self.turn_root = turn_root
        self._still_bound = still_bound
        self._lock = threading.Lock()
        self._sealed = False
        self._planner = None
        self._reply = None
        self._gateway = []
        self._dropped = 0

    def active(self):
        return not self._sealed and self._still_bound()

    def _bound(self):
        from core.actions.execution_identity import current_turn_root
        return current_turn_root() == self.turn_root and self.active()

    def report_planner(self, tool_calls, *, failed=False):
        if self._bound():
            with self._lock:
                if not self._sealed:
                    self._planner = (settle_effects(None) | {"standing": "unknown_planner_raised"}
                                     if failed else settle_effects(tool_calls))

    def report_reply(self, closed):
        if self._bound():
            with self._lock:
                if not self._sealed:
                    self._reply = closed if closed in _REPLY else "unknown"

    def note_gateway(self, kind, turn_root, facts):
        if turn_root != self.turn_root or not self.active():
            return
        if kind not in ("call_ended", "submit_raised", "requested_preemption",
                        "preemption_requested_against"):
            return
        with self._lock:
            if self._sealed:
                return
            if len(self._gateway) == MAX_GATEWAY:
                self._dropped = min(self._dropped + 1, 2**31 - 1)
                return
            # Only the admitted root and enumerated facts; no prompt, reply or peer identity.
            self._gateway.append((kind, facts.get("preempted") is True,
                                  facts.get("preempt_timeout") is True))

    def seal(self):
        with self._lock:
            self._sealed = True

    def view(self):
        with self._lock:
            ended = [row for row in self._gateway if row[0] == "call_ended"]
            planner = self._planner or settle_effects(None)
            return {
                "turn_root": self.turn_root,
                "origin": "unified_inbound_and_brain_gateway",
                "planner_effects": planner | {"calls": [dict(row) for row in planner["calls"]]},
                "reply_stage": {"closed": self._reply or "not_reported", "effects": "not_reported"},
                "backend": {
                    "standing": "client_observations_only" if self._gateway else "not_reported",
                    "calls_ended": len(ended),
                    "preempted_submits": sum(row[1] for row in ended),
                    "client_close_timeouts": sum(row[2] for row in ended),
                    "raised_submits": sum(row[0] == "submit_raised" for row in self._gateway),
                    "preemption_requests": sum(row[0] == "requested_preemption" for row in self._gateway),
                    "preemptions_requested_against": sum(
                        row[0] == "preemption_requested_against" for row in self._gateway),
                    "events_not_kept": self._dropped,
                    "server_generation_stopped": "unknown",
                    "hardware_released": "unknown",
                },
                "all_turn_effects_settled": "unknown",
                "replay_of_earlier_effects": "not_authorized_here",
                "continuation_eligibility": "unknown",
                "process_restart": "unavailable",
            }
