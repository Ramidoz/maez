"""Tavily basic search as a Search Organ V1 provider (Decisions 26, 34, 37)."""
from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import sqlite3
import time
from urllib.parse import urlsplit

from core.egress import external_fetch
from core.infra import secrets
from core.search.searxng_client import DEGRADED, DOWN, HEALTHY, OUTCOME_SCHEMA, SearchBackend
from core.search.tavily_allowance import TavilyAllowance, autonomous_search


def _validate_result_url(value: str) -> None:
    # urlsplit strips some control characters and validates ports lazily.
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError
    url = urlsplit(value)
    host = url.hostname
    if (url.scheme not in ("http", "https") or not host or url.username is not None
            or url.netloc.endswith(":") or url.port == 0):
        raise ValueError
    if url.netloc.startswith("["):
        if "%" in host or not re.fullmatch(r"\[[^]]+\](?::[0-9]+)?", url.netloc):
            raise ValueError
        ipaddress.IPv6Address(host)
        return
    domain = host.encode("idna").decode("ascii").removesuffix(".")
    if len(domain) > 253 or any(not re.fullmatch(
            r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in domain.split(".")):
        raise ValueError
    if re.fullmatch(r"[0-9.]+", domain):
        ipaddress.IPv4Address(domain)


def _rows(text):
    data = json.loads(text)
    if (not isinstance(data, dict) or data.get("success", True) is not True or data.get("error")
            or str(data.get("status", "ok")).strip().casefold() not in ("ok", "success", "200")
            or "detail" in data
            or not isinstance(data.get("results"), list)):
        raise ValueError
    rows = []
    for item in data["results"]:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip()
                                                 for k in ("title", "url", "content")):
            raise ValueError
        _validate_result_url(item["url"])
        row = {k: item[k] for k in ("title", "url", "content", "published_date", "score") if k in item}
        if row.get("score") is not None and (type(row["score"]) not in (int, float)
                                             or not math.isfinite(row["score"])):
            raise ValueError
        if row.get("published_date") is not None and not isinstance(row["published_date"], str):
            raise ValueError
        rows.append(dict(row, engines=["tavily"]))
    key = secrets.get_secret("TAVILY_API_KEY")
    if key and key in str(rows):  # also reject JSON-escaped credential reflections
        raise ValueError
    return rows


class TavilyBackend(SearchBackend):
    def __init__(self):
        self._last = None

    def readiness(self):
        if os.environ.get("MAEZ_SEARCH_BACKEND") != "tavily":
            return "allowance_revoked"
        if not external_fetch.tavily_credentials_ready():
            return "missing_credentials"
        try:
            return TavilyAllowance().status(autonomous=autonomous_search())["reason"]
        except (OSError, sqlite3.Error):
            return "allowance_unavailable"

    def recent_status(self, max_age_s: float) -> str:
        if self.readiness():
            return DOWN
        last = self._last
        if last is None or time.monotonic() - last[0] >= max_age_s:
            return "unknown"
        return last[1]

    def health(self) -> str:
        status = self.recent_status(30)
        return DEGRADED if status == "unknown" else status

    def search(self, query: str, max_results: int = 8) -> list[dict]:
        report = self.search_detailed(query, max_results)
        if report["reason"]:
            raise RuntimeError(report["reason"])
        return report["results"]

    def search_detailed(self, query: str, max_results: int = 8, *,
                        topic="general", subject_kind="public_topic") -> dict:
        start = time.monotonic()
        raw, budget, diagnostic_id, sent = [], {}, "", False
        try:
            fetched, budget = external_fetch.post_tavily_search(
                query=query, max_results=max_results, topic=topic, subject_kind=subject_kind)
            diagnostic_id = fetched.request_id
            sent = fetched.preflight_status == "allowed"
            reason = None if fetched.ok else fetched.reason_codes[0]
            if fetched.ok:
                raw = _rows(fetched.text)
        except (sqlite3.Error, OSError):
            reason = "allowance_unavailable"
        except (ValueError, TypeError, RecursionError):
            reason = "backend_invalid_response"
        except Exception:
            reason = "organ_error"
        latency = int((time.monotonic() - start) * 1000)
        rows = raw[:max_results] if raw else []
        if reason:
            outcome = "unavailable"
            status = {"auth_failed": "access_denied", "rate_limited": "throttled"}.get(
                reason, "error" if sent else "not_run")
        else:
            outcome = "results" if rows else "zero_results"
            status = "returned_results" if rows else "responded_empty"
        if sent or reason == "backend_unreachable":
            self._last = time.monotonic(), DEGRADED if reason else HEALTHY
        provider = dict(name="tavily", status=status, results=len(rows), results_backend=len(raw),
                        other_content=0, latency_ms=latency if sent else None,
                        backend_suspended=False, organ_cooldown_remaining_s=0)
        return dict(schema=OUTCOME_SCHEMA, query=query, backend="tavily", backend_reason=reason,
                    outcome=outcome, reason=reason, latency_ms=latency, paced_ms=0,
                    providers=[provider], results=rows, result_count=len(rows),
                    backend_result_count=len(raw), attempted_set_known=True, timing_known=sent,
                    engines_selected_by_query=False, malformed_backend_entries=0,
                    budget=budget, diagnostic_id=diagnostic_id)
