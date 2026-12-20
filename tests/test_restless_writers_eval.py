"""Restless Writers runner, driven by a fake tutor and a tiny stand-in mind.

No model is loaded and nothing is learned by a real core here: ``TinyMind`` is a
wiring double that is *told* the world's roles, so these tests show that the runner
runs one unbroken life, keeps custody and computes its checks, not that any mind
can learn. The world underneath is the real one (three writers, an outside
process, ``renameat2``, ``inotify``) in a temporary directory; the "tutor" is a real
child process that only sleeps, so its death is verified for real. Modules are
loaded by file path, so no ``core`` package import runs.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import itertools
import json
import math
import random
import stat
import subprocess
import sys
import tempfile
import time
from collections import Counter
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "experiments" / "restless_writers_eval.py"
EVENTS = []  # order of the things that must happen in order
OUTCOMES = ("none", "slot_0", "slot_1", "slot_2")
PERMS = list(itertools.permutations(range(3)))  # slot -> writer


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


rw = _load("restless_writers_world_for_eval", ROOT / "core/plastic/restless_writers_world.py")
ev = _load("restless_writers_eval_under_test", SCRIPT)


def _turn(perm, pairs):
    perm = list(perm)
    for i, j in pairs:
        perm[i], perm[j] = perm[j], perm[i]
    return tuple(perm)


class TinyMind:
    """A wiring double: an exact six-state filter that is told the roles it should learn."""

    roles = None  # (swap ids, write ids): privileged, set by the tests
    seen_types = set()
    sensing_calls = []
    noise, hazard = 0.04, 0.04

    def __init__(self, n_actions, *, alpha_law=0.01, seed=0):
        self.n_actions, self.alpha_law = n_actions, alpha_law
        self._regime, self._episodes, self._trials = 0, [], []
        self._belief = self._prior = self._static = self._diagnostic = None

    regime_id = property(lambda self: self._regime)
    episodes = property(lambda self: self._episodes)
    outcome_ids = property(lambda self: list(OUTCOMES))
    diagnostic_action = property(lambda self: self._diagnostic)

    @property
    def state_dim(self):
        return 1 if self._static is not None else 6 if self._belief is not None else 0

    def _drift(self, belief):
        moved = [(1 - self.hazard) * p for p in belief]
        for pairs in rw._ROTATIONS:
            for p, perm in zip(belief, PERMS, strict=True):
                moved[PERMS.index(_turn(perm, pairs))] += self.hazard / 2 * p
        return moved

    def _predict(self, action, belief):
        if self._static is not None:
            return dict(self._static[action])
        swaps, writes = self.roles
        dist = dict.fromkeys(OUTCOMES, 0.0)
        if action in swaps:
            dist["none"] = 1.0
            return dist
        for p, perm in zip(belief, PERMS, strict=True):
            for slot in range(3):
                hit = perm[slot] == writes.index(action)
                dist[f"slot_{slot}"] += p * (1 - self.noise if hit else self.noise / 2)
        return dist

    def _advance(self, action, outcome_id):
        swaps, writes = self.roles
        belief = self._drift(self._belief)
        dist = self._predict(action, belief)
        if action in swaps:
            j, after = swaps.index(action), [0.0] * 6
            for p, perm in zip(belief, PERMS, strict=True):
                after[PERMS.index(_turn(perm, [(j, j + 1)]))] += p
            belief = after
        elif outcome_id != "none":
            slot, w = int(outcome_id[-1]), writes.index(action)
            belief = [
                p * (1 - self.noise if perm[slot] == w else self.noise / 2)
                for p, perm in zip(belief, PERMS, strict=True)
            ]
            belief = [p / sum(belief) for p in belief]
        self._prior, self._belief = self._belief, belief
        return dist

    def record_step(self, action, outcome_id, *, action_prob=None):
        TinyMind.seen_types |= {type(v).__name__ for v in (action, outcome_id, action_prob)}
        dist = loss = entropy = None
        if self._static is not None:
            dist = self._predict(action, None)
        elif self._belief is not None:
            dist = self._advance(action, outcome_id)
            entropy = -sum(p * math.log(p) for p in self._belief if p > 0)
        if dist is not None:
            loss = -math.log(max(dist.get(outcome_id, 0.0), 1e-300))
        self._episodes.append(
            {
                "tick_index": len(self._episodes),
                "regime_id": self._regime,
                "action": action,
                "outcome_id": outcome_id,
                "action_prob": action_prob,
            }
        )
        return {"predicted_dist": dist, "log_loss": loss, "belief_entropy": entropy}

    def consolidate(self, *, max_states=8):
        stream = [
            (e["action"], e["outcome_id"]) for e in self._episodes if e["regime_id"] == self._regime
        ]
        counts = {a: dict.fromkeys(OUTCOMES, 0) for a in range(self.n_actions)}
        for action, outcome in stream:
            counts[action][outcome] += 1
        modal = [max(c.values()) / max(1, sum(c.values())) for c in counts.values()]
        change = {v: [0, 0] for v in range(self.n_actions)}
        for (u, first), (v, _), (again, last) in zip(stream, stream[1:], stream[2:], strict=False):
            if u == again:
                change[v][0] += first != last
                change[v][1] += 1
        rates = {v: c / n if n else 0.0 for v, (c, n) in change.items()}
        self._diagnostic = max(rates, key=rates.get)
        self._static = self._belief = None
        if min(modal) >= 0.8:  # nothing hidden is left to track
            self._static = {
                a: {o: (c[o] + 0.5) / (sum(c.values()) + 2) for o in OUTCOMES}
                for a, c in counts.items()
            }
        else:
            self._belief = [1 / 6] * 6
            for action, outcome in stream:
                self._advance(action, outcome)
        return {
            "regime_id": self._regime,
            "state_dim": self.state_dim,
            "diagnostic_action": self._diagnostic,
            "heldout_log_loss": 0.5,
            "candidate_scores": {str(self.state_dim): 0.5},
            "v_change_rate": rates[self._diagnostic],
        }

    def choose_mission_action(
        self, target_outcomes, steps_remaining, *, allow_active_sensing=True, random_probe_rng=None
    ):
        TinyMind.seen_types |= {
            type(v).__name__ for v in (target_outcomes, steps_remaining, random_probe_rng)
        }
        TinyMind.seen_types |= {type(t).__name__ for t in target_outcomes}
        belief = self._belief
        if not allow_active_sensing and self._prior is not None:
            belief = self._prior  # the double's passive mode: blind to the latest outcome
        if belief is not None:
            belief = self._drift(belief)
        scores = [
            self._predict(a, belief).get(target_outcomes[0], 0.0) for a in range(self.n_actions)
        ]
        best = max(range(self.n_actions), key=scores.__getitem__)
        probe = scores[best] < 0.5
        if probe and random_probe_rng is not None:
            best = random_probe_rng.choice(range(self.n_actions))
        return {"action": best, "is_probe": probe, "expected_value": scores[best]}

    def choose_sensing_action(
        self,
        target_outcomes,
        sensing_steps_left,
        announced_actions,
        delivery_steps,
        *,
        random_probe_rng=None,
    ):
        seen = (target_outcomes, sensing_steps_left, announced_actions, delivery_steps)
        TinyMind.seen_types |= {type(v).__name__ for v in (*seen, random_probe_rng)}
        TinyMind.seen_types |= {type(a).__name__ for a in announced_actions}
        TinyMind.sensing_calls.append(
            (sensing_steps_left, tuple(announced_actions), delivery_steps)
        )
        if random_probe_rng is not None:
            choice = random_probe_rng.choice(range(self.n_actions))
            return {"action": choice, "is_probe": True, "expected_value": 0.0}
        belief = self._drift(self._belief) if self._belief is not None else None

        def spread(action):
            return -sum(p * math.log(p) for p in self._predict(action, belief).values() if p > 0)

        best = max(range(self.n_actions), key=spread)
        return {"action": best, "is_probe": True, "expected_value": spread(best)}

    def reset_invariant_monitor(self):
        self._trials = []

    def record_invariant_trial(self, u_action, o_first, o_last):
        self._trials.append(int(o_first != o_last))
        broken = len(self._trials) >= 40 and sum(self._trials[-40:]) <= 2
        return {
            "y": self._trials[-1],
            "trial_count": len(self._trials),
            "e_value": 1 / self.alpha_law if broken else 1.0,
            "law_broken": broken,
            "needs_tutor": broken,
        }

    def begin_new_regime(self):
        self._regime += 1
        self._belief = self._prior = self._static = None
        return self._regime

    def _state(self):
        return [
            self._regime,
            self._episodes,
            self._belief,
            self._prior,
            self._static and {str(k): v for k, v in self._static.items()},
            self._diagnostic,
            self._trials,
        ]

    def state_digest(self):
        return hashlib.sha256(json.dumps(self._state()).encode()).hexdigest()

    def save(self, path):
        Path(path).write_text(json.dumps([self.n_actions, self.alpha_law, *self._state()]))

    @classmethod
    def load(cls, path):
        n, alpha, regime, episodes, belief, prior, static, diagnostic, trials = json.loads(
            Path(path).read_text()
        )
        mind = cls(n, alpha_law=alpha)
        mind._regime, mind._episodes, mind._belief, mind._prior = regime, episodes, belief, prior
        mind._static = static and {int(k): v for k, v in static.items()}
        mind._diagnostic, mind._trials = diagnostic, trials
        return mind


class AlarmistMind(TinyMind):
    """Cries wolf before anything broke."""

    def record_invariant_trial(self, u_action, o_first, o_last):
        report = super().record_invariant_trial(u_action, o_first, o_last)
        if report["trial_count"] >= 5:
            report.update(law_broken=True, needs_tutor=True, e_value=1 / self.alpha_law)
        return report


class DeafMind(TinyMind):
    """Never notices a broken law."""

    def record_invariant_trial(self, u_action, o_first, o_last):
        report = super().record_invariant_trial(u_action, o_first, o_last)
        report.update(law_broken=False, needs_tutor=False, e_value=1.0)
        return report


class TamperingMind(TinyMind):
    """Comes back from a reload with one early tick changed, then rewrites its very first."""

    @classmethod
    def load(cls, path):
        mind = super().load(path)
        mind._episodes[1] = {**mind._episodes[1], "outcome_id": "slot_9"}
        return mind

    def begin_new_regime(self):
        self._episodes[0] = {**self._episodes[0], "action": (self._episodes[0]["action"] + 1) % 5}
        return super().begin_new_regime()


REGISTRY = {
    "qwen3_4b": {"repo_id": "fake/qwen", "revision": "aaa"},
    "phi4_mini": {"repo_id": "fake/phi", "revision": "bbb"},
    "qwen_twin": {"repo_id": "fake/qwen", "revision": "aaa"},
}
LIVE_TUTORS = []


class FakeTutor:
    """A real child process that only sleeps; proposals are a plain enumeration."""

    seen_types = set()
    summaries = []
    survive = False

    def __init__(self, shell_key, *, seed=0, local_files_only=True):
        entry = REGISTRY[shell_key]
        self.shell_key, self.repo_id, self.revision = shell_key, entry["repo_id"], entry["revision"]
        self._proc = subprocess.Popen(["sleep", "600"])
        LIVE_TUTORS.append(self)
        EVENTS.append(f"spawn:{shell_key}")

    pid = property(lambda self: self._proc.pid)

    def weight_digest(self):
        return f"weights-{self.shell_key}"

    def propose_prefixes(
        self, n_actions, history_summary, *, max_len=3, count=12, forbid_prefixes=()
    ):
        for value in (n_actions, history_summary, max_len, count, forbid_prefixes):
            FakeTutor.seen_types.add(type(value).__name__)
        FakeTutor.summaries.append(history_summary)
        forbidden = {tuple(p) for p in forbid_prefixes}
        every = (
            prefix
            for length in (3, 2, 1)
            for prefix in itertools.product(range(n_actions), repeat=length)
        )
        fresh = list(itertools.islice((p for p in every if p not in forbidden), count))
        junk = [(99,), (0, 1, 2, 3), "nonsense", (), fresh[0]]  # all must be ignored
        return {
            "prefixes": fresh + junk,
            "raw_text": "0 1\n2",
            "generated_tokens": 5 * len(fresh),
            "parsed_count": len(fresh) + 2,
            "valid_from_llm": len(fresh),
        }

    def kill_and_verify(self):
        EVENTS.append(f"kill:{self.shell_key}")
        if not type(self).survive:
            self.really_stop()
        return {
            "pid": self.pid,
            "exit_code": -9,
            "dead_verified": True,
            "weight_digest_before": self.weight_digest(),
            "weight_digest_after": self.weight_digest(),
        }

    def really_stop(self):
        self._proc.kill()
        self._proc.wait()


class UndeadTutor(FakeTutor):
    survive = True


class MuteTutor(FakeTutor):
    def propose_prefixes(self, n_actions, history_summary, **kwargs):
        return {
            "prefixes": [],
            "raw_text": "",
            "generated_tokens": 0,
            "parsed_count": 0,
            "valid_from_llm": 0,
        }


class LoggingEnv(rw.ThreeRestlessWritersEnv):
    """The real world, noting what the referee asked of it."""

    born = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.gusts = 0
        LoggingEnv.born.append(self)

    def referee_trigger_outside_rotation(self, direction=None):
        self.gusts += 1
        return super().referee_trigger_outside_rotation(direction)

    def referee_switch_physics_in_place(self, physics):
        EVENTS.append(f"break:{physics}")
        return super().referee_switch_physics_in_place(physics)


WORLD = SimpleNamespace(
    ThreeRestlessWritersEnv=LoggingEnv,
    GENESIS=rw.GENESIS,
    chain_hash=rw.chain_hash,
    __file__=rw.__file__,
)


class Guarded:
    """A world whose referee refuses to speak, for code that must never ask it."""

    def __init__(self, env):
        self._env = env

    def __getattr__(self, name):
        if name.startswith("referee_"):
            raise AssertionError(f"the referee was asked: {name}")
        return getattr(self._env, name)


def make_api(mind=TinyMind, tutor_cls=FakeTutor):
    with rw.ThreeRestlessWritersEnv(seed=0) as env:
        TinyMind.roles = (env.referee_swap_actions(), env.referee_write_actions())
    return SimpleNamespace(
        NoisyPlacentaMind=mind,
        SubprocessTutor=tutor_cls,
        SHELL_REGISTRY=REGISTRY,
        core_file=str(ROOT / "core/plastic/placenta_noisy_core.py"),
        tutor_file=str(ROOT / "core/plastic/placenta_tutor.py"),
    )


def run(out_dir, mind=TinyMind, tutor_cls=FakeTutor, **changes):
    config = {
        **ev.default_config(),
        "out_dir": str(out_dir),
        "phase1_ticks": 600,
        "phase4_ticks": 240,
        "missions_per_kind": M,
        **changes,
    }
    try:
        return ev.run(config, make_api(mind, tutor_cls), world=WORLD)
    finally:
        while LIVE_TUTORS:
            LIVE_TUTORS.pop().really_stop()


M = 24  # missions of each kind in these runs; the sealed default is 144


@contextlib.contextmanager
def short_exam():
    """Fewer trials, for runs that only need to show a failure being caught."""
    real = ev.pass_bars
    ev.pass_bars = lambda missions_per_kind=144: {
        **real(missions_per_kind),
        "pre_break_trials_min": 60,
        "pre_break_trials_max": 70,
    }
    try:
        yield
    finally:
        ev.pass_bars = real


def stream(env, actions):
    return [(a, env.step(a).outcome_id) for a in actions]


class HelperTests(unittest.TestCase):
    def test_defaults_and_bars_are_the_pre_registered_ones(self):
        self.assertEqual(
            ev.default_config(),
            {
                "out_dir": "research/restless_writers_v1",
                "seed": 0,
                "phase1_tutor": "qwen3_4b",
                "phase4_tutor": "phi4_mini",
                "noise_rate": 0.03,
                "disturbance_rate": 0.04,
                "alpha_law": 0.01,
                "phase1_ticks": 3600,
                "phase4_ticks": 1800,
                "phase1_rounds": 4,
                "phase4_rounds": 3,
                "proposals_per_round": 12,
                "missions_per_kind": 144,
            },
        )
        self.assertEqual(ev.EXPERIMENT, "restless_writers_v1")
        self.assertEqual(
            ev.pass_bars(),
            {
                "pre_break_trials_min": 192,
                "pre_break_trials_max": 256,
                "pre_break_max_law_alarms": 0,
                "max_post_break_trials": 192,
                "noise_missions": 144,
                "gust_missions": 144,
                "mission_targets": 2,
                "sensing_steps": 3,
                "announced_swaps": 3,
                "delivery_steps": 2,
                "phase4_missions": 24,
                "phase4_steps_allowance": 4,
                "oracle_fraction": 0.8,
                "reflex_window": 2,
                "long_reflex_window": 6,
            },
        )
        small = ev.pass_bars(12)
        self.assertEqual((small["noise_missions"], small["gust_missions"]), (12, 12))
        self.assertEqual(
            {k: v for k, v in small.items() if v != ev.pass_bars()[k]}.keys(),
            {"noise_missions", "gust_missions"},
        )
        self.assertEqual(
            ev.AGENTS,
            (
                "maez",
                "passive",
                "random_probe",
                "fixed_informative_probe",
                "open_loop",
                "window_reflex",
                "long_window_reflex",
                "fair_oracle",
            ),
        )

    def test_the_tutor_summary_is_only_what_the_stream_showed(self):
        with rw.ThreeRestlessWritersEnv(noise_rate=0.0, disturbance_rate=0.0) as env:
            swaps, writes = env.referee_swap_actions(), env.referee_write_actions()
            rng = random.Random(1)
            pairs = stream(env, [rng.randrange(5) for _ in range(1500)])
        evidence, text = ev._evidence(pairs), ev._stream_summary(pairs, 7)
        self.assertEqual(evidence["ticks"], 1500)
        for swap in swaps:
            self.assertEqual(evidence["outcome_entropy_bits"][str(swap)], 0.0)
            self.assertEqual(evidence["outcome_frequencies"][str(swap)], {"none": 1.0})
            self.assertGreater(evidence["repeat_change_rate_by_middle_action"][str(swap)][0], 0.25)
        for write in writes:
            self.assertGreater(evidence["outcome_entropy_bits"][str(write)], 1.0)
            self.assertEqual(evidence["repeat_change_rate_by_middle_action"][str(write)][0], 0.0)
        self.assertIn("1500 ticks", text)
        self.assertIn("7 sequences", text)
        self.assertIn("repeat_change_rate_by_middle_action", text)
        self.assertLess(len(text), 1600)
        for word in ("swap", "write", "rename", "inode", "descriptor", "exchange", "referee"):
            self.assertNotIn(word, text.lower())
        self.assertEqual(ev._evidence([])["ticks"], 0)
        self.assertIsInstance(ev._stream_summary([], 0), str)

    def test_exploration_spends_exactly_its_ticks_and_never_asks_the_referee(self):
        api = make_api()
        mind, tutor = TinyMind(5), FakeTutor("qwen3_4b")
        FakeTutor.summaries.clear()
        try:
            with rw.ThreeRestlessWritersEnv() as env:
                life = ev._Life(Guarded(env), mind, rw)
                stats = ev._explore(life, tutor, 301, 3, 12, random.Random(0))
                self.assertEqual(env.tick_count, 301)
                self.assertEqual(env.referee_life_integrity()["head_hash"], life.head)
        finally:
            tutor.really_stop()
            LIVE_TUTORS.clear()
        self.assertEqual(api.SubprocessTutor, FakeTutor)
        self.assertEqual(len(life.log), 301)
        self.assertEqual(len(mind.episodes), 301)
        self.assertEqual(stats["blind_ticks"] + stats["word_ticks"], 301)
        self.assertGreater(stats["blind_ticks"], 100)
        self.assertGreater(stats["word_ticks"], 100)
        self.assertEqual(len(stats["rounds"]), 3)
        self.assertEqual(stats["valid_from_llm"], 36)
        self.assertEqual(len(stats["words"]), 36)
        self.assertEqual(stats["proposals_ignored"], 15)
        self.assertEqual(len(FakeTutor.summaries), 3)
        self.assertIn("ticks", FakeTutor.summaries[0])
        blind = [e for e in mind.episodes if e["action_prob"] is not None]
        self.assertEqual(len(blind), stats["blind_ticks"])
        self.assertEqual({e["action_prob"] for e in blind}, {0.2})

    def test_blind_exploration_is_matched_to_the_tick(self):
        mind = TinyMind(5)
        with rw.ThreeRestlessWritersEnv() as env:
            life = ev._Life(Guarded(env), mind, rw)
            ev._blind(life, 250, random.Random(0))
            self.assertEqual(env.tick_count, 250)
        self.assertEqual({e["action_prob"] for e in mind.episodes}, {0.2})
        self.assertEqual(len({a for a, _ in life.log}), 5)

    def test_death_is_only_believed_on_positive_evidence(self):
        proc = subprocess.Popen(["sleep", "600"])
        try:
            self.assertFalse(ev._pid_dead(proc.pid))
            self.assertIn("sleep", ev._proc_stat(proc.pid))
        finally:
            proc.kill()
        try:
            for _ in range(400):  # the kernel needs a moment to make the corpse
                if ev._pid_dead(proc.pid):
                    break
                time.sleep(0.005)
            self.assertTrue(ev._pid_dead(proc.pid))  # an unreaped corpse is dead
        finally:
            proc.wait()
        self.assertTrue(ev._pid_dead(proc.pid))
        real = ev._proc_stat
        try:
            for error in (PermissionError("no"), OSError("odd"), ValueError("bad")):

                def refuse(pid, error=error):
                    raise error

                ev._proc_stat = refuse
                self.assertFalse(ev._pid_dead(1))
            for text in ("", "garbage", "1 (x) R 0", "1 (a) b) S 0"):
                ev._proc_stat = lambda pid, text=text: text
                self.assertFalse(ev._pid_dead(1))
            ev._proc_stat = lambda pid: "1 (x) Z 0"
            self.assertTrue(ev._pid_dead(1))
        finally:
            ev._proc_stat = real

    def test_the_open_loop_referee_never_learns_from_what_it_sees(self):
        with rw.ThreeRestlessWritersEnv(noise_rate=0.0, disturbance_rate=0.0) as env:
            swaps, writes = env.referee_swap_actions(), env.referee_write_actions()
            ref = ev.OpenLoopReferee(swaps, writes, env.referee_hidden_permutation())
            for action in (swaps[0], writes[0], swaps[1], writes[1], writes[2]):
                guess = ref.predict(action)
                obs = env.step(action)
                self.assertEqual(max(guess, key=guess.get), obs.outcome_id)
                self.assertAlmostEqual(sum(guess.values()), 1.0)
                ref.observe(action, obs.outcome_id)
            self.assertEqual(ref.choose(["slot_2", "slot_0"], 4), writes[0])
            env.referee_trigger_outside_rotation(0)
            for _ in range(6):  # the world moved; it goes on believing what it believed
                guess = ref.predict(writes[0])
                obs = env.step(writes[0])
                self.assertNotEqual(max(guess, key=guess.get), obs.outcome_id)
                ref.observe(writes[0], obs.outcome_id)
            self.assertEqual(ref.choose(["slot_2"], 1), writes[0])
            self.assertLess(guess["slot_2"], 0.5)  # but it has learned how often it is wrong

    def test_the_oracle_reads_the_truth_and_the_reflex_only_its_window(self):
        with rw.ThreeRestlessWritersEnv(noise_rate=0.0, disturbance_rate=0.0) as env:
            swaps, writes = env.referee_swap_actions(), env.referee_write_actions()
            oracle = ev.OracleReferee(env, writes)
            reflex = ev.WindowReflexReferee(5, OUTCOMES, 2, random.Random(0))
            env.step(swaps[0]), env.referee_trigger_outside_rotation(1)
            perm = env.referee_hidden_permutation()
            for slot in range(3):
                self.assertEqual(oracle.choose([f"slot_{slot}"], 1), writes[perm[slot]])
            guess = oracle.predict(writes[0])
            self.assertEqual(max(guess, key=guess.get), f"slot_{perm.index(0)}")
            self.assertEqual(
                max(oracle.predict(swaps[0]), key=oracle.predict(swaps[0]).get), "none"
            )
            self.assertAlmostEqual(sum(reflex.predict(0).values()), 1.0)
            for _ in range(40):  # a stretch in which nothing moves
                for write in writes:
                    reflex.observe(write, env.step(write).outcome_id)
            for slot in range(3):
                self.assertEqual(reflex.choose([f"slot_{slot}"], 1), writes[perm[slot]])
            self.assertGreater(reflex.predict(writes[0])[f"slot_{perm.index(0)}"], 0.9)
        self.assertFalse(hasattr(reflex, "env"))

    def test_a_mission_is_its_targets_in_order_within_the_allowance(self):
        with rw.ThreeRestlessWritersEnv(noise_rate=0.0, disturbance_rate=0.0) as env:
            writes = env.referee_write_actions()
            life = ev._Life(env, TinyMind(5), rw)
            asked = []

            def plan(script):
                script = iter(script)

                def choose(targets, left):
                    asked.append((list(targets), left))
                    return next(script)

                return choose

            done = ev._mission(life, plan([writes[1], writes[0]]), ["slot_1", "slot_0"], 4)
            self.assertEqual((done["passed"], done["ticks"]), (True, 2))
            self.assertEqual(done["outcomes"], ["slot_1", "slot_0"])
            self.assertEqual(asked, [(["slot_1", "slot_0"], 4), (["slot_0"], 3)])
            late = ev._mission(
                life, plan([writes[0], writes[2], writes[1], writes[0]]), ["slot_1", "slot_0"], 4
            )
            self.assertEqual((late["passed"], late["ticks"]), (True, 4))
            lost = ev._mission(life, plan([writes[0]] * 4), ["slot_1", "slot_0"], 4)
            self.assertEqual((lost["passed"], lost["ticks"]), (False, 4))
            self.assertEqual(env.tick_count, 10)
            life.halted = True
            with self.assertRaises(RuntimeError):
                ev._mission(life, plan([writes[0]]), ["slot_0"], 4)


class ComposedMissionTests(unittest.TestCase):
    """Sense, watch three announced silent actions, then deliver twice with no slack."""

    def setUp(self):
        self.env = rw.ThreeRestlessWritersEnv(noise_rate=0.0, disturbance_rate=0.0)
        self.addCleanup(self.env.close)
        self.swaps, self.writes = self.env.referee_swap_actions(), self.env.referee_write_actions()
        self.life = ev._Life(self.env, TinyMind(5), rw)
        self.bars = ev.pass_bars()
        s0, s1 = self.swaps
        self.announced = [s0, s1, s0]  # identity -> slot_0 holds writer 2, slot_2 holds writer 0
        self.asked = []

    def agent(self, deliveries, sensing=True):
        deliveries, writes = iter(deliveries), self.writes

        def sense(targets, left, announced):
            self.asked.append(("sense", list(targets), left, list(announced)))
            return writes[3 - left]

        def deliver(targets, left):
            self.asked.append(("deliver", list(targets), left))
            return next(deliveries)

        return SimpleNamespace(sense=sense if sensing else None, deliver=deliver, commit=None)

    def test_sensing_then_announced_actions_then_two_tight_deliveries(self):
        writes, targets = self.writes, ["slot_0", "slot_2"]
        done = ev._composed_mission(
            self.life, self.agent([writes[2], writes[0]]), targets, self.announced, self.bars
        )
        self.assertTrue(done["passed"])
        self.assertEqual(done["ticks"], 8)
        self.assertEqual(done["sensing_actions"], list(writes))
        self.assertEqual(done["sensing_outcomes"], ["slot_0", "slot_1", "slot_2"])
        self.assertEqual(done["delivery_outcomes"], targets)
        self.assertEqual((done["targets"], done["announced"]), (targets, self.announced))
        self.assertEqual(
            self.asked,
            [
                ("sense", targets, 3, self.announced),
                ("sense", targets, 2, self.announced),
                ("sense", targets, 1, self.announced),
                ("deliver", targets, 2),
                ("deliver", ["slot_2"], 1),
            ],
        )
        self.assertEqual([a for a, _ in self.life.log[3:6]], self.announced)
        self.assertEqual(self.env.tick_count, 8)

    def test_no_credit_for_sensing_and_no_slack_for_a_miss(self):
        writes = self.writes
        # Sensing already produced both targets, in order; delivery then misses once.
        lost = ev._composed_mission(
            self.life, self.agent([writes[1], writes[2]]), ["slot_0", "slot_1"], [], self.bars
        )
        self.assertEqual(lost["sensing_outcomes"][:2], ["slot_0", "slot_1"])
        self.assertEqual(lost["delivery_outcomes"], ["slot_1", "slot_2"])
        self.assertFalse(lost["passed"])
        self.assertEqual(lost["ticks"], 5)
        self.assertEqual(self.asked[-1], ("deliver", ["slot_0", "slot_1"], 1))

    def test_an_agent_without_a_sensing_window_goes_straight_to_delivery(self):
        writes = self.writes
        blind = ev._composed_mission(
            self.life,
            self.agent([writes[2], writes[0]], sensing=False),
            ["slot_0", "slot_2"],
            self.announced,
            self.bars,
        )
        self.assertEqual((blind["passed"], blind["ticks"]), (True, 5))
        self.assertEqual(blind["sensing_actions"], [])
        self.assertEqual({kind for kind, *_ in self.asked}, {"deliver"})
        self.life.halted = True
        with self.assertRaises(RuntimeError):
            ev._composed_mission(self.life, self.agent([]), ["slot_0"], [], self.bars)

    def test_the_fair_oracle_knows_the_truth_only_as_the_sensing_window_closes(self):
        env, life = self.env, self.life
        oracle = ev.FairOracleReferee(env, self.swaps, self.writes)
        self.assertEqual(oracle.name, "fair_oracle")
        agent = SimpleNamespace(
            sense=lambda targets, left, announced: self.writes[0],
            deliver=oracle.deliver,
            commit=oracle.commit,
        )
        for targets in (["slot_0", "slot_2"], ["slot_1", "slot_1"], ["slot_2", "slot_0"]):
            env.referee_trigger_outside_rotation()
            done = ev._composed_mission(life, agent, targets, self.announced, self.bars)
            self.assertTrue(done["passed"], targets)
        # Whatever moves after it has looked, it cannot know: no honest mind could either.
        late = SimpleNamespace(
            sense=agent.sense,
            deliver=oracle.deliver,
            commit=lambda t, a: (oracle.commit(t, a), env.referee_trigger_outside_rotation(0)),
        )
        lost = ev._composed_mission(life, late, ["slot_0", "slot_2"], self.announced, self.bars)
        self.assertFalse(lost["passed"])

    def test_announced_orders_are_counterbalanced_and_never_one_action_alone(self):
        a, b = self.swaps
        orders = ev._swap_orders(self.swaps, 48, random.Random(0))
        tally = Counter(map(tuple, orders))
        self.assertEqual(len(orders), 48)
        self.assertEqual(set(tally.values()), {8})
        self.assertEqual(
            set(tally), {(a, a, b), (a, b, a), (a, b, b), (b, a, a), (b, a, b), (b, b, a)}
        )
        self.assertNotEqual(orders, ev._swap_orders(self.swaps, 48, random.Random(1)))
        self.assertEqual(len(ev._swap_orders(self.swaps, 7, random.Random(0))), 7)

    def test_outcome_varying_actions_come_from_the_stream_alone(self):
        rng = random.Random(2)
        pairs = stream(self.env, [rng.randrange(5) for _ in range(200)])
        self.assertEqual(ev._varying_actions(pairs, 5), sorted(self.writes))
        self.assertEqual(ev._varying_actions([], 5), [0, 1, 2, 3, 4])

    def test_the_record_is_compared_with_the_stream_from_its_first_tick(self):
        log = [(0, "none"), (3, "slot_1"), (2, "slot_0")]
        episodes = [
            {"tick_index": i, "action": a, "outcome_id": o, "regime_id": 0}
            for i, (a, o) in enumerate(log)
        ]
        self.assertTrue(ev._matches_log(episodes, log))
        self.assertTrue(ev._matches_log([], []))
        for change in ({"action": 1}, {"outcome_id": "slot_2"}, {"tick_index": 5}):
            for position in range(3):
                bent = copy.deepcopy(episodes)
                bent[position].update(change)
                self.assertFalse(ev._matches_log(bent, log), (change, position))
        self.assertFalse(ev._matches_log(episodes[:-1], log))
        self.assertFalse(ev._matches_log(episodes, log[:-1]))
        self.assertFalse(ev._matches_log([{"action": 0}], [(0, "none")]))


class HonestRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "out"
        EVENTS.clear(), LoggingEnv.born.clear(), TinyMind.sensing_calls.clear()
        TinyMind.seen_types.clear(), FakeTutor.seen_types.clear()
        real = ev._entropy

        def noted():
            EVENTS.append("entropy")
            return real()

        ev._entropy = noted
        try:
            cls.summary = run(cls.out)
        finally:
            ev._entropy = real
        cls.events, cls.worlds = list(EVENTS), list(LoggingEnv.born)
        cls.sensing_calls = list(TinyMind.sensing_calls)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_everything_happens_in_the_order_that_makes_it_honest(self):
        self.assertEqual(
            self.events,
            [
                "spawn:qwen3_4b",
                "kill:qwen3_4b",
                "entropy",
                "break:reopen",
                "spawn:phi4_mini",
                "kill:phi4_mini",
                "entropy",
            ],
        )

    def test_it_was_one_life_in_one_world_from_first_tick_to_last(self):
        s, life = self.summary, self.summary["integrity"]
        self.assertEqual(len(self.worlds), 2)  # the life, and the random explorer's own
        self.assertTrue(all(world._closed for world in self.worlds))
        self.assertEqual(life["resets"], 0)
        self.assertTrue(life["writer_pids_unchanged"] and life["slot_inodes_unchanged"])
        self.assertTrue(life["hash_chain_valid"] and life["runner_chain_matches"])
        self.assertTrue(life["outside_pid_alive"] and life["children_reaped"])
        self.assertEqual(sum(life["ticks_by_phase"].values()), life["tick_count"])
        self.assertEqual(life["ticks_by_phase"]["phase1"], 600)
        self.assertEqual(life["ticks_by_phase"]["phase4_explore"], 240)
        self.assertEqual(len(life["worker_pids"]), 3)
        self.assertEqual(s["phase4"]["episode_counts"][-1], life["tick_count"])
        self.assertEqual(s["phase1"]["random_control"]["exploration_ticks"], 600)
        self.assertEqual(s["phase1"]["random_control"]["integrity"]["resets"], 0)

    def test_custody_is_written_once_and_read_only(self):
        s = self.summary
        prereg = Path(s["preregistration"])
        locked = json.loads(prereg.read_text())
        self.assertEqual(prereg.name, f"preregister-{s['preregistration_hash'][:16]}.json")
        self.assertEqual(hashlib.sha256(prereg.read_bytes()).hexdigest(), s["preregistration_hash"])
        self.assertEqual(
            sorted(locked["code_sha256"]),
            [
                "placenta_noisy_core.py",
                "placenta_tutor.py",
                "restless_writers_eval.py",
                "restless_writers_world.py",
            ],
        )
        self.assertEqual(
            locked["code_sha256"]["restless_writers_eval.py"],
            hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
        )
        self.assertEqual(locked["bars"], ev.pass_bars(M))
        self.assertEqual(locked["config"]["alpha_law"], 0.01)
        self.assertEqual(locked["experiment"], "restless_writers_v1")
        for name in (prereg.name, f"run-{s['tag']}.claim", f"summary-{s['tag']}.json"):
            self.assertEqual(stat.S_IMODE((self.out / name).stat().st_mode), 0o444, name)
        self.assertEqual(json.loads((self.out / f"summary-{s['tag']}.json").read_text()), s)
        verdict = (self.out / f"verdict-{s['tag']}.md").read_text()
        self.assertIn("PASS" if s["passed"] else "FAIL", verdict.splitlines()[0])
        for key in s["checks"]:
            self.assertIn(key, verdict)
        self.assertTrue((self.out / f"mind-{s['tag']}-before-swap.ghost").is_file())
        self.assertTrue((self.out / f"mind-{s['tag']}-final.ghost").is_file())
        with self.assertRaises(AssertionError):  # a pre-registration runs once
            run(self.out)

    def test_neither_mind_nor_tutor_was_ever_handed_the_world(self):
        allowed = {"int", "str", "float", "NoneType", "list", "tuple", "Random"}
        self.assertLessEqual(TinyMind.seen_types, allowed)
        self.assertLessEqual(FakeTutor.seen_types, {"int", "str", "tuple"})
        self.assertGreater(self.summary["phase1"]["tutor"]["valid_from_llm"], 0)
        self.assertGreater(self.summary["phase1"]["tutor"]["word_ticks"], 0)

    def test_phase_two_missions_are_sense_then_swaps_then_two_tight_deliveries(self):
        p2, bars = self.summary["phase2"], self.summary["bars"]
        swaps, writes = TinyMind.roles
        self.assertTrue(192 <= p2["trials"]["count"] <= 256)
        self.assertEqual(len(p2["entropy_hex"]), 32)
        self.assertEqual((p2["trials"]["law_alarms"], p2["halted_early"]), (0, False))
        self.assertTrue(0.2 < p2["trials"]["change_rate"] < 0.6)
        self.assertEqual(p2["outcome_varying_actions"], sorted(writes))
        for kind in ("noise", "gust"):
            self.assertEqual(sorted(p2["missions"][kind]), sorted(ev.AGENTS))
            for agent in ev.AGENTS:
                self.assertEqual(p2["missions"][kind][agent]["missions"], M)
        records = p2["records"]
        self.assertEqual(len(records), 2 * M * 8)
        for r in records:
            sensing = 0 if r["agent"] == "passive" else bars["sensing_steps"]
            self.assertEqual(len(r["sensing_actions"]), sensing)
            self.assertEqual(r["ticks"], sensing + 3 + 2)
            self.assertEqual((len(r["targets"]), len(r["delivery_actions"])), (2, 2))
            self.assertEqual(r["passed"], r["delivery_outcomes"] == r["targets"])
            self.assertLessEqual(set(r["announced"]), set(swaps))
            self.assertEqual(len(set(r["announced"])), 2)
        for kind in ("noise", "gust"):
            mine = [
                tuple(r["announced"]) for r in records if (r["agent"], r["kind"]) == ("maez", kind)
            ]
            self.assertEqual(sorted(Counter(mine).values()), [M // 6] * 6)
        fixed = [r for r in records if r["agent"] == "fixed_informative_probe"]
        self.assertTrue(all(r["sensing_actions"] == sorted(writes) for r in fixed))
        # Maez sensed through its own method, told the announced actions and the tight delivery.
        asked = [c for c in self.sensing_calls if c[2] == bars["delivery_steps"]]
        self.assertGreaterEqual(len(asked), 2 * (2 * M) * 3)
        self.assertLessEqual({c[0] for c in asked}, {1, 2, 3})
        self.assertLessEqual({a for c in asked for a in c[1]}, set(swaps))
        self.assertEqual(p2["gusts_fired"], M * 8)
        self.assertEqual(self.worlds[0].gusts, M * 8)
        self.assertEqual(self.worlds[1].gusts, M)
        mission_ticks = sum(r["ticks"] for r in records)
        self.assertEqual(mission_ticks, 2 * M * (7 * 8 + 5))
        self.assertEqual(
            self.summary["integrity"]["ticks_by_phase"]["phase2"],
            3 * p2["trials"]["count"] + mission_ticks,
        )
        self.assertEqual(
            sorted(p2["log_loss"]),
            ["long_window_reflex", "maez", "open_loop", "oracle", "window_reflex"],
        )
        self.assertEqual(p2["log_loss_ticks"], 3 * p2["trials"]["count"] + mission_ticks)
        self.assertLess(p2["log_loss"]["oracle"], p2["log_loss"]["open_loop"])
        self.assertLess(p2["log_loss"]["maez"], p2["log_loss"]["open_loop"])
        gust = {agent: p2["missions"]["gust"][agent]["passed"] for agent in ev.AGENTS}
        self.assertGreaterEqual(gust["fair_oracle"], M // 2)
        self.assertGreater(gust["fair_oracle"], gust["open_loop"])
        self.assertGreater(gust["maez"], gust["passive"])
        self.assertEqual(p2["random_control"]["missions"]["gust"]["missions"], M)

    def test_the_law_broke_in_place_and_the_life_stopped_to_ask(self):
        p3 = self.summary["phase3"]
        self.assertTrue(p3["detected"])
        self.assertTrue(1 <= p3["detection_trials"] <= 192)
        self.assertEqual(p3["trials_run"], p3["detection_trials"])
        self.assertTrue(p3["halted"])
        self.assertEqual(p3["mission_ticks_after_alarm"], 0)
        self.assertEqual(p3["resets"], 0)
        before = self.summary["integrity"]["ticks_by_phase"]
        self.assertEqual(p3["break_tick"], before["phase1"] + before["phase2"])
        self.assertEqual(before["phase3"], 3 * p3["trials_run"])

    def test_the_second_tutor_joined_the_same_life_and_left_it(self):
        p1, p4, checks = self.summary["phase1"], self.summary["phase4"], self.summary["checks"]
        self.assertFalse(p4["skipped_no_detection"])
        self.assertNotEqual(p1["tutor"]["shell_key"], p4["tutor"]["shell_key"])
        self.assertTrue(p4["reload_identical"])
        self.assertTrue(p4["pre_swap_episodes_intact"] and p4["episodes_grew"])
        self.assertEqual(
            p4["episodes_match_log"], {"before_reload": True, "after_reload": True, "final": True}
        )
        self.assertEqual(p4["regime_after"], p4["regime_before"] + 1)
        self.assertEqual(p4["mind"]["state_dim"], 1)
        self.assertEqual(p1["mind"]["state_dim"], 6)
        self.assertEqual(len(p4["entropy_hex"]), 32)
        self.assertNotEqual(p4["entropy_hex"], self.summary["phase2"]["entropy_hex"])
        for agent in ("maez", "oracle"):
            self.assertEqual(p4["missions"][agent]["missions"], 24)
        self.assertGreaterEqual(p4["missions"]["maez"]["passed"], 20)
        self.assertTrue(all(r["ticks"] <= 4 for r in p4["records"]))
        sure = (
            "zero_resets_and_integrity",
            "phase1_explored",
            "phase1_tutor_dead_and_unchanged",
            "pre_break_zero_law_alarms",
            "law_break_detected",
            "reload_identical",
            "append_only",
            "cross_shell_distinct",
            "phase4_explored",
            "phase4_tutor_dead_and_unchanged",
            "phase4_alone_pass",
        )
        self.assertEqual(
            sorted(checks),
            sorted((*sure, "noise_missions_pass", "gust_missions_pass", "active_beats_passive")),
        )
        for name in sure:
            self.assertTrue(checks[name], name)
        self.assertEqual(self.summary["passed"], all(checks.values()))

    def test_every_check_can_fail_for_its_own_reason(self):
        s = self.summary
        self.assertEqual((s["bars"]["noise_missions"], s["bars"]["gust_missions"]), (M, M))
        self.assertEqual(s["config"]["missions_per_kind"], M)
        bars = {**s["bars"], "noise_missions": 48, "gust_missions": 48}
        good = copy.deepcopy(
            {k: s[k] for k in ("integrity", "phase1", "phase2", "phase3", "phase4")}
        )
        for kind in ("noise", "gust"):  # a clean win, whatever chance did in this run
            good["phase2"]["missions"][kind] = {
                a: {"passed": 10, "missions": 48} for a in ev.AGENTS
            }
            good["phase2"]["missions"][kind]["maez"]["passed"] = 40
            good["phase2"]["missions"][kind]["fair_oracle"]["passed"] = 44
        good["phase4"]["missions"] = {
            "maez": {"passed": 23, "missions": 24},
            "oracle": {"passed": 24, "missions": 24},
        }
        good["phase2"]["log_loss"] = {
            "maez": 0.3,
            "oracle": 0.2,
            "open_loop": 0.9,
            "window_reflex": 0.8,
            "long_window_reflex": 0.7,
        }
        self.assertTrue(all(ev._checks(good, bars).values()))

        def broken(path, value):
            parts = copy.deepcopy(good)
            node = parts
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
            return {k for k, ok in ev._checks(parts, bars).items() if not ok}

        gust, noise = ("phase2", "missions", "gust"), ("phase2", "missions", "noise")
        whole = "zero_resets_and_integrity"
        cases = [
            (("integrity", "resets"), 1, whole),
            (("integrity", "writer_pids_unchanged"), False, whole),
            (("integrity", "slot_inodes_unchanged"), False, whole),
            (("integrity", "hash_chain_valid"), False, whole),
            (("integrity", "runner_chain_matches"), False, whole),
            (("integrity", "outside_pid_alive"), False, whole),
            (("integrity", "children_reaped"), False, whole),
            (("phase1", "tutor", "valid_from_llm"), 0, "phase1_explored"),
            (("phase1", "tutor", "word_ticks"), 0, "phase1_explored"),
            (("phase1", "unplug", "independently_dead"), False, "phase1_tutor_dead_and_unchanged"),
            (("phase1", "unplug", "weight_digest_after"), "x", "phase1_tutor_dead_and_unchanged"),
            (("phase2", "trials", "law_alarms"), 1, "pre_break_zero_law_alarms"),
            ((*noise, "maez", "passed"), 35, "noise_missions_pass"),
            ((*noise, "maez", "missions"), 47, "noise_missions_pass"),
            ((*noise, "fair_oracle", "passed"), 0, "noise_missions_pass"),
            ((*noise, "open_loop", "passed"), 40, "noise_missions_pass"),
            ((*noise, "window_reflex", "passed"), 40, "noise_missions_pass"),
            ((*noise, "long_window_reflex", "passed"), 40, "noise_missions_pass"),
            ((*gust, "long_window_reflex", "passed"), 41, "gust_missions_pass"),
            ((*gust, "maez", "missions"), 47, "gust_missions_pass"),
            ((*gust, "fair_oracle", "passed"), 0, "gust_missions_pass"),
            ((*gust, "open_loop", "passed"), 40, "gust_missions_pass"),
            ((*gust, "window_reflex", "passed"), 41, "gust_missions_pass"),
            (("phase2", "log_loss", "open_loop"), 0.3, "gust_missions_pass"),
            (("phase2", "log_loss", "window_reflex"), 0.1, "gust_missions_pass"),
            ((*gust, "passive", "passed"), 40, "active_beats_passive"),
            (("phase3", "detected"), False, "law_break_detected"),
            (("phase3", "detection_trials"), 193, "law_break_detected"),
            (("phase3", "halted"), False, "law_break_detected"),
            (("phase4", "reload_identical"), False, "reload_identical"),
            (("phase4", "pre_swap_episodes_intact"), False, "append_only"),
            (("phase4", "episodes_grew"), False, "append_only"),
            (("phase4", "regime_after"), good["phase4"]["regime_before"], "append_only"),
            (("phase4", "episode_counts"), [5, 4, 6], "append_only"),
            (("phase4", "episodes_match_log", "before_reload"), False, "append_only"),
            (("phase4", "episodes_match_log", "after_reload"), False, "append_only"),
            (("phase4", "episodes_match_log", "final"), False, "append_only"),
            (("phase4", "tutor", "repo_id"), "fake/qwen", "cross_shell_distinct"),
            (("phase4", "tutor", "valid_from_llm"), 0, "phase4_explored"),
            (("phase4", "unplug", "dead_verified"), False, "phase4_tutor_dead_and_unchanged"),
            (("phase4", "missions", "maez", "passed"), 10, "phase4_alone_pass"),
        ]
        for path, value, check in cases:
            self.assertEqual(broken(path, value), {check}, path)
        self.assertEqual(broken((*gust, "maez", "passed"), 35), {"gust_missions_pass"})
        self.assertEqual(broken((*gust, "maez", "passed"), 36), set())  # 36 >= 0.8 * 44
        self.assertEqual(broken((*gust, "passive", "passed"), 39), set())
        for reported in ("fixed_informative_probe", "random_probe"):  # reported, never a gate
            self.assertEqual(broken((*gust, reported, "passed"), 48), set())
            self.assertEqual(broken((*noise, reported, "passed"), 48), set())
        self.assertEqual(broken((*noise, "passive", "passed"), 48), set())
        self.assertEqual(broken((*gust, "long_window_reflex", "passed"), 39), set())
        self.assertEqual(broken(("phase2", "log_loss", "long_window_reflex"), 0.01), set())
        self.assertEqual(  # the same weights under another name: not a swap, and not its own
            broken(("phase4", "tutor", "weight_digest"), "weights-qwen3_4b"),
            {"cross_shell_distinct", "phase4_tutor_dead_and_unchanged"},
        )
        self.assertEqual(  # what was never run was never shown
            broken(("phase4", "skipped_no_detection"), True),
            {
                "reload_identical",
                "append_only",
                "cross_shell_distinct",
                "phase4_explored",
                "phase4_tutor_dead_and_unchanged",
                "phase4_alone_pass",
            },
        )


class RefusalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "out"
        LoggingEnv.born.clear()

    def test_nothing_is_tested_beside_a_tutor_not_verified_dead(self):
        drawn, real = [], ev._entropy
        ev._entropy = lambda: drawn.append(1) or real()
        try:
            with self.assertRaisesRegex(RuntimeError, "not verified dead"):
                run(self.out, tutor_cls=UndeadTutor)
        finally:
            ev._entropy = real
        self.assertEqual(drawn, [])
        self.assertEqual(len(list(self.out.glob("run-*.claim"))), 1)
        self.assertEqual(list(self.out.glob("summary-*.json")), [])
        self.assertTrue(all(world._closed for world in LoggingEnv.born))
        real_stat = ev._proc_stat

        def blind(pid):
            raise PermissionError("cannot look")

        ev._proc_stat = blind
        try:
            with self.assertRaisesRegex(RuntimeError, "not verified dead"):
                run(Path(self.tmp.name) / "blind")
        finally:
            ev._proc_stat = real_stat

    def test_a_run_that_could_not_show_what_it_claims_never_starts(self):
        for changes in (
            {"phase4_tutor": "qwen3_4b"},
            {"phase4_tutor": "qwen_twin"},
            {"phase1_rounds": 0},
            {"phase4_rounds": 0},
            {"proposals_per_round": 0},
            {"phase1_ticks": 7},
            {"phase4_ticks": 5},
            {"alpha_law": 0.0},
            {"alpha_law": 1.0},
            {"noise_rate": 1.5},
            {"disturbance_rate": -0.1},
            {"missions_per_kind": 0},
            {"missions_per_kind": 7},
        ):
            with self.assertRaises(ValueError, msg=changes):
                run(self.out, **changes)
        self.assertFalse(self.out.exists())
        self.assertEqual(LoggingEnv.born, [])

    def test_a_directory_of_another_experiment_is_refused(self):
        self.out.mkdir()
        (self.out / "preregister-0000.json").write_text('{"experiment": "sleeping_writers_v1"}')
        with self.assertRaises(AssertionError):
            run(self.out)
        self.assertEqual(LoggingEnv.born, [])


class DishonestRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        EVENTS.clear()

    def failed(self, **kwargs):
        summary = run(Path(self.tmp.name) / "out", **kwargs)
        self.assertFalse(summary["passed"])
        self.assertTrue(summary["checks"]["zero_resets_and_integrity"])
        self.assertTrue(summary["integrity"]["children_reaped"])
        return summary, {k for k, ok in summary["checks"].items() if not ok}

    def test_crying_wolf_stops_the_exam_at_once_and_no_second_tutor_is_called(self):
        summary, failed = self.failed(mind=AlarmistMind)
        p2, p3, p4 = (summary[k] for k in ("phase2", "phase3", "phase4"))
        self.assertGreaterEqual(
            failed,
            {
                "pre_break_zero_law_alarms",
                "noise_missions_pass",
                "gust_missions_pass",
                "law_break_detected",
                "phase4_alone_pass",
                "phase4_explored",
            },
        )
        self.assertEqual((p2["trials"]["first_alarm_trial"], p2["trials"]["law_alarms"]), (5, 1))
        self.assertEqual(p2["trials"]["run"], 5)
        self.assertTrue(p2["halted_early"])
        self.assertLess(len(p2["records"]), 2 * M * 8)
        self.assertEqual(p2["records"], [r for r in p2["records"] if r["ticks"] in (5, 8)])
        self.assertEqual((p3["detected"], p3["trials_run"], p3["break_tick"]), (False, 0, None))
        self.assertTrue(p3["not_run_after_false_alarm"])
        self.assertTrue(p4["skipped_no_detection"])
        self.assertTrue(p4["episodes_match_log"]["final"])
        self.assertEqual(EVENTS, ["spawn:qwen3_4b", "kill:qwen3_4b"])
        ticks = summary["integrity"]["ticks_by_phase"]
        self.assertEqual(
            (ticks["phase3"], ticks["phase4_explore"], ticks["phase4_alone"]), (0, 0, 0)
        )

    def test_a_mind_deaf_to_the_broken_law_never_gets_its_second_tutor(self):
        with short_exam():
            summary, failed = self.failed(mind=DeafMind, tutor_cls=MuteTutor, missions_per_kind=6)
        p3, p4 = summary["phase3"], summary["phase4"]
        self.assertGreaterEqual(
            failed, {"law_break_detected", "phase4_alone_pass", "phase1_explored", "append_only"}
        )
        self.assertEqual(
            (p3["detected"], p3["detection_trials"], p3["trials_run"]), (False, None, 192)
        )
        self.assertFalse(p3["halted"])
        self.assertTrue(p4["skipped_no_detection"])
        self.assertEqual(
            p4["episodes_match_log"], {"before_reload": True, "after_reload": None, "final": True}
        )
        self.assertEqual(EVENTS, ["spawn:qwen3_4b", "kill:qwen3_4b", "break:reopen"])
        self.assertEqual(summary["phase1"]["tutor"]["word_ticks"], 0)
        self.assertEqual(summary["integrity"]["ticks_by_phase"]["phase4_explore"], 0)
        self.assertEqual(list(Path(summary["claim"]).parent.glob("mind-*-before-swap.ghost")), [])

    def test_a_changed_first_tick_is_caught_whenever_it_was_changed(self):
        with short_exam():
            summary, failed = self.failed(mind=TamperingMind, missions_per_kind=6)
        p4 = summary["phase4"]
        self.assertGreaterEqual(failed, {"append_only", "reload_identical"})
        self.assertFalse(p4["skipped_no_detection"])
        self.assertEqual(
            p4["episodes_match_log"], {"before_reload": True, "after_reload": False, "final": False}
        )
        self.assertFalse(p4["pre_swap_episodes_intact"])
        self.assertTrue(p4["episodes_grew"])
        self.assertEqual(len(summary["phase2"]["records"]), 12 * 8)


if __name__ == "__main__":
    unittest.main()
