# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""R3: body sensor history never silently stops at a storage cap.

Before R3 a body channel was one file; at CAPS["bytes"] the Sink wrote `retention.cap@1` and
dropped every later record (the live proc sink stopped on 2026-09-15, net on 2026-09-20).
After R3 a full segment is sealed (sha256 recorded) and the next one opened; sealed segments
(other than the externally pinned legacy records.jsonl) are archived with zstd, and the
original is removed only after the archive provably decompresses to the exact sealed bytes.

All roots are temporary directories; the live body tree is witnessed unchanged.
"""

from __future__ import annotations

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

from core.body.shadow import machine_proprioception as mp  # noqa: E402

LIVE_BODY = [REPO / "logs" / "body" / p for p in ("proc/records.jsonl", "net/records.jsonl", "retention.jsonl")]


def _stat(paths):
    return {str(p): ((p.stat().st_size, p.stat().st_mtime_ns) if p.exists() else None) for p in paths}


class SimulatedCrash(BaseException):
    """An interruption: not an Exception, so no failure handler can absorb it."""


def _plain_and_archived_lines(d: Path) -> list[bytes]:
    """Every line in a channel dir, read WITHOUT the R3 reader: records.jsonl, then
    records.NNNNNN.jsonl or its .zst, in index order (stdlib only)."""
    from compression import zstd
    idx = {0} if (d / "records.jsonl").exists() else set()
    for p in d.iterdir():
        parts = p.name.split(".")
        if p.name.startswith("records.") and len(parts) >= 3 and parts[1].isdigit():
            idx.add(int(parts[1]))
    out = []
    for i in sorted(idx):
        plain = d / ("records.jsonl" if i == 0 else "records.%06d.jsonl" % i)
        if plain.exists():
            out += plain.read_bytes().splitlines(keepends=True)
        else:
            with zstd.open(d / ("records.%06d.jsonl.zst" % i), "rb") as fh:
                out += fh.read().splitlines(keepends=True)
    return out


def _rec(n: int) -> dict:
    return {"kind": "proc.delta@2", "sequence": n, "event_id": "ev_%016x" % n, "payload": {"n": n, "pad": "x" * 40}}


def _line(n: int) -> bytes:
    return (json.dumps(_rec(n), sort_keys=True, default=str) + "\n").encode()


class _Tmp(unittest.TestCase):
    def setUp(self):
        before = _stat(LIVE_BODY)
        self.addCleanup(lambda: self.assertEqual(_stat(LIVE_BODY), before, "the live body tree was touched"))
        td = tempfile.TemporaryDirectory(prefix="r3_")
        self.addCleanup(td.cleanup)
        self.root = Path(td.name) / "logs" / "body"
        self.dir = self.root / "proc"
        self.dir.mkdir(parents=True)
        p = mock.patch.dict(mp.CAPS, {"bytes": 1500})
        p.start()
        self.addCleanup(p.stop)

    def sink(self):
        return mp.Sink(self.dir / "records.jsonl", self.root / "retention.jsonl", "proc")

    def manifest(self):
        from core.body.afferent import segments as sg
        return sg.read_manifest(self.dir / "segments.jsonl")[0]


class RecordingNeverStopsAtTheCap(_Tmp):
    """RED against the pre-R3 Sink: it stops persisting at the cap."""

    def test_every_record_is_persisted_across_multiple_rollovers(self):
        s = self.sink()
        for n in range(200):
            self.assertTrue(s.write(_rec(n)), f"record {n} was refused")
        self.assertEqual(_plain_and_archived_lines(self.dir), [_line(n) for n in range(200)])

    def test_no_cap_stop_is_ever_announced(self):
        s = self.sink()
        for n in range(200):
            s.write(_rec(n))
        notes = [json.loads(x) for x in (self.root / "retention.jsonl").read_text().splitlines() if x.strip()]
        self.assertFalse([n for n in notes if n["kind"] == "retention.cap@1"], "persistence must never stop")
        self.assertTrue(any(n["kind"] == "retention.rollover@1" for n in notes))


class SealedSegmentsArchiveLosslessly(_Tmp):
    def setUp(self):
        super().setUp()
        s = self.sink()
        for n in range(300):
            s.write(_rec(n))
        self.store = s.store

    def test_several_segments_were_sealed(self):
        sealed = [e for e in self.manifest() if e["kind"] == "segment.sealed@1"]
        self.assertGreaterEqual(len(sealed), 4)

    def test_every_sealed_segment_round_trips_to_its_exact_bytes(self):
        from compression import zstd
        ev = self.manifest()
        sealed = {e["index"]: e for e in ev if e["kind"] == "segment.sealed@1"}
        archived = {e["index"]: e for e in ev if e["kind"] == "segment.archived@1"}
        for i, s in sealed.items():
            if i == 0:
                continue
            a = archived[i]
            self.assertEqual((a["codec"], a["level"], a["verified_roundtrip"]), ("zstd", 10, True))
            self.assertTrue(a["codec_version"])
            data = zstd.open(self.dir / a["archive_path"], "rb").read()
            self.assertEqual((hashlib.sha256(data).hexdigest(), len(data)), (s["sha256"], s["bytes"]))
            self.assertEqual(a["original_sha256"], s["sha256"])
            self.assertEqual(hashlib.sha256((self.dir / a["archive_path"]).read_bytes()).hexdigest(),
                             a["archive_sha256"])
            self.assertFalse((self.dir / a["original_path"]).exists(), "original removed after proof")

    def test_the_active_segment_stays_plain_and_the_legacy_file_is_exempt(self):
        active = self.store.active_path()
        self.assertTrue(active.exists() and active.suffix == ".jsonl")
        self.assertTrue((self.dir / "records.jsonl").exists())
        self.assertTrue(any(e["kind"] == "segment.archive_exempt@1" and e["index"] == 0 for e in self.manifest()))
        self.assertFalse((self.dir / "records.jsonl.zst").exists())

    def test_the_reader_sees_one_continuous_history(self):
        from core.body.afferent import segments as sg
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(n) for n in range(300)])


class TheLegacyFileIsNeverTouched(_Tmp):
    def test_an_over_cap_legacy_file_keeps_its_exact_bytes(self):
        legacy = self.dir / "records.jsonl"
        legacy.write_bytes(b"".join(_line(n) for n in range(100)))   # already over the 1500-byte cap
        before = hashlib.sha256(legacy.read_bytes()).hexdigest()
        s = self.sink()
        for n in range(100, 140):
            s.write(_rec(n))
        self.assertEqual(hashlib.sha256(legacy.read_bytes()).hexdigest(), before)
        self.assertEqual(_plain_and_archived_lines(self.dir), [_line(n) for n in range(140)])


class CompressionFailureKeepsTheOriginal(_Tmp):
    def test_a_failed_archive_keeps_the_original_and_recording_continues(self):
        from compression import zstd
        real_open = zstd.open

        def broken(path, mode="rb", **kw):
            if "w" in mode:
                raise OSError("disk full")
            return real_open(path, mode, **kw)
        s = self.sink()
        with mock.patch.object(zstd, "open", broken):
            for n in range(200):
                s.write(_rec(n))
        fails = [e for e in self.manifest() if e["kind"] == "segment.archive_failed@1"]
        self.assertTrue(fails)
        self.assertFalse([e for e in self.manifest() if e["kind"] == "segment.archived@1"],
                         "no archive may be claimed when compression failed")
        for e in fails:
            self.assertTrue((self.dir / ("records.%06d.jsonl" % e["index"])).exists(), "original kept")
        self.assertEqual(_plain_and_archived_lines(self.dir), [_line(n) for n in range(200)])
        # a later recovery retries the archival and succeeds
        from core.body.afferent import segments as sg
        sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        archived = {e["index"] for e in self.manifest() if e["kind"] == "segment.archived@1"}
        self.assertEqual(archived, {e["index"] for e in fails})
        self.assertEqual(_plain_and_archived_lines(self.dir), [_line(n) for n in range(200)])


class RecoveryAfterInterruption(_Tmp):
    """A crash at every step of rollover/archival: recovery loses nothing, duplicates
    nothing, leaves no unproven artifact, and the channel keeps recording."""

    def _crash_then_recover(self, patcher):
        from core.body.afferent import segments as sg
        s = self.sink()
        n = 0
        with patcher:
            try:
                while n < 400:
                    s.write(_rec(n))
                    n += 1
            except SimulatedCrash:
                pass
        crashed_at = n                       # records 0..n-1 were persisted before the crash
        self.assertLess(crashed_at, 400, "the crash point was never reached")
        store = sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")   # restart: recover()
        self.assertFalse(list(self.dir.glob("*.tmp")), "no unproven archive survives recovery")
        s2 = mp.Sink(self.dir / "records.jsonl", self.root / "retention.jsonl", "proc")
        for m in range(crashed_at, crashed_at + 60):
            s2.write(_rec(m))
        expect = [_line(k) for k in range(crashed_at + 60)]
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), expect, "history lost or duplicated")
        self.assertEqual(_plain_and_archived_lines(self.dir), expect)
        for e in self.manifest():
            if e["kind"] == "segment.archived@1":
                data_ok = sg._sha_archive_content(self.dir / e["archive_path"])
                self.assertEqual(data_ok, (e["original_sha256"], e["original_bytes"]))
        st = store._state()
        for i, s_ in st.items():
            if s_.get("status") == "archived" and i >= 1:
                self.fail(f"segment {i} left archived-but-not-removed after recovery")
        return store

    def _crash_on_record(self, kind, nth=1):
        from core.body.afferent import segments as sg
        real = sg.SegmentedChannel._record
        seen = {"n": 0}

        def rec(self_, k, **fields):
            if k == kind:
                seen["n"] += 1
                if seen["n"] == nth:
                    raise SimulatedCrash(k)
            return real(self_, k, **fields)
        return mock.patch.object(sg.SegmentedChannel, "_record", rec)

    def _crash_on_method(self, name, nth=2):
        from core.body.afferent import segments as sg
        real = getattr(sg.SegmentedChannel, name)
        seen = {"n": 0}

        def wrapped(self_, *a, **k):
            seen["n"] += 1
            if seen["n"] == nth:
                raise SimulatedCrash(name)
            return real(self_, *a, **k)
        return mock.patch.object(sg.SegmentedChannel, name, wrapped)

    def test_crash_after_seal_before_open(self):
        self._crash_then_recover(self._crash_on_record("segment.opened@1", nth=2))

    def test_crash_before_archival_starts(self):
        self._crash_then_recover(self._crash_on_method("archive", nth=2))

    def test_crash_with_a_partial_archive_tempfile(self):
        self._crash_then_recover(self._crash_on_method("_verify_archive", nth=2))

    def test_crash_before_the_archive_is_renamed(self):
        from core.body.afferent import segments as sg
        real, seen = os.replace, {"n": 0}

        def rep(a, b):
            if str(a).endswith(".zst.tmp"):
                seen["n"] += 1
                if seen["n"] == 2:
                    raise SimulatedCrash("replace")
            return real(a, b)
        self._crash_then_recover(mock.patch.object(sg.os, "replace", rep))

    def test_crash_after_rename_before_the_archive_is_recorded(self):
        self._crash_then_recover(self._crash_on_method("_record_archived", nth=2))

    def test_crash_after_archive_recorded_before_removal(self):
        self._crash_then_recover(self._crash_on_method("_remove_original", nth=2))

    def test_crash_after_removal_before_it_is_recorded(self):
        self._crash_then_recover(self._crash_on_record("segment.original_removed@1", nth=2))

    def test_crash_while_appending_the_seal(self):
        self._crash_then_recover(self._crash_on_record("segment.sealed@1", nth=3))


class VerificationIsByContentNotLength(_Tmp):
    def test_a_same_length_corrupt_archive_is_refused_and_the_original_kept(self):
        from compression import zstd
        real_open = zstd.open

        class Flip:
            def __init__(self, fh):
                self.fh = fh
            def write(self, b):
                b = bytes(b)
                return self.fh.write(b[:-2] + bytes([b[-2] ^ 1]) + b[-1:] if len(b) > 2 else b)
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return self.fh.__exit__(*a)

        def flipping(path, mode="rb", **kw):
            fh = real_open(path, mode, **kw)
            return Flip(fh) if "w" in mode else fh
        s = self.sink()
        with mock.patch.object(zstd, "open", flipping):
            for n in range(200):
                s.write(_rec(n))
        self.assertFalse([e for e in self.manifest() if e["kind"] == "segment.archived@1"])
        self.assertTrue([e for e in self.manifest() if e["kind"] == "segment.archive_failed@1"])
        self.assertEqual(_plain_and_archived_lines(self.dir), [_line(n) for n in range(200)])


class RecoveryEdgeCases(_Tmp):
    def _fill(self, n=300):
        s = self.sink()
        for k in range(n):
            s.write(_rec(k))
        return s

    def test_a_stray_temp_archive_is_removed_on_recovery(self):
        from core.body.afferent import segments as sg
        self._fill()
        junk = self.dir / "records.000001.jsonl.zst.tmp"
        junk.write_bytes(b"not a finished archive")
        sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        self.assertFalse(junk.exists())
        self.assertEqual(_plain_and_archived_lines(self.dir), [_line(k) for k in range(300)])

    def test_an_unrecorded_corrupt_archive_is_never_trusted(self):
        """Crash after the archive was renamed into place but before it was recorded, and
        the archive is then damaged: recovery must keep the original and drop the archive."""
        from core.body.afferent import segments as sg
        real = sg.SegmentedChannel._record_archived
        seen = {"n": 0}

        def crash(self_, *a, **k):
            seen["n"] += 1
            if seen["n"] == 2:
                raise SimulatedCrash("record_archived")
            return real(self_, *a, **k)
        s = self.sink()
        n = 0
        with mock.patch.object(sg.SegmentedChannel, "_record_archived", crash):
            try:
                while n < 400:
                    s.write(_rec(n)); n += 1
            except SimulatedCrash:
                pass
        victims = sorted(self.dir.glob("records.*.jsonl.zst"))
        unrecorded = [p for p in victims if (self.dir / p.name[:-4]).exists()]
        self.assertTrue(unrecorded, "expected an archive next to its original")
        bad = unrecorded[0]
        data = bytearray(bad.read_bytes()); data[len(data) // 2] ^= 0xFF; bad.write_bytes(bytes(data))
        sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        self.assertTrue((self.dir / bad.name[:-4]).exists(), "the original must be kept")
        idx = int(bad.name.split(".")[1])
        self.assertFalse([e for e in self.manifest() if e["kind"] == "segment.archived@1" and e["index"] == idx],
                         "a corrupt archive must never be recorded as verified")
        self.assertNotEqual(bad.exists() and bad.read_bytes(), bytes(data), "the corrupt archive is dropped")
        self.assertEqual(_plain_and_archived_lines(self.dir)[:n], [_line(k) for k in range(n)])


class OrganWiring(_Tmp):
    """The organ's own writers: every channel record (including segment/unit records written
    via _append) follows rollover, and every ref names the segment holding its record."""

    def setUp(self):
        super().setUp()
        self.carrier = self.root.parent.parent / "config" / "body" / "node_id"
        self.carrier.parent.mkdir(parents=True)
        self.carrier.write_text("n" * 32 + "\n")
        p = mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "shadow"})
        p.start()
        self.addCleanup(p.stop)
        import shutil
        shutil.rmtree(self.dir)
        self.o = mp.ShadowOrgan(root=self.root, carrier=self.carrier)
        self.o.register()
        self.o.bus.open()

    def test_append_records_follow_rollover_and_never_touch_a_sealed_legacy_file(self):
        o = self.o
        for k in range(60):
            o._append(o.p["channels"]["proc"], _rec(k))
        legacy = o.p["channels"]["proc"]
        sealed = [e for e in self.manifest() if e["kind"] == "segment.sealed@1" and e["index"] == 0]
        self.assertTrue(sealed, "the legacy segment must have been sealed by _append traffic")
        self.assertEqual(hashlib.sha256(legacy.read_bytes()).hexdigest(), sealed[0]["sha256"],
                         "nothing may be appended to a sealed segment")

    def test_every_ref_resolves_to_its_record_after_rollovers(self):
        from core.body.afferent import ref as rf
        o = self.o
        with mock.patch.dict(mp.CAPS, {"bytes": 4000}):
            for t in range(6):
                o.tick(now=float(t))
        refs = [json.loads(x) for x in (self.root / "bus" / "refs.jsonl").read_text().splitlines() if x.strip()]
        refs = [r for r in refs if r.get("content_location", {}).get("kind") == "jsonl_record"
                and "/proc/" in r["content_location"]["path"]]
        self.assertTrue(refs)
        self.assertTrue(any("records.0" in r["content_location"]["path"] for r in refs),
                        "rolled records must be located in their own segment")
        cwd = os.getcwd()
        bad = [r["evidence_id"] for r in refs if rf.resolve(r)[1] is not None]
        os.chdir(cwd)
        self.assertEqual(bad, [], "a ref failed to resolve to its record")
        o.close()


class ReadersAreHonest(_Tmp):
    def _fill(self, n=300):
        s = self.sink()
        for k in range(n):
            s.write(_rec(k))
        return s

    def test_a_segment_present_as_original_and_archive_is_read_once(self):
        from compression import zstd
        from core.body.afferent import segments as sg
        self._fill()
        # recreate an original next to its archive (the mid-archival state)
        a = next(e for e in self.manifest() if e["kind"] == "segment.archived@1")
        (self.dir / a["original_path"]).write_bytes(zstd.open(self.dir / a["archive_path"], "rb").read())
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(300)])

    def test_a_missing_segment_is_an_error_not_a_skip(self):
        from core.body.afferent import segments as sg
        self._fill()
        a = next(e for e in self.manifest() if e["kind"] == "segment.archived@1")
        (self.dir / a["archive_path"]).unlink()
        with self.assertRaises(sg.SegmentGapError):
            list(sg.iter_channel_lines(self.dir))

    def test_a_truncated_archive_is_never_read_as_complete(self):
        from core.body.afferent import segments as sg
        self._fill()
        a = next(e for e in self.manifest() if e["kind"] == "segment.archived@1")
        p = self.dir / a["archive_path"]
        p.write_bytes(p.read_bytes()[: max(1, p.stat().st_size // 2)])
        with self.assertRaises(Exception):
            list(sg.iter_channel_lines(self.dir))

    def test_a_ref_into_an_archived_segment_still_resolves(self):
        from core.body.afferent import ref as rf, segments as sg
        from core.body.senses import envelope as en
        s = self.sink()
        target = None
        for k in range(300):
            payload = {"n": k, "pad": "y" * 40}
            rec = {"kind": "proc.delta@2", "sequence": k, "segment_id": "seg_r3", "evidence_kind": "delta",
                   "payload": payload, "payload_sha256": en.es.payload_hash(payload),
                   "observed_mono": {"mono_ns": k, "clock_domain": "mono:x:y"},
                   "observed_wall": {"wall_utc": "2026-10-01T00:00:00Z"}, "event_id": "ev_%016x" % k}
            s.write(rec)
            if k == 3:
                target = (rec, str(s.last_path))
        rec, path = target
        self.assertFalse(Path(path).exists(), "the record's segment has been archived")
        eid, _, sha, *_ = rf._identity_of(rec)
        got, err = rf.resolve({"evidence_id": eid, "content_sha256": sha,
                               "content_location": {"kind": "jsonl_record", "path": path, "role": "locator_only"}})
        self.assertIsNone(err)
        self.assertEqual(got["event_id"], rec["event_id"])
        self.assertTrue(sg.locate_record_file(Path(path))[1])


class OrganRecoveryAcrossSegments(_Tmp):
    def test_the_latest_snapshot_is_found_in_an_archived_segment(self):
        """The snapshot lands in a ROLLED segment that is later archived (review F6)."""
        snap_kind = mp.SNAPSHOT_KIND["proc"]
        s = self.sink()
        for k in range(0, 60):
            s.write(_rec(k))
        s.write({"kind": snap_kind, "sequence": 60, "event_id": "ev_snap", "payload": {"processes": []}})
        snap_index = s.store.active_index()
        self.assertGreaterEqual(snap_index, 1)
        for k in range(61, 300):
            s.write(_rec(k))
        self.assertFalse(sg_path(self.dir, snap_index).exists(), "the snapshot's segment must be archived")
        recs, _ = mp.tail_since_last_snapshot_across_segments(self.dir, snap_kind)
        self.assertEqual(recs[0]["event_id"], "ev_snap")
        self.assertEqual([r["sequence"] for r in recs], list(range(60, 300)))


def real_decompress(arch):
    from compression import zstd
    with zstd.open(arch, "rb") as fh:
        return fh.read()


def sg_path(d, i):
    from core.body.afferent import segments as sg
    return sg.segment_path(d, i)


class ReviewFindings(_Tmp):
    """Regressions for the independent review of R3 (findings 1, 2, 7, 8, seal identity)."""

    def _fill(self, n=200):
        s = self.sink()
        for k in range(n):
            s.write(_rec(k))
        return s

    def test_a_torn_manifest_line_is_never_fatal_and_is_recorded(self):
        from core.body.afferent import segments as sg
        for tail in (b'{"kind": "segment.sealed@1", "ind', b"\0" * 37):
            with self.subTest(tail=tail[:8]):
                import shutil
                shutil.rmtree(self.dir); self.dir.mkdir()
                self._fill(100)
                with open(self.dir / "segments.jsonl", "ab") as fh:
                    fh.write(tail)                       # a crash mid-append
                s2 = mp.Sink(self.dir / "records.jsonl", self.root / "retention.jsonl", "proc")
                for k in range(100, 200):
                    s2.write(_rec(k))
                self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(200)])
                dmg = [e for e in self.manifest() if e["kind"] == "segment.manifest_damage@1"]
                self.assertEqual(len(dmg), 1, "the damage is recorded once")
                sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
                self.assertEqual(len([e for e in self.manifest() if e["kind"] == "segment.manifest_damage@1"]), 1,
                                 "and not re-recorded on every restart")

    def test_a_lost_manifest_never_replaces_archived_history(self):
        from core.body.afferent import segments as sg
        self._fill(100)
        archives_before = {p.name: p.read_bytes() for p in self.dir.glob("*.zst")}
        self.assertTrue(archives_before)
        (self.dir / "segments.jsonl").rename(self.dir.parent / "segments.moved-aside.jsonl")
        s2 = mp.Sink(self.dir / "records.jsonl", self.root / "retention.jsonl", "proc")
        for k in range(100, 160):
            s2.write(_rec(k))
        for name, data in archives_before.items():
            self.assertEqual((self.dir / name).read_bytes(), data, f"{name} was overwritten")
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(160)])

    def test_an_existing_archive_is_never_overwritten(self):
        from core.body.afferent import segments as sg
        s = self.sink()
        for k in range(30):
            s.write(_rec(k))
        i = s.store.active_index()
        self.assertGreaterEqual(i, 1)
        squatter = sg.archive_path(self.dir, i)
        squatter.write_bytes(b"pre-existing archive bytes")
        for k in range(30, 200):
            s.write(_rec(k))
        self.assertEqual(squatter.read_bytes(), b"pre-existing archive bytes")
        fails = [e for e in self.manifest() if e["kind"] == "segment.archive_failed@1" and e["index"] == i]
        self.assertTrue(fails and "never overwritten" in fails[0]["reason"])
        self.assertTrue(sg.segment_path(self.dir, i).exists(), "the original is kept")

    def test_a_recorded_gap_does_not_wedge_recovery_reads_but_an_unrecorded_one_raises(self):
        from core.body.afferent import segments as sg
        self._fill(300)
        victim = next(e for e in self.manifest() if e["kind"] == "segment.original_removed@1")
        (self.dir / sg.archive_path(self.dir, victim["index"]).name).unlink()
        with self.assertRaises(sg.SegmentGapError):
            list(sg.iter_channel_lines(self.dir, allow_recorded_gaps=True))
        sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")       # recovery records the loss
        missing = [e for e in self.manifest() if e["kind"] == "segment.missing@1"]
        self.assertEqual([e["index"] for e in missing], [victim["index"]])
        with self.assertRaises(sg.SegmentGapError):
            list(sg.iter_channel_lines(self.dir))                         # strict by default
        lines = list(sg.iter_channel_lines(self.dir, allow_recorded_gaps=True))
        self.assertTrue(lines and len(lines) < 300)

    def _damage_line(self, predicate, replacement=None):
        """Overwrite one manifest line in place (same length) — older-line damage, not a torn tail."""
        f = self.dir / "segments.jsonl"
        lines = f.read_bytes().splitlines(keepends=True)
        k = next(n for n, l in enumerate(lines) if l.strip() and predicate(json.loads(l)))
        body = len(lines[k]) - 1
        lines[k] = (replacement.ljust(body).encode() if replacement else b"\0" * body) + b"\n"
        f.write_bytes(b"".join(lines))
        return k

    def test_damage_to_an_older_seal_line_is_never_fatal(self):
        """Review 2 F1: a NUL-damaged seal line of a REMOVED segment, mid-manifest."""
        from core.body.afferent import segments as sg
        self._fill(200)
        self._damage_line(lambda e: e["kind"] == "segment.sealed@1" and e["index"] == 1)
        s2 = mp.Sink(self.dir / "records.jsonl", self.root / "retention.jsonl", "proc")
        for k in range(200, 260):
            s2.write(_rec(k))
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(260)])
        self.assertFalse([e for e in self.manifest() if e.get("phase") == "recovery_step"],
                         "the damage must be handled by recovery itself, not caught as a failed step")

    def test_damage_to_a_seal_line_of_a_sealed_unarchived_segment_leaves_its_files_alone(self):
        from core.body.afferent import segments as sg
        from compression import zstd
        real_open = zstd.open

        def broken(path, mode="rb", **kw):
            if "w" in mode:
                raise OSError("disk full")
            return real_open(path, mode, **kw)
        s = self.sink()
        with mock.patch.object(zstd, "open", broken):
            for k in range(100):
                s.write(_rec(k))
        self._damage_line(lambda e: e["kind"] == "segment.sealed@1" and e["index"] == 1)
        sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        self.assertTrue(sg.segment_path(self.dir, 1).exists())
        self.assertEqual(len([e for e in self.manifest() if e["kind"] == "segment.seal_unknown@1"]), 1)
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(100)])

    def test_well_formed_json_with_bad_values_is_damage_not_a_crash(self):
        """Review 2 F2."""
        from core.body.afferent import segments as sg
        self._fill(100)
        for bad in ('{"kind":"segment.sealed@1","index":null}', '{"kind":"segment.archived@1","index":1}',
                    '{"kind":"segment.sealed@1","index":true,"sha256":"x","bytes":1}'):
            with open(self.dir / "segments.jsonl", "a") as fh:
                fh.write(bad + "\n")
        sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        dmg = [e for e in self.manifest() if e["kind"] == "segment.manifest_damage@1"]
        self.assertEqual(sum(len(e["offsets"]) for e in dmg), 3)

    def test_a_failing_archive_is_quarantined_never_deleted(self):
        """Review 2 F3: a transient read error must not destroy the only good copy."""
        from core.body.afferent import segments as sg
        self._fill(200)
        a = next(e for e in self.manifest() if e["kind"] == "segment.archived@1")
        arch = self.dir / a["archive_path"]
        good = arch.read_bytes()
        # the state of a crash after archived@1 but before the original was removed
        (self.dir / a["original_path"]).write_bytes(real_decompress(arch))
        f = self.dir / "segments.jsonl"
        f.write_bytes(b"".join(l for l in f.read_bytes().splitlines(keepends=True)
                               if not (l.strip() and json.loads(l)["kind"] == "segment.original_removed@1"
                                       and json.loads(l)["index"] == a["index"])))
        real = sg._sha_archive_content
        calls = {"n": 0}

        def flaky(path):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError(5, "EIO")
            return real(path)
        with mock.patch.object(sg, "_sha_archive_content", flaky):
            sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        q = list(self.dir.glob(a["archive_path"] + ".quarantine.*"))
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0].read_bytes(), good, "the quarantined archive keeps its exact bytes")
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(200)])

    def test_an_invalid_recorded_archive_with_no_original_is_recorded_missing_once(self):
        """Review 2 F5."""
        from core.body.afferent import segments as sg
        self._fill(200)
        a = next(e for e in self.manifest() if e["kind"] == "segment.archived@1")
        idx = a["index"]
        # an archived segment whose removal was never recorded, original gone, archive corrupt
        f = self.dir / "segments.jsonl"
        f.write_bytes(b"".join(l for l in f.read_bytes().splitlines(keepends=True)
                               if not (l.strip() and json.loads(l)["kind"] == "segment.original_removed@1"
                                       and json.loads(l)["index"] == idx)))
        (self.dir / a["archive_path"]).write_bytes(b"corrupt")
        for _ in range(3):
            sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        self.assertEqual(len([e for e in self.manifest() if e["kind"] == "segment.missing@1" and e["index"] == idx]), 1)

    def test_a_lost_manifest_right_after_the_legacy_seal_never_reopens_the_legacy_file(self):
        """Review 2 nit: the next segment file exists from the moment of the seal."""
        legacy = self.dir / "records.jsonl"
        legacy.write_bytes(b"".join(_line(k) for k in range(5)))        # under the cap
        s = self.sink()
        s.store.rollover()                    # sealed; crash before the first record reaches segment 1
        before = legacy.read_bytes()
        self.assertTrue((self.dir / "records.000001.jsonl").exists())
        (self.dir / "segments.jsonl").unlink()
        s2 = mp.Sink(self.dir / "records.jsonl", self.root / "retention.jsonl", "proc")
        s2.write({"kind": "x", "sequence": 1, "event_id": "ev_short"})
        self.assertEqual(legacy.read_bytes(), before, "a sealed legacy file must never be appended to")

    def test_a_failing_recovery_step_never_stops_the_channel_from_opening(self):
        """Review 3 M1: an OSError inside one segment's recovery is recorded; the store opens."""
        from core.body.afferent import segments as sg
        self._fill(200)
        a = next(e for e in self.manifest() if e["kind"] == "segment.archived@1")
        (self.dir / a["original_path"]).write_bytes(real_decompress(self.dir / a["archive_path"]))
        f = self.dir / "segments.jsonl"
        f.write_bytes(b"".join(l for l in f.read_bytes().splitlines(keepends=True)
                               if not (l.strip() and json.loads(l)["kind"] == "segment.original_removed@1"
                                       and json.loads(l)["index"] == a["index"])))
        with mock.patch.object(sg.SegmentedChannel, "_remove_original", side_effect=PermissionError("EACCES")):
            s2 = mp.Sink(self.dir / "records.jsonl", self.root / "retention.jsonl", "proc")
        self.assertTrue(s2.write(_rec(200)))
        fails = [e for e in self.manifest() if e["kind"] == "segment.archive_failed@1" and e["phase"] == "recovery_step"]
        self.assertTrue(fails and fails[0]["original_present"])
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(201)])

    def test_only_the_active_nonempty_segment_can_be_sealed(self):
        """Review 3 L1 + L2."""
        s = self._fill(200)
        active = s.store.active_index()
        with self.assertRaises(ValueError):
            s.store.rollover(1)
        self.assertEqual(s.store.active_index(), active)
        s.store.rollover()                                  # seals the non-empty active one
        n = s.store.active_index()
        s.store.rollover()                                  # the new active segment is empty
        self.assertEqual(s.store.active_index(), n, "an empty segment is never sealed")
        self.assertFalse([e for e in self.manifest() if e["kind"] == "segment.sealed@1" and e["bytes"] == 0])

    def test_an_identical_archival_failure_is_recorded_once(self):
        """Review 3 L3: a sealed segment whose bytes no longer match its seal."""
        from core.body.afferent import segments as sg
        from compression import zstd
        real_open = zstd.open

        def broken(path, mode="rb", **kw):
            if "w" in mode:
                raise OSError("disk full")
            return real_open(path, mode, **kw)
        s = self.sink()
        with mock.patch.object(zstd, "open", broken):
            for k in range(60):
                s.write(_rec(k))
        with open(sg.segment_path(self.dir, 1), "ab") as fh:
            fh.write(b"tampered\n")
        for _ in range(3):
            sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        changed = [e for e in self.manifest() if e["kind"] == "segment.archive_failed@1" and e["index"] == 1
                   and "changed after sealing" in e["reason"]]
        self.assertEqual(len(changed), 1)
        self.assertTrue(sg.segment_path(self.dir, 1).exists())

    def test_a_negative_index_is_damage(self):
        """Review 3 L4."""
        from core.body.afferent import segments as sg
        self._fill(60)
        with open(self.dir / "segments.jsonl", "a") as fh:
            fh.write('{"kind":"segment.sealed@1","index":-3,"sha256":"x","bytes":1}\n')
        st = sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        self.assertGreaterEqual(st.active_index(), 1)
        self.assertTrue([e for e in self.manifest() if e["kind"] == "segment.manifest_damage@1"])

    def test_concurrent_writers_announce_each_rollover_once_and_get_their_own_path(self):
        """Review 3 L5: the shutdown writer can race the unit thread on one channel."""
        import threading
        from core.body.afferent import segments as sg
        s = self.sink()
        bad = []

        def worker(base):
            for k in range(base, base + 150):
                p = s.write(_rec(k))
                if _line(k) not in p.read_bytes().splitlines(keepends=True):
                    bad.append(k)
        th = [threading.Thread(target=worker, args=(b,)) for b in (0, 1000, 2000)]
        [x.start() for x in th]
        [x.join() for x in th]
        self.assertEqual(bad, [], "a returned path did not hold its record")
        seals = [e for e in self.manifest() if e["kind"] == "segment.sealed@1"]
        notes = [json.loads(x) for x in (self.root / "retention.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(len(notes), len(seals))
        got = sorted(sg.iter_channel_lines(self.dir))
        self.assertEqual(got, sorted(_line(k) for b in (0, 1000, 2000) for k in range(b, b + 150)))

    def test_a_record_is_never_lost_when_archival_and_its_cleanup_both_fail(self):
        """Review 4 Medium: zstd failure + an unremovable temp file during a rollover."""
        from compression import zstd
        from core.body.afferent import segments as sg
        real_open, real_unlink = zstd.open, Path.unlink

        def broken(path, mode="rb", **kw):
            if "w" in mode:
                Path(path).write_bytes(b"partial")
                raise OSError("disk full")
            return real_open(path, mode, **kw)

        def unlink(self_, *a, **k):
            if self_.name.endswith(".zst.tmp"):
                raise PermissionError("EACCES")
            return real_unlink(self_, *a, **k)
        s = self.sink()
        with mock.patch.object(zstd, "open", broken), mock.patch.object(Path, "unlink", unlink):
            for k in range(100):
                self.assertTrue(s.write(_rec(k)))
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(100)])
        sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")       # recovery cleans and archives
        self.assertFalse(list(self.dir.glob("*.tmp")))
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(100)])

    def test_archive_itself_never_raises_when_temp_cleanup_fails(self):
        """Inner layer: archive() contains a temp-file cleanup failure."""
        from compression import zstd
        from core.body.afferent import segments as sg
        real_open, real_unlink = zstd.open, Path.unlink

        def broken(path, mode="rb", **kw):
            if "w" in mode:
                Path(path).write_bytes(b"partial")
                raise OSError("disk full")
            return real_open(path, mode, **kw)
        s = self.sink()
        with mock.patch.object(zstd, "open", broken):
            for k in range(60):
                s.write(_rec(k))
        failed = next(e["index"] for e in self.manifest() if e["kind"] == "segment.archive_failed@1")
        store = s.store
        store._st[failed].pop("last_failure", None)

        def unlink(self_, *a, **k):
            if self_.name.endswith(".zst.tmp"):
                raise PermissionError("EACCES")
            return real_unlink(self_, *a, **k)
        with mock.patch.object(zstd, "open", broken), mock.patch.object(Path, "unlink", unlink):
            self.assertFalse(store.archive(failed))           # returns, never raises
        self.assertTrue(sg.segment_path(self.dir, failed).exists())

    def test_an_exception_from_archival_never_costs_the_triggering_record(self):
        """Outer layer: whatever archive() raises, the rollover still lands the record."""
        from core.body.afferent import segments as sg
        s = self.sink()
        with mock.patch.object(sg.SegmentedChannel, "archive", side_effect=RuntimeError("archival broke")):
            for k in range(100):
                self.assertTrue(s.write(_rec(k)))
        self.assertEqual(list(sg.iter_channel_lines(self.dir)), [_line(k) for k in range(100)])

    def test_a_persistent_recovery_step_failure_is_recorded_once(self):
        from core.body.afferent import segments as sg
        from compression import zstd
        real_open = zstd.open

        def broken(path, mode="rb", **kw):
            if "w" in mode:
                raise OSError("disk full")
            return real_open(path, mode, **kw)
        s = self.sink()
        with mock.patch.object(zstd, "open", broken):
            for k in range(60):
                s.write(_rec(k))
        with mock.patch.object(sg.SegmentedChannel, "archive", side_effect=RuntimeError("persistent")):
            for _ in range(3):
                sg.SegmentedChannel(self.dir, cap_bytes=1500, name="proc")
        rows = [e for e in self.manifest() if e.get("phase") == "recovery_step"]
        self.assertEqual(len(rows), len({e["index"] for e in rows}), "one row per segment, not per open")

    def test_a_ref_to_a_corrupt_or_vanished_archive_is_unresolvable_not_an_exception(self):
        from core.body.afferent import ref as rf, segments as sg
        self._fill(200)
        a = next(e for e in self.manifest() if e["kind"] == "segment.archived@1")
        ref = {"evidence_id": "ev_x", "content_sha256": "0" * 64,
               "content_location": {"kind": "jsonl_record", "path": str(self.dir / a["original_path"])}}
        (self.dir / a["archive_path"]).write_bytes(b"\x28\xb5\x2f\xfd garbage")
        self.assertEqual(rf.resolve(ref), (None, rf.REFERENCE_UNRESOLVABLE))
        with mock.patch.object(sg, "locate_record_file", return_value=(self.dir / "gone.zst", True)):
            (self.dir / a["archive_path"]).unlink()
            self.assertEqual(rf.resolve(ref), (None, rf.REFERENCE_UNRESOLVABLE))

    def test_seal_records_first_and_last_record_identity(self):
        self._fill(100)
        for e in (e for e in self.manifest() if e["kind"] == "segment.sealed@1" and e["bytes"]):
            self.assertEqual(e["first_record"]["kind"], "proc.delta@2")
            self.assertLessEqual(e["first_record"]["sequence"], e["last_record"]["sequence"])

    def test_rollover_records_how_long_the_loop_was_blocked(self):
        self._fill(100)
        notes = [json.loads(x) for x in (self.root / "retention.jsonl").read_text().splitlines() if x.strip()]
        self.assertTrue(all(isinstance(n["rollover_wall_s"], float) for n in notes))

    def test_the_organ_starts_with_an_over_cap_legacy_file_and_keeps_recording(self):
        """The live shape: proc/records.jsonl already beyond the cap at first R3 start."""
        from core.body.afferent import segments as sg
        legacy = self.dir / "records.jsonl"
        legacy.write_bytes(b"".join(_line(k) for k in range(100)))
        before = hashlib.sha256(legacy.read_bytes()).hexdigest()
        carrier = self.root.parent.parent / "config" / "body" / "node_id"
        carrier.parent.mkdir(parents=True); carrier.write_text("n" * 32 + "\n")
        with mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "shadow"}):
            o = mp.ShadowOrgan(root=self.root, carrier=carrier); o.register(); o.bus.open()
            o.tick(now=0.0); o.tick(now=1.0)
            o.close()
        self.assertEqual(hashlib.sha256(legacy.read_bytes()).hexdigest(), before)
        seal0 = [e for e in self.manifest() if e["kind"] == "segment.sealed@1" and e["index"] == 0]
        self.assertEqual(seal0[0]["sha256"], before)
        lines = list(sg.iter_channel_lines(self.dir))
        self.assertEqual(lines[:100], [_line(k) for k in range(100)])
        self.assertGreater(len(lines), 100, "the organ kept recording past the legacy cap")


if __name__ == "__main__":
    unittest.main()
