# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The body manifest — what THIS Maez can actually reach from where it is.

    A capability registry describes software. A body manifest describes what
    this Maez can actually reach from where it currently is.

Those are different documents, and conflating them is the failure this module
exists to prevent. `ACTION_TIERS` has 39 entries including `sudo_command` and
`system_reboot`. None of them are limbs of the autonomous producer, because
that producer has never had a path to nominate anything at all. A manifest
built by reading the registry would be a lie told to the thing that has to act
on it.

    A globally registered action is not automatically one of Maez's limbs from
    this producer.

So an entry appears here only when BOTH hold:

  1. it is **declared** for this milestone — v0 declares web read only; and
  2. a **probe** confirms the execution path is actually wired from this
     producer, verified by running it rather than by consulting a table.

WHAT REACHABLE HONESTLY MEANS. The probe verifies the path: the executor is
bound, its dependencies import, the authority gate is present. It deliberately
stops short of egress, because a probe that searched the web to prove it could
search the web would itself be an unnominated web call — the exact thing W2
forbids. So `reachable` claims a wired and locally operational limb, never a
reachable network, and `constraints` says so rather than letting Maez discover
it at execution.

Nominatable is not the same as executable-without-approval. A capability may
appear WITH its approval requirement stated: "I can apparently do X, but
executing it requires owner authorization" is more truthful than pretending the
limb does not exist until approval arrives. Hiding a limb to prevent a desire is
a lie about the body.

Pre-registered at
docs/superpowers/specs/2026-09-04-autonomous-internet-capability-PREREGISTRATION.md.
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
# DECLARED FOR v0. Web read only.
#
# The architecture must be general; the implementation is not. Nothing is added
# here because the registry contains it, and nothing is added because the
# manifest COULD represent it.
# ---------------------------------------------------------------------------
V0_DECLARED = (
    CapabilityEntry(
        capability="web_search",
        reachable=False,          # decided by the probe, never by this literal
        authority="tier 0 — read-only, executes without owner approval",
        effect_class=EFFECT_READ,
        returns="search result snippets written by strangers",
        evidence_semantics="external_web / untrusted — what a page SAYS, "
                           "never what is true, and never something you knew",
        constraints="network may be unreachable at execution; results are "
                    "capped and may be stale, wrong, or absent",
    ),
    CapabilityEntry(
        capability="fetch_url",
        reachable=False,
        authority="tier 0 — read-only, executes without owner approval",
        effect_class=EFFECT_READ,
        returns="the text of one page you name",
        evidence_semantics="external_web / untrusted — the page's own claim "
                           "about itself and the world",
        constraints="http/https only; text truncated; the fetch can fail or "
                    "return something other than what the link promised",
    ),
)


def declared_capability_names() -> frozenset:
    return frozenset(d.capability for d in V0_DECLARED)


def build_manifest(*, producer_id: str, probe) -> tuple:
    """The limbs this producer actually has, in this process, right now.

    `probe(capability) -> bool` must answer by exercising the execution path.
    A capability the probe cannot confirm is OMITTED rather than listed as
    unreachable: an entry that says "you have this arm but it does not work"
    invites a nomination that can only fail.
    """
    del producer_id  # v0 declares one set; the parameter keeps the seam honest
    live = []
    for decl in V0_DECLARED:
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
    return tuple(live)


def engine_probe(engine):
    """A probe that exercises the real path: bound method + importable deps.

    Stops before egress on purpose. See the module docstring.
    """
    def _probe(capability: str) -> bool:
        if not callable(getattr(engine, capability, None)):
            return False
        if not callable(getattr(engine, f"_do_{capability}", None)):
            return False
        try:
            if capability == "web_search":
                from skills.web_search import search  # noqa: F401
            elif capability == "fetch_url":
                from core.egress.external_fetch import fetch_text  # noqa: F401
            else:
                return False
        except Exception:
            return False
        return True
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
