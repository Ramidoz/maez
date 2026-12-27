from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable

from core.policies.exceptions import CrossBondAccessError, SubjectBoundaryRefused
from core.policies.third_party_subject_gate import (
    SubjectKind,
    enforce_subject_boundary,
)
from core.search.query import ambient_web_refusal, public_search_allowed


DiagnosticSink = Callable[[dict], None]


@dataclass(frozen=True)
class ProvenancedQuery:
    bond_id: str
    query_text: str
    subject_kind: SubjectKind | str
    subject_ref: str | None = None
    provider_hint: str | None = None


def _digest(value: str | None) -> str | None:
    if not value:
        return None
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def build_curiosity_query(origin, *, query_text: str) -> ProvenancedQuery:
    """D37. Terms must be separately chosen, never derived from a private seed."""
    if (not origin.bond_id or origin.bond_id == "_LEGACY" or origin.third_party_blocked
            or not public_search_allowed(origin.question, origin.subject_kind, subject_ref=origin.subject_ref)
            or not public_search_allowed(query_text, origin.subject_kind)):
        raise SubjectBoundaryRefused("public curiosity subject required")
    return ProvenancedQuery(origin.bond_id, query_text, origin.subject_kind, origin.subject_ref)


def public_request_allowed(origin, action: str, params: dict) -> bool:
    """Construction gate. Both the originating question and the new target must pass."""
    if action not in ("web_search", "fetch_url") or ambient_web_refusal(action, params):
        return False
    try:
        build_curiosity_query(origin, query_text=params["query" if action == "web_search" else "url"])
    except SubjectBoundaryRefused:
        return False
    return True


def _emit_cross_bond_refusal(
    *,
    requested_bond_id: str,
    query: ProvenancedQuery,
    diagnostic_sink: DiagnosticSink | None,
) -> None:
    if diagnostic_sink is None:
        return
    if getattr(diagnostic_sink, "accepts_raw_diagnostic_fields", False):
        diagnostic_sink(
            {
                "event_type": "CROSS_BOND_ACCESS_REFUSED",
                "requested_bond_id": requested_bond_id,
                "query_bond_id": query.bond_id,
                "surface": "fetch_for_curiosity",
            }
        )
        return
    diagnostic_sink(
        {
            "event_type": "CROSS_BOND_ACCESS_REFUSED",
            "requested_bond_digest": _digest(requested_bond_id),
            "query_bond_digest": _digest(query.bond_id),
            "surface": "fetch_for_curiosity",
        }
    )


def fetch_for_curiosity(
    *,
    bond_id: str,
    query: ProvenancedQuery,
    request_id: str | None = None,
    diagnostic_sink: DiagnosticSink | None = None,
):
    if query.bond_id != bond_id:
        _emit_cross_bond_refusal(
            requested_bond_id=bond_id,
            query=query,
            diagnostic_sink=diagnostic_sink,
        )
        raise CrossBondAccessError("query bond_id does not match requested bond")
    enforce_subject_boundary(query, diagnostic_sink=diagnostic_sink)
    if not bond_id or bond_id == "_LEGACY" or not public_search_allowed(
        query.query_text, query.subject_kind, subject_ref=query.subject_ref
    ):
        raise SubjectBoundaryRefused("public curiosity subject required")
    # Compatibility entry point. The configured organ owns transport, request
    # IDs, credentials, cache and allowance. No caller-selected provider.
    from skills.web_search import search

    result = search(query.query_text, subject_kind=query.subject_kind)
    return {**result, "trust_tier": "untrusted", "provenance_source": "external_web"}
