"""Offline, prequential error forecasts with disjoint sensor and testimony heads.

Developmental nervous system rulings 3-5, §§3, 6, 8. A head owns all its
state including calibration and recent history. No testimony prior enters
a mechanical head. The caller retains ordered source witnesses for replay.

Design references: Moran & Whiting (arXiv:2605.24299), Singh et al.
(arXiv:2605.26242). Predict from privileged measurements alone. This is a
binary forecast, not an estimate of signal-detection meta-d'. The caller
owns provenance, the pre-outcome snapshot, and the join to its scored turn.
No prompt, model call, implicit persistence, dispatch or feedback into Maez.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from hashlib import sha256
import json
import math
from typing import Literal

import numpy as np

from core.cognition.self_chronology import ApertureCoverage, ChronologyViolation
from core.plastic.meaning_ledger import CorrectionEvent, PickReceipt, cue_key


_FEATURES = "competence-structural-v1"
Stream = Literal["mechanical", "testimony"]


def _valid_id(value) -> bool:
    return type(value) is str and bool(value.strip()) and value == value.strip()


@dataclass(frozen=True, slots=True)
class StructuralFeatures:
    """Pre-turn counts and normalized densities. Recent error is internal to the learner."""

    prompt_tokens: int
    n_ctx: int
    aperture: ApertureCoverage
    recall_entropy: float
    multi_hop_density: float
    arithmetic_density: float
    temporal_density: float
    domain_support_count: int
    feature_contract_id: str = _FEATURES

    def __post_init__(self):
        if not _valid_id(self.feature_contract_id):
            raise ValueError("missing feature contract")
        counts = (self.prompt_tokens, self.n_ctx, self.domain_support_count)
        if any(type(n) is not int or not 0 <= n < 2**63 for n in counts) or not self.n_ctx:
            raise ValueError("invalid structural counts")
        if not isinstance(self.aperture, ApertureCoverage):
            raise ValueError("expected aperture counts")
        densities = (
            self.recall_entropy,
            self.multi_hop_density,
            self.arithmetic_density,
            self.temporal_density,
        )
        if any(type(x) not in (float, int) or not 0 <= x <= 1 for x in densities):
            raise ValueError("expected normalized structural measurements")


class _PickVerdict(Enum):
    CONFIRMED = False
    REJECTED = True


@dataclass(frozen=True, slots=True)
class CognitiveOutcome:
    """One turn's explicit instrument results. None denotes an unscored channel.

    Pass flags only for witnessed checks of Maez's own output. Interrupted
    runs, skipped cases and missing checks have no success or failure label.
    A draft checker that found nothing might simply have abstained.
    """

    support: Literal["SUPPORTED", "UNSUPPORTED", "UNAVAILABLE"] | None = None
    workshop_error: bool | None = None
    stress_failed: bool | None = None
    chronology_violations: tuple[ChronologyViolation, ...] | None = None
    parse_failed: bool | None = None
    truncated: bool | None = None
    _pick: _PickVerdict | None = field(default=None, kw_only=True)

    @classmethod
    def from_correction(
        cls,
        event: CorrectionEvent,
        *,
        pick: PickReceipt,
        pick_seq: int,
        owner_authenticated: bool,
    ) -> CognitiveOutcome:
        """Project an authenticated ledger correction linked to a particular delivered pick."""
        if (
            owner_authenticated is not True
            or not isinstance(event, CorrectionEvent)
            or not isinstance(pick, PickReceipt)
            or type(pick_seq) is not int
            or pick_seq <= 0
            or type(event.pick_seq) is not int
            or event.pick_seq != pick_seq
            or event.speaker_id != pick.speaker_id
            or cue_key(event.cue) != cue_key(pick.cue)
        ):
            return cls()
        if event.operation in ("reject", "rebind") and pick.selected in event.rejects:
            return cls(_pick=_PickVerdict.REJECTED)
        if event.operation == "confirm" and event.binds == pick.selected:
            return cls(_pick=_PickVerdict.CONFIRMED)
        return cls()

    def _evidence(self) -> tuple[Stream | None, bool | None]:
        sensors = [self.workshop_error, self.stress_failed, self.parse_failed, self.truncated]
        if any(flag is not None and type(flag) is not bool for flag in sensors):
            raise ValueError("expected witnessed boolean flags")
        testimony = []
        if self._pick is not None:
            if not isinstance(self._pick, _PickVerdict):
                raise ValueError("invalid pick witness")
            testimony.append(self._pick.value)
        if self.support not in (None, "SUPPORTED", "UNSUPPORTED", "UNAVAILABLE"):
            raise ValueError("invalid support label")
        if self.support in ("SUPPORTED", "UNSUPPORTED"):
            testimony.append(self.support == "UNSUPPORTED")
        if self.chronology_violations is not None:
            if type(self.chronology_violations) is not tuple or not all(
                isinstance(v, ChronologyViolation) for v in self.chronology_violations
            ):
                raise ValueError("expected chronology witnesses")
            if self.chronology_violations:
                sensors.append(True)
        if any(flag is not None for flag in sensors):
            if testimony:
                raise ValueError("split mixed mechanical and testimony outcomes before scoring")
            return "mechanical", any(sensors)
        if testimony:
            return "testimony", any(testimony)
        return None, None

    @property
    def error(self) -> bool | None:
        return self._evidence()[1]


@dataclass(frozen=True, slots=True)
class Prediction:
    p_error: float
    route: Literal["unknown", "direct", "verify_in_workshop", "bind_epistemic_limit"]
    calibrated: bool
    stream: Stream


@dataclass(frozen=True, slots=True)
class Calibration:
    trials: int
    brier: float | None
    ece: float | None
    marginal_brier: float | None
    calibrated: bool


_PARAMS = 9
_BINS = 10
_VERSION = "competence-v2"


@dataclass(frozen=True, slots=True)
class _Settings:
    stream: Stream
    feature_contract_id: str
    min_calibration_trials: int
    decision_threshold: float | None
    ema_window: int
    learning_rate: float
    min_learning_rate: float

    def __post_init__(self):
        if self.stream not in ("mechanical", "testimony") or not _valid_id(
            self.feature_contract_id
        ):
            raise ValueError("invalid evidence stream or feature contract")
        if any(type(n) is not int or n < 1 for n in (self.min_calibration_trials, self.ema_window)):
            raise ValueError("invalid trial count")
        threshold = self.decision_threshold
        if threshold is not None and (
            type(threshold) not in (float, int) or not 0 <= threshold <= 1
        ):
            raise ValueError("invalid decision threshold")
        if (
            type(self.min_learning_rate) not in (float, int)
            or type(self.learning_rate) not in (float, int)
            or not 0 < self.min_learning_rate <= self.learning_rate <= 1
        ):
            raise ValueError("invalid learning rates")


class CompetenceProprioceptor:
    """One independent logistic head. Omit the threshold for forecasts only.

    Calibrated denotes the caller's sample floor, not evidence of superiority
    to the marginal forecast. All routing suggestions remain in shadow.
    """

    def __init__(
        self,
        *,
        stream: Stream = "mechanical",
        feature_contract_id: str = _FEATURES,
        min_calibration_trials: int = 30,
        decision_threshold: float | None = None,
        ema_window: int = 20,
        learning_rate: float = 0.15,
        min_learning_rate: float = 0.01,
    ):
        self._settings = _Settings(
            stream,
            feature_contract_id,
            min_calibration_trials,
            decision_threshold,
            ema_window,
            learning_rate,
            min_learning_rate,
        )
        self._weights = np.zeros(_PARAMS)
        self._residuals = np.zeros(_BINS)
        self._trials = 0
        self._errors = 0
        self._last_seq = 0
        self._loss = 0.0
        self._marginal_loss = 0.0
        self._ema = None

    @property
    def stream(self) -> Stream:
        return self._settings.stream

    @property
    def feature_contract_id(self) -> str:
        return self._settings.feature_contract_id

    @property
    def parameter_count(self) -> int:
        return self._weights.size

    @property
    def recent_error_ema(self) -> float | None:
        return self._ema

    @property
    def calibrated(self) -> bool:
        return self._trials >= self._settings.min_calibration_trials

    @property
    def learning_rate(self) -> float:
        scheduled = self._settings.learning_rate / math.sqrt(1 + self._trials / 100)
        return max(self._settings.min_learning_rate, scheduled)

    @property
    def calibration(self) -> Calibration:
        n = self._trials
        if not n:
            return Calibration(0, None, None, None, False)
        # Bin mass times absolute calibration gap = absolute sum of residuals / n.
        ece = float(np.abs(self._residuals).sum()) / n
        return Calibration(n, self._loss / n, ece, self._marginal_loss / n, self.calibrated)

    def _route(self, f: StructuralFeatures, p: float) -> str:
        threshold = self._settings.decision_threshold
        if not self.calibrated or threshold is None:
            return "unknown"
        if f.aperture.partial and (
            p >= threshold or not f.domain_support_count or f.aperture.match_count == 0
        ):
            return "bind_epistemic_limit"
        return "verify_in_workshop" if p >= threshold else "direct"

    def _forecast(self, f: StructuralFeatures) -> tuple[Prediction, np.ndarray]:
        if not isinstance(f, StructuralFeatures):
            raise TypeError("expected structural features")
        if f.feature_contract_id != self.feature_contract_id:
            raise ValueError("feature contract mismatch")
        # Center bounded inputs and saturate token pressure at context overflow.
        x = np.array(
            [
                1.0,
                2 * min(1.0, f.prompt_tokens / f.n_ctx) - 1,
                2 * f.aperture.coverage_ratio - 1,
                2 * f.recall_entropy - 1,
                2 * f.multi_hop_density - 1,
                2 * f.arithmetic_density - 1,
                2 * f.temporal_density - 1,
                0.0 if self._ema is None else 2 * self._ema - 1,
                2 / (1 + f.domain_support_count) - 1,
            ]
        )
        logit = float(self._weights @ x)
        exp = math.exp(-abs(logit))
        p = 1 / (1 + exp) if logit >= 0 else exp / (1 + exp)
        return Prediction(p, self._route(f, p), self.calibrated, self.stream), x

    def predict(self, features: StructuralFeatures) -> Prediction:
        return self._forecast(features)[0]

    def observe(
        self, features: StructuralFeatures, outcome: CognitiveOutcome, *, seq: int
    ) -> Prediction:
        """Forecast, score once, then learn. seq is a stable, caller-supplied turn sequence."""
        if type(seq) is not int or not self._last_seq < seq < 2**63:
            raise ValueError("expected a new turn in sequence")
        if not isinstance(outcome, CognitiveOutcome):
            raise TypeError("expected cognitive outcome")
        stream, label = outcome._evidence()
        if stream is not None and stream != self.stream:
            raise ValueError("wrong evidence stream for this head")
        forecast, x = self._forecast(features)
        if label is None:
            return forecast
        p = forecast.p_error
        # Both forecasts start at zero logit. Thereafter the marginal uses
        # strictly earlier labels from this stream, without pseudo-counts.
        marginal = self._errors / self._trials if self._trials else p
        self._marginal_loss += (int(label) - marginal) ** 2
        residual = int(label) - p
        self._loss += residual**2
        self._residuals[min(int(p * _BINS), _BINS - 1)] += residual
        self._weights += self.learning_rate * residual * x
        self._trials += 1
        self._errors += int(label)
        if self._ema is None:
            self._ema = float(label)
        else:
            self._ema += (int(label) - self._ema) / min(self._trials, self._settings.ema_window)
        self._last_seq = seq
        return forecast

    def save_state(self) -> bytes:
        """Canonical aggregate state. No raw examples, text or executable objects."""
        packet = dict(
            version=_VERSION,
            settings=asdict(self._settings),
            trials=self._trials,
            errors=self._errors,
            last_seq=self._last_seq,
            loss=self._loss,
            marginal_loss=self._marginal_loss,
            ema=self._ema,
            weights=self._weights.tolist(),
            residuals=self._residuals.tolist(),
        )
        data = json.dumps(packet, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return data + sha256(data).digest()

    @classmethod
    def load_state(
        cls, state: bytes, *, feature_contract_id: str | None = None, stream: Stream | None = None
    ) -> CompetenceProprioceptor:
        """Legacy mixed-stream weights cannot be migrated into either head."""
        if type(state) is not bytes or sha256(state[:-32]).digest() != state[-32:]:
            raise ValueError("damaged checkpoint")
        try:
            data = json.loads(state[:-32])
            if data["version"] != _VERSION:
                raise ValueError("unsupported checkpoint")
            model = cls(**data["settings"])
            if feature_contract_id is not None and model.feature_contract_id != feature_contract_id:
                raise ValueError("feature contract mismatch")
            if stream is not None and model.stream != stream:
                raise ValueError("evidence stream mismatch")
            n, errors, seq = data["trials"], data["errors"], data["last_seq"]
            loss, baseline, ema = data["loss"], data["marginal_loss"], data["ema"]
            weights, residuals = data["weights"], data["residuals"]
            if (
                any(type(v) is not int for v in (n, errors, seq))
                or not 0 <= errors <= n <= seq < 2**63
                or any(type(v) not in (float, int) or not 0 <= v <= n for v in (loss, baseline))
                or (n == 0 and (ema is not None or seq or any(weights) or any(residuals)))
                or (n > 0 and (type(ema) is not float or not 0 <= ema <= 1))
                or len(weights) != _PARAMS
                or len(residuals) != _BINS
                or any(
                    type(v) is not float or not math.isfinite(v) or abs(v) > n
                    for v in (*weights, *residuals)
                )
            ):
                raise ValueError("invalid checkpoint values")
            model._trials, model._errors, model._last_seq = n, errors, seq
            model._loss, model._marginal_loss, model._ema = loss, baseline, ema
            model._weights[:] = weights
            model._residuals[:] = residuals
            if model.save_state() != state:
                raise ValueError("noncanonical checkpoint")
            return model
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError("invalid checkpoint schema") from exc
