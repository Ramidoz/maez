# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""A polling conflict may never leave Telegram dead with nobody trying to fix it.

2026-12-17 (cross-family audit, reproduced by Codex). On a 409 conflict the
adapter stops the updater, waits, and calls ``start_polling`` again. When that
call itself raised, the handler logged a warning and returned. The updater was
stopped, ``has_fatal_error`` was False, and no retry task existed, so the
surface supervisor went on logging healthy heartbeats over a dead ear until
somebody restarted the daemon by hand.

After the fix a failed restart always schedules the next step:

* a network failure goes to the network-reconnect path (back-off, then a
  retryable fatal error the supervisor answers by rebuilding the adapter);
* anything else counts as another conflict attempt, which either resumes
  polling or runs out of attempts and reports a fatal error.

No network, no token, no live path: the updater is a fake.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from skills.surface import adapter_supervisor  # noqa: E402
from skills.surface.platform_config import PlatformConfig  # noqa: E402
from skills.surface.telegram_adapter import TelegramAdapter  # noqa: E402


class Conflict(Exception):
    """Named like python-telegram-bot's own error, which is how the adapter recognises it."""


class _Updater:
    """``failures`` are raised by successive start_polling calls (None = that call
    succeeds); after them every call raises ``always()`` if given, else succeeds."""

    def __init__(self, failures=(), always=None):
        self.failures = list(failures)
        self.always = always
        self.running = True
        self.start_calls = 0

    async def stop(self):
        self.running = False

    async def start_polling(self, **kwargs):
        self.start_calls += 1
        failure = self.failures.pop(0) if self.failures else (self.always() if self.always else None)
        if failure is not None:
            raise failure
        self.running = True


@pytest.fixture
def no_waiting(monkeypatch):
    real_sleep = asyncio.sleep

    async def instant(delay, *args, **kwargs):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", instant)
    return real_sleep


def _adapter(updater) -> TelegramAdapter:
    adapter = TelegramAdapter(PlatformConfig(enabled=True, token="fake"))
    adapter._app = SimpleNamespace(updater=updater)
    adapter._polling_error_callback_ref = None
    return adapter


async def _settle(adapter, real_sleep, rounds=400):
    """Let every recovery task the adapter scheduled for itself run to its end."""
    for _ in range(rounds):
        pending = [t for t in adapter._background_tasks if not t.done()]
        if not pending:
            return
        await real_sleep(0)
    raise AssertionError("recovery tasks never finished")


def test_a_conflict_whose_restart_hits_a_network_error_recovers_polling(no_waiting):
    updater = _Updater([OSError("network unreachable"), None])
    adapter = _adapter(updater)

    async def run():
        await adapter._handle_polling_conflict(Conflict("terminated by other getUpdates request"))
        await _settle(adapter, no_waiting)

    asyncio.run(run())
    assert updater.running, "polling was left stopped with nothing scheduled to restart it"
    assert not adapter.has_fatal_error
    assert updater.start_calls == 2


def test_a_conflict_whose_restart_keeps_failing_ends_in_a_reported_fatal_error(no_waiting):
    updater = _Updater(always=lambda: RuntimeError("updater refused to start"))
    adapter = _adapter(updater)

    async def run():
        await adapter._handle_polling_conflict(Conflict("terminated by other getUpdates request"))
        await _settle(adapter, no_waiting)

    asyncio.run(run())
    assert adapter.has_fatal_error, "the adapter is deaf and reports itself healthy"
    assert adapter.fatal_error_code == "telegram_polling_conflict"
    assert not adapter.fatal_error_retryable
    assert updater.start_calls == 3, "one restart attempt per allowed conflict retry"


def test_a_conflict_whose_restart_never_gets_the_network_back_asks_to_be_rebuilt(no_waiting):
    updater = _Updater(always=lambda: OSError("network unreachable"))
    adapter = _adapter(updater)

    async def run():
        await adapter._handle_polling_conflict(Conflict("terminated by other getUpdates request"))
        await _settle(adapter, no_waiting)

    asyncio.run(run())
    assert adapter.has_fatal_error
    assert adapter.fatal_error_code == "telegram_network_error"
    assert adapter.fatal_error_retryable, "a network failure must be something the supervisor retries"


def test_a_conflict_restart_that_succeeds_schedules_nothing_more(no_waiting):
    updater = _Updater([None])
    adapter = _adapter(updater)

    async def run():
        await adapter._handle_polling_conflict(Conflict("terminated by other getUpdates request"))
        await _settle(adapter, no_waiting)

    asyncio.run(run())
    assert updater.running and not adapter.has_fatal_error
    assert updater.start_calls == 1 and adapter._polling_conflict_count == 0


def test_the_supervisor_replaces_an_adapter_deafened_by_a_failed_conflict_restart(no_waiting):
    """End to end over the real adapter flags: conflict, restart fails on the
    network for good, the supervisor notices and builds a fresh adapter."""
    built = []
    running = {"on": True}

    class _Healthy:
        has_fatal_error = False
        fatal_error_retryable = False
        fatal_error_code = None
        fatal_error_message = None

        async def connect(self):
            return True

        async def disconnect(self):
            return None

    def build():
        if not built:
            adapter = _adapter(_Updater(always=lambda: OSError("network unreachable")))

            async def connect():
                return True

            async def disconnect():
                return None

            adapter.connect, adapter.disconnect = connect, disconnect
        else:
            adapter = _Healthy()
        built.append(adapter)
        return adapter

    def on_connected(adapter):
        if adapter is built[0]:
            task = asyncio.ensure_future(
                adapter._handle_polling_conflict(Conflict("terminated by other getUpdates request"))
            )
            adapter._background_tasks.add(task)
        else:
            running["on"] = False

    async def fast_sleep(delay):
        await no_waiting(0)

    async def run():
        return await asyncio.wait_for(
            adapter_supervisor.supervise_surface_adapter(
                build=build, is_running=lambda: running["on"], on_connected=on_connected, sleep=fast_sleep,
            ),
            timeout=20,
        )

    try:
        outcome = asyncio.run(run())
    except (asyncio.TimeoutError, TimeoutError):
        pytest.fail("the supervisor kept a deaf adapter: nothing ever reported the dead polling loop")
    assert outcome == "stopped"
    assert len(built) == 2
