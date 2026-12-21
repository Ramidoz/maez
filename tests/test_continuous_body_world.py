"""The Continuous Living Body: one unbroken life in a body that heats, lags and is pushed.

Most tests live in the synthetic twin (virtual clock, no load on the host). A few
short ones touch the real body: they burn a handful of spare processors for a
second or two, well under the thermal cap, and write nothing anywhere.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import os
import subprocess
import sys
import threading
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
WORLD_FILE = ROOT / "core" / "plastic" / "continuous_body_world.py"


def _load():
    spec = importlib.util.spec_from_file_location("continuous_body_world", WORLD_FILE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


cb = sys.modules.get("continuous_body_world") or _load()


def twin(**kw):
    kw.setdefault("outside_background", 0.0)
    return cb.SyntheticBodyWorld(**kw)


def action_for(world, *muscles):
    return world.referee_action_muscles().index(tuple(int(m in muscles) for m in range(3)))


def hold(world, action, ticks):
    return [world.step(action) for _ in range(ticks)]


def warmth(world, tick, cluster):
    """Mean of one cluster's thermometers, in degrees."""
    return (
        float(np.mean(tick.values[list(world.referee_cluster_thermal_indices()[cluster])])) / 1000
    )


def dead(pid):
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return True
    return text.rsplit(")", 1)[-1].split()[0] in ("Z", "X")


def all_dead(pids, patience=3.0):
    deadline = time.monotonic() + patience
    while time.monotonic() < deadline:
        if all(dead(p) for p in pids):
            return True
        time.sleep(0.01)
    return False


class ContractTests(unittest.TestCase):
    def test_the_module_is_a_leaf(self):
        code = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('w', {str(WORLD_FILE)!r})\n"
            "m = importlib.util.module_from_spec(spec); sys.modules['w'] = m\n"
            "spec.loader.exec_module(m)\n"
            "bad = [n for n in sys.modules if n.split('.')[0] in ('torch', 'core', 'transformers')]\n"
            "print(bad)\n"
        )
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True, check=True
        )
        self.assertEqual(done.stdout.strip(), "[]")

    def test_a_child_that_cannot_tie_itself_to_its_parent_refuses_to_live(self):
        broken = (
            "import ctypes\n"
            "class _Lib:\n"
            "    def prctl(self, *args):\n"
            "        return -1\n"
            "ctypes.CDLL = lambda *a, **k: _Lib()\n"
        )
        for prelude, alive in ((broken, False), ("", True)):
            done = subprocess.run(
                [sys.executable, "-I", "-B", "-c", prelude + cb._CHILD_HEAD, str(os.getpid())],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(done.returncode == 0, alive, done.stderr)
        self.assertIn("PR_SET_PDEATHSIG", done.stderr + cb._CHILD_HEAD)

    def test_a_muscle_is_one_processor_of_plain_arithmetic(self):
        # two processors of matrix products each read 63 C with a mild outside load
        # beside them, 5 C under the cap; one of plain arithmetic reads 45, and 49 so
        self.assertEqual(cb.MUSCLE_CORES, ((16,), (20,), (24,)))
        self.assertEqual(cb.OUTSIDE_CORES, ((18, 19), (22, 23), (26, 27)))
        for source in (cb._MUSCLE_SRC, cb._OUTSIDE_SRC):
            self.assertNotIn("numpy", source)
            self.assertNotIn(" @ ", source)
            self.assertNotIn("threading", source)  # threads of arithmetic would share one processor
        self.assertIn("x = (x * 1.0000001 + 0.0000003) % 1000.0", cb._MUSCLE_SRC)

    def test_the_cap_is_the_limit_the_processor_itself_declares(self):
        # 68 C was a margin somebody chose; a frozen tutor thinking on sixteen
        # processors reached it in nine seconds. The kernel says what the limit is.
        self.assertEqual((cb.PREFLIGHT_CAP_C, cb.ABORT_CAP_C), (60.0, 80.0))
        real = cb._HWMON
        with tempfile.TemporaryDirectory(prefix="cbw_hwmon_") as folder:
            root = Path(folder)

            def sensor(name, chip, **files):
                (root / name).mkdir()
                (root / name / "name").write_text(chip + "\n")
                for file, text in files.items():
                    (root / name / file).write_text(text)

            cb._HWMON = root
            try:
                self.assertIsNone(cb.hardware_temp_max_c())  # nothing there at all
                sensor("hwmon0", "nvme", temp1_max="70000\n")  # not the processor
                self.assertIsNone(cb.hardware_temp_max_c())
                sensor(
                    "hwmon5",
                    "coretemp",
                    temp1_max="84000\n",
                    temp2_max="80000\n",
                    temp3_max="not a number\n",
                    temp4_max="0\n",  # no limit declared is not a limit of zero
                    temp2_crit="100000\n",
                    temp2_input="31000\n",
                )
                self.assertEqual(cb.hardware_temp_max_c(), 80.0)  # the lowest any core declares
                for file in (root / "hwmon5").glob("temp[12]_max"):
                    file.unlink()
                self.assertIsNone(cb.hardware_temp_max_c())
            finally:
                cb._HWMON = real

    def test_the_skull_watches_between_ticks_and_kills_at_the_cap(self):
        procs = [subprocess.Popen(["sleep", "30"]) for _ in range(2)]
        readings = iter([[30.0, 41.0], [35.0, 39.0], [44.0, 70.5]])
        try:
            skull = cb.ThermalSkull(
                lambda: next(readings, [70.5]),
                68.0,
                lambda: [p.kill() for p in procs],
                period=0.02,
            )
            self.assertIsNone(skull.tripped)
            skull.start()
            self.assertTrue(all_dead([p.pid for p in procs]))  # nobody asked the world anything
            self.assertIn("70.5", skull.tripped)
            self.assertIn("68.0", skull.tripped)
            self.assertEqual(skull.peak_c, 70.5)
            skull.stop()
            self.assertFalse(skull.is_alive())
        finally:
            for p in procs:
                p.kill()
                p.wait()
        # being unable to look is not coolness
        killed = []

        def blind():
            raise OSError("the thermometer is gone")

        skull = cb.ThermalSkull(blind, 68.0, lambda: killed.append(1), period=0.02)
        skull.start()
        deadline = time.monotonic() + 3
        while skull.tripped is None and time.monotonic() < deadline:
            time.sleep(0.01)
        skull.stop()
        self.assertIn("gone", skull.tripped)
        self.assertEqual(killed, [1])  # once, however long it goes on watching
        # a cool life is left alone, and its warmest moment is still remembered
        temps = iter([[31.0], [47.0], [33.0]])
        skull = cb.ThermalSkull(lambda: next(temps, [30.0]), 68.0, lambda: killed.append(2), 0.01)
        skull.start()
        time.sleep(0.2)
        skull.stop()
        self.assertEqual((skull.tripped, skull.peak_c, killed), (None, 47.0, [1]))
        self.assertEqual(cb.SKULL_PERIOD_SECONDS, 0.25)

    def test_there_is_no_way_to_start_the_life_again(self):
        for cls in (cb.SyntheticBodyWorld, cb.RealContinuousBodyWorld):
            names = [n for n in dir(cls) if "reset" in n.lower() or "restart" in n.lower()]
            self.assertEqual(names, [])

    def test_a_tick_is_all_the_mind_is_ever_handed(self):
        self.assertEqual(
            [f.name for f in dataclasses.fields(cb.BodyTick)], ["tick", "action", "dt", "values"]
        )
        with twin(seed=3) as world:
            self.assertEqual((world.n_actions, world.n_channels), (8, 64))
            first, second = world.step(0), world.step(5)
            self.assertEqual((first.tick, second.tick, second.action), (0, 1, 5))
            self.assertEqual(second.values.shape, (64,))
            self.assertEqual(second.values.dtype, np.float64)
            self.assertAlmostEqual(second.dt, 0.5, delta=0.05)
            self.assertEqual(world.tick_count, 2)
            public = [n for n in dir(world) if not n.startswith(("_", "referee_"))]
            self.assertEqual(
                sorted(public),
                ["close", "n_actions", "n_channels", "step", "tick_count", "tick_seconds"],
            )

    def test_action_numbers_say_nothing_about_what_they_drive(self):
        maps = set()
        for seed in range(8):
            with twin(seed=seed) as world:
                muscles = world.referee_action_muscles()
                self.assertEqual(len(set(muscles)), 8)
                self.assertEqual(muscles[world.referee_idle_action()], (0, 0, 0))
                maps.add(muscles)
        self.assertGreater(len(maps), 4)

    def test_channel_order_says_nothing_either(self):
        with twin(seed=1) as a, twin(seed=2) as b:
            self.assertNotEqual(a.referee_thermal_indices(), b.referee_thermal_indices())
            self.assertEqual(len(a.referee_ledger()), 64)

    def test_a_wrong_action_is_refused_and_the_life_goes_on(self):
        with twin() as world:
            world.step(0)
            for bad in (-1, 8, 1.0, True, None):
                with self.assertRaises(ValueError):
                    world.step(bad)
            self.assertEqual(world.step(1).tick, 1)


class TwinPhysicsTests(unittest.TestCase):
    """The numbers are the ones measured on the real processors."""

    def test_a_muscle_heats_its_own_cluster_fast_and_the_others_a_little(self):
        with twin(seed=4) as world:
            idle = world.referee_idle_action()
            base = hold(world, idle, 8)[-1]
            early = hold(world, action_for(world, 0), 3)[-1]
            late = hold(world, action_for(world, 0), 17)[-1]
            rise = warmth(world, late, 0) - warmth(world, base, 0)
            self.assertTrue(15 <= rise <= 20, rise)
            share = (warmth(world, early, 0) - warmth(world, base, 0)) / rise
            self.assertTrue(0.3 <= share <= 0.9, share)
            for other in (1, 2):
                bleed = warmth(world, late, other) - warmth(world, base, other)
                self.assertTrue(1.5 <= bleed <= 8, bleed)
            cooled = hold(world, idle, 12)[-1]
            self.assertLess(warmth(world, cooled, 0) - warmth(world, base, 0), 5)

    def test_an_outside_load_heats_the_very_same_thermometers_and_adds_up(self):
        def settled(muscle, outside):
            with twin(seed=4) as world:
                base = warmth(world, hold(world, world.referee_idle_action(), 8)[-1], 0)
                if outside:
                    world.referee_trigger_outside_gust((1, 0, 0), 60.0)
                act = action_for(world, 0) if muscle else world.referee_idle_action()
                return warmth(world, hold(world, act, 20)[-1], 0) - base

        mine, theirs, both = settled(1, 0), settled(0, 1), settled(1, 1)
        self.assertTrue(15 <= theirs <= 20, theirs)
        self.assertTrue(20 <= both <= 25, both)
        # far less than the plain sum: the two share one cluster's warm spot
        self.assertLess(both, mine + theirs - 8)
        self.assertGreater(both, max(mine, theirs) + 3)

    def test_the_twin_reads_what_one_scalar_processor_per_muscle_read_on_the_desktop(self):
        # measured: idle 28-30 C; a muscle alone 45; an outside load alone 43-46; both
        # 49; a muscle with the two clusters beside it loaded 47-49
        def reads(muscle, mask):
            with twin(seed=4) as world:
                hold(world, world.referee_idle_action(), 8)
                if any(mask):
                    world.referee_trigger_outside_gust(mask, 60.0)
                act = action_for(world, 0) if muscle else world.referee_idle_action()
                return warmth(world, hold(world, act, 24)[-1], 0)

        self.assertTrue(27 <= reads(0, (0, 0, 0)) <= 30)
        alone = reads(1, (0, 0, 0))
        self.assertTrue(43 <= alone <= 47, alone)
        self.assertTrue(43 <= reads(0, (1, 0, 0)) <= 47)
        self.assertTrue(48 <= reads(1, (1, 0, 0)) <= 52)
        beside = reads(1, (0, 1, 1)) - alone
        self.assertTrue(2 <= beside <= 6, beside)

    def test_the_worst_corner_is_as_warm_as_the_real_body_was_and_no_warmer(self):
        # measured on the desktop: everything this exam can do at once read 58-61 C,
        # a safe way below the 80 C the processor itself declares as its limit
        with twin(seed=4) as world:
            hold(world, action_for(world, 0, 1, 2), 60)
            self.assertTrue(49 <= world.referee_max_temp_c() <= 56, world.referee_max_temp_c())
        for seed in range(6):
            with twin(seed=seed) as world:
                world.referee_trigger_outside_gust((1, 1, 1), 600.0)
                hold(world, action_for(world, 0, 1, 2), 240)  # two minutes of everything at once
                self.assertTrue(55 <= world.referee_max_temp_c() <= 60, world.referee_max_temp_c())

    def test_the_hottest_moment_of_the_life_is_remembered(self):
        with twin(seed=4) as world:
            hold(world, action_for(world, 0, 1, 2), 20)
            peak = world.referee_temp_now_c()
            self.assertGreater(peak, 45)
            hold(world, world.referee_idle_action(), 40)
            self.assertLess(world.referee_temp_now_c(), peak - 10)
            self.assertGreaterEqual(world.referee_max_temp_c(), peak)
            self.assertEqual(
                world.referee_life_integrity()["max_temp_c"], world.referee_max_temp_c()
            )
        self.assertGreaterEqual(world.referee_max_temp_c(), peak)  # and after the life is over

    def test_thermometers_are_coarse_and_refresh_about_once_a_second(self):
        with twin(seed=5) as world:
            ticks = hold(world, world.referee_idle_action(), 4)
            for k in range(40):
                ticks += hold(world, action_for(world, k % 3), 3)
            kinds = [entry["kind"] for entry in world.referee_ledger()]
            thermal = list(world.referee_thermal_indices())
            self.assertEqual(thermal, [i for i, k in enumerate(kinds) if k.startswith("thermal")])
            readings = np.array([t.values[thermal] for t in ticks])
            steady = [n for n, i in enumerate(thermal) if "firmware" not in kinds[i]]
            self.assertEqual(len(steady), 19)
            self.assertTrue(np.all(np.isfinite(readings[:, steady])))
            self.assertTrue(np.all(readings[np.isfinite(readings)] % 1000 == 0))
            hot = list(world.referee_cluster_thermal_indices()[0])[0]
            series = np.array([t.values[hot] for t in ticks])
            changes = int(np.count_nonzero(np.diff(series)))
            self.assertGreater(changes, 10)
            self.assertLessEqual(changes, len(series) // 2 + 2)

    def test_counters_only_ever_grow_and_only_one_cluster_has_any(self):
        with twin(seed=6) as world:
            kinds = [entry["kind"] for entry in world.referee_ledger()]
            busy = [i for i, k in enumerate(kinds) if k.startswith("counter:busy")]
            self.assertEqual([kinds[i] for i in busy], ["counter:busy:cluster2"])
            counters = [i for i, k in enumerate(kinds) if k.startswith("counter")]
            self.assertGreaterEqual(len(counters), 4)
            rest = hold(world, world.referee_idle_action(), 10)
            work = hold(world, action_for(world, 2), 10)
            other = hold(world, action_for(world, 0, 1), 10)
            everything = np.array([t.values[counters] for t in rest + work + other])
            self.assertTrue(np.all(np.diff(everything, axis=0) >= 0))

            def gained(ticks):
                return ticks[-1].values[busy[0]] - ticks[0].values[busy[0]]

            self.assertGreater(gained(work), 20 * max(gained(rest), 1.0))
            self.assertLess(gained(other), gained(work) / 20)

    def test_some_channels_are_flat_some_noisy_and_some_often_silent(self):
        with twin(seed=7) as world:
            kinds = [entry["kind"] for entry in world.referee_ledger()]
            ticks = hold(world, world.referee_idle_action(), 60)
            values = np.array([t.values for t in ticks])
            for prefix, wanted in (("flat", 3), ("noise", 3), ("thermal:firmware", 3), ("fan", 1)):
                self.assertGreaterEqual(sum(k.startswith(prefix) for k in kinds), wanted, prefix)
            flat = [i for i, k in enumerate(kinds) if k.startswith("flat")]
            self.assertTrue(np.all(values[:, flat] == values[0, flat]))
            noisy = [i for i, k in enumerate(kinds) if k.startswith("noise")]
            self.assertTrue(np.all(np.std(values[:, noisy], axis=0) > 0))
            sparse = [i for i, k in enumerate(kinds) if k.startswith(("thermal:firmware", "fan"))]
            missing = np.isnan(values[:, sparse]).mean(axis=0)
            self.assertTrue(np.all((missing > 0.3) & (missing < 0.98)), missing)
            self.assertFalse(np.isnan(values[:, noisy]).any())

    def test_the_same_seed_and_the_same_actions_give_the_same_life(self):
        def life(seed):
            with twin(seed=seed) as world:
                for k in range(40):
                    world.step((k * 3) % 8)
                return world.referee_chain_digest()

        self.assertEqual(life(9), life(9))
        self.assertNotEqual(life(9), life(10))


class TwinOracleTests(unittest.TestCase):
    def test_the_twin_can_tell_the_referee_its_expected_future_without_living_it(self):
        with twin(seed=4) as world:
            idle, zero = world.referee_idle_action(), action_for(world, 0)
            hold(world, idle, 8)
            head, before = world.referee_chain_digest(), world.step(idle)
            hot = list(world.referee_cluster_thermal_indices()[0])
            ahead = world.referee_oracle_forecast([zero] * 8, [0.5] * 8)
            self.assertEqual(ahead.shape, (8, 64))
            self.assertTrue(np.isfinite(ahead).all())
            calm = world.referee_oracle_forecast([idle] * 8, [0.5] * 8)
            moved = world.referee_oracle_forecast([zero] * 8, [0.5] * 8, wiring=(1, 2, 0))
            self.assertLess(np.abs(calm[-1, hot] - before.values[hot]).max(), 2500)
            self.assertLess(np.abs(moved[-1, hot] - before.values[hot]).max(), 6000)
            self.assertEqual(world.tick_count, 9)  # asking is not living
            lived = hold(world, zero, 8)
            self.assertLess(np.abs(ahead[-1, hot] - lived[-1].values[hot]).max(), 2500)
            self.assertGreater(lived[-1].values[hot[0]] - before.values[hot[0]], 15000)
            self.assertEqual(cb.replay_chain([before, *lived]), cb.replay_chain([before, *lived]))
            self.assertNotEqual(world.referee_chain_digest(), head)
            world.referee_trigger_outside_gust((1, 0, 0), 60.0)
            hold(world, idle, 2)
            kept = world.referee_oracle_forecast([idle] * 8, [0.5] * 8)
            dropped = world.referee_oracle_forecast([idle] * 8, [0.5] * 8, keep_outside=False)
            self.assertGreater(kept[-1, hot[0]] - dropped[-1, hot[0]], 10000)

    def test_asking_the_oracle_never_changes_the_life_that_follows(self):
        def life(ask):
            with twin(seed=9) as world:
                for k in range(30):
                    if ask:
                        world.referee_oracle_forecast([k % 8] * 5, [0.5] * 5)
                    world.step((k * 3) % 8)
                return world.referee_chain_digest()

        self.assertEqual(life(False), life(True))


class UnbrokenLifeTests(unittest.TestCase):
    def test_every_tick_is_chained_to_all_the_ticks_before_it(self):
        with twin(seed=2) as world:
            ticks = [world.step(k % 8) for k in range(30)]
            head = world.referee_chain_digest()
        self.assertEqual(cb.replay_chain(ticks), head)
        self.assertEqual(cb.replay_chain([]), cb.GENESIS)
        for where in (0, 17, 29):
            t = ticks[where]
            nudged = t.values.copy()
            nudged[0] = np.nextafter(nudged[0], np.inf) if np.isfinite(nudged[0]) else 0.0
            for forged in (
                dataclasses.replace(t, values=nudged),
                dataclasses.replace(t, action=(t.action + 1) % 8),
                dataclasses.replace(t, dt=t.dt + 1e-9),
            ):
                changed = [*ticks[:where], forged, *ticks[where + 1 :]]
                self.assertNotEqual(cb.replay_chain(changed), head)
        self.assertNotEqual(cb.replay_chain(ticks[1:]), head)

    def test_the_muscles_are_rewired_in_place_and_nothing_else_changes(self):
        with twin(seed=4) as world:
            self.assertEqual(world.referee_wiring(), (0, 1, 2))
            idle, zero = world.referee_idle_action(), action_for(world, 0)
            base = hold(world, idle, 8)[-1]
            before = hold(world, zero, 12)[-1]
            hold(world, idle, 12)
            outside, ledger = world.referee_outside_pid(), world.referee_ledger()
            self.assertEqual(world.referee_rewire_muscles_in_place(), (1, 2, 0))
            after = hold(world, zero, 12)[-1]
            self.assertEqual(after.tick, 43)  # the clock never stopped
            self.assertGreater(warmth(world, before, 0) - warmth(world, base, 0), 15)
            self.assertLess(warmth(world, after, 0) - warmth(world, base, 0), 9)
            self.assertGreater(warmth(world, after, 1) - warmth(world, base, 1), 15)
            self.assertEqual(world.referee_outside_pid(), outside)
            self.assertEqual(world.referee_ledger(), ledger)
            self.assertEqual(world.referee_action_muscles()[zero], (1, 0, 0))
            life = world.referee_life_integrity()
            self.assertEqual((life["resets"], life["rewirings"], life["tick_count"]), (0, 1, 44))
            self.assertTrue(life["outside_pid_alive"] and life["muscle_pids_unchanged"])
            world.referee_rewire_muscles_in_place()
            self.assertEqual(world.referee_rewire_muscles_in_place(), (0, 1, 2))

    def test_the_outside_world_is_another_process_with_its_own_sealed_journal(self):
        with twin(seed=1) as world:
            pid = world.referee_outside_pid()
            self.assertNotIn(pid, (os.getpid(), os.getppid()))
            self.assertFalse(dead(pid))
            hold(world, 0, 4)
            world.referee_trigger_outside_gust((0, 1, 1), 2.0)
            hold(world, 0, 8)
            journal = world.referee_outside_journal()
            seal = world.referee_outside_seal()
            self.assertTrue(cb.verify_journal(journal, seal))
            self.assertEqual(seal, {"length": 3, "head": journal[-1]["hash"]})
            self.assertEqual([e["cause"] for e in journal], ["birth", "gust", "expiry"])
            self.assertEqual([tuple(e["mask"]) for e in journal], [(0, 0, 0), (0, 1, 1), (0, 0, 0)])
            self.assertEqual(journal[0]["pid"], pid)
            # a journal cut short is a whole chain of its own: only the seal can tell
            self.assertFalse(cb.verify_journal(journal[:-1], seal))
            self.assertFalse(cb.verify_journal(journal[:1], seal))
            self.assertFalse(cb.verify_journal(journal, {**seal, "length": 2}))
            self.assertFalse(cb.verify_journal(journal, {**seal, "head": journal[0]["hash"]}))
            self.assertFalse(cb.verify_journal(journal, None))
            self.assertFalse(cb.verify_journal(journal, {}))
            life = world.referee_life_integrity()
            self.assertTrue(life["outside_journal_valid"])
            self.assertEqual(life["outside_journal_length"], 3)
            self.assertEqual(life["outside_journal_head"], journal[-1]["hash"])
            masks = world.referee_outside_masks()
            self.assertEqual(len(masks), 12)
            self.assertEqual(masks[:4], [(0, 0, 0)] * 4)
            self.assertEqual(masks[4:8], [(0, 1, 1)] * 4)
            self.assertEqual(masks[9:], [(0, 0, 0)] * 3)
            forged = [dict(e) for e in journal]
            forged[1]["mask"] = [0, 0, 0]
            self.assertFalse(cb.verify_journal(forged, seal))
            self.assertFalse(cb.verify_journal(journal[1:], seal))
            for bad in ((1, 1), (0, 2, 0), "110"):
                with self.assertRaises(ValueError):
                    world.referee_trigger_outside_gust(bad, 1.0)

    def test_left_alone_the_outside_world_acts_when_it_pleases(self):
        with twin(seed=1, outside_background=0.5) as world:
            hold(world, world.referee_idle_action(), 120)
            causes = [e["cause"] for e in world.referee_outside_journal()]
            self.assertGreater(causes.count("ambient"), 3)
            self.assertGreater(sum(any(m) for m in world.referee_outside_masks()), 10)
            world.referee_set_outside_background(0.0)
            hold(world, world.referee_idle_action(), 20)
            quiet = len(world.referee_outside_journal())
            hold(world, world.referee_idle_action(), 60)
            self.assertEqual(len(world.referee_outside_journal()), quiet)
        with twin(seed=1, outside_background=0.5) as a, twin(seed=1, outside_background=0.5) as b:
            for world in (a, b):
                hold(world, world.referee_idle_action(), 120)
            self.assertNotEqual(a.referee_outside_masks(), b.referee_outside_masks())

    def test_stilling_the_outside_world_ends_a_load_it_had_already_begun(self):
        with twin(seed=2, outside_background=50.0) as world:
            idle = world.referee_idle_action()
            hold(world, idle, 3)
            self.assertTrue(any(world.referee_outside_masks()[-1]))  # it is loading, unasked
            world.referee_set_outside_background(0.0)
            hold(world, idle, 4)
            masks = world.referee_outside_masks()
            self.assertEqual(masks[-3:], [(0, 0, 0)] * 3)
            journal = world.referee_outside_journal()
            self.assertEqual(journal[-1]["cause"], "stilled")
            self.assertEqual(journal[-1]["mask"], [0, 0, 0])
            self.assertTrue(cb.verify_journal(journal, world.referee_outside_seal()))
            # a gust the referee asked for is the referee's to end, not the rate's
            world.referee_trigger_outside_gust((0, 1, 0), 30.0)
            world.referee_set_outside_background(0.0)
            hold(world, idle, 3)
            self.assertEqual(world.referee_outside_masks()[-1], (0, 1, 0))

    def test_a_gust_can_be_half_strength(self):
        def settled(half):
            with twin(seed=4) as world:
                base = warmth(world, hold(world, world.referee_idle_action(), 8)[-1], 0)
                world.referee_trigger_outside_gust((1, 0, 0), 60.0, half=half)
                rise = warmth(world, hold(world, world.referee_idle_action(), 20)[-1], 0) - base
                return rise, world.referee_outside_journal()[1]

        full, entry = settled(False)
        self.assertEqual((entry["mask"], entry["cores"]), ([1, 0, 0], [2, 0, 0]))
        half, entry = settled(True)
        self.assertEqual((entry["mask"], entry["cores"]), ([1, 0, 0], [1, 0, 0]))
        self.assertTrue(6 <= half <= 12, half)
        self.assertGreater(full, half + 5)

    def test_a_tutor_pause_idles_the_muscles_and_resets_nothing(self):
        with twin(seed=4) as world:
            base = hold(world, world.referee_idle_action(), 8)[-1]
            hot = hold(world, action_for(world, 0, 1, 2), 12)[-1]
            head = world.referee_chain_digest()
            self.assertEqual(world.referee_pause_for_tutor(lambda: "words"), "words")
            self.assertEqual((world.tick_count, world.referee_chain_digest()), (20, head))
            nxt = world.step(world.referee_idle_action())
            self.assertGreater(nxt.dt, 5.0)  # the pause is lived time, honestly reported
            self.assertEqual(nxt.tick, 20)
            self.assertLess(warmth(world, nxt, 0), warmth(world, hot, 0) - 10)
            self.assertLess(abs(warmth(world, nxt, 0) - warmth(world, base, 0)), 6)
            self.assertGreaterEqual(world.referee_cooldown_ticks, 6)
            with self.assertRaises(KeyError):
                world.referee_pause_for_tutor(lambda: {}["boom"])
            self.assertEqual(world.step(0).tick, 21)

    def test_a_load_of_the_outside_world_still_alive_means_not_everything_was_reaped(self):
        world = twin()
        self.assertEqual(world.referee_outside_burner_pids(), ())
        world.close()
        self.assertTrue(world.referee_outside_burners_dead())
        self.assertTrue(world.referee_children_reaped())
        straggler = subprocess.Popen(["sleep", "30"])
        try:
            world._burners = (cb._birth_mark(straggler.pid),)
            self.assertEqual(world.referee_outside_burner_pids(), (straggler.pid,))
            self.assertFalse(world.referee_outside_burners_dead())
            self.assertFalse(world.referee_children_reaped())
        finally:
            straggler.kill()
            straggler.wait()
        self.assertTrue(world.referee_outside_burners_dead())
        self.assertTrue(world.referee_children_reaped())
        # another process that later takes the same number is not the load come back
        world._burners = ((os.getpid(), "born at another time"),)
        self.assertTrue(world.referee_outside_burners_dead())
        # and a process whose birth could not be read is not known to be dead
        world._burners = ((os.getpid(), None),)
        self.assertFalse(world.referee_outside_burners_dead())

    def test_a_tutor_pause_takes_a_stop_it_never_needs_in_the_twin(self):
        with twin() as world:
            called = []
            self.assertEqual(world.referee_pause_for_tutor(lambda: 7, on_abort=called.append), 7)
            self.assertEqual(called, [])

    def test_closing_ends_everything_and_an_error_leaves_no_orphan(self):
        world = twin()
        pid = world.referee_outside_pid()
        world.step(0)
        self.assertFalse(world.referee_children_reaped())
        world.close()
        world.close()
        self.assertTrue(all_dead([pid]))
        self.assertTrue(world.referee_children_reaped())
        with self.assertRaises(RuntimeError):
            world.step(0)
        with self.assertRaises(ZeroDivisionError), twin() as other:
            pid = other.referee_outside_pid()
            1 / 0  # noqa: B018
        self.assertTrue(all_dead([pid]))

    def test_the_skull_stops_a_body_that_runs_too_hot(self):
        with self.assertRaises(cb.ThermalSafetyAbort):
            twin(preflight_cap_c=20.0)
        world = twin(seed=4, abort_cap_c=40.0)
        pid = world.referee_outside_pid()
        hold(world, world.referee_idle_action(), 4)
        self.assertLess(world.referee_max_temp_c(), 40.0)
        with self.assertRaises(cb.ThermalSafetyAbort) as caught:
            hold(world, action_for(world, 0, 1, 2), 20)
        self.assertIn("40.0", str(caught.exception))
        self.assertGreaterEqual(world.referee_max_temp_c(), 40.0)  # the reading that ended it
        self.assertTrue(all_dead([pid]))
        self.assertTrue(world.referee_children_reaped())
        with self.assertRaises(RuntimeError):
            world.step(0)


def _real_body_available():
    try:
        return set(range(16, 28)) <= os.sched_getaffinity(0) and cb.coretemp_available()
    except (AttributeError, OSError):
        return False


@unittest.skipUnless(_real_body_available(), "needs processors 16-27 and core thermometers")
class RealBodySmokeTests(unittest.TestCase):
    """About three seconds on the real desktop: brief, low priority, far below the cap."""

    def test_living_muscles_survive_a_rewiring_and_nothing_outlives_the_world(self):
        with cb.RealContinuousBodyWorld(seed=1, tick_seconds=0.1, outside_background=0.0) as world:
            self.assertEqual(world.n_channels, len(world.referee_ledger()))
            self.assertLessEqual(world.n_channels, 256)
            self.assertGreater(world.n_channels, 60)
            pids = world.referee_muscle_pids()
            outside = world.referee_outside_pid()
            burners = world.referee_outside_burner_pids()
            self.assertEqual(len(pids), 3)
            self.assertEqual(len(set(pids) | set(burners) | {outside, os.getpid()}), 11)
            cores = [os.sched_getaffinity(p) for p in pids]
            self.assertEqual(cores, [{16}, {20}, {24}])
            # the outside world's loads are processes of its own, one to a processor
            self.assertEqual(
                [os.sched_getaffinity(p) for p in burners], [{18}, {19}, {22}, {23}, {26}, {27}]
            )
            for burner in burners:
                stat = Path(f"/proc/{burner}/stat").read_text().rsplit(")", 1)[-1].split()
                self.assertEqual(int(stat[1]), outside)  # its parent
            self.assertEqual(
                {os.getpriority(os.PRIO_PROCESS, p) for p in (*pids, *burners, outside)}, {19}
            )
            clusters = world.referee_cluster_thermal_indices()
            self.assertEqual([len(c) for c in clusters], [4, 4, 4])
            self.assertTrue(set().union(*clusters) <= set(world.referee_thermal_indices()))
            ticks = hold(world, world.referee_idle_action(), 3)
            felt = np.array([t.values[[i for c in clusters for i in c]] for t in ticks])
            # Every sense was woken at birth, so the muscles are felt from the first tick
            # (a newborn stream alone would feel none of them for dozens of ticks). At
            # this test's hurried tick the sampler's duty budget still skips some reads.
            self.assertGreaterEqual(int(np.isfinite(felt[0]).sum()), 6, felt[0])
            self.assertTrue(np.isfinite(felt).any(axis=0).all(), felt)
            self.assertTrue(
                np.all((felt[np.isfinite(felt)] > 15000) & (felt[np.isfinite(felt)] < 68000))
            )
            ticks += hold(world, action_for(world, 0, 1, 2), 8)
            self.assertAlmostEqual(ticks[-1].dt, 0.1, delta=0.05)
            self.assertEqual(ticks[-1].values.shape, (world.n_channels,))
            seen = np.array([t.values for t in ticks])
            self.assertTrue(np.isfinite(seen).any(axis=0).sum() > 40)
            self.assertTrue(20.0 < world.referee_max_temp_c() < 68.0)
            self.assertEqual(world.referee_rewire_muscles_in_place(), (1, 2, 0))
            self.assertEqual(world.referee_muscle_pids(), pids)
            self.assertEqual([os.sched_getaffinity(p) for p in pids], [{20}, {24}, {16}])
            world.referee_trigger_outside_gust((1, 0, 0), 0.3)
            ticks += hold(world, world.referee_idle_action(), 6)
            journal = world.referee_outside_journal()
            self.assertTrue(cb.verify_journal(journal, world.referee_outside_seal()))
            self.assertEqual([e["cause"] for e in journal], ["birth", "gust", "expiry"])
            self.assertEqual(len(world.referee_outside_masks()), 17)
            self.assertEqual(cb.replay_chain(ticks), world.referee_chain_digest())
            life = world.referee_life_integrity()
            self.assertTrue(life["muscle_pids_unchanged"] and life["outside_pid_alive"])
            self.assertEqual((life["resets"], life["tick_count"]), (0, 17))
            self.assertEqual(world.referee_pause_for_tutor(lambda: 7), 7)
            self.assertEqual(world.step(world.referee_idle_action()).tick, 17)
        self.assertTrue(all_dead([*pids, *burners, outside]))
        self.assertTrue(world.referee_children_reaped())

    def test_a_skull_that_trips_while_a_tutor_thinks_stops_the_tutor_at_once(self):
        world = cb.RealContinuousBodyWorld(tick_seconds=0.1, outside_background=0.0)
        real = cb._read_core_temps
        tutor = subprocess.Popen(["sleep", "30"])  # a tutor that would think for half a minute
        stopped = []

        def stop():
            stopped.append(time.monotonic())
            tutor.kill()

        def fever():
            cb._read_core_temps = lambda: [41.0, 99.0]

        timer = threading.Timer(0.4, fever)
        try:
            pids = [*world.referee_muscle_pids(), *world.referee_outside_burner_pids()]
            began = time.monotonic()
            timer.start()
            with self.assertRaises(cb.ThermalSafetyAbort) as caught:
                world.referee_pause_for_tutor(tutor.wait, on_abort=stop)
            took = time.monotonic() - began
        finally:
            timer.cancel()
            cb._read_core_temps = real
            tutor.kill()
            tutor.wait()
        self.assertIn("99.0", str(caught.exception))
        self.assertEqual(len(stopped), 1)  # told once, by the skull, while the call still ran
        self.assertLess(took, 3.0)  # not the thirty seconds the call would have taken
        self.assertLess(stopped[0] - began, 1.5)
        self.assertTrue(all_dead(pids))
        self.assertTrue(world.referee_children_reaped())
        # a stop that itself fails changes nothing: the life still ends, and says why
        world = cb.RealContinuousBodyWorld(tick_seconds=0.1, outside_background=0.0)
        timer = threading.Timer(0.3, fever)
        try:
            timer.start()
            with self.assertRaises(cb.ThermalSafetyAbort):
                world.referee_pause_for_tutor(lambda: time.sleep(1.5), on_abort=lambda: 1 / 0)
        finally:
            timer.cancel()
            cb._read_core_temps = real
        self.assertTrue(world.referee_children_reaped())

    def test_the_outside_worlds_own_loads_are_counted_among_the_dead(self):
        with cb.RealContinuousBodyWorld(tick_seconds=0.1, outside_background=0.0) as world:
            burners = world.referee_outside_burner_pids()
            self.assertEqual(len(burners), 6)
            self.assertFalse(world.referee_outside_burners_dead())
            self.assertFalse(world.referee_children_reaped())
        # asked for after the life is over: they were noted at birth
        self.assertEqual(world.referee_outside_burner_pids(), burners)
        self.assertTrue(world.referee_outside_burners_dead())
        self.assertTrue(world.referee_children_reaped())
        self.assertTrue(all(dead(pid) for pid in burners))  # already, not in a while

    def test_the_real_body_takes_its_cap_from_the_processor(self):
        declared = cb.hardware_temp_max_c()
        self.assertTrue(70.0 <= declared <= 100.0, declared)
        real = cb.hardware_temp_max_c
        try:
            with cb.RealContinuousBodyWorld(tick_seconds=0.1, outside_background=0.0) as world:
                self.assertEqual(world._abort_cap, declared)
                self.assertEqual(world._skull._cap, declared)
            cb.hardware_temp_max_c = lambda: 72.0
            with cb.RealContinuousBodyWorld(tick_seconds=0.1, outside_background=0.0) as world:
                self.assertEqual((world._abort_cap, world._skull._cap), (72.0, 72.0))
            cb.hardware_temp_max_c = lambda: None  # undeclared: the constant stands in
            with cb.RealContinuousBodyWorld(tick_seconds=0.1, outside_background=0.0) as world:
                self.assertEqual((world._abort_cap, world._skull._cap), (80.0, 80.0))
            with cb.RealContinuousBodyWorld(tick_seconds=0.1, abort_cap_c=66.0) as world:
                self.assertEqual(world._skull._cap, 66.0)  # a caller may always ask for less
        finally:
            cb.hardware_temp_max_c = real

    def test_the_skull_refuses_a_hot_start_and_kills_on_a_hot_tick(self):
        with self.assertRaises(cb.ThermalSafetyAbort):
            cb.RealContinuousBodyWorld(preflight_cap_c=1.0)
        world = cb.RealContinuousBodyWorld(tick_seconds=0.1, abort_cap_c=1.0)
        pids = [
            *world.referee_muscle_pids(),
            *world.referee_outside_burner_pids(),
            world.referee_outside_pid(),
        ]
        self.assertEqual(len(pids), 10)
        with self.assertRaises(cb.ThermalSafetyAbort):
            world.step(world.referee_idle_action())
        self.assertTrue(all_dead(pids))
        self.assertTrue(world.referee_children_reaped())

    def test_the_skull_kills_between_ticks_and_the_next_call_says_so(self):
        world = cb.RealContinuousBodyWorld(tick_seconds=0.1, outside_background=0.0)
        real = cb._read_core_temps
        try:
            pids = [
                *world.referee_muscle_pids(),
                *world.referee_outside_burner_pids(),
                world.referee_outside_pid(),
            ]
            world.referee_trigger_outside_gust((1, 1, 1), 30.0)  # and the outside burns too
            world.step(action_for(world, 0))  # a muscle is burning, and nobody steps again
            self.assertLess(world.referee_max_temp_c(), 68.0)
            cb._read_core_temps = lambda: [41.0, 99.0]
            self.assertTrue(all_dead(pids, patience=3.0))
        finally:
            cb._read_core_temps = real
        for call in (
            lambda: world.step(world.referee_idle_action()),
            lambda: world.referee_pause_for_tutor(lambda: 1),
            lambda: world.referee_trigger_outside_gust((1, 0, 0), 1.0),
        ):
            with self.assertRaises(cb.ThermalSafetyAbort) as caught:
                call()
            self.assertIn("99.0", str(caught.exception))
        self.assertTrue(world.referee_children_reaped())
        self.assertEqual(world.referee_max_temp_c(), 99.0)

    def test_a_birth_that_fails_half_way_leaves_no_muscle_behind(self):
        real, born = cb._spawn, []

        def spawn(*args):
            if len(born) == 3:  # the outside world and two of the three muscles are alive
                raise OSError("no more processes")
            born.append(real(*args))
            return born[-1]

        cb._spawn = spawn
        try:
            with self.assertRaises(OSError):
                cb.RealContinuousBodyWorld(tick_seconds=0.1)
        finally:
            cb._spawn = real
        self.assertEqual(len(born), 3)
        self.assertTrue(all_dead([p.pid for p in born]))
        self.assertTrue(all(p.returncode is not None for p in born))

    def test_an_error_in_the_middle_of_a_life_leaves_no_orphan(self):
        with self.assertRaises(ZeroDivisionError):
            with cb.RealContinuousBodyWorld(tick_seconds=0.1) as world:
                pids = [
                    *world.referee_muscle_pids(),
                    *world.referee_outside_burner_pids(),
                    world.referee_outside_pid(),
                ]
                world.step(action_for(world, 1))
                1 / 0  # noqa: B018
        self.assertTrue(all_dead(pids))

    def test_processors_outside_the_sandbox_are_refused(self):
        with self.assertRaises(ValueError):
            cb.RealContinuousBodyWorld(muscle_cores=((0,), (20,), (24,)))
        with self.assertRaises(ValueError):  # a muscle is one processor, never two
            cb.RealContinuousBodyWorld(muscle_cores=((16, 17), (20, 21), (24, 25)))


if __name__ == "__main__":
    unittest.main()
