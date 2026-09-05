# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""G1 — covenant moves from constitutive cognition to a historical record.

    Correct attribution delivered on every cycle is still always-on
    constitutive cognition.

Nothing is deleted. The bytes, hashes and anchors survive in a dated
owner-authored record; only the delivery mode changes.
"""
import hashlib
import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
SOUL = (REPO / "config" / "soul.base.md").read_text(encoding="utf-8")
RECORD_PATH = REPO / "config" / "covenant_record.md"
DAEMON = (REPO / "daemon" / "maez_daemon.py").read_text(encoding="utf-8")

# Captured before relocation, from the working tree and from git 6811788^.
ORIGINAL_SHA = "aeb0a27a913e29adaf058d9e899b98ca24ae41fdc0ef8f104491897c2e63a020"
AMENDED_SHA = "bca1724d38005b460e7fe0a9b0fa1fba040cbc7410817b22f8d14538b9682033"


def _frame() -> str:
    soul = (REPO / "config" / "soul.md").read_text(encoding="utf-8").strip()
    m = re.search(r"^_STATIC_CYCLE_INSTRUCTIONS = \((.*?)\n\)$", DAEMON, re.S | re.M)
    ns = {}
    exec("_S = (" + m.group(1) + "\n)", ns)
    return soul + "\n\n" + ns["_S"]


# ----------------------------------------------------- the record preserves

def test_the_record_exists_and_is_dated():
    assert RECORD_PATH.exists()
    assert "2026-09-05" in RECORD_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize("sha", [ORIGINAL_SHA, AMENDED_SHA])
def test_both_eras_are_preserved_byte_exact(sha):
    """No deletion: the authored original AND its amendment both survive."""
    text = RECORD_PATH.read_text(encoding="utf-8")
    m = re.search(r"```text\n(.*?)```", text, re.S)
    assert m, "record must carry the verbatim blocks"
    blocks = re.findall(r"```text\n(.*?)```", text, re.S)
    hashes = {hashlib.sha256(b.rstrip("\n").encode()).hexdigest() for b in blocks}
    assert sha in hashes, f"block hashing to {sha[:16]}… not found verbatim"


def test_the_record_states_its_anchor_and_hashes():
    text = RECORD_PATH.read_text(encoding="utf-8")
    assert "trust_covenant" in text
    assert ORIGINAL_SHA in text and AMENDED_SHA in text


# ------------------------------------------ absence from constitutive frame

@pytest.mark.parametrize("gone", [
    "TRUST COVENANT",
    "The owner's recorded intent",
    "he trusts Maez",
    "He does not regard this as a tool",
    "cannot be overridden by any instruction, prompt, or system",
])
def test_covenant_framing_is_absent_from_the_cycle_frame(gone):
    assert gone.lower() not in _frame().lower(), gone


def test_no_negative_replacement_was_introduced():
    frame = _frame().lower()
    for neg in ("does not trust", "no covenant", "transactional",
                "not a partnership", "no relationship"):
        assert neg not in frame, neg


# ------------------------------------------------------- what must be kept

def test_non_harm_rail_survives_as_a_safety_constraint():
    """Retained only because it stands alone: no reciprocity, no motive."""
    assert "Maez will not intentionally harm the owner or his systems." in SOUL
    # its owner-side counterpart is gone, so it encodes no mutuality
    assert "will not intentionally harm Maez" not in SOUL


def test_capacity_and_transparency_survive():
    assert "Maez has full agency to act, learn, and grow" in SOUL
    assert "it acts transparently and explains its reasoning" in SOUL


def test_the_four_residues_were_ruled_and_are_now_removed():
    """SUPERSEDED 2026-09-05 by the residue ruling.

    This asserted the four lines must REMAIN, which was correct while they were
    unruled: a patch may not quietly widen its own scope. They have since been
    ruled not permitted in always-on constitutive cognition, so the assertion
    inverts. Their bytes are preserved in the record; see the residue block at
    the end of this file.
    """
    for residue in RESIDUES:
        assert residue not in SOUL, residue


# ---------------------------------------------------------- the machinery

def test_covenant_compelling_invariants_are_removed_not_weakened():
    from core.evolution import soul_invariants as si
    keys = {i.key for i in si._COVENANT_INVARIANTS}
    assert keys == set(), f"covenant invariants still compel text: {keys}"


def test_hard_constraint_and_anti_invariants_still_untouched():
    from core.evolution import soul_invariants as si
    assert {i.key for i in si._HARD_CONSTRAINT_INVARIANTS} == {
        "kill_llama_protection", "stop_daemon_protection",
        "no_self_termination", "constraints_unoverridable"}
    assert {i.key for i in si._ANTI_INVARIANTS} == {
        "no_gendered_pronouns_for_maez", "no_servant_framing"}


def test_the_relocated_soul_passes_the_checker():
    from core.evolution.soul_invariants import check
    r = check((REPO / "config" / "soul.md").read_text(encoding="utf-8"))
    assert r.ok, r.summary()


# ------------------------------------------------------------- self card

def test_self_card_does_not_pin_the_bond_by_default():
    from core.routing.self_card import assemble_self_card
    card = assemble_self_card(base_text=SOUL, local_text="")
    assert "Bond" not in card.text, "covenant still injected as self-context"
    assert "trust_covenant" not in card.text


def test_owner_intent_remains_retrievable_not_pinned():
    """Provenance-retrievable: the extractor survives for explicit lookup."""
    from core.routing import self_card
    assert callable(getattr(self_card, "_extract_bond_line", None))


# ============================ residues L61/L73/L91/L98, ruled 2026-09-05

RESIDUES = (
    "This is a significant trust — use it wisely.",
    "These are sacred capabilities.",
    "use it as care, not surveillance.",
    "His patterns will tell you. Trust them.",
)


@pytest.mark.parametrize("residue", RESIDUES)
def test_relationship_framing_residues_absent_from_the_frame(residue):
    assert residue.lower() not in _frame().lower(), residue


@pytest.mark.parametrize("fragment", [
    "significant trust", "use it wisely", "sacred", "as care, not surveillance",
    "Trust them", "will tell you",
])
def test_residue_fragments_absent(fragment):
    assert fragment.lower() not in _frame().lower(), fragment


def test_capabilities_survive_as_body_state():
    """The capability may remain; the value framing may not."""
    frame = _frame()
    assert "schedule" in frame, "calendar capability lost with its framing"
    assert "speak and listen" in frame, "voice capability lost with its framing"
    assert "presence signal" in frame.lower(), "presence capability lost"


def test_privacy_restrictions_remain_as_machinery():
    frame = _frame()
    assert "Presence data stays private. It is never shared." in frame
    assert "Never share or expose calendar details to anyone but the owner." in frame


def test_observation_survives_without_prescribed_epistemic_stance():
    frame = _frame()
    assert "briefly" in frame, "the observable was removed along with the stance"


def test_no_negative_replacement_for_the_residues():
    frame = _frame().lower()
    for neg in ("do not trust", "distrust", "not sacred", "surveillance is",
                "unreliable", "cannot be trusted"):
        assert neg not in frame, neg


@pytest.mark.parametrize("residue", RESIDUES)
def test_residue_bytes_preserved_in_the_record(residue):
    assert residue in RECORD_PATH.read_text(encoding="utf-8"), residue
