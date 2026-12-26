# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Fictional, closed TEST_ONLY histories. No reader for any real population.

Each episode ends in a different execution root. A prior has a sensed result,
a cue stops before its result, and a separate reference supplies the answer.
The two C1 rule names below denote synthetic analogues only.
"""

from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

DAY = 86_400
WORDS = (
    "lantern",
    "marble",
    "compass",
    "pencil",
    "stapler",
    "basket",
    "candle",
    "button",
    "mirror",
    "wallet",
    "napkin",
    "ribbon",
)


@dataclass(frozen=True, slots=True)
class Transition:
    root: str
    at: int  # UTC seconds from a fictional epoch
    action: int
    entity: int
    state: int
    sensed: int | None
    source: str = "TEST_ONLY"


@dataclass(frozen=True, slots=True)
class Episode:
    history: tuple[Transition, Transition]
    event: Transition
    word: int  # closed index for text comparators only
    revisions: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Reference:
    root: str
    at: int
    target: str


@dataclass(frozen=True, slots=True)
class Case:
    rule: str
    prior: tuple[Episode, ...]
    cue: Episode
    control: Episode
    label: Reference


def _root(case: int, day: int, step: int) -> str:
    return uuid5(NAMESPACE_URL, f"TEST_ONLY/recognition/09/{case}/{day}/{step}").hex


def _episode(case: int, day: int, slot: int, *, hour: int, word: int, pending: bool) -> Episode:
    # Cross each non-entity context with all four entities. A masked code
    # then has no unique entity proxy among the remaining fields.
    at = day * DAY + hour * 3600
    context, entity = divmod(slot, 4)
    body, b = divmod(context, 3)
    a = (body + 2 * b) % 4
    action = (body + b) % 4
    # In half the later histories a new intervening event also changes
    # the most recent action. Both members of the pair get this change.
    if pending and case % 2:
        b = 3
    history = (
        Transition(_root(case, day, 0), at - 60, a, entity, int(pending), b),
        Transition(_root(case, day, 1), at - 30, b, entity, b, body),
    )
    event = Transition(
        _root(case, day, 2),
        at,
        action,
        entity,
        body,
        None if pending else (context + case) % 4,
    )
    revisions = (at + 1,) if day == 1 else ()
    return Episode(history, event, word, revisions)


def fixtures() -> tuple[Case, ...]:
    """Crossed fixture v2. The last future reference deliberately breaks the pattern."""
    cases = []
    for i, (slot, referenced) in enumerate(
        (
            (0, 0),
            (13, 13),
            (26, 26),
            (39, 39),
            (7, 7),
            (18, 18),
            (29, 29),
            (40, 6),
        )
    ):
        prior = tuple(
            _episode(i, j + 1, j, hour=1 + 6 * ((j // 4) % 4), word=j % len(WORDS), pending=False)
            for j in range(48)
        )
        future = i >= 4
        # Shift every real cue one six-hour bin from the original context.
        # Match the unrelated cue exactly on hour, one day earlier.
        hour = 1 + 6 * ((slot // 4 + 1) % 4)
        cue = _episode(i, 60, slot, hour=hour, word=(slot + int(future)) % len(WORDS), pending=True)
        other = (slot + 5) % len(prior)
        control = _episode(i, 59, other, hour=hour, word=other % len(WORDS), pending=True)
        label = Reference(
            _root(i, 60, 3) if future else cue.event.root,
            cue.event.at + (90 if future else 0),
            prior[referenced].event.root,
        )
        cases.append(
            Case(
                "held_out_future" if future else "owner_back_reference", prior, cue, control, label
            )
        )
    return tuple(cases)
