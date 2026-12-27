# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Marked truncation — a bounded view must say it is bounded.

THE DEFECT (2026-08-30, trace 1a250597931491bf05f4c1ea)

`search_files("*judge*")` matched 217 files. The tool returned a 3,000
character prefix, the transcript rendered 800 of that, and the visible
nine entries happened to be documentation because of directory
enumeration order. No layer said a slice had been taken, so cognition
reasonably inferred "judge may just be documentation" — every source
file that defines the thing fell outside the aperture, invisibly.

Same class as the April-window and 65.6% episodes: true of the slice,
false of the world, with no marker that a slice exists.

THE INVARIANT

    Every bounded evidence view must state whether it is complete.

A consumer must always be able to distinguish "no matching evidence
exists" from "matching evidence may exist outside what I was shown".

This helper is the one place the marker is written, so every truncation
site renders the same legible shape and a reader (or a test) can find
them all. It never mutates the underlying content — the full bytes stay
wherever they live; only the VIEW carries the marker.
"""
from __future__ import annotations

TRUNCATION_MARKER_PREFIX = "[TRUNCATED — showing "

# The character budget a successful tool result is rendered into before
# it reaches the planner — the cognition that decides the next action.
# Defined here, and imported by BOTH the producer (action_engine, which
# sizes its evidence window to fit) and the consumer (brain_loop, which
# applies it), because when those two numbers drifted apart the
# producer advertised 5,000 characters, the planner received 1,283, and
# a continuation offset computed from the producer's number skipped
# 3,717 characters nobody had read. One definition, or the gap returns.
PLANNER_EVIDENCE_BUDGET = 1500


def bounded(text: str, cap: int) -> str:
    """Return `text` unchanged if it fits, else a head-preserving slice
    whose counted marker sits INSIDE the cap.

    The result never exceeds `cap` characters: downstream char budgets
    (working-set allocators, prompt budgets) rely on truncate-to-limit,
    and the first version of this helper broke them by appending the
    marker beyond the cap. For caps too small to hold the full marker, a
    compact `…[+N]` form is used; only for degenerate caps (too small
    for even that) does a bare slice remain.
    """
    text = text or ""
    if cap <= 0 or len(text) <= cap:
        return text
    total = len(text)

    # Full marker, sized after we know how much text it displaces.
    # Two passes because the digit-widths of `kept` depend on the marker
    # length; the second pass is always consistent.
    for _ in range(2):
        marker = (
            f"\n{TRUNCATION_MARKER_PREFIX}{{kept}} of {total} characters; "
            f"{{omitted}} omitted]"
        )
        approx = len(marker) + 8          # digit headroom
        kept = cap - approx
        if kept > 0:
            final = (
                f"\n{TRUNCATION_MARKER_PREFIX}{kept} of {total} characters; "
                f"{total - kept} omitted]"
            )
            if kept + len(final) <= cap:
                return text[:kept] + final

    compact = f"…[+{total - cap} more]"
    if cap > len(compact) + 4:
        kept = cap - len(compact)
        return text[:kept] + compact
    return text[:cap]


def is_truncated_view(text: str) -> bool:
    return TRUNCATION_MARKER_PREFIX in (text or "") or "…[+" in (text or "")


def page_window(text: str, *, offset: int, total: int, metadata: str = "",
                cap: int = PLANNER_EVIDENCE_BUDGET) -> tuple[str, dict]:
    """Fit a contiguous extracted prefix and its coverage inside one percept."""
    take = min(len(text), cap)
    while True:
        end = offset + take
        more = end < total
        header = (f"[PAGE COVERAGE] total_chars={total} returned_chars={take} offset={offset} "
                  f"next_offset={end if more else 'none'} truncated={str(more).lower()}{metadata}\n")
        if len(header) + take <= cap:
            return header + text[:take], dict(
                total_chars=total, returned_chars=take, offset=offset,
                next_offset=end if more else None, truncated=more,
            )
        if len(header) > cap:
            raise ValueError("Page coverage exceeds the evidence budget")
        take = cap - len(header)


def page_prefix(view: str):
    """Re-page a serialized fetch result when a later context is smaller.

    Count document characters only. No number in the untrusted body or title
    can override the leading coverage fields supplied by the handler.
    """
    import re

    header, sep, text = view.partition("\n")
    match = re.fullmatch(
        r"\[PAGE COVERAGE\] total_chars=(\d+) returned_chars=(\d+) offset=(\d+) "
        r"next_offset=(?:\d+|none) truncated=(?:true|false)(.*)", header,
    )
    if not sep or not match or int(match[2]) != len(text):
        return None
    total, offset = int(match[1]), int(match[3])

    def render(n, cap=PLANNER_EVIDENCE_BUDGET):
        return page_window(text[:n], offset=offset, total=total, metadata=match[4], cap=cap)[0]

    def receipt(n):
        return f"fetch_url omitted {len(text) - n} characters at context boundary. Resume at offset={offset+n}."

    return len(text), render, receipt
