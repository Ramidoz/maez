"""Deterministic explanation for protected-prompt refusal follow-ups."""
from __future__ import annotations

import re
from collections.abc import Iterable

from core.brain.conversation_history import (
    _PROTECTED_PROMPT_REFUSAL_PLACEHOLDER,
    latest_dialogue_anchor_text,
)


_FOLLOWUP_RE = re.compile(
    r"^\s*(?:what\s+does\s+that\s+mean|what\s+do\s+you\s+mean|"
    r"why\s+did\s+you\s+say\s+that|explain\s+that)\s*[?!.]*\s*$",
    re.IGNORECASE,
)


def protected_refusal_followup_reply(
    owner_text: str,
    chat_history: Iterable[dict] | None,
) -> str | None:
    """Return a safe explanation when the owner asks about the prior refusal."""
    if not _FOLLOWUP_RE.match(owner_text or ""):
        return None
    anchor = latest_dialogue_anchor_text(chat_history)
    if _PROTECTED_PROMPT_REFUSAL_PLACEHOLDER not in anchor:
        return None
    # 2026-08-30, D1 defect B. This used to say "I almost answered by
    # quoting my private instructions" — first person, and a guess about
    # a draft nobody kept. Maez did not choose that message: a guard in
    # its own body replaced the reply before delivery, and the draft was
    # discarded unsent. Say that, and speculate about nothing.
    return (
        "That wasn't me choosing my words — a safety guard inside me "
        "replaced my reply before it reached you. I can't see what it "
        "discarded, so I won't guess at it. What that guard protects is "
        "the verbatim text of my internal rules; who I am, I can talk "
        "about with you in ordinary words any time."
    )
