# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Action-family identity coverage census — Identity Spine V0 closure.

Every production chokepoint through which Maez's body can affect something
outside cognition is listed here with, for each family:

    reachable         can production code reach it today
    root_minted_at    the earliest boundary that mints execution_root_id
    terminal_receipt  where the attempt's terminal evidence lands
    wc_possible       which frozen witness classes the family can satisfy
    missing_reason    when coverage is UNKNOWN, the mechanical reason

`execution_identity_coverage` is "root" when a root is minted and carried,
"unknown" when it is not. No reachable family may be absent: the scan in
`chokepoint_scan` greps the production tree for the chokepoint patterns
and a test asserts every hit maps to a family here.

Instrumentation only. Nothing here reads or changes cognition.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

FAMILIES: list[dict] = [
    {
        "family": "engine.tool_call",
        "description": "planner TOOL_CALL executed through ActionEngine._execute_action inside an owner turn",
        "reachable": True,
        "root_minted_at": "core/brain/brain_loop.py: per parsed call, before dedup and authority",
        "terminal_receipt": "logs/execution_receipts.jsonl (execution-receipt-v1); trace tool_calls[].call_id",
        "wc_possible": ["WC1", "WC3"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "engine.queued_cycle_action",
        "description": "autonomous cycle actions queued and executed by ActionEngine (tier 0/1)",
        "reachable": True,
        "root_minted_at": "core/actions/action_engine.py: queue_action / _execute_action entry",
        "terminal_receipt": "logs/execution_receipts.jsonl; logs/actions.log terminal line names the root",
        "wc_possible": ["WC1", "WC3"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "engine.card_gated_action",
        "description": "run_shell / write_any_file through the decision pipeline and an owner-approved card",
        "reachable": True,
        "root_minted_at": "core/decision/decision_pipeline.py: handle_action entry (or the planner's call root)",
        "terminal_receipt": "logs/execution_receipts.jsonl; pending_cards.execution_root_id and audit_log.action_root_id corroborate",
        "wc_possible": ["WC1", "WC3"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "egress.telegram_send",
        "description": "every Telegram send: owner replies, proactive opinions, dream proposals, briefings, public replies, engine notices — all through core/egress/telegram_egress",
        "reachable": True,
        "root_minted_at": "core/egress/telegram_egress.py: TelegramEgressEnvelope construction (no turn required)",
        "terminal_receipt": "logs/telegram_egress_sent.jsonl (telegram-egress-sent-v1: sent with API message_id, or transport_error); decision row in telegram_egress_diagnostics.jsonl corroborates by request_id",
        "wc_possible": ["WC1"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "wondering.probe",
        "description": "wondering/want probes executed via tool_loop.run_shell outside the engine",
        "reachable": True,
        "root_minted_at": "daemon/wondering_cycle.py: run_probe_with_identity / record_probe_refusal",
        "terminal_receipt": "logs/execution_receipts.jsonl (action=wondering_probe); wondering_probes.execution_root_id corroborates",
        "wc_possible": ["WC1"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "capability.nomination",
        "description": "Maez-authored capability nomination routed to an engine public entry (Capability Access v0)",
        "reachable": True,
        "root_minted_at": "engine call for executed nominations (route_nomination carries the engine root); record_refusal mints for refused ones",
        "terminal_receipt": "logs/capability_access.jsonl (ExecutionReceipt.execution_root_id) + logs/execution_receipts.jsonl for executed ones",
        "wc_possible": ["WC1"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "http.subscription_proxy",
        "description": "cloud model calls through the subscription proxy (Claude/OpenRouter adapters)",
        "reachable": True,
        "root_minted_at": "core/subscription_proxy/server.py: chat_completions entry",
        "terminal_receipt": "memory/subscription_proxy.db calls.execution_root_id with status/reply in row",
        "wc_possible": ["WC1"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "http.fast_reply_adapter",
        "description": "/v1/fast-reply forwarding to the staging fast-lane service",
        "reachable": True,
        "root_minted_at": "",
        "terminal_receipt": "memory/fast_reply_audit.jsonl written by the fast-lane service process",
        "wc_possible": [],
        "execution_identity_coverage": "unknown",
        "missing_reason": "the audit record is composed by a separate service process that this slice does not touch; the adapter mints no root and the record carries request_sha256 only",
    },
    {
        "family": "ingest.github",
        "description": "GitHub limb ingest → body memory admission",
        "reachable": True,
        "root_minted_at": "core/information_limb/github_v1.py: fetch_batch_id at handle_ingest (identity field is named fetch_batch_id, not execution_root_id)",
        "terminal_receipt": "memory/github_v1.db github_provider_mirror.body_memory_id",
        "wc_possible": ["WC2"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "ingest.reddit",
        "description": "Reddit limb fetch → raw store rows",
        "reachable": True,
        "root_minted_at": "",
        "terminal_receipt": "raw store rows with reddit_post_id (externally minted)",
        "wc_possible": [],
        "execution_identity_coverage": "unknown",
        "missing_reason": "the fetch attempt mints no identity; only the fetched artifact carries an external id",
    },
    {
        "family": "reflex.backup",
        "description": "backup + restore drill (systemd timer, outside the daemon process)",
        "reachable": True,
        "root_minted_at": "scripts/maez_backup.sh: snapshot path (identity is the path, minted outside Python)",
        "terminal_receipt": "logs/backup.log + logs/backup_drill_*.json with sha256 checks",
        "wc_possible": ["WC3"],
        "execution_identity_coverage": "root",
        "missing_reason": "",
    },
    {
        "family": "reflex.watchdog",
        "description": "maez-watchdog.service: liveness check and service-card notification; restarts are systemd Restart=on-failure, not a Maez action",
        "reachable": True,
        "root_minted_at": "",
        "terminal_receipt": "journal only",
        "wc_possible": [],
        "execution_identity_coverage": "unknown",
        "missing_reason": "the watchdog only reads is-active and notifies; the restart itself is performed by systemd outside any Maez process",
    },
    {
        "family": "self_mod.dialog_execution",
        "description": "self-modification dialog execution (S7 ceremony)",
        "reachable": False,
        "root_minted_at": "",
        "terminal_receipt": "self_mod_dialogs.execution_output (never populated)",
        "wc_possible": [],
        "execution_identity_coverage": "unknown",
        "missing_reason": "continuation parked (MAEZ_SELF_MOD_DIALOG_CONTINUE_ENABLED false); no execution path is live",
    },
    {
        "family": "evolution.nightly",
        "description": "nightly evolution deploy/rollback",
        "reachable": False,
        "root_minted_at": "",
        "terminal_receipt": "evolution_track (pre/post hashes on historical rows)",
        "wc_possible": ["WC3"],
        "execution_identity_coverage": "unknown",
        "missing_reason": "parked fail-closed upstream of validate_behavior/deploy_improvement",
    },
    {
        "family": "cockpit.mutation",
        "description": "cockpit approve / workshop apply",
        "reachable": False,
        "root_minted_at": "",
        "terminal_receipt": "",
        "wc_possible": [],
        "execution_identity_coverage": "unknown",
        "missing_reason": "parked (409) pending the C2–C5 ruling",
    },
    {
        "family": "sensing.subprocess_probe",
        "description": "read-only subprocess probes (git rev-parse, systemctl is-active, timedatectl, camera presence child)",
        "reachable": True,
        "root_minted_at": "",
        "terminal_receipt": "",
        "wc_possible": [],
        "execution_identity_coverage": "unknown",
        "missing_reason": "sensing only: these change nothing outside cognition and are not ACTED",
    },
]

# Production chokepoint patterns → family. Each regex is applied to the
# production tree (core/, daemon/, skills/), tests and worktrees excluded.
_CHOKEPOINTS: list[tuple[str, str]] = [
    (r"action_engine\._execute_action\(", "engine.tool_call"),
    (r"self\.actions\.execute_pending\(", "engine.queued_cycle_action"),
    (r"self\.action_engine\._execute_action\(", "engine.card_gated_action"),
    (r"call_telegram_method_async\(|send_telegram_async\(", "egress.telegram_send"),
    (r"tool_loop\.run_shell\(", "wondering.probe"),
    (r"_cr\.route_nomination\(", "capability.nomination"),
    (r"^\s+_record\(\n", "http.subscription_proxy"),
    (r"@app\.route\(\"/v1/fast-reply\"", "http.fast_reply_adapter"),
    (r"def handle_ingest\(", "ingest.github"),
]
_SCAN_DIRS = ("core", "daemon", "skills")


def chokepoint_scan() -> list[dict]:
    """Grep the production tree for chokepoint patterns; return mapped hits."""
    hits: list[dict] = []
    for d in _SCAN_DIRS:
        for path in sorted((_REPO / d).rglob("*.py")):
            rel = path.relative_to(_REPO).as_posix()
            if "/tests/" in f"/{rel}" or rel.startswith("tests/"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except Exception:
                continue
            for pattern, family in _CHOKEPOINTS:
                for m in re.finditer(pattern, text, re.M):
                    line = text.count("\n", 0, m.start()) + 1
                    hits.append({"site": f"{rel}:{line}", "family": family})
    return hits


def census() -> dict:
    return {
        "schema_version": "action-family-coverage-v0",
        "witness_contract": "docs/provenance/WITNESSED_CONSEQUENCE_V1.md",
        "invariants": [
            "execution_root_id presence proves the identity of an attempt only",
            "a turn_root_id is never required to mint an execution root",
            "executed populations are drawn from terminal evidence + witness class, never root presence",
        ],
        "families": FAMILIES,
    }


def census_json() -> str:
    return json.dumps(census(), indent=2, sort_keys=True) + "\n"
