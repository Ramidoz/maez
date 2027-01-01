"""Owner chat hooks, isolated ledgers only. Decision 29, DNS rulings 3–5."""

import ast
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from io import BytesIO
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.cognition import envelope_builder as eb
from core.cognition.self_chronology import ApertureCoverage, SelfEvent
from core.plastic.meaning_ledger import CorrectionEvent, MeaningLedger, PickReceipt, TargetRef

ROOT = Path(__file__).resolve().parents[1]
SHADOW = "MAEZ_COMPETENCE_SHADOW"
CHRONO = "MAEZ_SELF_CHRONOLOGY_ENVELOPE"
EVENTS = [SelfEvent("skill_attempt", 7, 2), SelfEvent("skill_attempt", 8, 4)]
DRAFT = "Attempt #8 at 00:00:02Z before attempt #7."
FRAME = [dict(role="user", content="private input")]


@pytest.fixture
def hooks(monkeypatch, tmp_path):
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setenv(SHADOW, "1")
    monkeypatch.setenv(CHRONO, "1")
    monkeypatch.setenv("MAEZ_CONTEXT_LIMIT_TOKENS", "4096")
    from core.cognition import chat_organism_hooks as h

    assert Path(h.__file__).resolve() == ROOT / "core/cognition/chat_organism_hooks.py"
    yield h
    h._clear_bridge()


@pytest.mark.parametrize("flag", [None, "0", "true", " 1"])
def test_disabled_no_io_even_after_enable(hooks, monkeypatch, flag):
    from core.infra import paths

    assert hooks.get_chat_bridge() is not None
    for name in (SHADOW, CHRONO):
        if flag is None:
            monkeypatch.delenv(name)
        else:
            monkeypatch.setenv(name, flag)
    with monkeypatch.context() as mp:

        def forbidden(*args, **kwargs):
            pytest.fail("off hook touched filesystem or consumed input")

        mp.setattr(paths, "data_dir", forbidden)
        mp.setattr(Path, "mkdir", forbidden)
        mp.setattr(sqlite3, "connect", forbidden)
        events = iter(forbidden, None)
        assert hooks.get_chat_bridge() is None
        assert hooks.chat_chronology_envelope_kwargs(self_events=events, apertures=events) == {}
        assert hooks.chat_verify_reply_chronology(DRAFT, events) == ()
        assert hooks.chat_pre_turn("x", prompt_tokens=1, n_ctx=4) is None
        assert hooks.chat_observe_mechanical("x", workshop_error=True) is None
        assert hooks.chat_observe_testimony("x", support="UNSUPPORTED") is None
        assert hooks.chat_generation_ticket(events) is None
        assert hooks.chat_workshop_evidence(events) == (None, ())


def test_fresh_process_no_io_or_model_imports(tmp_path):
    code = """
import os, sys
from core.cognition import chat_organism_hooks as h
blocked = []
def audit(event, args):
    if event in ('open', 'os.mkdir', 'os.listdir', 'os.scandir', 'sqlite3.connect'):
        blocked.append(event)
sys.addaudithook(audit)
h.chat_pre_turn('off', prompt_tokens=3, n_ctx=12)
h.chat_observe_mechanical('off', truncated=False)
h.chat_observe_testimony('off', support='SUPPORTED')
h.chat_chronology_envelope_kwargs()
h.chat_verify_reply_chronology('', [1])
assert not blocked, blocked
os.environ['MAEZ_COMPETENCE_SHADOW'] = os.environ['MAEZ_SELF_CHRONOLOGY_ENVELOPE'] = '1'
assert h.chat_generation_ticket([dict(role='user', content='hello')])
assert h.chat_verify_reply_chronology('attempt #2 before attempt #1',
    [dict(kind='skill_attempt', id=i, at=i) for i in (1,2)])
assert not any('llm_client' in m or m.split('.')[0] in
    {'torch','cuda','nvidia','transformers','llama_cpp','openai','anthropic'} for m in sys.modules)
"""
    subprocess.run(
        [sys.executable, "-B", "-c", code],
        check=True,
        cwd=ROOT,
        env={
            **os.environ,
            SHADOW: "0",
            CHRONO: "0",
            "MAEZ_DATA": str(tmp_path),
            "MAEZ_CONTEXT_LIMIT_TOKENS": "8192",
        },
    )
    source = (ROOT / "core/cognition/chat_organism_hooks.py").read_text()
    assert "/home/" not in source


def test_chronology_uses_same_frozen_witnesses(hooks, monkeypatch):
    monkeypatch.delenv(SHADOW)
    coverage = ApertureCoverage(2, 5)
    args = hooks.chat_chronology_envelope_kwargs(
        self_events=(dict(kind=e.kind, attempt_id=e.id, recorded_at=e.at) for e in EVENTS),
        apertures=iter([coverage]),
    )
    assert args == dict(self_events=tuple(EVENTS), apertures=(coverage,))
    env = eb.build_envelope(
        ledger_db_path=None, signals_present=[], signals_absent=[], tool_results=[], **args
    )
    prompt = eb.render_envelope_for_prompt(env)
    assert "seq#1 < seq#2" in prompt and "query partial [2/5]" in prompt
    errors = hooks.chat_verify_reply_chronology(DRAFT, args["self_events"])
    assert [e.kind for e in errors] == ["timestamp", "order"]
    assert hooks.chat_verify_reply_chronology(DRAFT, []) == ()
    assert hooks.chat_verify_reply_chronology(DRAFT, [object()]) == ()
    assert hooks.chat_chronology_envelope_kwargs(apertures=[object()]) == {}
    assert (
        hooks.chat_chronology_envelope_kwargs(
            self_events=[*EVENTS, SelfEvent("skill_attempt", 7, 3)]
        )
        == {}
    )


def test_ledger_correction_and_support_never_change_mechanical_weights(hooks, tmp_path):
    ledger = MeaningLedger(db_path=tmp_path / "meaning.db")
    ref = TargetRef("episode", "private-target")
    pick = PickReceipt("pick:first", "owner", "standing", "private cue", ref)
    seq = ledger.record_pick(pick)
    event = CorrectionEvent(
        "correction", "owner", "standing", pick.cue, "reject", pick_seq=seq, rejects=(ref,)
    )
    ledger.record_correction(event, owner_authenticated=True)
    bridge = hooks.get_chat_bridge()
    for key in ("first", "second"):
        ticket = hooks.chat_pre_turn(
            key,
            prompt_tokens=20,
            n_ctx=100,
            aperture_observed=2,
            aperture_total=4,
            domain_support_count=2,
        )
        assert ticket.live_influence is False
        assert ticket.features.aperture == ApertureCoverage(2, 4)
    assert hooks.chat_observe_mechanical("first", workshop_error=True).stream == "mechanical"
    violations = hooks.chat_verify_reply_chronology(DRAFT, EVENTS)
    assert hooks.chat_observe_mechanical("second", chronology_violations=violations)
    before = json.loads(bridge.save_state()[:-32])["heads"]["mechanical"]
    assert before["errors"] == 2
    for auth, number in ((False, seq), (True, seq + 1)):
        assert (
            hooks.chat_observe_testimony(
                "first",
                correction_event=event,
                pick=pick,
                pick_seq=number,
                owner_authenticated=auth,
            )
            is None
        )
    assert hooks.chat_observe_testimony("second", support="UNAVAILABLE") is None
    assert bridge.summary()["testimony"].trials == 0
    assert (
        hooks.chat_observe_testimony(
            "first", correction_event=event, pick=pick, pick_seq=seq, owner_authenticated=True
        ).stream
        == "testimony"
    )
    assert hooks.chat_observe_testimony("second", support="UNSUPPORTED").stream == "testimony"
    after = json.loads(bridge.save_state()[:-32])["heads"]
    assert before == after["mechanical"]
    assert after["testimony"]["errors"] == 2
    assert bridge.verify_integrity()
    directory = tmp_path / ".organism_shadow"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    with sqlite3.connect(directory / "competence_shadow.db") as db:
        rows = db.execute("SELECT payload, live_influence FROM competence_shadow_events").fetchall()
    assert len(rows) == 6 and not any(live for _, live in rows)
    assert "private" not in str(rows)


def test_missing_invalid_and_duplicate_witnesses_abstain(hooks):
    assert hooks.chat_pre_turn("x", prompt_tokens=1, n_ctx=0) is None
    assert hooks.chat_pre_turn("x", prompt_tokens=1, n_ctx=4)
    assert hooks.chat_pre_turn("x", prompt_tokens=1, n_ctx=4) is None
    assert hooks.chat_observe_mechanical("x") is None
    assert hooks.chat_observe_mechanical("x", chronology_violations=()) is None
    assert hooks.chat_observe_mechanical("x", truncated=1) is None
    assert hooks.chat_observe_testimony("x", support="guess") is None
    assert hooks.chat_observe_testimony("missing", support="SUPPORTED") is None
    assert hooks.chat_observe_mechanical("x", truncated=False)
    assert hooks.chat_observe_mechanical("x", truncated=True) is None
    assert hooks.chat_observe_testimony("x", support="SUPPORTED")
    assert hooks.get_chat_bridge().summary()["mechanical"].trials == 1


def test_storage_failure_never_escapes(hooks, tmp_path):
    (tmp_path / ".organism_shadow").write_text("occupied")
    assert hooks.get_chat_bridge() is None
    assert hooks.chat_pre_turn("x", prompt_tokens=1, n_ctx=2) is None
    assert hooks.chat_observe_mechanical("x", parse_failed=True) is None
    assert hooks.chat_observe_testimony("x", support="UNSUPPORTED") is None


def test_concurrent_threads_and_independent_writer(hooks, tmp_path):
    from core.plastic.competence_shadow_bridge import CompetenceShadowBridge

    def work(i):
        ticket = hooks.chat_pre_turn(str(i), prompt_tokens=i, n_ctx=200)
        assert ticket and hooks.chat_observe_mechanical(ticket.turn_id, stress_failed=True)
        return hooks.get_chat_bridge()

    with ThreadPoolExecutor(max_workers=6) as pool:
        bridges = list(pool.map(work, range(24)))
    assert len(set(bridges)) == 1
    other = CompetenceShadowBridge(tmp_path / ".organism_shadow/competence_shadow.db")
    try:
        assert other.summary()["mechanical"].trials == 24
        assert hooks.chat_observe_testimony("3", support="UNSUPPORTED")
        assert other.summary()["testimony"].trials == 1
        assert other.verify_integrity()
    finally:
        other.close()


@pytest.mark.parametrize(
    "finish,text,confirmed,expected",
    [
        ("length", "", True, True),
        ("stop", "", True, None),
        ("stop", "reply", True, False),
        ("incomplete", "partial", False, None),
        (None, "reply", True, None),
        ("stop", DRAFT, True, True),
    ],
)
def test_only_witnessed_draft_signals(hooks, finish, text, confirmed, expected):
    receipt = dict(delivered_ids=["a", "a"], trimmed_ids=["b", "a"])
    scans = hooks.chat_recall_apertures(receipt)
    ticket = hooks.chat_generation_ticket(FRAME, apertures=scans)
    assert ticket.features.aperture == ApertureCoverage(1, 2)
    assert ticket.features.domain_support_count == 0
    assert ticket.features.prompt_tokens > 0 and ticket.features.n_ctx == 4096
    response = SimpleNamespace(finish_reason=finish, _terminal_confirmed=confirmed)
    hooks.chat_observe_reply(ticket, response, text, self_events=EVENTS)
    heads = json.loads(hooks.get_chat_bridge().save_state()[:-32])["heads"]
    assert heads["mechanical"]["errors"] == int(expected is True)
    assert hooks.get_chat_bridge().summary()["mechanical"].trials == int(expected is not None)
    assert hooks.get_chat_bridge().summary()["testimony"].trials == 0


def test_workshop_execution_requires_typed_identity_and_clock(hooks):
    state = dict(
        execution_root_id="r",
        authority_decision="permitted",
        execution_started=True,
        execution_completed=False,
        result_status="runtime_error",
        failure_phase="runtime",
    )
    error = dict(name="workshop_skill", call_id="r", exec_state=state)
    assert hooks.chat_workshop_evidence([dict(error, call_id="wrong")]) == (None, ())
    assert hooks.chat_workshop_evidence([dict(error, name="other")]) == (None, ())
    assert hooks.chat_workshop_evidence([{"status": "error"}]) == (None, ())
    success = dict(
        error,
        call_id="verified",
        exec_state=dict(
            state,
            execution_root_id="verified",
            execution_completed=True,
            result_status="success",
            failure_phase="",
        ),
        output_summary=json.dumps(dict(operation="verify", ok=True, attempt_id=7, recorded_at=2)),
    )
    assert hooks.chat_workshop_evidence([None, error, success]) == (True, (EVENTS[0],))


def test_testimony_needs_actual_judge_or_support_verdict(hooks):
    ticket = hooks.chat_generation_ticket(FRAME)
    for audit in (
        dict(mode="judge_unavailable"),
        dict(standing="prefilter_clean"),
        dict(mode="completion_rail", flag_count=1),
        dict(rewritten=True),
    ):
        hooks.chat_observe_audit(ticket, audit)
    assert hooks.get_chat_bridge().summary()["testimony"].trials == 0
    hooks.chat_observe_audit(ticket, dict(mode="sentence", standing="rewritten", flag_count=1))
    assert hooks.get_chat_bridge().summary()["testimony"].trials == 1
    assert hooks.get_chat_bridge().summary()["mechanical"].trials == 0


@pytest.mark.parametrize(
    "filename,handler", [("telegram_voice", "_process_message"), ("web_interface", "chat")]
)
def test_owner_callers_bind_forecasts_and_shared_hooks(filename, handler):
    tree = ast.parse((ROOT / "skills" / f"{filename}.py").read_text())
    fn = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == handler
    )
    calls = sorted((n.lineno, ast.unparse(n.func)) for n in ast.walk(fn) if isinstance(n, ast.Call))

    def lines(suffix):
        return [line for line, name in calls if name.endswith(suffix)]

    assert lines("chat_generation_ticket") and lines("chat_observe_reply")
    assert min(lines("chat_generation_ticket")) < min(lines("_llm_client.chat"))
    assert max(lines("chat_observe_reply")) > max(lines("_llm_client.chat"))
    assert lines("chat_chronology_envelope_kwargs") and lines("chat_observe_audit")
    envelopes = [
        n
        for n in ast.walk(fn)
        if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("build_envelope")
    ]
    for call in envelopes:
        owner = any(
            k.arg == "tool_results" and isinstance(k.value, ast.Name) for k in call.keywords
        )
        assert any(k.arg is None for k in call.keywords) == owner


def test_unlinked_pick_cannot_score_original_forecast(hooks):
    t = hooks.chat_generation_ticket(FRAME)
    ref = TargetRef("entity", "example")
    event = CorrectionEvent("a", "owner", "standing", "cue", "confirm", pick_seq=1, binds=ref)
    for wrong in ("pick:other", "unlinked"):
        pick = PickReceipt(wrong, "owner", "standing", "cue", ref)
        assert (
            hooks.chat_observe_testimony(
                t.turn_id, correction_event=event, pick=pick, pick_seq=1, owner_authenticated=True
            )
            is None
        )
    assert hooks.get_chat_bridge().summary()["testimony"].trials == 0


def test_telegram_incomplete_audit_metadata_preserves_rewrite(hooks, monkeypatch):
    from skills import telegram_voice as tg

    monkeypatch.setattr(
        "core.self_claim_audit.audit",
        lambda *a, **kw: SimpleNamespace(text="audited", rewritten=True),
    )
    assert tg._audit_telegram_reply_with_status("raw", surface="telegram_text", origin_out={}) == (
        "audited",
        True,
        True,
    )


@pytest.fixture
def owner_chat(hooks, monkeypatch, tmp_path):
    monkeypatch.setenv("MAEZ_HOME", str(tmp_path))
    monkeypatch.setenv("MAEZ_LIVED_RECALL", "0")
    monkeypatch.setenv("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
    monkeypatch.setenv("MAEZ_IPHONE_INGEST_TOKEN", "dummy")
    monkeypatch.setattr(eb, "default_ledger_db_path", lambda: None)
    monkeypatch.setattr("core.infra.capability_manual_context.manual_context_snippet", lambda q: "")
    monkeypatch.setattr("core.capability_registry.prompt_snippet", lambda: "")
    memory = Mock()
    memory.format_for_prompt.return_value = "recall"
    memory.format_for_prompt_with_receipt.return_value = (
        "recall",
        dict(delivered_ids=["a"], trimmed_ids=["b"]),
    )
    return memory


def test_telegram_handler_forecasts_before_generation_and_preserves_reply(
    hooks,
    owner_chat,
    monkeypatch,
    tmp_path,
):
    from skills import telegram_voice as tg

    monkeypatch.setattr(tg, "guard_owner_text", Mock(return_value=SimpleNamespace(matched=False)))
    monkeypatch.setattr(
        "core.safety.audit_signal_manifest.default_audit_signals", lambda surface: (["test"], [])
    )
    monkeypatch.setattr(tg, "perception_snapshot", lambda: {})
    monkeypatch.setattr(tg, "format_snapshot", lambda snapshot: "")
    monkeypatch.setattr(tg, "_get_circadian_context", lambda: "")
    monkeypatch.setattr(tg, "_get_public_context_for_telegram", lambda: "")
    monkeypatch.setattr(tg, "_match_intent", lambda text: None)
    monkeypatch.setattr(tg, "_bot_send_chat_action", AsyncMock())
    send = AsyncMock()
    monkeypatch.setattr(tg, "_bot_send_message", send)
    monkeypatch.setattr("core.memory.turn_storage.store_surface_turn", Mock())
    monkeypatch.setattr(
        "core.self_claim_audit.audit",
        Mock(
            return_value=SimpleNamespace(
                text="audited",
                mode="sentence",
                flags=[object()],
                rewritten=True,
                standing="rewritten",
            )
        ),
    )
    instance = object.__new__(tg.TelegramVoice)
    instance.authorized_user, instance.daemon, instance.memory = 42, None, owner_chat
    instance.system_prompt, instance._thread_last_active = "test", 0
    instance._run_jarvis_loop = Mock(return_value="")
    instance._propose_next_step_from_probe = Mock(return_value=None)
    instance._build_actual_state_block = Mock(return_value="")
    instance._detect_and_queue_action = Mock()
    store = Mock()
    instance._get_pipeline = lambda: SimpleNamespace(card_store=store)
    card = dict(status="denied", resolved_at=2, params={"cmd": "example"})
    store.recent_activity_for_chat.return_value = [
        SimpleNamespace(**card),
        SimpleNamespace(**card, request_id="r1"),
    ]
    frames = []
    commitments = []

    def generate(**kw):
        if os.environ[SHADOW] == "1":
            with sqlite3.connect(tmp_path / ".organism_shadow/competence_shadow.db") as db:
                commitments.append(
                    db.execute(
                        "SELECT count(*) FROM competence_shadow_events WHERE stream IS NULL"
                    ).fetchone()[0]
                )
        frames.append(kw["messages"])
        return SimpleNamespace(message=SimpleNamespace(content="draft"), finish_reason="length")

    monkeypatch.setattr("core.llm_client.chat", generate)
    user = SimpleNamespace(id=42)
    update = SimpleNamespace(effective_chat=user, effective_user=user)
    with ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setattr(tg, "get_shared_executor", lambda: executor)
        for shadow, chrono in (("0", "0"), ("1", "0"), ("1", "1")):
            monkeypatch.setenv(SHADOW, shadow)
            monkeypatch.setenv(CHRONO, chrono)
            instance._conversation_thread = []
            result = asyncio.run(
                instance._process_message(update, SimpleNamespace(bot=None), "hey")
            )
            assert result == "audited" and send.call_args.kwargs["text"] == result
            if shadow == "0":
                assert not (tmp_path / ".organism_shadow").exists()
    assert commitments == [1, 2]
    assert frames[0] == frames[1]
    assert "between_turn #r1" in str(frames[2]) and "query partial [1/2]" in str(frames[2])
    assert "BODY ACTIVITY" in str(frames[2])
    assert all(h.trials == 2 for h in hooks.get_chat_bridge().summary().values())


def test_retained_web_owner_and_guest_paths(hooks, owner_chat, monkeypatch, tmp_path):
    from skills import claude_router

    monkeypatch.setattr("skills.user_accounts.UserAccounts", Mock())
    spec = importlib.util.spec_from_file_location("web_fixture", ROOT / "skills/web_interface.py")
    web = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(web)
    monkeypatch.setattr(web, "memory", owner_chat)
    monkeypatch.setattr(web, "guard_owner_text", Mock(return_value=SimpleNamespace(matched=False)))
    monkeypatch.setattr("core.ambient_format.ambient_prompt_block", lambda: "")
    monkeypatch.setattr("core.evolution.subjective_duration.SubjectiveDuration", Mock())
    monkeypatch.setattr(
        "core.evolution.subjective_duration.subjective_duration_prompt_line", lambda **kw: ""
    )
    monkeypatch.setattr("skills.telegram_public.UserProfileStore", Mock())
    monkeypatch.setitem(
        sys.modules, "chromadb", SimpleNamespace(PersistentClient=Mock(side_effect=RuntimeError))
    )
    monkeypatch.setitem(sys.modules, "chromadb.config", SimpleNamespace(Settings=Mock()))
    monkeypatch.setattr(claude_router, "classify", Mock(return_value=Mock(route="local")))
    monkeypatch.setattr(claude_router, "log_trajectory", Mock())
    monkeypatch.setattr("core.safety.audited_output.audit_assistant_text", lambda text, **kw: text)
    monkeypatch.setenv("MAEZ_WEB_TOOL_LOOP", "0")
    web.accounts.get_by_token.return_value = dict(uuid="u", display_name="test")
    data = dict(
        web_token="dummy",
        message="hey",
        support="UNSUPPORTED",
        self_events=[dict(kind="skill_attempt", id=55, at=1)],
    )
    frames = []

    def generate(**kw):
        frames.append(kw["messages"])
        text = "" if len(frames) == 2 else "draft"
        return SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")

    monkeypatch.setattr("core.llm_client.chat", generate)
    assert web.app.test_client().post("/chat", json=data).status_code == 410
    for owner in (False, True):
        web.accounts.get_user_record.return_value = dict(web_owner=owner)
        with web.app.test_request_context("/chat", method="POST", json=data):
            assert web.chat().get_json()["reply"] == "draft"
        if not owner:
            assert not (tmp_path / ".organism_shadow").exists()
    assert "skill_attempt #55" not in str(frames)
    assert "query partial" not in str(frames[0])
    assert len(frames) == 3 and "query partial [1/2]" in str(frames[1])
    assert hooks.get_chat_bridge().summary()["mechanical"].trials == 1
    assert hooks.get_chat_bridge().summary()["testimony"].trials == 0

    # Trusted tool results on the optional loop precede synthesis. Observe one
    # failure despite finish_reason=stop, and keep self-event metadata local.
    monkeypatch.setenv("MAEZ_WEB_TOOL_LOOP", "1")
    calls = []
    for root, status in (("a", "success"), ("b", "runtime_error")):
        ok = status == "success"
        calls.append(
            dict(
                name="workshop_skill",
                call_id=root,
                exec_state=dict(
                    execution_root_id=root,
                    authority_decision="permitted",
                    execution_started=True,
                    execution_completed=ok,
                    result_status=status,
                    failure_phase="" if ok else "runtime",
                ),
                output_summary=json.dumps(
                    dict(operation="verify", ok=True, attempt_id=7, recorded_at=2)
                )
                if ok
                else "",
            )
        )

    def tool_loop(*args, **kwargs):
        return nullcontext(BytesIO(json.dumps(dict(tool_calls=calls)).encode()))

    monkeypatch.setattr(web.urllib.request, "urlopen", tool_loop)
    monkeypatch.setattr(claude_router, "classify", Mock(return_value=Mock(route="external")))
    monkeypatch.setattr(claude_router, "jarvis_tier_enabled", lambda profile: True)
    cloud = Mock(return_value={"content": "fixture"})
    monkeypatch.setattr(claude_router, "call_claude", cloud)
    with web.app.test_request_context("/chat", method="POST", json=data):
        assert web.chat().get_json()["reply"] == "draft"
    assert "skill_attempt #7" in str(frames[-1])
    assert (
        json.loads(hooks.get_chat_bridge().save_state()[:-32])["heads"]["mechanical"]["errors"] == 1
    )
    assert "skill_attempt #7" not in str(cloud.call_args.kwargs["messages"])
    assert "query partial" not in str(cloud.call_args.kwargs["messages"])

    # Compare the initial commitment with the owner spool receipt. A host can
    # subsequently supply the exact delivered pick without joining by recency.
    from uuid import uuid4

    turn_id = uuid4().hex
    monkeypatch.setenv("MAEZ_WEB_TOOL_LOOP", "0")
    monkeypatch.setattr(eb, "default_ledger_db_path", lambda: str(tmp_path / "spool.db"))
    monkeypatch.setattr(
        "core.ledger.model_reply_persistence.submit_user_message", Mock(return_value=turn_id)
    )
    monkeypatch.setattr("core.ledger.model_reply_persistence.persist_model_reply", Mock())
    with web.app.test_request_context("/chat", method="POST", json=data):
        assert web.chat().get_json()["reply"] == "draft"
    ref = TargetRef("episode", "example")
    ledger = MeaningLedger(db_path=tmp_path / "meaning.db")
    pick = PickReceipt(f"pick:{turn_id}", "owner", "standing", "cue", ref)
    seq = ledger.record_pick(pick)
    event = CorrectionEvent(
        "confirm", "owner", "standing", "cue", "confirm", pick_seq=seq, binds=ref
    )
    ledger.record_correction(event, owner_authenticated=True)
    assert hooks.chat_observe_testimony(
        turn_id, correction_event=event, pick=pick, pick_seq=seq, owner_authenticated=True
    )
    assert hooks.get_chat_bridge().summary()["testimony"].trials == 1


def test_telegram_verified_support_without_judge_flags(hooks, monkeypatch):
    from skills import telegram_voice as tg

    ticket = hooks.chat_generation_ticket(FRAME)
    result = SimpleNamespace(
        text="draft",
        rewritten=False,
        mode="noop",
        standing="unknown",
        flags=[],
        support_verdict="SUPPORTED",
    )
    monkeypatch.setattr("core.self_claim_audit.audit", Mock(return_value=result))
    audit = {}
    tg._audit_telegram_reply_with_status("draft", surface="telegram_text", origin_out=audit)
    hooks.chat_observe_audit(ticket, audit)
    summary = hooks.get_chat_bridge().summary()
    assert summary["testimony"].trials == 1 and summary["mechanical"].trials == 0


def test_busy_shadow_abstains_without_consuming_pending_ticket(hooks, tmp_path):
    ticket = hooks.chat_generation_ticket(FRAME)
    writer = sqlite3.connect(tmp_path / ".organism_shadow/competence_shadow.db")
    try:
        writer.execute("BEGIN IMMEDIATE")
        assert hooks.chat_observe_mechanical(ticket.turn_id, truncated=True) is None
        assert hooks.chat_generation_ticket(FRAME) is None
    finally:
        writer.close()
    assert hooks.chat_observe_mechanical(ticket.turn_id, truncated=True)
    assert hooks.get_chat_bridge().verify_integrity()
