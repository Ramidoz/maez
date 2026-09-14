"""Machine Proprioception V0 — Slice 1 contracts (owner-authorized 2026-09-13).

Read-only sensing plus deterministic folding, headless, unprivileged.

What these tests pin:

* **snapshots are not events**: every record declares `evidence_kind`
  (snapshot / native_event / delta); a delta is MECHANICAL and states the
  interval, never an exec/exit instant.
* **process-instance identity** is (body_node, boot, pid, start-time ticks);
  a reused pid is a different instance.
* **the common envelope** reuses Subscribed Body identity (event_identity,
  payload_hash) and carries clock domains.
* **inotify** preserves mask names, cookie, name; IN_Q_OVERFLOW opens an
  explicit aperture; a watch removal invalidates.
* **udev** uevent parsing is qualified against a fixture; real delivery is
  not claimed.
* **topology edges** exist only with an evidence basis; refold is exact.
* **gaps**: a stopped sensor opens a new segment with an explicit gap and
  never synthesizes events for the interval.
* **isolation**: only stdlib-only Subscribed Body code is imported from
  `core`; no canonical sink; no destructive calls.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from research.browser_body_v0 import isolation as iso  # noqa: E402
from research.machine_proprioception_v0 import device_sense as dv  # noqa: E402
from research.machine_proprioception_v0 import envelope as en  # noqa: E402
from research.machine_proprioception_v0 import fs_sense as fss  # noqa: E402
from research.machine_proprioception_v0 import proc_sense as ps  # noqa: E402
from research.machine_proprioception_v0 import resource_sense as rs  # noqa: E402
from research.machine_proprioception_v0 import socket_sense as ss  # noqa: E402
from research.machine_proprioception_v0 import topology as tp  # noqa: E402

PKG = REPO / "research" / "machine_proprioception_v0"
NODE = {"body_node_id": "n" * 32, "boot_id": "boot-1",
        "clock_domains": {"mono": "mono:n:boot-1", "wall": "wall:utc"}}


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.root = Path(self._d.name) / "digital_body_v0"
        self.root.mkdir()
        self._p = mock.patch.object(iso, "RESEARCH_ROOT", self.root)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self._d.cleanup()


# ---------------------------------------------------------------------------
# envelope
# ---------------------------------------------------------------------------
class CommonEnvelope(unittest.TestCase):
    def test_every_record_declares_its_evidence_kind_and_carries_identity(self):
        seg = en.open_segment(node=NODE, channel_id="proc", backend_id="psutil")
        r = en.sensor_record(segment=seg, node=NODE, channel_id="proc", backend_id="psutil",
                             kind="proc.snapshot@1", evidence_kind="snapshot", standing="SENSED",
                             payload={"a": 1}, source_native_identity={"x": 1}, sequence=0,
                             coverage={"kind": "snapshot"})
        for f in ("body_node_id", "boot_id", "channel_id", "backend_id", "source_native_identity",
                  "provenance_class", "standing", "observed_wall", "observed_mono", "segment_id",
                  "sequence", "sequence_basis", "payload_sha256", "coverage", "evidence_kind",
                  "event_id", "kind", "payload"):
            self.assertIn(f, r, f)
        self.assertEqual(r["provenance_class"], "research")
        self.assertEqual(r["observed_mono"]["clock_domain"], "mono:n:boot-1")
        self.assertTrue(r["event_id"].startswith("ev_"))

    def test_evidence_kinds_and_standings_are_closed_and_consistent(self):
        self.assertEqual(en.EVIDENCE_KINDS, ("snapshot", "native_event", "delta"))
        seg = en.open_segment(node=NODE, channel_id="c", backend_id="b")
        with self.assertRaises(ValueError):
            en.sensor_record(segment=seg, node=NODE, channel_id="c", backend_id="b", kind="k",
                             evidence_kind="delta", standing="SENSED", payload={},
                             source_native_identity=None, sequence=0, coverage={})
        with self.assertRaises(ValueError):
            en.sensor_record(segment=seg, node=NODE, channel_id="c", backend_id="b", kind="k",
                             evidence_kind="native_event", standing="MECHANICAL", payload={},
                             source_native_identity=None, sequence=0, coverage={})

    def test_the_payload_hash_and_event_id_reuse_subscribed_body_identity(self):
        from core.body.subscribed import event_stream as es
        seg = en.open_segment(node=NODE, channel_id="c", backend_id="b")
        r = en.sensor_record(segment=seg, node=NODE, channel_id="c", backend_id="b", kind="k",
                             evidence_kind="snapshot", standing="SENSED", payload={"z": [1, 2]},
                             source_native_identity=None, sequence=3, coverage={})
        self.assertEqual(r["payload_sha256"], es.payload_hash({"z": [1, 2]}))
        self.assertEqual(r["event_id"], es.event_identity(seg["segment_id"], 3, r["payload_sha256"]))

    def test_a_sequence_says_who_supplied_it(self):
        seg = en.open_segment(node=NODE, channel_id="c", backend_id="b")
        ours = en.sensor_record(segment=seg, node=NODE, channel_id="c", backend_id="b", kind="k",
                                evidence_kind="snapshot", standing="SENSED", payload={},
                                source_native_identity=None, sequence=0, coverage={})
        theirs = en.sensor_record(segment=seg, node=NODE, channel_id="c", backend_id="b", kind="k",
                                  evidence_kind="native_event", standing="SENSED", payload={},
                                  source_native_identity=None, sequence=7, coverage={},
                                  source_sequence=41)
        self.assertEqual(ours["sequence_basis"], "body_delivery_index")
        self.assertEqual(theirs["source_sequence"], 41)
        self.assertEqual(theirs["source_sequence_basis"], "source_supplied")


# ---------------------------------------------------------------------------
# process sense
# ---------------------------------------------------------------------------
class ProcessInstanceIdentity(unittest.TestCase):
    def test_identity_is_node_boot_pid_and_start_ticks(self):
        a = ps.instance_id(node=NODE, pid=100, starttime_ticks=5000)
        b = ps.instance_id(node=NODE, pid=100, starttime_ticks=5000)
        c = ps.instance_id(node=NODE, pid=100, starttime_ticks=9000)     # pid reused
        d = ps.instance_id(node=dict(NODE, boot_id="boot-2"), pid=100, starttime_ticks=5000)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertNotEqual(a, d)
        self.assertEqual(ps.INSTANCE_ID_BASIS, "proc.instance@1|body_node_id|boot_id|pid|starttime_ticks")

    def test_a_snapshot_is_sensed_and_names_its_blindness(self):
        seg = en.open_segment(node=NODE, channel_id="proc", backend_id=ps.BACKEND_ID)
        snap = ps.snapshot(node=NODE, segment=seg, sequence=0)
        self.assertEqual(snap["kind"], "proc.snapshot@1")
        self.assertEqual(snap["evidence_kind"], "snapshot")
        self.assertEqual(snap["standing"], "SENSED")
        self.assertEqual(snap["coverage"]["kind"], "snapshot")
        self.assertEqual(snap["coverage"]["short_lived_process_detection"], "UNOBSERVABLE_BETWEEN_POLLS")
        me = next(p for p in snap["payload"]["processes"] if p["pid"] == os.getpid())
        self.assertEqual(me["instance_id"], ps.instance_id(node=NODE, pid=os.getpid(),
                                                            starttime_ticks=me["starttime_ticks"]))
        self.assertIn("exe", me)
        self.assertIn("cgroup", me)

    def test_a_delta_is_mechanical_and_never_invents_an_instant(self):
        def snap(procs, t):
            return {"kind": "proc.snapshot@1", "segment_id": "s", "sequence": t, "event_id": f"ev_{t}",
                    "observed_mono": {"mono_ns": t * 1000, "clock_domain": "mono:n:boot-1"},
                    "payload": {"processes": procs}}
        p1 = {"pid": 10, "starttime_ticks": 1, "instance_id": "i1"}
        p2 = {"pid": 11, "starttime_ticks": 2, "instance_id": "i2"}
        p2r = {"pid": 11, "starttime_ticks": 9, "instance_id": "i2r"}
        d = ps.delta(snap([p1, p2], 1), snap([p1, p2r], 2))
        self.assertEqual(d["kind"], "proc.delta@1")
        self.assertEqual(d["standing"], "MECHANICAL")
        self.assertEqual(d["evidence_kind"], "delta")
        self.assertEqual([p["instance_id"] for p in d["payload"]["present_in_both"]], ["i1"])
        self.assertEqual([p["instance_id"] for p in d["payload"]["newly_observed"]], ["i2r"])
        self.assertEqual([p["instance_id"] for p in d["payload"]["no_longer_observed"]], ["i2"])
        self.assertEqual(d["payload"]["pid_reused"], [{"pid": 11, "earlier": "i2", "later": "i2r"}])
        self.assertEqual(d["payload"]["interval"]["mono_ns"], [1000, 2000])
        self.assertEqual(d["payload"]["exact_exec_time"], "UNKNOWN")
        self.assertEqual(d["payload"]["exact_exit_time"], "UNKNOWN")
        self.assertEqual(d["payload"]["short_lived_process_detection"], "UNOBSERVABLE_BETWEEN_POLLS")
        self.assertEqual(d["derived_from"], ["ev_1", "ev_2"])

    def test_a_delta_refuses_snapshots_from_different_clock_domains(self):
        a = {"kind": "proc.snapshot@1", "segment_id": "s", "sequence": 0, "event_id": "a",
             "observed_mono": {"mono_ns": 1, "clock_domain": "mono:n:boot-1"}, "payload": {"processes": []}}
        b = dict(a, event_id="b", observed_mono={"mono_ns": 2, "clock_domain": "mono:n:boot-2"})
        with self.assertRaises(ValueError):
            ps.delta(a, b)


# ---------------------------------------------------------------------------
# socket sense
# ---------------------------------------------------------------------------
class SocketSnapshotsAreNotConnectionEvents(unittest.TestCase):
    def test_snapshot_rows_carry_native_identity_and_ownership_only_when_established(self):
        seg = en.open_segment(node=NODE, channel_id="net", backend_id=ss.BACKEND_ID)
        snap = ss.snapshot(node=NODE, segment=seg, sequence=0)
        self.assertEqual(snap["kind"], "net.socket_snapshot@1")
        self.assertEqual(snap["evidence_kind"], "snapshot")
        for row in snap["payload"]["sockets"][:5]:
            for f in ("family", "type", "laddr", "raddr", "status", "inode", "owner"):
                self.assertIn(f, row, f)
            self.assertIn(row["owner"]["basis"], ("psutil:/proc/<pid>/fd", "unknown"))
        self.assertNotIn("purpose", json.dumps(snap))

    def test_delta_vocabulary_is_observational(self):
        def snap(rows, t):
            return {"kind": "net.socket_snapshot@1", "event_id": f"e{t}",
                    "observed_mono": {"mono_ns": t, "clock_domain": "mono:n:boot-1"},
                    "payload": {"sockets": rows}}
        r1 = {"socket_key": "k1", "inode": 5}
        r2 = {"socket_key": "k2", "inode": 6}
        d = ss.delta(snap([r1], 1), snap([r1, r2], 2))
        self.assertEqual(d["kind"], "net.socket_delta@1")
        self.assertEqual(d["standing"], "MECHANICAL")
        self.assertEqual([r["socket_key"] for r in d["payload"]["newly_observed"]], ["k2"])
        self.assertEqual(d["payload"]["note"], ss.DELTA_NOTE)
        self.assertNotIn("connect_event", json.dumps(d))


# ---------------------------------------------------------------------------
# filesystem sense (reusing the Subscribed Body inotify watch)
# ---------------------------------------------------------------------------
def _inotify_bytes(wd, mask, cookie, name: bytes):
    name = name + b"\0" * ((16 - len(name) % 16) % 16 or 16)
    return struct.pack("iIII", wd, mask, cookie, len(name)) + name


class InotifyPreservesNativeSemantics(unittest.TestCase):
    def test_the_watch_extends_the_subscribed_body_class(self):
        self.assertTrue(issubclass(fss.InotifyWatch, fss.SubscribedBodyInotifyWatch))
        self.assertTrue(fss.InotifyWatch._MASK & fss.IN_MOVED_FROM)
        self.assertIn(fss.IN_Q_OVERFLOW, fss.MASK_NAMES)

    def test_parse_keeps_wd_mask_names_cookie_and_name(self):
        buf = (_inotify_bytes(1, fss.IN_CREATE, 0, b"a.txt")
               + _inotify_bytes(1, fss.IN_MOVED_FROM, 77, b"a.txt")
               + _inotify_bytes(1, fss.IN_MOVED_TO, 77, b"b.txt")
               + _inotify_bytes(1, fss.IN_DELETE, 0, b"b.txt"))
        evs = fss.parse_events(buf)
        self.assertEqual([e["mask_names"] for e in evs],
                         [["IN_CREATE"], ["IN_MOVED_FROM"], ["IN_MOVED_TO"], ["IN_DELETE"]])
        self.assertEqual([e["cookie"] for e in evs], [0, 77, 77, 0])
        self.assertEqual([e["name"] for e in evs], ["a.txt", "a.txt", "b.txt", "b.txt"])
        self.assertTrue(all(e["wd"] == 1 for e in evs))

    def test_overflow_opens_an_explicit_aperture(self):
        buf = _inotify_bytes(-1, fss.IN_Q_OVERFLOW, 0, b"")
        evs = fss.parse_events(buf)
        self.assertEqual(evs[0]["mask_names"], ["IN_Q_OVERFLOW"])
        self.assertEqual(evs[0]["aperture"], "queue_overflow:events_lost:count_unknown")

    def test_watch_invalidation_is_recorded(self):
        buf = _inotify_bytes(1, fss.IN_IGNORED, 0, b"")
        evs = fss.parse_events(buf)
        self.assertEqual(evs[0]["aperture"], "watch_invalidated")

    def test_real_kernel_events_on_a_scratch_directory(self):
        with tempfile.TemporaryDirectory() as d:
            w = fss.InotifyWatch(d)
            self.assertTrue(w.ok)
            p = Path(d) / "f.txt"
            p.write_text("x")
            p.rename(Path(d) / "g.txt")
            (Path(d) / "g.txt").unlink()
            evs = []
            for _ in range(20):
                evs += w.read_native()
                if any("IN_DELETE" in e["mask_names"] for e in evs):
                    break
            w.close()
            names = [e["mask_names"][0] for e in evs]
            self.assertIn("IN_CREATE", names)
            self.assertIn("IN_MOVED_FROM", names)
            self.assertIn("IN_MOVED_TO", names)
            self.assertIn("IN_DELETE", names)
            mf = next(e for e in evs if "IN_MOVED_FROM" in e["mask_names"])
            mt = next(e for e in evs if "IN_MOVED_TO" in e["mask_names"])
            self.assertEqual(mf["cookie"], mt["cookie"])
            self.assertNotEqual(mf["cookie"], 0)


# ---------------------------------------------------------------------------
# device sense
# ---------------------------------------------------------------------------
class DeviceCensusAndEventParsing(unittest.TestCase):
    def test_a_census_is_a_snapshot_with_sysfs_identity(self):
        seg = en.open_segment(node=NODE, channel_id="dev", backend_id=dv.BACKEND_ID)
        snap = dv.snapshot(node=NODE, segment=seg, sequence=0)
        self.assertEqual(snap["kind"], "dev.snapshot@1")
        self.assertEqual(snap["evidence_kind"], "snapshot")
        self.assertGreater(len(snap["payload"]["devices"]), 0)
        d0 = snap["payload"]["devices"][0]
        self.assertTrue(d0["devpath"].startswith("/"))
        self.assertIn("uevent", d0)
        self.assertEqual(snap["payload"]["live_hotplug_events"], "UNQUALIFIED")

    def test_uevent_parsing_is_qualified_on_a_fixture_not_a_claim_of_delivery(self):
        raw = b"add@/devices/pci0000:00/0000:00:14.0/usb1/1-3\0ACTION=add\0DEVPATH=/devices/pci0000:00/0000:00:14.0/usb1/1-3\0SUBSYSTEM=usb\0SEQNUM=4711\0"
        ev = dv.parse_uevent(raw)
        self.assertEqual(ev["action"], "add")
        self.assertEqual(ev["devpath"], "/devices/pci0000:00/0000:00:14.0/usb1/1-3")
        self.assertEqual(ev["subsystem"], "usb")
        self.assertEqual(ev["seqnum"], 4711)
        self.assertEqual(ev["delivery_standing"], "fixture_parse_only")
        with self.assertRaises(ValueError):
            dv.parse_uevent(b"garbage without header")

    def test_comparing_censuses_is_a_delta_never_a_native_hotplug_event(self):
        a = {"kind": "dev.snapshot@1", "event_id": "a", "observed_mono": {"mono_ns": 1, "clock_domain": "d"},
             "payload": {"devices": [{"devpath": "/x", "uevent_sha256": "1"}]}}
        b = {"kind": "dev.snapshot@1", "event_id": "b", "observed_mono": {"mono_ns": 2, "clock_domain": "d"},
             "payload": {"devices": [{"devpath": "/x", "uevent_sha256": "1"}, {"devpath": "/y", "uevent_sha256": "2"}]}}
        d = dv.delta(a, b)
        self.assertEqual(d["kind"], "dev.delta@1")
        self.assertEqual(d["standing"], "MECHANICAL")
        self.assertEqual(d["payload"]["newly_observed"], ["/y"])
        self.assertNotIn("hotplug", json.dumps(d["payload"]).lower())


# ---------------------------------------------------------------------------
# resource sense
# ---------------------------------------------------------------------------
class ResourceSnapshotIsMeasurementOnly(unittest.TestCase):
    def test_measurements_carry_units_and_no_health_words(self):
        seg = en.open_segment(node=NODE, channel_id="res", backend_id=rs.BACKEND_ID)
        snap = rs.snapshot(node=NODE, segment=seg, sequence=0, fs_paths=["/"])
        p = snap["payload"]
        for k in ("cpu", "memory", "load", "uptime", "filesystems", "gpu"):
            self.assertIn(k, p, k)
        self.assertIn("units", p["memory"])
        text = json.dumps(snap).lower()
        for banned in ("healthy", "unhealthy", "degraded", "critical", "warning", "ok\""):
            self.assertNotIn(banned, text, banned)


# ---------------------------------------------------------------------------
# topology
# ---------------------------------------------------------------------------
class TopologyEdgesRequireEvidence(unittest.TestCase):
    def _proc_snap(self):
        return {"kind": "proc.snapshot@1", "event_id": "ev_p", "segment_id": "s", "sequence": 0,
                "body_node_id": "n" * 32, "observed_mono": {"mono_ns": 10, "clock_domain": "d"},
                "payload": {"processes": [{"pid": 5, "instance_id": "inst5", "starttime_ticks": 1,
                                           "exe": "/bin/sleep", "exe_basis": "readlink(/proc/5/exe)",
                                           "cgroup": "/user.slice/u.service"}]}}

    def _sock_snap(self, with_owner=True):
        row = {"socket_key": "tcp:127.0.0.1:9:*", "inode": 42,
               "owner": ({"pid": 5, "basis": "psutil:/proc/<pid>/fd"} if with_owner
                         else {"pid": None, "basis": "unknown"})}
        return {"kind": "net.socket_snapshot@1", "event_id": "ev_s", "segment_id": "s", "sequence": 1,
                "body_node_id": "n" * 32, "observed_mono": {"mono_ns": 11, "clock_domain": "d"},
                "payload": {"sockets": [row]}}

    def _unit_snap(self):
        return {"kind": "unit.snapshot@1", "event_id": "ev_u", "segment_id": "s", "sequence": 2,
                "body_node_id": "n" * 32, "observed_mono": {"mono_ns": 12, "clock_domain": "d"},
                "payload": {"units": [{"name": "u.service", "main_pid": 5, "control_group": "/user.slice/u.service",
                                       "object_path": "/org/freedesktop/systemd1/unit/u_2eservice"}]}}

    def test_edges_carry_evidence_and_only_appear_when_established(self):
        t = tp.fold([self._proc_snap(), self._sock_snap(), self._unit_snap()], node=NODE)
        kinds = {(e["kind"], e["src"], e["dst"]): e for e in t["edges"]}
        self.assertIn(("process→socket", "proc:inst5", "socket:42"), kinds)
        self.assertIn(("process→executable", "proc:inst5", "exe:/bin/sleep"), kinds)
        self.assertIn(("unit→process", "unit:u.service", "proc:inst5"), kinds)
        e = kinds[("process→socket", "proc:inst5", "socket:42")]
        self.assertEqual(e["evidence"]["record_ids"], ["ev_s", "ev_p"])
        self.assertEqual(e["evidence"]["mechanism"], "socket_owner_pid+instance_match")
        self.assertEqual(e["body_node_id"], "n" * 32)
        self.assertIn("observed_mono", e)
        self.assertEqual(e["validity"], "last_observed")
        u = kinds[("unit→process", "unit:u.service", "proc:inst5")]
        self.assertEqual(u["evidence"]["mechanism"], "unit_main_pid+cgroup_match")

    def test_no_edge_without_ownership_and_none_from_adjacency(self):
        t = tp.fold([self._proc_snap(), self._sock_snap(with_owner=False)], node=NODE)
        self.assertEqual([e for e in t["edges"] if e["kind"] == "process→socket"], [])
        fs_ev = {"kind": "fs.event@1", "event_id": "ev_f", "segment_id": "s", "sequence": 3,
                 "body_node_id": "n" * 32, "observed_mono": {"mono_ns": 11, "clock_domain": "d"},
                 "payload": {"name": "x", "mask_names": ["IN_MODIFY"], "watch_path": "/tmp/r"}}
        t2 = tp.fold([self._proc_snap(), self._sock_snap(), fs_ev], node=NODE)
        self.assertEqual([e for e in t2["edges"] if "file" in e["kind"]], [],
                         "a file event 1 ms before a socket observation is not an edge")
        self.assertIn("file:/tmp/r/x", [n["id"] for n in t2["nodes"]])

    def test_refold_over_identical_evidence_is_byte_identical(self):
        recs = [self._proc_snap(), self._sock_snap(), self._unit_snap()]
        a, b = tp.fold(recs, node=NODE), tp.fold(list(reversed(recs)), node=NODE)
        self.assertEqual(a["topology_sha256"], b["topology_sha256"])
        recs2 = recs + [dict(self._unit_snap(), event_id="ev_u2", sequence=3)]
        self.assertNotEqual(tp.fold(recs2, node=NODE)["topology_sha256"], a["topology_sha256"])

    def test_the_fold_composes_the_subscribed_body_fold_for_native_events(self):
        fs_ev = {"kind": "fs.event@1", "event_id": "ev_f", "segment_id": "s", "sequence": 0,
                 "body_node_id": "n" * 32, "observed_mono": {"mono_ns": 1, "clock_domain": "d"},
                 "payload": {"name": "x", "mask_names": ["IN_MODIFY"], "watch_path": "/tmp/r"}}
        t = tp.fold([fs_ev], node=NODE)
        self.assertEqual(t["subscribed_body_fold"]["schema_version"], "subscribed_body.v0")
        self.assertEqual(t["subscribed_body_fold"]["files_changed"], {"/tmp/r/x": 1})
        self.assertEqual(t["subscribed_body_fold"]["coverage"], "complete")

    def test_a_gap_in_the_evidence_makes_the_topology_gapped(self):
        e0 = {"kind": "fs.event@1", "event_id": "e0", "segment_id": "s", "sequence": 0, "body_node_id": "n" * 32,
              "observed_mono": {"mono_ns": 1, "clock_domain": "d"}, "payload": {"name": "x", "mask_names": ["IN_CREATE"], "watch_path": "/r"}}
        e2 = dict(e0, event_id="e2", sequence=2)
        t = tp.fold([e0, e2], node=NODE)
        self.assertEqual(t["coverage"], "gapped")
        self.assertEqual(t["subscribed_body_fold"]["gaps"][0]["missing_count"], 1)


# ---------------------------------------------------------------------------
# gaps and segments
# ---------------------------------------------------------------------------
class SensorInterruptionOpensAGap(unittest.TestCase):
    def test_a_restart_opens_a_new_segment_with_an_explicit_gap_record(self):
        s1 = en.open_segment(node=NODE, channel_id="fs", backend_id="inotify")
        closed = en.close_segment(s1, node=NODE, reason="sensor_stopped")
        s2 = en.open_segment(node=NODE, channel_id="fs", backend_id="inotify", previous=closed)
        gap = en.gap_record(node=NODE, channel_id="fs", closed_segment=closed, new_segment=s2)
        self.assertNotEqual(s1["segment_id"], s2["segment_id"])
        self.assertEqual(s2["previous_segment_id"], s1["segment_id"])
        self.assertEqual(gap["kind"], "sensor.gap@1")
        self.assertEqual(gap["coverage"]["kind"], "gap")
        self.assertEqual(gap["coverage"]["events_during_gap"], "UNKNOWN")
        self.assertEqual(gap["standing"], "MECHANICAL")


# ---------------------------------------------------------------------------
# isolation
# ---------------------------------------------------------------------------
class ThePackageIsStructurallyIsolated(unittest.TestCase):
    def test_the_only_core_import_is_the_stdlib_only_subscribed_body_module(self):
        allowed_core = {"core.body.subscribed.event_stream"}
        for path in PKG.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                        else [f"{node.module}.{a.name}" for a in node.names]
                        if isinstance(node, ast.ImportFrom) and node.module else [])
                for m in mods:
                    if m.startswith("core"):
                        self.assertIn(m, allowed_core, f"{path.name} imports {m}")
                    self.assertFalse(m.startswith(("memory", "daemon.", "skills.", "gi", "openai", "llama")),
                                     f"{path.name} imports {m}")
        # and that module really is stdlib-only, so importing it touches nothing live
        es_src = (REPO / "core" / "body" / "subscribed" / "event_stream.py").read_text()
        top_imports = [n for n in ast.parse(es_src).body if isinstance(n, (ast.Import, ast.ImportFrom))]
        self.assertEqual({(getattr(n, "module", None) or n.names[0].name).split(".")[0] for n in top_imports},
                         {"__future__", "hashlib", "json", "dataclasses"})

    def test_the_subscribed_body_canonical_sink_is_never_written(self):
        for path in PKG.rglob("*.py"):
            src = path.read_text(encoding="utf-8")
            self.assertNotIn("es.record(", src, path.name)
            self.assertNotIn("subscribed_body.jsonl", src, path.name)

    def test_no_destructive_call_and_no_canonical_unit_named(self):
        destructive = {"rmtree", "remove", "unlink", "rmdir", "removedirs"}
        for path in PKG.rglob("*.py"):
            src = path.read_text(encoding="utf-8")
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, destructive, path.name)
            for unit in ("maez.service", "maez-web.service", "llama", "model.service"):
                self.assertNotIn(unit, src, f"{path.name} names {unit}")

    def test_nothing_canonical_imports_the_package(self):
        # by IMPORT, not by text: a canonical module may name its research donor in a
        # provenance comment (the promoted core/body machinery does), but it may never
        # import from it or reach into the research root
        for top in ("core", "daemon", "skills", "memory"):
            for path in (REPO / top).rglob("*.py"):
                src = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn("local/digital_body_v0", src, str(path))
                for node in ast.walk(ast.parse(src)):
                    mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                            else [node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
                    for m in mods:
                        self.assertFalse(m.startswith("research"), f"{path} imports {m}")

if __name__ == "__main__":
    unittest.main()
