"""Offline only. Neither live services nor a model are required."""

from collections import Counter
from itertools import product
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "core/plastic"), *sys.path]):
    from placenta_core import PlacentaMind


def harness():
    with patch.object(sys, "path", [str(ROOT / "scripts/experiments"), *sys.path]):
        import placenta_vs_qwen_eval
    return placenta_vs_qwen_eval


class LookaheadTests(unittest.TestCase):
    def test_delayed_choice_without_episode_access(self):
        # 1 flips a bit. 0 and 1 look identical. Only 2 reports it.
        mind = PlacentaMind(3)
        for n in range(3):
            for h in product(range(3), repeat=n):
                for a in range(3):
                    mind.record_probe(h, a, "xy"[h.count(1) % 2] if a == 2 else "q")
        mind.consolidate()
        args = ((), ["q", "y"], [()])
        greedy = mind.plan_mission(*args)
        self.assertEqual(greedy["actions"][0], 0)
        with patch.object(mind, "_episodes", None):
            self.assertEqual(mind.plan_lookahead(*args, horizon=1), greedy)
            self.assertEqual(mind.plan_lookahead(*args)["actions"], [1, 2])
            self.assertEqual(mind.plan_lookahead((), ["q", "y"], [(1,), ()])["actions"], [0, 2])
            self.assertEqual(mind.plan_lookahead((), [], [])["actions"], [])
        for k in (0, -1, True, 1.5):
            with self.assertRaises((ValueError, TypeError)):
                mind.plan_lookahead(*args, horizon=k)
        with self.assertRaises(ValueError):
            mind.plan_lookahead((), ["x", "z"], [])
        with self.assertRaises(ValueError):
            mind.plan_lookahead((), ["x"] * 30, [()] * 30, horizon=30)

    def test_joint_likelihood_with_noisy_readouts(self):
        mind = PlacentaMind(2)
        for n in range(3):
            for h in product(range(2), repeat=n):
                for a, cut in enumerate((9, 8) if not h or h[-1] == 0 else (1, 2)):
                    for i in range(10):
                        mind.record_probe(h, a, "x" if i < cut else "y")
        mind.consolidate()
        plan = mind.plan_lookahead((), ["x", "y"], [()])
        self.assertEqual(plan["actions"], [1, 0])
        self.assertAlmostEqual(plan["predicted_probs"][0], 0.8)
        self.assertAlmostEqual(plan["predicted_probs"][1], 0.9)

    def test_paired_holdout_feasibility_and_order(self):
        ev = harness()
        w = ev.DelayedWorld(17)
        probes = w.probes()
        missions = w.referee_missions(12)
        self.assertEqual(len(set(missions)), 24)
        self.assertEqual({a for h, _, _ in missions for a in h}, set(w.actions))
        self.assertEqual(missions[:8], w.referee_missions(4))
        for left, right in zip(missions[::2], missions[1::2], strict=True):
            self.assertEqual(Counter(left[0]), Counter(right[0]))
            self.assertEqual(left[1:], right[1:])
            for m in (left, right):
                self.assertGreater(len(m[0]), max(len(h) for h, _, _ in probes))
                wins = {p for p in product(w.actions, repeat=3) if w.referee_outcomes(m, p) == m[1]}
                self.assertTrue(any((b, a, c) not in wins for a, b, c in wins))
        self.assertEqual(probes, ev.DelayedWorld(17).probes())
        self.assertNotEqual(probes, ev.DelayedWorld(18).probes())

    def test_offline_and_reload(self):
        ev = harness()
        with patch("socket.socket", side_effect=AssertionError):
            result = ev.evaluate(3, 4)
        self.assertEqual(set(result["summary"]), set("DEFGH"))
        for arm in "FH":
            self.assertEqual(result["summary"][arm]["pairs"], 12)
        for arm in "DEG":
            self.assertLess(result["summary"][arm]["pairs"], 12)
        for w in result["worlds"]:
            self.assertEqual(w["digest"], w["reload_digest"])
            self.assertEqual(w["arms"]["F"], w["arms"]["H"])
            self.assertEqual(w["fit"]["transition_ranks"], [w["fit"]["state_dim"]] * 4)
        json.dumps(result, allow_nan=False)

    def test_lossless_prompt_and_mocked_scoring(self):
        ev = harness()
        calls = []

        def fake(body):
            calls.append(body)
            content = (
                json.dumps({"plans": [[0, 1, 2]] * 4}) if "response_format" in body else "notes"
            )
            return {
                "model": ev.MODEL,
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 37},
            }

        result = ev.evaluate(2, 2, chat=fake)
        self.assertEqual(len(calls), 8)
        self.assertEqual(set(result["summary"]), set("ABCDEFGH"))
        self.assertEqual(result["summary"]["C"]["completion_tokens"], 148)
        for world in result["worlds"]:
            for arm, requests in world["calls"].items():
                for request in requests:
                    msg = request["body"]["messages"][0]["content"]
                    self.assertNotIn("referee", msg)
                    self.assertNotIn("seed", msg)
                    if arm == "A":
                        self.assertNotIn("probes=", msg)
                    else:
                        line = next(x for x in msg.splitlines() if x.startswith("probes="))
                        self.assertEqual(
                            json.loads(line[7:]), json.loads(json.dumps(world["probes"]))
                        )
        self.assertEqual(result["summary"]["A"]["prompt_tokens"], 200)

    def test_invalid_outputs(self):
        ev = harness()
        for content in ("oops", '{"plans":[[true,1,2]]}', '{"plans":[[4,2,1]]}', '{"plans":[]}'):
            self.assertEqual(ev.parse_plans(content, 1, range(4)), [None])

    def test_ci_resamples_whole_worlds(self):
        ev = harness()
        self.assertEqual(ev.cluster_ci([0, 1]), [0, 1])
        self.assertEqual(ev.cluster_ci([0.25] * 4), [0.25, 0.25])

    def test_probe_once_before_sizing(self):
        ev = harness()
        seen = []

        def fake(body):
            seen.append(body)
            return dict(
                model=ev.MODEL,
                choices=[dict(message=dict(content=json.dumps(dict(plans=[[0, 1, 2]] * 8))))],
                usage=dict(prompt_tokens=1600, completion_tokens=80),
                timings=dict(prompt_ms=800, predicted_ms=4000, predicted_n=80),
            )

        sizing = ev.probe_and_size(fake)
        self.assertEqual(len(seen), 1)
        self.assertLessEqual(sizing["projected_seconds"], 330)
        self.assertGreater(sizing["n_worlds"], 1)
        self.assertIn(sizing["pairs"], range(4, 7))
        self.assertEqual(sizing["probe"]["body"], seen[0])

    def test_referee_counts_pairs_requiring_different_plans(self):
        ev = harness()
        world = ev.DelayedWorld(0)
        cases = world.referee_missions(12)
        wins = [
            {p for p in product(world.actions, repeat=3) if world.referee_outcomes(m, p) == m[1]}
            for m in cases
        ]
        expected = sum(a.isdisjoint(b) for a, b in zip(wins[::2], wins[1::2], strict=True))
        self.assertGreater(expected, 0)
        self.assertEqual(ev.evaluate(1, 12)["worlds"][0]["disjoint_pairs"], expected)
