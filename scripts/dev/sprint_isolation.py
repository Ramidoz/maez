"""TEST_ONLY checks for the paired, fictional trials in test_sprint_isolation.

The assertions here are narrower than the live contracts. These fixtures have
a complete corpus, an empty revision set, known clocks and raw-only recall.
A check passing establishes packet consistency only. It cannot attest model
attention, authenticity, independent support or a change in behavior.
"""

from __future__ import annotations

import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from core.cognition.delivery_seam import deliver_nominated
from core.cognition.nominated_snapshot import freeze_selected, recognition_input_sha256
from core.learning.evidence_ancestry import SURFACE_CHROMA_RECALL
from core.learning.pre_planner_recognition import PerceptCandidate, nominate_at_percept
from memory.memory_manager import MemoryManager


def _instant(stamp):
    try:
        value = datetime.fromisoformat(stamp)
    except (ValueError, TypeError) as exc:
        raise ValueError("unknown_time") from exc
    if value.utcoffset() is None:
        raise ValueError("unknown_time")
    return value


def _digest(text):
    return sha256(text.encode()).hexdigest()


def check_candidate(rows, recognition, delivery, *, question, cutoff, trace):
    """Compare actual inputs to the snapshot, ranking receipt and packet."""
    boundary = _instant(cutoff)
    candidates = {}
    expected_inputs = []
    for row in rows:
        key = row["candidate_id"]
        if not key or key in candidates or row["candidate"]["candidate_id"] != key:
            raise ValueError("ambiguous_id")
        snap = freeze_selected(artifact_id=key, canonical_row=row)
        inner = row["candidate"]
        if not snap.referent_id or inner.get("derived_in_trace_id") != snap.referent_id:
            raise ValueError("different_source")
        # The fixture nominated the entire source. Partial nominations need
        # a separate source witness and cannot use this particular check.
        if (row.get("source_sha256") != _digest(snap.text)
                or (row.get("span_start"), row.get("span_end")) != (0, len(snap.text))):
            raise ValueError("different_source")
        moments = [_instant(t) for t in (
            snap.source_finalized_at, snap.produced_at, row["nominated_at"],
            inner.get("nominated_at"), inner.get("candidate_created_at"),
        )]
        if max(moments) >= boundary:
            raise ValueError("outside_cutoff")
        if not moments[0] <= moments[1] == moments[2] == moments[3] <= moments[4]:
            raise ValueError("inconsistent_time")
        candidates[key] = snap
        expected_inputs.append({
            "artifact_id": key, "recognition_input_sha256": recognition_input_sha256(snap.text),
            "input_chars": len(snap.text),
        })

    if not recognition or not delivery or not delivery.get("packet"):
        raise ValueError("no_packet")
    observed = delivery["receipt"]
    for event in (recognition, observed):
        if (not trace or event.get("percept_trace_id") != trace
                or event.get("percept_text_sha256") != _digest(question)):
            raise ValueError("different_percept")
    if (recognition.get("corpus_cutoff") != cutoff or recognition.get("coverage") != "complete"
            or recognition.get("operation") != "ok" or recognition.get("unresolved") != []
            or recognition.get("input_witness") != expected_inputs):
        raise ValueError("different_pool")
    ranked = recognition.get("nominations")
    if not ranked or ranked[0].get("rank") != 1:
        raise ValueError("no_nomination")
    winner = candidates.get(ranked[0].get("artifact_id"))
    if winner is None:
        raise ValueError("unknown_nomination")
    frozen = recognition.get("_selected_snapshot") or {}
    expected = winner.to_dict()
    expected.pop("frozen_at")
    if any(frozen.get(k) != v for k, v in expected.items()):
        raise ValueError("snapshot_mismatch")
    if not frozen.get("frozen_at") or recognition.get("selection_binding") != {
        "artifact_id": winner.artifact_id, "content_digest": winner.content_digest,
        "frozen_at": frozen["frozen_at"],
    }:
        raise ValueError("snapshot_mismatch")
    # A valid digest binds bytes to the packet supplied by the caller. It
    # cannot exclude a different packet containing the same text and ID.
    # Re-render the checked original selection with the fixture's known,
    # empty revision history and an explicit disposable sink.
    with TemporaryDirectory() as td:
        # Delivery repeats the supplied rank and score. A consistent packet
        # alone cannot show that these came from this complete fixture pool.
        replay = nominate_at_percept(
            percept_text=question, percept_trace_id=trace, cutoff=cutoff,
            candidates=[PerceptCandidate(key, item.produced_at, item.text)
                        for key, item in candidates.items()],
            enabled=True, population_known=True, sink_path=Path(td) / "replayed.jsonl",
        )
        if any(replay.get(field) != recognition.get(field) for field in (
            "enumerated_at_stage", "recognizer", "candidate_count", "nominations", "operation", "coverage",
        )):
            raise ValueError("different_ranking")
        expected_delivery = deliver_nominated(
            receipt=recognition, sink_path=Path(td) / "expected.jsonl",
            revision_lookup=lambda aid, formed_at: (),
        )
    if (delivery != expected_delivery or observed.get("outcome") != "delivered"
            or observed.get("packet_sha256") != _digest(delivery["packet"])
            or winner.text not in delivery["packet"]):
        raise ValueError("packet_mismatch")
    return delivery["packet"]


def check_recall(rows, receipt, rendered, *, max_chars=None):
    """Replay the original raw-only fixture with its submitted budget and no relative dates."""
    if (receipt.get("surface") != SURFACE_CHROMA_RECALL
            or receipt.get("artifact_sha256") != _digest(rendered)):
        raise ValueError("artifact_mismatch")
    # For a single raw shelf, the renderer trims strictly from the tail.
    accounted = receipt["delivered_ids"] + receipt["trimmed_ids"]
    if not all(accounted) or len(set(accounted)) != len(accounted):
        raise ValueError("ambiguous_id")
    if accounted != [row["id"] for row in rows]:
        raise ValueError("selection_mismatch")
    # A different split preserves the ordered list and even the block hash.
    expected = MemoryManager.__new__(MemoryManager).format_for_prompt_with_receipt(
        {"raw": rows}, max_chars=max_chars,
    )
    if expected != (rendered, receipt):
        raise ValueError("different_render")


def check_loaded_callers(root):
    """Spot-check the test's recognition and delivery imports."""
    for name in (
        "core.cognition.nominated_snapshot",
        "core.cognition.delivery_seam",
        "core.learning.interpretation_candidate",
        "core.learning.formation_runtime",
        "core.learning.self_nomination",
        "core.learning.pre_planner_recognition",
        "core.learning.recovery_aperture",
        "core.learning.evidence_ancestry",
        "memory.memory_manager",
    ):
        module = sys.modules.get(name)
        source = getattr(module, "__file__", None)
        origin = getattr(getattr(module, "__spec__", None), "origin", None)
        expected = root.joinpath(*name.split(".")).with_suffix(".py")
        if not source or not origin or Path(source).resolve() != expected or Path(origin).resolve() != expected:
            raise ValueError("foreign_caller")
