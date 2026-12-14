# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Opt-in, process-only metadata from the existing Telegram pending slot."""
from __future__ import annotations

from collections import OrderedDict, deque
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
import threading
import time

from core.actions.execution_identity import current_turn_root, new_root_id
from core.learning.effect_frontier import EffectFrontier, valid_root

MAX_TURNS = 32
MAX_ROWS = 64
VIEW_ROWS = 6
_ACTIVE = ContextVar("authenticated_attention_observer", default=None)


@dataclass
class Turn:
    root: str
    session: str
    arrived_from: str | None
    previous_frontier: dict | None
    frontier: EffectFrontier | None


class ArrivalCustody:
    """A synchronous observer. Only the adapter supplies raw-message authentication."""

    def __init__(self, authenticate, still_bound, *, arrivals=False, frontier=False, feedback=False):
        self._authenticate = authenticate
        self._still_bound = still_bound
        self._arrivals = arrivals is True
        self._frontier = frontier is True
        self._feedback = feedback is True
        self._stamp = object()
        self._lock = threading.Lock()
        self._active = OrderedDict()
        self._closed = OrderedDict()
        self._rows = deque(maxlen=MAX_ROWS)

    def _authorized(self, event):
        if not (self._arrivals or self._frontier):
            return False
        try:
            raw = getattr(event, "raw_message", None)
            return (getattr(event, "attention_single_message", None) is True
                    and raw is not None and type(getattr(raw, "text", None)) is str
                    and raw.text == getattr(event, "text", None)
                    and self._still_bound() and self._authenticate(raw) is True)
        except Exception:
            return False

    def _row(self, kind, owner_root, **facts):
        self._rows.append({"kind": kind, "competing_with_turn_root": owner_root,
                           "observed_monotonic_ns": time.monotonic_ns(), **facts})

    def _arrival(self, event):
        tagged = getattr(event, "_maez_attention_arrival", None)
        if type(tagged) is tuple and len(tagged) == 3 and tagged[0] is self._stamp:
            return tagged[1], tagged[2]
        return None, None

    def _turn(self, event):
        tagged = getattr(event, "_maez_attention_turn", None)
        if type(tagged) is tuple and len(tagged) == 2 and tagged[0] is self._stamp:
            return tagged[1]
        return None

    def _remember(self, index, session, value):
        index[session] = value
        index.move_to_end(session)
        if len(index) > MAX_TURNS:
            index.popitem(last=False)

    def __call__(self, kind, session, event, **facts):
        if kind == "turn_closed":
            # Retire an existing handle even when binding or raw proof has failed.
            with self._lock:
                self._on_turn_closed(session, event, **facts)
            return
        if not self._authorized(event):
            return
        handler = getattr(self, "_on_" + kind, None)
        if handler is not None:
            with self._lock:
                handler(session, event, **facts)

    def _on_arrived(self, session, event, **_):
        active = self._active.get(session)
        if not self._arrivals or active is None or self._arrival(event)[0] is not None:
            return
        occurrence = new_root_id()
        event._maez_attention_arrival = (self._stamp, occurrence, active.root)
        self._row("arrival", active.root, occurrence=occurrence,
                  standing="observed_before_pending_change", content="not_retained")

    def _on_pending_changed(self, session, event, occupant=None, holder=None, **_):
        incoming, active_root = self._arrival(event)
        if incoming is None:
            return
        previous, previous_root = (self._arrival(occupant) if self._authorized(occupant)
                                   else (None, None))
        if holder is event and occupant is not event and previous is not None:
            self._row("disposition", previous_root, occurrence=previous, by_occurrence=incoming,
                      standing="displaced_before_start", content="not_retained")
        elif holder is not None and holder is occupant and previous is not None:
            self._row("disposition", active_root, occurrence=incoming, into_occurrence=previous,
                      standing="merged_into_pending", content="not_retained")
        elif holder is not event:
            self._row("disposition", active_root, occurrence=incoming, standing="unknown",
                      content="not_retained")

    def _on_turn_started(self, session, event, **_):
        root = current_turn_root()
        if not valid_root(root):
            return
        occurrence, active_root = self._arrival(event)
        previous = self._closed.pop(session, None)
        turn = Turn(root, session, active_root, previous,
                    EffectFrontier(root, self._still_bound) if self._frontier else None)
        event._maez_attention_turn = (self._stamp, turn)
        self._remember(self._active, session, turn)
        if occurrence is not None:
            self._row("disposition", active_root, occurrence=occurrence,
                      standing="dispatched_to_handler", turn_root=root)
            del event._maez_attention_arrival

    def _on_reply_suppressed(self, session, event, **_):
        turn = self._active.get(session)
        if (self._arrivals and turn is not None and turn is self._turn(event)
                and turn.root == current_turn_root()):
            self._row("disposition", turn.root, standing="adapter_suppressed_reply",
                      content="not_retained")

    def _on_turn_closed(self, session, event, handler="not_returned",
                        delivery_attempted=None, delivery_succeeded=None, **_):
        turn = self._turn(event)
        if turn is None or turn.session != session or turn.root != current_turn_root():
            return
        tracked = self._active.get(session) is turn
        if turn.frontier is not None:
            turn.frontier.seal()
        if tracked:
            del self._active[session]
        del event._maez_attention_turn
        if not tracked or not self._authorized(event):
            return
        if turn.frontier is not None:
            self._remember(self._closed, session, turn.frontier.view())
        if self._arrivals:
            # The adapter witnessed its own attempt/result. Remote reading and
            # external body-effect completion remain outside the surface.
            self._row("turn_boundary", turn.root,
                      handler=handler if handler in ("returned", "raised", "cancelled", "not_returned")
                      else "unknown",
                      adapter_reported_delivery_success=(delivery_succeeded
                                                         if type(delivery_succeeded) is bool else "unknown"),
                      adapter_reported_attempt=(delivery_attempted
                                                if type(delivery_attempted) is bool else "unknown"))

    def _on_pending_cleared(self, session, event, **_):
        self._pending_gap(event, "adapter_cleared_pending")

    def _on_pending_taken(self, session, event, **_):
        self._pending_gap(event, "taken_by_external_consumer")

    def _pending_gap(self, event, standing):
        occurrence, active_root = self._arrival(event)
        if occurrence is not None:
            self._row("disposition", active_root, occurrence=occurrence, standing=standing,
                      content="not_retained")

    @contextmanager
    def bind(self, event):
        turn = self._turn(event) if self._authorized(event) else None
        if turn is None or turn.root != current_turn_root():
            yield None
            return
        with self._lock:
            if self._active.get(turn.session) is not turn:
                turn = None
        if turn is None:
            yield None
            return
        try:
            from core.routing.brain_gateway import with_turn_observer
            gateway = (with_turn_observer(turn.root, turn.frontier.note_gateway)
                       if turn.frontier is not None else nullcontext())
        except Exception:
            # An unavailable observer must not block the ordinary handler.
            gateway = nullcontext()
        token = _ACTIVE.set((self, turn))
        try:
            with gateway:
                yield turn.frontier
        finally:
            _ACTIVE.reset(token)

    def _view(self, turn):
        if not self._feedback or not self._still_bound() or turn.root != current_turn_root():
            return None
        with self._lock:
            if self._active.get(turn.session) is not turn:
                return None
            relevant = [row for row in self._rows if row["competing_with_turn_root"]
                        in (turn.root, turn.arrived_from)]
            if not relevant and turn.previous_frontier is None:
                return None
            return {"origin": "authenticated_telegram_adapter_and_inbound_reporters",
                    "arrivals": [dict(row) for row in relevant[-VIEW_ROWS:]],
                    "retained_rows_not_shown": max(0, len(relevant) - VIEW_ROWS),
                    "eviction_coverage": "unknown_for_this_turn",
                    "previous_frontier": turn.previous_frontier,
                    "coverage": "process_only_partial_no_evidence_for_unobserved_events",
                    "eligibility": "unknown", "replay": "not_authorized_here"}


def feedback_view():
    """Process-only snapshot for the currently bound authenticated owner turn."""
    bound = _ACTIVE.get()
    return bound[0]._view(bound[1]) if bound is not None else None
