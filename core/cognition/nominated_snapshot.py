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


# C1, 2026-09-05. The ONE canonical digest, imported from the producer that
# defines it. This module previously computed plain sha256(text) — an
# independently invented convention that refused genuine producer rows, because
# the real contract hashes a STRUCTURE: sha256 of canonical JSON over
# {candidate_id, text}. The candidate id participates, binding identity to
# content so text cannot be silently reattached to another identity.
#
# It is imported rather than reimplemented on purpose. Two computations of "the
# same" digest is exactly how the two conventions drifted apart, and the
# fixtures then agreed with the verifier instead of with the store.
from core.learning.interpretation_candidate import _digest as canonical_digest


def _content_digest(*, candidate_id: str, text: str) -> str:
    return canonical_digest({"candidate_id": str(candidate_id or ""),
                             "text": str(text or "")})


@dataclass(frozen=True)
class FrozenCandidate:
    """One verified candidate, fixed at the moment it was selected."""

    artifact_id: str
    text: str
    # One value under the canonical contract, not two conventions.
    content_digest: str
    produced_at: str = ""
    producer: str = ""
    source_type: str = ""
    provenance_source: str = ""
    trust_tier: str = ""
    referent_id: str = ""
    # F10: the SOURCE-ORIGIN timestamp, used for revision-coverage reasoning.
    # Distinct from `produced_at`, which is candidacy time and belongs to the
    # context envelope. Substituting one for the other would decide coverage
    # from when the candidate object was created rather than from when the
    # interpretation was actually said.
    source_finalized_at: str = ""
    frozen_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def binding(self) -> dict:
        """Identity and digests only. Never the text."""
        return {
            "artifact_id": self.artifact_id,
            "content_digest": self.content_digest,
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
    actual = _content_digest(candidate_id=aid, text=text)
    if not stored_digest:
        raise SnapshotRefused(f"{aid}: canonical row carries no content digest")
    if stored_digest != actual:
        raise SnapshotRefused(
            f"{aid}: stored digest {stored_digest[:16]}… does not verify under the "
            f"canonical contract ({actual[:16]}…); refusing rather than "
            "reconstructing"
        )

    return FrozenCandidate(
        artifact_id=aid,
        text=text,
        content_digest=stored_digest,
        produced_at=str(inner.get("derived_at") or row.get("nominated_at") or ""),
        producer=str(row.get("nominator_identity") or ""),
        source_type=str(row.get("source_type") or ""),
        provenance_source=str(row.get("provenance_source") or ""),
        trust_tier=str(row.get("trust_tier") or ""),
        referent_id=str(row.get("source_artifact_id") or ""),
        source_finalized_at=str(inner.get("source_finalized_at") or ""),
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
    actual = _content_digest(candidate_id=snap.artifact_id, text=snap.text)
    if actual != snap.content_digest:
        raise SnapshotRefused(
            f"{snap.artifact_id}: snapshot no longer verifies under the canonical "
            "contract; refusing without consulting the live store"
        )
    return snap


def revision_standing(artifact_id: str, lookup, *, formed_at: str = "") -> tuple:
    """Return (standing, envelope). Failure is UNKNOWN, never known_none.

    Amendment B. The three outcomes must stay distinguishable: a lookup that
    reports nothing is a fact about the candidate; a lookup that could not run
    is a fact about the instrument. Collapsing them would let an unreachable
    revision store certify a candidate as unrevised.
    """
    if lookup is None:
        return REVISION_UNKNOWN, ()
    try:
        found = tuple(dict(r) for r in (lookup(artifact_id, formed_at) or ()))
    except TypeError:
        # A one-argument lookup cannot express the coverage epoch, so it cannot
        # establish `known_none`. Injected simple lookups stay usable for the
        # controls; they just cannot claim more than they know.
        try:
            found = tuple(dict(r) for r in (lookup(artifact_id) or ()))
        except Exception:
            return REVISION_UNKNOWN, ()
    except Exception:
        return REVISION_UNKNOWN, ()
    if found:
        return REVISION_KNOWN_PRESENT, found
    return REVISION_KNOWN_NONE, ()


def canonical_revision_lookup(artifact_id: str, formed_at: str, *, sink_path=None):
    """Applicable revision rows, or a refusal that becomes `unknown`.

    Every case the substrate cannot positively establish RAISES, and
    `revision_standing` turns a raise into `unknown`, which delivery refuses on.
    That is the whole design: there is no path here that reports emptiness it
    did not verify.

        no store · unreadable store · missing, ambiguous or invalid genesis ·
        unknown formation time · candidate formed before the epoch
            -> raise -> unknown -> refuse

    A candidate formed at or after genesis, read completely, with no applicable
    rows, is the ONLY case that returns an empty list — and only there does
    `known_none` mean the population was checked and found empty.

    RS1: filesystem absence never implies `known_none`. `read_all_strict`
    raises on a missing store rather than returning `[]`, because "never
    written" and "written and later lost" are indistinguishable from a missing
    file.
    """
    from datetime import datetime

    from core.memory import revision_ancestry as _ra

    genesis = _ra.read_genesis(sink_path=sink_path)      # raises -> unknown

    def _parse(value: str):
        try:
            return datetime.fromisoformat(str(value or ""))
        except Exception as exc:
            raise _ra.RevisionStoreUnreadable(
                f"uninterpretable timestamp {value!r}; coverage cannot be established"
            ) from exc

    armed = _parse(genesis.get("armed_at"))
    formed = _parse(formed_at)                            # empty/garbage -> unknown
    if formed < armed:
        raise _ra.RevisionStoreUnreadable(
            f"{artifact_id} was formed {formed_at}, before the coverage epoch "
            f"{genesis.get('armed_at')}. The organ was not recording then, so "
            "the absence of revisions establishes nothing"
        )

    # Genesis is organ metadata and never a revision: it carries no
    # target_artifact_id, so it cannot match here, and this filter states that
    # rather than relying on it.
    return [r for r in _ra.read_all_strict(sink_path=sink_path)
            if str(r.get("record") or "") != _ra.GENESIS_KIND
            and str(r.get("target_artifact_id") or "") == str(artifact_id)]


def admit_candidates(rows):
    """Canonical-integrity gate, shared by recognition and delivery.

    Returns ``(admitted, unresolved)`` where `admitted` is a list of
    ``(FrozenCandidate, row)`` pairs and `unresolved` records why each rejected
    row did not qualify.

    C2 / Amendment 2. A candidate may reach SCORING only after the producer's
    own contract verifies it: a valid identity, a non-empty canonical
    `candidate.text`, and a digest over {candidate_id, text} that checks out
    under the same function the producer used. That is exactly the check
    `freeze_selected` already performs for delivery, and it is reused here
    rather than reimplemented — recognition must not learn candidate schema
    semantics a second time, because the last time two readers each decided
    what a candidate looks like, one of them read `detail` and scored every
    candidate against an empty string for weeks.

    `detail` is never consulted. There is no fallback of any kind: a row whose
    canonical text is missing is UNRESOLVED, never scored against a substitute
    that happens to be present.
    """
    admitted = []
    unresolved = []
    for row in list(rows or ()):
        r = dict(row or {})
        aid = str(r.get("candidate_id") or "")
        if not aid:
            unresolved.append({"artifact_id": "", "reason": "no candidate identity"})
            continue
        try:
            snap = freeze_selected(artifact_id=aid, canonical_row=r)
        except SnapshotRefused as exc:
            unresolved.append({"artifact_id": aid, "reason": str(exc)})
            continue
        admitted.append((snap, r))
    return admitted, unresolved


def recognition_input_sha256(text: str) -> str:
    """A CONTENT-ONLY hash of the exact bytes handed to recognition.

    Deliberately NOT the canonical candidate digest, and deliberately not named
    like one. The canonical digest binds identity to content over a structure;
    this is a plain hash of the span alone, recorded so the bytes recognition
    actually scored are witnessed rather than asserted. Two different questions,
    two different names — the ambiguity between them is what C1 was.
    """
    import hashlib

    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
