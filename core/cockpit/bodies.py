# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Owner-facing Bodies read model — every adapter's manifest, validated, side by side.

Read-only. A failing adapter yields a body whose connection is ``unknown``
with the error class recorded; it never raises and never hides a body.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Iterable

from core.body.contract import (
    ATTESTATIONS,
    AVAILABILITY_STATES,
    CONNECTION_STATES,
    SCHEMA_VERSION,
    now_iso,
    telemetry_handle,
    validate_manifest,
)

KIND = "cockpit_v3_bodies"

STANDING_LEGEND = {
    "witnessed": "the adapter read a record or ran a local probe",
    "derived": "computed from those reads by the rule the row states",
    "unknown": "no instrument observes it; rendered as unknown, never as fine",
}


def default_adapters() -> list:
    from core.body.adapters.linux_host import LinuxHostAdapter
    from core.body.adapters.simulator import SimulatorAdapter
    from core.body.adapters.staged import StagedAdapter

    return [
        LinuxHostAdapter(),
        StagedAdapter.jetson(),
        StagedAdapter.presto(),
        SimulatorAdapter.reachy_mini(),
        SimulatorAdapter.microduck(),
    ]


def _placeholder(body_id: str, exc: BaseException, at: datetime) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "identity": {"body_id": body_id, "telemetry_handle": telemetry_handle(body_id), "instance_id": None,
                     "adapter": type(exc).__module__, "adapter_kind": "staged"},
        "connection": {"state": "unknown", "transport": "unknown", "auth": "unknown", "last_seen_at": None,
                       "last_seen_age_s": None, "sequence_last": None, "replay_protection": False},
        "capabilities": [], "sensors": [], "proprioception": {"observed_at": None, "facts": {}, "services": []},
        "actions": [], "results": {"sink": None, "fields": []},
        "availability": {"state": "unknown", "since": None, "reason": "adapter raised"},
        "quarantine": {"consent_state": "unknown", "auditable_by": "owner", "dyadic_only": True,
                       "pause_path": None, "rollback_path": None, "enabled_until": None},
        "provenance": {"manifest_built_by": "core.cockpit.bodies", "built_at": now_iso(at), "sources": [], "attestation": "unknown"},
        "notes": [],
        "adapter_error": f"{exc.__class__.__name__}: {str(exc)[:160]}",
        "validation_errors": [],
    }


def build_bodies(adapters: Iterable | None = None, *, now: Callable[[], datetime] | None = None) -> dict:
    at = (now or (lambda: datetime.now(timezone.utc)))()
    bodies = []
    for adapter in (adapters if adapters is not None else default_adapters()):
        body_id = str(getattr(adapter, "body_id", "unknown_body"))
        try:
            m = adapter.manifest()
            m = dict(m)
            m["validation_errors"] = validate_manifest(m)
            m.setdefault("adapter_error", None)
        except Exception as exc:  # a broken adapter is reported, never hidden
            m = _placeholder(body_id, exc, at)
        bodies.append(m)
    return {
        "kind": KIND,
        "built_at": now_iso(at),
        "bodies": bodies,
        "vocabulary": {
            "connection_states": list(CONNECTION_STATES),
            "availability_states": list(AVAILABILITY_STATES),
            "attestations": list(ATTESTATIONS),
        },
        "standing_legend": dict(STANDING_LEGEND),
        "rules": [
            "wired_locally is what a local probe established; remote_reachable is what a dated external exchange established; a probe never sets remote_reachable",
            "every physical_actuation capability or action carries live_path=false in v1",
            "attestation says how a claim was established (host_verified, device_asserted, code_read, simulated, unknown); it is evidence origin, not a judgement about Maez",
            "no body here is admitted to live cognition; this is an owner-facing description",
        ],
    }
