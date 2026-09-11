# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""R2 — the dialogue-anchor role/provenance boundary.

Proven chain (2026-09-10, 21:43 → 21:44 → 22:07): Maez's previous reply
("Good to hear from you, Rohit. 👋 Gym session done…") was delivered into the
22:07 synthesis as evidence E1, so the new reply re-synthesised the greeting
and the gym recap. The exchange was NOT in the frame any other way — anchors
are the only representation of recent dialogue on the focused path — so the
defect is not duplication but provenance: past Maez speech was presented as
evidence with no marker that it is historical, quoted speech.

Repairs under test:
  - past owner speech and past Maez speech keep distinct authorship, and Maez's
    words are explicitly what Maez said THEN;
  - each anchor carries the canonical exchange id and its own time;
  - the same canonical exchange cannot enter the working set twice (anchor +
    recall), and the suppression is receipted;
  - nothing unrelated to the duplicate is lost; the owner turn is unchanged.
"""
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest import mock

# The two real stored exchanges that fed the 22:07 turn, as the adapter
# cleans them (raw store rows 76b2f565… and 8da84bf6…).
ROW_2143 = {
    "id": "76b2f565-0000-4000-8000-000000002143",
    "content": "Rohit: Hey! What’s up?\nMaez: Hey Rohit. 👋\n\nGood to hear from you. I’m here and holding steady—system’s healthy and quiet, nothing urgent to flag.",
    "metadata": {"timestamp": "2026-09-11T02:43:44+00:00", "type": "telegram_exchange", "trust_tier": "lived", "delivered_text_origin": "model_output"},
}
ROW_2144 = {
    "id": "8da84bf6-e14a-460e-a032-28a82476c15d",
    "content": "Rohit: Just got back from the gym. Just watching some YouTube on my TV. What’s up with you?\nMaez: Good to hear from you, Rohit. 👋\n\nGym session done and now decompressing with YouTube—nice rhythm.\n\nAs for me: I’m here and steady.",
    "metadata": {"timestamp": "2026-09-11T02:44:24+00:00", "type": "telegram_exchange", "trust_tier": "lived", "delivered_text_origin": "model_output"},
}
OWNER_2207 = "Been looking at iPhone duo"


class AnchorAuthorshipAndTime(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {"MAEZ_HELD_NOW_ENABLED": "1"})
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def test_anchor_is_explicitly_historical_with_distinct_authors(self):
        from core.routing.focused_cognition import dialogue_anchor_items
        items = dialogue_anchor_items([ROW_2143, ROW_2144], limit_pairs=3)
        self.assertEqual(len(items), 2)
        newest = items[0]
        # the seed text is the identity bytes: two authors, no framing
        self.assertTrue(newest.text.startswith("User: Just got back from the gym"))
        self.assertIn("\nMaez: Good to hear from you, Rohit.", newest.text)
        # the FRAME carries the framing: an earlier, quoted exchange with its age
        from core.routing.focused_cognition import EvidenceItem, _render_evidence_lines
        item = EvidenceItem(local_label="E1", source_type="dialogue_anchor", text=newest.text,
                            durable_id=newest.durable_id, memory_time=newest.memory_time,
                            canonical_id=newest.canonical_id)
        line = _render_evidence_lines([item])[0]
        head = [l for l in line.split("\n") if "earlier exchange" in l.lower()][0]
        self.assertIn("what Maez said then", head)
        self.assertIn("not current state", head)
        self.assertRegex(head, r"\d+ ?(m|h|hours?|minutes?|days?|weeks?|months?)|time unknown")
        self.assertIn("User: Just got back from the gym", line)
        self.assertIn("Maez: Good to hear from you, Rohit.", line)

    def test_anchor_carries_canonical_id_and_its_own_time(self):
        from core.routing.focused_cognition import dialogue_anchor_items
        newest = dialogue_anchor_items([ROW_2143, ROW_2144], limit_pairs=3)[0]
        self.assertEqual(newest.canonical_id, ROW_2144["id"])
        self.assertEqual(newest.memory_time["coverage"], "known")
        self.assertEqual(newest.memory_time["recorded_at"][:19], "2026-09-11T02:44:24")

    def test_durable_id_is_unchanged_by_the_framing(self):
        # the sentinel pins hash the raw pair, not the rendered framing
        from core.routing.focused_cognition import _content_hash, dialogue_anchor_items
        newest = dialogue_anchor_items([ROW_2143, ROW_2144], limit_pairs=3)[0]
        self.assertEqual(newest.durable_id, _content_hash(
            "Just got back from the gym. Just watching some YouTube on my TV. What’s up with you?\n"
            "Good to hear from you, Rohit. 👋\n\nGym session done and now decompressing with YouTube—nice rhythm.\n\nAs for me: I’m here and steady."))


class CanonicalExchangeAppearsOnce(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {"MAEZ_HELD_NOW_ENABLED": "1"})
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def _replay(self, recall):
        from core.routing.focused_cognition import assemble_working_set
        return assemble_working_set(
            transcript="", web_context="", owner_question=OWNER_2207,
            chat_history=[ROW_2143, ROW_2144], recall_items=recall,
        )

    def test_replay_21_43_to_22_07(self):
        duplicate = SimpleNamespace(text=ROW_2144["content"], source_type="memory_context",
                                    durable_id=ROW_2144["id"], temporal_provenance=None, memory_time=None)
        unrelated = SimpleNamespace(text="the owner keeps the RTX 4090 at 21.7 GB during owner turns",
                                    source_type="memory_context", durable_id="core-unrelated-1",
                                    temporal_provenance=None, memory_time=None)
        ws = self._replay([duplicate, unrelated])
        self.assertIsNotNone(ws)
        self.assertEqual(ws.owner_question, OWNER_2207)  # owner turn unchanged
        anchors = [i for i in ws.items if i.source_type == "dialogue_anchor"]
        self.assertEqual([a.canonical_id for a in anchors], [ROW_2144["id"], ROW_2143["id"]])
        # the canonical 21:44 exchange is present exactly once across all sources
        self.assertEqual(sum(1 for i in ws.items if (i.canonical_id or i.durable_id) == ROW_2144["id"]), 1)
        # nothing unrelated to the duplicate was lost
        self.assertTrue(any(i.durable_id == "core-unrelated-1" for i in ws.items))
        # and the suppression is receipted with the reason
        self.assertEqual(len(ws.suppressed_duplicates), 1)
        s = ws.suppressed_duplicates[0]
        self.assertEqual(s["canonical_id"], ROW_2144["id"])
        self.assertEqual(s["reason"], "duplicate_of_dialogue_anchor")
        self.assertEqual(s["kept_as"], "dialogue_anchor")

    def test_without_a_duplicate_nothing_is_suppressed(self):
        unrelated = SimpleNamespace(text="unrelated", source_type="memory_context",
                                    durable_id="core-unrelated-2", temporal_provenance=None, memory_time=None)
        ws = self._replay([unrelated])
        self.assertEqual(ws.suppressed_duplicates, ())
        self.assertTrue(any(i.durable_id == "core-unrelated-2" for i in ws.items))

    def test_suppression_reaches_the_delivery_receipt(self):
        from core.routing import prompt_delivery_receipt as pdr
        duplicate = SimpleNamespace(text=ROW_2144["content"], source_type="memory_context",
                                    durable_id=ROW_2144["id"], temporal_provenance=None, memory_time=None)
        ws = self._replay([duplicate])
        receipt = pdr.build_receipt(renderer="focused", prompt="p", components={}, delivered_items=list(ws.items),
                                    undelivered_items=pdr.suppressed_as_undelivered(ws))
        rows = [r for r in receipt.items if r.undelivered_reason == "duplicate_of_dialogue_anchor"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].item_id, ROW_2144["id"])
        self.assertFalse(rows[0].delivered)
        self.assertTrue(receipt.complete, "a duplicate suppression must not block delivery completeness")


if __name__ == "__main__":
    unittest.main()
