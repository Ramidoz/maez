# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Evidence standing — authorship and root multiplicity for recalled artifacts.

Owner ruling 2026-09-11 (Self-Authored Recall Ancestry / Multiplicity):

    A Maez-authored artifact may be autobiographically recallable without
    becoming independent lived evidence for the proposition it expresses.

Two mechanical facts are computed here and nowhere else:

* **authorship** — who produced the artifact, read from the stored row's
  own metadata (`type`, `provenance_source`, `delivered_text_origin`).
  Never from the text. An exchange row is a container with an owner line
  and a Maez line; the Maez line's author is whatever the delivery record
  says (model, substrate, or unknown).
* **root** — whether a self-authored item was produced with another item
  of the same working set in view, established only by the recorded
  delivery receipt of the turn that stored it (`evidence_ancestry_index`).
  Proven descent collapses the two into one evidential root. No record →
  UNKNOWN: never assumed independent, never guessed identical.

Nothing here names a phrase, a topic, or a style.
"""
from __future__ import annotations

from dataclasses import dataclass

AUTHOR_SELF = "self"
AUTHOR_MIXED = "mixed"
AUTHOR_EXTERNAL = "external"
AUTHOR_COVENANT = "covenant"
AUTHOR_UNKNOWN = "unknown"

LINE_SELF = "self"
LINE_SUBSTRATE = "substrate"
LINE_UNKNOWN = "unknown"

ROOT_RECEIPT_JOIN = "receipt_join"
ROOT_SELF_NO_IN_SET_ANCESTOR = "self_no_in_set_ancestor"
ROOT_UNKNOWN = "unknown"
ROOT_INDEPENDENT_BY_CLASS = "independent_by_class"
ROOT_COVENANT = "covenant"

# Row kinds whose producer is Maez itself (the daemon's own reasoning,
# consolidations, journals, opinions). A row kind, not a sentence.
_SELF_ROW_TYPES = frozenset({
    "reasoning", "dream", "daily_consolidation",
    "proactive_opinion", "wondering_advance", "core_memory",
})
_SELF_PROVENANCE = frozenset({"introspection", "self_web_claim"})
_CONTAINER_ROW_TYPES = frozenset({"telegram_exchange"})
_OWNER_PROVENANCE = "user_utterance"
_EXTERNAL_PROVENANCE = frozenset({"external_web", "connector"})
_COVENANT_PROVENANCE = "system"
_MODEL_ORIGINS = frozenset({"model_output", "model_rewritten", "model_output_with_substrate_support"})
_SUBSTRATE_PREFIX = "substrate_"


@dataclass(frozen=True)
class Authorship:
    kind: str                    # self | mixed | external | covenant | unknown
    maez_line: str | None = None  # for mixed containers: self | substrate | unknown


def _maez_line_author(delivered_text_origin: str | None) -> str:
    origin = str(delivered_text_origin or "")
    if origin in _MODEL_ORIGINS:
        return LINE_SELF
    if origin.startswith(_SUBSTRATE_PREFIX):
        return LINE_SUBSTRATE
    return LINE_UNKNOWN


def authorship_of(*, row_type, provenance_source, delivered_text_origin) -> Authorship | None:
    """Who authored a stored artifact, from its metadata alone.

    Returns None when nothing at all was declared (a legacy row with no
    kind and no provenance): the caller decides whether that is silent
    (no row in hand) or `unknown` (a row exists but says nothing).
    """
    rt = str(row_type or "")
    ps = str(provenance_source or "")
    if not rt and not ps and not delivered_text_origin:
        return None
    if rt in _CONTAINER_ROW_TYPES or ps == _OWNER_PROVENANCE:
        if ps and ps not in (_OWNER_PROVENANCE, *_SELF_PROVENANCE):
            return Authorship(AUTHOR_UNKNOWN)
        return Authorship(AUTHOR_MIXED, _maez_line_author(delivered_text_origin))
    if ps in _SELF_PROVENANCE or rt in _SELF_ROW_TYPES:
        if ps == _COVENANT_PROVENANCE:
            return Authorship(AUTHOR_COVENANT)
        if ps and ps not in _SELF_PROVENANCE:
            # a self row kind with a foreign provenance marker: say so
            if ps in _EXTERNAL_PROVENANCE:
                return Authorship(AUTHOR_EXTERNAL)
            return Authorship(AUTHOR_UNKNOWN)
        return Authorship(AUTHOR_SELF)
    if ps in _EXTERNAL_PROVENANCE:
        return Authorship(AUTHOR_EXTERNAL)
    if ps == _COVENANT_PROVENANCE:
        return Authorship(AUTHOR_COVENANT)
    return Authorship(AUTHOR_UNKNOWN)


def is_maez_authored(kind: str | None, maez_line: str | None) -> bool:
    return kind == AUTHOR_SELF or (kind == AUTHOR_MIXED and maez_line == LINE_SELF)


# --------------------------------------------------------------------------
# model-visible standing
# --------------------------------------------------------------------------
def authorship_segment(kind: str | None, maez_line: str | None) -> str:
    """The standing a rendered item carries. Empty when nothing is known
    about the artifact (no row in hand)."""
    if kind is None:
        return ""
    if kind == AUTHOR_SELF:
        return (" · authorship: Maez (self-authored) — what Maez said or thought then; "
                "not an observation, not independent evidence of what it describes")
    if kind == AUTHOR_MIXED:
        if maez_line == LINE_SELF:
            line = "self-authored (what Maez said then), not independent evidence"
        elif maez_line == LINE_SUBSTRATE:
            line = "substrate-delivered, not Maez's words, not independent evidence"
        else:
            line = "authorship unknown, not independent evidence"
        return f" · authorship: owner line — what the owner said; Maez line — {line}"
    if kind == AUTHOR_UNKNOWN:
        return " · authorship: unknown"
    return ""  # external / covenant: already carried by the origin-trust label


def root_segment(resolution: str | None, root_label: str | None, own_label: str) -> str:
    if resolution == ROOT_RECEIPT_JOIN and root_label and root_label != own_label:
        return (f" · same root as [{root_label}] — produced with [{root_label}] in view; "
                "not independent corroboration")
    if resolution == ROOT_UNKNOWN:
        return " · root: unknown"
    return ""


STANDING_INSTRUCTION = (
    "Some [E#] carry 'authorship:'. A self-authored Maez line is what Maez said or "
    "thought at that time: cite it as Maez's earlier words or interpretation, never as a "
    "present observation, as independent evidence that what it describes is or was true, "
    "or as corroboration of another self-authored item. 'same root as [E#]' means the item "
    "was produced with that item in view: together they are one root, not two. "
    "'root: unknown' means independence could not be established either way."
)


# --------------------------------------------------------------------------
# root multiplicity
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class RootStanding:
    resolution: str
    root_id: str | None        # durable id of the group head (or own id)
    root_label: str | None     # local label of the group head


def resolve_roots(items, index) -> dict:
    """Map durable_id -> RootStanding for one working set.

    `items` expose durable_id, local_label, source_type, authorship,
    maez_line_authorship, ancestry_key. `index.parents_of(key)` returns an
    object with `delivered_ids` or None. Descent is the ONLY collapsing
    relation: X collapses into Y when Y was delivered into the turn that
    stored X (transitively). Siblings that merely share a parent stay
    separate — availability is not influence.
    """
    by_id = {str(i.durable_id): i for i in items}
    parents: dict[str, frozenset | None] = {}
    out: dict[str, RootStanding] = {}

    def _is_self(i) -> bool:
        return is_maez_authored(getattr(i, "authorship", None), getattr(i, "maez_line_authorship", None))

    for i in items:
        did = str(i.durable_id)
        kind = getattr(i, "authorship", None)
        if _is_self(i):
            key = getattr(i, "ancestry_key", None)
            p = index.parents_of(key) if (key and index is not None) else None
            parents[did] = frozenset(p.delivered_ids) if p is not None else None
        elif kind == AUTHOR_COVENANT:
            out[did] = RootStanding(ROOT_COVENANT, did, i.local_label)
        elif kind == AUTHOR_UNKNOWN or (kind == AUTHOR_MIXED and getattr(i, "maez_line_authorship", None) != LINE_SELF):
            out[did] = RootStanding(ROOT_UNKNOWN, None, None)
        else:
            out[did] = RootStanding(ROOT_INDEPENDENT_BY_CLASS, did, i.local_label)

    def _head(did: str, seen: frozenset) -> tuple[str, str] | None:
        """(head_id, resolution) for a self-authored item, or None when unknown."""
        p = parents.get(did)
        if p is None:
            return None
        ancestors = [a for a in p if a in parents and a != did and a not in seen]
        if not ancestors:
            return did, ROOT_SELF_NO_IN_SET_ANCESTOR
        # follow the first provable ancestor; ties are still one root each
        a = sorted(ancestors)[0]
        up = _head(a, seen | {did})
        if up is None:
            return a, ROOT_RECEIPT_JOIN
        return up[0], ROOT_RECEIPT_JOIN

    for did in parents:
        h = _head(did, frozenset())
        if h is None:
            out[did] = RootStanding(ROOT_UNKNOWN, None, None)
        else:
            head_id, res = h
            out[did] = RootStanding(res, head_id, by_id[head_id].local_label if head_id in by_id else None)
    return out


def standing_summary(items) -> dict:
    """Counts of ROOTS, never of artifacts. Unknown is never a root."""
    self_items = [i for i in items if is_maez_authored(getattr(i, "authorship", None), getattr(i, "maez_line_authorship", None))]
    res = [getattr(i, "root_resolution", None) for i in items]
    heads = {getattr(i, "root_id", None) for i in items
             if getattr(i, "root_resolution", None) in (ROOT_RECEIPT_JOIN, ROOT_SELF_NO_IN_SET_ANCESTOR)}
    independent = sum(1 for r in res if r == ROOT_INDEPENDENT_BY_CLASS)
    return {
        "schema_version": "evidence_standing.v1",
        "standing_bearing_items": sum(1 for i in items if getattr(i, "authorship", None) is not None),
        "self_authored_items": len(self_items),
        "collapsed_into_ancestor": sum(1 for i in items if getattr(i, "root_resolution", None) == ROOT_RECEIPT_JOIN),
        "root_unknown": sum(1 for r in res if r == ROOT_UNKNOWN),
        "independent_by_class": independent,
        "covenant": sum(1 for r in res if r == ROOT_COVENANT),
        "self_authored_roots": len(heads),
        "evidential_roots": independent + len(heads),
    }
