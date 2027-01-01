"""Offline physical encoding cues only (Decision 24, ADR 0029).

One caller supplies native measurements and BOOTTIME. No I/O on step, wire
registration, host decisions, or clock reads. A shock is observable immediately.
Only subsequent evidence can establish a new baseline or a return to the old one.
"""

from dataclasses import dataclass
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Literal, TypedDict


SCHEMA_VERSION = "jetson_innovation.v0"
_STATE_VERSION = "jetson_innovation_state.v2"
_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")
_ENVELOPE_CHANNEL_LIMIT = 64  # Protocol bound, independent of a filter's smaller local budget.
# Winsorize only the reported standardized residual. Even a full-width
# singular observation contributes at most 64 * 64² to joint energy.
# Detection retains the native signed error.
_MAX_Z = 64.0


class InnovationEnvelope(TypedDict):
    schema_version: str
    provenance: Literal["SENSED"]
    boot_id: str
    seq: int
    ts_boottime: float
    channel_residuals: dict[str, float]
    joint_innovation: float
    event_kind: Literal["impulse", "regime_shift", "recovery"]
    baseline_shift_summary: dict[str, float]
    state_sha256: str


def _canonical(obj):
    return json.dumps(obj, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def _digest(state):
    return hashlib.sha256(_canonical(state)).hexdigest()


def _number(value, bound=1e100):
    # Same finite input domain as wire.number. Leave room for products in float64.
    return type(value) in (int, float) and -bound < value < bound


def _valid_boot_id(value):
    # Match wire._boot_id without importing the deployed package.
    return type(value) is str and _NAME.fullmatch(value) is not None


def _deltas(data):
    return (
        type(data) is dict
        and len(data) <= _ENVELOPE_CHANNEL_LIMIT
        and all(
            type(k) is str and _NAME.fullmatch(k) and _number(v, 1e101) for k, v in data.items()
        )
    )


def sign_innovation(event: InnovationEnvelope, key: bytes) -> str:
    """Detached HMAC for a local cue. Use a dedicated key, never the state digest."""
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("dedicated key of at least 32 bytes required")
    if (
        type(event) is not dict
        or event.keys() != InnovationEnvelope.__annotations__.keys()
        or event["schema_version"] != SCHEMA_VERSION
        or event["provenance"] != "SENSED"
        or not _valid_boot_id(event["boot_id"])
        or type(event["seq"]) is not int
        or not 0 < event["seq"] < 2**63
        or not _number(event["ts_boottime"])
        or event["ts_boottime"] < 0
        or not _number(event["joint_innovation"], sys.float_info.max)
        or event["joint_innovation"] < 0
        or event["event_kind"] not in ("impulse", "regime_shift", "recovery")
        or not event["channel_residuals"]
        or not _deltas(event["channel_residuals"])
        or not _deltas(event["baseline_shift_summary"])
        or not event["baseline_shift_summary"].keys() <= event["channel_residuals"].keys()
        or bool(event["baseline_shift_summary"]) != (event["event_kind"] != "impulse")
        or type(event["state_sha256"]) is not str
        or not re.fullmatch(r"[0-9a-f]{64}", event["state_sha256"])
    ):
        raise ValueError("invalid innovation envelope")
    return hmac.digest(key, _canonical(event), "sha256").hex()


def verify_innovation(
    envelope: InnovationEnvelope,
    signature: str,
    key: bytes,
    *,
    expected_boot_id: str | None = None,
    last_seq: int | None = None,
) -> bool:
    """Authenticate a cue. For replay protection supply both trusted receiver values.

    The receiver must atomically advance its sequence before consuming the cue.
    Omitting both checks authenticates the envelope without establishing freshness.
    """
    if type(signature) is not str or len(signature) != 64 or not signature.isascii():
        return False
    try:
        expected = sign_innovation(envelope, key)
    except ValueError:
        return False
    if not hmac.compare_digest(signature, expected):
        return False
    if expected_boot_id is not None and (
        not _valid_boot_id(expected_boot_id)
        or not hmac.compare_digest(envelope["boot_id"], expected_boot_id)
    ):
        return False
    return last_seq is None or (type(last_seq) is int and 0 <= last_seq < envelope["seq"])


@dataclass
class _Channel:
    level: float
    previous: float
    seen: int
    pairs: int = 0
    support: int = 1
    power: float = 0.0
    cross: float = 0.0
    rho: float = 0.0
    variance: float = 0.0
    quantum: float = 0.0
    excursion: float = 0.0
    excursion_support: int = 0
    tail_mass: float = 0.0
    tail_excess: float = 0.0
    up: float = 0.0
    down: float = 0.0
    pending: float | None = None
    origin: float | None = None
    origin_limit: float = 0.0

    def reset_lag(self, value):
        self.previous = value
        self.up = self.down = 0.0
        self.pending = None

    def _observe_excursion(self, distance, horizon):
        # After a flat start or a change in resolution, every toggle may
        # look like a shock. Require repeated spans on a common grid
        # and sqrt(horizon) supporting observations. Allow for rounding
        # when subtracting sensor values with a large common offset.
        if self.excursion:
            small, large = sorted((distance, self.excursion))
            tolerance = 2 * max(math.ulp(self.level), math.ulp(large))
            if abs(math.remainder(large, small)) <= tolerance:
                self.excursion = small
                self.excursion_support = min(self.seen, self.excursion_support + self.support)
                if self.excursion_support >= math.sqrt(horizon):
                    self.quantum = small
                    self.excursion = 0.0
                    self.excursion_support = 0
                return
        self.excursion = distance
        self.excursion_support = self.support

    def _learn(self, value, error, scale, horizon):
        # Refine the step on accepted adjacent readings. Held onsets
        # replace the true previous observation with a synthetic lag.
        step = abs(value - self.previous)
        if step and self.pending is None:
            self.quantum = min(self.quantum or step, step)
            self.excursion = 0.0
            self.excursion_support = 0
        self.pairs += 1
        gain = 1 / min(self.pairs, horizon)
        lag, delta = self.previous - self.level, value - self.level
        # Symmetric lag-one correlation. |lag * delta| <= mean squared amplitude.
        self.power += gain * ((lag * lag + delta * delta) / 2 - self.power)
        self.cross += gain * (lag * delta - self.cross)
        self.rho = self.cross / self.power if self.power else 0.0
        self.support = min(self.support + 1, horizon)
        self.level += delta / self.support
        self.previous = value
        self.pending = None
        self._noise(error, scale, gain)

    def _noise(self, error, scale, gain):
        self.variance += gain * (error * error - self.variance)
        excess = max(0.0, abs(error) - scale)
        self.tail_mass += gain * ((excess > 0) - self.tail_mass)
        self.tail_excess += gain * (excess - self.tail_excess)

    def _shift(self, value, limit, horizon):
        old = self.level
        # Use the two confirming readings to avoid anchoring to a single extreme.
        first = self.pending if self.pending is not None else self.previous
        # Exclude the initial shock. Later moves from a settled plateau
        # can teach resolution even if the original level never returns.
        if self.origin is not None and first == value and value != old:
            self._observe_excursion(abs(value - old), horizon)
        self.level = (first + value) / 2
        # Only two readings support this center. Keep the much better
        # supported noise and AR estimates while refining the new level.
        self.support = 2
        # A long quiet regime can shrink today's uncertainty far below the
        # resolution at which we learned the original operating point.
        returning = False
        if self.origin is not None:
            distance = abs(self.level - self.origin)
            returning = distance <= max(limit, self.origin_limit) and distance < min(
                abs(old - self.origin), abs(self.level - old)
            )
        if returning:
            self.origin = None
            self.origin_limit = 0.0
        elif self.origin is None:
            self.origin = old
            self.origin_limit = limit
        self.reset_lag(value)
        return ("recovery" if returning else "regime_shift"), self.level - old

    def observe(self, value, width, horizon, warmup_pairs):
        prediction = self.level + self.rho * (self.previous - self.level)
        error = value - prediction
        rms = max(math.sqrt(self.variance), math.ulp(self.level))
        # Allow two resolution steps at each end of a difference. Flat
        # samples cannot shrink this floor or accumulate CUSUM evidence.
        scale = max(rms, 4 * self.quantum)
        z = min(abs(error) / scale, _MAX_Z)
        if self.pairs >= warmup_pairs:
            # Estimate the upper quantile from an exponential fit to excesses
            # above the prior RMS. Target one exceedance per horizon across
            # active coordinates. Both the frequency and excess are learned.
            mass = self.tail_mass
            # Shrink sparse excess estimates toward zero until sqrt(horizon)
            # tail observations. A lone spike cannot calibrate the entire tail.
            excess = self.tail_excess / max(mass, 1 / math.sqrt(horizon))
            limit = scale + excess * math.log1p(mass * horizon * width)
            shock = abs(error) > limit
            if self.pending is not None:
                onset = self.pending - self.level
                gain = 1 / min(self.pairs, horizon)
                if shock and (onset > 0) == (error > 0):
                    # Differencing removes the common step from the noise estimate.
                    self._noise((value - self.pending) / math.sqrt(2), rms, gain)
                    return (error, z * z, *self._shift(value, limit, horizon))
                if not self.quantum and value == self.level and onset:
                    self._observe_excursion(abs(onset), horizon)
                # A rejected onset still teaches us about tails. Bound its
                # influence once a formerly constant channel has a noise scale.
                self._noise(min(abs(onset), limit) if self.variance else onset, rms, gain)
            if shock:
                # Hold the level and lag until the next sample disambiguates.
                self.reset_lag(self.level)
                self.pending = value
                return error, z * z, "impulse", None

            # Two-sided Page CUSUM for smaller persistent displacements.
            # Require one allowance of clearance beyond the learned tail.
            self.up = max(0.0, self.up + error - scale)
            self.down = max(0.0, self.down - error - scale)
            if max(self.up, self.down) > limit + scale:
                return (error, z * z, *self._shift(value, limit, horizon))
        self._learn(value, error, rms, horizon)
        return error, z * z, None, None

    @classmethod
    def restore(cls, row, ticks, horizon):
        if (
            type(row) is not dict
            or row.keys() != cls.__annotations__.keys()
            or type(row["seen"]) is not int
            or not 0 < row["seen"] <= ticks
            or type(row["pairs"]) is not int
            or not 0 <= row["pairs"] < row["seen"]
            or type(row["support"]) is not int
            or not 1 <= row["support"] <= min(row["seen"], horizon)
        ):
            raise ValueError("invalid channel")
        for key, value in row.items():
            if key in ("pending", "origin") and value is None:
                continue
            if key in ("level", "previous", "origin", "pending"):
                valid = _number(value)
            elif key in ("variance", "power", "cross"):
                valid = _number(value, 1e202)
            else:
                valid = _number(value, 1e103)
            if not valid:
                raise ValueError("invalid channel moment")
        ch = cls(**row)
        if (
            not 0 <= ch.quantum < 2e100
            or not 0 <= ch.excursion < 2e100
            or type(ch.excursion_support) is not int
            or (
                not 2 <= ch.excursion_support <= min(ch.seen, horizon)
                if ch.excursion
                else ch.excursion_support != 0
            )
            or ((ch.quantum or ch.excursion) and not ch.pairs)
            or min(ch.variance, ch.power, ch.tail_excess, ch.up, ch.down, ch.origin_limit) < 0
            or (ch.origin is None) != (ch.origin_limit == 0)
            or abs(ch.cross) > ch.power
            or ch.rho != (ch.cross / ch.power if ch.power else 0.0)
            or not 0 <= ch.tail_mass <= 1
        ):
            raise ValueError("invalid estimator")
        return ch


class EdgeInnovationFilter:
    """Bounded AR(1) predictors with one shared emission budget.

    step returns at most one cue. Residuals and confirmed level deltas keep
    native units. Joint innovation is the sum of squared prior standardized
    residuals, clipped per coordinate before squaring. Sequence counts emitted cues.

    Calibration defaults to a quarter horizon of adjacent pairs. Missing values
    break adjacency without erasing the learned fit. Supply a distinct boot_id
    for each boot when crossing boots. The default is for single-boot use only.
    Sign cues separately with sign_innovation. Checkpoint with save and load.
    """

    MAX_CHANNELS = _ENVELOPE_CHANNEL_LIMIT

    def __init__(
        self,
        *,
        horizon: int = 256,
        warmup_pairs: int | None = None,
        burst: float = 4.0,
        max_channels: int = MAX_CHANNELS,
        boot_id: str = "single-boot",
    ):
        if type(horizon) is not int or not 4 <= horizon < 2**63:
            raise ValueError("horizon must support at least one warmup pair per quarter")
        if warmup_pairs is None:
            warmup_pairs = horizon // 4
        if type(warmup_pairs) is not int or not 1 <= warmup_pairs <= horizon:
            raise ValueError("warmup_pairs must be between one and the horizon")
        # A token must be spendable and subtracting one must change the balance.
        if not _number(burst) or not 1 <= burst <= 2**53:
            raise ValueError("invalid burst capacity")
        if type(max_channels) is not int or not 1 <= max_channels <= self.MAX_CHANNELS:
            raise ValueError("invalid channel capacity")
        if not _valid_boot_id(boot_id):
            raise ValueError("invalid boot_id")
        self.horizon = horizon
        self.warmup_pairs = warmup_pairs
        self.burst = float(burst)
        self.max_channels = max_channels
        self.boot_id = boot_id
        self.channels = {}
        self.ticks = self.seq = self.suppressed = 0
        self.tokens = self.burst
        self.pressure = self.interval = 0.0
        self.last_time = None

    def _admit(self, now, candidate):
        # Learn the source cadence and *offered* load, including drops.
        # A time jump never buys a burst. A clock reset earns no credit.
        fast = math.sqrt(self.horizon)
        if self.last_time is not None and now > self.last_time:
            dt = now - self.last_time
            if not self.interval:
                self.interval = dt
            elapsed = min(1.0, dt / self.interval)
            # Bound relative influence so a long sleep cannot starve later ticks.
            self.interval += (dt - self.interval) * min(1.0, self.interval / dt) / fast
            cost = fast + self.horizon * self.pressure
            self.tokens = min(self.burst, self.tokens + elapsed / cost)
        self.last_time = now
        self.pressure += (candidate - self.pressure) / fast
        if not candidate:
            return False
        if self.tokens < 1:
            self.suppressed += 1
            return False
        self.tokens -= 1
        self.seq += 1
        return True

    def step(
        self, values: dict, ts_boottime: float, *, boot_id: str | None = None
    ) -> InnovationEnvelope | None:
        """Ignore duplicates within a boot. A new boot or clock rollback breaks adjacency."""
        if not _number(ts_boottime) or ts_boottime < 0:
            raise ValueError("expected nonnegative BOOTTIME")
        if boot_id is not None and not _valid_boot_id(boot_id):
            raise ValueError("invalid boot_id")
        new_boot = boot_id is not None and boot_id != self.boot_id
        if new_boot:
            self.boot_id = boot_id
            self.last_time = None  # No refill across incomparable BOOTTIME clocks.
        if ts_boottime == self.last_time:
            return None
        reset = new_boot or (self.last_time is not None and ts_boottime < self.last_time)
        names = sorted(
            k for k, v in values.items() if type(k) is str and _NAME.fullmatch(k) and _number(v)
        )
        if len(names) > self.max_channels:
            # Existing coordinates win over new discoveries, with lexical ties.
            names.sort(key=lambda name: name not in self.channels)
            del names[self.max_channels :]
        self.ticks += 1
        if not names:
            # Record this gap once, without granting credit or training on silence.
            self.last_time = float(ts_boottime)
            return None
        residuals, shifts = {}, {}
        energy = 0.0
        kinds = set()
        for name in names:
            value = float(values[name])
            channel = self.channels.get(name)
            if channel is None:
                self.channels[name] = _Channel(value, value, self.ticks)
                continue
            adjacent = channel.seen == self.ticks - 1
            channel.seen = self.ticks
            if reset or not adjacent:
                channel.reset_lag(value)
                continue
            error, squared, kind, delta = channel.observe(
                value, len(names), self.horizon, self.warmup_pairs
            )
            residuals[name] = error
            energy += squared
            if kind:
                kinds.add(kind)
            if delta is not None:
                shifts[name] = delta

        # Retain intermittent sensors. Reclaim oldest inactive slots on churn.
        if len(self.channels) > self.max_channels:
            ordered = sorted(self.channels, key=lambda k: (self.channels[k].seen, k))
            for name in ordered[: -self.max_channels]:
                del self.channels[name]
        if not self._admit(float(ts_boottime), bool(kinds)):
            return None
        # A confirmed new regime takes precedence over simultaneous returns or onsets.
        kind = next(k for k in ("regime_shift", "recovery", "impulse") if k in kinds)
        return InnovationEnvelope(
            schema_version=SCHEMA_VERSION,
            provenance="SENSED",
            boot_id=self.boot_id,
            seq=self.seq,
            ts_boottime=float(ts_boottime),
            channel_residuals=residuals,
            joint_innovation=energy,
            event_kind=kind,
            baseline_shift_summary=shifts,
            state_sha256=_digest(self.to_state_dict()),
        )

    def to_state_dict(self):
        return dict(
            schema_version=_STATE_VERSION,
            horizon=self.horizon,
            warmup_pairs=self.warmup_pairs,
            burst=self.burst,
            max_channels=self.max_channels,
            boot_id=self.boot_id,
            ticks=self.ticks,
            seq=self.seq,
            suppressed=self.suppressed,
            tokens=self.tokens,
            pressure=self.pressure,
            interval=self.interval,
            last_time=self.last_time,
            channels={name: vars(ch).copy() for name, ch in self.channels.items()},
        )

    @classmethod
    def from_state_dict(cls, state):
        if (
            type(state) is not dict
            or state.get("schema_version") != _STATE_VERSION
            or state.get("warmup_pairs") is None
        ):
            raise ValueError("invalid innovation state")
        model = cls(
            horizon=state.get("horizon"),
            warmup_pairs=state["warmup_pairs"],
            burst=state.get("burst"),
            max_channels=state.get("max_channels"),
            boot_id=state.get("boot_id"),
        )
        if (
            state.keys() != model.to_state_dict().keys()
            or type(state["channels"]) is not dict
            or len(state["channels"]) > model.max_channels
        ):
            raise ValueError("invalid innovation state")
        for key in ("ticks", "seq", "suppressed"):
            if type(state[key]) is not int or not 0 <= state[key] < 2**63:
                raise ValueError("invalid counters")
            setattr(model, key, state[key])
        if model.seq + model.suppressed > model.ticks:
            raise ValueError("too many events")
        for key, bound in (("tokens", model.burst), ("pressure", 1), ("interval", 1e100)):
            if not _number(state[key]) or not 0 <= state[key] <= bound:
                raise ValueError("invalid budget")
            setattr(model, key, state[key])
        model.last_time = state["last_time"]
        if model.last_time is not None and not (_number(model.last_time) and model.last_time >= 0):
            raise ValueError("invalid time")
        for name, row in state["channels"].items():
            if type(name) is not str or not _NAME.fullmatch(name):
                raise ValueError("invalid channel name")
            model.channels[name] = _Channel.restore(row, model.ticks, model.horizon)
        return model

    def save(self, path):
        """Commit one complete checkpoint, including the directory entry."""
        path = Path(path)
        state = self.to_state_dict()
        data = _canonical({"state": state, "sha256": _digest(state)})
        tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with tmp:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        data = Path(path).read_bytes()
        packet = json.loads(data)
        if (
            type(packet) is not dict
            or packet.keys() != {"state", "sha256"}
            or packet["sha256"] != _digest(packet["state"])
            or data != _canonical(packet)
        ):
            raise ValueError("invalid innovation checkpoint")
        state = packet["state"]
        if type(state) is dict and state.get("schema_version") == "jetson_innovation_state.v1":
            # A rejected checkpoint disables the shadow. Validate the exact
            # legacy layout before dropping its calibration, retaining the
            # same-boot sequence watermark and transmission budget.
            if type(state.get("channels")) is not dict:
                raise ValueError("invalid legacy channels")
            defaults = dict(quantum=0.0, excursion=0.0, excursion_support=0)
            for row in state["channels"].values():
                if type(row) is not dict or row.keys() & defaults.keys():
                    raise ValueError("invalid legacy channel")
                row.update(defaults)
            model = cls.from_state_dict(state | {"schema_version": _STATE_VERSION})
            model.channels.clear()
            return model
        return cls.from_state_dict(state)
