# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/machine_proprioception_v0/device_sense.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""Device sense — enumeration (a snapshot) apart from events.

The census walks sysfs read-only and records each device's `uevent` file
verbatim, hashed, with its devpath as source-native identity. Uevent parsing
is qualified against a fixture only; whether real hotplug events are
delivered to this body is UNQUALIFIED in Slice 1, and a census difference is
never called a hotplug event.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from core.body.senses import envelope as en

BACKEND_ID = "linux:sysfs(/sys/bus/*/devices, read-only)"
SYSFS_BUS = Path("/sys/bus")


def _census(limit=None) -> list:
    out = []
    for bus in sorted(SYSFS_BUS.iterdir()) if SYSFS_BUS.is_dir() else []:
        devs = bus / "devices"
        if not devs.is_dir():
            continue
        for link in sorted(devs.iterdir()):
            try:
                real = link.resolve()
                uevent = (real / "uevent").read_bytes() if (real / "uevent").is_file() else b""
            except OSError:
                continue
            devpath = "/" + str(real.relative_to("/sys/devices")) if str(real).startswith("/sys/devices/") else str(real)
            kv = dict(line.split("=", 1) for line in uevent.decode("utf-8", "replace").split("\n")
                      if "=" in line)
            out.append({"bus": bus.name, "devpath": "/devices" + devpath if not devpath.startswith("/devices") else devpath,
                        "sysfs_name": link.name, "uevent": kv,
                        "uevent_sha256": hashlib.sha256(uevent).hexdigest()})
            if limit and len(out) >= limit:
                return out
    return out


def snapshot(*, node, segment, sequence) -> dict:
    devices = _census()
    return en.sensor_record(
        segment=segment, node=node, channel_id="dev", backend_id=BACKEND_ID,
        kind="dev.snapshot@1", evidence_kind="snapshot", standing="SENSED",
        payload={"devices": devices, "count": len(devices),
                 "census_sha256": hashlib.sha256(
                     "\n".join(f"{d['devpath']} {d['uevent_sha256']}" for d in devices).encode()).hexdigest(),
                 "live_hotplug_events": "UNQUALIFIED"},
        source_native_identity={"basis": "sysfs devpath + uevent bytes"},
        sequence=sequence, coverage={"kind": "snapshot", "instant_only": True})


def parse_uevent(raw: bytes) -> dict:
    """Kernel uevent (netlink) wire format: 'action@devpath\\0KEY=VALUE\\0...'."""
    if b"@" not in raw.split(b"\0", 1)[0]:
        raise ValueError("not a uevent: missing 'action@devpath' header")
    header, _, rest = raw.partition(b"\0")
    action, _, devpath = header.decode("utf-8", "replace").partition("@")
    kv = dict(p.split("=", 1) for p in rest.decode("utf-8", "replace").split("\0") if "=" in p)
    return {"action": action, "devpath": devpath, "subsystem": kv.get("SUBSYSTEM"),
            "seqnum": int(kv["SEQNUM"]) if kv.get("SEQNUM", "").isdigit() else None,
            "properties": kv, "delivery_standing": "fixture_parse_only"}


def delta(earlier, later, *, node=None, segment=None, sequence=0) -> dict:
    en.require_same_clock(earlier, later)
    a = {d["devpath"]: d for d in earlier["payload"]["devices"]}
    b = {d["devpath"]: d for d in later["payload"]["devices"]}
    payload = {"newly_observed": sorted(k for k in b if k not in a),
               "no_longer_observed": sorted(k for k in a if k not in b),
               "uevent_changed": sorted(k for k in b if k in a and b[k]["uevent_sha256"] != a[k]["uevent_sha256"]),
               "note": "census difference; the source emitted no event to this body"}
    node = node or {"body_node_id": earlier.get("body_node_id"), "boot_id": earlier.get("boot_id"),
                    "clock_domains": {"mono": earlier["observed_mono"]["clock_domain"]}}
    segment = segment or {"segment_id": earlier.get("segment_id", "s")}
    return en.delta_record(kind="dev.delta@1", earlier=earlier, later=later, payload=payload,
                           node=node, segment=segment, sequence=sequence, channel_id="dev",
                           backend_id=BACKEND_ID)
