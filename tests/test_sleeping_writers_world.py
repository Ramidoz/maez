"""The Four Sleeping Writers world, on the real kernel.

Every test here drives real ``renameat2(RENAME_EXCHANGE)``, four real child
processes holding real file descriptors, and real ``inotify``. Nothing is written
outside a temporary directory, and no child process may outlive its test. The
module is loaded by file path, so no ``core`` package import runs.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib.util
import itertools
import os
import random
import sys
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "core" / "plastic" / "sleeping_writers_world.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sw = _load("sleeping_writers_world_under_test", MODULE)
SLOTS = ("slot_0", "slot_1", "slot_2", "slot_3")
EMPTY = (b"", b"", b"", b"")


def _children():
    """Live (non-reaped) direct children of this process, straight from the kernel."""
    found = set()
    for task in Path("/proc/self/task").iterdir():
        found.update(int(pid) for pid in (task / "children").read_text().split())
    return found


def _alive(pid):
    return Path(f"/proc/{pid}").exists()


def _inversions(perm):
    return sum(perm[i] > perm[j] for i in range(4) for j in range(i + 1, 4))


def _simulate(history, swaps):
    """Slot -> writer after ``history``, by pure arithmetic (writes change nothing)."""
    perm = [0, 1, 2, 3]
    for action in history:
        if action in swaps:
            j = swaps.index(action)
            perm[j], perm[j + 1] = perm[j + 1], perm[j]
    return tuple(perm)


class WorldCase(unittest.TestCase):
    def setUp(self):
        self.before = _children()
        self.env = sw.SleepingWritersEnv(seed=3)
        self.addCleanup(self.env.close)
        self.swaps = self.env.referee_swap_actions()
        self.writes = self.env.referee_write_actions()


class ContractTests(WorldCase):
    def test_public_surface(self):
        env = self.env
        self.assertEqual(env.n_actions, 7)
        self.assertEqual(env.action_ids, (0, 1, 2, 3, 4, 5, 6))
        self.assertEqual(env.outcome_ids, ("none", *SLOTS))
        self.assertEqual(env.physics, "fd")
        self.assertEqual(env.interaction_count, 0)

    def test_observation_is_frozen_and_carries_nothing_but_the_visible(self):
        obs = self.env.reset()
        self.assertEqual(
            [f.name for f in dataclasses.fields(sw.Observation)],
            ["ok", "outcome_id", "file_bytes"],
        )
        self.assertEqual(obs, sw.Observation(True, "none", EMPTY))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            obs.ok = False
        after = self.env.step(self.writes[2], b"hello")
        self.assertIsInstance(after.ok, bool)
        self.assertIsInstance(after.outcome_id, str)
        self.assertTrue(all(isinstance(b, bytes) for b in after.file_bytes))
        self.assertEqual(len(after.file_bytes), 4)

    def test_four_real_child_processes_hold_the_files(self):
        pids = self.env.worker_pids
        self.assertEqual(len(set(pids)), 4)
        self.assertNotIn(os.getpid(), pids)
        self.assertEqual(_children() - self.before, set(pids))
        self.env.reset()
        for pid in pids:
            stat = Path(f"/proc/{pid}/stat").read_text()
            self.assertEqual(int(stat.rsplit(")", 1)[1].split()[1]), os.getpid())  # our child
            held = {os.readlink(link) for link in Path(f"/proc/{pid}/fd").iterdir()}
            self.assertEqual(len([path for path in held if Path(path).name in SLOTS]), 1)

    def test_seven_opaque_actions_are_a_seeded_shuffle_of_three_swaps_and_four_writers(self):
        self.assertEqual(sorted(self.swaps + self.writes), list(range(7)))
        mappings = set()
        for seed in range(12):
            with sw.SleepingWritersEnv(seed=seed) as env:
                roles = (env.referee_swap_actions(), env.referee_write_actions())
                self.assertEqual(sorted(roles[0] + roles[1]), list(range(7)))
                mappings.add(roles)
            with sw.SleepingWritersEnv(seed=seed) as again:
                self.assertEqual(
                    (again.referee_swap_actions(), again.referee_write_actions()), roles
                )
        self.assertGreater(len(mappings), 6)

    def test_invalid_use_is_refused(self):
        for bad in (-1, 7, "0", None, True, 1.0):
            with self.assertRaises(ValueError):
                self.env.step(bad)
        with self.assertRaises(ValueError):
            self.env.step(self.writes[0], b"")
        with self.assertRaises(ValueError):
            self.env.reset(physics="magic")
        with self.assertRaises(ValueError):
            sw.SleepingWritersEnv(physics="magic")
        self.assertEqual(self.env.interaction_count, 0)
        self.assertEqual(_children() - self.before, set(self.env.worker_pids))


class PhysicsTests(WorldCase):
    def test_a_swap_is_invisible(self):
        self.env.reset()
        for action in (*self.swaps, *self.swaps[::-1], self.swaps[1]):
            obs = self.env.step(action)
            self.assertEqual(obs, sw.Observation(True, "none", EMPTY))
        self.assertEqual(self.env.interaction_count, 7)

    def test_before_any_swap_each_writer_lands_in_its_own_file(self):
        for writer, action in enumerate(self.writes):
            self.env.reset()
            obs = self.env.step(action, b"abc")
            self.assertEqual(obs.outcome_id, f"slot_{writer}")
            expected = [b""] * 4
            expected[writer] = b"abc"
            self.assertEqual(obs.file_bytes, tuple(expected))

    def test_an_open_descriptor_follows_its_file_through_an_exchange(self):
        self.env.reset()
        self.env.step(self.swaps[0])  # the files named slot_0 and slot_1 trade names
        obs = self.env.step(self.writes[0], b"w0")
        self.assertEqual(obs.outcome_id, "slot_1")
        self.assertEqual(obs.file_bytes, (b"", b"w0", b"", b""))
        obs = self.env.step(self.writes[1], b"w1")
        self.assertEqual(obs.outcome_id, "slot_0")
        self.assertEqual(obs.file_bytes, (b"w1", b"w0", b"", b""))
        obs = self.env.step(self.writes[3], b"w3")
        self.assertEqual(obs.outcome_id, "slot_3")

    def test_writes_append_and_later_swaps_carry_the_contents(self):
        self.env.reset()
        self.env.step(self.writes[2], b"a")
        obs = self.env.step(self.writes[2], b"b")
        self.assertEqual(obs.file_bytes, (b"", b"", b"ab", b""))
        obs = self.env.step(self.swaps[2])
        self.assertEqual(obs, sw.Observation(True, "none", (b"", b"", b"", b"ab")))
        obs = self.env.step(self.writes[2], b"c")
        self.assertEqual((obs.outcome_id, obs.file_bytes[3]), ("slot_3", b"abc"))

    def test_order_of_swaps_matters(self):
        s0, s1 = self.swaps[0], self.swaps[1]
        one = self.env.run_prefix_and_probe((s0, s1), self.writes[0])
        two = self.env.run_prefix_and_probe((s1, s0), self.writes[0])
        self.assertEqual((one.outcome_id, two.outcome_id), ("slot_2", "slot_1"))

    def test_reopen_physics_ignores_every_swap_with_the_same_actions_and_files(self):
        self.assertEqual(self.env.reset(physics="reopen"), sw.Observation(True, "none", EMPTY))
        self.assertEqual(self.env.physics, "reopen")
        self.assertEqual(self.env.referee_swap_actions(), self.swaps)
        self.assertEqual(self.env.referee_write_actions(), self.writes)
        for action in (self.swaps[0], self.swaps[1], self.swaps[2], self.swaps[0]):
            self.assertEqual(self.env.step(action), sw.Observation(True, "none", EMPTY))
        for writer, action in enumerate(self.writes):
            self.assertEqual(self.env.step(action).outcome_id, f"slot_{writer}")
        self.assertEqual(self.env.referee_hidden_permutation(), (0, 1, 2, 3))
        self.env.reset(physics="fd")
        self.env.step(self.swaps[0])
        self.assertEqual(self.env.step(self.writes[0]).outcome_id, "slot_1")

    def test_physics_can_be_chosen_at_construction(self):
        with sw.SleepingWritersEnv(seed=3, physics="reopen") as env:
            env.reset()
            env.step(env.referee_swap_actions()[0])
            self.assertEqual(env.step(env.referee_write_actions()[0]).outcome_id, "slot_0")

    def test_reset_restores_the_birth_state(self):
        self.env.reset()
        self.env.step(self.swaps[1])
        self.env.step(self.writes[1], b"zz")
        self.assertEqual(self.env.reset(), sw.Observation(True, "none", EMPTY))
        self.assertEqual(self.env.referee_hidden_permutation(), (0, 1, 2, 3))
        self.assertEqual(self.env.step(self.writes[1]).outcome_id, "slot_1")
        self.assertEqual(self.env.interaction_count, 3)

    def test_prefix_and_probe_is_a_fresh_workspace_and_a_temporary_physics(self):
        prefix = (self.swaps[0], self.swaps[1], self.swaps[2])
        first = self.env.run_prefix_and_probe(prefix, self.writes[0], payload=b"q")
        again = self.env.run_prefix_and_probe(prefix, self.writes[0], payload=b"q")
        self.assertEqual(first, again)
        self.assertEqual(first, sw.Observation(True, "slot_3", (b"", b"", b"", b"q")))
        self.assertEqual(self.env.interaction_count, 8)
        other = self.env.run_prefix_and_probe(prefix, self.writes[0], physics="reopen")
        self.assertEqual(other.outcome_id, "slot_0")
        self.assertEqual(self.env.physics, "fd")  # the override does not outlive the call
        self.assertEqual(self.env.run_prefix_and_probe((), self.swaps[2]).outcome_id, "none")
        with self.assertRaises(ValueError):
            self.env.run_prefix_and_probe((9,), self.writes[0])

    def test_the_hidden_permutation_is_read_from_real_inodes(self):
        rng = random.Random(11)
        for _ in range(40):
            history = tuple(rng.randrange(7) for _ in range(rng.randrange(9)))
            self.env.reset()
            for action in history:
                self.env.step(action)
            perm = self.env.referee_hidden_permutation()
            self.assertEqual(perm, _simulate(history, self.swaps), history)
            for writer, action in enumerate(self.writes):  # and the kernel agrees
                self.assertEqual(self.env.step(action).outcome_id, f"slot_{perm.index(writer)}")

    def test_episodes_are_fast(self):
        start = time.perf_counter()
        for _ in range(300):
            self.env.run_prefix_and_probe((self.swaps[0], self.swaps[2]), self.writes[3])
        self.assertLess((time.perf_counter() - start) / 300, 0.005)


class RefereeTests(WorldCase):
    def test_test_b_histories_are_the_two_unseen_distance_five_states(self):
        s0, s1, s2 = self.swaps
        h1, h2 = self.env.referee_test_b_histories()
        self.assertEqual((h1, h2), ((s0, s1, s2, s0, s1), (s1, s0, s2, s1, s0)))
        self.assertEqual(sorted(h1), sorted(h2))  # identical action counts
        perms = []
        for history in (h1, h2):
            obs = self.env.reset()
            for action in history:
                obs = self.env.step(action)
            self.assertEqual(obs, sw.Observation(True, "none", EMPTY))  # four empty files
            perms.append(self.env.referee_hidden_permutation())
        self.assertEqual(perms, [(2, 3, 1, 0), (3, 2, 0, 1)])
        self.assertEqual([_inversions(p) for p in perms], [5, 5])
        self.assertTrue(all(a != b for a, b in zip(*perms, strict=True)))  # disjoint writers

    def test_short_prefixes_span_the_group_but_never_reach_distance_five(self):
        states = {
            _simulate(prefix, self.swaps)
            for n in range(4)
            for prefix in itertools.product(self.swaps, repeat=n)
        }
        self.assertEqual(len(states), 15)
        self.assertLessEqual(max(_inversions(p) for p in states), 3)
        matrices = np.array([np.eye(4)[list(p)].ravel() for p in states])
        self.assertEqual(np.linalg.matrix_rank(matrices), 10)
        every = np.array([np.eye(4)[list(p)].ravel() for p in itertools.permutations(range(4))])
        self.assertEqual(np.linalg.matrix_rank(every), 10)
        one_more = {_simulate((*p, s), self.swaps) for p in [()] for s in self.swaps}
        self.assertLessEqual(max(_inversions(p) for p in one_more), 4)

    def test_mission_is_verified_on_disk_with_unique_payloads(self):
        h1, _ = self.env.referee_test_b_histories()
        perm = list(_simulate(h1, self.swaps))
        targets, planned, interleaved = ("slot_2", "slot_0", "slot_3", "slot_1"), [], []
        for k, target in enumerate(targets):
            planned.append(self.writes[perm[int(target[-1])]])
            extra = (self.swaps[k % 3],) if k < 3 else ()
            interleaved.append(extra)
            for action in extra:
                j = self.swaps.index(action)
                perm[j], perm[j + 1] = perm[j + 1], perm[j]
        before = self.env.interaction_count
        result = self.env.referee_verify_mission(h1, planned, targets, interleaved)
        self.assertEqual(
            result, {"passed": True, "step_outcomes": list(targets), "disk_verified": True}
        )
        self.assertEqual(self.env.interaction_count - before, 5 + 4 + 3)
        wrong = [planned[1], planned[0], *planned[2:]]
        failed = self.env.referee_verify_mission(h1, wrong, targets, interleaved)
        self.assertFalse(failed["passed"])
        self.assertFalse(failed["disk_verified"])
        self.assertEqual(len(failed["step_outcomes"]), 4)
        self.assertNotEqual(failed["step_outcomes"], list(targets))

    def test_a_swap_planned_where_a_write_is_needed_fails_the_mission(self):
        result = self.env.referee_verify_mission((), [self.swaps[0]], ("slot_0",), [()])
        self.assertEqual(
            result, {"passed": False, "step_outcomes": ["none"], "disk_verified": False}
        )

    def test_mission_under_other_physics_and_bad_shapes(self):
        history = (self.swaps[0],)
        fd_plan, reopen_plan = [self.writes[1]], [self.writes[0]]
        args = (("slot_0",), [()])
        self.assertTrue(self.env.referee_verify_mission(history, fd_plan, *args)["passed"])
        self.assertFalse(self.env.referee_verify_mission(history, reopen_plan, *args)["passed"])
        reopened = self.env.referee_verify_mission(history, reopen_plan, *args, physics="reopen")
        self.assertTrue(reopened["passed"])
        self.assertEqual(self.env.physics, "fd")
        with self.assertRaises(ValueError):
            self.env.referee_verify_mission((), [self.writes[0]], ("slot_0", "slot_1"), [()])
        with self.assertRaises(ValueError):
            self.env.referee_verify_mission((), [self.writes[0]], ("slot_9",), [()])


class LifecycleTests(unittest.TestCase):
    def test_close_reaps_every_child_and_removes_the_workspace(self):
        before = _children()
        env = sw.SleepingWritersEnv(seed=1)
        pids = env.worker_pids
        env.reset()
        links = {os.readlink(p) for p in Path(f"/proc/{pids[0]}/fd").iterdir()}
        workspace = next(Path(p).parent for p in links if Path(p).name in SLOTS)
        self.assertTrue(workspace.is_dir())
        env.close()
        self.assertEqual(_children(), before)
        self.assertFalse(any(_alive(pid) for pid in pids))
        self.assertFalse(workspace.exists())
        env.close()  # idempotent
        for call in (env.reset, lambda: env.step(0), env.referee_hidden_permutation):
            with self.assertRaises(RuntimeError):
                call()

    def test_context_manager_cleans_up_even_after_an_error(self):
        before = _children()
        with self.assertRaises(KeyError), sw.SleepingWritersEnv(seed=2) as env:
            pids = env.worker_pids
            env.reset()
            raise KeyError("boom")
        self.assertEqual(_children(), before)
        self.assertFalse(any(_alive(pid) for pid in pids))

    def test_a_killed_writer_is_reported_not_hidden(self):
        with sw.SleepingWritersEnv(seed=4) as env:
            env.reset()
            victim = env.worker_pids[0]
            os.kill(victim, 9)
            os.waitpid(victim, 0)
            with self.assertRaises(RuntimeError):
                env.step(env.referee_write_actions()[0])


class HygieneTests(unittest.TestCase):
    def test_imports_are_standard_library_only(self):
        tree = ast.parse(MODULE.read_text())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertLessEqual(names, set(sys.stdlib_module_names) | {"__future__"})
        self.assertNotIn("core", names)

    def test_only_modification_is_watched_and_nothing_hidden_is_public(self):
        source = MODULE.read_text()
        self.assertIn("IN_MODIFY", source)
        for mask in ("IN_MOVED_FROM", "IN_MOVED_TO", "IN_MOVE_SELF", "IN_ALL_EVENTS"):
            self.assertNotIn(mask, source)
        with sw.SleepingWritersEnv(seed=0) as env:
            public = [name for name in dir(env) if not name.startswith("_")]
            hidden = [name for name in public if not name.startswith("referee_")]
            self.assertEqual(
                sorted(hidden),
                sorted(
                    [
                        "action_ids",
                        "close",
                        "interaction_count",
                        "n_actions",
                        "outcome_ids",
                        "physics",
                        "reset",
                        "run_prefix_and_probe",
                        "step",
                        "worker_pids",
                    ]
                ),
            )


def tearDownModule():
    leaked = _children()
    assert not leaked, f"child processes leaked: {leaked}"


if __name__ == "__main__":
    unittest.main()
