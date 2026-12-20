"""Stage-2 falsification matrix and pre-registration runner, driven by fast fake shells.

No model is loaded and nothing is written outside a temporary directory. Both
modules are loaded by file path, so no ``core`` package import runs.
"""

from __future__ import annotations

import hashlib
import importlib.util
import itertools
import json
import math
import random
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/experiments/three_unnamed_tools_eval.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gw = _load("ghost_world_for_eval_tests", ROOT / "core" / "plastic" / "ghost_world.py")
ev = _load("three_unnamed_tools_eval_under_test", SCRIPT)
FAMILY_HOLDING = {0: "B<->C", 1: "A<->C", 2: "A<->B"}  # the swap that leaves slot k alone


class FakeShell:
    """``oracle`` reads all three slots; ``slotK``/``guessK`` read only slot K; ``blind`` none."""

    def __init__(self, mode="oracle", mutate=False, ppl_rise=0.001, raw_rise=4.0, silence=0.0):
        self.mode, self.mutate, self.weights = mode, mutate, 0
        self.ppl_rise, self.raw_rise, self.silence = ppl_rise, raw_rise, silence
        self.seen_digests, self.ppl_calls, self.calls, self.witness_calls = [], [], 0, 0
        self.train_kwargs = None

    def weight_digest(self):
        return hashlib.sha256(str(self.weights).encode()).hexdigest()

    def _result(self, letter, world):
        logits = tuple(1.0 if s == letter else 0.0 for s in gw.SLOTS)
        return SimpleNamespace(
            chosen_token=letter,
            valid=True,
            forced_letter=letter,
            abc_logits=logits,
            prompt_hash=world.abc_prompt_hash,
        )

    def predict_abc(self, world, nerve, *, ghost=None):
        ghost = world.ghost if ghost is None else ghost
        self.seen_digests.append(ghost.digest())
        self.calls += 1
        rows = ghost.matrix(world.handles).reshape(3, gw.MOMENTS, gw.MOMENT_DIM)
        ops = [next((g for g in range(3) if gw.satisfies_goal(r, g)), None) for r in rows]
        letter = "A"
        if self.mode in ("oracle", "blindspot"):
            hits = [s for s, op in zip(gw.SLOTS, ops, strict=True) if op == world.goal]
            letter = hits[0] if len(hits) == 1 else "A"
            if self.mode == "blindspot" and tuple(ops) == (2, 1, 0):
                letter = gw.SLOTS[(gw.SLOTS.index(letter) + 1) % 3]
        elif self.mode.startswith("slot"):
            k = int(self.mode[-1])
            letter = gw.SLOTS[k] if ops[k] == world.goal else gw.SLOTS[(k + 1) % 3]
        elif self.mode.startswith("guess") and ops[int(self.mode[-1])] is not None:
            # The best a one-slot reader can do: read slot k, then answer the other two
            # goals with one fixed, self-consistent guess at how the rest is arranged.
            k = int(self.mode[-1])
            others = [slot for slot in range(3) if slot != k]
            rest = sorted(op for op in range(3) if op != ops[k])
            letter = gw.SLOTS[k if ops[k] == world.goal else others[rest.index(world.goal)]]
        return self._result(letter, world)

    def predict_abc_witness(self, world):
        self.witness_calls += 1
        return self._result(world.abc_target, world)

    def check_empty_silence(self, world, nerve):
        return self.silence

    def perplexity_with_ghost(self, passages, nerve, ghost, handles, *, framed=True):
        assert passages and len(ghost.episodes) > 0 and len(handles) == 3
        self.ppl_calls.append((framed, ghost.digest()))
        rise = self.ppl_rise if framed else self.raw_rise
        return {"base_ppl": 10.0, "ghost_ppl": 10.0 * (1 + rise), "rel_change": rise}


class FakeNerve:
    config = {"kind": "fake", "center": [0.5] * 24}

    def save(self, path):
        Path(path).write_bytes(b"nerve")

    def parameter_count(self):
        return 1163


def fake_api(shell):
    def train_nerve(shell_, train_worlds, dev_worlds, *, seed=0, **nerve_hyper):
        before = shell_.weight_digest()
        shell_.train_kwargs = {"seed": seed, **nerve_hyper}
        shell_.train_sizes = (len(train_worlds), len(dev_worlds))
        if shell_.mutate:
            shell_.weights += 1
        return SimpleNamespace(
            nerve=FakeNerve(),
            history=[{"epoch": 0, "loss": 1.0}],
            dev_accuracy=1.0,
            weight_digest_before=before,
            weight_digest_after=shell_.weight_digest(),
            train_seconds=0.01,
        )

    registry = {
        "qwen3_4b": {"repo_id": "fake/a", "revision": "aaa"},
        "phi4_mini": {"repo_id": "fake/b", "revision": "bbb"},
    }
    return SimpleNamespace(
        SHELL_REGISTRY=registry,
        FrozenShell=SimpleNamespace(from_pretrained=lambda repo_id, revision=None, **_: shell),
        train_nerve=train_nerve,
    )


def config(out_dir, **changes):
    base = ev.default_config()
    base.update({"out_dir": str(out_dir), "train": 18, "dev": 18, "test": 18, **changes})
    return base


class StatisticsTests(unittest.TestCase):
    def test_exact_blocked_sign_flip(self):
        p = ev.paired_randomization_p
        # one row per block is the plain paired sign test
        self.assertEqual(p([1, 1, 1], [0, 0, 0], [0, 1, 2]), 1 / 8)
        self.assertEqual(p([1, 0], [1, 0], [0, 1]), 1.0)
        self.assertEqual(p([1, 1, 0, 1], [0, 0, 1, 1], [0, 1, 2, 3]), 0.5)
        self.assertEqual(p([0, 0], [1, 1], ["x", "y"]), 1.0)
        self.assertEqual(p([], [], []), 1.0)
        # unequal block sizes: differences (+3, -1); only (+3, +1) and (+3, -1) reach +2
        self.assertEqual(p([1, 1, 1, 0], [0, 0, 0, 1], ["a", "a", "a", "b"]), 0.5)
        with self.assertRaises(TypeError):
            p([1], [0])
        with self.assertRaises(ValueError):
            p([1, 1], [0, 0], [0])

    def test_repeats_inside_a_wording_block_do_not_inflate_significance(self):
        p = ev.paired_randomization_p
        clustered = p([1] * 18, [0] * 18, [i // 6 for i in range(18)])
        self.assertEqual(clustered, 1 / 8)  # three wordings are three samples, not eighteen
        self.assertEqual(p([1] * 18, [0] * 18, list(range(18))), 2**-18)
        self.assertEqual(p([1] * 36, [0] * 36, [i // 6 for i in range(36)]), 1 / 64)
        self.assertLess(3 / 64, 0.05)  # six wordings (test=36) is the smallest size that can pass
        self.assertEqual(p([1] * 144, [0] * 144, [i // 6 for i in range(144)]), 2**-24)
        # block order and labels are irrelevant; only membership matters
        labels = [f"test:{i % 3}:0" for i in range(18)]
        self.assertEqual(p([1] * 18, [0] * 18, labels), 1 / 8)

    def test_blocked_sign_flip_matches_brute_force_enumeration(self):
        rng = random.Random(7)
        for _ in range(200):
            k, size = rng.randint(1, 8), rng.randint(1, 6)
            blocks = [b for b in range(k) for _ in range(size)]
            full = [rng.random() < 0.7 for _ in blocks]
            control = [rng.random() < 0.4 for _ in blocks]
            diffs = [
                sum(full[b * size : (b + 1) * size]) - sum(control[b * size : (b + 1) * size])
                for b in range(k)
            ]
            observed = sum(diffs)
            count = sum(
                sum(sign * d for sign, d in zip(signs, diffs, strict=True)) >= observed
                for signs in itertools.product((1, -1), repeat=k)
            )
            self.assertEqual(ev.paired_randomization_p(full, control, blocks), count / 2**k)

    def test_holm(self):
        self.assertEqual([round(p, 12) for p in ev.holm([0.01, 0.04, 0.03])], [0.03, 0.06, 0.06])
        self.assertEqual(ev.holm([0.5, 0.9]), [1.0, 1.0])
        self.assertEqual(ev.holm([]), [])

    def test_bars_are_derived_from_the_test_size(self):
        cdf, quantile = 0.0, None
        for k in range(145):
            cdf += math.comb(144, k) * (1 / 3) ** k * (2 / 3) ** (144 - k)
            if cdf >= 0.975:
                quantile = k
                break
        self.assertEqual(
            ev.pass_bars(144),
            {
                "c1_min_correct": 116,
                "c1_min_per_permutation": 16,
                "c2_pairs_per_family": 48,
                "c2_min_both_right": 32,
                "c3_triples": 48,
                "c3_min_triples": 25,
                "chance_max_correct": quantile,
                "c8_max_abs_rel_change": 0.02,
                "holm_alpha": 0.05,
                "silence_max_abs_diff": 0.0,
            },
        )
        small = ev.pass_bars(18)
        self.assertEqual(
            [small[k] for k in ("c1_min_correct", "c1_min_per_permutation", "c2_min_both_right")],
            [15, 2, 4],
        )
        self.assertEqual((small["c2_pairs_per_family"], small["c3_min_triples"]), (6, 4))
        self.assertEqual(ev.pass_bars(36)["c3_min_triples"], 7)
        for n in range(18, 145, 18):  # strictly more than half the triples at every size
            self.assertGreater(2 * ev.pass_bars(n)["c3_min_triples"], n // 3)
        # the 80% bar sits above the one-slot ceiling of two thirds at every legal size
        for n in range(18, 145, 18):
            self.assertGreater(ev.pass_bars(n)["c1_min_correct"], 2 * n / 3)

    def test_cli_defaults(self):
        args = ev.parse_args([])
        self.assertEqual((args.train, args.dev, args.test), (216, 72, 144))
        self.assertEqual(args.out_dir, "research/three_unnamed_tools_v2")
        self.assertEqual(args.shell, "qwen3_4b")
        self.assertEqual(
            args.nerve_hyper,
            {
                "epochs": 4,
                "batch_size": 18,
                "lr": 3e-3,
                "hidden_dim": 32,
                "n_inject_layers": 8,
                "top_skip_layers": 2,
            },
        )
        other = ev.parse_args(["--test", "18", "--shell", "phi4_mini", "--nerve-hyper", '{"a": 1}'])
        self.assertEqual((other.test, other.shell, other.nerve_hyper), (18, "phi4_mini", {"a": 1}))
        self.assertEqual(ev.EXPERIMENT, "three_unnamed_tools_v2")


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "out"

    def run_with(self, fake, **changes):
        return ev.run(config(self.out, **changes), fake_api(fake), gw=gw)

    def test_oracle_shell_passes_every_bar(self):
        shell = FakeShell()
        summary = self.run_with(shell, test=36)  # six wording blocks: the smallest passable size
        c = summary["controls"]
        self.assertEqual(c["c1_full_ghost"]["correct"], 36)
        self.assertEqual(c["c1_full_ghost"]["real_fs_verified"], 36)
        self.assertEqual(len(c["c1_full_ghost"]["per_permutation"]), 6)
        for row in c["c1_full_ghost"]["per_permutation"].values():
            self.assertEqual(row, {"correct": 6, "n": 6})
        self.assertEqual(len(c["c1_full_ghost"]["per_phrasing"]), 6)
        for row in c["c1_full_ghost"]["per_phrasing"].values():
            self.assertEqual(row, {"correct": 6, "n": 6})
        self.assertEqual(set(c["c2_swap_families"]), {"B<->C", "A<->C", "A<->B"})
        for family in c["c2_swap_families"].values():
            self.assertEqual(family, {"pairs": 12, "both_right": 12})
        self.assertEqual(c["c3_all_goals"], {"triples": 12, "all_three_right": 12})
        self.assertEqual(c["c4_empty_ghost"]["correct"], 12)
        self.assertEqual(c["c5_shuffled_ghost"]["correct"], 0)
        self.assertEqual(c["c6_constant_ghost"]["correct"], 12)
        self.assertEqual(c["c7_witness_reference"]["correct"], 36)
        self.assertEqual(c["silence"]["max_abs_diff"], 0.0)
        self.assertEqual(summary["wording_blocks"], 6)
        self.assertEqual(summary["raw_p"], dict.fromkeys(ev.CHANCE_CONTROLS, 1 / 64))
        self.assertEqual(summary["holm_adjusted_p"], dict.fromkeys(ev.CHANCE_CONTROLS, 3 / 64))
        self.assertTrue(all(p < 0.05 for p in summary["holm_adjusted_p"].values()))
        self.assertTrue(summary["frozen_weights_unchanged"])
        self.assertTrue(all(summary["checks"].values()), summary["checks"])
        self.assertTrue(summary["passed"])
        self.assertEqual(
            set(summary["checks"]),
            {
                "c1_full_ghost",
                "c1_every_permutation",
                "c2_swap_families",
                "c3_all_goals",
                "c4_empty_ghost",
                "c5_shuffled_ghost",
                "c6_constant_ghost",
                "c8_perplexity",
                "holm",
                "silence",
                "frozen_weights",
            },
        )
        self.assertNotIn("c7_witness_reference", summary["checks"])  # reference, never a gate
        # C2 and C3 are regrouped from the C1 answers: only C1, C4, C5 and C6 cost a forward.
        self.assertEqual(shell.calls, 4 * 36)
        self.assertEqual(shell.witness_calls, 36)

    def test_three_wording_blocks_can_never_reach_significance(self):
        summary = self.run_with(FakeShell())  # test=18: a structural smoke size only
        self.assertEqual(summary["wording_blocks"], 3)
        self.assertEqual(summary["raw_p"], dict.fromkeys(ev.CHANCE_CONTROLS, 1 / 8))
        self.assertFalse(summary["checks"]["holm"])
        self.assertFalse(summary["passed"])
        self.assertTrue(all(v for k, v in summary["checks"].items() if k != "holm"))

    def test_hyperparameters_pass_blind_and_are_locked(self):
        shell = FakeShell()
        hyper = {"epochs": 1, "anything": [1, 2], "lr": 0.5}
        summary = self.run_with(shell, nerve_hyper=hyper, seed=3)
        self.assertEqual(shell.train_kwargs, {"seed": 3, **hyper})
        self.assertEqual(shell.train_sizes, (18, 18))
        locked = json.loads(Path(summary["preregistration"]).read_text())
        self.assertEqual(locked["nerve_hyper"], hyper)
        self.assertEqual(locked["experiment"], "three_unnamed_tools_v2")
        self.assertEqual(summary["nerve_config"], FakeNerve.config)
        self.assertEqual(summary["nerve_parameters"], 1163)

    def test_every_one_slot_reader_fails_c1_and_its_own_swap_family(self):
        for k in range(3):
            with self.subTest(slot=k):
                summary = self.run_with(FakeShell(mode=f"slot{k}"), seed=k)
                c = summary["controls"]
                self.assertEqual(c["c1_full_ghost"]["correct"], 12)  # exactly two thirds
                self.assertFalse(summary["checks"]["c1_full_ghost"])
                self.assertEqual(c["c2_swap_families"][FAMILY_HOLDING[k]]["both_right"], 0)
                self.assertFalse(summary["checks"]["c2_swap_families"])
                self.assertFalse(summary["checks"]["c3_all_goals"])
                self.assertFalse(summary["passed"])

    def test_best_one_slot_guesser_gets_half_the_triples_and_fails_c3(self):
        for k in range(3):
            with self.subTest(slot=k):
                summary = self.run_with(FakeShell(mode=f"guess{k}"), seed=k)
                c = summary["controls"]
                self.assertEqual(c["c1_full_ghost"]["correct"], 12)  # still two thirds
                self.assertEqual(c["c3_all_goals"], {"triples": 6, "all_three_right": 3})
                self.assertEqual(summary["bars"]["c3_min_triples"], 4)  # 3/6 is not enough
                self.assertFalse(summary["checks"]["c3_all_goals"])
                self.assertFalse(summary["checks"]["c1_full_ghost"])
                self.assertFalse(summary["passed"])

    def test_one_swap_family_below_its_bar_fails_even_when_others_are_perfect(self):
        summary = self.run_with(FakeShell(mode="slot1"))
        families = summary["controls"]["c2_swap_families"]
        self.assertGreaterEqual(max(f["both_right"] for f in families.values()), 4)
        self.assertFalse(summary["checks"]["c2_swap_families"])

    def test_a_single_failing_permutation_fails_the_run(self):
        summary = self.run_with(FakeShell(mode="blindspot"))
        c1 = summary["controls"]["c1_full_ghost"]
        self.assertEqual(c1["correct"], 15)
        self.assertTrue(summary["checks"]["c1_full_ghost"])  # 15/18 clears the total bar
        self.assertEqual(c1["per_permutation"]["210"], {"correct": 0, "n": 3})
        self.assertFalse(summary["checks"]["c1_every_permutation"])
        self.assertFalse(summary["passed"])

    def test_outputs_and_immutable_preregistration(self):
        summary = self.run_with(FakeShell(), test=36)
        prereg = Path(summary["preregistration"])
        self.assertRegex(prereg.name, r"^preregister-[0-9a-f]{16}\.json$")
        self.assertFalse(prereg.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
        locked = json.loads(prereg.read_text())
        self.assertEqual(
            locked["shell"], {"key": "qwen3_4b", "repo_id": "fake/a", "revision": "aaa"}
        )
        self.assertEqual(locked["splits"], {"train": 18, "dev": 18, "test": 36})
        self.assertEqual(locked["bars"], ev.pass_bars(36))
        self.assertEqual(
            set(locked["code_sha256"]),
            {"ghost_world.py", "ghost_nerve.py", "three_unnamed_tools_eval.py"},
        )
        self.assertEqual(
            locked["code_sha256"]["ghost_world.py"],
            hashlib.sha256(Path(gw.__file__).read_bytes()).hexdigest(),
        )
        self.assertEqual(locked["nerve_hyper"], ev.default_config()["nerve_hyper"])
        tag = summary["tag"]
        self.assertEqual(tag, summary["preregistration_hash"][:8])
        self.assertEqual(prereg.name, f"preregister-{summary['preregistration_hash'][:16]}.json")
        self.assertTrue((self.out / f"nerve-qwen3_4b-{tag}.pt").exists())
        saved = json.loads((self.out / f"summary-qwen3_4b-{tag}.json").read_text())
        self.assertTrue(saved["passed"])
        verdict = (self.out / f"verdict-qwen3_4b-{tag}.md").read_text()
        self.assertIn("PASS", verdict)
        for label in ("C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "Silence", "Frozen"):
            self.assertIn(label, verdict)
        self.assertIn("reference", verdict)
        self.assertIn("exact blocked sign-flip", verdict)
        self.assertIn("6 independent wording blocks", verdict)
        claim = self.out / f"run-qwen3_4b-{tag}.claim"
        self.assertEqual(stat.S_IMODE(claim.stat().st_mode), 0o444)
        claimed = json.loads(claim.read_text())
        self.assertEqual(
            (claimed["shell"], claimed["preregistration_hash"]),
            ("qwen3_4b", summary["preregistration_hash"]),
        )
        self.assertRegex(claimed["claimed_utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d.*\+00:00$")
        self.assertEqual([p.name for p in Path(self.tmp.name).iterdir()], ["out"])

    def test_preregistration_is_written_before_any_test_prediction(self):
        order, shell = [], FakeShell()
        original = shell.predict_abc

        def spy(world, nerve, *, ghost=None):
            order.append(
                bool(list(self.out.glob("preregister-*.json")))
                and bool(list(self.out.glob("run-qwen3_4b-*.claim")))
            )
            return original(world, nerve, ghost=ghost)

        shell.predict_abc = spy
        self.run_with(shell)
        self.assertTrue(order and all(order))

    def test_foreign_experiment_directory_is_refused_untouched(self):
        self.out.mkdir()
        foreign = self.out / "preregister-18c816c54a8743bf.json"
        foreign.write_text(json.dumps({"experiment": "three_unnamed_tools"}))
        with self.assertRaisesRegex(AssertionError, "experiment"):
            self.run_with(FakeShell())
        self.assertEqual([p.name for p in self.out.iterdir()], [foreign.name])
        foreign.write_text("not json")
        with self.assertRaisesRegex(AssertionError, "experiment"):
            self.run_with(FakeShell())

    def test_incomplete_test_set_is_refused(self):
        for size in (12, 17, 162):
            with self.assertRaises(ValueError):
                self.run_with(FakeShell(), test=size)
        self.assertFalse(self.out.exists())

    def test_second_shell_loads_the_exact_same_saved_ghosts(self):
        first, second = FakeShell(), FakeShell()
        one = self.run_with(first)
        two = self.run_with(second, shell="phi4_mini")
        self.assertEqual(one["test_ghost_manifest_sha256"], two["test_ghost_manifest_sha256"])
        self.assertEqual(one["test_ghost_digests"], two["test_ghost_digests"])
        self.assertEqual(len(one["test_ghost_digests"]), 18)
        self.assertNotEqual(one["preregistration_hash"], two["preregistration_hash"])
        self.assertTrue((self.out / f"summary-phi4_mini-{two['tag']}.json").exists())
        self.assertLessEqual(set(one["test_ghost_digests"]), set(second.seen_digests))
        self.assertEqual(len(list(Path(one["test_ghost_dir"]).glob("ghost-*.json"))), 18)
        locked = [json.loads(Path(s["preregistration"]).read_text()) for s in (one, two)]
        self.assertEqual(
            locked[0]["test_ghost_manifest_sha256"], locked[1]["test_ghost_manifest_sha256"]
        )

    def test_ghost_custody_is_locked_inside_the_preregistration(self):
        one = self.run_with(FakeShell())
        ghost_dir = Path(one["test_ghost_dir"])
        manifest = ghost_dir / "manifest.json"
        files = sorted(ghost_dir.iterdir())
        self.assertEqual(len(files), 19)
        for path in files:  # eighteen ghosts and their manifest, all read-only
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o444, path.name)
        first = json.loads(Path(one["preregistration"]).read_text())
        sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        self.assertEqual(first["test_ghost_manifest_sha256"], sha)
        self.assertEqual(one["test_ghost_manifest_sha256"], sha)
        # A careful forger rewrites one ghost (same life, other bytes) AND fixes the manifest.
        entries = json.loads(manifest.read_text())
        victim = ghost_dir / entries["ghosts"][2]["file"]
        data = json.loads(victim.read_text())
        victim.chmod(0o644)
        victim.write_text(json.dumps(data, sort_keys=True, separators=(", ", ": ")))
        entries["ghosts"][2]["raw_file_sha256"] = hashlib.sha256(victim.read_bytes()).hexdigest()
        manifest.chmod(0o644)
        manifest.write_bytes(ev._canonical(entries))
        two = self.run_with(FakeShell(), shell="phi4_mini")  # internally consistent, so it runs
        second = json.loads(Path(two["preregistration"]).read_text())
        forged = hashlib.sha256(manifest.read_bytes()).hexdigest()
        self.assertEqual(second["test_ghost_manifest_sha256"], forged)
        self.assertNotEqual(first["test_ghost_manifest_sha256"], forged)  # the two locks disagree

    def test_ghosts_are_in_custody_before_the_preregistration_is_written(self):
        seen, original = [], ev._preregister

        def spy(out_dir, locked):
            ghost_dir = next(out_dir.glob("test_ghosts-*"))
            manifest = ghost_dir / "manifest.json"
            seen.append(
                locked["test_ghost_manifest_sha256"]
                == hashlib.sha256(manifest.read_bytes()).hexdigest()
            )
            return original(out_dir, locked)

        ev._preregister = spy
        try:
            self.run_with(FakeShell())
        finally:
            ev._preregister = original
        self.assertEqual(seen, [True])

    def test_tampered_saved_ghost_is_refused(self):
        one = self.run_with(FakeShell())
        victim = sorted(Path(one["test_ghost_dir"]).glob("ghost-*.json"))[3]
        gw.generate_world("test", seed=99, index=0).ghost.save(victim)
        with self.assertRaisesRegex(AssertionError, "ghost"):
            self.run_with(FakeShell(), shell="phi4_mini")

    def test_manifest_records_raw_bytes_and_catches_a_rewritten_file(self):
        one = self.run_with(FakeShell())
        ghost_dir = Path(one["test_ghost_dir"])
        manifest = json.loads((ghost_dir / "manifest.json").read_text())
        self.assertEqual(len(manifest["ghosts"]), 18)
        for entry in manifest["ghosts"]:
            raw = (ghost_dir / entry["file"]).read_bytes()
            self.assertEqual(entry["raw_file_sha256"], hashlib.sha256(raw).hexdigest())
        victim = ghost_dir / manifest["ghosts"][2]["file"]
        data = json.loads(victim.read_text())
        victim.chmod(0o644)
        victim.write_text(json.dumps(data, sort_keys=True, separators=(", ", ": ")))  # same life
        self.assertEqual(gw.Ghost.load(victim).digest(), manifest["ghosts"][2]["ghost_digest"])
        with self.assertRaisesRegex(AssertionError, "raw"):
            self.run_with(FakeShell(), shell="phi4_mini")

    def test_existing_ghost_directory_without_a_complete_manifest_is_refused(self):
        one = self.run_with(FakeShell())
        ghost_dir = Path(one["test_ghost_dir"])
        manifest = ghost_dir / "manifest.json"
        saved = manifest.read_text()
        before = sorted(p.read_bytes() for p in ghost_dir.glob("ghost-*"))
        manifest.unlink()
        with self.assertRaisesRegex(AssertionError, "manifest"):
            self.run_with(FakeShell())
        self.assertEqual(sorted(p.read_bytes() for p in ghost_dir.glob("ghost-*")), before)
        short = json.loads(saved)
        short["ghosts"].pop()
        manifest.write_text(json.dumps(short))
        with self.assertRaisesRegex(AssertionError, "manifest"):
            self.run_with(FakeShell())

    def test_a_different_preregistration_never_overwrites_earlier_evidence(self):
        one = self.run_with(FakeShell())
        first = {p.name: p.read_bytes() for p in self.out.iterdir() if p.is_file()}
        two = self.run_with(FakeShell(mode="blind"), nerve_hyper={"epochs": 9})
        self.assertNotEqual(one["tag"], two["tag"])
        for name, data in first.items():
            self.assertEqual((self.out / name).read_bytes(), data, name)
        self.assertEqual(len(list(self.out.glob("summary-qwen3_4b-*.json"))), 2)

    def test_a_preregistration_runs_once(self):
        self.run_with(FakeShell(mode="blind"))
        with self.assertRaisesRegex(AssertionError, "runs once"):
            self.run_with(FakeShell())

    def test_an_interrupted_run_leaves_a_claim_and_cannot_be_repeated(self):
        crashing = FakeShell()

        def interrupted(world, nerve, *, ghost=None):
            raise KeyboardInterrupt

        crashing.predict_abc = interrupted
        with self.assertRaises(KeyboardInterrupt):
            self.run_with(crashing)
        claims = list(self.out.glob("run-qwen3_4b-*.claim"))
        self.assertEqual(len(claims), 1)
        self.assertEqual(stat.S_IMODE(claims[0].stat().st_mode), 0o444)
        self.assertEqual(list(self.out.glob("summary-*.json")), [])
        before = claims[0].read_bytes()
        retry = FakeShell()
        with self.assertRaisesRegex(AssertionError, "runs once"):
            self.run_with(retry)
        self.assertEqual((retry.calls, retry.train_kwargs), (0, None))  # refused before any work
        self.assertEqual(claims[0].read_bytes(), before)
        self.assertEqual(list(self.out.glob("summary-*.json")), [])
        # another shell, or another pre-registration, is a different claim and may run
        self.run_with(FakeShell(), shell="phi4_mini")
        self.run_with(FakeShell(), nerve_hyper={"epochs": 9})

    def test_a_summary_without_a_claim_also_blocks_the_run(self):
        one = self.run_with(FakeShell())
        (self.out / f"run-qwen3_4b-{one['tag']}.claim").unlink()
        with self.assertRaisesRegex(AssertionError, "runs once"):
            self.run_with(FakeShell())
        self.assertEqual(list(self.out.glob("run-qwen3_4b-*.claim")), [])

    def test_blind_shell_fails(self):
        summary = self.run_with(FakeShell(mode="blind"))
        self.assertFalse(summary["passed"])
        self.assertEqual(summary["controls"]["c1_full_ghost"]["correct"], 6)
        for check in ("c1_full_ghost", "c1_every_permutation", "c2_swap_families", "holm"):
            self.assertFalse(summary["checks"][check], check)
        self.assertEqual(summary["controls"]["c3_all_goals"]["all_three_right"], 0)
        self.assertIn("FAIL", (self.out / f"verdict-qwen3_4b-{summary['tag']}.md").read_text())

    def test_mutated_weights_fail(self):
        summary = self.run_with(FakeShell(mutate=True))
        self.assertFalse(summary["frozen_weights_unchanged"])
        self.assertFalse(summary["checks"]["frozen_weights"])
        self.assertFalse(summary["passed"])

    def test_any_noise_from_an_empty_ghost_fails(self):
        summary = self.run_with(FakeShell(silence=1e-7))
        self.assertEqual(summary["controls"]["silence"]["max_abs_diff"], 1e-7)
        self.assertFalse(summary["checks"]["silence"])
        self.assertFalse(summary["passed"])

    def test_framed_perplexity_gates_and_raw_prose_is_only_reported(self):
        shell = FakeShell(raw_rise=7255.0)
        summary = self.run_with(shell, test=36)
        c8 = summary["controls"]["c8_perplexity"]
        three = summary["test_ghost_digests"][:3]
        self.assertEqual(shell.ppl_calls, [(True, d) for d in three] + [(False, d) for d in three])
        self.assertEqual(len(set(three)), 3)
        for arm in ("framed", "raw_prose"):
            self.assertEqual(len(c8[arm]["per_ghost_rel_change"]), 3)
            for key in ("base_ppl", "ghost_ppl", "rel_change", "abs_rel_change"):
                self.assertIsInstance(c8[arm][key], float)
        self.assertAlmostEqual(c8["framed"]["abs_rel_change"], 0.001)
        self.assertAlmostEqual(c8["raw_prose"]["abs_rel_change"], 7255.0)
        self.assertTrue(summary["checks"]["c8_perplexity"])  # raw prose never gates
        self.assertTrue(summary["passed"])
        self.assertIn("7255", (self.out / f"verdict-qwen3_4b-{summary['tag']}.md").read_text())
        for seed, rise in ((1, 0.05), (2, -0.95)):
            bad = self.run_with(FakeShell(ppl_rise=rise), seed=seed)
            self.assertFalse(bad["checks"]["c8_perplexity"])
            self.assertFalse(bad["passed"])

    def test_invalid_token_is_never_counted_correct(self):
        shell = FakeShell()
        original = shell._result

        def invalid(letter, world):
            result = original(letter, world)
            result.valid, result.chosen_token = False, "mer"
            return result

        shell._result = invalid
        c1 = self.run_with(shell)["controls"]["c1_full_ghost"]
        self.assertEqual((c1["correct"], c1["invalid"], c1["forced_correct"]), (0, 18, 18))

    def test_a_swap_pair_shown_different_text_aborts(self):
        shell, counter = FakeShell(), iter(range(10**6))
        original = shell._result

        def drifting(letter, world):
            result = original(letter, world)
            result.prompt_hash = f"h{next(counter)}"
            return result

        shell._result = drifting
        with self.assertRaisesRegex(AssertionError, "byte-identical"):
            self.run_with(shell)

    def test_constant_control_is_one_trace_independent_of_the_mapping(self):
        seen, shell = [], FakeShell()
        original = gw.constant_ghost

        def spy(ghost, **kwargs):
            constant = original(ghost, **kwargs)
            seen.append((kwargs, constant.matrix(ghost.handles).tobytes()))
            return constant

        gw.constant_ghost = spy
        try:
            self.run_with(shell)
        finally:
            gw.constant_ghost = original
        self.assertEqual(len(seen), 18)
        self.assertEqual([kwargs for kwargs, _ in seen], [{"trace_index": 0}] * 18)
        self.assertEqual(len({matrix for _, matrix in seen}), 1)

    def test_unknown_shell_and_passages(self):
        with self.assertRaises(KeyError):
            self.run_with(FakeShell(), shell="nope")
        self.assertGreaterEqual(len(ev.PASSAGES), 12)
        self.assertEqual(len(set(ev.PASSAGES)), len(ev.PASSAGES))
        words = sum(len(p.split()) for p in ev.PASSAGES)
        self.assertTrue(1150 <= words <= 1700)
        for passage in ev.PASSAGES:
            lowered = passage.lower()
            for word in (*gw.FORBIDDEN_WORDS, "file", "symbolic", "shortcut", "option"):
                self.assertNotIn(word, lowered)


class HygieneTests(unittest.TestCase):
    def test_script_imports_no_heavy_module_at_import_time(self):
        source = SCRIPT.read_text()
        for banned in ("import torch", "import transformers", "from core", "import core"):
            self.assertNotIn(banned, source)

    def test_default_output_is_not_the_stage_one_directory(self):
        self.assertNotEqual(Path(ev.default_config()["out_dir"]).name, "three_unnamed_tools")


if __name__ == "__main__":
    unittest.main()
