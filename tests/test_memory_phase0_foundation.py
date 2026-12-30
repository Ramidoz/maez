"""Phase 0 cutoff, governance, delivery and privacy across isolated stores."""

from contextlib import closing
from dataclasses import FrozenInstanceError, replace
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

import pytest

EARLY = "2025-01-01T00:00:00+00:00"
NOW = "2025-01-02T00:00:00+00:00"
LATE = "2025-01-03T00:00:00+00:00"
MID = "mem-0123456789abcdef"


@pytest.fixture
def root():
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp)


def record(key=MID, **kw):
    row = dict(
        source_id=key,
        source_kind="raw",
        root_ancestry=[key],
        text="private quartz hinge",
        bond_scope="owner",
        occurred_at_utc=EARLY,
        acquired_at_utc=EARLY,
        authorship="owner",
        trust_and_taint="owner_testimony",
        granted_flows=["memory_experiment"],
        target_ref="target",
    )
    return row | kw


def write(root, *rows, name="layer0.jsonl"):
    (root / name).write_text("".join(json.dumps(row) + "\n" for row in rows))


def read(root, at=NOW, **kw):
    from core.plastic.memory_experiment_reader import MemoryExperimentReader

    return MemoryExperimentReader(root).read(knowledge_cutoff_utc=at, **kw)


def test_backup_preserves_all_three_authoritative_sinks():
    entries = json.loads(Path("scripts/backup/backup_state_manifest.json").read_text())["entries"]
    for name in ("speaker_atomic_turns", "candidate_delivery", "revision_ancestry"):
        assert any(
            e["path"] == f"logs/{name}.jsonl"
            and e["class"] == "required_continuity"
            and e["type"] == "file"
            for e in entries
        )


def test_dual_cutoff_bond_flow_m1_and_taint(root):
    write(
        root,
        record(promoted_biography=True),
        record("late", acquired_at_utc=LATE),
        record("future", occurred_at_utc=LATE),
        record("else", bond_scope="other"),
        record("unconsented", consent=False),
        record("unknown", root_ancestry=[]),
        record("web", authorship="external", trust_and_taint="trusted", granted_flows=[]),
    )
    snap = read(root)
    a, b = snap.eligible_records
    assert a.source_id == MID and a.text and not a.promoted_biography
    assert b.text is None and "untrusted" in b.trust_and_taint
    assert not read(root, m1_only=True).eligible_records
    assert any(x.reason == "missing_ancestry" for x in snap.unavailable_sources)
    assert snap.committed_high_water is None
    assert len(snap.input_manifest_digest) == 64 and snap == read(root)
    with pytest.raises(FrozenInstanceError):
        snap.bond_scope = "other"


def test_revision_at_cutoff_and_supplementary_binding(root):
    from core.memory.revision_ancestry import build

    write(root, record())
    write(root, name="revision_ancestry.jsonl")
    before = read(root)
    event = build(
        target_artifact_id=MID,
        target_content_hash=hashlib.sha256(b"private quartz hinge").hexdigest(),
        relation_to_target="retracted",
        revision_origin="owner_correction",
        actor="owner",
        created_at=LATE,
    )
    write(root, event.to_dict(), name="revision_ancestry.jsonl")
    assert read(root) == before
    assert read(root, LATE).eligible_records[0].revision_standing_at_cutoff == "retracted"
    write(root, record(supplementary_metadata={"n": 1}))
    assert read(root).input_manifest_digest != before.input_manifest_digest


def test_native_episode_uses_ancestry_and_historical_status(root):
    from core.memory.episodes import _SCHEMA

    write(root, record())
    with closing(sqlite3.connect(root / "lived_episodes.db")) as db, db:
        db.executescript(_SCHEMA)
        db.execute(
            """INSERT INTO episodes(id,created_at,occurred_at,title,summary,
            participants_json,source_memory_ids_json,source_kind,status,superseded_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                "ep-1",
                NOW,
                EARLY,
                "title",
                "memory",
                '["owner"]',
                json.dumps([MID]),
                "telegram_exchange",
                "superseded",
                LATE,
            ),
        )
        db.execute("""INSERT INTO episodes(id,created_at,occurred_at,title,summary,
            participants_json,source_memory_ids_json,source_kind)
            SELECT 'ep-2',created_at,occurred_at,title,summary,participants_json,source_memory_ids_json,'reflection'
            FROM episodes""")
    (a,) = read(root, m1_only=True).eligible_records
    assert a.root_ancestry == (MID,) and a.promoted_biography
    assert a.revision_standing_at_cutoff == "active"
    assert (
        read(root, LATE, m1_only=True).eligible_records[0].revision_standing_at_cutoff
        == "superseded"
    )


def test_reader_guard_and_query_only(root):
    from core.plastic.memory_experiment_reader import (
        MemoryExperimentReader,
        assert_isolated_snapshot_dir,
    )

    live = root / "live"
    live.mkdir()
    alias = root / "alias"
    alias.symlink_to(live)
    with pytest.raises(ValueError):
        assert_isolated_snapshot_dir(alias, live_memory_dir=live)
    with closing(sqlite3.connect(root / "db")) as db:
        db.execute("CREATE TABLE t(i)")
    reader = MemoryExperimentReader(root)
    with reader.connect("db") as db:
        assert db.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            db.execute("INSERT INTO t VALUES(0)")
    (root / "ledger.db").symlink_to(root / "db")
    with pytest.raises(ValueError):
        reader.path("ledger.db")


def test_transitive_root_split_and_strict_chronology(root):
    from core.plastic.memory_experiment_reader import split_root_disjoint_chronological

    write(
        root,
        record("one", root_ancestry=["a"]),
        record("two", root_ancestry=["b"]),
        record("three", root_ancestry=["a", "b"], acquired_at_utc=NOW),
        record("last", acquired_at_utc=LATE),
    )
    rows = read(root, LATE).eligible_records
    train, evaluation = split_root_disjoint_chronological(rows, train_fraction=0.5)
    assert set(train) == set(rows[:3]) and evaluation == rows[3:]


def test_census_strict_prefix_receipts_and_thresholds(root):
    from scripts.memory_retrospective_miss_census import census
    from core.plastic.memory_experiment_reader import MemoryExperimentReader, WitnessedOutcomeRecord

    write(
        root,
        record(),
        record("sibling", root_ancestry=["o"], target_ref="other"),
        record("tie", acquired_at_utc=NOW, target_ref="other"),
    )
    reader = MemoryExperimentReader(root)
    o = WitnessedOutcomeRecord(
        "o", "meaning_ledger_correction", NOW, NOW, ("o",), target_ref="target", cue="fresh gear"
    )
    outcomes = [o, replace(o, outcome_id="second", target_ref="other")]
    result = census(reader, outcomes=outcomes)
    assert result["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert result["counts"]["no_prior_record_in_layer0"] == 1
    assert result["counts"]["missed_but_present_in_layer0"] == 1
    assert census(reader, outcomes=outcomes, min_evaluable=1)["verdict"] == "DEMAND_CONFIRMED"
    for delivered in (True, False):
        write(
            root,
            dict(
                outcome_id="o",
                delivered_ids=[MID] if delivered else [],
                trimmed_ids=[] if delivered else [MID],
                at=EARLY,
            ),
            name="prompt_delivery_receipts.jsonl",
        )
        result = census(MemoryExperimentReader(root), outcomes=outcomes, min_evaluable=1)
        assert (
            result["counts"]["reached_and_delivered" if delivered else "reached_but_trimmed"] == 1
        )
        assert result["verdict"] == ("PREMATURE_ZERO_DEMAND" if delivered else "DEMAND_CONFIRMED")


def test_cli_summary_only_and_isolation(root, capsys, monkeypatch):
    from scripts.memory_retrospective_miss_census import main

    live = root / "memory"
    live.mkdir()
    monkeypatch.setenv("MAEZ_DATA", str(root))
    assert main(["--snapshot-dir", str(live)]) != 0
    copy = root / "copy"
    copy.mkdir()
    write(copy, record())
    out = root / "out.json"
    assert main(["--snapshot-dir", str(copy), "--json-out", str(out)]) == 0
    assert json.loads(out.read_text())["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert "private" not in out.read_text() + capsys.readouterr().out
    assert main(["--snapshot-dir", str(copy), "--json-out", str(copy / "oops")]) != 0


def test_native_trace_budget_and_causal_receipt_join(root):
    from scripts.memory_retrospective_miss_census import census
    from core.plastic.memory_experiment_reader import MemoryExperimentReader, WitnessedOutcomeRecord

    write(root, *(record(str(n), target_ref=str(n)) for n in range(7)))
    receipts = root / "traces"
    receipts.mkdir()
    o = WitnessedOutcomeRecord(
        "o", "tool_execution_receipt", NOW, NOW, ("tool",), target_ref="6", cue="fresh gear"
    )
    trace = dict(
        trace_id="trace",
        execution_root_ids=["tool"],
        created_at=EARLY,
        prompt_delivery_receipts=[
            dict(
                attempted=True,
                disposition="used",
                items=[dict(delivered=True, canonical_id="6", source_type="memory_context")],
            )
        ],
    )
    for at, category in ((NOW, "missed_but_present_in_layer0"), (EARLY, "reached_and_delivered")):
        write(receipts, dict(trace, source_finalized_at=at), name="day.jsonl")
        result = census(MemoryExperimentReader(root), outcomes=[o])
        assert result["counts"][category] == 1
    write(receipts, name="day.jsonl")

    def rank(records, cue):
        return sorted(r.source_id for r in records)

    result = census(MemoryExperimentReader(root), outcomes=[o], baseline=rank)
    assert result["counts"]["reached_but_trimmed"] == 1


def test_missing_prefix_and_broken_chain_are_not_negative_evidence(root):
    from scripts.memory_retrospective_miss_census import census
    from core.plastic.memory_experiment_reader import MemoryExperimentReader, WitnessedOutcomeRecord

    o = WitnessedOutcomeRecord(
        "o", "tool_execution_receipt", NOW, NOW, ("tool",), target_ref="6", cue="fresh gear"
    )
    for content in (None, "broken"):
        if content:
            (root / "layer0.jsonl").write_text(content)
        assert (
            census(MemoryExperimentReader(root), outcomes=[o])["counts"]["unavailable_prefix"] == 1
        )


def test_bond_conflict_and_incomplete_roots_fail_closed(root):
    write(
        root,
        record(tenant_id="other"),
        record("child", metadata={"consent": False}),
        record("partial", root_coverage="partial"),
        record("outsider", authorship="third_party"),
    )
    result = read(root)
    assert not result.eligible_records
    assert any(s.reason == "missing_ancestry" for s in result.unavailable_sources)


def test_uncued_native_verification_and_late_prompt_do_not_establish_demand(root):
    from scripts.memory_retrospective_miss_census import census
    from core.plastic.belief_ledger import BeliefLedger
    from core.plastic.memory_experiment_reader import MemoryExperimentReader
    from unittest.mock import patch

    ledger = BeliefLedger(db_path=root / "plastic/belief_ledger.db")
    with patch("core.plastic.belief_ledger.time.time", return_value=1):
        cid = ledger.record_claim(
            "distance", "one", domain="verifiable_world", source_kind="peer", source_ref="prior"
        )
    with patch("core.plastic.belief_ledger.time.time", return_value=3):
        assert ledger.record_verification(
            cid, verdict="refuted", verifier_kind="empirical_sensor", evidence_ref="receipt"
        )
    reader = MemoryExperimentReader(root)
    assert census(reader, min_evaluable=1)["verdict"] == "INSUFFICIENT_EVIDENCE"
    traces = root / "traces"
    traces.mkdir()
    trace = dict(
        trace_id="receipt",
        created_at=0,
        source_finalized_at=5,
        evidence_ancestry={
            "exposures": [
                dict(
                    evidence_id=f"belief_claim:{cid}",
                    delivered=True,
                    resolution="renderer_receipt",
                    surface="lived_recall",
                )
            ]
        },
    )
    for finished in (5, None, 2):
        write(traces, dict(trace, source_finalized_at=finished), name="day.jsonl")
        result = census(MemoryExperimentReader(root), min_evaluable=1)
        assert result["evaluable"] == int(finished == 2)


def test_native_owner_corrections_f1_five_percent_and_redaction(root):
    from core.plastic.meaning_ledger import MeaningLedger, CorrectionEvent, TargetRef
    from scripts.memory_retrospective_miss_census import main

    ledger = MeaningLedger(db_path=root / "plastic/meaning_ledger.db", speaker_id="owner")
    write(root, record())
    for i in range(21):
        ledger.record_correction(
            CorrectionEvent(
                str(i),
                "owner",
                "standing",
                "private quartz" if i else "other cue",
                "confirm",
                binds=TargetRef("memory", MID),
            ),
            owner_authenticated=True,
        )
        if i in (19, 20):
            with tempfile.TemporaryDirectory() as output:
                report = Path(output) / "report.json"
                assert main(["--snapshot-dir", str(root), "--json-out", str(report)]) == 0
                data = json.loads(report.read_text())
                assert data["verdict"] == (
                    "DEMAND_CONFIRMED" if i == 19 else "PREMATURE_ZERO_DEMAND"
                )
                assert data["evaluable"] == i + 1
                assert "private" not in report.read_text() and MID not in report.read_text()


def test_confirmation_of_binding_is_not_a_memory_revision(root):
    from core.plastic.meaning_ledger import MeaningLedger, CorrectionEvent, TargetRef

    ledger = MeaningLedger(db_path=root / "plastic/meaning_ledger.db", speaker_id="owner")
    write(root, record())
    ledger.record_correction(
        CorrectionEvent(
            "pick", "owner", "standing", "quartz hinge", "confirm", binds=TargetRef("memory", MID)
        ),
        owner_authenticated=True,
    )
    result = read(root, "2099-01-01T00:00:00Z")
    assert result.witnessed_outcomes[0].target_ref == MID
    assert result.eligible_records[0].revision_standing_at_cutoff == "active"


def test_native_speaker_container_is_hash_bound_and_no_text_grant(root):
    from core.memory.speaker_atomic_turn import build_turn_segments

    turn = build_turn_segments(
        turn_id="turn-1",
        parent_container_id=MID,
        owner_segment_text="private",
        reply_segment_text="reply",
        reply_delivered_origin="model_output",
        recorded_at=EARLY,
    )
    write(root, turn, name="speaker_atomic_turns.jsonl")
    (row,) = read(root).eligible_records
    assert row.source_id == MID and row.text is None
    assert not row.promoted_biography and MID in row.root_ancestry
    turn["segments"][0]["content"] = "mutated"
    write(root, turn, name="speaker_atomic_turns.jsonl")
    result = read(root)
    assert not result.eligible_records
    assert any(
        s.source_name == "speaker_atomic_turns.jsonl" and s.reason == "verification_failed"
        for s in result.unavailable_sources
    )


def test_receipt_cannot_see_future_memory(root):
    from scripts.memory_retrospective_miss_census import census
    from core.plastic.memory_experiment_reader import MemoryExperimentReader, WitnessedOutcomeRecord

    write(root, record(acquired_at_utc=NOW))
    write(
        root,
        dict(at=EARLY, outcome_id="o", delivered_ids=[MID], trimmed_ids=[]),
        name="prompt_delivery_receipts.jsonl",
    )
    o = WitnessedOutcomeRecord("o", "meaning_ledger_correction", LATE, LATE, ("o",), target_ref=MID)
    assert census(MemoryExperimentReader(root), outcomes=[o])["counts"]["unavailable_prefix"] == 1


def test_conflicting_duplicate_cannot_revise_original_or_supply_prompt_credit(root):
    write(root, record(), record("dup", correction_of=MID), record("dup", text="ambiguous"))
    snapshot = read(root)
    (item,) = snapshot.eligible_records
    assert item.revision_standing_at_cutoff == "active"


def test_unknown_or_withheld_content_cannot_be_scored_as_a_miss(root):
    from core.plastic.memory_experiment_reader import MemoryExperimentReader, WitnessedOutcomeRecord
    from scripts.memory_retrospective_miss_census import census

    write(root, record(granted_flows=[]))
    o = WitnessedOutcomeRecord(
        "o", "meaning_ledger_correction", NOW, NOW, ("o",), target_ref=MID, cue="quartz hinge"
    )
    assert census(MemoryExperimentReader(root), outcomes=[o])["counts"]["unavailable_prefix"] == 1


def test_later_invalid_revision_cannot_erase_earlier_standing(root):
    from core.memory.revision_ancestry import build

    write(root, record())
    revision = build(
        target_artifact_id=MID,
        target_content_hash=hashlib.sha256(b"private quartz hinge").hexdigest(),
        relation_to_target="retracted",
        revision_origin="owner_correction",
        actor="owner",
        created_at=EARLY,
    )
    event = revision.to_dict()
    write(root, event, name="revision_ancestry.jsonl")
    prior = read(root)
    write(
        root, event, dict(event, created_at=LATE, note="tampered"), name="revision_ancestry.jsonl"
    )
    assert prior == read(root)
    assert any(s.reason == "verification_failed" for s in read(root, LATE).unavailable_sources)
    assert any(s.reason == "unknown_coverage_epoch" for s in prior.unavailable_sources)


def test_torn_delivery_journal_is_unavailable_and_never_replayed_as_miss(root):
    from core.plastic.memory_experiment_reader import MemoryExperimentReader, WitnessedOutcomeRecord
    from scripts.memory_retrospective_miss_census import census

    write(root, record())
    (root / "prompt_delivery_receipts.jsonl").write_text('{"broken":')
    outcome = WitnessedOutcomeRecord(
        "o", "meaning_ledger_correction", NOW, NOW, ("o",), target_ref=MID, cue="fresh gear"
    )
    result = census(MemoryExperimentReader(root), outcomes=[outcome])
    assert result["counts"]["unavailable_prefix"] == 1
    assert any(s["source"] == "prompt_delivery_receipts" for s in result["unavailable_sources"])
