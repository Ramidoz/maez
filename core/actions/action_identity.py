# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Execution identity — when are two action requests the same request?

THE DEFECT (2026-08-31, live and reproduced offline)

The planner pass suppressed repeats with:

    (action, params.get("cmd") or params.get("path") or "")

For `read_file` that is (action, path) — the aperture is not in it. So
the second window of a file was treated as a repeat of the first,
silently skipped, and cognition was told:

    "you proposed 'read_file' with the same parameters earlier in this
     pass and it already executed. The transcript above has the result."

Both halves could be false. The parameters were not the same — the
offset differed — and the transcript did not have the result. Across
four live turns the planner emitted the correct continuation every time
and was blocked every time; the turn trace recorded only the call that
ran, so the attempts were invisible and the behaviour was misread as a
choice to stop.

`search_files` escaped only by accident: its params carry `pattern` and
`directory`, so its key was (action, "") and the guard required a
non-empty second element. It was never deduped at all. Neither the
blocking nor the exemption was principled.

THE INVARIANT

    Dedup suppresses only the same execution-relevant action request.
    Moving a sensory aperture is a different action request.

Explanatory metadata is excluded: `reason` tells the owner why, not the
machine what, and including it would let a reworded justification
smuggle a genuine repeat past the guard.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

# Prose written for a human reader. Never part of execution identity.
EXPLANATORY_PARAMS = frozenset({
    "reason", "reasoning", "plain_english", "why", "purpose", "intent",
})

# Where omitting a parameter means exactly what passing its default
# means, both must normalize to one identity — otherwise
# read_file(path) and read_file(path, offset=0) look like different
# requests and the first window would be read twice.
_IMPLICIT_DEFAULTS: dict[str, dict[str, Any]] = {
    "read_file": {"offset": 0},
    "search_files": {"offset": 0},
}


def execution_params(action: str, params: dict | None) -> dict:
    """The parameters that determine what would actually happen."""
    if action in ("organ_forge", "memory_lens", "workshop_reactor", "worktree_lab"):
        return dict(params or {})
    if action in ("workshop_skill", "workshop_apprentice"):
        return {k: v for k, v in (params or {}).items() if k not in ("reason", "reasoning")}
    if action == "consult_frontier":
        if "receipt_id" in (params or {}) or "offset" in (params or {}):
            return dict(params)
        # All keys and types are significant here, including unknown ones.
        # Only omitted optional arguments are equivalent to their defaults.
        return {"provider": "codex", "context": "", **(params or {})}
    if action in ("read_file", "search_files", "self_inspect") and (
        {"content_query", "start_line", "end_line"} & (params or {}).keys()
    ):
        # Strict typed options: a corrected request must survive a failed one.
        return {k: v for k, v in params.items() if k not in EXPLANATORY_PARAMS}
    out: dict[str, Any] = {}
    for key, value in (params or {}).items():
        if key in EXPLANATORY_PARAMS:
            continue
        if isinstance(value, bool):
            out[key] = value
            continue
        # "0" and 0 are the same position.
        if isinstance(value, str) and value.strip().removeprefix("-").isdecimal():
            try:
                value = int(value.strip())
            except ValueError:
                pass  # Overlong integers remain text. Never echo an invalid argument.
        out[key] = value
    for key, default in _IMPLICIT_DEFAULTS.get(action, {}).items():
        if out.get(key) in (None, ""):
            out[key] = default
    return out


def execution_fingerprint(action: str, params: dict | None) -> str:
    """A stable identity for one execution request.

    Canonical serialization (sorted keys, no whitespace) so that key
    order and formatting never make one request look like two.
    """
    payload = json.dumps(
        {"action": str(action or ""), "params": execution_params(action, params)},
        sort_keys=True, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def fingerprint_summary(action: str, params: dict | None, cap: int = 120) -> str:
    """Short human/log-readable form of what made this request distinct."""
    if action in ("consult_frontier", "workshop_skill", "workshop_apprentice", "organ_forge", "memory_lens", "workshop_reactor", "worktree_lab"):
        return f"{action}(arguments omitted)"[:cap]
    items = execution_params(action, params)
    rendered = ",".join(f"{k}={items[k]}" for k in sorted(items))
    if len(rendered) > cap:
        rendered = rendered[:cap] + "…"
    return f"{action}({rendered})"
