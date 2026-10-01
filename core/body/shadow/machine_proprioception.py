#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Machine Proprioception Shadow Slice 1 — the organ runner. PREPARED, NOT ACTIVATED.

Channels: process, socket, unit, resource, device census. Not filesystem.
Cadence and retention are the frozen AMENDMENT C2 policy. The implementation
is the canonical machinery promoted into core/body/{afferent,senses} from the
research-qualified donors; nothing under research/ is imported at runtime.
The unit sense runs its own thread with the qualified systemd user-manager
D-Bus mechanics under the frozen C1 coverage ruling. The runner refuses to start
without a minted node carrier or with an open identity conflict, redacts
command-line hashes, and never reduces cadence under storage pressure. Since R3 a
cap bounds one SEGMENT of a channel, never its history: a full segment is sealed,
the next opened (`retention.rollover@1`), and sealed segments are archived
losslessly (core.body.afferent.segments). Persistence does not stop.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core.actions.execution_identity import PROVENANCE_SHADOW, provenance_class  # noqa: E402
from core.body.afferent import bus as ab  # noqa: E402
from core.body.afferent import io as iso  # noqa: E402
from core.body.afferent import ledgers as lg  # noqa: E402
from core.body.afferent import node_identity as ni  # noqa: E402
from core.body.afferent import registry as rg  # noqa: E402
from core.body.afferent import segments as sg  # noqa: E402
from core.body.afferent import state as st  # noqa: E402
from core.body.afferent import topology as tp  # noqa: E402
from core.body.senses import device_sense as dv  # noqa: E402
from core.body.senses import envelope as en  # noqa: E402
from core.body.senses import proc_sense as ps  # noqa: E402
from core.body.senses import resource_sense as rs  # noqa: E402
from core.body.senses import socket_sense as ss  # noqa: E402

CADENCE = {"proc_scan_s": 1.0, "proc_full_s": 600.0, "net_scan_s": 1.0, "net_full_s": 600.0,
           "unit_full_s": 3600.0, "res_s": 60.0, "fold_s": 600.0,
           # references held in the bounded queue become durable at least this often;
           # a low-change body would otherwise hold them in memory indefinitely
           "bus_drain_s": 60.0}
CAPS = {"bytes": 512 * 1024 * 1024, "days": 30}
REDACTED_PROC_FIELDS = ("cmdline_sha256",)
NODE_NOT_MINTED = "NODE_NOT_MINTED"
BYTES_READ_FOR_FOLD = 0            # bytes read from channel files by fold/recovery, for the boundedness proof
_read_file_bytes_counter = 0       # (kept for the test's patch target)
SNAPSHOT_KIND = {"proc": "proc.snapshot@1", "net": "net.socket_snapshot@1", "res": "res.snapshot@1",
                 "dev": "dev.snapshot@1", "unit": "unit.snapshot@1"}
ROW_KEY = {"proc": ("processes", "instance_id"), "net": ("sockets", "socket_key")}


def tail_since_last_snapshot(path: Path, snapshot_kind: str, block: int = 1 << 20) -> tuple:
    """Records from the LAST full snapshot to the end of the file, reading backwards in
    blocks — work bounded by (snapshot + deltas since), independent of file age.
    Returns (records, bytes_read)."""
    global BYTES_READ_FOR_FOLD
    if not path.is_file():
        return [], 0
    size = path.stat().st_size
    marker = ('"kind": "%s"' % snapshot_kind).encode()
    with path.open("rb") as fh:
        pos, buf, found = size, b"", None
        while pos > 0:
            step = min(block, pos); pos -= step
            fh.seek(pos); chunk = fh.read(step); buf = chunk + buf
            idx = buf.rfind(marker)
            if idx != -1:
                line_start = buf.rfind(b"\n", 0, idx) + 1
                found = line_start
                break
        if found is None:
            found = 0
        tail = buf[found:]
    BYTES_READ_FOR_FOLD += len(buf)
    recs = [json.loads(l) for l in tail.decode("utf-8", "replace").splitlines() if l.strip()]
    return recs, len(buf)


def tail_since_last_snapshot_across_segments(channel_dir: Path, snapshot_kind: str) -> tuple:
    """tail_since_last_snapshot over a segmented channel (R3): the active segment first, then
    earlier segments (plain or archived) until the last full snapshot is found. Records are
    returned in order from that snapshot to the end of the channel."""
    global BYTES_READ_FOR_FOLD
    d = Path(channel_dir)
    indices = sorted(sg.channel_indices(d, allow_recorded_gaps=True), reverse=True)
    collected: list = []
    total = 0
    marker = '"kind": "%s"' % snapshot_kind
    for i in indices:
        plain = sg.segment_path(d, i)
        if plain.is_file():
            recs, nbytes = tail_since_last_snapshot(plain, snapshot_kind)
            total += nbytes
            found = any(r.get("kind") == snapshot_kind for r in recs)
        else:
            # archived segment: two streamed passes (never the whole segment in memory)
            start, nbytes = 0, 0
            for k, x in enumerate(sg.iter_segment_lines(d, i)):
                nbytes += len(x)
                if marker.encode() in x:
                    start = k
            BYTES_READ_FOR_FOLD += nbytes
            total += nbytes
            recs = [json.loads(x) for k, x in enumerate(sg.iter_segment_lines(d, i)) if k >= start and x.strip()]
            found = any(r.get("kind") == snapshot_kind for r in recs)
        collected = recs + collected
        if found:
            break
    return collected, total


class ShadowRefused(RuntimeError):
    pass


def _paths(root: Path) -> dict:
    return {"root": root, "registry": root / "registry.jsonl", "ledgers": root / "ledgers.jsonl",
            "bus": root / "bus", "folds": root / "folds", "genesis": root / "genesis.jsonl",
            "channels": {c: root / c / "records.jsonl" for c in ("proc", "net", "unit", "res", "dev")},
            "caps": root / "retention.jsonl"}


def load_node(carrier: Path, genesis: Path) -> dict:
    if not carrier.is_file():
        raise ShadowRefused(NODE_NOT_MINTED)
    node_id = carrier.read_text(encoding="utf-8").strip()
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    witnesses, resolutions = [], []
    if genesis.is_file():
        for line in genesis.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("kind") == "body.node.boot@1" and r.get("body_node_id") == node_id:
                witnesses.append({"body_node_id": node_id, "boot_id": r["boot_id"], "machine_attributes": r.get("machine_attributes", {}),
                                  "first_seen_wall": r["first_seen_wall"], "last_seen_wall": r.get("last_seen_wall", r["first_seen_wall"]),
                                  "source_record_id": f"boot:{r['boot_id']}"})
            elif r.get("kind") == "body.node.conflict_resolution@1":
                resolutions.append(r)
    ok, why = ni.participation(node_id, conflicts=ni.detect_conflicts(witnesses), resolutions=resolutions)
    if not ok:
        raise ShadowRefused(why)
    return {"body_node_id": node_id, "boot_id": boot, "clock_domains": {"mono": f"mono:{node_id}:{boot}", "wall": "wall:utc"}}


def redact_proc(snapshot: dict) -> dict:
    for p in snapshot["payload"]["processes"]:
        for f in REDACTED_PROC_FIELDS:
            if f in p:
                p[f] = None
        p["cmdline_retention"] = "not_retained_by_policy"
    snapshot["payload_sha256"] = en.es.payload_hash(snapshot["payload"])
    return snapshot


class Sink:
    """Append-only and segmented (R3). CAPS["bytes"] bounds each SEGMENT, not the history:
    a full segment is sealed (sha256 recorded) and the next one opened, so persistence never
    stops. Sealed segments other than the legacy records.jsonl are archived losslessly (see
    core.body.afferent.segments). A rollover is announced in retention.jsonl."""

    def __init__(self, path: Path, caps_path: Path, name: str, *, check=None):
        self.path, self.caps_path, self.name = path, caps_path, name
        self.capped = False          # kept for readers of the attribute; never set since R3
        self._check = check or (lambda target: None)
        self.store = sg.SegmentedChannel(path.parent, cap_bytes=CAPS["bytes"], name=name)
        self.last_path = None

    def write(self, rec: dict, *, ensure_ascii: bool = True):
        """Persist one record; returns the segment Path it was written to (always truthy)."""
        line = json.dumps(rec, sort_keys=True, default=str, ensure_ascii=ensure_ascii) + "\n"
        with self.store._lock:                        # rollover detection is atomic with the append
            self.store.cap = CAPS["bytes"]
            self._check(self.store.active_path())
            before = self.store.active_index()
            t0 = time.monotonic()
            written = self.store.append(line)
            spent = time.monotonic() - t0
            rolled = self.store.active_index() != before
        self._check(written)
        if rolled:
            iso.append_durably(self.caps_path,
                               json.dumps({"kind": "retention.rollover@1", "sink": self.name, "cap_bytes": CAPS["bytes"],
                                           "sealed_index": before, "active_path": written.name,
                                           "first_record_in_new_segment": {"kind": rec.get("kind"),
                                                                           "sequence": rec.get("sequence"),
                                                                           "event_id": rec.get("event_id")},
                                           "rollover_wall_s": round(spent, 3),
                                           "at_unix": time.time(), "provenance_class": PROVENANCE_SHADOW,
                                           "note": ("segment sealed and next opened; persistence continues. The organ "
                                                    "loop was blocked for rollover_wall_s (seal hash and archival); "
                                                    "scans due in that window were not taken")}) + "\n")
        self.last_path = written
        return written


class ShadowOrgan:
    def __init__(self, *, root: Path, carrier: Path, node=None, unit_backend=None):
        if provenance_class() != PROVENANCE_SHADOW:
            raise ShadowRefused(f"this organ runs only as provenance {PROVENANCE_SHADOW!r}")
        self.p = _paths(root)
        self.node = node or load_node(carrier, self.p["genesis"])
        _check = self._guard_check(self.p["root"])
        self.sinks = {c: Sink(path, self.p["caps"], c, check=_check) for c, path in self.p["channels"].items()}
        self._channel_of = {str(path): c for c, path in self.p["channels"].items()}
        self.bus = ab.Bus(node=self.node, store=self.p["bus"], capacity=1024, drain_every=64,
                          writer=self._guarded_writer(root))
        self.segments, self.seq = {}, {}
        never = float("-inf")             # every cadence fires on the first tick
        self.last = {"proc": None, "net": None, "proc_full": never, "net_full": never, "unit_full": never, "res": never, "fold": never}
        self.unit_backend = unit_backend
        self.unit_state = "not_started"
        self._reg = []

    # -- registry -----------------------------------------------------------
    def register(self):
        t = time.monotonic_ns()
        for organ, backend, ch, kind in (("proprio.process", ps.BACKEND_ID, "proc", "snapshot"),
                                          ("proprio.socket", ss.BACKEND_ID, "net", "snapshot"),
                                          ("proprio.unit", "systemd user manager via D-Bus (dbus-fast)", "unit", "event_driven"),
                                          ("proprio.resource", rs.BACKEND_ID, "res", "snapshot"),
                                          ("proprio.device_census", dv.BACKEND_ID, "dev", "snapshot")):
            ev = rg.registered(organ_id=organ, node=self.node, backend_id=backend, backend_version="research-qualified baccd0c/b47d83a",
                               channels=[{"channel_id": ch, "coverage_kind": kind}], requires_gui=False, requires_owner_grant="none",
                               requires_privilege="none", config_sha256=json.dumps(CADENCE, sort_keys=True), at_mono=t)
            ev["provenance_class"] = PROVENANCE_SHADOW
            self._reg.append(ev)
            self._append(self.p["registry"], ev)
            self._append(self.p["registry"], dict(rg.armed(organ_id=organ, node=self.node, at_mono=t + 1), provenance_class=PROVENANCE_SHADOW))

    @staticmethod
    def _guard_check(root: Path):
        """The canonical body-evidence guard: only beneath this organ's root, never a
        cognition, memory, trace or receipt store."""
        root = root.resolve()
        forbidden = ("traces", "memory", "execution_receipts", "telegram_egress", "consequence")

        def check(path) -> Path:
            target = Path(path).resolve()
            if root not in target.parents:
                raise ShadowRefused(f"shadow evidence may only be written beneath {root}: {target}")
            if any(f in target.parts or f in target.name for f in forbidden):
                raise ShadowRefused(f"shadow evidence may never reach {target}")
            return target
        return check

    @staticmethod
    def _guarded_writer(root: Path):
        check = ShadowOrgan._guard_check(root)

        def write(rec: dict, path) -> Path:
            target = check(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            iso.append_durably(target, json.dumps(rec, ensure_ascii=False, sort_keys=True, default=str) + "\n")
            return target
        return write

    def _append(self, path: Path, rec: dict):
        ch = getattr(self, "_channel_of", {}).get(str(path))
        if ch is not None:
            # channel records (segment open/close, gaps, unit status) go through the same
            # segmented sink as observations: no write bypasses rollover (R3)
            self.sinks[ch].write(rec, ensure_ascii=False)
            return
        self._guarded_writer(self.p["root"])(rec, path)
        return

    def _segment(self, ch, backend):
        if ch not in self.segments:
            self.segments[ch] = en.open_segment(node=self.node, channel_id=ch, backend_id=backend)
            self.seq[ch] = 0
            self._append(self.p["channels"][ch], dict(self.segments[ch], provenance_class=PROVENANCE_SHADOW))
        return self.segments[ch]

    def _next(self, ch):
        s = self.seq[ch]; self.seq[ch] += 1; return s

    def _persist(self, ch, rec, organ_id):
        rec = dict(rec, provenance_class=PROVENANCE_SHADOW)
        if rec.get("evidence_kind") == "snapshot":
            self._latest = getattr(self, "_latest", {}); self._latest[ch] = rec
        written = self.sinks[ch].write(rec)
        if written:
            # the locator names the segment file this record was actually written to
            self.bus.ingest(rec, organ_id=organ_id, location={"kind": "jsonl_record", "path": str(written)})
            self._append(self.p["ledgers"], dict(lg.output_link(organ_id=organ_id, evidence_id=rec["event_id"], opportunity_id=None,
                                                                node=self.node, at_mono=rec["observed_mono"]["mono_ns"]),
                                                 provenance_class=PROVENANCE_SHADOW))
        return rec

    def startup(self):
        """The exact activation sequence, in the only order that is valid: the bus
        segment must exist before any organ persists evidence (the first live start
        on 2026-09-13 crash-looped because the device census ran before the bus opened)."""
        self.bus.open()
        self.register()
        self.device_census()
        loop = UnitLoop(self)
        loop.start()
        return loop

    # -- one tick of the C2 policy -------------------------------------------
    def tick(self, now: float | None = None) -> dict:
        now = time.monotonic() if now is None else now
        out = {}
        for ch, sense, organ, backend, delta_fn, full_key, scan_key in (
                ("proc", lambda seg, s: redact_proc(ps.snapshot(node=self.node, segment=seg, sequence=s)), "proprio.process", ps.BACKEND_ID, ps.delta, "proc_full", "proc_scan_s"),
                ("net", lambda seg, s: ss.snapshot(node=self.node, segment=seg, sequence=s), "proprio.socket", ss.BACKEND_ID, ss.delta, "net_full", "net_scan_s")):
            seg = self._segment(ch, backend)
            opp = lg.opportunity(organ_id=organ, kind="scan_due", basis="cadence", node=self.node, at_mono=time.monotonic_ns())
            self._append(self.p["ledgers"], dict(opp, provenance_class=PROVENANCE_SHADOW))
            snap = sense(seg, self._next(ch))
            full_due = now - self.last[full_key] >= CADENCE[f"{ch}_full_s"]
            if full_due or self.last[ch] is None:
                self._persist(ch, snap, organ); self.last[full_key] = now; out[ch] = "full"
            else:
                d = delta_fn(self.last[ch], snap, node=self.node, segment=seg, sequence=self._next(ch))
                changed = (d["payload"]["added_count"] + d["payload"]["removed_count"] + d["payload"]["changed_count"]) > 0
                if changed:
                    self._persist(ch, d, organ); out[ch] = "delta"
                else:
                    out[ch] = "unchanged_not_persisted"
            self.last[ch] = snap
        if now - self.last["res"] >= CADENCE["res_s"]:
            seg = self._segment("res", rs.BACKEND_ID)
            self._persist("res", rs.snapshot(node=self.node, segment=seg, sequence=self._next("res"), fs_paths=[str(self.p["root"])]), "proprio.resource")
            self.last["res"] = now; out["res"] = "snapshot"
        if now - self.last["fold"] >= CADENCE["fold_s"]:
            self.fold(); self.last["fold"] = now; out["fold"] = "written"
        if now - self.last.get("drain", float("-inf")) >= CADENCE["bus_drain_s"]:
            self.bus.drain(); self.last["drain"] = now; out["drain"] = "written"
        return out

    def device_census(self):
        seg = self._segment("dev", dv.BACKEND_ID)
        self._persist("dev", dv.snapshot(node=self.node, segment=seg, sequence=self._next("dev")), "proprio.device_census")

    # -- unit sense, under the C1 ruling -------------------------------------
    def unit_backend_unavailable(self, exc):
        self.unit_state = "not_started_due_to_backend_unavailable"
        self._append(self.p["channels"]["unit"], {"kind": "unit.unavailable@1", "reason": self.unit_state, "detail": type(exc).__name__,
                                                  "provenance_class": PROVENANCE_SHADOW, "coverage": {"kind": "unavailable"}, "is_gap": False,
                                                  "note": "the backend library is missing; nothing is claimed about the source"})

    def unit_source_unavailable(self, exc):
        self.unit_state = "not_started_due_to_source_unavailable"
        self._append(self.p["channels"]["unit"], {"kind": "unit.unavailable@1", "reason": self.unit_state, "detail": type(exc).__name__,
                                                  "provenance_class": PROVENANCE_SHADOW, "coverage": {"kind": "unavailable"}, "is_gap": False})

    def unit_connected(self, seg):
        self.segments["unit"] = seg; self.seq["unit"] = 0; self.unit_state = "connected"
        self._append(self.p["channels"]["unit"], dict(seg, provenance_class=PROVENANCE_SHADOW))
        return seg

    def persist_unit(self, rec):
        if rec.get("kind") == "unit.snapshot@1":
            self._unit_last_snapshot = rec
        return self._persist("unit", rec, "proprio.unit")

    def unit_start(self, connect):
        """Synchronous form of the C1 cases (used by the fixture tests)."""
        try:
            seg = connect()
        except ImportError as exc:
            self.unit_backend_unavailable(exc); return None
        except Exception as exc:
            self.unit_source_unavailable(exc); return None
        return self.unit_connected(seg)

    def unit_transport_lost(self):
        seg = self.segments.get("unit")
        if seg is None:
            return None
        closed = en.close_segment(seg, node=self.node, reason="transport_lost")
        self._append(self.p["channels"]["unit"], dict(closed, provenance_class=PROVENANCE_SHADOW))
        self.segments["unit"] = None; self.unit_state = "transport_lost"
        self._pending_unit_gap = closed
        return closed

    def unit_reconnected(self, seg):
        closed = getattr(self, "_pending_unit_gap", None)
        seg = dict(seg, previous_segment_id=closed["segment_id"] if closed else None, open_reason="reconnect")
        if closed:
            gap = en.gap_record(node=self.node, channel_id="unit", closed_segment=closed, new_segment=seg)
            self._append(self.p["channels"]["unit"], dict(gap, provenance_class=PROVENANCE_SHADOW))
            self._gaps = getattr(self, "_gaps", []) + [gap]
            self._pending_unit_gap = None
        self.segments["unit"] = seg; self.unit_state = "connected"
        self._append(self.p["channels"]["unit"], dict(seg, provenance_class=PROVENANCE_SHADOW))
        return seg

    def unit_disarm(self, reason="intentional_disarm"):
        seg = self.segments.get("unit")
        if seg:
            closed = en.close_segment(seg, node=self.node, reason=reason)
            self._append(self.p["channels"]["unit"], dict(closed, provenance_class=PROVENANCE_SHADOW))
            self.segments["unit"] = None
        self.unit_state = reason
        return None                       # no gap: the organ was not expected to operate

    # -- folds (bounded, AMENDMENT G2) --------------------------------------
    def _fold_source(self):
        """Latest canonical snapshot per channel plus current segments and gaps —
        never the channel files."""
        recs = []
        for ch in ("proc", "net"):                       # the latest SCAN snapshot (the canonical current state)
            if self.last.get(ch) is not None:
                recs.append(self.last[ch])
        for ch in ("res", "dev"):                        # the latest persisted snapshot
            if getattr(self, "_latest", {}).get(ch) is not None:
                recs.append(self._latest[ch])
        if getattr(self, "_unit_last_snapshot", None) is not None:
            recs.append(self._unit_last_snapshot)
        for ch, seg in self.segments.items():
            if seg:
                recs.append(dict(seg, record_kind="sensor_segment"))
        return recs

    def fold(self):
        from core.body.senses import delta_state as ds
        recs = self._fold_source()
        sensor = [r for r in recs if r.get("record_kind") == "sensor_record"]
        gaps = list(getattr(self, "_gaps", []))
        losses = list(getattr(self.bus, "_loss_count_records", []))
        now = time.monotonic_ns()
        kinds = {"proc": "snapshot", "net": "snapshot", "res": "snapshot", "dev": "snapshot",
                 "unit": "event_driven" if self.unit_state == "connected" else "unavailable"}
        state = st.fold(recs, gaps=gaps, losses=losses, node=self.node, now_mono=now, clock_domain=self.node["clock_domains"]["mono"],
                        freshness_windows={"proc": 2_000_000_000, "net": 2_000_000_000, "res": 120_000_000_000}, channel_kinds=kinds)
        state["channel_state_sha256"] = {ch: ds.state_sha256(self.last[ch]["payload"][ROW_KEY[ch][0]], ROW_KEY[ch][1])
                                         for ch in ("proc", "net") if self.last.get(ch) is not None}
        state["fold_source"] = "latest_snapshot_per_channel+current_segments (bounded)"
        topo = tp.fold(sensor, node=self.node)
        self._append(self.p["folds"] / "state.jsonl", dict(state, provenance_class=PROVENANCE_SHADOW))
        self._append(self.p["folds"] / "topology.jsonl", {"topology_sha256": topo["topology_sha256"], "nodes": len(topo["nodes"]),
                                                          "edges": len(topo["edges"]), "coverage": topo["coverage"], "now_mono": now,
                                                          "provenance_class": PROVENANCE_SHADOW})
        return state, topo

    def recover_current_state(self) -> dict:
        """Restart recovery: latest persisted full snapshot + the v2 deltas after it,
        per channel, read from the tail of the file. Bounded by the snapshot window."""
        from core.body.senses import delta_state as ds
        out = {}
        for ch in ("proc", "net"):
            recs, nbytes = tail_since_last_snapshot_across_segments(self.p["channels"][ch].parent, SNAPSHOT_KIND[ch])
            rows_key, id_key = ROW_KEY[ch]
            snap = next((r for r in recs if r.get("kind") == SNAPSHOT_KIND[ch]), None)
            if snap is None:
                out[ch] = {"state": [], "rows": 0, "state_sha256": None, "bytes_read": nbytes, "deltas_applied": 0, "basis": "no_snapshot"}
                continue
            state = snap["payload"][rows_key]; applied = 0; chain_breaks = []
            for r in recs:
                if r.get("kind") != f"{'proc' if ch == 'proc' else 'net.socket'}.delta@2":
                    continue
                if r["payload"].get("previous_state_sha256") != ds.state_sha256(state, id_key):
                    chain_breaks.append(r.get("event_id"))       # recorded, never skipped silently
                    continue
                state = ds.apply_delta(state, r["payload"], id_key); applied += 1
            out[ch] = {"state": state, "rows": len(state), "state_sha256": ds.state_sha256(state, id_key), "bytes_read": nbytes,
                       "deltas_applied": applied, "chain_breaks": chain_breaks, "basis": "latest_snapshot+deltas_after"}
        return out

    def close(self, reason="intentional_disarm"):
        for ch, seg in list(self.segments.items()):
            if seg and ch != "unit":
                self._append(self.p["channels"][ch], dict(en.close_segment(seg, node=self.node, reason=reason), provenance_class=PROVENANCE_SHADOW))
        self.unit_disarm(reason)
        self.bus.close(reason=reason)


class UnitLoop(threading.Thread):
    """The unit sense in its own thread, under the frozen C1 ruling.

    manager absent at start → `not_started_due_to_source_unavailable`, no segment,
    not a gap (retried with backoff, still not a gap); transport lost after a
    segment → `transport_lost` close, `sensor.gap@1` on reconnect, fresh snapshot;
    intentional disarm → explicit close, no gap; backend unavailable → typed
    backend refusal, never blamed on the source.
    """

    SIGNAL_POLL_S = 0.2

    def __init__(self, organ: "ShadowOrgan", *, backoff_max_s: float = 60.0, full_every_s: float | None = None):
        super().__init__(name="maez-shadow-unit-sense", daemon=True)
        self.organ = organ
        self.backoff_max_s = backoff_max_s
        self.full_every_s = CADENCE["unit_full_s"] if full_every_s is None else full_every_s
        self._stop = threading.Event()
        self.events: list = []                       # mechanical trace of what the loop did
        self._loop = None

    def stop_and_join(self, timeout: float = 10.0):
        self._stop.set()
        self.join(timeout)

    def run(self):
        try:
            asyncio.run(self._main())
        except Exception as exc:                      # pragma: no cover - last resort, recorded not hidden
            err = f"{type(exc).__name__}: {exc}"
            try:
                self.organ._append(self.organ.p["channels"]["unit"], {"kind": "unit.loop_error@1", "error": err,
                                                                      "provenance_class": PROVENANCE_SHADOW})
            except Exception as rec_exc:               # the channel itself failed: say so in the journal
                print(f"unit.loop_error@1 NOT RECORDED ({type(rec_exc).__name__}: {rec_exc}); loop error: {err}",
                      file=sys.stderr, flush=True)

    async def _main(self):
        try:
            from core.body.senses import unit_sense as us
        except ImportError as exc:
            self.organ.unit_backend_unavailable(exc); self.events.append("backend_unavailable"); return
        first, backoff = True, 1.0
        while not self._stop.is_set():
            sense = us.UnitSense(node=self.organ.node)
            try:
                seg = await sense.connect(reason="start" if first else "reconnect")
            except Exception as exc:
                if first:
                    self.organ.unit_source_unavailable(exc); self.events.append("source_unavailable")
                first = False
                await asyncio.sleep(min(backoff, self.backoff_max_s)); backoff = min(backoff * 2, self.backoff_max_s)
                continue
            if self.organ.unit_state == "transport_lost":
                self.organ.unit_reconnected(seg); self.events.append("reconnected")
            else:
                self.organ.unit_connected(seg); self.events.append("connected")
            first, backoff = False, 1.0
            self.organ.persist_unit(await sense.snapshot()); self.events.append("snapshot")
            last_full = time.monotonic()
            while not self._stop.is_set():
                while sense.signals:
                    self.organ.persist_unit(sense.signals.pop(0)); self.events.append("signal")
                if not sense.bus.connected:
                    self.organ.unit_transport_lost(); self.events.append("transport_lost")
                    break
                if time.monotonic() - last_full >= self.full_every_s:
                    self.organ.persist_unit(await sense.snapshot()); self.events.append("snapshot"); last_full = time.monotonic()
                await asyncio.sleep(self.SIGNAL_POLL_S)
            else:
                try:
                    await sense.disconnect(reason="intentional_disarm")
                except Exception:
                    pass
                self.organ.unit_disarm(); self.events.append("disarmed")
                return


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Machine Proprioception Shadow Slice 1 (prepared; run only under an owner ruling)")
    ap.add_argument("--root", default="logs/body")
    ap.add_argument("--carrier", default="config/body/node_id")
    ap.add_argument("--ticks", type=int, default=0, help="0 = run until stopped")
    args = ap.parse_args(argv)
    try:
        organ = ShadowOrgan(root=Path(args.root), carrier=Path(args.carrier))
    except ShadowRefused as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)})); return 2
    unit_loop = organ.startup()

    # systemd stop is SIGTERM: an INTENTIONAL disarm, closed explicitly (no gap),
    # never left as an unclosed segment that a later start would read as an interruption
    def _term(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _term)
    n = 0
    try:
        while args.ticks == 0 or n < args.ticks:
            organ.tick(); n += 1; time.sleep(CADENCE["proc_scan_s"])
    except KeyboardInterrupt:
        pass
    finally:
        unit_loop.stop_and_join()
        organ.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
