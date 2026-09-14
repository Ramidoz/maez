# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""True deltas (AMENDMENT G1): what changed, and proof that applying it to the
previous canonical state reproduces the next one exactly.

A canonical state is a list of rows keyed by an identity field. Its hash is
the sha256 of the canonical JSON of the rows sorted by that key. A delta
carries the added rows, the removed identities, the changed rows (new
content), and O(1) counts for the unchanged; `apply_delta` rebuilds the next
state and refuses when the previous state is not the one the delta was
computed from.
"""
from __future__ import annotations

import hashlib
import json

DELTA_CONTRACT = "delta_state@2"


class StateMismatch(ValueError):
    pass


def _canon(rows, key):
    return json.dumps(sorted(rows, key=lambda r: str(r[key])), sort_keys=True, separators=(",", ":"), default=str)


def state_sha256(rows, key: str) -> str:
    return hashlib.sha256(_canon(rows, key).encode("utf-8")).hexdigest()


def diff(prev_rows, next_rows, key: str) -> dict:
    a = {str(r[key]): r for r in prev_rows}
    b = {str(r[key]): r for r in next_rows}
    added = [b[k] for k in b if k not in a]
    removed = sorted(k for k in a if k not in b)
    changed = [b[k] for k in b if k in a and json.dumps(a[k], sort_keys=True, default=str) != json.dumps(b[k], sort_keys=True, default=str)]
    unchanged = sum(1 for k in b if k in a and k not in {str(c[key]) for c in changed})
    return {"delta_contract": DELTA_CONTRACT, "identity_key": key,
            "previous_state_sha256": state_sha256(prev_rows, key), "next_state_sha256": state_sha256(next_rows, key),
            "added": sorted(added, key=lambda r: str(r[key])), "removed": removed,
            "changed": sorted(changed, key=lambda r: str(r[key])),
            "added_count": len(added), "removed_count": len(removed), "changed_count": len(changed), "unchanged_count": unchanged,
            "previous_count": len(a), "next_count": len(b)}


def apply_delta(prev_rows, payload: dict, key: str) -> list:
    if state_sha256(prev_rows, key) != payload["previous_state_sha256"]:
        raise StateMismatch("the delta was not computed from this previous state")
    rows = {str(r[key]): r for r in prev_rows}
    for k in payload["removed"]:
        rows.pop(k, None)
    for r in payload["changed"]:
        rows[str(r[key])] = r
    for r in payload["added"]:
        rows[str(r[key])] = r
    out = sorted(rows.values(), key=lambda r: str(r[key]))
    if state_sha256(out, key) != payload["next_state_sha256"]:
        raise StateMismatch("applying the delta did not reproduce next_state_sha256")
    return out
