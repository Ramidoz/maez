"""Disposable, synthetic E1 journals. Uses the production receipt builder and writer.

All clocks and WC1 channel results are simulated. WC3 hashes cover temporary
files. Ordinary-life fields here exercise the reader inside a TEST_ONLY envelope
only. No runtime provenance, actor or default sink is changed.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from core.actions import execution_identity as spine
from core.actions.action_identity import execution_fingerprint
from core.actions.os_witness import FileTransitionWitness, file_witness_scope, unwrap_state_transition
from scripts.experiments import e1_readiness as audit
from scripts.experiments.e1_baselines import CountTable
from scripts.experiments.e1_evidence import census, inspect_receipt

ACTIONS = ("write_any_file", "workshop_write", "run_shell")
START = 1_704_067_200


def _append(path, event):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, sort_keys=True, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def _act(directory, sink, i, start, table=None):
    root = hashlib.sha256(f"TEST_ONLY/08/{i}".encode()).hexdigest()[:32]
    action = ACTIONS[i % 3]
    path = None if action == "run_shell" else f"sample.{i // 3 % 12}"
    params = {"path": path} if path else {}
    pre = None
    if path:
        file = directory / path
        if not file.exists():
            file.write_bytes(b"initial")
        pre = spine.sha256_file(file)
    if table is not None:
        pred = audit.prediction(
            table,
            root=root,
            action=action,
            tier=2,
            fingerprint=execution_fingerprint(action, params),
            path=path,
            pre_sha256=pre,
            available=start - 3,
            emitted=start - 2,
            recorded=start - 1,
        )
        _append(sink, pred)

    change = i // 3 % 2 == 0
    state = rc = None
    if path:
        with file_witness_scope() as issued:
            file.write_bytes(str(i).encode() if change else file.read_bytes())
            witness = FileTransitionWitness.mint(
                target_path=path,
                pre_sha256=pre,
                post_sha256=spine.sha256_file(file),
            )
        state = unwrap_state_transition(witness, issued=issued)
        if state is None:
            raise ValueError("missing fixture file witness")
    else:
        rc = int(change)
    row = spine.build_execution_receipt(
        corroboration={"e1_fixture": "TEST_ONLY"},
        execution_root_id=root,
        action=action,
        params=params,
        tier=2,
        authority_decision="permitted",
        execution_started=True,
        execution_completed=True,
        result_status="runtime_error" if rc else "success",
        returncode=rc,
        started_at=start,
        ended_at=start + 1,
        state_transition=state,
    )
    # A real receipt states neither origin nor join class, so the reader would call it unknown.
    row.update(provenance_class="ordinary_life", origin="sensor", join_class="witnessed")
    if not spine.record_execution_receipt(row, sink_path=sink):
        raise OSError("disposable receipt append failed")
    if table is not None:
        with sink.open("rb") as stream:
            os.fsync(stream.fileno())
        t, reasons = inspect_receipt(row, {root: 1})
        if reasons:
            raise ValueError("invalid test fixture")
        scored = audit.score(pred, row, t, start + 2)
        _append(sink, scored)
        _append(sink, audit.delta(pred, scored, start + 3))
        table.update(t)
    return row


def make_fixture(directory: Path, *, future=100):
    directory = directory / "TEST_ONLY"
    directory.mkdir(mode=0o700)
    history, journal = directory / "history.jsonl", directory / "journal.jsonl"
    for i in range(240):
        row = _act(directory, history, i, START + i * 7200)
    for i, mutation in enumerate(
        (
            {"provenance_class": "test"},
            {"provenance_class": "unknown"},
            {"execution_completed": False},
            {"returncode": None},
            {"started_at": None},
            {"origin": "brain_inference"},
            {"origin": "user_utterance"},
            {"origin": "formation_hypothesis"},
            {"channel_coverage": "gap"},
            {"execution_root_id": "f" * 32},
            {"execution_root_id": "f" * 32},
        )
    ):
        _append(history, {**row, "execution_root_id": f"{10000 + i:032x}", **mutation})
    rows = audit.read_jsonl(history)
    report, training = census(rows)
    if report["readiness"] != "READY":
        raise ValueError("fixture not ready")
    at = START + 240 * 7200
    _append(journal, audit.freeze(rows, training, at))
    table = CountTable(training)
    for i in range(future):
        _act(directory, journal, 240 + i, at + (i + 1) * 60, table)
    return history, journal, at + (future + 1) * 60
