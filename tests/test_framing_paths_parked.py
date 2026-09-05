# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Two authored-motivation paths are fail-closed at the inference boundary.

    Remove authored semantic reasons for speaking. Do not replace them with an
    opposite instruction.

Both parks are absence-gated and neither disables its scheduler, its receipts,
or NOTHING as an ordinary outcome.
"""
import ast
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[1]
DAEMON = (REPO / "daemon" / "maez_daemon.py").read_text()
PUBLIC = (REPO / "skills" / "telegram_public.py").read_text()


def _fn(src, name):
    return next(n for n in ast.walk(ast.parse(src))
                if isinstance(n, ast.FunctionDef) and n.name == name)


# ------------------------------------------------ proactive opinion

def test_the_proactive_gate_precedes_the_inference_call():
    body = ast.unparse(_fn(DAEMON, "_check_proactive_opinion"))
    gate = body.index("_po_flag(PROACTIVE_OPINION_FLAG)")
    assert gate < body.index("_llm_client.chat")


def test_the_proactive_gate_is_absence_closed():
    import os
    from core.infra.env_flags import strict_env_flag
    from daemon.maez_daemon import PROACTIVE_OPINION_FLAG
    before = os.environ.pop(PROACTIVE_OPINION_FLAG, None)
    try:
        assert strict_env_flag(PROACTIVE_OPINION_FLAG) is False
    finally:
        if before is not None:
            os.environ[PROACTIVE_OPINION_FLAG] = before
    assert "MAEZ_PROACTIVE_OPINION_ENABLED" not in (REPO / "config" / ".env").read_text()


def test_the_proactive_scheduler_and_cadence_are_untouched():
    assert "self.cycle_count % 50 == 0" in DAEMON
    assert "_check_proactive_opinion()" in DAEMON


def test_nothing_remains_an_ordinary_proactive_outcome():
    body = ast.unparse(_fn(DAEMON, "_check_proactive_opinion"))
    assert "NOTHING" in body


# ----------------------------------------------------- public reply

def test_the_public_gate_precedes_the_inference_call():
    i = PUBLIC.index('_pub_flag("MAEZ_PUBLIC_REPLY_ENABLED")')
    assert i < PUBLIC.index("_llm_client.chat(")


def test_the_public_gate_is_absence_closed():
    from core.infra.env_flags import strict_env_flag
    assert strict_env_flag("MAEZ_PUBLIC_REPLY_ENABLED") is False
    assert "MAEZ_PUBLIC_REPLY_ENABLED" not in (REPO / "config" / ".env").read_text()


def test_intake_history_and_safety_still_run():
    """Only generation is parked."""
    assert "_PublicReplyParked" in PUBLIC
    assert "self_claim" in PUBLIC or "self-claim" in PUBLIC.lower()
    assert "start_polling" in PUBLIC, "intake was disabled rather than generation"


def test_no_opposite_instruction_was_introduced():
    for src in (DAEMON, PUBLIC):
        low = src.lower()
        for banned in ("stay quiet", "say nothing unless", "do not speak",
                       "remain silent"):
            assert banned not in low, banned


# ------------------------------------------------- protected standings

def test_protected_organs_and_parks_unchanged():
    cfg = (REPO / "config" / ".env").read_text()
    assert "MAEZ_PHASE2B_FORMATION_ENABLED=1" in cfg
    assert "MAEZ_C1B_PRE_PLANNER_RECOGNITION=1" in cfg
    assert "MAEZ_CANDIDATE_DELIVERY_ENABLED=1" in cfg
    assert "MAEZ_NIGHTLY_EVOLUTION_ENABLED" not in cfg
    assert "workshop apply is parked" in (REPO / "skills" / "web_interface.py").read_text()
