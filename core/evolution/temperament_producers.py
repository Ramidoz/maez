"""Offline temperament proposals under Decisions 14, 23 and 37 (ADRs 0014, 0024, 0042).

Only detached measurements enter here. The host owns the authenticated bond,
the join to a lived interaction, complete ancestry and the independent witness
index (as in plastic.sleep_adapter_compiler). A hash checks that join against
the index. It cannot authenticate a caller who supplies both. No journals,
prose, model calls, admission mechanism or updates to Maez.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import math
from types import MappingProxyType

import numpy as np

from core.evolution.temperament import PARAMETER_NAMES, VALUE_MAX, VALUE_MIN


def _wire(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


@dataclass(frozen=True, slots=True)
class TemperamentDeltaProposal:
    """Absolute shadow estimate on the ledger scale. NULL has no numeric delta."""

    parameter_name: str
    evidence_count: int
    distinct_roots: int
    proposed_value: float
    uncertainty_ci95: tuple[float, float]
    provenance_digest: str
    applied: bool = field(default=False, init=False)


# Tool measurements remain telemetry. Only explicit bonded observations
# and the corroborated curiosity resolution below can name a parameter.
_OWNER_KEYS = {"event_id", "bond_id", "episode_id", "kind"}
_ROW_KEYS = {
    "episode_id",
    "seq",
    "root_ancestry",
    "owner",
    "taint_labels",
    "source_kind",
    "measurement",
}


def _measurement(row: dict) -> tuple[str, float] | None:
    if row.keys() != _ROW_KEYS or row["taint_labels"] != ["owner_utterance"]:
        return None
    owner, source, data = row["owner"], row["source_kind"], row["measurement"]
    if owner.get("kind") != "user_message" or type(source) is not str or type(data) is not dict:
        return None
    if source == "delivered_axis_observation":
        # Require an explicit bonded observation of this particular axis.
        # Neither delivery alone nor a generic acknowledgement can name it.
        name = owner.get("parameter_name")
        if (
            type(name) is not str
            or name not in PARAMETER_NAMES
            or data.keys() != {"delivered"}
            or data["delivered"] is not True
        ):
            return None
        keys = _OWNER_KEYS | {"parameter_name"}
        if owner.keys() == keys | {"present"} and type(owner["present"]) is bool:
            return name, float(owner["present"])
        if owner.keys() == keys | {"value"}:
            value = owner["value"]
            if type(value) in (int, float) and 0 <= value <= 1:
                return name, float(value)
        return None

    if source == "drive_driven_curiosity_resolution":
        # Export of _investigation_outcome, in execution order. Match its
        # two-sided progress rule and the separate bonded testimony.
        progress = data.get("probe_progress")
        roots = row["root_ancestry"]
        if (
            owner.keys() == _OWNER_KEYS | {"progress"}
            and owner["event_id"] not in roots
            and data.keys() == {"probe_progress"}
            and type(progress) is list
            and len(progress) == len(roots)
            and all(type(p) is bool for p in progress)
        ):
            if owner["progress"] is True and len(progress) >= 2 and all(progress):
                return "curiosity", 1.0
            if owner["progress"] is False and len(progress) >= 3 and not any(progress[1:]):
                return "curiosity", 0.0
    return None


def _identity(value) -> bool:
    return type(value) is str and bool(value) and value.strip() == value and value != "_LEGACY"


def _identities(row: dict) -> set[int | str]:
    # Also catch an earlier event recycled as somebody else's secondary root.
    return {row["seq"], row["episode_id"], row["owner"]["event_id"], *row["root_ancestry"]}


@dataclass(frozen=True, slots=True)
class _Sample:
    score: float
    root_count: int
    digest: str


class TemperamentProducerBridge:
    """Compute a fresh, nullable projection of one detached history per call.

    Supply an independent episode_id -> SHA-256 index over the entire JSON
    row (sorted keys, compact separators, ASCII). Each row has a positive
    chronological seq, episode_id, full root_ancestry, owner reference
    (event_id, bond_id, episode_id, kind), taint_labels for the whole join,
    source_kind and its closed measurement. Only clean user_message joins
    qualify. The host must exclude any unknown ancestry or origin before
    sealing. A probe list uses the corresponding ordered execution roots.
    """

    def __init__(
        self, bond_id: str, witness_index: Mapping[str, str], *, min_witnessed_events: int = 30
    ):
        if not _identity(bond_id):
            raise ValueError("expected an explicit bond")
        if type(min_witnessed_events) is not int or min_witnessed_events < 2:
            raise ValueError("expected a longitudinal evidence floor")
        self._bond_id = bond_id
        self._pins = MappingProxyType(dict(witness_index))
        self._floor = min_witnessed_events

    def _pinned(self, raw: dict) -> tuple[str, dict] | None:
        # Validate and measure the same bytes the host attested.
        wire = _wire(raw)
        row = json.loads(wire)
        if type(row) is not dict or not _ROW_KEYS <= row.keys():
            return None
        episode, seq, roots = row["episode_id"], row["seq"], row["root_ancestry"]
        owner = row["owner"]
        digest = sha256(wire).hexdigest()
        if not (
            _identity(episode)
            and digest == self._pins.get(episode)
            and type(seq) is int
            and seq > 0
            and type(roots) is list
            and roots
            and all(map(_identity, roots))
            and len(roots) == len(set(roots))
            and type(owner) is dict
            and owner.get("bond_id") == self._bond_id
            and owner.get("episode_id") == episode
            and _identity(owner.get("event_id"))
        ):
            return None
        return digest, row

    def propose(self, episodes: Iterable[dict]) -> dict[str, TemperamentDeltaProposal | None]:
        """Collapse identical replays and exclude every side of an ancestry conflict."""
        pinned = {}
        for row in episodes:
            try:
                witness = self._pinned(row)
            except (TypeError, ValueError, RecursionError):
                continue
            if witness is not None:
                digest, snapshot = witness
                pinned[digest] = snapshot
        # Check ancestry before scoring. A pinned tainted row cannot lend
        # a shared root to a clean-looking projection of the same experience.
        uses = Counter(key for row in pinned.values() for key in _identities(row))
        groups = {name: [] for name in PARAMETER_NAMES}
        for digest, row in sorted(pinned.items(), key=lambda item: item[1]["seq"]):
            if any(uses[key] > 1 for key in _identities(row)):
                continue
            result = _measurement(row)
            if result is not None:
                name, score = result
                groups[name].append(_Sample(score, len(row["root_ancestry"]), digest))
        return {name: self._estimate(name, group) for name, group in groups.items()}

    def _estimate(self, name: str, group: list[_Sample]) -> TemperamentDeltaProposal | None:
        n = len(group)
        if n < self._floor:
            return None
        span = VALUE_MAX - VALUE_MIN
        value = VALUE_MIN + span * math.fsum(s.score for s in group) / n
        # Two-sided Hoeffding bound on a fixed sample of independent [0,1]
        # measurements. Disjoint roots alone cannot establish independence.
        radius = span * math.sqrt(math.log(2 / 0.05) / (2 * n))
        ci = max(VALUE_MIN, value - radius), min(VALUE_MAX, value + radius)
        evidence = ["temperament.v2", name, self._floor, [s.digest for s in group]]
        return TemperamentDeltaProposal(
            name,
            n,
            sum(s.root_count for s in group),
            value,
            ci,
            sha256(_wire(evidence)).hexdigest(),
        )


@dataclass(frozen=True, slots=True)
class LatentAxisProposal:
    """A direction in telemetry coordinates. Its interpretation belongs to Maez."""

    projected_axes: tuple[str, ...]
    projected_rank: int
    weights: tuple[float, ...]
    explained_variance_ratio: float
    split_stability: float
    placebo_ratios: tuple[float, ...]
    placebo_rank: int
    input_digest: str
    applied: bool = field(default=False, init=False)
    content_hash: str = field(default="", init=False)

    def __post_init__(self):
        fields = asdict(self)
        del fields["content_hash"]
        object.__setattr__(self, "content_hash", sha256(_wire(fields)).hexdigest())

    @property
    def p_value(self) -> float:
        return self.placebo_rank / (1 + len(self.placebo_ratios))


def _matrix(values) -> np.ndarray:
    # Preserve masks on individual rows of a named direction mapping.
    matrix = np.ma.asarray(values)
    if np.ma.is_masked(matrix):
        raise ValueError("masked cells are unobserved")
    a = matrix.data
    if a.ndim != 2 or a.dtype.kind not in "iuf":
        raise ValueError("expected real numeric matrices")
    a = a.astype("<f8", order="C")
    if not np.isfinite(a).all():
        raise ValueError("expected complete finite measurements")
    return a


def _known_directions(known_axes, width: int) -> tuple[tuple[str, ...], np.ndarray]:
    if isinstance(known_axes, Mapping):
        names = tuple(name for name in PARAMETER_NAMES if name in known_axes)
        if len(names) != len(known_axes):
            raise ValueError("unknown temperament axis")
        known_axes = [known_axes[name] for name in names]
    else:
        names = PARAMETER_NAMES[: len(known_axes)]
    if not names and np.shape(known_axes) == (0,):
        known_axes = np.empty((0, width))
    axes = _matrix(known_axes)
    if not width or axes.shape != (len(names), width):
        raise ValueError("expected up to twelve known directions matching telemetry width")
    return names, axes


def _complement(axes: np.ndarray) -> np.ndarray:
    # Work in orthonormal residual coordinates. Shuffling the projected
    # ambient channels would destroy dependencies induced by projection itself.
    if not len(axes):
        return np.eye(axes.shape[1])
    scales = np.max(np.abs(axes), axis=1, keepdims=True)
    if not scales.all():
        raise ValueError("missing known direction")
    _, sizes, directions = np.linalg.svd(axes / scales, full_matrices=True)
    rank = np.count_nonzero(sizes > sizes[0] * max(axes.shape) * np.finfo(float).eps)
    return directions[rank:]


def _principal(rows: np.ndarray, complement: np.ndarray):
    """Center each window independently. Ignore numerical projection residue."""
    scale = np.max(np.abs(rows))
    if scale == 0:
        return None
    centered = rows / scale
    centered -= centered[0].copy()
    centered -= centered.mean(axis=0)
    residual = centered @ complement.T
    tolerance = max(rows.shape) * np.finfo(float).eps
    if np.linalg.norm(residual) <= tolerance * np.linalg.norm(centered):
        return None
    _, singular, directions = np.linalg.svd(residual, full_matrices=False)
    if singular[0] - singular[1] <= tolerance * singular[0]:
        return None  # no unique leading axis
    ratio = float(singular[0] ** 2 / (singular @ singular))
    return residual, directions[0], ratio


def _stability(full, early, late) -> float:
    # Signs are arbitrary. A midpoint shift can also dominate the pooled fit
    # while the two halves agree on an entirely different direction.
    return min(1.0, abs(float(early @ late)), abs(float(full @ early)), abs(float(full @ late)))


def _placebos(residual: np.ndarray, n_permutations: int, seed: int):
    """Shuffle columns independently and refit on the same sample size and dimension."""
    rng = np.random.default_rng(seed)
    ratios, stabilities = [], []
    mid = len(residual) // 2
    for _ in range(n_permutations):
        null = rng.permuted(residual, axis=0)
        _, singular, directions = np.linalg.svd(null, full_matrices=False)
        ratios.append(float(singular[0] ** 2 / (singular @ singular)))
        halves = []
        for part in (null[:mid], null[mid:]):
            centered = part - part.mean(axis=0)
            halves.append(np.linalg.svd(centered, full_matrices=False)[2][0])
        stabilities.append(_stability(directions[0], *halves))
    return tuple(ratios), stabilities


@dataclass(frozen=True, slots=True, kw_only=True)
class ThirteenthAxisDiscovery:
    """Screen a fixed cohort of comparable telemetry columns in episode order.

    Supply a name -> direction mapping for any subset of PARAMETER_NAMES,
    or a matrix in canonical order starting at the first name. No axes means
    identity projection. Define directions independently of the cohort.

    Require a win over every column shuffle, by an extra null standard
    deviation unless explicitly specified. The default stability floor is
    the shuffled 95th percentile. This assumes exchangeable episodes within
    each residual column and does not correct for repeated cohort searches.
    """

    min_episodes: int = 30
    min_stability: float | None = None
    min_excess_over_null: float | None = None
    n_permutations: int = 199
    seed: int = 14

    def __post_init__(self):
        if (
            type(self.min_episodes) is not int
            or self.min_episodes < 4
            or type(self.n_permutations) is not int
            or self.n_permutations < 19
            or type(self.seed) is not int
            or self.seed < 0
        ):
            raise ValueError("invalid cohort or permutation settings")
        for threshold in (self.min_stability, self.min_excess_over_null):
            if threshold is not None and (
                type(threshold) not in (float, int) or not 0 <= threshold <= 1
            ):
                raise ValueError("expected a fraction")

    def discover(self, telemetry, known_axes=()) -> LatentAxisProposal | None:
        rows = _matrix(telemetry)
        n, width = rows.shape
        names, axes = _known_directions(known_axes, width)
        complement = _complement(axes)
        if n < self.min_episodes or len(complement) < 2:
            return None  # one coordinate always ties its shuffles
        full = _principal(rows, complement)
        early = _principal(rows[: n // 2], complement)
        late = _principal(rows[n // 2 :], complement)
        if full is None or early is None or late is None:
            return None
        residual, direction, ratio = full
        stability = _stability(direction, early[1], late[1])
        controls, null_stability = _placebos(residual, self.n_permutations, self.seed)
        rank = 1 + sum(r >= ratio or math.isclose(r, ratio, rel_tol=1e-12) for r in controls)
        margin = self.min_excess_over_null
        if margin is None:
            margin = float(np.std(controls))
        threshold = self.min_stability
        if threshold is None:
            threshold = float(np.quantile(null_stability, 0.95))
        if rank != 1 or ratio - max(controls) <= margin or stability < threshold:
            return None

        weights = direction @ complement
        if weights[np.argmax(np.abs(weights))] < 0:
            weights *= -1
        seal = sha256(_wire(["axis.v2", rows.shape, axes.shape, names, asdict(self)]))
        seal.update(rows)
        seal.update(axes)
        return LatentAxisProposal(
            names,
            width - len(complement),
            tuple(map(float, weights)),
            ratio,
            stability,
            controls,
            rank,
            seal.hexdigest(),
        )
