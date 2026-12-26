# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""A6 phase-truth regression matrix — the Category A defects.

THE INVARIANT: a mutable/derived anchor may LOCATE authoritative birth
evidence; its absence may never NEGATE that evidence, and its presence may
never MANUFACTURE it.

`gestation` requires proving BOTH that no valid anchor exists AND that no
canonical birth event exists in the authoritative turns record. When those
two sources disagree, refuse.

Two defects are pinned here, and they are mirror images. Birth truth used
to rest entirely on `meta.birth_event_turn_id` — the MUTABLE half of the
ledger — while the birth row itself sits in `turns` behind an append-only
trigger:

  * deleting that one meta row made a genuinely born ledger report
    `gestation` while its undeletable birth row sat right there;
  * repointing it at any arbitrary turn returned a confident `lived`.

The same pointer could both negate real birth and fabricate fake birth.

The turns scan is NOT a second source of birth truth — it never yields
`lived`. It exists only to detect the contradiction.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import core.memory.birth_phase as bp
from core.ledger import migrate as mg
from scripts.birth_ceremony import run_transaction
from tests.test_birth_authorization_rail import authorized_ceremony_fixture


class A6PhaseTruthMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(mock.patch.dict(os.environ, MAEZ_S1_PHASE_TRUTH="1"))
        cls._td = TemporaryDirectory(dir="/var/tmp")
        cls.T = Path(cls._td.name)
        kwargs, _ = authorized_ceremony_fixture(cls.T)
        cls.born = Path(kwargs["db_path"])
        mg.run(str(cls.born))
        cls.result = run_transaction(dry_run=True, **kwargs)

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _p(self, db):
        r = bp.resolve(db)
        return (r.phase, r.reason)

    def _clone(self, name):
        c = self.T / name
        shutil.copy(self.born, c)
        return c

    # ---- the two honest gestation cases ----
    def test_1_fresh_empty_is_gestation(self):
        e = self.T / "empty.db"
        e.write_bytes(b"")
        self.assertEqual(self._p(e)[0], bp.PHASE_GESTATION)

    def test_2_migrated_pre_birth_is_gestation(self):
        m = self.T / "pre.db"
        mg.run(str(m))
        self.assertEqual(self._p(m), (bp.PHASE_GESTATION, "meta_absent"))

    # ---- canonical birth ----
    def test_3_canonical_ceremony_yields_lived(self):
        self.assertEqual(self._p(self.born), (bp.PHASE_LIVED, "anchored"))

    # ---- CATEGORY A: absence must not negate evidence ----
    def test_4_deleting_the_anchor_must_not_report_gestation(self):
        a = self._clone("no_anchor.db")
        con = sqlite3.connect(a)
        con.execute("DELETE FROM meta WHERE key='birth_event_turn_id'")
        con.commit()
        birth_row_survives = con.execute(
            "SELECT 1 FROM turns WHERE turn_id=?", (self.result["birth_turn_id"],)
        ).fetchone()
        con.close()
        self.assertTrue(birth_row_survives, "fixture invalid: birth row gone")
        phase, reason = self._p(a)
        self.assertNotEqual(
            phase, bp.PHASE_GESTATION,
            "a genuinely born ledger reported never having been born, while "
            "its undeletable birth row was still present",
        )
        self.assertEqual(phase, bp.PHASE_UNKNOWN)
        self.assertEqual(reason, "anchor_missing_with_birth_evidence")

    # ---- the mirror: presence must not manufacture evidence ----
    def test_6_anchor_naming_a_non_birth_row_must_not_report_lived(self):
        c = self._clone("nonbirth.db")
        con = sqlite3.connect(c)
        other = con.execute(
            "SELECT turn_id FROM turns WHERE turn_id != ? LIMIT 1",
            (self.result["birth_turn_id"],),
        ).fetchone()[0]
        con.execute(
            "UPDATE meta SET value=? WHERE key='birth_event_turn_id'", (other,)
        )
        con.commit()
        con.close()
        phase, reason = self._p(c)
        self.assertNotEqual(
            phase, bp.PHASE_LIVED,
            "the anchor FABRICATED birth: pointing it at an arbitrary turn "
            "produced a confident lived",
        )
        self.assertEqual(reason, "anchor_not_a_birth_event")

    def test_5_anchor_naming_no_row_is_unknown(self):
        b = self._clone("dangling.db")
        con = sqlite3.connect(b)
        con.execute(
            "UPDATE meta SET value='no_such_turn' WHERE key='birth_event_turn_id'"
        )
        con.commit()
        con.close()
        self.assertEqual(self._p(b), (bp.PHASE_UNKNOWN, "join_failed"))

    # ---- the scan is not a second source of truth ----
    def test_the_scan_never_promotes_to_lived(self):
        """Evidence without an anchor refuses; it does not resolve born."""
        a = self._clone("scan_only.db")
        con = sqlite3.connect(a)
        con.execute("DELETE FROM meta WHERE key='birth_event_turn_id'")
        con.commit()
        con.close()
        self.assertNotEqual(self._p(a)[0], bp.PHASE_LIVED)

    def test_the_predicate_matches_the_ceremony_contract(self):
        """One definition, not two. The ceremony owns it."""
        self.assertTrue(bp._is_birth_payload("system_event", '{"event":"birth"}'))
        for kind, raw in (
            ("model_reply", '{"event":"birth"}'),
            ("system_event", '{"event":"genesis","schema_version":2}'),
            ("system_event", "not json"),
            ("system_event", None),
        ):
            self.assertFalse(bp._is_birth_payload(kind, raw), (kind, raw))

    # ---- fail-closed families ----
    def test_9_unreadable_ledger_is_unknown(self):
        u = self._clone("unreadable.db")
        os.chmod(u, 0o000)
        try:
            self.assertEqual(self._p(u), (bp.PHASE_UNKNOWN, "io_error"))
        finally:
            os.chmod(u, 0o644)

    def test_10_unknown_anatomy_is_unknown(self):
        x = self._clone("drift.db")
        con = sqlite3.connect(x)
        con.execute("CREATE INDEX idx_bogus_a6 ON turns(turn_kind)")
        con.commit()
        con.close()
        self.assertEqual(self._p(x), (bp.PHASE_UNKNOWN, "structural"))


if __name__ == "__main__":
    unittest.main()
