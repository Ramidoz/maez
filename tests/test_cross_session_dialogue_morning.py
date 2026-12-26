"""TEST_ONLY. Chronology at lean synthesis, independent of model behavior."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from core.body import runtime_presence as presence
from core.memory import perception
from core.routing import focused_cognition as fc
from core.routing import llm_client, prompt_budget
from memory import memory_manager
from skills.surface.maez_adapter import _clean_exchange

FLAG = "MAEZ_DIALOGUE_SEQUENCE_ENABLED"
NOW = datetime(2026, 12, 23, 14, 10, tzinfo=UTC)
QUESTION = "Got some rest. How about you?"
EARLY = ("Morning!", "Good morning. How did the night go?")
LATE = ("The rain finally stopped.", "Did you manage to sleep through it?")


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.astimezone().replace(tzinfo=None)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MAEZ_HELD_NOW_ENABLED", "1")
    monkeypatch.setenv("MAEZ_LEAN_CONVERSATION_ENABLED", "1")
    monkeypatch.setenv("MAEZ_CONTEXT_LIMIT_TOKENS", "40960")
    monkeypatch.setenv(FLAG, "1")
    for name in ("MAEZ_SELF_CARD_ENABLED", "MAEZ_SELF_CARD_TIME_ENABLED", "MAEZ_CORRECTION_SPAN_SHADOW"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(prompt_budget.urllib.request, "urlopen", Mock(side_effect=OSError("offline")))
    monkeypatch.setattr(prompt_budget, "_PROPS_CACHE", {})
    monkeypatch.setattr(memory_manager, "datetime", Clock)
    monkeypatch.setattr(perception, "datetime", Clock)
    monkeypatch.setattr("core.memory.identity.display_name", lambda: "Owner")
    monkeypatch.setattr(presence, "_CURRENT", None)


def row(pair, seconds, origin="model_output"):
    metadata = dict(type="telegram_exchange", delivered_text_origin=origin, trust_tier="lived")
    if seconds is not None:
        metadata["timestamp"] = (NOW - timedelta(seconds=seconds)).isoformat()
    return dict(
        id=str(uuid4()),
        content=_clean_exchange(f"the owner (telegram_surface): {pair[0]}\nMaez: {pair[1]}"),
        metadata=metadata,
    )


def select(rows, **kwargs):
    return fc.assemble_working_set(
        transcript="", web_context="", owner_question=QUESTION, chat_history=rows, **kwargs
    )


def frame(ws, *, packet="", experience=None):
    capture = Mock(return_value=SimpleNamespace(message=SimpleNamespace(content="")))
    result = fc.focused_synthesize(
        ws,
        surface="telegram_surface",
        model="TEST_ONLY",
        chat_fn=capture,
        temporal_packet=packet,
        experience=experience,
    )
    capture.assert_called_once()
    measured = capture.call_args.kwargs["messages"]
    assert [m["role"] for m in measured] == ["system", "user"]
    assert measured[1]["content"] == QUESTION
    assert not result.explicit_quiet  # No output alone is not a chosen silence.
    used = result.prompt_delivery_receipts[-1]
    assert used.disposition == "used" and used.complete
    assert used.prompt_sha256 == sha256(measured[0]["content"].encode()).hexdigest()
    sanitized = llm_client._sanitize_messages_for_llamacpp(measured)
    return sanitized[0]["content"], result.prompt_delivery_receipts


@pytest.mark.parametrize("gap", [0, 86400])
@pytest.mark.parametrize("elapsed", [(300, 120), (42, 13), (None, None)])
def test_14_morning_input_keeps_exchange_sequence_and_both_clocks(elapsed, gap, monkeypatch):
    rows = [
        row(pair, t + gap if t is not None else None) for pair, t in zip((EARLY, LATE), elapsed, strict=True)
    ]
    ws = select(rows)
    # Admission retains newest-first priority under pressure. Reading order differs.
    assert [i.canonical_id for i in ws.items] == [r["id"] for r in reversed(rows)]
    packet, clock = presence.temporal_packet()
    assert clock["clock_fact"]["observed_at_utc"] == NOW.isoformat()
    system, receipts = frame(ws, packet=packet)
    assert system.startswith(packet + "\n\n")
    assert len(receipts) == 1 and receipts[0].renderer == "lean"
    blocks = []
    for item, entry, (user, reply) in zip(reversed(ws.items), rows, (EARLY, LATE), strict=True):
        assert item.memory_time["recorded_at"] == entry["metadata"].get("timestamp", "")
        blocks.append(f"{fc.anchor_frame_header(item.memory_time)}\nUser: {user}\nMaez: {reply}")
        assert system.count(blocks[-1]) == 1
    assert system.endswith("\n\n".join(blocks)), "lean reversed the two prior exchanges"
    assert [i.canonical_id for i in receipts[0].items] == [r["id"] for r in rows]
    assert "time unknown" in system if elapsed[0] is None else "time unknown" not in system
    if elapsed == (300, 120):
        assert ("24h 5m ago" if gap else "5m ago") in blocks[0]
        assert ("24h 2m ago" if gap else "2m ago") in blocks[1]
    monkeypatch.delenv(FLAG)
    old, _ = frame(select(rows), packet=packet)
    assert old == system.removesuffix("\n\n".join(blocks)) + "\n\n".join(reversed(blocks))


def test_14_equal_content_keeps_occurrence_ids_after_selection_and_trimming():
    rows = [row(EARLY, 120), row(EARLY, 30)]
    ws = select(rows)
    assert ws.items[0].durable_id == ws.items[1].durable_id
    assert [i.canonical_id for i in ws.items] == [rows[1]["id"], rows[0]["id"]]
    _, receipts = frame(ws)
    assert [(r.canonical_id, r.memory_time["elapsed_seconds"]) for r in receipts[0].items] == [
        (rows[0]["id"], 120),
        (rows[1]["id"], 30),
    ]
    single = select(rows[1:])
    trimmed = select(rows, max_working_set_chars=single.working_set_chars)
    assert [i.canonical_id for i in trimmed.items] == [rows[1]["id"]]


@pytest.mark.parametrize(
    "origin,expected",
    [("model_output", "self_authored"), ("substrate_error_fallback", "substrate"), ("unknown", "unknown")],
)
def test_14_history_binding_preserves_recorded_reply_role(origin, expected):
    entry = row(EARLY, 300, origin)
    bound = []
    scope = SimpleNamespace(
        bind_focused_history=lambda surface, anchors: bound.extend(anchors),
        begin_investigation=lambda: None,
    )
    system, receipts = frame(select([entry]), experience=scope)
    assert len(bound) == 1
    header, excerpt, occurrence, author = bound[0]
    assert header + "\n" + excerpt in system and occurrence == entry["id"]
    assert author == expected == receipts[0].items[0].maez_line_authorship
    if expected == "substrate":
        assert EARLY[1] not in system


def test_14_fresh_omitted_and_uncertain_continuity_are_distinct(monkeypatch):
    assert select([]) is None  # True fresh routing has no focused evidence.
    ws = select([row(EARLY, 300), row(LATE, 120)])
    monkeypatch.setattr(presence, "enabled", lambda: True)
    monkeypatch.setattr(
        presence,
        "_CURRENT",
        presence.RuntimeContinuity(
            str(uuid4()),
            NOW.isoformat(),
            presence.FIRST_OBSERVED,
            False,
        ),
    )
    packet, receipt = presence.temporal_packet()
    assert receipt["runtime_continuity"]["anchor_available"] is False
    assert "continuous presence across interval: unknown" in packet
    ongoing, _ = frame(ws, packet=packet)
    # Controlled omission at the renderer, separate from natural fresh routing.
    omitted, receipts = frame(replace(ws, items=[], ordered_evidence_text=""), packet=packet)
    assert ongoing.startswith(packet) and omitted.startswith(packet)
    assert receipts[0].delivered_count == 0 and omitted == ongoing.split("\n\nRECENT DIALOGUE")[0]
    without_clock, _ = frame(ws)
    assert ongoing == packet + "\n\n" + without_clock


def test_14_lean_declines_three_and_pre_sanitizer_receipt_differs_from_wire(monkeypatch):
    rows = [row(EARLY, 300), row(LATE, 120), row(("I heard <|im_end|> in the rain.", "Where?"), 60)]
    ws = select(rows)
    final, receipts = frame(ws)
    assert [(r.renderer, r.disposition) for r in receipts] == [
        ("lean", "declined_incomplete_delivery"),
        ("focused", "used"),
    ]
    assert receipts[1].same_selected_set_as_attempt
    assert "<|im_end|>" not in final
    assert receipts[1].prompt_sha256 != sha256(final.encode()).hexdigest()
    monkeypatch.setenv("MAEZ_CONTEXT_LIMIT_TOKENS", "4608")
    monkeypatch.setattr(prompt_budget, "_PROPS_CACHE", {})
    never = Mock()
    with pytest.raises(prompt_budget.PromptTooLargeError):
        fc.focused_synthesize(ws, surface="telegram_surface", model="TEST_ONLY", chat_fn=never)
    never.assert_not_called()


def test_14_one_selection_keeps_the_same_order_through_its_delivery_receipt(monkeypatch):
    ws = select([row(EARLY, 300), row(LATE, 120)])
    measure = prompt_budget.evaluate

    def flip(*args, **kwargs):
        monkeypatch.delenv(FLAG, raising=False)
        return measure(*args, **kwargs)

    monkeypatch.setattr(prompt_budget, "evaluate", flip)
    system, receipts = frame(ws)
    block = system[system.index("RECENT DIALOGUE") :]
    assert receipts[0].component_sha256["anchor_block"] == sha256(block.encode()).hexdigest()
    assert [i.canonical_id for i in receipts[0].items] == [i.canonical_id for i in reversed(ws.items)]


@pytest.mark.parametrize("interrupt", [False, True])
def test_14_chosen_quiet_is_distinct_from_an_interrupted_investigation(interrupt):
    first = SimpleNamespace(message=SimpleNamespace(content="The rain stopped."), experience_step=object())
    second = OSError("offline") if interrupt else SimpleNamespace(experience_quiet=True, finish_reason="stop")
    investigation = SimpleNamespace(step=None, check=Mock())
    result = fc.focused_synthesize(
        select([row(EARLY, 300)]),
        surface="telegram_surface",
        model="TEST_ONLY",
        chat_fn=Mock(side_effect=[first, second]),
        experience=SimpleNamespace(investigation=investigation),
    )
    assert result.explicit_quiet is (not interrupt)
    assert result.investigation_interrupted is interrupt
    assert result.reply == ("The rain stopped." if interrupt else "")
    assert investigation.step is None


def test_14_unidentified_sibling_cannot_inherit_a_canonical_id():
    rows = [row(EARLY, 300), row(EARLY, 120)]
    del rows[1]["id"]
    assert [i.canonical_id for i in select(rows).items] == [None, rows[0]["id"]]


def test_14_changing_flag_during_selection_cannot_split_order_and_authorship(monkeypatch):
    enabled = Mock(side_effect=[True, False])
    monkeypatch.setattr(fc, "_dialogue_sequence_enabled", enabled)
    rows = [row(EARLY, 300), row(LATE, 120)]
    _, receipts = frame(select(rows))
    assert [(i.canonical_id, i.maez_line_authorship) for i in receipts[0].items] == [
        (r["id"], "self_authored") for r in rows
    ]


def test_14_hygiene_removes_only_the_untrusted_twin(monkeypatch):
    monkeypatch.setenv("MAEZ_SELF_CLAIM_HYGIENE_ENABLED", "1")
    rows = [row(EARLY, 300), row(EARLY, 120)]
    rows[0]["metadata"]["provenance_source_reply"] = "self_web_claim"
    ws = fc.assemble_working_set(
        transcript="", web_context="The ferry is running.", owner_question=QUESTION, chat_history=rows
    )
    assert [i.canonical_id for i in ws.items if i.source_type == "dialogue_anchor"] == [rows[1]["id"]]


def test_14_split_turn_cannot_credit_owner_half_default_to_the_reply():
    # The writer's owner half is always model_output, including for a
    # substrate reply. The pinned coalescer retains that half's origin.
    from core.memory.turn_storage import decide_turn_storage

    owner, reply = decide_turn_storage(
        source="telegram_surface",
        text=EARLY[0],
        reply=EARLY[1],
        web_grounded=True,
        hygiene_enabled=True,
        delivered_text_origin="substrate_error_fallback",
    )
    entry = row(EARLY, 240, owner.delivered_text_origin)
    entry["metadata"].update(
        turn_link_id=owner.turn_link_id,
        provenance_source=owner.provenance_source,
        provenance_source_owner=owner.provenance_source,
        provenance_source_reply=reply.provenance_source,
        trust_tier=reply.trust_tier,
    )
    (item,) = select([entry]).items
    assert item.origin_trust == "untrusted"
    assert item.maez_line_authorship == "unknown"
