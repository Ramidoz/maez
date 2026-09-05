# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""F5 — Formation inference attribution, prospective only.

    A model served through the resident endpoint selected the exact span.

That is the whole historical claim, and nothing here upgrades it. These controls
govern FUTURE nominations: who invoked the inference, what was requested, what
the server said it served, and which pass it was.
"""
import ast
import hashlib
import json
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
POST = "2099-01-01T00:00:00+00:00"


@pytest.fixture
def store(tmp_path, monkeypatch):
    from core.learning import formation_runtime as fr
    p = tmp_path / "interpretation_candidates.jsonl"
    monkeypatch.setattr(fr, "_log_path", lambda: p)
    monkeypatch.setenv(fr.FORMATION_FLAG, "1")
    fr.ensure_epoch()                              # as activation does, at startup
    return p


def _rows(p):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


class _Resp:
    def __init__(self, served="qwen38-27b", pass_id="ip_" + "a" * 16, text="alpha beta"):
        self.model_served = served
        self.pass_id = pass_id
        class _M:
            content = text
        self.message = _M()


def _run(store, resp, reply="alpha beta gamma", monkeypatch=None):
    """Exercise the REAL nominator with a stubbed transport."""
    from core.learning import formation_runtime as fr
    import core.llm_client as llm
    seen = {}

    def fake_chat(**kw):
        from core.routing import brain_gateway as bg
        seen["producer"] = bg.current_producer() if hasattr(bg, "current_producer") else None
        return resp

    real = llm.chat
    llm.chat = fake_chat
    try:
        return fr.run_formation_pass(
            trace_id="t-1", reply=reply, surface="telegram_surface",
            delivered_origin="model_output", audit_changed_output=False,
            role_violation=False, turn_kind="ordinary",
            source_finalized_at=POST, model="qwen36-35b-sft",
            nominator=fr._build_nominator("qwen36-35b-sft"),
        )
    finally:
        llm.chat = real


# ------------------------------------------------- uses the REAL interface

def test_it_uses_the_repositorys_existing_attribution_interface():
    """No invented API: with_purpose + BrainPurpose, both pre-existing."""
    src = (REPO / "core" / "learning" / "formation_runtime.py").read_text()
    assert "with_purpose" in src and "BrainPurpose" in src
    from core.routing.brain_gateway import BrainPurpose, with_purpose  # noqa: F401
    tree = ast.parse(src)
    used = {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "BrainPurpose"}
    assert used <= {m.name for m in BrainPurpose}, f"invented purpose: {used}"


def test_the_scheduling_purpose_cannot_preempt_cognition():
    """Formation is strictly downstream; it must not outrank a live turn."""
    from core.routing.brain_gateway import BrainPurpose, priority_of
    assert priority_of(BrainPurpose.NEUTRAL) == 0
    assert priority_of(BrainPurpose.NEUTRAL) < priority_of(BrainPurpose.OWNER_REPLY)


# ------------------------------------------------------------- controls

def test_formation_pass_carries_non_empty_producer_attribution(store):
    row = _run(store, _Resp())
    assert row["outcome"] == "candidate_created"
    assert row["nominator_producer"] == "formation_runtime.self_nomination"


def test_requested_and_served_stay_distinct_when_they_differ(store):
    row = _run(store, _Resp(served="qwen38-27b"))
    assert row["nominator_model_requested"] == "qwen36-35b-sft"
    assert row["nominator_model_served"] == "qwen38-27b"
    assert row["nominator_model_requested"] != row["nominator_model_served"]


def test_missing_served_identity_is_unknown_never_substituted(store):
    row = _run(store, _Resp(served=""))
    assert row["nominator_model_served"] == "unknown"
    assert row["nominator_model_served"] != row["nominator_model_requested"]
    assert "qwen36-35b-sft" not in str(row["nominator_model_served"])


def test_candidate_receipt_joins_uniquely_to_the_formation_pass(store):
    row = _run(store, _Resp(pass_id="ip_0123456789abcdef"))
    assert row["nominator_pass_id"] == "ip_0123456789abcdef"
    created = [r for r in _rows(store) if r.get("outcome") == "candidate_created"]
    assert len({r["nominator_pass_id"] for r in created}) == len(created)


def test_candidate_receipt_joins_to_the_exact_finalized_source(store):
    reply = "alpha beta gamma"
    row = _run(store, _Resp(), reply=reply)
    assert row["source_artifact_id"] == "t-1"
    assert row["source_sha256"] == hashlib.sha256(reply.encode()).hexdigest()
    assert row["candidate"]["derived_in_trace_id"] == "t-1"
    assert row["candidate"]["source_finalized_at"] == POST


def test_an_unattributed_nominator_yields_unknown_not_a_guess(store):
    """An injected nominator carries no provenance; nothing is invented."""
    from core.learning.formation_runtime import run_formation_pass
    row = run_formation_pass(
        trace_id="t-2", reply="alpha beta gamma", surface="s",
        delivered_origin="model_output", audit_changed_output=False,
        role_violation=False, source_finalized_at=POST, model="cfg-name",
        nominator=lambda t, a: "alpha beta")
    assert row["nominator_model_served"] == "unknown"
    assert row["nominator_pass_id"] == "unknown"
    assert row["nominator_producer"] == "unknown"


def test_served_identity_is_never_called_verified_weights():
    """Asserted as a disclaimer plus field-name discipline.

    A raw substring ban failed on this module's own sentence saying server
    identity is NOT verified weights — the third time an over-broad text guard
    flagged the explanation instead of the claim.
    """
    src = (REPO / "core" / "learning" / "formation_runtime.py").read_text()
    low = src.lower()
    assert "not verified weights" in low, "the disclaimer is missing"
    # no field or constant may equate served identity with verification
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value.lower()
            if v.startswith("nominator_") or v.endswith("_model"):
                assert "verif" not in v and "proven" not in v, node.value


def test_the_historical_nominator_identity_field_is_not_resemanticised(store):
    """It still carries CONFIGURED identity, as it always did."""
    row = _run(store, _Resp(served="qwen38-27b"))
    assert row["nominator_identity"] == "qwen36-35b-sft"      # configured
    src = (REPO / "core" / "learning" / "formation_runtime.py").read_text()
    assert "deprecat" in src.lower(), "the ambiguous field is not formally marked"


# --------------------------------------------------------------- holds

def test_the_historical_candidate_is_unchanged():
    rows = [r for r in _rows(REPO / "logs" / "interpretation_candidates.jsonl")
            if r.get("record") != "formation_epoch"]
    assert len(rows) >= 9        # Formation is LIVE; the store may grow
    live = [r for r in rows if r.get("candidate_id") == "ic-6f026a7b8581"][0]
    assert live["nominator_identity"] == "qwen36-27b"
    assert live["candidate"]["content_digest"] == (
        "479a2be17d21a19388ff4b0458daf893dbb685e24402fb5f0617992d85c39f32")
    assert "nominator_model_served" not in live, "history was backfilled"


def test_the_neutral_instruction_is_byte_identical():
    from core.learning.formation_runtime import NOMINATION_INSTRUCTION
    assert len(NOMINATION_INSTRUCTION) == 320
    assert hashlib.sha256(NOMINATION_INSTRUCTION.encode()).hexdigest() == INSTRUCTION_SHA


def test_none_remains_first_class_with_no_retry(store):
    calls = []

    def counting(text, aid):
        calls.append(1)
        return None

    from core.learning.formation_runtime import run_formation_pass
    row = run_formation_pass(
        trace_id="t-3", reply="alpha beta gamma", surface="s",
        delivered_origin="model_output", audit_changed_output=False,
        role_violation=False, source_finalized_at=POST, model="m",
        nominator=counting)
    assert row["outcome"] == "nominated_none"
    assert len(calls) == 1


def test_the_ruled_gate_state_holds():
    """SUPERSEDED as a hold: Formation activated by ruling 2026-09-05."""
    cfg = (REPO / "config" / ".env").read_text()
    assert "MAEZ_PHASE2B_FORMATION_ENABLED=1" in cfg
    assert "MAEZ_C1B_PRE_PLANNER_RECOGNITION=0" in cfg
    assert "MAEZ_CANDIDATE_DELIVERY_ENABLED=0" in cfg


INSTRUCTION_SHA = "231b3f7f4b3ad780ed71fbdddb9e800d8cf211d80fff0c9ae16bdaa4c412a945"
