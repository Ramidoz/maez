"""AMENDMENT G — true deltas and a bounded fold (owner-authorized 2026-09-14).

G1: proc.delta@2 / net.socket_delta@2 carry added rows, removed identities, changed
rows and O(1) counts for the unchanged; previous/next state hashes prove exact
reconstruction. G2: the organ's fold and its restart recovery read a bounded
source (latest snapshot + deltas after it), independent of history length.
G3: existing v1 files are untouched. G4: producer-realistic controls.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core.body.senses import envelope as en, proc_sense as ps, socket_sense as ss, delta_state as ds  # noqa: E402
from core.body.shadow import machine_proprioception as mp  # noqa: E402

NODE = {"body_node_id": "n" * 32, "boot_id": "b", "clock_domains": {"mono": "mono:n:b", "wall": "wall:utc"}}


def _seg(ch):
    return en.open_segment(node=NODE, channel_id=ch, backend_id="fixture")


def _proc_rows(n, start=1):
    return [{"pid": 1000 + i, "ppid": 1, "starttime_ticks": 10 + i, "instance_id": f"i{i}", "comm": "x", "state": "S",
             "exe": "/bin/x", "exe_basis": "readlink", "cmdline_sha256": None, "cgroup": "/c", "uid": 1000} for i in range(start, start + n)]


def _snap(ch, rows, seq, mono):
    key = "processes" if ch == "proc" else "sockets"
    rec = en.sensor_record(segment={"segment_id": "s"}, node=NODE, channel_id=ch, backend_id="fixture",
                           kind=("proc.snapshot@1" if ch == "proc" else "net.socket_snapshot@1"), evidence_kind="snapshot",
                           standing="SENSED", payload={key: rows, "count": len(rows)}, source_native_identity=None,
                           sequence=seq, coverage={"kind": "snapshot"})
    rec["observed_mono"] = {"mono_ns": mono, "clock_domain": "mono:n:b"}
    return rec


class G1TrueDeltas(unittest.TestCase):
    def test_unchanged_rows_cost_counts_not_rows(self):
        big = _proc_rows(2000)
        a, b = _snap("proc", big, 0, 1), _snap("proc", big, 1, 2)
        d = ps.delta(a, b, node=NODE, segment={"segment_id": "s"}, sequence=2)
        self.assertEqual(d["kind"], "proc.delta@2")
        self.assertEqual(d["payload"]["unchanged_count"], 2000)
        self.assertEqual((d["payload"]["added_count"], d["payload"]["removed_count"], d["payload"]["changed_count"]), (0, 0, 0))
        self.assertNotIn("present_in_both", d["payload"])
        self.assertLess(len(json.dumps(d)), 3000, "a no-change delta over 2,000 rows is O(1)")
        small = ps.delta(_snap("proc", _proc_rows(20), 0, 1), _snap("proc", _proc_rows(20), 1, 2), node=NODE, segment={"segment_id": "s"}, sequence=2)
        self.assertLess(abs(len(json.dumps(d)) - len(json.dumps(small))), 200, "size does not scale with population")

    def test_add_remove_change_reconstruct_exactly(self):
        prev = _proc_rows(50)
        nxt = [dict(r) for r in prev[1:]]                       # remove i1
        nxt[0] = dict(nxt[0], state="R")                          # change i2
        nxt.append(_proc_rows(1, start=99)[0])                    # add i99
        a, b = _snap("proc", prev, 0, 1), _snap("proc", nxt, 1, 2)
        d = ps.delta(a, b, node=NODE, segment={"segment_id": "s"}, sequence=2)
        p = d["payload"]
        self.assertEqual((p["added_count"], p["removed_count"], p["changed_count"], p["unchanged_count"]), (1, 1, 1, 48))
        self.assertEqual(p["removed"], ["i1"]); self.assertEqual([r["instance_id"] for r in p["added"]], ["i99"]); self.assertEqual([r["instance_id"] for r in p["changed"]], ["i2"])
        self.assertEqual(p["previous_state_sha256"], ds.state_sha256(prev, "instance_id"))
        self.assertEqual(p["next_state_sha256"], ds.state_sha256(nxt, "instance_id"))
        rebuilt = ds.apply_delta(prev, p, "instance_id")
        self.assertEqual(ds.state_sha256(rebuilt, "instance_id"), p["next_state_sha256"])
        self.assertEqual(sorted(r["instance_id"] for r in rebuilt), sorted(r["instance_id"] for r in nxt))
        self.assertEqual(p["exact_exec_time"], "UNKNOWN"); self.assertEqual(p["short_lived_process_detection"], "UNOBSERVABLE_BETWEEN_POLLS")

    def test_socket_delta_v2_reconstructs_and_keeps_observational_note(self):
        rows = [{"socket_key": f"k{i}", "inode": i, "status": "LISTEN", "owner": {"pid": None, "basis": "unknown"}} for i in range(300)]
        nxt = [dict(r) for r in rows]; nxt[5] = dict(nxt[5], status="ESTABLISHED"); nxt.pop(7)
        a, b = _snap("net", rows, 0, 1), _snap("net", nxt, 1, 2)
        d = ss.delta(a, b, node=NODE, segment={"segment_id": "s"}, sequence=2)
        p = d["payload"]
        self.assertEqual(d["kind"], "net.socket_delta@2"); self.assertEqual(p["note"], ss.DELTA_NOTE)
        self.assertEqual((p["added_count"], p["removed_count"], p["changed_count"], p["unchanged_count"]), (0, 1, 1, 298))
        self.assertEqual(ds.state_sha256(ds.apply_delta(rows, p, "socket_key"), "socket_key"), p["next_state_sha256"])

    def test_a_delta_applied_to_the_wrong_previous_state_is_refused(self):
        a, b = _snap("proc", _proc_rows(5), 0, 1), _snap("proc", _proc_rows(6), 1, 2)
        p = ps.delta(a, b, node=NODE, segment={"segment_id": "s"}, sequence=2)["payload"]
        with self.assertRaises(ds.StateMismatch):
            ds.apply_delta(_proc_rows(4), p, "instance_id")

    def test_repeated_no_change_cycles_stay_small(self):
        rows = _proc_rows(600); total = 0
        prev = _snap("proc", rows, 0, 1)
        for i in range(50):
            cur = _snap("proc", rows, i + 1, i + 2)
            total += len(json.dumps(ps.delta(prev, cur, node=NODE, segment={"segment_id": "s"}, sequence=i)))
            prev = cur
        self.assertLess(total / 50, 3000)


class G2BoundedFold(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="g2-")); self.root = self.tmp / "logs" / "body"
        self.carrier = self.tmp / "config" / "body" / "node_id"; self.carrier.parent.mkdir(parents=True); self.carrier.write_text("n" * 32 + "\n")
        self._env = mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "shadow", "MAEZ_BODY_EVIDENCE_ROOT": str(self.root)}); self._env.start()

    def tearDown(self):
        self._env.stop()

    def _organ(self):
        o = mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        with mock.patch.object(mp.UnitLoop, "start", lambda s: None):
            o.startup()
        return o

    def test_fold_reads_a_bounded_source_not_history(self):
        o = self._organ()
        for i in range(5):
            o.tick(now=float(i))
        with mock.patch.object(mp, "_read_file_bytes_counter", 0):
            pass
        reads_before = mp.BYTES_READ_FOR_FOLD
        state, topo = o.fold()
        self.assertEqual(mp.BYTES_READ_FOR_FOLD, reads_before, "an in-process fold reads no channel file at all")
        self.assertEqual(state["fold_version"], "body.state@1")
        o.close()

    def test_restart_recovery_equals_uninterrupted_state(self):
        o = self._organ()
        for i in range(4):
            o.tick(now=float(i))
        live_state, live_topo = o.fold()
        o.close(reason="intentional_disarm")
        # a fresh organ recovers from latest snapshot + deltas after it, bounded
        o2 = mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        rec = o2.recover_current_state()
        for ch in ("proc", "net"):
            self.assertEqual(rec[ch]["state_sha256"], live_state["channel_state_sha256"][ch], ch)
            self.assertLess(rec[ch]["bytes_read"], (self.root / ch / "records.jsonl").stat().st_size + 1)
        # two independent clean-process folds over the bounded source are identical
        code = ("import json,os,sys; sys.path.insert(0,'/home/rohit/maez'); os.environ['MAEZ_PROVENANCE_CLASS']='shadow'; "
                f"os.environ['MAEZ_BODY_EVIDENCE_ROOT']=r'{self.root}'; from pathlib import Path; from core.body.shadow import machine_proprioception as mp; "
                f"o=mp.ShadowOrgan(root=Path(r'{self.root}'), carrier=Path(r'{self.carrier}')); r=o.recover_current_state(); "
                "print(json.dumps({ch: r[ch]['state_sha256'] for ch in ('proc','net')}))")
        outs = [subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip() for _ in range(2)]
        self.assertTrue(outs[0]); self.assertEqual(outs[0], outs[1])
        self.assertEqual(json.loads(outs[0])["proc"], live_state["channel_state_sha256"]["proc"])

    def test_fold_memory_and_bytes_read_are_bounded_by_the_snapshot_window_not_history(self):
        o = self._organ(); o.tick(now=0.0); o.close()
        # synthetic history: MANY large deltas BEFORE the latest snapshot, far beyond a 24 h run
        path = self.root / "proc" / "records.jsonl"
        base = path.read_text()
        big = {"schema_version": "x", "record_kind": "sensor_record", "kind": "proc.delta@2", "channel_id": "proc", "segment_id": "old",
               "sequence": 0, "observed_mono": {"mono_ns": 1, "clock_domain": "mono:n:b"}, "payload": {"blob": "z" * 40000}, "event_id": "old"}
        with path.open("w") as fh:
            for i in range(3000):                       # ≈120 MB of history
                fh.write(json.dumps(dict(big, sequence=i)) + "\n")
            fh.write(base)                              # the real, latest snapshot at the END
        size = path.stat().st_size
        self.assertGreater(size, 100_000_000)
        o2 = mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        tracemalloc.start()
        rec = o2.recover_current_state()
        _, peak = tracemalloc.get_traced_memory(); tracemalloc.stop()
        self.assertLess(rec["proc"]["bytes_read"], 8_000_000, f"read {rec['proc']['bytes_read']} of {size}")
        self.assertLess(peak, 60_000_000, f"peak {peak}")
        self.assertEqual(rec["proc"]["rows"], len(rec["proc"]["state"]))


class BusReopenAfterCleanClose(unittest.TestCase):
    def test_a_cleanly_closed_segment_is_not_read_as_an_interruption(self):
        from core.body.afferent import bus as ab
        tmp = Path(tempfile.mkdtemp(prefix="busclose-")); store = tmp / "logs" / "body" / "bus"
        with mock.patch.dict(os.environ, {"MAEZ_BODY_EVIDENCE_ROOT": str(tmp / "logs" / "body")}):
            b = ab.Bus(node=NODE, store=store, capacity=8); b.open(); b.close(reason="intentional_disarm")
            b2 = ab.Bus(node=NODE, store=store, capacity=8); s2 = b2.open()
            rows = [json.loads(l) for l in (store / "segments.jsonl").read_text().splitlines() if l.strip()]
            self.assertEqual(s2["open_reason"], "start")
            self.assertEqual([r for r in rows if r.get("record_kind") == "bus_interruption"], [])
            b2.close(reason="test")


class G3HistoryPreserved(unittest.TestCase):
    def test_the_seven_hour_files_are_untouched_and_v1_kinds_remain_readable(self):
        # the channel files are append-only: interval 2 appends AFTER the 7.5 h
        # prefix, so immutability is the prefix hash, not the file size
        f = REPO / "logs" / "body" / "net" / "records.jsonl"
        if not f.is_file():
            self.skipTest("no live body evidence on this host")

        def prefix_sha(p, n):
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                left = n
                while left:
                    b = fh.read(min(1 << 20, left)); h.update(b); left -= len(b)
                    if not b:
                        break
            return h.hexdigest()
        self.assertEqual(prefix_sha(f, 315542114), "6246cd2cdcbef3ee6b75e489b83dbf8e0cd143202fdb94f64e0ab430bddce66f", "the 7.5 h net prefix is immutable evidence")
        self.assertEqual(prefix_sha(REPO / "logs" / "body" / "proc" / "records.jsonl", 120967004), "c27e72e68f52f07b1164a8a1b665091ca49b56337d2354259ad74596e44c0b18")
        src = (REPO / "core" / "body" / "shadow" / "machine_proprioception.py").read_text()
        for banned in ("compact", "migrate", "rewrite"):
            self.assertNotIn(banned + "(", src)


if __name__ == "__main__":
    unittest.main()
