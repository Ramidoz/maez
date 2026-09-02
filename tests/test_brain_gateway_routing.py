import asyncio
import os
from pathlib import Path
import types
import unittest
from unittest import mock

from core.routing import llm_client
from core.routing.brain_gateway import (
    BrainGateway,
    BrainPurpose,
    copy_current_context_callable,
    current_purpose,
    with_purpose,
)
from core.routing.cancellable_brain_call import CancellableBrainCall


class RoutingTest(unittest.TestCase):
    def test_llm_client_buffered_chat_uses_gateway_and_current_purpose(self):
        gateway = BrainGateway()

        def fake_start(**_kwargs):
            return CancellableBrainCall(raw_stream=iter([{"content": "gateway reply"}]))

        with (
            mock.patch("core.routing.brain_gateway.GATEWAY", gateway),
            mock.patch.object(llm_client, "start_cancellable_chat", side_effect=fake_start),
            with_purpose(BrainPurpose.OWNER_RECALL),
        ):
            response = llm_client.chat(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                think=False,
                options={"temperature": 0.1},
            )

        self.assertEqual(response.message.content, "gateway reply")
        self.assertIsNone(response.server_prompt_ms)
        self.assertEqual(gateway.events[-1]["purpose"], "owner_recall")

    def test_llm_client_buffered_chat_surfaces_socket_server_prompt_ms(self):
        gateway = BrainGateway()

        class TimedStream:
            server_prompt_ms = 1234

            def __iter__(self):
                yield {"content": "timed reply"}

        def fake_start(**_kwargs):
            return CancellableBrainCall(raw_stream=TimedStream())

        with (
            mock.patch("core.routing.brain_gateway.GATEWAY", gateway),
            mock.patch.object(llm_client, "start_cancellable_chat", side_effect=fake_start),
            with_purpose(BrainPurpose.OWNER_RECALL),
        ):
            response = llm_client.chat(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                think=False,
                options={"temperature": 0.1},
            )

        self.assertEqual(response.message.content, "timed reply")
        self.assertEqual(response.server_prompt_ms, 1234)

    def test_chat_direct_uses_primary_openai_endpoint_when_backend_unset(self):
        gateway = BrainGateway()
        response = types.SimpleNamespace(
            message=types.SimpleNamespace(content='{"ok": true}'),
            finish_reason="stop",
            backend="primary_openai",
            thinking_suppressed=True,
        )
        options = {
            "temperature": 0.0,
            "num_predict": 320,
            "chat_template_kwargs": {"enable_thinking": False},
        }

        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("core.routing.brain_gateway.GATEWAY", gateway),
            mock.patch.object(
                llm_client,
                "_chat_primary_openai",
                return_value=response,
            ) as fake_chat,
        ):
            self.assertNotIn("MAEZ_LLM_BACKEND", os.environ)
            out = llm_client.chat_direct(
                model="qwen36-27b",
                messages=[{"role": "user", "content": "classify"}],
                think=False,
                options=options,
                purpose="routing_comprehension",
            )

        self.assertIs(out, response)
        fake_chat.assert_called_once_with(
            model="qwen36-27b",
            messages=[{"role": "user", "content": "classify"}],
            stream=False,
            think=False,
            options=options,
        )
        self.assertEqual(list(gateway.events), [])

    def test_primary_openai_direct_records_finish_backend_and_thinking_state(self):
        choice = types.SimpleNamespace(
            message=types.SimpleNamespace(content='{"decision":"ambiguous"}'),
            finish_reason="stop",
        )
        completion = types.SimpleNamespace(choices=[choice])
        client = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(
                    create=mock.Mock(return_value=completion)
                )
            )
        )

        with (
            mock.patch(
                "core.routing.llm_client._get_openai_client_for_base",
                return_value=client,
            ),
            mock.patch(
                "core.routing.llm_client.PRIMARY_BASE_URL",
                "http://127.0.0.1:8080",
            ),
            mock.patch(
                "core.routing.llm_client.PRIMARY_MODEL",
                "qwen36-27b",
            ),
        ):
            out = llm_client._chat_primary_openai(
                model="qwen36-27b",
                messages=[{"role": "user", "content": "classify"}],
                stream=False,
                think=False,
                options={
                    "temperature": 0.0,
                    "num_predict": 320,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            )

        self.assertEqual(out.message.content, '{"decision":"ambiguous"}')
        self.assertEqual(out.finish_reason, "stop")
        self.assertEqual(out.backend, "primary_openai")
        self.assertTrue(out.thinking_suppressed)
        kwargs = client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "qwen36-27b")
        self.assertEqual(kwargs["max_tokens"], 320)
        self.assertEqual(
            kwargs["extra_body"],
            {"chat_template_kwargs": {"enable_thinking": False}},
        )

    def test_primary_openai_direct_records_length_finish_reason(self):
        choice = types.SimpleNamespace(
            message=types.SimpleNamespace(content=""),
            finish_reason="length",
        )
        completion = types.SimpleNamespace(choices=[choice])
        client = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(
                    create=mock.Mock(return_value=completion)
                )
            )
        )

        with mock.patch(
            "core.routing.llm_client._get_openai_client_for_base",
            return_value=client,
        ):
            out = llm_client._chat_primary_openai(
                model="qwen36-27b",
                messages=[],
                stream=False,
                think=False,
                options={"num_predict": 320},
            )

        self.assertEqual(out.finish_reason, "length")
        self.assertTrue(out.thinking_suppressed)

    def test_llamacpp_chat_template_kwargs_explicitly_disable_thinking(self):
        with mock.patch(
            "core.model_config.PRIMARY_CHAT_KWARGS",
            {"enable_thinking": True, "other": "kept"},
        ):
            out = llm_client._chat_template_kwargs(
                think=False,
                options={"chat_template_kwargs": {"enable_thinking": False}},
            )

        self.assertEqual(out, {"enable_thinking": False, "other": "kept"})

    def test_llm_client_stream_true_preserves_legacy_iterator_shape(self):
        legacy_stream = iter(
            [types.SimpleNamespace(message=types.SimpleNamespace(content="chunk"))]
        )
        gateway = BrainGateway()

        with (
            mock.patch.dict(os.environ, {"MAEZ_LLM_BACKEND": "ollama"}, clear=False),
            mock.patch.object(llm_client, "_chat_ollama", return_value=legacy_stream),
            mock.patch("core.routing.brain_gateway.GATEWAY", gateway),
        ):
            got = llm_client.chat(
                model="m",
                messages=[],
                stream=True,
                think=False,
                options={},
            )

        self.assertIs(got, legacy_stream)
        self.assertEqual(list(gateway.events), [])

    def test_llm_client_explicit_purpose_overrides_neutral_context(self):
        gateway = BrainGateway()

        with (
            mock.patch("core.routing.brain_gateway.GATEWAY", gateway),
            mock.patch.object(
                llm_client,
                "start_cancellable_chat",
                return_value=CancellableBrainCall(raw_stream=iter([{"content": "ok"}])),
            ),
        ):
            response = llm_client.chat(
                model="m",
                messages=[],
                think=False,
                options={},
                purpose=BrainPurpose.DAEMON_CYCLE_RETRY,
            )

        self.assertEqual(response.message.content, "ok")
        self.assertEqual(gateway.events[-1]["purpose"], "daemon_cycle_retry")

    def test_purpose_survives_run_in_executor_with_explicit_carry(self):
        async def driver():
            with with_purpose(BrainPurpose.OWNER_REPLY):
                loop = asyncio.get_running_loop()
                return await loop.run_in_executor(
                    None,
                    copy_current_context_callable(current_purpose),
                )

        self.assertEqual(asyncio.run(driver()), BrainPurpose.OWNER_REPLY)

    def test_maez_adapter_uses_gateway_context_carry_for_executor_calls(self):
        src = (Path(__file__).resolve().parents[1] / "skills" / "surface" / "maez_adapter.py").read_text()

        self.assertIn("copy_current_context_callable", src)
        # 2026-09-02: asserted the exact call text, so adding the
        # `producer=` stage id broke a test whose invariant still held.
        # The invariant is "at least two OWNER_REPLY-scoped gateway calls",
        # so assert that structurally and let the argument list evolve.
        import ast

        owner_reply_scopes = 0
        for node in ast.walk(ast.parse(src)):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in ("with_purpose", "_brain_purpose"):
                continue
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Attribute) and first.attr == "OWNER_REPLY":
                owner_reply_scopes += 1
            elif isinstance(first, ast.Constant) and first.value == "owner_reply":
                owner_reply_scopes += 1
        self.assertGreaterEqual(owner_reply_scopes, 2)

    def test_old_dnd_and_ollama_lock_are_not_brain_lane_mechanisms(self):
        root = Path(__file__).resolve().parents[1]
        daemon_src = (root / "daemon" / "maez_daemon.py").read_text()
        wondering_src = (root / "daemon" / "wondering_cycle.py").read_text()

        self.assertNotIn("self._ollama_lock.acquire", daemon_src)
        self.assertNotIn("ollama_lock.acquire", wondering_src)
        self.assertNotIn("time.time() < self._rohit_active_until", daemon_src)

    def test_voice_stream_has_no_raw_backend_side_door(self):
        root = Path(__file__).resolve().parents[1]
        daemon_src = (root / "daemon" / "maez_daemon.py").read_text()
        voice_src = daemon_src[
            daemon_src.index("    def handle_voice_stream")
            : daemon_src.index("    def _send_morning_briefing")
        ]

        # Structural: the voice stream is gateway-scoped to voice_reply.
        # Asserted as text before 2026-09-02, which broke when the stage id
        # was added even though the scoping was unchanged.
        self.assertRegex(
            voice_src, r'_brain_purpose\(\s*"voice_reply"',
            "the voice stream must run inside the voice_reply gateway scope",
        )
        self.assertIn("_llm_client.chat", voice_src)
        self.assertNotIn("_req.post", voice_src)
        self.assertNotIn("requests.post", voice_src)
        self.assertNotIn("_ollama_lock", voice_src)


if __name__ == "__main__":
    unittest.main()
