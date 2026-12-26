"""TEST_ONLY. A fixture scheduler must own exactly the directories it selected."""

import json
import os
import unittest
from unittest.mock import Mock, patch

from tests import test_a12_durable_sleep_01 as sleep
from tests import test_sleep_shadow_store_ownership_02 as ownership


class IndependentSleepProcess(unittest.TestCase):
    def test_only_unambiguous_commit_receipts_can_verify_a_cold_prefix(self):
        case = sleep.DurableSleepTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        call = Mock(side_effect=sleep._local)
        self.assertEqual(sleep._run(case.paths, call).status, "completed")
        path = case.paths.receipts_path
        initial = path.read_bytes()
        lines = initial.splitlines()
        index, = [i for i, line in enumerate(lines) if json.loads(line)["event"] == "episode_artifact_committed"]
        row = json.loads(lines[index])
        self.assertEqual(row["digest_id"], 1)
        cold = sleep._paths(case.root)
        markers = sleep.planner.read_verified_artifacts(cold)
        self.assertEqual(len(markers), 1)
        for variant, changed in {
            "bool": json.dumps(row | {"digest_id": True}),
            "float": json.dumps(row | {"row_count": float(row["row_count"])}),
            "duplicate": '{"digest_id":2,' + json.dumps(row)[1:],
            "missing": json.dumps({k: v for k, v in row.items() if k != "created_at"}),
            "nonfinite": json.dumps(row | {"created_at": float("nan")}),
        }.items():
            with self.subTest(variant=variant):
                modified = lines.copy()
                modified[index] = changed.encode()
                damaged = b"\n".join([*modified, b""])
                path.write_bytes(damaged)
                with self.assertRaises(sleep.planner.ArtifactVerificationError) as refused:
                    sleep.planner.read_verified_artifacts(cold)
                self.assertEqual(refused.exception.refusal_code, "receipt_inconsistent")
                self.assertEqual(path.read_bytes(), damaged)
                case._assert_refused(sleep._run(cold, call), "receipt_inconsistent")
        path.write_bytes(initial)
        self.assertEqual(sleep.planner.read_verified_artifacts(cold), markers)
        self.assertEqual(sleep._run(cold, call).status, "empty")
        call.assert_called_once()

    def test_unrelated_lease_ends_while_the_test_scheduler_remains_active(self):
        from scripts.run_consolidation_shadow import SleepReservation, _paths_for_args

        case = ownership.OutputOwnership()
        self.addCleanup(case.doCleanups)
        case.setUp()
        other = case.other()
        paths = _paths_for_args(ledger_db=other, output_root=other.parent)
        unrelated = SleepReservation(paths)
        self.addCleanup(unrelated.close)
        case.refused(other, other.parent)
        # Turn off the CLI's own schedule check only after the child has
        # started. The child's reservation must still protect its root.
        with case.starting_scheduler(), patch.dict(os.environ, {ownership.sleep._SCHEDULE: "0"}):
            unrelated.close()
            case.refused()
            rc, result = case.cli(other, other.parent)
            self.assertEqual(rc, 0)
            self.assertEqual(result["status"], "completed")
        rc, late = case.cli(other, other.parent)
        self.assertEqual(rc, 0)
        self.assertEqual(late["status"], "empty")
        case.assert_unopened()
