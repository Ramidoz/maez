"""Decision 24/27 limb facts. Also staged verbatim as the Jetson wire module.

The receiver owns a durable, per-key high-water mark. Authenticate, then
atomically advance it before consuming. No transport or cognition here.
"""

from dataclasses import dataclass
from datetime import datetime
import hmac
import json
import math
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
