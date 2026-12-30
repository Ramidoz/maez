"""Native snapshot fixtures. No live ledgers or Workshop execution."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from core.plastic.belief_ledger import BeliefLedger, digest
from core.plastic.meaning_ledger import CorrectionEvent, MeaningLedger, TargetRef


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class NativeOutcomes(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "plastic").mkdir()

    def read(self, cutoff="2099-01-01T00:00:00Z"):
        from core.plastic.memory_experiment_reader import MemoryExperimentReader

        return MemoryExperimentReader(self.root).read(knowledge_cutoff_utc=cutoff)

    def test_only_authenticated_corrections_and_verified_claims(self):
        for speaker in ("owner", "other"):
            ledger = MeaningLedger(
                db_path=self.root / "plastic/meaning_ledger.db", speaker_id=speaker
            )
            ledger.record_correction(
                CorrectionEvent(
                    "id-" + speaker,
                    speaker,
                    "standing",
                    "the project",
                    "confirm",
                    binds=TargetRef("memory", "mem-id"),
                ),
                owner_authenticated=True,
            )
        belief = BeliefLedger(db_path=self.root / "plastic/belief_ledger.db")
        cid = belief.record_claim("voltage", "high", domain="verifiable_world", source_kind="peer")
        self.assertTrue(
            belief.record_verification(
                cid, verdict="refuted", verifier_kind="empirical_sensor", evidence_ref="meter-id"
            )
        )
        rows = self.read().witnessed_outcomes
        self.assertEqual(
            [r.source_kind for r in rows],
            ["meaning_ledger_correction", "belief_ledger_verification"],
        )
        self.assertEqual(rows[0].target_ref, "mem-id")
        self.assertEqual(rows[1].claim_id, str(cid))
        self.assertIn("meter-id", rows[1].root_ancestry)
        self.assertFalse(self.read("2000-01-01T00:00:00Z").witnessed_outcomes)

    def test_subjective_excluded_and_tool_exit_required(self):
        with closing(sqlite3.connect(self.root / "subjective_duration.db")) as db, db:
            db.execute(
                "CREATE TABLE subjective_duration_salience_events(ts_utc TEXT, salience_event_kind TEXT)"
            )
            db.execute(
                "INSERT INTO subjective_duration_salience_events VALUES('2001-01-01T00:00:00Z','owner_contact')"
            )
        receipt = dict(
            schema_version="execution-receipt-v1",
            execution_root_id="f" * 32,
            provenance_class="ordinary_life",
            action="workshop_exec",
            authority_decision="permitted",
            execution_started=True,
            execution_completed=True,
            result_status="success",
            duration_ms=1000,
            started_at=1,
            ended_at=2,
            returncode=0,
        )
        (self.root / "execution_receipts.jsonl").write_text(
            canonical(receipt)
            + "\n"
            + canonical(dict(receipt, execution_root_id="a" * 32, returncode=None))
            + "\n"
        )
        snapshot = self.read()
        self.assertEqual(snapshot.attributed_excluded, 1)
        self.assertEqual(len(snapshot.witnessed_outcomes), 1)
        self.assertIn("f" * 32, snapshot.witnessed_outcomes[0].root_ancestry)
        self.assertEqual(self.read("2000-01-01T00:00:00Z").attributed_excluded, 0)

    def test_workshop_evidence_and_tampered_receipt(self):
        for apprentice in (True, False):
            directory = self.root / (".workshop_apprentices" if apprentice else ".workshop_skills")
            directory.mkdir()
            candidate = dict(name="double", source="x", cases=[dict(input=1, expected=2)])
            report = dict(
                name="double",
                version=1,
                web_tainted=True,
                source_sha256=digest("x"),
                candidate_sha256=digest(canonical(candidate)),
                passed=1,
                failed=0,
                skipped=0,
            )
            witness = dict(
                ok=True,
                substrate="workshop_bwrap",
                status="matched",
                returncode=0,
                timed_out=False,
                truncated=False,
                stderr_sha256=digest(""),
                input_sha256=digest("1"),
                expected_sha256=digest("2"),
                stdout_sha256=digest("2\n"),
            )
            evidence = (
                dict(web_tainted=True, state_digest=digest("state"), stages=[witness])
                if apprentice
                else [witness]
            )
            columns = [canonical(x) for x in (candidate, report, evidence)]
            with closing(sqlite3.connect(directory / "ordinary_life.sqlite3")) as db, db:
                db.execute(
                    "CREATE TABLE attempts(id,root,at,name,version,candidate,summary,witnesses,receipt)"
                )
                db.execute(
                    "INSERT INTO attempts VALUES(1,?,3,'double',1,?,?,?,?)",
                    (directory.name, *columns, digest(canonical(columns))),
                )
        rows = self.read().witnessed_outcomes
        self.assertEqual(
            {r.source_kind for r in rows}, {"workshop_apprentice_attempt", "workshop_skill_attempt"}
        )
        self.assertTrue(
            all(r.skill_name == "double" and "tainted" in r.trust_and_taint for r in rows)
        )
        priors = self.read().eligible_records
        self.assertEqual({r.skill_name for r in priors}, {"double"})
        self.assertTrue(all(not r.promoted_biography for r in priors))
        with (
            closing(
                sqlite3.connect(self.root / ".workshop_apprentices/ordinary_life.sqlite3")
            ) as db,
            db,
        ):
            db.execute("UPDATE attempts SET receipt='malformed'")
        snapshot = self.read()
        self.assertEqual(len(snapshot.witnessed_outcomes), 1)
        self.assertTrue(any("apprentice" in s.source_name for s in snapshot.unavailable_sources))

    def test_claim_and_attempt_priors_have_no_future_verdict(self):
        ledger = BeliefLedger(db_path=self.root / "plastic/belief_ledger.db")
        cid = ledger.record_claim(
            "weather",
            "rain",
            domain="verifiable_world",
            source_kind="external_web",
            source_ref="source-id",
            source_memory_id="memory-id",
        )
        before = self.read().eligible_records
        self.assertEqual(len(before), 1)
        self.assertIn("source-id", before[0].root_ancestry)
        self.assertIn("external", before[0].trust_and_taint)
        self.assertEqual(before[0].claim_id, str(cid))
        self.assertTrue(
            ledger.record_verification(
                cid, verdict="confirmed", verifier_kind="external_check", evidence_ref="external-id"
            )
        )
        after = self.read().eligible_records
        self.assertEqual(before[0].content_sha256, after[0].content_sha256)
        self.assertEqual(before[0].occurrence_hash, after[0].occurrence_hash)

    def test_native_read_settlement_needs_ordinary_forecast(self):
        from time import time

        ledger = BeliefLedger(db_path=self.root / "plastic/belief_ledger.db")
        for provenance in ("ordinary_life", "test"):
            root = digest(provenance)[:32]
            choice = ledger.read_choice((digest("target"),))
            seq = ledger._seal_read(root, digest("fingerprint"), choice, provenance)
            receipt = dict(
                execution_root_id=root,
                provenance_class=provenance,
                started_at=time(),
                ended_at=time(),
                duration_ms=0,
                execution_fingerprint=digest("fingerprint"),
            )
            self.assertTrue(ledger._settle_read(seq, receipt, "missing"))
        rows = self.read().witnessed_outcomes
        self.assertEqual([row.source_kind for row in rows], ["read_experience_receipt"])
        self.assertIn(digest("ordinary_life")[:32], rows[0].root_ancestry)

    def test_refuted_belief_standing_at_cutoff(self):
        from unittest.mock import patch

        ledger = BeliefLedger(db_path=self.root / "plastic/belief_ledger.db")
        with patch("core.plastic.belief_ledger.time.time", return_value=1):
            cid = ledger.record_claim(
                "distance",
                "one",
                domain="verifiable_world",
                source_kind="peer",
                source_ref="report-1",
            )
        with patch("core.plastic.belief_ledger.time.time", return_value=3):
            self.assertTrue(
                ledger.record_verification(
                    cid,
                    verdict="refuted",
                    verifier_kind="empirical_sensor",
                    evidence_ref="receipt-1",
                )
            )
        (prior,) = self.read("1970-01-01T00:00:02Z").eligible_records
        self.assertEqual(prior.revision_standing_at_cutoff, "active")
        (after,) = self.read("1970-01-01T00:00:03Z").eligible_records
        self.assertEqual(after.revision_standing_at_cutoff, "refuted")
        self.assertEqual(prior.content_sha256, after.content_sha256)

    def test_mixed_scope_execution_log_and_torn_suffix(self):
        receipt = dict(
            schema_version="execution-receipt-v1",
            execution_root_id="c" * 32,
            provenance_class="ordinary_life",
            action="workshop_exec",
            authority_decision="permitted",
            execution_started=True,
            execution_completed=True,
            result_status="success",
            duration_ms=1000,
            started_at=1,
            ended_at=2,
            returncode=0,
        )
        logs = self.root / "logs"
        logs.mkdir()
        path = logs / "execution_receipts.jsonl"
        path.write_text(
            canonical(receipt)
            + "\n"
            + canonical(dict(receipt, execution_root_id="d" * 32, bond_scope="other"))
            + "\n"
        )
        rows = self.read().witnessed_outcomes
        self.assertEqual([r.outcome_id for r in rows], ["c" * 32])
        with path.open("a") as journal:
            journal.write('{"torn":')
        manifest = self.read()
        self.assertFalse(manifest.witnessed_outcomes)
        self.assertTrue(
            any(
                s.source_name == path.name and s.reason == "verification_failed"
                for s in manifest.unavailable_sources
            )
        )

    def test_belief_native_writer_refusals_also_bind_snapshot(self):
        path = self.root / "plastic/belief_ledger.db"
        ledger = BeliefLedger(db_path=path)
        cid = ledger.record_claim(
            "state", "high", domain="verifiable_world", source_kind="peer", source_ref="prior"
        )
        self.assertTrue(
            ledger.record_verification(
                cid, verdict="confirmed", verifier_kind="empirical_sensor", evidence_ref="receipt"
            )
        )
        with closing(sqlite3.connect(path)) as db, db:
            for (trigger,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            ).fetchall():
                db.execute(f'DROP TRIGGER "{trigger}"')
            db.execute(
                """UPDATE belief_events SET payload=json_set(payload,'$.domain','self_observation',
                         '$.source_kind','maez_reflection') WHERE seq=?""",
                (cid,),
            )
        self.assertFalse(self.read().witnessed_outcomes)
