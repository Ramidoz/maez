# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Keep one surface adapter connected for as long as the daemon runs.

The vendored adapter was written for a gateway whose supervisor restarts it:
after ten failed polling reconnects (about seven minutes) it marks itself
fatal-but-retryable and stops. Maez had no such supervisor, so on 2026-12-17
a network outage longer than that left Telegram dead until the daemon was
restarted by hand. A first ``connect()`` that failed had the same ending.

This is that supervisor. It owns exactly three decisions:

* a connect that fails or raises is tried again, with a bounded backoff;
* an adapter that reports a RETRYABLE fatal error is disconnected and
  replaced by a freshly built one;
* a NON-retryable fatal error (another process polling the same bot, a held
  token lock) ends supervision with a clear log line. Retrying those would
  mean fighting the other poller forever.

A fresh adapter is built for every attempt rather than reconnecting the old
object: its reconnect counters, tasks and half-open HTTP clients belong to a
connection that is gone.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

BACKOFF_MIN_SECONDS = 5.0
BACKOFF_MAX_SECONDS = 60.0
POLL_SECONDS = 1.0
_HEARTBEAT_SECONDS = 60.0


async def _disconnect_quietly(adapter: Any) -> None:
    try:
        await adapter.disconnect()
    except Exception as exc:
        logger.warning("surface adapter disconnect failed (ignored): %s", exc)


def _fatal(adapter: Any) -> str:
    return f"{getattr(adapter, 'fatal_error_code', None)}: {getattr(adapter, 'fatal_error_message', None)}"


async def supervise_surface_adapter(
    *,
    build: Callable[[], Any],
    is_running: Callable[[], bool],
    on_built: Optional[Callable[[Any], None]] = None,
    on_connected: Optional[Callable[[Any], None]] = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> str:
    """Run until the daemon stops or the adapter refuses to be retried.

    Returns ``"stopped"`` when ``is_running()`` went false, or
    ``"non_retryable"`` when the adapter reported an error that must not be
    retried. Timing comes from the module constants, read at call time.
    """
    backoff_min, backoff_max, poll = BACKOFF_MIN_SECONDS, BACKOFF_MAX_SECONDS, POLL_SECONDS

    async def pause(seconds: float) -> None:
        """Sleep in short slices so shutdown never waits out a whole backoff."""
        remaining = seconds
        while remaining > 0 and is_running():
            step = min(poll, remaining)
            await sleep(step)
            remaining -= step

    wait, failures = backoff_min, 0
    while is_running():
        adapter = build()
        if on_built is not None:
            on_built(adapter)
        try:
            connected = bool(await adapter.connect())
            problem = "connect() returned False"
        except Exception as exc:
            connected, problem = False, f"connect() raised {exc.__class__.__name__}: {exc}"

        if connected:
            if failures:
                logger.info("surface adapter connected after %d failed attempt(s)", failures)
            wait, failures = backoff_min, 0
            if on_connected is not None:
                on_connected(adapter)
            alive = 0.0
            while is_running() and not adapter.has_fatal_error:
                await sleep(poll)
                alive += poll
                if alive % _HEARTBEAT_SECONDS < poll:
                    logger.info("surface v2 heartbeat: %dm uptime", int(alive // _HEARTBEAT_SECONDS))
            if not is_running():
                await _disconnect_quietly(adapter)
                return "stopped"
            problem = f"adapter reported a fatal error ({_fatal(adapter)})"

        retryable = not adapter.has_fatal_error or bool(adapter.fatal_error_retryable)
        await _disconnect_quietly(adapter)
        if not retryable:
            logger.error(
                "surface adapter stopped and will NOT retry: %s. This error is not retryable "
                "(typically another process is polling the same bot token). Messages will not "
                "reach Maez on this surface until that is resolved and the daemon is restarted.",
                _fatal(adapter),
            )
            return "non_retryable"

        failures += 1
        if failures <= 5 or failures % 10 == 0:
            logger.warning(
                "surface adapter down (%s); attempt %d, rebuilding in %.0fs", problem, failures, wait)
        await pause(wait)
        wait = min(wait * 2, backoff_max)
    return "stopped"


__all__ = ["BACKOFF_MAX_SECONDS", "BACKOFF_MIN_SECONDS", "POLL_SECONDS", "supervise_surface_adapter"]
