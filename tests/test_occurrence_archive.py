# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Occurrence preservation — gates O1-O13 of b188b55.

    What happened must remain recoverable.
    What becomes memory may remain selective.
    What reaches cognition must remain governed.

A filter may decide visibility, never whether part of Maez's past remains
recoverable. archive != memory != attention.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import pytest

from core.cognition.occurrence_archive import (
    PromotionDecision,
    archive_occurrence,
    interval_report,
    live_sink,
    read_archive,
    read_decisions,
    record_promotion_decision,
    set_live_sink,
)

ROOT = Path(__file__).resolve().parents[1]
TEXT = "I notice a pattern across the last few hours."
SHA = hashlib.sha256(TEXT.encode()).hexdigest()


def _arch(sink, content=TEXT, pass_id="ip_" + "a" * 16, producer="dream_state.dream_cycle"):
    return archive_occurrence(content=content, pass_id=pass_id, producer_id=producer,
                              seen_at="2026-09-04T05:00:00+00:00", sink_path=sink)


# ---------------- O1 exact preservation ----------------

def test_o1_archived_bytes_reproduce_the_recorded_output_hash(tmp_path):
    sink = tmp_path / "occ.jsonl"
    art = _arch(sink)
    stored = read_archive(sink_path=sink)[0]
    assert stored["content"] == TEXT
    assert hashlib.sha256(stored["content"].encode()).hexdigest() == SHA
    assert art["content_sha256"] == SHA


def test_o1_the_id_is_content_addressed_and_reader_verifiable(tmp_path):
    sink = tmp_path / "occ.jsonl"
    art = _arch(sink)
    assert art["occurrence_content_id"] == "occ-" + SHA


# ---------------- O2 pass join, full ids only ----------------

def test_o2_full_pass_id_is_carried(tmp_path):
    sink = tmp_path / "occ.jsonl"
    art = _arch(sink, pass_id="ip_e128c006c420455b")
    assert art["seen_pass_id"] == "ip_e128c006c420455b"


@pytest.mark.parametrize("bad", ["ip_e128", "ip_e128…", "", "occ-abc"])
def test_o2_abbreviated_or_elided_pass_ids_are_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        _arch(tmp_path / "occ.jsonl", pass_id=bad)


# ---------------- content identity != occurrence identity ----------------

def test_identical_content_from_three_passes_stays_three_occurrences(tmp_path):
    """Deduplicating bytes must never collapse lived events."""
    sink = tmp_path / "occ.jsonl"
    for i in (1, 2, 3):
        _arch(sink, content="<final>HEARTBEAT_OK</final>", pass_id=f"ip_{'%016d' % i}")
    rows = read_archive(sink_path=sink)
    assert len(rows) == 3, "three passes must remain three occurrences"
    assert len({r["occurrence_content_id"] for r in rows}) == 1, "one content identity"
    assert len({r["seen_pass_id"] for r in rows}) == 3, "three distinct pass identities"


# ---------------- O3 / O9 promotion is separate ----------------

def test_o3_a_promotion_decision_leaves_the_archived_content_byte_identical(tmp_path):
    sink, dsink = tmp_path / "occ.jsonl", tmp_path / "dec.jsonl"
    _arch(sink)
    before = sink.read_bytes()
    record_promotion_decision(
        pass_id="ip_" + "a" * 16, occurrence_content_id="occ-" + SHA,
        occurrence_content_sha256=SHA, promotion_status="not_promoted",
        reason="dream_shape_filter", decision_producer="dream_state.dream_cycle",
        decided_at="2026-09-04T05:00:01+00:00", sink_path=dsink)
    assert sink.read_bytes() == before


def test_o9_the_decision_names_the_producer_and_the_exact_artifact(tmp_path):
    dsink = tmp_path / "dec.jsonl"
    d = record_promotion_decision(
        pass_id="ip_" + "b" * 16, occurrence_content_id="occ-" + SHA,
        occurrence_content_sha256=SHA, promotion_status="not_promoted",
        reason="dream_shape_filter", decision_producer="dream_state.dream_cycle",
        decided_at="2026-09-04T05:00:01+00:00", sink_path=dsink)
    assert d["decision_producer"] == "dream_state.dream_cycle"
    assert d["occurrence_content_sha256"] == SHA
    assert d["pass_id"] == "ip_" + "b" * 16


def test_an_unknown_status_is_refused_rather_than_coerced(tmp_path):
    with pytest.raises(ValueError):
        record_promotion_decision(
            pass_id="ip_" + "c" * 16, occurrence_content_id="occ-" + SHA,
            occurrence_content_sha256=SHA, promotion_status="probably_fine",
            reason="x", decision_producer="p", decided_at="t",
            sink_path=tmp_path / "d.jsonl")


def test_decisions_are_plural_and_never_latest_wins(tmp_path):
    dsink = tmp_path / "dec.jsonl"
    for st in ("not_promoted", "promoted"):
        record_promotion_decision(
            pass_id="ip_" + "d" * 16, occurrence_content_id="occ-" + SHA,
            occurrence_content_sha256=SHA, promotion_status=st, reason="r",
            decision_producer="p", decided_at="2026-09-04T05:00:00+00:00",
            sink_path=dsink)
    rows = read_decisions(sink_path=dsink)
    assert [r["promotion_status"] for r in rows] == ["not_promoted", "promoted"]


# ---------------- O5 / O6 write authority ----------------

def test_o5_importing_grants_no_write_authority():
    assert live_sink() is None


def test_o5_omitting_the_sink_is_a_loud_error():
    with pytest.raises(TypeError):
        archive_occurrence(content="x", pass_id="ip_" + "a" * 16,   # noqa
                           producer_id="p", seen_at="t")


def test_o5_a_none_sink_writes_nowhere(tmp_path):
    art = archive_occurrence(content="x", pass_id="ip_" + "a" * 16, producer_id="p",
                             seen_at="t", sink_path=None)
    assert art["occurrence_content_id"].startswith("occ-")
    assert not list(tmp_path.iterdir())


def test_o5_the_organ_cannot_name_the_production_destination():
    src = (ROOT / "core/cognition/occurrence_archive.py").read_text()
    assert "occurrence_archive.jsonl" not in src
    assert "promotion_decisions.jsonl" not in src
    assert "logs_dir" not in src


def test_o5_only_the_composition_root_names_the_live_sinks():
    named = []
    for p in list(ROOT.glob("core/**/*.py")) + list(ROOT.glob("daemon/**/*.py")):
        t = p.read_text()
        if "occurrence_archive.jsonl" in t or "promotion_decisions.jsonl" in t:
            named.append(p.relative_to(ROOT).as_posix())
    assert named == ["daemon/maez_daemon.py"], named


# ---------------- O7 / O8 honesty about what is gone ----------------

def test_o7_a_pass_with_no_archived_content_reports_unrecoverable(tmp_path):
    rep = interval_report(
        passes=[{"pass_id": "ip_" + "e" * 16, "started_at_wall": "2026-09-04T02:33:18+00:00",
                 "producer_id": "daemon.cycle_reasoning", "output_chars": 272,
                 "raw_output_sha256": "f" * 64}],
        sink_path=tmp_path / "occ.jsonl", decisions_path=tmp_path / "dec.jsonl",
        since="2026-09-04T02:04:29+00:00", until="2026-09-04T02:50:58+00:00")
    assert rep["passes"][0]["content_recoverability"] == "unrecoverable"


def test_o8_no_reconstruction_machinery_is_reachable():
    src = (ROOT / "core/cognition/occurrence_archive.py").read_text()
    tree = ast.parse(src)
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            imported.add(n.module)
    for f in ("llm_client", "brain_gateway", "chromadb", "embedding", "brain_loop",
              "focused_cognition"):
        assert not any(f in m for m in imported), f"{f} reachable from the archive"
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for verb in ("reconstruct", "infer", "guess", "similar", "nearest", "backfill"):
        assert not any(verb in n for n in names), f"{verb}-shaped function present"


# ---------------- O11 metadata-only aperture ----------------

def test_o11_the_interval_aperture_never_exposes_content(tmp_path):
    sink, dsink = tmp_path / "occ.jsonl", tmp_path / "dec.jsonl"
    _arch(sink, pass_id="ip_" + "9" * 16)
    rep = interval_report(
        passes=[{"pass_id": "ip_" + "9" * 16, "started_at_wall": "2026-09-04T02:45:18+00:00",
                 "producer_id": "dream_state.dream_cycle", "output_chars": 363,
                 "raw_output_sha256": SHA}],
        sink_path=sink, decisions_path=dsink,
        since="2026-09-04T02:04:29+00:00", until="2026-09-04T02:50:58+00:00")
    blob = json.dumps(rep)
    assert TEXT not in blob, "archived content leaked into the aperture"
    assert rep["passes"][0]["content_recoverability"] == "recoverable"
    assert rep["counts"]["passes"] == 1


def test_o11_the_aperture_reports_promotion_status_and_unknown_when_absent(tmp_path):
    sink, dsink = tmp_path / "occ.jsonl", tmp_path / "dec.jsonl"
    _arch(sink, pass_id="ip_" + "8" * 16)
    rep = interval_report(
        passes=[{"pass_id": "ip_" + "8" * 16, "started_at_wall": "2026-09-04T02:45:18+00:00",
                 "producer_id": "dream_state.dream_cycle", "output_chars": 363,
                 "raw_output_sha256": SHA}],
        sink_path=sink, decisions_path=dsink,
        since="2026-09-04T02:04:29+00:00", until="2026-09-04T02:50:58+00:00")
    assert rep["passes"][0]["promotion_status"] == "unknown"
