"""The 4B intake read, independent of correction hearing. Its judge is replaced at the transport."""

from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timedelta, timezone
import hashlib
import json
from threading import get_ident
import time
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


def answer():
    """An old judge that still volunteers a correction. Nothing may come of it."""
    correction = dict(kind="replace", quote=QUOTE, prior_exchange_index=0)
    return json.dumps(dict(BASE, correction=correction))


@pytest.fixture
def hearing(monkeypatch, tmp_path):
    judge = Mock(return_value=answer())
    monkeypatch.setattr(faculty, "_call_judge", judge)
    path = tmp_path / "shadow.jsonl"
    worker = shadow.IntakeShadow(faculty.HttpIntakeBackend(), path, debug=True)
    shadow.set_shadow_singleton(worker)
    def observe(message=MESSAGE, **kwargs):
        options = dict(
            surface="tg",
            chat_id="c",
            event_identity="update:71",
            memory=None,
            controller=None,
        )
        assert shadow.observe_owner_turn(message, **(options | kwargs)) == "enqueued"

    def process():
        worker._process(worker._q.get_nowait())
        return json.loads(path.read_text().splitlines()[-1])

    def written(count):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            if path.exists() and len(path.read_text().splitlines()) >= count:
                return True
            time.sleep(0.01)
        return False

    def prompt():
        return json.loads(judge.call_args.args[0].split("CONTEXT_JSON:\n")[1])

    return SimpleNamespace(
        observe=observe,
        process=process,
        written=written,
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
    assert hearing.process()["exchange_ids"] == ["good"]
    fetch.assert_called_once_with(limit=None, origin_surface="tg", chat_id="c")
    (turn,) = hearing.prompt()["turns"]
    assert turn.startswith("Owner: start")
    assert len(turn) <= 1200
    assert turn.endswith(long[-700:])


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
    assert hearing.process()["exchange_ids"] == ["yes"]
    assert hearing.prompt()["turns"] == ["local"]


@pytest.mark.parametrize("error", [TimeoutError(MESSAGE), URLError(TimeoutError(MESSAGE))])
def test_raised_timeout_emits_once(hearing, error):
    hearing.worker._backend = faculty.FakeIntakeBackend(raises=error)
    hearing.observe()
    row = hearing.process()
    assert row["status"] == "timeout"
    assert row["event_identity"] == "update:71"
    assert row["context_complete"] is False
    assert len(hearing.path.read_text().splitlines()) == 1


def test_debug_cannot_put_private_text_on_disk_while_corrections_are_heard(hearing, caplog):
    context = "private context"
    controller = Mock()
    controller.get_search_offer.return_value = {"offered_query": QUOTE}
    hearing.observe(exchanges=(shadow.IntakeExchange("ex-1", context),), controller=controller)
    row = hearing.process()
    assert row["pending_offer"] == {"present": True}
    blob = json.dumps(row, ensure_ascii=False) + caplog.text
    for secret in (MESSAGE, QUOTE, context, BASE["rationale"]):
        assert secret not in blob
        assert hashlib.sha256(secret.encode()).hexdigest()[:16] not in blob
    for key in ("turn_excerpt", "context_summary", "rationale", "quote", "span_hash", "span_start"):
        assert key not in blob


def test_flag_flip_between_enqueue_and_write_cannot_expose_a_covered_turn(hearing, monkeypatch):
    hearing.observe()
    monkeypatch.delenv(FLAG)
    row = hearing.process()
    assert not {"turn_excerpt", "context_summary"}.intersection(row)
    assert "rationale" not in row["faculty_read"]


def test_debug_still_works_when_corrections_are_not_heard(hearing, monkeypatch):
    monkeypatch.delenv(FLAG)
    hearing.observe()
    row = hearing.process()
    assert row["turn_excerpt"] == MESSAGE and row["faculty_read"]["rationale"] == BASE["rationale"]


@pytest.mark.parametrize("flag", ["0", "1"])
def test_4b_prompt_and_read_do_not_know_about_corrections(hearing, monkeypatch, flag):
    monkeypatch.setenv(FLAG, flag)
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
    assert "correct" not in hearing.judge.call_args.args[0]
    assert not any("correction" in key or "antecedent" in key for key in row)
    read = faculty.parse_json_read(answer())
    assert read.status == "ok" and "correction" not in {f.name for f in fields(read)}
    for secret in (MESSAGE, "a\nb"):
        assert hashlib.sha256(secret.encode()).hexdigest()[:16] not in json.dumps(row)


def test_4b_has_no_way_to_hand_a_read_to_anyone():
    from inspect import signature

    assert "on_read" not in signature(shadow.observe_owner_turn).parameters
    for module in (faculty, shadow):
        source = open(module.__file__).read()
        assert "span_proposal" not in source and "CorrectionProposal" not in source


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
    assert hearing.prompt()["turns"] == ["x" * 1200]
    assert row["context_complete"] is False


def test_actual_worker_reports_http_timeout_and_survives(hearing):
    hearing.judge.side_effect = [TimeoutError("slow"), answer()]
    hearing.observe()
    hearing.observe()
    hearing.worker.start()
    try:
        assert hearing.written(2)
    finally:
        hearing.worker.stop()
    rows = [json.loads(line) for line in hearing.path.read_text().splitlines()]
    assert [row["status"] for row in rows] == ["timeout", "ok"]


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
    assert row["context_complete"] is False and row["exchange_ids"] == ["valid"]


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
    assert "timeout" in caplog.text and MESSAGE not in caplog.text


def test_worker_alone_fetches_and_excludes_post_enqueue_exchange(hearing):
    threads = []
    stamp = dict(origin_surface="tg", chat_id="c", timestamp=EARLIER)
    rows = [dict(id="before", content="old", metadata=stamp)]

    def fetch(**kwargs):
        threads.append(get_ident())
        return rows

    hearing.observe(memory=SimpleNamespace(get_telegram_exchanges_coalesced=fetch))
    assert not threads
    late = datetime.now(timezone.utc).isoformat()
    rows.append(dict(id="after", content="future", metadata=dict(stamp, timestamp=late)))
    hearing.worker.start()
    try:
        assert hearing.written(1)
    finally:
        hearing.worker.stop()
    assert len(threads) == 1 and threads[0] != get_ident()
    assert hearing.prompt()["turns"] == ["old"]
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
    assert hearing.prompt()["turns"] == [f"turn-{i}" for i in range(2, 8)]
    assert row["context_complete"] is True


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
    assert hearing.prompt()["turns"] == ["row0"]
    assert json.loads(hearing.path.read_text())["exchange_ids"] == ["id0"]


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
