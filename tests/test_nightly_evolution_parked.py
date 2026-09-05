# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The automatic nightly evolution path is parked, fail-closed.

    An authored weakness score could originate a real file replacement, with
    no S7 gate, no ActionEngine, and no Maez-authored proposal on the path.

The organ, its logs and its history are preserved. Only automatic actuation is
switched off, and the gate is absent-means-off so it cannot drift on.
"""
import ast
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[1]
DAEMON = (REPO / "daemon" / "maez_daemon.py").read_text()


def _nightly_block():
    i = DAEMON.index("AUTOMATIC NIGHTLY EVOLUTION — PARKED")
    return DAEMON[i:i + 3000]


def test_the_gate_is_fail_closed_when_absent():
    import os
    from core.infra.env_flags import strict_env_flag
    from daemon.maez_daemon import NIGHTLY_EVOLUTION_FLAG
    before = os.environ.pop(NIGHTLY_EVOLUTION_FLAG, None)
    try:
        assert strict_env_flag(NIGHTLY_EVOLUTION_FLAG) is False
    finally:
        if before is not None:
            os.environ[NIGHTLY_EVOLUTION_FLAG] = before


def test_the_flag_is_not_written_into_config():
    cfg = (REPO / "config" / ".env").read_text()
    assert "MAEZ_NIGHTLY_EVOLUTION_ENABLED" not in cfg


def _gate_branches():
    """The `if not _evo_flag(...)` node, structurally.

    Text-position checks measured the COMMENT, which names every function it
    describes — the fifth time an over-broad text guard read prose as code.
    """
    tree = ast.parse(DAEMON)
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test = ast.unparse(node.test)
        if "_evo_flag" in test and test.startswith("not "):
            return node
    raise AssertionError("the fail-closed gate was not found")


def test_the_cut_is_upstream_of_weakness_derivation_and_generation():
    """Both must live in the else-branch: unreachable while the gate is off."""
    node = _gate_branches()
    parked = ast.unparse(ast.Module(body=node.body, type_ignores=[]))
    guarded = ast.unparse(ast.Module(body=node.orelse, type_ignores=[]))
    for downstream in ("get_weaknesses", "run_evolution_cycle"):
        assert downstream not in parked, f"{downstream} runs when the gate is OFF"
        assert downstream in guarded, f"{downstream} is not behind the gate"


def test_run_evolution_cycle_is_called_only_inside_the_gate():
    node = _gate_branches()
    guarded = ast.unparse(ast.Module(body=node.orelse, type_ignores=[]))
    tree = ast.parse(DAEMON)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and (getattr(n.func, "id", None) == "run_evolution_cycle")]
    assert len(calls) == 1, f"{len(calls)} callers; expected exactly one"
    assert "run_evolution_cycle(" in guarded


def test_validate_behavior_and_deploy_are_unreachable_from_the_scheduler():
    """Neither is called by the daemon; both live behind the parked caller."""
    tree = ast.parse(DAEMON)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            assert name not in {"validate_behavior", "deploy_improvement"}


def test_the_organ_and_its_history_are_preserved():
    src = (REPO / "skills" / "evolution_engine.py").read_text()
    for kept in ("def run_evolution_cycle", "def validate_behavior",
                 "def deploy_improvement", "shutil.copy2"):
        assert kept in src, f"{kept} was deleted rather than parked"
    assert (REPO / "logs" / "evolution.log").exists()


def test_observation_without_an_alteration_edge_may_continue():
    """self_analysis.analyze is a reader; get_weaknesses feeds alteration."""
    import inspect
    from skills import self_analysis
    src = inspect.getsource(self_analysis.analyze)
    for actuator in ("copy2", "write_text", "os.replace", "deploy", "subprocess"):
        assert actuator not in src, f"analyze() reaches {actuator}"
