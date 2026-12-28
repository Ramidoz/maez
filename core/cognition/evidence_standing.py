# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Evidence standing — authorship, exposure ancestry and proven derivation
for recalled artifacts.

Owner ruling 2026-09-11 (Self-Authored Recall Standing):

    A Maez-authored artifact may be autobiographically recallable without
    becoming independent lived evidence for the proposition it expresses.

Three relations, computed here and nowhere else, and never conflated:

* **authorship** — who produced the artifact, read from the stored row's
  own metadata (`type`, `provenance_source`, `delivered_text_origin`).
  Never from the text. An exchange row is a container with an owner line
  (owner-authored testimony) and a Maez line whose author is whatever the
  delivery record says (model, substrate, or unknown).
* **exposure ancestry** — which artifacts were DELIVERED into the cognition
  that produced this row, from the producing turn's delivery receipt
  (`evidence_ancestry_index`). A delivery receipt establishes exposure,
  not derivation: selected/delivered evidence does not by itself establish
  influence. An exposure link renders as "produced while [E#] was in view;
  evidential independence not established". No record → unknown.
* **proven derivation** — reserved for producer contracts that name their
  source artifacts as derivation inputs (today: a daily consolidation's
  `promoted_from`). Only proven derivation collapses an item into a parent
  evidential root.

Counts are reported separately; there is no single root total while any
ancestry is unresolved. Nothing here names a phrase, a topic, or a style.
"""
from __future__ import annotations

from dataclasses import dataclass

# authorship
AUTHOR_SELF = "self_authored"
AUTHOR_OWNER = "owner_authored"
AUTHOR_SUBSTRATE = "substrate"
AUTHOR_MIXED = "mixed"
AUTHOR_EXTERNAL = "external"
AUTHOR_COVENANT = "covenant"
AUTHOR_UNKNOWN = "unknown"

LINE_SELF = "self_authored"
LINE_SUBSTRATE = "substrate"
LINE_UNKNOWN = "unknown"

# ancestry resolution
RES_INDEPENDENT_BY_CLASS = "independent_by_class"
RES_PROVEN_DERIVATIVE = "proven_derivative"
RES_DERIVATIVE_SOURCES_ABSENT = "derivative_sources_absent"
RES_EXPOSURE_LINKED = "exposure_linked"
# post-budget: the exposure is recorded, but every in-view ancestor was
# budgeted out of the delivered frame — no label may be rendered for it
RES_EXPOSURE_LINKED_UNDELIVERED = "exposure_linked_undelivered"
# post-budget: proven derivation whose every named source was budgeted out
RES_DERIVATIVE_SOURCES_UNDELIVERED = "derivative_sources_undelivered"
RES_EXPOSURE_RECORDED_UNLINKED = "exposure_recorded_unlinked"
RES_EXPOSURE_UNKNOWN = "exposure_unknown"
RES_COVENANT = "covenant"
RES_UNKNOWN_AUTHORSHIP = "unknown_authorship"

# Row kinds whose producer is Maez itself (the daemon's own reasoning,
# consolidations, journals, opinions). A row kind, not a sentence.
_SELF_ROW_TYPES = frozenset({
    "reasoning", "dream", "daily_consolidation",
    "proactive_opinion", "wondering_advance", "core_memory",
})
_SELF_PROVENANCE = frozenset({"introspection", "self_web_claim"})
_CONTAINER_ROW_TYPES = frozenset({"telegram_exchange"})
_OWNER_PROVENANCE = "user_utterance"
_EXTERNAL_PROVENANCE = frozenset({"external_web", "connector", "frontier_consult"})
_COVENANT_PROVENANCE = "system"
_MODEL_ORIGINS = frozenset({"model_output", "model_rewritten", "model_output_with_substrate_support"})
_SUBSTRATE_PREFIX = "substrate_"

# Producer contracts that name their derivation inputs by artifact id.
# Keyed by the metadata field that carries the ids.
DERIVATION_CONTRACTS = ("promoted_from",)


@dataclass(frozen=True)
class Authorship:
    kind: str                     # self_authored | owner_authored | substrate | mixed | external | covenant | unknown
    maez_line: str | None = None  # for mixed containers: self_authored | substrate | unknown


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
    if rt in _CONTAINER_ROW_TYPES:
        if ps and ps not in (_OWNER_PROVENANCE, *_SELF_PROVENANCE):
            return Authorship(AUTHOR_UNKNOWN)
        return Authorship(AUTHOR_MIXED, _maez_line_author(delivered_text_origin))
    if ps == _OWNER_PROVENANCE:
        return Authorship(AUTHOR_OWNER)
    if ps in _SELF_PROVENANCE or rt in _SELF_ROW_TYPES:
        if ps == _COVENANT_PROVENANCE:
            return Authorship(AUTHOR_COVENANT)
        if ps and ps not in _SELF_PROVENANCE:
            if ps in _EXTERNAL_PROVENANCE:
                return Authorship(AUTHOR_EXTERNAL)
            return Authorship(AUTHOR_UNKNOWN)
        return Authorship(AUTHOR_SELF)
    if ps in _EXTERNAL_PROVENANCE:
        return Authorship(AUTHOR_EXTERNAL)
    if ps == _COVENANT_PROVENANCE:
        return Authorship(AUTHOR_COVENANT)
    if str(delivered_text_origin or "").startswith(_SUBSTRATE_PREFIX):
        return Authorship(AUTHOR_SUBSTRATE)
    return Authorship(AUTHOR_UNKNOWN)


def is_maez_authored(kind: str | None, maez_line: str | None) -> bool:
    return kind == AUTHOR_SELF or (kind == AUTHOR_MIXED and maez_line == LINE_SELF)


def is_proven_independent(kind: str | None, resolution: str | None) -> bool:
    return resolution == RES_INDEPENDENT_BY_CLASS


# --------------------------------------------------------------------------
# model-visible standing
# --------------------------------------------------------------------------
def authorship_segment(kind: str | None, maez_line: str | None) -> str:
    """The standing a rendered item carries. Empty when nothing is known
    about the artifact (no row in hand), and empty for external/covenant,
    which the origin-trust label already carries."""
    if kind is None:
        return ""
    if kind == AUTHOR_SELF:
        return (" · authorship: Maez (self-authored historical speech) — what Maez said or "
                "thought then; not an observation, not independent evidence of what it describes")
    if kind == AUTHOR_OWNER:
        return " · authorship: owner-authored testimony"
    if kind == AUTHOR_SUBSTRATE:
        return " · authorship: substrate-delivered, not Maez's words"
    if kind == AUTHOR_MIXED:
        if maez_line == LINE_SELF:
            line = "self-authored historical speech (what Maez said then), not independent evidence"
        elif maez_line == LINE_SUBSTRATE:
            line = "substrate-delivered, not Maez's words, not independent evidence"
        else:
            line = "authorship unknown, not independent evidence"
        return f" · authorship: owner line — owner-authored testimony; Maez line — {line}"
    if kind == AUTHOR_UNKNOWN:
        return " · authorship: unknown"
    return ""


def _labels(labels) -> str:
    return ", ".join(f"[{l}]" for l in labels)


def ancestry_segment(resolution: str | None, in_view_labels=(), derived_from_labels=(),
                     derivation_contract: str | None = None) -> str:
    if resolution == RES_PROVEN_DERIVATIVE and derived_from_labels:
        return (f" · derived from {_labels(derived_from_labels)} (contract: {derivation_contract}); "
                f"one evidential root with {_labels(derived_from_labels)}")
    if resolution == RES_DERIVATIVE_SOURCES_UNDELIVERED:
        # never longer than the shortest provisional derivation text (budget safety)
        return f" · derived (contract: {derivation_contract}) from an artifact not in this frame"
    if resolution == RES_DERIVATIVE_SOURCES_ABSENT:
        return (f" · proven derivation recorded (contract: {derivation_contract}); "
                "sources not in this set; evidential independence not established")
    if resolution == RES_EXPOSURE_LINKED and in_view_labels:
        return (f" · produced while {_labels(in_view_labels)} was in view; "
                "evidential independence not established")
    if resolution == RES_EXPOSURE_LINKED_UNDELIVERED:
        # never longer than the shortest provisional exposure text (budget safety)
        return " · produced with an earlier artifact in view; independence not established"
    if resolution == RES_EXPOSURE_RECORDED_UNLINKED:
        return (" · exposure ancestry: recorded; none of this set was in view; "
                "evidential independence not established")
    if resolution == RES_EXPOSURE_UNKNOWN:
        return " · exposure ancestry: unknown"
    return ""


STANDING_INSTRUCTION = (
    "Some [E#] carry 'authorship:'. A self-authored Maez line is what Maez said or "
    "thought at that time: cite it as Maez's earlier words or interpretation, never as a "
    "present observation, as independent evidence that what it describes is or was true, "
    "or as corroboration of another self-authored item. 'produced while [E#] was in view' "
    "records exposure only: that item was delivered into the cognition that produced this "
    "one; it does not make the two one fact, and their independence is not established. "
    "'derived from [E#]' records a producer contract that names its sources: those are one "
    "evidential root. 'exposure ancestry: unknown' means no producing record exists; assume "
    "nothing either way."
)


# --------------------------------------------------------------------------
# ancestry resolution
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class AncestryStanding:
    resolution: str
    in_view_ids: tuple = ()
    in_view_labels: tuple = ()
    derived_from_ids: tuple = ()
    derived_from_labels: tuple = ()
    derivation_contract: str | None = None


def finalize_against_delivered(items) -> dict:
    """Post-budget pass. Map durable_id -> AncestryStanding recomputed
    against EXACTLY the delivered items. Complete `in_view_ids` /
    `derived_from_ids` are kept; labels come only from delivered items;
    an item whose every ancestor was budgeted out keeps the fact of
    exposure (or derivation) without any label. Nothing is added, no
    relation is upgraded: exposure stays exposure.
    """
    by_id = {str(i.durable_id): i for i in items}
    out: dict[str, AncestryStanding] = {}
    for i in items:
        did = str(i.durable_id)
        res = getattr(i, "ancestry_resolution", None)
        if res in (RES_EXPOSURE_LINKED, RES_EXPOSURE_LINKED_UNDELIVERED):
            ids = tuple(getattr(i, "in_view_ids", ()) or ())
            delivered = tuple(v for v in ids if v in by_id)
            out[did] = AncestryStanding(
                RES_EXPOSURE_LINKED if delivered else RES_EXPOSURE_LINKED_UNDELIVERED,
                in_view_ids=ids, in_view_labels=tuple(by_id[v].local_label for v in delivered))
        elif res in (RES_PROVEN_DERIVATIVE, RES_DERIVATIVE_SOURCES_UNDELIVERED):
            ids = tuple(getattr(i, "derived_from_ids", ()) or ())
            delivered = tuple(v for v in ids if v in by_id)
            out[did] = AncestryStanding(
                RES_PROVEN_DERIVATIVE if delivered else RES_DERIVATIVE_SOURCES_UNDELIVERED,
                derived_from_ids=ids, derived_from_labels=tuple(by_id[v].local_label for v in delivered),
                derivation_contract=getattr(i, "derivation_contract", None))
    return out


def resolve_ancestry(items, index) -> dict:
    """Map durable_id -> AncestryStanding for one working set.

    `items` expose durable_id, local_label, authorship, maez_line_authorship,
    ancestry_key, derivation_contract, derivation_source_ids.
    `index.parents_of(key)` returns an object with `delivered_ids` or None.

    Proven derivation (a contract naming sources) is the only relation
    that joins two items into one root. Exposure (a delivery receipt) is
    recorded as exposure and nothing more. Siblings sharing a parent are
    never joined to each other.
    """
    by_id = {str(i.durable_id): i for i in items}
    out: dict[str, AncestryStanding] = {}
    for i in items:
        did = str(i.durable_id)
        kind = getattr(i, "authorship", None)
        line = getattr(i, "maez_line_authorship", None)
        if kind == AUTHOR_COVENANT:
            out[did] = AncestryStanding(RES_COVENANT)
            continue
        if kind == AUTHOR_UNKNOWN or (kind == AUTHOR_MIXED and line != LINE_SELF):
            out[did] = AncestryStanding(RES_UNKNOWN_AUTHORSHIP)
            continue
        if not is_maez_authored(kind, line):
            out[did] = AncestryStanding(RES_INDEPENDENT_BY_CLASS)
            continue
        contract = getattr(i, "derivation_contract", None)
        sources = tuple(str(x) for x in (getattr(i, "derivation_source_ids", None) or ()))
        if contract and sources:
            present = tuple(s for s in sources if s in by_id and s != did)
            if present:
                out[did] = AncestryStanding(
                    RES_PROVEN_DERIVATIVE, derived_from_ids=present,
                    derived_from_labels=tuple(by_id[s].local_label for s in present),
                    derivation_contract=contract)
            else:
                out[did] = AncestryStanding(RES_DERIVATIVE_SOURCES_ABSENT, derivation_contract=contract)
            continue
        key = getattr(i, "ancestry_key", None)
        parents = index.parents_of(key) if (key and index is not None) else None
        if parents is None:
            out[did] = AncestryStanding(RES_EXPOSURE_UNKNOWN)
            continue
        in_view = tuple(p for p in parents.delivered_ids if p in by_id and p != did)
        if in_view:
            out[did] = AncestryStanding(
                RES_EXPOSURE_LINKED, in_view_ids=in_view,
                in_view_labels=tuple(by_id[p].local_label for p in in_view))
        else:
            out[did] = AncestryStanding(RES_EXPOSURE_RECORDED_UNLINKED)
    return out


def standing_summary(items) -> dict:
    """Separate counts. No single root total is reported while any
    ancestry is unresolved — that number would be a guess."""
    res = [getattr(i, "ancestry_resolution", None) for i in items]
    self_items = [i for i in items if is_maez_authored(getattr(i, "authorship", None), getattr(i, "maez_line_authorship", None))]
    return {
        "schema_version": "evidence_standing.v2",
        "standing_bearing_items": sum(1 for i in items if getattr(i, "authorship", None) is not None),
        "proven_independent_roots": sum(1 for r in res if r == RES_INDEPENDENT_BY_CLASS),
        "self_authored_items": len(self_items),
        "exposure_linked_items": sum(1 for r in res if r in (RES_EXPOSURE_LINKED, RES_EXPOSURE_LINKED_UNDELIVERED)),
        "exposure_ancestor_undelivered_items": sum(1 for r in res if r == RES_EXPOSURE_LINKED_UNDELIVERED),
        "proven_derivative_items": sum(1 for r in res if r == RES_PROVEN_DERIVATIVE),
        "derivative_source_undelivered_items": sum(1 for r in res if r == RES_DERIVATIVE_SOURCES_UNDELIVERED),
        "independence_unknown_items": sum(
            1 for r in res if r in (RES_EXPOSURE_UNKNOWN, RES_EXPOSURE_RECORDED_UNLINKED,
                                    RES_DERIVATIVE_SOURCES_ABSENT, RES_DERIVATIVE_SOURCES_UNDELIVERED,
                                    RES_UNKNOWN_AUTHORSHIP)),
        "no_producing_trace_items": sum(1 for r in res if r == RES_EXPOSURE_UNKNOWN),
        "covenant_items": sum(1 for r in res if r == RES_COVENANT),
    }
