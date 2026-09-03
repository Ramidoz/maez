# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Where an interpretation could have come from.

THE DEFECT (confirmed 2026-09-03, dreams #137-141)

    Across 12h44m of owner silence, one thing the owner said — "had some
    boba tea, thinking I will head to gym" — became nine durable rows that
    each read like a separate observation. Maez's own inference returned
    as input, was elaborated, returned again, and reached a dream as
    apparent corroboration.

        nine apparent supports, one lived root

WHAT AN EDGE MEANS

    A parent or root edge means this artifact was genuinely AVAILABLE to
    the derivation. It does not mean the parent influenced the semantics,
    supported the conclusion, or was correct.

    `authoritative_root_ids` must never be read as "evidence supporting
    this conclusion". We do not know that yet.

        Ancestry tells us where an interpretation could have come from.
        Replay tells us what actually mattered.

A MAEZ INFERENCE IS A LIVED EVENT, NOT LIVED EVIDENCE

    That Maez made an inference is an authoritative fact. The CONTENT of
    that inference does not become independent evidence because the
    inferring happened. So a derived artifact inherits its parents' roots
    rather than rooting to the inference itself.

NOTHING HERE IS RECONSTRUCTED

    Missing ancestry stays missing. No text similarity, no timestamp
    proximity, no embedding distance, no model guess may invent a parent
    or a root. Absence renders as `unknown` coverage, which is a true
    statement; a fabricated edge would not be.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, field

SCHEMA_VERSION = "root_ancestry.v1"

COVERAGE_KNOWN = "known"
COVERAGE_PARTIAL = "partial"
COVERAGE_UNKNOWN = "unknown"

# Source types whose identity is authoritative for themselves: the owner
# spoke, a sensor observed, the world was fetched. These root to themselves.
LIVED_ROOT_TYPES = frozenset({
    "telegram_exchange",
    "screen_observation",
    "world_observation",
    "page_read",
    "reddit_post",
    "tool_observation",
    "ground_truth_summary",
})

# Source types that are Maez deriving. They inherit roots; they never become
# one for their descendants.
DERIVED_TYPES = frozenset({
    "proactive_opinion",
    "reasoning",
    "dream_proposal",
    "wondering_advance",
})


@dataclass(frozen=True)
class RootAncestry:
    artifact_id: str
    derivation_kind: str
    parent_ids: tuple = ()
    authoritative_root_ids: tuple = ()
    root_coverage: str = COVERAGE_UNKNOWN
    epistemic_type: dict = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


def epistemic_type_of(meta: dict | None) -> dict:
    """Stored provenance only. Never inferred, never defaulted to a guess."""
    meta = meta or {}

    def _v(key: str) -> str:
        return str(meta.get(key) or "").strip() or "unknown"

    return {
        "type": _v("type"),
        "provenance_source": _v("provenance_source"),
        "trust_tier": _v("trust_tier"),
    }


def is_lived_root(meta: dict | None) -> bool:
    return str((meta or {}).get("type") or "") in LIVED_ROOT_TYPES


def resolve_roots(parent_ids, lookup) -> tuple[tuple, str]:
    """Transitive union of the parents' known roots.

    `lookup(artifact_id)` returns `(meta, ancestry_or_None)` or None when the
    artifact cannot be found. Unresolvable parents degrade coverage; they are
    never replaced by a guess.
    """
    roots: list[str] = []
    resolved = 0
    total = 0
    for pid in parent_ids or ():
        pid = str(pid or "")
        if not pid:
            continue
        total += 1
        found = lookup(pid)
        if not found:
            continue
        meta, ancestry = found
        if is_lived_root(meta):
            # R1: an authoritative artifact roots to itself.
            resolved += 1
            if pid not in roots:
                roots.append(pid)
            continue
        if ancestry and ancestry.get("root_coverage") == COVERAGE_KNOWN:
            # R3: inherit, never root to the deriving artifact itself.
            resolved += 1
            for rid in ancestry.get("authoritative_root_ids") or ():
                if rid not in roots:
                    roots.append(rid)
            continue
        if ancestry and ancestry.get("authoritative_root_ids"):
            for rid in ancestry["authoritative_root_ids"]:
                if rid not in roots:
                    roots.append(rid)
        # partial or missing ancestry on a derived parent: not resolved
    if total == 0:
        return tuple(roots), COVERAGE_UNKNOWN
    if resolved == total:
        return tuple(roots), COVERAGE_KNOWN
    if resolved == 0:
        return tuple(roots), COVERAGE_UNKNOWN
    return tuple(roots), COVERAGE_PARTIAL


def build(
    *, artifact_id: str, derivation_kind: str, parent_ids, lookup, meta=None
) -> RootAncestry:
    roots, coverage = resolve_roots(parent_ids, lookup)
    return RootAncestry(
        artifact_id=str(artifact_id or ""),
        derivation_kind=str(derivation_kind or ""),
        parent_ids=tuple(str(p) for p in (parent_ids or ()) if p),
        authoritative_root_ids=roots,
        root_coverage=coverage,
        epistemic_type=epistemic_type_of(meta),
    )


def effective_independent_evidence(ancestries) -> dict:
    """MEASUREMENT ONLY. Never consulted by ranking, recall or a prompt.

    Ten reflections descended from one event are still one lived root.

    A RATIO IS MEANINGLESS WITHOUT ITS COVERAGE. Historical rows carry no
    ancestry and none will be invented, so on a mixed-era window "1 root"
    really means "1 root we can currently PROVE". The coverage figures ship
    inside the same result and `summary()` refuses to render the ratio
    without them, so a reader cannot quote the number alone.
    """
    derived = 0
    roots: set = set()
    by_coverage = {COVERAGE_KNOWN: 0, COVERAGE_PARTIAL: 0, COVERAGE_UNKNOWN: 0}
    for a in ancestries or ():
        derived += 1
        cov = a.get("root_coverage") or COVERAGE_UNKNOWN
        by_coverage[cov] = by_coverage.get(cov, 0) + 1
        for rid in a.get("authoritative_root_ids") or ():
            roots.add(rid)
    eie = len(roots)
    fully = by_coverage.get(COVERAGE_KNOWN, 0)
    return {
        "derived_artifacts": derived,
        "independent_authoritative_roots": eie,
        "derivative_inflation_ratio": (derived / eie) if eie else None,
        "root_coverage_counts": by_coverage,
        "root_coverage_fraction": (fully / derived) if derived else None,
        "roots_are_provable_only": True,
    }


def summary(ancestries) -> str:
    """One line that cannot state a ratio without its coverage."""
    m = effective_independent_evidence(ancestries)
    frac = m["root_coverage_fraction"]
    pct = "n/a" if frac is None else f"{100 * frac:.0f}%"
    ratio = m["derivative_inflation_ratio"]
    ratio_s = "n/a" if ratio is None else f"{ratio:.1f}:1"
    return (
        f"known-root EIE = {m['independent_authoritative_roots']}, "
        f"derived = {m['derived_artifacts']}, "
        f"DIR = {ratio_s}, "
        f"root_coverage = {pct} "
        f"({m['root_coverage_counts']}) — roots are those currently PROVABLE, "
        f"not necessarily all that exist"
    )


# --- sink -------------------------------------------------------------

_SINK_NAME = "root_ancestry.jsonl"


def _sink_path(explicit=None):
    from pathlib import Path

    if explicit is not None:
        return Path(explicit)
    try:
        from core.infra import paths as _paths

        return Path(_paths.logs_dir()) / _SINK_NAME
    except Exception:
        return Path("logs") / _SINK_NAME


def record(ancestry: RootAncestry, *, sink_path=None) -> bool:
    """Append one ancestry record. Never raises on the producer path."""
    import json
    import logging

    try:
        path = _sink_path(sink_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(ancestry.to_dict(), sort_keys=True) + "\n")
        return True
    except Exception:  # pragma: no cover
        logging.getLogger(__name__).debug("root ancestry append skipped", exc_info=True)
        return False


def read_all(*, sink_path=None) -> list[dict]:
    """READ-ONLY. Every recorded ancestry, oldest first."""
    import json

    try:
        path = _sink_path(sink_path)
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
    except OSError:
        return []


def from_members(
    *, artifact_id: str, derivation_kind: str, members, prior=None, meta=None
) -> RootAncestry:
    """Build from an input-aperture member list.

    The apertures already carry each member's id and stored provenance, so
    ancestry costs no extra store read — and uses exactly the identities the
    producer witnessed, not a later re-query that might resolve differently.
    """
    index = {}
    parent_ids = []
    for m in members or ():
        mid = str(m.get("source_id") or m.get("row_id") or "")
        if not mid:
            continue
        parent_ids.append(mid)
        index[mid] = {
            "type": m.get("source_type"),
            "provenance_source": m.get("provenance_source"),
            "trust_tier": m.get("trust_tier"),
        }
    prior = prior or {}

    def lookup(pid):
        if pid not in index:
            return None
        return index[pid], prior.get(pid)

    return build(
        artifact_id=artifact_id,
        derivation_kind=derivation_kind,
        parent_ids=parent_ids,
        lookup=lookup,
        meta=meta,
    )
