# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Witness classification and root resolution — WITNESSED_CONSEQUENCE_V1.

Reader-side only. These functions decide what a set of records *is*; they
never write, never widen the frozen classes, and never consult a clock.

    WC1  the exact execution channel returned the recorded result
    WC2  the action minted/carried an identity that a later SENSED record
         independently carries
    WC3  the exact state target with mechanically recorded pre/post content

Everything else — temporal adjacency, shared topic, an actuator's own
status flag, inbound-message→reply, cognition→archive lineage — is not
witnessed and comes back as None.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

UNKNOWN = "unknown"

# Keys under which a record may carry the execution root. The audit log
# and the pending card carry it as corroboration; the receipt and the
# consequence row carry it as the root itself.
_ROOT_KEYS = ("execution_root_id", "action_root_id", "call_id")


def root_of(record: dict) -> str:
    """The execution root a record carries, or "" when it carries none.

    Mechanical: looks only at typed identity fields. Nested carriers are
    read where a producer is known to nest them (trace tool_calls,
    consequence extra_json). Nothing is inferred from text.
    """
    if not isinstance(record, dict):
        return ""
    for key in _ROOT_KEYS:
        value = record.get(key)
        if isinstance(value, str) and value:
            return value
    calls = record.get("tool_calls")
    if isinstance(calls, list):
        ids = {str(c.get("call_id") or "") for c in calls if isinstance(c, dict)}
        ids.discard("")
        if len(ids) == 1:
            return ids.pop()
    extra = record.get("extra_json")
    if isinstance(extra, str) and extra:
        try:
            parsed = json.loads(extra)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            value = parsed.get("execution_root_id")
            if isinstance(value, str) and value:
                return value
    return ""


@dataclass
class ResolvedRoot:
    root: str
    canonical: Optional[dict] = None
    corroboration: list = field(default_factory=list)


def resolve_root(records: list[dict]) -> ResolvedRoot:
    """Collapse the records of one execution onto one evidential root.

    - all carried roots agree → that root; the execution receipt (when
      present) is canonical and everything else is corroboration;
    - no record carries a root → UNKNOWN, with nothing promoted;
    - two different roots → ValueError. Two roots are two experiences;
      merging them by proximity is the substitution this exists to stop.
    """
    roots = {root_of(r) for r in records} - {""}
    if not roots:
        return ResolvedRoot(root=UNKNOWN, canonical=None, corroboration=list(records))
    if len(roots) > 1:
        raise ValueError(f"records carry {len(roots)} distinct execution roots: {sorted(roots)}")
    root = roots.pop()
    canonical = None
    corroboration: list[dict] = []
    for r in records:
        if canonical is None and r.get("schema_version") == "execution-receipt-v1":
            canonical = r
        else:
            corroboration.append(r)
    return ResolvedRoot(root=root, canonical=canonical, corroboration=corroboration)


def _completed(acted: dict) -> bool:
    return bool(acted.get("execution_completed"))


def witness_class(*, acted: dict, sensed: dict) -> Optional[str]:
    """Which frozen class, if any, joins `acted` to `sensed`.

    Order matters only for reporting: a record can satisfy more than one
    class, and the strongest structural claim is returned.
    """
    if not isinstance(acted, dict) or not isinstance(sensed, dict):
        return None
    root = root_of(acted)
    if not root:
        return None
    # An unexecuted attempt never acquires a world consequence.
    if not _completed(acted):
        return None
    # WC3: exact state target with pre/post content identity.
    st = acted.get("state_transition")
    if (
        sensed is acted
        and isinstance(st, dict)
        and st.get("target_path")
        and st.get("post_sha256")
        and "pre_sha256" in st
    ):
        return "WC3"
    # WC1: the execution channel returned the result being recorded — an
    # exit code, or the returned output itself for channels without one.
    if sensed is acted and (
        acted.get("returncode") is not None
        or acted.get("output_sha256")
        or acted.get("transport_return")
    ):
        return "WC1"
    # WC2: a distinct SENSED record independently carries the same root.
    if sensed is not acted and root_of(sensed) == root:
        return "WC2"
    return None


def attempt_witnessed(record: dict) -> bool:
    """True when the record carries an execution root — and NOTHING more.

    Root presence proves the identity of an attempt. It does not prove
    authority, start, completion, success or any external consequence.
    Every reader that wants those must read the terminal fields and the
    witness class; this predicate exists so that the weaker claim has a
    name and cannot be confused with the stronger ones.
    """
    return bool(root_of(record))


def executed_transitions(records: list[dict]) -> list[dict]:
    """The population an E1-class consumer may draw executed transitions from.

    A record qualifies only when its terminal evidence says the execution
    completed, a frozen witness class holds on it, AND it is ordinary life.
    An authority-refused root, a started-but-unfinished root, or a
    test-process row never enters — however present its root is.
    """
    out = []
    for r in records or []:
        if not isinstance(r, dict):
            continue
        if not r.get("execution_completed"):
            continue
        if witness_class(acted=r, sensed=r) is None:
            continue
        if not is_ordinary_life(r):
            continue
        out.append(r)
    return out


def is_ordinary_life(record: dict) -> bool:
    """True only when the row says, mechanically, that it is ordinary life.

    Absence is unknown, and unknown is not ordinary.
    """
    return isinstance(record, dict) and record.get("provenance_class") == "ordinary_life"
