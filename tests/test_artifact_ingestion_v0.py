"""Artifact Ingestion Nerve V0 — Slice 1 contracts (owner-authorized 2026-09-13).

locator / source → exact acquired bytes → artifact identity → versioned
mechanical decoding → (later, elsewhere) inference.

What these tests pin:

* **artifact.bytes@1** is identified by the bytes acquired; a path is a
  locator. Same bytes at two paths: one artifact, two acquisitions. Different
  bytes at one path: two artifacts.
* **open-once / read / hash**: identity is taken from the opened descriptor
  before and after the read; a change is reported, never smoothed over; every
  outcome is a named status and the bytes actually read are kept.
* **type claims stay apart**: extension, Content-Type, signature, decoder used.
* **artifact.decoded@1** is MECHANICAL, names its input hash, decoder id,
  version and parameters, and never rewrites the bytes record.
* **text apertures** never split a character and say EOF only at EOF.
* **isolation**: research root only, nothing canonical imported, destructive
  calls only in the guarded cleanup.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from research.browser_body_v0 import isolation as iso  # noqa: E402
from research.artifact_ingestion_v0 import acquire_file as af  # noqa: E402
from research.artifact_ingestion_v0 import artifact as ar  # noqa: E402
from research.artifact_ingestion_v0 import decoders as dc  # noqa: E402
from research.artifact_ingestion_v0 import reader as rdr  # noqa: E402
from research.artifact_ingestion_v0 import type_claims as tc  # noqa: E402

PKG = REPO / "research" / "artifact_ingestion_v0"
NODE = {"body_node_id": "n" * 32, "boot_id": "b", "clock_domains": {"mono": "mono:n:b", "wall": "wall:utc"}}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.root = Path(self._d.name) / "digital_body_v0"
        self.root.mkdir()
        self.store = self.root / "artifacts"
        self._p = mock.patch.object(iso, "RESEARCH_ROOT", self.root)
        self._p.start()
        self.src = Path(self._d.name) / "src"
        self.src.mkdir()

    def tearDown(self):
        self._p.stop()
        self._d.cleanup()

    def _file(self, name, data: bytes) -> Path:
        p = self.src / name
        p.write_bytes(data)
        return p


# ---------------------------------------------------------------------------
# artifact.bytes@1
# ---------------------------------------------------------------------------
class ArtifactIdentityIsByteIdentity(_Tmp):
    def test_the_record_carries_every_required_field(self):
        p = self._file("a.txt", b"hello")
        rec = af.acquire(p, node=NODE, store=self.store)
        for f in ("schema_version", "body_node_id", "artifact_id", "acquisition_id",
                  "source_kind", "source_locator", "acquired_mono", "acquired_wall",
                  "byte_length", "sha256", "acquisition_status", "provenance_class",
                  "standing", "retained_ref", "source_native_identity",
                  "consistency", "type_claims"):
            self.assertIn(f, rec, f)
        self.assertEqual(rec["schema_version"], ar.SCHEMA)
        self.assertEqual(rec["standing"], "SENSED")
        self.assertEqual(rec["provenance_class"], "research")
        self.assertEqual(rec["artifact_id"], _sha(b"hello"))
        self.assertEqual(rec["sha256"], rec["artifact_id"])
        self.assertEqual(rec["byte_length"], 5)
        self.assertEqual(Path(rec["retained_ref"]["path"]).read_bytes(), b"hello")
        self.assertEqual(rec["source_locator"]["role"], "locator_only")

    def test_same_bytes_at_two_paths_is_one_artifact_with_two_acquisitions(self):
        a = af.acquire(self._file("one.bin", b"same"), node=NODE, store=self.store)
        b = af.acquire(self._file("two.bin", b"same"), node=NODE, store=self.store)
        self.assertEqual(a["artifact_id"], b["artifact_id"])
        self.assertNotEqual(a["acquisition_id"], b["acquisition_id"])
        self.assertNotEqual(a["source_locator"]["path"], b["source_locator"]["path"])
        self.assertNotEqual(a["source_native_identity"]["inode"], b["source_native_identity"]["inode"])
        self.assertEqual(a["retained_ref"]["path"], b["retained_ref"]["path"])

    def test_changed_bytes_at_one_path_is_two_artifacts(self):
        p = self._file("v.bin", b"version one")
        a = af.acquire(p, node=NODE, store=self.store)
        p.write_bytes(b"version two")
        b = af.acquire(p, node=NODE, store=self.store)
        self.assertNotEqual(a["artifact_id"], b["artifact_id"])
        self.assertEqual(a["source_locator"]["path"], b["source_locator"]["path"])
        self.assertEqual(Path(a["retained_ref"]["path"]).read_bytes(), b"version one")
        self.assertEqual(Path(b["retained_ref"]["path"]).read_bytes(), b"version two")

    def test_the_retained_bytes_outlive_the_source(self):
        p = self._file("gone.txt", b"kept")
        rec = af.acquire(p, node=NODE, store=self.store)
        p.unlink()
        self.assertEqual(ar.verify_retained(rec), (True, None))
        self.assertEqual(Path(rec["retained_ref"]["path"]).read_bytes(), b"kept")

    def test_a_tampered_retained_file_is_detected(self):
        rec = af.acquire(self._file("t.txt", b"orig"), node=NODE, store=self.store)
        Path(rec["retained_ref"]["path"]).write_bytes(b"XXXX")
        ok, why = ar.verify_retained(rec)
        self.assertFalse(ok)
        self.assertEqual(why, "retained_sha256_mismatch")


# ---------------------------------------------------------------------------
# open-once / read / hash
# ---------------------------------------------------------------------------
class LocalFileAcquisitionContract(_Tmp):
    def test_stable_acquisition_records_pre_and_post_descriptor_identity(self):
        p = self._file("s.bin", os.urandom(300_000))
        rec = af.acquire(p, node=NODE, store=self.store)
        self.assertEqual(rec["acquisition_status"], af.STABLE)
        c = rec["consistency"]
        self.assertTrue(c["stable"])
        for k in ("dev", "inode", "size", "mode", "mtime_ns", "ctime_ns", "nlink"):
            self.assertIn(k, c["pre"], k)
            self.assertEqual(c["pre"][k], c["post"][k], k)
        self.assertEqual(c["bytes_read"], 300_000)
        self.assertEqual(c["time_precision"], "ns_as_reported_by_fstat")
        self.assertEqual(rec["source_native_identity"]["basis"], "fstat(fd):dev+inode")

    def test_mutation_during_read_is_reported_not_smoothed(self):
        p = self._file("m.bin", b"a" * 200_000)

        def mutate(chunks_read, fd):
            if chunks_read == 1:
                with p.open("ab") as fh:
                    fh.write(b"b" * 10)

        rec = af.acquire(p, node=NODE, store=self.store, chunk_size=65536, between_chunks=mutate)
        self.assertEqual(rec["acquisition_status"], af.MUTATED_DURING_READ)
        self.assertFalse(rec["consistency"]["stable"])
        self.assertIn("size", rec["consistency"]["changed_fields"])
        # the bytes actually read are still retained and identified as such
        self.assertEqual(rec["artifact_id"], _sha(Path(rec["retained_ref"]["path"]).read_bytes()))
        self.assertEqual(rec["consistency"]["bytes_read"], rec["byte_length"])
        self.assertEqual(rec["consistency"]["policy"], af.MUTATION_POLICY)

    def test_unlink_after_open_is_its_own_status_and_the_bytes_are_complete(self):
        p = self._file("u.bin", b"z" * 100_000)

        def unlink(chunks_read, fd):
            if chunks_read == 1 and p.exists():
                p.unlink()

        rec = af.acquire(p, node=NODE, store=self.store, chunk_size=32768, between_chunks=unlink)
        self.assertEqual(rec["acquisition_status"], af.SOURCE_UNLINKED_DURING_READ)
        self.assertEqual(rec["byte_length"], 100_000)
        self.assertEqual(rec["consistency"]["post"]["nlink"], 0)

    def test_a_read_failure_keeps_what_was_read_and_says_so(self):
        p = self._file("r.bin", b"q" * 100_000)

        def boom(chunks_read, fd):
            if chunks_read == 1:
                raise OSError(5, "simulated EIO")

        rec = af.acquire(p, node=NODE, store=self.store, chunk_size=32768, between_chunks=boom)
        self.assertEqual(rec["acquisition_status"], af.READ_FAILURE)
        self.assertEqual(rec["consistency"]["bytes_read"], 32768)
        self.assertEqual(rec["byte_length"], 32768)
        self.assertIn("EIO", rec["consistency"]["error"])

    def test_a_non_regular_object_is_refused(self):
        rec = af.acquire(self.src, node=NODE, store=self.store)
        self.assertEqual(rec["acquisition_status"], af.NON_REGULAR_OBJECT)
        self.assertIsNone(rec["artifact_id"])
        self.assertIsNone(rec["retained_ref"])

    def test_permission_refusal_is_a_status_not_an_exception(self):
        if os.geteuid() == 0:
            self.skipTest("root ignores mode bits")
        p = self._file("p.bin", b"secret")
        p.chmod(0)
        try:
            rec = af.acquire(p, node=NODE, store=self.store)
        finally:
            p.chmod(0o600)
        self.assertEqual(rec["acquisition_status"], af.PERMISSION_REFUSED)
        self.assertIsNone(rec["artifact_id"])

    def test_a_missing_path_is_not_retried_against_anything(self):
        rec = af.acquire(self.src / "absent.bin", node=NODE, store=self.store)
        self.assertEqual(rec["acquisition_status"], af.SOURCE_ABSENT)

    def test_the_contract_never_reopens_the_path_after_open(self):
        src = (PKG / "acquire_file.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "acquire")
        opens = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                 and ((isinstance(n.func, ast.Name) and n.func.id == "open")
                      or (isinstance(n.func, ast.Attribute) and n.func.attr in ("open", "stat")))]
        # exactly one os.open; every identity read is an fstat on that descriptor
        self.assertEqual(len(opens), 1, [ast.dump(o.func) for o in opens])
        self.assertIsInstance(opens[0].func, ast.Attribute)
        self.assertEqual(opens[0].func.attr, "open")


# ---------------------------------------------------------------------------
# type claims
# ---------------------------------------------------------------------------
class TypeClaimsStayApart(unittest.TestCase):
    def test_four_claims_are_recorded_independently(self):
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        c = tc.claims(locator_name="photo.jpg", content_type="application/json", data=png)
        self.assertEqual(c["extension"], {"claim": "jpg", "provenance": "filename"})
        self.assertEqual(c["content_type"], {"claim": "application/json", "provenance": "http_header"})
        self.assertEqual(c["signature"], {"claim": "image/png", "provenance": "magic_bytes:signature_table@1"})
        self.assertIsNone(c["decoder_used"])
        self.assertEqual(c["agreement"], "disagree")

    def test_absent_claims_are_absent_not_guessed(self):
        c = tc.claims(locator_name="noext", content_type=None, data=b"{\"a\":1}")
        self.assertIsNone(c["extension"])
        self.assertIsNone(c["content_type"])
        self.assertEqual(c["signature"], {"claim": None, "provenance": "magic_bytes:signature_table@1"})
        self.assertEqual(c["agreement"], "insufficient")


# ---------------------------------------------------------------------------
# artifact.decoded@1
# ---------------------------------------------------------------------------
class DecodersAreMechanicalAndVersioned(_Tmp):
    def _art(self, name, data):
        return af.acquire(self._file(name, data), node=NODE, store=self.store)

    def test_the_registry_is_closed_and_every_entry_is_versioned(self):
        self.assertEqual(set(dc.REGISTRY), {"text.utf8@1", "json.std@1", "html.parser.std@1",
                                            "image.pillow@1"})
        for did, entry in dc.REGISTRY.items():
            self.assertTrue(entry["version"], did)
            self.assertIn("library", entry, did)

    def test_a_result_names_input_decoder_version_params_and_output(self):
        art = self._art("t.txt", "héllo\n".encode("utf-8"))
        r = dc.decode(art, "text.utf8@1")
        for f in ("schema_version", "input_artifact_id", "decoder_id", "decoder_version",
                  "parameters", "status", "output_sha256", "standing", "provenance_class",
                  "coverage"):
            self.assertIn(f, r, f)
        self.assertEqual(r["schema_version"], dc.SCHEMA)
        self.assertEqual(r["standing"], "MECHANICAL")
        self.assertEqual(r["input_artifact_id"], art["artifact_id"])
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["output"]["text"], "héllo\n")

    def test_decoding_never_touches_the_bytes_record_or_the_retained_bytes(self):
        art = self._art("t2.txt", b"abc")
        before = json.dumps(art, sort_keys=True)
        h = _sha(Path(art["retained_ref"]["path"]).read_bytes())
        dc.decode(art, "text.utf8@1")
        self.assertEqual(json.dumps(art, sort_keys=True), before)
        self.assertEqual(_sha(Path(art["retained_ref"]["path"]).read_bytes()), h)

    def test_invalid_utf8_is_a_refusal_with_a_position(self):
        art = self._art("bad.txt", b"ok\xff\xfe")
        r = dc.decode(art, "text.utf8@1")
        self.assertEqual(r["status"], "refused")
        self.assertEqual(r["refusal"]["error_byte_offset"], 2)
        self.assertIsNone(r["output"])

    def test_a_bom_is_recorded_not_silently_eaten(self):
        art = self._art("bom.txt", b"\xef\xbb\xbfx")
        r = dc.decode(art, "text.utf8@1")
        self.assertTrue(r["output"]["bom_present"])
        self.assertEqual(r["output"]["text"], "x")

    def test_json_structures_compare_under_a_named_canonicalization_while_bytes_differ(self):
        a = self._art("a.json", b'{"b": 1, "a": [1, 2]}')
        b = self._art("b.json", b'{"a":[1,2],\n  "b":1}')
        ra, rb = dc.decode(a, "json.std@1"), dc.decode(b, "json.std@1")
        self.assertNotEqual(a["artifact_id"], b["artifact_id"])
        self.assertEqual(ra["output"]["structure_sha256"], rb["output"]["structure_sha256"])
        self.assertEqual(ra["output"]["structure_comparison"], dc.JSON_STRUCTURE_COMPARISON)
        self.assertNotEqual(ra["output_sha256"], a["artifact_id"],
                            "re-serialization is not assumed byte-identical")

    def test_json_that_does_not_parse_is_refused_even_if_labelled_json(self):
        art = self._art("not.json", b"{unquoted: 1}")
        r = dc.decode(art, "json.std@1")
        self.assertEqual(r["status"], "refused")
        self.assertIn("pos", r["refusal"])

    def test_html_parses_deterministically_into_a_mechanical_structure(self):
        html = b"<html><body><p id='x'>Hi <b>there</b></p></body></html>"
        art = self._art("p.html", html)
        r1, r2 = dc.decode(art, "html.parser.std@1"), dc.decode(art, "html.parser.std@1")
        self.assertEqual(r1["output_sha256"], r2["output_sha256"])
        tags = [n["tag"] for n in r1["output"]["nodes"] if n["kind"] == "start"]
        self.assertEqual(tags, ["html", "body", "p", "b"])
        self.assertEqual(r1["output"]["note"], dc.HTML_NOTE)

    def test_image_decodes_into_the_existing_canonical_pack_identity(self):
        try:
            from PIL import Image
        except Exception:
            self.skipTest("Pillow absent")
        import io
        im = Image.new("RGB", (3, 2))
        im.putdata([(1, 2, 3), (4, 5, 6), (7, 8, 9), (10, 11, 12), (13, 14, 15), (16, 17, 18)])
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        art = self._art("i.png", buf.getvalue())
        r = dc.decode(art, "image.pillow@1")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["output"]["canon_pack_id"], "mech.canon_pack@1(rgb8)")
        self.assertEqual((r["output"]["width"], r["output"]["height"]), (3, 2))
        expected = bytes(range(1, 19))
        self.assertEqual(r["output"]["canonical_pixel_sha256"], _sha(expected))
        self.assertEqual(r["output_sha256"], _sha(expected))
        self.assertIn("library_version", r)

    def test_an_unknown_decoder_or_unsupported_bytes_is_a_refusal_not_a_guess(self):
        art = self._art("blob.bin", os.urandom(64))
        with self.assertRaises(KeyError):
            dc.decode(art, "pdf.anything@1")
        r = dc.decode(art, "image.pillow@1")
        self.assertEqual(r["status"], "refused")
        self.assertEqual(art["acquisition_status"], af.STABLE, "an undecodable artifact is still an artifact")

    def test_no_decoder_emits_meaning_words(self):
        src = (PKG / "decoders.py").read_text(encoding="utf-8").lower()
        for banned in ("important", "relevan", "caption", "describe(", "meaning", "salien"):
            self.assertNotIn(banned, src, banned)


# ---------------------------------------------------------------------------
# text aperture
# ---------------------------------------------------------------------------
class TextApertureNeverSplitsACharacter(_Tmp):
    def test_chunks_back_off_incomplete_sequences_and_say_eof_only_at_eof(self):
        text = ("ab€" * 1000)          # € is 3 bytes; a 97-byte window lands mid-character
        art = af.acquire(self._file("u.txt", text.encode("utf-8")), node=NODE, store=self.store)
        out, offset, reads = [], 0, []
        while True:
            c = rdr.read_text_chunk(art, byte_offset=offset, byte_limit=97)
            reads.append(c)
            out.append(c["text"])
            self.assertLessEqual(c["bytes_consumed"], 97)
            offset = c["next_offset"]
            if c["end_of_document"]:
                break
        self.assertEqual("".join(out), text)
        self.assertTrue(all(r["aperture"] == "partial:more_remains" for r in reads[:-1]))
        self.assertEqual(reads[-1]["aperture"], "end_of_document")
        self.assertTrue(any(r["bytes_consumed"] < 97 for r in reads[:-1]),
                        "at least one chunk backed off a split character")

    def test_every_read_reverifies_the_retained_bytes(self):
        art = af.acquire(self._file("v.txt", b"abc"), node=NODE, store=self.store)
        Path(art["retained_ref"]["path"]).write_bytes(b"abd")
        with self.assertRaises(ar.RetainedBytesMismatch):
            rdr.read_text_chunk(art, byte_offset=0, byte_limit=10)


# ---------------------------------------------------------------------------
# isolation
# ---------------------------------------------------------------------------
class ThePackageIsStructurallyIsolated(unittest.TestCase):
    def test_nothing_canonical_or_semantic_is_imported(self):
        banned = ("core.", "memory.", "daemon.", "skills.", "gi", "dbus", "openai", "llama",
                  "requests", "pytesseract", "cv2")
        for path in PKG.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                        else [node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
                for m in mods:
                    self.assertFalse(m.startswith(banned) or m in ("core", "memory"),
                                     f"{path.name} imports {m}")

    def test_no_destructive_call_outside_the_guarded_cleanup(self):
        destructive = {"rmtree", "remove", "unlink", "rmdir", "removedirs"}
        for path in PKG.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, destructive, f"{path.name}")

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
