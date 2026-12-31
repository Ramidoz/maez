"""One detached, serial observation interval. No executor or live store.

The host supplies authenticated execution-receipt-v1 rows and continuous UTC
coverage. Ingest the training streams, fit(start_s=..., end_s=...) once, then
ingest held-out events and query. The PSR needs externally witnessed bins and
explicit reset markers. A plain receipt supplies no such evidence. A clock
join always remains a shadow hypothesis (Sept 10 DNS Ruling 2, §G Attack #11).

The host owns authentication, BOOTTIME alignment and the association of an
original sealed process return with its receipt. SHA-256 detects checkpoint
damage, not substitution by another author. No secrets are checkpointed.
"""

from __future__ import annotations

from base64 import b64decode, b64encode
from copy import copy
from dataclasses import asdict, dataclass, field, replace
from functools import wraps
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from time import time_ns

from core.plastic.action_psr_lookahead import (
    ActionPSRLookahead,
    ActionTransitionRecord,
    ShadowPlan,
)
from core.plastic.causal_credit_graph import (
    ActionSpan,
    Attribution,
    CausalCreditGraph,
    EffectObservation,
    JoinRuleContract,
)
from core.transitions.schema import RECEIPT_KEYS, RECEIPT_SCHEMA

_NS = 1_000_000_000
_SCHEMA = "causal-psr-shadow.v1"
_BINS = {"pre_state_bin", "post_state_bin", "encoder_contract_id", "reset"}
_ANNOTATIONS = {"origin", "standing", "join_class", "web_tainted", "outcome_code"}
_FIELDS = RECEIPT_KEYS | _BINS | _ANNOTATIONS | {"process_timed_out"}
_KEEP = (
    _BINS
    | _ANNOTATIONS
    | {
        "schema_version",
        "execution_root_id",
        "execution_fingerprint",
        "action",
        "provenance_class",
        "started_at",
        "ended_at",
        "execution_started",
        "execution_completed",
        "authority_decision",
        "result_status",
        "returncode",
        "process_timed_out",
    }
)


def _opt_in(method):
    @wraps(method)
    def gated(*args, **kwargs):
        if os.environ.get("MAEZ_CAUSAL_PSR_SHADOW") == "1":
            return method(*args, **kwargs)
        return None

    return gated


def _utc(seconds):
    # reconsolidation_graph fingerprints its source on import. Keep it off the OFF path.
    from core.memory.reconsolidation_graph import utc_nanoseconds

    return utc_nanoseconds(seconds)


def _symbol(value):
    if type(value) is not str or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.:-]{0,127}", value):
        raise ValueError("expected a discrete symbol")
    return value


def _root(value):
    if type(value) is not str or not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("expected an execution root")
    return value


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


@dataclass(frozen=True, slots=True)
class _Shadow:
    live_control: bool = field(default=False, init=False)
    live_influence: bool = field(default=False, init=False)


@dataclass(frozen=True, slots=True)
class Receipt(_Shadow):
    execution_root_id: str
    action: str
    started_at_ns: int
    ended_at_ns: int
    outcome_class: int | str
    transition: ActionTransitionRecord | None


@dataclass(frozen=True, slots=True)
class Impulse(_Shadow):
    label: str
    timestamp_ns: int
    delta: float | None


@dataclass(frozen=True, slots=True)
class ShadowAttribution(Attribution):
    impulse_label: str
    timestamp_ns: int
    standing: str = field(default="shadow_hypothesis", init=False)
    live_control: bool = field(default=False, init=False)
    live_influence: bool = field(default=False, init=False)


@dataclass(frozen=True, slots=True)
class RankedPlan(ShadowPlan):
    live_influence: bool = field(default=False, init=False)


@dataclass(frozen=True, slots=True)
class ShadowRanking(_Shadow):
    ranking: tuple[RankedPlan, ...]
    warnings: tuple[ShadowAttribution, ...]
    join_rule_version: str
    graph_digest: str
    training_sha256: str
    standing: str = field(default="shadow_hypothesis", init=False)


@dataclass(frozen=True, slots=True)
class Forecast(_Shadow):
    root_id: str
    action: str
    shadow: float
    recorded_at_ns: int
    receipt_sha256: str


@dataclass(frozen=True, slots=True)
class Score(_Shadow):
    root_id: str
    truth: int
    state: str
    receipt_sha256: str


def _outcome(row):
    started, completed = row.get("execution_started"), row.get("execution_completed")
    decision, status = row.get("authority_decision"), row.get("result_status")
    rc, timeout = row.get("returncode"), row.get("process_timed_out", False)
    if (
        any(type(flag) is not bool for flag in (started, completed, timeout))
        or (rc is not None and type(rc) is not int)
        or (timeout and (rc is not None or completed))
    ):
        raise ValueError("invalid process channel")
    if not completed and rc is None and not timeout:
        if decision == "refused" and status == "authority_refused":
            return "refused"
        if not started and decision in ("permitted", "unknown") and status == "input_error":
            return "unexecuted"
    if (
        decision != "permitted"
        or not started
        or status != ("success" if completed else "runtime_error")
    ):
        raise ValueError("inconsistent execution receipt")
    # The writer omits the in-process timeout bit. Prose and exit 124 cannot supply it.
    return rc if rc is not None else ("timeout" if timeout else "unknown")


def _project(row, *, replay=False):
    if (
        type(row) is not dict
        or not row.keys() <= _FIELDS
        or (not replay and not RECEIPT_KEYS <= row.keys())
        or row.get("schema_version") != RECEIPT_SCHEMA
        or "returncode" not in row
        or row.get("provenance_class") not in ("ordinary_life", "test")
        or type(row.get("execution_fingerprint")) is not str
        or not re.fullmatch("[0-9a-f]{32}", row["execution_fingerprint"])
    ):
        raise ValueError("expected clean execution-receipt-v1")
    root = _root(row.get("execution_root_id"))
    action = _symbol(row.get("action"))
    start, end = _utc(row.get("started_at")), _utc(row.get("ended_at"))
    if start > end:
        raise ValueError("reversed receipt")
    outcome = _outcome(row)
    safe = {key: row[key] for key in row.keys() & _KEEP}
    transition = None
    if row.keys() & (_BINS | _ANNOTATIONS):
        if not _BINS <= row.keys() or type(row["reset"]) is not bool or outcome == "timeout":
            raise ValueError("missing or unsupported transition evidence")
        evidence = {k: v for k, v in row.items() if k not in _BINS and k != "process_timed_out"}
        transition = ActionTransitionRecord(
            evidence, row["pre_state_bin"], row["post_state_bin"], row["encoder_contract_id"]
        )
        # Retain the minimal re-admissible file projection without paths or excerpts.
        if (st := row.get("state_transition")) is not None:
            target = st["target_path"]
            if not replay:
                target = sha256(target.encode()).hexdigest()
            if not re.fullmatch("[0-9a-f]{64}", target):
                raise ValueError("invalid redacted target")
            safe["state_transition"] = dict(st, target_path=target)
    return Receipt(root, action, start, end, outcome, transition), safe


class CausalPSRShadowObserver:
    """One source partition and encoder. All host calls must be serialized.

    For PSR steps, add origin, join_class, standing, web_tainted as required by
    ActionTransitionRecord, plus pre_state_bin, post_state_bin, encoder_contract_id
    and reset (True on each new trajectory). A missing step breaks the chain.
    Host-confirmed timeouts may carry process_timed_out. No archive row scores
    an exit. Preregister the chosen organ version before calling forecast().
    """

    def __init__(
        self,
        *,
        contract=None,
        verify_cue=None,
        innovation_key=None,
        boot_id=None,
        boot_utc_s=None,
        registry=None,
        organ=_SCHEMA,
        live_control=False,
        live_influence=False,
    ):
        if live_control is not False or live_influence is not False:
            raise PermissionError("shadow only")
        if registry is not None:
            from core.plastic.earned_autonomy import EarnedAutonomyRegistry

            if type(registry) is not EarnedAutonomyRegistry:
                raise ValueError("expected an isolated registry")
        if contract is not None and type(contract) is not JoinRuleContract:
            raise ValueError("expected a join rule")
        self._contract = contract or JoinRuleContract(n_shifts=9999)
        self._registry, self._organ = registry, _symbol(organ)
        self._pending = None
        self._verify_cue, self._key = verify_cue, innovation_key
        self._boot_id, self._boot_utc_s = boot_id, boot_utc_s
        self._seq = 0
        self._source = None
        self._roots = {}
        self._last_end_ns = 0
        self._rows = []
        self._receipts = {}
        self._impulses = {}
        self._episodes = []
        self._start_ns = self._cut_ns = None
        self._graph = self._psr = None

    @property
    def live_control(self):
        return False

    @property
    def live_influence(self):
        return False

    @property
    def graph(self):
        return self._graph

    @property
    def psr(self):
        return self._psr

    def activate(self, *args, **kwargs):
        raise PermissionError("no live activation in shadow")

    activate_live = enable_live_control = enable_live_influence = activate

    @_opt_in
    def ingest_receipt(self, receipt_dict) -> Receipt | None:
        return self._append(receipt_dict)

    def _append(self, row, *, replay=False):
        event, safe = _project(row, replay=replay)
        root, step = event.execution_root_id, event.transition
        if self._source and self._source != safe["provenance_class"]:
            raise ValueError("mixed provenance")
        mark = sha256(_json(safe)).hexdigest()
        if root in self._roots:
            if self._roots[root] != mark:
                raise ValueError("conflicting execution root")
            return None
        if self.graph and event.started_at_ns < self._cut_ns:
            raise ValueError("receipt precedes frozen cutoff")
        if step is not None:
            if event.started_at_ns < self._last_end_ns:
                raise ValueError("PSR steps must be chronological and nonoverlapping")
            first = self._episodes[0][0] if self._episodes else step
            initial = self.psr.initial_bin if self.psr else first.pre_state_bin
            encoder = self.psr.encoder_contract_id if self.psr else first.encoder_contract_id
            if step.encoder_contract_id != encoder:
                raise ValueError("mixed encoders")
            if safe["reset"]:
                if step.pre_state_bin != initial:
                    raise ValueError("different reset condition")
                self._episodes.append([])
            else:
                previous = next(reversed(self._receipts.values()), None)
                if (
                    not self._episodes
                    or previous.transition is None
                    or previous.transition.post_state_bin != step.pre_state_bin
                ):
                    raise ValueError("missing or discontinuous PSR step")
            self._episodes[-1].append(step)
        self._source = safe["provenance_class"]
        self._last_end_ns = max(self._last_end_ns, event.ended_at_ns)
        self._roots[root] = mark
        self._rows.append(safe)
        self._receipts[root] = event
        return event

    @_opt_in
    def ingest_impulse(self, cue, *, signature=None) -> Impulse | None:
        """Verify a detached Jetson signature or a host-authenticated structured cue.

        verify_cue must independently authenticate the exact structured record.
        No payload boolean, state digest or limb-local timestamp grants admission.
        """
        if type(cue) is not dict or cue.get("provenance") != "SENSED":
            raise ValueError("expected SENSED cue")
        cue = cue.copy()
        seq = self._seq
        if "schema_version" in cue:
            from devices.jetson_physiology.jetson_physiology.innovation_filter import (
                verify_innovation,
            )

            if (
                self._boot_id is None
                or self._boot_utc_s is None
                or not verify_innovation(
                    cue, signature, self._key, expected_boot_id=self._boot_id, last_seq=seq
                )
            ):
                raise ValueError("invalid or replayed innovation")
            seq = cue["seq"]
            at = _utc(self._boot_utc_s) + _utc(cue["ts_boottime"])
            event = Impulse(cue["event_kind"], at, cue["joint_innovation"])
        else:
            if (
                not cue.keys() <= {"provenance", "label", "timestamp_s", "delta", "web_tainted"}
                or cue.get("web_tainted") is not False
            ):
                raise ValueError("tainted or malformed cue")
            event = Impulse(
                _symbol(cue.get("label")), _utc(cue.get("timestamp_s")), cue.get("delta")
            )
            if self._verify_cue is None or self._verify_cue(cue) is not True:
                raise ValueError("unauthenticated cue")
        result = self._add_impulse(event)
        self._seq = seq
        return result

    def _add_impulse(self, event):
        if type(event.timestamp_ns) is not int or event.timestamp_ns < 0:
            raise ValueError("invalid sensor clock")
        EffectObservation(_symbol(event.label), 0, event.delta)
        key = event.label, event.timestamp_ns
        if key in self._impulses:
            if event != self._impulses[key]:
                raise ValueError("conflicting impulse")
            return None
        if self.graph and event.timestamp_ns < self._cut_ns:
            raise ValueError("impulse precedes frozen cutoff")
        self._impulses[key] = event
        return event

    def _spans(self, origin, since):
        for r in self._receipts.values():
            if r.started_at_ns >= since and r.outcome_class not in ("refused", "unexecuted"):
                yield ActionSpan(
                    r.action,
                    (r.started_at_ns - origin) / _NS,
                    (r.ended_at_ns - origin) / _NS,
                    r.execution_root_id,
                )

    @staticmethod
    def _effect(event, origin):
        return EffectObservation(event.label, (event.timestamp_ns - origin) / _NS, event.delta)

    @_opt_in
    def fit(self, *, start_s, end_s):
        """Freeze one declared continuous interval. Subsequent evidence is held out."""
        start, end = _utc(start_s), _utc(end_s)
        if (
            self.graph
            or start >= end
            or any(
                not start <= r.started_at_ns < end or r.ended_at_ns > end
                for r in self._receipts.values()
            )
            or any(not start <= pulse.timestamp_ns < end for pulse in self._impulses.values())
        ):
            raise ValueError("expected one continuous training interval")
        graph = CausalCreditGraph.fit(
            self._spans(start, start),
            (self._effect(p, start) for p in self._impulses.values()),
            start_s=0,
            end_s=(end - start) / _NS,
            contract=self._contract,
        )
        self._psr = ActionPSRLookahead.fit(self._episodes) if self._episodes else None
        self._graph = graph
        self._start_ns, self._cut_ns = start, end
        self._last_end_ns = end
        self._rows.clear()
        self._receipts.clear()
        self._impulses.clear()
        self._episodes.clear()

    @_opt_in
    def attribute_impulse(
        self, impulse_label, timestamp_s=None, *, timestamp_ns=None
    ) -> ShadowAttribution:
        """Use the exact returned timestamp_ns when a boot offset exceeds float resolution."""
        if timestamp_ns is None:
            timestamp_ns = _utc(timestamp_s)
        elif timestamp_s is not None or type(timestamp_ns) is not int:
            raise ValueError("supply one UTC timestamp")
        return self._attribute(_symbol(impulse_label), timestamp_ns)

    def _attribute(self, label, at):
        pulse = self._impulses.get((label, at))
        if not self.graph or not pulse or at < self._cut_ns:
            raise ValueError("expected a held-out sensed impulse")
        origin = self._start_ns
        since = max(self._cut_ns, at - 2 * self._contract.lag_bins[-1][1] * _NS)
        result = self.graph.attribute_effect(
            self._effect(pulse, origin),
            self._spans(origin, since),
            recent_effects=(
                self._effect(p, origin)
                for p in self._impulses.values()
                if since <= p.timestamp_ns < at
            ),
        )
        return ShadowAttribution(
            result.candidates,
            result.join_rule_version,
            result.graph_digest,
            result.lower_bound,
            result.upper_bound,
            label,
            at,
        )

    def _prefix(self):
        if self.psr is None:
            raise ValueError("no fitted witnessed trajectories")
        if self._episodes and next(reversed(self._receipts.values())).transition is None:
            raise ValueError("broken history requires a new reset")
        history = self._episodes[-1] if self._episodes else ()
        return self.psr._prefix(history)

    @_opt_in
    def shadow_plan(self, candidate_actions, *, horizon=2, goal=None) -> ShadowRanking:
        """Best terminal readout per first action. Restrict every step to the supplied set.

        Use the current witnessed prefix, or the model's reset condition when no
        held-out trajectory is supplied. Warnings describe observed impulses only.
        """
        prefix = self._prefix()
        if (
            type(horizon) is not int
            or not 1 <= horizon <= 100_000
            or type(goal) is not tuple
            or len(goal) != 2
            or isinstance(candidate_actions, str)
        ):
            raise ValueError("expected a bounded horizon and (post bin, outcome) goal")
        actions = tuple(sorted({_symbol(a) for a in candidate_actions}))
        if not actions or not set(actions) <= set(self.psr.actions):
            raise ValueError("expected measured candidate actions")
        remaining, width = 100_000, 1
        for _ in range(horizon):
            width *= len(actions)
            remaining -= width
            if remaining < 0:
                raise ValueError("lookahead exceeds candidate limit")

        # The native solver returns one winner over its complete alphabet. Give
        # it a private view of just the requested operators, rooted *after*
        # each first action. No fictitious transition is added to history.
        ids = [self.psr.actions.index(a) for a in actions]
        mind = self.psr._mind
        view = copy(mind)
        view.n_actions, view.W, view.T = len(ids), mind.W[ids], mind.T[ids]
        suffix = replace(self.psr, actions=actions, _mind=view)
        target = _json(goal).decode()
        ranking = []
        for action, index in zip(actions, ids, strict=True):
            distribution = mind.predict_outcome(prefix, index)
            if target not in distribution:
                raise ValueError("unmeasured goal")
            best = RankedPlan((action,), distribution[target])
            if horizon > 1:
                view.z_0 = mind._roll((*prefix, index))
                tail = suffix.recommend_shadow_plan(goal, horizon - 1)
                if tail.predicted_probability > best.predicted_probability + 1e-12:
                    best = RankedPlan((action, *tail.actions), tail.predicted_probability)
            ranking.append(best)
        ranking.sort(key=lambda p: (-p.predicted_probability, len(p.actions), p.actions))
        recent = (self._attribute(label, at) for label, at in self._impulses if at >= self._cut_ns)
        warnings = tuple(w for w in recent if any(c.path[0] in actions for c in w.candidates))
        return ShadowRanking(
            tuple(ranking),
            warnings,
            self.graph.join_rule_version,
            self.graph.graph_digest,
            self.psr.training_sha256,
        )

    @_opt_in
    def forecast(self, execution_root_id, *, action, incumbent) -> Forecast:
        """Commit the PSR's one-step probability of exit zero across all post bins."""
        root = _root(execution_root_id)
        prefix = self._prefix()
        if self._registry is None or self._pending or root in self._roots:
            raise ValueError("expected an isolated registry and one new prospective root")
        latest = max(
            self._last_end_ns, max((p.timestamp_ns for p in self._impulses.values()), default=0)
        )
        if latest >= time_ns():
            raise ValueError("future evidence")
        distribution = self.psr._mind.predict_outcome(
            prefix, self.psr.actions.index(_symbol(action))
        )
        # A file effect or multi-step plan probability is not a process forecast.
        exits = [(json.loads(key)[1], p) for key, p in distribution.items()]
        mass = math.fsum(p for code, p in exits if code in ("CHANNEL_SUCCESS", "CHANNEL_FAILURE"))
        if mass < 1 - 1e-12:
            raise ValueError("expected a process exit distribution")
        probability = math.fsum(p for code, p in exits if code == "CHANNEL_SUCCESS") / mass
        event = self._registry.forecast(self._organ, root, incumbent=incumbent, shadow=probability)
        if event["kind"] != "forecast":
            raise ValueError("registry refused forecast")
        if event["recorded_at_ns"] <= latest:
            self._registry.record_violation(self._organ, "provenance")
            raise ValueError("forecast clock reversed")
        self._pending = Forecast(
            root, action, probability, event["recorded_at_ns"], event["receipt_sha256"]
        )
        return self._pending

    @_opt_in
    def observe(self, outcome) -> Score:
        """The archived receipt corroborates the later original sealed exit."""
        from core.memory.reconsolidation_graph import ProcessOutcome

        pending = self._pending
        if pending is None:
            raise ValueError("no pending forecast")
        receipt = self._receipts.get(pending.root_id)
        if (
            type(outcome) is not ProcessOutcome
            or outcome.execution_root_id != pending.root_id
            or receipt is None
            or pending.action != receipt.action
            or not pending.recorded_at_ns < receipt.started_at_ns < receipt.ended_at_ns
            or not receipt.ended_at_ns == outcome.observed_at <= time_ns()
            or type(outcome.outcome_class) is not int
            or outcome.outcome_class != receipt.outcome_class
        ):
            self._registry.record_violation(self._organ, "provenance")
            self._pending = None
            raise ValueError("expected matching, strictly prospective sealed exit")
        event = self._registry.observe(self._organ, outcome)
        self._pending = None
        if event.get("reason") == "provenance":
            raise ValueError("registry refused exit")
        return Score(pending.root_id, outcome.value, event["state"], event["receipt_sha256"])

    def _payload(self):
        def snapshot(model):
            return b64encode(model.save_state()).decode("ascii") if model is not None else None

        return _json(
            dict(
                schema=_SCHEMA,
                live_control=False,
                live_influence=False,
                contract=asdict(self._contract),
                graph=snapshot(self.graph),
                psr=snapshot(self.psr),
                start_ns=self._start_ns,
                cut_ns=self._cut_ns,
                source=self._source,
                training_roots={k: v for k, v in self._roots.items() if k not in self._receipts},
                receipts=self._rows,
                impulses=[(p.label, p.timestamp_ns, p.delta) for p in self._impulses.values()],
                boot_id=self._boot_id,
                boot_utc_s=self._boot_utc_s,
                seq=self._seq,
                organ=self._organ,
                pending=asdict(self._pending) if self._pending else None,
            )
        )

    @staticmethod
    def _path(path):
        from core.actions.execution_identity import RECEIPTS_ENV
        from core.infra import paths
        from core.plastic.memory_experiment_reader import _isolated_path

        target = _isolated_path(path)
        # Also compare physical paths. A configured data root can itself be a
        # symlink and POSIX abspath preserves a double leading slash.
        real = target.resolve()
        roots = {
            paths.home(),
            paths.data_dir(),
            Path(paths._LEGACY_DEFAULT_HOME),
            Path(__file__).resolve().parents[2],
        }
        sink = os.environ.get(RECEIPTS_ENV)
        if (sink and real == Path(sink).resolve()) or any(
            real.is_relative_to((root / folder).resolve())
            for root in roots
            for folder in ("memory", "logs")
        ):
            raise ValueError("checkpoint overlaps a live path")
        if target.exists() and (not target.is_file() or target.stat().st_nlink != 1):
            raise ValueError("expected isolated regular checkpoint")
        return target

    @_opt_in
    def save_checkpoint(self, path):
        """Exclusive creation. Never replace another checkpoint or an existing store."""
        target = self._path(path)
        payload = self._payload()
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(sha256(payload).hexdigest().encode() + b"\n" + payload)

    @classmethod
    @_opt_in
    def load_checkpoint(cls, path, *, verify_cue=None, innovation_key=None, registry=None):
        """Restore native bytes without fitting. Reattach host-owned verifiers explicitly."""
        from core.plastic.memory_experiment_reader import _unique

        mark, _, payload = cls._path(path).read_bytes().partition(b"\n")
        if mark != sha256(payload).hexdigest().encode():
            raise ValueError("checkpoint digest mismatch")
        try:
            data = json.loads(payload, object_pairs_hook=_unique)
            rule = data["contract"]
            rule["lag_bins"] = tuple(map(tuple, rule["lag_bins"]))
            result = cls(
                contract=JoinRuleContract(**rule),
                verify_cue=verify_cue,
                innovation_key=innovation_key,
                boot_id=data["boot_id"],
                boot_utc_s=data["boot_utc_s"],
                registry=registry,
                organ=data["organ"],
                live_control=data["live_control"],
                live_influence=data["live_influence"],
            )
            result._restore(data)
            if result._payload() != payload:
                raise ValueError("checkpoint did not round-trip exactly")
            return result
        except (AttributeError, KeyError, TypeError, OverflowError) as exc:
            raise ValueError("invalid checkpoint schema") from exc

    def _restore(self, data):
        if data["schema"] != _SCHEMA or type(data["seq"]) is not int or data["seq"] < 0:
            raise ValueError("invalid observer checkpoint")
        self._seq = data["seq"]
        if data["graph"] is not None:
            self._graph = CausalCreditGraph.load_state(b64decode(data["graph"], validate=True))
            self._start_ns, self._cut_ns = data["start_ns"], data["cut_ns"]
            self._source = data["source"]
            self._last_end_ns = self._cut_ns
            self._roots = data["training_roots"]
            for root, digest in self._roots.items():
                _root(root)
                if not re.fullmatch("[0-9a-f]{64}", digest):
                    raise ValueError("invalid root watermark")
            if (
                type(self._start_ns) is not int
                or type(self._cut_ns) is not int
                or not 0 <= self._start_ns < self._cut_ns
                or self.graph.contract != self._contract
                or self.graph.start_s != 0
                or self.graph.end_s != (self._cut_ns - self._start_ns) / _NS
                or self._source not in (None, "ordinary_life", "test")
                or (self._roots and self._source is None)
            ):
                raise ValueError("inconsistent frozen interval")
            if data["psr"] is not None:
                self._psr = ActionPSRLookahead.load_state(b64decode(data["psr"], validate=True))
                if self.psr.provenance_class != self._source:
                    raise ValueError("mixed checkpoint provenance")
        for row in data["receipts"]:
            self._append(row, replay=True)
        for fields in data["impulses"]:
            self._add_impulse(Impulse(*fields))
        if data["pending"] is not None:
            pending = data["pending"]
            if self._registry is None:
                raise ValueError("reattach outstanding forecast registry")
            history = self._registry.history(self._organ)
            if not history or history[-1]["kind"] != "forecast":
                raise ValueError("missing outstanding forecast")
            event = history[-1]
            self._pending = Forecast(
                event["root_id"],
                _symbol(pending["action"]),
                event["shadow"],
                event["recorded_at_ns"],
                event["receipt_sha256"],
            )
