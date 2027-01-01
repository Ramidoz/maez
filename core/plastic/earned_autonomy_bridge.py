"""Offline graduation proposals under Decisions 19–21, 40–41 and DNS rulings 3–5.

The host binds each ticket and pre-turn baseline to a fresh execution root,
waits for the forecast commit, then runs the detector. ProcessOutcome scores
**exit zero** as one. For competence the detector must therefore exit zero
when it finds an error. An ordinary command's success is the wrong endpoint.
For recall, both probabilities must predict the same usefulness detector.
The ranker's claim-truth probability alone does not measure usefulness.

The registry can verify ordering and sealed exits. It cannot authenticate the
host's choice of detector, ticket origin, marginal calculation or task mix.
A request binds a snapshot of that evidence and confers no live authority.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
import json
from pathlib import Path
import re
from time import time_ns

from core.memory.reconsolidation_graph import ProcessOutcome
from core.plastic.competence_proprioceptor import Prediction
from core.plastic.competence_shadow_bridge import ShadowTurnTicket, _isolated_database
from core.plastic.earned_autonomy import EarnedAutonomyRegistry
from core.plastic.memory_experiment_reader import digest

_COMPETENCE = "competence_mechanical"
_RECALL = "consequence_recall_ranker"
_ELIGIBLE = "ELIGIBLE_FOR_CONSENT"
_DESIGN = dict(covenant_touch=True, n_placebos=199, alpha=0.05, rolling_alpha=0.01)


@dataclass(frozen=True, slots=True)
class CompetenceGraduationTrack:
    organ: str


@dataclass(frozen=True, slots=True)
class RecallRankerGraduationTrack:
    organ: str


@dataclass(frozen=True, slots=True)
class OrganGraduationStatus:
    """n counts all witnesses. Lift, CI and p refer to the single graduation look."""

    organ: str
    state: str
    n: int
    brier_lift: float | None
    ci95: tuple[float, float] | None
    placebo_p: float | None
    pullback_reason: str | None
    eligible_for_consent: bool
    min_trials: int
    window: int
    rolling_lift: float | None
    placebo_count: int
    evaluation_sha256: str | None
    live_influence: bool = field(default=False, init=False)


@dataclass(frozen=True, slots=True)
class GraduationReport:
    organs: tuple[OrganGraduationStatus, ...]
    registry_sha256: str
    live_influence: bool = field(default=False, init=False)

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True, slots=True)
class ConsentCardRequest:
    """SHA-256 of canonical JSON excluding sha256. A receipt, never a signature."""

    status: OrganGraduationStatus
    registry_sha256: str
    decisions: tuple[int, ...] = field(default=(19, 20, 21, 40, 41), init=False)
    live_applied: bool = field(default=False, init=False)
    sha256: str = field(init=False)

    @property
    def organ(self) -> str:
        return self.status.organ

    @property
    def evaluation_sha256(self) -> str | None:
        return self.status.evaluation_sha256

    def __post_init__(self):
        if (
            self.status.state != _ELIGIBLE
            or self.status.eligible_for_consent is not True
            or not self.evaluation_sha256
        ):
            raise PermissionError("request requires an eligible graduation receipt")
        body = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "sha256"}
        body["status"] = asdict(self.status)
        object.__setattr__(self, "sha256", digest(body))


def _name(family: str, version: str) -> str:
    # Only public version tags are reportable. Never interpolate turn or root IDs.
    if type(version) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", version):
        raise ValueError("expected a public version tag")
    return f"{family}:{version}"


def _organ(track, family=None) -> str:
    organ = (
        track.organ
        if type(track) in (CompetenceGraduationTrack, RecallRankerGraduationTrack)
        else track
    )
    if type(organ) is not str:
        raise ValueError("expected a registered organ ID")
    prefix, _, version = organ.partition(":")
    if prefix not in (_COMPETENCE, _RECALL) or family and family != prefix:
        raise ValueError("wrong graduation track")
    return _name(prefix, version)


def _status(events) -> OrganGraduationStatus:
    config, last = events[0], events[-1]
    if config["kind"] != "registration" or any(config.get(k) != v for k, v in _DESIGN.items()):
        raise ValueError("unexpected graduation design")
    # A correctly linked append alone cannot replace the scheduled evidence
    # or revive a withdrawn version. Check counts at the look and at the tip.
    evaluation = latest = None
    n = 0
    for i, event in enumerate(events):
        if event["kind"] == "witness":
            latest = event
            n += 1
        elif event["kind"] == "evaluation":
            if evaluation or n != config["min_trials"] or events[i - 1] is not latest:
                raise ValueError("unexpected graduation look")
            evaluation = event
        elif event["kind"] == "pullback" and event is not last:
            raise ValueError("activity after withdrawal")
        if event["n"] != n:
            raise ValueError("witness count mismatch")
    gate = evaluation["gate"] if evaluation else {}
    state = last["state"]
    eligible = state == _ELIGIBLE
    if eligible and not (
        gate.get("passed") is True and evaluation["state"] == _ELIGIBLE and last["violations"] == 0
    ):
        raise ValueError("missing graduation evidence")
    reason = last.get("reason")
    if state not in ("SHADOW", _ELIGIBLE, "DORMANT") or reason not in (
        None,
        "rolling_regression",
        "provenance",
        "covenant",
    ):
        raise ValueError("unknown graduation state or pullback")
    return OrganGraduationStatus(
        organ=_organ(config["organ"]),
        state=state,
        n=last["n"],
        brier_lift=gate.get("lift"),
        ci95=tuple(gate["ci95"]) if gate else None,
        placebo_p=gate.get("placebo_p"),
        pullback_reason=reason,
        eligible_for_consent=eligible,
        min_trials=config["min_trials"],
        window=config["window"],
        rolling_lift=latest["rolling"]["lift"] if latest else None,
        placebo_count=len(gate.get("placebo_lifts", ())),
        evaluation_sha256=evaluation["receipt_sha256"] if evaluation else None,
    )


class EarnedAutonomyGraduationBridge:
    """Use one dedicated, isolated registry. Track IDs survive process restarts."""

    def __init__(self, db_path: str | Path):
        self._registry = EarnedAutonomyRegistry(_isolated_database(Path(db_path)))

    def register_competence_track(
        self, version: str, *, min_trials: int = 200, window: int = 32
    ) -> CompetenceGraduationTrack:
        organ = _name(_COMPETENCE, version)
        self._registry.register(organ, min_trials=min_trials, window=window, **_DESIGN)
        return CompetenceGraduationTrack(organ)

    def register_recall_ranker_track(
        self, version: str, *, min_trials: int = 200, window: int = 32
    ) -> RecallRankerGraduationTrack:
        organ = _name(_RECALL, version)
        self._registry.register(organ, min_trials=min_trials, window=window, **_DESIGN)
        return RecallRankerGraduationTrack(organ)

    def _forecast(self, organ, root, incumbent, shadow):
        receipt = self._registry.forecast(organ, root, incumbent=incumbent, shadow=shadow)
        if receipt["kind"] != "forecast":
            raise ValueError("forecast provenance violation")
        return receipt

    def forecast_competence(
        self,
        track: CompetenceGraduationTrack | str,
        ticket: ShadowTurnTicket,
        incumbent_prob: float,
        execution_root_id: str,
    ) -> dict:
        """Use the issued mechanical prediction and the host's strictly prior error rate."""
        if type(ticket) is not ShadowTurnTicket or type(ticket.mechanical) is not Prediction:
            raise TypeError("expected a mechanical shadow ticket")
        if (
            ticket.live_influence is not False
            or ticket.mechanical.stream != "mechanical"
            or type(ticket.observed_at_ns) is not int
            or not 0 < ticket.observed_at_ns <= time_ns()
        ):
            raise ValueError("expected a pre-turn mechanical shadow ticket")
        return self._forecast(
            _organ(track, _COMPETENCE), execution_root_id, incumbent_prob, ticket.mechanical.p_error
        )

    def forecast_recall_ranker(
        self,
        track: RecallRankerGraduationTrack | str,
        execution_root_id: str,
        incumbent_prob: float,
        shadow_prob: float,
    ) -> dict:
        """Commit unranked and ranked probabilities before executing the usefulness check."""
        return self._forecast(
            _organ(track, _RECALL), execution_root_id, incumbent_prob, shadow_prob
        )

    def _observe(self, organ, outcome):
        # The registry checks exact type, root, clock, channel seal and prior
        # witnesses atomically. Preserve its terminal receipt before raising.
        receipt = self._registry.observe(organ, outcome)
        if receipt.get("reason") == "provenance":
            raise ValueError("outcome provenance violation")
        return receipt

    def observe_competence(
        self, track: CompetenceGraduationTrack | str, outcome: ProcessOutcome
    ) -> dict:
        return self._observe(_organ(track, _COMPETENCE), outcome)

    def observe_recall_ranker(
        self, track: RecallRankerGraduationTrack | str, outcome: ProcessOutcome
    ) -> dict:
        return self._observe(_organ(track, _RECALL), outcome)

    def evaluate_readiness(self) -> GraduationReport:
        # history(organ) opens a separate transaction per call. Use one read
        # snapshot for global chain/sequence/live checks AND all projections.
        with self._registry._db() as db:
            db.execute("BEGIN")
            _, tip, _ = self._registry._read(db, None)
            histories = {}
            for payload, mark in db.execute(
                "SELECT payload, receipt_sha256 FROM autonomy_events ORDER BY seq"
            ):
                event = json.loads(payload)
                event["receipt_sha256"] = mark
                histories.setdefault(event["organ"], []).append(event)
            return GraduationReport(tuple(_status(histories[k]) for k in sorted(histories)), tip)

    def build_consent_card_request(self, organ: str) -> ConsentCardRequest:
        name = _organ(organ)
        report = self.evaluate_readiness()
        for status in report.organs:
            if status.organ == name and status.eligible_for_consent:
                return ConsentCardRequest(status, report.registry_sha256)
        raise PermissionError("organ is not eligible for owner review")

    def activate_live(self, organ, *, consent_card=None):
        raise PermissionError("shadow graduation cannot activate live behavior")


def render_markdown_report(report: GraduationReport) -> str:
    """Report only public IDs, aggregate results and the registry's current state."""

    def number(value):
        return "—" if value is None else f"{value:.6g}"

    lines = [
        "# Shadow graduation",
        "",
        "| Organ | State | n | Look at n | Brier lift | 95% CI | Placebos | p | Rolling lift | Pullback |",
        "|---|---|---:|---:|---:|---|---:|---:|---:|---|",
    ]
    for row in report.organs:
        ci = " to ".join(map(number, row.ci95)) if row.ci95 else "—"
        lines.append(
            f"| `{row.organ}` | {row.state} | {row.n} | {row.min_trials} | {number(row.brier_lift)} "
            f"| {ci} | {row.placebo_count} | {number(row.placebo_p)} | {number(row.rolling_lift)} "
            f"| {row.pullback_reason or '—'} |"
        )
    lines.extend(
        [
            "",
            "Brier lift, interval and placebo p come from the single scheduled test. "
            "The count and rolling lift include later exits.",
            "",
            "## Plain English",
            "",
            "Positive lift means the shadow probabilities had lower average squared error "
            "than the baseline on these checks. "
            "SHADOW keeps measuring. ELIGIBLE_FOR_CONSENT permits owner review only. "
            "DORMANT stops that version. Nothing here changes how Maez acts.",
        ]
    )
    return "\n".join(lines) + "\n"
