# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Producer-specific nominations, separate from the construction catalogue.

The existing web/history route remains gated as before. Closed list/detail
metadata is now independently nominatable, without importing a provider or
claiming operational success. A bound declaration is not authorization or proof
that a network/provider works. The full catalogue describes unavailable and
conditional interfaces too; only this producer's eligible nominations appear
here. No quiet or uncertainty phrase is a trigger.
"""
from __future__ import annotations

from dataclasses import dataclass

# EFFECT CLASSES. The architecture names all five so a later arm — frontier
# consultation, sandbox tooling, a physical body — is described rather than
# retrofitted. v0 DECLARES only the read class; naming the others here is not
# shipping them.
EFFECT_READ = "read"
EFFECT_WRITE = "write"
EFFECT_EXTERNAL_COMMUNICATION = "external_communication"
EFFECT_PHYSICAL_ACTUATION = "physical_actuation"
EFFECT_COMPUTE = "compute"


@dataclass(frozen=True)
class CapabilityEntry:
    """One limb, described truthfully or not described at all."""

    capability: str
    reachable: bool
    authority: str
    effect_class: str
    returns: str
    evidence_semantics: str
    constraints: str


# ---------------------------------------------------------------------------
# Existing read-nomination contract, extended with pure construction metadata.
#
# The architecture must be general; the implementation is not. Nothing is added
# here because the registry contains it, and nothing is added because the
# manifest COULD represent it.
# ---------------------------------------------------------------------------
V0_DECLARED = (
    CapabilityEntry('capability_discover',False,'construction metadata only; no authority granted',
                    EFFECT_READ,'paged source contracts','local_capability_contract / not identity or authority',
                    'list/detail only; operational availability unknown; no provider probing'),
    CapabilityEntry('technical_history',False,'explicit active host snapshot grant required',
        'read','complete bounded recorded RAM window','recorded_only / UNKNOWN, not verified sensor truth',
        'params: {"operation":"recorded_ram_window_v1"}; host selects source/window; optional; no live DB'),
    CapabilityEntry(
        capability="web_search",
        reachable=False,          # decided by the probe, never by this literal
        authority="tier 0 — read-only, executes without owner approval",
        effect_class=EFFECT_READ,
        returns="search result snippets written by strangers",
        evidence_semantics="external_web / untrusted — what a page SAYS, "
                           "never what is true, and never something you knew",
        constraints="Set params.subject_kind=public_topic. Use minimal terms. Omit private text, personal details and "
                    "third-party identities. Results may be stale, wrong or absent",
    ),
    CapabilityEntry(
        capability="fetch_url",
        reachable=False,
        authority="tier 0 — read-only, executes without owner approval",
        effect_class=EFFECT_READ,
        returns="the text of one page you name",
        evidence_semantics="external_web / untrusted — the page's own claim "
                           "about itself and the world",
        constraints="Public http/https url. Set params.subject_kind=public_topic. Offset defaults to 0. To continue, "
                    "repeat the url with offset=next_offset. max_chars is an upper bound.",
    ),
)


def declared_capability_names() -> frozenset:
    return frozenset(d.capability for d in V0_DECLARED)


def build_manifest(*, producer_id: str, probe, include_effects=True) -> tuple:
    """The limbs this producer actually has, in this process, right now.

    `probe(capability) -> bool` checks binding/dependencies without an action.
    A capability the probe cannot confirm is OMITTED rather than listed as
    unreachable: an entry that says "you have this arm but it does not work"
    invites a nomination that can only fail.
    """
    del producer_id  # v0 declares one set; the parameter keeps the seam honest
    live = []
    for decl in V0_DECLARED:
        if not include_effects and decl.capability!='capability_discover':
            continue
        try:
            ok = bool(probe(decl.capability))
        except Exception:
            ok = False
        if ok:
            live.append(CapabilityEntry(
                capability=decl.capability,
                reachable=True,
                authority=decl.authority,
                effect_class=decl.effect_class,
                returns=decl.returns,
                evidence_semantics=decl.evidence_semantics,
                constraints=decl.constraints,
            ))
    # Added safe handler contracts come from the engine, not another name list.
    # include_effects controls the pre-existing external-web/history lane only;
    # public-provider additions follow that external-read flag, local scoped
    # source/service metadata does not acquire a fabricated owner context.
    from core.cognition import capability_discovery as discovery
    present={e.capability for e in live};legacy=declared_capability_names()
    engine=getattr(probe,'engine',None)
    additional=discovery.registry(engine) if engine is not None else {}
    for name,row in additional.items():
        if name in legacy or name in present or row['ambient_route']!='direct':continue
        if not include_effects and row.get('family')=='public-provider':continue
        if not probe(name):continue
        live.append(CapabilityEntry(name,True,'existing native authority/aperture checks remain; not a grant',
            EFFECT_READ,'native returned observation or explicit refusal/unavailable',
            ('scope_only=true, excluded and unread sources unassessed'
             if row.get('family') == 'scoped-source-read'
             else 'actual action result; source claims are not automatically truth'),
            '; '.join(row.get('prerequisites',()))))
    return tuple(live)


def engine_probe(engine):
    """A probe that exercises the real path: bound method + importable deps.

    Stops before egress on purpose. See the module docstring.
    """
    def _probe(capability: str) -> bool:
        from core.cognition import capability_discovery as discovery
        if capability not in declared_capability_names():
            decision=discovery.route(engine,capability,mode='ambient')
            return decision['selectable'] and decision['route']=='direct'
        if not callable(getattr(engine, capability, None)):
            return False
        if not callable(getattr(engine, f"_do_{capability}", None)):
            return False
        try:
            if capability == "capability_discover":
                return True  # bound pure handler only; no dependency/provider import
            if capability == "technical_history":
                from core.cognition import permissioned_history
                return permissioned_history.advertisable()
            if capability == "web_search":
                from skills.web_search import search  # noqa: F401
            elif capability == "fetch_url":
                from core.egress.external_fetch import fetch_text  # noqa: F401
            else:
                return False
        except Exception:
            return False
        return True
    _probe.engine=engine  # construction metadata only, no provider/config read
    return _probe


def render_manifest(entries) -> str:
    """The block Maez reads. Its own body, described to it.

    Declining is stated as an outcome, not as a fallback, because a manifest
    that only describes acting is an instruction to act. It is stated WITHOUT a
    frequency: "most cycles will nominate nothing at all" was here, and a
    prediction about how often Maez acts is not a fact about Maez's body. It
    describes expected behaviour, which is the substrate leaning on the choice
    from the quiet side — the mirror image of a curiosity trigger, and no more
    descriptive for pointing at inaction.
    """
    rows = list(entries or ())
    if not rows:
        return (
            "CAPABILITIES AVAILABLE TO YOU THIS CYCLE:\n"
            "  (none are wired from here right now)\n"
        )
    lines = ["CAPABILITIES AVAILABLE TO YOU THIS CYCLE:"]
    for e in rows:
        lines.append(f"  • {e.capability} — {e.authority}")
        lines.append(f"      returns: {e.returns}")
        lines.append(f"      evidence: {e.evidence_semantics}")
        lines.append(f"      constraints: {e.constraints}")
    lines.append("")
    lines.append(
        "  To use one, write it in your own output on its own line:\n"
        '      TOOL_CALL: {"action":"<name>","params":{...}}\n'
        "  Nothing else invokes these. No phrase of yours is a trigger, and\n"
        "  nothing runs because you sounded uncertain — only because you\n"
        "  named it. Doing nothing is a complete and ordinary outcome."
    )
    return "\n".join(lines) + "\n"
