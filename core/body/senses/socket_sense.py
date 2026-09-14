# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/machine_proprioception_v0/socket_sense.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""Socket sense — a SNAPSHOT source over psutil's `/proc/net` reading.

Ownership is recorded only when psutil established it through
`/proc/<pid>/fd` (own processes, unprivileged); otherwise the owner is
`unknown`, never guessed. Differences between snapshots are observational:
a socket newly observed is not a connect event and a port is not a purpose.
"""
from __future__ import annotations

from core.body.senses import envelope as en

BACKEND_ID = "psutil.net_connections(kind=inet)"
DELTA_NOTE = ("snapshot difference; not a connect/disconnect event — the source emitted no event")


def _addr(a):
    if not a:
        return None
    try:
        return {"ip": a.ip, "port": a.port}
    except AttributeError:
        return {"raw": str(a)}


def _rows():
    import psutil
    out = []
    for c in psutil.net_connections(kind="inet"):
        la, ra = _addr(c.laddr), _addr(c.raddr)
        key = f"{c.family.name}:{c.type.name}:{la and la['ip']}:{la and la['port']}->{ra and ra['ip']}:{ra and ra['port']}"
        out.append({"family": c.family.name, "type": c.type.name, "laddr": la, "raddr": ra,
                    "status": c.status, "inode": getattr(c, "inode", None) or None,
                    "socket_key": key + (f"#{c.inode}" if getattr(c, "inode", None) else ""),
                    "owner": ({"pid": c.pid, "basis": "psutil:/proc/<pid>/fd"} if c.pid
                              else {"pid": None, "basis": "unknown"})})
    out.sort(key=lambda r: r["socket_key"])
    return out


def snapshot(*, node, segment, sequence) -> dict:
    rows = _rows()
    return en.sensor_record(
        segment=segment, node=node, channel_id="net", backend_id=BACKEND_ID,
        kind="net.socket_snapshot@1", evidence_kind="snapshot", standing="SENSED",
        payload={"sockets": rows, "count": len(rows),
                 "owner_known": sum(1 for r in rows if r["owner"]["pid"]),
                 "owner_unknown": sum(1 for r in rows if not r["owner"]["pid"])},
        source_native_identity={"basis": "/proc/net/{tcp,tcp6,udp,udp6} inode via psutil"},
        sequence=sequence,
        coverage={"kind": "snapshot", "instant_only": True,
                  "other_users_sockets": "visible without owner (unprivileged)"})


def delta(earlier, later, *, node=None, segment=None, sequence=0) -> dict:
    en.require_same_clock(earlier, later)
    a = {r["socket_key"]: r for r in earlier["payload"]["sockets"]}
    b = {r["socket_key"]: r for r in later["payload"]["sockets"]}
    payload = {"present_in_both": [b[k] for k in b if k in a],
               "newly_observed": [b[k] for k in b if k not in a],
               "no_longer_observed": [a[k] for k in a if k not in b],
               "note": DELTA_NOTE}
    node = node or {"body_node_id": earlier.get("body_node_id"), "boot_id": earlier.get("boot_id"),
                    "clock_domains": {"mono": earlier["observed_mono"]["clock_domain"]}}
    segment = segment or {"segment_id": earlier.get("segment_id", "s")}
    return en.delta_record(kind="net.socket_delta@1", earlier=earlier, later=later, payload=payload,
                           node=node, segment=segment, sequence=sequence, channel_id="net",
                           backend_id=BACKEND_ID)
