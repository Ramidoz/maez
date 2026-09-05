# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The trace validator must encode the PRODUCER's contract, not an older one.

    Each hash a NAMED artifact. Equality is not the invariant.
    — core/turn_traces/trace_schema.py

Instrument-only. No producer behaviour changes and no historical trace row is
touched: 1,023 rows across 67 files, 54 of them s4_intercept, stay exactly as
written.
"""
import ast
import json
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
HARNESS = REPO / "scripts" / "validate" / "trace_harness.py"


def _producer_states():
    """Every terminal_state literal the producers actually assign."""
    states = set()
    for rel in ("daemon/inbound_core.py", "daemon/maez_daemon.py"):
        tree = ast.parse((REPO / rel).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                getattr(t, "attr", "") == "terminal_state" for t in node.targets
            ):
                # Only ASSIGNED values. Walking the whole expression also
                # collected 'Error: ' from a ternary's CONDITION
                # (`"errored" if reply.startswith("Error: ") else "replied"`),
                # which is a predicate, never a terminal state.
                def _assigned(expr):
                    if isinstance(expr, ast.IfExp):
                        return _assigned(expr.body) | _assigned(expr.orelse)
                    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
                        return {expr.value}
                    return set()

                states |= _assigned(node.value)
    return states


def _trace(**kw):
    base = {"terminal_state": "replied", "surface": "telegram_surface",
            "final_text_hash": "a" * 64, "sent_text_hash": "a" * 64,
            "history_stored_text_hash": "a" * 64, "stored_text_hash": "a" * 64,
            "support_gate_intervention": {}, "audit": {"ran": True}}
    base.update(kw)
    return base


# ------------------------------------------------------------------- T1

def test_t1_every_producer_state_is_admitted():
    from scripts.validate.trace_harness import _VALID_TERMINAL_STATES
    missing = _producer_states() - set(_VALID_TERMINAL_STATES)
    assert not missing, f"producer emits states the validator rejects: {sorted(missing)}"


@pytest.mark.parametrize("state", ["s4_intercept", "s4_intercept_partial"])
def test_t1_intercept_states_pass(state):
    from scripts.validate.trace_harness import check_terminal_state
    assert check_terminal_state(_trace(terminal_state=state), file="f", line=1) == []


def test_t1_an_unknown_state_still_fails():
    from scripts.validate.trace_harness import check_terminal_state
    assert check_terminal_state(_trace(terminal_state="wat"), file="f", line=1)


def test_t1_an_empty_state_still_fails():
    from scripts.validate.trace_harness import check_terminal_state
    assert check_terminal_state(_trace(terminal_state=""), file="f", line=1)


# ------------------------------------------------------------- T2 / T3 / T4

def test_t3_the_deprecated_hash_is_not_asserted_against():
    from scripts.validate.trace_harness import check_hash_invariant
    t = _trace(stored_text_hash="b" * 64)      # deprecated field disagrees
    assert check_hash_invariant(t, file="f", line=1) == [], \
        "the validator still enforces the deprecated stored_text_hash"


def test_t4_a_recorded_support_gate_divergence_passes():
    from scripts.validate.trace_harness import check_hash_invariant
    t = _trace(sent_text_hash="c" * 64,
               support_gate_intervention={"applied": True, "reason": "co-authored"})
    assert check_hash_invariant(t, file="f", line=1) == [], \
        "a legitimate, explained divergence was failed"


def test_t2_an_unexplained_divergence_still_fails():
    from scripts.validate.trace_harness import check_hash_invariant
    t = _trace(sent_text_hash="c" * 64, support_gate_intervention={})
    assert check_hash_invariant(t, file="f", line=1), \
        "an unexplained sent/final divergence must still be a finding"


# ------------------------------------------------- audit exemption, grounded

def test_an_intercepted_turn_is_not_required_to_have_audited_a_reply():
    """S4 delivers a substrate canned reply; there is no model output to audit,
    exactly as for `errored`."""
    from scripts.validate.trace_harness import check_audit_required
    t = _trace(terminal_state="s4_intercept", audit={"ran": False},
               delivered_text_origin="substrate_canned_reply")
    assert check_audit_required(t, file="f", line=1,
                                owner_surfaces={"telegram_surface"}) == []


def test_an_ordinary_unaudited_owner_reply_still_fails():
    from scripts.validate.trace_harness import check_audit_required
    t = _trace(audit={"ran": False})
    assert check_audit_required(t, file="f", line=1,
                                owner_surfaces={"telegram_surface"})


# ------------------------------------------------------------------- T5

def test_t5_every_historical_row_is_preserved_and_now_validates():
    """The 54 producer-valid rows the instrument used to reject."""
    from core.infra import paths
    from scripts.validate.trace_harness import check_terminal_state
    d = pathlib.Path(paths.logs_dir()) / "traces"
    total = intercept = rejected = 0
    for f in sorted(d.glob("*.jsonl")):
        for line in f.read_text(errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                t = json.loads(line)
            except Exception:
                continue
            total += 1
            if str(t.get("terminal_state", "")).startswith("s4_intercept"):
                intercept += 1
            if check_terminal_state(t, file=f.name, line=1):
                rejected += 1
    assert total >= 1023
    assert intercept == 54
    assert rejected == 0, f"{rejected} historical rows still rejected"
