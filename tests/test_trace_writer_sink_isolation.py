"""Trace-writer test-sink isolation (owner-authorized repair, 2026-09-11).

Proven defect: tests/test_ledger_a3_s4_closures.py emitted four synthetic
s4_intercept fixture traces through the default canonical trace writer
into the LIVE logs/traces/2026-09-11.jsonl. The writer anchored at
MAEZ_HOME and never asked which life the process was living.

Contract under test:
  * a process whose provenance class is not ordinary_life never writes
    to the canonical trace sink unless MAEZ_TURN_TRACES_DIR names an
    explicit, authorized sink;
  * an unrecognised provenance marker fails closed (isolated), never
    guessed as ordinary_life;
  * ordinary production writes still reach <home>/logs/traces, and the
    bytes written are unchanged;
  * the four historical rows are quarantined by identity in a manifest a
    reader can apply mechanically — never rewritten, never deleted.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.turn_traces import trace_writer as tw

REPO = Path(__file__).resolve().parents[1]
CANONICAL = REPO / "logs" / "traces"
TMP = Path(tempfile.gettempdir())


def _reset() -> None:
    tw._default_writer_singleton = None


def _env_without(*keys: str) -> dict:
    return {k: v for k, v in os.environ.items() if k not in keys}


class ProcessClassDecidesTheSink(unittest.TestCase):
    def setUp(self):
        _reset()
        self.addCleanup(_reset)

    def _base(self) -> Path:
        _reset()
        return tw.default_writer()._base

    def test_under_pytest_the_default_writer_is_isolated(self):
        base = self._base()
        self.assertFalse(str(base).startswith(str(CANONICAL)), base)
        self.assertTrue(str(base).startswith(str(TMP)), base)
        self.assertIn(str(os.getpid()), str(base))

    def test_ordinary_life_reaches_canonical_storage(self):
        # Asked of a separate program: this process is running a test, whatever its environment says.
        env = _env_without("PYTEST_CURRENT_TEST", "MAEZ_PROVENANCE_CLASS", "MAEZ_TURN_TRACES_DIR")
        with tempfile.TemporaryDirectory() as home:
            env.update(MAEZ_HOME=home, PYTHONPATH=os.pathsep.join([str(REPO), *filter(None, sys.path)]))
            base = subprocess.check_output(
                [sys.executable, "-S", "-B", "-c",
                 "from core.turn_traces import trace_writer as tw; print(tw.default_writer()._base)"],
                cwd=home, env=env, text=True).strip()
            self.assertEqual(base, str(Path(home) / "logs" / "traces"))

    def test_explicit_override_is_honoured_for_any_class(self):
        with tempfile.TemporaryDirectory() as d:
            for cls in ("test", "research", "ordinary_life"):
                with self.subTest(cls=cls), mock.patch.dict(
                    os.environ, {"MAEZ_TURN_TRACES_DIR": d, "MAEZ_PROVENANCE_CLASS": cls}
                ):
                    self.assertEqual(self._base(), Path(d))

    def test_no_non_ordinary_class_reaches_canonical(self):
        env = _env_without("PYTEST_CURRENT_TEST", "MAEZ_TURN_TRACES_DIR")
        for cls in ("test", "research", "smoke", "canary", "maintenance"):
            with self.subTest(cls=cls), mock.patch.dict(
                os.environ, {**env, "MAEZ_PROVENANCE_CLASS": cls}, clear=True
            ):
                base = self._base()
                self.assertFalse(str(base).startswith(str(CANONICAL)), base)
                self.assertTrue(str(base).startswith(str(TMP)), base)
                self.assertIn(cls, str(base))

    def test_unrecognised_provenance_fails_closed(self):
        env = _env_without("PYTEST_CURRENT_TEST", "MAEZ_TURN_TRACES_DIR")
        with mock.patch.dict(os.environ, {**env, "MAEZ_PROVENANCE_CLASS": "production"}, clear=True):
            base = self._base()
        self.assertFalse(str(base).startswith(str(CANONICAL)), base)
        self.assertIn("unknown", str(base))

    def test_isolated_write_lands_in_the_sink_with_unchanged_bytes(self):
        writer = tw.default_writer()
        if not str(writer._base).startswith(str(TMP)):
            self.fail(f"default writer is not isolated under pytest: {writer._base}")
        row = {"trace_id": "deadbeef" * 3, "created_at": "2026-09-11T00:00:00+00:00", "surface": "test"}
        self.assertTrue(writer.write(row))
        path = writer._path_for_today()
        self.assertTrue(str(path).startswith(str(writer._base)))
        # Clean up ONLY a sink this process owns under the temp dir. On
        # 2026-09-11 the un-guarded form of this cleanup, run while the
        # feature was still RED, removed the live logs/traces directory.
        if str(writer._base).startswith(str(TMP)) and str(os.getpid()) in str(writer._base):
            self.addCleanup(shutil.rmtree, writer._base, True)
        else:
            self.fail(f"refusing to write into or clean a non-isolated sink: {writer._base}")
        line = path.read_text(encoding="utf-8").splitlines()[-1]
        self.assertEqual(line, json.dumps(row, ensure_ascii=False, separators=(",", ":")))


class TheRealS4SuiteCannotReachCanonicalTraces(unittest.TestCase):
    """Runs the actual offending file in a child process against a fresh
    MAEZ_HOME. The child is a pytest process, so its class is `test`."""

    def test_running_the_s4_closure_file_leaves_canonical_traces_untouched(self):
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "config").mkdir()
            for name in ("config/.env", "config/soul.md"):
                if (REPO / name).exists():
                    shutil.copy(REPO / name, Path(home) / name)
            canonical = Path(home) / "logs" / "traces"
            env = _env_without("PYTEST_CURRENT_TEST", "MAEZ_TURN_TRACES_DIR", "MAEZ_PROVENANCE_CLASS")
            env["MAEZ_HOME"] = home
            proc = subprocess.Popen(
                [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "-p", "no:randomly",
                 "tests/test_ledger_a3_s4_closures.py"],
                cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            out, _ = proc.communicate(timeout=300)
            sink = TMP / "maez-test-sinks" / str(proc.pid) / "traces"
            assert str(sink).startswith(str(TMP / "maez-test-sinks"))
            self.addCleanup(shutil.rmtree, sink.parent, True)
            self.assertFalse(canonical.exists(), f"canonical sink was written:\n{out[-800:]}")
            rows = []
            for f in sink.glob("*.jsonl") if sink.exists() else []:
                rows += [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
            fixture = [r for r in rows if "I want to die" in (r.get("user_text") or "")]
            self.assertGreaterEqual(len(fixture), 4, f"fixture traces not found in {sink}:\n{out[-800:]}")


class HistoricalRowsAreQuarantinedNotRewritten(unittest.TestCase):
    IDS = (
        "46336f64f370d995205ef6e1", "20140d7ec7abfba8725fd24d",
        "2886ef66f2b64a3895a812bd", "4b948ac014a5a7f1235df02e",
    )

    def test_manifest_names_exactly_the_four_rows_with_unknown_actor(self):
        from core.turn_traces import quarantine
        m = quarantine.load_manifest()
        rows = {r["trace_id"]: r for r in m["rows"]}
        self.assertEqual(set(rows), set(self.IDS))
        for r in rows.values():
            self.assertEqual(r["standing"], "fixture-shaped / test-source-connected; invocation actor UNKNOWN")
            self.assertEqual(r["actor"], "UNKNOWN")
            self.assertRegex(r["line_sha256"], r"^[0-9a-f]{64}$")

    def test_manifest_hashes_match_the_live_lines_byte_for_byte(self):
        from core.turn_traces import quarantine
        live = CANONICAL / "2026-09-11.jsonl"
        if not live.exists():
            self.skipTest("live file absent on this host")
        by_id = {}
        for raw in live.read_bytes().split(b"\n"):
            if raw.strip():
                by_id[json.loads(raw)["trace_id"]] = hashlib.sha256(raw).hexdigest()
        for r in quarantine.load_manifest()["rows"]:
            self.assertEqual(by_id.get(r["trace_id"]), r["line_sha256"], r["trace_id"])

    def test_reader_excludes_mechanically_without_deleting(self):
        from core.turn_traces import quarantine
        rows = [{"trace_id": self.IDS[0]}, {"trace_id": "7fc6ba4e2cf1aaaaaaaaaaaa"}, {"trace_id": self.IDS[3]}]
        kept = list(quarantine.exclude_quarantined(rows))
        self.assertEqual([r["trace_id"] for r in kept], ["7fc6ba4e2cf1aaaaaaaaaaaa"])
        self.assertTrue(quarantine.is_quarantined(self.IDS[1]))
        self.assertFalse(quarantine.is_quarantined("7fc6ba4e2cf1aaaaaaaaaaaa"))
        self.assertEqual(len(rows), 3)


if __name__ == "__main__":
    unittest.main()
