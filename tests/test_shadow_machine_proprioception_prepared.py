"""Machine Proprioception Shadow Slice 1 — prepared, tested only in temp roots."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core.body.shadow import machine_proprioception as mp  # noqa: E402


def _rows(p: Path):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.is_file() else []


class ShadowOrganPrepared(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="shadow-"))
        self.root, self.carrier = self.tmp / "logs" / "body", self.tmp / "config" / "body" / "node_id"
        self._env = mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "shadow"})
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def _mint(self):
        self.carrier.parent.mkdir(parents=True)
        self.carrier.write_text("n" * 32 + "\n")

    def test_refuses_without_a_minted_node(self):
        with self.assertRaises(mp.ShadowRefused) as cm:
            mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        self.assertEqual(str(cm.exception), mp.NODE_NOT_MINTED)

    def test_refuses_under_any_other_provenance(self):
        self._mint()
        with mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "research"}):
            with self.assertRaises(mp.ShadowRefused):
                mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        with mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": ""}):   # ordinary life
            with self.assertRaises(mp.ShadowRefused):
                mp.ShadowOrgan(root=self.root, carrier=self.carrier)

    def test_refuses_with_an_open_identity_conflict(self):
        self._mint()
        g = self.root / "genesis.jsonl"; g.parent.mkdir(parents=True)
        g.write_text("\n".join(json.dumps(r) for r in [
            {"kind": "body.node.boot@1", "body_node_id": "n" * 32, "boot_id": "b1", "machine_attributes": {"machine_id": "m1"},
             "first_seen_wall": "2026-09-13T00:00:00+00:00", "last_seen_wall": "2026-09-13T02:00:00+00:00"},
            {"kind": "body.node.boot@1", "body_node_id": "n" * 32, "boot_id": "b2", "machine_attributes": {"machine_id": "m2"},
             "first_seen_wall": "2026-09-13T01:00:00+00:00", "last_seen_wall": "2026-09-13T03:00:00+00:00"}]) + "\n")
        with self.assertRaises(mp.ShadowRefused) as cm:
            mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        self.assertEqual(str(cm.exception), "NODE_IDENTITY_CONFLICT_OPEN")

    def test_one_tick_writes_shadow_evidence_redacts_cmdline_and_references_it(self):
        self._mint()
        o = mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        o.register(); o.bus.open()
        out = o.tick(now=0.0)
        self.assertEqual(out["proc"], "full"); self.assertEqual(out["net"], "full"); self.assertEqual(out["res"], "snapshot")
        proc = [r for r in _rows(self.root / "proc" / "records.jsonl") if r.get("kind") == "proc.snapshot@1"]
        self.assertEqual(len(proc), 1)
        self.assertTrue(all(p["cmdline_sha256"] is None and p["cmdline_retention"] == "not_retained_by_policy"
                            for p in proc[0]["payload"]["processes"]))
        self.assertTrue(all(r["provenance_class"] == "shadow" for r in _rows(self.root / "proc" / "records.jsonl")))
        # the first tick drains the bus itself (time-based); no explicit drain needed
        refs = _rows(self.root / "bus" / "refs.jsonl")
        self.assertEqual(out.get("drain"), "written")
        self.assertGreaterEqual(len(refs), 3)
        self.assertTrue(all(r["provenance_class"] == "shadow" and "payload" not in r for r in refs))
        reg = _rows(self.root / "registry.jsonl")
        self.assertEqual(sum(1 for r in reg if r["kind_record"] == "organ.registered"), 5)
        self.assertFalse(any("fs" in r.get("channels", [{}])[0].get("channel_id", "") for r in reg if r["kind_record"] == "organ.registered"))
        # a second tick within the cadence persists only changes, never a second full snapshot
        out2 = o.tick(now=1.0)
        self.assertIn(out2["proc"], ("delta", "unchanged_not_persisted"))
        self.assertNotIn("res", out2)
        o.close()

    def test_no_consumer_use_is_ever_written(self):
        self._mint()
        o = mp.ShadowOrgan(root=self.root, carrier=self.carrier); o.register(); o.bus.open(); o.tick(now=0.0); o.close()
        self.assertFalse(any(r.get("kind_record") == "consumer.use@1" for r in _rows(self.root / "ledgers.jsonl")))

    def test_unit_ruling_three_cases_stay_distinct(self):
        self._mint()
        o = mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        # absent at start: unavailable, not a gap
        o.unit_start(lambda: (_ for _ in ()).throw(RuntimeError("no session bus")))
        rows = _rows(self.root / "unit" / "records.jsonl")
        self.assertEqual(rows[-1]["reason"], "not_started_due_to_source_unavailable"); self.assertFalse(rows[-1]["is_gap"])
        # transport lost after a segment: close with transport_lost, gap on reconnect
        seg = o.unit_start(lambda: {"segment_id": "u1", "channel_id": "unit", "opened_mono": {"mono_ns": 1, "clock_domain": o.node["clock_domains"]["mono"]}})
        o.unit_transport_lost()
        o.unit_reconnected({"segment_id": "u2", "channel_id": "unit", "opened_mono": {"mono_ns": 9, "clock_domain": o.node["clock_domains"]["mono"]}})
        rows = _rows(self.root / "unit" / "records.jsonl")
        self.assertTrue(any(r.get("close_reason") == "transport_lost" for r in rows))
        gaps = [r for r in rows if r.get("kind") == "sensor.gap@1"]
        self.assertEqual(len(gaps), 1); self.assertEqual(gaps[0]["coverage"]["events_during_gap"], "UNKNOWN")
        # intentional disarm: explicit reason, no gap
        o.unit_disarm()
        rows = _rows(self.root / "unit" / "records.jsonl")
        self.assertTrue(any(r.get("close_reason") == "intentional_disarm" for r in rows))
        self.assertEqual(len([r for r in rows if r.get("kind") == "sensor.gap@1"]), 1)

    def test_a_cap_is_explicit_and_cadence_is_unchanged(self):
        # R3: the cap bounds a SEGMENT, not the history: a full segment is sealed and the
        # next opened, announced as retention.rollover@1; persistence never stops.
        self._mint()
        o = mp.ShadowOrgan(root=self.root, carrier=self.carrier); o.register(); o.bus.open()
        with mock.patch.dict(mp.CAPS, {"bytes": 1000}):
            o.tick(now=0.0)
        caps = _rows(self.root / "retention.jsonl")
        self.assertTrue(caps and all(c["kind"] == "retention.rollover@1" for c in caps))
        self.assertIn("persistence continues", caps[0]["note"])
        self.assertFalse([c for c in caps if c["kind"] == "retention.cap@1"])
        self.assertEqual(mp.CADENCE["proc_scan_s"], 1.0)
        o.close()

    def test_folds_are_written_and_refold_deterministically(self):
        self._mint()
        o = mp.ShadowOrgan(root=self.root, carrier=self.carrier); o.register(); o.bus.open(); o.tick(now=0.0)
        s1, t1 = o.fold(); s2, t2 = o.fold()
        self.assertEqual(t1["topology_sha256"], t2["topology_sha256"])
        self.assertEqual(s1["channels"]["unit"]["validity"], "unavailable")
        self.assertIn(s1["channels"]["proc"]["validity"], ("last_observed_within_freshness_window", "last_observed_at"))
        self.assertNotEqual(s1["channels"]["proc"]["validity"], "current_under_event_coverage")
        o.close()

    def test_startup_uses_the_only_valid_order_and_persists_the_census(self):
        # the first live start (2026-09-13 21:42) crash-looped: device_census ran
        # before bus.open(). startup() is main()'s sequence and must not raise.
        self._mint()
        o = mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        with mock.patch.object(mp.UnitLoop, "start", lambda self_: None):
            o.startup()
        dev = [r for r in _rows(self.root / "dev" / "records.jsonl") if r.get("kind") == "dev.snapshot@1"]
        self.assertEqual(len(dev), 1)
        self.assertIsNotNone(o.bus.segment)
        src = (REPO / "core" / "body" / "shadow" / "machine_proprioception.py").read_text()
        self.assertIn("unit_loop = organ.startup()", src)
        o.close()

    def test_sigterm_is_an_intentional_disarm_not_an_interruption(self):
        import ast as _ast
        src = (REPO / "core" / "body" / "shadow" / "machine_proprioception.py").read_text()
        self.assertIn("signal.signal(signal.SIGTERM, _term)", src)
        main = next(n for n in _ast.walk(_ast.parse(src)) if isinstance(n, _ast.FunctionDef) and n.name == "main")
        self.assertTrue(any(isinstance(n, _ast.Try) for n in _ast.walk(main)), "close() runs in a finally")
        self.assertIn('organ.close()', src)

    def test_the_prepared_unit_file_is_shadow_and_not_installed(self):
        src = (REPO / "scripts" / "maez-body-shadow.template.service").read_text()
        self.assertIn("MAEZ_PROVENANCE_CLASS=shadow", src)
        # (installed-state assertions retired at activation, 2026-09-13)


if __name__ == "__main__":
    unittest.main()
