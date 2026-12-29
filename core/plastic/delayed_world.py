"""Synthetic referee for order-sensitive plans. Never give the object to a planner.

Three identically signalling actions each follow an independent random map
(one collision per map). A fourth reports the current node without moving.
Only whole start histories are held out. Short probes can cover every node.
"""

from collections import deque
from itertools import product
import random


class DelayedWorld:
    actions = tuple(range(4))
    outcomes = tuple("abcdefgh")

    def __init__(self, seed):
        self._seed = seed
        rng = random.Random(f"laws:{seed}")
        self._read = rng.choice(self.actions)
        self._moves = tuple(a for a in self.actions if a != self._read)
        labels = rng.sample(self.outcomes, len(self.outcomes))
        self._common = labels.pop()
        self._origin = labels[0]
        # Condition on reachability only, never a learner's performance.
        for _ in range(1000):
            self._edges = {}
            for a in self._moves:
                dest = rng.sample(labels, len(labels))
                dest[-1] = rng.choice(dest[:-1])
                rng.shuffle(dest)
                self._edges[a] = dict(zip(labels, dest, strict=True))
            reached = {self._origin}
            for _ in labels:
                reached |= {edges[s] for edges in self._edges.values() for s in reached}
            if len(reached) == len(labels):
                return
        raise RuntimeError("no reachable law")

    def _step(self, state, a):
        if type(a) is not int or a not in self.actions:
            raise ValueError("invalid action")
        if a == self._read:
            return state, state
        return self._edges[a][state], self._common

    def _after(self, prefix):
        state = self._origin
        for a in prefix:
            state, _ = self._step(state, a)
        return state

    def probes(self):
        """Expand each novel observed fingerprint once, in breadth-first order."""
        queue = deque([()])
        seen, probes = set(), []
        while queue:
            h = queue.popleft()
            state = self._after(h)
            row = tuple(self._step(state, a)[1] for a in self.actions)
            probes.extend((h, a, y) for a, y in enumerate(row))
            if row not in seen:
                seen.add(row)
                queue.extend(h + (a,) for a in self.actions)
        return probes

    def referee_outcomes(self, mission, plan):
        start, _, between = mission
        state = self._after(start)
        outcomes = []
        for a, steps in zip(plan, between, strict=True):
            state, y = self._step(state, a)
            outcomes.append(y)
            for step in steps:
                state, _ = self._step(state, step)
        return tuple(outcomes)

    def _sensitive_targets(self, start, forced):
        """Reachable by some order whose reversal does not also work."""
        return {
            self._after(start + (a, forced, b))
            for a, b in product(self._moves, repeat=2)
            if self._after(start + (a, forced, b)) != self._after(start + (b, forced, a))
        }

    def referee_missions(self, pairs):
        """Identical bags, distinct states. Same announced action and goals per pair."""
        rng = random.Random(f"missions:{self._seed}")
        missions, used = [], set()
        for _ in range(10000):
            left = tuple(rng.choices(self.actions, k=8))
            right = tuple(rng.sample(left, len(left)))
            if used.intersection((left, right)) or self._after(left) == self._after(right):
                continue
            forced = rng.choice(self.actions)
            possible = self._sensitive_targets(left, forced) & self._sensitive_targets(
                right, forced
            )
            if not possible:
                continue
            goals = (self._common, self._common, rng.choice(sorted(possible)))
            for start in (left, right):
                used.add(start)
                missions.append((start, goals, ((forced,), (), ())))
            if len(missions) == 2 * pairs:
                return missions
        raise RuntimeError("insufficient order-sensitive pairs")
