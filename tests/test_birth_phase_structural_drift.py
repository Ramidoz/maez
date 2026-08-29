# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""TWO-SIDED invariant: phase-truth's structural understanding cannot
silently lag the ledger's real anatomy.

This test exists because it already happened. The fingerprint was frozen
to the 0001-0005 world with a note that it "is re-frozen when S2's
migrations land". S2's migrations landed; the re-freeze did not. Nothing
failed, because an EMPTY ledger short-circuits before the structural check
— so the drift stayed invisible until the ledger had content, which is
exactly at birth. Armed against a real 0001-0007 ledger the resolver
answered `(unknown, structural)` for every call.

The frozen sets are deliberately NOT derived at runtime: a resolver that
agrees with whatever anatomy it finds cannot detect a counterfeit ledger.
So the constants stay frozen, and THIS test is what makes staleness
impossible to land — it builds a ledger from the authoritative migrations
directory and asserts the constants equal that reality exactly.

Adding 0008 without re-freezing fails here, loudly, in CI.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

import core.memory.birth_phase as bp
from core.ledger import migrate as mg


def _real_anatomy():
    """Build a ledger from the authoritative migrations and read it back."""
    with tempfile.TemporaryDirectory(dir="/var/tmp") as d:
        db = str(Path(d) / "drift_probe.db")
        mg.run(db)
        con = sqlite3.connect(db)
        try:
            def names(kind):
                return {
                    r[0] for r in con.execute(
                        f"SELECT name FROM sqlite_master WHERE type='{kind}'"
                    ) if not r[0].startswith("sqlite_")
                }
            return {
                "tables": names("table"),
                "triggers": names("trigger"),
                "indexes": names("index"),
                "migrations": {
                    r[0] for r in con.execute("SELECT name FROM schema_migrations")
                },
            }
        finally:
            con.close()


class TheFingerprintMatchesRealAnatomy(unittest.TestCase):
    """Each assertion names the drift it would have caught."""

    @classmethod
    def setUpClass(cls):
        cls.real = _real_anatomy()

    def test_the_migration_horizon_does_not_lag(self):
        self.assertEqual(
            bp._FROZEN_MIGRATIONS, self.real["migrations"],
            "phase-truth's migration horizon disagrees with the migrations "
            "directory. A migration landed without re-freezing the "
            "fingerprint — armed, the resolver will answer "
            "(unknown, structural) for every call once the ledger has "
            "content, i.e. from birth onward.",
        )

    def test_the_index_set_does_not_lag(self):
        self.assertEqual(
            bp._FROZEN_INDEXES, self.real["indexes"],
            "a migration added or removed an index without re-freezing",
        )

    def test_the_table_set_does_not_lag(self):
        self.assertEqual(bp._FROZEN_TABLES, self.real["tables"])

    def test_the_trigger_set_does_not_lag(self):
        self.assertEqual(bp._FROZEN_TRIGGERS, self.real["triggers"])

    def test_every_shipped_migration_has_a_tamper_anchor(self):
        """Digests must stay pre-image-frozen (deriving them would make
        tampering undetectable), but every migration must HAVE one."""
        self.assertEqual(
            set(bp._FROZEN_MIGRATION_FILE_DIGESTS), self.real["migrations"],
            "a migration ships without a frozen digest, or a digest names a "
            "migration that no longer exists",
        )

    def test_the_genesis_preimage_is_consumed_not_duplicated(self):
        """One anchor, one source. A second hand-kept copy is how the
        schema_version 1 -> 2 bump silently desynchronised."""
        self.assertEqual(
            bp._genesis_raw_text(), mg.GENESIS_ROW["raw_text"],
            "phase-truth is no longer reading the migrator's genesis "
            "pre-image",
        )
        import inspect
        src = inspect.getsource(bp)
        self.assertNotIn(
            '_GENESIS_RAW_TEXT = ', src,
            "the duplicated genesis literal came back",
        )


if __name__ == "__main__":
    unittest.main()
