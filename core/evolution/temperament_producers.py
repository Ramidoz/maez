"""Offline temperament proposals under Decision 14 / ADR 0014 and Decision 37 / ADR 0042.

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


# Each rate has a witnessed denominator. Absence of a completed opportunity
# never supplies a negative. The observations carry no preferred direction.
_RATES = {
    "verification_uptake": ("caution", "opportunity", "verified"),
    "delivered_turn": ("proactiveness", "delivered", "initiated"),
    "repair_persistence": ("persistence", "initial_failure", "verified_retry"),
    "cadence": ("patience", "turn_complete", "waited_for_turn_end"),
}
_OWNER_OBSERVED = frozenset({"awareness", "warmth", "directness", "humor", "joy", "empathy"})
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
        if (
            owner.keys() == _OWNER_KEYS | {"parameter_name", "present"}
            and type(owner["parameter_name"]) is str
            and owner["parameter_name"] in _OWNER_OBSERVED
            and type(owner["present"]) is bool
            and data.keys() == {"delivered"}
            and data["delivered"] is True
        ):
            return owner["parameter_name"], float(owner["present"])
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

    if owner.keys() != _OWNER_KEYS:
        return None
    if source in _RATES:
        name, opportunity, result = _RATES[source]
        if (
            data.keys() == {opportunity, result}
            and data[opportunity] is True
            and type(data[result]) is bool
        ):
            return name, float(data[result])
    if source == "competence_proprioceptor" and data.keys() == {"p_error", "error"}:
        # Prediction.p_error before the turn, then CognitiveOutcome.error.
        # Use one minus the Brier loss, never a self-report or an unscored prediction.
        p, error = data["p_error"], data["error"]
        if type(p) in (int, float) and 0 <= p <= 1 and type(error) is bool:
            return "confidence", 1 - (p - error) ** 2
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
        evidence = ["temperament.v1", name, self._floor, [s.digest for s in group]]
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
    if np.ma.is_masked(values):
        raise ValueError("masked cells are unobserved")
    a = np.asarray(values)
    if a.ndim != 2 or a.dtype.kind not in "iuf":
        raise ValueError("expected real numeric matrices")
    a = a.astype("<f8", order="C")
    if not np.isfinite(a).all():
        raise ValueError("expected complete finite measurements")
    return a


def _complement(axes: np.ndarray) -> np.ndarray:
    # Work in orthonormal residual coordinates. Shuffling the projected
    # ambient channels would destroy dependencies induced by projection itself.
    scales = np.max(np.abs(axes), axis=1, keepdims=True)
    if not scales.all():
        raise ValueError("missing known direction")
    _, sizes, directions = np.linalg.svd(axes / scales, full_matrices=True)
    if sizes[-1] <= sizes[0] * max(axes.shape) * np.finfo(float).eps:
        raise ValueError("known directions must be independent")
    return directions[len(axes) :]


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


def _placebos(residual: np.ndarray) -> tuple[float, ...]:
    # A single row permutation preserves all singular values. Permute
    # episode indices independently within each residual column, preserving
    # each marginal and total energy. Refit the strongest direction every time.
    rng = np.random.default_rng(14)
    ratios = []
    for _ in range(19):
        null = rng.permuted(residual, axis=0)
        singular = np.linalg.svd(null, compute_uv=False)
        ratios.append(float(singular[0] ** 2 / (singular @ singular)))
    return tuple(ratios)


class ThirteenthAxisDiscovery:
    """One offline screen for cross-channel structure in a frozen cohort.

    telemetry is an N x D matrix of comparable host-scaled measurements,
    in chronological episode order. known_axes is a fixed 12 x D matrix
    in PARAMETER_NAMES order, supplied independently of this cohort. The
    host owns eligibility and order. No missing values are imputed.

    The permutation rank tests exchangeability within residual columns.
    It is a single-look screen, with no correction for repeated searches.
    The variance and stability thresholds are shadow experiment settings.
    """

    def __init__(self, *, min_explained_variance_ratio: float = 0.25):
        minimum = min_explained_variance_ratio
        if type(minimum) not in (float, int) or not 0 < minimum <= 1:
            raise ValueError("expected a positive variance fraction")
        self._minimum = float(minimum)

    def discover(self, telemetry, known_axes) -> LatentAxisProposal | None:
        rows, axes = _matrix(telemetry), _matrix(known_axes)
        n, width = rows.shape
        if axes.shape != (len(PARAMETER_NAMES), width) or width <= len(PARAMETER_NAMES):
            raise ValueError("expected one direction per known axis and room for a residual")
        complement = _complement(axes)
        if n < 30 or len(complement) < 2:
            return None  # one coordinate always ties its shuffles
        full = _principal(rows, complement)
        if full is None or full[2] < self._minimum:
            return None
        residual, direction, ratio = full
        early = _principal(rows[: n // 2], complement)
        late = _principal(rows[n // 2 :], complement)
        if early is None or late is None:
            return None
        # The sign of a singular vector is arbitrary, including between halves.
        stability = min(1.0, abs(float(early[1] @ late[1])))
        # A midpoint shift can dominate the pooled fit while both halves
        # agree on an entirely different direction after centering.
        if min(stability, abs(direction @ early[1]), abs(direction @ late[1])) < 0.70:
            return None
        controls = _placebos(residual)
        rank = 1 + sum(r >= ratio or math.isclose(r, ratio, rel_tol=1e-12) for r in controls)
        if rank != 1:
            return None

        weights = direction @ complement
        if weights[np.argmax(np.abs(weights))] < 0:
            weights *= -1
        seal = sha256(_wire(["axis.v1", rows.shape, axes.shape, self._minimum]))
        seal.update(rows)
        seal.update(axes)
        return LatentAxisProposal(
            tuple(map(float, weights)), ratio, stability, controls, rank, seal.hexdigest()
        )
