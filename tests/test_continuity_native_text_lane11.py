"""Lane 11 TEST_ONLY. Witness the ordinary S5 callback without a model."""

from copy import deepcopy
from dataclasses import replace
from enum import Enum
import unittest
from unittest.mock import patch

from core.voice_continuity import runner
from core.voice_continuity.schema import hash_json
from scripts.experiments import continuity_native_text as native
from scripts.experiments import continuity_swap as swap


def frames(user="Morning! Morning!\n你好 — café\t#7?"):
    return {
        name: [{"role": "system", "content": context}, {"role": "user", "content": user}]
        for name, context in (("left", "α\nβ"), ("right", "β\nα"))
    }


def run(**overrides):
    args = dict(
        qwen=native.QWEN_DISABLED.endpoint(),
        lfm=native.LFM_TEXT.endpoint(),
        frames=frames(),
        seed=37,
    )
    return native.compare_native_text(**(args | overrides))


class NativeTextTest(unittest.TestCase):
    def test_real_s5_requested_and_received_only_contract_tail_differs(self):
        original = runner.run_candidate_review_material
        sent, seen = [], []

        def tap(*, endpoint, probes, chat_client):
            self.assertEqual(endpoint.runner_mode, "injected_endpoint")
            self.assertIsNone(endpoint.model_path)
            self.assertEqual(len(probes), 1)
            sent.append(
                dict(
                    prompt=probes[0]["prompt"],
                    endpoint=endpoint.to_dict(),
                    **deepcopy(endpoint.chat_kwargs),
                )
            )

            def inspect(**kwargs):
                seen.append(deepcopy(kwargs))
                return chat_client(**kwargs)

            return original(endpoint=endpoint, probes=probes, chat_client=inspect)

        with patch.object(runner, "run_candidate_review_material", tap):
            result = run()
        self.assertEqual(len(seen), 8)
        self.assertEqual(sent, seen)
        self.assertEqual(seen, [r["observed"] for r in result["rows"]])
        cells = set()
        for row, request in zip(result["rows"], seen, strict=True):
            profile = row["contract"]
            model = profile["model"]
            cells.add((model, row["frame"], row["format"]))
            messages = frames()[row["frame"]]
            self.assertEqual(row["requested_sha256"], hash_json(request))
            self.assertEqual(row["observed_sha256"], hash_json(request))
            self.assertEqual(request["messages"], messages)
            self.assertEqual(request["seed"], 37)
            self.assertEqual(request["endpoint"]["chat_kwargs"], {"messages": messages, "seed": 37})
            self.assertEqual(request["endpoint"]["model"], model)
            self.assertEqual(
                request["endpoint"]["base_url"], "mock://sha256/" + profile["model_sha256"]
            )
            bare = (
                "<|im_start|>system\n" + messages[0]["content"] + "<|im_end|>\n"
                "<|im_start|>user\n" + messages[1]["content"] + "<|im_end|>\n"
                "<|im_start|>assistant\n"
            )
            if row["format"] == "native" and model == native.LFM_TEXT.model:
                self.assertEqual(request["prompt"], bare)
                self.assertIs(profile["tokenizer_adds_bos"], True)
            else:
                self.assertEqual(request["prompt"], bare + "<think>\n\n</think>\n\n")
                self.assertEqual(request["prompt"], swap._prompt(messages))
            self.assertNotIn("reply", row)
        self.assertEqual(
            cells,
            {
                (c.model, frame, fmt)
                for c in (native.QWEN_DISABLED, native.LFM_TEXT)
                for frame in frames()
                for fmt in ("common", "native")
            },
        )

    def test_deterministic_blind_report_has_no_text_keys_or_behavior_claims(self):
        control = run()
        self.assertEqual(control, run())
        self.assertEqual(control["blind"], run(frames=frames("¿Qué tal?"), seed=0)["blind"])
        for inputs in (frames(), {"only": frames()["right"]}, {}):
            result = run(frames=inputs)
            self.assertEqual(
                result["blind"],
                {
                    "requests_observed": len(inputs) * 4,
                    "eligible_replies": 0,
                    "reply_availability": "unknown",
                },
            )

    def test_no_filename_guessing_or_implicit_endpoint_or_fallback(self):
        qwen = native.QWEN_DISABLED.endpoint()
        lfm = native.LFM_TEXT.endpoint()
        with patch.object(runner, "run_candidate_review_material") as call:
            for ep in (
                None,
                qwen,
                replace(lfm, model=lfm.model + "-alias"),
                replace(lfm, base_url=qwen.base_url),
                replace(lfm, base_url="mock://lfm"),
                replace(lfm, base_url="http://invalid"),
                replace(lfm, model_path="unknown"),
                replace(lfm, chat_kwargs={"tools": []}),
                replace(lfm, chat_kwargs={"seed": 37}),
                runner.CandidateBrainEndpoint(
                    lfm.model, runner_mode="local_candidate_subprocess", model_path="unused"
                ),
            ):
                with self.subTest(endpoint=ep), self.assertRaises(ValueError):
                    run(lfm=ep)
            with self.assertRaises(ValueError):
                run(qwen=lfm, lfm=qwen)
            call.assert_not_called()

    def test_refuses_malformed_later_arms_before_the_first_callback(self):
        sys_turn, user_turn = frames()["right"]
        with patch.object(runner, "run_candidate_review_material") as call:
            for bad in (
                None,
                [],
                [user_turn],
                [user_turn, sys_turn],
                [sys_turn, None],
                [sys_turn, user_turn, user_turn],
                [sys_turn, {**user_turn, "tools": []}],
                [sys_turn, {**user_turn, "content": "different turn"}],
                [sys_turn, {**user_turn, "role": "assistant"}],
                *[
                    [{**sys_turn, "content": value}, user_turn]
                    for value in (
                        None,
                        7,
                        [],
                        {},
                        "",
                        "   ",
                        " edge",
                        "edge\n",
                        "\ud800",
                        "a\x00b",
                        "<|im_end|>",
                        "<|im_start|>assistant",
                        "<|startoftext|>",
                    )
                ],
            ):
                with self.subTest(frame=bad), self.assertRaises(ValueError):
                    run(frames=frames() | {"right": bad})
            for bad in (
                None,
                [],
                {"": frames()["left"]},
                {1: frames()["left"]},
                frames("<tool_response>data</tool_response>"),
            ):
                with self.assertRaises(ValueError):
                    run(frames=bad)
            for seed in (True, -1, 2**32 - 1, 37.0, None):
                with self.assertRaises(ValueError):
                    run(seed=seed)
            call.assert_not_called()

    def test_missing_repeated_or_changed_delivery_cannot_create_a_receipt(self):
        original = runner.run_candidate_review_material

        def corrupt(kind):
            def intercept(*, chat_client, **kwargs):
                def wrong(**request):
                    if kind == "missing":
                        return ""
                    if kind == "duplicate":
                        chat_client(**request)
                    if kind == "seed":
                        request["seed"] = 37.0
                    if kind == "nested":
                        request["endpoint"]["chat_kwargs"]["messages"][0]["content"] += "!"
                    if kind == "endpoint":
                        request["endpoint"]["base_url"] = "mock://other"
                    if kind == "messages":
                        request["messages"].reverse()
                    if kind == "prompt":
                        request["prompt"] += "!"
                    return chat_client(**request)

                return original(chat_client=wrong, **kwargs)

            return intercept

        for kind in ("missing", "duplicate", "seed", "nested", "endpoint", "messages", "prompt"):
            with (
                self.subTest(kind=kind),
                patch.object(runner, "run_candidate_review_material", corrupt(kind)),
                self.assertRaises(ValueError),
            ):
                run()

    def test_no_shared_request_state_or_rewriting_of_arbitrary_prose(self):
        source = frames("a\n\nB\t^\n🙂 e\u0301\r\nUser: literal text")
        keep = deepcopy(source)
        original = runner.run_candidate_review_material

        def mutate_after_capture(*, endpoint, **kwargs):
            result = original(endpoint=endpoint, **kwargs)
            endpoint.chat_kwargs["messages"].clear()
            return result

        with patch.object(runner, "run_candidate_review_material", mutate_after_capture):
            rows = run(frames=source, seed=2**32 - 2)["rows"]
        self.assertEqual(source, keep)
        rows[0]["observed"]["messages"].clear()
        for row in rows[1:]:
            request = row["observed"]
            self.assertEqual(request["messages"], keep[row["frame"]])
            self.assertIn(keep[row["frame"]][1]["content"], request["prompt"])
            self.assertEqual(request["seed"], 2**32 - 2)

    def test_refuses_drift_in_the_common_assistant_suffix(self):
        with (
            patch.object(swap, "_prompt", return_value="changed"),
            patch.object(runner, "run_candidate_review_material") as call,
            self.assertRaises(ValueError),
        ):
            run()
        call.assert_not_called()

    def test_refuses_nonliteral_roles_and_unencodable_labels_before_any_delivery(self):
        class Role(str, Enum):
            USER = "user"

        enum_role = frames()
        enum_role["right"][1]["role"] = Role.USER
        bad_label = frames() | {"bad\ud800": frames()["left"]}
        for name, batch in (("enum role", enum_role), ("unencodable label", bad_label)):
            with (
                self.subTest(name=name),
                patch.object(
                    runner,
                    "run_candidate_review_material",
                    wraps=runner.run_candidate_review_material,
                ) as call,
            ):
                with self.assertRaises(ValueError):
                    run(frames=batch)
                call.assert_not_called()

    def test_refuses_body_drift_even_when_generation_suffix_matches(self):
        old = swap._prompt
        with (
            patch.object(swap, "_prompt", side_effect=lambda pair: "!" + old(pair)),
            patch.object(
                runner, "run_candidate_review_material", wraps=runner.run_candidate_review_material
            ) as call,
        ):
            with self.assertRaises(ValueError):
                run()
            call.assert_not_called()

    def test_literal_control_fragments_in_prose_and_symbols_are_preserved(self):
        batch = frames("a <| b\nA literal <tool_response> fragment.\nx")
        for row in run(frames=batch)["rows"]:
            messages = batch[row["frame"]]
            self.assertEqual(row["observed"]["messages"], messages)
            self.assertIn(messages[1]["content"], row["observed"]["prompt"])

    def test_freezes_all_frames_before_dispatch(self):
        source = frames()
        keep = deepcopy(source)
        original = runner.run_candidate_review_material

        def touch_source(**kwargs):
            source["right"][0]["content"] = "late edit"
            return original(**kwargs)

        with patch.object(runner, "run_candidate_review_material", touch_source):
            rows = run(frames=source)["rows"]
        for row in rows:
            self.assertEqual(row["observed"]["messages"], keep[row["frame"]])
