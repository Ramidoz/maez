# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Authorship provenance — origin, not text, decides who spoke.

    delivered_text_origin absence may never mean model_output.
    Missing origin = UNKNOWN.
"""
import ast
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
FALLBACK = "I'm not sure about that right now."


# ------------------------------------------- grounding-audit origin mismatch

def test_shortcircuit_is_mapped_to_a_substrate_origin():
    src = (REPO / "daemon" / "maez_daemon.py").read_text()
    tree = ast.parse(src)
    found = False
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare) and "audit_outcome" in ast.unparse(n):
            u = ast.unparse(n)
            if "shortcircuit" in u and "guard_substitution" in u:
                found = True
    assert found, "shortcircuit is not mapped alongside guard_substitution"


def test_no_new_origin_vocabulary_was_invented():
    import core.cognition.delivered_origin as d
    names = {n for n in dir(d) if n.startswith("ORIGIN_")}
    assert names == {
        "ORIGIN_MODEL_OUTPUT", "ORIGIN_MODEL_OUTPUT_WITH_SUBSTRATE_SUPPORT",
        "ORIGIN_MODEL_REWRITTEN", "ORIGIN_SUBSTRATE_CANNED_REPLY",
        "ORIGIN_SUBSTRATE_ERROR_FALLBACK", "ORIGIN_SUBSTRATE_GUARD_REPLACEMENT",
        "ORIGIN_SUBSTRATE_ROLE_VIOLATION", "ORIGIN_UNKNOWN",
    }


def test_the_chosen_origin_is_already_non_maez():
    from core.cognition.delivered_origin import (
        ORIGIN_SUBSTRATE_GUARD_REPLACEMENT, NON_MAEZ_ORIGINS)
    assert ORIGIN_SUBSTRATE_GUARD_REPLACEMENT in NON_MAEZ_ORIGINS


def test_sentence_mode_is_not_mapped_to_wholesale_replacement():
    """Partial omission leaves model text standing; different authorship fact."""
    src = (REPO / "daemon" / "maez_daemon.py").read_text()
    i = src.index('"guard_substitution", "shortcircuit",')
    assert '"sentence"' not in src[i - 200:i + 200]


# ---- REQUIRED CONTROL: identical bytes, origin decides the rendering --------

@pytest.mark.parametrize("origin,is_maez", [
    ("model_output", True),
    ("substrate_guard_replacement", False),
    ("substrate_canned_reply", False),
    ("unknown", False),
])
def test_identical_bytes_render_by_origin_not_by_text(origin, is_maez):
    """The same fallback sentence must render as Maez speech only when its
    origin says a model produced it."""
    from core.cognition.delivered_origin import NON_MAEZ_ORIGINS
    assert (origin not in NON_MAEZ_ORIGINS) is is_maez, origin


def test_missing_origin_is_unknown_never_model_output():
    from core.cognition.delivered_origin import ORIGIN_UNKNOWN, NON_MAEZ_ORIGINS
    assert ORIGIN_UNKNOWN in NON_MAEZ_ORIGINS
    assert ORIGIN_UNKNOWN != "model_output"


# ------------------------------------------------- Formation eligibility

def test_a_shortcircuited_reply_cannot_reach_formation():
    """Two independent barriers: the audit-changed rail and, now, origin."""
    from core.learning.formation_runtime import eligibility_reason
    from core.cognition.delivered_origin import (
        ORIGIN_MODEL_OUTPUT, ORIGIN_SUBSTRATE_GUARD_REPLACEMENT)
    # a short-circuit always changes the text, so this rail already fired
    assert eligibility_reason(
        turn_kind="ordinary", delivered_origin=ORIGIN_MODEL_OUTPUT,
        audit_changed_output=True, role_violation=False, reply=FALLBACK)
    # and now origin refuses independently
    assert eligibility_reason(
        turn_kind="ordinary", delivered_origin=ORIGIN_SUBSTRATE_GUARD_REPLACEMENT,
        audit_changed_output=False, role_violation=False, reply=FALLBACK)


# --------------------------------------- clinical boundary positive control

def test_clinical_boundary_remains_the_positive_control():
    src = (REPO / "core" / "safety" / "clinical_boundary.py").read_text()
    assert "I care about you" in src, "crisis wording was altered"
    inbound = (REPO / "daemon" / "inbound_core.py").read_text()
    assert "ORIGIN_SUBSTRATE_CANNED_REPLY" in inbound
