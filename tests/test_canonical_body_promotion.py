"""Canonical body machinery promoted from the research donors (2026-09-13).

Two proofs: the canonical body runtime imports no research package; and the
promoted modules preserve the donors' contracts — identical outputs on the
same fixtures for references, coverage, ledgers, registry, node conflicts,
state and topology folds, and deltas.
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

NODE = {"body_node_id": "n" * 32, "boot_id": "boot-1", "clock_domains": {"mono": "mono:n:boot-1", "wall": "wall:utc"}}
DOM = "mono:n:boot-1"


def _rec(kind, eid, seq=0, mono=100, payload=None, **extra):
    from core.body.subscribed import event_stream as es
    payload = payload if payload is not None else {"k": eid}
    r = {"schema_version": "machine_proprioception.envelope@1", "record_kind": "sensor_record", "kind": kind,
         "evidence_kind": extra.pop("evidence_kind", "snapshot"), "standing": extra.pop("standing", "SENSED"),
         "provenance_class": "research", "body_node_id": NODE["body_node_id"], "boot_id": NODE["boot_id"],
         "channel_id": kind.split(".")[0], "backend_id": "fixture", "segment_id": "s", "sequence": seq,
         "sequence_basis": "body_delivery_index", "source_sequence": None,
         "observed_mono": {"mono_ns": mono, "clock_domain": DOM},
         "observed_wall": {"wall_utc": "t", "clock_domain": "wall:utc"}, "payload": payload, "event_id": eid,
         "coverage": {"kind": "snapshot"}, "payload_sha256": es.payload_hash(payload)}
    r.update(extra)
    return r


class CanonicalBodyImportsNoResearch(unittest.TestCase):
    def test_no_module_under_core_body_imports_research(self):
        for path in (REPO / "core" / "body").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                        else [node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
                for m in mods:
                    self.assertFalse(m.startswith("research"), f"{path} imports {m}")
            src = path.read_text(encoding="utf-8")
            self.assertNotIn("local/digital_body_v0", src, str(path))

    def test_the_runtime_import_graph_of_the_shadow_organ_is_canonical_only(self):
        before = set(sys.modules)
        import core.body.shadow.machine_proprioception  # noqa: F401
        loaded = {m for m in set(sys.modules) - before}
        self.assertFalse(any(m.startswith("research") for m in loaded), sorted(m for m in loaded if m.startswith("research")))

    def test_the_canonical_writer_refuses_every_non_body_store(self):
        from core.body.afferent import io
        with mock.patch.dict(os.environ, {"MAEZ_BODY_EVIDENCE_ROOT": str(REPO / "logs" / "body")}):
            for bad in (REPO / "logs" / "traces" / "x.jsonl", REPO / "memory" / "x.jsonl",
                        REPO / "logs" / "execution_receipts.jsonl", REPO / "logs" / "telegram_egress_sent.jsonl",
                        REPO / "logs" / "body" / "traces" / "x.jsonl", REPO / "logs" / "subscribed_body.jsonl"):
                with self.assertRaises(io.SinkOutsideBodyRoot, msg=str(bad)):
                    io.sink(bad)
            self.assertTrue(str(io.sink(REPO / "logs" / "body" / "proc" / "records.jsonl")).endswith("records.jsonl"))


class PromotedContractsMatchTheDonors(unittest.TestCase):
    """Same fixture in, same bytes out (modulo the bus receipt stamp)."""

    def setUp(self):
        from research.afferent_bus_v0 import ref as r_ref, coverage as r_cov, ledgers as r_lg, registry as r_rg, \
            node_identity as r_ni, state as r_st, topology as r_tp
        from research.machine_proprioception_v0 import proc_sense as r_ps, socket_sense as r_ss
        from core.body.afferent import ref as c_ref, coverage as c_cov, ledgers as c_lg, registry as c_rg, \
            node_identity as c_ni, state as c_st, topology as c_tp
        from core.body.senses import proc_sense as c_ps, socket_sense as c_ss
        self.r = dict(ref=r_ref, cov=r_cov, lg=r_lg, rg=r_rg, ni=r_ni, st=r_st, tp=r_tp, ps=r_ps, ss=r_ss)
        self.c = dict(ref=c_ref, cov=c_cov, lg=c_lg, rg=c_rg, ni=c_ni, st=c_st, tp=c_tp, ps=c_ps, ss=c_ss)

    def _proc(self):
        return _rec("proc.snapshot@1", "ev_p", payload={"processes": [{"pid": 5, "instance_id": "i5", "starttime_ticks": 1,
                                                                        "exe": "/bin/x", "exe_basis": "readlink", "cgroup": "/c"}]})

    def _sock(self):
        return _rec("net.socket_snapshot@1", "ev_s", seq=1, mono=101,
                    payload={"sockets": [{"socket_key": "k", "inode": 9, "owner": {"pid": 5, "basis": "psutil:/proc/<pid>/fd"}}]})

    def test_reference_identity_fields_are_identical(self):
        r = self._proc()
        a = self.r["ref"].make_ref(r, organ_id="p", location={"kind": "jsonl_record", "path": "x"}, bus_segment_id="b", bus_sequence=0, node=NODE)
        b = self.c["ref"].make_ref(r, organ_id="p", location={"kind": "jsonl_record", "path": "x"}, bus_segment_id="b", bus_sequence=0, node=NODE)
        for k in ("bus_received_mono",):
            a.pop(k); b.pop(k)
        self.assertEqual(a, b)
        self.assertEqual(self.r["ref"].PROVENANCE_CLASSES, self.c["ref"].PROVENANCE_CLASSES)

    def test_folds_hash_identically(self):
        recs = [self._proc(), self._sock()]
        self.assertEqual(self.r["tp"].fold(recs, node=NODE)["topology_sha256"], self.c["tp"].fold(recs, node=NODE)["topology_sha256"])
        kw = dict(gaps=[], losses=[], node=NODE, now_mono=200, clock_domain=DOM, freshness_windows={"proc": 500},
                  channel_kinds={"proc": "snapshot", "net": "snapshot"})
        self.assertEqual(self.r["st"].fold(recs, **kw)["state_sha256"], self.c["st"].fold(recs, **kw)["state_sha256"])

    def test_deltas_coverage_ledgers_registry_and_conflicts_are_identical(self):
        p1, p2 = self._proc(), dict(self._proc(), event_id="ev_p2", sequence=1, observed_mono={"mono_ns": 105, "clock_domain": DOM},
                                    payload={"processes": []})
        # deltas: the canonical delta is v2 (AMENDMENT G1) and no longer row-equal to
        # the v1 donor; the preserved contract is the interval + blindness semantics
        # plus exact reconstruction, asserted here
        from core.body.senses import delta_state as ds
        da, db = self.r["ps"].delta(p1, p2), self.c["ps"].delta(p1, p2)
        self.assertEqual(da["payload"]["interval"], db["payload"]["interval"])
        self.assertEqual(db["payload"]["exact_exec_time"], "UNKNOWN"); self.assertEqual(db["payload"]["short_lived_process_detection"], da["payload"]["short_lived_process_detection"])
        self.assertEqual(ds.state_sha256(ds.apply_delta(p1["payload"]["processes"], db["payload"], "instance_id"), "instance_id"), db["payload"]["next_state_sha256"])
        segs = [{"segment_id": "s1", "channel_id": "fs", "opened_mono": {"mono_ns": 0, "clock_domain": DOM}}]
        self.assertEqual(self.r["cov"].channel_coverage(channel_id="fs", kind="event_driven", segments=segs, gaps=[], losses=[], interval=(0, 5), clock_domain=DOM),
                         self.c["cov"].channel_coverage(channel_id="fs", kind="event_driven", segments=segs, gaps=[], losses=[], interval=(0, 5), clock_domain=DOM))
        opp = {"kind_record": "organ.opportunity@1", "opportunity_id": "o1", "organ_id": "o", "kind": "k", "basis": "b",
               "body_node_id": "n", "at": {"mono_ns": 1, "clock_domain": DOM}}
        self.assertEqual(self.r["lg"].fold([opp], [], []), self.c["lg"].fold([opp], [], []))
        ev = [self.r["rg"].registered(organ_id="o", node=NODE, backend_id="b", backend_version="v", channels=[], requires_gui=False,
                                      requires_owner_grant="none", requires_privilege="none", config_sha256="c", at_mono=0)]
        self.assertEqual(self.r["rg"].fold(ev, opportunities=[], outputs=[], uses=[], coverage_now={}, now_mono=5, clock_domain=DOM),
                         self.c["rg"].fold(ev, opportunities=[], outputs=[], uses=[], coverage_now={}, now_mono=5, clock_domain=DOM))
        ws = [{"body_node_id": "n" * 32, "boot_id": "b1", "machine_attributes": {"m": 1}, "first_seen_wall": "2026-09-13T00:00:00+00:00",
               "last_seen_wall": "2026-09-13T02:00:00+00:00", "source_record_id": "a"},
              {"body_node_id": "n" * 32, "boot_id": "b2", "machine_attributes": {"m": 2}, "first_seen_wall": "2026-09-13T01:00:00+00:00",
               "last_seen_wall": "2026-09-13T03:00:00+00:00", "source_record_id": "b"}]
        self.assertEqual(self.r["ni"].detect_conflicts(ws), self.c["ni"].detect_conflicts(ws))
        self.assertEqual(self.r["ss"].DELTA_NOTE, self.c["ss"].DELTA_NOTE)


if __name__ == "__main__":
    unittest.main()
