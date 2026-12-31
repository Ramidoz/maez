"""Decision 24/27 limb facts. Also staged verbatim as the Jetson wire module.

The receiver owns a durable, per-key high-water mark. Authenticate, then
atomically advance it before consuming. No transport or cognition here.
"""

from dataclasses import dataclass
from datetime import datetime
import hmac
import json
import math
import os
import re

SCHEMA_VERSION = "jetson_physiology.v0"
RAILS = ("VDD_IN", "VDD_CPU_GPU_CV", "VDD_SOC")
ZONES = ("cpu", "gpu", "soc0", "soc1", "soc2", "tj")
CHANNELS = (
    *(r + "_mw" for r in RAILS),
    *(z + "_c" for z in ZONES),
    "fan_pwm",
    "cpu_pct",
    "ram_pct",
    "load1",
)
ALIVE = "aurora_alive"
DOWN = "host_reachable_daemon_down"
UNCERTAIN = "unreachable_uncertain"
_FIELDS = {"schema_version", "seq", "ts", "physiology", "witness"}
_DETAILS = {"boot_time", "last_cycle", "cycle_count", "gpu_temp_c", "watchdog_state"}


@dataclass(frozen=True)
class Reading:
    seq: int
    ts: float
    physiology: dict
    witness: dict | None


def number(x):
    return type(x) in (int, float) and -1e100 < x < 1e100 and math.isfinite(x)


def instant(value):
    """Aurora UTC timestamp in the common Python 3.10+ ISO subset."""
    if type(value) is not str or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{3}(?:[0-9]{3})?)?(?:Z|\+00:00)",
        value,
    ):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def valid_witness(w):
    if type(w) is not dict or w.keys() != _DETAILS | {"state", "observed_at", "rtt_ms"}:
        return False
    if not all(number(w[k]) and w[k] >= 0 for k in ("observed_at", "rtt_ms")):
        return False
    if w["state"] != ALIVE:
        return w["state"] in (DOWN, UNCERTAIN) and all(w[k] is None for k in _DETAILS)
    return (
        instant(w["boot_time"]) is not None
        and (w["last_cycle"] is None or instant(w["last_cycle"]) is not None)
        and type(w["cycle_count"]) is int
        and 0 <= w["cycle_count"] < 2**63
        and w["watchdog_state"] in (None, "observing", "safe_standby")
        and (w["gpu_temp_c"] is None or number(w["gpu_temp_c"]))
    )


def sign_envelope(data, key: bytes):
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("dedicated key of at least 32 bytes required")
    if not (
        type(data) is dict
        and data.keys() == _FIELDS
        and data["schema_version"] == SCHEMA_VERSION
        and type(data["seq"]) is int
        and 0 < data["seq"] < 2**63
        and number(data["ts"])
        and data["ts"] >= 0
        and type(data["physiology"]) is dict
        and data["physiology"].keys() == set(CHANNELS)
        and all(x is None or number(x) for x in data["physiology"].values())
        and (data["witness"] is None or valid_witness(data["witness"]))
    ):
        raise ValueError("invalid physiology envelope")
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return json.loads(raw) | {"signature": hmac.digest(key, raw, "sha256").hex()}


def parse_envelope(raw: object, key: bytes, *, last_seq: int) -> Reading | None:
    if type(raw) is not dict or type(last_seq) is not int or last_seq < 0:
        return None
    data = raw.copy()
    sig = data.pop("signature", None)
    if type(sig) is not str or not sig.isascii() or len(sig) != 64:
        return None
    try:
        verified = sign_envelope(data, key)
    except ValueError:
        return None
    if not hmac.compare_digest(sig, verified.pop("signature")) or verified["seq"] <= last_seq:
        return None
    verified.pop("schema_version")
    return Reading(**verified)


def effective_witness_state(
    reading: Reading | None, *, received_at: float | None, now: float, stale_after: float
) -> str:
    """UTC epoch seconds. Neither delayed delivery nor re-signing renews an observation."""
    if (
        not reading
        or not reading.witness
        or not all(number(x) for x in (received_at, now, stale_after))
    ):
        return "unknown"
    seen = reading.witness["observed_at"]
    if not (seen <= reading.ts <= received_at <= now and stale_after >= 0):
        return "unknown"
    return "stale" if now - seen > stale_after else reading.witness["state"]


def jetson_physiology_shadow_enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag("MAEZ_JETSON_PHYSIOLOGY_SHADOW")


INNOVATION_SCHEMA_VERSION = "jetson_innovation.v0"


def jetson_innovation_shadow_enabled() -> bool:
    # Shared with the standalone Jetson package, which has no core dependencies.
    return os.environ.get("MAEZ_JETSON_INNOVATION_SHADOW") == "1"


def derive_innovation_key(witness_key: bytes) -> bytes:
    """Both ends derive a separate 32-byte v0 signing key from the witness key."""
    if not isinstance(witness_key, bytes) or len(witness_key) < 32:
        raise ValueError("dedicated witness key of at least 32 bytes required")
    return hmac.digest(witness_key, b"maez:jetson_innovation.v0", "sha256")


def verify_innovation_envelope(raw: object, key: bytes) -> tuple[str, dict | None]:
    """Aurora authenticates with the same derived key as Publisher.

    The signature travels alongside the unmodified cue. Only the store can
    establish freshness, under the same write lock as the append.
    """
    from devices.jetson_physiology.jetson_physiology.innovation_filter import verify_innovation

    if type(raw) is not dict or raw.get("schema_version") != INNOVATION_SCHEMA_VERSION:
        return "invalid", None
    event = raw.copy()
    signature = event.pop("signature", None)
    try:
        innovation_key = derive_innovation_key(key)
    except ValueError:
        return "invalid", None
    if not verify_innovation(event, signature, innovation_key):
        return "unauthorized", None
    # The offline filter also accepts arbitrary experimental channel names.
    if not event["channel_residuals"].keys() <= set(CHANNELS):
        return "invalid", None
    return "accepted", event


REPORT_SCHEMA_VERSION = "jetson_physiology.v1"
REPORT_FIELDS = _FIELDS | {
    "boot_id",
    "uptime_s",
    "stale_after_s",
    "witness_model",
    "recent_transitions",
}
MODEL_FIELDS = ("timeout_s", "interval_s", "stale_after_s", "samples", "p50_ms", "p95_ms", "phi")
TRANSITION_FIELDS = (
    "seq",
    "state",
    "observed_at",
    "boot_id",
    "last_boot",
    "boot_changed",
    "outage_start",
    "outage_end",
    "observed_seconds",
    "crossed_session",
)
MAX_TRANSITIONS = 8
MAX_STALE_AFTER_S = 300.0


@dataclass(frozen=True)
class ContinuityReport(Reading):
    boot_id: str
    uptime_s: float
    stale_after_s: float
    witness_model: dict | None
    recent_transitions: list[dict]


def _boot_id(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", value) is not None


def _seq(value):
    return type(value) is int and 0 < value < 2**63


def _nonnegative(value):
    return number(value) and value >= 0


def _horizon(value):
    return number(value) and 0 < value <= MAX_STALE_AFTER_S


def _valid_model(model, horizon):
    if model is None:
        return True
    if type(model) is not dict or model.keys() != set(MODEL_FIELDS):
        return False
    return (
        all(number(model[k]) and model[k] > 0 for k in ("timeout_s", "interval_s", "stale_after_s"))
        and model["stale_after_s"] == horizon
        and type(model["samples"]) is int
        and 0 <= model["samples"] < 2**63
        and all(model[k] is None or _nonnegative(model[k]) for k in ("p50_ms", "p95_ms", "phi"))
    )


def valid_transition(event):
    if type(event) is not dict or event.keys() != set(TRANSITION_FIELDS):
        return False
    if not (
        _seq(event["seq"])
        and event["state"] in (ALIVE, DOWN, UNCERTAIN)
        and _boot_id(event["boot_id"])
        and (event["last_boot"] is None or instant(event["last_boot"]) is not None)
        and type(event["boot_changed"]) is bool
        and type(event["crossed_session"]) is bool
        and _nonnegative(event["observed_at"])
        and all(
            event[k] is None or _nonnegative(event[k])
            for k in ("outage_start", "outage_end", "observed_seconds")
        )
    ):
        return False
    # A wall-clock correction can reverse the endpoints. Only BOOTTIME measures a span.
    start, end = event["outage_start"], event["outage_end"]
    if event["state"] != ALIVE:
        return (
            not event["boot_changed"]
            and start is not None
            and end is None
            and event["observed_seconds"] is None
        )
    if event["last_boot"] is None:
        return False
    if start is None:
        return end is None and event["observed_seconds"] is None
    return end == event["observed_at"]


def sign_report(data, key: bytes):
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("dedicated key of at least 32 bytes required")
    if not (
        type(data) is dict
        and data.keys() == REPORT_FIELDS
        and data["schema_version"] == REPORT_SCHEMA_VERSION
        and _seq(data["seq"])
        and _nonnegative(data["ts"])
        and _boot_id(data["boot_id"])
        and _nonnegative(data["uptime_s"])
        and _horizon(data["stale_after_s"])
        and type(data["physiology"]) is dict
        and data["physiology"].keys() == set(CHANNELS)
        and all(x is None or number(x) for x in data["physiology"].values())
        and (data["witness"] is None or valid_witness(data["witness"]))
        and _valid_model(data["witness_model"], data["stale_after_s"])
        and type(data["recent_transitions"]) is list
        and len(data["recent_transitions"]) <= MAX_TRANSITIONS
        and all(valid_transition(e) for e in data["recent_transitions"])
        and len({e["seq"] for e in data["recent_transitions"]}) == len(data["recent_transitions"])
    ):
        raise ValueError("invalid continuity report")
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return json.loads(raw) | {"signature": hmac.digest(key, raw, "sha256").hex()}


def verify_report(raw: object, key: bytes, *, last_seq: int) -> tuple[str, ContinuityReport | None]:
    """Keep authentication failures distinct from authenticated replays."""
    if type(raw) is not dict or type(last_seq) is not int or last_seq < 0:
        return "invalid", None
    data = raw.copy()
    sig = data.pop("signature", None)
    try:
        verified = sign_report(data, key)
    except ValueError:
        return "invalid", None
    if (
        type(sig) is not str
        or not sig.isascii()
        or not hmac.compare_digest(sig, verified.pop("signature"))
    ):
        return "unauthorized", None
    if verified["seq"] <= last_seq:
        return "replay", None
    verified.pop("schema_version")
    return "accepted", ContinuityReport(**verified)


def parse_report(raw: object, key: bytes, *, last_seq: int) -> ContinuityReport | None:
    return verify_report(raw, key, last_seq=last_seq)[1]


def effective_report_freshness(report: ContinuityReport | None, *, received_at, now) -> str:
    """Age the delivery on the host clock, independently of the limb clock."""
    if not (
        report
        and _horizon(report.stale_after_s)
        and _nonnegative(received_at)
        and _nonnegative(now)
        and now >= received_at
    ):
        return "unknown"
    return "fresh" if now - received_at <= report.stale_after_s else "stale"
