"""Offline Layer 1 over an already admitted, immutable Layer 0 prefix.

A view is a partition of pointers, never an M1 promotion (Decisions 12, 25,
35). Transition endpoints remain atom IDs across every partition change.
Reactivate before observing a process exit. The host owns the execution root,
the integer UTC clock and the association between invocation and sealed return.
This experiment never opens a live store or confers ordinary-life standing.

See developmental nervous system rev 2.1 §§1–5, Fang et al. (2023),
Millidge 2512.24722 (resolvents), Sinclair et al. (2018/2021), DeMem
2605.10870, REALM 2609.16053 and All-Mem 2603.19595 (edit hypotheses).
The thresholds below are experimental, not literature-derived constants.
"""

from __future__ import annotations

from collections import Counter, deque
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from functools import wraps
from hashlib import sha256
import json
import math
from pathlib import Path
import random
from threading import RLock
from weakref import WeakValueDictionary

import numpy as np

from core.actions.os_witness import ProcessChannelWitness, is_sealed_process_witness
from core.memory.root_ancestry import COVERAGE_KNOWN, RootAncestry
from core.plastic.memory_experiment_reader import _isolated_path, _unique, digest

HORIZONS = (0.5, 0.85, 0.97)
_CONTRACT = "v1:UTC[from,to);sum-weights/row;absorbing-sinks;one-hot-restart"
_PROCEDURE = sha256(Path(__file__).read_bytes()).hexdigest()
_OPS = ("SPLIT", "MERGE", "BRIDGE", "ARCHIVE")
_channels = WeakValueDictionary()
_channel_lock = RLock()


def _id(value):
    if type(value) is not str or not value or value.strip() != value:
        raise ValueError("expected explicit identity")
    return value


def _time(value):
    if type(value) is not int or value < 0:
        raise ValueError("expected nonnegative integer clock")
    return value


def utc_nanoseconds(epoch_seconds: int | float) -> int:
    """Convert receipt seconds, retaining the decimal timestamp carried in JSON."""
    if type(epoch_seconds) is int:
        return _time(epoch_seconds) * 1_000_000_000
    if type(epoch_seconds) is not float or epoch_seconds < 0 or not math.isfinite(epoch_seconds):
        raise ValueError("expected nonnegative UTC epoch seconds")
    return int(Decimal(str(epoch_seconds)) * 1_000_000_000)


def _host_time(value):
    return utc_nanoseconds(value) if type(value) is float else _time(value)


def _discounts(horizons):
    if (
        not isinstance(horizons, (tuple, list))
        or not horizons
        or any(type(g) not in (int, float) or not 0 <= g < 1 for g in horizons)
    ):
        raise ValueError("expected nonempty discount horizons in [0,1)")
    return tuple(horizons)


def _prob(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("expected probability")
    return value


@dataclass(frozen=True, slots=True)
class RebuildReceipt:
    generation: int
    procedure_sha256: str
    atom_range: tuple[str, ...]
    edge_contract: str
    seed: int
    max_hops_to_layer0: int = 1
    replay_reproducible: bool = True


@dataclass(frozen=True, slots=True)
class ProcessOutcome:
    """An integer host clock stays exact (UTC ns, or legacy replay ticks).

    Float timestamps are UTC epoch seconds. Use utc_nanoseconds() for whole
    epoch seconds when constructing an envelope on the nanosecond clock.
    """

    execution_root_id: str
    observed_at: int
    channel: ProcessChannelWitness

    def __post_init__(self):
        # One envelope per host-issued channel object. Both organs may read
        # that same envelope. Never turn an echoed return into another root.
        _id(self.execution_root_id)
        object.__setattr__(self, "observed_at", _host_time(self.observed_at))
        if not is_sealed_process_witness(self.channel):
            raise ValueError("unsealed process channel")
        with _channel_lock:
            key = id(self.channel)
            if key in _channels:
                raise ValueError("process return already bound")
            _channels[key] = self.channel

    @property
    def outcome_class(self) -> int | str:
        """Mechanical observation, with no success or failure interpretation."""
        channel = self.channel
        if is_sealed_process_witness(channel):
            if channel.timed_out is True and channel.returncode is None:
                return "timeout"
            if channel.timed_out is False and type(channel.returncode) is int:
                return channel.returncode
        return "unknown"

    @property
    def value(self) -> int:
        """Opt into the binary zero-exit target only for a witnessed exit."""
        code = self.outcome_class
        if type(code) is not int:
            raise ValueError("unknown or unwitnessed process exit")
        return int(code == 0)

    def after(self, predicted_at):
        if self.observed_at <= _host_time(predicted_at):
            raise ValueError("forecast must precede exit")
        return self.value


@dataclass(frozen=True, slots=True)
class View:
    view_id: int
    atom_ids: tuple[str, ...]
    authoritative_root_ids: tuple[str, ...]
    active_surface: bool
    generation: int
    parents: tuple[int, ...]
    receipt: RebuildReceipt


@dataclass(frozen=True, slots=True)
class Edge:
    source: str
    target: str
    weight: float = 1.0
    valid_from: int = 0
    valid_to: int | None = None

    def __post_init__(self):
        _id(self.source)
        _id(self.target)
        if not math.isfinite(self.weight) or self.weight <= 0:
            raise ValueError("expected positive finite weight")
        _time(self.valid_from)
        if self.valid_to is not None and _time(self.valid_to) <= self.valid_from:
            raise ValueError("empty validity interval")


@dataclass(frozen=True, slots=True)
class Hit:
    atom_id: str
    view_id: int
    generation: int
    score: float


@dataclass(frozen=True, slots=True)
class Calibration:
    as_of: int
    edge_contract: str
    seed_atom: str
    max_abs_errors: tuple[float, ...]
    generation: int
    topology_digest: str


def _mutable(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._lock:
            if self._frozen:
                raise RuntimeError("frozen during alternating epoch")
            return method(self, *args, **kwargs)

    return guarded


class _ShadowState:
    """Shared epoch exclusion and canonical, procedure-bound shadow checkpoints."""

    def __init__(self, seed):
        self._lock = RLock()
        self._frozen = False
        self._seed = _time(seed)
        self._generation = 0

    @property
    def generation(self):
        return self._generation

    @contextmanager
    def _checkpoint(self):
        """An invalid epoch must not leave half a wake/sleep batch committed."""
        if self._frozen:
            raise RuntimeError("overlapping epochs")
        state = deepcopy(self._state())
        try:
            yield
        except BaseException:
            restored = self._replay(state)
            restored._lock = self._lock
            self.__dict__.update(vars(restored))
            raise

    @contextmanager
    def frozen(self):
        with self._lock:
            if self._frozen:
                raise RuntimeError("overlapping epochs")
            before = self.state_digest
            self._frozen = True
            try:
                yield before
                if self.state_digest != before:
                    raise RuntimeError("frozen state changed")
            finally:
                self._frozen = False

    def _state(self):
        return dict(
            kind=type(self).__name__,
            seed=self._seed,
            receipt=asdict(self.receipt),
            **self._snapshot(),
        )

    @property
    def state_digest(self):
        with self._lock:
            return digest(self._state())

    def save_state(self, path):
        with self._lock:
            state = self._state()
            state["state_digest"] = digest(state)
            data = json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False)
            # A new checkpoint cannot silently replace a predecessor or a hard link.
            with _isolated_path(path).open("x", encoding="utf8") as handle:
                handle.write(data)

    @classmethod
    def load_state(cls, path):
        state = json.loads(_isolated_path(path).read_bytes(), object_pairs_hook=_unique)
        expected = state.pop("state_digest")
        if state["kind"] != cls.__name__ or digest(state) != expected:
            raise ValueError("state digest mismatch")
        result = cls._replay(state)
        if result.state_digest != expected:
            raise ValueError("rebuild differs from sealed procedure or state")
        return result


class ReconsolidationViewGraph(_ShadowState):
    """Disjoint active views. Every lineage record keeps its own direct pointers."""

    def __init__(
        self,
        views,
        edges=(),
        *,
        seed=0,
        error_threshold=0.4,
        control=False,
        horizons: tuple[float, ...] = HORIZONS,
        max_steps: int = 65536,
        _segmentation=(),
    ):
        super().__init__(seed)
        self._threshold = _prob(error_threshold)
        if type(control) is not bool:
            raise ValueError("explicit control arm required")
        self._control = control
        self._segmentation = tuple(_segmentation)
        self._horizons = _discounts(horizons)
        if type(max_steps) is not int or max_steps < 1:
            raise ValueError("expected a positive sparse walk budget")
        self._max_steps = max_steps
        self._procedure = digest(
            [_PROCEDURE, self._threshold, self._segmentation, control, self._horizons, max_steps]
        )
        self._roots = {}
        self._ancestry = {}
        self._nodes = []
        self._active = {}
        self._edges = list(edges)
        self._events = []
        self._pending = {}
        self._seen = set()
        self._counts = Counter()
        self._samples = {}
        self._as_of = 0
        for group in views:
            ids = []
            for ref in group:
                if (
                    not isinstance(ref, RootAncestry)
                    or ref.root_coverage != COVERAGE_KNOWN
                    or type(ref.authoritative_root_ids) is not tuple
                    or not ref.authoritative_root_ids
                    or _id(ref.artifact_id) in self._roots
                ):
                    raise ValueError("unique atom with known root ancestry required")
                key = ref.artifact_id
                self._roots[key] = tuple(dict.fromkeys(map(_id, ref.authoritative_root_ids)))
                self._ancestry[key] = deepcopy(ref)
                ids.append(key)
            if not ids:
                raise ValueError("empty view")
            self._append(tuple(ids), ())
        if not self._nodes or any(
            e.source not in self._roots or e.target not in self._roots for e in self._edges
        ):
            raise ValueError("missing source atom")
        self._initial = len(self._nodes)
        self._initial_edges = len(self._edges)
        self.refit(0)

    @classmethod
    def from_history(cls, history, *, window=32, warmup=6, sigma_threshold=2.0, **options):
        """Streaming adjacent cosines. Compare to the preceding window before insertion."""
        if not 2 <= warmup <= window or not 0 < sigma_threshold < math.inf:
            raise ValueError("invalid segmentation contract")
        recent = deque(maxlen=window)
        previous = None
        groups = [[]]
        succession = []
        for ref, vector in history:
            x = np.asarray(vector, dtype=float)
            length = np.linalg.norm(x)
            if x.ndim != 1 or not 0 < length < math.inf:
                raise ValueError("invalid situation embedding")
            x = x / length
            if previous is not None:
                # Temporal adjacency is a structural edge, never a witnessed
                # outcome or an independent root. A supplied edge set wins.
                succession.append(Edge(groups[-1][-1].artifact_id, ref.artifact_id))
                similarity = float(np.clip(previous @ x, -1, 1))
                if len(recent) >= warmup and similarity < np.mean(
                    recent
                ) - sigma_threshold * np.std(recent):
                    groups.append([])
                recent.append(similarity)
            groups[-1].append(ref)
            previous = x
        derive = "edges" not in options
        options.setdefault("edges", succession)
        return cls(groups, _segmentation=(window, warmup, sigma_threshold, derive), **options)

    def _receipt(self, first, last):
        return RebuildReceipt(
            self.generation, self._procedure, (first, last), _CONTRACT, self._seed
        )

    @property
    def receipt(self):
        return self._receipt(next(iter(self._roots)), next(reversed(self._roots)))

    @property
    def nodes(self):
        return tuple(self._nodes)

    @property
    def horizons(self):
        return self._horizons

    def ancestry(self, atom):
        return deepcopy(self._ancestry[atom])

    @property
    def edit_counts(self):
        return dict(self._counts)

    @property
    def topology_digest(self):
        return digest([[asdict(n) for n in self._nodes], [asdict(e) for e in self._edges]])

    @property
    def as_of(self):
        return self._as_of

    def is_active(self, atom):
        return atom in self._active

    def active_group(self, atom):
        return self.recover(self._active[atom])

    def recover(self, view_id):
        return self._nodes[view_id].atom_ids

    def recoverability(self, layer0=None):
        """Fraction of archived views with every direct pointer and its original roots."""
        if layer0 is None:
            layer0 = self._roots
        archived = [n for n in self._nodes if not n.active_surface]
        if not archived:
            return 1.0
        return sum(
            n.receipt.max_hops_to_layer0 <= 2
            and all(layer0.get(a) == self._roots[a] for a in self.recover(n.view_id))
            for n in archived
        ) / len(archived)

    def _append(self, ids, parents):
        roots = tuple(dict.fromkeys(r for a in ids for r in self._roots[a]))
        vid = len(self._nodes)
        self._nodes.append(
            View(vid, ids, roots, True, self.generation, parents, self._receipt(ids[0], ids[-1]))
        )
        self._active.update(dict.fromkeys(ids, vid))

    @_mutable
    def reactivate(self, root, at, atom_ids, expectation):
        """Record a prediction separately. No edge, weight or visibility changes."""
        keys = tuple(atom_ids)
        if (
            self._control
            or _id(root) in self._seen
            or root in self._pending
            or not keys
            or any(key not in self._active for key in keys)
            or _time(at) < self.as_of
        ):
            raise ValueError("inadmissible activation")
        self._pending[root] = (at, keys, _prob(expectation), tuple(self._active[a] for a in keys))

    @_mutable
    def observe(self, outcome, operation=None, *, left=()):
        if type(outcome) is not ProcessOutcome or outcome.execution_root_id not in self._pending:
            raise ValueError("missing prospective activation")
        root = outcome.execution_root_id
        at, keys, pred, views = self._pending[root]
        y = outcome.after(at)
        if operation is not None and operation not in _OPS:
            raise ValueError("unknown operation")
        if outcome.observed_at < self.as_of or tuple(views) != tuple(
            self._active.get(a) for a in keys
        ):
            raise ValueError("stale activation")
        event = (root, at, keys, pred, outcome.observed_at, y, operation, tuple(left))
        success = self._settle(*event)
        del self._pending[root]
        return success

    def _settle(self, root, at, keys, pred, when, y, op, left):
        if when > self.as_of:
            self._as_of = when
            if when >= self._expires:
                self._walk = None
        self._seen.add(root)
        self._events.append((root, at, keys, pred, when, y, op, left))
        # A joint prediction cannot be counted as a trial for each of its members.
        if len(keys) == 1:
            self._samples.setdefault(keys[0], [0, 0])[y] += 1
        if not op or abs(y - pred) <= self._threshold:
            return False
        parents = tuple(self._active[a] for a in keys)
        if op in ("MERGE", "BRIDGE"):
            if len(set(parents)) != 2 or len(parents) != 2 or not self._independent(*keys):
                return False
        elif len(keys) != 1:
            return False
        elif op == "SPLIT":
            group = self._nodes[parents[0]].atom_ids
            if not set(left) < set(group) or not left or len(set(left)) != len(left):
                return False

            # Distinct process roots only. Require repeated observations on
            # both sides and incompatible empirical majority predictions.
            def direction(side):
                misses, hits = map(
                    sum, zip(*(self._samples.get(a, (0, 0)) for a in side), strict=True)
                )
                return hits - misses if hits + misses >= 2 else 0

            if direction(left) * direction(set(group) - set(left)) >= 0:
                return False
        self._edit(op, keys, left, when)
        return True

    def _independent(self, a, b):
        # Count the co-activated endpoints, never unrelated neighbours in a view.
        return set(self._roots[a]) != set(self._roots[b])

    def _edit(self, op, keys, left, when):
        parents = tuple(self._active[a] for a in keys)
        self._generation += 1
        self._counts[op] += 1
        if op == "BRIDGE":
            self._edges.append(Edge(*keys, valid_from=when))
        else:
            ids = []
            for i in parents:
                node = self._nodes[i]
                self._nodes[i] = replace(node, active_surface=False)
                for a in node.atom_ids:
                    del self._active[a]
                    ids.append(a)
            if op == "SPLIT":
                partition = set(left)
                for side in (True, False):
                    self._append(tuple(a for a in ids if (a in partition) == side), parents)
            elif op == "MERGE":
                self._append(tuple(ids), parents)
        self._as_of = max(when, self.as_of)
        self._walk = None

    @_mutable
    def apply_random_edits_control(self, counts, *, seed):
        """Placebo only. Stage the whole draw so an impossible match fails atomically."""
        if not self._control or any(
            k not in _OPS or type(n) is not int or n < 0 for k, n in counts.items()
        ):
            raise ValueError("invalid control")
        rng = random.Random(seed)
        # Simulate on a separate control, then replay exactly the sampled edits.
        draft = self._replay(self._state())
        plan = []
        remaining = Counter(counts)
        while +remaining:
            # Split existing groups first. Interleave joins when further
            # partitions require them, and retire only after association.
            active = [n for n in draft.nodes if n.active_surface]
            choices = [n for n in active if len(n.atom_ids) > 1]
            if not active:
                raise ValueError("no remaining surface")
            if remaining["SPLIT"] and choices:
                op = "SPLIT"
            elif remaining["BRIDGE"] and len(active) > 1:
                op = "BRIDGE"
            elif remaining["MERGE"]:
                op = "MERGE"
            elif remaining["ARCHIVE"] and not (remaining["SPLIT"] or remaining["BRIDGE"]):
                op = "ARCHIVE"
            else:
                raise ValueError("impossible edit counts")
            left = ()
            if op == "SPLIT":
                ids = rng.choice(choices).atom_ids
                keys = (ids[0],)
                left = tuple(rng.sample(ids, rng.randrange(1, len(ids))))
            elif op == "ARCHIVE":
                keys = (rng.choice(active).atom_ids[0],)
            else:
                atoms = list(draft._active)
                rng.shuffle(atoms)
                first = atoms[0]
                second = next(
                    (
                        a
                        for a in atoms
                        if draft._active[a] != draft._active[first] and draft._independent(first, a)
                    ),
                    None,
                )
                if second is None:
                    # All other views share the first atom's roots. A different
                    # endpoint inside its own view can still supply a pair.
                    first = next((a for a in atoms if draft._independent(atoms[0], a)), None)
                    second = next(
                        (a for a in atoms if draft._active[a] != draft._active[atoms[0]]), None
                    )
                if first is None or second is None:
                    raise ValueError("no independent pair")
                keys = (first, second)
            plan.append((op, keys, left, self.as_of))
            draft._edit(*plan[-1])
            remaining[op] -= 1
        for event in plan:
            self._edit(*event)
            self._events.append(event)

    def _snapshot(self):
        return dict(
            control=self._control,
            segmentation=self._segmentation,
            error_threshold=self._threshold,
            horizons=self._horizons,
            max_steps=self._max_steps,
            views=[
                [asdict(self._ancestry[a]) for a in n.atom_ids]
                for n in self._nodes[: self._initial]
            ],
            edges=[asdict(e) for e in self._edges[: self._initial_edges]],
            topology=self.topology_digest,
            events=self._events,
            pending=self._pending,
            as_of=self.as_of,
        )

    @classmethod
    def _replay(cls, state):
        def restore(ref):
            return RootAncestry(
                **dict(
                    ref,
                    parent_ids=tuple(ref["parent_ids"]),
                    authoritative_root_ids=tuple(ref["authoritative_root_ids"]),
                )
            )

        views = [[restore(ref) for ref in group] for group in state["views"]]
        graph = cls(
            views,
            [Edge(**e) for e in state["edges"]],
            seed=state["seed"],
            error_threshold=state["error_threshold"],
            horizons=state["horizons"],
            max_steps=state["max_steps"],
            control=state["control"],
            _segmentation=state["segmentation"],
        )
        for event in state["events"]:
            if graph._control:
                graph._edit(*event)
                graph._events.append(event)
            else:
                graph._settle(*event)
        graph._pending = state["pending"]
        graph.refit(state["as_of"])
        return graph

    @_mutable
    def refit(self, as_of):
        """Project only visible endpoints, with Decision 29 half-open validity."""
        if _time(as_of) < self.as_of:
            raise ValueError("replay a prior checkpoint for a historical cut")
        self._as_of = as_of
        self._fit()

    def _fit(self):
        as_of = self.as_of
        self._expires = min(
            (
                t
                for e in self._edges
                for t in (e.valid_from, e.valid_to)
                if t is not None and t > as_of
            ),
            default=math.inf,
        )
        mass = Counter()
        for e in self._edges:
            if (
                e.valid_from <= as_of
                and (e.valid_to is None or as_of < e.valid_to)
                and e.source in self._active
                and e.target in self._active
            ):
                mass[self._active[e.source], self._active[e.target]] += e.weight
        src = [i for i, _ in mass]
        dst = [j for _, j in mass]
        weight = list(mass.values())
        n = len(self._nodes)
        source = np.asarray(src, dtype=np.intp)
        target = np.asarray(dst, dtype=np.intp)
        totals = np.bincount(source, weights=weight, minlength=n)
        if not np.isfinite(totals).all():
            raise ValueError("edge mass overflow")
        probability = np.asarray(weight) / totals[source]
        self._walk = (source, target, probability, totals == 0)
        self._keys = sorted(self._active)
        self._owners = np.asarray([self._active[a] for a in self._keys], dtype=np.intp)
        self._sizes = np.asarray([len(n.atom_ids) for n in self._nodes])
        self._next = None
        jumps = source != target
        if len(set(source[jumps])) == jumps.sum():
            self._next = dict(zip(source[jumps].tolist(), target[jumps].tolist(), strict=True))
            self._leave = np.bincount(source[jumps], weights=probability[jumps], minlength=n)

    def _projection(self):
        if self._walk is None:
            self._fit()
        return self._walk

    def _steps(self, gamma):
        # Bound the residual tail of the unnormalized Neumann series. An
        # earlier convergence may break the loop even for a very long horizon.
        steps = 1 if not gamma else math.ceil(math.log(1e-12 * (1 - gamma)) / math.log(gamma))
        yield from range(min(steps, self._max_steps))
        if steps > self._max_steps:
            raise ValueError("sparse walk did not converge within its step budget")

    def successor(self, atom):
        """All rows e_s^T M by one sparse Neumann walk. No all-pairs inverse.

        Collect visits to sinks only on first entry, then sum their geometric
        tails exactly. Bound the walk by the longest requested horizon.
        """
        src, dst, weights, sinks = self._projection()
        n = len(self._nodes)
        mass = np.zeros(n)
        mass[self._active[atom]] = 1.0
        gamma = np.asarray(self._horizons, dtype=float)
        result = np.zeros((len(gamma), n))
        if self._next is not None:
            # The embedded jump chain is a path followed by a cycle or a sink.
            # Sum discounted dwell time at each node, then repeated laps.
            positions = {}
            i = self._active[atom]
            while i not in positions:
                positions[i] = len(positions)
                i = self._next.get(i, i)
            start = positions[i]
            order = list(positions)
            leave = self._leave[order]
            dwell = 1 / (1 - gamma[:, None] * (1 - leave))
            advance = gamma[:, None] * leave * dwell
            dwell[:, 1:] *= np.cumprod(advance[:, :-1], axis=1)
            dwell[:, start:] /= 1 - np.prod(advance[:, start:], axis=1, keepdims=True)
            result[:, order] = dwell
            return result
        discount = np.ones((len(gamma), 1))
        for iteration in self._steps(max(self._horizons)):
            result += discount * mass
            if not mass[src].any():
                break
            step = np.bincount(dst, weights=weights * mass[src], minlength=n)
            discount *= gamma[:, None]
            if iteration % 4 == 3 and np.abs(step - mass).sum() < 1e-14:
                result += discount * step / (1 - gamma[:, None])
                break
            mass = step
        result[:, sinks] /= 1 - gamma[:, None]
        return result

    def calibrate(self, atom):
        """Independently iterate column PPR with explicit restart and sink loops."""
        src, dst, weights, sinks = self._projection()
        seed = self._active[atom]
        n = len(self._nodes)
        sr = self.successor(atom)
        errors = []
        for gamma, row in zip(self._horizons, sr, strict=True):
            p = np.zeros(n)
            p[seed] = 1.0
            for _ in self._steps(gamma):
                step = np.bincount(dst, weights=weights * p[src], minlength=n).astype(
                    float, copy=False
                )
                step[sinks] += p[sinks]
                step *= gamma
                step[seed] += 1 - gamma
                if np.linalg.norm(step - p, ord=1) < 1e-13:
                    break
                p = step
            errors.append(float(np.max(np.abs(step - (1 - gamma) * row))))
        return Calibration(
            self.as_of, _CONTRACT, atom, tuple(errors), self.generation, self.topology_digest
        )

    def query(self, atom, k, *, allowed=None, horizon=None):
        """Top k reachable pointers. Exclude the cue, never pad with unreachable atoms."""
        if (
            type(k) is not int
            or k < 1
            or (
                horizon is not None
                and (type(horizon) is not int or not 0 <= horizon < len(self._horizons))
            )
        ):
            raise ValueError("invalid query")
        with self._lock:
            if atom not in self._active:
                return ()
            visits = self.successor(atom)
            visits *= 1 - np.asarray(self._horizons)[:, None]
            mass = visits.mean(axis=0) if horizon is None else visits[horizon]

            scores = (mass / self._sizes)[self._owners]
            hits = []
            for i in np.argsort(-scores, kind="stable"):
                if scores[i] <= 0:
                    break
                key = self._keys[i]
                if key != atom and (allowed is None or key in allowed):
                    hits.append(Hit(key, self._active[key], self.generation, float(scores[i])))
                    if len(hits) == k:
                        break
            return tuple(hits)
