"""Scratch-only bonded encounter and owner-mediated probe fixtures."""
import time
from types import SimpleNamespace
from uuid import uuid4

from core.evolution import drive_driven_curiosity as drive, wonderings
from core.plastic.belief_ledger import BeliefLedger


def inquiry(store, result, *, bond="current-bond", root="a", source="explicit_owner_flag",
            testimony=True, encounter=None):
    encounter_digest = drive._hmac_shaped_digest(encounter or root)
    wid = store.add("How did I read the gauge?", source=source, bond_id=bond)
    drive.record_wondering_drive_metadata(
        store, wondering_id=wid, bond_id=bond, encounter_source=source,
        encounter_ref_digest=encounter_digest,
        priority_class="self_growth", salience=1.0, subject_kind=drive.SubjectKind.SELF_MODEL,
    )
    if result == "missing":
        return wid
    # Replay the existing deferred-card settlement path, without a card,
    # a live owner, a command, or a model invocation.
    for index in range(3 if result == "spent" else 2):
        execution = f"{root}-{index}"
        output = "gauge channel " + (["alpha", "beta"][index] if result == "productive" else "same")
        store.record_probe(wid, f"measure {index}", "", "", None, wonderings.LEARNING_SYNTH_BLOCKED,
                           evidence_tied=False, deferred=True, execution_root_id=execution)
        if result != "deferred":
            store.unblock_from_card(wid, output, "", None if result == "timeout" else 0,
                                    output, evidence_tied=True, execution_root_id=execution)
    if testimony and result in ("productive", "spent"):
        topic = drive.investigation_outcome_topic(
            bond, wid, encounter_digest,
            [p["execution_root_id"] for p in reversed(store.recent_probes(wid))],
        )
        store.test_ledger.record_claim(
            topic, "progress" if result == "productive" else "no_progress",
            domain="personal_testimony", predicate="investigation.progress",
            source_kind="owner_testimony", source_memory_id=uuid4().hex,
        )
    return wid


def completed_inquiry(store, duration, *, bond="firstborn"):
    store.test_ledger = BeliefLedger(db_path=duration.db_path.parent / "outcomes.db")
    wid = inquiry(store, "productive", bond=bond, root=uuid4().hex)
    drive.resolve_curiosity_object(
        store, wondering_id=wid, conclusion="done", resolution_marker_type="explicit_self_resolved",
        resolution_marker_utc=time.time(),
    )
    obj = drive.project_curiosity_object(store, wid)
    desk = SimpleNamespace(store=store, duration=duration, current=lambda: True, bond_id=bond, born_at=1.0)
    return obj, desk
