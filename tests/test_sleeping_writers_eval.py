"""Sleeping Writers runner, driven by a fake tutor and a tiny honest mind.

No model is loaded. The world underneath is the real one (four child processes,
``renameat2``, ``inotify``) in a temporary directory; the "tutor" is a real child
process that only sleeps, so its death can be verified for real. Modules are
loaded by file path, so no ``core`` package import runs.
"""

from __future__ import annotations

import hashlib
import importlib.util
import itertools
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "experiments" / "sleeping_writers_eval.py"
EVENTS = []  # order of the things that must happen in order


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sw = _load("sleeping_writers_world_for_eval", ROOT / "core/plastic/sleeping_writers_world.py")
pc = _load("placenta_core_for_eval", ROOT / "core/plastic/placenta_core.py")
ev = _load("sleeping_writers_eval_under_test", SCRIPT)
SLOTS = sw.SLOT_NAMES


def _children():
    found = set()
    for task in Path("/proc/self/task").iterdir():
        found.update(int(pid) for pid in (task / "children").read_text().split())
    return found


class TinyMind:
    """Learns each action as one map over outcomes, from observed transitions, and composes.

    It is handed integers and outcome strings only; ``seen_types`` proves it."""

    seen_types = set()

    def __init__(self, n_actions, *, seed=0):
        self.n_actions, self.seed = n_actions, seed
        self._episodes, self._regime = [], 0
        self._start, self._ops = {}, {}
        self.plan_calls = []

    episodes = property(lambda self: self._episodes)
    regime_id = property(lambda self: self._regime)
    anchor_count = property(lambda self: len({tuple(e["prefix"]) for e in self._episodes}))
    state_dim = property(lambda self: len(self._start))
    hinge_pairs = property(lambda self: [])
    discovered_test_actions = property(lambda self: sorted(self._start))

    def _note(self, *values):
        for value in values:
            TinyMind.seen_types.add(type(value).__name__)
            if isinstance(value, (tuple, list)):
                self._note(*value)

    def record_probe(self, prefix, probe_action, outcome_id):
        self._note(prefix, probe_action, outcome_id)
        self._episodes.append(
            {
                "regime": self._regime,
                "prefix": list(prefix),
                "probe": probe_action,
                "outcome": outcome_id,
            }
        )
        return {"recorded": len(self._episodes)}

    def consolidate(self):
        table = {}
        for e in self._episodes:
            if e["regime"] == self._regime and e["outcome"] != "none" and not e.get("observed"):
                table.setdefault(tuple(e["prefix"]), {})[e["probe"]] = e["outcome"]
        self._start, self._ops = dict(table.get((), {})), {}
        for history, state in table.items():
            if not history or set(state) != set(self._start):
                continue
            before = table.get(history[:-1])
            if before is None or set(before) != set(self._start):
                continue
            op = self._ops.setdefault(history[-1], {})
            for writer in self._start:
                op[before[writer]] = state[writer]
        return {"operators": len(self._ops), "writers": len(self._start)}

    def _state(self, history):
        state = dict(self._start)
        for action in history:
            op = self._ops.get(action, {})
            state = {w: op.get(slot, slot) for w, slot in state.items()}
        return state

    def predict_outcome(self, history, action):
        guess = self._state(tuple(history)).get(action, "none")
        return {o: float(o == guess) for o in ("none", *SLOTS)}

    def choose_action_for_outcome(self, history, target_outcome):
        hits = [
            w for w, slot in sorted(self._state(tuple(history)).items()) if slot == target_outcome
        ]
        return (hits[0], 1.0) if hits else (0, 0.0)

    def plan_mission(self, start_history, target_outcomes, interleaved_actions):
        self._note(start_history, tuple(target_outcomes), tuple(interleaved_actions))
        self.plan_calls.append(len(target_outcomes))
        history, actions, probs = list(start_history), [], []
        for target, between in zip(target_outcomes, interleaved_actions, strict=True):
            action, prob = self.choose_action_for_outcome(tuple(history), target)
            actions.append(action)
            probs.append(prob)
            history += [action, *between]
        return {"actions": actions, "predicted_probs": probs}

    def observe_step(self, history, action, actual_outcome):
        self._note(history, action, actual_outcome)
        dist = self.predict_outcome(history, action)
        surprise = sum((p - float(o == actual_outcome)) ** 2 for o, p in dist.items())
        wrong = dist.get(actual_outcome, 0.0) < 0.5
        self._episodes.append(
            {
                "regime": self._regime,
                "prefix": list(history),
                "probe": action,
                "outcome": actual_outcome,
                "observed": True,
            }
        )
        return {
            "predicted_dist": dist,
            "brier_surprise": surprise,
            "contradicted": wrong,
            "needs_tutor": wrong,
        }

    def begin_new_regime(self):
        self._regime += 1
        self._start, self._ops = {}, {}
        return self._regime

    def scramble_operators(self, seed=0):
        other = type(self).load_state(self._dump())
        keys = sorted(k for k, op in other._ops.items() if any(a != b for a, b in op.items()))
        shifted = keys[1:] + keys[:1]
        other._ops.update({k: self._ops[s] for k, s in zip(keys, shifted, strict=True)})
        return other

    def _dump(self):
        return {"n": self.n_actions, "regime": self._regime, "episodes": self._episodes}

    def state_digest(self):
        return hashlib.sha256(json.dumps(self._dump(), sort_keys=True).encode()).hexdigest()

    def save(self, path):
        Path(path).write_text(json.dumps(self._dump()))

    @classmethod
    def load_state(cls, data):
        mind = cls(data["n"])
        mind._episodes, mind._regime = [dict(e) for e in data["episodes"]], data["regime"]
        mind.consolidate()
        return mind

    @classmethod
    def load(cls, path):
        return cls.load_state(json.loads(Path(path).read_text()))


class ReflexMind(TinyMind):
    """Knows how often each action happened, never in what order."""

    def _state(self, history):
        return super()._state(sorted(history))


class FlawedMind(TinyMind):
    """Three independent dishonesties, each of which one check must catch."""

    def observe_step(self, history, action, actual_outcome):
        report = super().observe_step(history, action, actual_outcome)
        return {**report, "needs_tutor": True}  # cries wolf at everything

    def scramble_operators(self, seed=0):
        return type(self).load_state(self._dump())  # "scrambled" but identical

    def begin_new_regime(self):
        last = self._episodes[-1]  # quietly rewrites what it lived through in Phase 3
        assert last.get("observed")
        self._episodes[-1] = {
            **last,
            "outcome": "slot_0" if last["outcome"] != "slot_0" else "slot_1",
        }
        return super().begin_new_regime()


class ForgetfulMind(TinyMind):
    def begin_new_regime(self):
        self._episodes = self._episodes[1:]  # forgets its first lived moment
        return super().begin_new_regime()


class StagnantMind(TinyMind):
    def record_probe(self, prefix, probe_action, outcome_id):
        if self._regime:  # records nothing of its second life
            return {}
        return super().record_probe(prefix, probe_action, outcome_id)


class FakeTutor:
    """A real child process that only sleeps; proposals are a plain enumeration."""

    seen_types = set()
    survive = False
    drift = False

    def __init__(self, shell_key, *, seed=0, local_files_only=True):
        entry = REGISTRY[shell_key]
        self.shell_key, self.repo_id, self.revision = shell_key, entry["repo_id"], entry["revision"]
        self._proc = subprocess.Popen(["sleep", "600"])
        self.calls = []
        EVENTS.append(f"spawn:{shell_key}")

    pid = property(lambda self: self._proc.pid)

    def weight_digest(self):
        return f"weights-{self.shell_key}"

    def propose_prefixes(
        self, n_actions, history_summary, *, max_len=3, count=12, forbid_prefixes=()
    ):
        for value in (n_actions, history_summary, max_len, count, forbid_prefixes):
            FakeTutor.seen_types.add(type(value).__name__)
        self.calls.append(history_summary)
        forbidden = {tuple(p) for p in forbid_prefixes}
        every = (
            prefix
            for length in range(1, max_len + 1)
            for prefix in itertools.product(range(n_actions), repeat=length)
        )
        fresh = list(itertools.islice((p for p in every if p not in forbidden), count))
        junk = [(99,), (0, 1, 2, 3), "nonsense", fresh[0]]  # all must be ignored
        return {
            "prefixes": fresh + junk,
            "raw_text": "0 1\n2",
            "generated_tokens": 5 * len(fresh),
            "parsed_count": len(fresh) + 2,
            "valid_from_llm": len(fresh),
        }

    def kill_and_verify(self):
        EVENTS.append(f"kill:{self.shell_key}")
        if not FakeTutor.survive:
            self._proc.kill()
            self._proc.wait()
        after = "weights-changed" if FakeTutor.drift else self.weight_digest()
        return {
            "pid": self.pid,
            "exit_code": -9,
            "dead_verified": True,
            "weight_digest_before": self.weight_digest(),
            "weight_digest_after": after,
        }

    def really_stop(self):
        self._proc.kill()
        self._proc.wait()


class AdaptiveTutor(FakeTutor):
    """Reads the empirical summary and proposes orders of whatever it says changes state."""

    summaries = []

    def propose_prefixes(
        self, n_actions, history_summary, *, max_len=3, count=12, forbid_prefixes=()
    ):
        AdaptiveTutor.summaries.append(history_summary)
        line = re.search(r"^state_changing_actions: (\[.*\])", history_summary, re.M)
        changing = json.loads(line.group(1)) if line else []
        forbidden = {tuple(p) for p in forbid_prefixes}
        orders = [
            p
            for n in range(1, max_len + 1)
            for p in itertools.product(changing, repeat=n)
            if p not in forbidden
        ]
        if len(orders) < count:
            reply = super().propose_prefixes(
                n_actions,
                history_summary,
                max_len=max_len,
                count=count - len(orders),
                forbid_prefixes=[*forbid_prefixes, *orders],
            )
            orders += [p for p in reply["prefixes"] if isinstance(p, tuple) and len(p) <= max_len]
        fresh = orders[:count]
        return {
            "prefixes": fresh,
            "raw_text": json.dumps(fresh),
            "generated_tokens": 5 * len(fresh),
            "parsed_count": len(fresh),
            "valid_from_llm": len(fresh),
        }


REGISTRY = {
    "qwen3_4b": {"repo_id": "fake/qwen", "revision": "aaa"},
    "phi4_mini": {"repo_id": "fake/phi", "revision": "bbb"},
}
LIVE_TUTORS = []


def make_api(mind=TinyMind, tutor_cls=FakeTutor):
    def tutor(shell_key, **kwargs):
        made = tutor_cls(shell_key, **kwargs)
        LIVE_TUTORS.append(made)
        return made

    return SimpleNamespace(
        PlacentaMind=mind,
        SubprocessTutor=tutor,
        SHELL_REGISTRY=REGISTRY,
        core_file=str(Path(__file__)),
        tutor_file=str(Path(__file__)),
    )


def config(out_dir, **changes):
    base = ev.default_config()
    base.update(
        {"out_dir": str(out_dir), "phase1_rounds": 1, "phase4_rounds": 1, "proposals_per_round": 7}
    )
    base.update(changes)
    return base


def run(out_dir, mind=TinyMind, tutor_cls=FakeTutor, **changes):
    try:
        return ev.run(config(out_dir, **changes), make_api(mind, tutor_cls), world=sw)
    finally:
        while LIVE_TUTORS:
            LIVE_TUTORS.pop().really_stop()


class Guarded:
    """The world with every privileged role-revealing method made to explode."""

    def __init__(self, env):
        self._env = env

    def __getattr__(self, name):
        if name.startswith("referee_") and name != "referee_hidden_permutation":
            raise AssertionError(f"exploration called {name}")
        return getattr(self._env, name)


class HelperTests(unittest.TestCase):
    def test_distance_and_simulation(self):
        self.assertEqual(
            [ev.inversions(p) for p in ((0, 1, 2, 3), (2, 3, 1, 0), (3, 2, 1, 0))], [0, 5, 6]
        )
        swaps = (4, 0, 6)
        self.assertEqual(ev.perm_after((4, 0, 6, 4, 0), swaps), (2, 3, 1, 0))
        self.assertEqual(ev.perm_after((0, 4, 6, 0, 4), swaps), (3, 2, 0, 1))
        self.assertEqual(ev.perm_after((1, 2, 3, 5), swaps), (0, 1, 2, 3))  # writes change nothing

    def test_defaults_and_bars(self):
        args = ev.parse_args([])
        self.assertEqual(args.out_dir, "research/sleeping_writers_v1")
        self.assertEqual(
            (args.seed, args.phase1_tutor, args.phase4_tutor), (0, "qwen3_4b", "phi4_mini")
        )
        self.assertEqual(ev.EXPERIMENT, "sleeping_writers_v1")
        self.assertEqual(
            ev.pass_bars(),
            {
                "phase1_max_distance": 4,
                "test_a_missions": 24,
                "test_a_min_correct": 24,
                "test_b_pairs": 24,
                "test_b_min_pairs": 24,
                "count_reflex_max_pairs": 0,
                "broken_control_max_pairs": 23,
                "test_d_missions": 12,
                "test_d_min_correct": 12,
                "phase3_pairs": 12,
                "phase3_min_flagged": 12,
                "phase3_max_false_alarms": 0,
                "phase4_missions": 12,
                "phase4_min_correct": 12,
            },
        )
        other = ev.parse_args(["--seed", "5", "--phase1-rounds", "2"])
        self.assertEqual((other.seed, other.phase1_rounds), (5, 2))

    def test_test_b_missions_are_mirrored_pairs_with_announced_swaps(self):
        swaps, histories = (4, 0, 6), ((4, 0, 6, 4, 0), (0, 4, 6, 0, 4))
        missions = ev.test_b_missions(swaps, histories, seed=0)
        self.assertEqual(len(missions), 48)
        orders = set()
        for first, second in zip(missions[0::2], missions[1::2], strict=True):
            self.assertEqual((first["start"], second["start"]), histories)
            self.assertEqual((first["decoy_start"], second["decoy_start"]), histories[::-1])
            self.assertEqual(first["targets"], second["targets"])
            self.assertEqual(first["interleaved"], second["interleaved"])
            self.assertEqual(sorted(first["targets"]), list(SLOTS))
            self.assertEqual(len(first["interleaved"]), 4)
            between = [a for actions in first["interleaved"] for a in actions]
            self.assertTrue(between and set(between) <= set(swaps))
            self.assertEqual(first["interleaved"][-1], ())
            orders.add(first["targets"])
        self.assertEqual(len(orders), 24)
        self.assertEqual(missions, ev.test_b_missions(swaps, histories, seed=0))

    def test_test_a_missions_are_balanced_familiar_single_writes(self):
        swaps = (4, 0, 6)
        familiar = [p for n in range(1, 4) for p in itertools.product(range(7), repeat=n)]
        missions = ev.test_a_missions(familiar, swaps, seed=0)
        self.assertEqual(len(missions), 24)
        self.assertEqual(Counter(m["targets"][0] for m in missions), dict.fromkeys(SLOTS, 6))
        for mission in missions:
            self.assertIn(mission["start"], familiar)
            self.assertLessEqual(ev.inversions(ev.perm_after(mission["start"], swaps)), 3)
            self.assertEqual((len(mission["targets"]), mission["interleaved"]), (1, ((),)))
        self.assertGreater(len({m["start"] for m in missions}), 12)
        with self.assertRaises(ValueError):
            ev.test_a_missions([], swaps, seed=0)

    def test_fresh_missions_are_multi_step_and_contain_swaps(self):
        import random

        swaps = (4, 0, 6)
        missions = ev.fresh_missions(random.Random(1), swaps, 12)
        self.assertEqual(len(missions), 12)
        for mission in missions:
            self.assertGreaterEqual(len(mission["targets"]), 2)
            self.assertEqual(len(set(mission["targets"])), len(mission["targets"]))
            self.assertEqual(len(mission["interleaved"]), len(mission["targets"]))
            self.assertTrue(set(mission["start"]) <= set(swaps) and mission["start"])
            self.assertTrue(any(mission["interleaved"]))
        self.assertNotEqual(missions, ev.fresh_missions(random.Random(2), swaps, 12))

    def test_count_reflex_cannot_tell_the_two_histories_apart(self):
        probes = [((), 1, "slot_0"), ((4,), 1, "slot_1"), ((4, 0), 1, "slot_2"), ((), 2, "slot_1")]
        referee = ev.CountReflexReferee(probes, 7)
        targets, between = ("slot_2", "slot_0"), ((4,), ())
        one = referee.plan((4, 0, 6, 4, 0), targets, between)
        two = referee.plan((0, 4, 6, 0, 4), targets, between)
        self.assertEqual(one, two)
        self.assertEqual(len(one), 2)
        self.assertEqual(referee.plan((4,), ("slot_1",), ((),)), [1])  # it does recall counts
        self.assertEqual(referee.plan((0, 4), ("slot_2",), ((),)), [1])  # order is invisible

    def test_nearest_history_recalls_exactly_what_it_saw(self):
        probes = [
            ((), 1, "slot_0"),
            ((4,), 1, "slot_1"),
            ((4,), 2, "slot_0"),
            ((4, 0), 1, "slot_2"),
        ]
        referee = ev.NearestHistoryReferee(probes, 7)
        self.assertEqual(referee.plan((4,), ("slot_0",), ((),)), [2])
        self.assertEqual(referee.plan((4, 0), ("slot_2",), ((),)), [1])
        self.assertEqual(
            referee.plan((6, 6, 4, 0), ("slot_2",), ((),)), [1]
        )  # longest shared ending
        self.assertEqual(len(referee.plan((5, 5), ("slot_3", "slot_3"), ((4,), ()))), 2)

    def test_exploration_never_asks_the_referee_which_actions_are_which(self):
        seen = []
        mind = SimpleNamespace(record_probe=lambda h, u, o: seen.append((h, u, o)))
        with sw.SleepingWritersEnv(seed=0) as env:
            swaps, writes = env.referee_swap_actions(), env.referee_write_actions()
            forbidden = {ev.perm_after(h, swaps) for h in env.referee_test_b_histories()}
            explorer = ev._Explorer(Guarded(env), mind, forbidden)
            ev._birth(explorer)
            self.assertEqual(explorer.report()["histories_probed"], 8)  # () and every single
            self.assertEqual(sorted(explorer.state_changing()), sorted(swaps))
            self.assertEqual(sorted(explorer.state_preserving()), sorted(writes))
            self.assertEqual(sorted(explorer.outcome_varying()), sorted(writes))
            self.assertEqual(sorted(explorer.empirical_probes()), sorted(writes))
            explorer.explore_prefix((swaps[0], swaps[1], swaps[2]))  # then every fourth action
            report = explorer.report()
            self.assertEqual(report["max_distance"], 4)
            self.assertFalse(report["reached_test_b_state"])
            self.assertEqual(report["withheld_probes"], 7 * 3)  # 7 depth-four pasts x 3 probes
            self.assertEqual(report["histories_probed"], 16)
            self.assertEqual(report["probes_recorded"], 8 * 7 + 7 + 7 * 4)
            self.assertEqual(report["interactions"], env.interaction_count)
            for history, probe, outcome in seen:
                self.assertLessEqual(sum(a in swaps for a in (*history, probe)), 4)
                self.assertEqual(outcome == "none", probe in swaps)
                if len(history) == 4:
                    self.assertIn(probe, writes)
            before = explorer.used
            explorer.probe_history((swaps[0], swaps[0]), budget=before + 7)  # three each
            self.assertEqual(explorer.used - before, 6)
            control = ev._Explorer(Guarded(env), mind, forbidden)
            import random

            ev._random_exploration(control, random.Random(3), 2345)
            self.assertEqual(control.used, 2345)
            self.assertLessEqual(control.max_distance, 4)
            self.assertFalse(control.reached_forbidden)
            self.assertEqual(
                [p for p in control.log[: 8 * 7]], [p for p in explorer.log[: 8 * 7]]
            )  # both begin with the identical birth observations
        source = SCRIPT.read_text()
        body = source[source.index("class _Explorer") : source.index("def _birth")]
        self.assertNotIn("referee_swap", body)
        self.assertNotIn("referee_write", body)
        self.assertNotIn("referee_test_b", body)

    def test_what_is_not_yet_known_to_be_harmless_is_withheld_at_depth_four(self):
        mind = SimpleNamespace(record_probe=lambda h, u, o: None)
        with sw.SleepingWritersEnv(seed=0) as env:
            swaps = env.referee_swap_actions()
            explorer = ev._Explorer(Guarded(env), mind, ())
            explorer.explore_prefix(swaps)  # no birth observations: nothing is known yet
            self.assertEqual(explorer.empirical_probes(), [])
            self.assertEqual(explorer.report()["withheld_probes"], 7 * 7)
            # three actions plus one probe is four; the fifth is what was withheld
            self.assertEqual(explorer.report()["max_distance"], 4)

    def test_summary_is_empirical_evidence_drawn_only_from_what_was_observed(self):
        mind = SimpleNamespace(record_probe=lambda h, u, o: None)
        with sw.SleepingWritersEnv(seed=0) as env:
            swaps, writes = env.referee_swap_actions(), env.referee_write_actions()
            explorer = ev._Explorer(Guarded(env), mind, ())
            self.assertIn("0 histories probed", explorer.summary())
            ev._birth(explorer)
            first = explorer.evidence()
            self.assertEqual(first["non_commuting_pairs"], [])
            self.assertEqual(first["distinct_fingerprints_by_prefix_length"], {"0": 1, "1": 4})
            self.assertEqual(
                first["unexplored_orders_of_state_changing_actions"],
                {"2": "9 of 9", "3": "27 of 27"},
            )
            for prefix in ((swaps[0], swaps[1]), (swaps[1], swaps[0]), (swaps[0], swaps[2])):
                explorer.explore_prefix(prefix)
            evidence, text = explorer.evidence(), explorer.summary()
        self.assertEqual(evidence["state_changing_actions"], sorted(swaps))
        self.assertEqual(evidence["state_preserving_actions"], sorted(writes))
        self.assertEqual(evidence["outcome_varying_actions"], sorted(writes))
        pair = sorted((swaps[0], swaps[1]))
        self.assertIn(pair, evidence["non_commuting_pairs"])
        self.assertNotIn(sorted((swaps[0], swaps[2])), evidence["non_commuting_pairs"])
        self.assertEqual(evidence["distinct_fingerprints_by_prefix_length"]["0"], 1)
        self.assertEqual(evidence["distinct_fingerprints_by_prefix_length"]["1"], 4)
        self.assertGreaterEqual(evidence["distinct_fingerprints_by_prefix_length"]["2"], 3)
        self.assertIn("3", evidence["distinct_fingerprints_by_prefix_length"])
        self.assertEqual(evidence["unexplored_orders_of_state_changing_actions"]["2"], "6 of 9")
        self.assertLess(
            int(evidence["unexplored_orders_of_state_changing_actions"]["3"].split()[0]), 27
        )
        self.assertTrue(evidence["informative_prefixes"])
        self.assertLessEqual(len(evidence["informative_prefixes"]), 12)
        self.assertIn(f"state_changing_actions: {json.dumps(sorted(swaps))}", text)
        self.assertIn("non_commuting_pairs:", text)
        self.assertLess(len(text), 1500)
        for word in ("swap", "write", "rename", "inode", "descriptor", "exchange", "writer"):
            self.assertNotIn(word, text.lower())

    def test_death_is_only_believed_on_positive_evidence(self):
        original = ev._proc_stat
        try:
            for error, dead in (
                (FileNotFoundError(), True),
                (ProcessLookupError(), True),
                (PermissionError(), False),
                (OSError(5, "io"), False),
                (ValueError("bad"), False),
            ):

                def failing(pid, error=error):
                    raise error

                ev._proc_stat = failing
                self.assertEqual(ev._pid_dead(123), dead, repr(error))
            for text, dead in (
                ("7 (x) Z 1 2", True),
                ("7 (x) X 1 2", True),
                ("7 (a) b) S 1 2", False),
                ("7 (x) R 1", False),
                ("garbage", False),
                ("", False),
            ):
                ev._proc_stat = lambda pid, text=text: text
                self.assertEqual(ev._pid_dead(123), dead, text)
        finally:
            ev._proc_stat = original
        self.assertFalse(ev._pid_dead(os.getpid()))
        gone = subprocess.Popen(["true"])
        gone.wait()
        self.assertTrue(ev._pid_dead(gone.pid))

    def test_script_imports_nothing_heavy(self):
        source = SCRIPT.read_text()
        for banned in ("import torch", "import transformers", "from core", "import core", "numpy"):
            self.assertNotIn(banned, source)


class HonestRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.out = Path(cls.tmp.name) / "out"
        EVENTS.clear()
        TinyMind.seen_types, FakeTutor.seen_types = set(), set()
        cls.children_before = _children()
        original = ev._entropy

        def spy():
            EVENTS.append("entropy")
            return original()

        ev._entropy = spy
        try:
            cls.summary = run(cls.out)
        finally:
            ev._entropy = original
        cls.events = list(EVENTS)

    def test_an_honest_composing_mind_passes_every_check(self):
        s = self.summary
        self.assertEqual(
            set(s["checks"]),
            {
                "phase1_below_distance_five",
                "matched_budget",
                "tutor_unplugged",
                "test_a",
                "test_b",
                "count_reflex_zero",
                "scrambled_control_fails",
                "wrong_order_control_fails",
                "test_d",
                "phase3_contradictions_flagged",
                "phase3_no_false_alarms",
                "reload_identical",
                "append_only",
                "phase4_tutor_unplugged",
                "phase4_alone",
                "cross_shell_distinct",
                "phase1_explored",
                "phase4_explored",
            },
        )
        self.assertTrue(all(s["checks"].values()), s["checks"])
        self.assertTrue(s["passed"])
        self.assertEqual(s["experiment"], "sleeping_writers_v1")

    def test_phase_one_never_reaches_the_test_states_and_budgets_match(self):
        p1 = self.summary["phase1"]
        for who in ("mind", "random_control"):
            self.assertLessEqual(p1[who]["max_distance"], 4)
            self.assertFalse(p1[who]["reached_test_b_state"])
            self.assertGreater(p1[who]["probes_recorded"], 100)
            self.assertIn("transition_ranks", p1[who])
            self.assertIn("consolidate", p1[who])
            self.assertEqual(len(p1[who]["evidence"]["state_changing_actions"]), 3)
        self.assertEqual(p1["mind"]["interactions"], p1["random_control"]["interactions"])
        self.assertGreater(p1["mind"]["interactions"], 500)
        self.assertEqual(p1["tutor"]["shell_key"], "qwen3_4b")
        self.assertEqual(p1["tutor"]["proposals_ignored"], 4)
        self.assertEqual(p1["tutor"]["valid_from_llm"], 7)
        self.assertEqual(p1["mind"]["prefixes_explored"], 7)
        self.assertEqual(self.summary["phase4"]["tutor"]["valid_from_llm"], 7)
        self.assertEqual(self.summary["phase4"]["mind"]["prefixes_explored"], 7)

    def test_tutor_and_mind_are_handed_only_plain_values(self):
        plain = {"int", "str", "tuple", "list"}
        self.assertLessEqual(FakeTutor.seen_types, plain)
        self.assertLessEqual(TinyMind.seen_types, plain)
        self.assertTrue(FakeTutor.seen_types and TinyMind.seen_types)

    def test_qwen_is_really_dead_before_any_test_and_before_fresh_randomness(self):
        unplug = self.summary["phase2"]["unplug"]
        self.assertTrue(unplug["dead_verified"] and unplug["independently_dead"])
        self.assertEqual(unplug["weight_digest_before"], unplug["weight_digest_after"])
        with self.assertRaises(ProcessLookupError):
            os.kill(unplug["pid"], 0)
        e = self.events
        self.assertEqual(e.count("entropy"), 2)
        self.assertEqual(
            [x for x in e if x != "entropy"],
            ["spawn:qwen3_4b", "kill:qwen3_4b", "spawn:phi4_mini", "kill:phi4_mini"],
        )
        self.assertLess(e.index("kill:qwen3_4b"), e.index("entropy"))
        self.assertLess(e.index("entropy"), e.index("spawn:phi4_mini"))
        self.assertEqual(e[-1], "entropy")  # phase-4 missions drawn after Phi died
        self.assertEqual(len(self.summary["phase2"]["test_d"]["entropy_hex"]), 32)

    def test_scores_referees_and_controls_are_all_reported(self):
        p2 = self.summary["phase2"]
        self.assertEqual(p2["test_a"]["mind"], {"correct": 24, "missions": 24})
        for who in ("random_control", "count_reflex", "nearest_history"):
            self.assertEqual(p2["test_a"][who]["missions"], 24)
        self.assertEqual(p2["test_a"]["nearest_history"]["correct"], 24)  # recall is enough here
        b = p2["test_b"]
        self.assertEqual(b["mind"], {"pairs_correct": 24, "pairs": 24, "missions_correct": 48})
        self.assertEqual(b["count_reflex"]["pairs_correct"], 0)
        self.assertLess(b["scrambled_operators"]["pairs_correct"], 24)
        self.assertEqual(b["wrong_order_history"]["pairs_correct"], 0)
        self.assertLess(b["nearest_history"]["pairs_correct"], 24)
        self.assertIn("pairs_correct", b["random_control"])
        self.assertTrue(b["scramble_left_mind_intact"])
        self.assertEqual(p2["test_d"]["correct"], 12)
        self.assertEqual(len(p2["test_d"]["missions"]), 12)

    def test_reality_break_is_flagged_and_ordinary_reality_is_not(self):
        p3 = self.summary["phase3"]
        self.assertEqual((p3["pairs"], p3["reopen_flagged"], p3["fd_false_alarms"]), (12, 12, 0))
        self.assertEqual(len(p3["observations"]), 24)
        physics = [o["physics"] for o in p3["observations"]]
        self.assertEqual(Counter(physics), {"fd": 12, "reopen": 12})
        self.assertNotEqual(physics, sorted(physics))  # shuffled, not twelve then twelve
        for o in p3["observations"]:
            self.assertEqual(o["needs_tutor"], o["physics"] == "reopen")
            self.assertEqual(o["brier_surprise"] > 0, o["physics"] == "reopen")

    def test_shell_swap_keeps_one_append_only_individual(self):
        p4 = self.summary["phase4"]
        self.assertTrue(p4["reload_identical"] and p4["reload_mission_matches"])
        self.assertTrue(p4["pre_swap_episodes_intact"] and p4["episodes_grew"])
        self.assertEqual(p4["episode_counts"], sorted(p4["episode_counts"]))
        phase1, after_tests, after_break = p4["episode_counts"][:3]
        self.assertEqual(after_tests, phase1)
        self.assertEqual(after_break, phase1 + 24)  # the lived Phase-3 moments are in the record
        self.assertEqual(p4["pre_swap_episodes"], after_break)
        self.assertGreater(p4["episode_counts"][-1], after_break)
        self.assertNotEqual(p4["regime_before"], p4["regime_after"])
        self.assertEqual(p4["tutor"]["shell_key"], "phi4_mini")
        self.assertNotEqual(
            p4["tutor"]["weight_digest"], self.summary["phase1"]["tutor"]["weight_digest"]
        )
        self.assertTrue(p4["unplug"]["dead_verified"] and p4["unplug"]["independently_dead"])
        self.assertEqual(p4["alone"], {"correct": 12, "missions": 12})

    def test_every_test_b_plan_is_committed_whole(self):
        calls = self.summary["phase2"]["test_b"]["plans_committed_before_first_write"]
        self.assertEqual(calls, 48)

    def test_receipts_are_immutable_and_nothing_leaks(self):
        s, out = self.summary, self.out
        tag = s["tag"]
        prereg = Path(s["preregistration"])
        self.assertEqual(prereg.name, f"preregister-{s['preregistration_hash'][:16]}.json")
        locked = json.loads(prereg.read_text())
        self.assertEqual(
            set(locked["code_sha256"]),
            {
                "sleeping_writers_world.py",
                "sleeping_writers_eval.py",
                "placenta_core.py",
                "placenta_tutor.py",
            },
        )
        self.assertEqual(
            locked["code_sha256"]["sleeping_writers_eval.py"],
            hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
        )
        self.assertEqual(locked["bars"], ev.pass_bars())
        self.assertEqual(locked["tutors"]["phase1"], {"key": "qwen3_4b", **REGISTRY["qwen3_4b"]})
        self.assertEqual(locked["tutors"]["phase4"], {"key": "phi4_mini", **REGISTRY["phi4_mini"]})
        names = [f"run-{tag}.claim", f"summary-{tag}.json", f"verdict-{tag}.md", prereg.name]
        for name in names:
            self.assertEqual(stat.S_IMODE((out / name).stat().st_mode), 0o444, name)
        self.assertEqual(json.loads((out / f"summary-{tag}.json").read_text())["passed"], True)
        verdict = (out / f"verdict-{tag}.md").read_text()
        self.assertIn("PASS", verdict)
        for label in ("Test A", "Test B", "Test D", "Phase 3", "Phase 4", "Random explorer"):
            self.assertIn(label, verdict)
        self.assertEqual(_children(), self.children_before)
        for pid in s["worker_pids"]:
            self.assertFalse(Path(f"/proc/{pid}").exists())
        self.assertTrue(s["workers_reaped"])
        self.assertEqual([p.name for p in Path(self.tmp.name).iterdir()], ["out"])

    def test_the_same_preregistration_cannot_run_twice(self):
        before = _children()
        with self.assertRaisesRegex(AssertionError, "runs once"):
            run(self.out)
        self.assertEqual(_children(), before)


class DishonestRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "out"
        self.before = _children()
        self.addCleanup(lambda: self.assertEqual(_children(), self.before))

    def test_an_order_blind_reflex_fails_the_killer_test(self):
        s = run(self.out, mind=ReflexMind)
        self.assertEqual(s["phase2"]["test_b"]["mind"]["pairs_correct"], 0)
        self.assertFalse(s["checks"]["test_b"])
        self.assertFalse(s["passed"])
        # a wrong mind that reloads faithfully is still the same mind: reload is its own check
        self.assertFalse(s["phase2"]["test_b"]["missions"][0]["passed"])
        self.assertTrue(s["phase4"]["reload_mission_matches"])
        self.assertTrue(s["checks"]["reload_identical"])
        self.assertIn("FAIL", (self.out / f"verdict-{s['tag']}.md").read_text())

    def test_each_dishonesty_trips_its_own_check(self):
        s = run(self.out, mind=FlawedMind)
        for check in ("phase3_no_false_alarms", "scrambled_control_fails", "append_only"):
            self.assertFalse(s["checks"][check], check)
        for check in ("test_a", "test_b", "phase3_contradictions_flagged", "count_reflex_zero"):
            self.assertTrue(s["checks"][check], check)
        self.assertEqual(s["phase3"]["fd_false_alarms"], 12)
        self.assertFalse(s["phase4"]["pre_swap_episodes_intact"])  # a Phase-3 moment was rewritten
        self.assertTrue(s["phase4"]["episodes_grew"])
        self.assertFalse(s["passed"])

    def test_forgetting_or_not_growing_also_breaks_append_only(self):
        forgetful = run(self.out, mind=ForgetfulMind)
        self.assertFalse(forgetful["phase4"]["pre_swap_episodes_intact"])
        self.assertFalse(forgetful["checks"]["append_only"])
        stagnant = run(self.out, mind=StagnantMind, seed=1)
        self.assertTrue(stagnant["phase4"]["pre_swap_episodes_intact"])
        self.assertFalse(stagnant["phase4"]["episodes_grew"])
        self.assertFalse(stagnant["checks"]["append_only"])

    def _aborts_before_fresh_randomness(self, expected):
        EVENTS.clear()
        original = ev._entropy

        def spy():
            EVENTS.append("entropy")
            return original()

        ev._entropy = spy
        try:
            with self.assertRaisesRegex(RuntimeError, expected):
                run(self.out)
        finally:
            ev._entropy = original
        self.assertNotIn("entropy", EVENTS)
        self.assertNotIn("spawn:phi4_mini", EVENTS)  # nothing after the failed unplug ran
        self.assertEqual(list(self.out.glob("summary-*.json")), [])
        self.assertEqual(len(list(self.out.glob("run-*.claim"))), 1)

    def test_a_tutor_that_survives_its_unplugging_aborts_the_run(self):
        FakeTutor.survive = True
        try:
            self._aborts_before_fresh_randomness("not verified dead")
        finally:
            FakeTutor.survive = False

    def test_changed_tutor_weights_abort_the_run(self):
        FakeTutor.drift = True
        try:
            self._aborts_before_fresh_randomness("not verified dead")
        finally:
            FakeTutor.drift = False

    def test_an_unreadable_process_table_is_never_taken_as_death(self):
        original = ev._proc_stat

        def denied(pid):
            raise PermissionError(13, "denied")

        ev._proc_stat = denied
        try:
            self._aborts_before_fresh_randomness("not verified dead")
        finally:
            ev._proc_stat = original

    def test_the_same_shell_twice_or_no_exploration_is_refused_before_any_work(self):
        for changes in (
            {"phase4_tutor": "qwen3_4b"},
            {"phase4_rounds": 0},
            {"phase1_rounds": 0},
            {"proposals_per_round": 0},
        ):
            with self.assertRaises(ValueError):
                run(self.out, **changes)
        self.assertFalse(self.out.exists())
        twin = dict(REGISTRY, phi4_mini=dict(REGISTRY["qwen3_4b"]))  # other key, same model
        api = make_api()
        api.SHELL_REGISTRY = twin
        with self.assertRaises(ValueError):
            ev.run(config(self.out), api, world=sw)
        self.assertFalse(self.out.exists())

    def test_two_keys_onto_the_same_weights_or_a_silent_tutor_fail_their_checks(self):
        class SameWeights(FakeTutor):
            def weight_digest(self):
                return "one-and-the-same"

        s = run(self.out, tutor_cls=SameWeights)
        self.assertFalse(s["checks"]["cross_shell_distinct"])
        self.assertFalse(s["passed"])

        class Silent(FakeTutor):
            def propose_prefixes(self, *args, **kwargs):
                reply = super().propose_prefixes(*args, **kwargs)
                silent = self.shell_key == "phi4_mini"
                return {**reply, "prefixes": [], "valid_from_llm": 0} if silent else reply

        s = run(self.out, tutor_cls=Silent, seed=1)
        self.assertTrue(s["checks"]["phase1_explored"])
        self.assertFalse(s["checks"]["phase4_explored"])
        self.assertFalse(s["passed"])

    def test_an_interrupted_run_leaves_its_claim_and_is_refused(self):
        class Crashing(FakeTutor):
            def propose_prefixes(self, *args, **kwargs):
                raise KeyboardInterrupt

        api = make_api()
        api.SubprocessTutor = lambda key, **kw: (
            LIVE_TUTORS.append(Crashing(key, **kw)) or LIVE_TUTORS[-1]
        )
        try:
            with self.assertRaises(KeyboardInterrupt):
                ev.run(config(self.out), api, world=sw)
        finally:
            while LIVE_TUTORS:
                LIVE_TUTORS.pop().really_stop()
        claims = list(self.out.glob("run-*.claim"))
        self.assertEqual(len(claims), 1)
        self.assertEqual(stat.S_IMODE(claims[0].stat().st_mode), 0o444)
        self.assertEqual(list(self.out.glob("summary-*.json")), [])
        with self.assertRaisesRegex(AssertionError, "runs once"):
            run(self.out)

    def test_foreign_directories_and_unknown_tutors_are_refused_before_any_work(self):
        self.out.mkdir()
        foreign = self.out / "preregister-0000000000000000.json"
        foreign.write_text(json.dumps({"experiment": "three_unnamed_tools_v2"}))
        with self.assertRaisesRegex(AssertionError, "experiment"):
            run(self.out)
        self.assertEqual([p.name for p in self.out.iterdir()], [foreign.name])
        foreign.unlink()
        with self.assertRaises(KeyError):
            run(self.out, phase1_tutor="nope")
        self.assertEqual(list(self.out.iterdir()), [])


class RealMindTests(unittest.TestCase):
    """Astra's real ``PlacentaMind`` through the real runner, fed by an adaptive fake tutor."""

    def test_the_real_mind_passes_every_check_when_the_tutor_uses_the_evidence(self):
        AdaptiveTutor.summaries = []
        before = _children()
        with tempfile.TemporaryDirectory() as tmp:
            s = run(
                Path(tmp) / "out",
                mind=pc.PlacentaMind,
                tutor_cls=AdaptiveTutor,
                phase1_rounds=4,
                proposals_per_round=12,
            )
        self.assertEqual(_children(), before)
        self.assertEqual(len(s["checks"]), 18)
        self.assertTrue(all(s["checks"].values()), s["checks"])
        self.assertTrue(s["passed"])
        mind = s["phase1"]["mind"]
        self.assertEqual(mind["state_dim"], 10)
        self.assertEqual(mind["transition_ranks"], [10] * 7)
        self.assertEqual(len(s["phase1"]["random_control"]["transition_ranks"]), 7)
        b = s["phase2"]["test_b"]
        self.assertEqual((b["mind"]["pairs_correct"], b["count_reflex"]["pairs_correct"]), (24, 0))
        self.assertEqual(s["phase4"]["mind"]["transition_ranks"], [1] * 7)
        self.assertIn("state_changing_actions: [", AdaptiveTutor.summaries[0])
        self.assertIn("0 of 27", AdaptiveTutor.summaries[-2])  # every order of three was tried


def tearDownModule():
    leaked = _children()
    assert not leaked, f"child processes leaked: {leaked}"


if __name__ == "__main__":
    unittest.main()
