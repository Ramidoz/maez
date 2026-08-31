# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""A text-only stage may describe an action. It may not issue one.

THE DEFECT (2026-08-31, trace cf46885a3dcda2e1cd9c8f96, first occurrence)

Asked "Good morning Maez", the focused/lean synthesis stage delivered a
native Qwen/Hermes control envelope as ordinary speech:

    <tool_call><function=read_file><parameter=offset>8476 ...

The planner had chosen no tools that turn (`tool_calls=[]`). Neither
synthesis prompt contains any tool manifest, schema or example — the
affordance did not come from the prompt. It came from CONTENT: the
dialogue anchors were Maez's own earlier replies accurately reporting
its `read_file` walk, including the coverage line ending
`next_offset=8476` — the exact offset that leaked. The envelope was the
model's native prior; the arguments were its own past speech, handed
back as "RECENT DIALOGUE (for continuity only)" with nothing saying that
the speaking stage has no hands this turn.

    ACTION HISTORY MAY BE REPLAYED AS EVIDENCE.
    IT MUST NOT BE REPLAYED AS AUTHORITY.

The scope jump: from historical action evidence to present action
affordance. The past sentence "I read offset 8476" is true; arriving in
a different organ it must carry role provenance — something previously
done and reported, not an unfinished motor command for the speaker.

WHY NOT STRIP IT

A regex that deletes the envelope and lets the rest through converts a
causal failure into a cosmetic success, and makes the next occurrence
undiagnosable. The existing `strip_tool_call_leaks` already ran here and
was a no-op: its patterns cover `TOOL_CALL: {...}` and JSON forms, not
the XML-attribute form. The same string is invisible to the parser too
(it wants a JSON params blob), so the leak fell exactly between the two
mechanisms meant to catch it.

WHY NOT EXECUTE IT

Feeding synthesis output to the dispatcher would give the speaking stage
an action channel its contract denies it, and would destroy the
separation this substrate spent the week proving useful:

    planner chooses movement -> authority governs -> synthesis accounts

not

    planner declines -> synthesis invents syntax -> parser grants a hand

So the seam is fail-closed and typed: the violation is preserved as an
event, nothing executes, and the reply is not laundered into plausible
speech.
"""
from __future__ import annotations

import hashlib
import re

STAGE_FOCUSED_SYNTHESIS = "focused_synthesis"
VIOLATION_ROLE = "synthesis_role_violation"

# Native control envelopes. Deliberately narrow: these are wire formats a
# text-only stage has no business emitting, not ordinary words.
_CONTROL_ENVELOPES = (
    re.compile(r"<tool_call\b", re.IGNORECASE),
    re.compile(r"</tool_call\s*>", re.IGNORECASE),
    re.compile(r"<function\s*=", re.IGNORECASE),
    re.compile(r"<parameter\s*=", re.IGNORECASE),
)

# Fenced code and inline code are quotation, not issuance. Discussing
# `<tool_call>` with the owner must stay possible — this is a role
# boundary, not a ban on a string.
_FENCED = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_INLINE = re.compile(r"`[^`\n]*`")


def _quotation_stripped(text: str) -> str:
    """Everything outside explicitly quoted/code context."""
    return _INLINE.sub(" ", _FENCED.sub(" ", text or ""))


def emits_control_envelope(text: str) -> bool:
    """True when a control envelope appears OUTSIDE quotation."""
    unquoted = _quotation_stripped(text)
    return any(p.search(unquoted) for p in _CONTROL_ENVELOPES)


def violation_notice() -> str:
    """Substrate-authored status. Not a first-person refusal.

    Maez did not decline anything here — a stage without action
    authority produced control syntax, and the substrate stopped it.
    Rendering that as Maez apologising would attribute to Maez a
    decision it never made.
    """
    return (
        "[SUBSTRATE DELIVERY EVENT: the speaking stage emitted "
        "action-control syntax even though this stage has no action "
        "authority; no action was executed.]"
    )


def evaluate(text: str, *, stage: str = STAGE_FOCUSED_SYNTHESIS) -> dict | None:
    """Check a text-only stage's output. Returns None when clean.

    On violation returns a typed record for the trace. The raw draft is
    accounted for by hash and length — never inserted into Maez's
    autobiography as something it successfully said.
    """
    if not emits_control_envelope(text):
        return None
    raw = text or ""
    return {
        "violation": VIOLATION_ROLE,
        "stage": str(stage),
        "executed": False,
        "raw_output_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "raw_output_chars": len(raw),
        "replacement_delivered": True,
    }
