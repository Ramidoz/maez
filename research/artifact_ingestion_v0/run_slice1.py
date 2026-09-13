#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Artifact Ingestion Nerve V0 — Slice 1 experiments A1–A9. ISOLATED RESEARCH ONLY.

Local fixtures only; the only network is the loopback fixture server the
Browser Body already uses. Writes only under local/digital_body_v0/artifacts/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.artifact_ingestion_v0 import acquire_file as af  # noqa: E402
from research.artifact_ingestion_v0 import artifact as ar  # noqa: E402
from research.artifact_ingestion_v0 import decoders as dc  # noqa: E402
from research.artifact_ingestion_v0 import reader as rdr  # noqa: E402
from research.browser_body_v0 import body_node as bn  # noqa: E402
from research.browser_body_v0 import isolation as iso  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _slim(rec: dict) -> dict:
    return {k: rec.get(k) for k in ("artifact_id", "acquisition_id", "acquisition_status",
                                    "byte_length", "source_locator", "source_native_identity")}


def a1(node, store, scratch, log):
    src = scratch.path / "a1_copy.txt"
    src.write_bytes((FIX / "long.txt").read_bytes())
    rec = af.acquire(src, node=node, store=store)
    log(rec)
    ident_pre = dict(rec["consistency"]["pre"])
    src.write_bytes(b"REPLACED AFTER ACQUISITION")   # replace the original path
    ok, why = ar.verify_retained(rec)
    iso.remove_scratch_file(scratch, src)             # then delete it (guarded)
    ok2, _ = ar.verify_retained(rec)
    checks = {"stable": rec["acquisition_status"] == af.STABLE,
              "descriptor_identity_recorded": all(k in ident_pre for k in ("dev", "inode", "size", "mtime_ns", "ctime_ns")),
              "retained_hash_matches_fixture": rec["artifact_id"] == _sha((FIX / "long.txt").read_bytes()),
              "retained_after_replace": ok, "retained_after_delete": ok2}
    return {"checks": checks, "pass": all(checks.values()), "record": _slim(rec)}


def a2(node, store, scratch, log):
    big = scratch.path / "a2_big.bin"
    big.write_bytes(os.urandom(8 << 20))
    events = []

    def mutate(chunks_read, fd):
        if chunks_read == 2:
            with big.open("r+b") as fh:
                fh.seek(0)
                fh.write(b"\x00" * 4096)         # overwrite the head (already read)
                fh.seek(0, 2)
                fh.write(b"TAIL")                 # and grow the tail
            events.append("mutated_at_chunk_2")

    rec = af.acquire(big, node=node, store=store, chunk_size=1 << 20, between_chunks=mutate)
    log(rec)
    # arm 2: unlink after open — bytes complete, status distinct
    small = scratch.path / "a2_unlink.bin"
    small.write_bytes(os.urandom(2 << 20))

    def unlink(chunks_read, fd):
        if chunks_read == 1 and small.exists():
            iso.remove_scratch_file(scratch, small)

    rec2 = af.acquire(small, node=node, store=store, chunk_size=1 << 20, between_chunks=unlink)
    log(rec2)
    c = rec["consistency"]
    checks = {"mutation_reported": rec["acquisition_status"] == af.MUTATED_DURING_READ,
              "not_claimed_stable": c["stable"] is False,
              "changed_fields_named": set(c["changed_fields"]) >= {"size", "mtime_ns", "ctime_ns"},
              "bytes_read_retained_and_identified": rec["artifact_id"] == _sha(Path(rec["retained_ref"]["path"]).read_bytes()),
              "policy_named": c["policy"] == af.MUTATION_POLICY,
              "unlink_arm_status": rec2["acquisition_status"] == af.SOURCE_UNLINKED_DURING_READ,
              "unlink_arm_bytes_complete": rec2["byte_length"] == 2 << 20 and rec2["consistency"]["post"]["nlink"] == 0}
    return {"checks": checks, "pass": all(checks.values()), "events": events,
            "mutated": _slim(rec), "changed_fields": c["changed_fields"],
            "bytes_read": c["bytes_read"], "pre_size": c["pre_size"], "post_size": c["post_size"],
            "unlinked": _slim(rec2)}


def a3(node, store, scratch: Path, log):
    data = (FIX / "a.json").read_bytes()
    p1, p2 = scratch / "dir1" / "same.json", scratch / "dir2" / "other-name.json"
    p1.parent.mkdir(); p2.parent.mkdir()
    p1.write_bytes(data); p2.write_bytes(data)
    r1, r2 = af.acquire(p1, node=node, store=store), af.acquire(p2, node=node, store=store)
    log(r1); log(r2)
    checks = {"same_artifact_id": r1["artifact_id"] == r2["artifact_id"],
              "distinct_acquisitions": r1["acquisition_id"] != r2["acquisition_id"],
              "distinct_locators": r1["source_locator"]["path"] != r2["source_locator"]["path"],
              "distinct_inodes": r1["source_native_identity"]["inode"] != r2["source_native_identity"]["inode"],
              "one_retained_file": r1["retained_ref"]["path"] == r2["retained_ref"]["path"]}
    return {"checks": checks, "pass": all(checks.values()), "records": [_slim(r1), _slim(r2)]}


def a4(node, store, scratch: Path, log):
    p = scratch / "versioned.json"
    p.write_bytes((FIX / "a.json").read_bytes())
    r1 = af.acquire(p, node=node, store=store)
    p.write_bytes((FIX / "b.json").read_bytes())
    r2 = af.acquire(p, node=node, store=store)
    log(r1); log(r2)
    checks = {"same_locator": r1["source_locator"]["path"] == r2["source_locator"]["path"],
              "two_artifacts": r1["artifact_id"] != r2["artifact_id"],
              "both_retained_intact": ar.verify_retained(r1)[0] and ar.verify_retained(r2)[0],
              "first_bytes_still_first": ar.load_retained(r1) == (FIX / "a.json").read_bytes()}
    return {"checks": checks, "pass": all(checks.values()), "records": [_slim(r1), _slim(r2)]}


def a5(node, store, run_dir: Path, log):
    from research.artifact_ingestion_v0 import acquire_http as ah
    from research.browser_body_v0 import fixture_server as fs
    from research.browser_body_v0 import harness as hz
    srv = fs.FixtureServer(control_file=run_dir / "resume.ctl").start()
    body = hz.BrowserBody(run_dir=run_dir / "browser", allowed_origin=srv.base, node=node)
    launch = body.launch()
    try:
        ctx = body.new_context()
        pg = body.new_page(ctx)
        rec = ah.acquire_via_browser(body, pg, srv.base + "/redirect-to-long", node=node, store=store)
        log(rec)
        counts_after_fetch = srv.counts()
        # read it five times from retained storage
        reads = []
        off = 0
        for _ in range(5):
            c = rdr.read_text_chunk(rec, byte_offset=off, byte_limit=16000)
            reads.append({k: c[k] for k in ("byte_offset", "bytes_consumed", "next_offset", "aperture", "fetches_performed")})
            off = c["next_offset"]
        counts_after_reads = srv.counts()
        # the page's DOM AFTER scripts is not the artifact: page.html mutates its title
        pg2 = body.new_page(ctx)
        rec_html = ah.acquire_via_browser(body, pg2, srv.base + "/ingest/page.html", node=node, store=store)
        log(rec_html)
        live_title = body.pages[pg2].page.title()
        parsed = dc.decode(rec_html, "html.parser.std@1")
        parsed_title = next((n["text"] for i, n in enumerate(parsed["output"]["nodes"])
                             if n["kind"] == "data" and i > 0
                             and parsed["output"]["nodes"][i - 1].get("tag") == "title"), None)
        sni = rec["source_native_identity"]
        checks = {"status_200": sni["status"] == 200,
                  "redirect_chain_preserved": [c["url"] for c in sni["redirect_chain"]] == [srv.base + "/redirect-to-long"],
                  "final_url_is_long": sni["final_url"] == srv.base + "/long.html",
                  "headers_as_received": "content-length" in sni["response_headers"],
                  "body_is_the_fixture_bytes": rec["artifact_id"] == _sha((Path(__file__).resolve().parents[1] / "browser_body_v0" / "fixtures" / "long.html").read_bytes()),
                  "declared_length_matches": rec["consistency"]["declared_matches_received"],
                  "exactly_one_fetch": counts_after_fetch.get("/long.html") == 1,
                  "zero_refetch_over_five_reads": counts_after_reads.get("/long.html") == 1 and all(r["fetches_performed"] == 0 for r in reads),
                  "production_relation_mechanical": rec["production_relation"]["kind"] == "browser_response" and bool(rec["production_relation"]["observation_id"]),
                  "response_artifact_is_not_live_dom": parsed_title == "Ingest" and live_title == "mutated by script",
                  "no_egress": len(body.blocked_egress) == 0}
        return {"checks": checks, "pass": all(checks.values()), "launch": launch,
                "record": _slim(rec), "reads": reads, "counts": counts_after_reads,
                "live_title": live_title, "parsed_title": parsed_title}
    finally:
        body.close(); srv.stop()


def a6(node, store, scratch: Path, log):
    rec = af.acquire(FIX / "long.txt", node=node, store=store)
    log(rec)
    reads, off, texts = [], 0, []
    while True:
        c = rdr.read_text_chunk(rec, byte_offset=off, byte_limit=9973)
        reads.append({k: c[k] for k in ("byte_offset", "bytes_consumed", "next_offset", "aperture")})
        texts.append(c["text"]); off = c["next_offset"]
        if c["end_of_document"]:
            break
    whole = "".join(texts)
    checks = {"reassembles_exactly": whole.encode("utf-8") == ar.load_retained(rec),
              "continuations_say_more_remains": all(r["aperture"] == "partial:more_remains" for r in reads[:-1]),
              "last_says_eof": reads[-1]["aperture"] == "end_of_document",
              "some_chunk_backed_off_a_split_character": any(r["bytes_consumed"] < 9973 for r in reads[:-1]),
              "byte_coverage_complete": reads[-1]["next_offset"] == rec["byte_length"]}
    return {"checks": checks, "pass": all(checks.values()), "chunks": len(reads),
            "backoffs": [r for r in reads if r["bytes_consumed"] < 9973][:3]}


def a7(node, store, scratch: Path, log):
    ra = af.acquire(FIX / "a.json", node=node, store=store)
    rb = af.acquire(FIX / "b.json", node=node, store=store)
    da, db = dc.decode(ra, "json.std@1"), dc.decode(rb, "json.std@1")
    log(ra); log(rb); log(da); log(db)
    checks = {"bytes_differ": ra["artifact_id"] != rb["artifact_id"],
              "both_decode": da["status"] == "ok" and db["status"] == "ok",
              "structures_equal_under_named_comparison": da["output"]["structure_sha256"] == db["output"]["structure_sha256"],
              "comparison_named": da["output"]["structure_comparison"] == dc.JSON_STRUCTURE_COMPARISON,
              "decoded_is_mechanical_from_sensed": da["standing"] == "MECHANICAL" and da["derived_from"]["standing"] == "SENSED",
              "bytes_record_untouched": ra["artifact_id"] == _sha(ar.load_retained(ra))}
    return {"checks": checks, "pass": all(checks.values()),
            "artifact_ids": [ra["artifact_id"], rb["artifact_id"]],
            "structure_sha256": da["output"]["structure_sha256"]}


def a8(node, store, scratch: Path, log, run_dir: Path):
    rec = af.acquire(FIX / "pattern.png", node=node, store=store)
    d1 = dc.decode(rec, "image.pillow@1")
    log(rec); log(d1)
    (run_dir / "a8_record.json").write_text(json.dumps(rec))
    # second, independent process: the SYSTEM python with its own Pillow
    code = ("import json,sys; sys.path.insert(0,'/home/rohit/maez'); "
            "from research.artifact_ingestion_v0 import decoders as dc; "
            f"rec=json.load(open('{run_dir / 'a8_record.json'}')); d=dc.decode(rec,'image.pillow@1'); "
            "print(json.dumps({'sha':d['output']['canonical_pixel_sha256'],'lib':d['library_version'],'py':sys.version.split()[0],'status':d['status']}))")
    out = subprocess.run(["/usr/bin/python3", "-c", code], capture_output=True, text=True,
                         env={**os.environ, "MAEZ_PROVENANCE_CLASS": "research"}, timeout=60)
    second = json.loads(out.stdout.strip()) if out.returncode == 0 else {"error": out.stderr[-400:]}
    checks = {"decoded": d1["status"] == "ok",
              "canon_pack_identity": d1["output"]["canon_pack_id"] == "mech.canon_pack@1(rgb8)",
              "geometry": (d1["output"]["width"], d1["output"]["height"]) == (16, 8),
              "canonical_bytes": d1["output"]["canonical_bytes"] == 16 * 8 * 3,
              "second_process_reproduces_hash": second.get("sha") == d1["output"]["canonical_pixel_sha256"],
              "second_process_is_a_different_interpreter_and_library": (
                  second.get("py") != sys.version.split()[0] or second.get("lib") != d1["library_version"]),
              "no_semantic_output": not any(k in json.dumps(d1["output"]).lower() for k in ("caption", "label", "object"))}
    return {"checks": checks, "pass": all(checks.values()),
            "canonical_pixel_sha256": d1["output"]["canonical_pixel_sha256"],
            "first": {"lib": d1["library_version"], "py": sys.version.split()[0]}, "second": second}


def a9(node, store, scratch: Path, log):
    # local: PNG bytes under a .jpg name
    r_jpg = af.acquire(FIX / "photo.jpg", node=node, store=store, content_type="application/json")
    d_img = dc.decode(r_jpg, "image.pillow@1")
    d_json = dc.decode(r_jpg, "json.std@1")
    # a .json that does not parse
    r_bad = af.acquire(FIX / "data.json", node=node, store=store, content_type="application/json")
    d_bad = dc.decode(r_bad, "json.std@1")
    for r in (r_jpg, d_img, d_json, r_bad, d_bad):
        log(r)
    tc1 = r_jpg["type_claims"]; tc2 = r_bad["type_claims"]
    checks = {"extension_claim_kept": tc1["extension"]["claim"] == "jpg",
              "header_claim_kept": tc1["content_type"]["claim"] == "application/json",
              "signature_claim_kept": tc1["signature"]["claim"] == "image/png",
              "claims_disagree_recorded": tc1["agreement"] == "disagree",
              "decoder_evidence_png": d_img["status"] == "ok" and d_img["output"]["container_format"] == "PNG",
              "json_decoder_refuses_the_png": d_json["status"] == "refused",
              "bad_json_claims_agree_but_decoder_refuses": tc2["agreement"] == "agree" and d_bad["status"] == "refused",
              "decoder_used_not_written_into_claims": tc1["decoder_used"] is None}
    return {"checks": checks, "pass": all(checks.values()), "claims": tc1,
            "decoders": {"image": d_img["status"], "json_on_png": d_json["refusal"],
                         "json_on_bad": d_bad["refusal"]}}


def main(argv=None) -> int:
    argparse.ArgumentParser().parse_args(argv)
    iso.require_research()
    run_dir = iso.sink(iso.RESEARCH_ROOT / "artifacts" /
                       f"slice1-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}" / "report.json").parent
    run_dir.mkdir(parents=True)
    store = run_dir / "store"
    scratch = iso.ScratchDir.create(run_dir / "scratch")
    node = bn.body_node()
    sink = run_dir / "records.jsonl"

    def log(rec):
        iso.write_jsonl(rec, sink)

    t0 = time.monotonic()
    results = {}
    try:
        results["A1"] = a1(node, store, scratch, log)
        results["A2"] = a2(node, store, scratch, log)
        results["A3"] = a3(node, store, scratch.path, log)
        results["A4"] = a4(node, store, scratch.path, log)
        results["A5"] = a5(node, store, run_dir, log)
        results["A6"] = a6(node, store, scratch.path, log)
        results["A7"] = a7(node, store, scratch.path, log)
        results["A8"] = a8(node, store, scratch.path, log, run_dir)
        results["A9"] = a9(node, store, scratch.path, log)
    finally:
        scratch.cleanup()
    ru_self = resource.getrusage(resource.RUSAGE_SELF)
    ru_children = resource.getrusage(resource.RUSAGE_CHILDREN)
    report = {
        "schema_version": "artifact_ingestion.slice1_report@0", "provenance_class": "research",
        "run_dir": str(run_dir), "body_node_id": node["body_node_id"],
        "headless": {"DISPLAY_in_env": "DISPLAY" in os.environ, "WAYLAND_DISPLAY_in_env": "WAYLAND_DISPLAY" in os.environ},
        "decoder_registry": {k: {"version": v["version"], "library": v["library"]} for k, v in dc.REGISTRY.items()},
        "results": results, "all_pass": all(r["pass"] for r in results.values()),
        "resources": {"wall_s": round(time.monotonic() - t0, 2),
                      "self_user_cpu_s": round(ru_self.ru_utime, 2), "self_max_rss_kib": ru_self.ru_maxrss,
                      "children_user_cpu_s": round(ru_children.ru_utime, 2), "children_max_rss_kib": ru_children.ru_maxrss,
                      "store_bytes": sum(p.stat().st_size for p in store.rglob("*") if p.is_file()),
                      "run_dir_bytes": sum(p.stat().st_size for p in run_dir.rglob("*") if p.is_file())},
        "scratch_cleaned": not (run_dir / "scratch").exists(),
    }
    (run_dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps({"run_dir": str(run_dir), "all_pass": report["all_pass"],
                      "per_experiment": {k: v["pass"] for k, v in results.items()},
                      "resources": report["resources"]}, indent=1))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
