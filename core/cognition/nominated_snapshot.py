# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The frozen nominated snapshot — one canonical read, consumed unchanged.

    Recognition performs the single canonical candidate read.
    Delivery consumes that exact frozen snapshot.

WHY A SNAPSHOT AND NOT A SECOND LOOKUP. The seventeen recorded deliveries
carried an envelope whose content field said, in words, `content: not recorded
in the candidate store`. The producer had stored the interpretation at
`candidate.text` and both consumers read `detail`. A repair that let delivery go
back to the store would fix the field and keep the shape of the defect: two
reads, two chances to disagree, and no way to prove which one the model saw.

So the store is read ONCE, at recognition, by the stage that also chooses. What
is chosen is frozen with its digest, and delivery consumes that object. The
store may then change freely — the selection cannot.

    Store changes after nomination are not selected-candidate changes.

WHAT REFUSAL MEANS HERE. If the frozen snapshot fails its own integrity check,
delivery REFUSES. It does not go to the current store to see whether a good copy
exists, because "heal from the live store" is indistinguishable, in the record,
from "deliver something that was never selected".

WHY THE TEXT NEVER ENTERS A RECEIPT. `binding()` carries identity and digests
only. A receipt is an audit artifact, and copying the interpretation into it
would create a second authoritative copy of the very content whose single
canonical source is the point.
"""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

# Amendment B: revision standing is three-state and FAILS CLOSED. Inability to
# establish standing cannot establish that a candidate is unrevised, so
# `unknown` refuses rather than proceeding — R10 depends on it.
REVISION_KNOWN_NONE = "known_none"
REVISION_KNOWN_PRESENT = "known_present"
REVISION_UNKNOWN = "unknown"
REVISION_STANDINGS = (REVISION_KNOWN_NONE, REVISION_KNOWN_PRESENT, REVISION_UNKNOWN)


class SnapshotRefused(ValueError):
    """The selected candidate could not be frozen or could not be trusted."""


def _sha(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class FrozenCandidate:
    """One verified candidate, fixed at the moment it was selected."""

    artifact_id: str
    text: str
    text_sha256: str
    stored_digest: str
    produced_at: str = ""
    producer: str = ""
    source_type: str = ""
    provenance_source: str = ""
    trust_tier: str = ""
    referent_id: str = ""
    frozen_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def binding(self) -> dict:
        """Identity and digests only. Never the text."""
        return {
            "artifact_id": self.artifact_id,
            "text_sha256": self.text_sha256,
            "stored_digest": self.stored_digest,
            "frozen_at": self.frozen_at,
        }


def freeze_selected(*, artifact_id: str, canonical_row: dict) -> FrozenCandidate:
    """Read the canonical candidate once, verify it, and fix it.

    D1: the content is `candidate.text` and nothing else. An empty text is a
    refusal — `detail`, or any other field, may not stand in for it. That
    substitution is the original defect, and a fallback here would reintroduce
    it silently.

    D2: the stored digest must verify against those exact bytes. A mismatch
    refuses; nothing is reconstructed, re-derived, or approximated.
    """
    row = dict(canonical_row or {})
    inner = dict(row.get("candidate") or {})

    aid = str(artifact_id or "")
    stored_id = str(row.get("candidate_id") or "")
    if not aid or not stored_id or aid != stored_id:
        raise SnapshotRefused(
            f"selected identity {aid!r} does not match the canonical row "
            f"{stored_id!r}; the wrong candidate would be frozen"
        )

    text = str(inner.get("text") or "")
    if not text.strip():
        raise SnapshotRefused(
            f"{aid}: canonical candidate.text is empty. Delivery refuses rather "
            "than substituting detail or any other field"
        )

    stored_digest = str(inner.get("content_digest") or "")
    actual = _sha(text)
    if not stored_digest:
        raise SnapshotRefused(f"{aid}: canonical row carries no content digest")
    if stored_digest != actual:
        raise SnapshotRefused(
            f"{aid}: stored digest {stored_digest[:16]}… does not verify against "
            f"candidate.text ({actual[:16]}…); refusing rather than reconstructing"
        )

    return FrozenCandidate(
        artifact_id=aid,
        text=text,
        text_sha256=actual,
        stored_digest=stored_digest,
        produced_at=str(inner.get("derived_at") or row.get("nominated_at") or ""),
        producer=str(row.get("nominator_identity") or ""),
        source_type=str(row.get("source_type") or ""),
        provenance_source=str(row.get("provenance_source") or ""),
        trust_tier=str(row.get("trust_tier") or ""),
        referent_id=str(row.get("source_artifact_id") or ""),
        frozen_at=datetime.now(timezone.utc).isoformat(),
    )


def restore(payload) -> FrozenCandidate:
    """Rebuild a snapshot from its dict form. Verification is separate."""
    if isinstance(payload, FrozenCandidate):
        return payload
    d = dict(payload or {})
    allowed = {f for f in FrozenCandidate.__dataclass_fields__}
    return FrozenCandidate(**{k: v for k, v in d.items() if k in allowed})


def verify_integrity(snapshot) -> FrozenCandidate:
    """Re-check the snapshot against itself. Raises rather than repairing.

    Delivery may reverify; it may not go looking for a better copy. Healing
    from the live store would be indistinguishable, in the record, from
    delivering something that was never selected.
    """
    snap = restore(snapshot)
    if not snap.artifact_id:
        raise SnapshotRefused("snapshot carries no identity")
    if not snap.text.strip():
        raise SnapshotRefused(f"{snap.artifact_id}: snapshot text is empty")
    actual = _sha(snap.text)
    if actual != snap.text_sha256 or actual != snap.stored_digest:
        raise SnapshotRefused(
            f"{snap.artifact_id}: snapshot text no longer matches its frozen "
            f"digest; refusing without consulting the live store"
        )
    return snap


def revision_standing(artifact_id: str, lookup) -> tuple:
    """Return (standing, envelope). Failure is UNKNOWN, never known_none.

    Amendment B. The three outcomes must stay distinguishable: a lookup that
    reports nothing is a fact about the candidate; a lookup that could not run
    is a fact about the instrument. Collapsing them would let an unreachable
    revision store certify a candidate as unrevised.
    """
    if lookup is None:
        return REVISION_UNKNOWN, ()
    try:
        found = tuple(dict(r) for r in (lookup(artifact_id) or ()))
    except Exception:
        return REVISION_UNKNOWN, ()
    if found:
        return REVISION_KNOWN_PRESENT, found
    return REVISION_KNOWN_NONE, ()


def canonical_revision_lookup(artifact_id: str, *, sink_path=None):
    """The canonical revision mechanism, read honestly.

    `revision_ancestry.read_all` skips malformed lines and returns `[]` for a
    missing file. That is fine for its own purposes and wrong here: a store
    that cannot be read completely would present as "no revisions exist", and
    D6 requires those to stay distinguishable. R10 depends on it — inability to
    establish revision standing cannot establish that a candidate is unrevised.

    So a malformed line RAISES, which `revision_standing` turns into `unknown`,
    which delivery refuses on. A store that has never been written is genuinely
    empty and that is knowable, exactly as for the candidate store.
    """
    import json as _json

    from core.memory import revision_ancestry as _ra

    path = _ra._sink(sink_path)
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                _json.loads(line)      # malformed -> raise -> unknown -> refuse
    return list(_ra.revision_envelope(artifact_id, sink_path=sink_path)
                .get("revisions") or ())
