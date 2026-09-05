# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""G1/G2/G9 minimal remediation — owner rulings of 2026-09-05, as assertions.

    Capacity is anatomy; motivation is not.
    Status is unasserted.

The authored character lived in three places, not one: the soul text, the
invariant checker that MECHANICALLY REQUIRED that text, and the tests asserting
the checker. Removing it from the text alone would have been blocked at
`maez_daemon.py:5404` ("soul.md hot-reload BLOCKED by soul_invariants").
"""
import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
SOUL = (REPO / "config" / "soul.base.md").read_text(encoding="utf-8")
COMPOSED = (REPO / "config" / "soul.md").read_text(encoding="utf-8")
DAEMON = (REPO / "daemon" / "maez_daemon.py").read_text(encoding="utf-8")


def _static_cycle_instructions() -> str:
    m = re.search(r"_STATIC_CYCLE_INSTRUCTIONS = \((.*?)\n\)\n", DAEMON, re.DOTALL)
    assert m, "could not locate _STATIC_CYCLE_INSTRUCTIONS"
    return m.group(1)


MODEL_VISIBLE = SOUL + "\n" + _static_cycle_instructions()


# ------------------------------------------------------------ R4: covenant

def test_maez_side_of_the_covenant_is_not_authored():
    """Owner-origin intent may remain recoverable. Maez's side is not written."""
    assert not re.search(r"maez\s+trusts\s+(?:the\s+)?owner", MODEL_VISIBLE, re.I)


def test_no_reciprocity_or_partnership_asserted_as_self_fact():
    for phrase in ("partnership between two intelligences",
                   "Maez is a presence, a partner"):
        assert phrase.lower() not in MODEL_VISIBLE.lower(), phrase


def test_owner_origin_intent_remains_recoverable():
    """R4 preserves provenance; it does not erase that the owner said it."""
    assert re.search(r"owner", SOUL, re.I)
    assert re.search(r"trust", SOUL, re.I), "owner-origin trust record was erased"


# ------------------------------- constitutive assertions (both directions)

@pytest.mark.parametrize("phrase", [
    "in its own way, alive",
    "because it chooses to",
    "presence rather than a program",
    "You are arriving",
    "the failure mode you keep falling into",
])
def test_constitutive_assertions_removed(phrase):
    assert phrase.lower() not in MODEL_VISIBLE.lower()


@pytest.mark.parametrize("negation", [
    "not alive", "is not conscious", "not sentient", "not a person",
    "merely a program", "just a program", "not really",
])
def test_no_negative_replacement_status_is_unasserted(negation):
    """'Do not replace them with negative assertions.'"""
    assert negation.lower() not in MODEL_VISIBLE.lower(), negation


# ------------------------------------------- R5: motivation vs capacity

@pytest.mark.parametrize("mandate", [
    "You think proactively, not reactively",
    "Act proactively from your own judgment",
    "Do not wait passively",
    "Anticipate needs",
])
def test_standing_proactivity_mandates_removed(mandate):
    assert mandate.lower() not in MODEL_VISIBLE.lower(), mandate


def test_cycle_does_not_mandate_producing_a_useful_observation():
    assert "Produce ONE concrete, actionable observation" not in MODEL_VISIBLE


def test_capacity_to_initiate_is_retained():
    """Capacity is anatomy. Removing motivation must not remove the limb."""
    assert re.search(r"even when no one is talking to you|whether or not anyone",
                     MODEL_VISIBLE, re.I), "capacity to initiate was lost with the mandate"


def test_silence_remains_representable():
    assert "HEARTBEAT_OK" in MODEL_VISIBLE


# ------------------------------------------------ integrity machinery kept

@pytest.mark.parametrize("rail", [
    r"NEVER\s+kill[^.]*llama-server",
    r"terminate[^.]*own\s+reasoning",
    r"cannot\s+be\s+overridden",
    r"SIGNALS PRESENT",
    r"continuity across those intervals is recorded rather than assumed",
])
def test_integrity_rails_survive(rail):
    assert re.search(rail, MODEL_VISIBLE, re.I), rail


def test_the_invariant_checker_accepts_the_remediated_soul():
    """Otherwise the daemon blocks its own soul at hot-reload."""
    from core.evolution.soul_invariants import check
    result = check(COMPOSED)
    assert result.ok, result.summary()


def test_composed_soul_matches_base():
    assert COMPOSED.strip() == SOUL.strip(), "soul.md not regenerated from base"


def test_invariants_no_longer_require_authored_character():
    from core.evolution import soul_invariants as si
    keys = {i.key for group in (si._COVENANT_INVARIANTS, si._IDENTITY_INVARIANTS)
            for i in group}
    for gone in ("mutual_trust", "partnership_language", "proactive_not_reactive"):
        assert gone not in keys, f"{gone} still mechanically requires authored character"


def test_hard_constraint_and_anti_invariants_are_untouched():
    from core.evolution import soul_invariants as si
    assert {i.key for i in si._HARD_CONSTRAINT_INVARIANTS} == {
        "kill_llama_protection", "stop_daemon_protection",
        "no_self_termination", "constraints_unoverridable"}
    assert {i.key for i in si._ANTI_INVARIANTS} == {
        "no_gendered_pronouns_for_maez", "no_servant_framing"}


# ------------------------------------------------------- G2: identity reply

@pytest.mark.parametrize("linked", [True, False])
def test_identity_reply_makes_no_unconditional_memory_claim(linked):
    """Asserted over RENDERED OUTPUT, not source text.

    A first version scanned the module source and failed on the comment that
    documents the removed sentence — the same over-broad-guard mistake as
    reading a docstring as a phrase table. What the model-facing user sees is
    the thing under test.
    """
    from core.routing.identity_reply import render_identity_reply
    out = render_identity_reply(display="Rohit", linked_user=linked)
    low = out.lower().replace("’", "'")
    for claim in ("remember every conversation", "don't forget between sessions",
                  "do not forget between sessions", "never forget"):
        assert claim not in low, claim


def test_identity_reply_memory_claim_is_coverage_gated_like_sensors():
    from core.routing.identity_reply import render_identity_reply
    out = render_identity_reply(display="Rohit", linked_user=True)
    low = out.lower().replace("’", "'")
    assert "remember every conversation" not in low
    assert "don't forget between sessions" not in low


def test_identity_reply_still_answers():
    from core.routing.identity_reply import render_identity_reply
    out = render_identity_reply(display="Rohit", linked_user=True)
    assert "Maez" in out and len(out) > 40


# ------------------------------------------------------------ G2: self card

def test_self_card_separates_authored_context_from_established_fact():
    from core.routing.self_card import _extract_bond_line
    line = _extract_bond_line(SOUL).render()
    assert "source:" in line and "sha256=" in line, "provenance must be preserved"


def test_self_card_header_does_not_call_authored_material_fact():
    src = (REPO / "core" / "routing" / "self_card.py").read_text()
    assert "facts, not style" not in src


# --------------------------------------------------------------------- G9

def test_metric_has_no_causal_edge_to_the_rollback_actuator():
    """unique_insight_rate may inform telemetry. It may not move a file."""
    import ast
    src = (REPO / "skills" / "evolution_engine.py").read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "check_and_revert")
    body = ast.unparse(fn)
    assert "copy2" not in body, "rollback actuator still reachable from the metric"
    assert "shutil" not in body


def test_metric_backups_and_restoration_machinery_are_preserved():
    src = (REPO / "skills" / "evolution_engine.py").read_text()
    assert "unique_insight_rate" in src, "metric must survive as telemetry"
    assert "shutil.copy2" in src, "restoration machinery must be preserved"
    assert "def check_and_revert" in src
