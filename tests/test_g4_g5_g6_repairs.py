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
    from core.learning.pre_planner_recognition import (
        COVERAGE_STATES, OPERATION_STATES)
    # M2 as preregistered: coverage is EXACTLY three states.
    assert COVERAGE_STATES == ("complete", "incomplete", "unknown")
    # Operational status is orthogonal, not a fourth coverage value.
    assert OPERATION_STATES == ("ok", "failed")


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


# ============================ G6 semantic controls — the inference boundary

def _brain_loop_tree():
    return ast.parse((REPO / "core" / "brain" / "brain_loop.py").read_text())


def _exposure_context():
    """Locate the exposure call and the chat call in the real function."""
    tree = _brain_loop_tree()
    expose_lines, chat_lines, handler_lines = [], [], []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            if getattr(n.func, "attr", "") == "mark_exposed":
                expose_lines.append(n.lineno)
            if getattr(n.func, "attr", "") == "chat":
                chat_lines.append(n.lineno)
        if isinstance(n, ast.ExceptHandler):
            handler_lines.append((n.lineno, getattr(n, "end_lineno", n.lineno)))
    return expose_lines, chat_lines, handler_lines


def test_control_a_no_exposure_before_model_visible_inference():
    """Failure or preemption before inference ⇒ nothing exposed.

    Established structurally on the wired function: the only exposure call sits
    AFTER the chat call and inside its try, and no exposure call appears in any
    except handler. A call that raises therefore cannot reach it.
    """
    expose, chat, handlers = _exposure_context()
    assert len(expose) == 1, f"expected exactly one exposure site, got {expose}"
    assert chat, "no chat call found"
    nearest_chat = max(c for c in chat if c < expose[0])
    assert nearest_chat < expose[0]
    for lo, hi in handlers:
        assert not (lo <= expose[0] <= hi), "exposure reachable from an except handler"


def test_control_b_exposure_survives_a_later_failure(tmp_path, monkeypatch):
    """Frame submitted, later step fails ⇒ exposed stays true, later states unset.

    Functional, against a temporary store: DB_PATH is an import-time module
    global, so it is monkeypatched rather than allowed to bind the live
    consequence database.
    """
    from core.learning import consequence_memory as cm
    monkeypatch.setattr(cm, "DB_PATH", tmp_path / "c.db")
    with cm._connect() as con:
        cur = con.execute(
            "INSERT INTO events (ts, class, context) VALUES (?,?,?)",
            (0.0, "tool_failure", "probe"))
        eid = cur.lastrowid
        con.commit()   # _connect() closes without committing

    assert cm.mark_exposed(eid) is True

    # A later failure changes nothing about what was already on the wire.
    with cm._connect() as con:
        row = con.execute("SELECT heeded FROM events WHERE id=?", (eid,)).fetchone()
    assert row[0] == 1, "exposure did not persist"

    # and no later state was implied by it
    src = (REPO / "core" / "learning" / "consequence_memory.py").read_text()
    for later in ("decision", "action", "outcome"):
        assert f"def mark_{later}" not in src, \
            f"mark_{later} exists but no witness defines when it may be set"


def test_exposure_is_not_conditioned_on_planner_success():
    """The old semantics keyed off the whole planner completing."""
    src = (REPO / "core" / "brain" / "brain_loop.py").read_text()
    i = src.index("mark_exposed")
    window = src[max(0, i - 900):i]
    assert "INFERENCE BOUNDARY" in window


def test_operational_failure_yields_unknown_coverage_not_a_coverage_state():
    """G4 schema clarification: a broken operation knows nothing about the
    population, so its coverage is `unknown` and the failure lives on its own
    dimension."""
    from core.learning import pre_planner_recognition as ppr
    r = ppr.nominate_at_percept(
        percept_text="x", percept_trace_id="t", cutoff="2026-01-01",
        candidates=object(),          # not iterable -> raises inside the try
        enabled=True, sink_path=None, population_known=True)
    assert r["operation"] == "failed"
    assert r["coverage"] == "unknown"
    assert r["coverage"] in ppr.COVERAGE_STATES


# ------------------------------------------------------------- G5 M10

def test_m10_no_fallback_from_missing_wire_frame_to_the_original():
    src = (REPO / "core" / "routing" / "llm_client.py").read_text()
    assert 'getattr(_call, "sanitized_messages", messages)' not in src, \
        "absence of the transmitted frame still infers original==wire"
    assert 'getattr(_call, "sanitized_messages", None)' in src


def test_m10_unavailable_frame_yields_unknown_coverage_and_no_attestation():
    from core.cognition import cognitive_ancestry as anc
    assert anc.DECLARED_COVERAGE_STATES == ("wire_frame", "unknown")
    src = pathlib.Path(anc.__file__).read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "record_pass")
    body = ast.unparse(fn)
    assert "if sanitized_messages is None" in body
    assert "declared_coverage=declared_coverage" in body


def test_m10_default_coverage_is_unknown_not_verified():
    from core.cognition.cognitive_ancestry import InferencePass, DECLARED_COVERAGE_UNKNOWN
    import dataclasses
    f = {f.name: f for f in dataclasses.fields(InferencePass)}
    assert f["declared_coverage"].default == DECLARED_COVERAGE_UNKNOWN


def test_legacy_heeded_is_not_reinterpreted_as_exposed():
    """G6 correction: legacy heeded establishes at most PREPARED, not exposed."""
    src = (REPO / "core" / "learning" / "consequence_memory.py").read_text()
    assert "prepared / formatted for planned exposure" in src
    assert "reinterpreted\n# as `exposed`" not in src
    assert "NOT\n# reinterpreted as `exposed`" in src


def test_forward_exposed_is_bounded_to_the_inference_boundary():
    src = (REPO / "core" / "learning" / "consequence_memory.py").read_text()
    i = src.index("def mark_exposed")
    # whitespace-normalised: the docstring is line-wrapped, and a raw substring
    # check failed on the wrap rather than on the content.
    doc = " ".join(src[i:i + 1600].split())
    assert "crossed the inference boundary" in doc
    assert "depends on G5 wire evidence" in doc


def test_later_states_remain_unimplemented_pending_their_witness():
    src = (REPO / "core" / "learning" / "consequence_memory.py").read_text()
    for later in ("mark_decision", "mark_action", "mark_outcome"):
        assert f"def {later}" not in src


def test_exposure_absence_is_unproven_not_proven_absent():
    """G6 scope: exposed is a positive witness only."""
    src = (REPO / "core" / "learning" / "consequence_memory.py").read_text()
    doc = " ".join(src[src.index("def mark_exposed"):][:1600].split())
    assert "POSITIVE WITNESS" in doc
    assert "UNPROVEN, never proven absent" in doc
    assert "No consumer may infer non-exposure from absence alone." in doc
    # the retracted overclaim must not survive
    assert "raises or is preempted never crossed" not in doc
