#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""One supervised organ, as a process. ISOLATED RESEARCH ONLY.

Runs one already-qualified sense channel in a loop and writes its real records
to a research sink. The organ's semantics are not touched: this file only
supplies the process, the loop, the signal handling and the sink path — the
runtime mechanics a unit file would otherwise supply.

Exit codes are runtime facts:
    0   the requested iterations completed, or SIGTERM was received and the
        loop closed its segment
    3   a required precondition was absent at startup; the missing names are
        written to the sink and the process exits rather than pretending
    4   the channel raised
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.body_runtime_v0 import preconditions as pc  # noqa: E402

EXIT_OK = 0
EXIT_PRECONDITION_ABSENT = 3
EXIT_CHANNEL_RAISED = 4

_STOP = {"requested": False}


def _on_term(signum, frame):
    _STOP["requested"] = True


def _sink_write(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True, separators=(",", ":"), default=str) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", required=True,
                    choices=["proc", "net", "dev", "res", "gui_active_window", "gui_atspi"])
    ap.add_argument("--sink", required=True)
    ap.add_argument("--iterations", type=int, default=0, help="0 = until SIGTERM")
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--crash-after", type=int, default=0,
                    help="iterations after which to abort (H3 fixture); 0 = never")
    ap.add_argument("--crash-mode", choices=["raise", "abort"], default="raise")
    args = ap.parse_args(argv)

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)
    sink = Path(args.sink)

    organ_by_channel = {
        "proc": "process_sense", "net": "socket_sense", "dev": "device_census",
        "res": "resource_sense", "gui_active_window": "active_window_sensor",
        "gui_atspi": "atspi_sensor",
    }
    organ = organ_by_channel[args.channel]
    spec = pc.ORGANS[organ]
    probes = pc.probe_all(spec["requires"])
    missing = [p for p in spec["requires"] if probes.get(p, {}).get("state") != pc.PRESENT]
    if missing:
        _sink_write(sink, {
            "schema": "body_runtime.organ_start_refusal@1",
            "organ_id": organ, "channel": args.channel, "pid": os.getpid(),
            "refusal": "PRECONDITION_ABSENT", "missing_preconditions": missing,
            "requires_gui": spec["requires_gui"],
            "probes": {k: {kk: vv for kk, vv in v.items() if kk != "observed"}
                       for k, v in probes.items()},
            "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        return EXIT_PRECONDITION_ABSENT

    # GUI organs have no headless loop by construction: reaching here means the
    # compositor bus answered, which is outside this qualification's scenarios.
    if spec["requires_gui"]:
        _sink_write(sink, {
            "schema": "body_runtime.organ_start@1", "organ_id": organ,
            "channel": args.channel, "pid": os.getpid(),
            "note": "GUI preconditions present; this worker does not drive GUI organs",
            "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        return EXIT_OK

    from research.browser_body_v0 import body_node as bn
    from research.machine_proprioception_v0 import device_sense as dv
    from research.machine_proprioception_v0 import envelope as en
    from research.machine_proprioception_v0 import proc_sense as ps
    from research.machine_proprioception_v0 import resource_sense as rs
    from research.machine_proprioception_v0 import socket_sense as ss

    channels = {
        "proc": (ps.snapshot, ps.BACKEND_ID, "proc"),
        "net": (ss.snapshot, ss.BACKEND_ID, "net"),
        "dev": (dv.snapshot, dv.BACKEND_ID, "dev"),
        "res": (rs.snapshot, rs.BACKEND_ID, "res"),
    }
    take, backend_id, channel_id = channels[args.channel]

    node = bn.body_node()
    seg = en.open_segment(node=node, channel_id=channel_id, backend_id=backend_id)
    _sink_write(sink, {"schema": "body_runtime.organ_start@1", "organ_id": organ,
                       "channel": channel_id, "pid": os.getpid(),
                       "segment_id": seg.get("segment_id"),
                       "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})

    i = 0
    try:
        while not _STOP["requested"]:
            rec = take(node=node, segment=seg, sequence=i)
            rec["_runtime_pid"] = os.getpid()
            _sink_write(sink, rec)
            i += 1
            if args.crash_after and i >= args.crash_after:
                if args.crash_mode == "abort":
                    os.abort()          # SIGABRT: a signalled termination
                raise RuntimeError(f"{organ}: injected fault after {i} iterations")
            if args.iterations and i >= args.iterations:
                break
            time.sleep(args.interval)
    except RuntimeError as exc:
        _sink_write(sink, {"schema": "body_runtime.organ_fault@1", "organ_id": organ,
                           "pid": os.getpid(), "detail": str(exc)[:200]})
        return EXIT_CHANNEL_RAISED
    except Exception as exc:  # any other channel error is a runtime fact, not a verdict
        _sink_write(sink, {"schema": "body_runtime.organ_fault@1", "organ_id": organ,
                           "pid": os.getpid(),
                           "detail": f"{type(exc).__name__}: {str(exc)[:200]}"})
        return EXIT_CHANNEL_RAISED

    _sink_write(sink, {"schema": "body_runtime.organ_stop@1", "organ_id": organ,
                       "pid": os.getpid(), "iterations": i,
                       "stopped_by_signal": _STOP["requested"],
                       "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
