# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Append-only revision ancestry.

    Revision changes the standing of history; it does not change history.

A later correction may change how an old artifact should be regarded without
changing, deleting, or rewriting what historically happened.

Two axes, genuinely orthogonal, neither of which determines truth:

  relation_to_target   what relationship this revision CLAIMS to the old artifact
  revision_origin      where this revision AROSE FROM

owner_correction does not mean true. sensor_evidence does not automatically
win. substrate_defect_finding does not mean the substrate was causally
responsible — causal responsibility is a separate coordinate.

This module hardcodes the revision ANATOMY, never the revision JUDGMENT. An
actor explicitly creates each event and selects both axis values. The
substrate validates identities, hashes, enum membership and array parity. It
never reads two memories and decides they contradict, and it never infers a
relation from similarity or a model call.

Pre-registered at docs/superpowers/specs/2026-09-03-revision-ancestry-PREREGISTRATION.md.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("maez")

_SINK_NAME = "revision_ancestry.jsonl"

RELATION_TO_TARGET = frozenset({
    "contradicts", "qualifies", "narrows", "supersedes", "retracted", "other",
})
REVISION_ORIGIN = frozenset({
    "owner_correction", "sensor_evidence", "substrate_defect_finding",
    "self_retraction", "other",
})

# A full artifact identity. Display abbreviations may never become causal
# identity, so anything elided or short of a full-form id is refused rather
# than accepted and expanded.
_MIN_ID_CHARS = 16
_ELISION = ("…", "...")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class RevisionRejected(ValueError):
    """The substrate refused to record a malformed revision event."""


@dataclass(frozen=True)
class RevisionEvent:
    revision_id: str
    target_artifact_id: str
    target_content_hash: str
    relation_to_target: str
    revision_origin: str
    basis_artifact_ids: tuple = ()
    basis_content_hashes: tuple = ()
    actor: str = ""
    created_at: str = ""
    note: str = ""
    target_resolved: bool = False
    basis_resolved: tuple = ()

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("basis_artifact_ids", "basis_content_hashes", "basis_resolved"):
            d[k] = list(d[k])
        return d


def _require_full_id(value: str, what: str) -> str:
    v = str(value or "")
    if not v:
        raise RevisionRejected(f"{what} is empty")
    if any(e in v for e in _ELISION):
        raise RevisionRejected(f"{what} is elided; causal identity must be full")
    if len(v) < _MIN_ID_CHARS:
        raise RevisionRejected(
            f"{what} is {len(v)} chars; display abbreviations are not causal identity"
        )
    return v


def _require_hash(value: str, what: str) -> str:
    v = str(value or "")
    if not _HASH_RE.match(v):
        raise RevisionRejected(f"{what} is not a full sha256")
    return v


def _canonical_body(**parts) -> str:
    return json.dumps(parts, sort_keys=True, separators=(",", ":"))


def build(
    *,
    target_artifact_id: str,
    target_content_hash: str,
    relation_to_target: str,
    revision_origin: str,
    basis_artifact_ids=(),
    basis_content_hashes=(),
    actor: str,
    created_at: str,
    note: str = "",
    resolver: Optional[Callable[[str], object]] = None,
) -> RevisionEvent:
    """Validate an actor's nomination and mint the event. Never infers."""
    target = _require_full_id(target_artifact_id, "target_artifact_id")
    thash = _require_hash(target_content_hash, "target_content_hash")

    # Both axes are actor-selected from closed enums. Neither is derived from
    # the other, and neither is derived from content.
    relation = str(relation_to_target or "")
    if relation not in RELATION_TO_TARGET:
        raise RevisionRejected(f"relation_to_target {relation!r} not in the enum")
    origin = str(revision_origin or "")
    if origin not in REVISION_ORIGIN:
        raise RevisionRejected(f"revision_origin {origin!r} not in the enum")

    ids = tuple(str(i) for i in (basis_artifact_ids or ()))
    hashes = tuple(str(h) for h in (basis_content_hashes or ()))
    if len(ids) != len(hashes):
        raise RevisionRejected(
            f"basis arrays are not parallel: {len(ids)} ids vs {len(hashes)} hashes"
        )
    ids = tuple(_require_full_id(i, "basis_artifact_id") for i in ids)
    hashes = tuple(_require_hash(h, "basis_content_hash") for h in hashes)

    look = resolver if callable(resolver) else (lambda _a: None)
    target_resolved = look(target) is not None
    basis_resolved = tuple(look(i) is not None for i in ids)

    body = _canonical_body(
        target_artifact_id=target, target_content_hash=thash,
        relation_to_target=relation, revision_origin=origin,
        basis_artifact_ids=list(ids), basis_content_hashes=list(hashes),
        actor=str(actor or ""), created_at=str(created_at or ""), note=str(note or ""),
    )
    return RevisionEvent(
        revision_id=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        target_artifact_id=target,
        target_content_hash=thash,
        relation_to_target=relation,
        revision_origin=origin,
        basis_artifact_ids=ids,
        basis_content_hashes=hashes,
        actor=str(actor or ""),
        created_at=str(created_at or ""),
        note=str(note or ""),
        target_resolved=target_resolved,
        basis_resolved=basis_resolved,
    )


def _sink(sink_path=None) -> Path:
    if sink_path is not None:
        return Path(sink_path)
    from core.infra import paths as _paths
    return Path(_paths.logs_dir()) / _SINK_NAME


def record(event: RevisionEvent, *, sink_path=None) -> bool:
    """Append one event. Never rewrites, reorders, compacts or deduplicates.

    Line order is ARRIVAL order and carries no authority. A reader may not
    treat a later line as winning.
    """
    try:
        path = _sink(sink_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event.to_dict(), sort_keys=True) + "\n")
        return True
    except Exception:  # pragma: no cover - a receipt must never break a caller
        logger.debug("revision ancestry skipped", exc_info=True)
        return False


def read_all(*, sink_path=None) -> list:
    path = _sink(sink_path)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    return out


def revision_envelope(artifact_id: str, *, sink_path=None,
                      resolver: Optional[Callable[[str], object]] = None) -> dict:
    """What was said, and what later happened to it. Nothing composed.

    Returns the original artifact, every revision targeting it in arrival
    order, and each revision's bases. There is deliberately no corrected
    text, no current truth, no winner and no ranking: the substrate does not
    settle the dispute on Maez's behalf.
    """
    look = resolver if callable(resolver) else (lambda _a: None)
    rows = [r for r in read_all(sink_path=sink_path)
            if r.get("target_artifact_id") == artifact_id]
    bases = {}
    complete = True
    for r in rows:
        found = []
        for bid in r.get("basis_artifact_ids") or []:
            got = look(bid)
            if got is None:
                complete = False
                found.append({"basis_artifact_id": bid, "artifact": None,
                              "resolved": False})
            else:
                found.append({"basis_artifact_id": bid, "artifact": got,
                              "resolved": True})
        if not r.get("target_resolved", False):
            complete = False
        bases[r.get("revision_id", "")] = found
    return {
        "artifact": look(artifact_id),
        "revisions": rows,
        "bases": bases,
        "coverage": "complete" if complete else "partial",
    }


# ---------------------------------------------------------------------------
# RS2b — the coverage epoch, 2026-09-05.
#
# An absent store proves nothing. "Never written" and "written and later lost"
# are indistinguishable from a missing file, so this organ now says when it
# became authoritative instead of leaving a reader to assume it always was.
#
#     Genesis establishes PROSPECTIVE canonical coverage only.
#
# It does NOT assert that no revisions existed before activation. A candidate
# formed before the epoch has unknown standing and must refuse — the organ
# cannot speak for a period it was not recording.
#
# CLAIM BOUNDARY. Genesis establishes forward coverage under this store's
# existing integrity guarantees — append-only writes, arrival order, no
# rewriting. It does NOT establish tamper-proof completeness: nothing here
# detects a store edited out of band, and it says nothing whatever about
# pre-genesis history.
#
# KNOWN LIMITATION of the genesis provenance: `_arm_live_witness_sinks()` is the
# first statement in `main()`, before the runtime instance is established, so
# `runtime_instance_id` is empty in a genesis written at arming. `armed_at` is
# what the coverage semantics need and it is always present; the empty id is a
# provenance gap, not corruption, and `read_genesis` accepts it. It is NOT
# repaired by re-stamping, because a second genesis would move the epoch
# backwards over a period the organ may not have been recording.
#
# Genesis is ORGAN METADATA. It is not a revision: it is never counted, never
# delivered in an envelope, never reaches cognition or recall, and changes no
# candidate's content or standing except by fixing the epoch boundary.
# ---------------------------------------------------------------------------
GENESIS_KIND = "genesis"

_LIVE_SINK = None


class RevisionStoreUnreadable(RuntimeError):
    """The store exists but cannot be read completely, so coverage is unknown."""


def set_live_sink(path=None) -> None:
    """Armed by the daemon at startup. Importing this module grants nothing."""
    global _LIVE_SINK
    _LIVE_SINK = Path(path) if path else None


def live_sink():
    return _LIVE_SINK


def read_all_strict(*, sink_path=None) -> list:
    """Every line, or a refusal. Never a silently shortened list.

    ``read_all`` skips malformed lines, which is right for its own callers and
    wrong for a coverage claim: a store that cannot be read completely would
    otherwise present as a store with nothing in it.
    """
    path = _sink(sink_path)
    if not path.exists():
        raise RevisionStoreUnreadable(f"{path}: no revision store")
    out = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except Exception as exc:
            raise RevisionStoreUnreadable(
                f"{path}:{lineno} is malformed; coverage cannot be established"
            ) from exc
    return out


def read_genesis(*, sink_path=None) -> dict:
    """The single activation record, or a refusal.

    Zero genesis records means the store predates activation or was replaced.
    More than one means two arming events disagree about when coverage began.
    Neither can support a coverage claim, so both refuse.
    """
    found = [r for r in read_all_strict(sink_path=sink_path)
             if str(r.get("record") or "") == GENESIS_KIND]
    if not found:
        raise RevisionStoreUnreadable("revision store carries no genesis record")
    if len(found) > 1:
        raise RevisionStoreUnreadable(
            f"revision store carries {len(found)} genesis records; the coverage "
            "epoch is ambiguous"
        )
    armed_at = str(found[0].get("armed_at") or "")
    if not armed_at:
        raise RevisionStoreUnreadable("genesis record carries no armed_at")
    return dict(found[0])


def write_genesis(*, runtime_instance_id: str = "", sink_path=None,
                  armed_at: str = "") -> dict:
    """Write the activation record once. Idempotent by design.

    A second arming must not move the epoch: coverage began when it began, and
    re-stamping it would silently extend a claim backwards over a period the
    organ may not have been recording.
    """
    path = _sink(sink_path)
    if path.exists():
        try:
            return read_genesis(sink_path=sink_path)
        except RevisionStoreUnreadable:
            pass          # unreadable or ungenesised: fall through and stamp
    from datetime import datetime, timezone

    row = {
        "record": GENESIS_KIND,
        "armed_at": armed_at or datetime.now(timezone.utc).isoformat(),
        "runtime_instance_id": str(runtime_instance_id or ""),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    return row
