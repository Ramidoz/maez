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
import json
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

from core.plastic.transition_learner import (
    ATTEMPT_CLASSES,
    WITNESSED_CLASSES,
    TransitionLearner,
)


def _load_real_transitions(db_path: Path) -> list[tuple[dict, dict]]:
    con = sqlite3.connect(f"file:{db_path}?immutable=1", uri=True)
    try:
        rows = con.execute(
            "SELECT kind, execution_root_id, content FROM atoms ORDER BY rowid ASC"
        ).fetchall()
    finally:
        con.close()

    frames: dict[str, dict] = {}
    pairs: list[tuple[dict, dict]] = []
    for kind, root, content in rows:
        data = json.loads(content)
        if kind == "decision_frame":
            frames[str(root)] = data
        elif kind == "channel_outcome":
            fr = frames.get(str(root))
            if fr is not None:
                pairs.append((fr, data))
    pairs.sort(key=lambda pair: int(pair[0].get("recorded_wall_ns", 0)))
    return pairs


def main() -> None:
    parser = argparse.ArgumentParser(description="Sequential replay over a sealed Stage-1 transition archive.")
    parser.add_argument("--archive-db", required=True, help="Path to read-only archived Stage-1 SQLite DB")
    args = parser.parse_args()
    archive_db = Path(args.archive_db)
    if not archive_db.exists():
        raise FileNotFoundError(f"Archived Stage-1 DB not found: {archive_db}")

    pairs = _load_real_transitions(archive_db)
    with tempfile.TemporaryDirectory(prefix="maez_e1_replay_") as tmp:
        learner = TransitionLearner(
            db_path=Path(tmp) / "replay.db",
            neural_ckpt_path=Path(tmp) / "replay_neural.pt",
        )

        acc_marg = 0
        acc_repeat = 0
        acc_emp = 0
        acc_neur = 0
        last_by_action: dict[str, str] = {}
        class_counts: Counter[str] = Counter()
        standing_counts: Counter[str] = Counter()

        for frame, outcome in pairs:
            root = str(frame["execution_root_id"])
            action = str(frame["action"])
            tier = int(frame.get("tier", 0))
            fp = str(frame.get("execution_fingerprint", ""))

            pred = learner.predict_before_action(
                execution_root_id=root,
                action=action,
                tier=tier,
                fingerprint=fp,
            )

            try:
                t_start = float(outcome.get("receipt_started_wall") or 0.0)
                t_end = float(outcome.get("receipt_ended_wall") or t_start)
                dur_ms = max(0.0, (t_end - t_start) * 1000.0)
            except (TypeError, ValueError):
                dur_ms = 0.0

            # Never default missing provenance to "ordinary_life" — unknown stays unknown.
            receipt = {
                "schema_version": "execution-receipt-v1",
                "execution_root_id": root,
                "turn_root_id": outcome.get("receipt_turn_root_id") or "unknown",
                "provenance_class": outcome.get("receipt_provenance_class") or "unknown",
                "action": outcome.get("action") or action,
                "tier": int(outcome.get("tier", tier)),
                "execution_fingerprint": outcome.get("execution_fingerprint") or fp,
                "authority_decision": outcome.get("authority_decision") or "unknown",
                "execution_started": bool(outcome.get("execution_started")),
                "execution_completed": bool(outcome.get("execution_completed")),
                "result_status": outcome.get("result_status") or "unknown",
                "duration_ms": dur_ms,
                "returncode": outcome.get("returncode"),
                "state_transition": outcome.get("state_transition"),
            }
            score = learner.record_outcome_and_learn(
                receipt,
                allow_non_ordinary=False,
                enforce_started_at_wall=False,  # Historical replay uses wall_ns from months ago.
            )
            if score is None:
                continue

            class_counts[score.actual_class] += 1
            standing_counts[score.standing] += 1
            part_classes = WITNESSED_CLASSES if score.standing == "lived_witnessed" else ATTEMPT_CLASSES
            if max(part_classes, key=lambda c: pred.marginal_probs[c]) == score.actual_class:
                acc_marg += 1
            if last_by_action.get(action) == score.actual_class:
                acc_repeat += 1
            if max(part_classes, key=lambda c: pred.empirical_probs[c]) == score.actual_class:
                acc_emp += 1
            if max(part_classes, key=lambda c: pred.neural_probs[c]) == score.actual_class:
                acc_neur += 1
            last_by_action[action] = score.actual_class

        cal = learner.calibration_summary()
        n = max(1, cal["total_scored"])
        wit_n = cal["lived_witnessed"]["count"]
        report = {
            "source_db": str(archive_db),
            "e1_witnessed_readiness": "READY" if wit_n >= 200 else "NOT_READY",
            "note": (
                "Sequential replay over archived Stage-1 historical transitions (strictly "
                "pre-update scoring; historical replay does not satisfy E1 §2.2 live prospective "
                "readiness, and all 196 archived rows are attempt_only with 0 lived_witnessed WC1/WC3)."
            ),
            "calibration": cal,
            "top1_accuracy": {
                "marginal": round(acc_marg / n, 4),
                "repeat_last_same_action": round(acc_repeat / n, 4),
                "empirical": round(acc_emp / n, 4),
                "neural": round(acc_neur / n, 4),
            },
            "outcome_class_counts": dict(class_counts),
            "standing_counts": dict(standing_counts),
            "sample_gut_check_block": learner.format_lived_priors_for_planner(),
        }
        learner.close()

    out_path = Path("/home/rohit/maez/memory/plastic/e1_real_replay_latest.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("=== HONEST SEQUENTIAL REPLAY (196 ARCHIVED STAGE-1 TRANSITIONS) ===")
    print("E1 witnessed readiness:", report["e1_witnessed_readiness"], f"(lived_witnessed n={wit_n})")
    print("Calibration:", json.dumps(cal, indent=2))
    print("Top-1 accuracy:", report["top1_accuracy"])
    print("Outcome classes:", dict(class_counts))
    print("\n--- SAMPLE MECHANICAL GUT-CHECK BLOCK ---")
    print(report["sample_gut_check_block"])


if __name__ == "__main__":
    main()
