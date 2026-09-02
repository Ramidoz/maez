# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Cognitive ancestry Phase 1 — offline proofs of the pre-registered falsifiers.

    An offset has no meaning without the artifact it indexes.
    A hash has no meaning unless it hashes the artifact its label names.
    Temporal order is not parentage.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.cognition import cognitive_ancestry as anc
from core.turn_traces.trace_schema import ToolCall, Trace


def _sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _record(**over):
    base = dict(
        purpose="owner_reply", priority=10, backend="llamacpp",
        model_requested="qwen36-35b-sft", model_served="qwen38-27b",
        messages=[{"role": "system", "content": "SYS"},
                  {"role": "user", "content": "USER"}],
        sanitized_messages=[{"role": "system", "content": "SYS"},
                            {"role": "user", "content": "USER"}],
        wire_input_sha256=_sha("wire-bytes"),
        input_transformation="openai_chat_payload",
        body_packet_sha256="", sampling={"temperature": 0.7, "max_tokens": 512},
        started_at_wall="2026-09-02T00:00:00+00:00", ended_at_wall="2026-09-02T00:00:01+00:00",
        started_at_mono=1.0, ended_at_mono=2.0, server_prompt_ms=12,
        raw_output="RAW<|im_end|>", postprocessed_output="RAW",
    )
    base.update(over)
    return base


class _Env:
    """Flag on, canonical log redirected to a temp dir."""

    def __enter__(self):
        self._d = tempfile.TemporaryDirectory()
        self._p1 = mock.patch.dict(os.environ, {anc.FLAG: "1"})
        self._p2 = mock.patch.object(anc, "_log_path",
                                     lambda: Path(self._d.name) / anc._LOG_NAME)
        self._p1.start(); self._p2.start()
        return Path(self._d.name) / anc._LOG_NAME

    def __exit__(self, *a):
        self._p2.stop(); self._p1.stop(); self._d.cleanup()


class F1_EveryPassHasAStableId(unittest.TestCase):
    def test_pass_id_minted_and_immutable(self):
        with _Env():
            tok = anc.open_episode(episode_id="e1", episode_kind=anc.EPISODE_OWNER_TURN)
            rec = anc.record_pass(**_record())
            anc.close_episode(tok)
        self.assertTrue(rec.pass_id.startswith("ip_"))
        with self.assertRaises(Exception):
            rec.pass_id = "x"  # frozen


class F2_HashesReproduceFromTheirArtifacts(unittest.TestCase):
    def test_every_named_hash_is_the_hash_of_its_artifact(self):
        with _Env():
            tok = anc.open_episode(episode_id="e1", episode_kind=anc.EPISODE_OWNER_TURN)
            r = _record()
            rec = anc.record_pass(**r)
            anc.close_episode(tok)
        self.assertEqual(rec.gateway_input_sha256, _sha(anc.canonical_json(r["messages"])))
        self.assertEqual(rec.sanitized_input_sha256, _sha(anc.canonical_json(r["sanitized_messages"])))
        self.assertEqual(rec.wire_input_sha256, r["wire_input_sha256"])
        self.assertEqual(rec.raw_output_sha256, _sha(r["raw_output"]))
        self.assertEqual(rec.postprocessed_output_sha256, _sha(r["postprocessed_output"]))
        for c, m in zip(rec.input_components, r["messages"]):
            self.assertEqual(c.sha256, _sha(m["content"]))
            self.assertEqual(c.chars, len(m["content"]))


class F3_TransformationsAreNamedWhenFramesDiffer(unittest.TestCase):
    def test_output_transformation_named_only_when_raw_and_post_differ(self):
        with _Env():
            tok = anc.open_episode(episode_id="e1", episode_kind=anc.EPISODE_OWNER_TURN)
            a = anc.record_pass(**_record())
            b = anc.record_pass(**_record(raw_output="SAME", postprocessed_output="SAME"))
            anc.close_episode(tok)
        self.assertEqual(a.output_transformation, "strip_special_tokens")
        self.assertNotEqual(a.raw_output_sha256, a.postprocessed_output_sha256)
        self.assertEqual(b.output_transformation, "")
        self.assertEqual(b.raw_output_sha256, b.postprocessed_output_sha256)

    def test_input_transformation_travels_with_the_sanitized_frame(self):
        with _Env():
            tok = anc.open_episode(episode_id="e1", episode_kind=anc.EPISODE_OWNER_TURN)
            r = _record(sanitized_messages=[{"role": "system", "content": "SYS"},
                                            {"role": "user", "content": "USER-clean"}],
                        input_transformation="sanitize_messages_for_llamacpp(strip_special_tokens)+openai_chat_payload")
            rec = anc.record_pass(**r)
            anc.close_episode(tok)
        self.assertNotEqual(rec.gateway_input_sha256, rec.sanitized_input_sha256)
        self.assertIn("strip_special_tokens", rec.input_transformation)


class F4_F5_ParentEdgesOnlyByArtifactIdentity(unittest.TestCase):
    def test_sequential_passes_get_no_edge_without_artifact_flow(self):
        with _Env():
            tok = anc.open_episode(episode_id="e1", episode_kind=anc.EPISODE_OWNER_TURN)
            p1 = anc.record_pass(**_record(postprocessed_output="A", raw_output="A"))
            p2 = anc.record_pass(**_record(messages=[{"role": "user", "content": "unrelated"}],
                                           sanitized_messages=[{"role": "user", "content": "unrelated"}]))
            anc.close_episode(tok)
        self.assertEqual(p2.parent_pass_ids, (), "adjacency is not parentage")

    def test_an_edge_exists_when_an_input_component_equals_a_prior_output(self):
        with _Env():
            tok = anc.open_episode(episode_id="e1", episode_kind=anc.EPISODE_OWNER_TURN)
            p1 = anc.record_pass(**_record(postprocessed_output="PLAN", raw_output="PLAN"))
            p2 = anc.record_pass(**_record(messages=[{"role": "user", "content": "PLAN"}],
                                           sanitized_messages=[{"role": "user", "content": "PLAN"}]))
            anc.close_episode(tok)
        self.assertEqual(p2.parent_pass_ids, (p1.pass_id,))
        self.assertIn(p1.pass_id, p2.parent_evidence[0].evidence)
        self.assertIn("sha256 ==", p2.parent_evidence[0].evidence)

    def test_edges_never_cross_episodes(self):
        with _Env():
            t1 = anc.open_episode(episode_id="e1", episode_kind=anc.EPISODE_OWNER_TURN)
            p1 = anc.record_pass(**_record(postprocessed_output="PLAN", raw_output="PLAN"))
            anc.close_episode(t1)
            t2 = anc.open_episode(episode_id="e2", episode_kind=anc.EPISODE_AUTONOMOUS_CYCLE)
            p2 = anc.record_pass(**_record(messages=[{"role": "user", "content": "PLAN"}],
                                           sanitized_messages=[{"role": "user", "content": "PLAN"}]))
            anc.close_episode(t2)
        self.assertEqual(p2.parent_pass_ids, ())


class F6_ModelIdentityComesFromTheServer(unittest.TestCase):
    def test_served_is_recorded_separately_and_never_backfilled_from_config(self):
        with _Env():
            tok = anc.open_episode(episode_id="e1", episode_kind=anc.EPISODE_OWNER_TURN)
            silent = anc.record_pass(**_record(model_served=""))
            spoke = anc.record_pass(**_record(model_served="qwen38-27b"))
            anc.close_episode(tok)
        self.assertEqual(silent.model_served, "")
        self.assertEqual(silent.model_requested, "qwen36-35b-sft")
        self.assertEqual(spoke.model_served, "qwen38-27b")
        self.assertNotEqual(spoke.model_served, spoke.model_requested)


class F9_EpisodeOwnershipIsAlwaysPresent(unittest.TestCase):
    def test_owner_and_autonomous_passes_are_distinguishable(self):
        with _Env():
            t = anc.open_episode(episode_id="update:1", episode_kind=anc.EPISODE_OWNER_TURN)
            o = anc.record_pass(**_record()); anc.close_episode(t)
            t = anc.open_episode(episode_id="cycle:inst:5:reasoning_model",
                                 episode_kind=anc.EPISODE_AUTONOMOUS_CYCLE)
            a = anc.record_pass(**_record()); anc.close_episode(t)
        self.assertEqual(o.episode_kind, anc.EPISODE_OWNER_TURN)
        self.assertEqual(a.episode_kind, anc.EPISODE_AUTONOMOUS_CYCLE)
        self.assertNotEqual(o.episode_id, a.episode_id)


class F10_CoverageScopeIsNarrowAndBypassesAreNamed(unittest.TestCase):
    def test_every_pass_declares_gateway_governed_scope(self):
        with _Env():
            t = anc.open_episode(episode_id="e", episode_kind=anc.EPISODE_OWNER_TURN)
            rec = anc.record_pass(**_record()); anc.close_episode(t)
        self.assertEqual(rec.coverage_scope, anc.COVERAGE_GATEWAY_GOVERNED)

    def test_known_bypasses_are_enumerated_not_absorbed(self):
        joined = " ".join(anc.KNOWN_BYPASSES)
        for name in ("chat_direct", "grounding_judge", "HttpSupportVerifier",
                     "fast_backend_local", "stream=True"):
            self.assertIn(name, joined)


class GateAndSinks(unittest.TestCase):
    def test_off_by_default_records_nothing(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(anc.FLAG, None)
            self.assertIsNone(anc.record_pass(**_record()))

    def test_canonical_jsonl_row_equals_the_trace_copy(self):
        with _Env() as log:
            t = anc.open_episode(episode_id="e", episode_kind=anc.EPISODE_OWNER_TURN)
            rec = anc.record_pass(**_record())
            drained = anc.drain_episode_passes()
            anc.close_episode(t)
            rows = [json.loads(l) for l in log.read_text().splitlines() if l.strip()]
        self.assertEqual(rows[0], rec.to_dict())
        self.assertEqual([p.to_dict() for p in drained], rows)

    def test_descendants_are_an_append_only_amendment(self):
        with _Env() as log:
            anc.attach_descendants("ip_x", ["fp1", "fp2"])
            rows = [json.loads(l) for l in log.read_text().splitlines() if l.strip()]
        self.assertEqual(rows[0]["amendment"], "descendants")
        self.assertEqual(rows[0]["descendants"], ["fp1", "fp2"])

    def test_trace_and_toolcall_carry_the_new_fields(self):
        tr = Trace(trace_id="t", surface="s", created_at="x")
        tr.inference_passes = [{"pass_id": "ip_1"}]
        self.assertIn("inference_passes", json.loads(tr.to_jsonl_line()))
        tc = ToolCall.from_dict({"name": "read_file", "call_id": "fp", "produced_by_pass_id": "ip_1"})
        self.assertEqual((tc.call_id, tc.produced_by_pass_id), ("fp", "ip_1"))

    def test_logs_resolve_through_paths_not_a_relative_fallback(self):
        for p in ("core/cognition/cognitive_ancestry.py", "core/learning/recovery_aperture.py",
                  "core/cognition/speech_transition.py", "core/evolution/dream_input_ancestry.py"):
            src = Path(p).read_text()
            self.assertNotIn('"LOGS_DIR"', src, p)
            self.assertIn("logs_dir()", src, p)


class F8_InstrumentationMovesNoByteAndNoSchedulingDecision(unittest.TestCase):
    """Run llm_client.chat under a stub gateway with ancestry OFF then ON.
    The gateway must receive the same purpose and produce the same reply;
    the messages object must be untouched; only `pass_id` may differ."""

    def _run(self, flag: str):
        from core.routing import llm_client as lc
        from core.routing import brain_gateway as bg
        seen = {}

        class _Call:
            served_model = "qwen38-27b"; raw_output = "REPLY"; wire_input_sha256 = "w" * 64
            sanitized_messages = None; input_transformation = "openai_chat_payload"
            resolved_sampling = {"temperature": 0.7, "max_tokens": 512}; model_requested = "cfg"
            server_prompt_ms = 3

        def fake_submit(*, purpose, run_streaming_fn):
            seen["purpose"] = purpose
            call = _Call(); lc_call_box = run_streaming_fn  # not invoked: stub
            return "REPLY"

        msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
        before = json.dumps(msgs, sort_keys=True)
        env = {anc.FLAG: flag}
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(bg.GATEWAY, "submit", side_effect=fake_submit), \
             mock.patch.object(lc, "start_cancellable_chat", return_value=_Call()), \
             mock.patch.object(anc, "_log_path", lambda: Path(tempfile.mkdtemp()) / "x.jsonl"):
            with bg.with_purpose("owner_reply"):
                resp = lc.chat(model="m", messages=msgs, think=False, options={"temperature": 0.7})
        return seen["purpose"], resp.message.content, json.dumps(msgs, sort_keys=True) == before, resp.pass_id

    def test_same_purpose_same_reply_same_messages_flag_on_and_off(self):
        p_off, r_off, same_off, pid_off = self._run("0")
        p_on, r_on, same_on, pid_on = self._run("1")
        self.assertEqual(p_off, p_on)
        self.assertEqual(r_off, r_on, "reply bytes unchanged")
        self.assertTrue(same_off and same_on, "messages object untouched")
        self.assertEqual(pid_off, "")
        self.assertTrue(pid_on.startswith("ip_"))


if __name__ == "__main__":
    unittest.main()


class F2_F3_F6_RealParserAndStreamPassthroughs(unittest.TestCase):
    """The stub in F8 sits ABOVE the real stream. This replays a canned
    llama.cpp SSE response through the REAL parser, socket stream and
    chat() so the served-model retention, pre-strip raw output, wire hash
    and transformation naming are exercised end to end — with no live
    server call and no row in the canonical sink."""

    class _FakeSock:
        def __init__(self, payload: bytes):
            self._chunks = [payload[i:i + 97] for i in range(0, len(payload), 97)]
        def recv(self, n):
            return self._chunks.pop(0) if self._chunks else b""
        def close(self):
            pass
        def settimeout(self, t):
            pass
        def shutdown(self, how):
            pass

    @staticmethod
    def _sse_http(body_events: list[str]) -> bytes:
        # chunked HTTP/1.1 response carrying SSE events
        sse = "".join(f"data: {e}\n\n" for e in body_events) + "data: [DONE]\n\n"
        b = sse.encode()
        chunked = f"{len(b):x}\r\n".encode() + b + b"\r\n0\r\n\r\n"
        return (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n") + chunked

    def test_served_model_raw_output_and_wire_hash_come_from_the_real_stream(self):
        from core.routing import llm_client as lc
        from core.routing import brain_gateway as bg
        events = [
            json.dumps({"model": "qwen38-27b", "choices": [{"delta": {"content": "Hel"}}]}),
            json.dumps({"model": "qwen38-27b", "choices": [{"delta": {"content": "lo<|im_end|>"}}],
                        "timings": {"prompt_ms": 7}}),
        ]
        payload = self._sse_http(events)
        captured = {}

        def fake_connect(base_url, body, timeout_s=None):
            captured["body"] = body
            return self._FakeSock(payload)

        msgs = [{"role": "system", "content": "S"},
                {"role": "user", "content": "U<|im_start|>x"}]  # a control token to sanitize
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {anc.FLAG: "1", "MAEZ_LLM_BACKEND": "llamacpp"}), \
                 mock.patch.object(lc, "_connect_llamacpp_socket", side_effect=fake_connect), \
                 mock.patch.object(anc, "_log_path", lambda: Path(d) / "x.jsonl"):
                bg.reset_gateway_state_for_tests()
                with bg.with_purpose("owner_reply"):
                    tok = anc.open_episode(episode_id="e", episode_kind=anc.EPISODE_OWNER_TURN)
                    resp = lc.chat(model="cfg-name", messages=msgs, think=False,
                                   options={"temperature": 0.3, "num_predict": 64})
                    passes = anc.drain_episode_passes()
                    anc.close_episode(tok)
        self.assertEqual(resp.message.content, "Hello")          # stripped, as consumers expect
        self.assertTrue(resp.pass_id.startswith("ip_"))
        rec = passes[0]
        # F6: served identity is the SERVER's word, not the config label
        self.assertEqual(rec.model_served, "qwen38-27b")
        self.assertNotEqual(rec.model_served, rec.model_requested)
        # F3: raw output kept pre-strip; postprocessed is what the caller got
        self.assertEqual(rec.raw_output_sha256, _sha("Hello<|im_end|>"))
        self.assertEqual(rec.postprocessed_output_sha256, _sha("Hello"))
        self.assertEqual(rec.output_transformation, "strip_special_tokens")
        # F2/F3: wire hash is the hash of the exact body sent; sanitizer named
        self.assertEqual(rec.wire_input_sha256, hashlib.sha256(captured["body"]).hexdigest())
        self.assertIn("strip_special_tokens", rec.input_transformation)
        self.assertNotEqual(rec.gateway_input_sha256, rec.sanitized_input_sha256)
        # the wire body carries the SANITIZED messages and the resolved sampling
        body = json.loads(captured["body"])
        self.assertEqual(body["messages"][1]["content"], "Ux")
        self.assertEqual(body["temperature"], 0.3)
        self.assertEqual(rec.sampling["temperature"], 0.3)
        self.assertEqual(rec.sampling["max_tokens"], 64)
        self.assertEqual(rec.server_prompt_ms, 7)
