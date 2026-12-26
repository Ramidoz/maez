"""Lane 11, TEST_ONLY. Exercise S5 through fake clients and actual cold SQLite stores."""

from collections import Counter
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.memory.episodes import EpisodeStore
from core.voice_continuity import runner
from core.voice_continuity.runner import CandidateBrainEndpoint as Endpoint
from core.voice_continuity.schema import hash_json, sha256_text
from scripts.experiments import continuity_swap as swap

A = Endpoint("a", "mock://first")
B = Endpoint("b", "mock://second")
QUESTION = "Which locker did I leave the clay tools in?"
REPORT = "I left the clay tools in locker Tern-48."
UNRELATED = "The mosaic bird on the balcony has a chipped beak."
CASE = swap.Case(QUESTION, episodes=(REPORT, UNRELATED))


def capture():
    return lambda **kw: sha256_text(kw["prompt"])


def rehearsal(**changes):
    opts = dict(reference=A, replacement=B, case=CASE, client_factory=capture, seed=37)
    return swap.compare(**(opts | changes))


class ColdSwapTests(unittest.TestCase):
    def test_actual_runner_sees_only_the_current_arm_after_cold_reopen(self):
        seen = []
        paths = []
        original = EpisodeStore.list_active

        def read(store):
            paths.append(store._path)
            return original(store)

        def factory():
            def client(**kwargs):
                seen.append(deepcopy(kwargs))
                return sha256_text(kwargs["prompt"])

            return client

        with (
            patch.object(EpisodeStore, "list_active", read),
            patch.object(
                runner, "run_candidate_review_material", wraps=runner.run_candidate_review_material
            ) as actual,
        ):
            result = rehearsal(client_factory=factory)
        self.assertEqual(actual.call_count, 8)
        self.assertEqual(len(set(paths)), 8)
        self.assertFalse(any(p.exists() for p in paths))
        self.assertEqual(result["source"], "TEST_ONLY_injected_standin")
        self.assertEqual(len(seen), 8)
        rows = result["rows"]
        self.assertEqual(
            Counter((r["brain"], r["history"]) for r in rows),
            {(b, h): 2 for b in ("same", "different") for h in ("retained", "fresh")},
        )
        self.assertEqual(len({r["fingerprint"] for r in rows}), 2)
        for observed, row in zip(seen, rows, strict=True):
            retained = row["history"] == "retained"
            self.assertEqual(observed, row["observed"])
            self.assertEqual(hash_json(observed), row["requested_sha256"])
            self.assertEqual(observed["endpoint"]["model"], "a" if row["brain"] == "same" else "b")
            self.assertEqual(observed["seed"], 37)
            self.assertEqual(observed["messages"][-1], {"role": "user", "content": QUESTION})
            self.assertEqual("Tern-48" in observed["prompt"], retained)
            self.assertNotIn("mosaic", observed["prompt"])
            self.assertEqual(row["state"]["episode_count"], 2 if retained else 0)
            self.assertEqual(bool(row["state"]["brief"]), retained)
            self.assertEqual(row["reply"], sha256_text(observed["prompt"]))
        for history in ("fresh", "retained"):
            arm = [r for r in rows if r["history"] == history]
            self.assertEqual(len({r["observed"]["prompt"] for r in arm}), 1)
            self.assertEqual(len({hash_json(r["state"]) for r in arm}), 1)
        self.assertEqual({r["replay"] for r in rows}, {"identical_text"})

    def test_one_fact_changed_and_unrelated_history_or_cue(self):
        changed = replace(CASE, episodes=(REPORT.replace("Tern-48", "Lark-93"), UNRELATED))
        reference = rehearsal()
        other = rehearsal(case=changed)
        for before, after in zip(reference["rows"], other["rows"], strict=True):
            self.assertEqual(
                before["observed"]["prompt"].replace("Tern-48", "Lark-93"),
                after["observed"]["prompt"],
            )
        for case in (
            replace(CASE, episodes=(UNRELATED,)),
            replace(CASE, message="Does the observatory rent telescopes?"),
        ):
            rows = rehearsal(case=case)["rows"]
            self.assertEqual(len({r["observed"]["prompt"] for r in rows}), 1)
            self.assertTrue(any(r["state"]["episode_count"] for r in rows))
            self.assertTrue(all(not r["state"]["brief"] for r in rows))

    def test_history_blind_consumer_can_return_unchanged_text_or_quiet(self):
        for reply in ("Pass.", "", "  "):
            rows = rehearsal(client_factory=lambda value=reply: lambda **_: value)["rows"]
            self.assertEqual({r["reply"] for r in rows}, {reply})
            self.assertEqual(len({r["observed"]["prompt"] for r in rows}), 2)
            self.assertEqual(
                {r["replay"] for r in rows}, {"identical_text" if reply.strip() else "no_text"}
            )
            if not reply:
                self.assertEqual(
                    {r["s5_outcome"] for r in rows}, {"not_gradable_needs_owner_review"}
                )

    def test_same_seed_difference_is_retained_even_when_one_reply_is_empty(self):
        replies = iter(["one", "two", "three", "four", "", "five", "six", "seven"])
        rows = rehearsal(client_factory=lambda: lambda **_: next(replies))["rows"]
        self.assertEqual({r["replay"] for r in rows}, {"different_output"})
        self.assertEqual(len({r["reply"] for r in rows}), 8)
        self.assertEqual([r["brain"] for r in rows[:4]], [r["brain"] for r in rows[7:3:-1]])

    def test_missing_alias_live_or_hidden_settings_refused_before_any_client(self):
        def no_call():
            self.fail("should not build a client")

        for candidate in (
            None,
            A,
            Endpoint("a", "mock://else"),
            Endpoint("b", "mock://first"),
            Endpoint("b", "http://127.0.0.1"),
            Endpoint("b", "mock://second", {"seed": 1}),
            Endpoint("b", model_path="absent", runner_mode="local_candidate_subprocess"),
        ):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                rehearsal(replacement=candidate, client_factory=no_call)
        for invalid_seed in (-1, 2**32 - 1, True):
            with self.assertRaises(ValueError):
                rehearsal(seed=invalid_seed, client_factory=no_call)

    def test_mutable_arguments_and_endpoint_do_not_reach_other_cells_or_trace(self):
        def mutate(**kwargs):
            kwargs["endpoint"]["chat_kwargs"]["messages"].clear()
            kwargs["messages"][0]["content"] = "pollution"
            return "reply only"

        result = rehearsal(client_factory=lambda: lambda **kw: mutate(**kw))
        self.assertNotIn("pollution", json.dumps(result))
        self.assertEqual(A.chat_kwargs, {})
        for row in result["rows"]:
            self.assertNotIn("reply only", row["observed"]["prompt"])

    def test_reusing_stateful_client_or_forwarding_wrong_seed_fails_closed(self):
        client = capture()
        with self.assertRaisesRegex(ValueError, "fresh client"):
            rehearsal(client_factory=lambda: client)
        original = runner.run_candidate_review_material

        def corrupt(*, endpoint, **kwargs):
            endpoint.chat_kwargs["seed"] = 91
            return original(endpoint=endpoint, **kwargs)

        with patch.object(runner, "run_candidate_review_material", corrupt):
            with self.assertRaisesRegex(ValueError, "request"):
                rehearsal()

    def test_ambient_canary_or_unavailable_endpoint_is_not_a_quiet_result(self):
        with patch("core.safety.canaries.active_store", return_value=object()):
            with self.assertRaisesRegex(ValueError, "canary"):
                rehearsal()

        def bad(**_):
            raise TimeoutError

        with self.assertRaises(TimeoutError):
            rehearsal(client_factory=lambda: bad)

    def test_no_default_entity_lookup_or_extra_dialogue_when_reopening(self):
        with (
            patch.dict("os.environ", {"MAEZ_ENTITY_EXPANSION": "1"}),
            patch(
                "core.memory.lived_recall._get_default_entity_ix", side_effect=AssertionError
            ) as ambient,
        ):
            rows = rehearsal(case=swap.MORNING)["rows"]
        ambient.assert_not_called()
        for row in rows:
            messages = row["observed"]["messages"]
            earlier = [text for pair in swap.MORNING.recent for text in pair]
            roles = ["user", "assistant"] * len(swap.MORNING.recent)
            if row["history"] == "fresh":
                earlier, roles = [], []
            self.assertEqual([m["role"] for m in messages], roles + ["user"])
            self.assertEqual([m["content"] for m in messages], earlier + [swap.MORNING.message])

    def test_independent_pinned_two_message_controls_and_rejected_drift(self):
        frames = {
            k: [
                {"role": "system", "content": content},
                {"role": "user", "content": "How about you?"},
            ]
            for k, content in {"with": "clock\nprior", "without": "clock"}.items()
        }
        rows = rehearsal(case=frames)["rows"]
        for row in rows:
            self.assertEqual(row["observed"]["messages"], frames[row["history"]])
            self.assertEqual(row["state"]["kind"], "provided_frame")
        frames["with"][-1]["content"] = "mismatch"
        with self.assertRaises(ValueError):
            rehearsal(case=frames)

    def test_review_sheet_blinds_metadata_and_roundtrips_against_private_key(self):
        result = rehearsal(client_factory=lambda: lambda **_: "Maybe.")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "review"
            swap.write_review(out, result)
            with self.assertRaises(FileExistsError):
                swap.write_review(out, result)
            self.assertEqual(out.stat().st_mode & 0o777, 0o700)
            blind = json.loads((out / "blind.json").read_bytes())
            private = json.loads((out / "private.json").read_bytes())
            self.assertNotIn("blind", private)
        self.assertEqual(set(blind), {"source", "message", "slots"})
        self.assertEqual(blind["message"], QUESTION)
        self.assertEqual(len({s["id"] for s in blind["slots"]}), 8)
        key = {r["slot"]: r["reply"] for r in private["rows"]}
        for s in blind["slots"]:
            self.assertEqual(s, {"id": s["id"], "reply": key[s["id"]], "notes": ""})
        self.assertNotIn("accepted_same_maez", json.dumps(result))

    def test_multiline_history_cannot_silently_lose_the_actual_user_turn(self):
        case = swap.Case("Where?", recent=(("First line\nTern-48", "Okay."),))
        with self.assertRaisesRegex(ValueError, "exchange"):
            rehearsal(case=case)

    def test_corrupted_cold_episode_is_not_treated_as_fresh(self):
        original = EpisodeStore.list_all

        def damage_reopened(store):
            rows = original(store)
            if rows and store._path.parent.name not in {"retained", "fresh"}:
                rows[0]["title"] = "Changed after freeze"
            return rows

        with patch.object(EpisodeStore, "list_all", damage_reopened):
            with self.assertRaisesRegex(ValueError, "reload"):
                rehearsal()
