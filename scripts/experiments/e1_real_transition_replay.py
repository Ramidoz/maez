"""Honest Sequential Replay over archived Stage-1 transitions.

ZERO synthetic data: replays a sealed read-only Stage-1 archive SQLite file
passed via `--archive-db` in strict chronological order (predict BEFORE seeing
outcome -> score -> update).

Honesty disclosures (per E1 §2.2 & Opus 5.5 audit):
- Historical replay does NOT substitute for live prospective E1 readiness.
- Missing `receipt_provenance_class` stays `"unknown"` (never defaulted to ordinary_life).
- Reports `lived_witnessed` (WC1/WC3) and `attempt_only` partitions strictly separately,
  alongside marginal, repeat-last, empirical, and competing neural baselines.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from core.infra.env_flags import strict_env_flag
from core.infra.paths import memory_dir


# Offline wire contract of Stage 1 §§3–5. The shadow organ has only two
# authorized importers. Compare these checks to its pure projection in tests.
_FRAME, _OUTCOME, _JOIN = "decision_frame", "channel_outcome", "witnessed_join"
_COMMON = set(
    "kind schema_version producer procedure_sha256 provenance_class execution_root_id "
    "turn_root_id recorded_wall_ns recorded_mono_ns clock_domain process_instance".split()
)
_ACTION = {"action", "tier", "execution_fingerprint"}
_FIELDS = {
    _FRAME: _COMMON
    | _ACTION
    | {"frame_site", "semantic_phase", "evidence_commitment", "predictions"},
    _OUTCOME: _COMMON
    | _ACTION
    | set(
        "source_kind source_sha256 observed_from receipt_turn_root_id receipt_provenance_class "
        "authority_decision execution_started execution_completed result_status failure_phase "
        "returncode returncode_origin state_transition output_sha256 stdout_sha256 stderr_sha256 "
        "receipt_started_wall receipt_ended_wall raised_exception attempt_class execution_boundary".split()
    ),
    _JOIN: _COMMON
    | {
        "frame_atom_id",
        "outcome_atom_id",
        "join_class",
        "witness_rule",
        "witness_inventory_sha256",
        "ordering",
        "standing",
    },
}
_INVENTORY = "3d88e1873106d6130068ebd6daa762606831343dcb3cccc182f8fabbfa974772"
_INVENTORY_PATH = (
    Path(__file__).resolve().parents[2] / "docs/provenance/transition_witness_inventory_v2.json"
)
# hooks._procedure_sha256 for the dispatch-bound writer. Earlier procedures
# could mint an otherwise perfect join across two invocations of one root.
# This is a format/procedure pin, not authentication of the archive's origin.
_DISPATCH_PROCEDURE = "abfbe5ea4c230252951c8860c977777c9c958efd8fb7d93cb3f023814afd1ce4"


class ArchiveRefused(ValueError):
    """A store-level failure. Do not release even an apparently valid prefix."""


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _hex(value, length=64):
    return (
        isinstance(value, str) and len(value) == length and bool(re.fullmatch("[0-9a-f]+", value))
    )


def _read_chain(con):
    if con.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ArchiveRefused("SQLite integrity")
    records = con.execute(
        "SELECT atom_id, kind, execution_root_id, process_instance, recorded_mono_ns, "
        "source_sha256, join_key, content FROM atoms ORDER BY rowid"
    )
    links = con.execute("SELECT seq, atom_id, prev_head, head FROM chain ORDER BY seq")
    head = hashlib.sha256(b"transition-shadow-chain-v1").hexdigest()
    last = None
    seen = set()
    for seq, (row, link) in enumerate(zip(records, links, strict=True), 1):
        aid, kind, root, process, mono, source, key, raw = row
        atom = json.loads(raw)
        if (
            kind not in _FIELDS
            or not isinstance(atom, dict)
            or atom.keys() != _FIELDS[kind]
            or atom["schema_version"] != "transition-shadow-v1"
            or not re.fullmatch(r"core\.transitions@1", atom["producer"])
            or not _hex(root, 32)
            or _canonical(atom) != raw
        ):
            raise ArchiveRefused("closed atom schema")
        expected = hashlib.sha256(kind.encode() + b"\0" + raw.encode()).hexdigest()
        if aid != expected or aid in seen:
            raise ArchiveRefused("atom address or duplicate")
        seen.add(aid)
        join_key = None
        if kind == _JOIN:
            join_key = "|".join(
                atom[k] for k in ("frame_atom_id", "outcome_atom_id", "witness_rule")
            )
        if (kind, root, process, mono, source, key) != (
            atom["kind"],
            atom["execution_root_id"],
            atom["process_instance"],
            atom["recorded_mono_ns"],
            atom.get("source_sha256"),
            join_key,
        ):
            raise ArchiveRefused("atom index mismatch")
        new_head = hashlib.sha256((head + aid).encode("ascii")).hexdigest()
        if link != (seq, aid, head, new_head):
            raise ArchiveRefused("chain mismatch")
        if kind == _FRAME:
            commitment = {
                "eligibility": "transition-shadow-eligibility-v1",
                "chain_seq": seq - 1,
                "chain_head_sha256": head,
                "last_atom_id": last,
                "ineligible_sources": [
                    "execution_receipts_jsonl_other_process",
                    "body_sinks",
                    "ledger",
                    "traces",
                    "memory_stores",
                ],
            }
            if _canonical(atom["evidence_commitment"]) != _canonical(commitment):
                raise ArchiveRefused("frame commitment mismatch")
        last, head = aid, new_head
        yield seq, aid, atom


def _attempt(o, exc):
    """Stage 1 classify_attempt, including handler refusal and errors after return."""
    if o["authority_decision"] == "refused":
        return "refused_in_handler" if o["execution_started"] else "refused"
    if o["execution_started"]:
        if o["execution_completed"]:
            return "completed_reported_success"
        if exc and exc["class"] == "core.actions.action_engine.PostExecutionError":
            return "post_execution_failed"
        return "timed_out" if exc and exc["timeout_family"] else "started_failed"
    if o["failure_phase"] == "dispatch" and exc and exc["class"] == "builtins.ValueError":
        return (
            "dispatch_mismatch"
            if exc["cause_class"] == "builtins.TypeError"
            else "unavailable_tool"
        )
    return "not_started_other"


def _boundary(o):
    """Recompute V2 from receipt facts. Malformed evidence cannot fall back to WA."""
    rc = o["returncode"]
    st = o["state_transition"]
    exc = o["raised_exception"]
    if (
        type(o["execution_started"]) is not bool
        or type(o["execution_completed"]) is not bool
        or (rc is not None and type(rc) is not int)
        or o["returncode_origin"] != ("absent" if rc is None else "channel")
        or any(
            o[k] is not None and not _hex(o[k])
            for k in ("output_sha256", "stdout_sha256", "stderr_sha256")
        )
    ):
        return None
    if st is not None and (
        not isinstance(st, dict)
        or st.keys() != {"target_path_sha256", "pre_sha256", "post_sha256"}
        or any(v is not None and not _hex(v) for v in st.values())
    ):
        return None
    if exc is not None and (
        not isinstance(exc, dict)
        or exc.keys() != {"class", "cause_class", "timeout_family", "origin"}
        or type(exc["timeout_family"]) is not bool
        or o["execution_completed"]
        or not isinstance(exc["class"], str)
        or not exc["class"]
        or (exc["cause_class"] is not None and not isinstance(exc["cause_class"], str))
        or exc["origin"] not in ("in_process_exc_info", "os_process_channel_timeout")
    ):
        return None
    if o["attempt_class"] != _attempt(o, exc) or (
        o["execution_completed"] and not o["execution_started"]
    ):
        return None
    # The projection keeps refusals at WA even with contradictory facts.
    # Replay additionally requires a coherent terminal ActionEngine receipt.
    result = (o["result_status"], o["failure_phase"])
    timeout = exc is not None and exc["origin"] == "os_process_channel_timeout"
    if o["authority_decision"] == "refused" or not o["execution_started"]:
        if o["execution_completed"] or rc is not None or st is not None or timeout:
            return None
        if o["authority_decision"] == "refused":
            return "none" if result == ("authority_refused", "authority") else None
        # workspace_lease.dispatch can fail before authority resolves. Only the
        # unstarted input-error shape records such an attempt, never an effect.
        if o["authority_decision"] in ("permitted", "unknown") and result == (
            "input_error",
            "dispatch",
        ):
            return "none"
        return None
    if o["authority_decision"] != "permitted" or result != (
        ("success", "") if o["execution_completed"] else ("runtime_error", "runtime")
    ):
        return None
    if timeout:
        if rc is not None or st is not None:
            return None
        if exc["timeout_family"] and "subprocess.TimeoutExpired" in (
            exc["class"],
            exc["cause_class"],
        ):
            return "process_timeout"
        return None
    if st and st["target_path_sha256"] and st["post_sha256"]:
        return "state_transition"
    if rc is not None:
        return "process_returncode"
    return "none"


def _exclude(rows, sources, references, rules):
    kinds = [atom["kind"] for _, _, atom in rows]
    if kinds == [_FRAME]:
        return "unresolved"
    if kinds == [_OUTCOME]:
        return "unframed"
    if kinds == [_FRAME, _OUTCOME]:
        return "missing_join"
    if kinds != [_FRAME, _OUTCOME, _JOIN]:
        return "ambiguous_or_unordered"
    (_, fid, f), (oi, oid, o), (ji, _, j) = rows
    if (
        ji != oi + 1
        or j["frame_atom_id"] != fid
        or j["outcome_atom_id"] != oid
        or references[fid] != 1
        or references[oid] != 1
    ):
        return "join_reference"
    if not _hex(o["source_sha256"]) or sources[o["source_sha256"]] != 1:
        return "receipt_reference"
    if (
        f["frame_site"] != "action_engine._execute_action:pre_gate"
        or f["semantic_phase"] != "pre_execution_state"
        or f["predictions"] != []
        or o["source_kind"] != "execution-receipt-v1"
        or o["observed_from"] != "in_process_receipt"
    ):
        return "origin"
    if (
        any(
            f[k] != o[k] or j[k] != o[k]
            for k in _COMMON - {"kind", "recorded_wall_ns", "recorded_mono_ns"}
        )
        or any(f[k] != o[k] for k in _ACTION)
        or type(f["tier"]) is not int
        or type(o["tier"]) is not int
        or not -(2**63) <= f["tier"] < 2**63
        or not _hex(f["execution_fingerprint"], 32)
        or not isinstance(f["action"], str)
        or not re.fullmatch(r"[a-z][a-z0-9_.]{0,63}|sha256:[a-f0-9]{64}", f["action"])
        or not isinstance(f["turn_root_id"], str)
        or not f["turn_root_id"]
        or o["receipt_turn_root_id"] != o["turn_root_id"]
    ):
        return "identity"
    if o["receipt_provenance_class"] != "ordinary_life" or o["provenance_class"] != "ordinary_life":
        return "provenance"
    process, domain = f["process_instance"], f["clock_domain"]
    if (
        not isinstance(process, str)
        or not re.fullmatch(r"[1-9][0-9]*:[0-9]+", process)
        or not isinstance(domain, str)
        or not re.fullmatch(r"mono:(?:[^:\s]+:)*[^:\s]+", domain)
        or domain.rsplit(":", 1)[-1] == "unknown"
    ):
        return "unknown_clock"
    fm, om, jm = (a["recorded_mono_ns"] for a in (f, o, j))
    if (
        any(type(t) is not int for t in (fm, om, jm))
        or not 0 <= fm < om <= jm
        or any(
            type(a["recorded_wall_ns"]) is not int or a["recorded_wall_ns"] <= 0 for a in (f, o, j)
        )
        or _canonical(j["ordering"])
        != _canonical(
            {
                "basis": "same_process_monotonic",
                "frame_mono_ns": fm,
                "outcome_mono_ns": om,
            }
        )
    ):
        return "ordering"
    try:
        start, end = o["receipt_started_wall"], o["receipt_ended_wall"]
        if (
            not isinstance(start, str)
            or not isinstance(end, str)
            or not 0 <= float(start) <= float(end)
            or not math.isfinite((float(end) - float(start)) * 1000)
        ):
            return "receipt_time"
    except ValueError:
        return "receipt_time"
    if f["procedure_sha256"] != _DISPATCH_PROCEDURE:
        return "dispatch_unverified"
    if j["witness_inventory_sha256"] != _INVENTORY:
        return "inventory"
    boundary = _boundary(o)
    if boundary is None or o["execution_boundary"] != boundary:
        return "boundary"
    rule = rules[{"state_transition": "WI2", "none": "WA"}.get(boundary, "WI1")]
    if (
        j["witness_rule"] != rule["rule_id"]
        or j["join_class"] != rule["join_class"]
        or j["standing"] != rule["standing"]
    ):
        return "standing"
    return None


def _sidecars(path):
    return [Path(str(path.resolve()) + suffix) for suffix in ("-wal", "-shm", "-journal")]


def _read_archive(path):
    """Validate the whole sealed backup before releasing events in commitment order."""
    roots = defaultdict(list)
    sources = Counter()
    references = Counter()
    try:
        if not path.is_file() or any(p.exists() for p in _sidecars(path)):
            raise ArchiveRefused("require a sealed, standalone SQLite backup")
        inventory = _INVENTORY_PATH.read_bytes()
        if hashlib.sha256(inventory).hexdigest() != _INVENTORY:
            raise ArchiveRefused("frozen inventory pin mismatch")
        rules = {r["rule_id"].split(":")[0]: r for r in json.loads(inventory)["rules"]}
        uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as con:
            for row in _read_chain(con):
                atom = row[2]
                roots[atom["execution_root_id"]].append(row)
                if atom["kind"] == _OUTCOME:
                    sources[atom["source_sha256"]] += 1
                elif atom["kind"] == _JOIN:
                    references.update((atom["frame_atom_id"], atom["outcome_atom_id"]))
    except ArchiveRefused:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError) as exc:
        raise ArchiveRefused("invalid archive, chain, or inventory") from exc

    excluded, admitted = Counter(), Counter()
    events = []
    for rows in roots.values():
        reason = _exclude(rows, sources, references, rules)
        if reason:
            excluded[reason] += 1
        else:
            admitted[rows[2][2]["standing"]] += 1
            events.extend(rows[:2])
    # Frames can interleave. A finished action cannot teach a still earlier
    # prediction just because its own frame was the first one in the archive.
    return [atom for _, _, atom in sorted(events)], {
        "roots": len(roots),
        "excluded_by_reason": dict(excluded),
        "admitted_by_standing": dict(admitted),
    }


def _load_real_transitions(db_path: Path) -> list[tuple[dict, dict]]:
    """Compatibility pair view, only after the stored IDs and standing were verified."""
    events, _ = _read_archive(db_path)
    outcomes = {e["execution_root_id"]: e for e in events if e["kind"] == _OUTCOME}
    return [(e, outcomes[e["execution_root_id"]]) for e in events if e["kind"] == _FRAME]


def _receipt(o):
    # The archive stores only a digest of the path. Carry that opaque identity
    # through the offline WC3 classifier, never a recovered or accessible path.
    state = o["state_transition"]
    if o["execution_boundary"] == "state_transition":
        state = dict(state, target_path="sha256:" + state["target_path_sha256"])
    return {
        "schema_version": o["source_kind"],
        "turn_root_id": o["receipt_turn_root_id"],
        "provenance_class": o["receipt_provenance_class"],
        "duration_ms": (float(o["receipt_ended_wall"]) - float(o["receipt_started_wall"])) * 1000,
        "state_transition": state,
        **{
            k: o[k]
            for k in (
                "execution_root_id",
                "action",
                "tier",
                "execution_fingerprint",
                "authority_decision",
                "execution_started",
                "execution_completed",
                "result_status",
                "returncode",
            )
        },
    }


def _score(events, report, tmp):
    from core.plastic.transition_learner import (
        ATTEMPT_CLASSES,
        WITNESSED_CLASSES,
        TransitionLearner,
    )

    with closing(
        TransitionLearner(
            db_path=Path(tmp) / "replay.db",
            neural_ckpt_path=Path(tmp) / "replay_neural.pt",
        )
    ) as learner:
        correct = defaultdict(Counter)
        last = {}
        pending = {}
        for event in events:
            root, action = event["execution_root_id"], event["action"]
            if event["kind"] == _FRAME:
                pred = learner.predict_before_action(
                    execution_root_id=root,
                    action=action,
                    tier=event["tier"],
                    fingerprint=event["execution_fingerprint"],
                )
                pending[root] = pred, last.get(action, {}).copy()
                continue
            pred, prior = pending.pop(root)
            score = learner.record_outcome_and_learn(
                _receipt(event),
                allow_non_ordinary=False,
                enforce_started_at_wall=False,
            )
            if score is None:
                report["unscored"]["learner_exclusion"] += 1
                continue
            standing = (
                "attempt_only" if event["execution_boundary"] == "none" else "lived_witnessed"
            )
            classes = WITNESSED_CLASSES if standing == "lived_witnessed" else ATTEMPT_CLASSES
            if score.standing != standing or score.actual_class not in classes:
                raise ArchiveRefused("learner disagrees with stored standing")
            report["outcome_class_counts"][score.actual_class] += 1
            report["standing_counts"][standing] += 1
            correct[standing]["repeat_last_same_action"] += (
                prior.get(standing) == score.actual_class
            )
            for name, probs in (
                ("marginal", pred.marginal_probs),
                ("empirical", pred.empirical_probs),
                ("neural", pred.neural_probs),
            ):
                correct[standing][name] += max(classes, key=probs.get) == score.actual_class
            last.setdefault(action, {})[standing] = score.actual_class

        for standing, n in report["standing_counts"].items():
            report["top1_by_standing"][standing] = {
                k: round(v / n, 4) for k, v in correct[standing].items()
            }
        # Preserve the old single-population lookup without pooling distinct targets.
        if len(report["top1_by_standing"]) == 1:
            report["top1_accuracy"] = next(iter(report["top1_by_standing"].values()))
        report["calibration"] = learner.calibration_summary()
        report["sample_gut_check_block"] = learner.format_lived_priors_for_planner()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sequential replay over a sealed Stage-1 transition archive."
    )
    parser.add_argument(
        "--archive-db",
        required=True,
        type=Path,
        help="Path to read-only archived Stage-1 SQLite DB",
    )
    parser.add_argument(
        "--report", type=Path, help="Override the historical JSON report destination"
    )
    args = parser.parse_args()
    archive_db = args.archive_db
    out_path = args.report or memory_dir() / "plastic" / "e1_real_replay_latest.json"
    if out_path.resolve() in [archive_db.resolve(), *_sidecars(archive_db)] or (
        out_path.exists() and archive_db.exists() and out_path.samefile(archive_db)
    ):
        parser.error("the report must be separate from the read-only archive")

    try:
        events, audit = _read_archive(archive_db)
        # The learner requires a live sealed exception for a process timeout.
        # Preserve its historical WI1 standing without inventing an exception.
        timeouts = {
            e["execution_root_id"]
            for e in events
            if e.get("execution_boundary") == "process_timeout"
        }
        events = [e for e in events if e["execution_root_id"] not in timeouts]
        report = {
            "source_db": str(archive_db),
            "population": "historical_replay",
            "prospective_scored": 0,
            "e1_witnessed_readiness": "NOT_READY",
            "note": (
                "Sequential replay over archived Stage-1 historical transitions (strictly "
                "pre-update scoring; historical replay does not satisfy E1 §2.2 live prospective "
                "readiness). Use e1_readiness on canonical receipts for the frozen census."
            ),
            "archive": audit,
            "unscored": Counter(timeout_requires_live_exception=len(timeouts)),
            "calibration": None,
            "top1_accuracy": None,
            "top1_by_standing": {},
            "outcome_class_counts": Counter(),
            "standing_counts": Counter(),
            "sample_gut_check_block": "",
        }
        if events:
            if strict_env_flag("MAEZ_TRANSITION_LEARNER_ENABLED"):
                raise ArchiveRefused("historical replay requires an offline learner")
            with tempfile.TemporaryDirectory(prefix="maez_e1_replay_") as tmp:
                _score(events, report, tmp)
    except ArchiveRefused as exc:
        parser.error(f"Archive refused ({exc}). E1 witnessed readiness NOT_READY")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Historical archive:", json.dumps(audit))
    print("Unscored:", dict(report["unscored"]))
    print("E1 witnessed readiness: NOT_READY", dict(report["standing_counts"]))
    print("Calibration:", json.dumps(report["calibration"], indent=2))
    print("Top-1 accuracy by standing:", report["top1_by_standing"])
    print("Outcome classes:", dict(report["outcome_class_counts"]))
    print("\n--- SAMPLE MECHANICAL GUT-CHECK BLOCK ---")
    print(report["sample_gut_check_block"])


if __name__ == "__main__":
    main()
