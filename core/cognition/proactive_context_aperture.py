# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Exactly what Maez was looking at when it decided whether to speak.

Stage 1 established that intent, transformation, delivery and memory stay
distinguishable. Stage 2 asks a different question:

    What causes Maez to decide that something is worth saying unsolicited?

That cannot be answered from `{"window_size": 20}`. Answering it needs the
window itself — which rows, of what kind, from what provenance, at what
trust, how old, how much of each was rendered, and the hash of the exact
block the decision was made against.

OBSERVATIONAL, STRICTLY

Nothing here selects, ranks, filters, reorders or re-weights. The window
is whatever the window already was; the prompt bytes are whatever they
already were. If any of that changed, this would be shaping the very
behaviour it exists to characterize.

Deliberately absent: any topic classifier, novelty score, or
similarity-to-recent-conversation measure. Whether a proactive thought
echoes the last five minutes is a QUESTION for the batch, and computing an
answer at runtime would both prejudge it and put a new signal inside the
organism.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, asdict
from datetime import datetime, timezone

RENDER_TRUNCATION_NONE = 0


def sha256_hex(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ContextMember:
    """One archive row that was inside the proactive window, in order."""

    position: int
    row_id: str
    source_type: str
    provenance_source: str
    trust_tier: str
    integrity: str
    timestamp: str
    age_seconds: float
    content_sha256: str
    content_chars: int
    rendered_chars: int


@dataclass(frozen=True)
class ProactiveContextAperture:
    context_observed_at: str
    window_size_requested: int
    member_count: int
    pool_size: int
    total_rows: int
    # Rows the window builder could not parse. Coverage is not assumed
    # complete just because members exist.
    unparseable_count: int
    coverage_complete: bool
    newest_timestamp: str
    oldest_timestamp: str
    newest_age_seconds: float
    oldest_age_seconds: float
    span_seconds: float
    # The exact block the decision was made against.
    context_block_sha256: str
    context_block_chars: int
    members: tuple = ()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["members"] = [asdict(m) if not isinstance(m, dict) else m for m in self.members]
        return d


def build(
    *,
    window,
    rendered_block: str,
    window_size_requested: int,
    now: datetime | None = None,
) -> ProactiveContextAperture:
    """Describe the window a proactive decision was made against.

    `window` is a `recent_observations.ObservationWindow`. Nothing is
    consulted that the window did not already contain.
    """
    moment = now or datetime.now(timezone.utc)
    items = list(getattr(window, "items", ()) or ())
    members = []
    for index, item in enumerate(items, start=1):
        text = str(getattr(item, "text", "") or "")
        stamp = getattr(item, "timestamp", None)
        members.append(ContextMember(
            position=index,
            row_id=str(getattr(item, "row_id", "") or ""),
            source_type=str(getattr(item, "source_type", "") or ""),
            provenance_source=str(getattr(item, "provenance_source", "") or ""),
            trust_tier=str(getattr(item, "trust_tier", "") or ""),
            integrity=str(getattr(item, "integrity", "") or ""),
            timestamp=stamp.isoformat() if stamp is not None else "",
            age_seconds=(
                max(0.0, (moment - stamp).total_seconds()) if stamp is not None else -1.0
            ),
            content_sha256=sha256_hex(text),
            content_chars=len(text),
            # The proactive renderer emits each row in full; recorded
            # explicitly so a later truncation would be visible rather
            # than assumed absent.
            rendered_chars=len(text),
        ))
    unparseable = int(getattr(window, "unparseable_count", 0) or 0)
    newest = getattr(window, "newest", None)
    oldest = getattr(window, "oldest", None)
    return ProactiveContextAperture(
        context_observed_at=moment.isoformat(),
        window_size_requested=int(window_size_requested or 0),
        member_count=len(members),
        pool_size=int(getattr(window, "pool_size", 0) or 0),
        total_rows=int(getattr(window, "total_rows", 0) or 0),
        unparseable_count=unparseable,
        coverage_complete=(len(members) == int(window_size_requested or 0)
                           and unparseable == 0),
        newest_timestamp=newest.timestamp.isoformat() if newest is not None else "",
        oldest_timestamp=oldest.timestamp.isoformat() if oldest is not None else "",
        newest_age_seconds=(
            max(0.0, (moment - newest.timestamp).total_seconds())
            if newest is not None else -1.0
        ),
        oldest_age_seconds=(
            max(0.0, (moment - oldest.timestamp).total_seconds())
            if oldest is not None else -1.0
        ),
        span_seconds=float(window.span_seconds()) if items else 0.0,
        context_block_sha256=sha256_hex(rendered_block),
        context_block_chars=len(rendered_block or ""),
        members=tuple(members),
    )
