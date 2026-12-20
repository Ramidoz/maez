"""The Three Restless Writers: one real, unbroken, noisy Linux life.

Every test runs the real thing in a private temporary directory: three writer
processes, one outside-world process, ``renameat2``, ``inotify`` and ``flock``.
The module is loaded by file path, so no ``core`` package import runs.
"""

from __future__ import annotations

import dataclasses
import fcntl
import hashlib
import importlib.util
import os
import random
import signal
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


rw = _load("restless_writers_world_under_test", ROOT / "core/plastic/restless_writers_world.py")


def calm(**changes):
    """A world with no noise and no ambient disturbance unless asked for."""
    return rw.ThreeRestlessWritersEnv(**{"noise_rate": 0.0, "disturbance_rate": 0.0, **changes})


def gone(pid):
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return True
    return text.rsplit(")", 1)[-1].split()[0] in ("Z", "X")


def landing(env, writer):
    """The slot name writer ``writer`` reaches through the descriptor it holds."""
    return f"slot_{env.referee_hidden_permutation().index(writer)}"


class ContractTests(unittest.TestCase):
    def test_there_is_no_way_to_start_over(self):
        with calm() as env:
            for name in ("reset", "run_prefix_and_probe", "referee_verify_mission"):
                self.assertFalse(hasattr(env, name), name)
        self.assertFalse(hasattr(rw.ThreeRestlessWritersEnv, "reset"))

    def test_five_opaque_actions_are_a_seeded_shuffle_of_two_swaps_and_three_writers(self):
        layouts = set()
        for seed in range(8):
            with calm(seed=seed) as env:
                self.assertEqual(env.n_actions, 5)
                self.assertEqual(env.action_ids, (0, 1, 2, 3, 4))
                self.assertEqual(env.outcome_ids, ("none", "slot_0", "slot_1", "slot_2"))
                swaps, writes = env.referee_swap_actions(), env.referee_write_actions()
                self.assertEqual((len(swaps), len(writes)), (2, 3))
                self.assertEqual(sorted(swaps + writes), [0, 1, 2, 3, 4])
                layouts.add((swaps, writes))
        self.assertGreater(len(layouts), 1)
        with calm(seed=3) as one, calm(seed=3) as two:
            self.assertEqual(one.referee_swap_actions(), two.referee_swap_actions())

    def test_four_real_processes_each_their_own(self):
        with calm() as env:
            pids = (*env.worker_pids, env.outside_pid)
            self.assertEqual(len(env.worker_pids), 3)
            self.assertEqual(len(set(pids)), 4)
            self.assertNotIn(os.getpid(), pids)
            for pid in pids:
                self.assertFalse(gone(pid))
                self.assertEqual(int(Path(f"/proc/{pid}/stat").read_text().split()[3]), os.getpid())

    def test_an_observation_is_frozen_and_says_nothing_of_the_machinery(self):
        fields = [f.name for f in dataclasses.fields(rw.Observation)]
        self.assertEqual(fields, ["ok", "outcome_id", "tick", "bytes_written"])
        with calm() as env:
            obs = env.step(env.referee_write_actions()[0], b"abc")
            self.assertEqual((obs.ok, obs.tick, obs.bytes_written), (True, 0, 3))
            with self.assertRaises(dataclasses.FrozenInstanceError):
                obs.tick = 5
            swap = env.step(env.referee_swap_actions()[0])
            self.assertEqual((swap.outcome_id, swap.tick, swap.bytes_written), ("none", 1, 0))

    def test_what_a_learner_can_reach_is_a_short_list(self):
        with calm() as env:
            public = {n for n in dir(env) if not n.startswith("_") and not n.startswith("referee_")}
        self.assertEqual(
            public,
            {
                "n_actions",
                "action_ids",
                "outcome_ids",
                "tick_count",
                "worker_pids",
                "outside_pid",
                "step",
                "close",
            },
        )

    def test_bad_requests_are_refused_and_cost_no_tick(self):
        with calm() as env:
            for action in (-1, 5, 1.0, "0", True, None):
                with self.assertRaises(ValueError):
                    env.step(action)
            for payload in (b"", "x", b"x" * (rw.MAX_PAYLOAD + 1)):
                with self.assertRaises(ValueError):
                    env.step(0, payload)
            self.assertEqual(env.tick_count, 0)
        for bad in ({"noise_rate": -0.1}, {"disturbance_rate": 1.5}, {"physics": "magic"}):
            with self.assertRaises(ValueError):
                rw.ThreeRestlessWritersEnv(**bad)


class PhysicsTests(unittest.TestCase):
    def test_a_write_lands_where_the_held_descriptor_now_lives(self):
        with calm() as env:
            (s0, s1), writes = env.referee_swap_actions(), env.referee_write_actions()
            self.assertEqual(env.referee_hidden_permutation(), (0, 1, 2))
            for w, action in enumerate(writes):
                self.assertEqual(env.step(action).outcome_id, f"slot_{w}")
            env.step(s0)
            self.assertEqual(env.referee_hidden_permutation(), (1, 0, 2))
            self.assertEqual(env.step(writes[0]).outcome_id, "slot_1")
            env.step(s1)
            self.assertEqual(env.step(writes[0]).outcome_id, "slot_2")
            self.assertTrue(env.referee_last_step_audit()["disk_verified"])

    def test_the_order_of_swaps_matters(self):
        with calm() as one, calm() as two:
            a, b = one.referee_swap_actions()
            one.step(a), one.step(b)
            two.step(b), two.step(a)
            self.assertNotEqual(one.referee_hidden_permutation(), two.referee_hidden_permutation())

    def test_only_modification_is_watched_so_a_swap_is_silent(self):
        self.assertEqual(rw._IN_MODIFY, 0x2)
        with calm() as env:
            for swap in env.referee_swap_actions() * 3:
                self.assertEqual(env.step(swap).outcome_id, "none")

    def test_the_law_can_break_in_place_without_a_new_process_or_file(self):
        with calm() as env:
            (s0, s1), writes = env.referee_swap_actions(), env.referee_write_actions()
            env.step(s0), env.step(s1)
            pids, before = env.worker_pids, env.referee_life_integrity()
            names = sorted(os.listdir(env._dir))
            self.assertNotEqual(env.referee_hidden_permutation(), (0, 1, 2))
            env.referee_switch_physics_in_place("reopen")
            self.assertEqual(env.referee_hidden_permutation(), (0, 1, 2))
            for _ in range(2):
                for w, action in enumerate(writes):
                    self.assertEqual(env.step(action).outcome_id, f"slot_{w}")
                env.step(s0)
            self.assertTrue(env.referee_last_step_audit()["disk_verified"])
            env.referee_switch_physics_in_place("fd")
            self.assertEqual(env.step(writes[0]).outcome_id, landing(env, 0))
            self.assertNotEqual(env.referee_hidden_permutation(), (0, 1, 2))
            after = env.referee_life_integrity()
            self.assertEqual(env.worker_pids, pids)
            self.assertEqual(sorted(os.listdir(env._dir)), names)
            self.assertEqual(after["resets"], 0)
            self.assertTrue(after["writer_pids_unchanged"] and after["slot_inodes_unchanged"])
            self.assertEqual(after["tick_count"], before["tick_count"] + 9)
            with self.assertRaises(ValueError):
                env.referee_switch_physics_in_place("magic")


class NoiseTests(unittest.TestCase):
    def test_a_stray_write_is_a_real_write_by_another_real_writer(self):
        with calm(noise_rate=1.0) as env:
            for _ in range(5):
                for w, action in enumerate(env.referee_write_actions()):
                    intended = landing(env, w)
                    obs = env.step(action, b"zz")
                    audit = env.referee_last_step_audit()
                    self.assertTrue(audit["noisy_dispatch"] and audit["disk_verified"])
                    self.assertNotEqual(obs.outcome_id, intended)
                    self.assertIn(obs.outcome_id, ("slot_0", "slot_1", "slot_2"))
                    self.assertEqual(obs.bytes_written, 2)
            sizes = [os.path.getsize(os.path.join(env._dir, f"slot_{i}")) for i in range(3)]
            self.assertEqual(sum(sizes), 15 * 2)

    def test_noise_happens_at_about_its_rate_and_never_on_a_swap(self):
        with calm(noise_rate=0.5) as env:
            noisy = 0
            for k in range(400):
                env.step(env.referee_write_actions()[k % 3])
                noisy += env.referee_last_step_audit()["noisy_dispatch"]
            self.assertTrue(130 <= noisy <= 270, noisy)
            env.step(env.referee_swap_actions()[0])
            self.assertFalse(env.referee_last_step_audit()["noisy_dispatch"])

    def test_two_worlds_with_one_seed_do_not_share_their_noise(self):
        def life():
            with calm(seed=1, noise_rate=0.5) as env:
                return [env.step(env.referee_write_actions()[0]).outcome_id for _ in range(64)]

        self.assertNotEqual(life(), life())


class OutsideWorldTests(unittest.TestCase):
    def test_a_gust_turns_all_three_names_and_costs_no_tick(self):
        with calm() as env:
            self.assertEqual(env.referee_trigger_outside_rotation(0), (1, 2, 0))
            self.assertEqual(env.referee_hidden_permutation(), (1, 2, 0))
            self.assertEqual(env.referee_trigger_outside_rotation(1), (0, 1, 2))
            for _ in range(3):
                turned = env.referee_trigger_outside_rotation(1)
            self.assertEqual(turned, (0, 1, 2))
            seen = {env.referee_trigger_outside_rotation() for _ in range(40)}
            self.assertEqual(seen, {(0, 1, 2), (1, 2, 0), (2, 0, 1)})
            self.assertEqual(env.tick_count, 0)
            self.assertEqual(env.step(env.referee_write_actions()[0]).outcome_id, landing(env, 0))
            for bad in (2, -1, "0", True):
                with self.assertRaises(ValueError):
                    env.referee_trigger_outside_rotation(bad)

    def test_the_gust_is_the_outside_process_and_nobody_else(self):
        with calm() as env:
            os.kill(env.outside_pid, signal.SIGKILL)
            os.waitpid(env.outside_pid, 0)
            before = env.referee_hidden_permutation()
            with self.assertRaises(RuntimeError):
                env.referee_trigger_outside_rotation(0)
            self.assertEqual(env.referee_hidden_permutation(), before)
            self.assertFalse(env.referee_life_integrity()["outside_pid_alive"])

    def test_ambient_disturbance_moves_the_world_between_actions(self):
        with calm(disturbance_rate=1.0) as env:
            write = env.referee_write_actions()[0]
            for _ in range(6):
                before = env.referee_hidden_permutation()
                obs = env.step(write)
                audit = env.referee_last_step_audit()
                self.assertTrue(audit["outside_rotated"])
                self.assertEqual(audit["true_perm"], env.referee_hidden_permutation())
                self.assertTrue(
                    all(a != b for a, b in zip(before, audit["true_perm"], strict=True))
                )
                self.assertEqual(obs.outcome_id, landing(env, 0))
            env.referee_set_ambient_disturbance(False)
            quiet = env.referee_hidden_permutation()
            for _ in range(6):
                env.step(write)
                self.assertFalse(env.referee_last_step_audit()["outside_rotated"])
            self.assertEqual(env.referee_hidden_permutation(), quiet)
            env.referee_set_ambient_disturbance(True)
            env.step(write)
            self.assertTrue(env.referee_last_step_audit()["outside_rotated"])

    def test_ambient_disturbance_happens_at_about_its_rate(self):
        with calm(disturbance_rate=0.5) as env:
            turned = 0
            for _ in range(300):
                env.step(env.referee_swap_actions()[0])
                turned += env.referee_last_step_audit()["outside_rotated"]
            self.assertTrue(100 <= turned <= 200, turned)

    def test_the_outside_world_waits_for_the_shared_lock(self):
        with calm() as env:
            with open(env._lock_path, "rb") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                result = []
                gust = threading.Thread(
                    target=lambda: result.append(env.referee_trigger_outside_rotation(0))
                )
                gust.start()
                time.sleep(0.15)
                self.assertTrue(gust.is_alive())
                self.assertEqual(result, [])
                fcntl.flock(held, fcntl.LOCK_UN)
                gust.join(timeout=5)
            self.assertEqual(result, [(1, 2, 0)])


class UnbrokenLifeTests(unittest.TestCase):
    def test_the_hash_chain_can_be_rebuilt_from_what_was_observed(self):
        with calm(noise_rate=0.2, disturbance_rate=0.1) as env:
            head, rng = rw.GENESIS, random.Random(5)
            for _ in range(200):
                action = rng.randrange(5)
                obs = env.step(action)
                head = rw.chain_hash(head, obs.tick, action, obs.outcome_id)
            life = env.referee_life_integrity()
            self.assertEqual(life["head_hash"], head)
            self.assertEqual(len(head), 64)
            self.assertEqual(
                rw.chain_hash(rw.GENESIS, 0, 1, "none"),
                hashlib.sha256(f"{rw.GENESIS}|0|1|none".encode()).hexdigest(),
            )
            self.assertEqual(
                life,
                {
                    "resets": 0,
                    "tick_count": 200,
                    "writer_pids_unchanged": True,
                    "outside_pid_alive": True,
                    "slot_inodes_unchanged": True,
                    "hash_chain_valid": True,
                    "head_hash": head,
                    "outside_rotations": life["outside_rotations"],
                },
            )
            env._log[17] = (17, 0, "slot_9")
            self.assertFalse(env.referee_life_integrity()["hash_chain_valid"])

    def test_a_long_noisy_life_stays_one_life(self):
        with rw.ThreeRestlessWritersEnv(seed=2, noise_rate=0.03, disturbance_rate=0.04) as env:
            rng, written, pids = random.Random(0), 0, env.worker_pids
            for k in range(2000):
                action = rng.randrange(5)
                obs = env.step(action)
                self.assertEqual(obs.tick, k)
                written += obs.bytes_written
                if k == 1000:
                    env.referee_switch_physics_in_place("reopen")
            life = env.referee_life_integrity()
            sizes = [os.path.getsize(os.path.join(env._dir, f"slot_{i}")) for i in range(3)]
            self.assertEqual(sum(sizes), written)
            self.assertEqual(env.worker_pids, pids)
            self.assertEqual(env.tick_count, 2000)
            self.assertGreater(life["outside_rotations"], 20)
            self.assertTrue(
                life["writer_pids_unchanged"]
                and life["slot_inodes_unchanged"]
                and life["hash_chain_valid"]
                and life["outside_pid_alive"]
                and life["resets"] == 0
            )

    def test_a_dead_writer_ends_the_life_loudly(self):
        with calm() as env:
            victim = env.worker_pids[1]
            os.kill(victim, signal.SIGKILL)
            os.waitpid(victim, 0)
            with self.assertRaises(RuntimeError):
                for action in env.action_ids:
                    env.step(action)
            self.assertFalse(env.referee_life_integrity()["writer_pids_unchanged"])

    def test_a_replaced_file_is_noticed(self):
        with calm() as env:
            path = os.path.join(env._dir, "slot_1")
            os.unlink(path)
            Path(path).write_bytes(b"")
            self.assertFalse(env.referee_life_integrity()["slot_inodes_unchanged"])
            with self.assertRaises(RuntimeError):
                for action in env.action_ids:
                    env.step(action)

    def test_closing_reaps_all_four_and_removes_the_directory(self):
        env = calm()
        pids, where = (*env.worker_pids, env.outside_pid), env._dir
        env.step(0)
        env.close()
        env.close()
        self.assertTrue(all(gone(pid) for pid in pids))
        self.assertFalse(os.path.exists(where))
        with self.assertRaises(RuntimeError):
            env.step(0)
        with self.assertRaises(RuntimeError):
            env.referee_hidden_permutation()


if __name__ == "__main__":
    unittest.main()
