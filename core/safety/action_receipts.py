"""Typed action receipts for claim/receipt reconciliation.

These helpers are deliberately content-light. They expose the action type and
coarse outcome needed to ground a reply claim without carrying snippets, URLs,
or reply text into telemetry.
"""
from __future__ import annotations

from typing import Iterable

ACTION_WEB_SEARCH = "web_search"
ACTION_FETCH_URL = "fetch_url"


def _safe_query(value: object, *, limit: int = 120) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def _result_count(result: dict) -> int:
    try:
        return int(result.get("result_count", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _search_quality_fields(result: dict, *, status: str) -> dict:
    if status != "ok":
        return {}
    rows = result.get("results")
    if not isinstance(rows, list):
        return {}
    try:
        from skills.web_search import _compute_quality

        quality, _count, snippet_chars = _compute_quality(result)
    except Exception:
        count = _result_count(result)
        snippet_chars = sum(
            len((r.get("snippet") or "")[:200])
            for r in rows[:3]
            if isinstance(r, dict)
        )
        quality = "thin" if count < 3 or snippet_chars < 450 else "adequate"
    return {"quality": quality, "snippet_chars": int(snippet_chars)}


def build_search_tool_result(*, query: str, result: dict, source: str) -> dict:
    """Return a typed evidence-envelope ``tool_results`` entry for search."""
    count = _result_count(result)
    # The search skill's success flag means "has snippets". The organ
    # separately reports empty returns and transport failures.
    organ = result.get("organ")
    empty = isinstance(organ, dict) and organ.get("outcome") in (
        "zero_results", "zero_results_incomplete", "zero_results_unconfirmed",
    )
    success = bool(result.get("success")) or (empty and count == 0)
    status = "ok" if success and count > 0 else "empty" if success else "failed"
    backend = str(result.get("source") or result.get("source_type") or "web")
    summary = f"web_search {status} result_count={count} backend={backend}"
    diag_id = str(organ.get("diagnostic_id") or "").strip() if isinstance(organ, dict) else ""
    return {
        "name": ACTION_WEB_SEARCH,
        "tool": ACTION_WEB_SEARCH,
        "action_type": ACTION_WEB_SEARCH,
        "status": status,
        "outcome": organ.get("outcome") if isinstance(organ, dict) else None,
        "summary": summary,
        "query": _safe_query(query),
        "result_count": count,
        "backend": backend,
        "source": source,
        **({"diagnostic_id": diag_id} if diag_id else {}),
        **_search_quality_fields(result, status=status),
    }


def build_fetch_tool_result(
    *, url: str = "", ok: bool, has_text: bool, source: str
) -> dict:
    """Return a content-light typed receipt for a deliberate ``fetch_url`` call."""
    del url  # Keep receipts content-light (never carry raw URL query strings).
    status = "ok" if (ok and has_text) else "empty" if ok else "failed"
    return {
        "name": ACTION_FETCH_URL,
        "tool": ACTION_FETCH_URL,
        "action_type": ACTION_FETCH_URL,
        "status": status,
        "summary": f"fetch_url {status}",
        "source": source,
    }


def planner_search_receipts(tool_calls: Iterable[dict] | None) -> list[dict]:
    """Carry the search handler's report into synthesis, never infer it from prose."""
    receipts = []
    for call in tool_calls or ():
        if not isinstance(call, dict) or call.get("name") != ACTION_WEB_SEARCH or call.get("status") != "ok":
            continue
        state = call.get("exec_state")
        if not isinstance(state, dict):
            continue
        root = state.get("execution_root_id")
        receipt = state.get("search_receipt")
        if (isinstance(root, str) and root and call.get("call_id") == root
                and state.get("authority_decision") == "permitted"
                and state.get("execution_started") is True and state.get("execution_completed") is True
                and state.get("result_status") == "success"
                and isinstance(receipt, dict) and receipt.get("action_type") == ACTION_WEB_SEARCH
                and receipt.get("status") in ("ok", "empty", "failed")):
            receipts.append(dict(receipt, tool_call_id=root))
    return receipts


def planner_fetch_receipts(tool_calls: Iterable[dict] | None) -> list[dict]:
    """Return typed receipts for permitted, completed ``fetch_url`` calls that returned web text."""
    receipts = []
    for call in tool_calls or ():
        if not isinstance(call, dict) or call.get("name") != ACTION_FETCH_URL or call.get("status") != "ok":
            continue
        state = call.get("exec_state")
        if not isinstance(state, dict):
            continue
        root = state.get("execution_root_id")
        if (isinstance(root, str) and root and call.get("call_id") == root
                and state.get("authority_decision") == "permitted"
                and state.get("execution_started") is True and state.get("execution_completed") is True
                and state.get("result_status") == "success"
                and not state.get("failure_class")
                and state.get("web_grounded") is True):
            rec = build_fetch_tool_result(ok=True, has_text=True, source="planner_fetch_url")
            receipts.append(dict(rec, tool_call_id=root))
    return receipts


def planner_fetch_grounded(tool_calls: Iterable[dict] | None) -> bool:
    """True iff at least one verified planner ``fetch_url`` returned external web text."""
    return bool(planner_fetch_receipts(tool_calls))


def iter_action_receipts(evidence_envelope: dict | None) -> Iterable[dict]:
    if not isinstance(evidence_envelope, dict):
        return ()
    tool_results = evidence_envelope.get("tool_results") or []
    if not isinstance(tool_results, list):
        return ()
    return (receipt for receipt in tool_results if isinstance(receipt, dict))


def has_action_receipt(evidence_envelope: dict | None, action_type: str) -> bool:
    """True iff the envelope has a type-matched receipt for ``action_type``."""
    for receipt in iter_action_receipts(evidence_envelope):
        explicit_action_type = receipt.get("action_type")
        if explicit_action_type is not None:
            if explicit_action_type == action_type:
                return True
            continue
        if receipt.get("tool") == action_type or receipt.get("name") == action_type:
            return True
    return False
