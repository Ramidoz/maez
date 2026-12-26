# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Action–Consequence Identity Spine V0 — the one durable execution identity.

Stage 1 of the developmental nervous system (spec 67bbaf0) under the frozen
witness contract WITNESSED_CONSEQUENCE_V1 (37533de).

THE GAP THIS CLOSES

    A queued action's id died at QUEUED: the result line carried none, the
    authority log minted its own, the consequence row carried the audit's.
    A planner tool call had no id at all — `call_id` was empty on 278 of
    278 traced calls. The Telegram API returned a message_id on every send
    and the diagnostics sink dropped it on 10,753 of 10,753 rows.

    So an action and what the world returned could only be joined by
    clock, and the contract says a clock is never enough.

WHAT THIS MODULE IS

    - one id format, minted once at the earliest trustworthy boundary
      (`new_root_id`), carried unchanged through authority, queue,
      execution, receipt, trace and egress;
    - a turn-scoped binding (`bind_turn_root`) so records written during
      one owner turn — the trace, the routing observation, the egress
      rows — share a full identity instead of truncated hashes;
    - a mechanical provenance class, read from the environment the
      process was started with, never from the content of a row;
    - the execution receipt: the canonical evidential root record for
      WC1/WC3, appended to its own sink.

WHAT IT IS NOT

    Evidence only. Nothing here alters a prompt, a ranking, salience,
    selection, or any developmental organ. A receipt is written after the
    decision it records; it never feeds back into it.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Any, Iterator

RECEIPT_SCHEMA = "execution-receipt-v1"

# Provenance classes. A row's class is where the PROCESS says it came
# from, stamped at write time. It is never inferred from a row's text.
PROVENANCE_ORDINARY = "ordinary_life"
PROVENANCE_TEST = "test"
PROVENANCE_RESEARCH = "research"
PROVENANCE_SMOKE = "smoke"
PROVENANCE_CANARY = "canary"
PROVENANCE_MAINTENANCE = "maintenance"
#: Canonical-shadow (2026-09-13, prepared, not yet activated): an organ running
#: against the real environment with ordinary-life timing whose evidence has no
#: model visibility, no memory admission, no learned-state update, no
#: behavioural influence, no E1 eligibility and no ordinary-life standing.
#: Mechanically distinct from ordinary_life so every reader that only knows
#: "ordinary or not" fails closed.
PROVENANCE_SHADOW = "shadow"
PROVENANCE_UNKNOWN = "unknown"
_KNOWN_PROVENANCE = frozenset({
    PROVENANCE_ORDINARY, PROVENANCE_TEST, PROVENANCE_RESEARCH, PROVENANCE_SHADOW,
    PROVENANCE_SMOKE, PROVENANCE_CANARY, PROVENANCE_MAINTENANCE,
})
PROVENANCE_ENV = "MAEZ_PROVENANCE_CLASS"


def new_root_id() -> str:
    """A fresh 32-hex execution root. Minted once; never derived."""
    return secrets.token_hex(16)


# --------------------------------------------------------------------------
# turn-scoped binding
# --------------------------------------------------------------------------
_TURN_ROOT: contextvars.ContextVar[str] = contextvars.ContextVar(
    "maez_turn_root", default=""
)


def current_turn_root() -> str:
    """The turn root bound for this context, or "" when none is bound.

    Empty means UNKNOWN. Callers must not mint a substitute here; a record
    with no turn root says so by carrying "".
    """
    return _TURN_ROOT.get() or ""


def turn_root_or_none() -> "str | None":
    """For SQL columns: the bound turn root, or NULL when none is bound."""
    return current_turn_root() or None


def start_turn_root() -> str:
    """Mint and bind a turn root for the CURRENT task, without reset.

    For entry points that run one owner turn per asyncio task (the surface
    base spawns one task per message): the task's context dies with the
    task, so nothing leaks to the next turn. Code that is not task-scoped
    must use `bind_turn_root` instead.
    """
    root = new_root_id()
    _TURN_ROOT.set(root)
    return root


@contextlib.contextmanager
def bind_turn_root(root_id: str) -> Iterator[str]:
    """Bind one turn root for the dynamic extent of a turn.

    ContextVars propagate through `copy_current_context_callable`, so an
    executor hop inside the turn still sees the binding.
    """
    token = _TURN_ROOT.set(str(root_id or ""))
    try:
        yield str(root_id or "")
    finally:
        _TURN_ROOT.reset(token)


# --------------------------------------------------------------------------
# provenance
# --------------------------------------------------------------------------
#: The functions of unittest that are on a stack only while it runs tests.
_UNITTEST_RUN = frozenset({
    ("unittest.main", "__init__"), ("unittest.suite", "run"),
    ("unittest.case", "run"), ("unittest.case", "debug"),
})


def _unittest_is_running() -> bool:
    """Is unittest running tests in this process right now, on any thread?

    pytest says so in the environment, unittest says it nowhere. Having the
    library loaded proves nothing (torch loads it in the daemon), so this
    looks for the run itself. Every thread is asked, because a test may act
    through a worker thread.
    """
    if "unittest.case" not in sys.modules:
        return False
    for frame in sys._current_frames().values():
        while frame is not None:
            if (frame.f_globals.get("__name__"), frame.f_code.co_name) in _UNITTEST_RUN:
                return True
            frame = frame.f_back
    return False


def _a_test_is_running() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) or _unittest_is_running()


def provenance_class(env: "dict[str, str] | None" = None) -> str:
    """Which life this process is living, mechanically.

    Precedence:
        1. an explicit `MAEZ_PROVENANCE_CLASS` — a research runner, a
           smoke harness or a maintenance job says what it is;
        2. `PYTEST_CURRENT_TEST` present — pytest sets it for the
           duration of every test; a row written under it is a test row;
        3. unittest is running tests in this process — it sets no marker,
           so the run itself is the marker;
        4. otherwise ordinary life.

    An explicit value outside the vocabulary is `unknown`, not ordinary:
    a typo must not promote a research run into Maez's life. A caller that
    hands in `env` asks about that environment, not about this process.
    """
    source = os.environ if env is None else env
    explicit = str(source.get(PROVENANCE_ENV, "") or "").strip().lower()
    if explicit:
        return explicit if explicit in _KNOWN_PROVENANCE else PROVENANCE_UNKNOWN
    if source.get("PYTEST_CURRENT_TEST"):
        return PROVENANCE_TEST
    if env is None and _unittest_is_running():
        return PROVENANCE_TEST
    return PROVENANCE_ORDINARY


# --------------------------------------------------------------------------
# execution receipts
# --------------------------------------------------------------------------
RECEIPTS_ENV = "MAEZ_EXECUTION_RECEIPTS_LOG"
_EXCERPT_STDOUT = 2000
_EXCERPT_STDERR = 1000
_EXCERPT_REASON = 400


def isolated_sink(default: Path) -> Path:
    """The sink a process may write to, given which life it is living.

    A process that is not living ordinary life does NOT get the ordinary-
    life sink. The 2026-09-10 regression run proved the class: 95 receipt
    rows and 3 sent receipts, all stamped `test`, landed in the live files
    because the tests that built a real engine never redirected the path.
    On 2026-09-11 four synthetic s4_intercept fixture traces reached the
    canonical trace store the same way. Stamping made them excludable;
    this makes them not arrive. The stamp stays, because a reader must
    still be able to tell.

    Classes: `test` keeps its historical layout
    (`<tmp>/maez-test-sinks/<pid>/`); research, smoke, canary and
    maintenance get `<tmp>/maez-<class>-sinks/<pid>/`; an unrecognised
    marker is `unknown` and fails closed into `<tmp>/maez-unknown-sinks/`
    rather than being guessed as ordinary life. Only an explicit sink
    override (handled by each sink's own path function) bypasses this.

    An explicit `ordinary_life` marker decides the label on a row, not where
    a running test may write: it can be inherited from a shell by accident.
    """
    cls = provenance_class()
    ordinary = cls == PROVENANCE_ORDINARY
    if ordinary and not _a_test_is_running():
        return default
    import tempfile

    folder = "maez-test-sinks" if ordinary or cls == PROVENANCE_TEST else f"maez-{cls}-sinks"
    base = Path(tempfile.gettempdir()) / folder / str(os.getpid())
    return base / default.name


def receipts_path(named: "str | Path | None" = None) -> Path:
    """The receipt file of this process: `named`, else the environment's, else the default.

    A named file is taken at its word, with one exception: a running test
    that names an ordinary-life log has redirected nothing.
    """
    if named is None:
        named = os.environ.get(RECEIPTS_ENV) or None
    logs = [Path(__file__).resolve().parents[2] / "logs"]
    try:
        from core.infra import paths as _paths

        logs = [Path(_paths.logs_dir()), *logs, Path(_paths._LEGACY_DEFAULT_HOME) / "logs"]
    except Exception:  # pragma: no cover - path resolution is best effort
        pass
    ordinary = [folder / "execution_receipts.jsonl" for folder in logs]
    if named is not None and not (
        _a_test_is_running() and os.path.realpath(named) in map(os.path.realpath, ordinary)
    ):
        return Path(named)
    return isolated_sink(ordinary[0])


def sha256_text(text: "str | None") -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="replace")).hexdigest()


def sha256_file(path: "str | Path | None") -> "str | None":
    """Content hash of a file, or None when it does not exist."""
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def build_execution_receipt(
    *,
    execution_root_id: str,
    action: str,
    params: "dict | None",
    tier: int,
    authority_decision: str,
    execution_started: bool,
    execution_completed: bool,
    result_status: str,
    failure_phase: str = "",
    failure_reason: str = "",
    output: "str | None" = None,
    returncode: "int | None" = None,
    stdout: "str | None" = None,
    stderr: "str | None" = None,
    started_at: "float | None" = None,
    ended_at: "float | None" = None,
    state_transition: "dict | None" = None,
    corroboration: "dict | None" = None,
) -> dict:
    """The canonical root record for one execution attempt.

    Content-light where content is large (hashes + bounded excerpts),
    complete where identity is concerned. `returncode` is None unless the
    execution channel actually returned one: a refused attempt has no exit
    code, and inventing 0 or -1 would fabricate a world result.
    """
    from core.actions.action_identity import execution_fingerprint

    now = time.time()
    started = float(started_at) if started_at is not None else now
    ended = float(ended_at) if ended_at is not None else now
    row: dict[str, Any] = {
        "schema_version": RECEIPT_SCHEMA,
        "execution_root_id": str(execution_root_id or ""),
        "turn_root_id": current_turn_root(),
        "provenance_class": provenance_class(),
        "action": str(action or ""),
        "tier": int(tier),
        "execution_fingerprint": execution_fingerprint(action, params),
        "authority_decision": str(authority_decision or ""),
        "execution_started": bool(execution_started),
        "execution_completed": bool(execution_completed),
        "result_status": str(result_status or ""),
        "failure_phase": str(failure_phase or ""),
        "failure_reason": str(failure_reason or "")[:_EXCERPT_REASON],
        "started_at": started,
        "ended_at": ended,
        "duration_ms": int(max(0.0, ended - started) * 1000),
        "returncode": int(returncode) if returncode is not None else None,
        "output_sha256": sha256_text(output) if output is not None else None,
        "output_chars": len(output) if output is not None else None,
        "stdout_sha256": sha256_text(stdout) if stdout is not None else None,
        "stdout_chars": len(stdout) if stdout is not None else None,
        "stdout_excerpt": (stdout or "")[:_EXCERPT_STDOUT] if stdout is not None else None,
        "stderr_sha256": sha256_text(stderr) if stderr is not None else None,
        "stderr_chars": len(stderr) if stderr is not None else None,
        "stderr_excerpt": (stderr or "")[:_EXCERPT_STDERR] if stderr is not None else None,
        "state_transition": dict(state_transition) if state_transition else None,
        "corroboration": dict(corroboration) if corroboration else {},
    }
    return row


def record_execution_receipt(row: dict, *, sink_path: "Path | None" = None) -> bool:
    """Append one receipt. Never raises into the execution path."""
    try:
        target = receipts_path(sink_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")
        return True
    except Exception:
        return False
