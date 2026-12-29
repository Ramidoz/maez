"""Synthetic length-eight integer pipelines. Only the referee owns task records."""

from dataclasses import dataclass
from functools import cache
from itertools import accumulate, pairwise, product
import random

OPS = (
    ("sort ascending", sorted),
    ("reverse order", reversed),
    ("rotate left one position", lambda x: x[1:] + x[:1]),
    ("inclusive prefix sums", accumulate),
    (
        "inclusive suffix sums in original position order",
        lambda x: reversed(tuple(accumulate(x[::-1]))),
    ),
    ("keep first, then current minus previous", lambda x: (x[0], *(b - a for a, b in pairwise(x)))),
    ("keep first, then current plus previous", lambda x: (x[0], *(b + a for a, b in pairwise(x)))),
    ("absolute value of each", lambda x: map(abs, x)),
    ("negate each", lambda x: (-a for a in x)),
    ("double each", lambda x: (2 * a for a in x)),
    ("add 3 to each", lambda x: (a + 3 for a in x)),
    ("subtract the minimum from each", lambda x: (a - min(x) for a in x)),
    ("add zero-based index i to each x[i]", lambda x: (a + i for i, a in enumerate(x))),
    (
        "negate entries at zero-based odd indices only",
        lambda x: (a if i % 2 == 0 else -a for i, a in enumerate(x)),
    ),
    ("swap adjacent pairs (0,1),(2,3),(4,5),(6,7)", lambda x: (x[i ^ 1] for i in range(8))),
    ("zero-based even indices then odd indices, stable", lambda x: x[::2] + x[1::2]),
    ("square each", lambda x: (a * a for a in x)),
    ("replace each by maximum so far, inclusive", lambda x: accumulate(x, max)),
)
DEFINITIONS = tuple(d for d, _ in OPS)
ACTIONS = range(len(OPS))
DEPTH = 4


def run(rows, program):
    for a in program:
        if type(a) is not int or a not in ACTIONS:
            raise ValueError("bad operation ID")
        op = OPS[a][1]
        rows = tuple(tuple(max(-999, min(999, n)) for n in op(x)) for x in rows)
    return rows


@dataclass(frozen=True)
class Task:
    visible: tuple
    hidden: tuple
    program: tuple
    split: str


def _inputs(rng, n):
    return tuple(tuple(rng.randint(-9, 9) for _ in range(8)) for _ in range(n))


_BANK = _inputs(random.Random(761), 6)


@cache
def _shortcuts():
    # Referee only. Exclude *all* shorter equivalents on independent witnesses.
    return frozenset(run(_BANK, p) for k in range(DEPTH) for p in product(ACTIONS, repeat=k))


def _examples(rows, p):
    y = run(rows, p)
    if len(set(y)) < 2 or y == rows or any(run(rows, (a,)) == y for a in ACTIONS):
        return ()
    return tuple(zip(rows, y, strict=True))


def generate(n_train=1000, n_test=300, seed=38172):
    """Draw without replacement. Six held-out successors per ID, balanced incoming too."""
    rng = random.Random(seed)
    order = rng.sample(list(ACTIONS), len(ACTIONS))
    offsets = rng.sample(list(ACTIONS), 6)
    held = {(a, order[(i + d) % len(order)]) for i, a in enumerate(order) for d in offsets}
    seen = set()
    inputs = set(_BANK)

    def draw(split, count):
        tasks = []
        choices = {
            a: [b for b in ACTIONS if ((a, b) in held) == (split != "train")] for a in ACTIONS
        }
        for _ in range(100 * count):
            p = (rng.choice(ACTIONS),)
            while len(p) < DEPTH:
                p += (rng.choice(choices[p[-1]]),)
            key = run(_BANK, p)
            if key in _shortcuts() or key in seen:
                continue
            rows = _inputs(rng, 13)
            if len(set(rows)) != 13 or not inputs.isdisjoint(rows):
                continue
            visible = _examples(rows[:5], p)
            hidden = _examples(rows[5:], p)
            if visible and hidden:
                inputs.update(rows)
                seen.add(key)
                tasks.append(Task(visible, hidden, p, split))
                if len(tasks) == count:
                    return tasks
        raise ValueError("insufficient unique programs")

    return draw("train", n_train), draw("test", n_test), draw("probe", 1)[0]
