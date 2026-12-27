"""Local page digestion shared by the dispatcher and fetch_url. No URL resolution."""
from __future__ import annotations

from dataclasses import dataclass
import re
import socket
from urllib.parse import parse_qsl

MAX_EXTRACT_CHARS = 6000  # legacy dispatcher view, never the continuation source
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_HTML = {"", "text/html", "application/xhtml+xml"}
_TEXT = {"text/plain", "text/markdown", "text/x-markdown"}


SENSITIVE_QUERY_KEYS = {
    "access_token",
    "api_key",
    "api_token",
    "auth",
    "authorization",
    "key",
    "password",
    "secret",
    "token",
}


def has_sensitive_query(url: str) -> bool:
    """Apply the dispatcher's existing query-key boundary on either page path."""
    query = url.partition("#")[0].partition("?")[2]
    return any(key.lower() in SENSITIVE_QUERY_KEYS for key, _ in parse_qsl(query, keep_blank_values=True))


def extract_first_url(text: str) -> str | None:
    """The one owner-URL notion shared by the Layer0 arm and the stash."""
    match = _URL_RE.search(text or "")
    return match.group(0) if match else None


@dataclass(frozen=True)
class Article:
    text: str
    title: str = ""
    date: str = ""


class PageFailure(ValueError):
    def __init__(self, kind: str, reason: str):
        super().__init__(reason)
        self.failure_class = kind
        self.failure_reason = reason


def transport_failure(exc: Exception) -> PageFailure:
    cause = getattr(exc, "reason", exc)
    if isinstance(getattr(exc, "code", None), int):
        reason = "http_error"
    elif isinstance(cause, TimeoutError):
        reason = "timeout"
    elif isinstance(cause, socket.gaierror):
        reason = "dns_error"
    elif isinstance(cause, PermissionError):
        return PageFailure("authority_refused", "permission_denied")
    elif isinstance(cause, ValueError):
        return PageFailure("authority_refused", "invalid_url")
    else:
        reason = "network_unreachable" if isinstance(cause, OSError) else "transport_error"
    return PageFailure("route_unavailable", reason)


def read_page(fetched) -> Article:
    """Require positive HTTP evidence even for a transport reporting ok."""
    status = getattr(fetched, "status_code", None)
    if status is not None and (not isinstance(status, int) or not 200 <= status < 300):
        raise PageFailure("route_unavailable", "http_error")
    if status == 206:
        raise PageFailure("route_unavailable", "incomplete_response")
    content_type = getattr(fetched, "content_type", "")
    if not fetched.ok:
        reason = (getattr(fetched, "reason_codes", ()) or ("network_unreachable",))[0]
        if reason.startswith("preflight_refused_redirect"):
            raise PageFailure("route_unavailable", "redirect_refused")
        if reason.startswith("preflight_refused") or reason in {"subject_boundary", "method_not_allowed"}:
            raise PageFailure("authority_refused", reason)
        if reason == "encoding_error":
            if _mime(content_type) not in _HTML | _TEXT:
                reason = "non_html_or_binary"
            raise PageFailure("content_failure", reason)
        raise PageFailure("route_unavailable", reason)
    if status is None:
        raise PageFailure("route_unavailable", "missing_http_status")
    return _extract(fetched.text or "", content_type)


def _mime(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


# A bare three-digit number may also be an article statistic. Require
# error context, a standalone code, or an explicit access notice.
_ERROR = re.compile(
    r"^(?:(?:error|http)\s*[45]\d\d\b|(?:[45]\d\d\s*[-:–—]?\s*)?"
    r"(?:(?:access|permission) denied|forbidden|unauthorized|(?:page )?not found|bad gateway|"
    r"too many requests|service unavailable|internal server error)\b|[45]\d\d\s*$)", re.I,
)
_PAYWALL = re.compile(
    r"\b(?:subscribe|sign in|log in|register)\s+to\s+(?:continue|keep|read|unlock|view|access)\b"
    r"|\b(?:subscribers?|members?)[ -]only\b", re.I,
)
_JS = re.compile(r"\b(?:(?:turn on|enable|requires?) javascript|javascript (?:is )?required)\b", re.I)


def _extract(raw: str, content_type: str) -> Article:
    mime = _mime(content_type)
    if mime not in _HTML | _TEXT or "\x00" in raw or raw.startswith("%PDF-"):
        raise PageFailure("content_failure", "non_html_or_binary")
    if "\ufffd" in raw:
        raise PageFailure("content_failure", "encoding_error")
    if not raw.strip():
        raise PageFailure("content_failure", "no_text_extracted")
    title = date = fallback_notice = ""
    text = raw
    if mime in _HTML:
        import trafilatura
        from trafilatura.deduplication import LRUCache

        try:
            # An isolated paragraph or noscript element is a valid fragment.
            html = raw if "<html" in raw[:500].lower() else f"<html>{raw}</html>"
            tree = trafilatura.load_html(html)
            if tree is None:
                raise PageFailure("content_failure", "no_text_extracted")
            # Parse metadata before extraction prunes the tree. Do not guess a
            # publication date from arbitrary dates in the body of a document.
            metadata = trafilatura.extract_metadata(tree, extensive=False)
            title = " ".join((tree.findtext(".//title") or metadata.title or "").split())[:200]
            date = metadata.date or ""
            fallback_notice = " ".join(tree.xpath("//noscript//text()"))
            text = trafilatura.extract(
                tree, output_format="markdown", include_formatting=True,
                include_tables=True, include_comments=False, favor_precision=True,
                prune_xpath="//nav|//footer",
                # The bool option uses a process-wide history and eventually
                # discards a page across repeated continuation requests.
                deduplicate=LRUCache(),
            ) or ""
            if tree.find(".//script") is not None and re.fullmatch(r"loading[. …]*", text, re.I):
                raise PageFailure("content_failure", "js_required")
        except PageFailure:
            raise
        except Exception as exc:
            raise PageFailure("content_failure", "no_text_extracted") from exc

    lead = text.lstrip("# \t\r\n").partition("\n")[0]
    if _ERROR.match(title) or _ERROR.match(lead):
        raise PageFailure("content_failure", "error_page")
    if _PAYWALL.search(text) or _PAYWALL.search(title):
        raise PageFailure("content_failure", "paywall")
    if _JS.search(text[:500]) or _JS.search(title) or (not text.strip() and _JS.search(fallback_notice)):
        raise PageFailure("content_failure", "js_required")
    if not any(c.isalnum() for c in text):
        raise PageFailure("content_failure", "no_text_extracted")
    return Article(text, title, date)


def extract_readable(raw: str, *, content_type: str) -> tuple[str, str]:
    """Compatibility view for callers that only accept a bounded pair."""
    try:
        page = _extract(raw, content_type)
    except PageFailure:
        return "", ""
    return page.title, page.text[:MAX_EXTRACT_CHARS]
