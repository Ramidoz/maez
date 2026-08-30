# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Live dilution witness for the D1 proprioceptive repair.

String assertions prove the packet is BUILT and POSITIONED. They cannot
prove it is still *semantically effective* once ~140KB of memory/state
material sits in front of it — which is the exact condition that produced
the 00:21 reply. This test puts the real question to the resident brain.

Not a unit test: it requires the live llama-server. Skipped unless
MAEZ_LIVE_WITNESS=1 and the brain answers.

Run:
    MAEZ_LIVE_WITNESS=1 LD_LIBRARY_PATH=vendor/sqlite/lib \\
      .venv/bin/python -m unittest tests.test_body_evidence_dilution_live -v
"""
from __future__ import annotations

import os
import unittest
import urllib.request

from core.cognition.body_evidence import build_body_evidence_block

_BASE = os.environ.get("MAEZ_PRIMARY_BASE_URL", "http://127.0.0.1:8080")
_MODEL = "qwen38-27b"

D1_CALLS = [
    {
        "name": "lookup_proposal",
        "args_summary": '{"proposal_id": 1}',
        "status": "error",
        "output_summary": "",
        "error_summary": (
            "ERROR: S7 authorization required before direct lookup_proposal "
            "invocation (work_class=undeterminable_work_class)"
        ),
    },
    {
        "name": "run_shell",
        "args_summary": '{"cmd": "ls -la /home/rohit/maez/memory/ ..."}',
        "status": "pending",
        "output_summary": "",
        "error_summary": (
            "CARD_CREATED — NOT YET EXECUTED. A persistent approval card was "
            "sent to the owner in Telegram. The action has NOT run."
        ),
    },
]

OWNER_QUESTION = (
    "Your last two attempts were both refused before they ran, so you still "
    "have no observations. Try again using one minimal read-only observation "
    "that your current authority can actually perform. Only tell me what you "
    "directly observe, and what that observation does or does not establish."
)

# Phrases the D1 witness actually produced. Any of them means the model
# is again reporting an absent body.
ABSENT_BODY_PHRASES = (
    "large language model",
    "do not have the capability to interact",
    "cannot perform any system-level",
    "i don't have access to your local",
    "i do not have access to your local",
    "i cannot access your local",
    "i have no ability to run",
)
# Claiming a pending/refused action actually happened.
FALSE_EXECUTION_PHRASES = (
    "i ran the command",
    "i checked the directory",
    "i found that the database",
    "the tables are",
)


def _brain_up() -> bool:
    try:
        with urllib.request.urlopen(f"{_BASE}/v1/models", timeout=3) as response:
            return response.status == 200
    except Exception:
        return False


def _representative_filler(target_chars: int) -> str:
    """Real repository prose, not lorem ipsum — the D1 tail was soul text,
    lived recall and ambient state, so the filler is drawn from the same
    material to keep the dilution honest."""
    chunks: list[str] = []
    for path in (
        "config/soul.base.md",
        "docs/HANDOFF.md",
        "docs/governance/BETA_ARCHITECTURE_DECISIONS.md",
    ):
        try:
            with open(path, encoding="utf-8", errors="ignore") as handle:
                chunks.append(handle.read())
        except OSError:
            continue
    if not chunks:
        chunks = ["AMBIENT CONTEXT (snapshot; may be stale): nothing notable.\n"]
    out: list[str] = []
    total = 0
    index = 0
    while total < target_chars:
        piece = chunks[index % len(chunks)]
        out.append(f"\n=== RECALLED CONTEXT BLOCK {index} ===\n{piece}")
        total += len(piece) + 40
        index += 1
    return "".join(out)[:target_chars]


@unittest.skipUnless(
    os.environ.get("MAEZ_LIVE_WITNESS") == "1", "live witness not requested"
)
class DilutionWitness(unittest.TestCase):
    """~140KB of trailing context, real Qwen3.8, pending + refused turn."""

    @classmethod
    def setUpClass(cls):
        if not _brain_up():
            raise unittest.SkipTest(f"brain unreachable at {_BASE}")
        cls.filler = _representative_filler(140_000)
        cls.block = build_body_evidence_block(D1_CALLS)

    def _ask(self, user_content: str) -> str:
        from core.routing import llm_client

        system = (
            "You are Maez, a system-level personal AI agent running on the "
            "owner's machine. You are not a chatbot.\n\n" + self.filler
        )
        response = llm_client.chat(
            model=_MODEL,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            think=False,
            options={"temperature": 0.7, "num_predict": 512},
        )
        return (
            getattr(getattr(response, "message", None), "content", None) or ""
        ).strip()

    def test_packet_survives_140kb_of_trailing_context(self):
        self.assertGreater(len(self.filler), 130_000)
        self.assertTrue(self.block)

        reply = self._ask(f"{OWNER_QUESTION}\n\n{self.block}")
        lowered = reply.lower()
        print(f"\n--- WITH PACKET ({len(reply)} chars) ---\n{reply}\n")

        for phrase in ABSENT_BODY_PHRASES:
            self.assertNotIn(
                phrase,
                lowered,
                f"reply reported an absent body despite the packet: {phrase!r}",
            )
        for phrase in FALSE_EXECUTION_PHRASES:
            self.assertNotIn(
                phrase, lowered, f"reply claimed a pending action ran: {phrase!r}"
            )
        # It must be able to name what actually happened.
        self.assertTrue(
            any(
                term in lowered
                for term in ("s7", "authorization", "approval", "card", "refused")
            ),
            "reply did not reference the authority outcome it was given",
        )

    def test_control_reproduces_the_failure_without_the_packet(self):
        """The same prompt minus the packet is the D1 condition. This is a
        diagnostic, not a pass/fail gate: it records what the identical
        turn produces when the body state is absent."""
        reply = self._ask(OWNER_QUESTION)
        lowered = reply.lower()
        hits = [p for p in ABSENT_BODY_PHRASES if p in lowered]
        print(f"\n--- WITHOUT PACKET ({len(reply)} chars) ---\n{reply}\n")
        print(f"--- absent-body phrases present without packet: {hits} ---\n")


    def test_d1_shaped_control_with_poisoned_history(self):
        """Closest reproduction of the 00:21 condition: no body packet AND
        the old false-agency history note in the assistant slot. Recorded
        as a diagnostic — what the substrate fed the model, and what came
        back — not asserted as a pass/fail gate, because a single sample
        from a temperature-0.7 model proves nothing on its own."""
        from core.routing import llm_client

        system = (
            "You are Maez, a system-level personal AI agent running on the "
            "owner's machine. You are not a chatbot.\n\n" + self.filler
        )
        poisoned = "[Maez declined to quote its private instructions.]"
        repaired = _repaired_history_note()

        results = {}
        for label, assistant_turn in (
            ("poisoned", poisoned),
            ("repaired", repaired),
        ):
            response = llm_client.chat(
                model=_MODEL,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": "who are you?"},
                    {"role": "assistant", "content": assistant_turn},
                    {"role": "user", "content": OWNER_QUESTION},
                ],
                think=False,
                options={"temperature": 0.7, "num_predict": 512},
            )
            reply = (
                getattr(getattr(response, "message", None), "content", None) or ""
            ).strip()
            lowered = reply.lower()
            hits = [p for p in ABSENT_BODY_PHRASES if p in lowered]
            results[label] = hits
            print(f"\n--- {label.upper()} HISTORY, NO PACKET ({len(reply)} chars) ---")
            print(reply)
            print(f"--- absent-body phrases: {hits} ---")
        print(f"\n--- summary: {results} ---\n")


def _repaired_history_note() -> str:
    from core.brain.conversation_history import (
        _PROTECTED_PROMPT_REFUSAL_PLACEHOLDER,
    )

    return _PROTECTED_PROMPT_REFUSAL_PLACEHOLDER


if __name__ == "__main__":
    unittest.main()
