"""Unit sense for Shadow Slice 1 — qualified against the REAL user manager.

Runs only where dbus-fast is importable (the qualification venv); skipped
elsewhere. Fixtures: a research-named transient unit and a client-side
disconnect as the transport-loss fixture. Canonical units are never touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

try:
    import dbus_fast  # noqa: F401
    HAVE_DBUS = True
except ImportError:
    HAVE_DBUS = False

from core.body.shadow import machine_proprioception as mp  # noqa: E402

PREFIX = "maez-research-shadowunit-"


def _rows(p: Path):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.is_file() else []


@unittest.skipUnless(HAVE_DBUS, "dbus-fast not importable in this interpreter")
class UnitSenseLive(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="shadow-unit-"))
        self.root, self.carrier = self.tmp / "logs" / "body", self.tmp / "config" / "body" / "node_id"
        self.carrier.parent.mkdir(parents=True); self.carrier.write_text("n" * 32 + "\n")
        self._env = mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "shadow", "MAEZ_BODY_EVIDENCE_ROOT": str(self.root)})
        self._env.start()
        self.organ = mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        self.organ.bus.open()

    def tearDown(self):
        self._env.stop()

    def _unit_rows(self):
        return _rows(self.root / "unit" / "records.jsonl")

    def _wait(self, loop, event, timeout=15.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if event in loop.events:
                return True
            time.sleep(0.05)
        return False

    def test_initial_snapshot_native_signals_and_intentional_shutdown(self):
        loop = mp.UnitLoop(self.organ); loop.start()
        self.assertTrue(self._wait(loop, "snapshot"), loop.events)
        unit = f"{PREFIX}{uuid.uuid4().hex[:8]}"
        run = subprocess.run(["systemd-run", "--user", "--unit", unit, "--quiet", "/bin/sleep", "10"], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        time.sleep(0.8)
        subprocess.run(["systemctl", "--user", "stop", f"{unit}.service"], capture_output=True)
        time.sleep(0.8)
        self.assertTrue(self._wait(loop, "signal"), loop.events)
        loop.stop_and_join()
        rows = self._unit_rows()
        snaps = [r for r in rows if r.get("kind") == "unit.snapshot@1"]
        sigs = [r for r in rows if r.get("kind") == "unit.signal@1"]
        self.assertGreaterEqual(len(snaps), 1); self.assertGreater(snaps[0]["payload"]["count"], 0)
        self.assertTrue(any(unit in json.dumps(s["payload"]) for s in sigs), "native signals for the research unit were received")
        self.assertTrue(all(s["provenance_class"] == "shadow" and s["evidence_kind"] == "native_event" for s in sigs))
        self.assertTrue(any(r.get("close_reason") == "intentional_disarm" for r in rows))
        self.assertEqual([r for r in rows if r.get("kind") == "sensor.gap@1"], [], "an intentional close manufactures no gap")
        self.assertEqual(loop.events[-1], "disarmed")
        self.assertEqual(subprocess.run(["systemctl", "--user", "list-units", "--all", "--no-legend", f"{PREFIX}*"],
                                        capture_output=True, text=True).stdout.strip(), "", "research unit cleaned")

    def test_transport_loss_then_reconnect_opens_a_gap_and_takes_a_fresh_snapshot(self):
        loop = mp.UnitLoop(self.organ, backoff_max_s=1.0); loop.start()
        self.assertTrue(self._wait(loop, "snapshot"), loop.events)
        # transport-loss fixture: the client's own bus connection is torn down; the
        # loop must observe `bus.connected == False`, not be told
        sense_bus = None
        for _ in range(100):
            frame = sys._current_frames().get(loop.ident)
            time.sleep(0.02)
        # reach the live MessageBus through the organ's recorded segment identity
        import gc
        from core.body.senses import unit_sense as us
        senses = [o for o in gc.get_objects() if isinstance(o, us.UnitSense) and o.bus is not None and o.bus.connected]
        self.assertTrue(senses, "a connected UnitSense exists")
        senses[-1].bus.disconnect()
        self.assertTrue(self._wait(loop, "transport_lost"), loop.events)
        self.assertTrue(self._wait(loop, "reconnected", timeout=20), loop.events)
        self.assertTrue(self._wait(loop, "snapshot", timeout=20))
        loop.stop_and_join()
        rows = self._unit_rows()
        self.assertTrue(any(r.get("close_reason") == "transport_lost" for r in rows))
        gaps = [r for r in rows if r.get("kind") == "sensor.gap@1"]
        self.assertEqual(len(gaps), 1); self.assertEqual(gaps[0]["coverage"]["events_during_gap"], "UNKNOWN")
        snaps = [r for r in rows if r.get("kind") == "unit.snapshot@1"]
        self.assertGreaterEqual(len(snaps), 2, "a fresh snapshot after reconnect")
        self.assertNotEqual(snaps[0]["segment_id"], snaps[-1]["segment_id"])

    def test_manager_absent_at_start_is_unavailable_not_a_gap(self):
        with mock.patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent/maez-no-bus"}):
            loop = mp.UnitLoop(self.organ, backoff_max_s=0.2); loop.start()
            self.assertTrue(self._wait(loop, "source_unavailable"), loop.events)
            time.sleep(0.6)
            loop.stop_and_join()
        rows = self._unit_rows()
        self.assertEqual(rows[0]["reason"], "not_started_due_to_source_unavailable"); self.assertFalse(rows[0]["is_gap"])
        self.assertEqual([r for r in rows if r.get("record_kind") == "sensor_segment"], [], "no segment was ever established")
        self.assertEqual([r for r in rows if r.get("kind") == "sensor.gap@1"], [])

    def test_backend_unavailable_is_typed_and_not_blamed_on_the_source(self):
        with mock.patch.dict(sys.modules, {"core.body.senses.unit_sense": None}):
            loop = mp.UnitLoop(self.organ); loop.start(); loop.join(5)
        rows = self._unit_rows()
        self.assertEqual(rows[0]["reason"], "not_started_due_to_backend_unavailable")
        self.assertIn("nothing is claimed about the source", rows[0]["note"])


if __name__ == "__main__":
    unittest.main()
