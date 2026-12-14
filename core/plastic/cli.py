"""CLI for inspecting or exercising Maez's live Plastic Body-Brain organ.

Usage:
    python -m core.plastic.cli status
    python -m core.plastic.cli consolidate [--steps 24]
    python -m core.plastic.cli probe [--workload hash_scan] [--size 0.35]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from core.plastic.bridge import DEFAULT_STATE_DIR, LivePlasticOrgan
from core.plastic.motor import WORKLOADS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Maez Plastic Body-Brain CLI")
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show live physiological state and weight-update counts")
    p_cons = sub.add_parser("consolidate", help="Run a Maez-initiated sleep consolidation pass")
    p_cons.add_argument("--steps", type=int, default=24)

    p_probe = sub.add_parser("probe", help="Run one reversible silicon body probe and learn from it")
    p_probe.add_argument("--workload", choices=WORKLOADS, default="hash_scan")
    p_probe.add_argument("--size", type=float, default=0.35)

    args = parser.parse_args(argv)
    organ = LivePlasticOrgan(state_dir=Path(args.state_dir))

    if args.cmd == "status":
        s = organ.physiology_snapshot()
        out = {
            "body_feel": organ.format_body_feel(),
            "motor_updates": s["motor_updates"],
            "cortex_updates": s["cortex_updates"],
            "total_updates": s["total_updates"],
            "total_consolidations": organ.brain.total_consolidations + organ.cortex_brain.total_consolidations,
            "body_epoch": s["body_epoch"],
            "surprise": round(s["surprise"], 4),
            "curiosity_pressure": round(s["curiosity_pressure"], 4),
            "consolidation_pressure": round(s["consolidation_pressure"], 4),
            "body_shift_felt": s["body_shift_felt"],
            "gpu_temp_c": round(s["gpu_temp_c"], 1),
            "body_checkpoint_exists": organ.ckpt_path.exists(),
            "cortex_checkpoint_exists": organ.cortex_ckpt_path.exists(),
        }
    elif args.cmd == "consolidate":
        rep = organ.consolidate(steps=args.steps)
        out = {
            "steps": rep.steps,
            "samples_replayed": rep.samples_replayed,
            "loss_before": round(rep.loss_before, 4),
            "loss_after": round(rep.loss_after, 4),
            "pressure_before": round(rep.pressure_before, 4),
            "pressure_after": round(rep.pressure_after, 4),
        }
    else:
        out = organ.probe_body(workload=args.workload, size_scale=args.size)

    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
