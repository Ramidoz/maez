# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/machine_proprioception_v0/proc_sense.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""Process sense — a SNAPSHOT source, unprivileged.

Linux gives an unprivileged reader no exec/exit event stream (the proc
connector, fanotify, audit and eBPF all need a capability), so this channel
polls `/proc` and says so. A process instance is (body_node, boot, pid,
start-time ticks): a reused pid with a different start time is a different
instance. A delta between two snapshots establishes only the interval; it
never invents an exec or exit instant, and a process born and dead between
polls is unobservable by construction.
"""
from __future__ import annotations

import hashlib
import os

from core.body.senses import envelope as en

BACKEND_ID = "linux:/proc+psutil"
INSTANCE_ID_BASIS = "proc.instance@1|body_node_id|boot_id|pid|starttime_ticks"
BLINDNESS = "UNOBSERVABLE_BETWEEN_POLLS"


def instance_id(*, node, pid, starttime_ticks) -> str:
    basis = f"proc.instance@1|{node['body_node_id']}|{node['boot_id']}|{int(pid)}|{int(starttime_ticks)}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]


def _read(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        return exc


def _stat_fields(pid):
    raw = _read(f"/proc/{pid}/stat")
    if isinstance(raw, Exception):
        return None
    text = raw.decode("utf-8", "replace")
    # comm may contain spaces/parens: split after the LAST ')'
    head, _, rest = text.rpartition(")")
    comm = head.split("(", 1)[1] if "(" in head else ""
    fields = rest.split()
    # fields[0] is state (field 3); starttime is field 22 → index 19
    return {"comm": comm, "state": fields[0], "ppid": int(fields[1]),
            "starttime_ticks": int(fields[19])}


def _one(pid, node) -> dict | None:
    st = _stat_fields(pid)
    if st is None:
        return None
    try:
        exe_path, exe_basis = os.readlink(f"/proc/{pid}/exe"), f"readlink(/proc/{pid}/exe)"
    except OSError as exc:
        exe_path, exe_basis = None, f"unavailable:{type(exc).__name__}"
    cmd = _read(f"/proc/{pid}/cmdline")
    cmd_sha = None if isinstance(cmd, Exception) else hashlib.sha256(cmd).hexdigest()
    cg = _read(f"/proc/{pid}/cgroup")
    cgroup = None if isinstance(cg, Exception) else cg.decode("utf-8", "replace").strip().split(":", 2)[-1]
    try:
        uid = os.stat(f"/proc/{pid}").st_uid
    except OSError:
        uid = None
    return {"pid": int(pid), "ppid": st["ppid"], "starttime_ticks": st["starttime_ticks"],
            "instance_id": instance_id(node=node, pid=pid, starttime_ticks=st["starttime_ticks"]),
            "comm": st["comm"], "state": st["state"], "exe": exe_path, "exe_basis": exe_basis,
            "cmdline_sha256": cmd_sha, "cgroup": cgroup, "uid": uid}


def snapshot(*, node, segment, sequence, pids=None) -> dict:
    if pids is None:
        pids = sorted(int(n) for n in os.listdir("/proc") if n.isdigit())
    procs = [p for p in (_one(pid, node) for pid in pids) if p is not None]
    return en.sensor_record(
        segment=segment, node=node, channel_id="proc", backend_id=BACKEND_ID,
        kind="proc.snapshot@1", evidence_kind="snapshot", standing="SENSED",
        payload={"processes": procs, "count": len(procs), "instance_id_basis": INSTANCE_ID_BASIS,
                 "clock_ticks_per_s": os.sysconf("SC_CLK_TCK")},
        source_native_identity={"basis": "/proc/<pid>/stat field 22 (starttime) + pid"},
        sequence=sequence,
        coverage={"kind": "snapshot", "instant_only": True,
                  "short_lived_process_detection": BLINDNESS,
                  "event_source": "none_without_privilege"})


def delta(earlier, later, *, node=None, segment=None, sequence=0) -> dict:
    en.require_same_clock(earlier, later)
    a = {p["instance_id"]: p for p in earlier["payload"]["processes"]}
    b = {p["instance_id"]: p for p in later["payload"]["processes"]}
    both = [b[i] for i in b if i in a]
    new = [b[i] for i in b if i not in a]
    gone = [a[i] for i in a if i not in b]
    by_pid_gone = {p["pid"]: p for p in gone}
    reused = [{"pid": p["pid"], "earlier": by_pid_gone[p["pid"]]["instance_id"], "later": p["instance_id"]}
              for p in new if p["pid"] in by_pid_gone]
    payload = {"present_in_both": [{"instance_id": p["instance_id"], "pid": p["pid"]} for p in both],
               "newly_observed": [{"instance_id": p["instance_id"], "pid": p["pid"]} for p in new],
               "no_longer_observed": [{"instance_id": p["instance_id"], "pid": p["pid"]} for p in gone],
               "pid_reused": reused,
               "exact_exec_time": "UNKNOWN", "exact_exit_time": "UNKNOWN",
               "short_lived_process_detection": BLINDNESS}
    node = node or {"body_node_id": earlier.get("body_node_id"), "boot_id": earlier.get("boot_id"),
                    "clock_domains": {"mono": earlier["observed_mono"]["clock_domain"]}}
    segment = segment or {"segment_id": earlier.get("segment_id", "s")}
    return en.delta_record(kind="proc.delta@1", earlier=earlier, later=later, payload=payload,
                           node=node, segment=segment, sequence=sequence, channel_id="proc",
                           backend_id=BACKEND_ID)
