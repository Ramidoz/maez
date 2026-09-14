"""Canonical body-node genesis — prepared, not executed. Tested only in temp roots."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("body_genesis", REPO / "scripts" / "body_genesis.py")
bg = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(bg)


class GenesisIsPreparedNotRun(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="genesis-"))
        self.carrier, self.evidence = self.tmp / "config" / "body" / "node_id", self.tmp / "logs" / "body" / "genesis.jsonl"

    def test_the_canonical_carrier_does_not_exist_and_is_gitignored(self):
        self.assertFalse((REPO / "config" / "body" / "node_id").exists(), "the node must not be minted in this task")
        self.assertFalse((REPO / "logs" / "body").exists())
        self.assertIn("config/body/", (REPO / ".gitignore").read_text())

    def test_refuses_without_owner_authorization(self):
        with self.assertRaises(bg.GenesisRefused):
            bg.plan(carrier=self.carrier, evidence=self.evidence, owner_authorized=False, provenance_class="test")

    def test_a_plan_records_life_stage_separately_from_provenance(self):
        p = bg.plan(carrier=self.carrier, evidence=self.evidence, owner_authorized=True, provenance_class="test")
        node, boot, receipt = p["records"]
        self.assertEqual(node["kind"], "body.node@1"); self.assertEqual(boot["kind"], "body.node.boot@1")
        self.assertEqual(node["life_stage"], "pre_birth"); self.assertEqual(node["provenance_class"], "test")
        self.assertNotEqual(node["life_stage"], node["provenance_class"])
        self.assertEqual(len(node["body_node_id"]), 32)
        for transient in ("hostname", "machine_id"):
            self.assertNotEqual(node["body_node_id"], node["attributes_observed"][0][transient])
        self.assertEqual(boot["clock_domain"], f"mono:{node['body_node_id']}:{boot['boot_id']}")

    def test_execute_in_a_temp_root_writes_0600_and_refuses_a_second_mint(self):
        p = bg.plan(carrier=self.carrier, evidence=self.evidence, owner_authorized=True, provenance_class="test")
        bg.execute(p)
        self.assertEqual(oct(self.carrier.stat().st_mode & 0o777), "0o600")
        self.assertEqual(self.carrier.read_text().strip(), p["node_id"])
        kinds = [json.loads(l)["kind"] for l in self.evidence.read_text().splitlines()]
        self.assertEqual(kinds, ["body.node@1", "body.node.boot@1", "body.genesis_receipt@1"])
        with self.assertRaises(bg.GenesisRefused):
            bg.plan(carrier=self.carrier, evidence=self.evidence, owner_authorized=True, provenance_class="test")
        self.carrier.unlink()
        with self.assertRaises(bg.GenesisRefused):   # the evidence alone still refuses: clone protection
            bg.plan(carrier=self.carrier, evidence=self.evidence, owner_authorized=True, provenance_class="test")

    def test_dry_run_touches_nothing(self):
        out = subprocess.run([sys.executable, str(REPO / "scripts" / "body_genesis.py"), "--owner-authorized", "--dry-run",
                              "--carrier", str(self.carrier), "--evidence", str(self.evidence)],
                             capture_output=True, text=True, env={**os.environ, "PYTEST_CURRENT_TEST": "x"})
        self.assertEqual(json.loads(out.stdout)["status"], "dry_run", out.stderr)
        self.assertFalse(self.carrier.exists()); self.assertFalse(self.evidence.exists())

    def test_the_ceremony_never_names_the_creation_manifest(self):
        src = (REPO / "scripts" / "body_genesis.py").read_text()
        self.assertNotIn("creation_manifest", src)


if __name__ == "__main__":
    unittest.main()
