# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Local-file acquisition: open once, identify the opened object, read through
that descriptor, hash, identify again, compare.

Never `stat(path) → close → reopen(path) → read`: two path lookups may name two
objects. The path is a locator; the descriptor is the object. Every outcome is
a named status and the bytes actually read are retained and hashed as what
they are.

Preregistered mutation policy (MUTATION_POLICY): when the descriptor identity
changes between the pre-read and post-read fstat, or the byte count read
disagrees with both sizes, the bytes read are retained and identified by their
own hash, the status is `mutated_during_read`, `consistency.stable` is false
and the changed fields are named. No retry, no re-read of the path.
"""
from __future__ import annotations

import os
import stat
import time
from datetime import datetime, timezone
from pathlib import Path

from research.artifact_ingestion_v0 import artifact as ar
from research.artifact_ingestion_v0 import type_claims as tc

STABLE = "stable"
MUTATED_DURING_READ = "mutated_during_read"
READ_FAILURE = "read_failure"
NON_REGULAR_OBJECT = "non_regular_object"
SOURCE_UNLINKED_DURING_READ = "source_unlinked_during_read"
PERMISSION_REFUSED = "permission_refused"
SOURCE_ABSENT = "source_absent"
STATUSES = (STABLE, MUTATED_DURING_READ, READ_FAILURE, NON_REGULAR_OBJECT,
            SOURCE_UNLINKED_DURING_READ, PERMISSION_REFUSED, SOURCE_ABSENT)
MUTATION_POLICY = "retain_bytes_read;identify_by_their_hash;status=mutated_during_read;no_retry"
IDENTITY_FIELDS = ("dev", "inode", "size", "mode", "mtime_ns", "ctime_ns", "nlink")


def _ident(st) -> dict:
    return {"dev": st.st_dev, "inode": st.st_ino, "size": st.st_size, "mode": st.st_mode,
            "type": stat.S_IFMT(st.st_mode), "mtime_ns": st.st_mtime_ns,
            "ctime_ns": st.st_ctime_ns, "nlink": st.st_nlink, "uid": st.st_uid}


def _stamps(node):
    return ({"mono_ns": time.monotonic_ns(), "clock_domain": node["clock_domains"]["mono"]},
            {"wall_utc": datetime.now(timezone.utc).isoformat(), "clock_domain": "wall:utc"})


def acquire(path, *, node, store, chunk_size: int = 1 << 20, between_chunks=None,
            content_type=None) -> dict:
    """One acquisition of one path. `between_chunks(chunks_read, fd)` is an
    instrumentation hook for experiments that must perturb the source mid-read."""
    path = Path(path)
    mono, wall = _stamps(node)
    locator = {"kind": "path", "path": str(path), "name": path.name}
    base = dict(node=node, acquisition_id=ar.new_acquisition_id(), source_kind="local_file",
                source_locator=locator, acquired_mono=mono, acquired_wall=wall)

    def refused(status, error=None):
        return ar.bytes_record(**base, data=None, acquisition_status=status, retained_ref=None,
                               source_native_identity=None,
                               consistency={"stable": False, "error": error, "policy": MUTATION_POLICY},
                               type_claims=tc.claims(locator_name=path.name,
                                                     content_type=content_type, data=None))

    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_CLOEXEC)
    except PermissionError as exc:
        return refused(PERMISSION_REFUSED, f"{type(exc).__name__}: {exc.strerror}")
    except FileNotFoundError as exc:
        return refused(SOURCE_ABSENT, f"{type(exc).__name__}: {exc.strerror}")
    except OSError as exc:
        return refused(READ_FAILURE, f"{type(exc).__name__}: {exc.strerror}")

    try:
        pre = _ident(os.fstat(fd))
        if not stat.S_ISREG(pre["mode"]):
            return refused(NON_REGULAR_OBJECT, f"type=0o{pre['type']:o}")
        buf = bytearray()
        chunks = 0
        error = None
        try:
            while True:
                if between_chunks is not None and chunks > 0:
                    between_chunks(chunks, fd)
                piece = os.read(fd, chunk_size)
                if not piece:
                    break
                buf += piece
                chunks += 1
        except OSError as exc:
            error = f"{type(exc).__name__}: {exc}"
        post = _ident(os.fstat(fd))
    finally:
        os.close(fd)

    data = bytes(buf)
    changed = [k for k in IDENTITY_FIELDS if pre[k] != post[k]]
    consistency = {
        "basis": "fstat on the one open descriptor, before and after the read",
        "pre": pre, "post": post, "changed_fields": changed,
        "bytes_read": len(data), "pre_size": pre["size"], "post_size": post["size"],
        "time_precision": "ns_as_reported_by_fstat",
        "policy": MUTATION_POLICY,
        "error": error,
    }
    if error is not None:
        status = READ_FAILURE
    elif post["nlink"] == 0:
        status = SOURCE_UNLINKED_DURING_READ
    elif changed or len(data) != pre["size"] or len(data) != post["size"]:
        status = MUTATED_DURING_READ
    else:
        status = STABLE
    consistency["stable"] = status == STABLE or (
        status == SOURCE_UNLINKED_DURING_READ and not [c for c in changed if c != "nlink"]
        and len(data) == pre["size"])
    retained = ar.retain(data, store=store)
    return ar.bytes_record(
        **base, data=data, acquisition_status=status, retained_ref=retained,
        source_native_identity={"basis": "fstat(fd):dev+inode", "dev": pre["dev"],
                                "inode": pre["inode"]},
        consistency=consistency,
        type_claims=tc.claims(locator_name=path.name, content_type=content_type, data=data))
