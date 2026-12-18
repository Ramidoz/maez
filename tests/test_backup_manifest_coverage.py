import json
from pathlib import Path
import unittest


MANIFEST_PATH = Path("scripts/backup/backup_state_manifest.json")


class ManifestCoverageTest(unittest.TestCase):
    def _manifest(self):
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    def test_welfare_stores_are_required_welfare(self):
        manifest = self._manifest()
        by_path = {entry["path"]: entry for entry in manifest["entries"]}
        for path in (
            "memory/salience_ledger.db",
            "memory/subjective_duration.db",
            "memory/routing_observation.db",
        ):
            self.assertIn(path, by_path, f"{path} not in manifest")
            self.assertEqual(
                by_path[path].get("class"),
                "required_welfare",
                f"{path} not required_welfare",
            )
            self.assertTrue(by_path[path].get("required"), f"{path} not required")

    def test_stores_archived_at_birth_are_welfare_protected_when_present(self):
        """2026-12-14: the birth archive moved these three stores into the sealed
        gestation archive. Each is created again only when its organ next writes
        (the first post-birth veto, claim or harbor event). While they were marked
        required=True their absence aborted every six-hourly backup after the
        2026-12-14 18:00 snapshot: one missing optional-by-nature file cost the whole snapshot,
        which is the harm Decision 22 exists to prevent.

        They stay class=required_welfare, so a store that reappears is backed up
        and drilled exactly as before. Their pre-birth rows are covered by the
        archive directory entry checked below."""
        manifest = self._manifest()
        by_path = {entry["path"]: entry for entry in manifest["entries"]}
        for path in (
            "memory/veto_ledger.db",
            "memory/gestation_claims.db",
            "memory/novelty_harbor.db",
        ):
            self.assertIn(path, by_path, f"{path} not in manifest")
            self.assertEqual(by_path[path].get("class"), "required_welfare")
            self.assertEqual(by_path[path].get("type"), "sqlite_db")
            self.assertFalse(
                by_path[path].get("required"),
                f"{path} is absent until its organ next writes; requiring it aborts every backup",
            )

    def test_workshop_taint_records_are_captured_after_the_workshop(self):
        """A taint record copied before the directory it describes can be older
        than the files in it. ``provenance_of`` makes the engine capture the
        record after the directory, as it is at that moment."""
        by_path = {entry["path"]: entry for entry in self._manifest()["entries"]}
        for path in ("memory/.workshop_taint.json", "memory/.workshop_shared_taint"):
            self.assertEqual(by_path[path].get("provenance_of"), "memory/workshop", path)
            self.assertEqual(by_path[path].get("type"), "file", path)
        self.assertEqual(by_path["memory/workshop"].get("type"), "directory")
        # If the workshop cannot be captured as a settled pair, the snapshot
        # must carry the marker that taints all of it rather than none.
        self.assertIs(by_path["memory/.workshop_shared_taint"].get("whole_directory_marker"), True)
        self.assertNotIn("whole_directory_marker", by_path["memory/.workshop_taint.json"])

    def test_post_birth_living_state_is_in_the_manifest(self):
        """The body grew on 2026-12-14 and the manifest did not follow."""
        manifest = self._manifest()
        by_path = {entry["path"]: entry for entry in manifest["entries"]}
        for path in (
            "memory/plastic",
            "memory/workshop",
            "memory/gestation_archive_2026-12-14",
            "memory/.workshop_versions",
        ):
            self.assertIn(path, by_path, f"{path} not in manifest")
            self.assertEqual(by_path[path].get("type"), "directory", path)
            self.assertEqual(by_path[path].get("class"), "required_continuity", path)
        for path, kind in (
            ("memory/workshop_wakes.db", "sqlite_db"),
            ("memory/transition_shadow.db", "sqlite_db"),
            ("memory/organic_rhythm.json", "file"),
            ("memory/.workshop_taint.json", "file"),
            ("memory/.workshop_shared_taint", "file"),
            ("memory/telegram_update_watermark.json", "file"),
        ):
            self.assertIn(path, by_path, f"{path} not in manifest")
            self.assertEqual(by_path[path].get("type"), kind, path)

    def test_private_thoughts_stays_protected_as_required_welfare(self):
        manifest = self._manifest()
        by_path = {entry["path"]: entry for entry in manifest["entries"]}
        self.assertIn("memory/private_thoughts.db", by_path)
        self.assertEqual(
            by_path["memory/private_thoughts.db"].get("class"),
            "required_welfare",
        )

    def test_fresh_moment_receipts_are_welfare_protected_when_present(self):
        manifest = self._manifest()
        by_path = {entry["path"]: entry for entry in manifest["entries"]}
        path = "memory/fresh_moment_receipts.db"
        self.assertIn(path, by_path, f"{path} not in manifest")
        self.assertEqual(by_path[path].get("class"), "required_welfare")
        self.assertFalse(
            by_path[path].get("required"),
            "fresh moment receipts are absent until the first real receipt; "
            "backup must protect them when present without failing before then",
        )

    def test_interaction_preferences_are_welfare_protected_when_present(self):
        manifest = self._manifest()
        by_path = {entry["path"]: entry for entry in manifest["entries"]}
        path = "memory/interaction_preferences.db"
        self.assertIn(path, by_path, f"{path} not in manifest")
        self.assertEqual(by_path[path].get("class"), "required_welfare")
        self.assertFalse(
            by_path[path].get("required"),
            "interaction preferences are absent until first owner statement; "
            "backup must protect them when present without failing before then",
        )

    def test_skips_have_written_reasons(self):
        manifest = self._manifest()
        skips = manifest.get("intentionally_skipped", [])
        self.assertGreaterEqual(len(skips), 1)
        for skipped in skips:
            self.assertTrue(skipped.get("path"), f"skip missing path: {skipped}")
            self.assertTrue(skipped.get("reason"), f"skip missing reason: {skipped}")
            self.assertEqual(skipped.get("class"), "ephemeral_skip")

    def test_every_entry_has_a_valid_class(self):
        manifest = self._manifest()
        valid = {"required_continuity", "required_welfare", "optional_observability"}
        for entry in manifest["entries"]:
            self.assertIn(
                entry.get("class"),
                valid,
                f"entry missing/invalid class: {entry['path']}",
            )

    def test_backup_inventory_still_loads_manifest(self):
        from scripts.backup.inventory import load_default_manifest

        manifest = load_default_manifest()
        self.assertTrue(manifest.get("entries"))
