# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Offline A12 sleep scheduling witnesses. Only the brain transport is synthetic
on the ledger -> planner -> citation lock -> SQLite path.
"""
from __future__ import annotations

import inspect
import json
import math
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from functools import partial
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.routing import llm_client
from tests.test_two_shelf_sleep_consolidation import _build_mm, _raw_row

_REAL_CHAT, _CHAT = llm_client.chat, inspect.signature(llm_client.chat)
_SCHEDULE = "MAEZ_CONSOLIDATION_SCHEDULE_SHADOW_ONLY"


def _read(db, sql):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql)]


def _response(**request):
    _CHAT.bind(**request)  # the real function takes these names too
    from core.routing.brain_gateway import BrainPurpose

    assert request["purpose"] is BrainPurpose.DIGESTION and request["stream"] is False
    prompt = request["messages"][-1]["content"]
    rows = json.loads(prompt.split("LEDGER_ROWS_JSON:\n")[1].split("\nSKELETON_JSON:")[0])
    return json.dumps({
        "episode_digest": "Fixture observation",
        "row_citations": [
            {"turn_id": r["turn_id"], "chain_position": r["chain_position"]} for r in rows
        ],
        "wondering_candidates": [],
    })


class _Clock:
    """Made-up time for several threads. One runs at a time, and time moves when all of them sleep."""

    def __init__(self, now):
        self.now, self._due, self._turn, self._free = now, {}, None, threading.Condition()
        self._mine, self._real_sleep = {threading.current_thread()}, time.sleep

    def _pass_on(self):
        if self._due:
            self._turn = min(self._due, key=self._due.get)
            self.now = max(self.now, self._due.pop(self._turn))
            self._free.notify_all()

    def _wait_for_turn(self):
        me = threading.current_thread()
        assert self._free.wait_for(lambda: self._turn is me, timeout=60), "stuck"

    def sleep(self, seconds):
        if threading.current_thread() not in self._mine:  # some other test's thread
            return self._real_sleep(seconds)
        with self._free:
            self._due[threading.current_thread()] = self.now + seconds
            self._pass_on()
            self._wait_for_turn()

    def run(self, *targets):
        errors = []

        def play(target):
            with self._free:
                self._wait_for_turn()
            try:
                target()
            except BaseException as exc:
                errors.append(exc)
            finally:
                with self._free:
                    self._pass_on()

        threads = [threading.Thread(target=play, args=(target,), daemon=True) for target in targets]
        self._mine.update(threads)
        self._due.update(dict.fromkeys(threads, self.now))
        for thread in threads:
            thread.start()
        with self._free:
            self._pass_on()
        for thread in threads:
            thread.join(120)
        assert not errors and not any(thread.is_alive() for thread in threads), errors


class ScheduledSleepTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = self.root / "memory" / "ledger.db"
        db.parent.mkdir()
        self.enterContext(patch.dict(os.environ, {
            _SCHEDULE: "1",
            "MAEZ_HOME": str(self.root),
            "MAEZ_DATA": str(self.root),
            "MAEZ_LEDGER_DB_PATH": str(db),
            "MAEZ_LEDGER_WRITES": "1",
            "MAEZ_LEDGER_COMMITS_PAUSED": "0",
            "MAEZ_CONSOLIDATION_SHADOW": "1",
            "MAEZ_S1_PHASE_TRUTH": "1",
            "MAEZ_LEGACY_CLOCK_SCHEDULES": "0",
            "MAEZ_METABOLIC_MEMORY": "1",
            "MAEZ_LLM_BACKEND": "llamacpp",
            "MAEZ_PRIMARY_BASE_URL": "http://127.0.0.1:8080",
            "MAEZ_LLAMACPP_URL": "",
        }))
        from core.cognition.organic_rhythm import OrganicRhythm
        from core.consolidation import span_planner
        from core.ledger import migrate
        from daemon import maez_daemon
        from memory import memory_manager

        self.paths = span_planner.default_paths()
        self.assertEqual(self.paths.ledger_db_path, db)
        self.enterContext(patch.object(maez_daemon, "LEDGER_DB_PATH", db))
        self.enterContext(patch.object(memory_manager, "SOUL_PATH", self.root / "absent"))
        self.enterContext(patch("core.routing.llm_client.served_model_alias", return_value="fixture"))
        self.notice = self.enterContext(patch.object(maez_daemon, "send_dev"))
        self.brain = self.enterContext(patch("core.llm_client.chat", side_effect=_response))
        self.diary = self.enterContext(patch.object(
            memory_manager, "_consolidate_with_chunking", return_value="Legacy diary",
        ))
        self.outside = self.enterContext(patch.object(
            memory_manager, "_consolidate_external_with_chunking", return_value="Outside",
        ))
        self.stream = self.enterContext(patch(
            "core.cognition.continuous_stream.get_live_continuous_stream",
        ))
        # The ordinary schedule keeps its rhythm and its recall scores on disk. Not here.
        self.rhythm = self.root / "rhythm.json"
        self.enterContext(patch.object(OrganicRhythm.__init__, "__defaults__", (self.rhythm,)))
        self.enterContext(patch.multiple(
            "core.memory_scoring", get_stats=MagicMock(return_value=SimpleNamespace(recall_count=0)),
            promotion_score=MagicMock(return_value=0.0), mark_consolidated=MagicMock(),
        ))
        self.mm = _build_mm(
            raw_rows=[
                _raw_row("old-dialogue", "Did we take the blue route?",
                         type="telegram_exchange", trust_tier="lived"),
                _raw_row("old-web", "Route description", trust_tier="untrusted",
                         provenance_source="external_web"),
            ],
            tmp_dir=self.root,
        )
        self.mm._LAST_EXTERNAL_CONSOLIDATION_FILE.write_bytes(
            self.mm._LAST_CONSOLIDATION_FILE.read_bytes()
        )
        self.original = self.watermarks()
        migrate.run(str(db))

    def daemon(self):
        from core.health.metacognitive_watchdog import MetacognitiveWatchdog, WatchdogConfig
        from daemon.maez_daemon import MaezDaemon

        daemon = MaezDaemon.__new__(MaezDaemon)
        daemon.memory = self.mm
        daemon._metacognitive_watchdog = MetacognitiveWatchdog(
            config=WatchdogConfig(log_path=self.root / "watchdog_halts.jsonl"))
        daemon._last_owner_interaction_ts = time.time() - 3600
        daemon._next_summary_check = time.monotonic() + 3600  # an ordinary pause has just begun
        return daemon

    def watermarks(self):
        return (self.mm._LAST_CONSOLIDATION_FILE.read_bytes(),
                self.mm._LAST_EXTERNAL_CONSOLIDATION_FILE.read_bytes())

    def write(self, text, *, birth=False, sealed=False):
        from core.ledger.writer import LedgerWriter

        with closing(LedgerWriter(str(self.paths.ledger_db_path))) as writer:
            turn = writer.write_turn(
                "system_event" if birth else "user_message", text,
                surface="system" if birth else "test", birth_anchor=birth,
                taint_labels=["self_generated" if birth else "owner_utterance"],
                privacy_access="sealed_adjacent" if sealed else "public",
            )
        self.assertTrue(turn)
        return turn

    def birth(self):
        return self.write('{"event":"birth"}', birth=True)

    def digests(self):
        db = self.paths.episode_digests_db_path
        self.assertTrue(db.exists(), "scheduled sleep wrote no A12 shadow digest")
        return _read(db, "SELECT * FROM episode_digest_shadow ORDER BY id")

    def citations(self):
        return [c["turn_id"] for d in self.digests() for c in json.loads(d["row_citations_json"])]

    def assert_legacy_untouched(self):
        self.assertEqual(self.watermarks(), self.original)
        self.assertEqual(self.mm.daily.add_calls, [])
        self.assertEqual(self.mm.external_digests.add_calls, [])
        self.assertEqual(self.mm.core.add_calls, [])
        self.diary.assert_not_called()
        self.outside.assert_not_called()
        self.stream.assert_not_called()
        self.notice.assert_not_called()

    NIGHT = datetime(2041, 2, 9, 2, 59)  # a made-up year, one minute before the clock schedule

    def raw_rows(self, count, now):
        """What some hours leave behind: conversation and, every fourth row, something from the web."""
        stamp = datetime.fromtimestamp(now, timezone.utc).isoformat()
        web = {"trust_tier": "untrusted", "provenance_source": "external_web"}
        own = {"trust_tier": "lived", "type": "telegram_exchange"}
        return [_raw_row(f"{stamp}-{i}", f"Route note {i}", timestamp=stamp,
                         **(web if i % 4 == 3 else own)) for i in range(count)]

    @contextmanager
    def turn(self):
        """A turn at the model. It has one slot, and whoever comes second waits, as in the real queue."""
        asked = self.time.now
        self.queue._ordinary_waiters += 1
        while self.queue._in_flight is not None:
            self.time.sleep(1)
        self.queue._ordinary_waiters -= 1
        self.queue._in_flight = object()
        try:
            yield self.time.now - asked
        finally:
            self.queue._in_flight = None

    def live(self, switch, hours=1.5, *, at=NIGHT, offline=timedelta(0), clock=True, born=True,
             rows=32, call_s=60, read_s=0, strain=0.0, hours_ago=(2,), day=None,
             trouble=lambda fx, daemon: nullcontext()):
        """The real start() and the sleep threads it creates, for some hours on one made-up clock."""
        from core.routing.brain_gateway import BrainGateway
        from daemon import maez_daemon

        os.environ[_SCHEDULE] = switch
        begin = at.timestamp()
        self.time, self.loops, self.passes, self.checks = _Clock(begin), {}, [], []
        self.calls, self.busy_until, self.turns = [], 0.0, []
        self.queue, self.waits = BrainGateway(), []
        self.mm.raw._rows[:] = self.raw_rows(rows, begin - 3600)
        for file in (self.mm._LAST_CONSOLIDATION_FILE, self.mm._LAST_EXTERNAL_CONSOLIDATION_FILE):
            file.write_text(datetime.fromtimestamp(begin - 86400, timezone.utc).isoformat())
        if born:
            with patch("time.time", return_value=begin - 86400):
                self.turns.append(self.birth())
            for ago in hours_ago:
                with patch("time.time", return_value=begin - ago * 3600):
                    self.turns.append(self.write("It's the night train now."))

        class Clocked(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(self.time.now, tz)

        def wait(seconds):
            self.time.sleep(seconds)
            daemon.running = self.time.now < begin + hours * 3600

        def thread(target=None, args=(), name=None, **_):
            if name in ("consolidation", "sleep-shadow"):
                self.loops[name] = lambda: target(*args)
            return MagicMock()

        def ordinary(**options):
            started = self.time.now
            try:
                return type(daemon)._run_consolidation_pass(daemon, **options)
            finally:
                # Include the occupied interval if the owner preempts maintenance.
                self.passes.append((started, self.time.now))

        def model(**request):
            left = request.get("timeout_s") or math.inf
            with self.turn():
                began, self.busy_until = self.time.now, math.inf
                try:
                    if read_s:  # the server reads first, and only its first word calls back
                        self.time.sleep(min(read_s, left))
                        request.get("stream_progress", bool)()
                    while (rest := began + min(call_s, left) - self.time.now) > 0:
                        self.time.sleep(min(15, rest))
                        if rest >= 15 and "stream_progress" in request:  # as often as the real client
                            request["stream_progress"]()
                finally:
                    self.busy_until = self.time.now + 7  # a reading of the host is a few seconds old
                    self.calls.append((began, self.time.now))
            if call_s > left:
                raise TimeoutError("request deadline")
            return _response(**request)

        class Body:
            def presence_vitals(body):
                return {**body._cached_nm_snapshot, "gpu_temp_c": 48, "gpu_headroom_c": 30}

            @property
            def _cached_nm_snapshot(_):
                return {"strain": 0.9 if self.time.now < self.busy_until else strain}

        def due_check(count=self.mm.count_unconsolidated_raw):
            self.checks.append((self.time.now, count()))
            return self.checks[-1][1]

        shutdown = self.root / "last_shutdown"
        shutdown.write_text((at.astimezone() - offline).isoformat())
        # The rhythm now persists the last daily artifact ID. Give the two
        # independent schedules the same sequence of storage identities.
        artifact_ids = count(1)
        ids = SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=f"{next(artifact_ids):08x}"))
        self.brain.side_effect = model
        self.diary.side_effect = lambda **_: self.time.sleep(900) or "Legacy diary"
        self.outside.side_effect = lambda **_: self.time.sleep(300) or "Outside"
        daemon = self.daemon()
        daemon._regulation_organ = Body()
        daemon._last_owner_interaction_ts = begin - 3600
        del daemon._next_summary_check
        daemon.actions = daemon.telegram = daemon.public_bot = MagicMock()
        daemon.actions.check_promotions.return_value = []
        daemon.cycle_count, daemon._continuity_active = 0, False
        daemon._shutdown_started = threading.Event()
        with (
            patch.dict(os.environ, {"MAEZ_LEGACY_CLOCK_SCHEDULES": str(int(clock)),
                                    "MAEZ_DISABLE_SURFACE_V2": "1"}),
            patch("core.routing.brain_gateway.GATEWAY", self.queue),
            patch("time.time", lambda: self.time.now),
            patch("time.monotonic", lambda: self.time.now),
            patch("time.sleep", wait),
            patch.multiple("memory.memory_manager", datetime=Clocked, uuid=ids),
            patch.multiple(
                maez_daemon, datetime=Clocked, SHUTDOWN_FILE=shutdown,
                threading=SimpleNamespace(**{**vars(threading), "Thread": thread}),
                continuity_load=lambda: None, log_recall_stack_posture=MagicMock(),
                perception_snapshot=lambda: {"timestamp": "", "cpu": {"percent": 0}, "ram": {"percent": 0}},
                _run_reflection_synthesis_nightly=MagicMock(), self_analyze=MagicMock(return_value={}),
            ),
            patch("core.memory.recall_activation_config.log_activation_startup_state"),
            patch("core.plastic.recall_ranker.initialize_live_recall_ranker"),
            patch("core.ledger.owner.claim_ownership"),
            patch("core.ledger.spool.run_drainer"),
            patch("core.body.runtime_presence.begin_runtime_instance"),
            patch("core.plastic.placenta_live_body.start_live_continuous_body"),
            patch("core.plastic.bridge.live_plastic_active", return_value=True),
            patch("core.plastic.bridge.get_live_plastic_organ", return_value=Body()),
            patch("skills.evolution_engine.start_proposal_worker"),
            patch("skills.self_analysis.analyze", return_value={}),
            patch("skills.dev_notifier.send_nightly_card"),
            patch.multiple(self.mm, create=True, migrate_wings=lambda **_: 0, count_unconsolidated_raw=due_check),
            patch.multiple(
                daemon, create=True, _write_pid=MagicMock(), _start_presence=MagicMock(),
                _check_ollama=lambda: True, _start_cognition_liveness_sentinel=MagicMock(),
                _curiosity_checkin=MagicMock(), _write_journal_entry=lambda **_: False,
                _publish_presence=MagicMock(), _presence_sensory=MagicMock(),
                _run_consolidation_pass=ordinary,
                _run_health_server=lambda: self.time.run(
                    *self.loops.values(), *([lambda: day(self, daemon, wait)] if day else [])),
            ),
            trouble(self, daemon),
        ):
            daemon.start()

    def ordinary(self):
        """Everything the ordinary summaries did and left behind, with the times."""
        return {
            "daily": [(r["document"], r["metadata"]) for r in self.mm.daily._rows],
            "outside": [(r["document"], r["metadata"]) for r in self.mm.external_digests._rows],
            "core": self.mm.core.add_calls,
            "read": [c.kwargs["memory_texts"] for c in (
                *self.diary.call_args_list, *self.outside.call_args_list)],
            "starting points": [f.exists() and f.read_text() for f in (
                self.mm._LAST_CONSOLIDATION_FILE, self.mm._LAST_EXTERNAL_CONSOLIDATION_FILE)],
            "rhythm": self.rhythm.exists() and self.rhythm.read_text(),
            "notices": [str(c) for c in self.notice.call_args_list],
            "epochs": self.stream.return_value.begin_clean_epoch.call_count,
            "passes": self.passes,
            "checks": self.checks,
        }

    def both(self, **world):
        """The same days with the switch off and on, on fresh stores. The ordinary side must not differ."""
        sides = []
        for switch in ("0", "1"):
            fx = type(self)()
            try:
                fx.setUp()
                fx.live(switch, **world)
                fx.did = fx.ordinary()
                fx.rehearsed = fx.citations() if fx.paths.episode_digests_db_path.exists() else []
                sides.append(fx)
            finally:
                fx.doCleanups()
        usual, on = sides
        self.assertEqual((usual.calls, usual.rehearsed), ([], []))
        for what, before in usual.did.items():
            self.assertEqual(on.did[what], before, what)
        for began, ended in on.calls:  # no rehearsal is on the model when the ordinary schedule wants it
            self.assertFalse([t for t, _ in (*on.passes, *on.checks) if began < t <= ended + 10])
            self.assertFalse([p for p in on.passes if p[0] <= began < p[1]])
        return usual, on

    @staticmethod
    def quiet_days(fx, daemon, wait):
        """One short visit a day: four raw rows, one line for the ledger."""
        while daemon.running:
            wait(5 * 3600)
            if daemon.running:
                daemon._last_owner_interaction_ts = fx.time.now
                fx.mm.raw._rows.extend(fx.raw_rows(4, fx.time.now))
                if fx.turns:
                    fx.turns.append(fx.write("The later train was delayed."))
            wait(19 * 3600)

    @staticmethod
    def busy_days(fx, daemon, wait):
        """The owner comes by every twenty minutes from 08:00 to 22:00."""
        while daemon.running:
            if 8 <= datetime.fromtimestamp(fx.time.now).hour < 22:
                daemon._last_owner_interaction_ts = fx.time.now
                fx.mm.raw._rows.extend(fx.raw_rows(3, fx.time.now))
                fx.turns += [fx.write("Is the ferry running?"), fx.write("It was at noon.")]
            wait(1200)

    @staticmethod
    def thinking(fx, daemon, wait, every=5, silent=40, pause=60):
        """Maez's cycles on a quiet night under the real watchdog. Every few of them bring a thought, in its turn at the model."""
        for cycle in count():
            if not daemon.running:
                return
            daemon._start_progress_window(fx.time.now)
            if cycle % every == 0:
                with fx.turn() as waited:
                    fx.waits.append(waited)
                    fx.time.sleep(silent)
                    daemon._reason_progress()
            wait(pause)

    def test_a_finished_rehearsal_every_night_never_replaces_or_delays_a_summary(self):
        """Owner's rule of 26 December. Few rows a night is where a finished rehearsal used to win."""
        def no_starting_point(fx, daemon):
            fx.mm._LAST_CONSOLIDATION_FILE.unlink()
            return nullcontext()

        for born in (True, False):
            for trouble in (lambda fx, daemon: nullcontext(), no_starting_point):
                with self.subTest(born=born, trouble=trouble.__name__):
                    usual, on = self.both(hours=4 * 24 + 1.5, born=born, rows=4, call_s=1800,
                                          day=self.quiet_days, trouble=trouble)
                    self.assertEqual([round(began) for began, _ in usual.passes],
                                     [datetime(2041, 2, day, 3).timestamp() for day in range(9, 14)])
                    self.assertEqual(len(usual.did["daily"]), 5)
                    self.assertEqual(on.rehearsed, on.turns)
                    self.assertEqual(len(on.calls), 6 if born else 0)

    def test_the_organic_schedule_keeps_every_check_and_decision_beside_slow_rehearsals(self):
        usual, on = self.both(hours=3 * 24, clock=False, call_s=200, day=self.busy_days)
        self.assertGreaterEqual(len(usual.passes), 4)
        self.assertGreaterEqual(len(usual.did["daily"]), 4)
        self.assertEqual(json.loads(usual.did["rhythm"])["consecutive_failures"], 0)
        self.assertGreater(len(on.turns), 3 * 80)  # an evening's episode takes more than one call
        self.assertEqual(on.rehearsed, on.turns)
        self.assertEqual({round(ended - began) for began, ended in on.calls}, {200})  # none cut short

    @staticmethod
    def up_late(fx, daemon, wait):
        while fx.time.now < datetime(2041, 2, 10, 2, 20).timestamp():
            daemon._last_owner_interaction_ts = fx.time.now
            wait(600)

    def test_a_rehearsal_across_0300_is_cut_short_and_finished_after_the_summary(self):
        for call_s, calls in ((1200, 3), (300, 2)):
            with self.subTest(call_s=call_s):
                _, on = self.both(hours=24, at=datetime(2041, 2, 9, 9), offline=timedelta(hours=7),
                                  call_s=call_s, day=self.up_late)
                self.assertEqual(len(on.passes), 2)  # the missed one at once, the next at 03:00 sharp
                self.assertEqual(on.passes[1][0], datetime(2041, 2, 10, 3).timestamp())
                self.assertEqual((len(on.calls), on.rehearsed), (calls, on.turns))

    def test_a_rehearsal_waiting_for_its_turn_gives_up_when_the_owner_returns(self):
        def back_at_0305(fx, daemon, wait):
            self.up_late(fx, daemon, wait)
            wait(datetime(2041, 2, 10, 3, 5).timestamp() - fx.time.now)
            daemon._last_owner_interaction_ts = fx.time.now

        _, on = self.both(hours=24, at=datetime(2041, 2, 9, 9), offline=timedelta(hours=7),
                          call_s=1000, day=back_at_0305)  # the first call leaves too little time for a second
        self.assertEqual((len(on.calls), on.rehearsed), (1, on.turns[:1]))

    def test_maez_own_thoughts_never_wait_long_behind_a_rehearsal(self):
        """After three long waits in a row the watchdog halts Maez, and then no summary comes at all."""
        for clock in (True, False):
            for call_s in (110, 200):
                with self.subTest(clock=clock, call_s=call_s):
                    usual, on = self.both(hours=8, clock=clock, call_s=call_s, day=self.thinking,
                                          hours_ago=(17, 14, 11, 8, 5, 2))
                    self.assertEqual(max(usual.waits), 0)
                    self.assertLess(max(on.waits), 20)
                    self.assertEqual(on.rehearsed, on.turns)

    def test_beside_a_slow_server_the_watchdog_never_halts_maez_for_a_rehearsal(self):
        """While the server reads, nothing can give way. Two thoughts in a row may wait long like this, never a third."""
        for clock in (True, False):
            with self.subTest(clock=clock):
                _, on = self.both(hours=4, clock=clock, call_s=200, read_s=85,
                                  day=partial(self.thinking, every=1, silent=60, pause=10))
                self.assertGreater(max(on.waits), 60)

    def test_a_rehearsal_that_is_always_in_the_way_stops_after_three_calls_a_night(self):
        _, on = self.both(hours=25.5, call_s=1000, day=self.thinking)
        self.assertLess(max(on.waits), 20)
        self.assertEqual((len(on.calls), on.rehearsed), (6, []))

    def test_in_the_real_queue_a_rehearsal_cuts_nobody_off_and_gives_way(self):
        from core.routing import brain_gateway
        from core.routing.cancellable_brain_call import CancellableBrainCall

        queue, order, others, pause = brain_gateway.BrainGateway(), [], [], time.sleep

        def someone_else(purpose, seconds):
            def words():
                order.append(purpose)
                pause(seconds)
                yield {"content": "one more thought"}
                order.append("done")

            others.append(threading.Thread(target=queue.submit, kwargs={
                "purpose": purpose, "run_streaming_fn": words}, daemon=True))
            others[-1].start()

        def server(**request):
            def words():
                order.append("rehearsal")
                if len(others) == 1:  # a thought comes while the first rehearsal call is running
                    someone_else("daemon_cycle_generation", 0.1)
                    while not queue._ordinary_waiters:
                        pause(0.01)
                request["stream_progress"]()
                yield {"content": _response(purpose=brain_gateway.BrainPurpose.DIGESTION, stream=False,
                                            model=request["model"], messages=request["messages"])}

            return CancellableBrainCall(raw_stream=words())

        turn = self.birth()
        self.brain.side_effect = _REAL_CHAT
        with (
            patch("core.routing.brain_gateway.GATEWAY", queue),
            patch("core.routing.llm_client.start_cancellable_chat", server),
            patch("time.sleep", lambda _: pause(0.02)),
        ):
            someone_else("neutral", 0.3)  # no priority at all, like the ordinary summary
            while not order:
                pause(0.01)
            daemon = self.daemon()
            daemon.running = True
            daemon._run_scheduled_sleep_shadow()
            for other in others:
                other.join(10)
        self.assertEqual(order, ["neutral", "done", "rehearsal", "daemon_cycle_generation", "done", "rehearsal"])
        self.assertEqual(self.citations(), [turn])

    def test_whoever_already_waits_comes_before_the_next_rehearsal_call(self):
        from core.routing.brain_gateway import BrainGateway

        queue, turn, daemon = BrainGateway(), self.birth(), self.daemon()
        queue._ordinary_waiters, daemon.running = 1, True

        def their_turn(_seconds):
            self.brain.assert_not_called()
            queue._ordinary_waiters = 0

        with patch("core.routing.brain_gateway.GATEWAY", queue), patch("time.sleep", their_turn):
            daemon._run_scheduled_sleep_shadow()
        self.assertEqual((queue._ordinary_waiters, self.citations()), (0, [turn]))

    def test_a_rehearsal_asks_once_more_for_the_owner_right_before_a_call(self):
        """A quick first answer to the owner may be over by then, and its next step never waits for the model."""
        from core.routing.brain_gateway import BrainGateway

        queue, daemon = BrainGateway(), self.daemon()
        self.birth()
        queue._ordinary_waiters, daemon.running = 1, True

        def owner_is_back_and_has_an_answer(_seconds):
            daemon._last_owner_interaction_ts, queue._ordinary_waiters = time.time(), 0

        with (
            patch("core.routing.brain_gateway.GATEWAY", queue),
            patch("time.sleep", owner_is_back_and_has_an_answer),
        ):
            daemon._run_scheduled_sleep_shadow()
        self.brain.assert_not_called()

    def test_a_rehearsal_call_ends_with_the_pause_and_never_waits_for_a_silent_server(self):
        self.birth()
        self.daemon()._run_scheduled_sleep_shadow()  # an hour's pause has just begun
        request = self.brain.call_args.kwargs
        self.assertTrue(3500 < request["timeout_s"] <= 3585, request["timeout_s"])
        self.assertTrue(callable(request["stream_progress"]))  # keeps llm_client's own limit for silence

    @staticmethod
    def rehearsals():
        """Every way I know in which a rehearsal ends, or does not."""
        from core.memory import birth_phase
        from scripts.run_consolidation_shadow import shadow_writer

        def setting(**values):
            return lambda fx, daemon: patch.dict(os.environ, values)

        def brain(answer):
            def change(fx, daemon):
                fx.brain.side_effect = lambda **request: answer(fx, request)
                return nullcontext()
            return change

        def owner_was_just_here(fx, daemon):
            daemon._last_owner_interaction_ts = fx.time.now - 600
            return nullcontext()

        return {
            "finishes": lambda fx, daemon: nullcontext(),
            "planner off": setting(MAEZ_CONSOLIDATION_SHADOW="0"),
            "ledger writes off": setting(MAEZ_LEDGER_WRITES="0"),
            "commits paused": setting(MAEZ_LEDGER_COMMITS_PAUSED="1"),
            "phase truth off": setting(MAEZ_S1_PHASE_TRUTH="0"),
            "phase unknown": lambda fx, daemon: patch(
                "core.memory.birth_phase.resolve", side_effect=birth_phase.LatchBlocked),
            "other ledger": lambda fx, daemon: patch.dict(
                os.environ, {"MAEZ_LEDGER_DB_PATH": str(fx.root / "other.db")}),
            "brain not local": setting(MAEZ_PRIMARY_BASE_URL="https://fixture.invalid/v1"),
            "owner was just here": owner_was_just_here,
            "stores in use by a manual run": lambda fx, daemon: shadow_writer(fx.paths),
            "stores cannot be reserved": lambda fx, daemon: patch(
                "scripts.run_consolidation_shadow.SleepReservation", side_effect=OSError),
            "stops halfway": brain(lambda fx, request: _response(**request)
                                   if not fx.paths.episode_digests_db_path.exists() else "{"),
            "never comes back": brain(lambda fx, request: fx.time.sleep(10 ** 7)),
            "crashes": lambda fx, daemon: patch(
                "core.consolidation.span_planner.run_consolidation_pass", side_effect=RuntimeError),
            "cannot even be loaded": lambda fx, daemon: patch.dict(sys.modules, {
                "core.consolidation": None, "core.consolidation.span_planner": None}),
        }

    def test_however_a_rehearsal_ends_the_ordinary_summaries_are_the_usual_ones(self):
        ways = self.rehearsals()
        for schedule, world in {
            "clock": {}, "organic": {"clock": False},
            "missed": {"at": datetime(2041, 2, 9, 9), "offline": timedelta(hours=7)},
        }.items():
            for why, trouble in {"not born": None, **ways}.items():
                with self.subTest(schedule=schedule, rehearsal=why):
                    usual, on = self.both(**world, born=trouble is not None,
                                          trouble=trouble or ways["finishes"])
                    self.assertEqual((len(usual.did["daily"]), len(usual.did["outside"])), (1, 1))
                    if why in ("finishes", "owner was just here"):
                        self.assertEqual(on.rehearsed, on.turns)

    def test_a_quiet_night_and_a_busy_host_before_birth_are_the_usual_ones_too(self):
        for clock, rows, notes in ((True, 0, 1), (False, 0, 0), (False, 260, 0)):
            with self.subTest(clock=clock, rows=rows):
                usual, _ = self.both(clock=clock, rows=rows, born=False, strain=0.9)
                self.assertEqual(len(usual.did["daily"]), notes)

    def test_only_the_switch_starts_a_rehearsal_thread(self):
        usual, on = self.both(hours=0.1)
        self.assertEqual([*usual.loops], ["consolidation"])
        self.assertEqual([*on.loops], ["consolidation", "sleep-shadow"])

    def test_one_rehearsal_per_opportunity_however_it_ends(self):
        from core.consolidation import span_planner

        for clock, at_most in ((True, 1), (False, 4)):  # one night, or one per half hour
            for result in (span_planner.run_consolidation_pass, RuntimeError):
                attempts = []

                def attempt(attempts=attempts, result=result, **options):
                    attempts.append(time.time())
                    if result is RuntimeError:
                        raise result
                    return result(**options)

                with self.subTest(clock=clock, result=result.__name__):
                    _, on = self.both(hours=1.9, clock=clock, trouble=lambda fx, daemon: patch(
                        "core.consolidation.span_planner.run_consolidation_pass", attempt))
                    self.assertTrue(1 <= len(attempts) <= at_most, len(attempts))
                    self.assertFalse([p for p in on.passes for t in attempts if p[0] <= t < p[1]])

    def test_missed_sleep_commits_cited_ledger_once_across_cold_reopen(self):
        self.write("Before the anchor.")
        anchor = self.birth()
        owner = self.write("I took the green route instead.")
        self.write("Private fixture", sealed=True)
        os.environ["MAEZ_LEGACY_CLOCK_SCHEDULES"] = "1"
        daemon = self.daemon()
        daemon.running = True
        with patch("time.sleep", side_effect=lambda _: setattr(daemon, "running", False)):
            daemon._sleep_shadow_loop(datetime.now(timezone.utc) - timedelta(days=2))
        self.assertEqual(self.citations(), [anchor, owner])
        self.assertNotIn("Private fixture", str(self.brain.call_args))
        self.assertNotIn("Before the anchor.", str(self.brain.call_args))
        self.assertNotIn("Did we take the blue route?", str(self.brain.call_args))
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.citations(), [anchor, owner])
        self.brain.assert_called_once()
        self.assert_legacy_untouched()

    def test_the_switch_never_holds_the_ordinary_writers(self):
        self.assertEqual(self.mm.consolidate_daily(), "Legacy diary")
        self.assertEqual(self.mm.consolidate_external_exploration(allow_expand_48h=True), "Outside")
        self.assertEqual((len(self.mm.daily.add_calls), len(self.mm.external_digests.add_calls)), (1, 1))
        self.assertFalse(self.paths.spine_db_path.exists())

    def test_organic_sleep_reaches_ledger_even_without_pending_chroma_rows(self):
        from core.cognition.organic_rhythm import OrganicRhythm

        anchor = self.birth()
        self.mm.raw._rows.clear()
        owner = self.write("The door latch is fixed now.")
        daemon = self.daemon()
        daemon.running = True
        rhythm = OrganicRhythm(self.root / "rhythm.json")
        rhythm.last_digest_notice_ts = time.time()
        before = rhythm.snapshot()
        daemon._organic_rhythm = rhythm
        with (
            patch("core.plastic.bridge.live_plastic_active", return_value=False),
            patch("time.sleep", side_effect=lambda _: setattr(daemon, "running", False)),
            patch.object(daemon, "_write_journal_entry") as journal,
        ):
            daemon._sleep_shadow_loop()
        self.assertEqual(self.citations(), [anchor, owner])
        self.assertEqual(rhythm.snapshot(), before)
        self.assertFalse(rhythm.state_path.exists())
        journal.assert_not_called()
        self.assert_legacy_untouched()

    def test_a_quiet_day_before_birth_gets_its_usual_stub_and_no_shadow_artifact(self):
        self.mm.raw._rows.clear()
        daemon = self.daemon()
        daemon._run_scheduled_sleep_shadow()
        self.assert_legacy_untouched()
        self.assertTrue(daemon._run_consolidation_pass(emit_owner_digests=False))
        self.assertTrue(self.mm._last_consolidation_was_stub)
        self.assertEqual((len(self.mm.daily.add_calls), len(self.mm.external_digests.add_calls)), (1, 0))
        self.assertFalse(self.paths.spine_db_path.exists())
        self.brain.assert_not_called()

    def test_actual_activity_and_flags_gate_even_a_born_ledger(self):
        from types import SimpleNamespace

        self.birth()
        for attr, value in (
            ("_last_owner_interaction_ts", None),
            ("_last_owner_interaction_ts", 0.0),
            ("_last_owner_interaction_ts", time.time() - 600),
            ("_rohit_active_until", time.time() + 600),
            ("_last_presence_snap", SimpleNamespace(
                sensor_state="available", presence_state="present",
            )),
        ):
            with self.subTest(sensor=attr, value=value):
                d = self.daemon()
                setattr(d, attr, value)
                d._run_scheduled_sleep_shadow()
                self.assertFalse(self.paths.spine_db_path.exists())
        for flag, value in (
            ("MAEZ_CONSOLIDATION_SHADOW", "0"),
            ("MAEZ_LEDGER_WRITES", "0"),
            ("MAEZ_LEDGER_COMMITS_PAUSED", "1"),
            ("MAEZ_S1_PHASE_TRUTH", "0"),
            ("MAEZ_LEDGER_DB_PATH", str(self.root / "other.db")),
        ):
            with self.subTest(flag=flag), patch.dict(os.environ, {flag: value}):
                self.daemon()._run_scheduled_sleep_shadow()
                self.assertFalse(self.paths.spine_db_path.exists())
        self.brain.assert_not_called()
        self.assert_legacy_untouched()

    def cursor(self):
        return int(_read(
            self.paths.spine_db_path,
            "SELECT value FROM state WHERE key = 'last_digested_chain_position'",
        )[0]["value"])

    def test_foreign_ledger_override_cannot_claim_the_default_scheduled_stores(self):
        from dataclasses import replace
        from core.ledger import migrate
        from daemon import maez_daemon

        foreign = self.root / "other.db"
        migrate.run(str(foreign))
        self.paths = replace(self.paths, ledger_db_path=foreign)
        with (
            patch.dict(os.environ, {"MAEZ_LEDGER_DB_PATH": str(foreign)}),
            patch.object(maez_daemon, "LEDGER_DB_PATH", foreign),
        ):
            self.birth()
            self.daemon()._run_scheduled_sleep_shadow()
        self.assertFalse(self.paths.spine_db_path.exists())
        self.assertFalse(self.paths.receipts_path.exists())
        self.brain.assert_not_called()
        self.assert_legacy_untouched()

    def test_over_5000_raw_rows_do_not_cap_or_advance_the_ledger(self):
        from core.ledger.writer import LedgerWriter

        self.mm.raw._rows.extend(
            _raw_row(f"web-{i}", "Tide chart", trust_tier="untrusted") for i in range(5001)
        )
        # Exceed a digestion chunk too. The extended run also puts the full
        # 5001 rows through the real synchronous=FULL ledger writer.
        n = 5001 if os.environ.get("MAEZ_TEST_A12_LARGE_BACKLOG") == "1" else 81
        expected = [self.birth()]
        with closing(LedgerWriter(str(self.paths.ledger_db_path))) as writer:
            for i in range(n):
                expected.append(writer.write_turn(
                    "user_message", f"The next tile was {i}.", surface="test",
                    taint_labels=["owner_utterance"], privacy_access="public",
                ))
        self.assertTrue(all(expected))
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.cursor(), len(expected))
        self.assertEqual(self.citations(), expected)
        self.assertGreater(self.brain.call_count, 1)
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.citations(), expected)
        self.assertEqual(self.mm.raw.count(), 5003)
        self.assert_legacy_untouched()

    def test_partial_episode_failure_only_advances_the_committed_prefix(self):
        with patch("time.time", return_value=time.time() - 86400):
            anchor = self.birth()
        later = self.write("It's the night train now.")
        self.brain.side_effect = lambda **kw: (
            _response(**kw) if self.brain.call_count == 1 else "{"
        )
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.cursor(), 1)
        self.assertEqual(self.citations(), [anchor])
        lines = [json.loads(s) for s in self.paths.receipts_path.read_text().splitlines()]
        self.assertIn("digestion_parse_failure", {r.get("refusal_code") for r in lines})

        self.brain.side_effect = _response
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.cursor(), 2)
        self.assertEqual(self.citations(), [anchor, later])
        reread = _read(self.paths.spine_db_path,
                       "SELECT digest_id,receipt_id FROM completed_artifacts ORDER BY digest_id")
        self.assertEqual(reread, [
            {"digest_id": d["id"], "receipt_id": d["receipt_id"]} for d in self.digests()
        ])
        self.assert_legacy_untouched()

    def test_idle_window_closes_after_one_episode_and_recovers_next_pass(self):
        with patch("time.time", return_value=time.time() - 86400):
            anchor = self.birth()
        later = self.write("It's the morning train now.")
        daemon = self.daemon()

        def owner_returns(**kwargs):
            daemon._last_owner_interaction_ts = time.time()
            return _response(**kwargs)

        self.brain.side_effect = owner_returns
        daemon._run_scheduled_sleep_shadow()
        self.assertEqual(self.citations(), [anchor])
        self.assertEqual(self.cursor(), 1)
        daemon._run_scheduled_sleep_shadow()
        self.brain.assert_called_once()
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.citations(), [anchor, later])
        self.assert_legacy_untouched()

    def test_arrival_during_digest_waits_for_next_span_then_manual_run_is_empty(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from scripts.run_consolidation_shadow import main

        arrivals = [self.birth()]

        def during_digest(**request):
            arrivals.append(self.write("The footbridge reopened."))
            self.mm.raw._rows.append(_raw_row("late-web", "Old itinerary", trust_tier="untrusted"))
            return _response(**request)

        self.brain.side_effect = during_digest
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(len(arrivals), 2)
        self.assertEqual(self.cursor(), 1)
        self.assertEqual(self.citations(), arrivals[:1])
        self.brain.side_effect = _response
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.cursor(), 2)
        self.assertEqual(self.citations(), arrivals)
        out = StringIO()
        # Both one-shot scheduled calls have ended. Release the selection
        # before handing the same ledger and stores to the manual caller.
        with patch.dict(os.environ, {_SCHEDULE: "0"}), redirect_stdout(out):
            status = main(["--ledger-db", str(self.paths.ledger_db_path),
                           "--output-root", str(self.root)])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "empty")
        self.assertEqual(self.brain.call_count, 2)
        self.assertEqual(self.citations(), arrivals)
        self.assert_legacy_untouched()

    def test_web_ancestry_stays_shadow_even_when_the_legacy_notebook_has_history(self):
        from core.ledger.writer import LedgerWriter

        anchor = self.birth()
        with closing(LedgerWriter(str(self.paths.ledger_db_path))) as writer:
            tool = writer.write_turn(
                "tool_call", "Read timetable", action_proposal={"tool": "fixture"},
                taint_labels=["self_generated"], privacy_access="public",
            )
            web = writer.write_turn(
                "tool_result", "Unconfirmed timetable", parent_turn_id=tool,
                audit_verdict={"outcome": "ok"}, taint_labels=["tool_output", "internet_derived"],
                privacy_access="public",
            )
        self.mm.external_digests._rows.append(_raw_row(
            "historical", "Earlier outside digest", trust_tier="untrusted",
            type="external_exploration_digest", provenance_source="external_web",
        ))
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.citations(), [anchor, tool, web])
        self.assertIn("internet_derived", json.loads(self.digests()[0]["taint_labels_json"]))
        self.assertEqual(self.mm.get_recent_daily(), [])
        self.assertEqual(self.mm._all_daily_rows(), [])
        self.assertNotIn("Earlier outside digest", str(self.brain.call_args))
        self.assertFalse(self.paths.live_wonderings_db_path.exists())
        self.assert_legacy_untouched()

    def test_boot_miss_waits_for_actual_idle_instead_of_losing_the_opportunity(self):
        anchor = self.birth()
        os.environ["MAEZ_LEGACY_CLOCK_SCHEDULES"] = "1"
        daemon = self.daemon()
        daemon.running = True
        daemon._last_owner_interaction_ts = time.time()
        waits = []

        def idle_after_boot(_seconds):
            waits.append(_seconds)
            if len(waits) == 1:
                self.brain.assert_not_called()
                daemon._last_owner_interaction_ts -= 3600
            else:
                daemon.running = False

        with patch("time.sleep", side_effect=idle_after_boot):
            daemon._sleep_shadow_loop(datetime.now(timezone.utc) - timedelta(days=2))
        self.assertEqual(self.citations(), [anchor])
        self.assert_legacy_untouched()

    def test_boot_checks_the_clock_but_a_legacy_diary_cannot_clear_an_a12_miss(self):
        def note(tier):
            def written(fx, daemon):
                fx.mm.daily._rows.append(_raw_row(
                    "day", "Old diary", date="2041-02-09", trust_tier=tier, type="daily_consolidation",
                    timestamp="2041-02-09T09:05:00+00:00",
                ))
                return nullcontext()
            return written

        for tier, clock, passes in (("lived", True, 0), ("untrusted", True, 1), ("lived", False, 1)):
            with self.subTest(diary=tier, clock=clock):
                _, on = self.both(hours=1.5, at=datetime(2041, 2, 9, 9), offline=timedelta(hours=7),
                                  clock=clock, trouble=note(tier))
                self.assertEqual((len(on.passes), on.rehearsed), (passes, on.turns))

    def test_short_outage_crossing_0300_counts_only_for_the_armed_clock(self):
        _, on = self.both(at=datetime(2041, 2, 9, 3, 10), offline=timedelta(minutes=15))
        self.assertEqual((on.passes, on.rehearsed), ([], on.turns))
        _, on = self.both(at=datetime(2041, 2, 9, 3, 10), offline=timedelta(minutes=5))
        self.assertEqual((on.passes, on.rehearsed), ([], []))

    @unittest.skipUnless(hasattr(time, "tzset"), "local clock transitions require tzset")
    def test_armed_clock_uses_the_offset_at_0300_across_both_dst_transitions(self):
        self.addCleanup(time.tzset)
        with patch.dict(os.environ, {"TZ": "CST6CDT,M3.2.0,M11.1.0"}):
            time.tzset()
            for shutdown, boot, missed, delay in (
                (datetime(2026, 3, 8, 1, 55), datetime(2026, 3, 8, 3, 10), True, 300),
                (datetime(2026, 11, 1, 1, 50), datetime(2026, 11, 1, 2, 5), False, 7800),
            ):
                with self.subTest(day=boot.date()):
                    due = self.daemon()._next_sleep_shadow(shutdown.astimezone())
                    self.assertEqual(due <= boot.astimezone(), missed)
                    self.assertEqual(due.timestamp() - shutdown.timestamp(), delay)

    def test_clock_tick_coalesces_a_boot_miss_and_does_not_publish_the_digest(self):
        anchor = self.birth()
        os.environ["MAEZ_LEGACY_CLOCK_SCHEDULES"] = "1"
        daemon = self.daemon()
        daemon.running = True
        daemon._last_owner_interaction_ts = time.time()
        ticks = []

        def advance(_seconds):
            ticks.append(_seconds)
            if len(ticks) == 1:
                daemon._last_owner_interaction_ts -= 3600
                clock.now.side_effect = lambda tz=None: datetime(2041, 2, 9, 3, 0, 59).astimezone(tz)
            daemon.running = len(ticks) < 3

        with (
            patch("daemon.maez_daemon.datetime", wraps=datetime) as clock,
            patch("time.sleep", side_effect=advance),
            patch("daemon.maez_daemon._run_reflection_synthesis_nightly") as reflection,
        ):
            clock.now.side_effect = lambda tz=None: datetime(2041, 2, 9, 2, 59, 59).astimezone(tz)
            daemon._sleep_shadow_loop(datetime(2041, 2, 8, 2).astimezone())
        self.assertEqual(self.citations(), [anchor])
        receipts = [json.loads(s) for s in self.paths.receipts_path.read_text().splitlines()]
        self.assertEqual(sum(r["event"] == "span_planned" for r in receipts), 1)
        reflection.assert_not_called()
        self.assert_legacy_untouched()

    def test_nonlocal_endpoint_never_triggers_fallback(self):
        self.birth()
        with patch.dict(os.environ, {"MAEZ_PRIMARY_BASE_URL": "https://fixture.invalid/v1"}):
            self.daemon()._run_scheduled_sleep_shadow()
        self.brain.assert_not_called()
        self.assertEqual(self.cursor(), 0)
        self.assertFalse(self.paths.episode_digests_db_path.exists())
        self.assert_legacy_untouched()

    def test_raw_id_is_not_a_ledger_citation_even_at_the_correct_position(self):
        self.birth()
        self.brain.side_effect = None
        self.brain.return_value = json.dumps({
            "episode_digest": "Unsupported",
            "row_citations": [{"turn_id": "old-dialogue", "chain_position": 1}],
            "wondering_candidates": [],
        })
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertEqual(self.cursor(), 0)
        self.assertFalse(self.paths.episode_digests_db_path.exists())
        self.brain.assert_called_once()
        self.assert_legacy_untouched()

    def test_nonbirth_anchor_is_not_an_eligible_ledger(self):
        self.write('{"event":"different"}', birth=True)
        self.daemon()._run_scheduled_sleep_shadow()
        self.assertFalse(self.paths.spine_db_path.exists())
        self.brain.assert_not_called()
        self.assert_legacy_untouched()

    def test_flag_off_preserves_legacy_bytes_and_outside_isolation_with_manual_flags_on(self):
        from datetime import datetime, timezone
        from uuid import UUID

        self.birth()
        os.environ.pop(_SCHEDULE)
        fixed = datetime(2041, 2, 9, 7, tzinfo=timezone.utc)
        self.mm._LAST_CONSOLIDATION_FILE.write_text("2041-02-08T07:00:00+00:00")
        self.mm._LAST_EXTERNAL_CONSOLIDATION_FILE.write_text("2041-02-08T07:00:00+00:00")
        for r in self.mm.raw._rows:
            r["metadata"]["timestamp"] = "2041-02-09T06:00:00+00:00"
        with (
            patch("memory.memory_manager.datetime", wraps=datetime) as clock,
            patch("uuid.uuid4", return_value=UUID(int=1)),
            patch("core.memory_scoring.get_stats"),
            patch("core.memory_scoring.promotion_score", return_value=0.0),
            patch("core.memory_scoring.mark_consolidated") as mark,
            patch.object(self.mm, "migrate_wings", return_value=0),
        ):
            clock.now.return_value = fixed
            summary = self.daemon()._run_consolidation_pass(
                allow_expand_48h=False, emit_owner_digests=False,
            )
        self.assertEqual(summary, "Legacy diary")
        mark.assert_called_once_with("old-dialogue")
        self.assertEqual(self.watermarks(), (fixed.isoformat().encode(),) * 2)
        self.assertNotIn("Route description", str(self.diary.call_args))
        self.assertNotIn("blue route", str(self.outside.call_args))
        self.assertEqual(self.mm.daily.get()["documents"], ["Legacy diary"])
        self.assertEqual(self.mm.external_digests.get()["documents"], ["Outside"])
        self.assertEqual(self.mm.external_digests.get()["metadatas"][0]["trust_tier"], "untrusted")
        self.assertFalse(self.paths.spine_db_path.parent.exists())
        self.assertFalse(self.paths.receipts_path.exists())
        self.brain.assert_not_called()

    def test_busy_organic_polls_wait_without_spending_the_idle_opportunity(self):
        from core.cognition.organic_rhythm import OrganicRhythm

        anchor = self.birth()
        rhythm = OrganicRhythm(self.root / "rhythm.json")
        rhythm.consecutive_failures, rhythm.last_consolidation_ts = 1, time.time() - 1800
        daemon = self.daemon()
        daemon.running, daemon._organic_rhythm = True, rhythm
        pressure = {"strain": 0.0}
        organ = SimpleNamespace(_cached_nm_snapshot=pressure)
        ticks = []

        def advance(seconds):
            ticks.append(seconds)
            if len(ticks) == 1:  # live rhythm cooldown, twice as long after a failure
                self.brain.assert_not_called()
                rhythm.last_consolidation_ts = 0.0
                pressure["strain"] = 0.9
            if len(ticks) == 2:  # busy host
                self.brain.assert_not_called()
                pressure["strain"] = 0.0
                daemon._last_owner_interaction_ts = time.time() - 600
            if len(ticks) == 3:  # still too soon for A12
                self.brain.assert_not_called()
                daemon._last_owner_interaction_ts -= 3600
            if len(ticks) == 4:  # next idle poll, append more during cooldown
                self.brain.assert_called_once()
                self.write("The later train is delayed.")
            if len(ticks) == 6:
                daemon.running = False

        with (
            patch("core.plastic.bridge.live_plastic_active", return_value=True),
            patch("core.plastic.bridge.get_live_plastic_organ", return_value=organ),
            patch("time.sleep", side_effect=advance),
        ):
            daemon._sleep_shadow_loop()
        self.brain.assert_called_once()
        self.assertEqual(self.citations(), [anchor])
        self.assert_legacy_untouched()
