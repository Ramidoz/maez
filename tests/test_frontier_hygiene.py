"""Catch import-time DB and log creation even when the parent already imported the engine."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("suite", ["test_frontier_wake.py", "test_frontier_advisor.py", "test_move5_skills.py"])
def test_frontier_suite_leaves_runtime_dirs_untouched(tmp_path, suite):
    # Model a pristine checkout's writable runtime directories in a fresh
    # interpreter. Keep them separate from pytest's per-test tmp_path roots.
    home = tmp_path / "home"
    for name in ("logs", "memory"):
        (home / name).mkdir(parents=True)
    env = dict(os.environ, MAEZ_HOME=str(home), MAEZ_CONFIG=str(home / "config"))
    env.pop("MAEZ_DATA", None)
    result = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q",
         str(Path(__file__).with_name(suite))],
        env=env, capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    writes = [str(p.relative_to(home)) for name in ("logs", "memory")
              for p in (home / name).rglob("*") if p.is_file()]
    assert not writes
