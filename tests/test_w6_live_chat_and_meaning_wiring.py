"""Decision 29 / ADR 0034. Exercise the daemon and delivered corrections on private fixtures."""

import builtins
from dataclasses import replace
import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from core.cognition import chat_organism_hooks as hooks, envelope_builder
from core.cognition.self_chronology import ApertureCoverage
from core.plastic import meaning_grounding as grounding
from core.plastic.meaning_ledger import CorrectionEvent, MeaningLedger
from tests import test_meaning_grounding as meaning
from tests.test_w5_daemon_organism_wiring import (
    CHRONOLOGY,
    COMPETENCE,
    DRAFT,
    EVENTS,
    FEATURES,
    SCANS,
    _shadow_rows,
    isolated as isolated,
)

RECEIPT = dict(delivered_ids=["a", "a"], trimmed_ids=["a", "b", "c"])
MEASURED = SimpleNamespace(prompt_tokens=321, context_limit=4096)


@pytest.fixture
def chat(isolated, monkeypatch, tmp_path):
    from core.routing import prompt_budget
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    monkeypatch.setenv(COMPETENCE, "1")
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    monkeypatch.setenv("MAEZ_CONTEXT_LIMIT_TOKENS", "4096")
    monkeypatch.setattr(prompt_budget, "log_composition", Mock())
    monkeypatch.setattr(
        prompt_budget, "count_prompt_tokens", lambda *a, **k: pytest.fail("tokenizer")
    )
    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.memory.format_for_prompt_with_receipt = Mock(return_value=("memory", RECEIPT))
    state = SimpleNamespace(
        daemon=daemon, before=[], prompts=[], audit={}, finish="stop", draft=DRAFT
    )
    state.budget = Mock(return_value=(MEASURED, False, "fixture"))
    monkeypatch.setattr(prompt_budget, "evaluate_fail_safe", state.budget)

    def audit(text, *, outcome, **kwargs):
        outcome.update(state.audit)
        return "replacement" if outcome.get("mode") == "shortcircuit" else text

    def generate(*, messages, **kwargs):
        state.prompts.append(messages)
        state.before.append(
            _shadow_rows(tmp_path) if (tmp_path / ".organism_shadow").exists() else []
        )
        return SimpleNamespace(
            message=SimpleNamespace(content=state.draft), finish_reason=state.finish
        )

    def send(text="How was the night?", **kwargs):
        return daemon.handle_message(
            text, source="telegram_surface", temporal_packet="NOW", **kwargs
        )

    state.send = send
    with (
        helper._handle_message_mock_stack(isolated, {}, audit_side_effect=audit),
        patch("core.llm_client.chat", side_effect=generate),
    ):
        yield state
    daemon._close_organism_shadows()
    hooks._clear_bridge()


def workshop(success):
    return dict(
        name="workshop_skill",
        call_id="root",
        exec_state=dict(
            execution_root_id="root",
            authority_decision="permitted",
            execution_started=True,
            execution_completed=success,
            result_status="success" if success else "runtime_error",
            failure_phase="" if success else "runtime",
        ),
        output_summary=json.dumps(dict(ok=True, operation="verify", attempt_id=8, recorded_at=4)),
    )


def test_flag_off_and_competence_only_keep_prompt_bytes(chat, monkeypatch, tmp_path):
    monkeypatch.setenv(COMPETENCE, "true")
    with (
        patch.object(hooks, "chat_recall_apertures") as recall,
        patch.object(hooks, "chat_workshop_evidence") as tools,
    ):
        assert chat.send(tool_calls=[workshop(False)]) == DRAFT
        recall.assert_not_called()
        tools.assert_not_called()
    assert not (tmp_path / ".organism_shadow").exists()
    monkeypatch.setenv(COMPETENCE, "1")
    assert chat.send(tool_calls=[workshop(False)]) == DRAFT
    assert chat.prompts[0] == chat.prompts[1]
    assert "apertures" not in envelope_builder.build_envelope.call_args.kwargs
    rows = _shadow_rows(tmp_path)
    assert chat.before == [[], rows[:1]]
    assert [(r[0], r[1], r[3]) for r in rows] == [("turn-1", None, 0), ("turn-1", "mechanical", 0)]
    features = json.loads(rows[0][2])["features"]
    assert (features["prompt_tokens"], features["n_ctx"]) == (321, 4096)
    assert (features["aperture"]["observed_count"], features["aperture"]["total_count"]) == (1, 3)
    for name in ("recall_entropy", "multi_hop_density", "arithmetic_density", "temporal_density"):
        assert features[name] == 0.5
    assert json.loads(rows[1][2])["error"] is True  # stop does not cancel a Workshop failure


@pytest.mark.parametrize("shadow", [False, True])
def test_workshop_and_caller_events_reach_envelope_and_check(chat, monkeypatch, tmp_path, shadow):
    monkeypatch.setenv(CHRONOLOGY, "1")
    monkeypatch.setenv(COMPETENCE, str(int(shadow)))
    scans = iter(SCANS) if shadow else None
    assert (
        chat.send(tool_calls=[workshop(True)], self_events=iter(EVENTS[:1]), apertures=scans)
        == DRAFT
    )
    kwargs = envelope_builder.build_envelope.call_args.kwargs
    assert kwargs["self_events"] == EVENTS
    assert kwargs["apertures"] == (SCANS if shadow else (ApertureCoverage(1, 3),))
    if shadow:
        rows = _shadow_rows(tmp_path)
        assert json.loads(rows[0][2])["features"]["aperture"]["total_count"] == 5
        assert [r[1] for r in rows] == [None, "mechanical"]
        assert json.loads(rows[1][2])["error"] is True
    else:
        assert not (tmp_path / ".organism_shadow").exists()


@pytest.mark.parametrize(
    "finish, audit, mechanical, testimony",
    [
        ("length", dict(standing="prefilter_clean"), True, None),
        ("stop", dict(mode="shortcircuit", standing="rewritten", flag_count=1), False, True),
        (None, dict(mode="sentence", standing="rewritten", flag_count=2), None, True),
        (None, dict(mode="sentence", standing="rewritten", flag_count=0), None, None),
        ("stop", dict(support_verdict="SUPPORTED"), False, False),
        ("stop", dict(support_verdict="UNSUPPORTED"), False, True),
    ],
)
def test_distinct_outcomes_and_local_fallback(chat, tmp_path, finish, audit, mechanical, testimony):
    from core.routing import prompt_budget as budget

    chat.finish, chat.audit = finish, audit
    chat.budget.return_value = (None, False, "fixture")
    with patch("core.ledger.writer.try_write_turn", return_value=None):
        assert chat.send(apertures=()) == (
            "replacement" if audit.get("mode") == "shortcircuit" else DRAFT
        )
    rows = _shadow_rows(tmp_path)
    assert chat.before == [rows[:1]]
    assert all(r[0] == "trace-harness" and r[3] == 0 for r in rows)
    features = json.loads(rows[0][2])["features"]
    (messages,) = chat.prompts
    assert features["prompt_tokens"] == (
        budget._TEMPLATE_PRELUDE_TOKENS
        + len(messages) * budget._PER_MESSAGE_OVERHEAD_TOKENS
        + int(sum(len(m["content"].encode()) for m in messages) / budget._FALLBACK_CHARS_PER_TOKEN)
    )
    assert features["aperture"]["total_count"] == 0
    assert [(r[1], json.loads(r[2])["error"]) for r in rows[1:]] == [
        (stream, error)
        for stream, error in (("mechanical", mechanical), ("testimony", testimony))
        if error is not None
    ]


@pytest.fixture
def focused(chat, monkeypatch):
    from core.routing import focused_cognition as fc

    chat.budget.return_value = (None, True, "fixture")
    monkeypatch.setattr(
        fc, "assemble_working_set", lambda **kw: SimpleNamespace(held_now_alloc=None, items=())
    )
    monkeypatch.setattr(fc, "record_focused_cognition_run", Mock())
    monkeypatch.setattr(
        fc, "check_groundedness", Mock(return_value=fc.GroundednessVerdict("grounded", 1, []))
    )
    with patch("daemon.maez_daemon._owner_focused_reply") as synth:
        yield synth


@pytest.mark.parametrize("truncated, dated", [(True, False), (False, False), (True, True)])
def test_focused_rejection_does_not_score_substrate_fallback(
    chat, focused, tmp_path, truncated, dated
):
    from core.routing.llm_client import LlamaCppContextRejected, OwnerReplyTruncated

    chat.audit = dict(support_verdict="SUPPORTED")
    exc = OwnerReplyTruncated() if truncated else LlamaCppContextRejected(100, 80)

    def reject(*args, **kwargs):
        chat.before.append(
            _shadow_rows(tmp_path) if (tmp_path / ".organism_shadow").exists() else []
        )
        raise exc

    focused.side_effect = reject
    assert chat.send("What did we note around April 27?" if dated else "How was the night?")
    focused.assert_called_once()
    assert focused.call_args.kwargs["date_addressed"] is dated
    assert not chat.prompts
    rows = _shadow_rows(tmp_path)
    assert chat.before == [rows[:1]]
    assert [r[1] for r in rows] == ([None, "mechanical"] if truncated else [None])
    if truncated:
        assert json.loads(rows[1][2])["error"] is True


@pytest.mark.parametrize("case", ["empty", "empty_length", "legacy_rejection", "photo"])
def test_substrate_text_never_earns_testimony(chat, tmp_path, case):
    from core.routing import focused_cognition as fc
    from core.routing.llm_client import OwnerReplyTruncated

    chat.audit = dict(support_verdict="SUPPORTED")
    if case == "photo":
        result = fc.FocusedResult("fixture", [], 0, receipt_reason="deterministic_fallback")
        with (
            patch.object(fc, "photo_focused_synth_enabled", return_value=True),
            patch.object(fc, "synthesize_photo_turn", return_value=result),
        ):
            assert chat.send(photo_analysis="fixture") == result.reply
    elif case == "legacy_rejection":
        with patch("core.llm_client.chat", side_effect=OwnerReplyTruncated):
            assert chat.send()
    else:
        chat.draft = ""
        chat.finish = "length" if case == "empty_length" else "stop"
        assert chat.send()
    rows = _shadow_rows(tmp_path)
    if case in ("legacy_rejection", "empty_length"):
        assert [r[1] for r in rows] == [None, "mechanical"]
        assert json.loads(rows[1][2])["error"] is True
    else:
        assert [r[1] for r in rows] == [None]


def test_focused_to_legacy_fallback_issues_one_forecast(chat, focused, tmp_path):
    focused.side_effect = RuntimeError
    with patch.object(
        chat.daemon, "_competence_shadow_pre_turn", wraps=chat.daemon._competence_shadow_pre_turn
    ) as pre:
        assert chat.send() == DRAFT
        pre.assert_called_once()
    focused.assert_called_once()
    assert [r[1] for r in _shadow_rows(tmp_path)] == [None, "mechanical"]


def test_camera_and_shadow_failures_preserve_reply(chat, monkeypatch, isolated, tmp_path):
    with patch.object(isolated, "answer_camera_presence_question", return_value="fixture"):
        assert chat.send() == "fixture"
    assert not (tmp_path / ".organism_shadow").exists()
    monkeypatch.setenv(CHRONOLOGY, "1")
    with (
        patch.object(chat.daemon, "_verify_reply_chronology", side_effect=ValueError),
        patch.object(chat.daemon, "_competence_shadow_pre_turn", side_effect=ValueError) as pre,
    ):
        assert chat.send(self_events=EVENTS) == DRAFT
        pre.assert_called_once()


def test_observer_failures_cannot_replace_reply_or_bypass_audit(chat, tmp_path):
    chat.audit = dict(support_verdict="UNSUPPORTED")
    with (
        patch("daemon.maez_daemon._chronology_inputs", side_effect=ValueError),
        patch.object(
            chat.daemon, "_competence_shadow_observe_mechanical", side_effect=ValueError
        ) as mechanical,
        patch.object(
            chat.daemon, "_competence_shadow_observe_testimony", side_effect=ValueError
        ) as testimony,
        patch("core.ledger.writes_flag.ledger_writes_enabled", return_value=True),
        patch("core.ledger.writes_flag.ledger_commits_paused", return_value=True),
        patch("core.ledger.model_reply_persistence.submit_user_message", return_value="spooled"),
    ):
        assert chat.send() == DRAFT
    mechanical.assert_called_once()
    testimony.assert_called_once()
    assert [(r[0], r[1]) for r in _shadow_rows(tmp_path)] == [("spooled", None)]


@pytest.fixture
def delivered(monkeypatch, tmp_path):
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1")
    monkeypatch.setattr(grounding, "_RAM", grounding._Ram())
    book = MeaningLedger(db_path=tmp_path / "private" / "ledger.db")
    monkeypatch.setattr(grounding, "get_live_meaning_ledger", lambda: book)
    turn = meaning.offered_turn(grounding, book, turn_id="original:7")
    yield turn
    grounding.let_go()


def correction(turn, seq, opening, *, owner=True, event_id="corr:later"):
    event = CorrectionEvent(
        event_id,
        grounding.SPEAKER,
        turn.scope,
        turn.cue,
        "reject",
        pick_seq=seq,
        rejects=(turn.offered,),
    )
    return grounding.open_meaning_turn(
        text=turn.cue,
        chat_id=turn.chat_id,
        turn_id="later",
        opening=opening,
        owner_authenticated=owner,
        correction=event,
    )


def test_delivered_correction_joins_daemon_ticket_without_changing_mechanics(
    chat, focused, delivered, tmp_path, caplog
):
    from core.routing.focused_cognition import FocusedResult

    caplog.set_level(logging.DEBUG)
    chat.audit = dict(standing="prefilter_clean", rewritten=False)
    focused.return_value = FocusedResult(
        meaning.REPLY,
        [],
        0,
        prompt_delivery_receipts=(meaning.receipt(),),
        finish_reason="stop",
    )
    assert chat.send(delivered.said, meaning_turn=delivered) == meaning.REPLY
    assert grounding.awaiting_delivery(delivered.chat_id, delivered.turn_id)
    seq = grounding.settle_delivery(delivered.chat_id, delivered.turn_id, meaning.there())
    opening = grounding.take_open_pick(delivered.chat_id)
    pick = opening[0]
    assert delivered.cue not in repr(pick)
    assert pick.receipt.event_id == f"pick:{delivered.turn_id}"
    bridge = chat.daemon._competence_shadow_bridge
    before = json.loads(bridge.save_state()[:-32])["heads"]
    assert correction(delivered, seq, opening).state == "REJECTED_ONLY"
    after = json.loads(bridge.save_state()[:-32])["heads"]
    assert before["mechanical"] == after["mechanical"]
    assert before["testimony"] != after["testimony"]
    rows = _shadow_rows(tmp_path)
    assert [r[1] for r in rows] == [None, "mechanical", "testimony"]
    assert all(r[0] == delivered.turn_id and r[3] == 0 for r in rows)
    assert json.loads(rows[-1][2])["error"] is True
    assert delivered.cue not in caplog.text
    for file in (tmp_path / ".organism_shadow").iterdir():
        assert delivered.cue.encode() not in file.read_bytes()


@pytest.mark.parametrize(
    "case",
    [
        "off",
        "superseded",
        "unauthenticated",
        "absent",
        "mismatch",
        "no_seq",
        "no_receipt",
        "bad_prefix",
        "empty_suffix",
        "failure",
    ],
)
def test_correction_requires_kept_link_and_fails_open(
    chat, delivered, tmp_path, monkeypatch, caplog, case
):
    seq = meaning.answered(grounding, delivered)
    pick, ordinal = grounding.take_open_pick(delivered.chat_id)
    if case == "off":
        monkeypatch.setenv(COMPETENCE, "0")
        original_import = builtins.__import__

        def check_import(name, *args, **kwargs):
            if name.startswith(
                ("core.cognition.chat_organism_hooks", "core.plastic.competence", "torch")
            ):
                pytest.fail("Disabled correction observer imported a shadow or model dependency")
            return original_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", check_import)
    else:
        assert chat.daemon._competence_shadow_pre_turn(delivered.turn_id, FEATURES)
    if case == "superseded":
        newer = grounding.take_open_pick(delivered.chat_id)
        assert correction(delivered, seq, newer, event_id="corr:newer")
    elif case == "absent":
        pick = None
    elif case == "mismatch":
        pick = replace(pick, seq=seq + 1)
    elif case == "no_seq":
        pick = replace(pick, seq=None)
    elif case == "no_receipt":
        pick = replace(pick, receipt=None)
    elif case in ("bad_prefix", "empty_suffix"):
        event_id = "pick:" if case == "empty_suffix" else delivered.turn_id
        pick = replace(pick, receipt=replace(pick.receipt, event_id=event_id))
    with patch.object(
        hooks, "chat_observe_testimony", wraps=hooks.chat_observe_testimony
    ) as observe:
        if case == "failure":
            observe.side_effect = ValueError(delivered.cue)
        result = correction(delivered, seq, (pick, ordinal), owner=case != "unauthenticated")
        if case == "failure":
            observe.assert_called_once()
            assert delivered.cue not in caplog.text
        elif case != "mismatch":
            observe.assert_not_called()
    if case == "unauthenticated":
        assert result is None
    else:
        assert result.state == "REJECTED_ONLY"
    if case == "off":
        assert not (tmp_path / ".organism_shadow").exists()
    else:
        assert [r[1] for r in _shadow_rows(tmp_path)] == [None]
