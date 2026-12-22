"""One content-free arrival per inbound turn, including short-circuited turns.

The surface captures physical metadata before planning. The executor inherits
the context, so synthesis can consume it after reading the prior sensory state.
No torch import, bus construction, or surface identity in the observation.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import itertools
import logging
import sys
import threading
import time

logger = logging.getLogger(__name__)
_pending: ContextVar[list[tuple[int | None, float, int, bool]] | None] = ContextVar(
    "dialogue_arrival", default=None
)
_arrival_seq = itertools.count(1)
_in_flight: dict[int, float] = {}
_in_flight_lock = threading.Lock()


def pending_arrivals() -> tuple[tuple[int, float], ...]:
    """``(arrival_id, arrival_mono)`` of inbound turns still being prepared in any thread."""
    with _in_flight_lock:
        return tuple(_in_flight.items())


def pending_arrival_times() -> tuple[float, ...]:
    """Monotonic arrival times of inbound turns still being prepared in any thread."""
    with _in_flight_lock:
        return tuple(_in_flight.values())


def _mark_lost(bus, ts: float, arrival_id: int | None) -> None:
    try:
        live = bus.peek_live_event_bus()
        if live is not None and hasattr(live, "note_arrival_lost"):
            live.note_arrival_lost(ts, arrival_id=arrival_id)
    except Exception:
        logger.debug("Dialogue gap recording unavailable")


def _submit(arrival):
    # A cold daemon has no listener. Never load the plastic stack from ingress.
    bus = sys.modules.get("core.plastic.event_bus")
    if bus is not None:
        aid, ts, size, media = arrival
        try:
            bus.enqueue_dialogue(arrival_mono=ts, char_len=size, has_media=media, arrival_id=aid)
        except Exception:
            logger.debug("Dialogue observation unavailable")
            _mark_lost(bus, ts, aid)


def _consume(pending):
    # Shared with copy_current_context_callable. One atomic pop also covers
    # cancellation racing an executor; an empty scope vetoes synthetic events.
    # Only the successful pop claimant removes the in-flight entry so parent
    # cancellation never hides an arrival whose submission is still in progress.
    try:
        arrival = pending.pop()
    except IndexError:
        return
    aid = arrival[0]
    try:
        _submit(arrival)
    finally:
        if aid is not None:
            with _in_flight_lock:
                _in_flight.pop(aid, None)


@contextmanager
def inbound_dialogue(*, char_len: int, has_media: bool = False, internal: bool = False):
    if internal:
        pending = []
    else:
        valid = (
            type(char_len) is int
            and char_len >= 0
            and type(has_media) is bool
            and bool(char_len or has_media)
        )
        ts = time.monotonic()
        aid = next(_arrival_seq) if valid else None
        pending = [(aid, ts, char_len, has_media)]
        if aid is not None:
            with _in_flight_lock:
                _in_flight[aid] = ts
    token = _pending.set(pending)
    try:
        yield
    finally:
        _pending.reset(token)
        _consume(pending)  # Intercepted before final synthesis.


def after_chat_snapshot(*, source, arrival_mono, char_len, has_media):
    pending = _pending.get()
    if pending is not None:
        _consume(pending)
    elif source in {"telegram_surface", "cockpit", "UI", "web", "voice"}:
        # Direct conversational calls without a surface context. Unknown and
        # internal producers are not evidence of a new inbound interaction.
        _submit((None, arrival_mono, char_len, has_media))
