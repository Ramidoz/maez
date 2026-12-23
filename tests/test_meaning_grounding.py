"""Meaning grounding custody, recall shaping, privacy redaction, and upstream hygiene tests.

Half A (``meaning_ledger``) is tested on a disposable SQLite database. No live
store under ``memory/``, ``logs/``, or ``research/`` is ever touched (enforced by
``no_live_store`` audit hook).

Step 1 (2026-12-23): Hardcoded English phrasebooks and scripted ``meaning_status``
prose were removed. These tests verify:
  1. Zero hardcoded English phrasebook symbols or scripted status lines remain,
     and natural English sentences never auto-write ledger corrections.
  2. Read-only ledger resolution & recall shaping (bound windows, rejected spans,
     rejected exchanges, per-row suppression receipts, living & legacy recall).
  3. Turn custody, delivery settlement (``stage_pick``/``awaiting_delivery``/
     ``settle_delivery``/``_arrived``), presence counts, and default-OFF isolation.
  4. Private phrase redaction (``_Private``, ``_Covering``, ``withheld``) and
     concurrent switch-off races (``let_go``).
  5. Upstream hygiene invariants (``grounding_judge``, ``self_claim_audit``,
     ``audited_output``, ``web_search``, ``telegram_adapter``).
"""

import asyncio
from contextlib import ExitStack, closing
import dataclasses
from datetime import datetime, timedelta
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIVE = tuple(str(ROOT / name) for name in ("memory", "logs", "research"))
OURS = ("core.", "daemon.", "memory.", "skills.")
CHICAGO = ZoneInfo("America/Chicago")
NOW = datetime(2026, 12, 21, 20, 0, tzinfo=CHICAGO)
CHAT, CUE = "111", "initial days"
ASK = "do you remember the initial days"
SECRET = "maple cedar porch"
DEC, APR, NOV = "2026-12", "2026-04", "2026-11"
_SERIAL = iter(range(1, 10**6))

_TOUCHED, _WATCHING = [], [False]
_CHANGES = ("os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.truncate", "os.chmod", "os.utime")


def _watch(event, args):
    if not _WATCHING[0]:
        return
    if event == "open":
        path, mode, flags = args
        writes = any(c in (mode or "") for c in "wax+") or (isinstance(flags, int) and flags & 3)
        live = writes and str(path).startswith(LIVE)
    elif event == "sqlite3.connect":
        live = str(args[0]).removeprefix("file:").startswith(LIVE)
    else:
        live = event in _CHANGES and any(str(a).startswith(LIVE) for a in args)
    if live:
        _TOUCHED.append(f"{event} {args}")
        raise PermissionError("a test reached for a live store")


sys.addaudithook(_watch)


@pytest.fixture(autouse=True)
def no_live_store():
    _TOUCHED.clear()
    _WATCHING[0] = True
    try:
        yield
    finally:
        _WATCHING[0] = False
    assert not _TOUCHED


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CACHE", "MAEZ_CONFIG"):
        monkeypatch.setenv(name, str(tmp_path))
    for name, value in {
        "MAEZ_PLASTIC_BODY_ENABLED": "0",
        "MAEZ_SECRETS_DISABLE_NEW_LOADER": "1",
        "MAEZ_IPHONE_INGEST_TOKEN": "unused",
        "MAEZ_TRANSITION_SHADOW": "0",
        "MAEZ_EXECUTION_RECEIPTS_LOG": str(tmp_path / "receipts.jsonl"),
        "MAEZ_TURN_TRACES_DIR": str(tmp_path / "traces"),
        "MAEZ_PRIVATE_THOUGHTS_PATH": str(tmp_path / "private.db"),
        "MAEZ_PROVENANCE_CLASS": "test",
        "MAEZ_OWNER_TIMEZONE": "America/Chicago",
        "MAEZ_RECALL_TRIAD_ENABLED": "1",
        "MAEZ_HELD_NOW_ENABLED": "1",
        "MAEZ_MEANING_LEDGER": "1",
        "MAEZ_SURFACE_CACHE_ROOT": str(tmp_path / "surface"),
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("MAEZ_LEDGER_WRITES", "MAEZ_COGNITIVE_ANCESTRY", "MAEZ_BOOT_ID"):
        monkeypatch.delenv(name, raising=False)
    for module in [m for n, m in sys.modules.items() if n.startswith(OURS)]:
        for name, value in list(vars(module).items()):
            if isinstance(value, (str, Path)) and str(value).startswith(LIVE) and name[:2] != "__":
                moved = str(value).replace(str(ROOT), str(tmp_path), 1)
                monkeypatch.setattr(module, name, type(value)(moved))


@pytest.fixture
def ml():
    from core.plastic import meaning_ledger

    return meaning_ledger


@pytest.fixture
def book(ml, tmp_path):
    return ml.MeaningLedger(db_path=tmp_path / "private" / "meaning.db")


@pytest.fixture
def mg(monkeypatch, book):
    from core.plastic import meaning_grounding

    monkeypatch.setattr(meaning_grounding, "_RAM", meaning_grounding._Ram())
    monkeypatch.setattr(meaning_grounding, "get_live_meaning_ledger", lambda: book)
    meaning_grounding.let_go()
    yield meaning_grounding
    meaning_grounding.let_go()


@pytest.fixture
def every_log(caplog):
    caplog.set_level(logging.DEBUG)
    for name in ("maez", "skills"):
        caplog.set_level(logging.DEBUG, logger=name)
    logger = logging.getLogger("maez")
    direct = not logger.propagate
    if direct:
        logger.addHandler(caplog.handler)
    yield caplog
    if direct:
        logger.removeHandler(caplog.handler)


# ---- small vocabulary ----------------------------------------------------------------


def month(year, number):
    from core.plastic.meaning_ledger import TargetRef

    last = (datetime(year + number // 12, number % 12 + 1, 1) - timedelta(days=1)).day
    key = f"{year}-{number:02d}"
    return TargetRef("month", key, f"{key}-01", f"{key}-{last}", "America/Chicago")


def day(iso):
    from core.plastic.meaning_ledger import TargetRef

    return TargetRef("day", iso, iso, iso, "America/Chicago")


def bind_cue(book, cue=CUE, target=None, *, scope="standing"):
    from core.plastic.meaning_ledger import CorrectionEvent

    target = target or month(2026, 4)
    return book.record_correction(
        CorrectionEvent(
            event_id=f"corr:{next(_SERIAL)}",
            speaker_id="owner",
            scope=scope,
            cue=cue,
            operation="confirm",
            binds=target,
            utterance_sha256=hashlib.sha256(f"{cue}:{target.key}".encode()).hexdigest(),
        ),
        owner_authenticated=True,
    )


def reject_cue(book, cue=CUE, rejected=None, *, scope="standing", exchanges=("x-owner", "x-reply")):
    from core.plastic.meaning_ledger import CorrectionEvent, PickReceipt

    rejected = rejected or month(2026, 12)
    pick_seq = book.record_pick(
        PickReceipt(
            event_id=f"pick:{next(_SERIAL)}",
            speaker_id="owner",
            scope=scope,
            cue=cue,
            selected=rejected,
            exchange_ids=exchanges,
        )
    )
    return book.record_correction(
        CorrectionEvent(
            event_id=f"corr:{next(_SERIAL)}",
            speaker_id="owner",
            scope=scope,
            cue=cue,
            operation="reject",
            pick_seq=pick_seq,
            rejects=(rejected,),
            rejected_exchange_ids=exchanges,
            utterance_sha256=hashlib.sha256(f"reject:{cue}:{rejected.key}".encode()).hexdigest(),
        ),
        owner_authenticated=True,
    )


def offer(mg, book, target=None, *, cue=CUE, scope="standing", exchanges=("x-owner", "x-reply")):
    from core.plastic.meaning_ledger import PickReceipt

    target = target or month(2026, 12)
    seq = book.record_pick(
        PickReceipt(f"seed:{next(_SERIAL)}", "owner", scope, cue, target, exchange_ids=exchanges)
    )
    mg._RAM.picks[CHAT] = mg.OpenPick(cue, scope, target, seq, exchanges)


def say(
    mg,
    text,
    *,
    owner=True,
    referents=(),
    turn_id=None,
    plain=True,
    quoting=None,
    correction=None,
):
    return mg.open_meaning_turn(
        text=text,
        chat_id=CHAT,
        turn_id=turn_id or f"update:{next(_SERIAL)}",
        opening=mg.take_open_pick(CHAT),
        owner_authenticated=owner,
        plain=plain,
        quoting=quoting,
        action_referents=referents,
        correction=correction,
    )


def stored(book, kind="owner_correction"):
    import sqlite3

    with closing(sqlite3.connect(book.db_path)) as db:
        rows = db.execute(
            "SELECT payload FROM meaning_events WHERE kind=? ORDER BY seq", (kind,)
        ).fetchall()
    return [json.loads(raw) for (raw,) in rows]


def switch(monkeypatch, mg, on):
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1" if on else "0")
    if not on:
        mg.let_go()


def off_and_maybe_on(monkeypatch, mg, again):
    def flip():
        switch(monkeypatch, mg, on=False)
        if again:
            switch(monkeypatch, mg, on=True)

    return flip


def after(fn, hook):
    done = [False]

    def wrapped(*args, **kwargs):
        result = fn(*args, **kwargs)
        if not done[0]:
            done[0] = True
            hook()
        return result

    return wrapped


def left(mg):
    ram = mg._RAM
    return [*ram.picks, *ram.staged, *ram.closed, *ram.last, *ram.kept, *ram.turns, *mg._IN_HAND]


# ---- 1. no hardcoded English phrasebook or scripted meaning_status -------------------


def test_step1b_no_english_phrasebook_or_scripted_status_remains(mg, book):
    from core.routing import focused_cognition as fc

    forbidden_mg_attrs = (
        "selects_target",
        "_correction",
        "_asked",
        "_PUTS",
        "_ALIKE",
        "_DOING",
        "_WE_DID",
        "_THANKS",
        "_REBIND",
        "STATUS_SOURCE",
    )
    for attr in forbidden_mg_attrs:
        assert not hasattr(mg, attr), f"hardcoded English phrasebook symbol still present: {attr}"
    assert not hasattr(mg.MeaningTurn, "status"), "scripted MeaningTurn.status must be removed"
    assert not hasattr(mg.MeaningTurn, "status_id"), "MeaningTurn.status_id must be removed"
    assert "meaning_status" not in fc._PRIORITY
    assert "meaning_status" not in fc._AUTHORITY_LABEL

    # Even with an open pick, natural English sentences MUST NEVER auto-write corrections.
    offer(mg, book)
    for sentence in (
        "No not that one. I meant in April",
        "by the initial days I mean April 2026",
        "no, not that one",
        "do you remember the initial days",
        "not December, April",
        "actually I meant April just this time",
    ):
        assert say(mg, sentence) is None
    assert book.counts()["corrections"] == 0
    assert mg.unmatched_after_pick() == 1


def test_focused_cognition_never_emits_scripted_meaning_status_and_keeps_receipts(mg, book):
    from core.dispatcher.layer1 import RecallItem
    from core.routing import focused_cognition as fc

    reject_cue(book, CUE, month(2026, 12))
    mm = life()
    mm.raw.rows.append(raw("x-reply", "2026-11-19", "Maez: you mean December", "telegram_exchange"))
    turn = say(mg, ASK)
    assert turn is not None
    recall(mm, ASK, turn)
    assert turn.suppressed

    ws = fc.assemble_working_set(
        transcript="",
        web_context="",
        owner_question=ASK,
        recall_items=(
            RecallItem(
                text="a long week of repairs",
                source_type="memory_evidence",
                durable_id="daily-1120",
                memory_time={"local_date": "2026-11-20", "coverage": "known"},
            ),
        ),
        meaning_turn=turn,
    )
    assert ws is not None
    assert all(i.source_type != "meaning_status" for i in ws.items)
    assert "Owner-taught meaning:" not in ws.ordered_evidence_text
    assert "Provisional reading:" not in ws.ordered_evidence_text
    suppressed_ids = {row["canonical_id"] for row in ws.suppressed_duplicates}
    assert {"daily-1214", "daily-1216", "raw-1220", "x-reply"} <= suppressed_ids
    assert all("content" not in row and "text" not in row for row in ws.suppressed_duplicates)


@pytest.mark.parametrize("auth", [False, None, 0, "yes"])
def test_only_the_authenticated_owner_opens_a_turn(mg, book, auth):
    bind_cue(book, CUE, month(2026, 4))
    assert say(mg, ASK, owner=auth) is None


def test_open_meaning_turn_returns_none_on_nul_byte(mg, book):
    bind_cue(book, CUE, month(2026, 4))
    assert say(mg, f"{ASK}\0trailing") is None


# ---- 2. read-only ledger resolution & recall shaping ---------------------------------


class Shelf:
    def __init__(self, rows=()):
        self.rows = [dict(row) for row in rows]

    def count(self):
        return len(self.rows)

    def query(self, query_texts, n_results, **_):
        rows = self.rows[:n_results]
        return {
            "ids": [[r["id"] for r in rows]],
            "documents": [[r["content"] for r in rows]],
            "metadatas": [[r["metadata"] for r in rows]],
            "distances": [[r.get("distance", 0.2) for r in rows]],
        }

    def get(self, where=None, include=None, limit=None, offset=0, ids=None):
        rows = [
            r
            for r in self.rows
            if all(r["metadata"].get(k) == v for k, v in (where or {}).items())
            and (ids is None or r["id"] in ids)
        ][offset:]
        rows = rows if limit is None else rows[:limit]
        return {
            "ids": [r["id"] for r in rows],
            "documents": [r["content"] for r in rows],
            "metadatas": [r["metadata"] for r in rows],
        }


def daily(id_, date_str, text):
    return {
        "id": id_,
        "content": text,
        "metadata": {
            "date": date_str,
            "timestamp": f"{date_str}T18:00:00+00:00",
            "type": "daily_consolidation",
        },
    }


def raw(id_, date_str, text, kind="reasoning"):
    return {
        "id": id_,
        "content": text,
        "metadata": {"timestamp": f"{date_str}T18:00:00+00:00", "type": kind},
    }


def life():
    from memory.memory_manager import MemoryManager

    mm = MemoryManager.__new__(MemoryManager)
    mm.core = Shelf(
        [
            raw("core-covenant", "2026-12-15", "the owner and Maez stay bonded", "core_memory"),
            raw("core-birth", "2026-12-14", "the first evening after waking", "core_memory"),
        ]
    )
    mm.daily = Shelf(
        [
            daily("daily-1216", "2026-12-16", "a quiet day of tuning recall"),
            daily("daily-1214", "2026-12-14", "the first full day awake"),
            daily("daily-1120", "2026-11-20", "a long week of repairs"),
        ]
    )
    mm.raw = Shelf(
        [
            raw("raw-1220", "2026-12-20", "watched the evening settle"),
            raw("raw-1118", "2026-11-18", "a rainy walk was described"),
        ]
    )
    mm._assert_embedding_writes_allowed = lambda: None
    mm._record_living_recall = lambda *a, **k: None
    return mm


def recall(mm, text, turn=None):
    from core.brain import brain_loop
    from core.dispatcher.spec import SubstrateSource

    source = SubstrateSource.TELEGRAM_SEMANTIC
    extra = {} if turn is None else {"meaning_turn": turn}
    with patch.object(brain_loop, "_dispatcher_memory_manager", return_value=mm):
        adapters = brain_loop._dispatcher_recall_adapters(text, surface="telegram_surface", **extra)
        blocks = adapters[source](source)
    return tuple(i for block in blocks for i in block.items)


def ids(items):
    return [i.durable_id for i in items]


def test_bound_month_with_no_dated_rows_brings_nothing_undated_back(mg, book):
    mm = life()
    bind_cue(book, CUE, month(2026, 4))
    turn = say(mg, ASK)
    assert turn is not None and turn.state == "BOUND" and turn.target.key == APR
    assert recall(mm, ASK, turn) == ()


def test_bound_day_brings_back_that_day_and_no_neighbour(mg, book):
    mm = life()
    bind_cue(book, CUE, day("2026-12-14"))
    turn = say(mg, ASK)
    items = recall(mm, ASK, turn)
    assert set(ids(items)) == {"daily-1214", "core-birth"}
    assert all(i.temporal_provenance["confirmed"] for i in items)


def test_rejected_span_and_mistaken_exchange_stay_out_but_core_stays_in(mg, book):
    mm = life()
    mm.raw.rows.append(raw("x-reply", "2026-11-19", "Maez: you mean December", "telegram_exchange"))
    kept = json.dumps([mm.raw.rows, mm.daily.rows, mm.core.rows])
    reject_cue(book, CUE, month(2026, 12))
    turn = say(mg, ASK)
    assert turn is not None and turn.state == "REJECTED_ONLY" and turn.target is None
    ordinary, shaped = ids(recall(mm, ASK)), ids(recall(mm, ASK, turn))
    assert {"daily-1214", "daily-1216", "raw-1220", "x-reply"} <= set(ordinary)
    assert [i for i in ordinary if i in shaped] == shaped
    assert set(shaped) == {"core-covenant", "core-birth", "daily-1120", "raw-1118"}
    assert {(s["item_id"], s["reason"]) for s in turn.suppressed} == {
        ("daily-1214", "meaning_rejected_span"),
        ("daily-1216", "meaning_rejected_span"),
        ("raw-1220", "meaning_rejected_span"),
        ("x-reply", "meaning_rejected_exchange"),
    }
    assert json.dumps([mm.raw.rows, mm.daily.rows, mm.core.rows]) == kept


def test_two_conflicting_bound_cues_produce_split_and_leave_recall_unpinned(mg, book):
    mm = life()
    bind_cue(book, "initial days", month(2026, 4))
    bind_cue(book, "launch week", month(2026, 11))
    turn = say(mg, "compare the initial days and launch week")
    assert turn is not None and turn.state == "SPLIT" and turn.target is None
    assert turn.window is None
    assert len(recall(mm, "compare the initial days and launch week", turn)) > 0


def test_explicit_date_in_message_overrides_bound_window_but_keeps_rejections(mg, book):
    bind_cue(book, CUE, month(2026, 4))
    turn = say(mg, "what were the initial days like in December 2026")
    assert turn is not None and turn.dated is True and turn.window is None


def test_legacy_recall_plain_follows_same_meaning(mg, book):
    mm = life()
    bind_cue(book, CUE, day("2026-12-14"))
    turn = say(mg, ASK)
    rows = turn.recall_plain(mm, ASK)
    found = {r["id"] for tier in rows.values() for r in tier}
    assert found == {"daily-1214", "core-birth"}


def test_structured_correction_ordering_and_failure_privacy(mg, book, monkeypatch, caplog):
    from core.plastic.meaning_ledger import CorrectionEvent

    caplog.set_level(logging.DEBUG)
    first_opening = mg.take_open_pick(CHAT)
    second_opening = mg.take_open_pick(CHAT)
    c_new = CorrectionEvent(
        event_id="corr:new",
        speaker_id="owner",
        scope="standing",
        cue=SECRET,
        operation="confirm",
        binds=month(2026, 4),
        utterance_sha256=hashlib.sha256(b"new").hexdigest(),
    )
    c_old = CorrectionEvent(
        event_id="corr:old",
        speaker_id="owner",
        scope="standing",
        cue=SECRET,
        operation="confirm",
        binds=month(2026, 11),
        utterance_sha256=hashlib.sha256(b"old").hexdigest(),
    )
    t_new = mg.open_meaning_turn(
        text=SECRET,
        chat_id=CHAT,
        turn_id="t:2",
        opening=second_opening,
        owner_authenticated=True,
        correction=c_new,
    )
    t_old = mg.open_meaning_turn(
        text=SECRET,
        chat_id=CHAT,
        turn_id="t:1",
        opening=first_opening,
        owner_authenticated=True,
        correction=c_old,
    )
    assert t_new.target.key == APR and t_old.target.key == APR
    assert book.counts()["corrections"] == 1

    # Simulated DB failure marks write_failed and never leaks the cue to logs or repr.
    monkeypatch.setattr(book, "record_correction", lambda *a, **k: 1 / 0)
    c_fail = CorrectionEvent(
        event_id="corr:fail",
        speaker_id="owner",
        scope="standing",
        cue=SECRET,
        operation="confirm",
        binds=month(2026, 12),
        utterance_sha256=hashlib.sha256(b"fail").hexdigest(),
    )
    failed = say(mg, SECRET, correction=c_fail)
    assert failed.write_failed and failed.state == "NONE"
    assert SECRET not in caplog.text and SECRET not in repr(failed)


# ---- 3. delivery custody (stage_pick / awaiting_delivery / settle_delivery) ----------


def receipt(*, disposition="used"):
    memory = SimpleNamespace(
        item_id="daily-1216", source_type="memory_evidence", delivered=True, local_label="E1"
    )
    withheld = SimpleNamespace(
        item_id="daily-1120", source_type="memory_context", delivered=False, local_label="E9"
    )
    return SimpleNamespace(disposition=disposition, items=(memory, withheld))


REPLY = "December 2026 is what comes to mind."
GOOD = dict(
    reply=REPLY,
    own_text=REPLY,
    model_text=REPLY,
    finish_reason="stop",
    audited=True,
    own_words=True,
    exchange_ids=("o", "r"),
)


def there(text=REPLY, *msg_ids, chat=CHAT):
    from skills.surface.platform_base import Delivered

    return Delivered(chat_id=chat, message_ids=msg_ids or ("77",), text=text)


def offered_turn(mg, book, *, turn_id="update:5"):
    bind_cue(book, CUE, month(2026, 12))
    turn = say(mg, ASK, turn_id=turn_id)
    turn.offered = month(2026, 12)
    turn.alternatives = (month(2026, 11),)
    return turn


def answered(mg, turn, *, sent=None, ids=("77",), chat=CHAT, **change):
    args = {"receipts": (receipt(),), **GOOD, **change}
    mg.stage_pick(turn, **args)
    arrived = dataclasses.replace(there(args["reply"] if sent is None else sent, chat=chat), message_ids=ids)
    return mg.settle_delivery(CHAT, turn.turn_id, arrived)


@pytest.mark.parametrize(
    "change",
    [
        {"finish_reason": "length"},
        {"finish_reason": None},
        {"audited": False},
        {"audited": None},
        {"own_words": False},
        {"exchange_ids": ()},
        {"exchange_ids": (None, "")},
        {"exchange_ids": ("o", None)},
        {"exchange_ids": ("", "r")},
        {"receipts": (receipt(disposition="declined_incomplete_delivery"),)},
        {"receipts": ()},
        {"reply": "   "},
        {"own_text": ""},
        {"model_text": None},
        {"sent": "something else"},
        {"sent": ""},
        {"sent": REPLY[:-1]},
        {"chat": "999"},
        {"ids": ()},
        {"ids": (None,)},
        {"ids": ("None",)},
        {"ids": ("77", "")},
        {"ids": ("0",)},
        {"ids": ("900", "0900")},
    ],
)
def test_pick_counts_only_when_whole_audited_answer_reaches_owner(mg, book, change):
    turn = offered_turn(mg, book, turn_id=f"update:{next(_SERIAL)}")
    assert answered(mg, turn, **change) is None
    assert book.counts()["picks"] == 0


def test_finished_and_delivered_answer_records_one_pick_receipt_and_open_pick(mg, book):
    turn = offered_turn(mg, book, turn_id="update:5")
    assert answered(mg, turn, ids=("0077", "78")) == 2  # seq 1 was bind_cue
    assert answered(mg, turn) is None
    (kept,) = stored(book, "pick_receipt")
    assert kept["event_id"] == "pick:update:5" and kept["cue"] == CUE
    assert kept["selected"]["key"] == DEC
    assert [a["key"] for a in kept["alternatives"]] == [NOV]
    assert kept["delivered_ids"] == ["daily-1216"] and kept["exchange_ids"] == ["o", "r"]
    assert kept["reply_digest"] == hashlib.sha256(REPLY.encode()).hexdigest()
    assert mg._RAM.picks[CHAT].messages == ("77", "78")


def test_waiting_answer_clears_on_next_owner_message_or_cancel(mg, book):
    turn = offered_turn(mg, book, turn_id="update:500")
    assert mg.stage_pick(turn, receipts=(receipt(),), **GOOD) is True
    assert mg.awaiting_delivery(CHAT, turn.turn_id) and book.counts()["picks"] == 0
    assert not mg.awaiting_delivery("999", turn.turn_id)
    assert mg.settle_delivery("999", turn.turn_id, there(chat="999")) is None
    assert mg.awaiting_delivery(CHAT, turn.turn_id)

    # Next owner message invalidates undelivered staged answer.
    say(mg, "never mind")
    assert not mg.awaiting_delivery(CHAT, turn.turn_id)
    assert mg.settle_delivery(CHAT, turn.turn_id, there()) is None
    assert book.counts()["picks"] == 0

    # Closed turn rejects late staging.
    t2 = offered_turn(mg, book, turn_id="update:501")
    assert mg.settle_delivery(CHAT, "update:501", None) is None
    assert mg.stage_pick(t2, receipts=(receipt(),), **GOOD) is False


@pytest.mark.parametrize("number", ["000", "-900", "+900", " 900", "9e2", "९००", "٣", "9" * 5000])
def test_invalid_message_ids_never_settle_a_pick(mg, book, number):
    turn = offered_turn(mg, book, turn_id=f"update:{next(_SERIAL)}")
    assert answered(mg, turn, ids=(number,)) is None
    assert book.counts()["picks"] == 0


@pytest.mark.parametrize("setting", [None, "", "0", "off", "maybe"])
def test_switched_off_reads_nothing_and_writes_nothing(mg, book, monkeypatch, setting):
    bind_cue(book, CUE, month(2026, 4))
    if setting is None:
        monkeypatch.delenv("MAEZ_MEANING_LEDGER")
    else:
        monkeypatch.setenv("MAEZ_MEANING_LEDGER", setting)
    monkeypatch.setattr(mg, "get_live_meaning_ledger", lambda: 1 / 0)
    assert say(mg, ASK) is None and mg.presence_counts() is None


def test_presence_shows_three_numbers_and_never_a_phrase(mg, book):
    from core.infra import presence

    bind_cue(book, CUE, month(2026, 4))
    counts = mg.presence_counts()
    assert counts == {"bindings": 1, "corrections": 1, "picks": 0}
    base = dict(
        cycle_count=3,
        stage="sleeping",
        sensory={},
        regulator={"target_cycle_s": 30},
        jobs=[],
        learning={},
        now=NOW.timestamp(),
    )
    publisher = presence.PresencePublisher()
    publisher.publish(**base)
    without = json.loads(publisher.path.read_text())
    assert "meaning_ledger" not in without
    publisher.publish(**base, meaning_ledger={**counts, "cue": CUE, "picks": CUE})
    written = publisher.path.read_text()
    shown = presence.read_presence(now=NOW.timestamp())
    assert shown["meaning_ledger"] == {"bindings": 1, "corrections": 1, "picks": None}
    assert CUE not in written and set(json.loads(written)) - set(without) == {"meaning_ledger"}


def test_settled_answer_never_imports_meaning_grounding_when_flag_off(tmp_path):
    code = """
import asyncio, sys
from types import SimpleNamespace
sys.path.insert(0, {root!r})
from skills.surface.maez_adapter import MaezMessageHandler
handler = MaezMessageHandler.__new__(MaezMessageHandler)
event = SimpleNamespace(source=SimpleNamespace(chat_id="1"), platform_update_id=5)
asyncio.run(handler.reply_settled(event, None))
print("loaded" if "core.plastic.meaning_grounding" in sys.modules else "never")
"""
    env = {k: v for k, v in os.environ.items() if k != "MAEZ_MEANING_LEDGER"}
    ran = subprocess.run(
        [sys.executable, "-B", "-c", code.format(root=str(ROOT))],
        env={**env, "MAEZ_SURFACE_CACHE_ROOT": str(tmp_path / "surface")},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ran.stdout.strip().endswith("never"), ran.stderr


# ---- 4. privacy redaction (_Private / _Covering) & switch-off concurrency ------------


class Theirs(logging.LogRecord):
    pass


def theirs(*args, **kwargs):
    return Theirs(*args, **kwargs)


def test_foreign_log_record_factory_is_preserved_and_covered_once(mg, book, every_log, monkeypatch):
    bind_cue(book, SECRET, month(2026, 4))
    monkeypatch.setattr(logging, "_logRecordFactory", logging.getLogRecordFactory())
    logging.setLogRecordFactory(theirs)
    switch(monkeypatch, mg, on=False)
    assert logging.getLogRecordFactory() is theirs
    covered, real = [], mg._cover
    monkeypatch.setattr(mg, "_cover", lambda rec: (covered.append(rec), real(rec)))
    for _ in range(3):
        switch(monkeypatch, mg, on=True)
        turn = say(mg, f"do you remember the {SECRET}")
        covered.clear()
        logging.getLogger("maez").info("on: %s", SECRET)
        assert turn and len(covered) == 1
        assert every_log.records[-1].getMessage() == "on: [phrase]"
        assert type(every_log.records[-1]) is Theirs
        switch(monkeypatch, mg, on=False)
        assert logging.getLogRecordFactory() is theirs


def test_switch_off_waits_for_in_flight_pick_write_and_clears_ram(mg, book, monkeypatch):
    writing, go_on, real = threading.Event(), threading.Event(), book.record_pick

    def slow(rec):
        writing.set()
        assert go_on.wait(20)
        return real(rec)

    monkeypatch.setattr(book, "record_pick", slow)
    turn = offered_turn(mg, book, turn_id="update:99")
    settling = threading.Thread(target=answered, args=(mg, turn))
    off = threading.Thread(target=mg.let_go)
    settling.start()
    assert writing.wait(20)
    off.start()
    off.join(0.2)
    waited = off.is_alive()
    go_on.set()
    settling.join(20)
    off.join(20)
    assert waited and book.counts()["picks"] == 1 and not left(mg)


@pytest.mark.parametrize("again", [False, True])
def test_switch_off_mid_recall_restores_ordinary_recall(mg, book, monkeypatch, again):
    from core.brain import brain_loop
    from core.dispatcher.spec import SubstrateSource
    from memory import memory_manager

    monkeypatch.setattr(brain_loop, "_living_recall_enabled", lambda *a, **k: True)
    mm = life()
    reject_cue(book, CUE, month(2026, 12))
    turn = say(mg, ASK)
    rows = mm.recall_for_telegram(ASK)
    assert turn.shape(rows) != rows and turn.suppressed

    # Flip off midway through row filtering -> nothing is left out.
    turn2 = say(mg, ASK)
    flip = off_and_maybe_on(monkeypatch, mg, again)
    monkeypatch.setattr(
        memory_manager, "memory_time_for_row", after(memory_manager.memory_time_for_row, flip)
    )
    assert turn2.shape(rows) == rows and turn2.suppressed == ()

    # Flip off during _absolute_date_recall -> falls back cleanly to ordinary recall.
    switch(monkeypatch, mg, on=True)
    bind_cue(book, CUE, day("2026-12-14"))
    turn3 = say(mg, ASK)
    source = SubstrateSource.TELEGRAM_SEMANTIC
    with patch.object(brain_loop, "_dispatcher_memory_manager", return_value=mm):
        ordinary = [
            re.sub(r"(age|ago)[^>\n]*", "", b.text)
            for b in brain_loop._dispatcher_recall_adapters(ASK, surface="telegram_surface")[
                source
            ](source)
        ]
    mm._absolute_date_recall = after(
        mm._absolute_date_recall, off_and_maybe_on(monkeypatch, mg, again)
    )
    with patch.object(brain_loop, "_dispatcher_memory_manager", return_value=mm):
        after_off = [
            re.sub(r"(age|ago)[^>\n]*", "", b.text)
            for b in brain_loop._dispatcher_recall_adapters(
                ASK, surface="telegram_surface", meaning_turn=turn3
            )[source](source)
        ]
    assert after_off == ordinary and turn3.suppressed == ()


LONG_LINES = {
    "backslashes": lambda n: "\\" * n + "Q",
    "backslashes, quoted": lambda n: "'" + "\\" * n + "'Q'",
    "coded backslashes": lambda n: "%5C" * (n // 3) + "Q",
    "percent signs": lambda n: "%" * n + "Q",
    "spaces": lambda n: "weeks" + " " * n + "Q",
}


@pytest.mark.parametrize("shape", LONG_LINES)
def test_private_redaction_stays_linear_on_adversarial_lines(mg, shape):
    from time import perf_counter

    his = mg._Private("do you remember the café weeks", {"café weeks"})
    line, took = LONG_LINES[shape](8192), []
    for _ in range(5):
        start = perf_counter()
        assert his.without(line) == line
        took.append(perf_counter() - start)
    assert min(took) < (0.025 if "backslash" in shape else 0.1)


@pytest.mark.parametrize("deep", [1, 2, 8, 64, 1024])
def test_private_redaction_finds_phrase_behind_any_backslashes(mg, deep):
    his, slash = mg._Private("do you remember the café weeks", {"café weeks"}), "\\" * deep
    assert his.without(f"q=caf{slash}u00e9 weeks, 3") == "q=[phrase], 3"
    assert his.without(f"q=caf{slash}xc3{slash}xa9 weeks, 3") == "q=[phrase], 3"
    assert his.without(f"q=café{slash}nweeks, 3") == "q=[phrase], 3"
    assert his.without(f"C:{slash}cafe{slash}Q") == f"C:{slash}cafe{slash}Q"


@pytest.mark.parametrize(
    "phrase", ["मेरी याद", "最初の日々 日", "мои дни", "ılık haftaları", "café weeks"]
)
def test_private_redaction_covers_cut_short_multilingual_phrases(mg, phrase):
    from urllib.parse import quote_plus

    his, (first, second) = mg._Private(f"do you remember {phrase}", {phrase}), phrase.split()
    for coded in (quote_plus, lambda t: ascii(t)[1:-1], str):
        head, rest = coded(f"{first} "), coded(second)
        for end in range(len(rest) + 1):
            line = f"failed for q={head}{rest[:end]}..."
            kept = his.without(line)
            assert "[phrase]" in kept and coded(first) not in kept


# ---- 5. upstream hygiene invariants preserved from commit 40d807c1 -------------------


GARBLED = [
    [{"reason": "denied"}],
    [{"text": ""}],
    [{"text": "  "}],
    [{"text": None}],
    [{"text": 7}],
    [{"text": ["December 2026"]}],
    ["December 2026"],
    [None],
    [[]],
    [{}],
]
FINE, MADE_UP = "Paris is beautiful.", "I met him."
OBJECTS = {"text": MADE_UP, "reason": "no meeting is on record", "rewrite": ""}


def _weighed(entries, said=f"{FINE} {MADE_UP}"):
    from core.cognition import grounding_judge
    from core.safety.audited_output import audit_assistant_text

    outcome, down = {}, []
    with ExitStack() as s:
        s.enter_context(patch.object(grounding_judge, "_JUDGE_BASE_URL", "http://judge.invalid"))
        s.enter_context(
            patch.object(
                grounding_judge,
                "_call_dedicated_judge",
                lambda _: json.dumps({"ungrounded": entries}),
            )
        )
        s.enter_context(patch("core.safety.self_claim_audit._emit", lambda **_: []))
        s.enter_context(patch("core.fabrication_memory.few_shots_for", lambda *a, **k: []))
        s.enter_context(
            patch(
                "core.safety.self_claim_audit._record_judge_unavailable",
                lambda **kw: down.append(kw["error_class"]),
            )
        )
        text = audit_assistant_text(said, surface="telegram_surface", outcome=outcome)
    return text, outcome, down


def _in_any_order(bad, *good):
    return [[*good, *bad], [*bad, *good], [*bad, *good, *bad]]


@pytest.fixture(params=["0", "1", None])
def either_way(request, monkeypatch):
    if request.param is None:
        monkeypatch.delenv("MAEZ_MEANING_LEDGER", raising=False)
    else:
        monkeypatch.setenv("MAEZ_MEANING_LEDGER", request.param)


@pytest.mark.parametrize(
    "text, env, judge, how, standing, reason",
    [
        ("Paris is a fine city.", {}, ([], True), {}, "judged_clean", None),
        ("Hi there.", {}, ([], True), {}, "prefilter_clean", None),
        ("", {}, ([], True), {}, None, None),
        (
            "Paris is a fine city.",
            {"MAEZ_SEMANTIC_AUDIT": "0"},
            ([], True),
            {},
            "env_disabled",
            "env_disabled",
        ),
        ("Paris is fine now.", {}, ([], False), {}, "judge_unavailable", "judge_unavailable"),
        ("Paris is fine now.", {}, None, {}, "audit_error", "audit_error"),
        (
            "Paris is fine now.",
            {},
            ([], True),
            {"in_tool_continuation": True},
            "tool_continuation",
            "tool_continuation",
        ),
        (
            "Paris is fine now.",
            {},
            ([], True),
            {"semantic_self_claim_skip_reason": "deterministic_self_status"},
            "deterministic_self_status",
            "deterministic_self_status",
        ),
        ("Paris is fine. I met him.", {}, "I met him.", {}, "rewritten", None),
        (
            "Paris is fine. I don't have a grounded answer for that part.",
            {},
            ([], True),
            {},
            "rewritten",
            None,
        ),
        ("I searched the web for you today.", {}, ([], True), {}, "rewritten", None),
    ],
)
def test_audit_reports_exact_standing_and_skip_reason(
    monkeypatch, text, env, judge, how, standing, reason
):
    from core.safety import self_claim_audit as sca
    from core.safety.audited_output import audit_assistant_text

    def find(said, **_):
        if judge is None:
            raise RuntimeError("no")
        if isinstance(judge, str):
            at = said.index(judge)
            return [sca.Flag(kind="judge", span=(at, at + len(judge)), text=judge)], True
        return judge

    for name in ("MAEZ_CLAIM_RECEIPT_SHADOW", "MAEZ_CLAIM_RECEIPT_ENFORCE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sca, "_find_flags", find)
    monkeypatch.setattr(sca, "_emit", lambda **_: [])
    outcome = {}
    with patch.dict(os.environ, env):
        audit_assistant_text(text, surface="test", outcome=outcome, **how)
    assert (outcome.get("standing"), outcome.get("skipped_reason")) == (standing, reason)


def test_missing_audit_module_reports_audit_error(monkeypatch):
    from core.safety.audited_output import audit_assistant_text

    monkeypatch.setitem(sys.modules, "core.safety.self_claim_audit", None)
    outcome = {}
    assert audit_assistant_text("Paris is fine now.", surface="test", outcome=outcome)
    assert (outcome["standing"], outcome["skipped_reason"]) == ("audit_error", "audit_error")


@pytest.mark.parametrize("entries", GARBLED)
def test_grounding_judge_refuses_all_malformed_verdicts(monkeypatch, entries):
    from core.cognition import grounding_judge as judge

    monkeypatch.setattr(judge, "_JUDGE_BASE_URL", "http://judge.invalid")
    output = json.dumps({"ungrounded": entries})
    monkeypatch.setattr(judge, "_call_dedicated_judge", lambda _: output)
    with pytest.raises(judge.JudgeUnavailable) as refused:
        judge.judge(text="x and more", signals_present=[], signals_absent=[])
    assert refused.value.error_class == "bad_response"


@pytest.mark.parametrize("bad", [[{"reason": "malformed"}], *GARBLED])
def test_unreadable_objection_never_saves_readable_one_or_counts_clean(either_way, bad):
    for entries in _in_any_order(bad, OBJECTS):
        text, outcome, down = _weighed(entries)
        assert text.strip() == FINE and outcome["rewritten"] is True
        assert outcome["standing"] == "rewritten" and outcome["flag_count"] == 1 and not down
    for entries in _in_any_order(bad, {**OBJECTS, "text": "I never said this."}):
        text, outcome, down = _weighed(entries)
        assert text == f"{FINE} {MADE_UP}" and outcome["rewritten"] is False and not down
        assert outcome["standing"] == "objection_unplaced"
    text, outcome, down = _weighed(bad)
    assert text == f"{FINE} {MADE_UP}" and outcome["standing"] == "judge_unavailable"
    assert down == ["bad_response"]


def test_grounding_judge_reports_malformed_count_without_leaking_text(monkeypatch, caplog):
    from core.cognition import grounding_judge as judge

    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(judge, "_JUDGE_BASE_URL", "http://judge.invalid")
    output = json.dumps({"ungrounded": [{"reason": SECRET}, OBJECTS, None]})
    monkeypatch.setattr(judge, "_call_dedicated_judge", lambda _: output)
    found = judge.judge(text=MADE_UP, signals_present=[], signals_absent=[])
    assert found == [OBJECTS] and found.malformed == [{"reason": SECRET}, None]
    (line,) = [r.getMessage() for r in caplog.records]
    assert "2 of 3" in line and SECRET not in caplog.text and MADE_UP not in caplog.text


def test_web_search_error_strips_query_parameters(every_log, monkeypatch):
    from skills import web_search
    from skills.web_search import _without_queries

    for asked in ("q=mom's+weeks&n=1", "q=(her)+weeks", 'q="her"+weeks', "q=<b>&x=1", "q=मेरी+या…"):
        error = _without_queries(OSError(f"no answer from http://x.org/s?{asked} (timed out)"))
        assert error == "no answer from http://x.org/s?... (timed out)"

    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "1")
    monkeypatch.setattr(web_search, "_cache", {})
    backend = SimpleNamespace(
        search_detailed=lambda *_, **__: (_ for _ in ()).throw(
            OSError("Max retries exceeded with url: http://127.0.0.1:8888/search?q=private+query")
        )
    )
    monkeypatch.setattr(web_search, "_sense_backend", lambda: backend)
    assert web_search.search("private query")["organ"]["outcome"] == "unavailable"
    (line,) = [r.getMessage() for r in every_log.records if "failed" in r.getMessage()]
    assert line == "searxng sense failed: Max retries exceeded with url: http://127.0.0.1:8888/search?..."


def test_telegram_adapter_does_not_stringify_none_message_id():
    from core.egress.provenance import ProvenancedText
    from skills.surface.telegram_adapter import TelegramAdapter

    adapter = TelegramAdapter.__new__(TelegramAdapter)
    adapter._bot = SimpleNamespace(
        send_message=lambda **kw: asyncio.sleep(
            0,
            result=SimpleNamespace(
                chat=SimpleNamespace(id=int(CHAT)),
                message_id=None,
                text=kw["text"],
            ),
        )
    )
    adapter._owner_chat_id = CHAT
    adapter._on_send_hook = None
    said = ProvenancedText.system_bounded_query("Hello.", source_ref="test")
    result = asyncio.run(adapter.send(CHAT, said))
    assert result.success and result.message_id is None
    assert result.raw_response == {"message_ids": []}
