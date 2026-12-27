# Copyright (C) 2026 Rohit Ananthan
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Slice 4 — the V3 Now / shell: static wiring and posture checks.

V3 is an OBSERVER. It carries no mutation endpoint, invokes none of the V2
store's write methods, embeds only read-only V2 components, and its copy
uses the mechanical vocabulary (no awake/asleep/observing/healthy/...).
It is served only when MAEZ_COCKPIT_V3 is strictly on; `/cockpit` keeps
serving V2 regardless.
"""

import os
import re
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
V3 = ROOT / "web" / "cockpit" / "v3"
V2 = ROOT / "web" / "cockpit" / "v2"


def _v3_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(V3.glob("*")) if p.is_file()}


def _string_literals_and_text(src: str):
    """Sentences a reader sees: quoted literals longer than 12 chars and JSX text nodes."""
    out = []
    for m in re.finditer(r"(['\"`])((?:\\.|(?!\1).){13,}?)\1", src):
        out.append(m.group(2))
    for m in re.finditer(r">([^<>{}]{13,})<", src):
        out.append(m.group(1))
    return out


BANNED = re.compile(
    r"\b(awake|asleep|observing|thinking|watching|healthy|remembering|remembered|learned|believes|feels|"
    r"notable|shield up|pre-birth|unauthenticated)\b",
    re.IGNORECASE,
)

MUTATION_MARKERS = (
    "method: 'POST'", 'method: "POST"', "method:'POST'", "method: 'DELETE'",
    "/api/v1/cards/", "/api/v1/dreams/", "/api/v2/cockpit/flags/", "/api/v2/cockpit/restart",
    "/api/v2/cockpit/approvals/", "/api/v2/cockpit/connectors/", "/api/v1/cockpit/message",
    "/api/v1/workshop", "/self_dev/concern", "/api/v1/s7/", "navigator.credentials",
    "approveDream", "rejectDream", "confirmApproval", "confirmConnector", "approveCommand",
    "sendMessage", "pushUserTurn", "decideApproval",
)

WRITE_COMPONENTS = (
    "ApprovalsQueueSurface", "ConnectorsSurface", "CeremonySurface", "DreamsSurface",
    "SelfDevSurface", "WorkshopSurface", "ChatPane",
)


class V3BundleTests(unittest.TestCase):
    def setUp(self):
        self.files = _v3_sources()
        self.assertIn("index.html", self.files)
        self.combined = "\n".join(self.files.values())

    def test_no_cdn_and_vendor_served_under_v3_path(self):
        index = self.files["index.html"]
        self.assertNotIn("https://", index)
        for name in ("react.development.js", "react-dom.development.js", "babel.min.js"):
            self.assertIn(f"/cockpit/v3/vendor/{name}", index)
        # Reuses the V2 store and read-only components rather than forking them.
        self.assertIn("/cockpit/v3/lib/sim.jsx", index)
        self.assertIn("/cockpit/v3/lib/terminal-ui.jsx", index)

    def test_v3_carries_no_mutation_path(self):
        for marker in MUTATION_MARKERS:
            self.assertNotIn(marker, self.combined, marker)
        # One fetch call site, inside readJson; every readJson argument is a literal /api/v* path.
        fetch_sites = [m.start() for m in re.finditer(r"\bfetch\(", self.combined)]
        self.assertEqual(len(fetch_sites), 1, "V3 has exactly one fetch call site (readJson)")
        for m in re.finditer(r"readJson\(\s*([^)]*?)\s*[,)]", self.combined):
            arg = m.group(1).strip()
            if arg == "path":
                continue  # the helper's own parameter
            self.assertRegex(arg, r"^[`'\"]/api/v[123]/", arg)

    def test_standby_is_identified_before_classifying_the_reasoning_thread(self):
        rule = self.files["index.html"].split("function runningFacts(d)", 1)[1].split("function birthPhaseFact", 1)[0]
        self.assertIn("d.status === 'safe_standby'", rule)
        self.assertLess(rule.index("Safe standby"), rule.index("Stalled ("))

    def test_v3_uses_read_models(self):
        for endpoint in (
            "/api/v3/cockpit/life", "/api/v3/cockpit/turns", "/api/v3/cockpit/turn/",
            "/api/v1/daemon/state", "/api/v2/cockpit/state", "/api/v2/cockpit/approvals",
            "/api/v1/services", "/api/v1/rail/timeline",
        ):
            self.assertIn(endpoint, self.combined, endpoint)

    def test_only_read_only_v2_components_are_embedded(self):
        index = self.files["index.html"]
        m = re.search(r"const\s*\{([^}]*)\}\s*=\s*window\.TerminalUI", index)
        self.assertIsNotNone(m, "V3 destructures the V2 primitives it reuses")
        names = {n.strip() for n in m.group(1).replace("\n", " ").split(",") if n.strip()}
        for forbidden in WRITE_COMPONENTS:
            self.assertNotIn(forbidden, names, forbidden)
        for comp in WRITE_COMPONENTS:
            self.assertNotIn(f"<{comp}", self.combined, comp)

    def test_copy_uses_mechanical_vocabulary(self):
        offenders = []
        for name, src in self.files.items():
            for sentence in _string_literals_and_text(src):
                hit = BANNED.search(sentence)
                if hit:
                    offenders.append((name, hit.group(0), sentence[:80]))
        self.assertEqual(offenders, [])

    def test_standing_marks_legend_and_birth_phase_source(self):
        self.assertIn("Witnessed", self.combined)
        self.assertIn("Derived", self.combined)
        self.assertIn("no events recorded in the checked sources", self.combined)
        # birth phase only from the authoritative condition; never composed
        self.assertIn("'birth_phase'", self.combined)
        self.assertIn("server-reported", self.combined)
        self.assertIn("requested", self.combined)
        self.assertIn("verified weights", self.combined)

    def test_joined_receipts_render_their_own_standing_never_default_witnessed(self):
        index = self.files["index.html"]
        self.assertIn("m.recognition.map((r, i) => <Fact key={i} s={r.standing}", index)
        self.assertIn("m.delivery.map((r, i) => <Fact key={i} s={r.standing}", index)
        self.assertIn("m.join_state === 'ambiguous'", index)

    def test_actions_and_approvals_are_read_only(self):
        self.assertIn("read-only", self.combined)
        self.assertIn("C2", self.combined)  # names the pending authority audit
        self.assertNotIn('variant="primary"', self.files["index.html"].split("function ActionsReadOnly")[1].split("function ")[0]
                         if "function ActionsReadOnly" in self.files["index.html"] else "")

    def test_local_storage_holds_only_ui_preferences(self):
        lines = [ln.strip() for ln in self.combined.splitlines() if "localStorage" in ln]
        self.assertTrue(lines)
        joined = "\n".join(lines)
        self.assertIn("maez.cockpit.v3.lastLooked", joined)
        forbidden = re.compile(r"localStorage\.[gs]etItem\([^)]*(?:MAEZ_|flag|organ|memory|receipt|truth)", re.IGNORECASE)
        self.assertIsNone(forbidden.search(joined))


class V3RoutingTests(unittest.TestCase):
    def _client(self):
        os.environ.setdefault("MAEZ_IPHONE_INGEST_TOKEN", "dummy-test")
        os.environ.setdefault("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
        import skills.web_interface as wi

        wi.app.config["TESTING"] = True
        return wi, wi.app.test_client()

    def test_v3_is_unrouted_when_flag_off(self):
        wi, client = self._client()
        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": ""}, clear=False):
            for path in ("/cockpit/v3/", "/cockpit/v3/index.html", "/cockpit/v3/vendor/react.development.js", "/cockpit/v3/lib/sim.jsx"):
                r = client.get(path)
                self.assertEqual(r.status_code, 404, path)
                r.close()

    def test_v3_served_when_flag_on_and_root_stays_v2(self):
        wi, client = self._client()
        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": "1", "MAEZ_COCKPIT_V2": "1"}, clear=False):
            idx = client.get("/cockpit/v3/")
            vendor = client.get("/cockpit/v3/vendor/react.development.js")
            lib = client.get("/cockpit/v3/lib/sim.jsx")
            root = client.get("/cockpit")
        self.assertEqual(idx.status_code, 200)
        self.assertEqual(idx.data, (V3 / "index.html").read_bytes())
        self.assertEqual(vendor.status_code, 200)
        self.assertEqual(vendor.data, (V2 / "vendor" / "react.development.js").read_bytes())
        self.assertEqual(lib.status_code, 200)
        self.assertEqual(lib.data, (V2 / "sim.jsx").read_bytes())
        self.assertEqual(lib.mimetype, "application/javascript")
        self.assertEqual(root.status_code, 200)
        self.assertEqual(root.data, (V2 / "index.html").read_bytes(), "/cockpit root is untouched by V3")
        for r in (idx, vendor, lib, root):
            r.close()

    def test_v3_lib_only_exposes_the_two_v2_bundles(self):
        wi, client = self._client()
        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": "1"}, clear=False):
            r = client.get("/cockpit/v3/lib/index.html")
        self.assertEqual(r.status_code, 404)
        r.close()


if __name__ == "__main__":
    unittest.main()
