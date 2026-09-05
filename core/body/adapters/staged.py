# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Staged edge bodies — Jetson and Presto, described from code facts only.

These adapters open no transport and receive nothing. They report what the
repository establishes about each device path (attestation ``code_read``),
plus file-level facts about configuration where a file exists. Connection
is ``staged`` (Jetson: a host doorway exists, no durable receipt) or
``unknown`` (Presto: a plain-LAN relay script whose process no instrument
observes). Neither has an action path from Maez's side in v1.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from core.body.contract import make_manifest, make_sensor, now_iso

ADAPTER = "core.body.adapters.staged"

_JETSON_ENV_NAMES = ("MAEZ_JETSON_PRESENCE_SHADOW", "MAEZ_JETSON_FACE_FACTS_SHADOW", "MAEZ_JETSON_DEVICE_TOKEN")


def _env_names_present(path: Path) -> dict[str, str | None]:
    """Names and non-secret values from an env file; secrets are presence-only."""
    out: dict[str, str | None] = {n: None for n in _JETSON_ENV_NAMES}
    if not path.exists():
        return out
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        if k in out:
            out[k] = "[present]" if "TOKEN" in k else v.strip()
    return out


class StagedAdapter:
    def __init__(self, *, body_id: str, build: Callable[[datetime], dict], now: Callable[[], datetime] | None = None) -> None:
        self.body_id = body_id
        self._build = build
        self._now = now or (lambda: datetime.now(timezone.utc))

    def probe(self, capability_id: str) -> bool:
        return False  # nothing is wired from the host side

    def events(self, *, since_sequence: int = 0) -> list[dict]:
        return []  # no durable receipts exist for either device

    def state(self) -> dict:
        return dict(self.manifest()["availability"])

    def manifest(self) -> dict:
        return self._build(self._now())

    # ── Jetson ──────────────────────────────────────────────────────────
    @classmethod
    def jetson(cls, *, env_file: Path | str | None = None, now=None) -> "StagedAdapter":
        env_path = Path(env_file) if env_file is not None else Path.home() / ".config" / "maez" / "model.env"

        def build(at: datetime) -> dict:
            env = _env_names_present(env_path)
            notes = [
                "host doorway: POST /api/v1/presence/jetson/intake and /perception/jetson/face_facts (device token; behind shadow flags)",
                "store: in-memory JetsonPresenceStore; stale label reads as unknown, never absent; no reader into cognition",
                "no durable intake receipt exists, so last_seen is unknown from here",
                f"env file {env_path.name}: " + ", ".join(f"{k}={'absent' if v is None else v}" for k, v in env.items()),
            ]
            return make_manifest(
                body_id="jetson_presence", instance_id=None, adapter=ADAPTER, adapter_kind="edge_device",
                connection={"state": "staged", "transport": "unknown", "auth": "device_token", "last_seen_at": None,
                            "last_seen_age_s": None, "sequence_last": None, "replay_protection": False},
                capabilities=[],
                sensors=[
                    make_sensor(sensor_id="owner_present", event_kinds=["owner_presence.observed"], state="unknown", coverage="unknown"),
                    make_sensor(sensor_id="face_facts", event_kinds=["sensor_state.changed"], state="unknown", coverage="unknown"),
                ],
                proprioception={"observed_at": None, "facts": {}, "services": []},
                actions=[],
                results={"sink": None, "fields": []},
                availability={"state": "staged", "since": None, "reason": "doorway exists; no durable receipt; no cognition reader"},
                quarantine={"consent_state": "shadow_flags", "auditable_by": "owner", "dyadic_only": True,
                            "pause_path": "unset MAEZ_JETSON_PRESENCE_SHADOW / MAEZ_JETSON_FACE_FACTS_SHADOW and restart maez-web",
                            "rollback_path": "same", "enabled_until": None},
                provenance={"manifest_built_by": ADAPTER, "built_at": now_iso(at),
                            "sources": ["devices/jetson_presence", "core/body/jetson_presence.py", "skills/web_interface.py intake routes", env_path.name],
                            "attestation": "code_read"},
                notes=notes,
            )

        return cls(body_id="jetson_presence", build=build, now=now)

    # ── Presto ──────────────────────────────────────────────────────────
    @classmethod
    def presto(cls, *, device_manifest: Path | str | None = None, now=None) -> "StagedAdapter":
        if device_manifest is None:
            from core.infra import paths as _paths

            dm = _paths.home() / "hardware" / "presto" / "device_manifest.json"
        else:
            dm = Path(device_manifest)

        def build(at: datetime) -> dict:
            notes = [
                "registered peripheral limb (ADR 0029): display + LEDs, effector only",
                "relay hardware/presto/body_state_server.py serves /body-state over plain LAN and derives a mode from thresholds",
                "relay process is not observed by any instrument; the device pulls, Maez has no action path to it",
                f"device_manifest.json: {'present' if dm.exists() else 'absent'} at {dm}",
            ]
            return make_manifest(
                body_id="presto", instance_id=None, adapter=ADAPTER, adapter_kind="edge_device",
                connection={"state": "unknown", "transport": "lan_plain", "auth": "none", "last_seen_at": None,
                            "last_seen_age_s": None, "sequence_last": None, "replay_protection": False},
                capabilities=[], sensors=[],
                proprioception={"observed_at": None, "facts": {}, "services": []},
                actions=[],
                results={"sink": None, "fields": []},
                availability={"state": "unknown", "since": None, "reason": "no instrument observes the relay or the device"},
                quarantine={"consent_state": "grandfathered_v1", "auditable_by": "owner", "dyadic_only": True,
                            "pause_path": "stop the relay script", "rollback_path": "stop the relay script", "enabled_until": None},
                provenance={"manifest_built_by": ADAPTER, "built_at": now_iso(at),
                            "sources": ["hardware/presto/device_manifest.json", "hardware/presto/body_state_server.py", "hardware/presto/bridge.py"],
                            "attestation": "code_read"},
                notes=notes,
            )

        return cls(body_id="presto", build=build, now=now)
