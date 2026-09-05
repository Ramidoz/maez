# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Linux host body — one manifest composed from the modules that already exist.

Composes, never re-probes on its own authority: runtime services
(``core.infra.runtime_services``), binary/session probes
(``core.infra.body_capabilities``), the latest proprioception sample
(``memory/proprioception.db``, read-only), own runtime presence
(``core.body.runtime_presence.inspect_state``), the probe-verified web
manifest (``core.cognition.capability_manifest``), the action tiers of the
one live action engine, and the dated external exchanges in
``logs/external_fetch_diagnostics.jsonl`` for remote reachability.

Every read is injectable so tests never touch the host. Missing stores are
reported, never created.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from core.body.contract import (
    EFFECT_READ,
    make_action,
    make_capability,
    make_manifest,
    make_sensor,
    now_iso,
    read_jsonl_tail,
    remote_reachability_from_exchanges,
    remote_unknown,
    service_handle,
)

BODY_ID = "linux_host"
ADAPTER = "core.body.adapters.linux_host"

# ADR 0027 mechanical vocabulary; never health words.
_SERVICE_STATE = {
    "healthy": "service_responsive",
    "degraded": "service_unresponsive",
    "unknown": "service_unknown",
}

_LANE_REQUIRES = {
    0: "none (lane 0, read-only)",
    2: "approval card (lane 2)",
    3: "approval card + S7 grant (lane 3)",
}


def _default_runtime_services() -> dict:
    from core.infra.runtime_services import runtime_services_snapshot_cached

    return runtime_services_snapshot_cached()


def _default_body_caps() -> dict:
    from core.infra.body_capabilities import body_capabilities

    return body_capabilities()


def _default_runtime_state() -> dict:
    from core.body.runtime_presence import inspect_state

    return inspect_state()


def _default_action_tiers() -> Mapping[str, int]:
    from core.actions.action_engine import ACTION_TIERS

    return ACTION_TIERS


def _default_capability_probe() -> Callable[[str], bool]:
    """The real probe over the real engine class: bound path + importable deps,
    stopping before egress (capability_manifest.engine_probe)."""
    from core.actions.action_engine import ActionEngine
    from core.cognition.capability_manifest import engine_probe

    return engine_probe(ActionEngine)


def _latest_proprioception(db: Path) -> tuple[dict | None, str]:
    if not db.exists():
        return None, "proprioception.db: absent"
    try:
        from core.infra.ro_sqlite import _ro_connect

        con = _ro_connect(db)
        if con is None:
            return None, "proprioception.db: absent"
        with closing(con):
            con.execute("PRAGMA query_only=ON")
            row = con.execute(
                "SELECT ts, cpu_pct, ram_pct, gpu_pct, gpu_temp_c FROM samples ORDER BY ts DESC LIMIT 1"
            ).fetchone()
    except Exception as exc:
        return None, f"proprioception.db: unreadable ({exc.__class__.__name__})"
    if row is None:
        return None, "proprioception.db: no samples"
    return dict(row), "proprioception.db: latest sample read"


def _age_s(iso: Any, now: datetime) -> int | None:
    if not isinstance(iso, str):
        return None
    raw = iso[:-1] + "+00:00" if iso.endswith("Z") else iso
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0, int((now - dt).total_seconds()))


class LinuxHostAdapter:
    body_id = BODY_ID

    def __init__(
        self,
        *,
        runtime_services: Callable[[], dict] | None = None,
        body_caps: Callable[[], dict] | None = None,
        runtime_state: Callable[[], dict] | None = None,
        proprioception_db: Path | str | None = None,
        fetch_diag_path: Path | str | None = None,
        capability_probe: Callable[[str], bool] | None = None,
        action_tiers: Mapping[str, int] | None = None,
        subscribed_body_sink: Path | str | None = None,
        camera_nerve_sink: Path | str | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._runtime_services = runtime_services or _default_runtime_services
        self._body_caps = body_caps or _default_body_caps
        self._runtime_state = runtime_state or _default_runtime_state
        self._probe = capability_probe
        self._action_tiers = action_tiers
        self._now = now or (lambda: datetime.now(timezone.utc))
        if proprioception_db is None or fetch_diag_path is None or subscribed_body_sink is None or camera_nerve_sink is None:
            from core.infra import paths as _paths

            mem, logs = _paths.memory_dir(), _paths.logs_dir()
        else:
            mem = logs = None
        self._proprio_db = Path(proprioception_db) if proprioception_db is not None else mem / "proprioception.db"
        self._diag = Path(fetch_diag_path) if fetch_diag_path is not None else logs / "external_fetch_diagnostics.jsonl"
        self._sb_sink = Path(subscribed_body_sink) if subscribed_body_sink is not None else logs / "subscribed_body.jsonl"
        self._cn_sink = Path(camera_nerve_sink) if camera_nerve_sink is not None else logs / "camera_nerve.jsonl"

    # ── protocol ────────────────────────────────────────────────────────
    def probe(self, capability_id: str) -> bool:
        if self._probe is None:
            self._probe = _default_capability_probe()
        return bool(self._probe(capability_id))

    def events(self, *, since_sequence: int = 0) -> list[dict]:
        return []  # no host event sink is admitted in v1; the subscribed-body sink is reported as a sensor

    def state(self) -> dict:
        return {"state": "connected", "since": None, "reason": "in-process host"}

    def manifest(self) -> dict:
        now = self._now()
        notes: list[str] = []

        # capabilities: the declared web-read set, probe-verified locally, remote by dated exchange
        from core.cognition.capability_manifest import V0_DECLARED

        diag_rows = read_jsonl_tail(self._diag)
        caps = []
        probe_note = None
        for decl in V0_DECLARED:
            try:
                wired = self.probe(decl.capability)
            except Exception as exc:
                wired = False
                probe_note = f"capability probe raised {exc.__class__.__name__}; wired_locally reported false"
            remote = remote_reachability_from_exchanges(diag_rows, fetch_type=decl.capability, now=now) if diag_rows else remote_unknown()
            caps.append(make_capability(
                capability_id=decl.capability, cls="sensor", effect_class=decl.effect_class,
                wired_locally=wired, probed_at=now_iso(now), probe="capability_manifest.engine_probe (stops before egress)",
                authority={"lane": 0, "s7_required": False, "approval_card": False, "ceremony": None},
                returns=decl.returns, constraints=decl.constraints, direction_enabled=True, live_path=True,
                remote_reachable=remote,
            ))
        if probe_note:
            notes.append(probe_note)
        if not diag_rows:
            notes.append("external_fetch_diagnostics: no rows; remote reachability unknown for every capability")

        # actions: the whole live action inventory, frozen, never curated
        tiers = self._action_tiers if self._action_tiers is not None else _default_action_tiers()
        actions = [
            make_action(action_id=name, lane=int(lane), requires=_LANE_REQUIRES.get(int(lane), f"lane {lane}"),
                        s7=int(lane) == 3, live_path=True, simulated=False,
                        effect_class=EFFECT_READ if int(lane) == 0 else "unclassified")
            for name, lane in sorted(tiers.items())
        ]

        # proprioception: latest sample + services in the x5 vocabulary
        sample, sample_note = _latest_proprioception(self._proprio_db)
        notes.append(sample_note)
        facts: dict[str, Any] = {}
        observed_at = None
        if sample:
            observed_at = datetime.fromtimestamp(float(sample["ts"]), tz=timezone.utc).isoformat(timespec="seconds")
            facts = {k: sample[k] for k in ("cpu_pct", "ram_pct", "gpu_pct", "gpu_temp_c")}
        services = []
        try:
            snap = self._runtime_services() or {}
        except Exception as exc:
            snap = {}
            notes.append(f"runtime_services: unavailable ({exc.__class__.__name__})")
        for name, s in sorted((snap.get("services") or {}).items()):
            if s.get("configured") is False:
                state = "not_configured"
            else:
                state = _SERVICE_STATE.get(str(s.get("status")), "service_unknown")
            contract = s.get("contract") if isinstance(s.get("contract"), dict) else {}
            services.append({
                "name": name,
                "service_handle": service_handle(name),
                "state": state,
                "port_reachable": (s.get("port") or {}).get("reachable"),
                "unit_active_state": (s.get("unit") or {}).get("active_state") if isinstance(s.get("unit"), dict) else None,
                "server_reported_alias": contract.get("alias"),
            })
        try:
            bc = self._body_caps() or {}
        except Exception as exc:
            bc = {}
            notes.append(f"body_capabilities: unavailable ({exc.__class__.__name__})")
        host_probes: dict[str, Any] = {"probed_at": None}
        if bc:
            probed = bc.get("probed_at")
            host_probes = {
                "probed_at": datetime.fromtimestamp(float(probed), tz=timezone.utc).isoformat(timespec="seconds") if isinstance(probed, (int, float)) else None,
                "binaries_present": sorted(n for n, v in (bc.get("binaries") or {}).items() if v),
                "binaries_absent": sorted(n for n, v in (bc.get("binaries") or {}).items() if not v),
                "desktop_session_reachable": bool(bc.get("desktop_session_reachable")),
                "sudo_passwordless": bool(bc.get("sudo_passwordless")),
            }

        # sensors: the two nonsemantic senses, reported by sink presence only
        sensors = [
            make_sensor(sensor_id="subscribed_body", event_kinds=["sensor_state.changed"],
                        state="unknown", coverage="unknown",
                        sink=str(self._sb_sink) if self._sb_sink.exists() else None),
            make_sensor(sensor_id="camera_nerve", event_kinds=["sensor_state.changed"],
                        state="unknown", coverage="unknown",
                        sink=str(self._cn_sink) if self._cn_sink.exists() else None),
        ]
        if not self._sb_sink.exists():
            notes.append("subscribed_body.jsonl: absent on this host; machine-event sense state unknown")

        # connection from own runtime presence
        try:
            rp = self._runtime_state() or {}
        except Exception as exc:
            rp = {}
            notes.append(f"runtime_presence: unavailable ({exc.__class__.__name__})")
        last_seen = rp.get("last_seen_alive")
        connection = {
            "state": "connected",
            "transport": "in_process",
            "auth": "none",
            "last_seen_at": last_seen,
            "last_seen_age_s": _age_s(last_seen, now),
            "sequence_last": None,
            "replay_protection": False,
        }

        return make_manifest(
            body_id=BODY_ID,
            instance_id=rp.get("instance_id"),
            adapter=ADAPTER,
            adapter_kind="host",
            connection=connection,
            capabilities=caps,
            sensors=sensors,
            proprioception={"observed_at": observed_at, "facts": facts, "services": services, "host_probes": host_probes},
            actions=actions,
            results={"sink": "logs/traces/*.jsonl (tool_calls.exec_state)", "fields": ["authority_decision", "execution_started", "execution_completed", "result_status", "failure_phase", "failure_reason"]},
            availability=self.state(),
            quarantine={"consent_state": "owner_host", "auditable_by": "owner", "dyadic_only": True,
                        "pause_path": "systemctl --user stop maez.service", "rollback_path": "not applicable (host)", "enabled_until": None},
            provenance={"manifest_built_by": ADAPTER, "built_at": now_iso(now),
                        "sources": ["runtime_services", "body_capabilities", "proprioception.db", "runtime_presence.json", "capability_manifest.engine_probe", "external_fetch_diagnostics.jsonl", "ACTION_TIERS"],
                        "attestation": "host_verified"},
            notes=notes,
        )
