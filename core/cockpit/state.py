"""Aggregate Cockpit V2 read model.

This module composes process truth and source health for the cockpit. It does
not mutate runtime state and all filesystem paths are injectable for tests.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

from core.cockpit.flags import (
    compare_file_in_process_flags,
    compare_file_process_flags_by_process,
    default_registry,
    discover_observed_flags,
    display_env_values,
    parse_env_file,
    unclassified_observed_flags,
)
from core.cockpit.memory_room import build_memory_room
from core.cockpit.receipts_room import build_receipts_room
from core.infra.env_flags import TRUTHY
from core.cockpit.readers import CockpitSourcePaths, source_health


@dataclass(frozen=True)
class RuntimePaths:
    memory_dir: Path
    logs_dir: Path
    config_dir: Path
    model_env_file: Path | None = None
    code_roots: tuple[Path, ...] = ()

    @classmethod
    def defaults(cls) -> "RuntimePaths":
        from core.infra import paths

        home = paths.home()
        return cls(
            memory_dir=paths.memory_dir(),
            logs_dir=paths.logs_dir(),
            config_dir=paths.config_dir(),
            model_env_file=Path.home() / ".config" / "maez" / "model.env",
            code_roots=(
                home / "core",
                home / "skills",
                home / "scripts",
                home / "web",
                home / "daemon",
            ),
        )


CommandRunner = Callable[[Sequence[str]], str]


def _default_command_runner(cmd: Sequence[str]) -> str:
    return subprocess.check_output(
        list(cmd),
        text=True,
        stderr=subprocess.DEVNULL,
        timeout=1.5,
    )


#: maez.service and maez-web.service are USER-scope units. Asking system-scope
#: systemd for them returns MainPID 0 for a running organism (live, 2026-09-05).
_SYSTEMCTL_SCOPE = ("systemctl", "--user")

#: /proc/<pid>/environ is the environment at exec time. The daemon loads
#: config/.env in-process at startup (daemon/maez_daemon.py), so flags set only
#: there never appear in it. See feedback_shell_env_is_not_daemon_evidence.
EXEC_TIME_ENV_NOTE = (
    "exec-time environment from /proc/<pid>/environ; flags loaded in-process "
    "from config/.env are not visible here. The daemon's own in-process "
    "snapshot (flags.in_process) is the process truth."
)


def _main_pid(service: str, command_runner: CommandRunner) -> int:
    try:
        raw = command_runner(
            [*_SYSTEMCTL_SCOPE, "show", "-p", "MainPID", "--value", service]
        )
    except Exception:
        return 0
    try:
        return int(str(raw).strip() or "0")
    except ValueError:
        return 0


def _process_env_flags(pid: int, proc_root: Path) -> tuple[str, dict[str, str]]:
    if pid <= 0:
        return "not_running", {}
    try:
        raw = (proc_root / str(pid) / "environ").read_bytes()
    except Exception:
        return "unavailable", {}
    flags: dict[str, str] = {}
    for part in raw.split(b"\0"):
        if not part or b"=" not in part:
            continue
        key_b, value_b = part.split(b"=", 1)
        key = key_b.decode("utf-8", errors="replace")
        if not key.startswith("MAEZ_"):
            continue
        flags[key] = value_b.decode("utf-8", errors="replace")
    return "ok", dict(sorted(flags.items()))


def _process_truth(
    *,
    service: str,
    command_runner: CommandRunner,
    proc_root: Path,
) -> tuple[dict, dict[str, str]]:
    pid = _main_pid(service, command_runner)
    env_status, raw_env_flags = _process_env_flags(pid, proc_root)
    return {
        "service": service,
        "pid": pid,
        "status": "active" if pid > 0 else "unavailable",
        "env_status": env_status,
        "env_scope": "exec_time",
        "env_scope_note": EXEC_TIME_ENV_NOTE,
        "env_flags": display_env_values(raw_env_flags),
    }, raw_env_flags


def _model_env_file(runtime_paths: RuntimePaths) -> Path:
    return runtime_paths.model_env_file or runtime_paths.config_dir / "model.env"


def _raw_flag_truthy(env: dict[str, str], name: str) -> bool:
    return (env.get(name, "") or "").strip().lower() in TRUTHY


def _flag_registry_state(
    *,
    runtime_paths: RuntimePaths,
    daemon_truth: dict,
    daemon_env_flags: dict[str, str],
    web_truth: dict,
    web_env_flags: dict[str, str],
    daemon_reported_flags: Mapping[str, str | None] | None,
) -> dict:
    model_env_file = _model_env_file(runtime_paths)
    file_env = parse_env_file(model_env_file)
    truth_status = {
        "daemon": str(daemon_truth.get("env_status")),
        "web": str(web_truth.get("env_status")),
    }
    readable = {
        name: env
        for name, env, status in (
            ("daemon", daemon_env_flags, truth_status["daemon"]),
            ("web", web_env_flags, truth_status["web"]),
        )
        if status == "ok"
    }
    unknown = [name for name in ("daemon", "web") if name not in readable]
    observed = discover_observed_flags(
        code_roots=runtime_paths.code_roots,
        env_files=[model_env_file],
        process_envs=list(readable.values()),
    )
    registry = default_registry()
    if daemon_reported_flags is None:
        in_process = {
            "source": "unavailable",
            "scope": "in_process",
            "note": "daemon real-state was not reachable; no in-process snapshot",
            "compared": [],
        }
    else:
        in_process = {
            "source": "daemon_reported",
            "scope": "in_process",
            "note": "the daemon's own os.environ after its loader ran "
                    "(_cockpit_flags_snapshot); the process truth for these names",
            "compared": compare_file_in_process_flags(
                file_env={
                    k: v for k, v in file_env.items() if k in daemon_reported_flags
                },
                in_process=dict(daemon_reported_flags),
            ),
        }
    return {
        "registry": {name: entry.to_dict() for name, entry in registry.items()},
        "observed": observed,
        "file_env_path": str(model_env_file),
        "file_process_scope": "exec_time",
        "file_process_note": EXEC_TIME_ENV_NOTE,
        "process_truth_status": truth_status,
        "file_process": compare_file_process_flags_by_process(
            file_env=file_env,
            process_envs=readable,
            unknown_processes=unknown,
        ),
        "in_process": in_process,
        "unclassified_observed": unclassified_observed_flags(observed),
        "write_endpoints_enabled": _raw_flag_truthy(web_env_flags, "MAEZ_COCKPIT_V2"),
    }


def _rooms() -> list[dict]:
    return [
        {
            "id": "senses",
            "label": "Senses",
            "organs": [
                {"id": "body_legibility", "label": "Body Legibility"},
                {"id": "ambient_weather", "label": "Ambient Weather"},
            ],
        },
        {
            "id": "memory",
            "label": "Memory",
            "organs": [
                {"id": "narrative_spine", "label": "Narrative Spine"},
                {"id": "metabolic_memory", "label": "Metabolic Memory"},
                {"id": "interaction_preferences", "label": "Interaction Preferences"},
            ],
        },
        {
            "id": "self_knowledge",
            "label": "Self-Knowledge",
            "organs": [
                {"id": "a1_scar_tissue", "label": "A1 Scar Tissue"},
                {"id": "a2_continuity_fingerprint", "label": "A2 Continuity"},
                {"id": "a6_self_evidence", "label": "A6 Self-Evidence"},
                {"id": "a7_interiority", "label": "A7 Interiority"},
            ],
        },
        {
            "id": "honesty",
            "label": "Honesty",
            "organs": [
                {"id": "claim_receipt_rail", "label": "Claim-Receipt Rail"},
                {"id": "receipts", "label": "Receipts"},
            ],
        },
        {
            "id": "voice",
            "label": "Voice",
            "organs": [
                {"id": "self_card", "label": "Self Card"},
                {"id": "why_this_reply", "label": "Why This Reply"},
            ],
        },
        {
            "id": "learning",
            "label": "Learning",
            "organs": [
                {"id": "routing_priors", "label": "Routing Priors"},
                {"id": "dreams", "label": "Dreams"},
            ],
        },
        {
            "id": "life_switch",
            "label": "Life Switch",
            "organs": [
                {"id": "s7_ceremony", "label": "S7 Ceremony"},
                {"id": "birth_gate", "label": "Birth Gate"},
            ],
        },
    ]


def build_state(
    *,
    runtime: RuntimePaths | None = None,
    command_runner: CommandRunner | None = None,
    proc_root: Path | str = Path("/proc"),
    daemon_reported_flags: Mapping[str, str | None] | None = None,
) -> dict:
    """Compose the V2 read model.

    ``daemon_reported_flags`` is the ``flags`` object from the daemon's
    real-state endpoint (its in-process ``os.environ`` snapshot). The web
    route passes it when the daemon answered and ``None`` when it did not;
    this module never fetches it itself.
    """
    runtime_paths = runtime or RuntimePaths.defaults()
    runner = command_runner or _default_command_runner
    source_paths = CockpitSourcePaths(
        memory_dir=runtime_paths.memory_dir,
        logs_dir=runtime_paths.logs_dir,
    )
    proc = Path(proc_root)
    daemon_truth, daemon_raw_flags = _process_truth(
        service="maez.service",
        command_runner=runner,
        proc_root=proc,
    )
    web_truth, web_raw_flags = _process_truth(
        service="maez-web.service",
        command_runner=runner,
        proc_root=proc,
    )
    return {
        "kind": "cockpit_v2_state",
        "processes": {
            "daemon": daemon_truth,
            "web": web_truth,
        },
        "flags": _flag_registry_state(
            runtime_paths=runtime_paths,
            daemon_truth=daemon_truth,
            daemon_env_flags=daemon_raw_flags,
            web_truth=web_truth,
            web_env_flags=web_raw_flags,
            daemon_reported_flags=daemon_reported_flags,
        ),
        "rooms": _rooms(),
        "sources": source_health(source_paths),
        "memory_room": build_memory_room(source_paths),
        "receipts_room": build_receipts_room(source_paths),
    }
