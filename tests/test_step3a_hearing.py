"""Step 3A hearing tests. The local judge is replaced at the transport boundary."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, asdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import URLError

import pytest

from core.cognition import intake_faculty as faculty
from core.cognition import intake_shadow as shadow
from scripts import intake_shadow_review as review

EARLIER = "2020-02-02T09:30:00Z"
FLAG = "MAEZ_CORRECTION_SPAN_SHADOW"
MESSAGE = "   🪐 café, not tea!  "
QUOTE = "café, not tea"
BASE = dict(
    turn_kind="ordinary",
    stance="n_a",
    boundary_signal="none",
    needs="none",
    referent_kind="none",
    confidence=0,
    rationale="private explanation",
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("MAEZ_INTAKE_FACULTY_SHADOW", "1")
    monkeypatch.setenv("MAEZ_INTAKE_FACULTY_DEBUG", "1")
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setattr(shadow, "gate_verdicts", lambda *args, **kwargs: {})
    monkeypatch.setattr(shadow, "_SHADOW_SINGLETON", None)


def answer(kind="replace", quote=QUOTE, index=0, **extra):
    return json.dumps(
        dict(BASE, correction=dict(kind=kind, quote=quote, prior_exchange_index=index, **extra))
    )


@pytest.fixture
def hearing(monkeypatch, tmp_path):
    judge = Mock(return_value=answer())
    monkeypatch.setattr(faculty, "_call_judge", judge)
    path = tmp_path / "shadow.jsonl"
    worker = shadow.IntakeShadow(faculty.HttpIntakeBackend(), path, debug=True)
    shadow.set_shadow_singleton(worker)
    reads = []

    def observe(message=MESSAGE, **kwargs):
        options = dict(
            surface="tg",
            chat_id="c",
            event_identity="update:71",
            memory=None,
            controller=None,
            on_read=reads.append,
        )
        assert shadow.observe_owner_turn(message, **(options | kwargs)) == "enqueued"

    def process():
        worker._process(worker._q.get_nowait())
        return json.loads(path.read_text().splitlines()[-1])

    def prompt():
        return json.loads(judge.call_args.args[0].split("CONTEXT_JSON:\n")[1])

    return SimpleNamespace(
        observe=observe,
        process=process,
        reads=reads,
        judge=judge,
        prompt=prompt,
        worker=worker,
        path=path,
    )


def test_budget_complete_newest_json(monkeypatch):
    monkeypatch.delenv(FLAG)
    turns = [{"content": f"{i}" + 'é"' * 360} for i in range(6)]
    raw = faculty._context_for_prompt({"turns": turns})
    kept = json.loads(raw)["turns"]
    assert len(raw) <= 6000
    assert 1 < len(kept) < 6
    assert kept == turns[-len(kept) :]


def test_coalesced_reader_excludes_unstamped_and_cross_chat_and_preserves_tail(hearing):
    stamp = dict(origin_surface="tg", chat_id="c", timestamp=EARLIER)
    long = "Owner: start" + "a" * 1800 + "Maez: " + "b" * 700 + "end?"
    rows = [
        dict(id="other", content="other", metadata=dict(stamp, chat_id="z")),
        dict(id="foreign", content="foreign", metadata=dict(stamp, origin_surface="web")),
        dict(id="legacy", content="legacy", metadata=dict(timestamp=EARLIER)),
        dict(id="partial", content="partial", metadata=dict(chat_id="c", timestamp=EARLIER)),
        dict(id="good", content=long, metadata=stamp),
    ]
    fetch = Mock(return_value=rows)
    hearing.observe(memory=SimpleNamespace(get_telegram_exchanges_coalesced=fetch))
    hearing.process()
    fetch.assert_called_once_with(limit=None, origin_surface="tg", chat_id="c")
    (turn,) = hearing.prompt()["turns"]
    assert turn["index"] == 0
    assert turn["content"].startswith("Owner: start")
    assert len(turn["content"]) <= 1200
    assert turn["content"].endswith(long[-700:])
    assert hearing.reads[0].correction.prior_exchange_id == "good"


def test_fallback_reader_still_requires_scope(hearing):
    rows = [
        dict(id="no", content="unscoped"),
        dict(
            id="yes",
            content="local",
            metadata=dict(chat_id="c", origin_surface="tg", timestamp=EARLIER),
        ),
    ]
    hearing.observe(memory=SimpleNamespace(get_telegram_exchanges=Mock(return_value=rows)))
    hearing.process()
    assert "unscoped" not in str(hearing.prompt())
    assert hearing.reads[0].correction.prior_exchange_id == "yes"


def test_only_visible_indices_resolve_after_budgeting(hearing):
    exchanges = tuple(shadow.IntakeExchange(f"id{i}", str(i) + "x" * 1199) for i in range(6))
    hearing.observe(exchanges=exchanges)
    row = hearing.process()
    turns = hearing.prompt()["turns"]
    assert 0 < len(turns) < 6
    assert [turn["index"] for turn in turns] == list(range(len(turns)))
    assert turns[-1]["content"] == exchanges[-1].content
    assert hearing.reads[0].correction.prior_exchange_id == exchanges[-len(turns)].exchange_id
    assert row["context_complete"] is False
    hearing.judge.return_value = answer(index=len(turns))
    hearing.observe(exchanges=exchanges)
    hearing.process()
    assert hearing.reads[1].correction is None


@pytest.mark.parametrize("kind", ["reject", "qualify", "replace"])
def test_unicode_span_and_low_confidence_with_trusted_ingress(hearing, kind):
    hearing.judge.return_value = answer(kind)
    exchange = shadow.IntakeExchange("host-id", "private context")
    assert "private context" not in repr(exchange)
    memory = Mock()
    hearing.observe(memory=memory, exchanges=(exchange,))
    row = hearing.process()
    assert not memory.mock_calls
    prompt = hearing.judge.call_args.args[0]
    assert MESSAGE in prompt and "host-id" not in prompt
    assert all(k in prompt for k in ("correction", "prior_exchange_index", "quote", "uncertain"))
    proposal = hearing.reads[0].correction
    assert asdict(proposal) == dict(
        raw_turn_id="update:71",
        surface="tg",
        chat_id="c",
        span_start=5,
        span_end=5 + len(QUOTE),
        prior_exchange_id="host-id",
        relation=kind,
    )
    with pytest.raises(FrozenInstanceError):
        proposal.span_start = 1
    assert (
        row["correction_present"] is row["antecedent_resolved"] is row["context_complete"] is True
    )
    assert row["correction_relation"] == kind
    assert row["event_identity"] == "update:71" and row["surface"] == "tg"
    assert row["faculty_latency_ms"] >= 0 and row["status"] == "ok"
    assert row["exchange_ids"] == ["host-id"]
    assert not {"turn_hash", "context_hash", "latency_ms"}.intersection(row)
    assert row.get("pending_offer") is None


@pytest.mark.parametrize("index", [True, False, -1, 1, 0.0, 1.0, "0", "made-up"])
def test_index_is_closed_and_typed(hearing, index):
    hearing.judge.return_value = answer(index=index, prior_exchange_id="forged")
    hearing.observe(exchanges=(shadow.IntakeExchange("real", "earlier"),))
    row = hearing.process()
    assert hearing.reads[0].correction is None
    assert row["correction_present"] is row["antecedent_resolved"] is False


@pytest.mark.parametrize("fields", [{}, {"prior_exchange_index": None}])
def test_optional_index_allows_unlinked_correction_but_never_minted_id(hearing, fields):
    correction = dict(kind="replace", quote=QUOTE, prior_exchange_id="forged", **fields)
    hearing.judge.return_value = json.dumps(dict(BASE, correction=correction))
    hearing.observe()
    row = hearing.process()
    assert hearing.reads[0].correction.prior_exchange_id is None
    assert row["correction_present"] is True and row["antecedent_resolved"] is False


@pytest.mark.parametrize("quote", [" ", "   ", "\t\n"])
def test_unique_whitespace_is_not_a_correction(hearing, quote):
    hearing.judge.return_value = answer(quote=quote, index=None)
    hearing.observe(message=f"no{quote}Tuesday")
    hearing.process()
    assert hearing.reads[0].correction is None


@pytest.mark.parametrize(
    "raw",
    [
        answer("null"),
        answer("uncertain"),
        answer("new_kind"),
        answer(quote="a"),
        answer(quote="coffee instead"),
        answer(quote=""),
        answer(quote=None),
        answer()[:-1],
        "prefix " + answer(),
        answer() + " extra",
        answer().replace('"confidence": 0', '"confidence": NaN'),
        answer().replace('"kind":', '"kind": "null", "kind":'),
        json.dumps(BASE),
        "broken",
    ],
)
def test_abstention_unverified_or_repaired_output_never_proposes(hearing, raw):
    hearing.judge.return_value = raw
    hearing.observe(exchanges=(shadow.IntakeExchange("prior", "test"),))
    row = hearing.process()
    assert hearing.reads[0].correction is None
    assert row["correction_present"] is False and row["correction_relation"] is None


def test_no_fabricated_ingress_id(hearing):
    hearing.observe(event_identity="", exchanges=(shadow.IntakeExchange("prior", "test"),))
    hearing.process()
    assert hearing.reads[0].correction is None


@pytest.mark.parametrize("error", [TimeoutError(MESSAGE), URLError(TimeoutError(MESSAGE))])
def test_raised_timeout_emits_once_and_reaches_callback(hearing, error):
    hearing.worker._backend = faculty.FakeIntakeBackend(raises=error)
    hearing.observe()
    row = hearing.process()
    assert row["status"] == hearing.reads[0].status == "timeout"
    assert row["event_identity"] == "update:71"
    assert row["context_complete"] is False
    assert len(hearing.path.read_text().splitlines()) == 1


def test_callback_failure_and_debug_cannot_leak_to_jsonl_or_logs(hearing, caplog):
    context = "private context"
    controller = Mock()
    controller.get_search_offer.return_value = {"offered_query": QUOTE}
    callback = Mock(side_effect=RuntimeError(MESSAGE))
    hearing.observe(
        exchanges=(shadow.IntakeExchange("ex-1", context),), controller=controller, on_read=callback
    )
    row = hearing.process()
    callback.assert_called_once()
    assert row["correction_present"] and row["pending_offer"] == {"present": True}
    assert "rationale" not in callback.call_args.args[0].to_telemetry(debug=True)
    blob = json.dumps(row, ensure_ascii=False) + caplog.text
    for secret in (MESSAGE, QUOTE, context, BASE["rationale"]):
        assert secret not in blob
        assert hashlib.sha256(secret.encode()).hexdigest()[:16] not in blob
    for key in ("turn_excerpt", "context_summary", "rationale", "quote", "span_hash", "span_start"):
        assert key not in blob


def test_off_legacy_prompt_bytes_no_correction_or_raw_text_hash(hearing, monkeypatch):
    monkeypatch.setenv(FLAG, "0")
    context = {"turns": ["a", "b"], "surface": "tg"}
    prompt = faculty.build_prompt("  hi! ", context)
    # Digest of the pre-3A fixture prompt, including whitespace and JSON layout.
    assert hashlib.sha256(prompt.encode()).hexdigest() == (
        "3271c25dd78234cb10d6f7f5e4ae626cdd0d089a7c3f73a5cfbf1d7bf393afa3"
    )
    hearing.worker._debug = False
    hearing.observe(exchanges=tuple(shadow.IntakeExchange(x, x) for x in ("a", "b")))
    row = hearing.process()
    assert hearing.prompt() == dict(context, pending_offer=None)
    assert hearing.reads[0].correction is None
    for secret in (MESSAGE, "a\nb"):
        assert hashlib.sha256(secret.encode()).hexdigest()[:16] not in json.dumps(row)


def test_review_counts_only_and_read_only(tmp_path, capsys):
    path = tmp_path / "SECRET.jsonl"
    rows = [
        dict(
            status="ok",
            correction_present=True,
            antecedent_resolved=True,
            context_complete=True,
            latency_ms=10,
            turn_excerpt="SECRET",
        ),
        dict(status="ok", correction_present=False, latency_ms=30, agreements={"SECRET": "yes"}),
        dict(status="timeout", correction_present=False, latency_ms=900),
        dict(status="SECRET"),
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows) + "{")
    before = path.read_bytes()
    assert review.main(["--path", str(path)]) == 0
    out = capsys.readouterr().out
    assert "SECRET" not in out
    for key, value in dict(
        total=4,
        ok=2,
        timeout=1,
        correction_present=1,
        correction_null_or_abstain=1,
        antecedent_resolved=1,
        context_complete=1,
        p50=20.0,
        p95=29.0,
    ).items():
        assert f"{key}={value}" in out
    assert review.main(["--path", str(path), "--json"]) == 0
    assert "SECRET" not in capsys.readouterr().out
    assert path.read_bytes() == before


def test_large_offer_cannot_evict_latest_turn(hearing):
    controller = Mock()
    controller.get_search_offer.return_value = {"offered_query": "q" * 5500}
    hearing.observe(exchanges=(shadow.IntakeExchange("recent", "x" * 1200),), controller=controller)
    row = hearing.process()
    assert hearing.prompt()["turns"] == [{"index": 0, "content": "x" * 1200}]
    assert row["context_complete"] is False
    assert hearing.reads[0].correction.prior_exchange_id == "recent"


@pytest.mark.parametrize("n", [0, 6])
def test_direct_backend_never_resolves_invisible_ids(hearing, n):
    exchanges = tuple(shadow.IntakeExchange(f"id{i}", str(i) + "x" * 1199) for i in range(6))
    context = dict(
        surface="tg",
        chat_id="c",
        event_identity="update:82",
        exchanges=exchanges,
        turns=[ex.content for ex in exchanges[:n]],
    )
    read, _ = faculty.HttpIntakeBackend().read(MESSAGE, context, 1)
    visible = hearing.prompt()["turns"]
    if visible:
        assert read.correction.prior_exchange_id == f"id{visible[0]['content'][0]}"
    else:
        assert read.correction is None


def test_actual_worker_reports_http_timeout_and_survives_callback(hearing):
    done = Event()
    hearing.judge.side_effect = [TimeoutError("slow"), answer(index=None)]
    hearing.observe(on_read=Mock(side_effect=RuntimeError("callback failed")))
    hearing.observe(on_read=lambda read: done.set())
    hearing.worker.start()
    try:
        assert done.wait(3)
    finally:
        hearing.worker.stop()
    rows = [json.loads(line) for line in hearing.path.read_text().splitlines()]
    assert [row["status"] for row in rows] == ["timeout", "ok"]
    assert rows[1]["correction_present"] is True


def test_bad_archive_row_does_not_erase_other_scoped_turns(hearing):
    rows = [
        None,
        dict(
            id="valid",
            content="local",
            metadata=dict(chat_id="c", origin_surface="tg", timestamp=EARLIER),
        ),
    ]
    hearing.observe(
        memory=SimpleNamespace(get_telegram_exchanges_coalesced=Mock(return_value=rows))
    )
    row = hearing.process()
    assert row["context_complete"] is False
    assert hearing.reads[0].correction.prior_exchange_id == "valid"


def test_shadow_does_not_serialize_arbitrary_offer_metadata(hearing):
    controller = Mock()
    controller.get_search_offer.return_value = {"executor": MESSAGE, "offered_query": MESSAGE}
    hearing.observe(controller=controller)
    row = hearing.process()
    assert MESSAGE not in json.dumps(row, ensure_ascii=False)


def test_no_silent_timeout_when_writer_fails(hearing, caplog):
    hearing.judge.side_effect = TimeoutError(MESSAGE)
    hearing.path.mkdir()
    hearing.observe()
    hearing.worker._process(hearing.worker._q.get_nowait())
    assert hearing.reads[0].status == "timeout"
    assert "timeout" in caplog.text and MESSAGE not in caplog.text


def test_confidence_cannot_veto_a_verified_span(hearing):
    hearing.judge.return_value = json.dumps(
        dict(json.loads(answer(index=None)), confidence=10**400)
    )
    hearing.observe()
    hearing.process()
    assert hearing.reads[0].correction.relation == "replace"


def test_worker_alone_fetches_and_excludes_post_enqueue_exchange(hearing):
    done = Event()
    threads = []
    stamp = dict(origin_surface="tg", chat_id="c", timestamp=EARLIER)
    rows = [dict(id="before", content="old", metadata=stamp)]

    def fetch(**kwargs):
        threads.append(get_ident())
        return rows

    hearing.observe(
        memory=SimpleNamespace(get_telegram_exchanges_coalesced=fetch),
        on_read=lambda read: done.set(),
    )
    assert not threads
    late = datetime.now(timezone.utc).isoformat()
    rows.append(dict(id="after", content="future", metadata=dict(stamp, timestamp=late)))
    hearing.worker.start()
    try:
        assert done.wait(3)
    finally:
        hearing.worker.stop()
    assert len(threads) == 1 and threads[0] != get_ident()
    assert hearing.prompt()["turns"] == [{"content": "old", "index": 0}]
    row = json.loads(hearing.path.read_text())
    assert row["exchange_ids"] == ["before"] and row["context_complete"] is False


@pytest.mark.parametrize("reader", ["get_telegram_exchanges_coalesced", "get_telegram_exchanges"])
def test_later_burst_cannot_displace_the_six_newest_pre_turn_exchanges(hearing, reader):
    def exchange(i, timestamp):
        return dict(
            id=f"ex-{i}",
            content=f"turn-{i}",
            metadata=dict(origin_surface="tg", chat_id="c", timestamp=timestamp.isoformat()),
        )

    def fetch(limit, **scope):
        return rows if limit is None else rows[-limit:]

    before = datetime.fromisoformat(EARLIER)
    rows = [exchange(i, before + timedelta(seconds=i)) for i in range(8)]
    hearing.observe(memory=SimpleNamespace(**{reader: fetch}))
    after = datetime.now(timezone.utc)
    rows.extend(exchange(i, after + timedelta(seconds=i)) for i in range(8, 14))
    row = hearing.process()

    assert row["exchange_ids"] == [f"ex-{i}" for i in range(2, 8)]
    assert hearing.prompt()["turns"] == [
        {"index": i - 2, "content": f"turn-{i}"} for i in range(2, 8)
    ]
    assert row["context_complete"] is True
    assert hearing.reads[0].correction.prior_exchange_id == "ex-2"


def test_cutoff_compares_instants_and_excludes_uncertain_dates(hearing):
    rows = []
    hearing.observe(memory=SimpleNamespace(get_telegram_exchanges=Mock(return_value=rows)))
    job = hearing.worker._q.get_nowait()
    cutoff = datetime.fromisoformat(job["cutoff_ts"])
    assert cutoff.utcoffset() == timedelta(0)
    earlier = (cutoff - timedelta(microseconds=1)).astimezone(timezone(timedelta(hours=6)))
    equal = cutoff.astimezone(timezone(timedelta(hours=-6)))
    for i, timestamp in enumerate(
        [earlier.isoformat(), equal.isoformat(), "bad", None, "2020-01-01T00:00:00"]
    ):
        meta = dict(origin_surface="tg", chat_id="c")
        if timestamp is not None:
            meta["timestamp"] = timestamp
        rows.append(dict(id=f"id{i}", content=f"row{i}", metadata=meta))
    hearing.worker._process(job)
    assert hearing.prompt()["turns"] == [{"content": "row0", "index": 0}]
    assert hearing.reads[0].correction.prior_exchange_id == "id0"


def test_review_restores_closed_tables_in_text_and_json(tmp_path, capsys):
    path = tmp_path / "rows.jsonl"
    rows = [
        dict(
            status="ok",
            faculty_read={"turn_kind": "commitment_response"},
            pending_offer={"present": True},
            agreements={"boundary": "agree"},
        ),
        dict(
            status="ok",
            faculty_read={"turn_kind": "commitment_response"},
            agreements={"boundary": "disagree", "SECRET": "agree"},
        ),
        dict(status="ok", faculty_read={"turn_kind": "SECRET"}, agreements={"boundary": "SECRET"}),
        dict(
            status="timeout",
            faculty_read={"turn_kind": "ordinary"},
            agreements={"boundary": "agree"},
        ),
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    for flag in ([], ["--json"]):
        assert review.main(["--path", str(path), *flag]) == 0
        out = capsys.readouterr().out
        assert "SECRET" not in out
        if flag:
            report = json.loads(out)
            assert report["turn_kinds"]["commitment_response"] == 2
            assert report["agreements"]["boundary"] == dict(agree=1, disagree=1, n_a=0)
            assert report["commitment_response_offer_split"] == dict(
                with_pending_offer=1, without_pending_offer=1
            )
        else:
            assert "commitment_response=2" in out
            assert "boundary" in out and "agree=1" in out and "disagree=1" in out
            assert "with_pending_offer=1" in out and "without_pending_offer=1" in out
