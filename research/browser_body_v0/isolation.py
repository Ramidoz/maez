# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Filesystem isolation, mechanically enforced.

Two rules, each a function that raises: a sink resolves strictly beneath the
research root and never inside a canonical store; a cleanup removes only a
directory this process created, carrying this process's marker, beneath the
research root or the system temp root. A fixture bug that hands the cleanup
any other path is refused, not obeyed.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RESEARCH_ROOT = REPO_ROOT / "local" / "digital_body_v0"
CANONICAL_DIRS = ("logs", "memory", "data", "config", "core", "daemon", "skills", "docs")
PROVENANCE_ENV = "MAEZ_PROVENANCE_CLASS"
PROVENANCE_RESEARCH = "research"
MARKER = ".maez_scratch_owner.json"


class SinkOutsideResearchRoot(RuntimeError):
    pass


class NotResearchClass(RuntimeError):
    pass


class RefusedCleanup(RuntimeError):
    pass


def require_research(env=None) -> str:
    cls = (env if env is not None else os.environ).get(PROVENANCE_ENV, "")
    if cls != PROVENANCE_RESEARCH:
        raise NotResearchClass(
            f"{PROVENANCE_ENV}={cls!r}; this process may only run as {PROVENANCE_RESEARCH!r}")
    return cls


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def sink(path) -> Path:
    """A sink must resolve strictly beneath the research root."""
    resolved = Path(path).resolve()
    root = RESEARCH_ROOT.resolve()
    if resolved == root or root not in resolved.parents:
        raise SinkOutsideResearchRoot(f"refusing a sink outside the research root: {resolved}")
    repo = REPO_ROOT.resolve()
    for part in CANONICAL_DIRS:
        if _under(resolved, repo / part):
            raise SinkOutsideResearchRoot(f"canonical store in path: {resolved}")
    return resolved


def write_jsonl(record: dict, path) -> Path:
    p = sink(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return p


def read_jsonl(path) -> list:
    p = Path(path)
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


class ScratchDir:
    """A directory this process created and may therefore remove."""

    def __init__(self, path):
        self.path = Path(path)

    @classmethod
    def create(cls, path) -> "ScratchDir":
        s = cls(path)
        s._check_root()
        s.path.mkdir(parents=True, exist_ok=False)
        (s.path / MARKER).write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        return s

    def _check_root(self) -> Path:
        resolved = self.path.resolve()
        roots = (RESEARCH_ROOT.resolve(), Path(tempfile.gettempdir()).resolve())
        if not any(resolved != r and r in resolved.parents for r in roots):
            raise RefusedCleanup(f"not beneath a research or temp root: {resolved}")
        repo = REPO_ROOT.resolve()
        for part in CANONICAL_DIRS:
            if _under(resolved, repo / part):
                raise RefusedCleanup(f"canonical store: {resolved}")
        return resolved

    def cleanup(self) -> None:
        resolved = self._check_root()
        marker = resolved / MARKER
        if not marker.is_file():
            raise RefusedCleanup(f"no scratch marker in {resolved}; not created by this code")
        try:
            owner = json.loads(marker.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RefusedCleanup(f"unreadable marker: {exc}") from exc
        if owner.get("pid") != os.getpid():
            raise RefusedCleanup(f"marker pid {owner.get('pid')} is not this process {os.getpid()}")
        shutil.rmtree(resolved)


def remove_scratch_file(scratch: "ScratchDir", path) -> None:
    """Remove ONE file inside a scratch directory this process created.

    Experiments that must delete or replace a source path (artifact A1, A2)
    go through here, so the only unlink in the research packages is guarded
    by the same marker-and-pid check as the cleanup.
    """
    root = scratch._check_root()
    marker = root / MARKER
    if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")).get("pid") != os.getpid():
        raise RefusedCleanup(f"{root} is not this process's scratch directory")
    target = Path(path).resolve()
    if root not in target.parents:
        raise RefusedCleanup(f"{target} is outside the scratch directory {root}")
    if not target.is_file():
        raise RefusedCleanup(f"{target} is not a regular file")
    target.unlink()

