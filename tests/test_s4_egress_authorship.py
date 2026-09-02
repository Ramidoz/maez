# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Transport must derive authorship, not assert it.

THE DEFECT (F3, live 2026-09-02 04:27:50Z)

    The egress diagnostic for a substrate-authored S4 boundary reply
    recorded `origin_classes=["maez_authored_owner_third_party_transport"]`.
    The ledger seam had typed the same text CANNED correctly. The right
    label existed and simply never reached the transport, because
    `_send_with_retry` asserted Maez authorship for every owner reply.

Check C5 of the pre-registered repair.
"""
from __future__ import annotations

import ast
import asyncio
import unittest
from pathlib import Path
from unittest import mock

from core.egress import gate
from core.egress.provenance import ProvenancedText
from core.safety.clinical_boundary import APPROVED_TEMPLATES, CRISIS_BOUNDARY_PHRASE

_CANNED = APPROVED_TEMPLATES["medical_fact_request"][0]
_MAEZ_SPEECH = "I made pasta and it went fine. Tell me how your day went."


def _decision(text: str, origin_class: str, *, call_class: str):
    request = gate.EgressRequest(
        call_class=call_class,
        destination="telegram",
        caller="probe",
        request_id="probe-1",
        segments=[
            gate.EgressSegment(
                text=text,
                origin_class=origin_class,
                source_ref="probe",
                redaction_allowed=False,
            )
        ],
    )
    return gate.decide_egress(request)


class SubstrateEgressOriginTests(unittest.TestCase):
    def test_c5_the_send_path_stops_claiming_maez_wrote_the_canned_reply(self):
        from skills.surface.telegram_adapter import TelegramAdapter

        adapter = TelegramAdapter.__new__(TelegramAdapter)
        seen: list[dict] = []

        async def _fake_parent(self, **kwargs):
            seen.append(kwargs)
            return "sent"

        with mock.patch(
            "skills.surface.platform_base.BasePlatformAdapter._send_with_retry",
            _fake_parent,
        ):
            for text, expected in (
                (_CANNED, "substrate_authored_owner_transport"),
                (CRISIS_BOUNDARY_PHRASE, "substrate_authored_owner_transport"),
                (_MAEZ_SPEECH, "maez_authored_owner_third_party_transport"),
            ):
                seen.clear()
                asyncio.run(
                    adapter._send_with_retry(chat_id="1", content=text)
                )
                self.assertEqual(len(seen), 1)
                meta = seen[0]["metadata"]
                self.assertEqual(
                    meta["maez_telegram_reviewed_origin_class"], expected,
                    f"wrong authorship stamped for {text[:40]!r}",
                )

    def test_the_new_class_is_allowed_to_the_owner_and_blocked_in_public(self):
        allowed = _decision(
            _CANNED, "substrate_authored_owner_transport",
            call_class="owner_third_party_transport_send",
        )
        self.assertEqual(
            allowed.decision, "allow",
            "the boundary reply must still reach the owner unchanged",
        )
        self.assertEqual(allowed.sanitized_segments, [_CANNED])

        public = _decision(
            _CANNED, "substrate_authored_owner_transport",
            call_class="public_third_party_transport_send",
        )
        self.assertEqual(
            public.decision, "block",
            "a boundary reply written for the owner has no public audience",
        )

    def test_the_origin_class_is_derived_not_hardcoded(self):
        """Structural: the literal must no longer be the only answer."""
        src = Path("skills/surface/telegram_adapter.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = None
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "_send_with_retry":
                fn = node
                break
        self.assertIsNotNone(fn)
        called = {
            n.func.id
            for n in ast.walk(fn)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        }
        self.assertIn(
            "classify_delivered_text", called,
            "authorship must be derived from the delivered text's origin",
        )


if __name__ == "__main__":
    unittest.main()
