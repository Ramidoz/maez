# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""
web_search.py — Real web search for Maez

Explicit public-topic search. Legacy flag-off callers keep the original
DuckDuckGo path only when no backend was selected.
"""

import json
import logging
import os
import re
import time
import urllib.parse

from core.egress import external_fetch
from core.policies.exceptions import SubjectBoundaryRefused
from core.policies.third_party_subject_gate import (
    SubjectKind,
    enforce_subject_boundary,
)
from core.search.query import is_public_topic
from core.search.sense_flag import sense_enabled

logger = logging.getLogger("maez")

_cache = {}
_cache_ttl = 300  # 5 minutes
_SENSE_BACKEND = None
_TAVILY_BACKEND = None
_last_search_status: tuple[float, str] | None = None


def selected_backend() -> str:
    name = os.environ.get("MAEZ_SEARCH_BACKEND", "searxng")
    return name if name in ("searxng", "tavily") else "invalid"


def recent_search_status(max_age_s: float) -> str:
    """Read recent transport availability without issuing a query or retaining terms."""
    if selected_backend() == "invalid":
        return "down"
    if selected_backend() == "tavily":
        return _sense_backend().recent_status(max_age_s)
    last = _last_search_status
    if (not sense_enabled() and "MAEZ_SEARCH_BACKEND" not in os.environ) or last is None or time.monotonic() - last[0] >= max_age_s:
        return "unknown"
    return last[1]

_THIN_RESULT_COUNT = 3
_THIN_SNIPPET_CHARS = 450
_QUALITY_LINE_RE = re.compile(
    r"^(?:\[fresh evidence\]\s*)?"
    r"(?:<<EXT:[^>]+>>\s*\[source=[^\]]+\]\s*)?"
    r"\[WEB SEARCH: [^\]]*\] "
    r"quality=(?:thin|adequate) result_count=\d+ snippet_chars=\d+\n?",
    re.MULTILINE,
)
# Search Organ V1 diagnostic, for Maez to read; never shown in a raw user-facing fallback. Anchored to
# the two places the organ emits it, so result text that merely contains the words is never touched.
_ORGAN_LINE_RE = re.compile(r"^[ \t]+\[search organ\] outcome=[^\n]*\n?", re.MULTILINE)
_ORGAN_INLINE_RE = re.compile(r"(?<=No results found\.) \[search organ\] outcome=[^\n]*")


def _without_queries(error: Exception) -> str:
    """An error as text, without the query part of any address in it."""
    return re.sub(r"\?\S+", "?...", str(error))


def _thin_evidence_enabled() -> bool:
    try:
        from core.infra.env_flags import strict_env_flag

        return strict_env_flag("MAEZ_THIN_EVIDENCE_HONESTY_ENABLED")
    except Exception:
        return False


def _compute_quality(result: dict) -> tuple[str, int, int]:
    result_count = int(result.get("result_count", 0) or 0)
    snippet_chars = sum(
        len((r.get("snippet") or "")[:200])
        for r in (result.get("results") or [])[:3]
    )
    quality = (
        "thin"
        if result_count < _THIN_RESULT_COUNT or snippet_chars < _THIN_SNIPPET_CHARS
        else "adequate"
    )
    return quality, result_count, snippet_chars


def strip_quality_lines(text: str) -> str:
    """Remove Maez-authored diagnostic lines (thin-evidence header, search organ outcome) from raw fallbacks."""
    return _ORGAN_INLINE_RE.sub("", _ORGAN_LINE_RE.sub("", _QUALITY_LINE_RE.sub("", text or "")))


def _single_line(value: object) -> str:
    return re.sub(r"[\r\n]+", " ", str(value or "")).strip()


def _sense_backend():
    """Lazy singleton so the flag-off path never imports/builds SearXNG."""
    global _SENSE_BACKEND, _TAVILY_BACKEND
    if selected_backend() == "tavily":
        if _TAVILY_BACKEND is None:
            from core.search.tavily_client import TavilyBackend
            _TAVILY_BACKEND = TavilyBackend()
        return _TAVILY_BACKEND
    if _SENSE_BACKEND is None:
        from core.search.searxng_client import SearxngBackend

        _SENSE_BACKEND = SearxngBackend()
    return _SENSE_BACKEND


class _SubjectQuery:
    """Adapter to the SubjectBoundaryQuery protocol for body-level checks."""

    def __init__(self, subject_kind, subject_ref=None):
        self.bond_id = "owner"
        self.subject_kind = subject_kind
        self.subject_ref = subject_ref


def search(
    query: str,
    max_results: int = 5,
    *,
    subject_kind=SubjectKind.PUBLIC_TOPIC,
    topic: str = "general",
) -> dict:
    """Execute an explicit public-topic query. Check scope before cache or transport."""
    if not isinstance(query, str) or not query.strip():
        return {"query": "", "success": False, "results": [], "refused": "invalid_query"}

    try:
        enforce_subject_boundary(
            _SubjectQuery(subject_kind, subject_ref=query[:80])
        )
        if not is_public_topic(subject_kind):
            raise SubjectBoundaryRefused("web search requires a public topic")
    except SubjectBoundaryRefused:
        logger.info("web search refused pre-egress: subject_boundary")
        return {
            "query": query,
            "success": False,
            "results": [],
            "refused": "subject_boundary",
        }

    if "MAEZ_SEARCH_BACKEND" not in os.environ and not sense_enabled():
        return _ddg_search(query, max_results)

    backend = selected_backend()
    cache_key = (backend, query.lower().strip(), max_results, topic)
    cacheable = type(max_results) is int and type(topic) is str
    if cacheable and cache_key in _cache and (backend != "tavily" or not _sense_backend().readiness()):
        age = time.time() - _cache[cache_key]["timestamp"]
        if age < _cache_ttl:
            logger.debug("Web search cache hit (%s)", backend)
            cached = dict(_cache[cache_key]["result"])
            if "organ" in cached:                   # a cached answer is labelled, never presented as fresh
                cached["organ"] = dict(cached["organ"], cache={"hit": True, "age_s": int(age)})
            return cached

    logger.info("Web search (%s)", backend)
    # Search Organ V1: the organ reports what mechanically happened; nothing here
    # chooses another capability or retries.
    try:
        if backend == "invalid":
            raise ValueError
        options = {"topic": topic, "subject_kind": subject_kind} if backend == "tavily" else {}
        organ = _sense_backend().search_detailed(query, max_results=max_results, **options)
    except Exception:
        reason = "invalid_backend" if backend == "invalid" else "organ_error"
        logger.warning("Search unavailable (%s)", reason)
        organ = {"schema": "search-organ-outcome-v1", "query": query, "outcome": "unavailable",
                 "reason": reason, "results": [], "result_count": 0, "backend_result_count": 0,
                 "providers": [], "latency_ms": 0, "paced_ms": 0, "attempted_set_known": False,
                 "timing_known": False, "engines_selected_by_query": False, "malformed_backend_entries": 0,
                 "backend": backend, "backend_reason": reason}

    global _last_search_status
    outcome = organ.get("outcome")
    status = "unknown"
    if outcome in ("results", "zero_results"):
        status = "healthy"
    elif outcome in ("partial_results", "unavailable", "zero_results_incomplete"):
        status = "degraded"
    if backend == "searxng":
        _last_search_status = (time.monotonic(), status)

    results = []
    for r in organ.get("results") or []:
        row = {"title": r.get("title") or "", "url": r.get("url") or "", "snippet": r.get("content") or ""}
        if r.get("engines"):                        # provenance: which providers returned it, when known
            row["engines"] = list(r["engines"])
        for key in ("score", "published_date"):
            if key in r:
                row[key] = r[key]
        results.append(row)
    record = {k: v for k, v in organ.items() if k != "results"}
    record["cache"] = {"hit": False, "age_s": 0}
    result = {
        "query": query,
        "success": bool(results),
        "results": results,
        "result_count": len(results),
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": backend,
        "organ": record,
    }
    logger.info("search organ: outcome=%s reason=%s providers=%s", record.get("outcome"), record.get("reason"),
                ",".join(f"{p.get('name')}={p.get('status')}" for p in record.get("providers") or []))
    if result["success"] and cacheable:
        _cache[cache_key] = {"result": result, "timestamp": time.time()}
    return result


def _ddg_search(query: str, max_results: int = 5) -> dict:
    """Search the web using DuckDuckGo. Returns dict with results.

    Session 11x: made exception-handling resilient. Previously, if the
    DuckDuckGo Instant Answer API returned non-JSON (which it does for
    many technical/specific queries), the whole search gave up without
    trying the HTML fallback. Now the IA path is wrapped in its own
    try/except so a JSON parse failure there still drops through to
    _html_search() as intended.
    """
    cache_key = query.lower().strip()
    if cache_key in _cache:
        age = time.time() - _cache[cache_key]['timestamp']
        if age < _cache_ttl:
            logger.debug("Web search cache hit (duckduckgo)")
            return _cache[cache_key]['result']

    logger.info("Web search: %s", query)
    results = []

    # --- Attempt 1: DuckDuckGo Instant Answer API ---
    # Best for well-known topics (Wikipedia-style summaries). Returns
    # empty or raises for most specific technical queries.
    try:
        params = urllib.parse.urlencode({
            'q': query, 'format': 'json',
            'no_html': '1', 'skip_disambig': '1',
        })
        url = f"https://api.duckduckgo.com/?{params}"
        fetched = external_fetch.fetch_text(
            fetch_type="web_search",
            url=url,
            caller="skills.web_search.search.instant_answer",
            timeout_s=10,
        )
        if not fetched.ok:
            raise RuntimeError(",".join(fetched.reason_codes))
        data = json.loads(fetched.text)

        # Abstract (direct answer)
        if data.get('Abstract'):
            results.append({
                'title': data.get('Heading', 'Direct Answer'),
                'snippet': data['Abstract'],
                'url': data.get('AbstractURL', ''),
                'source': data.get('AbstractSource', ''),
            })

        # Related topics
        for topic in data.get('RelatedTopics', [])[:max_results]:
            if isinstance(topic, dict) and topic.get('Text'):
                results.append({
                    'title': topic.get('Text', '')[:100],
                    'snippet': topic.get('Text', ''),
                    'url': topic.get('FirstURL', ''),
                    'source': 'DuckDuckGo',
                })
    except Exception as e:
        logger.debug("Instant Answer API failed for %r: %s — trying HTML fallback",
                     query, _without_queries(e))
        # Fall through to HTML search

    # --- Attempt 2: HTML search (always try if Attempt 1 gave nothing) ---
    if not results:
        try:
            results = _html_search(query, max_results)
        except Exception as e:
            logger.error("HTML fallback also failed for %r: %s", query, _without_queries(e))
            results = []

    result = {
        'query': query,
        'results': results[:max_results] if results else [],
        'result_count': len(results[:max_results]) if results else 0,
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'success': bool(results),
    }
    if not results:
        result['error'] = 'no results from either Instant Answer API or HTML search'

    _cache[cache_key] = {'result': result, 'timestamp': time.time()}
    logger.info("Web search: %d results for '%s'", len(results), query)
    return result


def _html_search(query: str, max_results: int = 5) -> list:
    """Fallback: scrape DuckDuckGo HTML search."""
    try:
        params = urllib.parse.urlencode({'q': query, 'kl': 'us-en'})
        url = f"https://html.duckduckgo.com/html/?{params}"
        fetched = external_fetch.fetch_text(
            fetch_type="web_search",
            url=url,
            caller="skills.web_search.html_search",
            timeout_s=10,
        )
        if not fetched.ok:
            raise RuntimeError(",".join(fetched.reason_codes))
        html = fetched.text

        def strip_tags(text):
            return re.sub(r'<[^>]+>', '', text).strip()

        results = []
        snippets = re.findall(
            r'class="result__snippet"[^>]*>(.*?)</a>', html, re.DOTALL
        )
        titles = re.findall(
            r'class="result__a"[^>]*>(.*?)</a>', html, re.DOTALL
        )
        urls = re.findall(
            r'class="result__url"[^>]*>(.*?)</span>', html, re.DOTALL
        )

        for i in range(min(max_results, len(snippets))):
            results.append({
                'title': strip_tags(titles[i]) if i < len(titles) else '',
                'snippet': strip_tags(snippets[i]),
                'url': strip_tags(urls[i]).strip() if i < len(urls) else '',
                'source': 'DuckDuckGo',
            })
        return results
    except Exception as e:
        logger.error("HTML search fallback failed: %s", _without_queries(e))
        return []


def _organ_line(organ: dict) -> str:
    """The Search Organ V1 outcome as one line: what mechanically happened, no interpretation."""
    parts = [f"[search organ] outcome={organ.get('outcome')}"]
    if organ.get("reason"):
        parts.append(f"reason={organ['reason']}")
    provs = []
    for p in organ.get("providers") or []:
        detail = []
        if p.get("status") == "returned_results":
            detail.append(str(p.get("results", 0)))
        if p.get("other_content"):
            detail.append(f"other_content {int(p['other_content'])}")
        if p.get("latency_ms") is not None:
            detail.append(f"{int(p['latency_ms'])}ms")
        if p.get("organ_cooldown_remaining_s"):
            detail.append(f"organ cooldown {int(p['organ_cooldown_remaining_s'])}s")
        if p.get("backend_suspended"):
            detail.append("suspended by backend")
        name = str(p.get("name"))
        name = f'"{name}"' if " " in name else name
        provs.append(f"{name}={p.get('status')}" + (f"({', '.join(detail)})" if detail else ""))
    if provs:
        parts.append("providers: " + " ".join(provs))
    if not organ.get("attempted_set_known", True):
        parts.append("attempted_set=unknown")
    if not organ.get("timing_known", True):
        parts.append("timing=unknown")
    if organ.get("engines_selected_by_query"):
        parts.append("query_may_select_engines")
    parts.append(f"latency_ms={organ.get('latency_ms', 0)}")
    if organ.get("paced_ms"):
        parts.append(f"paced_ms={organ['paced_ms']}")
    cache = organ.get("cache") or {}
    if cache.get("hit"):
        parts.append(f"cache=hit age_s={cache.get('age_s', 0)}")
    return " ".join(parts)


def format_for_context(result: dict, *, include_quality: bool = False) -> str:
    """Format search results for prompt injection.

    With a Search Organ V1 record, a zero-result search keeps the leading
    ``No results found.`` marker (routing reads it as "no usable web evidence")
    and states the organ outcome right after it, so "nothing matched" and
    "could not search" are never the same sentence.
    """
    organ = result.get("organ")
    if organ and organ.get("outcome") == "unavailable" and organ.get("backend") != "searxng":
        return f"[WEB SEARCH] Search unavailable. {_organ_line(organ)}"
    if not result.get('success') or not result.get('results'):
        base = f"[WEB SEARCH: '{result.get('query', '')}'] No results found."
        return f"{base} {_organ_line(organ)}" if organ else base

    emit_quality = include_quality and _thin_evidence_enabled()
    lines = [
        f"[WEB SEARCH: '{result['query']}'] "
        f"{result['result_count']} results — {result['timestamp']}"
    ]
    for i, r in enumerate(result['results'][:3], 1):
        title = _single_line(r.get("title")) if emit_quality else r["title"]
        snippet = _single_line(r.get("snippet")) if emit_quality else r["snippet"]
        lines.append(f"  {i}. {title}")
        if r.get("published_date"):
            lines.append(f"     Published: {_single_line(r['published_date'])}")
        lines.append(f"     {snippet[:200]}")
        if r.get('url'):
            url = _single_line(r.get("url")) if emit_quality else r["url"]
            lines.append(f"     Source: {url}")
    rendered = '\n'.join(lines)
    if emit_quality:
        quality, result_count, snippet_chars = _compute_quality(result)
        quality_line = (
            f"[WEB SEARCH: '{result['query']}'] "
            f"quality={quality} result_count={result_count} "
            f"snippet_chars={snippet_chars}"
        )
        rendered = f"{quality_line}\n{rendered}"
    if organ:
        rendered = f"{rendered}\n  {_organ_line(organ)}"
    return rendered


NEWS_RSS_FEEDS = {
    'general': [
        'https://feeds.reuters.com/reuters/topNews',
        'https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml',
        'https://feeds.bbci.co.uk/news/rss.xml',
    ],
    'tech': [
        'https://techcrunch.com/feed/',
        'https://www.theverge.com/rss/index.xml',
        'https://feeds.arstechnica.com/arstechnica/index',
    ],
    'ai': [
        'https://techcrunch.com/tag/artificial-intelligence/feed/',
        'https://venturebeat.com/ai/feed/',
        'https://www.theverge.com/rss/ai-artificial-intelligence/index.xml',
    ],
}


def search_rss(topic: str = 'general', max_results: int = 5) -> dict:
    """Fetch real headlines from RSS feeds. Returns actual stories."""
    import xml.etree.ElementTree as ET

    # Detect topic from query text
    topic_lower = topic.lower()
    if any(w in topic_lower for w in ['ai', 'artificial', 'machine learning', 'llm', 'model', 'openai', 'claude']):
        feeds = NEWS_RSS_FEEDS['ai']
    elif any(w in topic_lower for w in ['tech', 'technology', 'software', 'startup', 'apple', 'google', 'microsoft']):
        feeds = NEWS_RSS_FEEDS['tech']
    else:
        feeds = NEWS_RSS_FEEDS.get(topic, NEWS_RSS_FEEDS['general'])

    # Check cache
    cache_key = f"rss:{topic_lower}"
    if cache_key in _cache:
        age = time.time() - _cache[cache_key]['timestamp']
        if age < _cache_ttl:
            return _cache[cache_key]['result']

    logger.info("RSS search: topic=%s", topic)
    all_items = []

    for feed_url in feeds:
        try:
            fetched = external_fetch.fetch_text(
                fetch_type="search_rss",
                url=feed_url,
                caller="skills.web_search.search_rss",
                timeout_s=8,
            )
            if not fetched.ok:
                raise RuntimeError(",".join(fetched.reason_codes))

            root = ET.fromstring(fetched.text)
            source_name = feed_url.split('/')[2].replace('www.', '').replace('feeds.', '')

            # RSS 2.0 format
            items = root.findall('.//item')
            for item in items[:max_results]:
                title = (item.findtext('title') or '').strip()
                desc = (item.findtext('description') or '').strip()
                link = (item.findtext('link') or '').strip()
                pubdate = (item.findtext('pubDate') or '').strip()

                desc = re.sub(r'<[^>]+>', '', desc)[:300].strip()

                if title:
                    all_items.append({
                        'title': title,
                        'snippet': desc if desc else title,
                        'url': link,
                        'published': pubdate,
                        'source': source_name,
                    })

            # Atom format fallback
            if not items:
                ns = {'atom': 'http://www.w3.org/2005/Atom'}
                entries = root.findall('.//atom:entry', ns)
                for entry in entries[:max_results]:
                    title = (entry.findtext('atom:title', '', ns) or '').strip()
                    summary = (entry.findtext('atom:summary', '', ns) or
                               entry.findtext('atom:content', '', ns) or '').strip()
                    link_el = entry.find('atom:link', ns)
                    link = link_el.get('href', '') if link_el is not None else ''
                    published = (entry.findtext('atom:published', '', ns) or
                                 entry.findtext('atom:updated', '', ns) or '').strip()

                    summary = re.sub(r'<[^>]+>', '', summary)[:300].strip()

                    if title:
                        all_items.append({
                            'title': title,
                            'snippet': summary if summary else title,
                            'url': link,
                            'published': published,
                            'source': source_name,
                        })

            if len(all_items) >= max_results:
                break

        except Exception as e:
            logger.debug("RSS feed %s failed: %s", feed_url, e)
            continue

    result = {
        'query': topic,
        'results': all_items[:max_results],
        'result_count': len(all_items[:max_results]),
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'success': len(all_items) > 0,
        'source_type': 'rss',
    }

    _cache[cache_key] = {'result': result, 'timestamp': time.time()}
    logger.info("RSS search: %d headlines for '%s'", len(all_items[:max_results]), topic)
    return result


def is_news_query(text: str) -> bool:
    """Detect if a message is asking for news specifically."""
    news_words = ['news', 'headlines', 'happening', 'developments',
                  'this week', 'breaking', 'latest news']
    return any(w in text.lower() for w in news_words)


# Words that are 'news framing' / filler, not a subject. If a query is ONLY these,
# it is a generic 'give me the news' request and the category-feed RSS reader is fine.
# If anything else remains (a named subject like 'Elon'), it must go to a real keyword
# search — search_rss never searches for the subject, it just returns the top headlines
# of a category, so 'news about Elon' silently comes back as generic noise.
_NEWS_FILLER = frozenset({
    'news', 'headlines', 'headline', 'happening', 'happenings', 'developments',
    'development', 'breaking', 'latest', 'current', 'recent', 'today', 'todays',
    'tonight', 'now', 'this', 'week', 'weeks', 'day', 'days', 'the', 'a', 'an',
    'any', 'some', 'me', 'my', 'get', 'give', 'show', 'tell', 'find', 'search',
    'look', 'up', 'for', 'about', 'on', 'of', 'in', 'to', 'what', 'whats', 'is',
    'are', 's', 'please', 'maez', 'i', 'want', 'need', 'web', 'google', 'update',
    'updates', 'trending', 'story', 'stories', 'world', 'top',
})


def is_generic_news_query(text: str) -> bool:
    """True when a query is a bare 'give me the news/headlines' request with no
    specific subject. Topic-specific news ('news about Elon', 'Tesla news') returns
    False so the caller uses a real keyword search instead of the category-feed RSS
    reader (which ignores the subject and returns generic top headlines)."""
    tokens = [w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
              if w not in _NEWS_FILLER]
    return len(tokens) == 0


if __name__ == '__main__':
    import sys
    logging.basicConfig(level=logging.INFO)
    query = ' '.join(sys.argv[1:]) if len(sys.argv) > 1 else "AI news today"
    result = search(query)
    print(format_for_context(result))
