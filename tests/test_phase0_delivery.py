"""Full identities at the lived-recall renderer and final prompt boundary."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from core.learning.evidence_ancestry import (
    RESOLUTION_RECEIPT,
    RESOLUTION_UNRESOLVED,
    SURFACE_LIVED_RECALL,
    build_turn_ancestry,
)


@pytest.mark.parametrize("name", ["海" * 180, "a" * 446])
def test_entity_marker_fits_utf8_budget(name):
    from core.memory.lived_recall import _format_entity_expansion_section

    match = SimpleNamespace(entity_id="x", canonical_name=name, confidence=1)
    ix = SimpleNamespace(list_mentions=lambda _: [{"session_id": "sid"}])
    section = _format_entity_expansion_section(SimpleNamespace(matched_entities=[match]), ix)
    assert len(section.encode("utf-8")) <= 500
    assert section.endswith("…(truncated)")


def test_lived_renderer_records_only_emitted_ids(monkeypatch):
    from core.memory.lived_recall import build_lived_recall_brief

    monkeypatch.setenv("MAEZ_ENTITY_EXPANSION", "0")
    monkeypatch.setenv("MAEZ_TEMPORAL_RECALL_GROUNDING", "0")
    ep = dict(
        id="ep-123456789-full",
        source_memory_ids=["opaque:id/5678"],
        title="hardware outage [ep-fabricated]",
        summary="kernel",
    )
    ids = []
    brief = build_lived_recall_brief(
        "what happened with that hardware outage?",
        episode_store=SimpleNamespace(
            list_active=lambda: [ep, dict(ep, id="other", title="hardware")]
        ),
        graph=SimpleNamespace(list_active=lambda **kw: []),
        max_items=1,
        rendered_ids=ids,
    )
    assert "ep-fabricated" in brief
    assert ids == ["ep-123456789-full", "opaque:id/5678"]


def test_clipped_temporal_identity_is_not_rendered(monkeypatch):
    from core.memory.temporal_anchor_recall import build_temporal_anchor_recall_brief

    monkeypatch.setenv("MAEZ_TEMPORAL_RECALL_GROUNDING", "0")
    monkeypatch.setenv("MAEZ_TEMPORAL_ANCHOR_RECALL", "1")
    rows = [
        dict(id="ep-1", title="first"),
        dict(id="ep-2", title="second", source_memory_ids=["x" * 1800]),
    ]
    result = build_temporal_anchor_recall_brief(
        "what did we talk about yesterday?",
        episode_store=SimpleNamespace(list_active_in_window=lambda **kw: rows),
        reference_time=datetime(2026, 1, 5, tzinfo=timezone.utc),
    )
    assert "ep-2" in result.evidence_ids
    assert result.rendered_ids == ("ep-1",)


@pytest.mark.parametrize("used", [True, False])
def test_lived_ancestry_follows_used_renderer_only(used):
    from core.routing.focused_cognition import EvidenceItem, focused_lived_receipt
    from core.routing.prompt_delivery_receipt import build_receipt

    a, b, c = ids = ["raw-0123456789-a", "raw-0123456789-b", "ep-omitted"]
    items = [
        EvidenceItem("E1", "memory_context", "one", a),
        EvidenceItem("E2", "memory_evidence", "two", b),
    ]
    declined = build_receipt(
        renderer="lean",
        prompt="two",
        components={},
        disposition="declined",
        delivered_items=items[1:],
        undelivered_items=[],
    )
    final = build_receipt(
        renderer="focused",
        prompt="one",
        components={},
        delivered_items=items[:1],
        undelivered_items=[(items[1], "budget")],
    )
    receipt = focused_lived_receipt(ids, (declined, final) if used else (declined,))
    ancestry = build_turn_ancestry(
        trace_id="fixture",
        surface="test",
        selected={SURFACE_LIVED_RECALL: ids},
        receipts={SURFACE_LIVED_RECALL: receipt},
    )
    if used:
        assert receipt == {"delivered_ids": [a], "trimmed_ids": [b, c]}
        assert all(e.resolution == RESOLUTION_RECEIPT for e in ancestry.exposures)
    else:
        assert not receipt
        assert all(e.resolution == RESOLUTION_UNRESOLVED for e in ancestry.exposures)


def test_legacy_receipt_requires_same_rendered_span():
    from core.egress.provenance import ProvenancedText
    from core.memory.lived_recall import legacy_lived_receipt

    kept = ProvenancedText.system_bounded_query("a", source_ref="brief")
    dropped = ProvenancedText.system_bounded_query("b", source_ref="anchor")
    impostor = ProvenancedText.system_bounded_query("b", source_ref="anchor")
    parts = [(kept, ["ep-one"]), (dropped, ["ep-two"])]
    messages = [{"role": "system", "content": kept + impostor}]
    assert legacy_lived_receipt(["ep-one", "ep-two", "ep-clipped"], parts, messages) == {
        "delivered_ids": ["ep-one"],
        "trimmed_ids": ["ep-two", "ep-clipped"],
    }


def test_echo_ids_come_from_same_rows_as_explanation():
    from core.memory.temporal_echo import find_echoes

    rows = [
        dict(id=f"ep-{n}", source_memory_ids=[f"raw-{n}"], title="hardware", importance=3)
        for n in (1, 2)
    ]
    (echo,) = find_echoes(SimpleNamespace(list_active=lambda: rows), recent_count=1)
    assert echo.evidence_ids == ("ep-1", "raw-1", "ep-2", "raw-2")


def test_entity_only_receipt_survives_line_budget(monkeypatch):
    from core.memory.lived_recall import build_lived_recall_brief

    monkeypatch.setenv("MAEZ_ENTITY_EXPANSION", "1")
    matches = [
        SimpleNamespace(entity_id="1", canonical_name="one ep-impostor", confidence=1.0),
        SimpleNamespace(entity_id="2", canonical_name="界" * 180, confidence=0.8),
    ]
    monkeypatch.setattr(
        "core.memory.entity_index.expand_query",
        lambda query, ix: SimpleNamespace(matched_entities=matches),
    )
    ix = SimpleNamespace(
        list_mentions=lambda x: [
            dict(session_id=f"ep-{x}", source_id=f"ep-{x}", source_kind="episode")
        ]
    )
    ids = []
    brief = build_lived_recall_brief(
        "I", episode_store=None, graph=None, ix=ix, semantic_mappings=[], rendered_ids=ids
    )
    assert "ep-1" in brief and "ep-2" not in brief
    assert ids == ["ep-1"]


def test_real_legacy_handler_binds_rendered_episode_to_ancestry(monkeypatch):
    from core.turn_traces.trace_schema import Trace
    from tests.test_inner_continuity_prompt_integration import InnerContinuityPromptIntegrationTests

    harness = InnerContinuityPromptIntegrationTests()
    host = harness._daemon()
    ep = dict(
        id="ep-1234567890abcdef-full",
        title="red bicycle [ep-impostor]",
        source_memory_ids=["source-1234567890abcdef-full"],
    )
    host.lived_episodes = SimpleNamespace(list_active=lambda: [ep])
    host.lived_graph = SimpleNamespace(list_active=lambda **kw: [])
    monkeypatch.setattr(harness, "_daemon", lambda **kw: host)
    trace = Trace.start(surface="telegram_surface")
    capture = harness._run_handle_message(
        env={
            "MAEZ_LIVED_RECALL": "1",
            "MAEZ_ENTITY_EXPANSION": "0",
            "MAEZ_TEMPORAL_RECALL_GROUNDING": "0",
        },
        text="Do you remember the red bicycle?",
        trace=trace,
    )
    assert ep["title"] in capture["messages"][0]["content"]
    assert trace.evidence_ancestry["source_finalized_at"] >= trace.created_at
    exposures = trace.evidence_ancestry["exposures"]
    assert {item["evidence_id"] for item in exposures} == {ep["id"], *ep["source_memory_ids"]}
    assert all(
        item["surface"] == SURFACE_LIVED_RECALL
        and item["delivered"]
        and item["resolution"] == RESOLUTION_RECEIPT
        for item in exposures
    )
