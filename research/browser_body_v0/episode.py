# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Current-episode events — the minimum for B6, append-only.

State is a fold over events, never a mutable label. Every transition is an
event carrying evidence. A timeout makes the folded state `stale`; it never
implies completion or failure.
"""
from __future__ import annotations

from research.browser_body_v0 import isolation as iso

SCHEMA = "browser_body.episode_event@0"
STATES = ("open", "pending_action", "post_state_verified", "interrupted", "resumed",
          "diverged", "completed", "aborted")
ALLOWED = {
    None: {"open"},
    "open": {"pending_action", "post_state_verified", "interrupted", "aborted"},
    "pending_action": {"post_state_verified", "interrupted", "aborted"},
    "post_state_verified": {"pending_action", "completed", "interrupted", "aborted"},
    "interrupted": {"resumed", "diverged", "aborted"},
    "resumed": {"pending_action", "post_state_verified", "completed", "aborted"},
    "diverged": {"aborted"},
    "completed": set(),
    "aborted": set(),
}
REQUIRED_EVIDENCE = {
    "interrupted": ("writer_alive", "liveness_basis"),
    "resumed": ("compared_fields", "differing_fields", "fresh_observation_id"),
    "diverged": ("compared_fields", "differing_fields", "fresh_observation_id"),
}


class IllegalTransition(ValueError):
    pass


class SequenceGap(ValueError):
    pass


def episode_event(*, episode_id, kind, sequence, evidence, writer, observed_mono,
                  observed_wall) -> dict:
    if kind not in STATES:
        raise ValueError(f"unknown episode state {kind!r}")
    return {
        "schema_version": SCHEMA,
        "provenance_class": "research",
        "record_kind": "episode_event",
        "episode_id": episode_id,
        "kind": kind,
        "sequence": int(sequence),
        "evidence": dict(evidence or {}),
        "writer": dict(writer),
        "observed_mono": dict(observed_mono),
        "observed_wall": dict(observed_wall),
    }


def read(log_path) -> list:
    return iso.read_jsonl(log_path)


def _check(prev_kind, event):
    kind = event["kind"]
    if kind not in ALLOWED.get(prev_kind, set()):
        raise IllegalTransition(f"{prev_kind} -> {kind} is not a transition")
    for key in REQUIRED_EVIDENCE.get(kind, ()):
        if key not in event["evidence"]:
            raise ValueError(f"{kind} requires evidence {key!r}")
    if kind == "interrupted" and event["evidence"]["writer_alive"] is not False:
        raise ValueError("interrupted requires writer_alive=False evidence")
    if kind == "resumed" and event["evidence"]["differing_fields"]:
        raise ValueError("resumed with differing fields is diverged")
    if kind == "diverged" and not event["evidence"]["differing_fields"]:
        raise ValueError("diverged requires at least one differing field")


def append(event, log_path) -> dict:
    events = read(log_path)
    prev = events[-1] if events else None
    expected = (prev["sequence"] + 1) if prev else 0
    if event["sequence"] != expected:
        raise SequenceGap(f"expected sequence {expected}, got {event['sequence']}")
    if prev and prev["episode_id"] != event["episode_id"]:
        raise IllegalTransition("one log, one episode")
    _check(prev["kind"] if prev else None, event)
    iso.write_jsonl(event, log_path)
    return event


def fold(events, *, now_mono_ns, stale_after_ns, now_clock_domain=None) -> dict:
    if not events:
        return {"state": None, "ancestry": [], "freshness": "unknown", "last_sequence": None}
    last = events[-1]
    dom = last["observed_mono"].get("clock_domain")
    if now_clock_domain is not None and now_clock_domain != dom:
        fresh = "unknown"
    else:
        fresh = ("stale" if now_mono_ns - int(last["observed_mono"]["mono_ns"]) > stale_after_ns
                 else "fresh")
    return {
        "episode_id": last["episode_id"],
        "state": last["kind"],
        "ancestry": [e["kind"] for e in events],
        "last_sequence": last["sequence"],
        "last_evidence": last["evidence"],
        "freshness": fresh,
        "freshness_note": "stale means no recent event; it is not completion or failure",
    }
