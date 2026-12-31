# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Process-local wiring facts, following runtime_presence and Sept 10 §9.

Only inspect already published state. Never import an organ, acquire its locks,
call its factory, or open a store. A singleton establishes registration. Only
an observed application at a consumer establishes steering. A caller with a
more direct receipt can supply a passive probe for that organ.

Snapshots are point observations, not atomic across organs or evidence about
another process. The caller owns the previous snapshot and publication cadence.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import json
import os
import re
import sys
from types import MappingProxyType
from typing import NamedTuple

from core.infra.env_flags import TRUTHY


class OrganWiringState(StrEnum):
    ACTIVE_CLOSED_LOOP = "ACTIVE_CLOSED_LOOP"
    SHADOW_ONLY = "SHADOW_ONLY"
    FLAG_PARKED = "FLAG_PARKED"
    RUNTIME_UNWIRED = "RUNTIME_UNWIRED"
    S7_PAUSED = "S7_PAUSED"
    UNKNOWN_UNOBSERVED = "UNKNOWN_UNOBSERVED"


class ProbeEvidence(NamedTuple):
    """Content-free readings for one organ. None means unobserved.

    registered=False requires an observed absence at the registration point.
    steering=True requires current use, never just a decision or update count.
    shadow denotes a witnessed shadow path. Supply only current, occupied
    shadow slots from an already available registry view. paused records a
    positive veto, e.g. a supplied dormancy or owner-consent check.
    """

    registered: bool | None = None
    steering: bool | None = None
    shadow: bool = False
    paused: bool = False
    shadow_slots: int | None = None


Env = Mapping[str, str]
Predicate = Callable[[Env], bool]
Probe = Callable[[], ProbeEvidence]


@dataclass(frozen=True, slots=True)
class OrganProbeSpec:
    """An enable switch stops the organ. A live switch can leave shadow work running."""

    organ_id: str
    probe: Probe = ProbeEvidence
    enabled: Predicate = lambda env: True
    live_allowed: Predicate = lambda env: True
    paused: Predicate = lambda env: False
    slot_limit: int | None = None


class OrganObservation(NamedTuple):
    state: OrganWiringState
    enabled: bool | None
    live_allowed: bool | None
    evidence: ProbeEvidence


@dataclass(frozen=True, slots=True)
class SchemaSnapshot:
    """SHA-256 covers the sorted organ IDs and all readings, excluding wall time."""

    organs: Mapping[str, OrganObservation]
    snapshot_sha256: str = field(init=False)

    def __post_init__(self):
        rows = dict(sorted(self.organs.items()))
        encoded = json.dumps(rows, separators=(",", ":")).encode()
        object.__setattr__(self, "organs", MappingProxyType(rows))
        object.__setattr__(self, "snapshot_sha256", hashlib.sha256(encoded).hexdigest())

    @property
    def states(self) -> dict[str, OrganWiringState]:
        return {key: row.state for key, row in self.organs.items()}


def _flag(name: str) -> Predicate:
    return lambda env: env.get(name, "").strip().lower() in TRUTHY


def _main_file() -> str:
    main = sys.modules.get("__main__")
    return str(vars(main).get("__file__") or "") if main is not None else ""


def _process_flag(name: str, *entrypoints: str) -> Predicate:
    # Mirror bridge.live_plastic_active and transition_learner's narrower
    # daemon default without importing either tensor-backed module.
    def enabled(env: Env) -> bool:
        if name in env:
            return env[name].strip().lower() in TRUTHY
        path = _main_file()
        if env.get("PYTEST_CURRENT_TEST") or any(
            "pytest" in arg or "unittest" in arg for arg in (path, *sys.argv[:2])
        ):
            return False
        return any(tag in path for tag in entrypoints)

    return enabled


def _field(obj, name: str):
    # Avoid module __getattr__, properties and lazy import hooks. A missing
    # field on a loaded module is a broken probe, unlike a known empty slot.
    return object.__getattribute__(obj, "__dict__")[name]


def _singleton(module: str, name: str):
    if module not in sys.modules:
        return None
    return _field(sys.modules[module], name)


def _registration(module: str, name: str, *, closable: bool = False) -> Probe:
    def probe() -> ProbeEvidence:
        obj = _singleton(module, name)
        if obj is None:
            return ProbeEvidence(registered=False)
        if closable:
            closed = _field(obj, "_closed")
            if type(closed) is not bool:
                return ProbeEvidence()
            return ProbeEvidence(registered=not closed)
        return ProbeEvidence(registered=True)

    return probe


def _bridge_child(name: str) -> Probe:
    def probe() -> ProbeEvidence:
        organ = _singleton("core.plastic.bridge", "_LIVE_ORGAN")
        return ProbeEvidence(registered=organ is not None and _field(organ, name) is not None)

    return probe


def _ledger_writer() -> ProbeEvidence:
    # LedgerWriter.close() releases both even if the singleton is still published.
    writer = _singleton("core.ledger.owner", "_writer")
    return ProbeEvidence(
        registered=(
            writer is not None
            and _field(writer, "_conn") is not None
            and _field(writer, "_owner_latch_fd") is not None
        )
    )


def _ranker() -> ProbeEvidence:
    ranker = _singleton("core.plastic.recall_ranker", "_LIVE_RANKER")
    if ranker is None:
        return ProbeEvidence(registered=False)
    # _shadow_calls starts at zero per instance. total_updates can be replayed.
    calls = _field(ranker, "_shadow_calls")
    if type(calls) is not int or calls < 0:
        return ProbeEvidence()
    return ProbeEvidence(registered=True, shadow=calls > 0)


def _posture() -> ProbeEvidence:
    """Join the latest background choice to feedback applied to this policy.

    ReasoningPostureController.choose mints a fresh episode ID. observe
    consumes the issued decision once. _Projection.apply records that ID
    after applying feedback. Restored state alone has no matching _last.
    The join witnesses the policy loop, not a change in generated text.
    """
    module = "core.plastic.reasoning_posture"
    controller = _singleton(module, "_LIVE")
    if controller is None or _field(controller, "_closed") is True:
        return ProbeEvidence(registered=False)
    last = _field(controller, "_last")
    if last is not None:
        projection = _field(controller, "_state")
        episode = _field(last, "episode_id")
        drive = _field(last, "reasoning_drive")
        if (
            _field(last, "control") is False
            # At either endpoint a self-shift can override the policy completely.
            and type(drive) is float
            and 0 < drive < 1
            and _field(last, "surface") in ("daemon_cycle", "autonomous_explore")
            and type(episode) is str
            and re.fullmatch("[0-9a-f]{32}", episode)
            and _field(projection, "episode_id") == episode
            and _field(controller, "_last") is last
            and _field(controller, "_state") is projection
            and _field(controller, "_closed") is False
            and _singleton(module, "_LIVE") is controller
        ):
            return ProbeEvidence(registered=True, steering=True)
    return ProbeEvidence(registered=True)


def _curiosity() -> ProbeEvidence:
    module = "core.evolution.drive_driven_curiosity"
    if module not in sys.modules:
        return ProbeEvidence(registered=False)
    producers = _singleton(module, "_REGISTERED_PRODUCERS")
    if type(producers) is not dict:
        return ProbeEvidence()
    if not producers:
        return ProbeEvidence(registered=False)
    entry = _singleton(module, "ProducerEntry")
    deferred = _singleton(module, "ProducerSourceDeferred")
    # ADR 0042. The same table holds deferred sources and canaries.
    found = False
    for producer in producers.values():
        if type(producer) is deferred:
            continue
        if type(producer) is not entry:
            return ProbeEvidence()
        canary = _field(producer, "canary")
        if type(canary) is not bool:
            return ProbeEvidence()
        if not canary:
            found = True
    return ProbeEvidence(registered=found)


def _lookahead() -> ProbeEvidence:
    # No singleton for PlacentaMind.plan_lookahead. The distinct continuous
    # body child cannot witness a caller of this method.
    if "core.plastic.placenta_core" not in sys.modules:
        return ProbeEvidence(registered=False)
    return ProbeEvidence()


_plastic = _process_flag(
    "MAEZ_PLASTIC_BODY_ENABLED",
    "maez_daemon.py",
    "web_interface.py",
    "telegram",
    "core/plastic/cli.py",
)
_s7_armed = _flag("S7_LIVE_WEBAUTHN_CEREMONY")
_prompt_priors = _flag("MAEZ_LIVED_PRIORS_IN_PROMPT")


def _modulation_allowed(env: Env) -> bool:
    if env.get("MAEZ_NEUROMOD_ORGAN_GAINS_ACTIVE", "1").strip() == "1":
        return True
    # Mirror neuromodulator._is_writer_process for the live shared state directory.
    writer = (
        env.get("MAEZ_NEUROMOD_ALLOW_WRITER", "").strip() == "1"
        or "maez_daemon.py" in _main_file()
    )
    return writer and (
        env.get("MAEZ_NEUROMOD_PLANNER_ACTIVE", "").strip() == "1"
        or env.get("MAEZ_NEUROMOD_BACKGROUND_ACTIVE", "").strip() == "1"
    )


DEFAULT_SPECS = (
    OrganProbeSpec(
        "consequence_recall_ranker",
        _ranker,
        enabled=_plastic,
        live_allowed=_flag("MAEZ_RECALL_RANKER_LIVE"),
    ),
    OrganProbeSpec(
        "transition_learner",
        _registration("core.plastic.transition_learner", "_LIVE_LEARNER"),
        enabled=_process_flag("MAEZ_TRANSITION_LEARNER_ENABLED", "maez_daemon.py"),
        # bridge.build_neuromod_state also consumes calibration, independently of prompt priors.
        live_allowed=lambda env: (
            _prompt_priors(env) or (_plastic(env) and _modulation_allowed(env))
        ),
    ),
    OrganProbeSpec(
        "attention_controller",
        _registration("core.plastic.attention_controller", "_LIVE_CONTROLLER"),
    ),
    OrganProbeSpec("reasoning_posture", _posture, enabled=_plastic),
    # apply_regulation only publishes a target. The worker may never use it.
    OrganProbeSpec(
        "body_regulator",
        _registration("core.plastic.body_regulator", "_LIVE", closable=True),
        enabled=_plastic,
    ),
    OrganProbeSpec(
        "neuromodulator",
        _bridge_child("neuromodulator"),
        enabled=_plastic,
        live_allowed=_modulation_allowed,
    ),
    OrganProbeSpec("organ_forge", _bridge_child("organ_forge"), enabled=_plastic),
    # MemoryLensRegistry._finish admits at most 16 shadow slots (ADRs 0045–0046).
    OrganProbeSpec("memory_lens_workbench", live_allowed=lambda env: False, slot_limit=16),
    OrganProbeSpec(
        "jetson_witness",
        enabled=_flag("MAEZ_JETSON_PHYSIOLOGY_SHADOW"),
        live_allowed=lambda env: False,
    ),
    # core.ledger.writes_flag has narrower truth values and opposite junk polarities.
    OrganProbeSpec(
        "ledger_writes",
        _ledger_writer,
        enabled=lambda env: env.get("MAEZ_LEDGER_WRITES", "").strip().lower() in {"1", "true"},
        paused=lambda env: (
            env.get("MAEZ_LEDGER_COMMITS_PAUSED", "").strip().lower()
            not in {"", "0", "false", "off", "no"}
        ),
    ),
    # dormancy_gate.clause_b vetoes an armed ceremony. Clause A needs a
    # supplied observation. Neither flag establishes birth or authorization.
    OrganProbeSpec("dormancy_gate", paused=_s7_armed),
    OrganProbeSpec("s7_ceremony", enabled=_s7_armed),
    OrganProbeSpec(
        "drive_driven_curiosity",
        _curiosity,
        enabled=lambda env: env.get("MAEZ_S1_PHASE_TRUTH") == "1",
        live_allowed=_flag("MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED"),
    ),
    OrganProbeSpec("placenta_lookahead", _lookahead),
)


def _classify(e: ProbeEvidence, enabled: bool, live_allowed: bool) -> OrganWiringState:
    state = OrganWiringState
    if not enabled:
        return state.FLAG_PARKED
    if e.paused:
        return state.S7_PAUSED
    shadow = e.shadow or bool(e.shadow_slots)
    if e.registered is False:
        return state.UNKNOWN_UNOBSERVED if e.steering or shadow else state.RUNTIME_UNWIRED
    if e.steering is True:
        if e.registered is True and live_allowed:
            return state.ACTIVE_CLOSED_LOOP
        return state.UNKNOWN_UNOBSERVED
    if shadow and (not live_allowed or e.steering is False):
        return state.SHADOW_ONLY
    return state.UNKNOWN_UNOBSERVED


def _observe(spec: OrganProbeSpec, probe: Probe, env: Env) -> OrganObservation:
    unknown = OrganObservation(OrganWiringState.UNKNOWN_UNOBSERVED, None, None, ProbeEvidence())
    try:
        e = probe()
        enabled, live, paused = spec.enabled(env), spec.live_allowed(env), spec.paused(env)
        if type(e) is not ProbeEvidence:
            return unknown
        if any(type(v) is not bool for v in (enabled, live, paused, e.shadow, e.paused)):
            return unknown
        if any(v is not None and type(v) is not bool for v in (e.registered, e.steering)):
            return unknown
        slots = e.shadow_slots
        if slots is not None and (
            type(slots) is not int
            or not 0 <= slots <= sys.maxsize
            or (spec.slot_limit is not None and slots > spec.slot_limit)
        ):
            return unknown
        if paused:
            e = e._replace(paused=True)
        return OrganObservation(_classify(e, enabled, live), enabled, live, e)
    except Exception:
        # A broken reader cannot erase another organ or publish exception text.
        return unknown


class LiveBodySchemaWitness:
    """Sample on demand. Injected probes replace readers, never the spec's gates.

    Pass zero-argument, nonblocking readers of already published facts, e.g.
    probes={"memory_lens_workbench": lambda: ProbeEvidence(shadow_slots=count)}.
    A probe is trusted code. Never pass a factory, database query or live action.
    Extend DEFAULT_SPECS with OrganProbeSpec to add an organ.
    """

    def __init__(
        self,
        env: Env | None = None,
        *,
        specs: Iterable[OrganProbeSpec] = DEFAULT_SPECS,
        probes: Mapping[str, Probe] | None = None,
    ):
        self._env = os.environ if env is None else env
        overrides = dict(probes or {})
        self._readers = {}
        for spec in specs:
            key = spec.organ_id
            if not re.fullmatch("[a-z][a-z0-9_]*", key) or key in self._readers:
                raise ValueError("invalid or duplicate organ ID")
            self._readers[key] = (spec, overrides.pop(key, spec.probe))
        if overrides:
            raise ValueError("no spec for probe")

    def snapshot(self) -> SchemaSnapshot:
        return SchemaSnapshot(
            {key: _observe(spec, probe, self._env) for key, (spec, probe) in self._readers.items()}
        )


def diff_snapshots(
    prev: SchemaSnapshot | None, curr: SchemaSnapshot
) -> dict[str, tuple[OrganWiringState | None, OrganWiringState | None]]:
    """State transitions only. None denotes an added or removed spec."""
    before = prev.states if prev is not None else {}
    after = curr.states
    return {
        key: (before.get(key), after.get(key))
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    }


def render_compact_table(curr: SchemaSnapshot, prev: SchemaSnapshot | None = None) -> str:
    return "\n".join(
        f"{key}: {old} -> {new or '-'}" if old is not None else f"{key}: {new}"
        for key, (old, new) in diff_snapshots(prev, curr).items()
    )


def verify_organ_claim(
    snapshot: SchemaSnapshot, organ_id: str, claimed_state: OrganWiringState | str
) -> bool:
    """Accept only an exact, observed schema label for a listed organ."""
    row = snapshot.organs.get(organ_id)
    return row is not None and isinstance(claimed_state, str) and row.state == claimed_state
