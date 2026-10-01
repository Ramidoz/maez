"""Segmented, append-only sensor channel storage with lossless archival (R3).

A body channel used to be one file, ``<root>/<ch>/records.jsonl``, whose writer stopped
persisting for good once it reached the byte cap (``retention.cap@1``). From R3 a channel is
a sequence of segments:

    index 0   records.jsonl            the legacy file; NEVER moved, renamed, compressed or
                                       removed (its path and bytes are pinned by external
                                       evidence: S7 historical NUL ranges, prefix-hash checks,
                                       and every existing afferent ref locator)
    index n   records.%06d.jsonl       rolled segments; the highest unsealed one is ACTIVE and
                                       always plain JSONL
              records.%06d.jsonl.zst   the lossless archive of a sealed segment n >= 1

``segments.jsonl`` in the channel directory is an append-only manifest. Events:

    segment.sealed@1           index, path, bytes, sha256 of the exact sealed bytes, and the
                               first/last record identity (kind, sequence, event_id)
    segment.opened@1           index, path
    segment.archived@1         index, original_path/bytes/sha256, archive_path/bytes/sha256,
                               codec, codec_version, level, verified_roundtrip
    segment.original_removed@1 index, original_path, archive_sha256
    segment.archive_failed@1   index, phase, reason (the original is kept; recording continues)
    segment.archive_invalidated@1  a recorded archive later failed verification
    segment.archive_quarantined@1  an archive that failed verification, renamed aside
                               (``*.zst.quarantine.<ns>``), never deleted
    segment.archive_exempt@1   index 0 and why it is never archived
    segment.missing@1          a segment absent as both original and valid archive
    segment.seal_unknown@1     a segment whose seal record is unreadable; its files are left alone
    segment.manifest_damage@1  unparsable or malformed manifest lines, by byte offset

Rules:
  * Only a SEALED segment is ever compressed; the active segment stays ordinary.
  * An original is removed only after its archive has been written, renamed into place,
    recorded, and re-verified to decompress to the exact sealed bytes (length + sha256).
  * An existing archive is never overwritten or deleted (a failing one is quarantined), and the active index is never below a segment
    that exists on disk, so a lost or damaged manifest cannot cause history to be replaced.
  * No record is rewritten: archival is byte-exact, and every reader yields the same
    logical history whether a segment is active, sealed, or archived.
  * Every step is recoverable: ``recover()`` reconciles the manifest with the files after a
    crash at any point, without losing or duplicating history. A torn manifest line is
    skipped and recorded, never fatal.
  * All hashing and (de)compression is streamed (the body unit runs under MemoryMax=512M);
    manifest state is held in memory (single writer), so a write does not re-read history.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from core.body.afferent import io as iso

LEGACY_NAME = "records.jsonl"
MANIFEST_NAME = "segments.jsonl"
CODEC = "zstd"
LEVEL = 10
CHUNK = 1 << 20
_ROLLED_RE = re.compile(r"^records\.(\d{6,})\.jsonl$")
_ARCHIVE_RE = re.compile(r"^records\.(\d{6,})\.jsonl\.zst$")
QUARANTINE_SUFFIX = ".quarantine"


def _codec_version() -> str:
    from compression import zstd
    return ".".join(str(x) for x in zstd.zstd_version_info)


def segment_path(channel_dir: Path, index: int) -> Path:
    return Path(channel_dir) / (LEGACY_NAME if index == 0 else "records.%06d.jsonl" % index)


def archive_path(channel_dir: Path, index: int) -> Path:
    return Path(channel_dir) / ("records.%06d.jsonl.zst" % index)


def segment_index_of(path: Path) -> int:
    p = Path(path)
    if p.name == LEGACY_NAME:
        return 0
    m = _ROLLED_RE.match(p.name)
    if not m:
        raise ValueError(f"not a channel segment path: {p}")
    return int(m.group(1))


def _disk_indices(d: Path) -> tuple[set[int], set[int]]:
    """(indices with a plain file, indices with an archive) — strict names only."""
    plain, arch = set(), set()
    if not d.exists():
        return plain, arch
    for p in d.iterdir():
        if p.name == LEGACY_NAME:
            plain.add(0)
        elif m := _ROLLED_RE.match(p.name):
            plain.add(int(m.group(1)))
        elif m := _ARCHIVE_RE.match(p.name):
            arch.add(int(m.group(1)))
    return plain, arch


def _sha_file(path: Path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def _sha_archive_content(path: Path) -> tuple[str, int]:
    """sha256 and length of the DECOMPRESSED content of an archive (streamed)."""
    from compression import zstd
    h, n = hashlib.sha256(), 0
    with zstd.open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def _fsync_dir(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _identity(line: bytes) -> dict | None:
    try:
        r = json.loads(line.strip(b"\0 \n"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(r, dict):
        return None
    return {"kind": r.get("kind"), "sequence": r.get("sequence"), "event_id": r.get("event_id")}


def _first_last_identity(path: Path) -> tuple[dict | None, dict | None]:
    """Identity of the first and last record lines (bounded reads, never the whole file)."""
    with open(path, "rb") as fh:
        first = _identity(fh.readline(1 << 22))
        size = fh.seek(0, os.SEEK_END)
        back = min(size, 1 << 22)
        fh.seek(size - back)
        tail = fh.read(back).rstrip(b"\n").rsplit(b"\n", 1)[-1]
    return first, _identity(tail)


def read_manifest(manifest: Path) -> tuple[list[dict], list[int]]:
    """(events, byte offsets of unparsable lines). A torn or NUL-filled line never raises."""
    if not manifest.exists():
        return [], []
    events, damaged, off = [], [], 0
    with open(manifest, "rb") as fh:
        for raw in fh:
            s = raw.strip(b"\0 \n\r\t")
            if not s and b"\0" in raw:
                damaged.append(off)                     # a NUL-filled region is damage, not a blank line
            elif s:
                try:
                    ev = json.loads(s)
                    if not _valid_event(ev):
                        raise ValueError("not a well-formed manifest event")
                    events.append(ev)
                except (ValueError, UnicodeDecodeError):
                    damaged.append(off)
            off += len(raw)
    return events, damaged


_REQUIRED = {
    "segment.sealed@1": {"sha256": str, "bytes": int},
    "segment.archived@1": {"archive_sha256": str, "original_sha256": str, "original_bytes": int},
}


def _valid_event(ev) -> bool:
    if not isinstance(ev, dict) or not isinstance(ev.get("kind"), str):
        return False
    i = ev.get("index")
    if not isinstance(i, int) or isinstance(i, bool):
        return False
    if i < 0 and not (i == -1 and ev["kind"] == "segment.manifest_damage@1"):
        return False
    for field, typ in _REQUIRED.get(ev["kind"], {}).items():
        v = ev.get(field)
        if not isinstance(v, typ) or isinstance(v, bool):
            return False
    return True


def _apply(st: dict[int, dict], ev: dict) -> None:
    i = int(ev["index"])
    s = st.setdefault(i, {"status": None})
    k = ev["kind"]
    if k == "segment.opened@1":
        if s["status"] is None:
            s["status"] = "opened"
    elif k == "segment.sealed@1":
        s.update(status="sealed", sealed=ev)
    elif k == "segment.archived@1":
        s.update(status="archived", archived=ev)
    elif k == "segment.archive_invalidated@1":
        s.update(status="sealed", archived=None)
    elif k == "segment.original_removed@1":
        s.update(status="removed")
    elif k == "segment.archive_failed@1":
        s.update(last_failure=ev)
    elif k == "segment.archive_exempt@1":
        s.update(exempt=ev)
    elif k == "segment.missing@1":
        s.update(missing=ev)
    elif k == "segment.seal_unknown@1":
        s.update(seal_unknown=True)
    elif k == "segment.manifest_damage@1":
        s.setdefault("damage_offsets", set()).update(ev.get("offsets") or [])


class ArchiveVerificationError(RuntimeError):
    pass


class SegmentedChannel:
    """One channel's segmented store. Single writer (the body shadow unit)."""

    def __init__(self, channel_dir: Path, *, cap_bytes: int, name: str = ""):
        self.dir = Path(channel_dir)
        self.cap = int(cap_bytes)
        self.name = name or self.dir.name
        self.manifest = self.dir / MANIFEST_NAME
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()                  # close() may write while a thread is mid-rollover
        with self._lock:
            self._load()
            self.recover()

    # -------------------------------------------------------------- manifest

    def _load(self) -> None:
        events, damaged = read_manifest(self.manifest)
        self._st: dict[int, dict] = {}
        for ev in events:
            _apply(self._st, ev)
        self._damaged = damaged

    def _record(self, kind: str, **fields) -> None:
        # a torn tail (crash mid-append) is terminated first, so it can never swallow this line
        if self.manifest.exists() and self.manifest.stat().st_size:
            with open(self.manifest, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    iso.append_durably(self.manifest, "\n")
        ev = dict(kind=kind, channel=self.name, at_unix=time.time(), **fields)
        iso.append_durably(self.manifest, json.dumps(ev, sort_keys=True) + "\n")
        _apply(self._st, ev)

    def _state(self) -> dict[int, dict]:
        return self._st

    def _quarantine(self, arch: Path, i: int, reason: str) -> None:
        """An archive that fails verification is set aside, never deleted: a transient read
        error must not destroy what may be the only correct copy of a segment."""
        q = arch.with_name(f"{arch.name}{QUARANTINE_SUFFIX}.{time.time_ns()}")
        os.replace(arch, q)
        _fsync_dir(self.dir)
        self._record("segment.archive_quarantined@1", index=i, archive_path=arch.name, quarantine_path=q.name,
                     reason=reason)

    @staticmethod
    def _seal_of(s: dict) -> dict | None:
        """The recorded seal, or the archived@1 record's original identity when the seal line
        itself was damaged; None when neither survives."""
        if s.get("sealed"):
            return s["sealed"]
        a = s.get("archived")
        if a:
            return {"sha256": a["original_sha256"], "bytes": a["original_bytes"]}
        return None

    # -------------------------------------------------------------- recovery

    def recover(self) -> None:
        """Reconcile files with the manifest after a crash at any step (idempotent).

        Never deletes an original unless its archive is recorded AND re-verified; never
        raises on a bad archive or a damaged manifest line."""
        st = self._st
        known = set(st.get(-1, {}).get("damage_offsets", set()))
        fresh = [o for o in self._damaged if o not in known]
        if fresh:
            self._record("segment.manifest_damage@1", index=-1, offsets=fresh,
                         note="unparsable manifest line(s) skipped; segment files remain authoritative")
        if self.dir.joinpath(LEGACY_NAME).exists() and "exempt" not in st.get(0, {}):
            self._record_legacy_exempt()
        # an unfinished archive temp file is ours and unproven (never an original): drop it
        for tmp in self.dir.glob("records.*.jsonl.zst.tmp"):
            try:
                tmp.unlink()
            except OSError:
                pass                                   # retried on the next open; never read
        for i, s in sorted(st.items()):
            try:
                self._recover_one(i, s)
            except Exception as e:
                # one damaged segment never stops the channel from opening (an unwritable
                # manifest still does: nothing could be recorded, so opening would be dishonest)
                reason = f"{type(e).__name__}: {e}"
                last = s.get("last_failure") or {}
                if (last.get("phase"), last.get("reason")) != ("recovery_step", reason):
                    self._record("segment.archive_failed@1", index=i, phase="recovery_step",
                                 original_present=segment_path(self.dir, i).exists(), reason=reason)
        self._active = self._compute_active()
        for i, s in sorted(st.items()):
            # a segment below the active one that only ever shows as opened lost its seal line
            if 0 < i < self._active and s.get("status") == "opened" and not s.get("seal_unknown"):
                self._record("segment.seal_unknown@1", index=i,
                             reason="seal record unreadable; segment left plain and untouched")
        if self._active > 0 and self._active not in st:
            self._record("segment.opened@1", index=self._active, path=segment_path(self.dir, self._active).name,
                         note="opened by recovery")

    # -------------------------------------------------------------- writing

    def _recover_one(self, i: int, s: dict) -> None:
        if i <= 0 or s.get("status") not in ("sealed", "archived", "removed"):
            return
        orig, arch = segment_path(self.dir, i), archive_path(self.dir, i)
        if s["status"] == "removed":
            if not arch.exists() and "missing" not in s:
                self._record("segment.missing@1", index=i, reason="archive absent after original removal")
            return
        sealed = self._seal_of(s)
        if sealed is None:
            if "seal_unknown" not in s:
                self._record("segment.seal_unknown@1", index=i,
                             reason="seal record unreadable; files left untouched")
                s["seal_unknown"] = True
            return
        if s["status"] == "archived":
            if orig.exists():
                try:
                    self._verify_archive(arch, sealed)
                except ArchiveVerificationError as e:
                    if arch.exists():
                        self._quarantine(arch, i, f"recorded archive failed verification: {e}")
                    self._record("segment.archive_invalidated@1", index=i, reason=str(e))
                    self.archive(i)
                    return
                self._remove_original(i, orig, s["archived"]["archive_sha256"])
            elif "missing" in s:
                return
            elif arch.exists():
                # removed but the removal was never recorded: prove the archive, then record
                try:
                    self._verify_archive(arch, sealed)
                    self._record("segment.original_removed@1", index=i, original_path=orig.name,
                                 archive_sha256=s["archived"]["archive_sha256"])
                except ArchiveVerificationError as e:
                    self._record("segment.missing@1", index=i, reason=f"original absent; archive invalid: {e}")
            else:
                self._record("segment.missing@1", index=i, reason="neither original nor archive present")
            return
        # status sealed
        if not orig.exists():
            if "missing" in s:
                return
            if arch.exists():
                try:
                    self._verify_archive(arch, sealed)
                    self._record_archived(i, orig, arch, sealed)
                    self._record("segment.original_removed@1", index=i, original_path=orig.name,
                                 archive_sha256=_sha_file(arch)[0])
                except ArchiveVerificationError as e:
                    self._record("segment.missing@1", index=i, reason=f"original absent; archive invalid: {e}")
            else:
                self._record("segment.missing@1", index=i, reason="neither original nor archive present")
            return
        if arch.exists():
            try:
                self._verify_archive(arch, sealed)
            except ArchiveVerificationError as e:
                # an unrecorded archive that does not prove out is set aside, never trusted
                self._quarantine(arch, i, f"unrecorded archive failed verification: {e}")
                self._record("segment.archive_failed@1", index=i, phase="recovery", reason=str(e))
                return
            self._record_archived(i, orig, arch, sealed)
            try:
                self._verify_archive(arch, sealed)
                self._remove_original(i, orig, _sha_file(arch)[0])
            except ArchiveVerificationError as e:
                self._record("segment.archive_failed@1", index=i, phase="recovery_after_record", reason=str(e))
            return
        # sealed, original present, no archive yet: (re)try archival
        self.archive(i)

    def _compute_active(self) -> int:
        """One past the last sealed segment, and never below a segment present on disk: a
        lost or damaged manifest can never send new records into an existing segment's slot."""
        sealed_idx = [i for i, s in self._st.items() if s.get("sealed")]
        idx = max(sealed_idx) + 1 if sealed_idx else 0
        plain, arch = _disk_indices(self.dir)
        if arch:
            idx = max(idx, max(arch) + 1)
        if plain:
            hi = max(plain)
            # a plain segment whose seal is unrecorded is still the active one
            idx = max(idx, hi if "sealed" not in self._st.get(hi, {}) else hi + 1)
        return idx

    def active_index(self) -> int:
        return self._active

    def active_path(self) -> Path:
        return segment_path(self.dir, self.active_index())

    def append(self, line: str) -> Path:
        """Append one record line; roll over first if it would exceed the cap. Never refuses."""
        with self._lock:
            return self._append_locked(line)

    def _append_locked(self, line: str) -> Path:
        i = self.active_index()
        path = segment_path(self.dir, i)
        size = path.stat().st_size if path.exists() else 0
        if size > 0 and size + len(line.encode("utf-8")) > self.cap:
            self._rollover_locked(i)
            path = segment_path(self.dir, self._active)
        iso.append_durably(path, line)
        return path

    def rollover(self, i: int | None = None) -> int:
        """Seal the active segment and open the next. Returns the sealed index, or the active
        index unchanged when the active segment is empty (an empty segment is never sealed)."""
        with self._lock:
            i = self._active if i is None else i
            if i != self._active:
                raise ValueError(f"only the active segment ({self._active}) can be sealed, not {i}")
            path = segment_path(self.dir, i)
            if not path.exists() or path.stat().st_size == 0:
                return i                               # an empty segment is never sealed
            return self._rollover_locked(i)

    def _rollover_locked(self, i: int) -> int:
        path = segment_path(self.dir, i)
        first = last = None
        if path.exists():
            fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            sha, n = _sha_file(path)
            if n:
                first, last = _first_last_identity(path)
        else:
            sha, n = hashlib.sha256(b"").hexdigest(), 0
        self._record("segment.sealed@1", index=i, path=path.name, bytes=n, sha256=sha,
                     first_record=first, last_record=last)
        # the seal is the truth: nothing may be appended to segment i once it is recorded. The
        # next segment's file is created at once, so even a lost manifest can never point
        # the writer back at a sealed segment.
        self._active = i + 1
        nxt = segment_path(self.dir, i + 1)
        os.close(os.open(nxt, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC, 0o644))
        _fsync_dir(self.dir)
        if i == 0 and "exempt" not in self._st.get(0, {}):
            self._record_legacy_exempt()
        self._record("segment.opened@1", index=i + 1, path=nxt.name)
        if i >= 1:
            try:
                self.archive(i)
            except Exception:                          # archival is never allowed to cost a record:
                pass                                   # the original is kept; recover() retries it
        return i

    def _record_legacy_exempt(self) -> None:
        self._record("segment.archive_exempt@1", index=0, path=LEGACY_NAME,
                     reason=("legacy records.jsonl: path and bytes are pinned by external evidence "
                             "(S7 historical NUL ranges, prefix-hash checks, afferent ref locators); "
                             "it is never moved, compressed or removed"))

    # -------------------------------------------------------------- archival

    def archive(self, i: int) -> bool:
        """Compress sealed segment i losslessly; remove the original only after proof."""
        if i == 0:
            return False
        s = self._st.get(i, {})
        sealed = s.get("sealed")
        if not sealed or s.get("status") != "sealed":
            return False
        orig, arch = segment_path(self.dir, i), archive_path(self.dir, i)
        tmp = arch.with_name(arch.name + ".tmp")
        phase = "compress"
        try:
            from compression import zstd
            if arch.exists():
                raise FileExistsError(f"{arch.name} already exists; an archive is never overwritten")
            sha, n = _sha_file(orig)
            if (sha, n) != (sealed["sha256"], sealed["bytes"]):
                raise ArchiveVerificationError("sealed segment changed after sealing")
            with open(orig, "rb") as src, zstd.open(tmp, "wb", level=LEVEL) as dst:
                while chunk := src.read(CHUNK):
                    dst.write(chunk)
            fd = os.open(tmp, os.O_RDONLY | os.O_CLOEXEC)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            phase = "verify"
            self._verify_archive(tmp, sealed)
            if arch.exists():
                raise FileExistsError(f"{arch.name} appeared; an archive is never overwritten")
            os.replace(tmp, arch)
            _fsync_dir(self.dir)
            self._record_archived(i, orig, arch, sealed)
            phase = "post_record_verify"
            self._verify_archive(arch, sealed)
            phase = "remove_original"
            self._remove_original(i, orig, _sha_file(arch)[0])
            return True
        except Exception as e:  # compression failed: keep the original, keep recording
            try:
                if tmp.exists():
                    tmp.unlink()                       # our own unproven temp file, never an original
            except OSError:
                pass                                   # removed by the next recover()
            # before remove_original the original is untouched; if the failure came after its
            # unlink, the archive was already proven and the next recover() records the removal
            reason = f"{type(e).__name__}: {e}"
            last = self._st.get(i, {}).get("last_failure") or {}
            if (last.get("phase"), last.get("reason")) != (phase, reason):   # recorded once, not per restart
                self._record("segment.archive_failed@1", index=i, phase=phase,
                             original_present=orig.exists(), reason=reason)
            return False

    def _verify_archive(self, arch: Path, sealed: dict) -> None:
        try:
            sha, n = _sha_archive_content(arch)
        except Exception as e:
            raise ArchiveVerificationError(f"archive unreadable: {type(e).__name__}") from e
        if (sha, n) != (sealed["sha256"], sealed["bytes"]):
            raise ArchiveVerificationError(
                f"archive content {sha[:12]}/{n} != sealed {sealed['sha256'][:12]}/{sealed['bytes']}")

    def _record_archived(self, i: int, orig: Path, arch: Path, sealed: dict) -> None:
        a_sha, a_n = _sha_file(arch)
        self._record("segment.archived@1", index=i,
                     original_path=orig.name, original_bytes=sealed["bytes"], original_sha256=sealed["sha256"],
                     archive_path=arch.name, archive_bytes=a_n, archive_sha256=a_sha,
                     codec=CODEC, codec_version=_codec_version(), level=LEVEL, verified_roundtrip=True)

    def _remove_original(self, i: int, orig: Path, archive_sha: str) -> None:
        orig.unlink()
        _fsync_dir(self.dir)
        self._record("segment.original_removed@1", index=i, original_path=orig.name, archive_sha256=archive_sha)


# ------------------------------------------------------------------ readers

class SegmentGapError(RuntimeError):
    """A segment index between the first and the last is absent in every form, and the
    manifest has not recorded that absence."""


def recorded_missing(channel_dir: Path) -> set[int]:
    events, _ = read_manifest(Path(channel_dir) / MANIFEST_NAME)
    st: dict[int, dict] = {}
    for ev in events:
        _apply(st, ev)
    return {i for i, s in st.items() if "missing" in s}


def channel_indices(channel_dir: Path, *, allow_recorded_gaps: bool = False) -> list[int]:
    """Segment indices present on disk (plain or archived), contiguous from the first.
    An unrecorded gap raises SegmentGapError rather than being silently skipped; a gap the
    manifest has recorded (segment.missing@1) is skipped only when explicitly allowed."""
    d = Path(channel_dir)
    plain, arch = _disk_indices(d)
    found = plain | arch
    if not found:
        return []
    missing = [i for i in range(min(found), max(found) + 1) if i not in found]
    if missing and allow_recorded_gaps:
        missing = [i for i in missing if i not in recorded_missing(d)]
    if missing:
        raise SegmentGapError(f"{d}: segment(s) {missing} absent as both original and archive")
    return sorted(found)


def iter_segment_lines(channel_dir: Path, index: int) -> Iterator[bytes]:
    """The lines of one segment: the original if present, else its archive (streamed)."""
    from compression import zstd
    d = Path(channel_dir)
    orig = segment_path(d, index)
    try:
        fh = open(orig, "rb")
    except FileNotFoundError:                          # archived (possibly just now)
        fh = zstd.open(archive_path(d, index), "rb")
    with fh:
        yield from fh


def iter_channel_lines(channel_dir: Path, *, allow_recorded_gaps: bool = False) -> Iterator[bytes]:
    """Every record line of a channel, in order, across legacy, sealed, archived and active
    segments. A segment present as both original and archive (mid-archival) is read once,
    from the original; an unrecorded gap raises SegmentGapError."""
    for i in channel_indices(channel_dir, allow_recorded_gaps=allow_recorded_gaps):
        yield from iter_segment_lines(channel_dir, i)


def locate_record_file(path: Path) -> tuple[Path, bool] | None:
    """Resolve a locator path that may have been archived: (file, compressed) or None."""
    p = Path(path)
    if p.is_file():
        return p, False
    m = _ROLLED_RE.match(p.name)
    if m:
        a = archive_path(p.parent, int(m.group(1)))
        if a.is_file():
            return a, True
    return None
