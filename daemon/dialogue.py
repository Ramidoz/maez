"""One content-free arrival per inbound turn, including short-circuited turns.

The surface captures physical metadata before planning. The executor inherits
the context, so synthesis can consume it after reading the prior sensory state.
No torch import, bus construction, or surface identity in the observation.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import sys
import time

logger = logging.getLogger(__name__)
_pending: ContextVar[list[tuple[float, int, bool]] | None] = ContextVar(
    "dialogue_arrival", default=None
)


def _submit(arrival):
    # A cold daemon has no listener. Never load the plastic stack from ingress.
    bus = sys.modules.get("core.plastic.event_bus")
    if bus is not None:
        try:
            ts, size, media = arrival
            bus.enqueue_dialogue(arrival_mono=ts, char_len=size, has_media=media)
        except Exception:
            logger.debug("Dialogue observation unavailable")


def _consume(pending):
    # Shared with copy_current_context_callable. One atomic pop also covers
    # cancellation racing an executor; an empty scope vetoes synthetic events.
    try:
        arrival = pending.pop()
    except IndexError:
        return
    _submit(arrival)


@contextmanager
def inbound_dialogue(*, char_len: int, has_media: bool = False, internal: bool = False):
    pending = [] if internal else [(time.monotonic(), char_len, has_media)]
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
        _submit((arrival_mono, char_len, has_media))
