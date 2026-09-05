# Copyright (C) 2026 Rohit Ananthan
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Body v1 — contract, adapters, simulator, owner-facing read model.

Machinery only (identity, connection, probe-verified capabilities, sensors,
proprioception, actions with authority, availability, quarantine,
attestation). No field says what a body is FOR. `wired_locally` never
implies `remote_reachable`; a local probe cannot set it. Every
physical_actuation capability carries live_path=False. Nothing here admits
a body to live cognition. Temp trees and injected probes only.
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

T0 = datetime(2026, 9, 5, 18, 0, 0, tzinfo=timezone.utc)


class ContractValidationTests(unittest.TestCase):
    def _minimal(self, **over):
        from core.body.contract import telemetry_handle

        m = {
            "schema_version": "body.v1",
            "identity": {"body_id": "x_body", "telemetry_handle": telemetry_handle("x_body"), "instance_id": "i1",
                         "adapter": "tests.fake", "adapter_kind": "simulator"},
            "connection": {"state": "simulator", "transport": "in_process", "auth": "none", "last_seen_at": None,
                           "last_seen_age_s": None, "sequence_last": None, "replay_protection": False},
            "capabilities": [], "sensors": [], "proprioception": {"observed_at": None, "facts": {}, "services": []},
            "actions": [], "results": {"sink": None, "fields": []},
            "availability": {"state": "connected", "since": None, "reason": None},
            "quarantine": {"consent_state": "simulated", "auditable_by": "owner", "dyadic_only": True,
                           "pause_path": "drop the adapter", "rollback_path": "drop the adapter", "enabled_until": None},
            "provenance": {"manifest_built_by": "tests.fake", "built_at": T0.isoformat(), "sources": [], "attestation": "simulated"},
            "notes": [],
        }
        m.update(over)
        return m

    def test_minimal_manifest_validates(self):
        from core.body.contract import validate_manifest

        self.assertEqual(validate_manifest(self._minimal()), [])

    def test_physical_actuation_must_not_have_a_live_path(self):
        from core.body.contract import validate_manifest

        cap = {"capability_id": "move_head", "class": "effector", "effect_class": "physical_actuation",
               "wired_locally": True, "probed_at": None, "probe": "simulator",
               "remote_reachable": {"state": "unknown", "witnessed_at": None, "witness": None},
               "authority": {"lane": 3, "s7_required": True, "approval_card": True, "ceremony": None},
               "returns": "", "constraints": "", "direction_enabled": False, "live_path": True}
        errors = validate_manifest(self._minimal(capabilities=[cap]))
        self.assertTrue(any("live_path" in e and "physical_actuation" in e for e in errors), errors)
        act = {"action_id": "move_head", "lane": 3, "requires": "approval card + S7 grant", "s7": True, "live_path": True, "simulated": True, "effect_class": "physical_actuation"}
        errors = validate_manifest(self._minimal(actions=[act]))
        self.assertTrue(any("live_path" in e for e in errors), errors)

    def test_semantic_fields_are_forbidden_anywhere(self):
        from core.body.contract import validate_manifest

        m = self._minimal()
        m["identity"]["description"] = "a bedside body"
        errors = validate_manifest(m)
        self.assertTrue(any("description" in e for e in errors), errors)
        m = self._minimal(notes=[{"purpose": "companionship"}])
        self.assertTrue(any("purpose" in e for e in validate_manifest(m)))

    def test_remote_reachability_witnessed_requires_a_dated_witness(self):
        from core.body.contract import validate_manifest

        cap = {"capability_id": "fetch_url", "class": "sensor", "effect_class": "read", "wired_locally": True,
               "probed_at": T0.isoformat(), "probe": "engine_probe",
               "remote_reachable": {"state": "witnessed", "witnessed_at": None, "witness": None},
               "authority": {"lane": 0, "s7_required": False, "approval_card": False, "ceremony": None},
               "returns": "", "constraints": "", "direction_enabled": True, "live_path": True}
        errors = validate_manifest(self._minimal(capabilities=[cap]))
        self.assertTrue(any("witnessed_at" in e for e in errors), errors)

    def test_attestation_vocabulary_and_no_trust_field(self):
        from core.body.contract import ATTESTATIONS, validate_manifest

        self.assertIn("host_verified", ATTESTATIONS)
        self.assertIn("simulated", ATTESTATIONS)
        self.assertIn("code_read", ATTESTATIONS)
        m = self._minimal()
        m["provenance"]["attestation"] = "trusted"
        self.assertTrue(any("attestation" in e for e in validate_manifest(m)))
        m = self._minimal()
        m["provenance"]["trust"] = "host_verified"
        self.assertTrue(any("trust" in e for e in validate_manifest(m)), "trust is not a contract field")

    def test_telemetry_handle_is_content_free_and_deterministic(self):
        from core.body.contract import telemetry_handle

        h = telemetry_handle("linux_host")
        self.assertEqual(h, telemetry_handle("linux_host"))
        self.assertEqual(len(h), 64)
        self.assertNotIn("linux_host", h)


class RemoteReachabilityRuleTests(unittest.TestCase):
    def test_only_a_real_dated_exchange_witnesses(self):
        from core.body.contract import remote_reachability_from_exchanges

        rows = [
            {"ts": (T0 - timedelta(hours=1)).isoformat(), "status_code": 200, "decision": "allow", "caller": "test.preflight", "fetch_type": "web_search"},
            {"ts": (T0 - timedelta(minutes=30)).isoformat(), "status_code": None, "decision": "block", "caller": "skills.web_search.search.searxng", "fetch_type": "web_search"},
            {"ts": (T0 - timedelta(minutes=10)).isoformat(), "status_code": 200, "decision": "allow", "caller": "skills.web_search.search.searxng", "fetch_type": "web_search"},
        ]
        r = remote_reachability_from_exchanges(rows, fetch_type="web_search", now=T0)
        self.assertEqual(r["state"], "witnessed")
        self.assertEqual(r["witnessed_at"], (T0 - timedelta(minutes=10)).isoformat())
        self.assertIn("status_code=200", r["witness"])

    def test_failures_only_is_failed_and_nothing_is_unknown(self):
        from core.body.contract import remote_reachability_from_exchanges

        failed = [{"ts": T0.isoformat(), "status_code": None, "decision": "block", "caller": "skills.web_search.search.searxng", "fetch_type": "fetch_url"}]
        self.assertEqual(remote_reachability_from_exchanges(failed, fetch_type="fetch_url", now=T0)["state"], "failed")
        self.assertEqual(remote_reachability_from_exchanges([], fetch_type="fetch_url", now=T0)["state"], "unknown")
        only_tests = [{"ts": T0.isoformat(), "status_code": 200, "decision": "allow", "caller": "test.dns", "fetch_type": "fetch_url"}]
        self.assertEqual(remote_reachability_from_exchanges(only_tests, fetch_type="fetch_url", now=T0)["state"], "unknown")


class SimulatorAdapterTests(unittest.TestCase):
    def test_simulator_manifest_validates_and_never_has_a_live_path(self):
        from core.body.adapters.simulator import SimulatorAdapter
        from core.body.contract import validate_manifest

        sim = SimulatorAdapter.reachy_mini(now=lambda: T0)
        m = sim.manifest()
        self.assertEqual(validate_manifest(m), [])
        self.assertEqual(m["identity"]["adapter_kind"], "simulator")
        self.assertEqual(m["connection"]["state"], "simulator")
        self.assertEqual(m["provenance"]["attestation"], "simulated")
        self.assertTrue(m["actions"])
        self.assertTrue(all(a["live_path"] is False and a["simulated"] is True for a in m["actions"]))
        self.assertTrue(all(c["live_path"] is False for c in m["capabilities"] if c["effect_class"] == "physical_actuation"))
        self.assertTrue(all(c["remote_reachable"]["state"] == "unknown" for c in m["capabilities"]))

    def test_simulator_events_carry_the_envelope_and_rehearsal_does_not_execute(self):
        from core.body.adapters.simulator import SimulatorAdapter
        from core.body.contract import ENVELOPE_FIELDS, validate_event

        sim = SimulatorAdapter.microduck(now=lambda: T0)
        events = sim.events(since_sequence=0)
        self.assertTrue(events)
        for e in events:
            self.assertEqual(validate_event(e), [], e)
            for f in ENVELOPE_FIELDS:
                self.assertIn(f, e)
        self.assertEqual([e["sequence"] for e in events], sorted(e["sequence"] for e in events))
        r = sim.rehearse("quack", {"volume": 1})
        self.assertTrue(r["simulated"])
        self.assertFalse(r["execution_started"])
        self.assertFalse(r["execution_completed"])
        self.assertEqual(r["result_status"], "simulated")
        self.assertEqual(r["authority_decision"], "not_requested_simulation")
        self.assertIsNone(r["nomination_pass_id"])


class LinuxHostAdapterTests(unittest.TestCase):
    def _fakes(self, root: Path, *, with_db: bool):
        services = {
            "schema_version": "maez_runtime_services.v0", "overall": "healthy", "generated_at": T0.timestamp(),
            "services": {
                "primary_brain": {"configured": True, "status": "healthy", "port": {"port": 8080, "reachable": True},
                                  "unit": {"name": "llama-server.service", "active_state": "active"}, "contract": {"kind": "served_model_alias", "alias": "qwen38-27b", "ok": True}},
                "vision_body": {"configured": False, "status": "asleep", "port": {"port": 8082, "reachable": False}, "unit": {"name": "x", "active_state": "inactive"}, "contract": None},
                "overclaim_judge": {"configured": True, "status": "degraded", "port": {"port": 8081, "reachable": False}, "unit": None, "contract": None},
            },
        }
        caps = {"binaries": {"fd": False, "apt": True}, "env": {}, "services": {"brain_8080": True}, "desktop_session_reachable": False, "sudo_passwordless": False, "probed_at": T0.timestamp()}
        presence = {"instance_id": "9c1d", "started_at": (T0 - timedelta(hours=6)).isoformat(), "last_seen_alive": (T0 - timedelta(seconds=20)).isoformat(), "owner_pid": 4242}
        db = root / "memory" / "proprioception.db"
        if with_db:
            from core.body.proprioception import ProprioceptionStore

            store = ProprioceptionStore(db)
            store.record(ts=(T0 - timedelta(seconds=30)).timestamp(), cpu_pct=8.7, ram_pct=43.4, gpu_pct=23.0, gpu_temp_c=38.0)
        diag = root / "logs" / "external_fetch_diagnostics.jsonl"
        diag.parent.mkdir(parents=True, exist_ok=True)
        diag.write_text(json.dumps({"ts": (T0 - timedelta(minutes=5)).isoformat(), "status_code": 200, "decision": "allow",
                                    "caller": "skills.web_search.search.searxng", "fetch_type": "web_search"}) + "\n", encoding="utf-8")
        return dict(
            runtime_services=lambda: services,
            body_caps=lambda: caps,
            runtime_state=lambda: presence,
            proprioception_db=db,
            fetch_diag_path=diag,
            capability_probe=lambda cid: cid == "web_search",
            action_tiers={"web_search": 0, "run_shell": 2, "system_reboot": 3},
            subscribed_body_sink=root / "logs" / "subscribed_body.jsonl",
            camera_nerve_sink=root / "logs" / "camera_nerve.jsonl",
            now=lambda: T0,
        )

    def test_host_manifest_is_composed_from_injected_reads_only(self):
        from core.body.adapters.linux_host import LinuxHostAdapter
        from core.body.contract import validate_manifest

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            adapter = LinuxHostAdapter(**self._fakes(root, with_db=True))
            m = adapter.manifest()
            self.assertEqual(validate_manifest(m), [])
            self.assertFalse((root / "logs" / "subscribed_body.jsonl").exists(), "adapter must not create sinks")

        self.assertEqual(m["identity"]["body_id"], "linux_host")
        self.assertEqual(m["identity"]["adapter_kind"], "host")
        self.assertEqual(m["connection"]["state"], "connected")
        self.assertEqual(m["connection"]["transport"], "in_process")
        self.assertEqual(m["connection"]["last_seen_age_s"], 20)
        self.assertEqual(m["provenance"]["attestation"], "host_verified")

        caps = {c["capability_id"]: c for c in m["capabilities"]}
        self.assertTrue(caps["web_search"]["wired_locally"])
        self.assertFalse(caps["fetch_url"]["wired_locally"])
        self.assertEqual(caps["web_search"]["remote_reachable"]["state"], "witnessed")
        self.assertEqual(caps["fetch_url"]["remote_reachable"]["state"], "unknown")
        self.assertEqual(caps["web_search"]["authority"]["lane"], 0)

        svc = {s["name"]: s for s in m["proprioception"]["services"]}
        self.assertEqual(svc["primary_brain"]["state"], "service_responsive")
        self.assertEqual(svc["vision_body"]["state"], "not_configured")
        self.assertEqual(svc["overclaim_judge"]["state"], "service_unresponsive")
        self.assertEqual(svc["primary_brain"]["server_reported_alias"], "qwen38-27b")
        self.assertNotIn("healthy", json.dumps(m["proprioception"]))
        self.assertEqual(m["proprioception"]["facts"]["cpu_pct"], 8.7)
        self.assertEqual(m["proprioception"]["facts"]["gpu_temp_c"], 38.0)

        actions = {a["action_id"]: a for a in m["actions"]}
        self.assertEqual(actions["system_reboot"]["lane"], 3)
        self.assertTrue(actions["system_reboot"]["s7"])
        self.assertTrue(actions["run_shell"]["live_path"])
        self.assertFalse(actions["run_shell"]["simulated"])
        sensors = {s["sensor_id"]: s for s in m["sensors"]}
        self.assertEqual(sensors["subscribed_body"]["state"], "unknown")
        self.assertIsNone(sensors["subscribed_body"]["sink"])

    def test_absent_proprioception_db_is_unknown_not_created(self):
        from core.body.adapters.linux_host import LinuxHostAdapter

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            adapter = LinuxHostAdapter(**self._fakes(root, with_db=False))
            m = adapter.manifest()
            self.assertFalse((root / "memory" / "proprioception.db").exists())

        self.assertIsNone(m["proprioception"]["observed_at"])
        self.assertEqual(m["proprioception"]["facts"], {})
        self.assertIn("proprioception.db: absent", " ".join(m["notes"]))


class StagedAdapterTests(unittest.TestCase):
    def test_jetson_and_presto_are_staged_from_code_facts(self):
        from core.body.adapters.staged import StagedAdapter
        from core.body.contract import validate_manifest

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            j = StagedAdapter.jetson(env_file=root / "model.env", now=lambda: T0).manifest()
            p = StagedAdapter.presto(device_manifest=root / "missing.json", now=lambda: T0).manifest()

        self.assertEqual(validate_manifest(j), [])
        self.assertEqual(validate_manifest(p), [])
        self.assertEqual(j["identity"]["adapter_kind"], "edge_device")
        self.assertEqual(j["connection"]["state"], "staged")
        self.assertEqual(j["connection"]["auth"], "device_token")
        self.assertEqual(j["provenance"]["attestation"], "code_read")
        self.assertEqual({s["sensor_id"] for s in j["sensors"]}, {"owner_present", "face_facts"})
        self.assertTrue(all(s["state"] == "unknown" for s in j["sensors"]))
        self.assertEqual(j["actions"], [])
        self.assertEqual(p["connection"]["transport"], "lan_plain")
        self.assertEqual(p["connection"]["state"], "unknown")
        self.assertEqual(p["actions"], [])
        self.assertTrue(any("device_manifest" in n for n in p["notes"]))


class BodiesReadModelTests(unittest.TestCase):
    def test_read_model_lists_every_adapter_and_survives_a_failing_one(self):
        from core.cockpit.bodies import build_bodies

        class Boom:
            body_id = "boom"

            def manifest(self):
                raise RuntimeError("adapter exploded")

        from core.body.adapters.simulator import SimulatorAdapter

        out = build_bodies(adapters=[SimulatorAdapter.reachy_mini(now=lambda: T0), Boom()], now=lambda: T0)
        self.assertEqual(out["kind"], "cockpit_v3_bodies")
        by = {b["identity"]["body_id"]: b for b in out["bodies"]}
        self.assertIn("reachy_mini_sim", by)
        self.assertEqual(by["reachy_mini_sim"]["validation_errors"], [])
        self.assertIn("boom", by)
        self.assertEqual(by["boom"]["connection"]["state"], "unknown")
        self.assertIn("RuntimeError", by["boom"]["adapter_error"])
        self.assertIn("witnessed", out["standing_legend"])
        self.assertNotIn("trust", json.dumps(out))

    def test_default_adapters_cover_the_five_bodies(self):
        from core.cockpit import bodies as b

        ids = [a.body_id for a in b.default_adapters()]
        self.assertEqual(ids, ["linux_host", "jetson_presence", "presto", "reachy_mini_sim", "microduck_sim"])


class RouteTests(unittest.TestCase):
    def test_bodies_route_flag_and_owner_gated(self):
        os.environ.setdefault("MAEZ_IPHONE_INGEST_TOKEN", "dummy-test")
        os.environ.setdefault("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
        import skills.web_interface as wi
        import core.cockpit.bodies as bodies_mod

        wi.app.config["TESTING"] = True
        client = wi.app.test_client()
        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": ""}, clear=False):
            off = client.get("/api/v3/cockpit/bodies")
        self.assertEqual(off.status_code, 404)
        off.close()
        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": "1"}, clear=False), \
            mock.patch.object(wi, "_owner_private_auth_ok", return_value=True), \
            mock.patch.object(bodies_mod, "build_bodies", return_value={"kind": "cockpit_v3_bodies", "bodies": []}):
            on = client.get("/api/v3/cockpit/bodies")
        self.assertEqual(on.status_code, 200)
        self.assertEqual(on.get_json()["kind"], "cockpit_v3_bodies")
        on.close()

    def test_v3_shell_reads_the_bodies_model(self):
        index = (Path(__file__).resolve().parents[1] / "web" / "cockpit" / "v3" / "index.html").read_text(encoding="utf-8")
        self.assertIn("/api/v3/cockpit/bodies", index)
        self.assertIn("attestation", index)
        self.assertNotIn("provenance.trust", index)


if __name__ == "__main__":
    unittest.main()
