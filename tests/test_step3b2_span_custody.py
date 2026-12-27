"""Owner-span custody at the host boundary, with disposable stores only."""

import ast
import asyncio
from contextlib import nullcontext
from dataclasses import replace
import hashlib
import logging
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest


SHADOW = "MAEZ_CORRECTION_SPAN_SHADOW"
SURFACE = "MAEZ_CORRECTION_SPAN_SURFACE"
SCOPE = dict(speaker_id="owner", surface="telegram_surface", chat_id="72")
STAMP = "2026-12-25T12:01:02+00:00"
LITERAL = "saffron 🪶 café"
TEXT = "\u2003 \t🙂 It's " + LITERAL + " today.\n "
DOC = "📨 Owner: " + TEXT.strip() + "\nMaez: noted"
OWNED = "the owner (telegram_surface): " + LITERAL + "\nMaez: noted"
PRIOR = "the owner (telegram_surface): earlier\nMaez: hm"
DELIVERED = (("ex-1", "E1", None),)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CACHE", "MAEZ_CONFIG", "MAEZ_SURFACE_CACHE_ROOT"):
        monkeypatch.setenv(name, str(tmp_path))
    for name in (
        "MAEZ_MEANING_LEDGER",
        "MAEZ_PLASTIC_BODY_ENABLED",
        "MAEZ_LEDGER_WRITES",
        "MAEZ_COGNITIVE_ANCESTRY",
        SURFACE,
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(SHADOW, "1")
    from core.plastic import meaning_grounding as mg

    yield
    monkeypatch.delenv(SHADOW, raising=False)
    mg.let_go()


@pytest.fixture
def host(tmp_path):
    from core.plastic import meaning_grounding as mg

    identity = tmp_path.name
    ctx = mg.OwnerTurnSpanContext(
        identity, **SCOPE, raw_text=TEXT, observed_at=STAMP, owner_authenticated=True
    )
    start = TEXT.index(TEXT.strip())
    proposal = NS(
        raw_turn_id=identity,
        surface=ctx.surface,
        chat_id=ctx.chat_id,
        span_start=start,
        span_end=start + len(TEXT.strip()),
        relation="unspecified",
        advisor_id="correction_hearing",
        prior_exchange_id="ex-1",
    )
    ledger = Mock()
    ledger.record_span_advice.return_value = 7
    raw = dict(raw_memory_id="raw-8", raw_document=DOC, owner_text=TEXT.strip())
    return NS(mg=mg, ctx=ctx, proposal=proposal, ledger=ledger, raw=raw)


@pytest.mark.parametrize("first", ["proposal", "raw"])
@pytest.mark.parametrize("strip", [True, False])
def test_both_orders_exact_unicode_and_no_authority(host, first, strip):
    h = host
    if not strip:
        h.raw.update(raw_document="prefix" + TEXT, owner_text=TEXT)

    def propose():
        return h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger)

    def settle():
        return h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw)

    a, b = (propose, settle) if first == "proposal" else (settle, propose)
    assert a() is None
    assert h.ledger.mock_calls == []
    assert b() == 7
    assert LITERAL not in repr(h.ctx)
    h.ledger.record_correction.assert_not_called()
    h.ledger.record_span_advice.assert_called_once()
    event = h.ledger.record_span_advice.call_args.args[0]
    assert event.raw_turn_id == "raw-8"
    assert h.raw["raw_document"][event.span_start : event.span_end] == TEXT.strip()
    assert event.span_sha256 == hashlib.sha256(TEXT.strip().encode()).hexdigest()
    assert (event.advisor_id, event.evidential_weight) == ("correction_hearing", 0.0)
    assert (event.relation, event.prior_exchange_id, event.recorded_at) == (
        "unspecified",
        "ex-1",
        STAMP,
    )
    assert all(getattr(event, key) == value for key, value in SCOPE.items())
    assert LITERAL not in repr(event)


@pytest.mark.parametrize(
    "bad",
    [
        {"owner_authenticated": False},
        {"raw_turn_id": "other"},
        {"surface": "other"},
        {"chat_id": "other"},
        {"span_start": -1},
        {"span_end": 0},
        {"span_end": len(TEXT) + 1},
        {"span_start": True},
        {"span_start": 0},
        {"span_start": TEXT.index(LITERAL)},
        {"span_end": TEXT.index(LITERAL) + len(LITERAL)},
        {"relation": "replace"},
        {"advisor_id": "intake_faculty"},
        {"prior_exchange_id": None},
    ],
)
def test_invalid_or_stripped_away_span_never_commits(host, bad):
    h = host
    if "owner_authenticated" in bad:
        h.ctx = replace(h.ctx, **bad)
    else:
        vars(h.proposal).update(bad)
    assert h.mg.register_pending_span_proposal(h.ctx, None, ledger=h.ledger) is None
    assert h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger) is None
    assert h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw, ledger=h.ledger) is None
    assert not h.ledger.mock_calls


@pytest.mark.parametrize(
    "owner,doc",
    [
        (TEXT.strip(), DOC * 2),
        (TEXT, DOC),
        ("", DOC),
        (LITERAL, DOC),
        (TEXT.strip().replace("today", "tonight"), DOC.replace("today", "tonight")),
    ],
)
def test_missing_ambiguous_or_wrong_owner_document(host, owner, doc):
    h = host
    h.mg.settle_turn_raw_memory(
        h.ctx.event_identity,
        raw_memory_id="raw",
        raw_document=doc,
        owner_text=owner,
        ledger=h.ledger,
    )
    assert h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger) is None
    assert not h.ledger.mock_calls


def test_independent_private_ledger_path(tmp_path, monkeypatch):
    from core.plastic import meaning_grounding as mg

    cls = mg.meaning_ledger.MeaningLedger
    if not hasattr(cls, "record_span_advice"):
        monkeypatch.setattr(cls, "record_span_advice", Mock(), raising=False)
    db = mg.get_span_advice_ledger().db_path
    assert db == tmp_path / "memory" / "plastic" / "meaning_ledger.db"
    assert db.stat().st_mode & 0o777 == 0o600


def layer0(**docs):
    """Exact ids only, as Chroma returns them, stamped for this conversation."""
    meta = dict(type="telegram_exchange", origin_surface=SCOPE["surface"], chat_id="72")

    def get(*, ids, include):
        found = [i for i in ids if i in docs]
        return dict(ids=found, documents=[docs[i] for i in found], metadatas=[meta] * len(found))

    memory = Mock()
    memory.raw.get.side_effect = get
    return memory


@pytest.fixture
def ready(host, monkeypatch):
    h = host
    monkeypatch.setenv(SURFACE, "on")
    _whole_span(h, LITERAL)
    h.raw["raw_document"] = OWNED
    h.mg.register_pending_span_proposal(h.ctx, h.proposal)
    assert h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw, ledger=h.ledger) == 7
    h.ledger.span_advices.return_value = (h.ledger.record_span_advice.call_args.args[0],)
    h.memory = layer0(**{"raw-8": OWNED, "ex-1": PRIOR})
    return h


def resolve(h, budget=500):
    return h.mg.resolve_span_annotations(
        **SCOPE, memory=h.memory, ledger=h.ledger, spare_chars=budget, delivered=DELIVERED
    )


def test_verified_exact_fit_content_free_stats_and_private_logs(ready, caplog):
    h = ready
    expected = f'correction read (model, zero weight) · about [E1] · owner wrote at {STAMP}: "{LITERAL}"'
    rendered, stats = resolve(h, len(expected))
    assert rendered == expected
    assert stats == dict(
        candidate_count=1,
        verified_count=1,
        mismatch_count=0,
        fit=True,
        would_surface=True,
        rendered_chars=len(expected),
        spare_chars=len(expected),
    )
    h.ledger.span_advices.assert_called_once_with(**SCOPE, limit=2, answering=frozenset({"ex-1"}))
    assert {tuple(c.kwargs["ids"]) for c in h.memory.raw.get.call_args_list} == {("raw-8",), ("ex-1",)}
    h.mg.let_go()  # Step 5B disabled between turns
    logging.warning("read %s", rendered)
    logging.warning("literal %r", LITERAL)
    assert "read " in caplog.text and LITERAL not in caplog.text
    assert "saffron" not in caplog.text
    out, stats = resolve(h, len(expected) - 1)
    assert not out and not stats["fit"] and stats["rendered_chars"] == 0


@pytest.mark.parametrize("doc", [None, OWNED.replace("café", "cafe"), "", "missing"])
def test_mismatch_silent(ready, doc, caplog):
    if doc == "missing":
        ready.memory.raw.get.side_effect = LookupError(LITERAL)
    else:
        ready.memory = layer0(**{"raw-8": doc, "ex-1": PRIOR})
    out, stats = resolve(ready)
    assert out == "" and stats["mismatch_count"] == 1 and not stats["verified_count"]
    assert LITERAL not in repr(stats) + caplog.text


def test_zero_budget_no_memory_no_advice_and_flags(ready, monkeypatch):
    h = ready
    assert resolve(h, 0)[0] == ""
    monkeypatch.delenv(SHADOW)
    assert resolve(h)[0] == ""
    assert h.mg.get_span_advice_ledger() is None
    assert h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger) is None
    assert h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw, ledger=h.ledger) is None
    h.ledger.record_span_advice.assert_called_once()
    h.ledger.span_advices.assert_not_called()
    monkeypatch.setenv(SHADOW, "yes")
    monkeypatch.delenv(SURFACE)
    assert resolve(h)[0] == ""
    monkeypatch.setenv(SURFACE, "1")
    h.ledger.span_advices.return_value = ()
    assert resolve(h)[0] == ""
    h.memory = None
    assert resolve(h)[0] == ""


def test_no_side_imports():
    from core.plastic import meaning_grounding as mg

    tree = ast.parse(Path(mg.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            line = ast.unparse(node)
            assert "ordinary_experience" not in line and "public_publisher" not in line


@pytest.fixture
def ingress(monkeypatch):
    from daemon import inbound_core
    from core import observability
    from core.cognition import intake_shadow

    monkeypatch.setenv("MAEZ_INTAKE_FACULTY_SHADOW", "1")
    owner = Mock(return_value=True)
    monkeypatch.setitem(
        sys.modules,
        "core.learning.ordinary_experience",
        NS(
            direct_owner=owner,
            QUIET_EXPERIENCE_REPLY=object(),
            open_owner_linux_flow=lambda *a, **k: None,
        ),
    )
    monkeypatch.setattr(inbound_core, "surface_parity_enabled", lambda: False)
    monkeypatch.setattr(observability, "observe_turn", lambda *a, **k: nullcontext(Mock()))
    observer = Mock(side_effect=lambda msg, **kw: logging.warning("intake %s", msg))
    monkeypatch.setattr(intake_shadow, "observe_owner_turn", observer)
    from core.cognition import correction_hearing

    schedule = Mock(return_value="scheduled")
    monkeypatch.setattr(correction_hearing, "schedule", schedule)
    handle = Mock(return_value="reply")
    raw = NS(text=TEXT)
    params = dict(
        daemon=NS(handle_message=handle, memory=None),
        text=TEXT,
        raw_platform_metadata=raw,
        owner_plain_text=True,
        owner_surface_label=SCOPE["surface"],
        chat_id="72",
        resolved_user_id="72",
        reply_to_message_id=None,
        context_note=None,
        photo_analysis=None,
        is_photo_turn=False,
        user_id="72",
        channel="telegram_text",
        owner_auth_factory=Mock(),
        chat_history_turns=2,
        action_engine=None,
        get_pipeline=None,
        chat_history_provider=Mock(),
        try_proposal_intent=AsyncMock(return_value=None),
        try_search_commitment_intent=AsyncMock(return_value=None),
        search_commitment_controller=lambda: None,
        audit_surface_reply=str,
        clean_exchange=str,
        send_intermediate=Mock(),
        send_progress_receipt=Mock(),
    )

    def run(**changes):
        return asyncio.run(inbound_core.run_inbound_turn(**(params | changes)))

    return NS(
        run=run, observer=observer, handle=handle, raw=raw, owner=owner, intake=intake_shadow,
        schedule=schedule, daemon=params["daemon"],
    )


@pytest.mark.parametrize("setting", [None, "off", "invalid"])
def test_shadow_off_keeps_existing_calls(ingress, monkeypatch, setting):
    if setting is None:
        monkeypatch.delenv(SHADOW)
    else:
        monkeypatch.setenv(SHADOW, setting)
    monkeypatch.setenv(SURFACE, "1")
    assert ingress.run(event_identity="update:1") == "reply"
    ingress.observer.assert_called_once_with(
        TEXT.strip(), surface=SCOPE["surface"], chat_id="72", controller=None, memory=None
    )
    assert ingress.handle.call_args.args == (TEXT.strip(), SCOPE["surface"])
    assert "event_identity" not in ingress.handle.call_args.kwargs
    ingress.schedule.assert_not_called()


@pytest.mark.parametrize("identity", ["update:13", ""])
@pytest.mark.parametrize("intake", [True, False])
def test_heard_once_after_dispatch_with_the_ingress_identity(
    ingress, monkeypatch, caplog, identity, intake
):
    if not intake:
        monkeypatch.delenv("MAEZ_INTAKE_FACULTY_SHADOW")
    order = []
    ingress.handle.side_effect = lambda *a, **k: order.append("dispatch") or "reply"
    ingress.schedule.side_effect = lambda *a: order.append("schedule")
    assert ingress.run(event_identity=identity) == "reply"
    assert order == ["dispatch", "schedule"]
    ingress.schedule.assert_called_once()
    ctx, memory = ingress.schedule.call_args.args
    assert memory is ingress.daemon.memory
    assert ctx.event_identity and ctx.event_identity == ingress.handle.call_args.kwargs["event_identity"]
    if identity:
        assert ctx.event_identity == identity
    assert ctx.owner_authenticated is True and ctx.raw_text == TEXT
    assert all(getattr(ctx, key) == value for key, value in SCOPE.items())
    # The 4B faculty is called exactly as it is without this organ, or not at all.
    assert ingress.observer.call_count == int(intake)
    if intake:
        ingress.observer.assert_called_once_with(
            TEXT.strip(), surface=SCOPE["surface"], chat_id="72", controller=None, memory=None
        )
        assert "intake " in caplog.text and LITERAL not in caplog.text


def test_cutoff_is_ingress_not_completion(ingress):
    from datetime import UTC, datetime

    seen = []
    ingress.handle.side_effect = lambda *a, **k: seen.append(datetime.now(UTC)) or "reply"
    before = datetime.now(UTC)
    ingress.run()
    (ctx, _), _ = ingress.schedule.call_args
    assert before <= datetime.fromisoformat(ctx.observed_at) <= seen[0]


@pytest.mark.parametrize("reply", ["", None])
def test_an_empty_reply_is_still_a_completed_dispatch(ingress, reply):
    ingress.handle.return_value = reply
    ingress.run()
    ingress.schedule.assert_called_once()


def test_failed_dispatch_is_not_heard_and_leaves_no_half(ingress, host):
    def handle(*args, **kwargs):
        host.mg.settle_turn_raw_memory(kwargs["event_identity"], **host.raw)
        assert host.mg.span_custody_counts()["waiting"] == 1
        raise RuntimeError("after storage")

    refused = host.mg.span_custody_counts()["refused"]
    ingress.handle.side_effect = handle
    assert "internal error" in ingress.run(event_identity="update:5")
    ingress.schedule.assert_not_called()
    assert host.mg.span_custody_counts() == dict(waiting=0, refused=refused)


def test_hearing_failure_cannot_change_the_reply_or_leak(ingress, caplog):
    caplog.set_level(logging.DEBUG, logger="daemon.inbound_core")
    ingress.schedule.side_effect = RuntimeError(LITERAL)
    assert ingress.run() == "reply"
    logged = "".join(repr(vars(r)) + (r.exc_text or "") for r in caplog.records
                     if r.name == "daemon.inbound_core")
    assert LITERAL not in logged


@pytest.mark.parametrize("kind", ["forward", "photo", "stranger", "assembled", "empty"])
def test_no_custody_for_ineligible_turns(ingress, kind):
    if kind == "forward":
        ingress.raw.forward_origin = object()
    ingress.owner.return_value = kind != "stranger"
    ingress.run(
        is_photo_turn=kind == "photo",
        owner_plain_text=kind != "assembled",
        text="  " if kind == "empty" else TEXT,
    )
    for mock in (ingress.observer, ingress.handle):
        for call in mock.call_args_list:
            assert "event_identity" not in call.kwargs and "on_read" not in call.kwargs
    ingress.schedule.assert_not_called()


def test_legacy_intake_signature_enqueues_once(ingress, monkeypatch):
    calls = []

    def legacy(message, *, surface, chat_id, controller, memory):
        calls.append(message)

    monkeypatch.setattr(ingress.intake, "observe_owner_turn", legacy)
    assert ingress.run() == "reply"
    assert calls == [TEXT.strip()]


def test_short_proposal_is_private_before_settlement(host, caplog):
    _whole_span(host, LITERAL)
    host.mg.register_pending_span_proposal(host.ctx, host.proposal, ledger=host.ledger)
    logging.warning("proposal %s", LITERAL)
    assert "proposal " in caplog.text and LITERAL not in caplog.text


@pytest.mark.parametrize(
    "field,value",
    [
        ("chat_id", "elsewhere"),
        ("speaker_id", "stranger"),
        ("surface", "elsewhere"),
        ("advisor_id", "other"),
        ("advisor_id", "intake_faculty"),
        ("relation", "replace"),
        ("prior_exchange_id", "ex-2"),
        ("evidential_weight", 1.0),
    ],
)
def test_wrong_scope_or_authority_never_fetches_document(ready, field, value):
    (event,) = ready.ledger.span_advices.return_value
    row = NS(
        **{
            k: getattr(event, k)
            for k in (
                "chat_id",
                "surface",
                "speaker_id",
                "advisor_id",
                "evidential_weight",
                "raw_turn_id",
                "span_start",
                "span_end",
                "span_sha256",
                "recorded_at",
                "relation",
                "prior_exchange_id",
            )
        }
    )
    setattr(row, field, value)
    ready.ledger.span_advices.return_value = (row,)
    assert resolve(ready)[0] == ""
    ready.memory.raw.get.assert_not_called()


def test_ingress_observer_failure_never_logs_payload_or_retries(ingress, caplog):
    caplog.set_level(logging.DEBUG, logger="daemon.inbound_core")
    ingress.observer.side_effect = TypeError(LITERAL)
    assert ingress.run() == "reply"
    ingress.observer.assert_called_once()
    assert LITERAL not in caplog.text


def test_parallel_arrival_claims_pair_once(host):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    h = host
    barrier = Barrier(2)

    def arrive(fn, *args, **kwargs):
        barrier.wait(timeout=3)
        return fn(*args, **kwargs, ledger=h.ledger)

    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(arrive, h.mg.register_pending_span_proposal, h.ctx, h.proposal)
        b = pool.submit(arrive, h.mg.settle_turn_raw_memory, h.ctx.event_identity, **h.raw)
        assert {a.result(), b.result()} == {None, 7}
    h.ledger.record_span_advice.assert_called_once()


def test_waiting_is_bounded_and_consumes_oldest(host):
    h = host
    h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw, ledger=h.ledger)
    for i in range(128):
        h.mg.settle_turn_raw_memory(str(i), **h.raw, ledger=h.ledger)
    assert h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger) is None
    h.ledger.record_span_advice.assert_not_called()


def test_span_only_does_not_enable_legacy_intake(ingress, monkeypatch):
    monkeypatch.delenv("MAEZ_INTAKE_FACULTY_SHADOW")

    def legacy(message, *, surface, chat_id, controller, memory):
        pytest.fail("legacy faculty is disabled")

    monkeypatch.setattr(ingress.intake, "observe_owner_turn", legacy)
    assert ingress.run() == "reply"


def test_span_only_host_join_and_cold_read(ingress, host, monkeypatch, caplog):
    h = host
    monkeypatch.delenv("MAEZ_INTAKE_FACULTY_SHADOW")
    monkeypatch.setattr(h.mg, "get_span_advice_ledger", lambda: h.ledger)
    assert ingress.run(event_identity=h.ctx.event_identity) == "reply"
    (ctx, _), _ = ingress.schedule.call_args
    _whole_span(h, TEXT.strip())
    document = OWNED.replace(LITERAL, TEXT.strip())
    h.raw["raw_document"] = document
    assert h.mg.settle_turn_raw_memory(ctx.event_identity, **h.raw) is None
    start = TEXT.index(TEXT.strip())
    vars(h.proposal).update(span_start=start, span_end=start + len(TEXT.strip()))
    assert h.mg.register_pending_span_proposal(ctx, h.proposal) == 7
    h.ledger.record_span_advice.assert_called_once()
    event = h.ledger.record_span_advice.call_args.args[0]
    h.ledger.span_advices.return_value = (event,)
    h.memory = layer0(**{"raw-8": document, "ex-1": PRIOR})
    monkeypatch.delenv(SHADOW)
    h.mg.let_go()
    monkeypatch.setenv(SHADOW, "on")
    monkeypatch.setenv(SURFACE, "on")
    out, _ = resolve(h)
    assert LITERAL in out
    logging.warning("cold %r", out)
    assert "cold " in caplog.text and LITERAL not in caplog.text


def test_pre_span_ledger_cannot_create_incompatible_file(host, monkeypatch, tmp_path):
    h = host
    monkeypatch.delattr(h.mg.meaning_ledger.MeaningLedger, "record_span_advice", raising=False)
    h.mg.register_pending_span_proposal(h.ctx, h.proposal)
    assert h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw) is None
    assert h.mg.resolve_span_annotations(**SCOPE, memory=Mock(), spare_chars=500)[0] == ""
    assert not (tmp_path / "memory" / "plastic" / "meaning_ledger.db").exists()


def test_mixed_boundary_only_enqueues_residual_and_keeps_record_private(
    ingress, monkeypatch, caplog
):
    from daemon import inbound_core

    monkeypatch.setattr(
        inbound_core,
        "guard_owner_text",
        Mock(return_value=NS(matched=True, answer_text="care", residual_text="today.")),
    )
    monkeypatch.setattr(inbound_core, "_s4_record_intercepted_turn", Mock())

    def handle(*args, **kwargs):
        assert "event_identity" not in kwargs
        logging.warning("record %s", kwargs["record_text"])
        return "reply"

    ingress.handle.side_effect = handle
    ingress.run()
    ingress.schedule.assert_not_called()  # A governed claim never reaches the 27B here.
    ingress.observer.assert_called_once_with(
        "today.", surface=SCOPE["surface"], chat_id="72", controller=None, memory=None
    )
    assert "record " in caplog.text and LITERAL not in caplog.text


def test_legacy_dispatch_does_not_receive_event_identity(ingress):
    from inspect import signature

    ingress.handle.__signature__ = signature(lambda text, source: None)
    assert ingress.run() == "reply"
    ingress.handle.assert_called_once()
    assert "event_identity" not in ingress.handle.call_args.kwargs
    ingress.schedule.assert_not_called()  # Nothing would ever settle its bookmark.


def test_combined_lines_never_displace_baseline(ready):
    one, _ = resolve(ready)
    ready.ledger.span_advices.return_value *= 2
    assert resolve(ready, 2 * len(one))[0] == ""
    assert resolve(ready, 2 * len(one) + 1)[0] == one + "\n" + one


def _whole_span(host, text):
    host.ctx = replace(host.ctx, raw_text=text)
    host.proposal.span_start = 0
    host.proposal.span_end = len(text)
    host.raw["owner_text"] = text


@pytest.mark.parametrize("text", ["no, I meant Priya", "hi", "owner"])
@pytest.mark.parametrize("proposal_first", [True, False])
@pytest.mark.parametrize("explicit", [True, False])
def test_echo_bookmarks_owner_interval(host, text, proposal_first, explicit):
    h = host
    _whole_span(h, text)
    prefix = "📨 Raw: " if explicit else "the owner (telegram): "
    h.raw["raw_document"] = f"{prefix}{text}\nMaez: Got it — {text}."
    if explicit:
        h.raw["owner_offset"] = len(prefix)

    def propose():
        return h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger)

    def settle():
        return h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw)

    a, b = (propose, settle) if proposal_first else (settle, propose)
    assert a() is None
    assert b() == 7
    event = h.ledger.record_span_advice.call_args.args[0]
    assert (event.span_start, event.span_end) == (len(prefix), len(prefix) + len(text))
    assert event.span_sha256 == hashlib.sha256(text.encode()).hexdigest()


def test_split_container_owner_label_collision(host):
    _whole_span(host, "owner")
    prefix = "the owner (cockpit): "
    host.raw["raw_document"] = prefix + "owner"
    host.mg.register_pending_span_proposal(host.ctx, host.proposal, ledger=host.ledger)
    assert host.mg.settle_turn_raw_memory(host.ctx.event_identity, **host.raw) == 7
    assert host.ledger.record_span_advice.call_args.args[0].span_start == len(prefix)


@pytest.mark.parametrize(
    "bad",
    [
        {"raw_document": "the owner (telegram): other\nMaez: " + TEXT.strip()},
        {"raw_document": "the owner (telegram): " + TEXT.strip() + " extra"},
        {"raw_document": "the owner (broken\nMaez: " + TEXT.strip()},
        {"raw_document": DOC * 2},
        {"owner_offset": True},
        {"owner_offset": -1},
        {"owner_offset": 0},
        {"raw_memory_id": ""},
    ],
)
def test_settlement_refusal_forgets_proposal_and_counts(host, bad):
    h = host
    h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger)
    before = h.mg.span_custody_counts()
    assert before["waiting"] == 1
    assert h.mg.settle_turn_raw_memory(h.ctx.event_identity, **(h.raw | bad)) is None
    after = h.mg.span_custody_counts()
    assert after == {"refused": before["refused"] + 1, "waiting": 0}
    assert all(type(value) is int for value in after.values())
    assert not h.ledger.mock_calls


@pytest.mark.parametrize("fault", ["auth", "chat", "none", "offset", "duplicate", "ledger", "text"])
def test_register_or_join_refusal_clears_and_counts(host, fault):
    h = host
    h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw, ledger=h.ledger)
    if fault == "auth":
        h.ctx = replace(h.ctx, owner_authenticated=False)
    elif fault == "chat":
        h.proposal.chat_id = "different"
    elif fault == "none":
        h.proposal = None
    elif fault == "offset":
        h.proposal.span_start = -1
    elif fault == "ledger":
        h.ledger.record_span_advice.side_effect = ValueError(LITERAL)
    elif fault == "text":
        h.ctx = replace(h.ctx, raw_text=TEXT.replace("today", "later"))
    before = h.mg.span_custody_counts()
    if fault == "duplicate":
        assert h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw) is None
    else:
        assert h.mg.register_pending_span_proposal(h.ctx, h.proposal) is None
    assert h.mg.span_custody_counts() == {"refused": before["refused"] + 1, "waiting": 0}


def test_refusal_releases_pending_span_cover(host):
    h = host
    before = set(h.mg._IN_HAND)
    h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger)
    pending_refs = set(h.mg._IN_HAND) - before
    assert pending_refs
    h.raw["raw_document"] = DOC * 2
    assert h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw) is None
    assert h.ctx.event_identity not in h.mg._span_waiting
    assert all(ref() is None for ref in pending_refs)


def test_success_keeps_short_proposal_private_after_join(host, caplog):
    _whole_span(host, LITERAL)
    host.raw["raw_document"] = OWNED
    host.mg.register_pending_span_proposal(host.ctx, host.proposal, ledger=host.ledger)
    assert host.mg.settle_turn_raw_memory(host.ctx.event_identity, **host.raw) == 7
    logging.warning("proposal %s", LITERAL)
    assert LITERAL not in caplog.text


@pytest.mark.parametrize("token", ["i", "no", "form", "miss", "écho"])
def test_pending_span_preserves_unrelated_words(host, caplog, token):
    _whole_span(host, token)
    host.mg.register_pending_span_proposal(host.ctx, host.proposal, ledger=host.ledger)
    unrelated = "skipping formation: missing config, nochange échos no_change i_count status n"
    logging.warning("%s", unrelated)
    assert caplog.messages == [unrelated]
    logging.warning("token %s", token)
    assert caplog.messages[-1] == "token [withheld]"


@pytest.mark.parametrize(
    "literal,quoted",
    [
        ("hello\nPriya", '"hello Priya"'),
        ("hello\u2028Priya\u2029🙂\u0085guest", '"hello Priya 🙂 guest"'),
        ('hello\r\n"Priya"\rcafé', '"hello \\"Priya\\" café"'),
    ],
)
def test_verified_annotation_is_one_escaped_line(host, literal, quoted, monkeypatch):
    h = host
    monkeypatch.setenv(SURFACE, "yes")
    _whole_span(h, literal)
    doc = "the owner (telegram): " + literal
    h.raw["raw_document"] = doc
    h.mg.register_pending_span_proposal(h.ctx, h.proposal, ledger=h.ledger)
    assert h.mg.settle_turn_raw_memory(h.ctx.event_identity, **h.raw) == 7
    h.ledger.span_advices.return_value = (h.ledger.record_span_advice.call_args.args[0],)
    h.memory = layer0(**{"raw-8": doc, "ex-1": PRIOR})
    expected = f"correction read (model, zero weight) · about [E1] · owner wrote at {STAMP}: {quoted}"
    assert resolve(h, len(expected))[0] == expected
    assert resolve(h, len(expected) - 1)[0] == ""
