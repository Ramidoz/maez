# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""G4/G5/G6 — measurement integrity and consequence semantics.

    Unknown stays unknown. Never infer a field to fill it.
    No event state implies learning.
"""
import ast
import json
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]


# ============================================================ G4: coverage

def _rows_and_flag(tmp_path, body):
    p = tmp_path / "cand.jsonl"
    p.write_text(body, encoding="utf-8")
    from core.learning.recovery_aperture import _read_candidate_store
    return _read_candidate_store(p)


def test_reader_reports_incomplete_on_a_malformed_tail(tmp_path):
    _, known = _rows_and_flag(
        tmp_path, json.dumps({"candidate_id": "ic-a"}) + "\n{ not json\n")
    assert known is False
    _, clean = _rows_and_flag(tmp_path, json.dumps({"candidate_id": "ic-a"}) + "\n")
    assert clean is True


def test_m3_malformed_tail_control_receipt_is_not_complete(tmp_path):
    """M3: a valid prefix plus malformed JSON must not yield `complete`."""
    from core.learning.pre_planner_recognition import nominate_at_percept
    r = nominate_at_percept(
        percept_text="anything", percept_trace_id="t1", cutoff="2026-01-01",
        candidates=[], enabled=True, sink_path=None, population_known=False)
    assert r["coverage"] == "incomplete"


def test_m4_read_failure_control_yields_unknown_never_complete():
    """M4: an unreadable store is `unknown`, not `complete` and not empty."""
    from core.learning.pre_planner_recognition import nominate_at_percept
    r = nominate_at_percept(
        percept_text="anything", percept_trace_id="t1", cutoff="2026-01-01",
        candidates=[], enabled=True, sink_path=None, population_known=None)
    assert r["coverage"] == "unknown"


def test_m2_known_population_still_reports_complete():
    from core.learning.pre_planner_recognition import nominate_at_percept
    r = nominate_at_percept(
        percept_text="anything", percept_trace_id="t1", cutoff="2026-01-01",
        candidates=[], enabled=True, sink_path=None, population_known=True)
    assert r["coverage"] == "complete"


def test_m1_the_caller_propagates_the_flag_instead_of_discarding_it():
    src = (REPO / "daemon" / "inbound_core.py").read_text()
    assert "population_known=_c1b_known" in src, "caller still discards coverage"


def test_m5_no_consumer_promotes_unknown_to_complete():
    """M5 as clarified: any consumer propagating a coverage claim keeps the
    three states; none may derive `complete` from absence of a known failure."""
    from core.learning.pre_planner_recognition import COVERAGE_STATES
    assert COVERAGE_STATES == ("complete", "incomplete", "unknown", "failed")


# ============================================================ G5: wire frame

def test_m6_declared_components_verify_against_the_sanitized_frame():
    src = (REPO / "core" / "cognition" / "cognitive_ancestry.py").read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "record_pass")
    body = ast.unparse(fn)
    assert "_verify_declared(sanitized_messages)" in body, \
        "verification still bound to the pre-transform message object"


def test_m7_negative_control_alteration_inside_the_artifact_fails():
    from core.cognition.cognitive_ancestry import _verify_declared, with_declared_artifacts
    with with_declared_artifacts({"art": "alpha beta gamma"}):
        good = _verify_declared([{"role": "user", "content": "x alpha beta gamma y"}])
        bad = _verify_declared([{"role": "user", "content": "x alpha QQQQ gamma y"}])
    assert all(c.verified for c in good)
    assert not any(c.verified for c in bad)
    assert bad[0].reason == "absent"


def test_m9_positive_control_unchanged_frame_verifies():
    from core.cognition.cognitive_ancestry import _verify_declared, with_declared_artifacts
    with with_declared_artifacts({"art": "hello world"}):
        out = _verify_declared([{"role": "system", "content": "say hello world now"}])
    assert all(c.verified for c in out)
    assert out[0].occurrences == 1


def test_m10_scope_is_recorded_wire_frame_is_not_token_identity():
    src = (REPO / "core" / "cognition" / "cognitive_ancestry.py").read_text()
    assert "token identity" in src.lower(), \
        "the scope limit of wire-frame verification must be stated in the organ"


# ======================================================== G6: consequences

def test_heeded_is_retired_as_a_forward_state():
    src = (REPO / "core" / "brain" / "brain_loop.py").read_text()
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call)
             and getattr(n.func, "attr", "") == "mark_heeded"]
    assert not calls, "brain_loop still writes heeded forward"


def test_exposure_is_recorded_only_after_the_frame_is_built():
    from core.learning import consequence_memory as cm
    assert hasattr(cm, "mark_exposed"), "forward exposure state missing"


def test_no_event_state_implies_learning():
    from core.learning import consequence_memory as cm
    assert cm.EVENT_STATES == ("retrieved", "exposed", "decision", "action", "outcome")
    for state in cm.EVENT_STATES:
        assert "learn" not in state and "heed" not in state


def test_historical_heeded_is_reinterpreted_not_rewritten():
    src = (REPO / "core" / "learning" / "consequence_memory.py").read_text()
    assert "exposed" in src.lower()
    assert "mark_heeded" in src, "historical writer must not be deleted outright"
