"""Single implementation of live web-context containment: wrap the FINAL
(already-truncated) web evidence text in fresh_containment's un-spoofable envelope,
and produce a content-light receipt asserting balanced markers on the assembled string.

Used by every live prompt throat (focused/legacy/voice/photo) so no two grow a
subtly-different containment.
"""
from __future__ import annotations

import logging
import re

from core.cognition.capability_discovery import WORKSHOP_PROCEDURES
from core.cognition.fetch_screen_flags import fetch_containment_enabled
from core.dispatcher import fresh_containment as _fc

logger = logging.getLogger("maez")


def new_nonce() -> str:
    return _fc.new_nonce()


def standing_instruction() -> str:
    return _fc.standing_instruction()


def wrap_web_text(text: str, *, nonce: str, source: str, digest: str) -> str:
    """Wrap one final/truncated web item string. Markers are added HERE (outside any
    upstream truncation budget). Marker-strip neutralizes forged markers in `text`."""
    return _fc.contain_fresh_text(text, nonce=nonce, source=source, content_digest=digest)


def containment_receipt(assembled_segment: str, *, nonce: str, path: str,
                        expected_segments: int, digest: str) -> dict:
    """Count markers on the ACTUAL assembled string and build the content-light receipt.
    Invariant: open == close == expected_segments (the rendered web-segment count)."""
    opens = assembled_segment.count(f"<<EXT:{nonce}>>")
    closes = assembled_segment.count(f"<</EXT:{nonce}>>")
    balanced = (opens == closes == expected_segments)
    return {
        "path": path,
        "nonce": nonce,
        "rendered_web_segments": expected_segments,
        "open_markers": opens,
        "close_markers": closes,
        "chars": len(assembled_segment),
        "digest": digest,
        "balanced": balanced,
    }


def emit_receipt(receipt: dict) -> None:
    """Content-light log line. NO raw page text ever."""
    logger.info(
        "web_containment_applied path=%s nonce=%s rendered_web_segments=%s "
        "open_markers=%s close_markers=%s chars=%s digest=%s balanced=%s",
        receipt["path"], receipt["nonce"], receipt["rendered_web_segments"],
        receipt["open_markers"], receipt["close_markers"], receipt["chars"],
        receipt["digest"], receipt["balanced"],
    )


def containment_enabled() -> bool:
    return fetch_containment_enabled()


WEB_TOOLS = frozenset({"web_search", "fetch_url", "consult_frontier"})
_FRONTIER_USAGE = re.compile(
    r"\[frontier_usage today_calls=[0-9]+ month_calls=[0-9]+ "
    r"daily_cap=(?:[0-9]+|unlimited) monthly_cap=(?:[0-9]+|unlimited)\]\n"
)


def _frontier_parts(text):
    local = ""
    # Only preserve the local numeric prefix before a complete opening
    # header. Never lift a usage claim from inside the provider's text.
    usage = _FRONTIER_USAGE.match(text)
    start = usage.end() if usage else 0
    if text.startswith(standing_instruction() + "\n", start):
        body = text[start + len(standing_instruction()) + 1:]
        header = re.match(r"<<EXT:([0-9a-f]{8})>> \[source=CONSULT_FRONTIER digest=sha256:[0-9a-f]{64}\] ", body)
        if header:
            local = text[:start]
            text = body[header.end():].removesuffix(f" <</EXT:{header[1]}>>")
    return local, text


def frontier_prefix(view):
    """Recompute provider offsets when a smaller context fits only part of a page."""
    from core.infra.bounded_text import page_prefix

    local, body = _frontier_parts(view)
    page = page_prefix(body) if local else None
    if not page:
        return None
    size, render, receipt = page

    def frame(n):
        return local + render_tool_text("consult_frontier", render(n), path="frontier_fit", emit=False)

    return size, frame, lambda n: receipt(n).replace("fetch_url", "consult_frontier")


def render_tool_text(action: str, text: str, *, path: str, nonce: str | None = None,
                     emit: bool = True, cap: int | None = None) -> str:
    """Contain the final percept, leaving the original tool receipt untouched.

    Context fitting may measure several candidates with the same nonce. Only
    the selected candidate emits a receipt. Never truncate the returned frame.
    """
    # A direct consultation already carries a complete envelope. On replay
    # budget the advice, then mint fresh markers even for a truncated frame.
    local = ""
    if action == "consult_frontier":
        local, text = _frontier_parts(text)
    if cap is not None and len(text) > cap:
        from core.infra.bounded_text import bounded, page_prefix

        page = page_prefix(text) if action in ("fetch_url", "consult_frontier") else None
        if page and cap >= len(text.partition("\n")[0]) + 2:
            size, render, _ = page
            text = render(size, cap=cap)
        else:
            text = bounded(text, cap)
    if action not in WEB_TOOLS and action not in WORKSHOP_PROCEDURES:
        return text
    from hashlib import sha256

    nonce = nonce or new_nonce()
    digest = "sha256:" + sha256(text.encode("utf-8")).hexdigest()
    block = wrap_web_text(text, nonce=nonce, source=action.upper(), digest=digest)
    view = local + standing_instruction() + "\n" + block
    if emit:
        emit_receipt(containment_receipt(
            view, nonce=nonce, path=path, expected_segments=1, digest=digest,
        ))
    return view
