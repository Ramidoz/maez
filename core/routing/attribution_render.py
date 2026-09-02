"""Post-audit natural rendering for Search-as-a-Sense.

Audits consume the marked draft first. This module only runs at the final
reply boundary: retain the marked draft for /receipts, then render the owner
facing string naturally.
"""
from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from dataclasses import dataclass

from core.search.sense_flag import page_read_enabled, sense_enabled

_CITE_RE = re.compile(r"\s*\[E(\d+)\]")

# 2026-09-02 CLOSED-NAMESPACE EVIDENCE LABELS.
#
# THE DEFECT (proven live, 09:18 turn, trace 9f160bd3e349)
#
#     `_CITE_RE` matches digits only. Genuine citations [E1]..[E17] were
#     stripped before delivery; the model's INVENTED [E-self] and [E-body]
#     matched nothing and survived untouched. The owner saw precisely the
#     citations that were false and none of the ones that were true.
#
# The fix is not a looser regex. A label is valid only if the substrate
# ISSUED it for this pass; everything else evidence-shaped is fabricated,
# gets no evidentiary standing, and is recorded as fabricated rather than
# silently erased.
#
#     A model may make a claim. It may not manufacture substrate
#     provenance for that claim.
#
# SHAPE BOUND, and why it is not curation: the candidate pattern must not
# swallow ordinary bracketed content. A sweep of the live raw archive
# found [ERROR] (28 rows) and [EYE_LEVEL] (74 rows) as legitimate quoted
# text. Requiring a digit or a separator immediately after `E` excludes
# both while still catching every observed fabrication.
_LABEL_CANDIDATE_RE = re.compile(r"\s*\[E(\d+|[-_][A-Za-z][A-Za-z0-9_-]{0,15})\]")


@dataclass(frozen=True)
class EvidenceLabelAudit:
    """Which evidence labels the substrate issued, and what the model used."""

    issued_labels: tuple = ()
    used_valid_labels: tuple = ()
    fabricated_labels: tuple = ()
    # False when this turn produced no delivery receipt, so the issued set
    # could not be read. Absence of provenance is not evidence of
    # fabrication, and a reader must not confuse the two.
    issued_set_available: bool = True

    @property
    def fabricated(self) -> bool:
        return bool(self.fabricated_labels)

    def to_trace_dict(self) -> dict:
        return {
            "schema_version": "evidence_label_audit.v1",
            "issued_labels": list(self.issued_labels),
            "used_valid_labels": list(self.used_valid_labels),
            "fabricated_labels": list(self.fabricated_labels),
            "fabricated_count": len(self.fabricated_labels),
            "issued_set_available": bool(self.issued_set_available),
        }


def audit_evidence_labels(
    text: str, issued, *, issued_set_available: bool = True
) -> EvidenceLabelAudit:
    """Partition the evidence-shaped labels in `text` against the issued set.

    Closed world: membership in `issued` is the only thing that makes a
    label valid. An empty issued set means nothing was cited-able, so every
    evidence-shaped label in the text is fabricated.
    """
    issued_set = {str(label) for label in (issued or ()) if str(label).strip()}
    used, fabricated = [], []
    for match in _LABEL_CANDIDATE_RE.finditer(text or ""):
        label = f"E{match.group(1)}"
        target = used if label in issued_set else fabricated
        if label not in target:
            target.append(label)
    return EvidenceLabelAudit(
        issued_labels=tuple(sorted(issued_set, key=_label_sort_key)),
        used_valid_labels=tuple(used),
        fabricated_labels=tuple(fabricated),
        issued_set_available=bool(issued_set_available),
    )


def _label_sort_key(label: str):
    body = label[1:]
    return (0, int(body)) if body.isdigit() else (1, body)


def strip_evidence_labels(text: str) -> str:
    """Remove every evidence-shaped label, valid or fabricated.

    Internal citation control is not part of what Maez said. Neither a
    real label nor an invented one belongs in the owner's message or in
    remembered speech.
    """
    return _LABEL_CANDIDATE_RE.sub("", text or "")
_WEB_SUFFIX = "\n\n-- I looked at the live web for this (ask /receipts for sources)."

_RECEIPTS: "OrderedDict[str, dict]" = OrderedDict()
_MAX_RECEIPTS = 16

_TURN_EVIDENCE: dict[str, dict] = {}
_EMPTY_TURN = {"web_present": False, "sources": [], "observation": None}


# ── coordinate frames ────────────────────────────────────────────────
# 2026-09-01. The support gate records the exact offsets of the spans it
# writes — correct in the MARKED frame it operates on. This renderer then
# deletes every [E#] marker, shifting all downstream text left, and the
# trace recorded those offsets beside the DELIVERED text as though the two
# shared a coordinate system. They do not.
#
#     An offset has no meaning without the artifact it indexes.
#
# So the renderer now producer-reports its own transformation: input hash,
# output hash, and the edits it made in input coordinates. That is enough
# to PROJECT a marked-frame span into the delivered frame exactly, with no
# diff-based re-derivation and no searching for the literal again —
# searching would be ambiguous anyway, because the same caveat sentence
# can appear many times in one reply.


@dataclass(frozen=True)
class RenderTransform:
    """How the delivered artifact was produced from the marked one."""

    input_sha256: str
    output_sha256: str
    applied: bool
    # Each pass: a tuple of (start, end, replacement_len) in THAT pass's
    # input coordinates. Passes compose in order.
    passes: tuple = ()
    leading_stripped: int = 0


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _sub_recording(pattern, replacement, text):
    """re.sub, plus the edits it made in input coordinates."""
    edits = []
    out_parts = []
    last = 0
    for m in pattern.finditer(text):
        repl = m.expand(replacement) if replacement else ""
        out_parts.append(text[last:m.start()])
        out_parts.append(repl)
        edits.append((m.start(), m.end(), len(repl)))
        last = m.end()
    out_parts.append(text[last:])
    return "".join(out_parts), tuple(edits)


def _project_through_pass(pos: int, edits) -> int | None:
    """Map one position through one pass. None if it fell inside an edit."""
    delta = 0
    for start, end, out_len in edits:
        if end <= pos:
            delta += out_len - (end - start)
        elif start < pos < end:
            return None
        else:
            break
    return pos + delta


def project_span(transform: "RenderTransform", start: int, end: int):
    """Marked-frame [start:end) -> delivered-frame, or None if unmappable.

    Returns None rather than guessing. A span the renderer edited through
    has no honest image in the delivered frame.
    """
    if transform is None or not transform.applied:
        return (start, end)
    a, b = start, end
    for edits in transform.passes:
        a = _project_through_pass(a, edits)
        b = _project_through_pass(b, edits)
        if a is None or b is None:
            return None
    a -= transform.leading_stripped
    b -= transform.leading_stripped
    if a < 0 or b < a:
        return None
    return (a, b)


def render_natural_with_transform(marked_draft, *, web_evidence_present: bool):
    """Render, and report exactly how. `render_natural` wraps this."""
    # 2026-09-02: stripping is no longer gated on the web-sense flag. The
    # focused renderer issues [E<n>] labels on EVERY pass, so gating the
    # strip behind web sense left internal control markup in the owner's
    # message and in autobiography on every non-web turn. 298 stored rows
    # carry such markup. What the flag still gates is the web suffix.
    try:
        if not isinstance(marked_draft, str) or not marked_draft:
            return marked_draft, RenderTransform(
                input_sha256=_sha(marked_draft), output_sha256=_sha(marked_draft),
                applied=False)
        passes = []
        out, e1 = _sub_recording(_LABEL_CANDIDATE_RE, "", marked_draft)
        passes.append(e1)
        out, e2 = _sub_recording(re.compile(r"[ \t]{2,}"), " ", out)
        passes.append(e2)
        out, e3 = _sub_recording(re.compile(r" +([.,;:!?])"), r"\1", out)
        passes.append(e3)
        stripped = out
        leading = len(stripped) - len(stripped.lstrip())
        out = stripped.strip()
        # The suffix advertises the web sense, so it stays tied to that flag.
        # Only the label stripping became unconditional.
        if web_evidence_present and (sense_enabled() or page_read_enabled()):
            out = out + _WEB_SUFFIX
        return out, RenderTransform(
            input_sha256=_sha(marked_draft), output_sha256=_sha(out),
            applied=True, passes=tuple(passes), leading_stripped=leading)
    except Exception:
        return marked_draft, RenderTransform(
            input_sha256=_sha(marked_draft), output_sha256=_sha(marked_draft),
            applied=False)


def render_natural(marked_draft, *, web_evidence_present: bool):
    """Unchanged behaviour. Byte-identical to the pre-instrumentation form."""
    text, _transform = render_natural_with_transform(
        marked_draft, web_evidence_present=web_evidence_present)
    return text


def retain_receipt(
    chat_id: str,
    *,
    marked: str,
    sources: list[str],
    observation=None,
) -> None:
    try:
        key = str(chat_id)
        _RECEIPTS[key] = {
            "marked": marked,
            "sources": list(sources or []),
            "observation": _receipt_observation(observation),
        }
        _RECEIPTS.move_to_end(key)
        while len(_RECEIPTS) > _MAX_RECEIPTS:
            _RECEIPTS.popitem(last=False)
    except Exception:
        pass


def last_receipt(chat_id: str):
    return _RECEIPTS.get(str(chat_id))


def last_web_receipt_context(chat_id: str):
    try:
        receipt = last_receipt(chat_id)
        if not receipt:
            return None
        observation = receipt.get("observation") or {}
        if not isinstance(observation, dict):
            return None
        query = observation.get("query")
        diagnostic_id = observation.get("diagnostic_id")
        if not query and not diagnostic_id:
            return None

        from core.routing.routing_comprehension import PriorToolReceipt

        return PriorToolReceipt(
            kind=str(observation.get("kind") or "web_search"),
            query=str(query or ""),
            sources=tuple(str(item) for item in (receipt.get("sources") or [])[:5]),
            diagnostic_id=str(diagnostic_id or ""),
        )
    except Exception:
        return None


def receipts_reply(chat_id: str) -> str:
    receipt = last_receipt(chat_id)
    if receipt is None:
        return "No receipts retained for the last reply."
    lines = [receipt["marked"], ""]
    if receipt["sources"]:
        lines.append("Sources:")
        lines.extend(f"- {url}" for url in receipt["sources"][:5])
    return "\n".join(lines)[:3900]


def stash_turn_evidence(
    chat_id, *, rendered_turn, evidence_texts, observation, extra_source_urls=None
) -> None:
    try:
        from core.intake_bus.world_observation_lane import extract_source_urls

        web_present = any(
            str(getattr(getattr(summary, "source", None), "value", getattr(summary, "source", "")))
            in {"WEB_SEARCH", "FETCH_URL"}
            for summary in (getattr(rendered_turn, "source_summaries", None) or [])
        )
        # G2: a page-read's own URL is often absent from the page BODY text, so
        # extract_source_urls (which scans evidence text) misses it and /receipts
        # shows no Sources. Union the explicitly-read URL(s) in, deduped + capped.
        sources = extract_source_urls(evidence_texts or [])
        for url in extra_source_urls or []:
            if url and url not in sources:
                sources.append(url)
        sources = sources[:5]
        _TURN_EVIDENCE[str(chat_id or "")] = {
            "web_present": web_present,
            "sources": sources,
            "observation": observation,
        }
        while len(_TURN_EVIDENCE) > 8:
            _TURN_EVIDENCE.pop(next(iter(_TURN_EVIDENCE)))
    except Exception:
        pass


def pop_turn_evidence(chat_id) -> dict:
    return _TURN_EVIDENCE.pop(str(chat_id or ""), dict(_EMPTY_TURN))


def _receipt_observation(observation):
    if not isinstance(observation, dict):
        return None
    kept = {}
    for key in ("kind", "query", "diagnostic_id"):
        value = observation.get(key)
        if value is not None:
            kept[key] = str(value)
    return kept or None
