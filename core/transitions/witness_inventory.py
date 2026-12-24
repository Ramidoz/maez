"""The frozen substrate-boundary witness inventory (V2) and the one admission function (§4).

The inventory bytes are pinned by hash. If the file on disk does not hash to the pinned
value, no join is minted. Pinned is not frozen: the document carries freeze_status, and
only the owner may change it to "frozen" (which changes the bytes and the pin). The daemon
refuses to arm the live store until the pinned document is frozen, so no witnessed standing
can arise in ordinary life from unfrozen rules. Replay stays pure (it reads no file): it re-admits a stored join
only against the pinned hash constant (or a historical frozen inventory hash for append-only
prior atoms) and these rules. Admission is a PURE function of a frame and an outcome, used both when a
join is minted and when replay re-derives it, so a stored join can always be re-checked.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from core.transitions import schema as sc

INVENTORY_V1_SHA256 = "020533746b438ec7d54c2049e38eb78017dd8f2ef2ebe59d222a9c32312866f0"
INVENTORY_PATH = Path(__file__).resolve().parents[2] / "docs" / "provenance" / "transition_witness_inventory_v2.json"
INVENTORY_SHA256 = "3d88e1873106d6130068ebd6daa762606831343dcb3cccc182f8fabbfa974772"
HISTORICAL_FROZEN_INVENTORIES = frozenset((INVENTORY_V1_SHA256,))

_V1_PROCESS_CHANNEL_ACTIONS = frozenset(("run_shell", "query_system", "run_readonly_command", "run_safe_command", "run_script"))
_V1_STATE_TRANSITION_ACTIONS = frozenset(("write_any_file",))

RULE_WI1 = "WI1:same_root_same_process_primitive_boundary"
RULE_WI2 = "WI2:wc3_state_transition"
RULE_WA = "WA:same_root_same_process_attempt"
RULES = {RULE_WI1: sc.JOIN_WITNESSED, RULE_WI2: sc.JOIN_WITNESSED, RULE_WA: sc.JOIN_ATTEMPT}


def inventory_sha256(path: Path = INVENTORY_PATH) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def inventory_rule_ids(path: Path = INVENTORY_PATH) -> list[str]:
    import json
    return [r["rule_id"] for r in json.loads(Path(path).read_text())["rules"]]


def pinned(path: Path = INVENTORY_PATH) -> bool:
    return inventory_sha256(path) == INVENTORY_SHA256


def frozen(path: Path = INVENTORY_PATH) -> bool:
    """Pinned bytes AND the owner's freeze recorded in them."""
    import json
    if not pinned(path):
        return False
    try:
        return json.loads(Path(path).read_text()).get("freeze_status") == "frozen"
    except (OSError, ValueError):
        return False


def admit(frame: dict, outcome: dict) -> tuple[str, str] | tuple[None, str]:
    """(witness_rule, join_class) when the frozen inventory admits the pair, else (None, why)."""
    if frame.get("kind") != sc.KIND_FRAME or outcome.get("kind") != sc.KIND_OUTCOME:
        return None, "not a frame/outcome pair"
    if outcome["observed_from"] != sc.OBSERVED_FROM or outcome["source_kind"] != sc.RECEIPT_SCHEMA:
        return None, "outcome origin is not an in-process receipt"
    if frame["execution_root_id"] != outcome["execution_root_id"]:
        return None, "root mismatch"
    if (frame["process_instance"], frame["clock_domain"]) != (outcome["process_instance"], outcome["clock_domain"]):
        return None, "different process instance or clock domain"
    if not frame["recorded_mono_ns"] < outcome["recorded_mono_ns"]:
        return None, "frame does not precede outcome"
    if (frame["action"], frame["execution_fingerprint"]) != (outcome["action"], outcome["execution_fingerprint"]):
        return None, "action or fingerprint mismatch"
    boundary = sc.execution_boundary(outcome)          # re-derived, never trusted from the atom
    if boundary == "none":                             # includes every refusal (boundary is "none" unless permitted)
        return RULE_WA, sc.JOIN_ATTEMPT
    if boundary == "state_transition":
        return RULE_WI2, sc.JOIN_WITNESSED
    return RULE_WI1, sc.JOIN_WITNESSED


def _v1_execution_boundary(o: dict) -> str:
    """Historical frozen V1 boundary derivation used strictly for pure replay of prior V1 joins."""
    if o["authority_decision"] != "permitted" or not o["execution_started"]:
        return "none"
    if o["state_transition"] is not None and o["action"] in _V1_STATE_TRANSITION_ACTIONS:
        return "state_transition"
    if o["action"] not in _V1_PROCESS_CHANNEL_ACTIONS:
        return "none"
    if o["returncode_origin"] == "channel":
        return "process_returncode"
    raised = o["raised_exception"] or {}
    if sc._PROCESS_TIMEOUT in (raised.get("class"), raised.get("cause_class")):
        return "process_timeout"
    return "none"


def admit_for_replay(frame: dict, outcome: dict, stored_inventory_sha256: str) -> tuple[str, str] | tuple[None, str]:
    """Re-admit a stored join against the pinned current inventory or a historical frozen inventory.

    Requires outcome['execution_boundary'] to match the exact inventory referenced by the
    stored join, preventing both V1-join escalation spoofs on V2 'none' outcomes and
    V1-join downgrade spoofs on V2 substrate-witnessed outcomes.
    """
    if stored_inventory_sha256 == INVENTORY_SHA256:
        if outcome.get("execution_boundary") != sc.execution_boundary(outcome):
            return None, "outcome execution_boundary mismatches pinned v2 inventory"
        return admit(frame, outcome)
    if stored_inventory_sha256 == INVENTORY_V1_SHA256:
        raised = outcome.get("raised_exception") or {}
        if isinstance(raised, dict) and raised.get("origin") == "os_process_channel_timeout":
            return None, "v2 timeout marker invalid under historical v1 inventory"
        rule, join_class = admit(frame, outcome)
        if rule is None:
            return None, join_class
        v1_boundary = _v1_execution_boundary(outcome)
        if outcome.get("execution_boundary") != v1_boundary:
            return None, "outcome execution_boundary mismatches historical v1 inventory"
        if v1_boundary == "none":
            return RULE_WA, sc.JOIN_ATTEMPT
        if v1_boundary == "state_transition":
            return RULE_WI2, sc.JOIN_WITNESSED
        return RULE_WI1, sc.JOIN_WITNESSED
    return None, "unknown witness inventory"
