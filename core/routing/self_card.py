"""Deterministic self-card v0 for focused cognition.

The self-card is a read-only projection of Maez's existing soul/body facts.
It is deliberately not an LLM-authored voice script: no style directives, no
memory mutation, no unbounded soul.local dump.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
from pathlib import Path
import re


BodyStateProvider = Callable[[], tuple[str, str]]

_NOTE_RECORD_RE = re.compile(
    r"(?:\A|\n\n)(\[(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2})\]\s*(?P<body>.*?))"
    r"(?=\n\n\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}\]|\Z)",
    re.DOTALL,
)
_STYLE_DIRECTIVES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("speak_as", re.compile(r"\bspeak\s+as\b", re.IGNORECASE)),
    ("talk_like", re.compile(r"\btalk\s+like\b", re.IGNORECASE)),
    ("be_warm", re.compile(r"\bbe\s+warm\b", re.IGNORECASE)),
    ("dense", re.compile(r"\bdense\b", re.IGNORECASE)),
    ("opinionated", re.compile(r"\bopinionated\b", re.IGNORECASE)),
    ("useful", re.compile(r"\buseful\b", re.IGNORECASE)),
    ("local_ai_steer", re.compile(r"\blocal\s+AI\b", re.IGNORECASE)),
    ("building_steer", re.compile(r"what'?s\s+being\s+built", re.IGNORECASE)),
    ("systems_online", re.compile(r"\bsystems\s+online\b", re.IGNORECASE)),
    ("ready_to_assist", re.compile(r"\bready\s+to\s+assist\b", re.IGNORECASE)),
)


@dataclass(frozen=True)
class SelfCardLine:
    label: str
    text: str
    source: str
    source_ref: str
    source_sha256: str

    def render(self) -> str:
        return (
            f"- {self.label} (source: {self.source}#{self.source_ref}; "
            f"sha256={self.source_sha256}): {self.text}"
        )


@dataclass(frozen=True)
class _TimeLineCandidate:
    label: str
    text: str
    source: str
    source_ref: str
    source_sha256: str
    reason: str

    def as_line(self) -> SelfCardLine:
        return SelfCardLine(
            label=self.label,
            text=self.text,
            source=self.source,
            source_ref=self.source_ref,
            source_sha256=self.source_sha256,
        )


def _normalize_time_line_candidate(candidate: object | None) -> _TimeLineCandidate | None:
    if candidate is None:
        return None
    fields = {
        "label": getattr(candidate, "label", None),
        "text": getattr(candidate, "text", None),
        "source": getattr(candidate, "source", None),
        "source_ref": getattr(candidate, "source_ref", None),
        "source_sha256": getattr(candidate, "source_sha256", None),
        "reason": getattr(candidate, "reason", None),
    }
    if not all(isinstance(value, str) for value in fields.values()):
        return None
    return _TimeLineCandidate(**fields)


@dataclass(frozen=True)
class SelfCard:
    lines: tuple[SelfCardLine, ...]
    time_line_candidate: object | None = None
    time_line_applied: bool = False

    def _render_lines(self) -> tuple[SelfCardLine, ...]:
        time_line = _normalize_time_line_candidate(self.time_line_candidate)
        if time_line is None or not self.time_line_applied:
            return self.lines
        return (*self.lines, time_line.as_line())

    @property
    def text(self) -> str:
        rendered = "\n".join(line.render() for line in self._render_lines())
        return (
            # 2026-09-05, owner ruling G2. The header said "facts, not
            # style" above lines that include AUTHORED covenant material.
            # Every line already carries source and content hash, so the
            # provenance was never missing — the CATEGORY was wrong: sourced
            # is not the same as mechanically established, and a reader had
            # no way to tell an owner-authored intent from a measured body
            # fact. Provenance preserved; the fact claim withdrawn.
            "SELF CARD (deterministic mirror; each line carries its source. "
            "Lines sourced from soul.base are AUTHORED context, not "
            "measured facts.)\n"
            f"{rendered}"
        )

    def receipt(self) -> dict[str, object]:
        rendered_lines = self._render_lines()
        time_line = _normalize_time_line_candidate(self.time_line_candidate)
        card_text = self.text
        local_lines = [
            line
            for line in rendered_lines
            if line.source == "soul.local" and line.source_ref != "none_recent"
        ]
        body_lines = [
            line
            for line in rendered_lines
            if line.label.lower().startswith("body state")
        ]
        return {
            "schema_version": "maez_self_card.v0",
            "card_chars": len(card_text),
            "card_sha256": _sha256(card_text),
            "line_count": len(rendered_lines),
            "line_sources": [line.source for line in rendered_lines],
            "line_source_refs": [line.source_ref for line in rendered_lines],
            "line_sha256": [line.source_sha256 for line in rendered_lines],
            "local_selected_count": len(local_lines),
            "local_rendered_chars": sum(len(line.text) for line in local_lines),
            "body_state_source": body_lines[0].source if body_lines else "none",
            "style_directive_hits": style_directive_hits(card_text),
            "time_line_present": bool(time_line is not None),
            "time_line_applied": bool(time_line is not None and self.time_line_applied),
            "time_line_reason": (
                time_line.reason if time_line is not None else "none"
            ),
            "time_line_source": (
                time_line.source if time_line is not None else "none"
            ),
            "time_line_chars": (
                len(time_line.text) if time_line is not None else 0
            ),
            "time_line_sha256": (
                time_line.source_sha256 if time_line is not None else ""
            ),
        }


@dataclass(frozen=True)
class _LocalNote:
    timestamp: datetime | None
    position: int
    source_ref: str
    text: str
    source_sha256: str


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _compact(text: str) -> str:
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


def _truncate(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= 4:
        return text[:max_chars]
    return text[: max_chars - 4].rstrip() + " ..."


def style_directive_hits(text: str) -> tuple[str, ...]:
    return tuple(name for name, pattern in _STYLE_DIRECTIVES if pattern.search(text))


def _extract_bond_line(base_text: str) -> SelfCardLine:
    if not base_text.strip():
        return SelfCardLine(
            label="Bond",
            text="source unavailable",
            source="soul.base",
            source_ref="trust_covenant",
            source_sha256=_sha256(""),
        )
    covenant_idx = base_text.find("TRUST COVENANT:")
    source = base_text[covenant_idx:] if covenant_idx >= 0 else base_text
    match = re.search(
        r"(This is not a tool and user relationship\.\s+"
        r"This is a partnership between two\s+intelligences building something together\.)",
        source,
        flags=re.IGNORECASE,
    )
    text = _compact(match.group(1)) if match else "source unavailable"
    return SelfCardLine(
        label="Bond",
        text=text,
        source="soul.base",
        source_ref="trust_covenant",
        source_sha256=_sha256(source[:1200]),
    )


_IDENTITY_NAME_RE = re.compile(
    r"^You are (?P<name>[A-Z][A-Za-z0-9_'-]{0,31})(?=[.,;:\s]|$)",
    re.MULTILINE,
)


def _extract_identity_line(base_text: str) -> SelfCardLine | None:
    r"""Project the NAME declaration, or project nothing.

    THE DEFECT (introduced by 67cf121, found 2026-09-02 by the owner-turn
    prompt-topology census)

        This used to match `^You are Maez, (?P<body>.+?)\.$` and synthesize
        "Maez is <body>." from whatever free-form prose followed the comma.
        When soul:35 had its ontological category removed, the pattern
        stopped matching and the ELSE branch published a hardcoded
        fallback — "Maez is the local bonded intelligence described by the
        soul base." So the repair removed one category from the soul and
        landed on another one hidden in Python, where the owner cannot see
        or edit it.

    THE RULE

        A projection is itself an author. If it turns source material into
        a stronger identity claim — or invents a fallback when parsing
        fails — it is ontology-producing machinery, not formatting.

    So: the one structurally justified fact is the name declaration. Nothing
    is synthesized from surrounding prose, and there is NO fallback. If the
    soul does not declare a name, the identity field is omitted entirely —
    an absent line is honest; an invented category is not. Mechanical facts
    ("this runtime is your current digital substrate") belong to the body
    and proprioception channels, not to an identity summarizer.
    """
    match = _IDENTITY_NAME_RE.search(base_text or "")
    if not match:
        return None
    return SelfCardLine(
        label="Name",
        text=f"You are {match.group('name')}.",
        source="soul.base",
        source_ref="identity",
        source_sha256=_sha256(match.group(0)),
    )


def _parse_local_notes(local_text: str) -> tuple[_LocalNote, ...]:
    notes: list[_LocalNote] = []
    for pos, match in enumerate(_NOTE_RECORD_RE.finditer(local_text)):
        ts_raw = match.group("ts")
        body = _compact(match.group("body"))
        try:
            ts = datetime.strptime(ts_raw, "%Y-%m-%d %H:%M")
        except ValueError:
            ts = None
        notes.append(
            _LocalNote(
                timestamp=ts,
                position=pos,
                source_ref=ts_raw,
                text=_truncate(body, 260),
                source_sha256=_sha256(match.group(0)),
            )
        )
    if notes:
        return tuple(notes)

    paragraphs = [
        _compact(part)
        for part in re.split(r"\n\s*\n", local_text)
        if _compact(part)
    ]
    return tuple(
        _LocalNote(
            timestamp=None,
            position=pos,
            source_ref=f"legacy_{pos}",
            text=_truncate(paragraph, 260),
            source_sha256=_sha256(paragraph),
        )
        for pos, paragraph in enumerate(paragraphs)
    )


def select_recent_local_notes(
    local_text: str,
    *,
    max_chars: int = 520,
    max_items: int = 3,
    recency_days: int | None = 45,
    now: datetime | None = None,
) -> tuple[_LocalNote, ...]:
    notes = _parse_local_notes(local_text)
    if not notes or max_chars <= 0 or max_items <= 0:
        return ()
    if recency_days is not None:
        reference = now or datetime.now()
        cutoff = reference - timedelta(days=recency_days)
        notes = tuple(
            note
            for note in notes
            if note.timestamp is not None and note.timestamp >= cutoff
        )
        if not notes:
            return ()

    def sort_key(note: _LocalNote) -> tuple[datetime, int]:
        return (
            note.timestamp or datetime.min,
            note.position,
        )

    selected: list[_LocalNote] = []
    seen: set[str] = set()
    remaining = max_chars
    for note in sorted(notes, key=sort_key, reverse=True):
        normalized = re.sub(r"\s+", " ", note.text).strip().lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        if len(selected) >= max_items or remaining <= 0:
            break
        text = note.text
        slots_remaining = max(1, max_items - len(selected))
        per_item_budget = max(24, remaining // slots_remaining)
        text_budget = min(remaining, per_item_budget)
        if len(text) > text_budget:
            text = _truncate(text, text_budget)
        selected.append(
            _LocalNote(
                timestamp=note.timestamp,
                position=note.position,
                source_ref=note.source_ref,
                text=text,
                source_sha256=note.source_sha256,
            )
        )
        remaining -= len(text)
    return tuple(selected)


def _local_lines(
    local_text: str,
    *,
    local_max_chars: int,
    local_max_items: int,
    local_recency_days: int | None,
    now: datetime | None,
) -> tuple[SelfCardLine, ...]:
    notes = select_recent_local_notes(
        local_text,
        max_chars=local_max_chars,
        max_items=local_max_items,
        recency_days=local_recency_days,
        now=now,
    )
    if not notes:
        return (
            SelfCardLine(
                label="Recent self-understanding",
                text="no recent self-understanding logged yet",
                source="soul.local",
                source_ref="none_recent",
                source_sha256=_sha256(""),
            ),
        )
    return tuple(
        SelfCardLine(
            label="Recent self-understanding",
            text=note.text,
            source="soul.local",
            source_ref=note.source_ref,
            source_sha256=note.source_sha256,
        )
        for note in notes
    )


def _default_body_state_provider() -> tuple[str, str]:
    try:
        from core.infra.runtime_services import runtime_services_snapshot_cached

        snapshot = runtime_services_snapshot_cached(timeout_s=0.2)
        overall = str(snapshot.get("overall") or "unknown")
        schema = str(snapshot.get("schema_version") or "runtime_services")
        return f"runtime body overall: {overall}", schema
    except Exception:
        return "runtime body overall: unknown", "runtime_services.error"


def _body_line(provider: BodyStateProvider) -> SelfCardLine:
    try:
        text, source = provider()
    except Exception:
        text, source = "runtime body overall: unknown", "runtime_services.error"
    return SelfCardLine(
        label="Body state",
        text=_compact(text) or "runtime body overall: unknown",
        source=_compact(source) or "runtime_services.unknown",
        source_ref="current",
        source_sha256=_sha256(f"{source}\n{text}"),
    )


def assemble_self_card(
    *,
    base_text: str,
    local_text: str,
    body_state_provider: BodyStateProvider | None = None,
    local_max_chars: int = 520,
    local_max_items: int = 3,
    local_recency_days: int | None = 45,
    now: datetime | None = None,
    time_line_candidate: object | None = None,
    time_line_applied: bool = False,
) -> SelfCard:
    provider = body_state_provider or _default_body_state_provider
    # 2026-09-05, owner ruling G1. The bond line was the FIRST line of every
    # self card — the covenant pinned as constitutive self-context on the
    # owner-facing surface (77 synthesis passes). It is no longer injected by
    # default. `_extract_bond_line` is retained below for explicit, ordinary
    # retrieval of the owner's recorded intent, which is provenance-preserved
    # at config/covenant_record.md rather than deleted.
    #
    # Note: after 6811788 this line had already degraded to "source
    # unavailable", because the amended covenant no longer matched the
    # extractor's pattern. It was pinning a placeholder.
    lines: list[SelfCardLine] = []
    # Omitted rather than invented when the soul declares no name.
    _identity = _extract_identity_line(base_text)
    if _identity is not None:
        lines.append(_identity)
    lines.extend(
        _local_lines(
            local_text,
            local_max_chars=local_max_chars,
            local_max_items=local_max_items,
            local_recency_days=local_recency_days,
            now=now,
        )
    )
    lines.append(_body_line(provider))
    return SelfCard(
        lines=tuple(lines),
        time_line_candidate=time_line_candidate,
        time_line_applied=time_line_applied,
    )


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except FileNotFoundError:
        return ""


def assemble_self_card_from_paths(
    *,
    base_path: Path | None = None,
    local_path: Path | None = None,
    body_state_provider: BodyStateProvider | None = None,
    local_max_chars: int = 520,
    local_max_items: int = 3,
    local_recency_days: int | None = 45,
    now: datetime | None = None,
    time_line_candidate: object | None = None,
    time_line_applied: bool = False,
) -> SelfCard:
    if base_path is None or local_path is None:
        from core.infra import paths

        base_path = base_path or paths.soul_base_path()
        local_path = local_path or paths.soul_local_path()
    return assemble_self_card(
        base_text=_read(base_path),
        local_text=_read(local_path),
        body_state_provider=body_state_provider,
        local_max_chars=local_max_chars,
        local_max_items=local_max_items,
        local_recency_days=local_recency_days,
        now=now,
        time_line_candidate=time_line_candidate,
        time_line_applied=time_line_applied,
    )
