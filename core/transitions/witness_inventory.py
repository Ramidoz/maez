"""The frozen witness inventory v1 and the one admission function (§4).

The inventory bytes are pinned by hash. If the file on disk does not hash to the pinned
value, no join is minted. Pinned is not frozen: the document carries freeze_status, and
only the owner may change it to "frozen" (which changes the bytes and the pin). The daemon
refuses to arm the live store until the pinned document is frozen, so no witnessed standing
can arise in ordinary life from unfrozen rules. Replay stays pure (it reads no file): it re-admits a stored join
only against the pinned hash constant and these rules. Admission is a PURE function of a frame and an outcome, used both when a
join is minted and when replay re-derives it, so a stored join can always be re-checked.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from core.transitions import schema as sc

INVENTORY_PATH = Path(__file__).resolve().parents[2] / "docs" / "provenance" / "transition_witness_inventory_v1.json"
INVENTORY_SHA256 = "020533746b438ec7d54c2049e38eb78017dd8f2ef2ebe59d222a9c32312866f0"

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
