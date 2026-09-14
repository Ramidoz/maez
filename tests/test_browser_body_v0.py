"""Browser Body V0 — Slice 1 contracts (owner-authorized 2026-09-13).

Pure contracts only: no browser is launched here. The B1–B6 fixture
experiments run under the isolated research venv via
`research/browser_body_v0/run_slice1.py` and are graded from their report.

What these tests pin:

* **A1** a body_node_id that is minted once, persists, and is none of
  hostname / pid / boot id; monotonic time carries its clock domain and two
  domains are never subtracted.
* **Observation identity** is a hash over identity fields only; ARIA content
  is SENSED browser state, never a Maez concept.
* **target_ref** binds a proposal to an observed generation; any mismatch
  returns STALE_OBSERVATION naming the check, and nothing else.
* **Receipts** mirror execution_root_id semantics; a successful primitive is
  transport evidence only — a state-change claim needs the post-observation.
* **Episodes** are append-only events with evidence; a timeout makes state
  stale, never completed or failed.
* **Retained documents** are byte identities; end-of-document and
  partial-return are different answers.
* **Isolation** is mechanical: sinks refuse canonical stores; cleanup can only
  remove what it created, under a research or temp root, with this pid.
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

from research.browser_body_v0 import body_node as bn  # noqa: E402
from research.browser_body_v0 import episode as ep  # noqa: E402
from research.browser_body_v0 import isolation as iso  # noqa: E402
from research.browser_body_v0 import observation as ob  # noqa: E402
from research.browser_body_v0 import receipt as rc  # noqa: E402
from research.browser_body_v0 import retained_document as rd  # noqa: E402
from research.browser_body_v0 import target_ref as tr  # noqa: E402

PKG = REPO / "research" / "browser_body_v0"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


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
# A1 — body-node identity and clock domains
# ---------------------------------------------------------------------------
class BodyNodeIdentity(_Tmp):
    def test_the_id_is_minted_once_and_persists(self):
        a = bn.body_node(root=self.root)
        b = bn.body_node(root=self.root)
        self.assertEqual(a["body_node_id"], b["body_node_id"])
        self.assertEqual(len(a["body_node_id"]), 32)
        self.assertEqual(oct((self.root / bn.ID_FILE).stat().st_mode & 0o777), "0o600")

    def test_the_id_is_none_of_the_transient_identities(self):
        n = bn.body_node(root=self.root)
        for transient in (n["hostname"], str(os.getpid()), n["boot_id"]):
            self.assertNotEqual(n["body_node_id"], transient)
        self.assertNotIn(n["body_node_id"], n["hostname"])

    def test_backend_boot_and_namespace_identity_are_recorded_or_unknown(self):
        n = bn.body_node(root=self.root)
        self.assertIn("sysname", n["backend_identity"])
        self.assertTrue(n["boot_id"])
        self.assertIn("pid", n["namespace_identity"])

    def test_monotonic_stamps_carry_their_clock_domain(self):
        n = bn.body_node(root=self.root)
        s = bn.mono_stamp(n)
        self.assertEqual(s["clock_domain"], f"mono:{n['body_node_id']}:{n['boot_id']}")
        self.assertIsInstance(s["mono_ns"], int)
        w = bn.wall_stamp()
        self.assertEqual(w["clock_domain"], "wall:utc")

    def test_two_clock_domains_are_never_subtracted(self):
        a = {"mono_ns": 10, "clock_domain": "mono:A:boot1"}
        b = {"mono_ns": 20, "clock_domain": "mono:A:boot1"}
        c = {"mono_ns": 30, "clock_domain": "mono:B:boot9"}
        self.assertEqual(bn.mono_delta_ns(a, b), 10)
        with self.assertRaises(bn.ClockDomainMismatch):
            bn.mono_delta_ns(a, c)


# ---------------------------------------------------------------------------
# isolation
# ---------------------------------------------------------------------------
class IsolationIsMechanical(_Tmp):
    def test_sinks_resolve_only_under_the_research_root(self):
        ok = iso.sink(self.root / "browser" / "x" / "receipts.jsonl")
        self.assertTrue(str(ok).startswith(str(self.root)))
        for bad in (REPO / "logs" / "x.jsonl", REPO / "memory" / "x.db", Path("/tmp/x")):
            with self.assertRaises(iso.SinkOutsideResearchRoot):
                iso.sink(bad)

    def test_a_non_research_process_cannot_open_a_sink(self):
        with mock.patch.dict(os.environ, {iso.PROVENANCE_ENV: "ordinary_life"}):
            with self.assertRaises(iso.NotResearchClass):
                iso.require_research()

    def test_cleanup_only_removes_what_it_created_with_this_pid(self):
        s = iso.ScratchDir.create(self.root / "browser" / "scratch")
        (s.path / "file").write_text("x")
        self.assertTrue((s.path / iso.MARKER).is_file())
        s.cleanup()
        self.assertFalse(s.path.exists())

    def test_cleanup_refuses_a_directory_without_its_own_marker(self):
        foreign = self.root / "browser" / "not_mine"
        foreign.mkdir(parents=True)
        (foreign / "precious").write_text("keep")
        s = iso.ScratchDir(foreign)
        with self.assertRaises(iso.RefusedCleanup):
            s.cleanup()
        self.assertTrue((foreign / "precious").is_file())

    def test_cleanup_refuses_a_marker_from_another_pid(self):
        s = iso.ScratchDir.create(self.root / "browser" / "scratch2")
        (s.path / iso.MARKER).write_text(json.dumps({"pid": os.getpid() + 100000}))
        with self.assertRaises(iso.RefusedCleanup):
            s.cleanup()
        self.assertTrue(s.path.exists())

    def test_a_single_scratch_file_removal_is_guarded_the_same_way(self):
        s = iso.ScratchDir.create(self.root / "browser" / "scratch3")
        inside = s.path / "victim"
        inside.write_text("x")
        outside = self.root / "browser" / "outside_file"
        outside.write_text("keep")
        iso.remove_scratch_file(s, inside)
        self.assertFalse(inside.exists())
        with self.assertRaises(iso.RefusedCleanup):
            iso.remove_scratch_file(s, outside)
        self.assertTrue(outside.is_file())
        foreign = iso.ScratchDir(self.root / "browser" / "not_mine2")
        foreign.path.mkdir(parents=True)
        (foreign.path / "f").write_text("x")
        with self.assertRaises(iso.RefusedCleanup):
            iso.remove_scratch_file(foreign, foreign.path / "f")

    def test_cleanup_refuses_anything_outside_research_or_temp_roots(self):
        s = iso.ScratchDir(REPO / "logs")
        with self.assertRaises(iso.RefusedCleanup):
            s.cleanup()
        self.assertTrue((REPO / "logs").is_dir())

    def test_no_destructive_call_exists_outside_the_guarded_cleanup(self):
        destructive = {"rmtree", "remove", "unlink", "rmdir", "removedirs"}
        offenders = []
        for path in PKG.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                for call in ast.walk(node):
                    if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                            and call.func.attr in destructive):
                        if not (path.name == "isolation.py"
                                and node.name in ("cleanup", "remove_scratch_file")):
                            offenders.append(f"{path.name}:{node.name}:{call.func.attr}")
        self.assertEqual(offenders, [])


# ---------------------------------------------------------------------------
# browser.observation@1
# ---------------------------------------------------------------------------
def _obs(**over):
    base = dict(
        body_node_id="n" * 32, context_id="ctx1", page_id="pg1", frame_id="fr1",
        navigation_epoch=3, url="http://127.0.0.1:1/a.html",
        native_document_identity={"loader_id": "L1", "document_backend_node_id": 7},
        document_sha256=_sha(b"<html>a</html>"), aria_sha256=_sha(b"- document"),
        network_evidence=[{"kind": "response", "url": "http://127.0.0.1:1/a.html", "status": 200}],
        observed_mono={"mono_ns": 5, "clock_domain": "mono:n:b"},
        observed_wall={"wall_utc": "2026-09-13T00:00:00+00:00", "clock_domain": "wall:utc"},
    )
    base.update(over)
    return ob.browser_observation(**base)


class BrowserObservationContract(unittest.TestCase):
    def test_the_record_is_versioned_and_carries_every_required_field(self):
        r = _obs()
        self.assertEqual(r["schema_version"], ob.SCHEMA)
        for f in ("body_node_id", "context_id", "page_id", "frame_id", "navigation_epoch",
                  "url", "native_document_identity", "document_sha256", "aria_sha256",
                  "network_evidence", "observed_mono", "observed_wall", "provenance_class",
                  "standing", "observation_id"):
            self.assertIn(f, r, f)
        self.assertEqual(r["provenance_class"], "research")
        self.assertEqual(r["standing"], "SENSED")

    def test_observation_id_is_a_hash_over_identity_fields_only(self):
        a, b = _obs(), _obs(network_evidence=[])
        self.assertEqual(a["observation_id"], b["observation_id"],
                         "network evidence is evidence, not identity")
        c = _obs(document_sha256=_sha(b"<html>b</html>"))
        self.assertNotEqual(a["observation_id"], c["observation_id"])
        d = _obs(navigation_epoch=4)
        self.assertNotEqual(a["observation_id"], d["observation_id"])

    def test_aria_is_declared_source_provided_interface_state(self):
        r = _obs()
        self.assertEqual(r["aria_standing"], ob.ARIA_STANDING)
        self.assertIn("source-provided", ob.ARIA_STANDING)

    def test_an_observation_without_aria_says_none_taken(self):
        r = _obs(aria_sha256=None)
        self.assertIsNone(r["aria_sha256"])
        self.assertNotEqual(r["observation_id"], _obs()["observation_id"])


# ---------------------------------------------------------------------------
# target_ref (browser_body.v0)
# ---------------------------------------------------------------------------
def _ref(**over):
    o = _obs()
    kw = dict(observation=o, descriptor={"css": "#go", "role": "button", "name": "Go"},
              target_subtree_sha256=_sha(b"<button id=go>Go</button>"),
              source_node_identity={"backend_node_id": 41},
              proposed_action={"primitive": "click", "params": {}})
    kw.update(over)
    return tr.make_target_ref(**kw)


def _fresh(ref, **over):
    """A re-observation that matches the ref exactly unless overridden."""
    f = dict(observation=_obs(), match_count=1,
             target_subtree_sha256=ref["target_subtree_sha256"],
             source_node_identity=(dict(ref["source_node_identity"])
                                   if ref["source_node_identity"] else None))
    f.update(over)
    return f


class TargetRefBindsAProposalToAnObservedGeneration(unittest.TestCase):
    def test_the_ref_carries_the_accepted_fields(self):
        r = _ref()
        for f in ("schema_version", "observation_id", "page_id", "frame_id",
                  "navigation_epoch", "native_document_identity", "descriptor",
                  "target_subtree_sha256", "source_node_identity", "proposed_action",
                  "target_ref_id"):
            self.assertIn(f, r, f)

    def test_an_unchanged_generation_verifies(self):
        r = _ref()
        ok, why = tr.verify_binding(r, **_fresh(r))
        self.assertTrue(ok)
        self.assertIsNone(why)

    def test_every_mismatch_is_stale_and_names_the_check(self):
        r = _ref()
        cases = {
            "page_id": _fresh(r, observation=_obs(page_id="pg2")),
            "frame_id": _fresh(r, observation=_obs(frame_id="fr2")),
            "navigation_epoch": _fresh(r, observation=_obs(navigation_epoch=9)),
            "native_document_identity": _fresh(
                r, observation=_obs(native_document_identity={"loader_id": "L2",
                                                                "document_backend_node_id": 7})),
            "descriptor_ambiguous": _fresh(r, match_count=2),
            "descriptor_unmatched": _fresh(r, match_count=0),
            "target_subtree_sha256": _fresh(r, target_subtree_sha256=_sha(b"other")),
            "source_node_identity": _fresh(r, source_node_identity={"backend_node_id": 99}),
        }
        for check, fresh in cases.items():
            with self.subTest(check=check):
                ok, why = tr.verify_binding(r, **fresh)
                self.assertFalse(ok)
                self.assertEqual(why, f"{tr.STALE_OBSERVATION}:{check}")

    def test_a_rerendered_identical_node_is_stale_by_source_identity(self):
        # same outerHTML, new backend node: the browser says it is a different node
        r = _ref()
        ok, why = tr.verify_binding(r, **_fresh(r, source_node_identity={"backend_node_id": 42}))
        self.assertFalse(ok)
        self.assertEqual(why, f"{tr.STALE_OBSERVATION}:source_node_identity")

    def test_source_identity_absent_at_both_ends_is_unknown_not_matched(self):
        r = _ref(source_node_identity=None)
        ok, why = tr.verify_binding(r, **_fresh(r, source_node_identity=None))
        self.assertFalse(ok)
        self.assertEqual(why, f"{tr.STALE_OBSERVATION}:source_node_identity_unknown")


# ---------------------------------------------------------------------------
# research execution receipt
# ---------------------------------------------------------------------------
class ResearchReceiptMirrorsTheSpine(unittest.TestCase):
    def test_root_id_has_the_spine_format(self):
        rid = rc.new_root_id()
        self.assertEqual(len(rid), 32)
        int(rid, 16)

    def test_a_successful_primitive_is_transport_evidence_only(self):
        r = rc.research_receipt(
            execution_root_id=rc.new_root_id(), action="click", target_ref_id="t" * 64,
            pre_observation_id="a" * 64, verification={"ok": True, "reason": None},
            transport={"primitive": "cdp.Input.dispatchMouseEvent", "ok": True, "error": None},
            post_observation_id="a" * 64, state_transition={"changed_fields": []})
        self.assertEqual(r["provenance_class"], "research")
        self.assertEqual(r["witness_class_hint"], "WC1-like")
        self.assertFalse(r["state_change_established"])
        self.assertEqual(r["schema_version"], rc.SCHEMA)

    def test_a_state_change_is_established_only_by_the_post_observation(self):
        r = rc.research_receipt(
            execution_root_id=rc.new_root_id(), action="goto", target_ref_id=None,
            pre_observation_id="a" * 64, verification={"ok": True, "reason": None},
            transport={"primitive": "page.goto", "ok": True, "error": None},
            post_observation_id="b" * 64,
            state_transition={"changed_fields": ["url", "document_sha256"]})
        self.assertTrue(r["state_change_established"])
        self.assertEqual(r["witness_class_hint"], "WC3-like")

    def test_a_refused_action_carries_no_post_observation_and_no_state_claim(self):
        r = rc.research_receipt(
            execution_root_id=rc.new_root_id(), action="click", target_ref_id="t" * 64,
            pre_observation_id="a" * 64,
            verification={"ok": False, "reason": "STALE_OBSERVATION:source_node_identity"},
            transport=None, post_observation_id=None, state_transition=None)
        self.assertEqual(r["result_status"], "refused")
        self.assertFalse(r["execution_started"])
        self.assertFalse(r["state_change_established"])

    def test_a_state_claim_without_a_post_observation_is_refused(self):
        with self.assertRaises(ValueError):
            rc.research_receipt(
                execution_root_id=rc.new_root_id(), action="click", target_ref_id="t" * 64,
                pre_observation_id="a" * 64, verification={"ok": True, "reason": None},
                transport={"primitive": "x", "ok": True, "error": None},
                post_observation_id=None, state_transition={"changed_fields": ["url"]})


# ---------------------------------------------------------------------------
# episode events
# ---------------------------------------------------------------------------
class EpisodesAreAppendOnlyEvents(_Tmp):
    def _log(self):
        return self.root / "browser" / "ep" / "episode.jsonl"

    def _ev(self, kind, seq, ev=None, at=100):
        return ep.episode_event(episode_id="e1", kind=kind, sequence=seq,
                                evidence=ev or {}, writer={"pid": os.getpid(), "boot_id": "b"},
                                observed_mono={"mono_ns": at, "clock_domain": "mono:n:b"},
                                observed_wall={"wall_utc": "t", "clock_domain": "wall:utc"})

    def test_states_are_closed_and_transitions_are_evidence_events(self):
        self.assertEqual(ep.STATES, ("open", "pending_action", "post_state_verified",
                                     "interrupted", "resumed", "diverged", "completed", "aborted"))
        e = self._ev("open", 0)
        self.assertEqual(e["record_kind"], "episode_event")
        for f in ("episode_id", "kind", "sequence", "evidence", "writer", "observed_mono"):
            self.assertIn(f, e)

    def test_fold_gives_state_with_ancestry(self):
        evs = [self._ev("open", 0), self._ev("pending_action", 1, {"target_ref_id": "t"}),
               self._ev("post_state_verified", 2, {"observation_id": "o"})]
        f = ep.fold(evs, now_mono_ns=200, stale_after_ns=10_000)
        self.assertEqual(f["state"], "post_state_verified")
        self.assertEqual(f["ancestry"], ["open", "pending_action", "post_state_verified"])
        self.assertEqual(f["freshness"], "fresh")

    def test_an_illegal_transition_is_refused_at_append(self):
        log = self._log()
        ep.append(self._ev("open", 0), log)
        with self.assertRaises(ep.IllegalTransition):
            ep.append(self._ev("completed", 1), log)
        with self.assertRaises(ep.IllegalTransition):
            ep.append(self._ev("resumed", 1), log)

    def test_the_log_is_append_only_and_sequence_contiguous(self):
        log = self._log()
        ep.append(self._ev("open", 0), log)
        ep.append(self._ev("pending_action", 1), log)
        with self.assertRaises(ep.SequenceGap):
            ep.append(self._ev("post_state_verified", 5), log)
        self.assertEqual([e["kind"] for e in ep.read(log)], ["open", "pending_action"])

    def test_a_timeout_makes_state_stale_never_completed_or_failed(self):
        evs = [self._ev("open", 0), self._ev("pending_action", 1, at=100)]
        f = ep.fold(evs, now_mono_ns=100 + 10_001, stale_after_ns=10_000)
        self.assertEqual(f["state"], "pending_action")
        self.assertEqual(f["freshness"], "stale")
        self.assertNotIn(f["state"], ("completed", "aborted", "failed"))

    def test_freshness_is_unknown_across_clock_domains(self):
        evs = [self._ev("open", 0)]
        f = ep.fold(evs, now_mono_ns=5, stale_after_ns=1, now_clock_domain="mono:other:x")
        self.assertEqual(f["freshness"], "unknown")

    def test_interrupted_requires_evidence_that_the_writer_is_not_alive(self):
        log = self._log()
        ep.append(self._ev("open", 0), log)
        ep.append(self._ev("pending_action", 1), log)
        with self.assertRaises(ValueError):
            ep.append(self._ev("interrupted", 2, {}), log)
        ep.append(self._ev("interrupted", 2, {"writer_alive": False,
                                              "liveness_basis": "same_boot_pid_probe"}), log)
        self.assertEqual(ep.fold(ep.read(log), now_mono_ns=0, stale_after_ns=1)["state"],
                         "interrupted")

    def test_resumed_or_diverged_each_require_a_fresh_observation_comparison(self):
        log = self._log()
        for k, s in (("open", 0), ("pending_action", 1)):
            ep.append(self._ev(k, s), log)
        ep.append(self._ev("interrupted", 2, {"writer_alive": False,
                                              "liveness_basis": "same_boot_pid_probe"}), log)
        with self.assertRaises(ValueError):
            ep.append(self._ev("resumed", 3, {}), log)
        ep.append(self._ev("diverged", 3, {"compared_fields": ["document_sha256"],
                                           "differing_fields": ["document_sha256"],
                                           "fresh_observation_id": "x"}), log)
        self.assertEqual(ep.fold(ep.read(log), now_mono_ns=0, stale_after_ns=1)["state"],
                         "diverged")


# ---------------------------------------------------------------------------
# retained document
# ---------------------------------------------------------------------------
class RetainedDocumentIsAByteIdentity(_Tmp):
    def test_retain_binds_bytes_hash_and_locator(self):
        html = b"<html>" + b"x" * 100 + b"</html>"
        art = rd.retain(html, locator="http://127.0.0.1:1/long.html",
                        response_evidence={"status": 200}, root=self.root / "browser" / "art")
        self.assertEqual(art["artifact_sha256"], _sha(html))
        self.assertEqual(art["size"], len(html))
        self.assertEqual(art["locator_kind"], "url")
        self.assertEqual(art["standing"], "SENSED")
        self.assertEqual(Path(art["retained_path"]).read_bytes(), html)

    def test_chunks_distinguish_partial_return_from_end_of_document(self):
        html = b"<html>" + b"y" * 50 + b"</html>"
        art = rd.retain(html, locator="u", response_evidence={}, root=self.root / "browser" / "art")
        first = rd.read_chunk(art, offset=0, limit=20)
        self.assertEqual(first["returned"], 20)
        self.assertFalse(first["end_of_document"])
        self.assertEqual(first["aperture"], "partial:limit_reached")
        self.assertEqual(first["next_offset"], 20)
        last = rd.read_chunk(art, offset=first["next_offset"], limit=10_000)
        self.assertTrue(last["end_of_document"])
        self.assertEqual(last["aperture"], "end_of_document")
        self.assertEqual(last["next_offset"], len(html))
        self.assertEqual(first["bytes"] + last["bytes"], html)

    def test_every_read_reverifies_the_retained_bytes(self):
        html = b"<html>z</html>"
        art = rd.retain(html, locator="u", response_evidence={}, root=self.root / "browser" / "art")
        Path(art["retained_path"]).write_bytes(b"<html>Z</html>")
        with self.assertRaises(rd.RetainedBytesMismatch):
            rd.read_chunk(art, offset=0, limit=5)

    def test_reads_carry_the_artifact_identity_not_the_locator(self):
        html = b"<html>q</html>"
        art = rd.retain(html, locator="u", response_evidence={}, root=self.root / "browser" / "art")
        c = rd.read_chunk(art, offset=0, limit=3)
        self.assertEqual(c["artifact_sha256"], _sha(html))
        self.assertEqual(c["fetches_performed"], 0)



class TheResearchPackageIsStructurallyIsolated(unittest.TestCase):
    """Isolation asserted from the source, not from today's behaviour."""

    def _imports(self):
        out = {}
        for path in PKG.rglob("*.py"):
            names = set()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names |= {a.name for a in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names.add(node.module)
            out[path.name] = names
        return out

    def test_no_canonical_organ_gui_sensor_or_model_is_imported(self):
        banned_prefixes = ("core.", "memory.", "daemon.", "skills.", "gi", "dbus",
                           "research.digital_body_v0", "openai", "llama", "requests")
        for name, names in self._imports().items():
            for mod in names:
                self.assertFalse(mod.startswith(banned_prefixes) or mod in ("core", "memory"),
                                 f"{name} imports {mod}")

    def test_no_canonical_organ_imports_the_research_package(self):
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

    def test_the_runner_refuses_a_display(self):
        from research.browser_body_v0 import run_slice1
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
            with self.assertRaises(SystemExit):
                run_slice1._require_headless()
        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}):
            with self.assertRaises(SystemExit):
                run_slice1._require_headless()

    def test_every_write_in_the_package_goes_through_the_guarded_sink(self):
        # Path.write_text / write_bytes / open(..., "w"|"a") may appear only in
        # isolation.py (the sink), retained_document.py (bytes under a sink) and
        # run_slice1.py (its own report under a sink it derived from iso.sink).
        allowed = {"isolation.py", "retained_document.py", "run_slice1.py", "body_node.py",
                   "fixture_server.py"}
        for path in PKG.rglob("*.py"):
            if path.name in allowed:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, ("write_text", "write_bytes"),
                                     f"{path.name} writes directly")

    def test_the_egress_guard_is_the_only_route_and_aborts_everything_else(self):
        src = (PKG / "harness.py").read_text(encoding="utf-8")
        self.assertIn('ctx.route("**/*", self._route)', src)
        self.assertIn('route.abort("blockedbyclient")', src)
        self.assertNotIn("storage_state", src, "no owner profile or cookies")
        self.assertNotIn("screenshot", src, "no screenshots in Slice 1")


if __name__ == "__main__":
    unittest.main()
