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
from zoneinfo import ZoneInfo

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


Endpoint = Literal["start", "end"]


@dataclass(frozen=True, slots=True)
class ChronologyClaim:
    """A strict left < right order, or equality to an explicitly zoned clock.

    The host binds references to witnessed events. A clock without a date
    compares only the wall time in its own zone on the witness's actual day.
    """

    kind: Literal["timestamp", "order"]
    left: SelfEvent
    right: SelfEvent | None = None
    claimed_at: datetime | time | None = None
    resolution_us: int = 1
    left_endpoint: Endpoint = "start"
    right_endpoint: Endpoint = "start"
    span: tuple[int, int] = (0, 0)

    def __post_init__(self):
        if (
            not isinstance(self.left, SelfEvent)
            or self.left_endpoint not in ("start", "end")
            or self.right_endpoint not in ("start", "end")
            or type(self.resolution_us) is not int
            or self.resolution_us not in (1, 10, 100, 1000, 10000, 100000, 1000000)
        ):
            raise ValueError("invalid chronology reference or precision")
        if self.kind == "order":
            if not isinstance(self.right, SelfEvent) or self.claimed_at is not None:
                raise ValueError("expected two ordered event references")
        elif self.kind == "timestamp":
            if (
                self.right is not None
                or not isinstance(self.claimed_at, (datetime, time))
                or self.claimed_at.tzinfo is None
            ):
                raise ValueError("expected one reference and a zoned time")
            if isinstance(self.claimed_at, datetime):
                object.__setattr__(self, "claimed_at", _instant(self.claimed_at))
        else:
            raise ValueError("invalid chronology predicate")

    @property
    def operator(self) -> str:
        return "<" if self.kind == "order" else "=="


@dataclass(frozen=True, slots=True)
class ChronologyViolation(ChronologyClaim):
    """Failed predicate, with a character span when extracted from prose."""

    @property
    def endpoint(self) -> Endpoint:
        return self.left_endpoint


def _at(event: SelfEvent, endpoint: Endpoint) -> datetime:
    return event.end_at if endpoint == "end" else event.at


def _matches(actual: datetime, claimed: datetime | time, unit: int) -> bool:
    actual = actual.replace(microsecond=actual.microsecond // unit * unit)
    if isinstance(claimed, datetime):
        return actual == claimed
    return actual.astimezone(claimed.tzinfo).time() == claimed.replace(tzinfo=None)


def verify_chronology_claims(
    claims: Iterable[ChronologyClaim],
) -> tuple[ChronologyViolation, ...]:
    """Check structured predicates independently of any natural-language parser."""
    violations = []
    for claim in claims:
        left = _at(claim.left, claim.left_endpoint)
        if claim.kind == "order":
            valid = left < _at(claim.right, claim.right_endpoint)
        else:
            valid = _matches(left, claim.claimed_at, claim.resolution_us)
        if not valid:
            violations.append(
                ChronologyViolation(
                    claim.kind,
                    claim.left,
                    claim.right,
                    claim.claimed_at,
                    claim.resolution_us,
                    claim.left_endpoint,
                    claim.right_endpoint,
                    claim.span,
                )
            )
    return tuple(violations)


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
    r"(?P<fraction>\.\d{1,6})?(?P<zone>[ \t]*(?:Z|[+-]\d\d:?\d\d|UTC))?(?![\w:]|[.+-]\d)",
    re.I,
)
_SUFFIX = re.compile(
    r"[\s\])(:\-@]*(?:(?:was|ran|started|occurred|happened|ended|finished|failed|passed)\s+)?"
    r"(?:at\s*)?",
    re.I,
)
_PREFIX = re.compile(r"[\s,\-:\[(]*")
_COMPARISON = re.compile(r"\b(before|after|earlier than|later than)\s*(?:at\s+)?\[?\s*$", re.I)
_INTRO = re.compile(r"(?:^|[.;!\n])\s*(before|after|first|earlier)\s*,?\s*\[?\s*$", re.I)
_SEQUENCE = re.compile(r"\b(then|first|earlier|later)\b\s*,?\s*(?:the \w+ )?(?:at )?\[?\s*$", re.I)
_UNASSERTED = re.compile(r"\b(?:not|never|if|whether|would|might)\b|n['’]t\b|\?", re.I)
_END = re.compile(r"[\s\])]*(?:(?:has|had|was)\s+)?(?:ended|finished)\b", re.I)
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
    endpoint: Endpoint = "start"
    asserted: bool = True


def _claimed_time(token: re.Match, draft_tz: ZoneInfo | None = None) -> tuple[datetime | time, int]:
    zone = (token["zone"] or "").strip().upper()
    if not zone and draft_tz is None:
        raise ValueError("unresolved draft timezone")
    if zone == "UTC":
        zone = "Z"
    if zone and zone != "Z" and int(zone[-2:]) >= 60:
        raise ValueError("invalid offset")
    clock = time.fromisoformat(f"{token['clock']}{token['fraction'] or ''}{zone}")
    if not zone:
        clock = clock.replace(tzinfo=draft_tz)
    unit = 10 ** (6 - len((token["fraction"] or "")[1:]))
    if not token["date"]:
        return clock, unit
    local = datetime.combine(datetime.fromisoformat(token["date"]).date(), clock)
    if not zone and local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError("local time is ambiguous or nonexistent")
    return _instant(local), unit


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
    if _UNASSERTED.search(lead) or _UNASSERTED.search(gap):
        return 0
    if (first := _ORDINAL.search(lead)) and (second := _ORDINAL.search(gap)):
        ranks = {"first": 1, "earlier": 1, "second": 2, "later": 2}
        return ranks[second[1].lower()] - ranks[first[1].lower()]
    if _BOUNDARY.search(gap):
        # A new sentence needs its own explicit link to the preceding event.
        tail = _BOUNDARY.split(gap)[-1].strip()
        if marker := _SEQUENCE.fullmatch(tail):
            return {"then": 1, "earlier": -1, "later": 1}.get(marker[1].lower(), 0)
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
    *,
    draft_tz: ZoneInfo | None = None,
) -> tuple[ChronologyViolation, ...]:
    """Optional, conservative extraction of local ID/time and order claims.

    Unzoned clocks need an explicit caller zone. Unsupported or ambiguous
    constructions yield no verdict. An empty result is not proof of truth.
    """
    if draft_tz is not None and not isinstance(draft_tz, ZoneInfo):
        raise ValueError("expected a draft ZoneInfo")
    ordered = SelfChronologySpine(events).events
    tokens = list(_TOKEN.finditer(draft))
    mentions = _references(tokens, ordered)
    # Mask IDs and clocks so punctuation within a timestamp or a dotted
    # execution root cannot split a question or a conditional.
    masked = _TOKEN.sub(lambda m: " " * len(m[0]), draft)
    clauses = iter(_BOUNDARY.finditer(masked))
    stop = next(clauses, None)
    start = 0
    contexts = []
    for i, token in enumerate(tokens):
        while stop and stop.start() < token.start():
            start = stop.end()
            stop = next(clauses, None)
        clause = masked[start : stop.end() if stop else len(draft)]
        asserted = not _UNASSERTED.search(clause)
        contexts.append((start, asserted))
        if i in mentions:
            mentions[i].asserted = asserted
            if _END.match(draft[token.end() :]):
                mentions[i].endpoint = "end"

    claims = []
    for i, token in enumerate(tokens):
        if not token["clock"]:
            continue
        try:
            claimed, unit = _claimed_time(token, draft_tz)
        except ValueError:
            mentions[i] = _Mention(None, *token.span())
            continue
        # Consume ID and attached timestamp as one mention. Their interior
        # punctuation cannot delimit clauses or reverse an order predicate.
        if (
            i
            and not tokens[i - 1]["clock"]
            and _SUFFIX.fullmatch(draft[tokens[i - 1].end() : token.start()])
        ):
            mention = mentions[i - 1]
            mention.end = token.end()
        elif i + 1 in mentions and _PREFIX.fullmatch(draft[token.end() : tokens[i + 1].start()]):
            mention = mentions[i + 1]
            mention.start = token.start()
        else:
            matches = [e for e in ordered if _matches(e.at, claimed, unit)]
            mentions[i] = _Mention(
                matches[0] if len(matches) == 1 else None, *token.span(), asserted=contexts[i][1]
            )
            continue
        if mention.event and mention.asserted and contexts[i][1]:
            claims.append(
                ChronologyClaim(
                    "timestamp",
                    mention.event,
                    claimed_at=claimed,
                    resolution_us=unit,
                    left_endpoint=mention.endpoint,
                    span=token.span(),
                )
            )

    for i, j in pairwise(sorted(mentions)):
        prior, current = mentions[i], mentions[j]
        if (
            not prior.asserted
            or not current.asserted
            or not prior.event
            or not current.event
            or prior.event == current.event
        ):
            continue
        gap = draft[prior.end : current.start]
        direction = _order(draft[contexts[i][0] : prior.start], gap)
        if not direction:
            continue
        left, right = (prior, current) if direction > 0 else (current, prior)
        claims.append(
            ChronologyClaim(
                "order",
                left.event,
                right.event,
                left_endpoint=left.endpoint,
                right_endpoint=right.endpoint,
                span=(prior.start, current.end),
            )
        )
    return verify_chronology_claims(claims)
