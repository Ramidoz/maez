"""Sovereign search body (SearXNG) behind a swappable backend.

The daemon talks to a ``SearchBackend``; only ``SearxngBackend`` touches a live
SearXNG, and only behind ``MAEZ_SEARCH_COMMITMENT_ENABLED`` at the owner witness.
Tests use ``FakeSearchBackend`` — the suite never needs a running SearXNG.

Search Organ V1 (docs/superpowers/specs/2026-10-01-search-organ-v1-design.md):
``search_detailed`` reports what mechanically happened — which providers responded
(SearXNG's Server-Timing), which failed and why (its unresponsive_engines), which it
did not run, and which the organ held back — as a ``search-organ-outcome-v1`` record.
It paces backend requests, applies its own back-off to providers that refuse it, and
never retries. It reports; it never decides what Maez does next.
"""
from __future__ import annotations

import abc
import json
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass

import httpx

from core.egress import external_fetch

HEALTHY, DEGRADED, DOWN = "healthy", "degraded", "down"

OUTCOME_SCHEMA = "search-organ-outcome-v1"
OUTCOMES = ("results", "partial_results", "zero_results", "zero_results_incomplete", "zero_results_unconfirmed",
            "unavailable")
UNAVAILABLE_REASONS = ("backend_unreachable", "backend_invalid_response", "backend_redirect_refused",
                       "all_providers_failed", "no_provider_ran", "all_providers_cooling_down",
                       "no_providers_enabled", "organ_error", "invalid_backend",
                       "missing_credentials", "allowance_revoked", "daily_budget_exhausted",
                       "monthly_budget_exhausted", "allowance_unavailable", "auth_failed",
                       "rate_limited", "subject_boundary", "invalid_query", "diagnostic_unavailable")
# Provider statuses, each tied to one mechanical fact:
#   returned_results / responded_empty  SearXNG's Server-Timing lists the engine (it completed a request)
#   throttled / challenged / access_denied / timed_out / error   SearXNG's unresponsive_engines lists it
#   not_run        timing evidence present, engine in neither list: SearXNG reported neither a completion
#                  nor a failure (normally: it did not run the engine for this query's shape; an engine
#                  configured with display_error_messages: false would also fail silently into this)
#   not_reported   no timing evidence; neither results nor a failure were reported (claims nothing more)
#   cooling_down   the organ itself excluded it (own back-off), so it was not sent
PROVIDER_STATUSES = ("returned_results", "responded_empty", "throttled", "challenged", "access_denied",
                     "timed_out", "error", "not_run", "not_reported", "cooling_down")
FAILED = frozenset(("throttled", "challenged", "access_denied", "timed_out", "error"))
MIN_SPACING_S = 2.0            # organ pacing between backend requests (a bounded wait, never a retry)
CONFIG_TTL_S = 600.0
# The organ's OWN back-off after a provider refuses it, set to SearXNG's default
# search.suspended_times (Captcha 3600, TooManyRequests 180, AccessDenied 180). SearXNG may suspend
# for a different time or not at all (duckduckgo raises CAPTCHA with suspended_time=0); this is the
# organ's choice to stop sending, reported as organ_cooldown_remaining_s, never as the provider's.
COOLDOWN_S = {"challenged": 3600.0, "throttled": 180.0, "access_denied": 180.0}
# SearXNG's English error texts (searx/webutils.exception_classname_to_text) -> mechanical status.
# Every request carries the SearXNG preference locale=en (a query parameter; SearXNG merges request
# args into preferences), which fixes the UI-text language without touching the search language.
# Unmatched text becomes "error" and is kept verbatim as backend_text.
_BACKEND_TEXT = (("captcha", "challenged"), ("too many requests", "throttled"),
                 ("access denied", "access_denied"), ("timeout", "timed_out"))
_TEXT_LOCALE = {"locale": "en"}
_TIMING_RE = re.compile(r"^total_\d+_(.+?);dur=([0-9.]+)$")


class OffHostRefused(ConnectionRefusedError):
    """The organ refused to open a connection to anything but SearXNG itself."""


_REDIRECT_REFUSALS = ("preflight_refused_redirect_target", "preflight_refused_redirect_limit", "OffHostRefused")


@dataclass(frozen=True)
class FetchOutcome:
    ok: bool
    text: str
    status_code: int | None
    reason: str | None
    server_timing: str = ""
    request_id: str = ""


def _provider_status(backend_text: str) -> tuple[str, bool]:
    """(status, backend_suspended) from SearXNG's unresponsive-engine text."""
    t = (backend_text or "").strip()
    suspended = t.lower().startswith("suspended:")
    body = t.split(":", 1)[1].strip().lower() if suspended else t.lower()
    for needle, status in _BACKEND_TEXT:
        if needle in body:
            return status, suspended
    return "error", suspended


def _parse_server_timing(header: str) -> dict[str, int] | None:
    """{engine: latency_ms} for engines SearXNG reports as having completed; None if no timing header."""
    if not header or "total;dur=" not in header:
        return None
    out: dict[str, int] = {}
    for part in header.split(","):
        m = _TIMING_RE.match(part.strip())
        if m:
            out[m.group(1)] = int(float(m.group(2)))
    return out


class SearchBackend(abc.ABC):
    @abc.abstractmethod
    def search(self, query: str, max_results: int = 8) -> list[dict]:
        raise NotImplementedError

    @abc.abstractmethod
    def search_detailed(self, query: str, max_results: int = 8) -> dict:
        raise NotImplementedError

    @abc.abstractmethod
    def health(self) -> str:  # HEALTHY | DEGRADED | DOWN
        raise NotImplementedError


class FakeSearchBackend(SearchBackend):
    """Tests only. Scripted results + scriptable health. Never loads SearXNG."""

    def __init__(self, results=None, health=HEALTHY, raises=None):
        self._results = results if results is not None else [{"title": "t", "url": "u", "content": "c"}]
        self._health = health
        self._raises = raises
        self.searched: list[str] = []

    def search(self, query, max_results=8):
        self.searched.append(query)
        if self._raises is not None:
            raise self._raises
        return list(self._results)[:max_results]

    def search_detailed(self, query, max_results=8):
        """The organ contract over scripted results; the provider set is unknown to a fake."""
        rows = self.search(query, max_results=max_results)
        return {"schema": OUTCOME_SCHEMA, "query": query,
                "outcome": "results" if rows else "zero_results_unconfirmed",
                "reason": None, "results": [dict(r) for r in rows], "result_count": len(rows),
                "backend_result_count": len(rows), "providers": [], "latency_ms": 0, "paced_ms": 0,
                "attempted_set_known": False, "timing_known": False, "engines_selected_by_query": False,
                "malformed_backend_entries": 0, "backend": "fake", "backend_reason": None}

    def health(self):
        return self._health


class SearxngBackend(SearchBackend):
    """Live SearXNG client. Local JSON API; health cached briefly.

    CONFIRM the ``/search?q=...&format=json`` shape in the owner-gated smoke (the
    audition proved it) — adapt here if the live shape differs, do not force.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8888",
        timeout_s: float = 8.0,
        health_ttl_s: float = 30.0,
        *,
        opener=None,
        resolver=None,
        clock=None,
        sleep=None,
    ):
        self._base = base_url.rstrip("/")
        self._timeout = timeout_s
        self._health_ttl = health_ttl_s
        self._health_val: str | None = None
        self._health_ts = 0.0
        self._opener = opener
        self._resolver = resolver
        self._lock = threading.RLock()                # one organ, many callers (daemon sense, engine, chat)
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._last_request: float | None = None     # monotonic time of the last backend search request
        self._cooldown_until: dict[str, float] = {}
        self._config_engines: list[str] | None = None
        self._config_ts: float | None = None

    def _search_url(self, query: str) -> str:
        params = urllib.parse.urlencode({"q": query, "format": "json"})
        return self._base + "/search?" + params

    def _allow_loopback_ports(self) -> tuple[int, ...]:
        parsed = urllib.parse.urlsplit(self._base)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return (int(port),)

    def search(self, query, max_results=8):
        fetched = external_fetch.fetch_text(
            fetch_type="web_search",
            url=self._search_url(query),
            caller="skills.web_search.search.searxng",
            timeout_s=self._timeout,
            opener=self._opener,
            resolver=self._resolver,
            allow_loopback_ports=self._allow_loopback_ports(),
        )
        if not fetched.ok:
            raise RuntimeError(",".join(fetched.reason_codes))
        rows = json.loads(fetched.text).get("results", [])[:max_results]
        return [{"title": x.get("title"), "url": x.get("url"), "content": x.get("content")} for x in rows]

    # ------------------------------------------------------------------ Search Organ V1

    def _fetch(self, url: str, *, caller: str = "skills.web_search.search.searxng",
               max_bytes: int = 512 * 1024) -> FetchOutcome:
        """The organ's single HTTP seam to SearXNG, through the egress rail. Never raises.

        Two confinements keep every connection on SearXNG itself: the resolver answers only for
        SearXNG's own host (hostname redirects, e.g. an external !! bang's 302 to the provider, are
        refused by the rail's preflight), and the opener refuses any URL whose host:port is not
        SearXNG's own (covering IP-literal redirect targets, which the rail does not resolve)."""
        try:
            fetched = external_fetch.fetch_text(
                fetch_type="web_search",
                url=url,
                caller=caller,
                timeout_s=self._timeout,
                max_bytes=max_bytes,
                opener=self._confined_opener,
                resolver=self._confined_resolver,
                allow_loopback_ports=self._allow_loopback_ports(),
            )
        except Exception as e:                       # connection refused, timeout, … : unreachable, never a crash
            return FetchOutcome(ok=False, text="", status_code=None, reason=type(e).__name__)
        return FetchOutcome(ok=bool(fetched.ok), text=fetched.text if fetched.ok else "",
                            status_code=fetched.status_code,
                            reason=None if fetched.ok else (",".join(fetched.reason_codes) or "fetch_failed"),
                            server_timing=getattr(fetched, "server_timing", "") or "",
                            request_id=str(getattr(fetched, "request_id", "") or ""))

    def _confined_opener(self, request, timeout=None):
        own = urllib.parse.urlsplit(self._base)
        target = urllib.parse.urlsplit(request.full_url)
        if (target.hostname, target.port or (443 if target.scheme == "https" else 80)) != \
                (own.hostname, own.port or (443 if own.scheme == "https" else 80)):
            raise OffHostRefused(f"refused connection to {target.hostname}")
        return (self._opener or external_fetch._open_request)(request, timeout=timeout)

    def _confined_resolver(self, host: str):
        own = urllib.parse.urlsplit(self._base).hostname
        if host != own:
            return []                                 # never resolve anyone else: no off-host egress
        if self._resolver is not None:
            return list(self._resolver(host))
        import socket
        return sorted({ai[4][0] for ai in socket.getaddrinfo(host, None)})

    def _enabled_general_engines(self, now: float) -> list[str] | None:
        """The providers SearXNG uses for a general query, from its own /config. Only a successful
        read is cached; a failed read is unknown and is tried again next search."""
        if self._config_ts is not None and now - self._config_ts < CONFIG_TTL_S:
            return self._config_engines
        engines = None
        got = self._fetch(self._base + "/config?" + urllib.parse.urlencode(_TEXT_LOCALE),
                          caller="skills.web_search.searxng_config", max_bytes=4 * 1024 * 1024)
        if got.ok:
            try:
                listed = json.loads(got.text).get("engines")
                if isinstance(listed, list):       # no engine list means unknown, never "none enabled"
                    engines = sorted(e["name"] for e in listed
                                     if e.get("enabled") and "general" in (e.get("categories") or []))
            except (ValueError, TypeError, KeyError, AttributeError):
                engines = None
        if engines is not None:
            self._config_engines, self._config_ts = engines, now
        return engines

    def search_detailed(self, query: str, max_results: int = 8) -> dict:
        """One search, reported as a search-organ-outcome-v1 record. Never raises, never retries."""
        with self._lock:
            return self._search_detailed(query, max_results)

    def _search_detailed(self, query: str, max_results: int) -> dict:
        # a "!" token anywhere may be read by SearXNG as a bang that chooses its own engines; the organ
        # cannot tell a real bang from a word like "!important", so it errs toward "not organ-chosen"
        selects_engines = any(tok.startswith("!") for tok in (query or "").split())
        enabled = None if selects_engines else self._enabled_general_engines(self._clock())
        now = self._clock()
        cooling = {n: until - now for n, until in self._cooldown_until.items() if until > now}
        record = {"schema": OUTCOME_SCHEMA, "query": query, "outcome": None, "reason": None, "results": [],
                  "result_count": 0, "backend_result_count": 0, "providers": [], "latency_ms": 0, "paced_ms": 0,
                  "attempted_set_known": enabled is not None, "timing_known": False,
                  "engines_selected_by_query": selects_engines, "malformed_backend_entries": 0,
                  "backend": "searxng", "backend_reason": None}
        providers: dict[str, dict] = {}

        def provider(name: str) -> dict:
            return providers.setdefault(name, {"name": name, "status": None, "results": 0, "results_backend": 0,
                                               "other_content": 0, "latency_ms": None, "backend_suspended": False,
                                               "organ_cooldown_remaining_s": 0})

        attempt = list(enabled or [])
        if enabled is not None:                # cooldowns are honoured only where the organ chooses the set
            attempt = [n for n in enabled if n not in cooling]
            for n in enabled:
                p = provider(n)
                if n in cooling:
                    p.update(status="cooling_down", organ_cooldown_remaining_s=int(cooling[n]))
            if not enabled:
                return self._finish(record, providers, "unavailable", "no_providers_enabled")
            if not attempt:
                return self._finish(record, providers, "unavailable", "all_providers_cooling_down")

        if self._last_request is not None:
            wait = min(MIN_SPACING_S - (self._clock() - self._last_request), MIN_SPACING_S)
            if wait > 0:
                self._sleep(wait)
                record["paced_ms"] = int(wait * 1000)
        params = {"q": query, "format": "json", **_TEXT_LOCALE}
        if enabled is not None:
            params["engines"] = ",".join(attempt)
        started = self._clock()
        self._last_request = started
        got = self._fetch(self._base + "/search?" + urllib.parse.urlencode(params))
        if got.request_id:
            record["diagnostic_id"] = got.request_id
        record["latency_ms"] = int(max(0.0, self._clock() - started) * 1000)
        if not got.ok:
            record["backend_reason"] = got.reason
            if any(r in (got.reason or "") for r in _REDIRECT_REFUSALS):
                # SearXNG answered, with a redirect the organ will not follow (e.g. an external !! bang)
                return self._finish(record, providers, "unavailable", "backend_redirect_refused")
            return self._finish(record, providers, "unavailable", "backend_unreachable")
        if got.status_code != 200:                   # a SearXNG error page (400/500) is not "nothing ran"
            record["backend_reason"] = f"http_{got.status_code}"
            return self._finish(record, providers, "unavailable", "backend_invalid_response")
        try:
            data = json.loads(got.text)
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            parts = {k: data.get(k) for k in ("results", "unresponsive_engines", "infoboxes", "answers")}
            if any(v is not None and not isinstance(v, list) for v in parts.values()):
                raise ValueError("a list field is not a list")
            rows = [r for r in (parts["results"] or []) if isinstance(r, dict)]
            raw_unresponsive = list(parts["unresponsive_engines"] or [])
            extras = [x for x in (parts["infoboxes"] or []) + (parts["answers"] or []) if isinstance(x, dict)]
        except (ValueError, TypeError, AttributeError) as e:
            record["backend_reason"] = str(e)[:80]
            return self._finish(record, providers, "unavailable", "backend_invalid_response")

        timings = _parse_server_timing(got.server_timing)
        record["timing_known"] = timings is not None
        at = self._clock()
        for entry in raw_unresponsive:
            if not (isinstance(entry, (list, tuple)) and len(entry) >= 2):
                record["malformed_backend_entries"] += 1
                continue
            name, text = str(entry[0]), str(entry[1])
            status, suspended = _provider_status(text)
            p = provider(name)
            p.update(status=status, backend_suspended=suspended, backend_text=text)
            if status in COOLDOWN_S and enabled is not None:   # only where the organ can honour it
                self._cooldown_until[name] = at + COOLDOWN_S[status]
                p["organ_cooldown_remaining_s"] = int(COOLDOWN_S[status])

        def engines_of(row: dict) -> list[str]:
            raw = row.get("engines") or ([row["engine"]] if row.get("engine") else [])
            if isinstance(raw, str):
                raw = [raw]
            # plugins and answerers ("plugin: calculator") are SearXNG features, not providers
            return [str(e) for e in raw if isinstance(e, str) and ":" not in e]

        delivered = rows[:max_results]
        for i, row in enumerate(rows):
            for name in engines_of(row):
                p = provider(name)
                p["results_backend"] += 1
                if i < max_results:
                    p["results"] += 1
        for x in extras:
            for name in engines_of(x):
                provider(name)["other_content"] += 1
        for name, ms in (timings or {}).items():
            provider(name)["latency_ms"] = ms
        for name, p in providers.items():
            if p["status"] in FAILED or p["status"] == "cooling_down":
                continue
            if timings is not None and name in timings:
                p["status"] = "returned_results" if p["results_backend"] else "responded_empty"
            elif p["results_backend"]:
                p["status"] = "returned_results"          # rows carry its name even without timing evidence
            else:
                p["status"] = "not_run" if timings is not None else "not_reported"

        record["results"] = [{"title": r.get("title"), "url": r.get("url"), "content": r.get("content"),
                              "engines": engines_of(r)} for r in delivered]
        record["result_count"] = len(record["results"])
        record["backend_result_count"] = len(rows)
        statuses = [p["status"] for p in providers.values()]
        failed = any(s in FAILED for s in statuses)
        skipped = any(s == "cooling_down" for s in statuses)
        responded = any(s in ("returned_results", "responded_empty") for s in statuses)
        if record["result_count"]:
            return self._finish(record, providers, "partial_results" if failed or skipped else "results", None)
        if timings is None:
            if statuses and all(s in FAILED or s == "cooling_down" for s in statuses):
                return self._finish(record, providers, "unavailable", "all_providers_failed")
            return self._finish(record, providers, "zero_results_unconfirmed", None)
        if responded:
            return self._finish(record, providers,
                                "zero_results_incomplete" if failed or skipped else "zero_results", None)
        return self._finish(record, providers, "unavailable", "all_providers_failed" if failed else "no_provider_ran")

    @staticmethod
    def _finish(record: dict, providers: dict, outcome: str, reason: str | None) -> dict:
        record["outcome"], record["reason"] = outcome, reason
        record["providers"] = [providers[n] for n in sorted(providers)]
        return record

    def _probe(self) -> str:
        try:
            r = httpx.get(self._base + "/search", params={"q": "healthcheck", "format": "json"}, timeout=self._timeout)
            if r.status_code != 200:
                return DOWN
            return HEALTHY if r.json().get("results") else DEGRADED
        except Exception:
            return DOWN

    def health(self, now: float | None = None) -> str:
        t = time.time() if now is None else now
        if self._health_val is not None and (t - self._health_ts) < self._health_ttl:
            return self._health_val
        self._health_val, self._health_ts = self._probe(), t
        return self._health_val
