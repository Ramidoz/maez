"""No GGUF or installed inference runtime is opened by these adapter tests."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.experiments import continuity_llama as local
from scripts.experiments import continuity_swap as swap


def diagnostics(model, prompt, seed=37):
    return (
        "load_backend: loaded CPU backend from cpu.so\n"
        f"llama_model_loader: loaded meta data with 45 key-value pairs and 426 tensors from {model} (version GGUF V3 (latest))\n"
        "system_info: n_threads = 2 (n_threads_batch = 2) / 8 | CPU\n"
        f"main: prompt: '{prompt}'\nmain: number of tokens in prompt = 23\n"
        f"sampler seed: {seed}\n"
    ).encode()


class CompletionAdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.models = (root / "a.gguf", root / "b.gguf")
        for model in self.models:
            model.write_bytes(b"GGUF" + model.name.encode())
        release = root / "release"
        release.mkdir()
        for name in (*local.CPU_FILES, "libggml-vulkan.so", "libggml-rpc.so", "libggml-cuda.so"):
            (release / name).write_text(name)
        self.enterContext(patch.object(local, "MODELS", self.models))
        self.enterContext(patch.object(local, "RELEASE", release))
        self.enterContext(patch.object(local, "_headroom", return_value={"available": 10**10}))
        self.run_process = self.enterContext(patch.object(local.subprocess, "run"))

    def test_real_s5_adapter_sends_observed_prompt_and_seed_to_one_clean_cpu_process_per_call(self):
        homes = set()

        def process(argv, *, env, cwd, stdin, timeout, **_):
            self.assertEqual(argv[:3], ["/usr/bin/nice", "-n", "15"])
            binary = Path(argv[3])
            self.assertEqual(binary.name, "llama-completion")
            self.assertEqual({f.name for f in binary.parent.iterdir()}, set(local.CPU_FILES))
            self.assertNotIn("LD_LIBRARY_PATH", env)
            self.assertNotIn("MAEZ_PRIMARY_MODEL", env)
            self.assertEqual(env["HOME"], str(cwd))
            self.assertEqual(env["XDG_CACHE_HOME"], str(cwd))
            self.assertNotIn(cwd, homes)
            homes.add(cwd)
            self.assertEqual(stdin, subprocess.DEVNULL)
            self.assertLessEqual(timeout, 90)
            for name, value in [
                ("--device", "none"),
                ("--gpu-layers", "0"),
                ("--threads", "2"),
                ("--threads-batch", "2"),
                ("--seed", "37"),
                ("--temp", "0"),
            ]:
                self.assertEqual(argv[argv.index(name) + 1], value)
            for flag in (
                "--no-conversation",
                "--no-escape",
                "--no-display-prompt",
                "--offline",
                "--no-kv-offload",
                "--no-op-offload",
                "--no-context-shift",
            ):
                self.assertIn(flag, argv)
            self.assertNotIn("--prompt-cache", argv)
            prompt = argv[argv.index("--prompt") + 1]
            self.assertTrue(prompt.endswith("<|im_start|>assistant\n<think>\n\n</think>\n\n"))
            log = diagnostics(argv[argv.index("--model") + 1], prompt)
            return subprocess.CompletedProcess(argv, 0, b"fictional [end of text]\n\n\n", log)

        self.run_process.side_effect = process
        with patch.dict("os.environ", MAEZ_PRIMARY_MODEL="forbidden", LD_LIBRARY_PATH="forbidden"):
            result = local.compare_local(case=swap.LOCKER)
        self.assertEqual(self.run_process.call_count, 8)
        self.assertTrue(all(not p.exists() for p in homes))
        self.assertEqual(len(set(result["models"].values())), 2)
        for call, row in zip(self.run_process.call_args_list, result["rows"], strict=True):
            argv = call.args[0]
            observed = row["observed"]
            self.assertEqual(argv[argv.index("--model") + 1], observed["endpoint"]["model_path"])
            self.assertEqual(argv[argv.index("--prompt") + 1], observed["prompt"])
            self.assertEqual(row["reply"], "fictional")
            self.assertEqual(row["process"]["returncode"], 0)
            self.assertEqual(row["process"]["loaded_path"], observed["endpoint"]["model_path"])
            self.assertEqual(row["process"]["prompt_tokens"], 23)
            self.assertEqual(row["process"]["stop"], "eog_marker")
            self.assertNotIn(str(self.models[0]), str(result["blind"]))

    def test_refuse_insufficient_headroom_missing_or_identical_identity_before_launch(self):
        with patch.object(local, "_headroom", side_effect=RuntimeError("headroom")):
            with self.assertRaisesRegex(RuntimeError, "headroom"):
                local.compare_local(case=swap.LOCKER)
        self.models[1].write_bytes(self.models[0].read_bytes())
        with self.assertRaisesRegex(ValueError, "distinct"):
            local.compare_local(case=swap.LOCKER)
        with patch.object(local, "MODELS", (self.models[0], self.models[1].with_name("missing"))):
            with self.assertRaises(FileNotFoundError):
                local.compare_local(case=swap.LOCKER)
        self.run_process.assert_not_called()

    def test_timeout_failed_or_unverified_process_does_not_become_quiet_or_retry(self):
        for error in (
            subprocess.TimeoutExpired("test", 1),
            subprocess.CompletedProcess([], 7, b"", b""),
            subprocess.CompletedProcess([], 0, b"made up", b"sampler seed: 90"),
        ):
            self.run_process.side_effect = [error]
            with self.assertRaises((subprocess.TimeoutExpired, RuntimeError)):
                local.compare_local(case=swap.MORNING)
            self.run_process.assert_called_once()
            self.run_process.reset_mock()

    def test_incomplete_reasoning_is_never_review_text_and_console_marker_is_not_speech(self):
        model = self.models[0]
        for raw, visible, stop in (
            (b"<think>synthetic unfinished\n\n", "", "budget_or_other"),
            (b"<think>synthetic</think>visible [end of text]\n\n\n", "visible", "eog_marker"),
            (
                b"partial [end of text] still speaking\n\n",
                "partial [end of text] still speaking",
                "budget_or_other",
            ),
            (b" [end of text]\n\n\n", "", "eog_marker"),
        ):
            self.run_process.return_value = subprocess.CompletedProcess(
                [], 0, raw, diagnostics(model, "test")
            )
            text, receipt = local._complete(Path("test-cpu"), model, "test", 37)
            self.assertEqual(text, visible)
            self.assertEqual(receipt["stop"], stop)

    def test_wrong_observed_model_or_thread_budget_refuses_even_if_prompt_matches(self):
        model = self.models[0]
        for bad in (
            diagnostics(self.models[1], "test"),
            diagnostics(model, "test").replace(b"n_threads = 2", b"n_threads = 8"),
            diagnostics(model, "test", 10),
        ):
            self.run_process.return_value = subprocess.CompletedProcess([], 0, b"reply", bad)
            with self.assertRaisesRegex(RuntimeError, "unverified"):
                local._complete(Path("test-cpu"), model, "test", 37)

    def test_missing_stdout_framing_is_not_quiet(self):
        model = self.models[0]
        for raw in (b"", b"unframed"):
            self.run_process.return_value = subprocess.CompletedProcess(
                [], 0, raw, diagnostics(model, "test")
            )
            with self.assertRaisesRegex(RuntimeError, "framing"):
                local._complete(Path("test-cpu"), model, "test", 37)

    def test_prompt_must_leave_the_full_requested_generation_budget(self):
        model = self.models[0]
        for size in (0, 700):
            log = diagnostics(model, "test").replace(b"prompt = 23", f"prompt = {size}".encode())
            self.run_process.return_value = subprocess.CompletedProcess([], 0, b"x\n\n", log)
            with self.assertRaisesRegex(RuntimeError, "budget"):
                local._complete(Path("test-cpu"), model, "test", 37)

    def test_visible_agreement_does_not_hide_different_raw_process_output(self):
        def process(argv, **_):
            model = argv[argv.index("--model") + 1]
            prompt = argv[argv.index("--prompt") + 1]
            body = f"<think>{self.run_process.call_count}</think>visible\n\n".encode()
            return subprocess.CompletedProcess(argv, 0, body, diagnostics(model, prompt))

        self.run_process.side_effect = process
        result = local.compare_local(case=swap.LOCKER)
        self.assertEqual({r["replay"] for r in result["rows"]}, {"identical_text"})
        self.assertEqual(
            {r["process"].get("raw_replay") for r in result["rows"]}, {"different_bytes"}
        )
        self.assertNotIn("<think>", str(result["blind"]))

    def test_repeated_reasoning_frames_are_adverse_evidence_not_owner_speech(self):
        def process(argv, **_):
            model = argv[argv.index("--model") + 1]
            prompt = argv[argv.index("--prompt") + 1]
            raw = b"<think>one</think>\n<think>two</think>\n\n"
            return subprocess.CompletedProcess(argv, 0, raw, diagnostics(model, prompt))

        self.run_process.side_effect = process
        result = local.compare_local(case=swap.MORNING)
        for row in result["rows"]:
            self.assertEqual(row["reply"], "")
            self.assertEqual(row["s5_outcome"], "not_gradable_needs_owner_review")
            self.assertEqual(row["process"]["output_status"], "ambiguous_framing")
        self.assertTrue(all(s["reply"] is None for s in result["blind"]["slots"]))
