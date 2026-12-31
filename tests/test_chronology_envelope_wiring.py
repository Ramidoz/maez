"""Decision 29 / ADR 0034. Disposable Workshop journals and caller-supplied events."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

import pytest

from core.cognition import envelope_builder as eb
from core.cognition.self_chronology import (
    ApertureCoverage,
    SelfEvent,
    verify_draft_chronology,
)
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET, is_truncated_view
from core.ledger.envelope_schema import validate_envelope
from core.self_dev import myelinated_skills as skills
from tests.test_move5_skills import (
    BASE,
    call,
    candidate,
    engine as engine,
    good,
    isolate as isolate,
)

FLAG = "MAEZ_SELF_CHRONOLOGY_ENVELOPE"
EMPTY = dict(ledger_db_path=None, signals_present=[], signals_absent=[], tool_results=[])


def _assert_attempt(projected, row):
    assert type(projected["attempt_id"]) is int
    assert projected["attempt_id"] == row["id"]
    assert projected["recorded_at"] == datetime.fromtimestamp(row["at"], UTC).isoformat()


def test_skill_failed_then_verified_identity_survives_dispatch_and_listing(engine, monkeypatch):
    name = "duplicate_note_detector"
    assert not call(engine, **candidate(BASE, name=name)).success
    verified = good(engine, **candidate(name=name))
    page = good(engine, operation="list", name=name)
    with skills._journal() as db:
        failed, passed = db.execute("SELECT * FROM attempts ORDER BY id")
        assert passed["id"] == 2 and passed["version"] == 1
        for projection in (verified, page["skills"][0], skills._listed_skill(db, passed)):
            _assert_attempt(projection, passed)
        for attempt, row in zip(page["attempts"], (failed, passed), strict=True):
            _assert_attempt(attempt, row)
            assert (attempt["id"], attempt["at"]) == (row["id"], row["at"])
        summary = {
            k: v
            for k, v in verified.items()
            if k not in ("operation", "ok", "attempt_id", "recorded_at")
        }
        assert passed["summary"] == skills.canonical(summary)
        assert "attempt_id" not in failed["summary"] and "recorded_at" not in failed["summary"]

    monkeypatch.setenv(FLAG, "1")
    records = [dict(kind="skill_attempt", **item) for item in (verified, page["attempts"][0])]
    prompt = eb.render_envelope_for_prompt(eb.build_envelope(**EMPTY, self_events=records))
    assert all(item["recorded_at"] in prompt for item in page["attempts"])
    assert "seq#1 < seq#2" in prompt and name not in prompt


def test_apprentice_attempts_and_runs_have_separate_clocks_and_ids(engine):
    from core.self_dev import workshop_apprentice as apprentice
    from tests.test_workshop_apprentice import TRAIN, call as dispatch, verify

    # The rejected training owns id=1. Neither version nor run id is an attempt id.
    assert not engine.workshop_apprentice(operation="train", **TRAIN).success
    verify(engine, "alpha", "x+1", 1, 2)
    verify(engine, "beta", "x+2", 1, 3)
    trained = dispatch(
        engine, "train", **TRAIN, max_depth=2, train_episodes=24, epochs=8, heldout_tasks=6
    )
    (listed,) = dispatch(engine, "list")["apprentices"]
    solved = dispatch(engine, "solve", name=TRAIN["name"], examples=[dict(input=9, output=10)])
    with apprentice._journal() as (db, _):
        row = db.execute("SELECT * FROM attempts WHERE version=1").fetchone()
        assert row["id"] == 2
        for view in (trained, listed):
            _assert_attempt(view, row)
            assert view["id"] == row["id"]
        assert listed["at"] == row["at"]
        summary = apprentice._checked(row)
        assert {"id", "attempt_id", "recorded_at"}.isdisjoint(summary)
        run = db.execute("SELECT * FROM runs").fetchone()
        assert solved["id"] == run["id"] == 1
        assert solved["attempt_id"] == run["attempt"] == row["id"]
        assert solved["recorded_at"] == datetime.fromtimestamp(run["at"], UTC).isoformat()
    run_record = dict(kind="apprentice_run", **solved)
    assert eb.verify_reply_chronology("run #1 at 1970-01-01T00:00:00Z", [run_record])
    assert not eb.verify_reply_chronology("run #2 at 1970-01-01T00:00:00Z", [run_record])


def test_training_attempt_id_cannot_substitute_for_missing_run_id(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    incomplete = [dict(kind="apprentice_run", attempt_id=5, recorded_at="2026-01-01T12:00:01Z")]
    with pytest.raises(ValueError):
        eb.build_envelope(**EMPTY, self_events=incomplete)
    with pytest.raises(ValueError):
        eb.verify_reply_chronology("run #5 at 12:00:00Z", incomplete)


def test_largest_accepted_skill_metadata_remains_pageable(engine):
    spec = candidate(name="s" * 48, contract="x" * 480)
    metadata = {k: v for k, v in spec.items() if k not in ("operation", "source", "cases")}
    spec["limitations"] += "y" * (PLANNER_EVIDENCE_BUDGET - 720 - len(json.dumps(metadata)))
    verified = good(engine, **spec)
    page = good(engine, operation="list")
    assert len(json.dumps(page)) <= PLANNER_EVIDENCE_BUDGET
    assert page["skills"][0]["recorded_at"] == verified["recorded_at"]
    assert page["skills"][0]["candidate_sha256"] == verified["candidate_sha256"]
    assert page["skills"][0]["source_sha256"] == verified["source_sha256"]
    assert page["skills"][0]["contract"] == verified["contract"]
    assert page["attempts_on_next_page"] == 1
    tail = good(engine, operation="list", offset=page["next_offset"])
    assert tail["attempts"][0]["attempt_id"] == verified["attempt_id"]
    assert tail["next_offset"] is None and not tail["skills"]


def test_revision_comparison_and_attempt_continuation_do_not_duplicate_or_skip(engine):
    for _ in range(3):
        good(engine, **candidate())
    assert not call(engine, **candidate(BASE)).success
    first = good(engine, operation="list", query="interval")
    assert first["attempts_on_next_page"] == 2
    assert not first["attempts"]
    assert [s["attempt_id"] for s in first["skills"]] == [1, 2]
    pages = [first]
    while pages[-1]["next_offset"] is not None:
        assert len(pages) < 5
        pages.append(
            good(engine, operation="list", query="interval", offset=pages[-1]["next_offset"])
        )
    assert all(len(json.dumps(p)) <= PLANNER_EVIDENCE_BUDGET for p in pages)
    attempts = [r for p in pages for r in p["attempts"]]
    revisions = [r for p in pages for r in p["skills"]]
    assert [a["id"] for a in attempts] == [1, 2, 3, 4]
    assert [r["attempt_id"] for r in revisions] == [1, 2, 3]
    assert [a["recorded_at"] for a in attempts[:3]] == [r["recorded_at"] for r in revisions]


@pytest.mark.parametrize("purpose", ["p" * 145, "x" * 80 + '"' * 80, "x" + "\x01" * 24])
def test_large_apprentice_listing_preserves_pins_taint_and_receipt(purpose, monkeypatch):
    from core.self_dev import workshop_apprentice as apprentice
    from core.self_dev.workshop_runtime import result_is_web_tainted

    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    pins = {chr(ord("a") + i) * 48: 1 for i in range(16)}
    report = dict(
        name="n" * 48,
        purpose=purpose,
        skills=pins,
        max_depth=3,
        train_ms=1,
        heldout_total=12,
        heldout_solved=12,
        untrained_solved=8,
        param_count=53249,
        checkpoint_sha256="0" * 64,
        train_trajectories=24,
        version=1,
        web_tainted=True,
    )
    with apprentice._journal() as (db, _), apprentice.execution("fixture"):
        apprentice._append(db, dict(name=report["name"]), report, {})
        page = apprentice._list(db, False, 0)
        wire = apprentice.render(page)
        assert len(wire) <= PLANNER_EVIDENCE_BUDGET
        assert result_is_web_tainted("workshop_apprentice", wire)
        row = db.execute("SELECT * FROM attempts").fetchone()
        assert apprentice._checked(row) == report
        (item,) = page["apprentices"]
        assert item["skills"] == pins
        _assert_attempt(item, row)
        (shown,) = json.loads(wire)["apprentices"]
        assert shown["purpose"] == purpose or is_truncated_view(shown["purpose"])
        assert item["purpose"] == purpose
        status = dict(
            report,
            operation="train",
            ok=True,
            id=row["id"],
            attempt_id=row["id"],
            recorded_at=item["recorded_at"],
        )
        wire = apprentice.render(status)
        assert len(wire) <= PLANNER_EVIDENCE_BUDGET
        assert status["purpose"] == purpose
        viewed = json.loads(wire)
        assert viewed["purpose"] == purpose or is_truncated_view(viewed["purpose"])
        _assert_attempt(viewed, row)


@pytest.mark.parametrize("flag", [None, "0"])
def test_disabled_is_byte_identical_and_does_not_consume_inputs(flag, monkeypatch):
    if flag is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag)
    monkeypatch.setattr(eb.time, "time", lambda: 1000.25)
    data = dict(EMPTY, signals_present=["diary"], turn_id="abc")
    events, scans = iter([None]), iter([None])
    env = eb.build_envelope(**data, self_events=events, apertures=scans)
    assert next(events) is next(scans) is None
    assert json.dumps(env) == (
        '{"schema_version": 1, "built_at": 1000.25, "tool_results": [], "claimable": [], '
        '"forbidden": [], "self_history": [], "signals_present": ["diary"], '
        '"signals_absent": [], "turn_id": "abc", "envelope_chars_final": 215}'
    )
    assert eb.render_envelope_for_prompt(env) == (
        "[EVIDENCE ENVELOPE — TURN abc]\nSignals present:\n  - diary\n[END ENVELOPE]"
    )
    monkeypatch.setenv(FLAG, "1")
    assert eb.build_envelope(**data) == env
    monkeypatch.setenv("MAEZ_EVIDENCE_ENVELOPE_DISABLED", "1")
    assert eb.build_envelope(**data, self_events=[None], apertures=[None]) is None


def test_ordered_pairs_preserve_ids_intervals_deltas_and_clock_disagreement(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    events = [
        SelfEvent("skill_attempt", 5, "2026-07-01T20:00:04-05:00"),
        dict(kind="skill_attempt", id=6, at="2026-07-02T01:00:00.125Z", name="PRIVATE"),
        dict(
            kind="tool_receipt",
            execution_root_id="r-1",
            started_at="2026-07-02T01:00:02Z",
            ended_at="2026-07-02T01:00:05Z",
            stdout_excerpt="PRIVATE",
        ),
    ]
    builder = eb.BoundedEnvelopeBuilder()
    env = builder.build(**EMPTY, self_events=[*events, events[0]])
    validate_envelope(env)
    prompt = eb.render_envelope_for_prompt(env)
    assert prompt == eb.render_envelope_for_prompt(
        eb.build_envelope(**EMPTY, self_events=reversed(events))
    )
    assert "PRIVATE" not in json.dumps(env)
    assert "skill_attempt #6" in prompt and "skill_attempt #5" in prompt
    assert "tool_receipt #r-1" in prompt
    assert "2026-07-02T01:00:05+00:00" in prompt and "CONTAINS" in prompt
    assert "seq#1 < seq#2" in prompt and prompt.count("seq#1 < seq#3") == 1
    line = next(line for line in prompt.splitlines() if "seq#1 < seq#3" in line)
    assert "2026-07-02T01:00:00.125000+00:00" in line and "2026-07-02T01:00:04+00:00" in line
    assert "PRECEDES" in line and "Δt=3.875s" in line and "journal_precedes=false" in line
    assert not env["self_history"] and not env["claimable"]


def test_ties_single_event_and_conflicting_witnesses(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    event = SelfEvent("skill_attempt", 7, 10)
    single = eb.build_envelope(**EMPTY, self_events=[event])
    assert "skill_attempt #7" in eb.render_envelope_for_prompt(single)
    tied = eb.build_envelope(**EMPTY, self_events=[event, SelfEvent("skill_attempt", 8, 10)])
    prompt = eb.render_envelope_for_prompt(tied)
    assert "CONCURRENT" in prompt and "PRECEDES" not in prompt
    with pytest.raises(ValueError, match="conflicting"):
        eb.build_envelope(**EMPTY, self_events=[event, SelfEvent("skill_attempt", 7, 11)])


def test_aperture_only_preserves_scope_and_denominator(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    env = eb.build_envelope(
        **EMPTY,
        apertures=[
            ApertureCoverage(1, 40, 0, "lifetime"),
            ApertureCoverage(3, 3),
            ApertureCoverage(0, 0, 0),
        ],
    )
    validate_envelope(env)
    prompt = eb.render_envelope_for_prompt(env)
    assert "lifetime partial [1/40]" in prompt and "query exhaustive [3/3]" in prompt
    assert "query exhaustive [0/0]" in prompt
    assert "absence" not in prompt


def test_section_bounds_visible_in_prompt_and_telemetry(monkeypatch, caplog):
    monkeypatch.setenv(FLAG, "1")
    env = eb.build_envelope(
        **EMPTY,
        apertures=[ApertureCoverage(i, 15) for i in range(15)],
        turn_id="page",
    )
    assert "truncated" in eb.render_envelope_for_prompt(env)
    (record,) = [r for r in caplog.records if getattr(r, "section", None) == "aperture_coverage"]
    assert record.truncation_kind == "per_section_cap" and record.turn_id == "page"
    assert record.dropped_entries == 15 - len(env["aperture_coverage"])
    assert record.envelope_chars_before > record.envelope_chars_after


@pytest.mark.parametrize(
    ("limits", "cap"), [({}, 12_000), ({"token_cap": 150}, 600), ({"char_cap": 810}, 810)]
)
def test_budget_keeps_whole_facts_coverage_and_base_constraints(monkeypatch, limits, cap):
    monkeypatch.setenv(FLAG, "1")
    events = (SelfEvent("skill_attempt", i, i) for i in range(1, 1001))
    env = eb.build_envelope(
        **EMPTY,
        **limits,
        forbidden=[dict(topic="calendar")],
        self_events=events,
        apertures=[ApertureCoverage(2, 70)],
    )
    validate_envelope(env)
    assert (
        len(json.dumps(env, sort_keys=True, ensure_ascii=False))
        == env["envelope_chars_final"]
        <= cap
    )
    prompt = eb.render_envelope_for_prompt(env)
    assert len(prompt) <= cap
    assert "calendar" in prompt and "partial [2/70]" in prompt
    assert "PRECEDES" in prompt and "…" not in prompt
    assert "truncated" in prompt.lower()


def test_reply_verifier_forwards_exact_violations_and_abstains_on_bare_clocks(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setenv("MAEZ_OWNER_TIMEZONE", "UTC")
    events = [SelfEvent("skill_attempt", 7, 2), SelfEvent("skill_attempt", 8, 4)]
    records = [dict(kind=e.kind, id=e.id, at=e.at) for e in events]
    draft = "Attempt #8 at 00:00:02Z before attempt #7."
    expected = verify_draft_chronology(draft, events)
    assert [v.kind for v in expected] == ["timestamp", "order"]
    assert eb.verify_reply_chronology(draft, records) == expected
    bare = "Attempt #8 at 18:00:02"
    assert eb.verify_reply_chronology(bare, events) == ()
    zone = ZoneInfo("America/Chicago")
    expected = verify_draft_chronology(bare, events, draft_tz=zone)
    assert expected and eb.verify_reply_chronology(bare, events, owner_tz=zone) == expected
    assert not eb.verify_reply_chronology("Attempt #8 at 18:00:04", events, owner_tz=zone)


def test_enabled_builder_is_model_free_in_fresh_interpreter():
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            """
import sys
from pathlib import Path
from core.cognition import envelope_builder
from core.cognition.envelope_builder import build_envelope, verify_reply_chronology
assert Path(envelope_builder.__file__).resolve() == Path.cwd() / "core/cognition/envelope_builder.py"
events = [dict(kind="skill_attempt", id=i, at=i) for i in (1, 2)]
build_envelope(ledger_db_path=None, signals_present=[], signals_absent=[], tool_results=[],
               self_events=events)
assert verify_reply_chronology("attempt #2 before attempt #1", events)
assert {"torch", "cuda", "nvidia", "openai", "anthropic", "transformers",
        "llama_cpp"}.isdisjoint(name.split(".")[0] for name in sys.modules)
assert {"core.brain", "core.llm_client", "core.routing.llm_client"}.isdisjoint(sys.modules)
""",
        ],
        env={**os.environ, FLAG: "1"},
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
