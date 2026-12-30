# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Verified, public owner utterances from an isolated ledger.

A turn is not promoted biography. Neither an envelope nor a memory_read_ids
entry proves delivery. Only direct owner observations are roots in this
adapter. In particular a model reply cannot become independent testimony.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

from core.ledger import chain, migrate, span_reader, taint_stamping


def _verified_span(db: sqlite3.Connection) -> span_reader.SpanReadResult:
    # read_span opens its own mode=ro handle, which can create SQLite WAL
    # sidecars. Reuse its verifier on the reader's immutable snapshot instead.
    high = span_reader._fetch_high_water(db)
    rows = span_reader._load_turns_through_high_water(db, high)
    head = span_reader._fetch_head_hash(db)
    ordered, violations = span_reader._walk_chain(rows)
    if (
        violations
        or not ordered
        or ordered[0]["chain_hash"] != chain.compute_chain_hash(migrate.GENESIS_ROW, None)
        or len(ordered) != db.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
        or chain.verify_chain(ordered)
        or span_reader._head_pointer_violation(head, ordered)
    ):
        raise span_reader.SpanReadError("unverified ledger", reason="chain_verification_failed")
    return span_reader.SpanReadResult(-1, high, ordered)


def _instant(timestamp: float) -> datetime:
    return datetime.fromtimestamp(timestamp, timezone.utc)


def read_ledger(reader):
    """Return Layer-0 rows, availability issues and verified committed high-water."""
    from core.plastic.memory_experiment_reader import UnavailableSource, utc

    name = "ledger.db"
    try:
        if not reader.path(name).is_file():
            return [], [UnavailableSource(name, "absent")], None
        with reader.connect(name) as db:
            span = _verified_span(db)
    except span_reader.SpanReadError as exc:
        return [], [UnavailableSource(name, exc.reason)], None
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, OverflowError):
        return [], [UnavailableSource(name, "invalid_ledger")], None

    records = []
    issues = []
    observations = {}
    for row in span.rows:
        if row["turn_kind"] != "user_message" or row["tenant_id"] != reader.bond_scope:
            continue
        try:
            if (
                row["lifecycle_stage"] != reader.lifecycle_stage
                or row["privacy_access"] != "public"
            ):
                continue
            stamp = taint_stamping.validate_turn_stamp(
                turn_kind=row["turn_kind"],
                taint_labels=json.loads(row["taint_labels_json"]),
                privacy_access=row["privacy_access"],
                caller=row["raw_surface"] or row["surface"],
            )
            if stamp.taint_labels != ("owner_utterance",):
                continue
            identity = row["turn_id"]
            if (
                not isinstance(identity, str)
                or not identity.strip()
                or not isinstance(row["raw_text"], str)
            ):
                raise ValueError("invalid owner observation")
            # Migration 0006 distinguishes lived time from commit time. No
            # earlier producer time is observable for a pre-0006 submission.
            acquired = _instant(row["timestamp"])
            submitted = row.get("submitted_at")
            occurred = acquired if submitted is None else _instant(submitted)
            roots = (identity,)
            target = row["correction_of"]
            if target is not None:
                previous = observations.get(target)
                if previous is None or previous[0] > max(occurred, acquired):
                    issues.append(UnavailableSource(name, "missing_ancestry"))
                    continue
                roots += previous[1]

            # Chain bytes deliberately omit lifecycle, submission identity,
            # submitted_at and audit fields. Bind the entire observation here.
            canonical = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False)
            records.append(
                dict(
                    source_id=identity,
                    source_kind="user_message",
                    bond_scope=row["tenant_id"],
                    occurred_at_utc=utc(occurred),
                    acquired_at_utc=utc(acquired),
                    occurrence_hash=hashlib.sha256(canonical.encode()).hexdigest(),
                    authorship="owner",
                    trust_and_taint="owner_utterance",
                    granted_flows=("memory_experiment",),
                    root_ancestry=roots,
                    promoted_biography=False,
                    content_sha256=hashlib.sha256(row["raw_text"].encode()).hexdigest(),
                    text=row["raw_text"],
                    correction_of=target,
                )
            )
            observations[identity] = (max(occurred, acquired), roots)
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            issues.append(UnavailableSource(name, "invalid_observation"))
    return records, issues, span.high_water
