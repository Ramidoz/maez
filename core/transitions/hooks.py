"""The two Stage 1 hooks, called only from ActionEngine (§8; owner-approved boundaries).

  frame_before_action  in _execute_action, right after root resolution, BEFORE the gates
                       (a pre-execution-state record at dispatch, not a planner-decision snapshot)
  outcome_from_receipt in _receipt, right after the receipt row is appended

Both are inert unless MAEZ_TRANSITION_SHADOW=1 AND a sink was explicitly granted (the
daemon arms it; tests pass a temp path). Neither ever raises into the action path: any
failure is counted in LOSSES and the action proceeds byte-identically to flag-off.
Neither reads reasoning, raw params values, failure text or output text: only identities,
the existing params fingerprint, receipt fields, hashes and the in-process exception CLASS.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import time
from pathlib import Path

from core.transitions import schema as sc
from core.transitions import store as st
from core.transitions import witness_inventory as wi

FLAG_ENV = "MAEZ_TRANSITION_SHADOW"
LOSSES: dict[str, int] = {}
logger = logging.getLogger("maez.transitions")


def _procedure_sha256() -> str:
    h = hashlib.sha256()
    for p in sorted(Path(__file__).resolve().parent.glob("*.py")):
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


PROCEDURE_SHA256 = _procedure_sha256()


def _process_instance() -> str:
    pid = os.getpid()
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        start_ticks = stat.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        start_ticks = "unknown"
    return f"{pid}:{start_ticks}"


def _clock_domain() -> str:
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        boot = "unknown"
    try:
        node = (Path(__file__).resolve().parents[2] / "config" / "body" / "node_id").read_text().strip() or "unknown"
    except OSError:
        node = "unknown"
    return f"mono:{node}:{boot}"


def _sink() -> Path | None:
    if os.environ.get(FLAG_ENV) != "1":
        return None
    return st.live_sink()


def _lost(what: str, sink: Path | None, root: str, *, err: BaseException | None) -> None:
    """A loss is never silent: WARNING on the first of each kind, a counter, and a line in
    the store's loss log naming the root (log silence is not dormancy)."""
    first = what not in LOSSES
    LOSSES[what] = LOSSES.get(what, 0) + 1
    (logger.warning if first else logger.debug)(
        "transition shadow: %s not recorded (%s)", what, type(err).__name__ if err else "no exception")
    if sink is not None:
        st.record_loss(sink, {"kind": "transition_shadow.loss@1", "what": what, "execution_root_id": str(root)[:64],
                              "error_class": type(err).__name__ if err else None, "recorded_wall_ns": time.time_ns(),
                              "process_instance": _process_instance()})


def _envelope(root: str, turn_root: str) -> dict:
    from core.actions.execution_identity import provenance_class
    return {"schema_version": sc.SCHEMA_VERSION, "producer": sc.PRODUCER, "procedure_sha256": PROCEDURE_SHA256,
            "provenance_class": provenance_class(), "execution_root_id": root,
            "turn_root_id": turn_root or "unknown", "recorded_wall_ns": time.time_ns(),
            "recorded_mono_ns": time.monotonic_ns(), "clock_domain": _clock_domain(),
            "process_instance": _process_instance()}


def frame_before_action(*, execution_root_id: str, action: str, tier: int, params) -> None:
    """Write the decision frame. Called before any gate; holds nothing learned after it."""
    sink = _sink()
    if sink is None:
        return
    try:
        from core.actions.action_identity import execution_fingerprint
        from core.actions.execution_identity import current_turn_root
        fingerprint = execution_fingerprint(action, params)
        turn_root = current_turn_root()

        def build(commitment: dict) -> dict:
            env = _envelope(str(execution_root_id), turn_root)
            return dict(env, kind=sc.KIND_FRAME, action=sc.action_name(action), tier=int(tier),
                        execution_fingerprint=fingerprint, frame_site=sc.FRAME_SITE,
                        semantic_phase=sc.SEMANTIC_PHASE,
                        evidence_commitment=commitment, predictions=[])
        st.append_frame(sink, build)
    except Exception as e:
        _lost("decision_frame", sink, execution_root_id, err=e)


def _make_join(frame: dict, frame_id: str, outcome: dict, outcome_id: str):
    if not wi.pinned():
        return None, "witness inventory is not the pinned v2 bytes"
    if not wi.frozen():
        return None, "witness inventory is not frozen by the owner (no standing from unfrozen rules)"
    rule, join_class = wi.admit(frame, outcome)
    if rule is None:
        return None, join_class
    env = {k: outcome[k] for k in sc.ENVELOPE if k != "kind"}
    env.update(recorded_wall_ns=time.time_ns(), recorded_mono_ns=time.monotonic_ns())
    return dict(env, kind=sc.KIND_JOIN, frame_atom_id=frame_id, outcome_atom_id=outcome_id,
                join_class=join_class, witness_rule=rule, witness_inventory_sha256=wi.INVENTORY_SHA256,
                ordering={"frame_mono_ns": frame["recorded_mono_ns"], "outcome_mono_ns": outcome["recorded_mono_ns"],
                          "basis": "same_process_monotonic"},
                standing=sc.STANDING[join_class]), None


def outcome_from_receipt(row: dict, *, persisted: bool) -> None:
    """Copy the channel outcome from the receipt this execution just wrote."""
    sink = _sink()
    if sink is None:
        return
    try:
        if not persisted:
            _lost("channel_outcome_receipt_not_persisted", sink, row.get("execution_root_id", ""), err=None)
            return                                          # no durable receipt: frame stays unresolved
        # Called from inside _execute_action's own except clauses: the exception being
        # handled is this execution's. A completed execution has none (an outer caller's
        # exception must never be attributed to it).
        exc = None if row.get("execution_completed") else sys.exc_info()[1]
        env = _envelope(str(row.get("execution_root_id") or ""), row.get("turn_root_id") or "")
        outcome = sc.outcome_content_from_receipt(row, raised=sc.raised_exception_fact(exc), envelope=env)
        st.append_outcome(sink, outcome, _make_join)
    except Exception as e:
        _lost("channel_outcome", sink, row.get("execution_root_id", "") if isinstance(row, dict) else "", err=e)
