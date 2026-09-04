# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""External web material may never become provenance-less reasoning.

2026-09-04 admitted defect: a snippet fetched by the substrate's proactive
search reflex reached model-visible cognition by direct prompt injection and
became a durable row of `type=reasoning` with **trust_tier and
provenance_source both absent** — indistinguishable from Maez's own thought.

    row 0644412c-459b-4066-a992-24964f643a37
    …[PROACTIVE SEARCH: 'what else is worth mentioning right now']
       "It is worth mentioning" is a…

This repairs provenance ONLY. It does not touch _should_search, query
extraction, cadence or any autonomous behaviour, and it rewrites no
historical row.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.cognition.cycle_packet import (
    CycleEvidenceCandidate,
    ProvenanceRefused,
    candidates_from_text,
)

ROOT = Path(__file__).resolve().parents[1]


def test_a_candidate_carries_provenance_and_trust():
    c = candidates_from_text("web_context", "a snippet", durable_prefix="p", salience=70,
                             provenance_source="external_web", trust_tier="untrusted")[0]
    assert c.provenance_source == "external_web"
    assert c.trust_tier == "untrusted"


def test_web_context_without_external_provenance_is_refused():
    """The class of the defect, not the instance: web material cannot be
    constructed without declaring where it came from."""
    with pytest.raises(ProvenanceRefused):
        candidates_from_text("web_context", "a snippet", durable_prefix="p", salience=70)


def test_web_context_may_not_claim_a_lived_trust_tier():
    with pytest.raises(ProvenanceRefused):
        candidates_from_text("web_context", "x", durable_prefix="p", salience=70,
                             provenance_source="external_web", trust_tier="lived")


def test_non_web_candidates_are_unaffected():
    c = candidates_from_text("memory_context", "ordinary", durable_prefix="p",
                             salience=10)[0]
    assert c.provenance_source == ""
    assert c.trust_tier == ""


def test_provenance_survives_into_the_model_visible_item():
    """EvidenceItem already renders origin_trust/origin_provenance; the break
    was that _to_item never populated them."""
    from core.cognition.cycle_packet import _to_item

    c = candidates_from_text("web_context", "snippet", durable_prefix="p", salience=70,
                             provenance_source="external_web", trust_tier="untrusted")[0]
    item = _to_item(c, 1)
    assert item.origin_provenance == "external_web"
    assert item.origin_trust == "untrusted"


def test_an_ordinary_item_carries_no_invented_provenance():
    from core.cognition.cycle_packet import _to_item

    c = candidates_from_text("memory_context", "ordinary", durable_prefix="p",
                             salience=10)[0]
    item = _to_item(c, 1)
    assert item.origin_provenance is None and item.origin_trust is None


def test_the_daemon_declares_provenance_at_the_web_call_site():
    """AST: the proactive-search injection must name external_web/untrusted."""
    tree = ast.parse((ROOT / "daemon/maez_daemon.py").read_text())
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        args = [a for a in node.args if isinstance(a, ast.Constant)]
        if any(getattr(a, "value", None) == "web_context" for a in args):
            found.append({k.arg: getattr(k.value, "value", None) for k in node.keywords})
    assert found, "no web_context candidate call site found"
    for kw in found:
        assert kw.get("provenance_source") == "external_web", kw
        assert kw.get("trust_tier") == "untrusted", kw


def test_the_repair_does_not_touch_the_search_reflex():
    """_should_search, its signals and cadence must be untouched by this work."""
    src = (ROOT / "daemon/maez_daemon.py").read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_should_search")
    dumped = ast.dump(fn)
    for banned in ("provenance_source", "trust_tier", "external_web"):
        assert banned not in dumped, "provenance repair must not alter the reflex"
