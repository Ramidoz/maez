# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""occurrence_interval_report — gates AB1-AB8 of 4f69ece.

A read-only capability Maez MAY invoke through the ordinary planner. Not an
injection: the substrate does not decide when Maez should think about its
own history, any more than it should decide when Maez searches.

Metadata and promotion status only. Exact archived cognition content stays
inaccessible until Candidate Delivery governance permits it.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

from core.actions.occurrence_report import occurrence_interval_report

ROOT = Path(__file__).resolve().parents[1]
ORGAN = ROOT / "core/actions/occurrence_report.py"
SECRET = "the exact archived thought that must never surface"


def _fixture(tmp_path):
    passes = tmp_path / "passes.jsonl"
    arch = tmp_path / "arch.jsonl"
    dec = tmp_path / "dec.jsonl"
    passes.write_text("\n".join(json.dumps(p) for p in [
        {"pass_id": "ip_" + "a" * 16, "started_at_wall": "2026-09-04T06:00:00+00:00",
         "producer_id": "dream_state.dream_cycle", "output_chars": 306,
         "raw_output_sha256": "d" * 64},
        {"pass_id": "ip_" + "b" * 16, "started_at_wall": "2026-09-04T07:00:00+00:00",
         "producer_id": "daemon.cycle_reasoning", "output_chars": 274,
         "raw_output_sha256": "e" * 64},
    ]) + "\n")
    arch.write_text(json.dumps({
        "occurrence_content_id": "occ-" + "d" * 64, "content_sha256": "d" * 64,
        "content": SECRET, "content_chars": len(SECRET),
        "seen_at": "2026-09-04T06:00:00+00:00",
        "seen_producer_id": "dream_state.dream_cycle",
        "seen_pass_id": "ip_" + "a" * 16}) + "\n")
    dec.write_text(json.dumps({
        "pass_id": "ip_" + "a" * 16, "occurrence_content_id": "occ-" + "d" * 64,
        "occurrence_content_sha256": "d" * 64, "promotion_status": "not_promoted",
        "reason": "not_insight_shaped", "decision_producer": "dream_state.dream_cycle",
        "decided_at": "2026-09-04T06:00:01+00:00"}) + "\n")
    return passes, arch, dec


def _run(tmp_path, **kw):
    passes, arch, dec = _fixture(tmp_path)
    args = dict(since="2026-09-04T05:00:00+00:00", until="2026-09-04T08:00:00+00:00",
                passes_path=passes, archive_path=arch, decisions_path=dec)
    args.update(kw)
    return occurrence_interval_report(**args)


# ---------------- AB1 metadata only ----------------

def test_ab1_archived_content_never_appears_in_the_output(tmp_path):
    out = _run(tmp_path)
    assert SECRET not in out
    assert "content" not in out.lower().replace("content_recoverability", "")


def test_ab1_the_organ_never_reads_a_content_field_into_its_output():
    tree = ast.parse(ORGAN.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            assert node.slice.value != "content", "the organ indexes archived content"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "get":
            for a in node.args:
                if isinstance(a, ast.Constant):
                    assert a.value != "content", "the organ fetches archived content"


def test_ab1_the_report_carries_the_permitted_fields(tmp_path):
    out = _run(tmp_path)
    for token in ("passes", "substantive", "recoverable", "not_promoted",
                  "ip_aaaaaaaaaaaaaaaa", "dream_state.dream_cycle",
                  "not_insight_shaped"):
        assert token in out, f"missing {token}"


# ---------------- AB3 read-only ----------------

def test_ab3_the_organ_opens_nothing_for_writing():
    src = ORGAN.read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "open":
            for a in node.args[1:]:
                if isinstance(a, ast.Constant):
                    assert "w" not in a.value and "a" not in a.value
    for banned in ("write_text", "mkdir", "record_", "unlink"):
        assert banned not in src, f"{banned} present in a read-only organ"


def test_ab3_the_fixture_files_are_unchanged_by_a_report(tmp_path):
    passes, arch, dec = _fixture(tmp_path)
    before = [p.read_bytes() for p in (passes, arch, dec)]
    occurrence_interval_report(since="2026-09-04T05:00:00+00:00",
                               until="2026-09-04T08:00:00+00:00",
                               passes_path=passes, archive_path=arch, decisions_path=dec)
    assert [p.read_bytes() for p in (passes, arch, dec)] == before


# ---------------- AB4 / AB5 honest absence ----------------

def test_ab4_a_pass_with_no_decision_reports_unknown(tmp_path):
    out = _run(tmp_path)
    assert "unknown" in out


def test_ab5_a_pass_with_no_archived_bytes_reports_unrecoverable(tmp_path):
    out = _run(tmp_path)
    assert "unrecoverable" in out


def test_ab5_nothing_is_reconstructed():
    tree = ast.parse(ORGAN.read_text())
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for verb in ("reconstruct", "infer", "guess", "similar", "nearest", "backfill"):
        assert not any(verb in n for n in names)


# ---------------- AB6 coverage honesty ----------------

def test_ab6_an_interval_before_coverage_says_so_rather_than_looking_empty(tmp_path):
    out = _run(tmp_path, since="2026-01-01T00:00:00+00:00",
               until="2026-01-02T00:00:00+00:00")
    assert "coverage_begins_at" in out or "no recorded passes" in out.lower()


# ---------------- AB7 no cognition ----------------

def test_ab7_no_model_call_is_reachable():
    tree = ast.parse(ORGAN.read_text())
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            imported.add(n.module)
    for f in ("llm_client", "brain_gateway", "brain_loop", "focused_cognition"):
        assert not any(f in m for m in imported)


# ---------------- AB2 planner-only, no injection ----------------

def test_ab2_the_tool_is_declared_and_allowed_for_the_planner():
    manifest = (ROOT / "core/brain/brain_loop.py").read_text()
    assert "occurrence_interval_report" in manifest
    engine = (ROOT / "core/actions/action_engine.py").read_text()
    assert "'occurrence_interval_report': 0" in engine, "must be a tier-0 read-only action"


def test_ab2_nothing_invokes_it_automatically():
    """No cycle stage, prompt preamble or scheduler may call it."""
    for path in [ROOT / "daemon/maez_daemon.py", ROOT / "daemon/inbound_core.py",
                 ROOT / "core/evolution/dream_state.py"]:
        src = path.read_text()
        assert "occurrence_interval_report" not in src, (
            f"{path.name} invokes the report automatically"
        )


def test_ab2_the_description_encodes_no_policy():
    """Neutral description: it says what the tool returns, not when to use it."""
    manifest = (ROOT / "core/brain/brain_loop.py").read_text()
    i = manifest.index("occurrence_interval_report")
    window = manifest[i:i + 700].lower()
    for policy in ("whenever the owner", "if the owner asks", "you should call",
                   "always call", "use this when the owner"):
        assert policy not in window, f"policy encoded in the tool description: {policy}"


# ---------------- AB8 anti-widening ----------------

def test_ab8_a_content_field_cannot_be_added_without_failing_ab1(tmp_path):
    out = _run(tmp_path)
    parsed = [l for l in out.splitlines() if l.strip()]
    assert parsed, "report produced no lines"
    assert not any(SECRET in l for l in parsed)
