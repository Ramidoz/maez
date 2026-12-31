"""Offline, shadow-only PSR over reset-delimited ActionEngine trajectories.

Littman, Sutton & Singh (2001), Predictive Representations of State.
Developmental nervous system, 2026-09-10 rev 2.1 §§1, 3, 5, 6, 8.

The archive owner supplies authenticated receipts in causal order, explicit
sensor/join/taint facts and bins from one fixed encoder. An execution receipt
alone lacks that provenance. These checks cannot authenticate an archive.
The solver assumes deterministic action dynamics from a common reset. A
history rolls T by actions only, even when measured readouts are noisy.
There is no executor, live store, reward function or default goal here.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import InitVar, dataclass, field, replace
from hashlib import sha256
from io import BytesIO
import json
from random import Random
import re
from typing import ClassVar

import numpy as np

from core.learning.recognition import paired_bootstrap_ci
from core.plastic.placenta_core import PlacentaMind

_SYMBOL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}")
_ROOT = re.compile(r"[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SOURCES = ("ordinary_life", "test")
# execution_identity.build_execution_receipt plus the offline admission fields.
# Corroboration may describe an existing witness but never creates another
# transition or supplies a missing field (WITNESSED_CONSEQUENCE_V1).
_FIELDS = frozenset(
    """
    schema_version execution_root_id turn_root_id provenance_class action tier
    execution_fingerprint authority_decision execution_started execution_completed
    result_status failure_phase failure_reason started_at ended_at duration_ms
    returncode output_sha256 output_chars stdout_sha256 stdout_chars stdout_excerpt
    stderr_sha256 stderr_chars stderr_excerpt state_transition corroboration
    origin join_class standing web_tainted outcome_code
""".split()
)


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _outcome(row):
    """Offline subset of transition_learner.classify_receipt_outcome (imports torch).

    File effects take precedence. A handler error can follow a real exit of 0.
    A sealed in-process timeout exception cannot be recovered from an archive.
    """
    completed = row.get("execution_completed")
    rc = row.get("returncode")
    if (
        row.get("authority_decision") != "permitted"
        or row.get("execution_started") is not True
        or type(completed) is not bool
        or row.get("result_status") != ("success" if completed else "runtime_error")
        or (rc is not None and type(rc) is not int)
    ):
        raise ValueError("expected a permitted terminal execution")

    st = row.get("state_transition")
    if st is not None:
        if (
            type(st) is not dict
            # Exact FileTransitionWitness.to_receipt_dict projection. Lease
            # metadata (including read operations) cannot be file evidence.
            or st.keys() != {"target_path", "pre_sha256", "post_sha256"}
            or type(st.get("target_path")) is not str
            or not st["target_path"].strip()
            or (st["pre_sha256"] is not None and not _matches(_SHA256, st["pre_sha256"]))
            or not _matches(_SHA256, st.get("post_sha256"))
        ):
            raise ValueError("invalid file witness")
        return (
            "WITNESSED_NO_CHANGE" if st["pre_sha256"] == st["post_sha256"] else "WITNESSED_CHANGE"
        )
    if rc is None:
        raise ValueError("no witnessed process exit or file effect")
    return "CHANNEL_SUCCESS" if rc == 0 else "CHANNEL_FAILURE"


@dataclass(frozen=True, slots=True)
class ActionTransitionRecord:
    """Project an enriched execution-receipt-v1 once. Discard raw text and paths.

    The four mandatory archive annotations are origin='sensor', join_class=
    'witnessed', standing='lived_witnessed' and web_tainted=False. The bins
    describe the same sensor transition. A four-tuple alone has no standing.
    """

    receipt: InitVar[dict]
    pre_state_bin: str
    post_state_bin: str
    encoder_contract_id: str
    action_symbol: str = field(init=False)
    outcome_code: str = field(init=False)
    execution_root_id: str = field(init=False)
    provenance_class: str = field(init=False)
    standing: ClassVar[str] = "lived_witnessed"

    def __post_init__(self, receipt):
        if not _matches(_SYMBOL, self.encoder_contract_id):
            raise ValueError("expected a discrete encoder contract ID")
        if (
            type(receipt) is not dict
            or not receipt.keys() <= _FIELDS
            or receipt.get("schema_version") != "execution-receipt-v1"
            or receipt.get("origin") != "sensor"
            or receipt.get("join_class") != "witnessed"
            or receipt.get("standing") != self.standing
            or receipt.get("web_tainted") is not False
            or (
                receipt.get("corroboration") is not None
                and type(receipt["corroboration"]) is not dict
            )
            or receipt.get("provenance_class") not in _SOURCES
            or not _matches(_ROOT, receipt.get("execution_root_id"))
            or not _matches(_SYMBOL, receipt.get("action"))
            or not _matches(_SYMBOL, self.pre_state_bin)
            or not _matches(_SYMBOL, self.post_state_bin)
        ):
            raise ValueError("expected a clean witnessed sensor transition with discrete bins")
        code = _outcome(receipt)
        if receipt.get("outcome_code", code) != code:
            raise ValueError("outcome contradicts witness")
        object.__setattr__(self, "action_symbol", receipt["action"])
        object.__setattr__(self, "outcome_code", code)
        object.__setattr__(self, "execution_root_id", receipt["execution_root_id"])
        object.__setattr__(self, "provenance_class", receipt["provenance_class"])

    def as_tuple(self) -> tuple[str, str, str, str]:
        return self.action_symbol, self.pre_state_bin, self.post_state_bin, self.outcome_code

    @property
    def observation(self) -> tuple[str, str]:
        return self.post_state_bin, self.outcome_code


def _json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _check_chain(records, initial_bin, source, encoder_contract_id, roots):
    before = initial_bin
    for r in records:
        if (
            type(r) is not ActionTransitionRecord
            or r.pre_state_bin != before
            or r.provenance_class != source
            or r.execution_root_id in roots
        ):
            raise ValueError("expected contiguous, single-source trajectories with unique roots")
        if r.encoder_contract_id != encoder_contract_id:
            raise ValueError("trajectory encoder contract mismatch")
        roots.add(r.execution_root_id)
        before = r.post_state_bin


def _fit(trajectories, labels):
    """Permuting labels here also permutes every prefix, preserving coverage."""
    ids = {symbol: i for i, symbol in enumerate(labels)}
    mind = PlacentaMind(len(ids))
    for episode in trajectories:
        prefix = []
        for record in episode:
            action = ids[record.action_symbol]
            mind.record_probe(prefix, action, _json(record.observation))
            prefix.append(action)
    stats = mind.consolidate()
    if min(stats["transition_ranks"]) < mind.state_dim:
        raise ValueError("insufficient successor fingerprints for measured operators")
    return mind


@dataclass(frozen=True, slots=True)
class ShadowPlan:
    actions: tuple[str, ...]
    predicted_probability: float
    live_control: bool = field(default=False, init=False)


def _expand(states, operators):
    """One row per (prefix, next action) in lexicographic path order."""
    return (states @ operators).swapaxes(0, 1).reshape(-1, operators.shape[-1])


@dataclass(frozen=True, slots=True)
class ActionPSRLookahead:
    """One frozen fit per reset condition, encoder and provenance class."""

    actions: tuple[str, ...]
    initial_bin: str
    provenance_class: str
    encoder_contract_id: str
    training_sha256: str
    _mind: PlacentaMind = field(repr=False)
    live_control: bool = field(default=False, init=False)

    @classmethod
    def fit(cls, trajectories: Iterable[Iterable[ActionTransitionRecord]]) -> ActionPSRLookahead:
        """Each episode starts at reset. No implicit joins across missing steps.

        The probes must cover the initial fingerprint and span each action's
        successor operator. Reject rank-deficient fits and identity fallbacks.
        """
        episodes = tuple(tuple(t) for t in trajectories)
        if not episodes or not all(episodes) or type(episodes[0][0]) is not ActionTransitionRecord:
            raise ValueError("nonempty witnessed trajectories required")
        first = episodes[0][0]
        roots = set()
        digest = sha256(_json((first.encoder_contract_id, first.provenance_class)).encode())
        for episode in episodes:
            _check_chain(
                episode,
                first.pre_state_bin,
                first.provenance_class,
                first.encoder_contract_id,
                roots,
            )
            digest.update(_json([(r.execution_root_id, r.as_tuple()) for r in episode]).encode())
        actions = tuple(sorted({r.action_symbol for t in episodes for r in t}))
        return cls(
            actions,
            first.pre_state_bin,
            first.provenance_class,
            first.encoder_contract_id,
            digest.hexdigest(),
            _fit(episodes, actions),
        )

    def _prefix(self, history):
        records = tuple(history)
        _check_chain(
            records, self.initial_bin, self.provenance_class, self.encoder_contract_id, set()
        )
        return tuple(self.actions.index(r.action_symbol) for r in records)

    def recommend_shadow_plan(
        self,
        goal_observation: tuple[str, str],
        horizon: int,
        *,
        history: Iterable[ActionTransitionRecord] = (),
        max_candidates: int = 100_000,
        max_horizon: int | None = None,
    ) -> ShadowPlan:
        """Maximize terminal (post bin, outcome) probability within the supplied budget.

        Keep the shortest numerically tied plan. This is a marginal at a
        chosen endpoint, not a sum of correlated chances of earlier hits.
        """
        if (
            type(horizon) is not int
            or horizon < 1
            or (max_horizon is not None and (type(max_horizon) is not int or horizon > max_horizon))
        ):
            raise ValueError("invalid shadow horizon")
        mind = self._mind
        # Bound all prefixes, including the linear one-action case. Avoid
        # constructing an unbounded power before rejecting a huge horizon.
        if type(max_candidates) is not int or max_candidates < horizon:
            raise ValueError("lookahead exceeds candidate limit")
        remaining, width = max_candidates, 1
        for _ in range(horizon):
            width *= mind.n_actions
            remaining -= width
            if remaining < 0:
                raise ValueError("lookahead exceeds candidate limit")
        target = _json(goal_observation)
        if target not in mind._outcomes:
            raise ValueError("goal observation outside measured alphabet")
        column = mind._outcomes.index(target)
        states = mind._roll(self._prefix(history))[None, :]
        # plan_lookahead optimizes a *sequence* of specified observations.
        # Here all prerequisite outcomes are unconstrained. Expand each T
        # prefix once and batch the core's _distribution over all W readouts.
        best = None
        for depth in range(1, horizon + 1):
            weights = np.maximum(_expand(states, mind.W), 0.0)
            totals = weights.sum(axis=1)
            if not np.isfinite(totals).all():
                raise FloatingPointError("non-finite predictive state")
            scores = np.full(len(totals), 1 / weights.shape[1])
            np.divide(weights[:, column], totals, out=scores, where=totals > 0)
            index = scores.argmax()
            p = float(scores[index])
            if best is None or p > best.predicted_probability + 1e-12:
                # Decode the lexicographic index without a NumPy dimension cap.
                path = []
                for _ in range(depth):
                    index, action = divmod(index, mind.n_actions)
                    path.append(self.actions[action])
                best = ShadowPlan(tuple(reversed(path)), p)
            if depth == horizon or p >= 1 - 1e-12:
                break
            states = _expand(states, mind.T)
        return best

    def save_state(self) -> bytes:
        """Self-contained bytes, with no implicit filesystem or live store access."""
        header = _json(
            dict(
                schema="action-psr-v1",
                live_control=False,
                actions=self.actions,
                initial_bin=self.initial_bin,
                provenance_class=self.provenance_class,
                encoder_contract_id=self.encoder_contract_id,
                training_sha256=self.training_sha256,
            )
        ).encode()
        # Use the core's exact snapshot format in memory. Never pickle or refit.
        stream = BytesIO()
        np.savez(stream, **self._mind._snapshot())
        payload = header + b"\n" + stream.getvalue()
        return sha256(payload).hexdigest().encode() + b"\n" + payload

    def state_digest(self) -> str:
        return self.save_state()[:64].decode()

    @classmethod
    def load_state(
        cls, blob: bytes, *, encoder_contract_id: str | None = None
    ) -> ActionPSRLookahead:
        """Check accidental corruption. A hash cannot establish source authenticity."""
        checksum, _, payload = blob.partition(b"\n")
        if checksum != sha256(payload).hexdigest().encode():
            raise ValueError("state digest mismatch")
        header, archive = payload.split(b"\n", 1)
        meta = json.loads(header)
        if meta.get("schema") != "action-psr-v1" or meta.get("live_control") is not False:
            raise ValueError("expected a shadow checkpoint")
        encoder = meta.get("encoder_contract_id")
        if not _matches(_SYMBOL, encoder) or (
            encoder_contract_id is not None and encoder != encoder_contract_id
        ):
            raise ValueError("missing or mismatched encoder contract")
        mind = PlacentaMind.load(BytesIO(archive))
        actions = tuple(meta["actions"])
        if (
            not mind.state_dim
            or len(actions) != mind.n_actions
            or not all(_matches(_SYMBOL, a) for a in actions)
            or sorted(set(actions)) != list(actions)
            or not _matches(_SYMBOL, meta["initial_bin"])
            or meta["provenance_class"] not in _SOURCES
            or not _matches(_SHA256, meta["training_sha256"])
        ):
            raise ValueError("invalid model or alphabet")
        return cls(
            actions,
            meta["initial_bin"],
            meta["provenance_class"],
            encoder,
            meta["training_sha256"],
            mind,
        )


@dataclass(frozen=True, slots=True)
class ShadowTrial:
    """The offline referee supplies first-hit prefixes, never an execution callback."""

    history: tuple[ActionTransitionRecord, ...]
    goal_observation: tuple[str, str]
    horizon: int
    successful_prefixes: frozenset[tuple[str, ...]]

    def hit(self, actions):
        return int(any(actions[:i] in self.successful_prefixes for i in range(1, len(actions) + 1)))


def _myopic(model, trial):
    # Equal evidence and action budget. The core re-chooses greedily after each
    # step. This isolates H=1 without loading TransitionLearner's neural head.
    n = trial.horizon
    result = model._mind.plan_lookahead(
        model._prefix(trial.history), [_json(trial.goal_observation)] * n, [()] * n, horizon=1
    )
    return tuple(model.actions[i] for i in result["actions"])


def evaluate_shadow_benchmark(
    worlds,
    *,
    horizons: tuple[int, ...] = (2, 3),
    n_shuffles: int = 19,
    seed: int = 20260910,
    resamples: int = 10_000,
) -> dict:
    """Paired TEST_ONLY protocol. Each (training, trials) world has equal weight.

    Shuffle the training action vocabulary independently per world and control.
    This preserves every trajectory's structure, coverage and rank. Leave the
    test vocabulary fixed. Include chance identity draws. Pool horizons before
    ranking and bootstrap whole paired worlds, never steps within a world.
    """
    if (
        not horizons
        or any(type(h) is not int or h < 1 for h in horizons)
        or len(set(horizons)) != len(horizons)
        or type(seed) is not int
        or any(type(n) is not int or n < 1 for n in (n_shuffles, resamples))
    ):
        raise ValueError("invalid shadow benchmark settings")
    uniform = Random(f"uniform:{seed}")
    shuffles = [Random(f"shuffle:{seed}:{i}") for i in range(n_shuffles)]
    placebos = [0] * len(shuffles)
    by_horizon = {h: dict(trials=0, lookahead=0, myopic=0, uniform=0) for h in horizons}
    diffs = []
    seen_roots = set()
    size = None
    for training, trials in worlds:
        episodes = tuple(tuple(t) for t in training)
        trials = tuple(trials)
        if not trials or (size is not None and len(trials) != size):
            raise ValueError("expected equal nonempty trial blocks")
        size = len(trials)
        roots = {r.execution_root_id for episode in episodes for r in episode}
        longest = max(map(len, episodes), default=0)
        for trial in trials:
            if (
                type(trial.horizon) is not int
                or trial.horizon not in by_horizon
                or len(trial.history) <= longest
                or any(r.execution_root_id in roots for r in trial.history)
            ):
                raise ValueError("expected disjoint held-out starts beyond training length")
            roots.update(r.execution_root_id for r in trial.history)
        if not seen_roots.isdisjoint(roots):
            raise ValueError("execution roots reused across bootstrap worlds")
        seen_roots.update(roots)
        model = ActionPSRLookahead.fit(episodes)
        if model.provenance_class != "test":
            raise ValueError("benchmark requires test fixtures")

        lift = 0
        for t in trials:
            plan = model.recommend_shadow_plan(t.goal_observation, t.horizon, history=t.history)
            greedy = _myopic(model, t)
            random_plan = tuple(uniform.choice(model.actions) for _ in range(t.horizon))
            candidate, baseline = t.hit(plan.actions), t.hit(greedy)
            lift += candidate - baseline
            block = by_horizon[t.horizon]
            block["trials"] += 1
            block["lookahead"] += candidate
            block["myopic"] += baseline
            block["uniform"] += t.hit(random_plan)
        diffs.append(lift / size)

        for i, rng in enumerate(shuffles):
            labels = rng.sample(model.actions, len(model.actions))
            control = replace(model, _mind=_fit(episodes, labels))
            for t in trials:
                plan = control.recommend_shadow_plan(
                    t.goal_observation, t.horizon, history=t.history
                )
                placebos[i] += t.hit(plan.actions)
    if not diffs:
        raise ValueError("no benchmark worlds")

    def total(key):
        return sum(block[key] for block in by_horizon.values())

    hits = total("lookahead")
    return dict(
        live_control=False,
        n_worlds=len(diffs),
        n_trials=total("trials"),
        lookahead_hits=hits,
        myopic_hits=total("myopic"),
        uniform_hits=total("uniform"),
        by_horizon=by_horizon,
        placebo_hits=tuple(placebos),
        p_value=(1 + sum(other >= hits for other in placebos)) / (n_shuffles + 1),
        lift=(hits - total("myopic")) / total("trials"),
        ci95=paired_bootstrap_ci(diffs, seed=seed, resamples=resamples),
    )
