"""CPU-only idle review of a detached export (Decisions 12, 14, 23 and DNS §§2–6).

python -m scripts.idle_organism_consolidation --snapshot-dir EXPORT --out-dir REPORT
Use --stage-from ROOT for a stable copy including SQLite WAL commits. Both
modes use private scratch. Use fresh report paths or omit --out-dir for
Markdown with an embedded JSON receipt. The JSON file appears last and marks
completion. No daemon access or skill execution.

Optional temperament_observations.jsonl at the root, in memory/ or in logs/
starts with a host header containing bond_id and an independently supplied
witness_index (episode_id -> SHA-256 per TemperamentProducerBridge). Follow
with one bridge observation per line in episode order. Optional header fields
telemetry and known_axes are the measured matrix (one row per episode) and
independent directions for ThirteenthAxisDiscovery. Never infer either from text.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from contextlib import nullcontext
import json
import os
from pathlib import Path
import secrets
import select
import signal
import subprocess
import sys
import time

_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(_ROOT))

from scripts import memory_organism_shadow_eval as shadow

_PHASES = ("memory", "workshop", "temperament")
_SUMMARY = "consolidation_summary.md"
_RECEIPT = "consolidation_receipt.json"
_POLL = 0.0005


def _memory(root: Path) -> dict:
    # Disk journals cannot manufacture the holder's sealed ProcessOutcome objects.
    args = argparse.Namespace(
        bond_scope="owner", lifecycle_stage=None, stage=None, k=6, train_fraction=0.8
    )
    card, _timings = shadow._evaluate(root, args, ())
    report = dict(verdict=card["verdict"], input_manifest_digest=card["input_manifest_digest"])
    # Keep the meaning of the local test alongside the common gate vocabulary.
    verdicts = {
        "DEMAND_CONFIRMED": shadow.ADMIT,
        "PREMATURE_ZERO_DEMAND": shadow.REJECT,
        "PASS": shadow.ADMIT,
        shadow.ADMIT: shadow.ADMIT,
        shadow.REJECT: shadow.REJECT,
        shadow.INSUFFICIENT: shadow.INSUFFICIENT,
    }
    for stage, counts in (
        ("census", ("total_atoms", "evaluable", "witnessed_outcomes")),
        ("tournament", ("training_exits", "training_outcomes")),
        ("weave", ("episodes_indexed", "pairs_evaluated")),
        ("sleep", ("archive_size", "traces")),
    ):
        row = card[stage]
        report[stage] = dict(
            live_influence=False,
            verdict=verdicts[row["verdict"]],
            native_verdict=row["verdict"],
            **{key: row[key] for key in counts},
        )
    census = card["census"]
    report["census"].update(
        misses=census["evaluable"] - census["counts"]["reached_and_delivered"],
        replayed=census["delivery_basis"]["replayed"],
    )
    return report


def _workshop(root: Path) -> dict:
    from core.self_dev import skill_abstraction_reactor as reactor
    from core.self_dev.counterexample_vault import CounterexampleVault, snapshot
    from core.self_dev.workshop_reactor_tool import _candidate_id

    journals = [
        path
        for base in (root, root / "memory")
        for path in sorted((base / ".workshop_skills").glob("*"))
        if path.suffix.lower() in shadow._DB_SUFFIXES and path.is_file()
    ]
    result = dict(
        verdict="NO_WORKSHOP_SKILLS",
        skills_scanned=0,
        counterexamples_mined=0,
        candidates=[],
        candidates_found=0,
    )
    if not journals:
        return result
    vault = CounterexampleVault(root.parent / "vault.db")
    result["verdict"] = shadow.INSUFFICIENT
    for db in journals:
        with snapshot(db) as connection:
            # SQLite backup gives even a zero-byte input a page header.
            if not connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                continue
        result["counterexamples_mined"] += vault.mine_snapshot(db)
        apprentice = db.parent.parent / ".workshop_apprentices" / db.name
        history = reactor.detect_repeated_compositions(
            db, apprentice if apprentice.is_file() else None
        )
        result["skills_scanned"] += len(history.library)
        ranked = reactor.propose_abstractions(history)
        result["candidates_found"] += len(ranked)
        for candidate in ranked[:5]:
            result["candidates"].append(
                dict(
                    delta_mdl=candidate.delta_mdl,
                    uses=candidate.uses,
                    digest=_candidate_id(history, candidate),
                )
            )
    result["candidates"].sort(key=lambda c: (c["delta_mdl"], c["digest"]))
    del result["candidates"][5:]
    if result["skills_scanned"] or result["counterexamples_mined"]:
        result["verdict"] = "REVIEW_ONLY"
    return result


def _temperament(root: Path) -> dict:
    from core.evolution import temperament_producers as producers

    result = dict(
        verdict=shadow.INSUFFICIENT,
        parameters_ready=0,
        parameters_null=len(producers.PARAMETER_NAMES),
        proposals=[],
        axis_13_digest=None,
    )
    paths = [
        base / "temperament_observations.jsonl" for base in (root, root / "memory", root / "logs")
    ]
    files = [path for path in paths if path.is_file()]
    if len(files) != 1:
        return result  # no cohort, or ambiguous independent exports
    try:
        records = shadow.objects(files[0])
        header = next(records, {})
        rows = list(records)
        bridge = producers.TemperamentProducerBridge(header["bond_id"], header["witness_index"])
        for proposal in bridge.propose(rows).values():
            if proposal is not None:
                result["proposals"].append(
                    dict(evidence_count=proposal.evidence_count, digest=proposal.provenance_digest)
                )
        result["parameters_ready"] = len(result["proposals"])
        result["parameters_null"] -= result["parameters_ready"]
        if result["parameters_ready"]:
            result["verdict"] = "PROPOSED"

        # A matrix cannot silently reuse a rejected or replayed episode. Keep
        # the native per-parameter floor independent of the telemetry screen.
        telemetry = header.get("telemetry")
        if not rows or not isinstance(telemetry, list) or len(telemetry) != len(rows):
            return result
        seen = set()
        last = 0
        for row in rows:
            if not bridge._pinned(row) or row["seq"] <= last or not producers._measurement(row):
                return result
            keys = producers._identities(row)
            if not seen.isdisjoint(keys):
                return result
            seen.update(keys)
            last = row["seq"]
        axis = producers.ThirteenthAxisDiscovery().discover(telemetry, header.get("known_axes", ()))
        if axis is not None:
            result.update(axis_13_digest=axis.content_hash, verdict="PROPOSED")
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        # Unusable optional evidence has no standing. Never export parser diagnostics.
        pass
    return result


def _worker(source: Path, stage: bool) -> None:
    # Keep the detached-only checkpoint and live-path checks around the
    # entire copy. Only explicit staging may ingest a live root with WALs.
    with nullcontext(source) if stage else shadow._snapshot(source, False) as checked:
        root = shadow.stage_isolated_snapshot(checked, Path(os.environ["TMPDIR"]) / "snapshot")
    print("null", flush=True)
    for evaluate in (_memory, _workshop, _temperament):
        if sys.stdin.buffer.read(1) != b"+":
            return
        result = dict(evaluate(root), live_influence=False)
        print(json.dumps(result, allow_nan=False), flush=True)


# -I keeps the input tree off the import path. No worker command-line mode
# exposes the private staging destination to the CLI.
_WORKER = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts.idle_organism_consolidation import _worker
_worker(Path(sys.argv[2]), sys.argv[3] == "stage")
"""


class _Preempted(Exception):
    pass


def _collect(source: Path, stage: bool, scratch: str, report: dict, check: Callable) -> None:
    """Parent supervises even uninterruptible Python calls in the detached worker.

    The worker owns neither publication nor cleanup. Each phase waits for
    permission, so even the shortest one has a preemption check on entry.
    """
    cmd = [sys.executable, "-I", "-B", "-c", _WORKER, _ROOT, source, "stage" if stage else "copy"]
    env = dict(
        os.environ,
        TMPDIR=scratch,
        SQLITE_TMPDIR=scratch,
        CUDA_VISIBLE_DEVICES="",
        OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
    )
    # Keep live-path exclusions anchored to the caller across the cwd change.
    for key in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CONFIG", "MAEZ_LEDGER_DB_PATH"):
        if env.get(key):
            env[key] = str(Path(env[key]).absolute())
    with subprocess.Popen(
        cmd,
        cwd=scratch,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        bufsize=0,
    ) as proc:
        try:
            for phase in (None, *_PHASES):
                check()
                if phase:
                    proc.stdin.write(b"+")
                data = bytearray()
                while not data.endswith(b"\n"):
                    check()
                    if select.select([proc.stdout], [], [], _POLL)[0]:
                        chunk = proc.stdout.read(4096)
                        if not chunk:
                            raise ValueError("invalid detached export")
                        data.extend(chunk)
                if phase:
                    report[phase] = json.loads(data)
            while proc.poll() is None:
                check()
                time.sleep(_POLL)
            if proc.returncode:
                raise ValueError("evaluation refused")
        finally:
            if proc.poll() is None:
                proc.kill()


def _summary(report: dict) -> str:
    def count(n, unit, suffix="s"):
        return f"{n} {unit}{'' if n == 1 else suffix}"

    lines = ["# Maez idle consolidation", "", "`live_influence: false`", ""]
    if report["preempted"]:
        lines.append("The pass stopped early. Only completed checks appear below.")
    if memory := report["memory"]:
        census = memory["census"]
        finding = (
            f"F1 found {count(census['misses'], 'miss', 'es')} across "
            f"{count(census['evaluable'], 'outcome')} "
            f"({census['replayed']} assessed by replay)."
            if census["evaluable"]
            else "F1 found no outcomes it could assess."
        )
        lines.extend(
            [
                f"- Memory ({memory['verdict']}). {finding} "
                f"The weave indexed {count(memory['weave']['episodes_indexed'], 'episode')}.",
                f"- Tournament {memory['tournament']['verdict']}. "
                f"RRR sleep dry run {memory['sleep']['verdict']}. "
                "Disk records alone cannot supply sealed process outcomes.",
            ]
        )
    if skills := report["workshop"]:
        finding = "No skill database was present."
        if skills["verdict"] != "NO_WORKSHOP_SKILLS":
            finding = (
                f"The pass scanned {count(skills['skills_scanned'], 'verified skill version')} "
                f"and found {count(skills['counterexamples_mined'], 'counterexample')}. "
                f"It identified {count(skills['candidates_found'], 'possible shortcut')} "
                "that could reduce repeated code."
            )
        lines.append(f"- Workshop ({skills['verdict']}). {finding}")
    if temperament := report["temperament"]:
        axis = "proposed" if temperament["axis_13_digest"] else "undetermined"
        ready = temperament["parameters_ready"]
        lines.append(
            f"- Temperament ({temperament['verdict']}). {ready} of "
            f"{ready + temperament['parameters_null']} parameters reached the threshold "
            "of 30 qualifying observations. "
            f"The 13th axis is {axis}."
        )
    lines.extend(["", "No live memories, skills or temperament values changed."])
    return "\n".join(lines) + "\n"


def _json(report: dict) -> str:
    return json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n"


def _publish(out: Path, report: dict) -> None:
    # Walk again at publication, without following a parent swapped during
    # evaluation. Hard links publish complete bytes without replacing a file.
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    directory = os.open(out.anchor, flags)
    pending = {}
    published = []
    try:
        for part in out.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=directory)
            except FileNotFoundError:
                os.mkdir(part, 0o700, dir_fd=directory)
                child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        for name, data in ((_SUMMARY, _summary(report)), (_RECEIPT, _json(report))):
            temp = "." + secrets.token_hex(16)
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
            pending[name] = temp
            with os.fdopen(fd, "w", encoding="utf8") as stream:
                stream.write(data)
        for name, temp in pending.items():
            os.link(temp, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            published.append(name)
    except BaseException:
        for name in published:
            os.unlink(name, dir_fd=directory)
        raise
    finally:
        for temp in pending.values():
            os.unlink(temp, dir_fd=directory)
        os.close(directory)


def run_idle_consolidation(
    snapshot_dir=None,
    *,
    stage_from=None,
    out_dir=None,
    should_preempt: Callable[[], bool] | None = None,
) -> dict:
    """Return a content-free receipt. A true poll stops work and discards the current phase."""
    if (snapshot_dir is None) == (stage_from is None):
        raise ValueError("supply exactly one export")
    stage = stage_from is not None
    source = shadow._path(stage_from if stage else snapshot_dir)
    if not source.is_dir():
        raise ValueError("missing input directory")
    out = shadow._path(out_dir) if out_dir is not None else None
    if out is not None and (
        out.is_relative_to(source)
        or any(shadow._path(out / name).exists() for name in (_SUMMARY, _RECEIPT))
    ):
        raise ValueError("fresh external report paths required")
    report = dict(
        schema_version="idle_organism_consolidation.v1",
        live_influence=False,
        preempted=False,
        **dict.fromkeys(_PHASES),
    )

    def check():
        if should_preempt is not None and should_preempt():
            raise _Preempted

    try:
        check()
        with shadow._scratch(source) as scratch:
            _collect(source, stage, scratch, report, check)
        check()
    except _Preempted:
        report["preempted"] = True
    if out is not None:
        _publish(out, report)
    return report


def _cli(argv=None) -> tuple[int, bool]:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--snapshot-dir")
    inputs.add_argument("--stage-from")
    parser.add_argument("--out-dir")
    args = parser.parse_args(argv)
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        report = run_idle_consolidation(**vars(args), should_preempt=lambda: stopped)
        if args.out_dir is None:
            print(_summary(report) + "\n```json\n" + _json(report) + "```")
        return 0, report["preempted"]
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        print("Idle pass refused. Check the export and fresh report paths.", file=sys.stderr)
        return 2, False
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main(argv=None) -> int:
    return _cli(argv)[0]


if __name__ == "__main__":
    code, preempted = _cli()
    if preempted:
        # Worker reaped, scratch removed, files closed and signals restored.
        # Standalone only: CPython finalization alone exceeds the idle budget.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    raise SystemExit(code)
