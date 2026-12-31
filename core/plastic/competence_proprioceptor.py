"""Offline, prequential risk of a witnessed first-order error.

Design references: Moran & Whiting (arXiv:2605.24299), Singh et al.
(arXiv:2605.26242). Predict from privileged measurements alone. This is a
binary forecast, not an estimate of signal-detection meta-d'. The caller
owns provenance, the pre-outcome snapshot, and the join to its scored turn.
No prompt, model call, implicit persistence, dispatch or feedback into Maez.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from hashlib import sha256
import math
import struct
from typing import Literal

import numpy as np

from core.cognition.self_chronology import ApertureCoverage, ChronologyViolation
from core.plastic.meaning_ledger import CorrectionEvent, PickReceipt, cue_key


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

    def __post_init__(self):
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

    @property
    def error(self) -> bool | None:
        flags = [self.workshop_error, self.stress_failed, self.parse_failed, self.truncated]
        if any(flag is not None and type(flag) is not bool for flag in flags):
            raise ValueError("expected witnessed boolean flags")
        if self._pick is not None:
            if not isinstance(self._pick, _PickVerdict):
                raise ValueError("invalid pick witness")
            flags.append(self._pick.value)
        if self.support not in (None, "SUPPORTED", "UNSUPPORTED", "UNAVAILABLE"):
            raise ValueError("invalid support label")
        if self.support in ("SUPPORTED", "UNSUPPORTED"):
            flags.append(self.support == "UNSUPPORTED")
        if self.chronology_violations is not None:
            if type(self.chronology_violations) is not tuple or not all(
                isinstance(v, ChronologyViolation) for v in self.chronology_violations
            ):
                raise ValueError("expected chronology witnesses")
            if self.chronology_violations:
                flags.append(True)
        return any(flags) if any(flag is not None for flag in flags) else None


@dataclass(frozen=True, slots=True)
class Prediction:
    p_error: float
    route: Literal["direct", "verify_in_workshop", "bind_epistemic_limit"]


@dataclass(frozen=True, slots=True)
class Calibration:
    trials: int
    brier: float | None
    ece: float | None


_PARAMS = 9
_BINS = 10
_VERSION = b"CP01"
# Big-endian fixed-width checkpoint. Includes every value needed for resumption.
_STATE = struct.Struct(f">4sQQdd{_PARAMS}d{_BINS}d")


class CompetenceProprioceptor:
    """Single-stream logistic SGD. All routes are inert recommendations."""

    def __init__(self):
        self._weights = np.zeros(_PARAMS)
        self._residuals = np.zeros(_BINS)
        self._trials = 0
        self._last_seq = 0
        self._loss = 0.0
        self._ema = 0.5

    @property
    def parameter_count(self) -> int:
        return self._weights.size

    @property
    def recent_error_ema(self) -> float:
        return self._ema

    @property
    def calibration(self) -> Calibration:
        n = self._trials
        if not n:
            return Calibration(0, None, None)
        # Bin mass times absolute calibration gap = absolute sum of residuals / n.
        return Calibration(n, self._loss / n, float(np.abs(self._residuals).sum()) / n)

    def _forecast(self, f: StructuralFeatures) -> tuple[Prediction, np.ndarray]:
        if not isinstance(f, StructuralFeatures):
            raise TypeError("expected structural features")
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
                2 * self._ema - 1,
                2 / (1 + f.domain_support_count) - 1,
            ]
        )
        p = 1 / (1 + math.exp(-float(self._weights @ x)))
        # Equal-cost threshold. Sparse evidence cannot resolve a scope limit by rehearsal.
        if f.aperture.partial and (
            p >= 0.5 or not f.domain_support_count or f.aperture.match_count == 0
        ):
            route = "bind_epistemic_limit"
        elif p >= 0.5:
            route = "verify_in_workshop"
        else:
            route = "direct"
        return Prediction(p, route), x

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
        forecast, x = self._forecast(features)
        label = outcome.error
        if label is None:
            return forecast
        p = forecast.p_error
        residual = int(label) - p
        self._loss += residual**2
        self._residuals[min(int(p * _BINS), _BINS - 1)] += residual
        step = 0.15 / math.sqrt(1 + self._trials / 100)
        self._weights += step * residual * x
        self._ema += 0.05 * (int(label) - self._ema)
        self._trials += 1
        self._last_seq = seq
        return forecast

    def save_state(self) -> bytes:
        """Caller owns disk I/O. No examples, evidence text or executable objects are serialized."""
        data = _STATE.pack(
            _VERSION,
            self._trials,
            self._last_seq,
            self._loss,
            self._ema,
            *self._weights,
            *self._residuals,
        )
        return data + sha256(data).digest()

    @classmethod
    def load_state(cls, state: bytes) -> CompetenceProprioceptor:
        if type(state) is not bytes or len(state) != _STATE.size + 32:
            raise ValueError("invalid checkpoint size")
        data = state[: _STATE.size]
        if sha256(data).digest() != state[_STATE.size :]:
            raise ValueError("damaged checkpoint")
        version, n, seq, loss, ema, *values = _STATE.unpack(data)
        if (
            version != _VERSION
            or not n <= seq < 2**63
            or not 0 <= loss <= n
            or not 0 <= ema <= 1
            or not all(map(math.isfinite, values))
        ):
            raise ValueError("invalid checkpoint")
        model = cls()
        model._trials, model._last_seq, model._loss, model._ema = n, seq, loss, ema
        model._weights[:] = values[:_PARAMS]
        model._residuals[:] = values[_PARAMS:]
        return model
