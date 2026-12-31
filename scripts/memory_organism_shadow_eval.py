"""Offline memory scorecard (Decisions 2, 12, 23, 25, 29 and DNS §§2–5).

python -m scripts.memory_organism_shadow_eval --snapshot-dir EXPORT --json-out report.json
Use --stage-from SOURCE instead for an explicit disposable copy. Accept a
flat export or a backup with memory/ and logs/. Reports require new paths
outside the inputs. Timings appear in Markdown only. JSON records gate
decisions, including any real latency budget failure.

An offline host can call main(argv, process_outcomes=...) with the original
ProcessOutcome objects. Disk journals alone cannot supply a sealed exit.
Layer 0 metadata may include prior_recall_count and prior_agreement_count
for the two F3 controls. For sleep, export positive replay_weight and a
boolean identity_anchor from the host's trust-partitioned ranker. Optional
logs/replay_traces.jsonl rows carry bond_scope, lifecycle_stage, situation,
recalled_ids, probabilities, root_id and predicted_at (the host clock).
No forecast, pin or sealed outcome is inferred from conversation text.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from functools import cached_property
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
import time

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.dispatcher.spec import CompositionSpec
from core.infra import paths
from core.memory import birth_phase
from core.memory.reconsolidation_graph import ProcessOutcome
from core.memory.scalable_narrative_weave import ScalableNarrativeWeaver, _terms
from core.plastic import memory_lens_evaluator as judge
from core.plastic import selectionist_sleep, situation_coder
from core.plastic.associative_weaver import _LINEAGE
from core.plastic.memory_experiment_reader import (
    MemoryExperimentReader,
    WitnessedOutcomeRecord,
    _isolated_path,
    assert_isolated_snapshot_dir,
    digest,
    objects,
)
from core.plastic.memory_lens_forge import LIMIT
from core.plastic.memory_phase2_bridge import (
    ReconsolidationPolicyLens,
    SensorCohort,
    run_unified_memory_tournament,
)
from core.self_dev.memory_lens_tool import _snapshot_phase
from core.self_dev.skill_guest import canonical
from scripts.memory_retrospective_miss_census import census

INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
ADMIT = "ADMIT_SHADOW"
REJECT = "REJECT"
_STAGES = {
    "census": "0 · F1 retrospective misses",
    "tournament": "1+2 · Retrieval tournament",
    "weave": "3 · Narrative weave",
    "sleep": "4 · RRR sleep dry run",
}
_DB_SUFFIXES = {".sqlite", ".sqlite3", ".db"}


def _path(value, *, staging_source=False):
    # POSIX abspath preserves a double leading slash. Normalize it before
    # comparing ancestors. Pass only the checked path to subsequent opens.
    if not os.fspath(value):
        raise ValueError("empty path")
    raw = Path(value).absolute()
    if any(p.is_symlink() for p in (*reversed(raw.parents), raw)):
        raise ValueError("linked path")
    path = Path("/" + os.path.abspath(raw).lstrip("/"))
    roots = (
        paths.home(),
        paths.data_dir(),
        Path(paths._LEGACY_DEFAULT_HOME),
        Path(__file__).resolve().parents[1],
    )
    configs = (paths.config_dir(), *(base / "config" for base in roots))
    if any(path.is_relative_to(p.resolve()) for p in configs):
        raise ValueError("configuration is never an input or destination")
    if staging_source:
        return path
    if path == birth_phase.default_ledger_path().resolve() or any(
        path.is_relative_to(p.resolve()) for p in (paths.memory_dir(), paths.logs_dir())
    ):
        raise ValueError("live data")
    return _isolated_path(path)


def _stamp(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("expected an isolated regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _inventory(root, *, staging):
    """Only walk the reader's layouts. Preserve empty memory/ and logs/ directories."""
    files = {}
    for parent in (root, root / "memory", root / "logs"):
        nested = ("plastic", ".workshop_skills", ".workshop_apprentices", "traces")
        for directory in (parent, *(parent / name for name in nested)):
            if directory.is_symlink():
                raise ValueError("linked input directory")
            if not directory.exists():
                continue
            _path(directory, staging_source=staging)
            if not directory.is_dir():
                raise ValueError("invalid input layout")
            if directory != root:
                files[directory] = None
            for item in sorted(directory.iterdir()):
                base, _, kind = item.name.rpartition("-")
                if kind in ("wal", "journal", "shm") and Path(base).suffix.lower() in _DB_SUFFIXES:
                    _stamp(item.lstat())
                    main = directory / base
                    if main.is_symlink() or not main.is_file() or not main.stat().st_size:
                        raise ValueError("orphan SQLite sidecar")
                    continue
                if item.suffix.lower() not in _DB_SUFFIXES | {".jsonl"}:
                    continue
                _path(item, staging_source=staging)
                files[item] = _stamp(item.lstat())
                if item.suffix.lower() not in _DB_SUFFIXES:
                    continue
                for suffix in ("-wal", "-journal"):
                    sidecar = item.with_name(item.name + suffix)
                    if sidecar.is_symlink() or sidecar.exists():
                        mark = _stamp(sidecar.lstat())
                        if mark[2] and (not staging or suffix == "-journal"):
                            raise ValueError("pending journal")
                        files[sidecar] = mark
    return files


def _open_file(path, flags):
    # Re-open every component without following links. A path checked before
    # a long tournament may no longer name the same directory at publication.
    directory = os.open(path.anchor, os.O_DIRECTORY | os.O_RDONLY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(path.name, flags | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    finally:
        os.close(directory)


def _copy(source, dest, mark):
    fd = _open_file(source, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if _stamp(os.fstat(fd)) != mark:
            raise ValueError("input changed")
        with dest.open("xb") as output:
            shutil.copyfileobj(stream, output)


def stage_isolated_snapshot(source_root, dest_dir):
    """Copy stable inputs without ever giving SQLite a source path or file descriptor.

    Capture the main file and WAL together, rebuild shared memory privately
    and use online backup there. Reject changed files and rollback journals.
    This checks stability, it cannot promise a cross-store transaction.
    """
    source = _path(source_root, staging_source=True)
    dest = _path(dest_dir)
    if not source.is_dir() or dest.is_relative_to(source) or source.is_relative_to(dest):
        raise ValueError("expected disjoint source and destination")
    files = _inventory(source, staging=True)
    dest.mkdir(mode=0o700, exist_ok=True)
    info = dest.lstat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700 or any(dest.iterdir()):
        raise ValueError("expected an empty private destination")
    for path, mark in files.items():
        target = dest / path.relative_to(source)
        if mark is None:
            target.mkdir(mode=0o700)
        elif path.suffix.lower() == ".jsonl":
            _copy(path, target, mark)
        elif path.suffix.lower() in _DB_SUFFIXES:
            with tempfile.TemporaryDirectory(dir=dest) as scratch:
                db = Path(scratch) / "input.db"
                _copy(path, db, mark)
                wal = path.with_name(path.name + "-wal")
                if wal in files and files[wal][2]:
                    _copy(wal, db.with_name("input.db-wal"), files[wal])
                with (
                    closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as src,
                    closing(sqlite3.connect(target)) as dst,
                ):
                    src.execute("PRAGMA trusted_schema=OFF")
                    src.backup(dst)
    if _inventory(source, staging=True) != files:
        raise ValueError("source changed during staging")
    return dest


def _scratch(source):
    # tempfile.gettempdir() may write a test file on its very first call.
    parent = _path(
        next((os.environ[k] for k in ("TMPDIR", "TEMP", "TMP") if os.environ.get(k)), "/tmp")
    )
    if parent.is_relative_to(source):
        raise ValueError("temporary directory overlaps source")
    return tempfile.TemporaryDirectory(dir=parent)


@contextmanager
def _snapshot(source, stage):
    if stage:
        with _scratch(source) as temp:
            yield stage_isolated_snapshot(source, temp)
    else:
        root = assert_isolated_snapshot_dir(source)
        files = _inventory(root, staging=False)
        yield root
        if _inventory(root, staging=False) != files:
            raise ValueError("snapshot changed during evaluation")


def _phase(reader):
    path = reader.path("ledger.db")
    if not birth_phase.s1_enabled() or not path.is_file() or not path.stat().st_size:
        return _snapshot_phase(reader)
    # Strict proof opens a second, locking connection. Run the same proof on
    # private pages copied through the snapshot reader's immutable connection.
    with _scratch(reader.root) as temp:
        with (
            reader.connect("ledger.db") as src,
            closing(sqlite3.connect(Path(temp) / "ledger.db")) as dst,
        ):
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
        return _snapshot_phase(MemoryExperimentReader(temp))


def _labels(row):
    return {k: row[k] for k in ("participants", "entities") if k in row}


def _clear_text(record, row):
    """Honor narrower grants and remove labeled identities before F1 or ranking."""
    meta = row.get("metadata", {})
    if not all(situation_coder._text_allowed(data) for data in (row, meta)):
        # Native workshop and belief priors explicitly supply structural
        # link keys without granting any text to Phase 0.
        if not row.get("text") and "memory_experiment" not in record.granted_flows:
            return record
        flows = tuple(f for f in record.granted_flows if f != "memory_experiment")
        return replace(record, text=None, granted_flows=flows, entity="", skill_name="")
    labels = _labels(row)
    nested = _labels(meta)
    if not labels and not nested:
        return record
    labels["metadata"] = nested

    def cleared(value):
        # Reuse the weaver's Decision 2 normalization, discarding the search terms.
        return _terms(labels, value, b"")[0] if value else value

    return replace(
        record,
        text=cleared(record.text),
        entity=cleared(record.entity),
        skill_name=cleared(record.skill_name),
    )


class _Reader(MemoryExperimentReader):
    """Retain the consent labels lost in Phase 0's flat projection, keyed by immutable occurrence."""

    def _allowed(self, row):
        return super()._allowed(row) and all(
            not situation_coder._denied(data, self.bond_scope) and not situation_coder._person(data)
            for data in (row, row.get("metadata", {}))
        )

    @cached_property
    def _inputs(self):
        # Native exit receipts predate explicit phase and privacy columns.
        # Respect any present on the export, binding to the exact verified row.
        rows, episodes, revisions, outcomes, excluded, issues, water = super()._inputs
        if any(o.source_kind == "tool_execution_receipt" for o in outcomes):
            permitted = {
                sha256(canonical(row).encode()).hexdigest()
                for row in objects(self.log("execution_receipts.jsonl"))
                if row.get("provenance_class") == "ordinary_life"
                and row.get("returncode") is not None
                and self._allowed({"bond_scope": "owner", **row})
                and all(situation_coder._text_allowed(d) for d in (row, row.get("metadata", {})))
            }
            outcomes = [
                o
                for o in outcomes
                if o.source_kind != "tool_execution_receipt" or o.content_sha256 in permitted
            ]
        return rows, episodes, revisions, outcomes, excluded, issues, water

    def _normalize(self, rows):
        self.details = {}
        prepared = []
        for row in rows:
            if not self._allowed(row):
                continue
            # external_untrusted lazily imports the live memory manager for
            # provenance_source. As in associative_weaver._trusted_lineage,
            # classify that field offline and keep every other taint check.
            clean = row.copy()
            if "metadata" in row:
                clean["metadata"] = row["metadata"].copy()
            for data in (clean, clean.get("metadata", {})):
                lineage = data.pop("provenance_source", None)
                if lineage and lineage not in _LINEAGE | {"user_utterance", "introspection"}:
                    data["external_untrusted"] = True
            (entry,) = super()._normalize([clean])
            at, record, change = entry
            if record is not None:
                if clean != row:
                    mark = digest(row)
                    record = replace(
                        record,
                        metadata_sha256=mark,
                        occurrence_hash=row.get("occurrence_hash") or mark,
                    )
                self.details[record.source_id, record.occurrence_hash] = row
                record = _clear_text(record, row)
            prepared.append((at, record, change))
        return sorted(prepared, key=lambda item: item[0])

    def _episode(self, ep, records, cutoff):
        if ep.get("provenance_source"):
            raise ValueError("unexpected native episode lineage")
        record = super()._episode(ep, records, cutoff)
        self.details[record.source_id, record.occurrence_hash] = ep
        for key in ep["source_memory_ids"]:
            record = _clear_text(record, self.original(records[key]))
        return _clear_text(record, ep)

    def original(self, record):
        # Revisions alter metadata_sha256 after the original observation.
        return self.details[record.source_id, record.occurrence_hash]


def _census(reader, manifest, k):
    result = census(reader, k=k)
    result["unavailable_count"] = len(result.pop("unavailable_sources"))
    return dict(
        result,
        total_atoms=len(manifest.eligible_records),
        witnessed_outcomes=len(manifest.witnessed_outcomes),
        demand_met=result["verdict"] == "DEMAND_CONFIRMED",
    )


def _arm(result, plan):
    """Only named metrics. In particular, never emit guest errors or state."""
    controls = result["controls"]
    causal = result["causal"]
    rent = result["rent"]
    valid = result["gates"]["invariants"]
    return dict(
        n=result["n"],
        verdict=result["verdict"],
        **result["utility"],
        **result["prediction"],
        **{
            k: controls[k]
            for k in (
                "incumbent",
                "time_index",
                "swap",
                "untrained",
                "placebo_rank",
                "placebo_p_value",
            )
        },
        best_placebo=max(controls["placebos"], default=None),
        **{k: causal[k] for k in ("ci_low", "ci_high", "paired_p", "holm_pass")},
        p95_within_limit=rent["p95_ms"] <= plan.max_p95_ms if valid else None,
        p95_limit_ms=plan.max_p95_ms,
        gates=result["gates"],
        pre_registration_digest=plan.pre_registration_digest,
        state_digest=result["state_digest"],
    )


def _tournament(reader, manifest, outcomes, fraction, k, timings):
    train, test, split = judge._split(manifest, fraction)
    training = [
        row.outcome_id
        for row in train
        if isinstance(row, WitnessedOutcomeRecord) and row.source_kind == "tool_execution_receipt"
    ]
    sealed = [outcomes[key] for key in training if key in outcomes]
    required = judge.PreRegisteredEvaluation.min_cases
    report = dict(
        verdict=INSUFFICIENT,
        arms={},
        plants_rejected=None,
        min_cases=required,
        train_fraction=fraction,
        split_digest=split,
        training_outcomes=len(sealed),
        training_exits=len(training),
        k=k,
        reason="too_few_linked_cases",
    )
    if (
        len(training) < 2
        or sum(
            isinstance(r, WitnessedOutcomeRecord) and r.source_kind == "tool_execution_receipt"
            for r in test
        )
        < required
    ):
        return report
    if any("ambiguous" in issue.reason for issue in manifest.unavailable_sources):
        report["reason"] = "ambiguous_ancestry"
        return report

    # Only the graph built in this private replay is available to the policy.
    spec = CompositionSpec.from_dict(
        dict(
            substrate_sources=["LIVED_GRAPH"],
            external_sources=[],
            composition_hint="SUBSTRATE_ONLY",
            provenance_framing="SUBSTRATE_ONLY_NO_FRESH_VALIDATION",
            inventory_witness="PRESENT",
            source_availability={"LIVED_GRAPH": "EXECUTABLE_PRESENT"},
            availability_limitations=[],
        )
    )
    probe = ReconsolidationPolicyLens(composition_spec=spec, bond_scope=reader.bond_scope)
    plan = judge.PreRegisteredEvaluation.freeze(
        reader,
        probe,
        evaluation_id="preflight",
        gap_id="memory-association",
        hypothesis="count linked process windows",
        train_fraction=fraction,
        k=k,
    )
    # Count actual causal links before spending the budget on the shuffle family.
    _, (_, windows), cases = judge._prepare(reader, plan)
    report.update(held_out_cases=len(cases), training_windows=len(windows))
    if len(windows) < 2 or len(cases) < required:
        return report
    del cases, windows

    def tags(field):
        result = {}
        for record in manifest.eligible_records:
            meta = reader.original(record).get("metadata", {})
            n = meta.get(field)
            if type(n) is int and n > 0:
                result[record.source_id] = n
        return result

    complete = len(sealed) == len(training)
    # None permits measurement of the non-policy arms. Without a valid
    # process-only swap, the bridge blocks admission across the family.
    run = run_unified_memory_tournament(
        reader,
        registry=None,
        training_outcomes=sealed if complete else None,
        composition_spec=spec,
        popularity_tags=tags("prior_recall_count"),
        agreement_tags=tags("prior_agreement_count"),
        train_fraction=fraction,
        k=k,
    )
    for name, result in run.results.items():
        report["arms"][name] = _arm(result, run.plans[name])
        if result["gates"]["invariants"]:
            timings[name] = result["rent"]["p95_ms"]
    plants = [report["arms"][name] for name in ("popularity", "self_confirmation")]
    if all(a["gates"]["invariants"] and a["abstention_rate"] < 1 for a in plants):
        report["plants_rejected"] = all(a["verdict"] == REJECT for a in plants)
    if not complete:
        report["reason"] = "missing_sealed_exits"
    elif report["plants_rejected"] is None:
        report["reason"] = "unmeasured_plants"
    else:
        passed = report["plants_rejected"] and all(
            report["arms"][name]["verdict"] == ADMIT for name in ("weaver", "policy")
        )
        report.update(verdict=ADMIT if passed else REJECT, reason=None)
    return report


class _LexicalEncoder:
    """Fold the offline lexical situation code for a pair-cost audit only."""

    dimension = 128
    model = situation_coder.contract_digest("vsa_lexical_only.v1")
    indexed = 0

    def encode(self, text):
        self.indexed += 1  # the weaver invokes this only after Decision 2 filtering
        vector = situation_coder.encode_situation(cue_tokens=text, contract="vsa_lexical_only.v1")
        return vector.reshape(self.dimension, -1).sum(axis=1)


def _eligible(reader, manifest):
    for record in manifest.eligible_records:
        if not judge._eligible(record) or "memory_experiment" not in record.granted_flows:
            continue
        yield record, reader.original(record)


def _weave(reader, manifest, timings):
    start = time.perf_counter_ns()
    encoder = _LexicalEncoder()
    index = ScalableNarrativeWeaver(
        encoder=encoder,
        # No semantic link calibration or publication in this work-count audit.
        distance_threshold=0.0,
        index_key=bytes.fromhex(digest(["weave", manifest.input_manifest_digest])),
    )
    for record, row in _eligible(reader, manifest):
        if record.source_kind != "lived_episode" or not record.text:
            continue
        # Phase 0 has already checked scope. Pass the original alias and
        # participant classifications to the weaver before any tokenization.
        labels = _labels(row)
        labels["metadata"] = _labels(row.get("metadata", {}))
        index.add_episode(
            dict(
                labels,
                id=record.source_id,
                summary=record.text,
                occurred_at=record.occurred_at_utc,
                authoritative_root_ids=record.root_ancestry,
                root_coverage="known",
                granted_flows=record.granted_flows,
            )
        )
    timings["weave"] = (time.perf_counter_ns() - start) / 1e6
    n = encoder.indexed
    total = n * (n - 1) // 2
    return dict(
        verdict="PASS" if total else INSUFFICIENT,
        episodes_indexed=n,
        pairs_evaluated=index.pairs_evaluated,
        exhaustive_pairs=total,
        pair_reduction_pct=100 * (1 - index.pairs_evaluated / total) if total else None,
    )


def _replays(reader, path, cohort, events, archive):
    from core.plastic.memory_phase2_bridge import _utc_ns

    candidates = {}
    for row in objects(path):
        root = row.get("root_id")
        if (
            root not in events
            or not reader._allowed(row)
            or row.get("lifecycle_stage") != reader.lifecycle_stage
            or root in cohort.quarantined
        ):
            continue
        clock = cohort._clocks[root]
        forecast, ids = row["predicted_at"], row["recalled_ids"]
        if type(forecast) is not int or not isinstance(ids, list) or root in candidates:
            raise ValueError("invalid or duplicate replay")
        at = forecast * 1_000_000_000 // clock.ticks_per_second
        if at > clock.start_ns or any(
            key not in archive
            or _utc_ns(judge._at(archive[key])) > at
            or not set(events[root].root_ancestry).isdisjoint(archive[key].root_ancestry)
            for key in ids
        ):
            continue
        candidates[root] = selectionist_sleep.ReplayTrace(
            row["situation"], ids, row["probabilities"], root, forecast, clock.outcome
        )
    # Two distinct executions may still share one authoritative turn root.
    seen = set()
    for trace in sorted(candidates.values(), key=lambda t: (t.observed_at, t.root_id)):
        roots = events[trace.root_id].root_ancestry
        if seen.isdisjoint(roots):
            seen.update(roots)
            yield trace


def _sleep(reader, manifest, cohort, events):
    archive, weights, pins = {}, {}, set()
    for record, row in _eligible(reader, manifest):
        meta = row.get("metadata", {})
        if "replay_weight" not in meta or type(meta.get("identity_anchor")) is not bool:
            continue
        key = record.source_id
        archive[key] = record
        weights[key] = meta["replay_weight"]
        if meta["identity_anchor"]:
            pins.add(key)
    report = dict(
        verdict=INSUFFICIENT,
        archive_size=len(weights),
        traces=0,
        identity_anchors_preserved=None,
        suppressed_count=None,
        distractor_suppression_ratio=None,
        replay_digest=None,
    )
    path = reader.log("replay_traces.jsonl")
    if not weights or not cohort or not path.is_file():
        return report
    try:
        traces = tuple(_replays(reader, path, cohort, events, archive))
        snapshot = selectionist_sleep.SleepSnapshot(weights, traces, pins)
    except (ValueError, TypeError, KeyError, OverflowError):
        return dict(report, reason="invalid_replay_export")
    if not traces:
        return report
    result = selectionist_sleep.renormalize(snapshot)
    receipt = result.receipt
    preserved = sum(result.weights[key] == weights[key] for key in pins)
    exposures = Counter(key for trace in traces for key in trace.recalled_ids)
    verdict = "PASS" if max(exposures.values()) >= snapshot.policy.min_exposures else INSUFFICIENT
    if preserved != len(pins) or receipt.preempted:
        verdict = REJECT
    return dict(
        verdict=verdict,
        traces=len(traces),
        archive_size=receipt.archive_size,
        identity_anchors_preserved=preserved,
        suppressed_count=receipt.suppressed_count,
        distractor_suppression_ratio=receipt.distractor_suppression_ratio,
        replay_digest=receipt.replay_digest,
    )


def _evaluate(root, args, process_outcomes):
    reader = _Reader(root, bond_scope=args.bond_scope)
    reader.lifecycle_stage = args.lifecycle_stage or _phase(reader)
    manifest = reader.read(knowledge_cutoff_utc=datetime.max.replace(tzinfo=UTC))
    outcomes = {}
    for outcome in process_outcomes:
        if type(outcome) is not ProcessOutcome or outcome.execution_root_id in outcomes:
            raise ValueError("invalid or duplicate outcome")
        outcomes[outcome.execution_root_id] = outcome
    # Bind every supplied envelope to a verified receipt before even counting
    # it. This also validates the end time and units used by the sleep pass.
    events = {
        o.outcome_id: o
        for o in manifest.witnessed_outcomes
        if o.source_kind == "tool_execution_receipt" and o.outcome_id in outcomes
    }
    cohort = (
        SensorCohort(reader, manifest, events.values(), outcomes.values()) if outcomes else None
    )
    timings = {}
    stages = {name: dict(verdict="SKIPPED") for name in _STAGES}
    selected = args.stage or _STAGES
    if "census" in selected:
        stages["census"] = _census(reader, manifest, args.k)
    if "tournament" in selected:
        stages["tournament"] = _tournament(
            reader, manifest, outcomes, args.train_fraction, args.k, timings
        )
    if "weave" in selected:
        stages["weave"] = _weave(reader, manifest, timings)
    if "sleep" in selected:
        stages["sleep"] = _sleep(reader, manifest, cohort, events)
    verdicts = {stage["verdict"] for stage in stages.values()}
    if REJECT in verdicts or "PREMATURE_ZERO_DEMAND" in verdicts:
        verdict = REJECT
    elif INSUFFICIENT in verdicts or "SKIPPED" in verdicts:
        verdict = INSUFFICIENT
    else:
        verdict = ADMIT
    return dict(
        schema_version="memory_organism_shadow_eval.v1",
        live_influence=False,
        lifecycle_stage=reader.lifecycle_stage,
        phase_basis="explicit_filter" if args.lifecycle_stage else "snapshot",
        input_manifest_digest=manifest.input_manifest_digest,
        verdict=verdict,
        **stages,
    ), timings


def _fmt(value):
    return "—" if value is None else f"{value:.4g}"


def _tournament_lines(t, timings):
    lines = [
        f"{t['training_outcomes']} of {t['training_exits']} training exits had sealed results. "
        f"Each arm needs at least {t['min_cases']} held-out cases.",
    ]
    if t["reason"]:
        lines.append(
            {
                "missing_sealed_exits": "Missing sealed exits block the policy and swap comparison. "
                "Other scores are descriptive only.",
                "too_few_linked_cases": "Too few independent training or held-out process links.",
                "unmeasured_plants": "The planted controls lacked usable prior tags or valid rankings.",
                "ambiguous_ancestry": "Ambiguous ancestry prevented a reliable split.",
            }[t["reason"]]
        )
    if t["arms"]:
        lines.extend(
            [
                "",
                f"| Arm | Cases | Hit@{t['k']} | Lexical | Time | Placebo rank | Holm | p95 ms | Verdict |",
                "|---|---:|---:|---:|---:|---:|---|---:|---|",
            ]
        )
        for name, arm in t["arms"].items():
            if not arm["gates"]["invariants"]:
                lines.append(f"| {name} | {arm['n']} | — | — | — | — | — | — | {arm['verdict']} |")
                continue
            lines.append(
                f"| {name} | {arm['n']} | {_fmt(arm['hit_at_k'])} | {_fmt(arm['incumbent'])} | "
                f"{_fmt(arm['time_index'])} | {arm['placebo_rank'] or '—'} | "
                f"{'pass' if arm['holm_pass'] else 'fail'} | {_fmt(timings.get(name))} | "
                f"{arm['verdict']} |"
            )
        lines.extend(
            [
                "",
                "Hit rate measures how often a shortlist includes a linked record. "
                "Holm adjusts for multiple comparisons. Lower placebo rank is better. "
                "The F3 plants are validation-only and cannot earn admission.",
            ]
        )
    return lines


def _markdown(report, timings):
    interpretation = {
        ADMIT: "The weaver and policy passed the offline gates. The evaluator rejected both plants.",
        INSUFFICIENT: "Some checks lack evidence or were skipped. Overall readiness is unknown.",
        REJECT: "At least one readiness check failed or the census did not establish demand.",
    }
    phase = report["phase_basis"].replace("_", " ")
    lines = [
        "# Memory organism shadow evaluation",
        "",
        f"**{report['verdict']}** · {report['lifecycle_stage']} ({phase}) · `live_influence: false`",
        "",
        interpretation[report["verdict"]],
        "This replay tests whether earlier records anticipate later observations. "
        "It cannot establish historical use or benefit. No live weights or recall paths changed.",
    ]
    for stage, title in _STAGES.items():
        row = report[stage]
        lines.extend(["", f"## {title} — {row['verdict']}"])
        if row["verdict"] == "SKIPPED":
            continue
        lines.append("")
        if stage == "census":
            modes = row["delivery_basis"]
            rate = f"{row['miss_rate']:.2%}" if row["evaluable"] else "unavailable"
            lines.append(
                f"The snapshot contains {row['total_atoms']} atoms. "
                f"{row['evaluable']} of {row['witnessed_outcomes']} witnessed outcomes were "
                f"scorable ({modes['recorded']} recorded, {modes['replayed']} lexical replays). "
                f"Miss rate {rate}. Demand requires at least {row['min_evaluable']} cases and 5% misses."
            )
        elif stage == "tournament":
            lines.extend(_tournament_lines(row, timings))
        elif stage == "weave":
            lines.append(
                f"{row['episodes_indexed']} eligible episodes, {row['pairs_evaluated']} of "
                f"{row['exhaustive_pairs']} possible pairs checked in {_fmt(timings['weave'])} ms. "
                f"Pair reduction (%) {_fmt(row['pair_reduction_pct'])}. "
                "This measures search work with a lexical encoder. Story quality remains untested."
            )
        else:
            lines.append(
                f"{row['archive_size']} weighted records and {row['traces']} replay traces."
            )
            if row["traces"]:
                lines.extend(
                    [
                        f"{row['identity_anchors_preserved']} identity anchors preserved. "
                        f"{row['suppressed_count']} records would lose weight. "
                        f"Fraction removed within that group {_fmt(row['distractor_suppression_ratio'])}.",
                        "",
                        f"Replay digest `{row['replay_digest']}`",
                    ]
                )
            else:
                lines.append("Sleep needs prior forecasts, eligible weights and sealed exits.")
    return "\n".join(lines) + "\n"


def _write(path, text):
    fd = _open_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with os.fdopen(fd, "w", encoding="utf8") as stream:
        stream.write(text)


def main(argv=None, *, process_outcomes=()):
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--snapshot-dir")
    inputs.add_argument("--stage-from", help="copy explicitly named inputs into private scratch")
    parser.add_argument(
        "--stage",
        action="append",
        choices=tuple(_STAGES),
        help="repeat to select benchmarks (default all)",
    )
    parser.add_argument("--lifecycle-stage", choices=("gestation", "lived", "rehearsal"))
    parser.add_argument("--bond-scope", default="owner")
    parser.add_argument("--k", type=int, default=6)
    parser.add_argument("--train-fraction", type=float, default=0.8)
    parser.add_argument("--json-out")
    parser.add_argument("--md-out", help="default to stdout")
    args = parser.parse_args(argv)
    try:
        stage = args.stage_from is not None
        if not 1 <= args.k <= LIMIT or not 0 < args.train_fraction < 1:
            raise ValueError("invalid budgets")
        source = _path(args.stage_from if stage else args.snapshot_dir, staging_source=stage)
        outputs = {}
        for name, value in (("json", args.json_out), ("md", args.md_out)):
            if value is not None:
                path = _path(value)
                if (
                    path.is_relative_to(source)
                    or path in outputs.values()
                    or path.exists()
                    or not path.parent.is_dir()
                ):
                    raise ValueError("invalid report destination")
                outputs[name] = path
        with _snapshot(source, stage) as root:
            report, timings = _evaluate(root, args, process_outcomes)
        markdown = _markdown(report, timings)
        if "json" in outputs:
            _write(
                outputs["json"],
                json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n",
            )
        if "md" in outputs:
            _write(outputs["md"], markdown)
        else:
            print(markdown, end="")
        return 0
    except (
        ValueError,
        TypeError,
        OSError,
        sqlite3.Error,
        LookupError,
        AttributeError,
        OverflowError,
        RecursionError,
        RuntimeError,
    ):
        print(
            "Evaluation refused. Check isolated inputs, evidence and new output paths.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
