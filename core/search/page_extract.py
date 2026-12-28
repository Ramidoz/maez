"""Local page digestion shared by the dispatcher and fetch_url. No URL resolution."""
from __future__ import annotations

from dataclasses import dataclass
import re
import socket
from urllib.parse import parse_qsl

MAX_EXTRACT_CHARS = 6000  # legacy dispatcher view, never the continuation source
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
# Routing ignores link-shaped tokens, including scheme-relative links and
# bare domains with paths. This broader match never supplies a fetch target.
_LINK_TOKEN_RE = re.compile(
    r"(?:https?://|//|(?<![\w.-])(?:[\w-]+\.)+[\w-]+(?::\d+)?[/?#])\S+",
    re.IGNORECASE,
)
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
    """Credentials can occur in the query or in a fragment such as an OAuth response."""
    base, _, fragment = url.partition("#")
    fields = (base.partition("?")[2], fragment, fragment.partition("?")[2])
    return any(key.lower() in SENSITIVE_QUERY_KEYS for field in fields
               for key, _ in parse_qsl(field, keep_blank_values=True))


def contains_sensitive_url(text: str) -> bool:
    return any(has_sensitive_query(match[0]) for match in _URL_RE.finditer(text))


def extract_first_url(text: str) -> str | None:
    """Find the first owner URL for page-read attribution."""
    match = _URL_RE.search(text or "")
    return match.group(0) if match else None


def mentions_url(text: str, url: str) -> bool:
    """Match a complete owner link, never a prefix of a planner-selected URL."""
    return any(m[0].rstrip(".,;!?") == url for m in _URL_RE.finditer(text or ""))


def without_url_tokens(text: str) -> str:
    """Ignore whole link tokens for routing, including paths with <placeholders>."""
    return _LINK_TOKEN_RE.sub(" ", text)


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
        if reason == "preflight_refused_dns_resolution":
            raise PageFailure("route_unavailable", "dns_error")
        if reason.startswith("preflight_refused") or reason in {"subject_boundary", "sensitive_query", "method_not_allowed"}:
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
    r"|\b(?:(?:subscribers?|members?)[ -]only|subscription (?:is )?required)\b", re.I,
)
_JS = re.compile(
    r"\b(?:(?:turn on|enable|requires?) javascript|javascript (?:is )?required|"
    r"(?:verify|verifying|checking) (?:(?:that|if) )?you(?: are|['’]re) (?:not a robot|(?:a )?human)|"
    r"checking (?:your browser|if the site connection is secure)|"
    r"(?:human|security) verification|bot check|captcha)\b", re.I,
)
_WAIT = re.compile(r"^(?:please wait|loading(?: page)?|just a moment)[. …!]*$", re.I)
_ACCESS_CUE = re.compile(f"{_PAYWALL.pattern}|{_JS.pattern}", re.I)
_MIN_BODY_CHARS = 200
_MAX_NOTICE_CONTEXT = 80  # At most one line of supporting prose per mixed paragraph.


def _prose_chars(text: str) -> int:
    return sum(map(str.isalnum, text))


def _has_article_body(text: str) -> bool:
    """Look for prose independent of the access notice, ignoring headings."""
    body_chars = 0
    for paragraph in dict.fromkeys(text.splitlines()):
        if paragraph.lstrip().startswith("#") or _WAIT.fullmatch(paragraph.strip()):
            continue
        if not _ACCESS_CUE.search(paragraph):
            body_chars += _prose_chars(paragraph)
        else:
            # Don't pool adjacent instructions from separate notice paragraphs.
            # A single paragraph may still contain a full article after a notice.
            independent = 0
            context = 0
            for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
                parts = _ACCESS_CUE.split(sentence)
                if len(parts) == 1 and len(sentence) >= 40:
                    independent += _prose_chars(sentence)
                elif len(parts) == 2:
                    # A descriptive sentence can start with the article's topic.
                    context = max(context, sum(map(_prose_chars, parts)))
            if independent >= _MIN_BODY_CHARS:
                return True
            body_chars += min(context, _MAX_NOTICE_CONTEXT)
        if body_chars >= _MIN_BODY_CHARS:
            return True
    return False


def _check_access(text: str, title: str, noscript: str, scripted: bool) -> None:
    """Access notices describe stubs. Substantial prose can discuss the same terms."""
    lead = text.lstrip("\ufeff# \t\r\n").partition("\n")[0].rstrip()
    if _ERROR.match(title) or _ERROR.match(lead):
        raise PageFailure("content_failure", "error_page")

    notice = f"{title}\n{text}"
    if _PAYWALL.search(notice):
        reason = "paywall"
    elif (
        _JS.search(notice)
        or ((scripted or noscript) and _WAIT.fullmatch(lead))
        or (_JS.search(noscript) and not any(len(line.strip()) >= 60 for line in text.splitlines()))
    ):
        reason = "js_required"
    else:
        return

    if not _has_article_body(text):
        raise PageFailure("content_failure", reason)


def _extract(raw: str, content_type: str) -> Article:
    raw = raw.lstrip("\ufeff")
    mime = _mime(content_type)
    if mime not in _HTML | _TEXT or "\x00" in raw or raw.startswith("%PDF-"):
        raise PageFailure("content_failure", "non_html_or_binary")
    if "\ufffd" in raw:
        raise PageFailure("content_failure", "encoding_error")
    if not raw.strip():
        raise PageFailure("content_failure", "no_text_extracted")
    title = date = fallback_notice = ""
    scripted = False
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
            title = tree.findtext(".//title") or metadata.title or ""
            title = " ".join(title.split()).lstrip("\ufeff ")[:200]
            date = metadata.date or ""
            fallback_notice = " ".join(tree.xpath("//noscript//text()"))
            scripted = tree.find(".//script") is not None
            text = trafilatura.extract(
                tree, output_format="markdown", include_formatting=True,
                include_tables=True, include_comments=False, favor_precision=True,
                prune_xpath="//nav|//footer",
                # The bool option uses a process-wide history and eventually
                # discards a page across repeated continuation requests.
                deduplicate=LRUCache(),
            ) or ""
        except PageFailure:
            raise
        except Exception as exc:
            raise PageFailure("content_failure", "no_text_extracted") from exc

    _check_access(text, title, fallback_notice, scripted)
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
