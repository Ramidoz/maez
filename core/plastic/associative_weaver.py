"""Offline Phase 2A nomination lens. No live consumer or Layer 0 writes.

DNS rev 2.1 §§1–4, 8. A window is an attributed co-occurrence between
sensor projections, never a causal witness. Train from supplied windows or
observe them during wake and fit later. Phase 1 strips provenance, so fit()
can only select exact views already bound by observe_transition(). Without
that evidence it abstains. This does not extend the evaluator's allowlist.

Whittington et al. (2020), Dury (arXiv:2602.11322, 2603.18420) motivate
separating transition structure from surface resemblance. The rank and
occupancy floors here are local guards inspired by Léger et al. (2612.29065).
"""

from __future__ import annotations

from base64 import b64decode, b64encode
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from core.body.subscribed.event_stream import EVENT_KINDS
from core.memory.recall_provenance import external_untrusted
from core.memory.root_ancestry import (
    COVERAGE_KNOWN,
    LIVED_ROOT_TYPES,
    SCHEMA_VERSION,
    RootAncestry,
    effective_independent_evidence,
)
from core.plastic.memory_experiment_reader import digest
from core.plastic.memory_lens_forge import LIMIT, _CONTEXT, _RECORD, _Lens, _check, validate_output
from core.plastic.situation_coder import (
    D,
    FULL,
    _denied,
    _entity,
    _person,
    _text_allowed,
    contract_digest,
    encode_situation,
)


def _procedure_digest():
    core = Path(__file__).resolve().parents[1]
    files = (
        "plastic/associative_weaver.py",
        "plastic/situation_coder.py",
        "plastic/memory_lens_forge.py",
        "plastic/memory_experiment_reader.py",
        "memory/lived_recall.py",
        "memory/root_ancestry.py",
        "memory/recall_provenance.py",
        "body/subscribed/event_stream.py",
    )
    return digest([np.__version__, {f: sha256((core / f).read_bytes()).hexdigest() for f in files}])


_PROCEDURE = _procedure_digest()
SENSOR_KINDS = (
    EVENT_KINDS
    | (LIVED_ROOT_TYPES & {"world_observation", "tool_observation", "screen_observation"})
    | {"sensor", "tool_execution_receipt"}
)
_LINEAGE = SENSOR_KINDS | {"system", "covenant"}
_TAINT = frozenset({"observed", "lived", "sensor", "process_exit_only", "covenant"})
_CUES = {
    "entities",
    "prior_event_kinds",
    "event_kind",
    "felt_duration",
    "body_state",
    "rhythm_features",
    "granted_flows",
    "granted_flow_ids",
    "text_allowed",
    "third_party",
    "consent",
    "consent_tier",
    "decision2_consent_tier",
    "metadata",
    "bond_scope",
    "bond_id",
    "tenant_id",
    "speaker_id",
}


@dataclass(frozen=True)
class WeaverSpec:
    contract: str = FULL
    seed: int = 42
    rank_cap: int = 16
    codebook_sizes: tuple[int, ...] = (8, 32, 128)
    alpha: float = 0.35
    temperature: float = 0.09
    steps: int = 16
    limit: int = 6
    min_rank_ratio: float = 0.50

    def __post_init__(self):
        contract_digest(self.contract)
        object.__setattr__(self, "codebook_sizes", tuple(self.codebook_sizes))
        if (
            type(self.seed) is not int
            or self.seed < 0
            or type(self.limit) is not int
            or not 1 <= self.limit <= LIMIT
            or type(self.steps) is not int
            or not 1 <= self.steps <= 1024
            or type(self.rank_cap) is not int
            or not 2 <= self.rank_cap <= 256
            or not self.codebook_sizes
            or any(type(k) is not int or not 2 <= k <= 1024 for k in self.codebook_sizes)
            or self.codebook_sizes != tuple(sorted(set(self.codebook_sizes)))
            or not 0 < self.alpha < 1
            or not 0.001 <= self.temperature <= 1
            or type(self.min_rank_ratio) not in (float, int)
            or not 0 < self.min_rank_ratio <= 1
        ):
            raise ValueError("invalid weaver spec")


@dataclass(frozen=True)
class Transition:
    """One earlier record and later query in a host-declared temporal window.

    Both are Phase 1 views extended with origin='sensor' and optional structured
    cues. Ancestry identifies the original sensor window, including all roots.
    The host is responsible for source authenticity and the observation window.
    """

    record: dict
    context: dict
    ancestry: RootAncestry


@dataclass(frozen=True)
class RebuildReceipt:
    procedure_sha256: str
    input_manifest_digest: str
    spec_sha256: str
    contract_version: str
    contract_digest: str
    generation: int
    seed: int
    shuffle_seed: int | None
    training_cutoff_utc: str
    effective_independent_evidence: int
    loss: float | None
    input_effective_rank: float
    svd_effective_rank: float
    outward_rank: float
    inward_rank: float
    effective_rank_ratio: float
    codebook_entropy: dict[str, float]
    collapse_guard_ok: bool
    replay_reproducible: bool


@dataclass(frozen=True)
class _Observation:
    view_digest: str
    at: str
    artifact_id: str
    roots: tuple[str, ...]
    source_digest: str
    earlier: np.ndarray
    later: np.ndarray


def _utc(value):
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() != timedelta(0):
        raise ValueError("explicit UTC timestamp required")
    return instant.isoformat()


def _view(data, fields):
    view = {key: data[key] for key in fields}
    for key in fields:
        if key.endswith("_utc"):
            view[key] = _utc(view[key])
    return view


def _trusted_lineage(meta, *, entity=False):
    # Never pass provenance_source through the lazy live memory-manager import
    # in external_untrusted. Only the sensor subset is eligible in this lens.
    if not isinstance(meta, dict):
        return False
    other = dict(meta)
    lineage = other.pop("provenance_source", "sensor")
    return (
        isinstance(lineage, str)
        and lineage in _LINEAGE
        and meta.get("origin", "sensor") == "sensor"
        and meta.get("layer", "SENSED") in ("SENSED", "ACTED")
        and (
            meta.get("authorship", "sensor") in ("sensor", "system", "covenant", "tool")
            or (entity and meta.get("authorship") == "third_party")
        )
        and all(
            isinstance(meta[k], str) and meta[k] in SENSOR_KINDS
            for k in ("source_kind", "source_type")
            if k in meta
        )
        and meta.get("trust_tier", "observed") in ("observed", "lived", "covenant")
        and str(meta.get("trust_and_taint", "observed")) in _TAINT
        and not external_untrusted(other)
    )


def _trusted(meta, bond_scope="owner"):
    return (
        _trusted_lineage(meta)
        and str(meta.get("type", "sensor")) in SENSOR_KINDS
        and not _denied(meta, bond_scope)
        and not _person(meta)
    )


def _situation(row, field):
    features = {k: row[k] for k in _CUES if k in row}
    if row["entity"]:
        features["entities"] = [*row.get("entities", ()), row["entity"]]
    if row["skill_name"]:
        features["event_kind"] = row["skill_name"]
    elif not row.get(field) and row.get("source_kind"):
        features.setdefault("event_kind", row["source_kind"])
    features["cue_tokens"] = row.get(field) or ""
    return features


def _trusted_view(row, bond_scope="owner"):
    if "metadata" in row and not _trusted(row["metadata"], bond_scope):
        return False
    for part in (row, row.get("metadata", {})):
        if not isinstance(part.get("entities", ()), (list, tuple)):
            return False
        for entity in part.get("entities", ()):
            if isinstance(entity, str):
                continue
            if not _trusted_lineage(entity, entity=True) or not _trusted_lineage(
                entity.get("metadata", {}), entity=True
            ):
                return False
    return True


def _bindable(row, bond_scope):
    """A flat projection cannot carry aliases or a withheld text channel."""
    for part in (row, row.get("metadata", {})):
        if any(
            part.get(k) is not None and not isinstance(part[k], str)
            for k in ("entity", "skill_name", "event_kind")
        ):
            return False
        if (row.get("text") or row.get("cue")) and not _text_allowed(part):
            return False
        for item in part.get("entities", ()):
            key, _, _, person, denied = _entity(item, bond_scope)
            if not isinstance(key, str) or not key or person or denied:
                return False
    return not _person({"id": row.get("entity")})


def _capture(pair, contract, bond_scope="owner"):
    a = pair.ancestry
    if (
        not isinstance(a, RootAncestry)
        or a.schema_version != SCHEMA_VERSION
        or a.derivation_kind != "temporal_cooccurrence"
        or not a.artifact_id
        or a.root_coverage != COVERAGE_KNOWN
        or not a.authoritative_root_ids
        or not isinstance(a.authoritative_root_ids, (tuple, list))
        or any(
            type(r) is not str or not r.strip() or r.strip() != r for r in a.authoritative_root_ids
        )
        or not {"provenance_source", "trust_tier"} <= a.epistemic_type.keys()
        or not _trusted(a.epistemic_type, bond_scope)
    ):
        return None
    for row in (pair.record, pair.context):
        if (
            row.get("origin") != "sensor"
            or not _trusted(row, bond_scope)
            or not _trusted_view(row, bond_scope)
        ):
            return None
    record = _view({"text": None, **pair.record}, _RECORD)
    context = _view({"cue": "", **pair.context}, _CONTEXT)
    _check(context, [record])
    at = context["query_time_utc"]
    if "acquired_at_utc" in pair.context:
        at = max(at, _utc(pair.context["acquired_at_utc"]))
    x = encode_situation(_situation(pair.record, "text"), contract=contract, bond_scope=bond_scope)
    y = encode_situation(_situation(pair.context, "cue"), contract=contract, bond_scope=bond_scope)
    if not x.any() or not y.any():
        return None
    # Never retain a fingerprint of a pre-redaction name or withheld text.
    # Rich views with entity restrictions must travel via fit_transitions.
    bindable = all(_bindable(row, bond_scope) for row in (pair.record, pair.context))
    return _Observation(
        digest([record, context]) if bindable else "",
        at,
        a.artifact_id,
        tuple(sorted(set(a.authoritative_root_ids))),
        digest([record["source_id"], record["occurred_at_utc"], record["acquired_at_utc"]]),
        x,
        y,
    )


def _independent(observed):
    # Charge each root exactly once, to its first admissible occurrence.
    # Apply those weights to both anchors and negatives, never to live recall.
    seen, samples, weights = set(), [], []
    for item in sorted(observed, key=lambda o: o.at):
        fresh = set(item.roots) - seen
        if fresh:
            seen.update(fresh)
            samples.append(item)
            weights.append(len(fresh))
    measured = effective_independent_evidence(
        dict(root_coverage=COVERAGE_KNOWN, authoritative_root_ids=s.roots) for s in samples
    )
    if measured["independent_authoritative_roots"] != sum(weights):
        raise ValueError("ancestry weight disagrees with the independent-root census")
    return samples, np.asarray(weights, dtype=np.float32)


def _unit(rows):
    return rows / np.maximum(np.linalg.norm(rows, axis=-1, keepdims=True), 1e-12)


def _forward(x, w, v, alpha):
    hidden = np.tanh(x @ w)
    raw = alpha * x + (1 - alpha) * (hidden @ v)
    length = np.maximum(np.linalg.norm(raw, axis=1, keepdims=True), 1e-12)
    return raw / length, hidden, length


def _backward(gradient, x, output, v, alpha):
    projected, hidden, length = output
    radial = np.sum(projected * gradient, axis=1, keepdims=True)
    grad = (1 - alpha) * (gradient - radial * projected) / length
    return x.T @ ((grad @ v.T) * (1 - hidden**2)), hidden.T @ grad


def _positive_mask(x, y):
    # The same endpoint can occur on different windows. Preserve *every*
    # observed edge in both directions without computing a transitive closure.
    def index(rows):
        return np.unique([sha256(r).hexdigest() for r in rows], return_inverse=True)[1]

    left, right = index(x), index(y)
    linked = np.zeros((left.max() + 1, right.max() + 1), dtype=bool)
    linked[left, right] = True
    return linked[left[:, None], right]


def _contrast(scores, positive, weights):
    """Multi-positive InfoNCE. Identical projections of the same input are
    equivalent targets, not negatives. This also permits a trivial zero loss
    for repeated identical inputs, hence the independent SVD guard.
    """

    def distribution(logits):
        peak = logits.max(axis=1, keepdims=True)
        exp = np.exp(logits - peak)
        total = exp.sum(axis=1, keepdims=True)
        return peak + np.log(total), exp / total

    logits = scores + np.log(weights)
    total, all_probs = distribution(logits)
    mass, hit_probs = distribution(np.where(positive, logits, -np.inf))
    anchors = weights[:, None] / weights.sum()
    return (anchors * (total - mass)).sum(), anchors * (all_probs - hit_probs)


def _train(x, y, weights, spec, rng):
    """Two independent D→rank→D residual MLPs, full-batch symmetric Adam."""
    w = rng.standard_normal((D, spec.rank_cap), dtype=np.float32) * 0.45
    v = rng.standard_normal((spec.rank_cap, D), dtype=np.float32) * 0.003
    params = [w, v, w.copy(), v.copy()]
    moments = [(np.zeros_like(p), np.zeros_like(p)) for p in params]
    positive = _positive_mask(x, y)
    for step in range(1, spec.steps + 2):
        left = _forward(x, *params[:2], spec.alpha)
        right = _forward(y, *params[2:], spec.alpha)
        scores = left[0] @ right[0].T / spec.temperature
        loss_x, dx = _contrast(scores, positive, weights)
        loss_y, dy = _contrast(scores.T, positive.T, weights)
        if step > spec.steps:
            break
        delta = (dx + dy.T) / (2 * spec.temperature)
        grads = (
            *_backward(delta @ right[0], x, left, params[1], spec.alpha),
            *_backward(delta.T @ left[0], y, right, params[3], spec.alpha),
        )
        for p, g, (m, s), rate in zip(params, grads, moments, (0.01, 0.001) * 2, strict=True):
            m *= 0.9
            m += 0.1 * g
            s *= 0.999
            s += 0.001 * g * g
            p -= rate * (m / (1 - 0.9**step)) / (np.sqrt(s / (1 - 0.999**step)) + 1e-8)
    return params, left[0], right[0], float((loss_x + loss_y) / 2)


def _entropy(values):
    active = values[values > 0].astype(np.float64)
    p = active / active.sum()
    return float(-(p @ np.log(p)))


def _effective_rank(rows):
    singular = np.linalg.svd(rows.astype(np.float64), compute_uv=False)
    return float(np.exp(_entropy(singular))) if singular.any() else 0.0


def _guard(spec, rank, outward, inward, entropies, input_rank):
    """One healthy head cannot disguise the collapse of the other."""
    if not entropies or input_rank <= 0:
        return 0.0, False
    denominator = min(max(map(int, entropies)), spec.rank_cap, input_rank)
    weakest = min(rank, outward, inward)
    ok = (
        weakest > 1.0001
        and weakest >= spec.min_rank_ratio * denominator
        and all(
            h > 0 and np.exp(h) >= spec.min_rank_ratio * min(int(k), denominator)
            for k, h in entropies.items()
        )
    )
    return rank / denominator, bool(ok)


def _spherical(rows, k, weights, rng):
    # Farthest-first seeds. Empty cells stay empty rather than being counted
    # as occupied just because an assignment constraint filled them.
    centers = np.empty((k, D), dtype=np.float32)
    far = rng.integers(len(rows))
    closest = np.full(len(rows), -np.inf)
    for i in range(k):
        centers[i] = rows[far]
        closest = np.maximum(closest, rows @ centers[i])
        far = closest.argmin()
    for _ in range(12):
        labels = (rows @ centers.T).argmax(axis=1)
        assignment = np.equal.outer(np.arange(k), labels) * weights
        centers = _unit(assignment @ rows)
    counts = np.bincount((rows @ centers.T).argmax(axis=1), weights=weights, minlength=k)
    return centers, _entropy(counts)


def _pack(matrix):
    return b64encode(matrix.astype("<f4", copy=False).tobytes()).decode("ascii")


def _unpack(encoded, shape):
    values = np.frombuffer(b64decode(encoded, validate=True), dtype="<f4").reshape(shape)
    if not np.isfinite(values).all():
        raise ValueError("invalid parameter")
    return values


def _project(vector, w, v, alpha):
    # Restore the first layer transposed for contiguous dot products.
    hidden = np.tanh(w @ vector)
    return _unit(alpha * vector + (1 - alpha) * (hidden @ v))


def _shuffle(x, y, weights, seed):
    """Keep both weighted marginals fixed. Refuse a placebo with no change."""
    rng = np.random.default_rng(seed)
    order = np.arange(len(y))
    for weight in np.unique(weights):
        idx = np.flatnonzero(weights == weight)
        order[idx] = rng.permutation(idx)
    earlier = [sha256(row).digest() for row in x]
    later = [sha256(row).digest() for row in y]

    def edges(indices):
        return Counter((earlier[i], later[j], weights[i]) for i, j in enumerate(indices))

    if edges(order) == edges(range(len(y))):
        raise ValueError("shuffle did not change co-occurrences")
    return y[order]


class AssociativeWeaver(_Lens):
    """CPU-only shadow lens. Refit replaces only this instance's derived state.

    Phase 1's canonical snapshots and isolated-file guards are inherited.
    Pending wake observations and the bounded candidate cache are ephemeral.
    """

    tier = "L1_associative_weaver"

    def __init__(
        self,
        lens_id="associative_weaver",
        spec=WeaverSpec(),
        *,
        version=1,
        parent_version=None,
        bond_scope: str = "owner",
    ):
        super().__init__(lens_id, version, parent_version)
        self.spec = WeaverSpec(**spec) if type(spec) is dict else spec
        if type(self.spec) is not WeaverSpec:
            raise ValueError("expected a WeaverSpec")
        if type(bond_scope) is not str or not bond_scope or bond_scope.strip() != bond_scope:
            raise ValueError("explicit bond scope required")
        self.bond_scope = bond_scope
        self._pending = []
        self._cache = {}

    @property
    def definition(self):
        return {"spec": asdict(self.spec), "bond_scope": self.bond_scope}

    @property
    def spec_sha256(self):
        return digest([super().spec_sha256, _PROCEDURE, contract_digest(self.spec.contract)])

    @property
    def receipt(self):
        if not self.fitted:
            return None
        fields = self.state["receipt"]
        return RebuildReceipt(**dict(fields, codebook_entropy=fields["codebook_entropy"].copy()))

    @property
    def collapse_detected(self):
        return self.fitted and not self.receipt.collapse_guard_ok

    def observe_transition(self, pair: Transition) -> bool:
        observation = _capture(pair, self.spec.contract, self.bond_scope)
        if observation is None:
            return False
        self._pending.append(observation)
        return True

    def fit(self, train_cases):
        """Only linked, evidence-bound (record, context) views enter sleep."""
        requested = set()
        for case in train_cases:
            if set(case) != {"context", "records"}:
                raise ValueError("unexpected training fields")
            context, records = case["context"], case["records"]
            _check(context, records)
            view = _view(context, _CONTEXT)
            for row in records:
                requested.add(digest([_view(row, _RECORD), view]))
        # A repeated Phase 1 pass may arrive after a disk round-trip. Reuse
        # only the exact previously verified set, never an ID-only match.
        request_digest = digest(sorted(requested))
        if (
            not self._pending
            and self.fitted
            and self.receipt.shuffle_seed is None
            and self.state["request_digest"] == request_digest
        ):
            return self
        matched = [s for s in self._pending if s.view_digest in requested]
        return self._sleep(matched, request_digest=request_digest)

    def fit_transitions(self, pairs=None):
        """Refit from the supplied complete corpus, or from the wake buffer."""
        samples = self._pending if pairs is None else self._observe_all(pairs)
        return self._sleep(samples)

    def _observe_all(self, pairs):
        return [
            s
            for pair in pairs
            if (s := _capture(pair, self.spec.contract, self.bond_scope)) is not None
        ]

    def fit_time_shuffled_control(self, pairs, *, seed):
        """Fresh control. Only the association changes, after deduplication."""
        if type(seed) is not int or seed < 0:
            raise ValueError("invalid permutation seed")
        lens = type(self)(
            self.lens_id,
            self.spec,
            version=self.version,
            parent_version=self.parent_version,
            bond_scope=self.bond_scope,
        )
        return lens._sleep(lens._observe_all(pairs), shuffle_seed=seed)

    def _sleep(self, observed, shuffle_seed=None, request_digest=None):
        samples, weights = _independent(observed)
        manifest = digest(
            [
                [
                    s.artifact_id,
                    s.roots,
                    s.at,
                    s.source_digest,
                    s.view_digest,
                    sha256(s.earlier).hexdigest(),
                    sha256(s.later).hexdigest(),
                ]
                for s in samples
            ]
        )
        # DNS §8: a reproducibility bit requires an executed, matching replay
        # of the sealed ENCODED inputs, including permutation and codebooks.
        with threadpool_limits(limits=1, user_api="blas"):
            state = self._build(samples, weights, shuffle_seed, manifest)
            if state != self._build(samples, weights, shuffle_seed, manifest):
                raise ValueError("nonreproducible rebuild")
        state["receipt"]["replay_reproducible"] = True
        # Repeated projected requests can include unbound or shared-root
        # views. Their request identity is distinct from the admitted inputs.
        state["request_digest"] = request_digest
        self.state, self.fitted = state, True
        self._restore()
        self._pending.clear()
        return self

    def _build(self, samples, weights, shuffle_seed, manifest):
        spec = self.spec
        rng = np.random.default_rng(spec.seed)
        params, centers, entropies = [], {}, {}
        rank = out_rank = in_rank = input_rank = 0.0
        loss = None
        if shuffle_seed is not None and not samples:
            raise ValueError("nothing to shuffle")
        if samples:
            x = np.stack([s.earlier for s in samples])
            y = np.stack([s.later for s in samples])
            input_rank = min(_effective_rank(x), _effective_rank(y))
            if shuffle_seed is not None:
                y = _shuffle(x, y, weights, shuffle_seed)
            params, out, inward, loss = _train(x, y, weights, spec, rng)
            joint = _unit(out + inward)
            sizes = [k for k in spec.codebook_sizes if k <= len(joint)] or [spec.codebook_sizes[0]]
            for k in sizes:
                centroids, entropy = _spherical(joint, k, weights, rng)
                centers[str(k)] = _pack(centroids)
                entropies[str(k)] = entropy
            rank = _effective_rank(joint)
            out_rank, in_rank = _effective_rank(out), _effective_rank(inward)
        ratio, ok = _guard(spec, rank, out_rank, in_rank, entropies, input_rank)
        generation = 1
        if self.fitted:
            previous = self.receipt
            changed = (
                previous.input_manifest_digest != manifest or previous.shuffle_seed != shuffle_seed
            )
            generation = previous.generation + int(changed)
        receipt = RebuildReceipt(
            procedure_sha256=_PROCEDURE,
            input_manifest_digest=manifest,
            spec_sha256=self.spec_sha256,
            contract_version=spec.contract,
            contract_digest=contract_digest(spec.contract),
            generation=generation,
            seed=spec.seed,
            shuffle_seed=shuffle_seed,
            training_cutoff_utc=samples[-1].at if samples else "",
            effective_independent_evidence=int(weights.sum()),
            loss=loss,
            input_effective_rank=input_rank,
            svd_effective_rank=rank,
            outward_rank=out_rank,
            inward_rank=in_rank,
            effective_rank_ratio=ratio,
            codebook_entropy=entropies,
            collapse_guard_ok=bool(ok),
            replay_reproducible=False,
        )
        return dict(
            receipt=asdict(receipt),
            parameters=list(map(_pack, params)),
            centers=centers,
        )

    def _restore(self):
        self._cache.clear()
        receipt = self.receipt
        ratio, ok = _guard(
            self.spec,
            receipt.svd_effective_rank,
            receipt.outward_rank,
            receipt.inward_rank,
            receipt.codebook_entropy,
            receipt.input_effective_rank,
        )
        if (
            receipt.spec_sha256 != self.spec_sha256
            or receipt.procedure_sha256 != _PROCEDURE
            or receipt.contract_digest != contract_digest(self.spec.contract)
            or receipt.contract_version != self.spec.contract
            or receipt.seed != self.spec.seed
            or receipt.replay_reproducible is not True
            or receipt.effective_rank_ratio != ratio
            or receipt.collapse_guard_ok is not ok
            or receipt.codebook_entropy.keys() != self.state["centers"].keys()
        ):
            raise ValueError("rebuild contract mismatch")
        r = self.spec.rank_cap
        shapes = ((D, r), (r, D)) * 2 if receipt.effective_independent_evidence else ()
        self._params = [
            _unpack(p, shape) for p, shape in zip(self.state["parameters"], shapes, strict=True)
        ]
        for i in range(0, len(self._params), 2):
            self._params[i] = self._params[i].T.copy()
            self._params[i].flags.writeable = False
        self._centers = {
            int(k): _unpack(matrix, (int(k), D)) for k, matrix in self.state["centers"].items()
        }

    @classmethod
    def load_state(cls, path):
        lens = super().load_state(path)
        if lens.fitted:
            lens._restore()
        return lens

    def concept_ids(self, pair: Transition):
        """Structural codes for a window, never independent person profiles."""
        if not self.fitted or self.collapse_detected:
            return []
        sample = _capture(pair, self.spec.contract, self.bond_scope)
        if sample is None:
            return []
        joint = _unit(
            _project(sample.earlier, *self._params[:2], self.spec.alpha)
            + _project(sample.later, *self._params[2:], self.spec.alpha)
        )
        return [
            f"concept:gen{self.receipt.generation}:k{k}:c{np.einsum('ij,j->i', centers, joint).argmax()}"
            for k, centers in sorted(self._centers.items())
        ]

    def _outward(self, record):
        if not _trusted_view(record, self.bond_scope):
            return None
        features = _situation(record, "text")
        # Only plain, already projected Phase 1 text can use the fast path.
        # For structured input key the cache on the post-firewall vector.
        vector = None
        if len(features) == 1:
            key = sha256(features["cue_tokens"].encode()).digest()
        else:
            vector = encode_situation(
                features, contract=self.spec.contract, bond_scope=self.bond_scope
            )
            key = sha256(vector).digest()
        if key not in self._cache:
            if vector is None:
                vector = encode_situation(
                    features, contract=self.spec.contract, bond_scope=self.bond_scope
                )
            if not vector.any():
                return None
            if len(self._cache) >= 512:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = _project(vector, *self._params[:2], self.spec.alpha)
        return self._cache[key]

    def rank(self, context, records):
        """Score only earlier records. Never read a label or invent a source."""
        records = list(records)
        if set(context) - _CUES != _CONTEXT or any(set(r) - _CUES != _RECORD for r in records):
            raise ValueError("unexpected view fields")
        view = _view(context, _CONTEXT)
        ids = _check(view, [_view(r, _RECORD) for r in records])
        if not self.fitted or self.collapse_detected:
            return []
        if view["query_time_utc"] <= self.receipt.training_cutoff_utc:
            raise ValueError("query precedes the end of training")
        if not _trusted_view(context, self.bond_scope):
            return []
        query = encode_situation(
            _situation(context, "cue"), contract=self.spec.contract, bond_scope=self.bond_scope
        )
        if not query.any():
            return []
        inward = _project(query, *self._params[2:], self.spec.alpha)
        scores = []
        for row in records:
            outward = self._outward(row)
            if outward is not None:
                scores.append((-float(outward @ inward), row["source_id"]))
        ranked = [source_id for _, source_id in sorted(scores)[: self.spec.limit]]
        return validate_output(ids, ranked)
