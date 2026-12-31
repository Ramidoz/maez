"""Offline self-event projections under Decision 29 / ADR 0034.

Inputs are caller-supplied witnesses from one provenance partition. No store
access, local-day inference, prompt generation or delivery hooks. The spine's
sequence is a reproducible index in this working set. Independent journals do
not share a clock counter, and a tie-break never establishes physical order.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, time
from itertools import pairwise, permutations
import re
from typing import Literal

from core.time.temporal_spine import try_canonical_utc


@dataclass(frozen=True, slots=True)
class ApertureCoverage:
    """Distinct rows examined and the full denominator for the same search scope."""

    observed_count: int
    total_count: int
    match_count: int | None = None
    scope: Literal["query", "lifetime"] = "query"

    def __post_init__(self):
        if self.scope not in ("query", "lifetime"):
            raise ValueError("unknown scan scope")
        counts = self.observed_count, self.total_count
        if (
            any(type(n) is not int for n in counts)
            or not 0 <= self.observed_count <= self.total_count
        ):
            raise ValueError("invalid scan counts")
        if self.match_count is not None and (
            type(self.match_count) is not int or not 0 <= self.match_count <= self.observed_count
        ):
            raise ValueError("invalid match count")

    @property
    def exhaustive(self) -> bool:
        return self.observed_count == self.total_count

    @property
    def partial(self) -> bool:
        return not self.exhaustive

    @property
    def coverage_ratio(self) -> float:
        return self.observed_count / self.total_count if self.total_count else 1.0

    @property
    def confirmed_absence(self) -> bool:
        return self.exhaustive and self.match_count == 0

    @property
    def confirmed_lifetime_absence(self) -> bool:
        return self.scope == "lifetime" and self.confirmed_absence


EventKind = Literal[
    "skill_attempt", "apprentice_run", "tool_receipt", "runtime_break", "between_turn"
]


def _instant(value: datetime | str | int | float) -> datetime:
    try:
        if type(value) in (int, float):
            return datetime.fromtimestamp(value, UTC)
        instant = try_canonical_utc(value, field_name="event_at")
        if instant is not None:
            return instant
    except (OSError, OverflowError, ValueError):
        pass
    raise ValueError("invalid self-event instant")


@dataclass(frozen=True, slots=True)
class SelfEvent:
    """A point or half-open interval. Epoch seconds and ISO inputs normalize to UTC."""

    kind: EventKind
    id: int | str
    at: datetime
    end_at: datetime | None = None
    seq: int = field(default=0, compare=False)

    def __post_init__(self):
        if type(self.seq) is not int or self.seq < 0:
            raise ValueError("invalid sequence")
        if self.kind in ("skill_attempt", "apprentice_run"):
            valid = type(self.id) is int and self.id > 0
        elif self.kind in ("tool_receipt", "between_turn", "runtime_break"):
            valid = type(self.id) is str and re.fullmatch(r"[\w.-]+", self.id)
        else:
            raise ValueError("unknown self-event kind")
        if not valid:
            raise ValueError("invalid self-event id")
        at = _instant(self.at)
        end = at if self.end_at is None else _instant(self.end_at)
        if end < at:
            raise ValueError("reversed interval")
        object.__setattr__(self, "at", at)
        object.__setattr__(self, "end_at", end)

    @classmethod
    def from_record(cls, kind: EventKind, row: Mapping) -> SelfEvent:
        """Project producer fields only. A heartbeat is an upper bound on downtime."""
        try:
            if kind in ("skill_attempt", "apprentice_run"):
                return cls(kind, row["id"], row["at"])
            if kind == "tool_receipt" and row["ended_at"] is not None:
                return cls(kind, row["execution_root_id"], row["started_at"], row["ended_at"])
            if kind == "between_turn":
                return cls(kind, row["request_id"], row["resolved_at"])
            if (
                kind == "runtime_break"
                and row["continuity_break"] is True
                and row["shutdown_time_known"] is True
                and row["started_at"] is not None
            ):
                return cls(
                    kind, row["instance_id"], row["previous_clean_shutdown_at"], row["started_at"]
                )
        except (IndexError, KeyError, TypeError) as exc:
            raise ValueError("incomplete self-event") from exc
        raise ValueError("unknown event or unwitnessed interval")


class SelfChronologySpine:
    def __init__(self, events: Iterable[SelfEvent]):
        unique = {}
        for event in events:
            key = (event.kind, event.id, event.at if event.kind == "between_turn" else None)
            if unique.setdefault(key, event) != event:
                raise ValueError("conflicting self-event witnesses")
        ordered = sorted(unique.values(), key=lambda e: (e.at, e.kind, e.id))
        self.events = tuple(
            e if e.seq == i else replace(e, seq=i) for i, e in enumerate(ordered, 1)
        )


@dataclass(frozen=True, slots=True)
class TemporalRelation:
    a: SelfEvent
    b: SelfEvent
    relation: Literal["PRECEDES", "FOLLOWS", "CONCURRENT", "OVERLAPS", "DURING", "CONTAINS"]
    delta_seconds: float

    @property
    def seq_a_lt_seq_b(self) -> bool:
        return self.a.seq < self.b.seq

    @property
    def journal_precedes(self) -> bool | None:
        """Independent insertion-order witness within one append-only journal."""
        if self.a.kind == self.b.kind and self.a.kind in ("skill_attempt", "apprentice_run"):
            return self.a.id < self.b.id
        return None


def _precedes(a: SelfEvent, b: SelfEvent) -> bool:
    return a.at < b.at and a.end_at <= b.at


def _relation(a: SelfEvent, b: SelfEvent) -> str:
    # Reduced Allen algebra. Touching half-open intervals are disjoint.
    if _precedes(a, b):
        return "PRECEDES"
    if _precedes(b, a):
        return "FOLLOWS"
    if a.at == b.at and a.end_at == b.end_at:
        return "CONCURRENT"
    if b.at <= a.at and a.end_at <= b.end_at:
        return "DURING"
    if a.at <= b.at and b.end_at <= a.end_at:
        return "CONTAINS"
    return "OVERLAPS"


def compute_temporal_relations(events: Iterable[SelfEvent]) -> tuple[TemporalRelation, ...]:
    """Every directed pair in canonical order, with signed start delta b − a."""
    return tuple(
        TemporalRelation(a, b, _relation(a, b), (b.at - a.at).total_seconds())
        for a, b in permutations(SelfChronologySpine(events).events, 2)
    )


@dataclass(frozen=True, slots=True)
class ChronologyViolation:
    """Failed predicate, indexed by character span. Clock-only claims have no date."""

    kind: Literal["timestamp", "order"]
    span: tuple[int, int]
    left: SelfEvent
    right: SelfEvent | None = None
    claimed_at: datetime | time | None = None
    resolution_us: int = 1
    endpoint: Literal["start", "end"] = "start"

    @property
    def operator(self) -> str:
        return "<" if self.kind == "order" else "=="


# Recognize references, never infer identity from skill names, outcome prose
# or mention order. Keep unmatched references as barriers between claims.
_TOKEN = re.compile(
    r"\b(?P<journal>attempt|run|skill[ _]attempt|apprentice[ _]run)\b"
    r"\s*(?:id\b\s*)?[#:=]?\s*(?P<number>\d+)\b(?!:\d)"
    r"|(?<!\w)#(?P<short>\d+)\b"
    r"|\b(?P<kind>(?:tool[ _])?receipt|(?:runtime[ _])?break|between[ _]turn|card)"
    r"\b\s*(?:id\b\s*)?[#:=]?\s*"
    r"(?P<id>[\w-]+(?:\.[\w-]+)*)"
    r"|(?<![\w:])(?:(?P<date>\d{4}-\d\d-\d\d)[T ])?(?P<clock>\d\d:\d\d:\d\d)"
    r"(?P<fraction>\.\d{1,6})?(?P<zone>Z|[+-]\d\d:?\d\d|[ \t]+UTC)?(?![\w:]|[.+-]\d)",
    re.I,
)
_SUFFIX = re.compile(
    r"[\s\])(:\-@]*(?:(?:was|ran|started|occurred|happened|ended|finished|failed|passed)\s+)?"
    r"(?:at\s*)?",
    re.I,
)
_PREFIX = re.compile(r"[\s,\-:\[(]*")
_COMPARISON = re.compile(r"\b(before|after|earlier than|later than)\s*(?:at\s+)?\[?\s*$", re.I)
_INTRO = re.compile(r"(?:^|[.;!\n])\s*(before|after|first|earlier|later)\s*,?\s*\[?\s*$", re.I)
_SEQUENCE = re.compile(r"\b(then|first|earlier|later)\b\s*,?\s*(?:the \w+ )?(?:at )?\[?\s*$", re.I)
_NEGATED = re.compile(r"\b(?:not|never)\b|n['’]t\b", re.I)
_END = re.compile(r"\b(?:ended|finished)\b", re.I)
_BOUNDARY = re.compile(r"[.!?;\n]")
_ORDINAL = re.compile(
    r"\b(first|second|earlier|later)(?:\s+(?:attempt|run|one))?(?:\s+was)?(?:\s+at)?\s*$",
    re.I,
)


@dataclass(slots=True)
class _Mention:
    event: SelfEvent | None
    start: int
    end: int


def _claimed_time(token: re.Match) -> tuple[datetime | time, int]:
    """Normalize offsets once, discarding the placeholder date for bare clocks."""
    day = token["date"] or "2000-01-01"
    zone = (token["zone"] or "").strip().upper()
    if zone in ("", "UTC"):
        zone = "Z"
    claimed = _instant(f"{day}T{token['clock']}{token['fraction'] or ''}{zone}")
    unit = 10 ** (6 - len((token["fraction"] or "")[1:]))
    return (claimed if token["date"] else claimed.timetz()), unit


def _matches(actual: datetime, claimed: datetime | time, unit: int) -> bool:
    actual = actual.replace(microsecond=actual.microsecond // unit * unit)
    return (actual if isinstance(claimed, datetime) else actual.timetz()) == claimed


def _references(tokens, events) -> dict[int, _Mention]:
    refs = {}
    for event in events:
        key = (event.kind, str(event.id))
        refs[key] = event if key not in refs else None
        if type(event.id) is int:
            key = (None, str(event.id))
            refs[key] = event if key not in refs else None
    labels = {
        "attempt": "skill_attempt",
        "run": "apprentice_run",
        "receipt": "tool_receipt",
        "break": "runtime_break",
        "card": "between_turn",
        "turn": "between_turn",
    }
    mentions = {}
    for i, token in enumerate(tokens):
        if not token["clock"]:
            name = token["journal"] or token["kind"]
            kind = labels[re.split("[_ ]", name.lower())[-1]] if name else None
            key = (kind, token["id"] or token["number"] or token["short"])
            mentions[i] = _Mention(refs.get(key), *token.span())
    return mentions


def _order(lead: str, gap: str) -> int:
    """Direction of the *claimed* inequality between adjacent mentions, zero to abstain."""
    if (first := _ORDINAL.search(lead)) and (second := _ORDINAL.search(gap)):
        if not _NEGATED.search(gap):
            ranks = {"first": 1, "earlier": 1, "second": 2, "later": 2}
            return ranks[second[1].lower()] - ranks[first[1].lower()]
    if _BOUNDARY.search(gap):
        # A new sentence needs its own explicit link to the preceding event.
        tail = _BOUNDARY.split(gap)[-1].strip()
        if marker := _SEQUENCE.fullmatch(tail):
            return {"then": 1, "earlier": -1, "later": 1}.get(marker[1].lower(), 0)
        return 0
    if _NEGATED.search(gap):
        return 0
    if comparison := _COMPARISON.search(gap):
        return 1 if comparison[1].lower() in ("before", "earlier than") else -1
    if marker := _SEQUENCE.search(gap):
        word = marker[1].lower()
        if word in ("first", "then"):
            return 1
        # "A earlier, B later" vs "A. Earlier, B".
        prefix = any(c in gap[: marker.start()] for c in ",.;\n")
        return 1 if (word == "later") == prefix else -1
    if "," in gap and (intro := _INTRO.search(lead)):
        return 1 if intro[1].lower() in ("after", "first", "earlier") else -1
    return 0


def verify_draft_chronology(
    draft: str,
    events: Iterable[SelfEvent],
) -> tuple[ChronologyViolation, ...]:
    """Check local ID/time bindings and explicit relative order statements.

    Each bare timestamp must identify exactly one witness. Unsupported or
    ambiguous constructions yield no verdict. An empty result is not proof
    that an arbitrary natural-language draft is true.
    """
    ordered = SelfChronologySpine(events).events
    tokens = list(_TOKEN.finditer(draft))
    mentions = _references(tokens, ordered)
    violations = []
    for i, token in enumerate(tokens):
        if not token["clock"]:
            continue
        try:
            claimed, unit = _claimed_time(token)
        except ValueError:
            mentions[i] = _Mention(None, *token.span())
            continue
        # Consume ID and attached timestamp as one mention. Their interior
        # punctuation cannot delimit clauses or reverse an order predicate.
        endpoint = "start"
        if (
            i
            and not tokens[i - 1]["clock"]
            and _SUFFIX.fullmatch(connector := draft[tokens[i - 1].end() : token.start()])
        ):
            mention = mentions[i - 1]
            mention.end = token.end()
            if _END.search(connector):
                endpoint = "end"
        elif i + 1 in mentions and _PREFIX.fullmatch(draft[token.end() : tokens[i + 1].start()]):
            mention = mentions[i + 1]
            mention.start = token.start()
        else:
            matches = [e for e in ordered if _matches(e.at, claimed, unit)]
            mentions[i] = _Mention(matches[0] if len(matches) == 1 else None, *token.span())
            continue
        event = mention.event
        if event and not _matches(event.end_at if endpoint == "end" else event.at, claimed, unit):
            violations.append(
                ChronologyViolation(
                    "timestamp",
                    token.span(),
                    event,
                    claimed_at=claimed,
                    resolution_us=unit,
                    endpoint=endpoint,
                )
            )

    for prior, current in pairwise(mentions[i] for i in sorted(mentions)):
        if not prior.event or not current.event or prior.event == current.event:
            continue
        gap = draft[prior.end : current.start]
        direction = _order(draft[max(0, prior.start - 40) : prior.start], gap)
        if not direction:
            continue
        left, right = (
            (prior.event, current.event) if direction > 0 else (current.event, prior.event)
        )
        end = bool(_END.search(gap))
        earlier, later = (left.end_at, right.end_at) if end else (left.at, right.at)
        if earlier >= later:
            violations.append(
                ChronologyViolation(
                    "order",
                    (prior.start, current.end),
                    left,
                    right,
                    endpoint="end" if end else "start",
                )
            )
    return tuple(violations)
