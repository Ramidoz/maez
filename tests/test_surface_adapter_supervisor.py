# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Telegram comes back by itself after an outage of any length.

2026-12-17 outage. Two holes made a long network loss permanent:

* ``TelegramAdapter`` gives up polling after ten reconnect attempts (about
  seven minutes) and marks itself fatal-but-retryable, expecting a supervisor
  to restart it. Maez had no supervisor: ``_start_surface_v2`` never looked
  at ``has_fatal_error`` again.
* If the very first ``connect()`` returned False or raised, the runner
  returned and never tried again.

Either way Maez stayed deaf on Telegram until someone restarted the daemon
by hand. These tests lock the supervisor that closes both holes, and the one
case where it must NOT keep trying: another process polling the same bot.

No network, no real sleeping: adapters and the clock are fakes.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from skills.surface import adapter_supervisor  # noqa: E402
from skills.surface.adapter_supervisor import supervise_surface_adapter  # noqa: E402


class _FakeAdapter:
    def __init__(self, world, number, behaviour):
        self.world, self.number, self.behaviour = world, number, behaviour
        self.has_fatal_error = False
        self.fatal_error_retryable = True
        self.fatal_error_code = None
        self.fatal_error_message = None
        self.connected = False
        self.disconnects = 0

    def fail(self, code, *, retryable):
        self.has_fatal_error, self.fatal_error_retryable = True, retryable
        self.fatal_error_code, self.fatal_error_message = code, f"{code} happened"
        self.connected = False

    async def connect(self):
        self.world.events.append(("connect", self.number))
        outcome = self.behaviour
        if outcome == "raise":
            raise RuntimeError("no route to host")
        if outcome == "locked":
            self.fail("telegram-bot-token_lock", retryable=False)
            return False
        if outcome is False:
            self.fail("telegram_connect_error", retryable=True)
            return False
        if outcome == "plain_false":
            return False
        self.connected = True
        return True

    async def disconnect(self):
        self.world.events.append(("disconnect", self.number))
        self.disconnects += 1
        self.connected = False
        if self.behaviour == "disconnect_raises":
            raise RuntimeError("already closed")


class _World:
    """Scripted adapters plus a clock that only moves when the supervisor sleeps."""

    def __init__(self, behaviours, *, default=True):
        self.behaviours, self.default = list(behaviours), default
        self.events: list = []
        self.adapters: list = []
        self.clock = 0.0
        self.running = True
        self.at: list = []          # (time, callable) run once the clock passes `time`
        self.stop_after_builds = None

    def build(self):
        behaviour = self.behaviours.pop(0) if self.behaviours else self.default
        adapter = _FakeAdapter(self, len(self.adapters), behaviour)
        self.adapters.append(adapter)
        self.events.append(("build", adapter.number))
        return adapter

    def is_running(self):
        return self.running

    async def sleep(self, seconds):
        assert seconds > 0
        self.clock += seconds
        self.events.append(("sleep", seconds))
        for when, action in list(self.at):
            if self.clock >= when:
                self.at.remove((when, action))
                action()
        await asyncio.sleep(0)

    def waits_between_builds(self):
        """Total seconds slept before each build after the first."""
        waits, current = [], 0.0
        for kind, value in self.events:
            if kind == "sleep":
                current += value
            elif kind == "build":
                waits.append(current)
                current = 0.0
        return waits[1:]

    def stop(self):
        self.running = False

    def run(self, **kwargs):
        return asyncio.run(supervise_surface_adapter(
            build=self.build, is_running=self.is_running, sleep=self.sleep, **kwargs))


def test_a_failed_first_connect_is_retried_until_it_works():
    world = _World([False, "raise", "plain_false", True])
    world.at.append((40.0, world.stop))
    assert world.run() == "stopped"
    assert [a.connected for a in world.adapters[:3]] == [False, False, False]
    assert len(world.adapters) == 4
    assert world.waits_between_builds() == [5.0, 10.0, 20.0]
    assert all(a.disconnects == 1 for a in world.adapters[:3]), "a failed adapter must be torn down, not leaked"
    assert world.adapters[3].disconnects == 1, "the live adapter is disconnected exactly once, at shutdown"


def test_backoff_is_bounded_so_a_long_outage_is_neither_hammered_nor_abandoned():
    world = _World([False] * 8 + [True])
    world.at.append((400.0, world.stop))
    world.run()
    assert world.waits_between_builds() == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0, 60.0]


def test_a_multi_day_outage_still_ends_in_a_connection():
    world = _World([False] * 4000 + [True])  # > 2.7 days at the 60 s ceiling
    world.at.append((4000 * 60.0 + 600.0, world.stop))
    world.run()
    assert world.adapters[-1].number == 4000
    assert ("connect", 4000) in world.events
    assert world.clock > 2.5 * 24 * 3600


def test_a_retryable_fatal_error_while_running_rebuilds_the_adapter():
    """The adapter's own polling gave up after its ten attempts: the supervisor takes over."""
    world, handles = _World([True, False, True]), []
    world.at.append((30.0, lambda: world.adapters[0].fail("telegram_network_error", retryable=True)))
    world.at.append((120.0, world.stop))
    assert world.run(on_built=handles.append) == "stopped"
    assert len(world.adapters) == 3
    assert world.adapters[0].disconnects == 1, "the stale adapter must be disconnected before a new one polls"
    assert world.events.index(("disconnect", 0)) < world.events.index(("build", 1))
    assert world.adapters[2].connected is False and world.adapters[2].disconnects == 1
    assert handles == world.adapters, "the daemon must be handed every replacement adapter"


def test_backoff_starts_over_after_a_successful_connection():
    world = _World([False, False, True, False, True])
    world.at.append((60.0, lambda: world.adapters[2].fail("telegram_network_error", retryable=True)))
    world.at.append((200.0, world.stop))
    world.run()
    waits = world.waits_between_builds()
    assert waits[:2] == [5.0, 10.0]
    assert waits[3] == 10.0, "the first retry after a working connection waits the minimum, then doubles"
    assert waits[2] - (60.0 - 15.0) == 5.0


def test_a_polling_conflict_stops_the_supervisor_instead_of_fighting_the_other_poller(caplog):
    world = _World([True])
    world.at.append((10.0, lambda: world.adapters[0].fail("telegram_polling_conflict", retryable=False)))
    with caplog.at_level(logging.ERROR, logger=adapter_supervisor.logger.name):
        assert world.run() == "non_retryable"
    assert len(world.adapters) == 1, "a non-retryable error must not be retried"
    assert world.adapters[0].disconnects == 1
    assert world.running is True, "the supervisor stopped on its own, not because the daemon did"
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "telegram_polling_conflict" in text and "not retry" in text.lower()


def test_a_non_retryable_refusal_at_connect_time_is_not_retried():
    world = _World(["locked"])
    assert world.run() == "non_retryable"
    assert len(world.adapters) == 1


def test_shutdown_during_backoff_returns_promptly_without_another_attempt():
    world = _World([False, False, False])
    world.at.append((7.0, world.stop))
    assert world.run() == "stopped"
    assert len(world.adapters) == 2, "no new adapter may be built after the daemon stopped"
    assert world.clock <= 8.0, "shutdown must not wait out a whole backoff"


def test_a_disconnect_that_raises_does_not_end_the_supervision():
    world = _World(["disconnect_raises", True])
    world.at.append((5.0, lambda: world.adapters[0].fail("telegram_network_error", retryable=True)))
    world.at.append((60.0, world.stop))
    assert world.run() == "stopped"
    assert world.adapters[1].connected is False and world.adapters[1].disconnects == 1
    assert ("connect", 1) in world.events


def test_on_connected_reports_each_live_adapter():
    world, live = _World([False, True]), []
    world.at.append((30.0, world.stop))
    world.run(on_connected=live.append)
    assert live == [world.adapters[1]]


# ----------------------------------------------------------------- the daemon really uses it


def test_the_daemon_surface_thread_reconnects_after_a_failed_connect(monkeypatch, tmp_path):
    """Witness on the real `_start_surface_v2`, with fake adapters and a fast clock."""
    from daemon import maez_daemon
    from skills.surface import maez_adapter

    monkeypatch.setattr(adapter_supervisor, "BACKOFF_MIN_SECONDS", 0.01)
    monkeypatch.setattr(adapter_supervisor, "BACKOFF_MAX_SECONDS", 0.02)
    monkeypatch.setattr(adapter_supervisor, "POLL_SECONDS", 0.005)
    monkeypatch.setenv("MAEZ_TELEGRAM_UPDATE_WATERMARK", str(tmp_path / "mark.json"))

    world, built_with = _World([False, True, True]), []

    def fake_build(**kwargs):
        built_with.append(kwargs)
        return world.build()

    monkeypatch.setattr(maez_adapter, "build_telegram_adapter", fake_build)
    fake_self = SimpleNamespace(running=True, _surface_v2_adapter=None, _surface_v2_loop=None,
                                _surface_v2_thread=None)
    maez_daemon.MaezDaemon._start_surface_v2(fake_self, "fake-token", 42)
    thread = fake_self._surface_v2_thread
    try:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not (len(world.adapters) >= 2 and world.adapters[1].connected):
            time.sleep(0.01)
        assert len(world.adapters) >= 2 and world.adapters[1].connected, world.events
        assert fake_self._surface_v2_adapter is world.adapters[1]
        assert fake_self._surface_v2_loop is not None

        world.adapters[1].fail("telegram_network_error", retryable=True)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not (len(world.adapters) >= 3 and world.adapters[2].connected):
            time.sleep(0.01)
        assert len(world.adapters) >= 3 and world.adapters[2].connected, world.events
        assert fake_self._surface_v2_adapter is world.adapters[2]
    finally:
        fake_self.running = False
        thread.join(timeout=10.0)
    assert not thread.is_alive()
    assert isinstance(thread, threading.Thread) and thread.name == "surface-v2"
    assert world.adapters[2].disconnects == 1
    assert all(Path(k["update_watermark_path"]) == tmp_path / "mark.json" for k in built_with)
    assert all(k["token"] == "fake-token" and k["authorized_users"] == [42] for k in built_with)
    assert not (tmp_path / "mark.json").exists(), "fake adapters never write a watermark"
