# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Body v1 — the machinery contract for a body, and nothing about its meaning.

Owner ruling (2026-08-27, surface registry): "Our job is to just provide the
body. Let it run loops or whatever to understand what each part of it is."
So a manifest here carries IDENTITY, CONNECTION, CAPABILITIES, SENSORS,
PROPRIOCEPTION, ACTIONS, AVAILABILITY, QUARANTINE and ATTESTATION. It
carries no description, purpose, role, meaning or affordance, and
``validate_manifest`` refuses any such key anywhere in the document.

Inherited, not invented:

- ADR 0029 (Body Topology): three body classes, the Body Bus envelope, the
  state vocabulary, capability quarantine fields, transport baseline.
- ADR 0027 (x5 body state): mechanical service vocabulary
  (``service_responsive / service_unresponsive / service_unknown``), never
  health words.
- ``core.cognition.capability_manifest``: effect classes; a capability is
  described truthfully or not at all; a probe exercises the local path and
  STOPS BEFORE EGRESS.

Two rules the owner pinned on 2026-09-05:

- ``wired_locally`` is what a local probe can establish. ``remote_reachable``
  is what an actual, dated exchange with the outside established. A probe
  can never set the second. Default ``unknown``.
- ``provenance.attestation`` says HOW a claim was established
  (``host_verified``, ``device_asserted``, ``code_read``, ``simulated``,
  ``unknown``). It is not a trust judgement and the word ``trust`` is not a
  contract field.

And the standing limit: every ``physical_actuation`` capability or action
carries ``live_path: False``. Nothing in this module admits a body to live
cognition; it describes bodies to the owner.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol

from core.cognition.capability_manifest import (
    EFFECT_COMPUTE,
    EFFECT_EXTERNAL_COMMUNICATION,
    EFFECT_PHYSICAL_ACTUATION,
    EFFECT_READ,
    EFFECT_WRITE,
)

SCHEMA_VERSION = "body.v1"
EVENT_SCHEMA_VERSION = "body_event.v1"

ADAPTER_KINDS = ("host", "edge_device", "simulator", "staged")
CONNECTION_STATES = ("connected", "disconnected", "staged", "simulator", "not_admitted", "rejected", "unknown")
TRANSPORTS = ("in_process", "loopback", "authenticated_private", "serial", "lan_plain", "none", "unknown")
AUTHS = ("none", "device_token", "signed_envelope", "mutual_tls", "unknown")
CAPABILITY_CLASSES = ("sensor", "effector", "witness")
EFFECT_CLASSES = (EFFECT_READ, EFFECT_WRITE, EFFECT_EXTERNAL_COMMUNICATION, EFFECT_PHYSICAL_ACTUATION, EFFECT_COMPUTE, "unclassified")
# ADR 0029 state vocabulary plus the admission-ladder states a body can sit in.
AVAILABILITY_STATES = ("connected", "disabled", "unavailable", "stale", "unknown", "conflicting", "rejected", "simulator", "staged", "not_admitted")
SENSOR_STATES = ("available", "disabled", "unavailable", "stale", "unknown", "conflicting", "rejected", "simulated")
SERVICE_STATES = ("service_responsive", "service_unresponsive", "service_unknown", "not_configured")
REMOTE_STATES = ("unknown", "witnessed", "failed")
ATTESTATIONS = ("host_verified", "device_asserted", "code_read", "simulated", "unknown")
CONFIDENCES = ("none", "low", "medium", "high", "simulated")
EVENT_STATES = ("available", "disabled", "unavailable", "stale", "unknown", "conflicting", "rejected", "simulated")

# ADR 0029 candidate first event families. Closed; a new kind is a new ADR line.
EVENT_KINDS = (
    "body_limb.registered",
    "body_limb.unavailable",
    "owner_presence.observed",
    "sensor_state.changed",
    "body_bus.event_rejected",
)

# ADR 0029 mandatory envelope (BT-CX-5). ``ttl_ms`` stands for "expires_at or ttl_ms".
ENVELOPE_FIELDS = (
    "event_id", "schema_version", "event_kind", "source_id", "source_instance_id",
    "telemetry_handle", "observed_at", "received_at", "ttl_ms", "sequence",
    "confidence", "state", "retention_class", "allowed_flow_id", "facts",
)

# Meaning is not machinery. Refused anywhere in a manifest, at any depth.
FORBIDDEN_FIELDS = frozenset({
    "description", "purpose", "meaning", "role", "display_name", "group",
    "category", "modality", "affordance", "trust",
})

_TOP_LEVEL = (
    "schema_version", "identity", "connection", "capabilities", "sensors",
    "proprioception", "actions", "results", "availability", "quarantine",
    "provenance", "notes",
)
_QUARANTINE_FIELDS = ("consent_state", "auditable_by", "dyadic_only", "pause_path", "rollback_path", "enabled_until")

_TELEMETRY_BASIS = "body.v1|body_id:"


def telemetry_handle(body_id: str) -> str:
    """Content-free, deterministic handle for logs and metrics (ADR 0029 dual-form ids)."""
    return hashlib.sha256((_TELEMETRY_BASIS + str(body_id)).encode("utf-8")).hexdigest()


def service_handle(name: str, kind: str = "service") -> str:
    """ADR 0027 basis: a typed-handle hash, never a host fingerprint."""
    basis = f"x5.body_state.service.v1|service_name:{name}|kind:{kind}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


def now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")


# ── builders (plain dicts: the contract is the document, not the class) ─────


def remote_unknown() -> dict:
    return {"state": "unknown", "witnessed_at": None, "witness": None}


def make_capability(
    *,
    capability_id: str,
    cls: str,
    effect_class: str,
    wired_locally: bool,
    probed_at: str | None,
    probe: str,
    authority: Mapping[str, Any],
    returns: str = "",
    constraints: str = "",
    direction_enabled: bool = True,
    live_path: bool,
    remote_reachable: Mapping[str, Any] | None = None,
) -> dict:
    return {
        "capability_id": capability_id,
        "class": cls,
        "effect_class": effect_class,
        "wired_locally": bool(wired_locally),
        "probed_at": probed_at,
        "probe": probe,
        "remote_reachable": dict(remote_reachable) if remote_reachable else remote_unknown(),
        "authority": dict(authority),
        "returns": returns,
        "constraints": constraints,
        "direction_enabled": bool(direction_enabled),
        "live_path": bool(live_path),
    }


def make_action(*, action_id: str, lane: int, requires: str, s7: bool, live_path: bool, simulated: bool, effect_class: str = "unclassified") -> dict:
    return {
        "action_id": action_id,
        "lane": int(lane),
        "requires": requires,
        "s7": bool(s7),
        "live_path": bool(live_path),
        "simulated": bool(simulated),
        "effect_class": effect_class,
    }


def make_sensor(*, sensor_id: str, event_kinds: Iterable[str], state: str, coverage: str = "unknown", segment_id: str | None = None, sink: str | None = None) -> dict:
    return {
        "sensor_id": sensor_id,
        "event_kinds": list(event_kinds),
        "segment_id": segment_id,
        "state": state,
        "coverage": coverage,
        "sink": sink,
    }


def make_manifest(
    *,
    body_id: str,
    instance_id: str | None,
    adapter: str,
    adapter_kind: str,
    connection: Mapping[str, Any],
    capabilities: Iterable[Mapping[str, Any]],
    sensors: Iterable[Mapping[str, Any]],
    proprioception: Mapping[str, Any],
    actions: Iterable[Mapping[str, Any]],
    results: Mapping[str, Any],
    availability: Mapping[str, Any],
    quarantine: Mapping[str, Any],
    provenance: Mapping[str, Any],
    notes: Iterable[str] = (),
) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "identity": {
            "body_id": body_id,
            "telemetry_handle": telemetry_handle(body_id),
            "instance_id": instance_id,
            "adapter": adapter,
            "adapter_kind": adapter_kind,
        },
        "connection": dict(connection),
        "capabilities": [dict(c) for c in capabilities],
        "sensors": [dict(s) for s in sensors],
        "proprioception": dict(proprioception),
        "actions": [dict(a) for a in actions],
        "results": dict(results),
        "availability": dict(availability),
        "quarantine": dict(quarantine),
        "provenance": dict(provenance),
        "notes": [str(n) for n in notes],
    }


# ── validation ──────────────────────────────────────────────────────────────


def _forbidden_keys(value: Any, path: str, out: list[str]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if str(k) in FORBIDDEN_FIELDS:
                out.append(f"{path}.{k}: forbidden semantic field")
            _forbidden_keys(v, f"{path}.{k}", out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _forbidden_keys(v, f"{path}[{i}]", out)


def _enum(errors: list[str], path: str, value: Any, allowed: Iterable[str]) -> None:
    if value not in allowed:
        errors.append(f"{path}: {value!r} not in {list(allowed)}")


def validate_manifest(m: Mapping[str, Any]) -> list[str]:
    """Return the list of contract violations (empty when the document conforms)."""
    errors: list[str] = []
    if not isinstance(m, Mapping):
        return ["manifest is not a mapping"]
    for key in _TOP_LEVEL:
        if key not in m:
            errors.append(f"missing top-level field {key}")
    if errors:
        return errors
    if m["schema_version"] != SCHEMA_VERSION:
        errors.append(f"schema_version: {m['schema_version']!r} != {SCHEMA_VERSION}")
    _forbidden_keys(m, "manifest", errors)

    ident = m["identity"]
    body_id = str(ident.get("body_id") or "")
    if not body_id:
        errors.append("identity.body_id: empty")
    if ident.get("telemetry_handle") != telemetry_handle(body_id):
        errors.append("identity.telemetry_handle: not the content-free handle of body_id")
    _enum(errors, "identity.adapter_kind", ident.get("adapter_kind"), ADAPTER_KINDS)

    conn = m["connection"]
    _enum(errors, "connection.state", conn.get("state"), CONNECTION_STATES)
    _enum(errors, "connection.transport", conn.get("transport"), TRANSPORTS)
    _enum(errors, "connection.auth", conn.get("auth"), AUTHS)
    if conn.get("state") == "connected" and conn.get("transport") in ("lan_plain",):
        errors.append("connection: a plain-LAN transport cannot be reported connected (ADR 0029 baseline)")

    for i, c in enumerate(m["capabilities"]):
        p = f"capabilities[{i}]"
        _enum(errors, f"{p}.class", c.get("class"), CAPABILITY_CLASSES)
        _enum(errors, f"{p}.effect_class", c.get("effect_class"), EFFECT_CLASSES)
        if not isinstance(c.get("wired_locally"), bool):
            errors.append(f"{p}.wired_locally: must be bool")
        if not isinstance(c.get("live_path"), bool):
            errors.append(f"{p}.live_path: must be bool")
        if c.get("effect_class") == EFFECT_PHYSICAL_ACTUATION and c.get("live_path") is True:
            errors.append(f"{p}: physical_actuation must carry live_path=False in v1")
        rr = c.get("remote_reachable") or {}
        _enum(errors, f"{p}.remote_reachable.state", rr.get("state"), REMOTE_STATES)
        if rr.get("state") == "witnessed" and not (rr.get("witnessed_at") and rr.get("witness")):
            errors.append(f"{p}.remote_reachable: witnessed requires witnessed_at and witness")
        auth = c.get("authority") or {}
        if not isinstance(auth.get("lane"), int):
            errors.append(f"{p}.authority.lane: must be int")

    for i, s in enumerate(m["sensors"]):
        p = f"sensors[{i}]"
        _enum(errors, f"{p}.state", s.get("state"), SENSOR_STATES)
        for k in s.get("event_kinds") or []:
            if k not in EVENT_KINDS:
                errors.append(f"{p}.event_kinds: {k!r} not in the closed catalog")

    for i, a in enumerate(m["actions"]):
        p = f"actions[{i}]"
        if not isinstance(a.get("lane"), int):
            errors.append(f"{p}.lane: must be int")
        if not isinstance(a.get("live_path"), bool):
            errors.append(f"{p}.live_path: must be bool")
        if a.get("effect_class") == EFFECT_PHYSICAL_ACTUATION and a.get("live_path") is True:
            errors.append(f"{p}: physical_actuation must carry live_path=False in v1")
        if a.get("simulated") is True and a.get("live_path") is True:
            errors.append(f"{p}: a simulated action cannot carry a live path")

    for i, s in enumerate(m["proprioception"].get("services") or []):
        _enum(errors, f"proprioception.services[{i}].state", s.get("state"), SERVICE_STATES)

    _enum(errors, "availability.state", m["availability"].get("state"), AVAILABILITY_STATES)
    for f in _QUARANTINE_FIELDS:
        if f not in m["quarantine"]:
            errors.append(f"quarantine.{f}: missing")
    _enum(errors, "provenance.attestation", m["provenance"].get("attestation"), ATTESTATIONS)
    if not m["provenance"].get("built_at"):
        errors.append("provenance.built_at: missing")
    return errors


def validate_event(e: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    for f in ENVELOPE_FIELDS:
        if f not in e:
            errors.append(f"missing envelope field {f}")
    if errors:
        return errors
    if e["schema_version"] != EVENT_SCHEMA_VERSION:
        errors.append("schema_version mismatch")
    _enum(errors, "event_kind", e["event_kind"], EVENT_KINDS)
    _enum(errors, "confidence", e["confidence"], CONFIDENCES)
    _enum(errors, "state", e["state"], EVENT_STATES)
    if not isinstance(e["sequence"], int) or e["sequence"] < 0:
        errors.append("sequence must be a non-negative int")
    if not isinstance(e["facts"], dict):
        errors.append("facts must be a mapping")
    _forbidden_keys(e, "event", errors)
    return errors


# ── rules ───────────────────────────────────────────────────────────────────


def _parse(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def remote_reachability_from_exchanges(
    rows: Iterable[Mapping[str, Any]],
    *,
    fetch_type: str,
    now: datetime | None = None,
    max_age_s: float | None = None,
) -> dict:
    """What actual external exchanges established, dated. Never "true now".

    A row witnesses reachability only if it is a real caller (not a
    ``test.*`` fixture), the substrate allowed it, and a status code came
    back. The most recent such row dates the witness. Rows that only failed
    give ``failed``; nothing usable gives ``unknown``.
    """
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    best: datetime | None = None
    best_row: Mapping[str, Any] | None = None
    saw_failure = False
    for r in rows:
        if str(r.get("fetch_type") or "") != fetch_type:
            continue
        caller = str(r.get("caller") or "")
        if caller.startswith("test."):
            continue
        ts = _parse(r.get("ts"))
        if ts is None:
            continue
        if max_age_s is not None and (now_utc - ts).total_seconds() > max_age_s:
            continue
        status = r.get("status_code")
        if r.get("decision") == "allow" and isinstance(status, int) and 200 <= status < 400:
            if best is None or ts > best:
                best, best_row = ts, r
        else:
            saw_failure = True
    if best is not None and best_row is not None:
        return {
            "state": "witnessed",
            "witnessed_at": best.isoformat(),
            "witness": f"external_fetch_diagnostics status_code={best_row.get('status_code')} decision=allow caller={best_row.get('caller')}",
        }
    if saw_failure:
        return {"state": "failed", "witnessed_at": None, "witness": "external_fetch_diagnostics: only refused or failed exchanges on record"}
    return remote_unknown()


def read_jsonl_tail(path: Path | str, *, max_bytes: int = 2_000_000) -> list[dict]:
    """Bounded, read-only tail of a JSONL file. Missing or unreadable → []."""
    p = Path(path)
    if not p.exists():
        return []
    try:
        with p.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            start = max(0, size - max_bytes)
            fh.seek(start)
            text = fh.read().decode("utf-8", errors="replace")
    except Exception:
        return []
    if start > 0 and "\n" in text:
        text = text.split("\n", 1)[1]
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


# ── adapter protocol ────────────────────────────────────────────────────────


class BodyAdapter(Protocol):
    """Host-side adapter. Every method is read-only; none reaches cognition."""

    body_id: str

    def manifest(self) -> dict: ...

    def probe(self, capability_id: str) -> bool: ...

    def events(self, *, since_sequence: int = 0) -> list[dict]: ...

    def state(self) -> dict: ...
