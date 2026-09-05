# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Simulator bodies — the admission ladder's rehearsal rung.

A simulator publishes a full Body v1 manifest and ADR 0029 envelopes, with
every action ``simulated: True, live_path: False`` and every capability's
remote reachability ``unknown``. ``rehearse`` receipts the would-have-been
result and starts nothing. Attestation is ``simulated``; nothing here can be
mistaken for a device claim, and nothing reaches cognition.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable

from core.body.contract import (
    EFFECT_PHYSICAL_ACTUATION,
    EFFECT_READ,
    EVENT_SCHEMA_VERSION,
    make_action,
    make_capability,
    make_manifest,
    make_sensor,
    now_iso,
    remote_unknown,
    telemetry_handle,
)

ADAPTER = "core.body.adapters.simulator"


class SimulatorAdapter:
    def __init__(
        self,
        *,
        body_id: str,
        actions: Iterable[str],
        sensors: Iterable[str],
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.body_id = body_id
        self._actions = list(actions)
        self._sensors = list(sensors)
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._instance_id = "sim_" + hashlib.sha256(body_id.encode("utf-8")).hexdigest()[:10]

    @classmethod
    def reachy_mini(cls, *, now=None) -> "SimulatorAdapter":
        return cls(body_id="reachy_mini_sim", actions=["move_head", "look_at", "antenna_state", "say"],
                   sensors=["camera", "microphone_level"], now=now)

    @classmethod
    def microduck(cls, *, now=None) -> "SimulatorAdapter":
        return cls(body_id="microduck_sim", actions=["quack", "led_state", "wing_flap"],
                   sensors=["button"], now=now)

    # ── protocol ────────────────────────────────────────────────────────
    def probe(self, capability_id: str) -> bool:
        return capability_id in self._actions or capability_id in self._sensors

    def state(self) -> dict:
        return {"state": "simulator", "since": None, "reason": "synthetic adapter; no device"}

    def events(self, *, since_sequence: int = 0) -> list[dict]:
        base = self._now()
        out = []
        seq = 1
        rows = [("body_limb.registered", {"body_id": self.body_id})] + [
            ("sensor_state.changed", {"sensor_id": s, "state": "simulated"}) for s in self._sensors
        ]
        for kind, facts in rows:
            if seq > since_sequence:
                at = (base + timedelta(seconds=seq)).isoformat(timespec="seconds")
                out.append({
                    "event_id": f"{self._instance_id}:{seq}",
                    "schema_version": EVENT_SCHEMA_VERSION,
                    "event_kind": kind,
                    "source_id": self.body_id,
                    "source_instance_id": self._instance_id,
                    "telemetry_handle": telemetry_handle(self.body_id),
                    "observed_at": at,
                    "received_at": at,
                    "ttl_ms": 60_000,
                    "sequence": seq,
                    "confidence": "simulated",
                    "state": "simulated",
                    "retention_class": "ephemeral",
                    "allowed_flow_id": "cockpit_read_only",
                    "facts": dict(facts),
                })
            seq += 1
        return out

    def rehearse(self, action_id: str, params: dict | None = None) -> dict:
        """Receipt a would-have-been action. Executes nothing, requests no authority."""
        known = action_id in self._actions
        return {
            "nomination_pass_id": None,
            "request": {"action_id": action_id, "params": dict(params or {})},
            "authority_decision": "not_requested_simulation",
            "execution_started": False,
            "execution_completed": False,
            "result_status": "simulated" if known else "unknown_action",
            "failure_phase": None if known else "lookup",
            "failure_reason": None if known else f"{action_id} is not an action of {self.body_id}",
            "simulated": True,
            "body_id": self.body_id,
            "at": now_iso(self._now()),
        }

    def manifest(self) -> dict:
        now = self._now()
        caps = [
            make_capability(capability_id=a, cls="effector", effect_class=EFFECT_PHYSICAL_ACTUATION,
                            wired_locally=True, probed_at=now_iso(now), probe="simulator (no device path exists)",
                            authority={"lane": 3, "s7_required": True, "approval_card": True, "ceremony": None},
                            returns="a simulated receipt", constraints="never actuates; live_path is false in v1",
                            direction_enabled=False, live_path=False, remote_reachable=remote_unknown())
            for a in self._actions
        ] + [
            make_capability(capability_id=s, cls="sensor", effect_class=EFFECT_READ,
                            wired_locally=True, probed_at=now_iso(now), probe="simulator (synthetic events)",
                            authority={"lane": 0, "s7_required": False, "approval_card": False, "ceremony": None},
                            returns="synthetic envelope events", constraints="no device; confidence is 'simulated'",
                            direction_enabled=True, live_path=False, remote_reachable=remote_unknown())
            for s in self._sensors
        ]
        actions = [make_action(action_id=a, lane=3, requires="approval card + S7 grant (would be)", s7=True,
                               live_path=False, simulated=True, effect_class=EFFECT_PHYSICAL_ACTUATION) for a in self._actions]
        sensors = [make_sensor(sensor_id=s, event_kinds=["sensor_state.changed"], state="simulated", coverage="complete",
                               segment_id=self._instance_id, sink=None) for s in self._sensors]
        return make_manifest(
            body_id=self.body_id, instance_id=self._instance_id, adapter=ADAPTER, adapter_kind="simulator",
            connection={"state": "simulator", "transport": "in_process", "auth": "none", "last_seen_at": now_iso(now),
                        "last_seen_age_s": 0, "sequence_last": len(self._sensors) + 1, "replay_protection": False},
            capabilities=caps, sensors=sensors,
            proprioception={"observed_at": now_iso(now), "facts": {"simulated": True}, "services": []},
            actions=actions,
            results={"sink": None, "fields": ["authority_decision", "execution_started", "execution_completed", "result_status", "failure_phase", "failure_reason", "simulated"]},
            availability=self.state(),
            quarantine={"consent_state": "simulated", "auditable_by": "owner", "dyadic_only": True,
                        "pause_path": "drop the adapter", "rollback_path": "drop the adapter", "enabled_until": None},
            provenance={"manifest_built_by": ADAPTER, "built_at": now_iso(now), "sources": ["synthetic"], "attestation": "simulated"},
            notes=["simulator: every action is simulated with live_path false; nothing reaches a device or cognition"],
        )
