"""Phase 0 ingestion of a real, isolated writer's verified ledger."""

import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from core.ledger import migrate, writer


def _ledger(root):
    db = Path(root) / "ledger.db"
    with patch.dict(os.environ, MAEZ_LEDGER_WRITES="1", MAEZ_TEST_MODE="1"):
        migrate.run(str(db))
        with closing(writer.LedgerWriter(str(db))) as sink:

            def message(text, privacy="public", **kwargs):
                return sink.write_turn(
                    "user_message",
                    text,
                    surface="test",
                    privacy_access=privacy,
                    taint_labels=["owner_utterance"],
                    **kwargs,
                )

            owner_id = message("first", submitted_at=1, submission_id="test-1")
            message("sealed", privacy="sealed_adjacent")
            message("another bond", tenant_id="other")
            message("later", submitted_at=4102444800)
    return db, owner_id


def _read(root, cutoff="2090-01-01T00:00:00Z"):
    from core.plastic.memory_experiment_reader import MemoryExperimentReader

    return MemoryExperimentReader(root).read(knowledge_cutoff_utc=cutoff)


def test_verified_ledger_filters_both_clocks_scope_and_privacy_without_wal_writes():
    with tempfile.TemporaryDirectory() as root:
        db, owner_id = _ledger(root)
        before = {p.name: p.read_bytes() for p in db.parent.iterdir()}
        manifest = _read(root)
        assert manifest.committed_high_water == 4
        (record,) = manifest.eligible_records
        assert record.source_id == owner_id
        assert record.root_ancestry == (owner_id,)
        assert not record.promoted_biography
        assert datetime.fromisoformat(record.occurred_at_utc) == datetime.fromtimestamp(
            1, timezone.utc
        )
        assert "owner_utterance" in record.trust_and_taint
        assert not _read(root, "2000-01-01T00:00:00Z").eligible_records
        assert before == {p.name: p.read_bytes() for p in db.parent.iterdir()}


def test_ledger_binds_unchained_metadata_and_refuses_broken_chain():
    with tempfile.TemporaryDirectory() as root:
        db, owner_id = _ledger(root)
        digest = _read(root).input_manifest_digest
        with closing(sqlite3.connect(db)) as connection:
            connection.execute("DROP TRIGGER turns_no_update")
            connection.execute(
                "UPDATE turns SET submission_id='changed' WHERE turn_id=?", (owner_id,)
            )
            connection.commit()
        assert digest != _read(root).input_manifest_digest
        with closing(sqlite3.connect(db)) as connection:
            connection.execute("UPDATE turns SET raw_text='forged' WHERE turn_id=?", (owner_id,))
            connection.commit()
        manifest = _read(root)
        assert not manifest.eligible_records
        assert any(s.reason == "chain_verification_failed" for s in manifest.unavailable_sources)


def test_ledger_correction_retains_shared_ancestry_and_rejects_cross_bond_target():
    with tempfile.TemporaryDirectory() as root:
        db, owner_id = _ledger(root)
        with closing(sqlite3.connect(db)) as connection:
            (other,) = connection.execute(
                "SELECT turn_id FROM turns WHERE tenant_id='other'"
            ).fetchone()
        with patch.dict(os.environ, MAEZ_LEDGER_WRITES="1", MAEZ_TEST_MODE="1"):
            with closing(writer.LedgerWriter(str(db))) as sink:

                def correct(target):
                    return sink.write_turn(
                        "user_message",
                        "revision",
                        surface="test",
                        privacy_access="public",
                        taint_labels=["owner_utterance"],
                        correction_of=target,
                    )

                correction_id = correct(owner_id)
                correct(other)

        manifest = _read(root)
        first, second = manifest.eligible_records
        assert first.source_id == owner_id
        assert set(second.root_ancestry) == {owner_id, correction_id}
        assert any(s.reason == "missing_ancestry" for s in manifest.unavailable_sources)
