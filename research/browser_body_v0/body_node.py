# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""A1 — body-node identity and clock domains.

`body_node_id` is minted once per body node and persisted with it. It is not
the hostname, not a pid, not the boot id: those are transient and recorded
beside it. A monotonic timestamp is scoped to (body_node_id, boot_id) and is
written with that domain; two domains are never subtracted.
"""
from __future__ import annotations

import os
import platform
import secrets
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from research.browser_body_v0 import isolation as iso

ID_FILE = "body_node_id"
BACKEND_ID = "research.browser_body_v0/linux"


class ClockDomainMismatch(ValueError):
    pass


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except Exception:
        return None


def _ns_inode(kind: str):
    try:
        return os.stat(f"/proc/self/ns/{kind}").st_ino
    except Exception:
        return None


def body_node(*, root=None) -> dict:
    root = Path(root) if root is not None else iso.RESEARCH_ROOT
    id_path = root / ID_FILE
    if id_path.is_file():
        node_id = id_path.read_text(encoding="utf-8").strip()
    else:
        node_id = secrets.token_hex(16)
        root.mkdir(parents=True, exist_ok=True)
        tmp = id_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(node_id + "\n")
        os.replace(tmp, id_path)
    boot_id = _read("/proc/sys/kernel/random/boot_id") or "unknown"
    u = platform.uname()
    return {
        "body_node_id": node_id,
        "body_node_id_basis": "minted once, persisted at the research root; not derived",
        "hostname": socket.gethostname(),
        "boot_id": boot_id,
        "backend_identity": {"backend": BACKEND_ID, "sysname": u.system, "release": u.release,
                             "machine": u.machine, "python": sys.version.split()[0]},
        "namespace_identity": {k: _ns_inode(k) for k in ("pid", "mnt", "net", "user")},
        "clock_domains": {"mono": f"mono:{node_id}:{boot_id}", "wall": "wall:utc"},
    }


def mono_stamp(node: dict) -> dict:
    return {"mono_ns": time.monotonic_ns(), "clock_domain": node["clock_domains"]["mono"]}


def wall_stamp() -> dict:
    return {"wall_utc": datetime.now(timezone.utc).isoformat(), "clock_domain": "wall:utc"}


def mono_delta_ns(a: dict, b: dict) -> int:
    if a.get("clock_domain") != b.get("clock_domain") or not a.get("clock_domain"):
        raise ClockDomainMismatch(
            f"{a.get('clock_domain')!r} and {b.get('clock_domain')!r} are not one clock")
    return int(b["mono_ns"]) - int(a["mono_ns"])
