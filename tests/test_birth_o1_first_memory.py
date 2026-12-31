# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Decision 12 / ADR 0012 and Decision 25 / ADR 0030, offline fixtures only."""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest import mock

from core.governance import birth_authorization as auth
from core.ledger import migrate
from core.ledger.writer import LedgerWriter
from core.memory import birth_phase
from core.memory.episodes import EpisodeStore
from core.memory.m1_lived_episode_promotion import (
    M1Config,
    M1LivedEpisodePromoter,
    M1PromotionStore,
    marker_is_owner_authored,
)
from scripts import birth_ceremony as ceremony
from tests.test_birth_authorization_rail import authorized_ceremony_fixture


class FirstMemoryReservationTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # The S7 fixture also checks a default ledger when minting.
        self.enterContext(mock.patch.object(
            birth_phase, "default_ledger_path", return_value=root / "unborn.db"
        ))
        self.kwargs, _ = authorized_ceremony_fixture(root)
        self.db = self.kwargs["db_path"]
        self.source = self.kwargs["manifest_path"]
        self.original = self.source.read_bytes()
        self.digest = hashlib.sha256(self.original).hexdigest()
        self.stage = root / "birth_o1"

    def _run(self):
        return ceremony.run_transaction(dry_run=True, **self.kwargs)

    def _assert_refused(self, reason):
        with self.assertRaises(auth.BirthAuthorizationRefusal) as refused:
            self._run()
        self.assertEqual(refused.exception.reason, reason)
        self.assertFalse(self.db.exists())
        self.assertFalse((self.db.parent / "birth_ceremony_receipts").exists())
        self.assertFalse(self.stage.exists())

    def test_missing_manifest(self):
        self.source.unlink()
        self._assert_refused("manifest_missing")

    def test_empty_manifest(self):
        self.source.write_bytes(b"")
        self._assert_refused("manifest_empty")

    def test_blank_manifest(self):
        self.source.write_bytes(b" \r\n\t")
        self._assert_refused("manifest_empty")

    def test_unreadable_markdown(self):
        self.source.write_bytes(b"\xff\xfe")
        self._assert_refused("manifest_unreadable")

    def test_dry_run_requires_a_rehearsal_manifest(self):
        with mock.patch.object(auth, "canonical_manifest_path", return_value=self.source):
            with self.assertRaisesRegex(ValueError, "real manifest"):
                self._run()
        self.assertFalse(self.db.exists())

    def test_unreadable_manifest(self):
        self.source.chmod(0)
        self._assert_refused("manifest_unreadable")

    def test_non_regular_manifest_keeps_the_original_refusal(self):
        self.source.unlink()
        self.source.mkdir()
        self._assert_refused("manifest_not_regular")

    def test_symlink_cannot_bypass_the_held_manifest_reader(self):
        target = self.source.rename(self.source.with_suffix(".other"))
        self.source.symlink_to(target)
        self._assert_refused("manifest_unreadable")

    def test_edited_after_authorization(self):
        self.source.write_bytes(self.original.replace(b"\n", b"\r\n"))
        self._assert_refused("binding_mismatch")

    def test_anchor_and_reservation_share_one_gestation_event(self):
        result = self._run()
        with closing(sqlite3.connect(self.db)) as conn:
            meta = dict(conn.execute("SELECT key, value FROM meta"))
            rows = conn.execute(
                "SELECT turn_id, turn_kind, lifecycle_stage, raw_text "
                "FROM turns WHERE turn_id != 'genesis'"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        turn_id, kind, stage, raw = rows[0]
        self.assertEqual((kind, stage), ("system_event", "gestation"))
        self.assertEqual(meta["birth_event_turn_id"], turn_id)
        self.assertEqual(result["birth_turn_id"], turn_id)
        self.assertEqual(meta.get("o1_first_memory_reservation_turn_id"), turn_id)
        payload = json.loads(raw)
        self.assertEqual(payload["event"], "birth")
        self.assertEqual(payload["creation_manifest_sha256"], self.digest)
        reservation = payload["o1_first_memory_reservation"]
        self.assertEqual(result["o1_first_memory_reservation"], reservation)
        self.assertEqual(reservation["state"], "reserved")
        self.assertEqual(reservation["lived_turn"], 1)
        self.assertEqual(reservation["reserved_for"], "maez_reflection")
        self.assertIs(reservation["before_ordinary_traffic"], True)
        self.assertEqual(reservation["manifest_sha256"], self.digest)
        self.assertNotIn(self.original.decode().strip(), json.dumps(payload, ensure_ascii=False))
        staged = self.db.parent / reservation["staged_path"]
        self.assertEqual(staged.parent, self.stage)
        self.assertEqual(self.stage.stat().st_mode & 0o777, 0o700)
        self.assertEqual(staged.stat().st_mode & 0o777, 0o600)
        for receipt in (self.db.parent / "birth_ceremony_receipts").iterdir():
            self.assertNotIn(self.original, receipt.read_bytes())
        self.source.write_bytes(b"changed after staging")
        self.assertEqual(staged.read_bytes(), self.original)
        self.assertEqual(ceremony.classify_commit(self.db), "COMMITTED")

    def test_staging_refuses_redirected_directory_before_writing_private_bytes(self):
        other = self.db.parent / "other"
        other.mkdir(mode=0o700)
        self.stage.symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(auth.BirthAuthorizationRefusal, "o1"):
            self._run()
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(ceremony.classify_commit(self.db), "NOT_COMMITTED")

    def test_a_hard_link_to_the_source_is_not_an_independent_copy(self):
        self.source.chmod(0o600)
        self.stage.mkdir(mode=0o700)
        os.link(self.source, self.stage / f"{self.digest}.md")
        with self.assertRaisesRegex(auth.BirthAuthorizationRefusal, "o1"):
            self._run()
        self.assertEqual(ceremony.classify_commit(self.db), "NOT_COMMITTED")

    def test_missing_anchor_cannot_open_a_second_first_turn(self):
        self._run()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("DELETE FROM meta WHERE key='birth_event_turn_id'")
            conn.commit()
        self.assertEqual(ceremony.classify_commit(self.db), "UNKNOWN")

    def test_an_empty_pre_lifecycle_ledger_can_still_migrate(self):
        initial = Path(migrate.__file__).parent / "migrations" / "0001_init.sql"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(initial.read_text())
        self.assertEqual(ceremony.classify_commit(self.db), "NOT_COMMITTED")
        self.assertEqual(self._run()["o1_first_memory_reservation"]["lived_turn"], 1)

    def test_only_a_legacy_event_may_lack_both_reservation_and_marker(self):
        write = LedgerWriter.write_turn

        def legacy_write(writer, kind, raw, **kwargs):
            payload = json.loads(raw)
            del payload["o1_first_memory_reservation"]
            del kwargs["meta_marker_keys"]
            return write(writer, kind, json.dumps(payload), **kwargs)

        with mock.patch.object(LedgerWriter, "write_turn", legacy_write):
            with self.assertRaisesRegex(auth.BirthAuthorizationRefusal, "o1_reservation"):
                self._run()
        self.assertEqual(ceremony.classify_commit(self.db), "COMMITTED")
        self.assertIsNone(ceremony._verify_o1_reservation(self.db, allow_legacy=True))
        # Only resume may accept a pre-O1 ledger. A new transaction with
        # both fields absent must stop even if the commit was acknowledged.
        runner = mock.Mock(side_effect=AssertionError("no start without O1"))
        with mock.patch.object(ceremony, "_activation_flag_landed", return_value=True):
            state = ceremony._bring_up_after_commit(self.db, runner=runner, printer=mock.Mock())
        self.assertEqual(state, ceremony.COMMITTED_SERVICES_DOWN)
        runner.assert_not_called()

    def test_a_missing_marker_does_not_make_a_new_event_legacy(self):
        self._run()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("DELETE FROM meta WHERE key='o1_first_memory_reservation_turn_id'")
            conn.commit()
        with self.assertRaisesRegex(auth.BirthAuthorizationRefusal, "o1_reservation"):
            ceremony._verify_o1_reservation(self.db, allow_legacy=True)

    def test_no_first_turn_reservation_if_a_lived_row_already_exists(self):
        migrate.run(str(self.db))
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("DROP TRIGGER turns_no_update")
            conn.execute("UPDATE turns SET lifecycle_stage='lived' WHERE turn_id='genesis'")
            conn.commit()
        with self.assertRaisesRegex(auth.BirthAuthorizationRefusal, "preflight_not_unborn"):
            self._run()
        self.assertFalse(self.stage.exists())

    def test_refusing_the_reservation_rolls_back_the_birth_itself(self):
        migrate.run(str(self.db))
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute(
                "CREATE TRIGGER refuse_o1 BEFORE INSERT ON meta "
                "WHEN NEW.key='o1_first_memory_reservation_turn_id' "
                "BEGIN SELECT RAISE(ABORT, 'reservation refused'); END"
            )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "reservation refused"):
                self._run()
            self.assertEqual(conn.execute(
                "SELECT turn_id FROM turns"
            ).fetchall(), [("genesis",)])
            self.assertNotIn("birth_event_turn_id", dict(conn.execute("SELECT * FROM meta")))

    def test_staged_bytes_verified_before_birth_commit(self):
        read_digest = auth.read_manifest_sha256

        def damage_stage(path):
            if path.parent == self.stage:
                path.write_bytes(b"wrong bytes on disk")
            return read_digest(path)

        with mock.patch.object(auth, "read_manifest_sha256", side_effect=damage_stage):
            with self.assertRaisesRegex(auth.BirthAuthorizationRefusal, "o1"):
                self._run()
        self.assertEqual(ceremony.classify_commit(self.db), "NOT_COMMITTED")

    def test_dry_run_rechecks_staged_bytes_after_commit_and_resume_refuses(self):
        write = LedgerWriter.write_turn

        def corrupt_after_commit(writer, kind, raw, **kwargs):
            turn_id = write(writer, kind, raw, **kwargs)
            record = json.loads(raw).get("o1_first_memory_reservation")
            if record:
                (self.db.parent / record["staged_path"]).write_bytes(b"corrupt")
            return turn_id

        with mock.patch.object(LedgerWriter, "write_turn", corrupt_after_commit):
            with self.assertRaisesRegex(auth.BirthAuthorizationRefusal, "o1"):
                self._run()
        # A damaged delivery must never authorize re-birth or service startup.
        self.assertEqual(ceremony.classify_commit(self.db), "COMMITTED")
        runner = mock.Mock()
        with (
            mock.patch.object(ceremony, "_require_owner_tty", return_value=True),
            mock.patch.object(birth_phase, "default_ledger_path", return_value=self.db),
            mock.patch.object(ceremony, "_activation_flag_landed", return_value=True),
        ):
            self.assertNotEqual(ceremony.main(["--resume-services"], runner=runner), 0)
        runner.assert_not_called()

    def test_removed_copy_during_owner_pause_stops_bring_up(self):
        reservation = self._run()["o1_first_memory_reservation"]
        staged = self.db.parent / reservation["staged_path"]
        runner = mock.Mock(side_effect=AssertionError("no start without verified O1"))
        with mock.patch.object(ceremony, "_activation_flag_landed", side_effect=[False, True, True]):
            state = ceremony._bring_up_after_commit(
                self.db, runner=runner, printer=mock.Mock(), prompt=lambda _: staged.unlink()
            )
        self.assertEqual(state, ceremony.COMMITTED_SERVICES_DOWN)
        runner.assert_not_called()

    def test_explicit_dry_run_reports_verified_reservation_without_the_letter(self):
        output = io.StringIO()
        runner = mock.Mock()
        args = [
            "--dry-run", "--db-path", str(self.db),
            "--s7-store-path", str(self.kwargs["s7_store_path"]),
            "--manifest-path", str(self.source), "--run-id", self.kwargs["run_id"],
        ]
        with redirect_stdout(output):
            self.assertEqual(ceremony.main(args, runner=runner), 0)
        runner.assert_not_called()
        self.assertIn("o1_first_memory_reservation", output.getvalue())
        self.assertIn(self.digest, output.getvalue())
        self.assertNotIn(self.original.decode().strip(), output.getvalue())


class M1EligibilityTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch("core.identity.timezone", return_value="UTC"))
        self.enterContext(mock.patch("core.identity.display_name", return_value="Fixture"))

    def _window(self, text):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        episodes = EpisodeStore(str(root / "episodes.db"))
        sidecar = M1PromotionStore(str(root / "pending.db"))
        promoter = M1LivedEpisodePromoter(
            episode_store=episodes, promotion_store=sidecar,
            config=M1Config(enabled=True, max_turn_pairs=2),
        )
        first = promoter.consider_audited_exchange(
            owner_text=text, maez_reply="Okay.", raw_memory_id="a",
            occurred_at="2026-05-14T18:00:00+00:00",
        )
        self.assertEqual(first.skipped_reason, "pending")
        reasons = sidecar.load_pending_window().eligibility_reasons
        last = promoter.consider_audited_exchange(
            owner_text="Okay.", maez_reply="I'll check.", raw_memory_id="b",
            occurred_at="2026-05-14T18:01:00+00:00",
        )
        return reasons, last

    def test_commitments_wait_for_the_boundary(self):
        for prefix in ("I'll", "I’ll", "I will"):
            with self.subTest(prefix=prefix):
                reasons, last = self._window(f"{prefix} bring it tomorrow.")
                self.assertEqual(reasons, ["commitment"])
                self.assertTrue(last.promoted)

    def test_quoted_forget_markers_are_not_owner_instructions(self):
        for phrase in ("do not forget this", "don't forget this"):
            self.assertTrue(marker_is_owner_authored(phrase))
            self.assertTrue(marker_is_owner_authored(f"I'm serious, {phrase}, it's important."))
            for quotes in ('""', "''", "“”", "‘’"):
                with self.subTest(phrase=phrase, quotes=quotes):
                    reasons, last = self._window(f"The label reads {quotes[0]}{phrase}{quotes[1]}.")
                    self.assertEqual(reasons, [])
                    self.assertEqual(last.skipped_reason, "not_eligible")

    def test_no_embedded_or_non_owner_commitments(self):
        for text in ("I'llness", "Ali’ll be there.", "We’ll see.", "Feeling ill.",
                     'The note says "I’ll be there."', "'I'll be there.'"):
            with self.subTest(text=text):
                reasons, last = self._window(text)
                self.assertEqual(reasons, [])
                self.assertEqual(last.skipped_reason, "not_eligible")

    def test_inner_apostrophes_do_not_end_a_double_quote(self):
        for words in ("remember this", "do not forget this", "don't forget this", "I'll bring it"):
            for label in ("The note", "The label 'A'"):
                with self.subTest(words=words, label=label):
                    reasons, last = self._window(f'''{label} reads "James' reminder: {words}".''')
                    self.assertEqual(reasons, [])
                    self.assertEqual(last.skipped_reason, "not_eligible")
