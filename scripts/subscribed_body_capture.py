#!/usr/bin/env python3
"""One real subscription interval. Shadow-only, standalone, no daemon touch.

Subscribes to genuinely event-driven machine sources — not polled snapshots —
and writes an append-only log the fold can be graded against.

    udevadm monitor   -> device appeared / removed
    journalctl -f     -> service started / stopped
    inotifywait       -> file changed

Sources that are unavailable are RECORDED AS ABSENT rather than silently
skipped: a sense that cannot say what it was not listening to is a sense
that can pretend it heard everything.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/home/rohit/maez")
from core.body.subscribed import event_stream as es  # noqa: E402


def _now():
    return (time.monotonic_ns(), datetime.now(timezone.utc).isoformat())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=45.0)
    ap.add_argument("--sink", default=None)
    ap.add_argument("--watch-path", default="/home/rohit/maez/logs")
    args = ap.parse_args()

    segment_id = "sb_" + uuid.uuid4().hex[:12]
    mono, wall = _now()

    sources = {}
    if shutil.which("udevadm"):
        sources["udev"] = ["udevadm", "monitor", "--udev", "--subsystem-match=usb"]
    if shutil.which("journalctl"):
        sources["journal"] = ["journalctl", "--user", "-f", "-n", "0", "-o", "cat"]
    # inotifywait is absent on this host, so subscribe to the kernel
    # interface directly. Still a genuine subscription: the kernel pushes,
    # nothing polls.
    inotify = _InotifyWatch(args.watch_path)
    if not inotify.ok:
        inotify = None

    available = sorted(sources) + (["inotify"] if inotify else [])
    seg = es.SubscriptionSegment(
        segment_id=segment_id, opened_wall_clock_utc=wall,
        opened_monotonic_ns=mono, sources=tuple(available),
        open_reason="capture_script",
    )
    es.record(seg, sink_path=args.sink)
    print(f"segment {segment_id}  sources available: {available or 'NONE'}")
    for name in ("udev", "journal", "inotify"):
        if name not in available:
            print(f"  source ABSENT (recorded, not skipped silently): {name}")

    procs = {}
    for name, cmd in sources.items():
        try:
            procs[name] = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1,
            )
        except Exception as exc:
            print(f"  source failed to start: {name}: {exc}")

    seq = 0
    deadline = time.monotonic() + args.seconds
    import select

    streams = {p.stdout: n for n, p in procs.items() if p.stdout}
    watch_list = list(streams)
    if inotify:
        watch_list.append(inotify.fd)
    while time.monotonic() < deadline and watch_list:
        ready, _, _ = select.select(watch_list, [], [], 0.5)
        for handle in ready:
            if inotify and handle == inotify.fd:
                for name_seen in inotify.read():
                    kind, subject = es.KIND_FILE_CHANGED, name_seen[:160]
                    mono, wall = _now()
                    sha = es.payload_hash({"raw": name_seen[:400]})
                    es.record(es.BodyEvent(
                        segment_id=segment_id,
                        event_id=es.event_identity(segment_id, seq, sha),
                        sequence=seq, monotonic_ns=mono, wall_clock_utc=wall,
                        source="inotify", kind=kind, subject=subject,
                        payload_sha256=sha,
                    ), sink_path=args.sink)
                    seq += 1
                continue
            line = handle.readline()
            if not line:
                continue
            name = streams[handle]
            kind, subject = _classify(name, line.strip())
            if not kind:
                continue
            mono, wall = _now()
            sha = es.payload_hash({"raw": line.strip()[:400]})
            es.record(es.BodyEvent(
                segment_id=segment_id,
                event_id=es.event_identity(segment_id, seq, sha),
                sequence=seq, monotonic_ns=mono, wall_clock_utc=wall,
                source=name, kind=kind, subject=subject, payload_sha256=sha,
            ), sink_path=args.sink)
            seq += 1

    for p in procs.values():
        p.terminate()
    print(f"captured {seq} events in segment {segment_id}")
    return 0


class _InotifyWatch:
    """Subscribe to the kernel's own filesystem notifications, via ctypes.

    inotifywait is not installed on this host and no python binding is
    present, but the kernel interface is right there. This is a real
    subscription — the kernel pushes, nothing polls.
    """

    _MASK = 0x2 | 0x100 | 0x200  # MODIFY | CREATE | DELETE

    def __init__(self, path: str):
        import ctypes
        import os

        self.ok = False
        try:
            self._libc = ctypes.CDLL("libc.so.6", use_errno=True)
            self.fd = self._libc.inotify_init1(0o4000)  # NONBLOCK
            if self.fd < 0:
                return
            wd = self._libc.inotify_add_watch(
                self.fd, path.encode(), self._MASK
            )
            if wd < 0:
                os.close(self.fd)
                return
            self._os = os
            self.ok = True
        except Exception:
            self.ok = False

    def read(self):
        import struct

        try:
            buf = self._os.read(self.fd, 8192)
        except BlockingIOError:
            return []
        out, offset = [], 0
        while offset + 16 <= len(buf):
            _wd, mask, _cookie, length = struct.unpack_from("iIII", buf, offset)
            offset += 16
            raw = buf[offset:offset + length].split(b"\0", 1)[0]
            offset += length
            if raw:
                out.append(f"{mask:#x}:{raw.decode('utf-8', 'replace')}")
        return out


def _classify(source: str, line: str):
    """Map a native source line to a typed event. No interpretation of meaning."""
    if not line:
        return None, ""
    if source == "udev":
        if " add " in line:
            return es.KIND_DEVICE_APPEARED, line.split()[-1][:120]
        if " remove " in line:
            return es.KIND_DEVICE_REMOVED, line.split()[-1][:120]
        return None, ""
    if source == "inotify":
        parts = line.split()
        return es.KIND_FILE_CHANGED, (parts[0] + parts[-1])[:160] if parts else ""
    if source == "journal":
        low = line.lower()
        if "started" in low:
            return es.KIND_SERVICE_STARTED, line[:120]
        if "stopped" in low or "deactivated" in low:
            return es.KIND_SERVICE_STOPPED, line[:120]
        return None, ""
    return None, ""


if __name__ == "__main__":
    raise SystemExit(main())
