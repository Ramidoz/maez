# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Research execution receipt — mirrors the spine, writes nowhere canonical.

Same root-id format as `core.actions.execution_identity.new_root_id` (32 hex,
minted once, never derived). A primitive that returned is WC1-like transport
evidence only. A state change is established by the post-observation and by
nothing else.
"""
from __future__ import annotations

import secrets

SCHEMA = "browser_body.research_receipt@0"


def new_root_id() -> str:
    return secrets.token_hex(16)


def research_receipt(*, execution_root_id, action, target_ref_id, pre_observation_id,
                     verification, transport, post_observation_id, state_transition,
                     episode_id=None) -> dict:
    verified = bool((verification or {}).get("ok"))
    started = verified and transport is not None
    changed = list((state_transition or {}).get("changed_fields") or [])
    if changed and not post_observation_id:
        raise ValueError("a state-change claim requires a post-observation identity")
    if started and transport.get("ok") and not post_observation_id:
        raise ValueError("an executed action must be followed by a post-observation")
    if not verified:
        status = "refused"
    elif transport is None:
        status = "not_attempted"
    elif transport.get("ok"):
        status = "transport_ok"
    else:
        status = "transport_failed"
    established = bool(changed) and post_observation_id is not None
    return {
        "schema_version": SCHEMA,
        "provenance_class": "research",
        "execution_root_id": execution_root_id,
        "episode_id": episode_id,
        "action": action,
        "target_ref_id": target_ref_id,
        "pre_observation_id": pre_observation_id,
        "verification": dict(verification or {}),
        "execution_started": started,
        "transport": dict(transport) if transport else None,
        "result_status": status,
        "post_observation_id": post_observation_id,
        "state_transition": dict(state_transition) if state_transition else None,
        "state_change_established": established,
        "witness_class_hint": ("WC3-like" if established else
                               "WC1-like" if started else "none"),
        "note": ("transport success is not task completion; only the post-observation "
                 "establishes what changed"),
    }
