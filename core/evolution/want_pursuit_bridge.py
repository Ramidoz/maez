"""Want->Pursuit bridge v0.

The bridge seeds work orders into the existing wondering workshop, raises
advisory satisfied-proposals, and can record owner-confirmed satisfaction
when the owner approves one of those proposals.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from core.evolution import wants as wants_mod

_LOG = logging.getLogger(__name__)

REFRACTORY_S = 30.0
WANT_SOURCE_PREFIX = "want:"
TERMINAL_PROPOSAL_ACTION = "want_terminal_proposal"


def template_question(want_statement: str) -> str:
    return (
        "What bounded, read-only investigation would advance this want: "
        f"{(want_statement or '').strip()}?"
    )


def source_for(want_id: str) -> str:
    return f"{WANT_SOURCE_PREFIX}{want_id}"


def want_id_from_source(source: str) -> str | None:
    value = str(source or "")
    if not value.startswith(WANT_SOURCE_PREFIX):
        return None
    return value[len(WANT_SOURCE_PREFIX) :]


def want_pursuit_trail(wonderings_store: Any, want_id: str) -> list[dict]:
    return wonderings_store.list_by_source(source_for(want_id))


def record_terminal_approval_satisfaction(wants_store: Any, card: Any) -> str | None:
    """Record owner-confirmed satisfaction for an approved terminal want card."""
    if wants_store is None:
        return None

    if getattr(card, "action", None) != TERMINAL_PROPOSAL_ACTION:
        return None

    params = getattr(card, "params", None) or {}
    if params.get("proposed") != "satisfied":
        return None

    want_id = str(params.get("want_id") or "").strip()
    request_id = str(getattr(card, "request_id", "") or "").strip()
    if not want_id or not request_id:
        return None

    current = wants_store.current_state(want_id)
    if not current or current.get("active_state") != "active":
        return None

    return wants_store.record_event(
        want_id=want_id,
        statement=str(current.get("statement") or ""),
        event_type=wants_mod.EVENT_SATISFIED,
        evidence={
            "basis": "owner_confirmed",
            "source": "decision_pipeline",
            "summary": "Owner confirmed this pending terminal proposal.",
            "external_object_ref": f"pending_card:{request_id}",
        },
    )


def _updated_at(want: dict) -> float:
    # Wants.active_wants() returns the latest append-only event, stamped ts.
    return float(want.get("ts") or want.get("updated_at") or 0.0)


def _superseded(row: dict, want: dict, bond_id: str | None) -> bool:
    """Only an orphan or an outdated question on this bond is replaceable."""
    if row.get("status") not in {"open", "active"} or not bond_id:
        return False
    if row["bond_id"] == "_LEGACY" and bond_id != "_LEGACY":
        return True
    return row["bond_id"] == bond_id and row["question"] != template_question(want["statement"])


def _has_fresh_work(store, row: dict, want: dict | None, now: float) -> bool:
    """A stalled local probe stays in history without buying another turn."""
    if not row.get("last_advanced"):
        return True
    if store.last_probe_interrupted(row["id"]):
        return now - row["last_advanced"] >= REFRACTORY_S
    if store.probe_added_evidence(row["id"]):
        return True
    if want and _updated_at(want) > row["last_advanced"]:
        return True
    return any(
        item["observed"] and item["created_at"] > row["last_advanced"]
        for item in store.recent_investigations(row["id"])
    )


def _wants_with_open_proposal(cards_store: Any) -> set[str]:
    out: set[str] = set()
    for card in cards_store.list_open_by_action(TERMINAL_PROPOSAL_ACTION):
        want_id = (getattr(card, "params", None) or {}).get("want_id")
        if want_id:
            out.add(str(want_id))
    return out


def can_advance(store, row, *, wants_store, cards_store, bond_id: str) -> bool:
    """Recheck a previously seeded order before spending another cycle."""
    want_id = want_id_from_source(row.get("source"))
    if not want_id or wants_store is None or cards_store is None or row.get("bond_id") != bond_id:
        return False
    want = wants_store.current_state(want_id)
    return bool(
        want and want["active_state"] == "active"
        and not wants_mod.is_hard_want(want["statement"])
        and want_id not in _wants_with_open_proposal(cards_store)
        and not _superseded(row, want, bond_id)
        and _has_fresh_work(store, row, want, time.time())
    )


def select_want(
    wants_store: Any,
    wonderings_store: Any,
    cards_store: Any,
    *,
    cooldown_s: float = REFRACTORY_S,
    now: float,
    is_hard_want,
    bond_id: str | None = None,
) -> dict | None:
    """Least-recently-pursued eligible active want, or None.

    The old cooldown argument can shorten the physical floor. Expiry alone
    never provides evidence. A later event must postdate the last attempt.

    is_hard_want is required: hard/autonomy wants are not work orders. Callers
    that deliberately want no exclusion must pass ``lambda _: False``.
    """
    active = {row.get("want_id"): row for row in wants_store.active_wants()}
    if not active:
        return None
    blocked = _wants_with_open_proposal(cards_store)
    # Preserve one working inquiry at a time. A stalled one remains open
    # for its own evidence, without monopolizing every other want.
    for row in wonderings_store.list_open(limit=-1):
        wid = want_id_from_source(row.get("source"))
        if not wid or wid in blocked:
            continue
        if bond_id is not None:
            if row.get("bond_id") != bond_id or wid not in active:
                continue
            if is_hard_want(active[wid]["statement"]) or _superseded(row, active[wid], bond_id):
                continue
        if _has_fresh_work(wonderings_store, row, active.get(wid), now):
            return None
        blocked.add(wid)

    candidates: list[tuple[float, dict]] = []
    for want in active.values():
        want_id = str(want.get("want_id") or "")
        if not want_id or want_id in blocked:
            continue
        if is_hard_want(str(want.get("statement") or "")):
            continue
        trail = want_pursuit_trail(wonderings_store, want_id)
        outstanding = [
            row for row in trail if row.get("status") in {"open", "active", "blocked_pending_approval"}
        ]
        if any(not _superseded(row, want, bond_id) for row in outstanding):
            continue
        last = max(
            (float(row.get(key) or 0) for row in trail
             for key in ("created_at", "last_advanced", "resolved_at")),
            default=0.0,
        )
        # Replacing an outstanding orphan continues that inquiry. Earlier
        # closed orders cannot consume the outstanding work a second time.
        if trail and not outstanding:
            if _updated_at(want) <= last or now - last < min(cooldown_s, REFRACTORY_S):
                continue
        candidates.append((last, want))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def seed_work_order(wonderings_store: Any, want: dict, *, bond_id: str | None = None) -> int:
    if not bond_id:
        from core.memory import identity

        bond_id = identity.user_profile_id()
    want_id = str(want.get("want_id") or "")
    statement = str(want.get("statement") or "")
    if not want_id or wants_mod.is_hard_want(statement):
        raise ValueError("requires an identified, non-hard want")
    question = template_question(statement)
    bond_id = bond_id or "_LEGACY"
    replaced = tuple(
        row["id"] for row in want_pursuit_trail(wonderings_store, want_id)
        if _superseded(row, want, bond_id)
    )
    wondering_id = wonderings_store.add(
        question, source=source_for(want_id), bond_id=bond_id, supersede=replaced,
    )
    _LOG.info(
        "want-pursuit seeded work order: want=%s wondering=%s",
        want_id,
        wondering_id,
    )
    return int(wondering_id)


def maybe_propose_terminal(
    advance_result: dict | None,
    wonderings_store: Any,
    cards_store: Any,
) -> str | None:
    """Raise an advisory satisfied proposal for resolved want-wonderings only."""
    if not advance_result or advance_result.get("action") != "resolved":
        return None

    wondering_id = advance_result.get("wondering_id")
    row = wonderings_store.get(wondering_id) if wondering_id is not None else None
    if not row:
        return None

    want_id = want_id_from_source(str(row.get("source", "")))
    if not want_id:
        return None

    conclusion = str(advance_result.get("text") or row.get("conclusion") or "")
    card = cards_store.create_card(
        action=TERMINAL_PROPOSAL_ACTION,
        params={
            "want_id": want_id,
            "proposed": "satisfied",
            "conclusion": conclusion,
            "wondering_id": wondering_id,
        },
        reason="want-pursuit: a resolved pursuit suggests this want may be satisfied",
        plain_english=(
            "A want-sourced pursuit reached a conclusion. Review whether "
            "this want should be marked satisfied; I will not close it myself."
        ),
    )
    request_id = getattr(card, "request_id", None) or getattr(card, "id", None)
    _LOG.info(
        "want-pursuit advisory proposal: want=%s wondering=%s card=%s",
        want_id,
        wondering_id,
        request_id,
    )
    return str(request_id) if request_id is not None else None
