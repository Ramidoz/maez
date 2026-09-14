"""Afferent Bus V0 — research contracts (owner-authorized 2026-09-13, design 00a3ce8 + AMENDMENT A).

What these tests pin:

* **afferent.ref@1** references organ-local evidence by identity and location and
  never copies bytes; resolution re-verifies the immutable (evidence id / content
  hash) and refuses REFERENCE_CONTENT_MISMATCH / REFERENCE_UNRESOLVABLE.
* **coverage survives ingestion**: a reference carries the source's coverage kind and
  gap relation; the bus never upgrades standing.
* **opportunity / output / use** are three ledgers that stay distinguishable.
* **registry fold** keeps configured / armed / last liveness witness / last
  opportunity / last output as separate facts; there is no `alive` boolean.
* **node identity conflict**: one node id witnessed under overlapping incompatible
  substrate evidence is a conflict that refuses participation until owner-resolved.
* **topology@2** edges require a mechanism; surface→page is refused.
* **state@1** validity distinguishes event-covered, within-window, stale, unavailable,
  gap; refold is exact.
* **episode linkage** needs an explicit mechanical link.
* **spine join** reuses the canonical reader-side witness classifier unchanged.
* **backpressure** yields bus.loss@1 and a gapped segment; **restart** chains
  segments with an interruption record.
* **provenance and life stage** are separate axes; `unknown` is valid; `womb` is
  refused as provenance; `shadow` is its own class, never ordinary life.
* **isolation**: no model client import, nothing canonical written.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from research.browser_body_v0 import isolation as iso  # noqa: E402
from research.afferent_bus_v0 import bus as ab  # noqa: E402
from research.afferent_bus_v0 import coverage as cv  # noqa: E402
from research.afferent_bus_v0 import episode as ep  # noqa: E402
from research.afferent_bus_v0 import ledgers as lg  # noqa: E402
from research.afferent_bus_v0 import node_identity as ni  # noqa: E402
from research.afferent_bus_v0 import ref as rf  # noqa: E402
from research.afferent_bus_v0 import registry as rg  # noqa: E402
from research.afferent_bus_v0 import spine_link as sl  # noqa: E402
from research.afferent_bus_v0 import state as st  # noqa: E402
from research.afferent_bus_v0 import topology as tp  # noqa: E402

PKG = REPO / "research" / "afferent_bus_v0"
NODE = {"body_node_id": "n" * 32, "boot_id": "boot-1",
        "clock_domains": {"mono": "mono:n:boot-1", "wall": "wall:utc"}}
DOM = "mono:n:boot-1"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _rec(kind, eid, seq=0, seg="seg1", mono=100, payload=None, **extra):
    """An organ-local record in the proprioception envelope shape."""
    payload = payload if payload is not None else {"k": eid}
    r = {"schema_version": "machine_proprioception.envelope@1", "record_kind": "sensor_record",
         "kind": kind, "evidence_kind": extra.pop("evidence_kind", "snapshot"),
         "standing": extra.pop("standing", "SENSED"), "provenance_class": "research",
         "body_node_id": NODE["body_node_id"], "boot_id": NODE["boot_id"],
         "channel_id": kind.split(".")[0], "backend_id": "fixture", "segment_id": seg,
         "sequence": seq, "sequence_basis": "body_delivery_index", "source_sequence": None,
         "observed_mono": {"mono_ns": mono, "clock_domain": DOM},
         "observed_wall": {"wall_utc": "2026-09-13T00:00:00+00:00", "clock_domain": "wall:utc"},
         "payload": payload, "event_id": eid,
         "coverage": extra.pop("coverage", {"kind": "snapshot", "instant_only": True})}
    r["payload_sha256"] = _sha(json.dumps(payload, sort_keys=True, default=str).encode())
    r.update(extra)
    return r


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.root = Path(self._d.name) / "digital_body_v0"
        self.root.mkdir()
        self._p = mock.patch.object(iso, "RESEARCH_ROOT", self.root)
        self._p.start()
        self.store = self.root / "bus"

    def tearDown(self):
        self._p.stop()
        self._d.cleanup()

    def _jsonl(self, name, records):
        p = self.root / "organ" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w") as fh:
            for r in records:
                fh.write(json.dumps(r) + "\n")
        return p


# ---------------------------------------------------------------------------
# afferent.ref@1 and reference integrity
# ---------------------------------------------------------------------------
class AfferentReferenceContract(_Tmp):
    def test_a_reference_carries_identity_location_and_source_semantics_without_bytes(self):
        r = _rec("proc.snapshot@1", "ev_a", coverage={"kind": "snapshot", "short_lived_process_detection": "UNOBSERVABLE_BETWEEN_POLLS"})
        p = self._jsonl("proc.jsonl", [r])
        ref = rf.make_ref(r, organ_id="proprio.process", location={"kind": "jsonl_record", "path": str(p)},
                          bus_segment_id="bseg", bus_sequence=0, node=NODE)
        for f in ("schema_version", "bus_segment_id", "bus_sequence", "body_node_id", "boot_id", "organ_id",
                  "channel_id", "backend_id", "source_schema_version", "evidence_id", "evidence_kind", "standing",
                  "provenance_class", "life_stage", "observed_wall", "observed_mono", "bus_received_mono",
                  "organ_segment_id", "organ_sequence", "source_sequence", "content_sha256", "content_location",
                  "coverage", "gap_ref", "links", "source_native_identity"):
            self.assertIn(f, ref, f)
        self.assertEqual(ref["schema_version"], rf.SCHEMA)
        self.assertEqual(ref["evidence_id"], "ev_a")
        self.assertEqual(ref["standing"], "SENSED")
        self.assertEqual(ref["coverage"]["short_lived_process_detection"], "UNOBSERVABLE_BETWEEN_POLLS")
        self.assertNotIn("payload", ref)
        self.assertEqual(ref["content_location"]["role"], "locator_only")
        self.assertEqual(ref["observed_mono"]["clock_domain"], DOM)
        self.assertNotEqual(ref["bus_received_mono"]["clock_domain"], "")

    def test_the_bus_never_upgrades_standing_or_coverage(self):
        r = _rec("proc.delta@1", "ev_d", evidence_kind="delta", standing="MECHANICAL")
        ref = rf.make_ref(r, organ_id="proprio.process", location={"kind": "jsonl_record", "path": "x"},
                          bus_segment_id="b", bus_sequence=0, node=NODE)
        self.assertEqual(ref["standing"], "MECHANICAL")
        with self.assertRaises(ValueError):
            rf.make_ref(dict(r, standing="SENSED", evidence_kind="delta"), organ_id="p",
                        location={"kind": "jsonl_record", "path": "x"}, bus_segment_id="b", bus_sequence=0, node=NODE)

    def test_resolution_reverifies_the_immutable_and_refuses_a_swapped_record(self):
        r = _rec("proc.snapshot@1", "ev_x")
        p = self._jsonl("proc.jsonl", [r])
        ref = rf.make_ref(r, organ_id="p", location={"kind": "jsonl_record", "path": str(p)},
                          bus_segment_id="b", bus_sequence=0, node=NODE)
        got, why = rf.resolve(ref)
        self.assertIsNone(why)
        self.assertEqual(got["event_id"], "ev_x")
        # the same locator now holds a record with the same id but different content
        self._jsonl("proc.jsonl", [dict(r, payload={"k": "tampered"})])
        got, why = rf.resolve(ref)
        self.assertIsNone(got)
        self.assertEqual(why, rf.REFERENCE_CONTENT_MISMATCH)
        p.unlink()
        got, why = rf.resolve(ref)
        self.assertEqual(why, rf.REFERENCE_UNRESOLVABLE)

    def test_a_bytes_reference_reverifies_the_content_hash(self):
        blob = self.root / "organ" / "frame.bin"
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(b"\x01" * 4096)
        ref = rf.make_bytes_ref(path=blob, sha256=_sha(b"\x01" * 4096), organ_id="surface.screen_nerve",
                                evidence_id="frame-1", kind="screen_nerve.frame", standing="SENSED",
                                evidence_kind="observation", coverage={"kind": "sampled"},
                                bus_segment_id="b", bus_sequence=1, node=NODE,
                                observed_mono={"mono_ns": 5, "clock_domain": DOM},
                                observed_wall={"wall_utc": "t", "clock_domain": "wall:utc"})
        self.assertIsNone(rf.resolve(ref)[1])
        blob.write_bytes(b"\x02" * 4096)
        self.assertEqual(rf.resolve(ref)[1], rf.REFERENCE_CONTENT_MISMATCH)

    def test_provenance_and_life_stage_are_separate_and_shadow_womb_are_refused(self):
        r = _rec("proc.snapshot@1", "ev_p")
        ref = rf.make_ref(dict(r, provenance_class="unknown"), organ_id="p",
                          location={"kind": "jsonl_record", "path": "x"}, bus_segment_id="b", bus_sequence=0,
                          node=NODE, life_stage="pre_birth")
        self.assertEqual(ref["provenance_class"], "unknown")
        self.assertEqual(ref["life_stage"], "pre_birth")
        with self.assertRaises(ValueError):
            rf.make_ref(dict(r, provenance_class="womb"), organ_id="p",
                        location={"kind": "jsonl_record", "path": "x"}, bus_segment_id="b", bus_sequence=0, node=NODE)
        # shadow (prepared canonical class, AMENDMENT C4) is accepted as its OWN class, never as ordinary life
        sh = rf.make_ref(dict(r, provenance_class="shadow"), organ_id="p",
                         location={"kind": "jsonl_record", "path": "x"}, bus_segment_id="b", bus_sequence=0, node=NODE)
        self.assertEqual(sh["provenance_class"], "shadow"); self.assertNotEqual(sh["provenance_class"], "ordinary_life")


# ---------------------------------------------------------------------------
# coverage
# ---------------------------------------------------------------------------
class CoverageIsFirstClass(unittest.TestCase):
    def test_kinds_are_closed_and_no_boolean_exists(self):
        self.assertEqual(cv.KINDS, ("event_driven", "sampled", "snapshot", "request_bound", "unavailable", "gap"))
        self.assertFalse(hasattr(cv, "sensor_online"))

    def test_channel_coverage_over_an_interval_reports_kind_and_intersecting_gaps(self):
        segs = [{"segment_id": "s1", "channel_id": "fs", "opened_mono": {"mono_ns": 0, "clock_domain": DOM},
                 "closed_mono": {"mono_ns": 50, "clock_domain": DOM}},
                {"segment_id": "s2", "channel_id": "fs", "opened_mono": {"mono_ns": 80, "clock_domain": DOM},
                 "previous_segment_id": "s1"}]
        gaps = [{"kind": "sensor.gap@1", "channel_id": "fs", "closed_segment_id": "s1", "new_segment_id": "s2",
                 "closed_mono": {"mono_ns": 50, "clock_domain": DOM}, "opened_mono": {"mono_ns": 80, "clock_domain": DOM}}]
        c = cv.channel_coverage(channel_id="fs", kind="event_driven", segments=segs, gaps=gaps, losses=[],
                                interval=(40, 90), clock_domain=DOM)
        self.assertEqual(c["kind"], "event_driven")
        self.assertEqual(c["standing"], "gapped")
        self.assertEqual([g["closed_segment_id"] for g in c["gaps_intersecting"]], ["s1"])
        c2 = cv.channel_coverage(channel_id="fs", kind="event_driven", segments=segs, gaps=gaps, losses=[],
                                 interval=(81, 90), clock_domain=DOM)
        self.assertEqual(c2["standing"], "covering")
        c3 = cv.channel_coverage(channel_id="proc", kind="snapshot", segments=[], gaps=[], losses=[],
                                 interval=(0, 10), clock_domain=DOM)
        self.assertEqual(c3["standing"], "instants_only")

    def test_a_bus_loss_gaps_the_bus_segment(self):
        loss = {"kind": "bus.loss@1", "organ_id": "fs", "organ_segment_id": "s1", "first_dropped_sequence": 5,
                "last_dropped_sequence": 9, "count": 5, "bus_segment_id": "b1"}
        c = cv.channel_coverage(channel_id="fs", kind="event_driven",
                                segments=[{"segment_id": "s1", "channel_id": "fs", "opened_mono": {"mono_ns": 0, "clock_domain": DOM}}],
                                gaps=[], losses=[loss], interval=(0, 10), clock_domain=DOM)
        self.assertEqual(c["standing"], "gapped")
        self.assertEqual(c["losses"][0]["count"], 5)


# ---------------------------------------------------------------------------
# opportunity / output / use
# ---------------------------------------------------------------------------
class ThreeLedgersStayDistinct(unittest.TestCase):
    def test_opportunity_without_output_output_without_use_and_use_are_distinguishable(self):
        opp = lg.opportunity(organ_id="o", kind="slot_opened", basis="scheduler", node=NODE, at_mono=1)
        out = lg.output_link(organ_id="o", evidence_id="ev_1", opportunity_id=opp["opportunity_id"], node=NODE, at_mono=2)
        use = lg.consumer_use(consumer_id="test.consumer", evidence_ids=["ev_1"], node=NODE, at_mono=3)
        self.assertEqual((opp["kind_record"], out["kind_record"], use["kind_record"]),
                         ("organ.opportunity@1", "organ.output@1", "consumer.use@1"))
        f = lg.fold([opp], [], [])
        self.assertEqual(f["o"]["opportunities"], 1)
        self.assertEqual(f["o"]["outputs"], 0)
        self.assertEqual(f["o"]["posture"], "receiving_not_producing")
        f = lg.fold([opp], [out], [])
        self.assertEqual(f["o"]["posture"], "producing_unused")
        f = lg.fold([opp], [out], [use])
        self.assertEqual(f["o"]["posture"], "producing_used")
        f = lg.fold([], [], [])
        self.assertEqual(f, {})
        f = lg.fold([], [lg.output_link(organ_id="o", evidence_id="ev_2", opportunity_id=None, node=NODE, at_mono=2)], [])
        self.assertEqual(f["o"]["posture"], "producing_without_witnessed_opportunity")

    def test_nothing_is_inferred_across_ledgers(self):
        use = lg.consumer_use(consumer_id="c", evidence_ids=["ev_9"], node=NODE, at_mono=3)
        f = lg.fold([], [], [use])
        self.assertEqual(f, {}, "a use does not create an output or an opportunity")


# ---------------------------------------------------------------------------
# registry fold
# ---------------------------------------------------------------------------
class RegistryFold(unittest.TestCase):
    def test_five_facts_stay_separate_and_there_is_no_alive_boolean(self):
        events = [rg.registered(organ_id="proprio.process", node=NODE, backend_id="linux:/proc", backend_version="psutil 7.2.2",
                                channels=[{"channel_id": "proc", "coverage_kind": "snapshot"}], requires_gui=False,
                                requires_owner_grant="none", requires_privilege="none", config_sha256="c" * 64, at_mono=0),
                  rg.armed(organ_id="proprio.process", node=NODE, at_mono=1),
                  rg.liveness(organ_id="proprio.process", node=NODE, at_mono=5, basis="self_written_receipt")]
        opp = lg.opportunity(organ_id="proprio.process", kind="poll_due", basis="scheduler", node=NODE, at_mono=6)
        out = lg.output_link(organ_id="proprio.process", evidence_id="ev_1", opportunity_id=opp["opportunity_id"], node=NODE, at_mono=7)
        row = rg.fold(events, opportunities=[opp], outputs=[out], uses=[], coverage_now={"proc": {"standing": "instants_only"}},
                      now_mono=100, clock_domain=DOM)["proprio.process"]
        self.assertEqual(row["schema_version"], rg.SCHEMA)
        self.assertTrue(row["configured"]); self.assertTrue(row["armed"])
        self.assertNotIn("alive", row)
        self.assertEqual(row["last_liveness_witness"], {"at_mono": 5, "age_ns": 95, "basis": "self_written_receipt", "clock_domain": DOM})
        self.assertEqual(row["last_opportunity"]["at_mono"], 6)
        self.assertEqual(row["last_output"]["evidence_id"], "ev_1")
        self.assertEqual(row["coverage_now"]["proc"]["standing"], "instants_only")
        self.assertEqual(row["admission_stage"], "research_qualified")
        for banned in ("healthy", "importance", "usefulness", "attention", "desire"):
            self.assertNotIn(banned, json.dumps(row).lower())

    def test_liveness_age_is_unknown_across_clock_domains(self):
        events = [rg.registered(organ_id="o", node=NODE, backend_id="b", backend_version="v", channels=[], requires_gui=False,
                                requires_owner_grant="none", requires_privilege="none", config_sha256="c" * 64, at_mono=0),
                  rg.liveness(organ_id="o", node=NODE, at_mono=5, basis="x")]
        row = rg.fold(events, opportunities=[], outputs=[], uses=[], coverage_now={}, now_mono=100, clock_domain="mono:other:boot")["o"]
        self.assertEqual(row["last_liveness_witness"]["age_ns"], "UNKNOWN")


# ---------------------------------------------------------------------------
# node identity conflict
# ---------------------------------------------------------------------------
class NodeIdentityConflict(unittest.TestCase):
    def _w(self, boot, machine, first, last):
        return {"body_node_id": "n" * 32, "boot_id": boot, "machine_attributes": {"machine_id": machine},
                "first_seen_wall": first, "last_seen_wall": last, "source_record_id": f"w-{boot}"}

    def test_sequential_boots_are_not_a_conflict(self):
        ws = [self._w("b1", "m1", "2026-09-13T00:00:00+00:00", "2026-09-13T01:00:00+00:00"),
              self._w("b2", "m1", "2026-09-13T01:05:00+00:00", "2026-09-13T02:00:00+00:00")]
        self.assertEqual(ni.detect_conflicts(ws), [])
        self.assertEqual(ni.participation("n" * 32, conflicts=[], resolutions=[]), (True, None))

    def test_planned_migration_to_new_hardware_sequentially_is_not_a_conflict(self):
        ws = [self._w("b1", "m1", "2026-09-13T00:00:00+00:00", "2026-09-13T01:00:00+00:00"),
              self._w("b9", "m2", "2026-09-13T03:00:00+00:00", "2026-09-13T04:00:00+00:00")]
        self.assertEqual(ni.detect_conflicts(ws), [])

    def test_overlapping_incompatible_witnesses_open_a_conflict_that_refuses_participation(self):
        ws = [self._w("b1", "m1", "2026-09-13T00:00:00+00:00", "2026-09-13T02:00:00+00:00"),
              self._w("b7", "m2", "2026-09-13T01:00:00+00:00", "2026-09-13T03:00:00+00:00")]
        cs = ni.detect_conflicts(ws)
        self.assertEqual(len(cs), 1)
        c = cs[0]
        self.assertEqual(c["kind"], "body.node.identity_conflict@1")
        self.assertEqual(c["status"], "open")
        self.assertIsNone(c["resolution"])
        self.assertEqual(c["overlap"], ["2026-09-13T01:00:00+00:00", "2026-09-13T02:00:00+00:00"])
        ok, why = ni.participation("n" * 32, conflicts=cs, resolutions=[])
        self.assertFalse(ok); self.assertEqual(why, ni.NODE_IDENTITY_CONFLICT_OPEN)

    def test_resolution_is_owner_attested_and_unknown_keeps_refusing(self):
        ws = [self._w("b1", "m1", "2026-09-13T00:00:00+00:00", "2026-09-13T02:00:00+00:00"),
              self._w("b7", "m2", "2026-09-13T01:00:00+00:00", "2026-09-13T03:00:00+00:00")]
        cs = ni.detect_conflicts(ws)
        with self.assertRaises(ValueError):
            ni.resolution(conflict_id=cs[0]["conflict_id"], resolution="whatever", attested_by="owner")
        with self.assertRaises(ValueError):
            ni.resolution(conflict_id=cs[0]["conflict_id"], resolution="migration", attested_by="the_bus_itself")
        unk = ni.resolution(conflict_id=cs[0]["conflict_id"], resolution="unknown", attested_by="owner")
        self.assertEqual(ni.participation("n" * 32, conflicts=cs, resolutions=[unk])[1], ni.NODE_IDENTITY_CONFLICT_UNRESOLVED)
        mig = ni.resolution(conflict_id=cs[0]["conflict_id"], resolution="migration", attested_by="owner")
        self.assertEqual(ni.participation("n" * 32, conflicts=cs, resolutions=[mig]), (True, None))
        self.assertEqual(ni.RESOLUTIONS, ("migration", "accidental_clone", "succession", "unknown"))


# ---------------------------------------------------------------------------
# topology@2
# ---------------------------------------------------------------------------
def _browser_obs(page="pg-1", frame="fr-1", loader="L1", ctx="ctx-1", oid="obs-1"):
    return {"schema_version": "browser.observation@1", "standing": "SENSED", "provenance_class": "research",
            "body_node_id": NODE["body_node_id"], "context_id": ctx, "page_id": page, "frame_id": frame,
            "navigation_epoch": 1, "url": "http://127.0.0.1:1/a.html",
            "native_document_identity": {"loader_id": loader, "document_backend_node_id": 2},
            "document_sha256": "d" * 64, "aria_sha256": None, "network_evidence": [],
            "observed_mono": {"mono_ns": 20, "clock_domain": DOM},
            "observed_wall": {"wall_utc": "t", "clock_domain": "wall:utc"}, "observation_id": oid}


def _artifact(oid="obs-1", page="pg-1"):
    return {"schema_version": "artifact.bytes@1", "standing": "SENSED", "provenance_class": "research",
            "body_node_id": NODE["body_node_id"], "artifact_id": "a" * 64, "acquisition_id": "acq1",
            "source_kind": "http_response", "byte_length": 10, "sha256": "a" * 64,
            "acquired_mono": {"mono_ns": 21, "clock_domain": DOM}, "acquired_wall": {"wall_utc": "t", "clock_domain": "wall:utc"},
            "acquisition_status": "stable", "retained_ref": {"path": "/x", "sha256": "a" * 64},
            "source_locator": {"kind": "url", "url": "u", "role": "locator_only"},
            "production_relation": {"kind": "browser_response", "page_id": page, "observation_id": oid}}


class TopologyV2(unittest.TestCase):
    def test_browser_and_artifact_edges_are_mechanical_and_surface_to_page_is_refused(self):
        obs = _browser_obs()
        art = _artifact()
        frame = {"schema_version": "screen_nerve.v0.1", "standing": "SENSED", "record_kind": "frame", "segment_id": "sn1",
                 "delivery_sequence": 0, "transport_payload_sha256": "f" * 64, "dequeue_mono_ns": 20,
                 "sensor_id": "pw:node1", "provenance_class": "research"}
        t = tp.fold([obs, art, frame], node=NODE)
        kinds = {(e["kind"], e["src"], e["dst"]): e for e in t["edges"]}
        self.assertIn(("context→page", "browser_context:ctx-1", "browser_page:pg-1"), kinds)
        self.assertIn(("page→frame", "browser_page:pg-1", "browser_frame:fr-1"), kinds)
        self.assertIn(("browser_response→artifact", "browser_page:pg-1", "artifact:" + "a" * 64), kinds)
        self.assertIn(("surface→sensed_frame", "surface:pw:node1", "frame:" + "f" * 64), kinds)
        self.assertFalse(any(e["kind"] == "surface→page" for e in t["edges"]))
        self.assertIn("surface→page", t["refused_joins"][0]["kind"])
        e = kinds[("browser_response→artifact", "browser_page:pg-1", "artifact:" + "a" * 64)]
        self.assertEqual(e["evidence"]["mechanism"], "production_relation:browser_response")
        self.assertEqual(sorted(e["evidence"]["record_ids"]), sorted(["acq1", "obs-1"]))
        self.assertEqual(t["schema_version"], "body.topology@2")

    def test_proprioception_edges_come_through_the_qualified_fold(self):
        proc = _rec("proc.snapshot@1", "ev_p", payload={"processes": [{"pid": 5, "instance_id": "i5", "starttime_ticks": 1,
                                                                        "exe": "/bin/x", "exe_basis": "readlink", "cgroup": "/c"}]})
        sock = _rec("net.socket_snapshot@1", "ev_s", seq=1, payload={"sockets": [{"socket_key": "k", "inode": 9,
                                                                                  "owner": {"pid": 5, "basis": "psutil:/proc/<pid>/fd"}}]})
        t = tp.fold([proc, sock], node=NODE)
        self.assertTrue(any(e["kind"] == "process→socket" and e["evidence"]["mechanism"] == "socket_owner_pid+instance_match" for e in t["edges"]))
        self.assertTrue(any(e["kind"] == "process→executable" for e in t["edges"]))

    def test_refold_is_exact_and_adjacency_never_joins(self):
        obs = _browser_obs()
        frame = {"schema_version": "screen_nerve.v0.1", "standing": "SENSED", "record_kind": "frame", "segment_id": "sn1",
                 "delivery_sequence": 0, "transport_payload_sha256": "f" * 64, "dequeue_mono_ns": 20, "sensor_id": "pw:node1",
                 "provenance_class": "research"}
        a, b = tp.fold([obs, frame], node=NODE), tp.fold([frame, obs], node=NODE)
        self.assertEqual(a["topology_sha256"], b["topology_sha256"])
        self.assertTrue(all(e["evidence"]["record_ids"] and e["evidence"]["mechanism"] for e in a["edges"]))


# ---------------------------------------------------------------------------
# state@1
# ---------------------------------------------------------------------------
class StateV1(unittest.TestCase):
    def test_validity_vocabulary_and_freshness_semantics(self):
        self.assertEqual(st.VALIDITY, ("current_under_event_coverage", "last_observed_within_freshness_window",
                                       "last_observed_at", "unavailable", "gap_open"))
        proc = _rec("proc.snapshot@1", "ev_p", mono=90, payload={"processes": [{"pid": 5, "instance_id": "i5", "starttime_ticks": 1}]})
        fs_seg = {"record_kind": "sensor_segment", "segment_id": "s1", "channel_id": "fs", "opened_mono": {"mono_ns": 0, "clock_domain": DOM}}
        s = st.fold([proc, fs_seg], gaps=[], losses=[], node=NODE, now_mono=100, clock_domain=DOM,
                    freshness_windows={"proc": 50}, channel_kinds={"proc": "snapshot", "fs": "event_driven", "dev": "snapshot"})
        self.assertEqual(s["schema_version"], "body.state@1")
        self.assertEqual(s["channels"]["proc"]["validity"], "last_observed_within_freshness_window")
        self.assertEqual(s["channels"]["proc"]["note"], st.SNAPSHOT_NOTE)
        self.assertEqual(s["channels"]["fs"]["validity"], "current_under_event_coverage")
        self.assertEqual(s["channels"]["dev"]["validity"], "unavailable")
        self.assertEqual(s["process_instances"], [{"pid": 5, "instance_id": "i5", "observed_mono": 90}])
        s2 = st.fold([proc, fs_seg], gaps=[], losses=[], node=NODE, now_mono=200, clock_domain=DOM,
                     freshness_windows={"proc": 50}, channel_kinds={"proc": "snapshot", "fs": "event_driven"})
        self.assertEqual(s2["channels"]["proc"]["validity"], "last_observed_at")
        self.assertEqual(s2["channels"]["proc"]["age_ns"], 110)

    def test_an_open_gap_and_a_bus_loss_show_as_gap_open(self):
        fs_seg = {"record_kind": "sensor_segment", "segment_id": "s2", "channel_id": "fs", "opened_mono": {"mono_ns": 80, "clock_domain": DOM}}
        gap = {"kind": "sensor.gap@1", "channel_id": "fs", "closed_segment_id": "s1", "new_segment_id": "s2",
               "closed_mono": {"mono_ns": 50, "clock_domain": DOM}, "opened_mono": {"mono_ns": 80, "clock_domain": DOM}}
        s = st.fold([fs_seg], gaps=[gap], losses=[], node=NODE, now_mono=100, clock_domain=DOM,
                    freshness_windows={}, channel_kinds={"fs": "event_driven"})
        self.assertEqual(s["channels"]["fs"]["validity"], "current_under_event_coverage")
        self.assertEqual(s["channels"]["fs"]["gaps"][0]["closed_segment_id"], "s1")
        loss = {"kind": "bus.loss@1", "organ_id": "fs", "channel_id": "fs", "organ_segment_id": "s2", "first_dropped_sequence": 1,
                "last_dropped_sequence": 3, "count": 3, "bus_segment_id": "b"}
        s3 = st.fold([fs_seg], gaps=[], losses=[loss], node=NODE, now_mono=100, clock_domain=DOM,
                     freshness_windows={}, channel_kinds={"fs": "event_driven"})
        self.assertEqual(s3["channels"]["fs"]["validity"], "gap_open")

    def test_refold_is_exact_and_history_is_not_rewritten(self):
        p1 = _rec("proc.snapshot@1", "ev_1", mono=10, payload={"processes": [{"pid": 5, "instance_id": "i5", "starttime_ticks": 1}]})
        p2 = _rec("proc.snapshot@1", "ev_2", seq=1, mono=20, payload={"processes": []})
        kw = dict(gaps=[], losses=[], node=NODE, now_mono=30, clock_domain=DOM, freshness_windows={"proc": 100}, channel_kinds={"proc": "snapshot"})
        a, b = st.fold([p1, p2], **kw), st.fold([p2, p1], **kw)
        self.assertEqual(a["state_sha256"], b["state_sha256"])
        self.assertEqual(a["process_instances"], [], "the later snapshot says none; the earlier record is untouched")
        self.assertEqual(p1["payload"]["processes"][0]["pid"], 5)


# ---------------------------------------------------------------------------
# episode linkage
# ---------------------------------------------------------------------------
class CrossOrganEpisode(_Tmp):
    def test_a_record_joins_only_through_an_explicit_link(self):
        log = self.store / "ep" / "e1.jsonl"
        e = ep.open_episode(episode_id="e1", operation_id="op-1", node=NODE, log=log)
        obs = _browser_obs()
        ok = ep.link(episode_id="e1", record=obs, linkage={"kind": "browser_context", "context_id": "ctx-1"}, node=NODE, log=log,
                     bound_contexts={"ctx-1"})
        self.assertEqual(ok["kind"], "linked")
        self.assertEqual(ok["linkage"]["kind"], "browser_context")
        with self.assertRaises(ep.NoMechanicalLinkage):
            ep.link(episode_id="e1", record=_rec("fs.event@1", "ev_f", evidence_kind="native_event"),
                    linkage={"kind": "temporal_adjacency"}, node=NODE, log=log, bound_contexts={"ctx-1"})
        with self.assertRaises(ep.NoMechanicalLinkage):
            ep.link(episode_id="e1", record=_browser_obs(ctx="ctx-9", oid="obs-9"),
                    linkage={"kind": "browser_context", "context_id": "ctx-9"}, node=NODE, log=log, bound_contexts={"ctx-1"})
        art = _artifact()
        ok2 = ep.link(episode_id="e1", record=art, linkage={"kind": "production_relation", "observation_id": "obs-1"},
                      node=NODE, log=log, bound_contexts={"ctx-1"}, linked_evidence={"obs-1"})
        self.assertEqual(ok2["linkage"]["kind"], "production_relation")
        self.assertEqual(ep.LINKAGE_KINDS, ("execution_root", "operation_id", "browser_context", "production_relation", "carried_episode_id"))


# ---------------------------------------------------------------------------
# spine join
# ---------------------------------------------------------------------------
class SpineJoin(unittest.TestCase):
    def test_the_join_reuses_the_canonical_witness_classifier(self):
        from core.actions import witness as w
        self.assertIs(sl.witness_class, w.witness_class)

    def test_pre_root_receipt_post_chain_yields_wc3_and_wc2(self):
        pre = _browser_obs(oid="obs-pre")
        post = _browser_obs(oid="obs-post", loader="L2")
        receipt = {"schema_version": "browser_body.research_receipt@0", "execution_root_id": "r" * 32, "action": "click",
                   "target_ref_id": "t" * 64, "pre_observation_id": "obs-pre", "post_observation_id": "obs-post",
                   "execution_started": True, "transport": {"primitive": "cdp", "ok": True, "error": None},
                   "result_status": "transport_ok",
                   "state_transition": {"pre": {"document_sha256": "d" * 64, "page_id": "pg-1"},
                                        "post": {"document_sha256": "e" * 64, "page_id": "pg-1"}, "changed_fields": ["document_sha256"]},
                   "state_change_established": True}
        stamped = dict(_rec("fs.event@1", "ev_fs", evidence_kind="native_event"), execution_root_id="r" * 32)
        j = sl.join(receipt=receipt, pre_observations=[pre], post_observations=[post], other_records=[stamped, _rec("proc.snapshot@1", "ev_q")])
        self.assertEqual(j["execution_root_id"], "r" * 32)
        self.assertEqual(j["witness_classes"]["self"], "WC3")
        self.assertEqual([x["evidence_id"] for x in j["witness_classes"]["wc2_records"]], ["ev_fs"])
        self.assertEqual(j["links"][0]["mechanism"], "carried")
        self.assertEqual(j["pre_observation_ids"], ["obs-pre"]); self.assertEqual(j["post_observation_ids"], ["obs-post"])

    def test_a_refused_attempt_has_no_consequence_link(self):
        receipt = {"execution_root_id": "r" * 32, "execution_started": False, "result_status": "refused",
                   "verification": {"ok": False, "reason": "STALE_OBSERVATION:x"}, "transport": None,
                   "pre_observation_id": "obs-pre", "post_observation_id": None, "state_transition": None}
        j = sl.join(receipt=receipt, pre_observations=[_browser_obs(oid="obs-pre")], post_observations=[], other_records=[])
        self.assertIsNone(j["witness_classes"]["self"])
        self.assertEqual(j["consequence_links"], [])


# ---------------------------------------------------------------------------
# bus: ingestion, backpressure, restart
# ---------------------------------------------------------------------------
class BusIngestionAndLoss(_Tmp):
    def test_ingest_writes_a_reference_only(self):
        b = ab.Bus(node=NODE, store=self.store, capacity=10)
        seg = b.open()
        r = _rec("proc.snapshot@1", "ev_a")
        p = self._jsonl("proc.jsonl", [r])
        ref = b.ingest(r, organ_id="proprio.process", location={"kind": "jsonl_record", "path": str(p)})
        self.assertEqual(ref["bus_segment_id"], seg["segment_id"])
        b.drain()
        refs = iso.read_jsonl(self.store / "refs.jsonl")
        self.assertEqual(len(refs), 1); self.assertNotIn("payload", refs[0])
        b.close(reason="test")

    def test_deliberate_overload_produces_explicit_loss_and_a_gapped_segment(self):
        b = ab.Bus(node=NODE, store=self.store, capacity=4, drain_every=1000)   # drain never runs mid-burst
        b.open()
        for i in range(12):
            b.ingest(_rec("fs.event@1", f"ev_{i}", seq=i, evidence_kind="native_event"), organ_id="proprio.fs",
                     location={"kind": "jsonl_record", "path": "x"})
        b.drain()
        losses = iso.read_jsonl(self.store / "losses.jsonl")
        self.assertEqual(len(losses), 1)
        l = losses[0]
        self.assertEqual(l["kind"], "bus.loss@1")
        self.assertEqual(l["count"], 8); self.assertEqual(l["first_dropped_sequence"], 0); self.assertEqual(l["last_dropped_sequence"], 7)
        self.assertEqual(l["organ_id"], "proprio.fs"); self.assertEqual(l["organ_segment_id"], "seg1")
        refs = iso.read_jsonl(self.store / "refs.jsonl")
        self.assertEqual([r["evidence_id"] for r in refs], [f"ev_{i}" for i in range(8, 12)])
        self.assertEqual(b.segment["coverage"], "gapped")
        b.close(reason="test")

    def test_restart_chains_segments_and_records_interruption(self):
        b = ab.Bus(node=NODE, store=self.store, capacity=10)
        s1 = b.open()
        b.ingest(_rec("proc.snapshot@1", "ev_a"), organ_id="p", location={"kind": "jsonl_record", "path": "x"})
        b.drain()
        b.ingest(_rec("proc.snapshot@1", "ev_b", seq=1), organ_id="p", location={"kind": "jsonl_record", "path": "x"})
        # no close(): the process "dies" with ev_b still held, undrained
        b2 = ab.Bus(node=NODE, store=self.store, capacity=10)
        s2 = b2.open()
        self.assertNotEqual(s1["segment_id"], s2["segment_id"])
        self.assertEqual(s2["previous_segment_id"], s1["segment_id"])
        self.assertEqual(s2["open_reason"], "restart_after_interruption")
        segs = iso.read_jsonl(self.store / "segments.jsonl")
        inter = [x for x in segs if x.get("record_kind") == "bus_interruption"]
        self.assertEqual(len(inter), 1); self.assertEqual(inter[0]["interrupted_segment_id"], s1["segment_id"])
        self.assertEqual(inter[0]["coverage"]["refs_during_interruption"], "UNKNOWN")
        refs = iso.read_jsonl(self.store / "refs.jsonl")
        self.assertEqual([r["evidence_id"] for r in refs], ["ev_a"],
                         "drained references survive; a held, undrained reference is part of the UNKNOWN")
        b2.close(reason="test")


# ---------------------------------------------------------------------------
# isolation
# ---------------------------------------------------------------------------
class PackageIsolation(unittest.TestCase):
    def test_no_model_client_or_network_client_is_imported(self):
        banned = ("openai", "anthropic", "llama", "requests", "httpx", "urllib.request", "aiohttp", "socket", "http.client",
                  "memory", "daemon.", "skills.", "gi", "dbus")
        allowed_core = {"core.body.subscribed.event_stream", "core.actions.witness", "core.actions.witness.witness_class",
                        "core.actions.witness.root_of"}
        for path in PKG.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                        else [f"{node.module}.{a.name}" for a in node.names] if isinstance(node, ast.ImportFrom) and node.module else [])
                for m in mods:
                    if path.name == "run_j.py" and m == "socket":
                        continue    # J8's unreachability probe: it must TRY the model ports to prove they are closed
                    self.assertFalse(m.startswith(banned), f"{path.name} imports {m}")
                    if m.startswith("core"):
                        self.assertIn(m, allowed_core, f"{path.name} imports {m}")

    def test_no_destructive_call_and_no_canonical_sink(self):
        for path in PKG.rglob("*.py"):
            src = path.read_text(encoding="utf-8")
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, ("rmtree", "remove", "unlink", "rmdir"), path.name)
            self.assertNotIn("es.record(", src); self.assertNotIn("subscribed_body.jsonl", src)
            self.assertNotIn("execution_receipts.jsonl", src)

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
