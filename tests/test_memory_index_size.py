# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The session index is a hook, not the memory — and it must stay loadable.

SCOPE, stated first because the file name invites a broader reading: this proves
DEVELOPMENT-ASSISTANT memory-index hygiene only — the byte size of MEMORY.md in
the Claude assistant's own memory directory, and that its pointers resolve. It
establishes NOTHING about Maez's runtime memory, autobiographical continuity,
retrieval quality, or developmental transfer. Raised by the 2026-09-05 external
audit, and correct: the commit that added this was titled "verify memory graph",
which reads wider than what is verified here.

MEMORY.md is read into context at the start of every session. Past a loader cap
of 24,400 bytes it is TRUNCATED, and entries fall out silently: no error, and no
warning to the session that is now missing them. On 2026-09-04 it stood at
25,905 bytes, so an unknown tail was already being dropped.

    The index should remember what the next session must not get wrong.
    The bodies should remember how we learned it.

The ceiling is 20,000, deliberately below the cap, so one ordinary session of
additions cannot push a load-bearing entry over the edge.

THE MEMORY STORE LIVES OUTSIDE THIS REPO. A fresh clone must not fail merely
because the store is absent, and must not silently PASS either — absence is
reported as an explicit skip naming the path that was checked. Nothing here
creates the directory: a test that conjured the store to satisfy itself would
be asserting against its own artifact.

REACHABILITY IS TRANSITIVE. A body counts as reachable if the index names it,
or if anything reachable from the index names it. That is what lets a thematic
catalog body be introduced later without the top-level index having to list
every filename forever.

TWO NAMING CONVENTIONS ARE BOTH CORRECT. Files are underscored
(`feedback_hardcode_organs_not_opinions.md`); bodies link by the target's
frontmatter `name:` slug, which is kebab-case (`[[feedback-hardcode-organs-not-opinions]]`).
A first version of this test compared link text to filename stems and reported
96 "dangling" pointers, every one of which resolved fine. Resolution goes
through an alias map over both forms.

Unresolved links INSIDE bodies are not failures: the memory format says a
`[[name]]` with no matching file yet is legitimate — it marks something worth
writing later. Only the INDEX must not dangle, because the index is what gets
loaded and a lie there is read every session.
"""
import os
import pathlib
import re

import pytest

CEILING = 20_000
LOADER_CAP = 24_400

_LINK = re.compile(r"\[\[([^\]|]+)")


def memory_dir() -> pathlib.Path:
    """Resolve the store without inventing it. Env override wins, for CI."""
    override = os.environ.get("MAEZ_MEMORY_DIR", "").strip()
    if override:
        return pathlib.Path(override)
    return pathlib.Path.home() / ".claude" / "projects" / "-home-rohit-maez" / "memory"


def index_path() -> pathlib.Path:
    return memory_dir() / "MEMORY.md"


def _links(text: str) -> set:
    return {r for r in _LINK.findall(text) if not r.startswith("..")}


def _frontmatter_name(text: str) -> str:
    for line in text.splitlines()[:12]:
        if line.startswith("name:"):
            return line.split(":", 1)[1].strip()
    return ""


def alias_map(bodies: dict) -> dict:
    """Every way a body can legitimately be addressed -> its file stem."""
    out = {}
    for stem, text in bodies.items():
        out[stem] = stem
        declared = _frontmatter_name(text)
        if declared:
            out[declared] = stem
    return out


def over_ceiling(size: int) -> bool:
    """Extracted so the check is testable, not merely true of today's file."""
    return size > CEILING


def reachable_from(index_text: str, bodies: dict, aliases=None) -> set:
    """Transitive closure of [[links]] from the index, in file-stem terms.

    Unknown names are dropped rather than raising: inside a body they are
    forward references, which the memory format explicitly permits.
    """
    alias = aliases if aliases is not None else {k: k for k in bodies}
    seen, frontier = set(), {alias.get(n) for n in _links(index_text)}
    frontier.discard(None)
    while frontier:
        stem = frontier.pop()
        if stem in seen:
            continue
        seen.add(stem)
        nxt = {alias.get(n) for n in _links(bodies.get(stem, ""))}
        nxt.discard(None)
        frontier |= nxt - seen
    return seen


_store = memory_dir()
_missing = pytest.mark.skipif(
    not index_path().exists(),
    reason=f"memory store unavailable at {_store} (set MAEZ_MEMORY_DIR to point at it)",
)


# ------------------------------------------------- checks that run anywhere

def test_the_ceiling_leaves_real_headroom_below_the_loader_cap():
    assert LOADER_CAP - CEILING >= 4_000


def test_the_size_check_rejects_an_oversized_index():
    assert over_ceiling(CEILING + 1)
    assert over_ceiling(25_905)          # the size that caused the truncation
    assert not over_ceiling(CEILING)


def test_reachability_is_transitive_not_merely_direct():
    """A catalog body may stand between the index and what it lists."""
    bodies = {"catalog": "see [[deep_one]] and [[deep_two]]",
              "deep_one": "", "deep_two": "", "stranded": ""}
    found = reachable_from("start at [[catalog]]", bodies)
    assert {"catalog", "deep_one", "deep_two"} <= found
    assert "stranded" not in found


def test_reachability_terminates_on_a_link_cycle():
    bodies = {"a": "[[b]]", "b": "[[a]]"}
    assert reachable_from("[[a]]", bodies) == {"a", "b"}


# ------------------------------------------- checks that need the real store

@_missing
def test_the_live_index_is_under_the_ceiling():
    size = len(index_path().read_bytes())
    assert not over_ceiling(size), (
        f"MEMORY.md is {size} bytes (ceiling {CEILING}). Prune the INDEX, not "
        "the bodies: cut experiment narratives, ephemeral operational facts, "
        "and repeated formulations of one doctrine."
    )


@_missing
def test_no_index_pointer_dangles():
    """A dangling pointer in the INDEX is a lie that is read every session."""
    d = memory_dir()
    bodies = {p.stem: p.read_text(encoding="utf-8")
              for p in d.glob("*.md") if p.name != "MEMORY.md"}
    alias = alias_map(bodies)
    named = _links(index_path().read_text(encoding="utf-8"))
    assert not (named - set(alias)), f"dangling: {sorted(named - set(alias))}"


@_missing
def test_no_body_is_stranded_from_the_index():
    d = memory_dir()
    bodies = {p.stem: p.read_text(encoding="utf-8")
              for p in d.glob("*.md") if p.name != "MEMORY.md"}
    index_text = index_path().read_text(encoding="utf-8")
    stranded = set(bodies) - reachable_from(index_text, bodies, alias_map(bodies))
    assert not stranded, f"stranded (unreachable from the index): {sorted(stranded)}"
