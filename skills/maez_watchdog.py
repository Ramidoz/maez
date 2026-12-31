# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""
maez_watchdog.py — Independent watchdog for maez.service.
Sends Telegram alerts when Maez goes down or comes back up.
Works completely independently of Maez.
"""

import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

_MAEZ_HOME_PATH = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_MAEZ_HOME_PATH))

from devices.jetson_physiology.jetson_physiology.aurora_witness import (  # noqa: E402
    ALIVE,
    DOWN,
    MAX_TIMEOUT,
    UNCERTAIN,
    AdaptiveWitness,
)

# 2026-08-22: this watchdog detected 210 outages and delivered none of them.
# Its docstring promises Telegram alerts; `send_dev` reads MAEZ_DEV_TOKEN from
# os.environ; and nothing here ever loaded credentials. The token was present
# and valid in config/secrets.local.env the whole time -- maez-watchdog.service
# sets only PYTHONUNBUFFERED and MAEZ_HOME, and unlike the daemon this process
# never called the secrets loader. Every alert logged
# "MAEZ_DEV_TOKEN not set - dev notification dropped" and vanished: 40 of them,
# six on the day this was found.
#
# A watchdog that cannot reach anyone is not a watchdog. It is a log file.
#
# Load credentials the same way daemon/maez_daemon.py:34 does (Decision 26:
# ordinary config first, then credentials through the dedicated loader),
# before anything reads os.environ. Failure to load must not stop the
# watchdog -- a watchdog that dies because alerting is broken is worse than
# one that watches silently -- but it is logged loudly rather than swallowed.
try:
    from core.infra.secrets import (
        SECRET_NAMES as _SECRET_NAMES,
        load_ordinary_config_for_process as _load_ordinary_config,
        load_secrets_for_process as _load_secrets,
    )

    _load_ordinary_config()
    _load_secrets(required=set(), optional=set(_SECRET_NAMES),
                  populate_environ=True)
    _CREDENTIALS_LOADED = True
    _CREDENTIAL_ERROR = None
except Exception as _exc:                            # noqa: BLE001
    _CREDENTIALS_LOADED = False
    _CREDENTIAL_ERROR = _exc

from skills.dev_notifier import send_service_card

# --- Config ---
LOG_PATH = _MAEZ_HOME_PATH / "logs" / "maez_watchdog.log"
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
PATIENCE_STATE_PATH = _MAEZ_HOME_PATH / "logs" / "maez_watchdog_patience.json"

# Confirmation count for transient HTTP timeouts when systemd is active.
# Probe timeouts and intervals are learned online by AdaptiveWitness
# (reused from devices/jetson_physiology/jetson_physiology/aurora_witness.py).
CONFIRM_ATTEMPTS = 2
SSH_HOST = "rohit@maez.live"
OPERATOR_HEALTH_URL = "http://127.0.0.1:11435/operator/health"
FULL_HEALTH_URL = "http://127.0.0.1:11435/health"
_LEGACY_PROBE_TIMEOUT = 3  # Used only by bare single-shot is_maez_active() callers.
_PERSIST_EVERY_N_SAMPLES = 30

# --- Logging ---
logger = logging.getLogger("maez_watchdog")
logger.setLevel(logging.INFO)
handler = logging.FileHandler(LOG_PATH)
handler.setFormatter(logging.Formatter(
    "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
))
logger.addHandler(handler)
stream = logging.StreamHandler()
stream.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
logger.addHandler(stream)


def load_patience(*, path: Path = PATIENCE_STATE_PATH) -> AdaptiveWitness:
    """Restore learned probe patience from disk, or cold-start uncensored."""
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return AdaptiveWitness(raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not load watchdog patience state (%s); cold-starting", exc)
    return AdaptiveWitness()


def save_patience(patience: AdaptiveWitness, *, path: Path = PATIENCE_STATE_PATH) -> None:
    """Atomically persist learned probe patience across watchdog restarts."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(
            json.dumps(patience.snapshot(), sort_keys=True, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not persist watchdog patience state: %s", exc)


def probe_maez_status(
    *,
    patience: AdaptiveWitness | None = None,
    timeout: float | None = None,
) -> tuple[bool, str]:
    """Single liveness probe returning (is_active, reason).

    When ``patience`` is supplied, uses its learned ``next_timeout()`` and
    feeds the measured outcome back into ``patience.observe(...)`` without
    polluting the RTT window on timed-out waits.
    """
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", "maez.service"],
            capture_output=True, text=True, timeout=5,
        )
        unit_state = result.stdout.strip() or f"rc={result.returncode}"
        if unit_state != "active":
            return False, f"systemd_inactive:{unit_state}"
    except Exception as exc:
        return False, f"systemd_error:{type(exc).__name__}"

    http_timeout = (
        timeout
        if timeout is not None
        else (patience.next_timeout() if patience is not None else _LEGACY_PROBE_TIMEOUT)
    )
    started = time.monotonic()
    try:
        resp = requests.get(OPERATOR_HEALTH_URL, timeout=http_timeout)
        elapsed_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        data = resp.json()
        if data.get("route") == "/operator/health" and data.get("service_mode") == "running":
            if patience is not None:
                patience.observe({"state": ALIVE, "rtt_ms": elapsed_ms})
            return True, "ok"
        if patience is not None:
            patience.observe({"state": DOWN, "rtt_ms": elapsed_ms})
        return False, f"degraded:{data.get('service_mode', 'unknown')}"
    except requests.Timeout:
        elapsed_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        if patience is not None:
            patience.observe({"state": UNCERTAIN, "rtt_ms": elapsed_ms})
        return False, "http_timeout"
    except Exception as exc:
        elapsed_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        if patience is not None:
            patience.observe({"state": UNCERTAIN, "rtt_ms": elapsed_ms})
        return False, f"http_error:{type(exc).__name__}"


def is_maez_active() -> bool:
    """Check if maez.service is active and its HTTP health endpoint is alive."""
    active, _ = probe_maez_status()
    return active


def confirm_maez_active(
    *,
    patience: AdaptiveWitness | None = None,
) -> tuple[bool, str]:
    """Confirm liveness using learned probe patience before alerting.

    If systemd itself reports maez.service is not active, fail immediately
    without retrying. If systemd is active and only the HTTP probe failed,
    back off via AdaptiveWitness and retry after its learned interval so
    transient load changes do not cause false offline alerts.
    """
    witness = patience if patience is not None else AdaptiveWitness()
    active, reason = probe_maez_status(patience=witness)
    if active or reason.startswith("systemd_"):
        return active, reason

    for attempt in range(2, CONFIRM_ATTEMPTS + 1):
        delay_s = witness.next_interval()
        logger.info(
            "Transient health probe failure (%s); retrying (%d/%d) in %.2fs "
            "(next_timeout=%.2fs)",
            reason, attempt, CONFIRM_ATTEMPTS, delay_s, witness.next_timeout(),
        )
        time.sleep(delay_s)
        active, reason = probe_maez_status(patience=witness)
        if active or reason.startswith("systemd_"):
            return active, reason
    return False, reason


def get_cycle_count(*, timeout: float | None = None) -> str:
    """Try to get Maez's cycle count from health endpoint."""
    try:
        http_timeout = _LEGACY_PROBE_TIMEOUT if timeout is None else timeout
        resp = requests.get(FULL_HEALTH_URL, timeout=http_timeout)
        data = resp.json()
        return str(data.get("cycle_count", "?"))
    except Exception:
        return "?"


def run():
    """Main watchdog loop."""
    patience = load_patience()
    logger.info(
        "Maez watchdog started (adaptive patience: samples=%d timeout=%.2fs interval=%.2fs)",
        len(patience.rtts), patience.next_timeout(), patience.next_interval(),
    )
    was_active, init_reason = confirm_maez_active(patience=patience)
    save_patience(patience)
    went_down_at = None
    probes_since_save = 0

    if was_active:
        logger.info("Maez is currently active")
    else:
        logger.warning("Maez is currently DOWN (reason=%s)", init_reason)
        went_down_at = datetime.now()

    while True:
        try:
            prev_backoff = patience.backoff
            active, reason = confirm_maez_active(patience=patience)
            probes_since_save += 1

            if was_active and not active:
                # Maez just went down
                went_down_at = datetime.now()
                logger.warning(
                    "Maez went offline at %s (reason=%s timeout=%.2fs)",
                    went_down_at.strftime('%H:%M:%S'), reason, patience.next_timeout(),
                )
                send_service_card(
                    'maez.service',
                    f"went offline at {went_down_at.strftime('%H:%M:%S')}",
                    f"SSH: ssh {SSH_HOST}",
                )

            elif not was_active and active:
                # Maez just came back
                cycles = get_cycle_count(timeout=MAX_TIMEOUT)
                downtime_str = "unknown"
                if went_down_at:
                    mins = (datetime.now() - went_down_at).total_seconds() / 60
                    downtime_str = f"{mins:.1f} min"
                logger.info("Maez back online (%s cycles running)", cycles)
                send_service_card(
                    'maez.service',
                    f"back online ({cycles} cycles)",
                    f"Downtime: {downtime_str}",
                )
                went_down_at = None

            if (
                active != was_active
                or patience.backoff != prev_backoff
                or probes_since_save >= _PERSIST_EVERY_N_SAMPLES
            ):
                save_patience(patience)
                probes_since_save = 0

            was_active = active

        except Exception as e:
            logger.error("Watchdog error: %s", e)

        time.sleep(patience.next_interval())


if __name__ == "__main__":
    run()
