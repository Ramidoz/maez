# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Formation and candidacy are different events; the schema must say so.

v1 recorded only `derived_at`, which held the NOMINATION time under a
formation-sounding name. The 2026-08-31 witness proved the two events are
19.9 s apart and separately evidenced, so a reader must never have to
infer one from the other.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from core.learning.interpretation_candidate import SCHEMA_VERSION, intake


class TheTwoEventsAreNamedSeparately(unittest.TestCase):
    def _candidate(self):
        return intake(
            candidate_id="ic-test",
            text="a formed thought",
            derived_at="2026-08-31T21:58:59Z",
            mechanism="posthoc_extractive_self_nomination",
            derived_in_trace_id="trace-formation",
            nominated_at="2026-08-31T21:58:59Z",
            candidate_created_at="2026-08-31T21:58:59Z",
            source_finalized_at="2026-08-31T21:58:40Z",
        )

    def test_formation_time_is_not_the_candidacy_time(self):
        c = self._candidate()
        self.assertEqual(c.ancestry.source_finalized_at, "2026-08-31T21:58:40Z")
        self.assertEqual(c.nominated_at, "2026-08-31T21:58:59Z")
        self.assertNotEqual(c.ancestry.source_finalized_at, c.nominated_at)

    def test_formation_trace_has_a_name_that_says_formation(self):
        c = self._candidate()
        self.assertEqual(c.formed_in_trace_id, "trace-formation")
        self.assertEqual(c.formed_in_trace_id, c.ancestry.derived_in_trace_id)

    def test_mechanism_is_named_as_candidacy_not_formation(self):
        c = self._candidate()
        self.assertEqual(c.candidacy_mechanism, "posthoc_extractive_self_nomination")

    def test_schema_version_advertises_v2(self):
        self.assertEqual(self._candidate().schema_version, SCHEMA_VERSION)
        self.assertIn("v2", SCHEMA_VERSION)


class V1ProducersAndRowsStillWork(unittest.TestCase):
    def test_a_v1_style_intake_still_builds_and_does_not_invent_formation_time(self):
        """The fallback preserves the old value; it must not relabel it."""
        c = intake(candidate_id="ic-v1", text="t", derived_at="2026-08-31T21:58:59Z",
                   mechanism="m", derived_in_trace_id="tr")
        self.assertEqual(c.nominated_at, "2026-08-31T21:58:59Z")
        self.assertEqual(c.candidate_created_at, "2026-08-31T21:58:59Z")
        # crucially: no formation time is manufactured from a candidacy stamp
        self.assertEqual(c.ancestry.source_finalized_at, "")

    def test_the_frozen_2026_08_31_witness_row_still_parses(self):
        """The closed formation witness is preserved, never rewritten."""
        p = Path("docs/superpowers/witness/evidence/"
                 "phase2b-epoch2-first-candidate-2026-08-31/witness.json")
        if not p.exists():
            self.skipTest("witness record not present in this checkout")
        row = json.loads(p.read_text())
        self.assertEqual(row["candidate_id"], "ic-6f026a7b8581")
        self.assertEqual(row["epistemic_state"], "unadjudicated")
        self.assertEqual(row["identity_state"], "unadopted")
        self.assertEqual(row["mechanism"], "posthoc_extractive_self_nomination")


if __name__ == "__main__":
    unittest.main()
