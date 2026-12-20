"""Real-filesystem world, portable Ghost and anti-cheat split auditor.

Every filesystem action happens inside a fresh temporary directory created by
the module under test. The module is loaded by file path so no ``core`` package
import (and none of its import-time side effects) is involved.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

MODULE_PATH = Path(__file__).resolve().parents[1] / "core" / "plastic" / "ghost_world.py"


def _load():
    spec = importlib.util.spec_from_file_location("ghost_world_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gw = _load()

# [resolves, eq_current_source, eq_initial_source, eq_prev_dest, inode_eq_source, validity]
EXPECTED = {
    0: [[1, 1, 1, 0, 0, 1], [1, 0, 1, 1, 0, 1], [1, 0, 1, 1, 0, 1], [1, 0, 1, 1, 0, 1]],
    1: [[1, 1, 1, 0, 1, 1], [1, 1, 0, 0, 1, 1], [1, 0, 0, 1, 0, 1], [1, 0, 0, 1, 0, 1]],
    2: [[1, 1, 1, 0, 1, 1], [1, 1, 0, 0, 1, 1], [1, 1, 0, 0, 1, 1], [0, 0, 0, 0, 0, 1]],
}


class RealFilesystemTests(unittest.TestCase):
    def test_each_operation_leaves_its_exact_real_consequence_trace(self):
        rng = np.random.default_rng(7)
        for op, expected in EXPECTED.items():
            trace = gw.run_trace(op, rng)
            self.assertEqual(trace.shape, (gw.MOMENTS, gw.MOMENT_DIM))
            self.assertEqual(trace.dtype, np.float64)
            np.testing.assert_array_equal(trace, np.array(expected, dtype=np.float64))

    def test_three_operations_are_pairwise_distinct(self):
        rng = np.random.default_rng(1)
        traces = [gw.run_trace(op, rng).tobytes() for op in range(3)]
        self.assertEqual(len(set(traces)), 3)

    def test_workspaces_are_removed(self):
        before = set(Path(tempfile.gettempdir()).glob(gw.WORKSPACE_PREFIX + "*"))
        gw.run_trace(2, np.random.default_rng(0))
        after = set(Path(tempfile.gettempdir()).glob(gw.WORKSPACE_PREFIX + "*"))
        self.assertEqual(before, after)

    def test_feature_dimension_constant(self):
        self.assertEqual(gw.FEATURE_DIM, gw.MOMENTS * gw.MOMENT_DIM)
        self.assertEqual(gw.FEATURE_DIM, 24)


class GhostTests(unittest.TestCase):
    def setUp(self):
        self.world = gw.generate_world("train", seed=3, index=0)

    def test_ghost_recalls_the_lived_consequences_per_handle(self):
        ghost = self.world.ghost
        self.assertEqual(len(ghost.episodes), 3 * gw.MOMENTS)
        for handle, op in zip(self.world.handles, self.world.mapping, strict=True):
            np.testing.assert_array_equal(
                ghost.recall(handle), np.array(EXPECTED[op], dtype=np.float64).ravel()
            )
        self.assertEqual(ghost.matrix(self.world.handles).shape, (3, gw.FEATURE_DIM))
        np.testing.assert_array_equal(ghost.recall("neverlived"), np.zeros(gw.FEATURE_DIM))

    def test_recall_is_the_average_over_repeated_lives(self):
        ghost = gw.Ghost()
        ghost.write("aa", 0, [1, 1, 1, 0, 0, 1])
        ghost.write("aa", 0, [0, 0, 0, 0, 0, 1])
        np.testing.assert_array_equal(ghost.recall("aa")[:6], [0.5, 0.5, 0.5, 0, 0, 1])
        np.testing.assert_array_equal(ghost.recall("aa")[6:], np.zeros(18))

    def test_episodes_are_append_only_records(self):
        ghost = self.world.ghost
        first = ghost.episodes[0]
        self.assertEqual(set(first), {"episode_id", "tool_handle", "step_index", "obs_vec"})
        self.assertEqual([e["episode_id"] for e in ghost.episodes], list(range(12)))
        with self.assertRaises((TypeError, AttributeError)):
            ghost.episodes.append(first)
        with self.assertRaises(ValueError):
            ghost.write("aa", 0, [1.0, float("nan"), 0, 0, 0, 1])
        with self.assertRaises(ValueError):
            ghost.write("aa", gw.MOMENTS, [1, 0, 0, 0, 0, 1])

    def test_no_operation_name_path_or_inode_leaks(self):
        text = json.dumps(self.world.ghost.to_json()).lower()
        for word in (*gw.FORBIDDEN_WORDS, tempfile.gettempdir().lower()):
            self.assertNotIn(word, text)
        values = {v for e in self.world.ghost.episodes for v in e["obs_vec"]}
        self.assertLessEqual(values, {0.0, 1.0})

    def test_save_load_is_bit_exact(self):
        ghost = self.world.ghost
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ghost.json"
            ghost.save(path)
            loaded = gw.Ghost.load(path)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["ghost.json"])
        self.assertEqual(loaded.digest(), ghost.digest())
        self.assertEqual(len(ghost.digest()), 64)
        self.assertEqual(
            loaded.matrix(self.world.handles).tobytes(), ghost.matrix(self.world.handles).tobytes()
        )
        loaded.write("zz", 0, [1, 0, 0, 0, 0, 1])
        self.assertNotEqual(loaded.digest(), ghost.digest())

    def test_digest_is_deterministic_across_regeneration(self):
        again = gw.generate_world("train", seed=3, index=0)
        self.assertEqual(again.ghost.digest(), self.world.ghost.digest())
        self.assertEqual(again, self.world)


class WorldAndTwinTests(unittest.TestCase):
    def test_world_shape_and_target(self):
        for split in ("train", "dev", "test"):
            for index in range(12):
                world = gw.generate_world(split, seed=5, index=index)
                self.assertEqual(sorted(world.handles), list(world.handles))
                self.assertEqual(sorted(world.menu), list(world.handles))
                self.assertEqual(sorted(world.mapping), [0, 1, 2])
                self.assertEqual(world.mapping[world.handles.index(world.target)], world.goal)
                for handle in world.menu:
                    self.assertIn(handle, world.prompt)
                lowered = world.prompt.lower()
                for word in gw.FORBIDDEN_WORDS:
                    self.assertNotIn(word, lowered)

    def test_all_goals_and_mappings_are_reached(self):
        worlds = gw.generate_split("train", 60, seed=0)
        self.assertEqual({w.goal for w in worlds}, {0, 1, 2})
        self.assertEqual({w.mapping for w in worlds}, set(gw.ALL_MAPPINGS))
        tests = gw.generate_split("test", 60, seed=0)
        self.assertEqual({w.mapping for w in tests}, set(gw.ALL_MAPPINGS))

    def test_twin_has_identical_prompt_and_flipped_target(self):
        for split in ("train", "test"):
            for index in range(9):
                world = gw.generate_world(split, seed=11, index=index)
                twin = gw.make_twin_world(world)
                self.assertEqual(twin.prompt.encode(), world.prompt.encode())
                self.assertEqual(
                    hashlib.sha256(twin.prompt.encode()).hexdigest(), world.prompt_hash
                )
                self.assertEqual(twin.prompt_hash, world.prompt_hash)
                self.assertEqual(twin.handles, world.handles)
                self.assertEqual(twin.menu, world.menu)
                self.assertNotEqual(twin.target, world.target)
                self.assertTrue(
                    all(a != b for a, b in zip(twin.mapping, world.mapping, strict=True))
                )
                self.assertNotEqual(twin.ghost.digest(), world.ghost.digest())
                self.assertIn(twin.mapping, gw.ALL_MAPPINGS)

    def test_witness_transcript_states_facts_without_naming_operations(self):
        world = gw.generate_world("dev", seed=2, index=4)
        text = gw.render_witness_transcript(world)
        lowered = text.lower()
        for word in (*gw.FORBIDDEN_WORDS, tempfile.gettempdir().lower()):
            self.assertNotIn(word, lowered)
        for handle in world.handles:
            self.assertIn(handle, text)
        twin_text = gw.render_witness_transcript(gw.make_twin_world(world))
        self.assertNotEqual(twin_text, text)
        self.assertEqual(text, gw.render_witness_transcript(world))


class HandleInventoryTests(unittest.TestCase):
    def test_syllable_banks_are_disjoint_and_handles_have_distinct_prefixes(self):
        banks = [set(gw.SYLLABLES[s]) for s in ("train", "dev", "test")]
        self.assertFalse(banks[0] & banks[1] or banks[0] & banks[2] or banks[1] & banks[2])
        for split in ("train", "dev", "test"):
            for world in gw.generate_split(split, 20, seed=1):
                self.assertEqual(len({h[:2] for h in world.handles}), 3)
                for handle in world.handles:
                    self.assertRegex(handle, r"^[a-z]+$")

    def test_handles_never_repeat_within_a_split(self):
        worlds = gw.generate_split("train", 80, seed=4)
        handles = [h for w in worlds for h in w.handles]
        self.assertEqual(len(handles), len(set(handles)))

    def test_single_token_filter(self):
        handles = ["kamo", "rituna", "sane"]
        kept = gw.filter_single_token_handles(handles, lambda h: [h] if len(h) == 4 else [h, h])
        self.assertEqual(kept, ["kamo", "sane"])
        clash = gw.filter_single_token_handles(handles, lambda h: ["same"])
        self.assertEqual(clash, ["kamo"])


class AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.train = gw.generate_split("train", 18, seed=0)
        cls.dev = gw.generate_split("dev", 18, seed=0)
        cls.test = gw.generate_split("test", 18, seed=0)

    def test_clean_splits_pass(self):
        gw.audit_splits(self.train, self.dev, self.test)
        twins = [gw.make_twin_world(w) for w in self.test]
        with self.assertRaisesRegex(AssertionError, "duplicate"):  # twins are not new lives
            gw.audit_splits(self.train, self.dev, self.test + twins)

    def _leaky(self, **changes):
        return [dataclasses.replace(self.test[0], **changes), *self.test[1:]]

    def test_handle_overlap_fails(self):
        with self.assertRaisesRegex(AssertionError, "handle"):
            gw.audit_splits(self.train, self.dev, self._leaky(handles=self.train[0].handles))
        with self.assertRaisesRegex(AssertionError, "handle"):
            leaky_dev = [dataclasses.replace(self.dev[0], handles=self.train[0].handles)]
            gw.audit_splits(self.train, leaky_dev, self.test)

    def test_changed_mapping_is_caught(self):
        other = next(m for m in gw.ALL_MAPPINGS if m != self.test[0].mapping)
        with self.assertRaisesRegex(AssertionError, "duplicate|balanced|target"):
            gw.audit_splits(self.train, self.dev, self._leaky(mapping=other))

    def test_unbalanced_permutations_fail(self):
        lives = gw.generate_split("test", 19, seed=0)
        skewed = [w for i, w in enumerate(lives) if i != 5]  # 18 unique lives, permutations 4/2
        self.assertEqual(len({(w.mapping, w.goal_text) for w in skewed}), 18)
        with self.assertRaisesRegex(AssertionError, "balanced"):
            gw.audit_splits(self.train, self.dev, skewed)
        with self.assertRaisesRegex(AssertionError, "balanced"):
            dev = [w for i, w in enumerate(gw.generate_split("dev", 19, seed=0)) if i != 5]
            gw.audit_splits(self.train, dev, self.test)

    def test_template_overlap_fails(self):
        with self.assertRaisesRegex(AssertionError, "template"):
            gw.audit_splits(
                self.train, self.dev, self._leaky(template_id=self.train[0].template_id)
            )

    def test_content_seed_overlap_fails(self):
        with self.assertRaisesRegex(AssertionError, "seed"):
            gw.audit_splits(
                self.train, self.dev, self._leaky(content_seed=self.dev[0].content_seed)
            )

    def test_non_finite_or_non_binary_observation_fails(self):
        bad = gw.Ghost()
        bad.write(self.test[0].handles[0], 0, [1, 0, 0, 0, 0, 1])
        bad._sum[0, 0] = float("inf")
        with self.assertRaisesRegex(AssertionError, "finite"):
            gw.audit_splits(self.train, self.dev, self._leaky(ghost=bad))
        raw = gw.Ghost()
        raw.write(self.test[0].handles[0], 0, [1, 0, 0, 0, 1234567.0, 1])
        with self.assertRaisesRegex(AssertionError, "raw"):
            gw.audit_splits(self.train, self.dev, self._leaky(ghost=raw))

    def test_operation_name_leak_fails(self):
        with self.assertRaisesRegex(AssertionError, "leak"):
            gw.audit_splits(self.train, self.dev, self._leaky(prompt="please symlink it\nAnswer:"))


class ControlGhostTests(unittest.TestCase):
    def setUp(self):
        self.world = gw.generate_world("test", seed=9, index=1)
        self.ghost = self.world.ghost
        self.before = self.ghost.digest()

    def tearDown(self):
        self.assertEqual(self.ghost.digest(), self.before)  # controls never mutate the life

    def test_empty(self):
        empty = gw.empty_ghost(self.ghost)
        self.assertEqual(len(empty.episodes), 0)
        np.testing.assert_array_equal(
            empty.matrix(self.world.handles), np.zeros((3, gw.FEATURE_DIM))
        )

    def test_shuffled_is_a_derangement_of_bindings(self):
        for seed in range(6):
            shuffled = gw.shuffled_ghost(self.ghost, np.random.default_rng(seed))
            original = self.ghost.matrix(self.world.handles)
            moved = shuffled.matrix(self.world.handles)
            self.assertEqual(
                sorted(r.tobytes() for r in moved), sorted(r.tobytes() for r in original)
            )
            for a, b in zip(original, moved, strict=True):
                self.assertFalse(np.array_equal(a, b))

    def test_constant_repeats_one_real_trace_in_every_slot(self):
        original = self.ghost.matrix(self.world.handles)
        by_value = sorted(original, key=lambda v: tuple(float(x) for x in v))
        for trace_index in range(4):
            constant = gw.constant_ghost(self.ghost, trace_index=trace_index)
            rows = constant.matrix(self.world.handles)
            for row in rows:  # one lived trace, so it is not the mean and survives centring
                np.testing.assert_array_equal(row, by_value[trace_index % 3])
            self.assertFalse(np.allclose(rows[0], original.mean(axis=0)))
            self.assertLessEqual(set(rows.ravel().tolist()), {0.0, 1.0})
        with self.assertRaises(TypeError):
            gw.constant_ghost(self.ghost, 1)
        with self.assertRaises(TypeError):  # slot-indexed selection leaked the mapping
            gw.constant_ghost(self.ghost, op_index=0)

    def test_constant_is_identical_across_all_six_permutations(self):
        worlds = [gw.generate_world("test", 0, i) for i in range(6)]
        self.assertEqual({w.mapping for w in worlds}, set(gw.ALL_MAPPINGS))
        for trace_index in range(3):
            mats = [
                gw.constant_ghost(w.ghost, trace_index=trace_index).matrix(w.handles)
                for w in worlds
            ]
            for world, mat in zip(worlds, mats, strict=True):
                self.assertEqual(mat.shape, (3, gw.FEATURE_DIM))
                self.assertEqual(float(np.abs(mat - mats[0]).max()), 0.0)
                mean = world.ghost.matrix(world.handles).mean(axis=0)
                self.assertGreater(float(np.abs(mat[0] - mean).max()), 0.0)
                self.assertGreater(float(np.abs(mat - mean).sum()), 0.0)

    def test_constant_accepts_one_shared_source_trace(self):
        worlds = [gw.generate_world("test", 0, i) for i in range(6)]
        source = worlds[0].ghost.recall(worlds[0].handles[1])
        for world in worlds:
            mat = gw.constant_ghost(world.ghost, source_trace=source).matrix(world.handles)
            for row in mat:
                np.testing.assert_array_equal(row, source)
        with self.assertRaises(ValueError):
            gw.constant_ghost(self.ghost, source_trace=np.zeros(5))


class HygieneTests(unittest.TestCase):
    def test_imports_are_stdlib_and_numpy_only(self):
        tree = ast.parse(MODULE_PATH.read_text())
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                roots.add(node.module.split(".")[0])
        self.assertLessEqual(roots - {"numpy", "__future__"}, set(sys.stdlib_module_names))
        self.assertFalse(roots & {"torch", "transformers", "core", "daemon"})

    def test_public_api(self):
        for name in (
            "ALL_MAPPINGS",
            "FEATURE_DIM",
            "Ghost",
            "World",
            "audit_splits",
            "constant_ghost",
            "empty_ghost",
            "filter_single_token_handles",
            "generate_split",
            "generate_world",
            "make_twin_world",
            "render_witness_transcript",
            "run_trace",
            "shuffled_ghost",
        ):
            self.assertIn(name, gw.__all__)


class SlotProtocolTests(unittest.TestCase):
    def test_slots_follow_handles_and_mapping(self):
        self.assertEqual(gw.SLOTS, ("A", "B", "C"))
        for split in ("train", "dev", "test"):
            worlds = gw.generate_split(split, 18, seed=6)
            for slot in range(3):  # every operation sits equally often in every slot
                counts = [sum(w.mapping[slot] == op for w in worlds) for op in range(3)]
                self.assertEqual(counts, [6, 6, 6])
            for world in worlds:
                self.assertEqual(world.abc_target, gw.SLOTS[world.mapping.index(world.goal)])
                self.assertEqual(
                    gw.SLOTS.index(world.abc_target), world.handles.index(world.target)
                )
                self.assertIn(world.goal_text, world.prompt)
                self.assertEqual(
                    world.abc_prompt, world.goal_text + "\nReply with A, B, or C.\nAnswer:"
                )
                self.assertEqual(
                    world.abc_prompt_hash, hashlib.sha256(world.abc_prompt.encode()).hexdigest()
                )
                for handle in world.handles:
                    self.assertNotIn(handle, world.abc_prompt)

    def test_goal_text_never_uses_a_slot_letter_as_a_file_name(self):
        for family in gw.TEMPLATES.values():
            for goal in family:
                for text in goal:
                    self.assertNotRegex(text, r"\b[ABC]\b")

    def test_twin_shares_abc_prompt_and_flips_abc_target(self):
        world = gw.generate_world("test", seed=1, index=5)
        twin = gw.make_twin_world(world)
        self.assertEqual(twin.abc_prompt.encode(), world.abc_prompt.encode())
        self.assertEqual(twin.abc_prompt_hash, world.abc_prompt_hash)
        self.assertNotEqual(twin.abc_target, world.abc_target)

    def test_world_with_goal_keeps_the_same_life(self):
        world = gw.generate_world("test", seed=1, index=2)
        targets = set()
        for goal in range(3):
            other = gw.world_with_goal(world, goal)
            self.assertEqual(other.ghost.digest(), world.ghost.digest())
            self.assertEqual(
                (other.handles, other.mapping, other.content_seed, other.menu, other.split),
                (world.handles, world.mapping, world.content_seed, world.menu, world.split),
            )
            self.assertEqual(other.goal, goal)
            self.assertEqual(other.goal_text, gw.TEMPLATES["test"][goal][0])
            self.assertEqual(other.template_id, f"test:{goal}:0")
            self.assertEqual(other.abc_target, gw.SLOTS[world.mapping.index(goal)])
            self.assertEqual(other.target, world.handles[world.mapping.index(goal)])
            self.assertIn(other.goal_text, other.prompt)
            targets.add(other.abc_target)
        self.assertEqual(targets, set(gw.SLOTS))
        self.assertEqual(
            gw.world_with_goal(world, 1, template_choice=1).goal_text, gw.TEMPLATES["test"][1][1]
        )
        dev = gw.generate_world("dev", seed=1, index=2)
        self.assertEqual(gw.world_with_goal(dev, 2).goal_text, gw.TEMPLATES["dev"][2][0])
        later = gw.generate_world("test", seed=1, index=18 * 5 + 2)  # phrasing index 5
        for goal in range(3):
            same_phrasing = gw.world_with_goal(later, goal)
            self.assertEqual(same_phrasing.goal_text, gw.TEMPLATES["test"][goal][5])
            self.assertEqual(same_phrasing.template_id, f"test:{goal}:5")
        with self.assertRaises(ValueError):
            gw.world_with_goal(world, 3)

    def test_abc_witness_states_facts_by_option_only(self):
        world = gw.generate_world("test", seed=4, index=7)
        text = gw.render_abc_witness(world)
        for letter in gw.SLOTS:
            self.assertIn(f"Option {letter}", text)
        lowered = text.lower()
        for word in (*gw.FORBIDDEN_WORDS, tempfile.gettempdir().lower(), *world.handles):
            self.assertNotIn(word, lowered)
        self.assertNotEqual(gw.render_abc_witness(gw.make_twin_world(world)), text)

    def test_abc_witness_is_three_decisive_lines_per_option(self):
        seen = set()
        for index in range(6):
            world = gw.generate_world("test", seed=4, index=index)
            text = gw.render_abc_witness(world)
            blocks = [b.splitlines() for b in text.strip().split("\n\n")]
            self.assertEqual([b[0] for b in blocks], ["Option A:", "Option B:", "Option C:"])
            self.assertTrue(all(len(b) == 4 for b in blocks))
            self.assertLess(len(text.split()), 200)
            self.assertNotRegex(text.replace("Option A", "").replace("Option B", ""), r"\b[AB]\b")
            by_op = {op: "\n".join(b[1:]) for op, b in zip(world.mapping, blocks, strict=True)}
            seen.add(tuple(by_op[op] for op in range(3)))
            self.assertEqual(len(set(by_op.values())), 3)  # the three operations read differently
        self.assertEqual(len(seen), 1)  # ... and each reads the same wherever its slot is
        empty = dataclasses.replace(world, ghost=gw.empty_ghost(world.ghost))
        self.assertIn("Option C:", gw.render_abc_witness(empty))

    def test_real_filesystem_verifies_exactly_the_target_letter(self):
        for index in range(9):
            world = gw.generate_world("test", seed=8, index=index)
            verdicts = {s: gw.verify_abc_choice_on_real_fs(world, s) for s in gw.SLOTS}
            self.assertEqual([s for s, ok in verdicts.items() if ok], [world.abc_target])
        self.assertFalse(gw.verify_abc_choice_on_real_fs(world, "D"))
        self.assertFalse(gw.verify_abc_choice_on_real_fs(world, " A"))
        self.assertFalse(gw.verify_abc_choice_on_real_fs(world, ""))

    def test_satisfies_goal_is_one_operation_per_goal(self):
        for goal in range(3):
            met = [gw.satisfies_goal(np.array(EXPECTED[op], dtype=float), goal) for op in range(3)]
            self.assertEqual(met, [op == goal for op in range(3)])

    def test_audit_catches_goal_text_leak(self):
        train = gw.generate_split("train", 9, seed=0)
        dev = gw.generate_split("dev", 6, seed=0)
        test = gw.generate_split("test", 9, seed=0)
        leaky = [dataclasses.replace(test[0], goal_text="make a symlink"), *test[1:]]
        with self.assertRaisesRegex(AssertionError, "leak"):
            gw.audit_splits(train, dev, leaky)


class PhrasingBankTests(unittest.TestCase):
    SIZES = {"train": (12, 216), "dev": (4, 72), "test": (8, 144)}

    def test_three_disjoint_banks_of_the_registered_sizes(self):
        seen = {}
        for split, (per_goal, _) in self.SIZES.items():
            self.assertEqual(len(gw.TEMPLATES[split]), 3)
            for goal_bank in gw.TEMPLATES[split]:
                self.assertEqual(len(goal_bank), per_goal)
                for text in goal_bank:
                    norm = " ".join(text.lower().split())
                    self.assertNotIn(norm, seen, f"{split} repeats a phrasing of {seen.get(norm)}")
                    seen[norm] = split
                    for word in gw.FORBIDDEN_WORDS:
                        self.assertNotIn(word, norm)
                    self.assertIn("the source", norm)
                    self.assertIn("the result", norm)
        self.assertEqual(len(seen), 3 * (12 + 4 + 8))

    def test_full_splits_have_zero_duplicate_decoder_inputs(self):
        texts = {}
        for split, (per_goal, size) in self.SIZES.items():
            worlds = gw.generate_split(split, size, seed=0)
            self.assertEqual(len({(w.mapping, w.goal_text) for w in worlds}), size)
            self.assertEqual(len({w.abc_prompt for w in worlds}), 3 * per_goal)
            for goal in range(3):
                for choice in range(per_goal):
                    hits = [w for w in worlds if w.template_id == f"{split}:{goal}:{choice}"]
                    self.assertEqual(
                        sorted(w.mapping for w in hits), sorted(set(w.mapping for w in hits))
                    )
                    self.assertEqual(len(hits), 6)
            texts[split] = {w.goal_text for w in worlds}
        self.assertFalse(texts["train"] & texts["dev"])
        self.assertFalse(texts["train"] & texts["test"])
        self.assertFalse(texts["dev"] & texts["test"])
        gw.audit_splits(*(gw.generate_split(s, n, seed=0) for s, (_, n) in self.SIZES.items()))

    def test_audit_catches_same_prose_under_another_template_id(self):
        train = gw.generate_split("train", 9, seed=0)
        dev = gw.generate_split("dev", 9, seed=0)
        test = gw.generate_split("test", 9, seed=0)
        borrowed = "  " + train[0].goal_text.upper() + " "
        with self.assertRaisesRegex(AssertionError, "goal text"):
            gw.audit_splits(
                train, dev, [dataclasses.replace(test[0], goal_text=borrowed), *test[1:]]
            )
        with self.assertRaisesRegex(AssertionError, "goal text"):
            gw.audit_splits(
                train, [dataclasses.replace(dev[0], goal_text=train[1].goal_text)], test
            )

    def test_audit_catches_pseudoreplication(self):
        train = gw.generate_split("train", 9, seed=0)
        dev = gw.generate_split("dev", 9, seed=0)
        test = gw.generate_split("test", 9, seed=0)
        with self.assertRaisesRegex(AssertionError, "duplicate"):
            gw.audit_splits(train, dev, [*test, test[0]])
        with self.assertRaisesRegex(AssertionError, "duplicate"):
            gw.audit_splits(train, [*dev, dev[0]], test)
        with self.assertRaisesRegex(AssertionError, "duplicate"):
            gw.audit_splits(train, dev, gw.generate_split("test", 145, seed=0))
        with self.assertRaisesRegex(AssertionError, "duplicate"):
            gw.audit_splits([*train, train[0]], dev, test)


class HonestFailureTests(unittest.TestCase):
    def test_unexpected_os_errors_surface_instead_of_becoming_observations(self):
        from unittest import mock

        for error in (PermissionError("denied"), OSError(5, "Input/output error")):
            with mock.patch.object(gw.Path, "read_bytes", side_effect=error):
                with self.assertRaises(type(error)):
                    gw.run_trace(0, np.random.default_rng(0))

    def test_nested_mutation_never_reaches_the_ghost(self):
        world = gw.generate_world("train", seed=3, index=0)
        ghost, handle = world.ghost, world.handles[0]
        digest, recalled = ghost.digest(), ghost.recall(handle).copy()
        ghost.episodes[0]["obs_vec"][0] = 99
        ghost.episodes[0]["tool_handle"] = "tampered"
        ghost.to_json()["episodes"][0]["obs_vec"][0] = 99
        ghost.to_json()["episodes"].clear()
        self.assertEqual(ghost.digest(), digest)
        np.testing.assert_array_equal(ghost.recall(handle), recalled)
        self.assertEqual(ghost.episodes[0]["obs_vec"][0], 1.0)
        self.assertEqual(len(ghost.to_json()["episodes"]), 12)

    def test_load_refuses_out_of_order_episode_ids(self):
        world = gw.generate_world("train", seed=3, index=0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ghost.json"
            data = world.ghost.to_json()
            data["episodes"][4]["episode_id"] = 9999
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                gw.Ghost.load(path)


if __name__ == "__main__":
    unittest.main()
