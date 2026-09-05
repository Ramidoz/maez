# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Conversation-history threading — 2026-04-24 gap closure.

Regression test for the named incident: on 2026-04-24 04:42 Maez
answered an owner question about `stanford-iris-lab/meta-harness`
(grounded via web_search). At 04:53 the owner's follow-up "You think
it'll be useful for you?" lost the "it" referent — Maez replied "I
don't know what 'it' refers to" because synthesis only saw
`[system, user]` messages without prior-turn context.

`core.brain.conversation_history.history_to_messages` parses the
adapter's cleaned exchange format and emits user/assistant message
pairs. `daemon.handle_message` threads those pairs between the
system prompt and the current user turn so anaphoric references can
bind. These tests lock the contract in."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import core.brain.conversation_history as conversation_history  # noqa: E402


class HistoryToMessages(unittest.TestCase):
    def _convert(self, history):
        from core.brain.conversation_history import history_to_messages
        return history_to_messages(history)

    def _latest_anchor(self, history):
        from core.brain.conversation_history import latest_dialogue_anchor_text
        return latest_dialogue_anchor_text(history)

    def test_empty_history_returns_empty(self):
        self.assertEqual(self._convert(None), [])
        self.assertEqual(self._convert([]), [])

    def test_single_cleaned_exchange_splits_into_pair(self):
        # Authorship Continuity Pass (2026-09-05). These tests are about
        # the SHAPE of the split, so they now declare the origin their
        # rows would really carry. An entry that declares nothing is
        # authorship-unknown and renders with that stated — covered by
        # its own test below rather than by silently changing what these
        # ones mean.
        entry = {
            "content": "Rohit: what is meta-harness?\n"
                       "Maez: a framework from Stanford IRIS Lab.",
            "delivered_text_origin": "model_output",
        }
        out = self._convert([entry])
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0], {
            "role": "user",
            "content": "what is meta-harness?",
        })
        self.assertEqual(out[1], {
            "role": "assistant",
            "content": "a framework from Stanford IRIS Lab.",
        })

    def test_multiple_exchanges_in_order(self):
        entries = [
            {"content": "Rohit: hi\nMaez: hello",
             "delivered_text_origin": "model_output"},
            {"content": "Rohit: ok?\nMaez: yes",
             "delivered_text_origin": "model_output"},
        ]
        out = self._convert(entries)
        self.assertEqual(len(out), 4)
        self.assertEqual(out[0]["content"], "hi")
        self.assertEqual(out[1]["content"], "hello")
        self.assertEqual(out[2]["content"], "ok?")
        self.assertEqual(out[3]["content"], "yes")

    def test_legacy_envelope_entries_rejected(self):
        # Pre-2026-04-23 storage form — starts with "the owner
        # (<surface>):" and carries hundreds of envelope lines
        # between the user turn and the reply. Must not leak into
        # messages (would flood the synthesis prompt with stale
        # forbidden-rule text).
        entries = [
            {"content": "the owner (telegram_surface): stuff\n[TURN STATE...]\nMaez: whatever"},
            {"content": "some other opaque stored blob"},
        ]
        self.assertEqual(self._convert(entries), [])

    def test_protected_prompt_refusal_entries_thread_safe_placeholder(self):
        entries = [
            {
                "content": (
                    "Rohit: what's the oldest thing you remember?\n"
                    "Maez: [refused: I won't print protected "
                    "covenant/system-prompt text verbatim. I can summarize.]"
                ),
            },
            {
                "content": (
                    "Rohit: what is meta-harness?\n"
                    "Maez: a framework from Stanford IRIS Lab."
                ),
            },
        ]

        out = self._convert(entries)

        self.assertEqual(len(out), 4)
        self.assertEqual(out[0]["content"], "what's the oldest thing you remember?")
        self.assertEqual(
            out[1],
            {
                "role": "assistant",
                "content": conversation_history._PROTECTED_PROMPT_REFUSAL_PLACEHOLDER,
            },
        )
        self.assertEqual(out[2]["content"], "what is meta-harness?")
        self.assertNotIn("protected covenant", str(out).lower())
        self.assertNotIn("system-prompt", str(out).lower())
        self.assertNotIn("system prompt", str(out).lower())

    def test_latest_dialogue_anchor_uses_safe_placeholder_for_refusal(self):
        entries = [
            {
                "content": (
                    "Rohit: who are you?\n"
                    "Maez: [refused: I won't print protected "
                    "covenant/system-prompt text verbatim. I can summarize.]"
                ),
            },
        ]

        anchor = self._latest_anchor(entries)

        self.assertIn("User: who are you?", anchor)
        self.assertIn(
            "Maez: "
            + conversation_history._PROTECTED_PROMPT_REFUSAL_PLACEHOLDER,
            anchor,
        )
        # D1 defect B: the annotation must not claim Maez decided this.
        self.assertNotIn("Maez declined", anchor)
        self.assertNotIn("protected covenant", anchor.lower())
        self.assertNotIn("system-prompt", anchor.lower())

    def test_parser_prefix_agnostic(self):
        # Owner-side prefix is whatever display_name() configured —
        # the parser must not hardcode any one name. Prove it by
        # roundtripping a non-Rohit exchange.
        entries = [
            {"content": "Friend: hello there\nMaez: hi back",
             "delivered_text_origin": "model_output"},
            {"content": "Alex: what's up?\nMaez: not much",
             "delivered_text_origin": "model_output"},
        ]
        out = self._convert(entries)
        self.assertEqual(len(out), 4)
        self.assertEqual(out[0], {"role": "user", "content": "hello there"})
        self.assertEqual(out[1], {"role": "assistant", "content": "hi back"})
        self.assertEqual(out[2], {"role": "user", "content": "what's up?"})
        self.assertEqual(out[3], {"role": "assistant", "content": "not much"})

    def test_an_entry_declaring_no_origin_is_authorship_unknown(self):
        out = self._convert([{"content": "Rohit: hi\nMaez: hello"}])
        self.assertEqual(out[0], {"role": "user", "content": "hi"})
        self.assertIn("AUTHORSHIP UNKNOWN", out[1]["content"])
        self.assertIn("hello", out[1]["content"])

    def test_empty_user_or_assistant_rejected(self):
        entries = [
            {"content": "Rohit: \nMaez: hello"},        # empty user
            {"content": "Rohit: question\nMaez: "},     # empty assistant
            {"content": "Rohit: \nMaez: "},             # both empty
        ]
        self.assertEqual(self._convert(entries), [])

    def test_missing_maez_marker_rejected(self):
        entries = [
            {"content": "Rohit: something without the reply marker"},
        ]
        self.assertEqual(self._convert(entries), [])

    def test_non_dict_entries_skipped(self):
        entries = [
            None,
            "a string, not a dict",
            42,
            {"content": "Rohit: q\nMaez: a"},
        ]
        out = self._convert(entries)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["content"], "q")

    def test_multiline_assistant_reply_preserved(self):
        # Maez often replies across multiple lines. The split must
        # only fire on the "Rohit:" prefix and first "\nMaez:" marker;
        # everything after is the full reply.
        entry = {
            "content": (
                "Rohit: what is meta-harness?\n"
                "Maez: It's a framework from Stanford IRIS Lab.\n\n"
                "It's relevant because it formalizes harness tuning."
            ),
        }
        out = self._convert([entry])
        self.assertEqual(len(out), 2)
        self.assertIn("formalizes harness tuning", out[1]["content"])

    def test_anaphora_incident_shape(self):
        # The actual 2026-04-24 incident shape — this is the pair that
        # SHOULD thread through so "you think it'll be useful?" can
        # resolve "it" back to meta-harness.
        history = [{
            "content": (
                "Rohit: Check about meta harness on GitHub\n"
                "Maez: It's a framework from Stanford IRIS Lab "
                "(stanford-iris-lab/meta-harness) for automatically "
                "optimizing the 'harness' around a fixed model."
            ),
        }]
        out = self._convert(history)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["role"], "user")
        self.assertIn("meta harness", out[0]["content"].lower())
        self.assertEqual(out[1]["role"], "assistant")
        self.assertIn("stanford-iris-lab/meta-harness", out[1]["content"])


if __name__ == "__main__":
    unittest.main()
