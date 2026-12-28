# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Temporally-ordered observation windows over the raw archive.

WHY THIS EXISTS (2026-08-30)

`_check_proactive_opinion` asked the raw archive for "the last 20
observations" with `raw.get(limit=20)`. Chroma's `get()` takes no
ordering argument: it returns rows in ascending internal id, so the call
returned the twenty OLDEST rows of a 44,174-row archive. Every one of
them was a disk-pressure snapshot from 2026-04-06, already tagged
`integrity=historical_artifact`, and all twenty quoted the root
partition at 65.6%.

The model was handed those rows under the sentence "You are reviewing
your last 20 observations", correctly reported that they were identical
and flat at 65.6%, and that report was sent to the owner unprompted —
eight times on 2026-08-30 alone. The observation was true of the input
and false of Maez. The window could never advance.

WHAT ORDERING IS AUTHORITATIVE

The `timestamp` metadata field, present on all 44,174 rows and uniformly
ISO-8601 UTC with a `+00:00` offset. Chroma row order is NEVER treated
as time here.

WHY THE POOL IS BOUNDED

Chroma cannot range-filter a string metadata field: `$gte` on an ISO
timestamp raises `ValueError: Expected operand value to be an int or a
float`. Fetching every row instead fails outright at this size —
`InternalError: too many SQL variables`. So a full temporal sort is not
available, and this module reads a bounded pool and sorts THAT by real
timestamp.

Insertion offset is used only to CHOOSE the candidate pool; it is not
the ordering authority. Because the middle of the archive is never
scanned, that choice carries an assumption — that insertion order is
correlated with time — and this module verifies it at both ends rather
than trusting it. If the oldest rows in the archive turn out to be newer
than anything in the tail pool, the assumption is broken, and the window
is refused rather than mislabelled.

HISTORY IS NOT DELETED

`historical_artifact` rows stay in the archive and may still be
selected if they are genuinely the newest. What they may no longer do is
arrive at cognition dressed as current observation: every item carries
its timestamp, its age, and its integrity tag.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Sequence

logger = logging.getLogger(__name__)

DEFAULT_WINDOW_SIZE = 20
DEFAULT_POOL_MULTIPLIER = 10
DEFAULT_MIN_POOL = 200

# Reasons a window may be refused. The caller must not describe a
# refused sample as "the last N observations".
REFUSED_EMPTY = "empty_archive"
REFUSED_NO_TIMESTAMPS = "insufficient_parseable_timestamps"
REFUSED_NONMONOTONIC = "insertion_order_not_time_correlated"


@dataclass(frozen=True)
class Observation:
    """One archive row with its authoritative time."""

    row_id: str
    text: str
    timestamp: datetime
    integrity: str = ""
    # 2026-09-01, Stage-2 proactive characterization. Classification the
    # archive row already carried; read at window construction from the
    # metadata that was ALREADY fetched. Selection and default rendering
    # are independent of these fields.
    source_type: str = ""
    provenance_source: str = ""
    trust_tier: str = ""

    owner_chars: int | None = None
    linked_turn: bool = False

    def telegram_reply(self) -> str:
        """Reply text for duplicate suppression only, never an authorship claim."""
        if self.source_type != "telegram_exchange":
            return ""
        # core.memory.turn_storage writes either a linked pair or a single
        # transcript. Never treat a linked owner record as a reply.
        if self.text.startswith("Maez: "):
            return self.text[len("Maez: "):]
        if self.linked_turn:
            return ""
        marker = "\nMaez replied: " if self.text.startswith("the owner asked: ") else "\nMaez: "
        if self.owner_chars is not None:
            header = re.match(r"the owner (?:\([^\r\n)]+\)|asked): ", self.text)
            if not header or type(self.owner_chars) is not int or self.owner_chars < 0:
                return ""
            tail = self.text[header.end() + self.owner_chars:]
            return tail[len(marker):] if tail.startswith(marker) else ""
        # Older transcripts have no recorded length. Use only the trailing
        # reply, excluding owner text and any earlier quoted delimiters.
        return self.text.rpartition(marker)[2] if marker in self.text else ""

    def age_phrase(self, now: datetime) -> str:
        delta = now - self.timestamp
        seconds = max(int(delta.total_seconds()), 0)
        if seconds < 90:
            return f"{seconds}s ago"
        minutes = seconds // 60
        if minutes < 90:
            return f"{minutes}m ago"
        hours = minutes // 60
        if hours < 48:
            return f"{hours}h ago"
        return f"{hours // 24}d ago"


@dataclass(frozen=True)
class ObservationWindow:
    """A temporally-ordered sample, newest last."""

    items: tuple[Observation, ...]
    total_rows: int
    pool_size: int
    unparseable_count: int

    @property
    def newest(self) -> Observation:
        return self.items[-1]

    @property
    def oldest(self) -> Observation:
        return self.items[0]

    @property
    def row_ids(self) -> tuple[str, ...]:
        return tuple(item.row_id for item in self.items)

    def span_seconds(self) -> float:
        return (self.newest.timestamp - self.oldest.timestamp).total_seconds()


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _rows_from_result(result: Any) -> list[Observation]:
    """Build observations from a chroma-shaped get() result."""
    if not isinstance(result, dict):
        return []
    ids = result.get("ids") or []
    documents = result.get("documents") or []
    metadatas = result.get("metadatas") or []
    rows: list[Observation] = []
    for index, row_id in enumerate(ids):
        metadata = metadatas[index] if index < len(metadatas) else None
        metadata = metadata if isinstance(metadata, dict) else {}
        stamp = _parse_timestamp(metadata.get("timestamp"))
        if stamp is None:
            continue
        document = documents[index] if index < len(documents) else ""
        rows.append(
            Observation(
                row_id=str(row_id),
                text=str(document or ""),
                timestamp=stamp,
                integrity=str(metadata.get("integrity") or ""),
                source_type=str(metadata.get("type") or ""),
                provenance_source=str(metadata.get("provenance_source") or ""),
                trust_tier=str(metadata.get("trust_tier") or ""),
                owner_chars=metadata.get("owner_chars"),
                linked_turn=bool(metadata.get("turn_link_id")),
            )
        )
    return rows


def _newest_timestamp(result: Any) -> datetime | None:
    stamps = [row.timestamp for row in _rows_from_result(result)]
    return max(stamps) if stamps else None


def recent_observation_window(
    collection: Any,
    *,
    window_size: int = DEFAULT_WINDOW_SIZE,
    pool_multiplier: int = DEFAULT_POOL_MULTIPLIER,
    min_pool: int = DEFAULT_MIN_POOL,
) -> tuple[ObservationWindow | None, str]:
    """Return (window, reason). `window` is None when no trustworthy
    temporal ordering could be established — the caller must then not
    describe any sample as recent.

    Items are returned oldest-first so the newest reads last, which is
    the order a reader expects and the position a model attends to most.
    """
    try:
        total = int(collection.count())
    except Exception:
        logger.warning("recent_observations: count() failed", exc_info=True)
        return None, REFUSED_EMPTY
    if total <= 0:
        return None, REFUSED_EMPTY

    pool_size = min(total, max(window_size * pool_multiplier, min_pool))
    tail_offset = max(0, total - pool_size)

    try:
        tail = collection.get(
            limit=pool_size,
            offset=tail_offset,
            include=["documents", "metadatas"],
        )
    except Exception:
        logger.warning("recent_observations: tail fetch failed", exc_info=True)
        return None, REFUSED_EMPTY

    candidates = _rows_from_result(tail)
    fetched = len(tail.get("ids") or []) if isinstance(tail, dict) else 0
    unparseable = max(fetched - len(candidates), 0)
    if len(candidates) < window_size:
        return None, REFUSED_NO_TIMESTAMPS

    # Verify the assumption behind the offset: that insertion order runs
    # with time. If the archive's oldest rows are NEWER than anything in
    # the tail pool, it does not, and a middle row we never scanned could
    # be newer still. Refuse rather than mislabel.
    if tail_offset > 0:
        try:
            head = collection.get(
                limit=min(total, min_pool),
                offset=0,
                include=["metadatas"],
            )
        except Exception:
            logger.warning("recent_observations: head probe failed", exc_info=True)
            return None, REFUSED_NONMONOTONIC
        head_newest = _newest_timestamp(head)
        tail_newest = max(row.timestamp for row in candidates)
        if head_newest is not None and head_newest > tail_newest:
            logger.warning(
                "recent_observations: refusing window — head row %s is newer "
                "than the whole tail pool (%s); insertion order is not "
                "time-correlated",
                head_newest.isoformat(),
                tail_newest.isoformat(),
            )
            return None, REFUSED_NONMONOTONIC

    candidates.sort(key=lambda row: row.timestamp)
    selected = tuple(candidates[-window_size:])
    return (
        ObservationWindow(
            items=selected,
            total_rows=total,
            pool_size=len(candidates),
            unparseable_count=unparseable,
        ),
        "ok",
    )


def render_observation_window(
    window: ObservationWindow,
    *,
    now: datetime | None = None,
    annotate_proactive_sent: bool = False,
) -> str:
    """Render the window for cognition, oldest first.

    Every line carries its age, and rows the substrate has tagged as
    historical say so on their own line. Nothing here describes an old
    row as a current observation.
    """
    moment = now or datetime.now(timezone.utc)
    lines: list[str] = []
    for index, item in enumerate(window.items, start=1):
        marker = f" [{item.integrity}]" if item.integrity else ""
        if annotate_proactive_sent and item.source_type == "proactive_opinion":
            marker += " [already_sent_to_owner]"
        elif annotate_proactive_sent and item.source_type == "telegram_exchange":
            marker += " [recent_telegram_exchange]"
        lines.append(
            f"{index}. ({item.timestamp.isoformat()} — "
            f"{item.age_phrase(moment)}){marker}\n{item.text}"
        )
    return "\n\n".join(lines)


def describe_window_span(
    window: ObservationWindow,
    *,
    now: datetime | None = None,
) -> str:
    """A truthful one-line description of what the sample actually is."""
    moment = now or datetime.now(timezone.utc)
    count = len(window.items)
    return (
        f"the {count} most recent entries in your raw archive by recorded "
        f"time, spanning {window.oldest.age_phrase(moment)} to "
        f"{window.newest.age_phrase(moment)} "
        f"(archive holds {window.total_rows} rows)"
    )


def window_receipt(
    window: ObservationWindow | None,
    reason: str,
    *,
    max_ids: int = 20,
) -> dict:
    """Content-light telemetry: which rows, how old, how selected."""
    if window is None:
        return {"window": "refused", "reason": reason}
    return {
        "window": "ok",
        "reason": reason,
        "item_count": len(window.items),
        "total_rows": window.total_rows,
        "pool_size": window.pool_size,
        "unparseable_count": window.unparseable_count,
        "newest_ts": window.newest.timestamp.isoformat(),
        "oldest_ts": window.oldest.timestamp.isoformat(),
        "span_seconds": int(window.span_seconds()),
        "historical_tagged": sum(1 for i in window.items if i.integrity),
        "row_ids": list(window.row_ids[:max_ids]),
    }


def newest_first(items: Sequence[Observation]) -> list[Observation]:
    """Convenience for callers that want newest-first ordering."""
    return sorted(items, key=lambda row: row.timestamp, reverse=True)
