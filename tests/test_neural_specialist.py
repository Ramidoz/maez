"""Deterministic offline Option C2 checks."""

from dataclasses import replace
from itertools import pairwise
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import torch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(
    sys, "path", [str(ROOT / "core/plastic"), str(ROOT / "scripts/experiments"), *sys.path]
):
    import composition_world as world
    import neural_specialist as neural
    import specialist_vs_qwen_eval as bench


class SynthesisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.threads = torch.get_num_threads()
        torch.set_num_threads(1)
        cls.train, cls.test, cls.probe = world.generate(32, 9, seed=42)
        cls.records = neural.traces(cls.train)

    @classmethod
    def tearDownClass(cls):
        torch.set_num_threads(cls.threads)

    def test_library(self):
        seq = (1, -2, 3, -4, 5, -6, 7, -8)
        self.assertEqual(len(world.DEFINITIONS), 18)
        self.assertEqual(world.run((seq,), (0, 1)), (tuple(reversed(sorted(seq))),))
        self.assertEqual(world.run((seq,), (3,)), ((1, -1, 2, -2, 3, -3, 4, -4),))
        for op in range(18):
            (row,) = world.run(((999,) * 8,), (op,) * 4)
            self.assertEqual(len(row), 8)
            self.assertTrue(all(abs(v) <= 999 for v in row))
        for bad in [-1, 18, True, 2.0]:
            with self.assertRaises(ValueError):
                world.run((seq,), (bad,))

    def test_split_and_hidden(self):
        self.assertEqual((self.train, self.test, self.probe), world.generate(32, 9, seed=42))
        self.assertEqual(len(self.test), 9)
        edges = {p for task in self.test for p in pairwise(task.program)}
        seen = set()
        for task in [*self.train, *self.test, self.probe]:
            self.assertEqual(len(task.program), 4)
            self.assertNotIn(task.program, seen)
            seen.add(task.program)
            self.assertEqual((len(task.visible), len(task.hidden)), (5, 8))
            self.assertEqual(len({x for x, _ in task.visible + task.hidden}), 13)
            for examples in (task.hidden, task.visible):
                x, y = zip(*examples, strict=True)
                self.assertEqual(world.run(x, task.program), y)
                self.assertGreater(len(set(y)), 1)
                self.assertNotEqual(x, y)
                for a in range(18):
                    self.assertNotEqual(world.run(x, (a,)), y)
        for t in self.train:
            self.assertTrue(edges.isdisjoint(pairwise(t.program)))
        for r in self.records:
            self.assertTrue(edges.isdisjoint(pairwise(r.program)))
            self.assertEqual(world.run(r.start, r.program) == r.goal, r.passed)
        self.assertEqual({r.passed for r in self.records}, {False, True})

    def test_reject_unverified_training(self):
        task = self.train[0]
        with self.assertRaises(ValueError):
            neural.traces([replace(task, program=(0,) * 4)])
        with self.assertRaises(ValueError):
            neural.traces([self.test[0]])

    def test_search_cost_and_replay(self):
        task = self.test[0]
        net = neural.Specialist()
        self.assertTrue(100000 <= sum(p.numel() for p in net.parameters()) <= 2000000)
        self.assertTrue(all(p.device.type == "cpu" for p in net.parameters()))
        initial = net.state_digest()
        net.fit(self.records, epochs=2)
        other = neural.Specialist()
        other.fit(self.records, epochs=2)
        self.assertEqual(net.state_digest(), other.state_digest())
        other = neural.Specialist()
        other.fit(self.records, epochs=2, shuffle=True)
        self.assertNotIn(net.state_digest(), [initial, other.state_digest()])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "net.pt"
            net.save(path)
            with patch.object(torch, "save", side_effect=OSError), self.assertRaises(OSError):
                other.save(path)
            self.assertEqual(list(Path(tmp).iterdir()), [path])
            restored = neural.Specialist.load(path)
        self.assertEqual(net.state_digest(), restored.state_digest())
        for budget in (4, 17, 64):
            with patch.object(world, "run", wraps=world.run) as execute:
                result = net.solve(task.visible, budget=budget)
                self.assertEqual(result.used, execute.call_count)
                self.assertLessEqual(result.used, budget)
                self.assertEqual(len(result.program), 4)
            self.assertEqual(result, restored.solve(task.visible, budget=budget))
        with self.assertRaises(ValueError):
            net.solve(task.visible, budget=3)

    def test_first_pass_and_hidden_only(self):
        task = self.test[0]
        result = bench.retrieve(task.visible, [task, self.train[0]], 64)
        self.assertEqual(result.program, task.program)
        self.assertEqual(result.used, 1)
        self.assertTrue(bench.grade(task, result)["passed"])
        spoiled = replace(task, hidden=task.hidden[:-1] + ((task.hidden[-1][0], ()),))
        self.assertEqual(bench.grade(spoiled, result)["failure"], "visible_only")

    def test_feedback_and_costs(self):
        task = self.probe
        requests = []

        def chat(body):
            requests.append(body)
            plan = (0,) * 4 if len(requests) == 1 else task.program
            return dict(
                model=bench.MODEL,
                usage=dict(prompt_tokens=81, completion_tokens=14),
                choices=[dict(message=dict(content=json.dumps(dict(program=plan))))],
            )

        a, b, calls = bench.qwen(task.visible, chat)
        self.assertEqual((a.used, b.used, len(calls)), (1, 2, 2))
        self.assertEqual(b.program, task.program)
        self.assertEqual(len(requests), 2)
        self.assertIn("json_schema", requests[0]["response_format"])
        prompt = json.dumps(requests[0])
        for d in world.DEFINITIONS:
            self.assertIn(d, prompt)
        self.assertNotIn(bench.compact(task.hidden[0][0]), prompt)
        self.assertIn(bench.compact(sorted(task.visible[0][0])), json.dumps(requests[1]))

    def test_parse_and_paired_summary(self):
        for s in [
            "no",
            "{}",
            "[]",
            '{"program":[true,1,2,3]}',
            '{"program":[18,1,2,3]}',
            '{"program":[0,1,2]}',
            '{"program":[1,2,3,4],"x":1}',
        ]:
            self.assertIsNone(bench.parse(s))
        self.assertEqual(bench.parse('{"program":[1,0,4,2]}'), (1, 0, 4, 2))
        rows = [
            {
                "arms": {
                    a: dict(
                        passed=a != "C",
                        used=4,
                        failure="miss" if a == "C" else None,
                        seconds=0.1,
                        cpu_seconds=0.2,
                    )
                    for a in "CFG"
                }
            }
        ] * 3
        summary = bench.summarize(rows)
        self.assertEqual(summary["C"]["F_minus_arm_ci"], [1, 1])
        self.assertEqual(summary["G"]["F_minus_arm_ci"], [0, 0])
        self.assertEqual(summary["F"]["mean_executions"], 4)
        self.assertEqual(bench.RESAMPLES, 20000)

    def test_pool_invariance(self):
        x, y = zip(*self.test[0].visible, strict=True)
        h = neural.features([x, x[::-1]], [y, y[::-1]], [4, 4])
        p, v = neural.Specialist()(h)
        self.assertEqual(p.shape, (2, 18))
        torch.testing.assert_close(p[0], p[1])
        torch.testing.assert_close(v[0], v[1])

    def test_offline_to_matched_receipt(self):
        def chat(body):
            return dict(
                model=bench.MODEL,
                usage=dict(prompt_tokens=83, completion_tokens=12),
                choices=[dict(message=dict(content='{"program":[1,2,3,4]}'))],
            )

        with (
            TemporaryDirectory() as d,
            patch.object(bench, "EPOCHS", 1),
            patch.object(bench.c1, "local", side_effect=AssertionError),
        ):
            batch = self.test[:3]
            prior = bench.offline(self.train, batch, Path(d) / "test.pt")
            live = bench.live(batch, self.probe, json.loads(json.dumps(prior)), chat)
        self.assertEqual(len(live["rows"]), 3)
        self.assertEqual(live["probe"]["calls"], bench.K)
        self.assertEqual(len(live["probe"]["requests"]), bench.K)
        data = bench.summarize(live["rows"])
        self.assertEqual(live["physical"]["prompt_tokens"], 83 * 3 * bench.K)
        self.assertEqual(data["A"]["calls"], 3)
        self.assertEqual(data["B"]["calls"], 3 * bench.K)
        self.assertEqual(data["F"]["F_minus_arm_ci"], [0, 0])
        self.assertEqual(data["G"]["F_minus_arm_ci"], [0, 0])
        for a, b in zip(prior["rows"], live["rows"], strict=True):
            for arm in "CDEFG":
                self.assertEqual(list(a["arms"][arm]["program"]), b["arms"][arm]["program"])

    def test_reject_broken_probe(self):
        def chat(body):
            return dict(
                model=bench.MODEL,
                usage=dict(prompt_tokens=50, completion_tokens=1),
                choices=[dict(message=dict(content="!"))],
            )

        with self.assertRaisesRegex(RuntimeError, "probe"):
            bench.live(self.test, self.probe, {}, chat)
