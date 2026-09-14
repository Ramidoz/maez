# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Filesystem sense — the Subscribed Body's kernel inotify watch, extended.

`scripts/subscribed_body_capture._InotifyWatch` already opens the kernel
interface through ctypes (a real subscription; nothing polls). It is reused
here by subclassing: the mask is widened to include moves and attribute
changes, and `read_native` keeps what the script's `read` folded away — the
watch descriptor, the mask by name, the rename cookie, the name, and the two
loss signals `IN_Q_OVERFLOW` (an explicit aperture) and `IN_IGNORED` (watch
invalidated). No event is ever synthesized.
"""
from __future__ import annotations

import importlib.util
import os
import struct
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "subscribed_body_capture.py"
_spec = importlib.util.spec_from_file_location("maez_subscribed_body_capture", _SCRIPT)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
SubscribedBodyInotifyWatch = _mod._InotifyWatch

IN_ACCESS, IN_MODIFY, IN_ATTRIB = 0x1, 0x2, 0x4
IN_CLOSE_WRITE, IN_CLOSE_NOWRITE, IN_OPEN = 0x8, 0x10, 0x20
IN_MOVED_FROM, IN_MOVED_TO, IN_CREATE, IN_DELETE = 0x40, 0x80, 0x100, 0x200
IN_DELETE_SELF, IN_MOVE_SELF = 0x400, 0x800
IN_UNMOUNT, IN_Q_OVERFLOW, IN_IGNORED, IN_ISDIR = 0x2000, 0x4000, 0x8000, 0x40000000
MASK_NAMES = {
    IN_ACCESS: "IN_ACCESS", IN_MODIFY: "IN_MODIFY", IN_ATTRIB: "IN_ATTRIB",
    IN_CLOSE_WRITE: "IN_CLOSE_WRITE", IN_CLOSE_NOWRITE: "IN_CLOSE_NOWRITE", IN_OPEN: "IN_OPEN",
    IN_MOVED_FROM: "IN_MOVED_FROM", IN_MOVED_TO: "IN_MOVED_TO", IN_CREATE: "IN_CREATE",
    IN_DELETE: "IN_DELETE", IN_DELETE_SELF: "IN_DELETE_SELF", IN_MOVE_SELF: "IN_MOVE_SELF",
    IN_UNMOUNT: "IN_UNMOUNT", IN_Q_OVERFLOW: "IN_Q_OVERFLOW", IN_IGNORED: "IN_IGNORED",
    IN_ISDIR: "IN_ISDIR",
}
BACKEND_ID = "linux:inotify(ctypes, Subscribed Body v0 watch, extended)"


def mask_names(mask: int) -> list:
    return [name for bit, name in sorted(MASK_NAMES.items()) if mask & bit and bit != IN_ISDIR] + \
        (["IN_ISDIR"] if mask & IN_ISDIR else [])


def parse_events(buf: bytes) -> list:
    out, offset = [], 0
    while offset + 16 <= len(buf):
        wd, mask, cookie, length = struct.unpack_from("iIII", buf, offset)
        offset += 16
        raw = buf[offset:offset + length].split(b"\0", 1)[0]
        offset += length
        ev = {"wd": wd, "mask": mask, "mask_names": mask_names(mask), "cookie": cookie,
              "name": raw.decode("utf-8", "surrogateescape"), "aperture": None}
        if mask & IN_Q_OVERFLOW:
            ev["aperture"] = "queue_overflow:events_lost:count_unknown"
        elif mask & IN_IGNORED:
            ev["aperture"] = "watch_invalidated"
        elif mask & IN_UNMOUNT:
            ev["aperture"] = "watch_unmounted"
        out.append(ev)
    return out


class InotifyWatch(SubscribedBodyInotifyWatch):
    _MASK = (IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO
             | IN_CREATE | IN_DELETE | IN_DELETE_SELF | IN_MOVE_SELF)

    def __init__(self, path: str):
        super().__init__(path)
        self.path = path

    def read_native(self) -> list:
        try:
            buf = os.read(self.fd, 65536)
        except BlockingIOError:
            return []
        return parse_events(buf)

    def close(self):
        if getattr(self, "ok", False):
            try:
                os.close(self.fd)
            finally:
                self.ok = False
