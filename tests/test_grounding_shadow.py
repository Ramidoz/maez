from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import time
import unittest
from unittest import mock

from core.cognition import grounding_shadow as gs
from core.cognition.support_verifier import FakeSupportVerifier, SUPPORTED, UNSUPPORTED


CLAIMABLE = [
    {
        "text": "f",
        "provenance": "memory",
        "evidence": "The recall flip was a No-Go on latency.",
    }
]
EVIDENCE_MAP = {"E1": "The recall flip was a No-Go on latency."}


class SplitTests(unittest.TestCase):
    def test_split_sentences(self):
        self.assertEqual(gs.split_sentences("A b. C d! E f?"), ["A b.", "C d!", "E f?"])

    def test_split_empty(self):
        self.assertEqual(gs.split_sentences("   "), [])


class ComputeTests(unittest.TestCase):
    def test_no_evidence_calls_no_verifier(self):
        v = FakeSupportVerifier()
        out = gs.compute_shadow("A sentence.", {}, v)
        self.assertEqual(out["status"], "no_evidence")
        self.assertEqual(v.calls, [])

    def test_no_sentences(self):
        out = gs.compute_shadow("   ", EVIDENCE_MAP, FakeSupportVerifier())
        self.assertEqual(out["status"], "no_sentences")

    def test_ok_runs_per_sentence(self):
        v = FakeSupportVerifier(default=(SUPPORTED, 0.9))
        out = gs.compute_shadow("One [E1]. Two [E1].", EVIDENCE_MAP, v)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(len(out["sentences"]), 2)
        self.assertEqual(out["sentences"][0]["verdict"], SUPPORTED)

    def test_budget_exceeded_stops_and_counts(self):
        v = FakeSupportVerifier(sleep_s=0.2)
        out = gs.compute_shadow(
            "One [E1]. Two [E1]. Three [E1].",
            EVIDENCE_MAP,
            v,
            per_job_budget_s=0.25,
        )
        self.assertEqual(out["status"], "budget_exceeded")
        self.assertGreaterEqual(out["remaining_count"], 1)
        self.assertLess(out["shadowed_count"], 3)

    def test_verifier_error_marks_unavailable(self):
        v = FakeSupportVerifier(raises=RuntimeError("boom"))
        out = gs.compute_shadow("One [E1].", EVIDENCE_MAP, v)
        self.assertEqual(out["status"], "verifier_unavailable")


class CitedOnlyMappingTest(unittest.TestCase):
    def _compute(self, reply, evidence_map, verifier):
        return gs.compute_shadow(
            reply,
            evidence_map,
            verifier,
            per_sentence_timeout_s=0.25,
            per_job_budget_s=5.0,
        )

    def test_no_citation_abstains_never_supported(self):
        v = FakeSupportVerifier(default=(SUPPORTED, 0.99))

        out = self._compute(
            "Anthropic launched Mythos 5.",
            {"E1": "Anthropic released Opus."},
            v,
        )

        self.assertTrue(out["sentences"], out)
        s = out["sentences"][0]
        self.assertEqual(s["mode"], "no_citation")
        self.assertEqual(s["verdict"], "ABSTAIN")
        self.assertEqual(v.calls, [])

    def test_cited_support_routes_only_cited_evidence(self):
        v = FakeSupportVerifier(default=(UNSUPPORTED, 0.1))

        out = self._compute(
            "Anthropic launched Mythos 5 [E1].",
            {"E1": "Anthropic released Opus 4.5.", "E2": "Unrelated."},
            v,
        )

        self.assertTrue(out["sentences"], out)
        s = out["sentences"][0]
        self.assertEqual(s["mode"], "cited_support")
        self.assertEqual(s["verdict"], UNSUPPORTED)
        self.assertEqual(s["cited_evidence_ids"], ["E1"])
        self.assertEqual(v.last_evidence, "Anthropic released Opus 4.5.")

    def test_unmatched_citation_is_deterministic_unsupported(self):
        v = FakeSupportVerifier(default=(SUPPORTED, 0.99))

        out = self._compute("Claim [E9].", {"E1": "x"}, v)

        self.assertTrue(out["sentences"], out)
        s = out["sentences"][0]
        self.assertEqual(s["mode"], "unmatched_citation")
        self.assertEqual(s["verdict"], UNSUPPORTED)
        self.assertEqual(v.calls, [])

    def test_empty_evidence_abstains(self):
        v = FakeSupportVerifier(default=(SUPPORTED, 0.99))

        out = self._compute("Claim [E1].", {"E1": "   "}, v)

        self.assertTrue(out["sentences"], out)
        s = out["sentences"][0]
        self.assertEqual(s["mode"], "empty_evidence")
        self.assertEqual(s["verdict"], "ABSTAIN")
        self.assertEqual(v.calls, [])


@dataclass
class _FakeAudit:
    text: str = "Final served text."
    rewritten: bool = False
    mode: str = "sentence"
    flags: list = field(default_factory=list)
    skipped_reason: object = None


class TelemetryTests(unittest.TestCase):
    def _compute(self):
        return gs.compute_shadow(
            "Sky is blue [E1]. Sky is green [E1].",
            EVIDENCE_MAP,
            FakeSupportVerifier(scripted={"Sky is green [E1].": (UNSUPPORTED, 0.1)}),
        )

    def test_content_light_by_default(self):
        rec = gs.build_telemetry(
            "sid",
            123,
            "telegram",
            "boot1",
            gs.audit_summary_from_result(_FakeAudit()),
            self._compute(),
        )
        blob = repr(rec)
        self.assertNotIn("Sky is blue", blob)
        self.assertNotIn("recall flip", blob)
        self.assertIn("claim_hash", rec["sentences"][0])
        self.assertNotIn("snippet", rec["sentences"][0])

    def test_debug_includes_bounded_snippet(self):
        rec = gs.build_telemetry(
            "sid",
            123,
            "telegram",
            "boot1",
            gs.audit_summary_from_result(_FakeAudit()),
            self._compute(),
            debug=True,
        )
        self.assertIn("snippet", rec["sentences"][0])
        self.assertLessEqual(len(rec["sentences"][0]["snippet"]), 120)

    def test_counts(self):
        rec = gs.build_telemetry(
            "sid",
            123,
            "telegram",
            "boot1",
            gs.audit_summary_from_result(_FakeAudit()),
            self._compute(),
        )
        self.assertEqual(rec["sentence_count"], 2)
        self.assertEqual(rec["unsupported_count"], 1)
        self.assertEqual(rec["supported_count"], 1)
        self.assertEqual(rec["status"], "ok")

    def test_audit_summary_derives_available(self):
        self.assertTrue(
            gs.audit_summary_from_result(_FakeAudit(mode="sentence"))["audit_available"]
        )
        self.assertFalse(
            gs.audit_summary_from_result(_FakeAudit(mode="judge_unavailable"))[
                "audit_available"
            ]
        )

    def test_audit_summary_has_no_owner_text(self):
        summary = gs.audit_summary_from_result(_FakeAudit(text="secret reply"))
        self.assertNotIn("secret reply", repr(summary))


class ClaimLevelReceiptTest(unittest.TestCase):
    def test_receipt_has_required_claim_fields_and_post_audit(self):
        compute = gs.compute_shadow(
            "Anthropic launched Mythos 5 [E1].",
            {"E1": "Anthropic released Opus 4.5."},
            FakeSupportVerifier(default=(UNSUPPORTED, 0.1)),
            per_job_budget_s=5.0,
        )

        rec = gs.build_telemetry(
            "sid",
            0,
            "telegram_surface",
            "boot",
            {"mode": "noop"},
            compute,
            post_audit=True,
            debug=False,
        )

        self.assertTrue(rec["post_audit"])
        s0 = rec["sentences"][0]
        for required_field in (
            "claim_hash",
            "cited_evidence_ids",
            "support_verdict",
            "mode",
            "verifier",
            "score",
            "latency_ms",
        ):
            self.assertIn(required_field, s0)
        self.assertEqual(s0["mode"], "cited_support")
        self.assertEqual(s0["cited_evidence_ids"], ["E1"])
        self.assertEqual(s0["support_verdict"], UNSUPPORTED)
        self.assertNotIn("snippet", s0)


class ObserveFocusedSupportTest(unittest.TestCase):
    def setUp(self):
        gs.reset_shadow_singleton()
        self.addCleanup(gs.reset_shadow_singleton)
        os.environ.pop("MAEZ_GROUNDING_SHADOW_ENABLED", None)

    def test_enqueues_post_audit_reply_and_map(self):
        captured = {}

        class _Spy(gs.GroundingShadow):
            def enqueue(self, job):
                captured.update(job)
                return "enqueued"

        gs.set_shadow_singleton(_Spy(FakeSupportVerifier(), "/tmp/x.jsonl"))

        with mock.patch.dict(
            os.environ,
            {"MAEZ_GROUNDING_SHADOW_ENABLED": "1"},
            clear=False,
        ):
            out = gs.observe_focused_support(
                "Served reply [E1].",
                {"E1": "evidence"},
                surface="telegram_surface",
                boot_id="b",
                shadow_id="s",
                ts=0,
            )

        self.assertEqual(out, "enqueued")
        self.assertEqual(captured["final_text"], "Served reply [E1].")
        self.assertEqual(captured["evidence_map"], {"E1": "evidence"})
        self.assertTrue(captured["post_audit"])

    def test_observe_focused_support_disabled_by_default(self):
        captured = {}

        class _Spy(gs.GroundingShadow):
            def enqueue(self, job):
                captured.update(job)
                return "enqueued"

        gs.set_shadow_singleton(_Spy(FakeSupportVerifier(), "/tmp/x.jsonl"))

        out = gs.observe_focused_support(
            "Served reply [E1].",
            {"E1": "evidence"},
            surface="telegram_surface",
            boot_id="b",
            shadow_id="s",
            ts=0,
        )

        self.assertEqual(out, "disabled")
        self.assertEqual(captured, {})

    def test_evidence_map_from_working_set_uses_local_labels(self):
        item = mock.Mock(local_label="E1", text="fresh evidence")
        working_set = mock.Mock(items=[item, mock.Mock(local_label=None, text="skip")])

        self.assertEqual(
            gs.evidence_map_from_working_set(working_set),
            {"E1": "fresh evidence"},
        )

    def test_uncited_diagnostic_is_separate_and_never_grounded(self):
        verifier = FakeSupportVerifier(default=(SUPPORTED, 0.88))
        with mock.patch.dict(
            os.environ,
            {"MAEZ_GROUNDING_SHADOW_DIAGNOSTIC": "1"},
            clear=False,
        ):
            out = gs.compute_shadow(
                "Anthropic made a current claim.",
                {"E1": "Anthropic released Claude Opus 4.5."},
                verifier,
            )

        self.assertEqual(out["sentences"][0]["mode"], "no_citation")
        self.assertEqual(out["sentences"][0]["verdict"], "ABSTAIN")
        diagnostic = out["sentences"][1]
        self.assertEqual(diagnostic["mode"], "uncited_all_evidence_diagnostic")
        self.assertEqual(diagnostic["verdict"], SUPPORTED)
        self.assertFalse(diagnostic["counts_as_grounded"])
        self.assertEqual(diagnostic["cited_evidence_ids"], [])

        rec = gs.build_telemetry("sid", 0, "telegram", "boot", {}, out)
        self.assertEqual(rec["supported_count"], 0)
        self.assertFalse(rec["sentences"][1]["counts_as_grounded"])


class GroundingShadowQueueTests(unittest.TestCase):
    def _shadow(self, **kwargs):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return gs.GroundingShadow(FakeSupportVerifier(), path, **kwargs), path

    def _job(self, sid="s1"):
        return {
            "final_text": "One [E1]. Two [E1].",
            "evidence_map": EVIDENCE_MAP,
            "claimable_items": CLAIMABLE,
            "audit_summary": {"mode": "sentence", "audit_available": True},
            "surface": "telegram",
            "boot_id": "b",
            "shadow_id": sid,
            "ts": 1,
        }

    def test_enqueue_returns_enqueued(self):
        shadow, _ = self._shadow(maxsize=4)
        self.assertEqual(shadow.enqueue(self._job()), "enqueued")

    def test_default_timeout_has_minicheck_headroom(self):
        shadow, _ = self._shadow()

        self.assertGreaterEqual(shadow._per_sentence_timeout_s, 1.0)
        self.assertGreaterEqual(shadow._per_job_budget_s, 4.0)

    def test_full_queue_returns_shadow_enqueue_failed(self):
        shadow, _path = self._shadow(maxsize=1)
        self.assertEqual(shadow.enqueue(self._job("s1")), "enqueued")
        self.assertEqual(shadow.enqueue(self._job("s2")), "shadow_enqueue_failed")
        self.assertEqual(shadow.dropped_count, 1)

    def test_queue_full_does_not_emit(self):
        shadow = gs.GroundingShadow(
            FakeSupportVerifier(),
            "/nonexistent/should_never_be_written.jsonl",
            maxsize=1,
        )
        emitted = []
        shadow._emit = lambda rec: emitted.append(rec)
        shadow._q.put_nowait({"a": 1})

        result = shadow.enqueue({"shadow_id": "x", "ts": 0})

        self.assertEqual(result, "shadow_enqueue_failed")
        self.assertEqual(emitted, [])
        self.assertEqual(shadow.dropped_count, 1)

    def test_enqueue_never_raises(self):
        shadow, _ = self._shadow(maxsize=1)
        try:
            shadow.enqueue(self._job())
            shadow.enqueue(self._job())
        except Exception:  # noqa: BLE001
            self.fail("enqueue must never raise")

    def test_worker_processes_and_writes_telemetry(self):
        shadow, path = self._shadow(maxsize=8)
        shadow.start()
        self.addCleanup(shadow.stop)
        shadow.enqueue(self._job("done"))
        deadline = time.monotonic() + 3.0
        recs = []
        while time.monotonic() < deadline:
            if os.path.getsize(path) > 0:
                with open(path) as f:
                    recs = [json.loads(line) for line in f if line.strip()]
                if any(r.get("shadow_id") == "done" for r in recs):
                    break
            time.sleep(0.02)
        self.assertTrue(
            any(r.get("shadow_id") == "done" and r["status"] == "ok" for r in recs)
        )


class HookTests(unittest.TestCase):
    def setUp(self):
        gs.reset_shadow_singleton()
        self.addCleanup(gs.reset_shadow_singleton)
        for key in ("MAEZ_GROUNDING_SHADOW_ENABLED", "MAEZ_GROUNDING_SHADOW_DEBUG"):
            os.environ.pop(key, None)

    def _temp_path(self):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    def test_disabled_by_default(self):
        out = gs.shadow_observe(
            _FakeAudit(),
            CLAIMABLE,
            surface="telegram",
            boot_id="b",
            shadow_id="s",
            ts=1,
        )
        self.assertEqual(out, "disabled")

    def test_enabled_enqueues(self):
        os.environ["MAEZ_GROUNDING_SHADOW_ENABLED"] = "1"
        shadow = gs.GroundingShadow(FakeSupportVerifier(), self._temp_path(), maxsize=4)
        gs.set_shadow_singleton(shadow)
        out = gs.shadow_observe(
            _FakeAudit(),
            CLAIMABLE,
            surface="telegram",
            boot_id="b",
            shadow_id="s",
            ts=1,
        )
        self.assertEqual(out, "enqueued")

    def test_observe_never_raises_and_returns_promptly(self):
        os.environ["MAEZ_GROUNDING_SHADOW_ENABLED"] = "1"
        shadow = gs.GroundingShadow(
            FakeSupportVerifier(sleep_s=5.0),
            self._temp_path(),
            maxsize=4,
        )
        gs.set_shadow_singleton(shadow)
        t0 = time.monotonic()
        out = gs.shadow_observe(
            _FakeAudit(),
            CLAIMABLE,
            surface="telegram",
            boot_id="b",
            shadow_id="s",
            ts=1,
        )
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(out, "enqueued")

    def test_daemon_module_does_not_import_transformers(self):
        # Other tests can hold native modules across discovery. Test a cold
        # import without deleting their bindings or reloading a shared module.
        import httpx

        source = Path(__file__).resolve().parents[1]
        deps = Path(httpx.__file__).resolve().parents[1]
        probe = """
from pathlib import Path
import sys
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
sys.path.append(sys.argv[2])
from core.cognition import grounding_shadow
assert Path(grounding_shadow.__file__).resolve() == root / "core/cognition/grounding_shadow.py"
assert "transformers" not in sys.modules
assert "torch" not in sys.modules
"""
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", probe, str(source), str(deps)],
            cwd=source, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_call_site_keeps_reply_unchanged(self):
        from core.safety import audited_output
        from core.safety.self_claim_audit import AuditResult

        fixed = AuditResult(
            text="The corrected reply.",
            rewritten=True,
            mode="sentence",
            flags=[],
        )
        env = {"claimable": CLAIMABLE}
        with mock.patch("core.safety.self_claim_audit.audit", return_value=fixed):
            out_off = audited_output.audit_assistant_text(
                "raw",
                surface="telegram",
                evidence_envelope=env,
                signals_present=[],
                signals_absent=[],
            )
            os.environ["MAEZ_GROUNDING_SHADOW_ENABLED"] = "1"
            gs.set_shadow_singleton(
                gs.GroundingShadow(
                    FakeSupportVerifier(raises=RuntimeError("boom")),
                    self._temp_path(),
                    maxsize=4,
                )
            )
            out_on = audited_output.audit_assistant_text(
                "raw",
                surface="telegram",
                evidence_envelope=env,
                signals_present=[],
                signals_absent=[],
            )
        self.assertEqual(out_off, out_on)
        self.assertEqual(out_on, "The corrected reply.")


class DaemonFocusedSupportHookOrderTests(unittest.TestCase):
    def test_focused_support_observes_after_fragment_guard(self):
        # The observer dispatch now lives in `_run_support_scope`, which is CALLED at
        # the seam (after the fragment guard, before retain_receipt). Assert the call
        # site ordering; the observer calls themselves are verified in the helper body.
        src = Path("daemon/maez_daemon.py").read_text()
        audit_idx = src.find("reply = audit_assistant_text(")
        guard_idx = src.find("reply = self._trf_apply_fragment_guard(", audit_idx)
        scope_call_idx = src.find("_run_support_scope(", guard_idx)
        receipt_idx = src.find("retain_receipt(", guard_idx)
        render_idx = src.find("reply = render_natural(", guard_idx)

        helper_def_idx = src.find("def _run_support_scope(")
        self.assertGreater(helper_def_idx, 0)
        helper_body = src[helper_def_idx:src.find("\n\ndef ", helper_def_idx)]
        self.assertIn("observe_focused_support_gate(", helper_body)
        self.assertIn("observe_focused_support(", helper_body)

        self.assertGreater(audit_idx, 0)
        self.assertGreater(guard_idx, audit_idx)
        self.assertGreater(scope_call_idx, guard_idx)
        self.assertLess(scope_call_idx, receipt_idx)
        self.assertLess(receipt_idx, render_idx)


if __name__ == "__main__":
    unittest.main()
