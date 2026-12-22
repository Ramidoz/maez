"""Step 5B, Half B. A phrase means what the owner taught, and only the owner can teach it.

Half A's ledger is the real one, always on a disposable database. The Telegram ingress, the
inbound turn, the recall adapter, the working set, ``handle_message`` and the delivery of the
answer are the real ones too. Only the brain, the claim judge, the sentence encoder, the
vector search and the network are stand-ins. No live store is touched: ``no_live_store``
refuses every write, every database connection and every directory made there.
"""

import asyncio
from contextlib import ExitStack, closing, contextmanager, nullcontext
import dataclasses
from datetime import datetime, timedelta, timezone
import hashlib
from itertools import repeat
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
from types import SimpleNamespace
import unicodedata
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIVE = tuple(str(ROOT / name) for name in ("memory", "logs", "research"))
OURS = ("core.", "daemon.", "memory.", "skills.")
CHICAGO = ZoneInfo("America/Chicago")
NOW = datetime(2026, 12, 21, 20, 0, tzinfo=CHICAGO)
OWNER, CHAT, CUE = 111, "111", "initial days"
ASK = "do you remember the initial days"
WRONG = "No not that one. I meant in April"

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
        raise PermissionError("a test reached for a live store")  # and it does not get there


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
    # Many modules fix their paths when first imported, and another test file may have done
    # that already, without any of the above.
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
    monkeypatch.setattr(meaning_grounding, "_now_local", lambda: NOW)
    monkeypatch.setattr(meaning_grounding, "get_live_meaning_ledger", lambda: book)
    meaning_grounding.let_go()  # not the turns of another test
    yield meaning_grounding
    meaning_grounding.let_go()


# ---- small vocabulary ----------------------------------------------------------------


def month(year, number):
    from core.plastic.meaning_ledger import TargetRef

    last = (datetime(year + number // 12, number % 12 + 1, 1) - timedelta(days=1)).day
    key = f"{year}-{number:02d}"
    return TargetRef("month", key, f"{key}-01", f"{key}-{last}", "America/Chicago")


def day(iso):
    from core.plastic.meaning_ledger import TargetRef

    return TargetRef("day", iso, iso, iso, "America/Chicago")


DEC, APR = "2026-12", "2026-04"
_SERIAL = iter(range(1, 10**6))


def offer(mg, book, target=None, *, cue=CUE, scope="standing", exchanges=("x-owner", "x-reply")):
    """Maez declared one reading and it reached the owner whole."""
    from core.plastic.meaning_ledger import PickReceipt

    target = target or month(2026, 12)
    seq = book.record_pick(
        PickReceipt(f"seed:{next(_SERIAL)}", "owner", scope, cue, target, exchange_ids=exchanges)
    )
    mg._RAM.picks[CHAT] = mg.OpenPick(cue, scope, target, seq, exchanges)


def say(mg, text, *, owner=True, referents=(), turn_id=None, plain=True, quoting=None):
    return mg.open_meaning_turn(
        text=text,
        chat_id=CHAT,
        turn_id=turn_id or f"update:{next(_SERIAL)}",
        opening=mg.take_open_pick(CHAT),
        owner_authenticated=owner,
        plain=plain,
        quoting=quoting,
        action_referents=referents,
    )


def stored(book, kind="owner_correction"):
    import sqlite3

    with closing(sqlite3.connect(book.db_path)) as db:
        rows = db.execute(
            "SELECT payload FROM meaning_events WHERE kind=? ORDER BY seq", (kind,)
        ).fetchall()
    return [json.loads(raw) for (raw,) in rows]


def item(date, text="a remembered line", *, confirmed=None, kind="memory_evidence", id_=None):
    from core.dispatcher.layer1 import RecallItem

    return RecallItem(
        text=text,
        source_type=kind,
        durable_id=id_ or f"{date}-{text[:8]}",
        temporal_provenance=None
        if confirmed is None
        else {
            "method": "month_window" if confirmed else "semantic_fallback",
            "confirmed": confirmed,
        },
        memory_time={"local_date": date, "coverage": "known" if date else "permanent"},
    )


# ---- 1. what teaches nothing ---------------------------------------------------------

CHATTER = [
    "no",
    "no worries",
    "not today",
    "no I'm tired",
    "nah",
    "hey you good?",
    "i miss her",
    "in may be later",
    "I meant in may be later",
    "I mean April was great",
    "no I meant it",
    "did I say April?",
    # a question asks, it does not teach
    "not that one?",
    "no, not that one?",
    "I meant April?",
    # someone else's words
    "she said no, not that one",
    '"no, not that one"',
    "no, not that one, she said",
    "No, not that one. That's what she said.",
    "he told me: I meant April",
    # taken back in the same breath
    "no, not that one. never mind",
    "not that one. wait, yes that one",
    # contradicts what was offered, names a day that never was, or is no phrase at all
    "No not that one. I meant December",
    "not March, April",
    "I meant February 30",
    "by yesterday I mean December 14",
    "by last week I mean April",
    "by that I mean April",
    "by the days I mean April",
    "by December I mean April",
    "no, not that one. I told you already",
    "no, not that one, I meant what she said",
    "by the way I meant April",
    "By the way, I mean December 14",
    "wrong one",
    # no such day
    "I meant 2026-04-00",
    "I meant April 0",
    "I meant 2026-00-14",
    "by the initial days I mean 2026-04-00",
    # no definition: he says something about one
    "by the initial days I doubt I mean April",
    "by the initial days I don't think I mean April",
    "by the initial days she thinks I mean April",
    "by the initial days you said I mean April",
    "by the initial days not that I mean April",
    "by the initial days maybe I mean April",
    "by the initial days or the launch I mean April",
    "by 'the initial days' or 'the launch' I mean April",
    'by "the initial days" supposedly I mean April',
    "not December, I was joking",
    "not December but who knows",
    "not December, really.",
    # said, and then said otherwise
    "I meant April, sorry, June",
    "I meant April, not really",
    "I meant April, not March",
    "I meant April, thanks, or May",
    "I meant April, she said",
    "I meant April. No, June.",
    "I meant April. No.",
    "I meant April. Or May.",
    "I meant April. Or was it May?",
    "I meant April. Maybe.",
    "I meant April. I think.",
    "I meant April. Not sure though.",
    "I meant April. Sorry, June.",
    "I meant April. June, I mean.",
    "I meant April. I meant December.",
    "I meant April. How are you? Scratch that.",
    "No not that one. I meant April. No wait, June.",
    "by the initial days I mean April. No, June.",
    # and whose words they were comes after them
    "I meant April! she wrote.",
    "I meant April. She texted me that.",
    "I meant April. - Mom",
    "I meant April. Her words, not mine.",
    "No not that one. I meant April. he replied",
    "by the initial days I mean April. that is what my sister wrote",
    "I meant April! she'd always say.",
    "I meant April. Forwarded from Mom",
    "I meant April. At least that's how it feels.",
    "I meant April. Could be wrong though.",
    "I meant April. Who knows.",
    "I meant April. It might be May.",
    "I meant April. If I remember right.",
    "I meant April. I can't remember exactly.",
    "I meant April. That is wrong.",
    # and whatever else may be a doubt, an aside or somebody else's words
    "I meant April. No worries if it's gone.",
    "I meant April. She was there too.",
    "I meant April. If you still have it, tell me.",
    "I meant April. I can't remember much of it.",
    "no, not that one. how are you?",
    "no, not that one. I meant April?",
    "no, not that one. I meant 2026-04-00",
    "no, not that one. The month before.",
    "no, not that one. Earlier.",
]


@pytest.mark.parametrize("text", CHATTER)
def test_ordinary_talk_after_a_pick_writes_nothing_and_is_only_counted(mg, book, text):
    offer(mg, book)
    before = book.counts()
    say(mg, text)
    assert book.counts() == before and before["corrections"] == 0
    assert mg.unmatched_after_pick() == 1


@pytest.mark.parametrize("text", ["no, not that one", "I meant April", "not March, April", WRONG])
def test_without_an_open_pick_a_correction_has_no_referent(mg, book, text):
    assert say(mg, text) is None
    assert not any(book.counts().values()) and mg.unmatched_after_pick() == 0


def test_a_waiting_card_makes_a_bare_that_one_ambiguous_but_not_a_named_month(mg, book):
    offer(mg, book)
    say(mg, "no, not that one", referents=("a waiting card",))
    assert book.counts()["corrections"] == 0
    offer(mg, book)
    say(mg, WRONG, referents=("a waiting card",))
    assert stored(book)[0]["binds"]["key"] == APR


@pytest.mark.parametrize("auth", [False, None, 1, "yes"])
def test_only_the_authenticated_owner_opens_a_turn(mg, book, auth):
    offer(mg, book)
    assert say(mg, WRONG, owner=auth) is None
    assert book.counts()["corrections"] == 0


# ---- 2. what teaches, and exactly what is kept ---------------------------------------


@pytest.mark.parametrize(
    "text,operation,rejects,binds",
    [
        ("no, not that one", "reject", [DEC], None),
        ("No, not that one, Maez.", "reject", [DEC], None),
        ("no, that's not what I meant", "reject", [DEC], None),
        # the rejection is plain; what he did mean is not a date
        ("no, not that one, I meant the other thing", "reject", [DEC], None),
        (WRONG, "rebind", [DEC], APR),
        ("no not that one, I meant April", "rebind", [DEC], APR),
        ("no, not that one\nI meant April 2026", "rebind", [DEC], APR),
        ("I meant April", "rebind", [DEC], APR),
        ("No, I actually meant April.", "rebind", [DEC], APR),
        ("not December, April", "rebind", [DEC], APR),
        ("not December but April", "rebind", [DEC], APR),
        ("I meant December", "confirm", [], DEC),
        ("I meant December 14", "rebind", [DEC], "2026-12-14"),
        ("I meant the 14th of December", "rebind", [DEC], "2026-12-14"),
        ("I meant 2026-12-14", "rebind", [DEC], "2026-12-14"),
        ("I meant Dec. 14", "rebind", [DEC], "2026-12-14"),
        ("by the initial days I meant April", "rebind", [DEC], APR),
        ("by 'the initial days' I mean April 2026", "rebind", [DEC], APR),
        ("by “the initial days” I mean April 2026", "rebind", [DEC], APR),
        ("when I say the initial days, I mean April 2026", "rebind", [DEC], APR),
        # and then he says thanks, says it once more, or asks about that time
        ("I meant April, thanks!", "rebind", [DEC], APR),
        ("I meant April, not December.", "rebind", [DEC], APR),
        ("I meant April 14, 2026", "rebind", [DEC], "2026-04-14"),
        ("No, not that one. Sorry, I meant April.", "rebind", [DEC], APR),
        ("no, not that one, sorry", "reject", [DEC], None),
        ("I meant April. Not December.", "rebind", [DEC], APR),
        ("I meant April. Sorry!", "rebind", [DEC], APR),
        ("I meant April. tell me about it", "rebind", [DEC], APR),
        ("I meant April. What did you write back then?", "rebind", [DEC], APR),
        ("I meant April. Could you tell me about it?", "rebind", [DEC], APR),
        ("no, not that one. Not December.", "reject", [DEC], None),
    ],
)
def test_a_clear_correction_is_one_event(mg, book, text, operation, rejects, binds):
    offer(mg, book)
    turn = say(mg, text)
    (event,) = stored(book)
    assert event["operation"] == operation and event["cue_key"] == CUE
    assert [r["key"] for r in event["rejects"]] == rejects
    assert (event["binds"] or {}).get("key") == binds
    assert event["scope"] == "standing" and event["speaker_id"] == "owner"
    assert event["pick_seq"] == 1 and turn.correction and not turn.write_failed
    assert mg.unmatched_after_pick() == 0
    if rejects:
        assert event["rejected_exchange_ids"] == ["x-owner", "x-reply"]


@pytest.mark.parametrize(
    "said, cue",
    [
        ("the day we met", "day we met"),
        ("when we met", "when we met"),
        ("the launch", "launch"),
        ("the first weeks of the job", "first weeks of the job"),
        ("“back and forth”", "back and forth"),
        ("'the days she was here'", "days she was here"),
    ],
)
def test_a_phrase_of_his_is_whatever_he_calls_it(mg, book, said, cue):
    say(mg, f"by {said} I mean April 2026")
    assert stored(book)[0]["cue"] == cue


def test_a_definition_needs_no_pick_and_keeps_only_the_phrase(mg, book):
    text = "by 'the initial days' I mean April 2026"
    turn = say(mg, text)
    (event,) = stored(book)
    assert event["operation"] == "confirm" and event["cue"] == CUE and event["pick_seq"] is None
    assert event["utterance_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert text not in json.dumps(event) and turn.state == "BOUND"


def test_the_month_is_frozen_in_the_owners_calendar_when_it_is_said(mg, book, monkeypatch):
    offer(mg, book)
    say(mg, WRONG)
    kept = stored(book)[0]["binds"]
    assert kept == dict(
        kind="month", key=APR, start_date="2026-04-01", end_date="2026-04-30", tz="America/Chicago"
    )
    monkeypatch.setattr(mg, "_now_local", lambda: datetime(2027, 6, 2, tzinfo=CHICAGO))
    assert say(mg, ASK).target.key == APR
    offer(mg, book, month(2027, 6), cue="the launch weeks")
    say(mg, "I meant April")  # said a year later, April is a later April
    assert stored(book)[-1]["binds"]["key"] == "2027-04"


@pytest.mark.parametrize(
    "said, key",
    [("December 14", "2026-12-14"), ("December 30", "2025-12-30"), ("December 21", "2026-12-21")],
)
def test_a_date_without_a_year_is_never_one_that_has_not_come_yet(mg, book, said, key):
    offer(mg, book)
    say(mg, f"I meant {said}")
    assert stored(book)[0]["binds"]["key"] == key


def test_just_this_time_stays_with_this_turn(mg, book):
    offer(mg, book)
    turn = say(mg, "I meant April, just this time", turn_id="update:77")
    assert stored(book)[0]["scope"] == "occasion:update:77"
    assert turn.state == "BOUND" and turn.target.key == APR
    assert say(mg, ASK).state == "NONE"


def test_a_pick_is_open_for_the_next_owner_turn_only(mg, book):
    offer(mg, book)
    say(mg, "thanks")
    say(mg, "no, not that one")
    assert book.counts()["corrections"] == 0


def test_after_a_bare_rejection_the_next_words_can_still_say_what_was_meant(mg, book):
    offer(mg, book)
    say(mg, "no, not that one")
    say(mg, "no, not that one")  # nothing is on offer now, so there is nothing to reject
    assert book.counts()["corrections"] == 1
    offer(mg, book)
    say(mg, "no, not that one")
    turn = say(mg, "I meant April")
    assert stored(book)[-1]["operation"] == "confirm" and turn.target.key == APR


def test_asking_again_about_an_unsettled_phrase_lets_the_next_words_settle_it(mg, book):
    offer(mg, book)
    say(mg, "no, not that one")
    say(mg, "thanks")
    assert say(mg, ASK).state == "REJECTED_ONLY"
    assert say(mg, "I meant April").target.key == APR


def test_asking_about_more_than_the_phrase_leaves_nothing_to_settle(mg, book):
    offer(mg, book)
    say(mg, "no, not that one")
    say(mg, "thanks")
    assert say(mg, "how was the gym in the initial days").state == "REJECTED_ONLY"
    say(mg, "I meant April")
    assert meant(book, CUE) is None and book.counts()["corrections"] == 1


def test_no_not_november_is_about_the_november_that_was_offered(mg, book):
    offer(mg, book, month(2025, 11))
    say(mg, "not November, October 2025")
    (event,) = stored(book)
    assert (event["rejects"][0]["key"], event["binds"]["key"]) == ("2025-11", "2025-10")


@pytest.mark.parametrize("taught, asked", [("'", "’"), ("’", "'")])
def test_a_phone_that_curls_its_apostrophes_still_finds_the_lesson(mg, book, taught, asked):
    say(mg, f"by dad{taught}s first weeks I mean April 2026")
    for text in ("do you remember dad{}s first weeks", "dad{}s first weeks were loud"):
        turn = say(mg, text.format(asked))
        assert turn.state == "BOUND" and turn.target.key == APR


def test_an_older_correction_that_arrives_late_never_overwrites_a_newer_one(mg, book):
    def late(text, opening, serial):
        return mg.open_meaning_turn(
            text=text,
            chat_id=CHAT,
            turn_id=f"update:{serial}",
            opening=opening,
            owner_authenticated=True,
            plain=True,
        )

    offer(mg, book)
    openings = [mg.take_open_pick(CHAT) for _ in range(4)]
    newest = late("by the initial days I mean April 2026", openings[3], 4)
    turn = late("No not that one. I meant June", openings[0], 1)
    assert newest.target.key == turn.target.key == APR and not turn.write_failed
    assert book.resolve(ASK).target.key == APR and len(stored(book)) == 1
    # Another phrase is another lesson: it was not overtaken.
    late("by the launch I mean June 2026", openings[1], 2)
    assert book.resolve("the launch").target.key == "2026-06"
    # Neither did "just this time", nor a newer one that was never kept.
    late("by the initial days I mean May 2026, just this time", openings[2], 3)
    assert stored(book)[-1]["scope"] == "occasion:update:3" and len(stored(book)) == 3


def test_two_corrections_at_once_leave_the_one_he_said_last(mg, book):
    text = "by the initial days I mean {} 2026"
    for round_ in range(12):
        months = ["January", "February", "March", "April", "May", "June"]
        openings = [mg.take_open_pick(CHAT) for _ in months]
        gate, seen = threading.Barrier(len(months)), {}

        def arrive(n, name, opening, gate=gate, seen=seen, round_=round_):
            gate.wait()
            seen[n] = mg.open_meaning_turn(
                text=text.format(name),
                chat_id=CHAT,
                turn_id=f"update:{round_}{n}",
                opening=opening,
                owner_authenticated=True,
                plain=True,
            )

        threads = [
            threading.Thread(target=arrive, args=(n, name, opening))
            for n, (name, opening) in enumerate(zip(months, openings, strict=True))
        ]
        for thread in reversed(threads):
            thread.start()
        for thread in threads:
            thread.join()
        assert book.resolve(ASK).target.key == "2026-06"
        # Whoever came late was already shown what he said last, or something older than it.
        assert seen[5].target.key == "2026-06" and not any(t.write_failed for t in seen.values())


def test_a_newer_correction_that_was_never_kept_does_not_shut_the_older_one_out(
    mg, book, monkeypatch
):
    older, newer = mg.take_open_pick(CHAT), mg.take_open_pick(CHAT)
    text = "by the initial days I mean {} 2026"
    args = dict(chat_id=CHAT, owner_authenticated=True, plain=True)
    with monkeypatch.context() as broken:
        broken.setattr(book, "record_correction", lambda *a, **k: 1 / 0)
        turn = mg.open_meaning_turn(
            text=text.format("May"), turn_id="update:2", opening=newer, **args
        )
        assert turn.write_failed
    turn = mg.open_meaning_turn(
        text=text.format("April"), turn_id="update:1", opening=older, **args
    )
    assert turn.target.key == APR and book.counts()["corrections"] == 1


# ---- 3. recall under a meaning, through the real living adapter ----------------------


class Shelf:
    """One memory tier: search returns the rows in the order they were given."""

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

    def add(self, ids, documents, metadatas):
        for id_, text, meta in zip(ids, documents, metadatas, strict=True):
            self.rows.insert(0, {"id": id_, "content": text, "metadata": dict(meta)})


def daily(id_, date, text):
    return {
        "id": id_,
        "content": text,
        "metadata": {
            "date": date,
            "timestamp": f"{date}T18:00:00+00:00",
            "type": "daily_consolidation",
        },
    }


def raw(id_, date, text, kind="reasoning"):
    return {
        "id": id_,
        "content": text,
        "metadata": {"timestamp": f"{date}T18:00:00+00:00", "type": kind},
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
    """The real adapter, as the recall branch calls it."""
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


def ids_of(rows):
    return [row["id"] for row in rows]


def same(left, right):
    """Equal in everything but how many seconds ago it was."""
    return [{**vars(i), "memory_time": i.memory_time["local_date"]} for i in left] == [
        {**vars(i), "memory_time": i.memory_time["local_date"]} for i in right
    ]


def test_a_bound_month_with_nothing_in_it_brings_nothing_else_back(mg, book):
    mm = life()
    say(mg, "by 'the initial days' I mean April 2026")
    # The reader itself would have fallen back to undated rows here.
    from core.routing.temporal_cue import absolute_recall_cue

    window = absolute_recall_cue("what did we do in April 2026").window
    evidence, context = mm._absolute_date_recall("the initial days", window)
    assert context["core"] or context["daily"]
    turn = say(mg, ASK)
    assert recall(mm, ASK, turn) == ()
    text = turn.status(())
    assert "April 2026" in text and "no dated daily or core memory" in text
    assert "December" not in text


def test_a_correction_is_searched_by_its_phrase(mg, book):
    mm, asked = life(), []
    real = mm.daily.query
    mm.daily.query = lambda query_texts, n_results, **k: (
        asked.extend(query_texts),
        real(query_texts, n_results, **k),
    )[1]
    offer(mg, book, month(2026, 11))
    text = "no, not that one. I meant December 14"
    recall(mm, text, say(mg, text))
    assert asked == [CUE]
    recall(mm, ASK, say(mg, ASK))
    assert asked == [CUE, ASK]


def test_a_bound_day_brings_back_that_day_and_no_neighbour(mg, book):
    mm = life()
    say(mg, "by 'the initial days' I mean December 14")
    turn = say(mg, ASK)
    items = recall(mm, ASK, turn)
    # The ordinary window reaches two days further, to the sixteenth.
    assert set(ids(items)) == {"daily-1214", "core-birth"}
    assert all(i.temporal_provenance["confirmed"] for i in items)
    text = turn.status(items)
    assert "December 14, 2026" in text and "no dated" not in text


def test_a_recall_that_never_ran_is_not_reported_as_an_empty_past(mg, book):
    say(mg, "by 'the initial days' I mean April 2026")
    text = say(mg, ASK).status(())
    assert "not read" in text and "no dated" not in text
    say(mg, "by 'the initial days' I mean December 14")
    turn = say(mg, ASK)
    recall(life(), ASK, turn)  # read, but the branch was dropped for being late
    assert "not read" in turn.status(())


def test_a_rejected_span_and_the_mistaken_exchange_stay_out_but_core_stays_in(mg, book):
    mm = life()
    mm.raw.rows.append(raw("x-reply", "2026-11-19", "Maez: you mean December", "telegram_exchange"))
    kept = json.dumps([mm.raw.rows, mm.daily.rows, mm.core.rows])
    offer(mg, book)
    say(mg, "no, not that one")
    turn = say(mg, ASK)
    assert turn.state == "REJECTED_ONLY" and turn.target is None
    ordinary, shaped = ids(recall(mm, ASK)), ids(recall(mm, ASK, turn))
    assert {"daily-1214", "daily-1216", "raw-1220", "x-reply"} <= set(ordinary)
    assert [i for i in ordinary if i in shaped] == shaped  # nothing added, order kept
    assert set(shaped) == {"core-covenant", "core-birth", "daily-1120", "raw-1118"}
    assert {(s["item_id"], s["reason"]) for s in turn.suppressed} == {
        ("daily-1214", "meaning_rejected_span"),
        ("daily-1216", "meaning_rejected_span"),
        ("raw-1220", "meaning_rejected_span"),
        ("x-reply", "meaning_rejected_exchange"),
    }
    recall(mm, ASK, turn)  # two recall sources may run it twice
    assert len(turn.suppressed) == 4
    assert json.dumps([mm.raw.rows, mm.daily.rows, mm.core.rows]) == kept
    text = turn.status(recall(mm, ASK, turn))
    assert "December 2026" in text and "unsettled" in text
    assert "November" not in text and turn.offered is None


def test_with_no_taught_meaning_recall_is_exactly_what_it_was(mg, book):
    mm = life()
    turn = say(mg, ASK)
    assert turn.state == "NONE" and same(recall(mm, ASK, turn), recall(mm, ASK))
    assert say(mg, "how was the gym") is None
    assert say(mg, "what did we do in April") is None
    # nothing was taught about it, and his own date says when
    assert say(mg, "what were the initial days like in November 2026") is None


LIKE = "were the initial days like the launch"


def test_each_phrase_in_a_message_keeps_its_own_meaning(mg, book):
    offer(mg, book)
    say(mg, "no, not that one")
    say(mg, "by 'the launch' I mean November 2026")
    turn = say(mg, LIKE)
    line = turn.status([item("2026-11-20", confirmed=None)])
    assert '"initial days" does not refer to December 2026' in line
    assert '"launch" refers to November 2026' in line
    assert '"initial days" refers to' not in line and '"launch" does not' not in line
    assert turn.state == "SPLIT" and turn.window is None
    # Neither phrase was the one being answered, so neither can be a pick of this reply.
    assert turn.offered is None
    say(mg, "I meant April")
    assert book.counts()["corrections"] == 2


def test_two_phrases_for_one_month_are_both_named_and_read_as_that_month(mg, book):
    say(mg, "by 'the initial days' I mean December 14")
    say(mg, "by 'the launch' I mean December 14")
    turn = say(mg, LIKE)
    items = recall(life(), LIKE, turn)
    assert turn.state == "BOUND" and set(ids(items)) == {"daily-1214", "core-birth"}
    line = turn.status(items)
    for phrase in ("initial days", "launch"):
        assert f'"{phrase}" refers to December 14, 2026' in line
    assert turn.offered is None


def test_two_taught_meanings_in_one_message_leave_recall_alone_and_show_both(mg, book):
    mm = life()
    say(mg, "by 'the initial days' I mean April 2026")
    say(mg, "by 'the launch' I mean November 2026")
    turn = say(mg, LIKE)
    assert turn.state == "SPLIT" and same(recall(mm, LIKE, turn), recall(mm, LIKE))
    line = turn.status(recall(mm, LIKE, turn))
    assert '"initial days" refers to April 2026' in line
    assert '"launch" refers to November 2026' in line and "No single time" in line


def mistaken(mg, book, *then):
    """December was offered and refused. That exchange is a memory too."""
    mm = life()
    mm.raw.rows.append(raw("x-reply", "2026-11-19", "Maez: you mean December", "telegram_exchange"))
    offer(mg, book)
    say(mg, "no, not that one")
    for text in then:
        say(mg, text)
    return mm


DECEMBER = {"daily-1214", "daily-1216", "raw-1220"}


@pytest.mark.parametrize(
    "then, back",
    [
        (["by 'the launch' I mean November 2026"], set()),
        # settled elsewhere since, and still not December
        (["by the initial days I mean April 2026", "by the launch I mean November 2026"], set()),
        # another phrase really is about a December day; that day is welcome, the rest is not
        (["by the launch I mean December 14"], {"daily-1214"}),
    ],
)
def test_what_was_refused_stays_out_when_two_phrases_meet(mg, book, then, back):
    mm = mistaken(mg, book, *then)
    turn = say(mg, LIKE)
    assert turn.state == "SPLIT"
    shaped = set(ids(recall(mm, LIKE, turn)))
    assert shaped == {"core-covenant", "core-birth", "daily-1120", "raw-1118"} | back
    held = {row["item_id"]: row["reason"] for row in turn.suppressed}
    assert set(held) == {"x-reply"} | DECEMBER - back
    assert held["x-reply"] == "meaning_rejected_exchange"


def test_the_older_recall_path_follows_the_same_meaning(mg, book, monkeypatch):
    from core.brain import brain_loop
    from core.dispatcher.spec import SubstrateSource

    monkeypatch.setattr(brain_loop, "_living_recall_enabled", lambda *a, **k: False)
    mm, source = mistaken(mg, book), SubstrateSource.TELEGRAM_SEMANTIC

    def told(text, turn):
        extra = {} if turn is None else {"meaning_turn": turn}
        with patch.object(brain_loop, "_dispatcher_memory_manager", return_value=mm):
            run = brain_loop._dispatcher_recall_adapters(text, surface="telegram_surface", **extra)
            return "\n".join(block.text for block in run[source](source))

    december = ("the first full day awake", "a quiet day of tuning recall", "you mean December")
    before, after = told(ASK, None), told(ASK, say(mg, ASK))
    assert any(line in before for line in december)
    assert not any(line in after for line in december)
    assert "stay bonded" in after and "a long week of repairs" in after
    say(mg, "by the initial days I mean December 14")
    after = told(ASK, say(mg, ASK))
    assert "the first full day awake" in after and "the first evening after waking" in after
    assert "a quiet day" not in after and "a long week" not in after
    # The daemon may be shaping rows that recall never saw.
    say(mg, "by the launch I mean November 2026")
    rows = say(mg, LIKE).shape(mm.recall_for_telegram(LIKE))
    assert "core-covenant" in ids_of(rows["core"]) and "daily-1216" not in ids_of(rows["daily"])


# ---- 4. the one line the brain gets --------------------------------------------------


def test_day_one_guess_is_the_month_of_the_first_dated_row_with_the_runner_up(mg, book):
    turn = say(mg, ASK)
    rows = [
        item(""),
        item("2026-12-20"),
        item("2026-12-16"),
        item("2026-11-20"),
        item("2026-10-02"),
    ]
    text = turn.status(rows)
    assert "no owner-taught meaning" in text and "Provisional" in text
    assert text.index("December 2026") < text.index("November 2026") and "October" not in text
    assert turn.offered == month(2026, 12) and turn.alternatives == (month(2026, 11),)
    assert say(mg, ASK).status([item("2026-12-20")]).count("2026") == 1
    assert say(mg, ASK).status([item("")]) is None and say(mg, ASK).status(()) is None


@pytest.mark.parametrize(
    "text,cue",
    [
        (ASK, CUE),
        ("Hey Maez, do you still remember our initial days?", f"our {CUE}"),
        ("tell me about the early days of the project", "early days of the project"),
        ("what were the initial days like", CUE),
        ("what happened in the beginning?", "beginning"),
        ("do you remember my sister", None),
        ("do you remember what I said", None),
        ("do you remember last week", None),
        ("do you remember that night", None),
        ("remember the milk", None),
        ("the initial days were hard", None),
        ("what time is it", None),
    ],
)
def test_only_a_phrase_that_names_a_stretch_of_time_gets_a_guess(mg, book, text, cue):
    turn = say(mg, text)
    assert (turn and turn.cue) == cue


def shown_set(question, items, turn, history=None):
    from core.routing import focused_cognition as fc

    if history is None:
        history = [
            {
                "id": "x-owner",
                "content": f"Owner: {ASK}\nMaez: December 2026, I think.",
                "metadata": {"timestamp": "2026-12-21T18:00:00+00:00"},
            }
        ]
    extra = {} if turn is None else {"meaning_turn": turn}
    return fc.assemble_working_set(
        transcript="",
        web_context="",
        owner_question=question,
        chat_history=history,
        recall_items=items,
        **extra,
    )


@pytest.mark.parametrize("held_now", ["1", "0"])
def test_a_bound_correction_turn_keeps_its_evidence_and_an_unbound_one_does_not(
    mg, book, monkeypatch, held_now
):
    monkeypatch.setenv("MAEZ_HELD_NOW_ENABLED", held_now)
    rows = [item("2026-04-11", "the first gym week", confirmed=True, id_="apr")]
    plain = shown_set(WRONG, rows, None)
    assert "apr" not in [i.durable_id for i in plain.items]  # today's rule drops it
    offer(mg, book)
    ws = shown_set(WRONG, rows, say(mg, WRONG))
    kinds = [i.source_type for i in ws.items]
    assert ws.items[0].durable_id == "apr" and kinds.count("meaning_status") == 1
    assert kinds.index("meaning_status") < kinds.index("dialogue_anchor")
    assert "temporal_recall_status" not in kinds and "April 2026" in ws.ordered_evidence_text
    # When the correction is also a dated question, one line answers it, not two.
    offer(mg, book)
    dated = "No not that one. I meant in April. what did we do then?"
    kinds = [i.source_type for i in shown_set(dated, (), say(mg, dated)).items]
    assert "meaning_status" in kinds and "temporal_recall_status" not in kinds
    # Bound and empty still speaks, even with no conversation to lean on.
    offer(mg, book)
    alone = shown_set(WRONG, (), say(mg, WRONG), history=[])
    assert [i.source_type for i in alone.items] == ["meaning_status"]


def test_an_unsettled_line_does_not_outrank_the_conversation(mg, book):
    rows = [item("2026-12-20", confirmed=None, id_="dec"), item("2026-11-20", id_="nov")]
    before, after = shown_set(ASK, rows, None), shown_set(ASK, rows, say(mg, ASK))
    assert [i.durable_id for i in after.items if i.source_type != "meaning_status"] == [
        i.durable_id for i in before.items
    ]
    assert after.items[0].source_type == "dialogue_anchor"
    # A dropped recall grounds no guess: what Qwen cannot see is not offered as a reading.
    pointing = "do you remember the early days? tell me more about that"
    turn = say(mg, pointing)
    kinds = [i.source_type for i in shown_set(pointing, rows, turn).items]
    assert turn.cue == "early days" and kinds == ["dialogue_anchor"] and turn.offered is None
    offer(mg, book)
    turn = say(mg, "no, not that one")
    kinds = [i.source_type for i in shown_set("no, not that one", rows, turn).items]
    assert kinds == ["dialogue_anchor", "meaning_status"]


def test_a_withheld_row_is_receipted_with_its_reason_and_no_text(mg, book):
    from core.routing.prompt_delivery_receipt import suppressed_as_undelivered

    mm = life()
    offer(mg, book)
    say(mg, "no, not that one")
    turn = say(mg, ASK)
    rows = suppressed_as_undelivered(shown_set(ASK, recall(mm, ASK, turn), turn))
    reasons = {row.durable_id: reason for row, reason in rows}
    assert reasons["daily-1214"] == "meaning_rejected_span"
    assert all(len(row.text_sha256) == 64 and not row.text for row, _ in rows)


def test_no_status_line_coaches(mg, book):
    lines = [say(mg, ASK).status([item("2026-12-20"), item("2026-11-20")])]
    offer(mg, book)
    say(mg, "no, not that one")
    lines.append(say(mg, ASK).status(()))
    offer(mg, book)
    lines.append(say(mg, WRONG).status(()))
    say(mg, "by 'the launch' I mean November 2026")
    lines.append(say(mg, "were the initial days like the launch").status(()))
    for line in lines:
        assert line and len(line) < 400 and "\n" not in line and "?" not in line
        assert not re.search(
            r"(?i)\b(should|must|ask|please|try|consider|want|need|remember to)\b", line
        )


# ---- 5. when a pick counts -----------------------------------------------------------


def receipt(turn, *, delivered=True, disposition="used"):
    row = SimpleNamespace(
        item_id=turn.status_id, source_type="meaning_status", delivered=delivered, local_label="E2"
    )
    memory = SimpleNamespace(
        item_id="daily-1216", source_type="memory_evidence", delivered=True, local_label="E1"
    )
    withheld = SimpleNamespace(
        item_id="daily-1120", source_type="memory_context", delivered=False, local_label="E9"
    )
    return SimpleNamespace(disposition=disposition, items=(memory, row, withheld))


TOOK = "I took that as December 2026."
GOOD = dict(
    reply=TOOK,
    own_text=TOOK,
    model_text=TOOK,
    finish_reason="stop",
    audited=True,
    own_words=True,
    exchange_ids=("o", "r"),
)


def there(text=TOOK, *ids, chat=CHAT):
    """What the platform reports of one answer that arrived."""
    from skills.surface.platform_base import Delivered

    return Delivered(chat_id=chat, message_ids=ids or ("77",), text=text)


def answered(mg, turn, *, sent=None, ids=("77",), chat=CHAT, **change):
    """The answer is finished, and then it is delivered. Returns the pick, if it is one."""
    args = {"receipts": (receipt(turn),), **GOOD, **change}
    mg.stage_pick(turn, **args)
    arrived = there(args["reply"] if sent is None else sent, chat=chat)
    arrived = dataclasses.replace(arrived, message_ids=ids)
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
        {"receipts": "undelivered"},
        {"receipts": "declined"},
        {"receipts": ()},
        {"reply": "Those were good."},
        {"reply": "I cannot tell."},
        {"own_text": "I cannot tell."},
        {"model_text": "I cannot tell."},
        {"model_text": TOOK + " That was wrong, I know."},
        {"model_text": None},
        {"reply": "   "},
        {"sent": "something else"},
        {"sent": ""},
        {"sent": TOOK[:-1]},
        {"chat": "999"},
        {"ids": ()},
        {"ids": (None,)},
        {"ids": ("None",)},
        {"ids": ("77", "")},
        {"ids": ("0",)},
    ],
)
def test_a_pick_counts_only_when_the_whole_answer_reached_the_owner(mg, book, change):
    turn = say(mg, ASK)
    turn.status([item("2026-12-20")])
    seen = {
        "undelivered": (receipt(turn, delivered=False),),
        "declined": (receipt(turn, disposition="declined_incomplete_delivery"),),
    }
    if "receipts" in change:
        change = {**change, "receipts": seen.get(change["receipts"] or None, ())}
    assert answered(mg, turn, **change) is None
    assert book.counts()["picks"] == 0
    say(mg, "no, not that one")
    assert book.counts()["corrections"] == 0


def test_a_finished_answer_leaves_one_receipt_and_one_open_pick(mg, book):
    turn = say(mg, ASK, turn_id="update:5")
    turn.status([item("2026-12-20"), item("2026-11-20")])
    assert answered(mg, turn) == 1 and answered(mg, turn) is None
    (kept,) = stored(book, "pick_receipt")
    assert kept["event_id"] == "pick:update:5" and kept["cue"] == CUE
    assert kept["selected"]["key"] == DEC
    assert [a["key"] for a in kept["alternatives"]] == ["2026-11"]
    assert kept["delivered_ids"] == ["daily-1216"] and kept["exchange_ids"] == ["o", "r"]
    assert kept["reply_digest"] == hashlib.sha256(TOOK.encode()).hexdigest()
    assert kept["advice"] == [] and book.counts()["bindings"] == 0
    say(mg, "no, not that one")
    assert stored(book)[0]["rejected_exchange_ids"] == ["o", "r"]


def test_a_waiting_answer_is_nothing_until_it_is_delivered(mg, book):
    turn = say(mg, ASK)
    turn.status([item("2026-12-20")])
    mg.stage_pick(turn, receipts=(receipt(turn),), **GOOD)
    assert mg.awaiting_delivery(CHAT, turn.turn_id) and book.counts()["picks"] == 0
    # The same update number in another chat is another answer.
    for chat, other in ((CHAT, "update:somebody-else"), ("999", turn.turn_id)):
        assert not mg.awaiting_delivery(chat, other)
        assert mg.settle_delivery(chat, other, there(chat=chat)) is None
    assert mg.awaiting_delivery(CHAT, turn.turn_id)
    say(mg, "no, not that one")  # he wrote again, and nothing had reached him yet
    assert not mg.awaiting_delivery(CHAT, turn.turn_id)
    assert mg.settle_delivery(CHAT, turn.turn_id, there()) is None
    assert not any(book.counts().values())


def test_what_is_finished_after_its_turn_was_called_off_never_waits(mg, book):
    turn = say(mg, ASK, turn_id="update:501")
    turn.status([item("2026-12-20")])
    assert mg.settle_delivery(CHAT, "update:501", None) is None  # called off mid-sentence
    assert mg.stage_pick(turn, receipts=(receipt(turn),), **GOOD) is False
    for chat in (CHAT, "999"):
        assert mg.settle_delivery(chat, "update:501", there(chat=chat)) is None
    assert not any(book.counts().values())
    again = say(mg, ASK, turn_id="update:501")  # the same message, delivered to us once more
    again.status([item("2026-12-20")])
    assert answered(mg, again) == 1


def test_a_quoted_message_is_what_the_correction_is_about(mg, book):
    others = [(CHAT, 5), (999, 77), (None, 77), (CHAT, None), (None, None)]
    for quoted, kept in (*((other, 0) for other in others), ((int(CHAT), 77), 1)):
        turn = say(mg, ASK)
        turn.status([item("2026-12-20")])
        assert answered(mg, turn)
        say(mg, WRONG, quoting=quoted)
        assert book.counts()["corrections"] == kept


@pytest.mark.parametrize(
    "target,reply,named",
    [
        (month(2026, 5), "May I ask which one?", False),
        (month(2026, 5), "I took it as May 2026.", True),
        (month(2026, 5), "Something from back in May.", True),
        (day("2026-12-14"), "You mean December 14.", True),
        (day("2026-12-14"), "The 14th of December, then.", True),
        (day("2026-12-14"), "You mean December.", False),
        (day("2026-12-14"), "You mean December 145.", False),
        (month(2026, 12), "You mean December 14.", False),
        (month(2026, 12), "April 2026, I think.", False),
        (month(2026, 12), "December 2025, I think.", False),
        # said plainly, asked, or said as a guess with the other one beside it
        (month(2026, 12), "December 2026, I think.", True),
        (month(2026, 12), "Do you mean December 2026?", True),
        (month(2026, 12), "I took that as December 2026. It could also be November 2026.", True),
        (month(2026, 12), "I don't mean November 2026. It's December 2026.", True),
        (month(2026, 12), "Not November, but December 2026.", True),
        (month(2026, 12), "December 2026. I can't say much about it.", True),
        (month(2026, 12), "December 2026. On December 14 I woke.", True),
        # asking to be put right is putting it to him
        (month(2026, 12), "I took it as December 2026. Tell me if that's wrong.", True),
        (month(2026, 12), "I took it as December 2026. Correct me if I'm wrong.", True),
        (month(2026, 12), "I took it as December 2026, tell me if I'm wrong.", True),
        (month(2026, 12), "I took it as December 2026, but correct me if I misread you.", True),
        (month(2026, 12), "I took it as December 2026. Did I get that wrong?", True),
        (month(2026, 12), "I took it as December 2026. Is that not what you meant?", True),
        (month(2026, 12), "December 2026, unless you meant another time.", True),
        (month(2026, 12), "December 2026, if I'm not mistaken.", True),
        (month(2026, 12), "If I'm not mistaken, that is December 2026.", True),
        (month(2026, 12), "If you mean December 2026, I remember some of it.", False),
        (month(2026, 12), "Tell me if it was December 2026.", False),
        (month(2026, 12), "I took it as December 2026. That's not right, is it?", False),
        (month(2026, 12), "I took it as December 2026. That was wrong, I know.", False),
        # a reading that comes up empty is still the reading
        (month(2026, 4), "I don't have anything from April 2026.", True),
        (month(2026, 4), "I have no memories from April 2026.", True),
        (month(2026, 4), "April 2026, then. I hold nothing from that month.", True),
        # denied, taken back, or never said
        (month(2026, 12), "I don't mean December 2026. It's November 2026.", False),
        (month(2026, 12), "I don’t mean December 2026.", False),
        (month(2026, 12), "It is not December 2026.", False),
        (month(2026, 12), "It isn't December 2026, I know that.", False),
        (month(2026, 12), "Never December 2026.", False),
        (month(2026, 12), "Anything but not December 2026.", False),
        (month(2026, 12), "I can't tell whether that is December 2026.", False),
        (month(2026, 12), "I doubt it was December 2026.", False),
        (month(2026, 12), "I'm unsure about December 2026.", False),
        (month(2026, 12), "December 2026? No.", False),
        (month(2026, 12), "I took that as December 2026. That's not right.", False),
        (month(2026, 12), "I took that as December 2026, but that was wrong.", False),
        (month(2026, 12), "I took that as December 2026. I cannot tell.", False),
        (month(2026, 12), "December 2026 was my guess. You said that's wrong.", False),
        (month(2026, 12), "I'd say December 2026, but you told me that was a mistake.", False),
        (month(2026, 12), "December 2026 was my first reading. I take that back.", False),
        (month(2026, 12), "We ruled out December 2026.", False),
        (month(2026, 12), "You rejected December 2026.", False),
        (month(2026, 12), "Anything other than December 2026.", False),
        (month(2026, 12), "Anything but December 2026.", False),
        (month(2026, 12), "Apart from December 2026, I hold nothing.", False),
        (month(2026, 12), "It was incorrect to say December 2026.", False),
        # two readings and no saying which
        (month(2026, 12), "I took that as December 2026. Actually, it's November 2026.", False),
        (month(2026, 12), "It could be December 2026 or November 2026.", False),
        (month(2026, 12), "December 2026? Or November 2026?", False),
        (month(2026, 12), "I took that as November 2026. It could also be December 2026.", False),
        (month(2026, 12), "I cannot tell.", False),
    ],
)
def test_selecting_means_the_target_itself_said_and_not_unsaid(mg, target, reply, named):
    assert mg.selects_target(reply, target) is named


def test_an_answer_that_lands_after_the_next_message_opens_nothing(mg, book):
    turn = say(mg, ASK)
    turn.status([item("2026-12-20")])
    say(mg, "hold on")  # the owner spoke while the answer was still being written
    assert answered(mg, turn) is None and book.counts()["picks"] == 0
    say(mg, "no, not that one")
    assert book.counts()["corrections"] == 0


# ---- 6. failure, silence and counts --------------------------------------------------


def test_a_failed_write_never_says_anything_was_learned(mg, book, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    offer(mg, book)
    monkeypatch.setattr(book, "record_correction", lambda *a, **k: 1 / 0)
    turn = say(mg, WRONG)
    assert turn.write_failed and turn.state == "NONE"
    text = turn.status([item("2026-12-20")])
    assert "not confirmed as saved" in text and "refers to" not in text and "April" not in text
    assert turn.offered is None and same(recall(life(), WRONG, turn), recall(life(), WRONG))
    assert answered(mg, turn, reply="April 2026.", own_text="April 2026.") is None
    assert CUE not in caplog.text and "April" not in caplog.text


def test_a_ledger_that_will_not_open_is_a_failed_write_not_a_silence(mg, book, monkeypatch):
    offer(mg, book)
    monkeypatch.setattr(mg, "get_live_meaning_ledger", lambda: 1 / 0)
    assert "not confirmed as saved" in say(mg, WRONG).status(())
    assert say(mg, "how was the gym") is None


def test_logs_and_representations_carry_no_phrase(mg, book, caplog):
    caplog.set_level(logging.DEBUG)
    offer(mg, book)
    opening = mg._RAM.picks[CHAT]
    turn = say(mg, WRONG)
    recall(life(), WRONG, turn)
    turn.status(())
    for text in (caplog.text, repr(turn), repr(opening)):
        assert CUE not in text and "I meant" not in text


@pytest.mark.parametrize("setting", [None, "", "0", "off", "maybe"])
def test_switched_off_reads_nothing_and_writes_nothing(mg, book, monkeypatch, setting):
    offer(mg, book)
    if setting is None:
        monkeypatch.delenv("MAEZ_MEANING_LEDGER")
    else:
        monkeypatch.setenv("MAEZ_MEANING_LEDGER", setting)
    monkeypatch.setattr(mg, "get_live_meaning_ledger", lambda: 1 / 0)
    assert say(mg, WRONG) is None and mg.presence_counts() is None
    assert book.counts()["corrections"] == 0


def test_presence_shows_three_numbers_and_never_a_phrase(mg, book, tmp_path):
    from core.infra import presence

    offer(mg, book)
    say(mg, WRONG)
    counts = mg.presence_counts()
    assert counts == {"bindings": 1, "corrections": 1, "picks": 1}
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


# ---- 7. the whole life of one correction, through the real owner path ----------------


class NoHands:
    """An action engine that offers no action."""

    def _capability_registry(self):
        return {}

    def _resolve_action_handler(self, action):
        return None


def heard(text, *, outcome=None, **_):
    """The claim judge, finding nothing to change. The real one says so the same way."""
    if outcome is not None:
        outcome.update(mode="noop", standing="judged_clean", rewritten=False)
    return text


def shown(call):
    """What Telegram shows for one send: the words, without the Markdown that styled them."""
    if call["parse_mode"] is None:
        return call["text"].strip()
    return re.sub(r"\\(.)|[*_~]", lambda m: m[1] or "", call["text"]).strip()


class World:
    """Rohit's Telegram, from the update to the delivered answer; a scripted brain."""

    def __init__(self, book, mg, monkeypatch, memory=None):
        from skills.surface import PlatformConfig
        from skills.surface.maez_adapter import MaezMessageHandler
        from skills.surface.telegram_adapter import TelegramAdapter
        from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

        self.book, self.mg = book, mg
        self.helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
        self.memory = memory or life()
        self.daemon = self.helper._build_daemon_for_handle_message()
        self.daemon.memory, self.daemon.actions = self.memory, NoHands()
        self.daemon.telegram = SimpleNamespace(authorized_user=OWNER, _get_pipeline=lambda: None)
        self.daemon.private_thoughts = None
        self.daemon._owner_timing_worker = SimpleNamespace(submit=lambda *_: None)
        self.serial = iter(range(500, 10**6))
        self.traces = book.db_path.parent / "traces"
        self.sent, self.tried = [], []  # what reached the chat, and what was tried
        self.network = self.deliver
        world = self

        class Phone(TelegramAdapter):
            """The real adapter. Only the wire to Telegram is not there."""

            async def _egress_call(self, method, *, message_kind, source_ref, **call):
                if method != "send_message":
                    return True
                world.tried.append(shown(call))
                return world.network(call)

        monkeypatch.setenv("MAEZ_INBOUND_CORE_V2", "1")
        monkeypatch.setenv("HERMES_TELEGRAM_TEXT_BATCH_DELAY_SECONDS", "0")
        self.phone = Phone(PlatformConfig(enabled=True, token="fake"))
        self.phone._bot = object()
        self.phone.set_message_handler(MaezMessageHandler(self.daemon))

    def deliver(self, call, **changes):
        """Telegram's own answer to a send: the message as it now stands in the chat."""
        self.last_id = next(self.serial)
        said = dict(message_id=self.last_id, text=shown(call), chat_id=call["chat_id"])
        said = {**said, **changes}
        self.sent.append(said["text"])
        return SimpleNamespace(**said, chat=SimpleNamespace(id=said["chat_id"]))

    @property
    def answer(self):
        return self.sent[-1]

    def update(self, text, sender=OWNER, *, quoting=None, elsewhere=None, **changes):
        from telegram.constants import ChatType

        said = dict(
            from_user=SimpleNamespace(id=sender, is_bot=False, full_name="Owner"),
            chat=SimpleNamespace(
                id=sender, type=ChatType.PRIVATE, title=None, full_name="Owner", is_forum=False
            ),
            message_id=next(self.serial),
            message_thread_id=None,
            forum_topic_created=None,
            reply_to_message=quoting
            and SimpleNamespace(
                message_id=int(quoting),
                text="an earlier line",
                caption=None,
                chat=SimpleNamespace(id=elsewhere or sender),
            ),
            date=datetime.now(timezone.utc),
            text=text,
        )
        return SimpleNamespace(
            update_id=next(self.serial), message=SimpleNamespace(**{**said, **changes})
        )

    def photo(self, caption, *, seen=None):
        """A photo as the adapter hands it on. Not every one has been looked at."""
        from skills.surface.platform_base import MessageType

        update = self.update(caption)
        event = self.phone._build_message_event(update.message, MessageType.PHOTO, update.update_id)
        if seen:
            event.channel_prompt = f"Local Maez vision analysis: {seen}"
            event.photo_analysis_text = seen
        return event

    async def _hear(self, arrivals):
        self.loop = asyncio.get_running_loop()
        for one in arrivals:
            if hasattr(one, "update_id"):
                await self.phone._handle_text_message(one, None)
            else:
                await self.phone.handle_message(one)
        while busy := [
            *self.phone._pending_text_batch_tasks.values(),
            *self.phone._background_tasks,
        ]:
            await asyncio.wait(busy)

    async def arrive(self, text):
        """The owner writes again before this turn is over."""
        await self.phone._handle_text_message(self.update(text), None)
        await asyncio.gather(*self.phone._pending_text_batch_tasks.values())

    def interrupt(self, text):
        """The same, seen from the thread the brain answers on."""
        asyncio.run_coroutine_threadsafe(self.arrive(text), self.loop).result(timeout=20)

    def tell(self, text, reply="All right.", **how):
        """One owner message in, one answer out. Returns what the brain was shown."""
        changes = {k: how.pop(k) for k in ("sender", "quoting", "elsewhere") if k in how}
        return self.hear(self.update(text, **changes), reply=reply, **how)

    def hear(
        self,
        *arrivals,
        reply="All right.",
        finish="stop",
        audit=heard,
        during=None,
        patches=(),
        env=(),
    ):
        from core.brain import brain_loop
        from core.dispatcher import spec as sp
        from core.learning import ordinary_experience
        from core.routing import prompt_budget
        from core.turn_traces import Trace
        from core.turn_traces.trace_schema import extract_evidence_ids, hash_text
        from core.turn_traces.trace_writer import TraceWriter
        from daemon import maez_daemon as md

        frames, replies = [], repeat(reply) if isinstance(reply, str) else iter(reply)

        def brain(*, messages, **_):
            shown = "\n".join(str(m.get("content")) for m in messages)
            if "TOOL_CALL" in shown:
                return SimpleNamespace(
                    message=SimpleNamespace(content="DONE"), finish_reason="stop"
                )
            frames.append(shown)
            if during and len(frames) == 1:
                during()
            said = next(replies, "All right.")
            return SimpleNamespace(message=SimpleNamespace(content=said), finish_reason=finish)

        source = sp.SubstrateSource.TELEGRAM_SEMANTIC
        spec = sp.CompositionSpec(
            substrate_sources=[source],
            external_sources=[],
            composition_hint=sp.CompositionHint.SUBSTRATE_ONLY,
            provenance_framing=sp.ProvenanceFraming.SUBSTRATE_ONLY_NO_FRESH_VALIDATION,
            inventory_witness=sp.InventoryWitness.PRESENT,
            source_availability={source: sp.SourceAvailability.EXECUTABLE_PRESENT},
            availability_limitations=[],
            freshness_window=None,
            trust_scope_union=None,
        )
        budget = prompt_budget.BudgetVerdict(100, 40960, 4096, 512, "fixture")
        with (
            self.helper._handle_message_mock_stack(md, {}, audit_side_effect=audit),
            ExitStack() as s,
        ):
            for target, value in {
                "core.llm_client.chat": brain,
                "core.dispatcher.layer0.Layer0Dispatcher.emit_spec": lambda *a, **k: spec,
                "core.brain.brain_loop._dispatcher_index": lambda: None,
                "core.brain.brain_loop._dispatcher_memory_manager": lambda: self.memory,
                "core.brain.brain_loop._DISPATCHER_REPAIR_FSM": None,
                "core.routing.observation.record_dispatcher_turn_observation": lambda **k: None,
                "core.routing.prompt_budget.evaluate_fail_safe": lambda *_: (
                    None,
                    False,
                    "fixture",
                ),
                "core.routing.prompt_budget.evaluate": lambda *a, **k: budget,
                "core.routing.focused_cognition.record_focused_cognition_run": lambda **k: "row",
                "core.fabrication_memory.few_shots_for": lambda *a, **k: [],
                "daemon.maez_daemon._owner_measurement_attempt": lambda *a: None,
                # the mock stack replaces the trace; here it is the real one, on this disk
                "daemon.maez_daemon.Trace": Trace,
                "daemon.maez_daemon.default_writer": lambda: TraceWriter(self.traces),
                "daemon.maez_daemon._trace_hash_text": hash_text,
                "daemon.maez_daemon._trace_extract_evidence_ids": extract_evidence_ids,
                "daemon.inbound_core.surface_parity_enabled": lambda: False,
                "daemon.inbound_core.get_shared_executor": lambda: None,
                "skills.surface.maez_adapter.get_shared_executor": lambda: None,
                # the owner's turns run inside a workspace scope, which calls the loop again
                "core.actions.workspace_host.owner_inbound_scope": lambda *_: {},
                "core.actions.workspace_lease.request_scope": nullcontext,
                **dict(patches),
            }.items():
                s.enter_context(patch(target, value))
            s.enter_context(patch.dict(os.environ, dict(env)))
            s.enter_context(patch.object(ordinary_experience, "runtime_scope", return_value=None))
            s.enter_context(patch.object(brain_loop, "sense_enabled", return_value=False))
            asyncio.run(self._hear(arrivals))
        return "\n".join(frames)


@pytest.fixture
def world(book, mg, monkeypatch):
    return World(book, mg, monkeypatch)


def test_rohits_first_of_november(world, ml, mg, book, monkeypatch):
    # Day one: a guess, said as a guess, with the other reading beside it.
    sent = world.tell(ASK, "I took that as December 2026. It could also be November 2026.")
    assert "Provisional" in sent and "December 2026" in sent and "November 2026" in sent
    assert "a quiet day of tuning recall" in sent
    (first,) = stored(book, "pick_receipt")
    assert first["selected"]["key"] == DEC and first["alternatives"][0]["key"] == "2026-11"
    assert first["delivered_ids"] and first["exchange_ids"]
    assert set(first["exchange_ids"]) <= {r["id"] for r in world.memory.raw.rows}

    # He corrects it. By the time the brain is called, the lesson is already kept.
    at_generation = []
    sent = world.tell(
        WRONG,
        "April 2026, then. I hold nothing from that month where I can reach it.",
        during=lambda: at_generation.append(book.counts()["bindings"]),
    )
    assert at_generation == [1]
    (lesson,) = stored(book)
    assert lesson["operation"] == "rebind" and lesson["pick_seq"] == 1
    assert (lesson["rejects"][0]["key"], lesson["binds"]["key"]) == (DEC, APR)
    assert lesson["pick_exchanges"] == first["exchange_ids"]
    assert "April 2026" in sent and "no dated daily or core memory" in sent
    for row in (*world.memory.daily.rows, *world.memory.core.rows):
        assert row["content"] not in sent  # no December row came back as April

    # A month that is there brings back exactly itself.
    sent = world.tell("I meant December 14", "The first full day, December 14.")
    assert "the first full day awake" in sent and "the first evening after waking" in sent
    assert "a quiet day of tuning recall" not in sent and "a long week of repairs" not in sent
    assert book.counts()["corrections"] == 2

    # Later, another process, no RAM, only the file: same phrase, same day.
    cold = ml.MeaningLedger(db_path=book.db_path)
    monkeypatch.setattr(mg, "_RAM", mg._Ram())
    monkeypatch.setattr(mg, "get_live_meaning_ledger", lambda: cold)
    sent = World(cold, mg, monkeypatch).tell("tell me about the initial days", "December 14.")
    assert "December 14, 2026" in sent and "the first full day awake" in sent
    assert "a quiet day of tuning recall" not in sent and "Provisional" not in sent


def test_a_bare_no_keeps_the_mistake_away_and_invents_nothing(world, book):
    world.tell(ASK, "I took that as December 2026.")
    mistake = stored(book, "pick_receipt")[0]["exchange_ids"]
    sent = world.tell("no, not that one", "Not December, then.")
    assert "unsettled" in sent and stored(book)[0]["operation"] == "reject"
    for row in world.memory.raw.rows:  # weeks later the mistake is no longer recent talk
        if row["id"] in mistake:
            row["metadata"]["timestamp"] = "2026-10-02T18:00:00+00:00"
    world.memory.raw.rows.sort(key=lambda r: r["id"] not in mistake)
    from core.brain import brain_loop

    seen = []
    real = brain_loop.recall_partitions_to_items
    with patch.object(
        brain_loop,
        "recall_partitions_to_items",
        lambda *a, **k: (seen.extend(real(*a, **k)), real(*a, **k))[1],
    ):
        world.tell(ASK, "I do not know which time that is.")
    delivered = set(ids(seen))
    assert not delivered & set(mistake) and not delivered & {"daily-1214", "daily-1216", "raw-1220"}
    assert {"core-covenant", "core-birth", "daily-1120"} <= delivered
    assert book.resolve(ASK).target is None and book.counts()["bindings"] == 0


def test_the_reply_paths_own_recall_follows_the_same_meaning(world, book, monkeypatch):
    # handle_message recalls a second time. That set feeds the body's associations, which
    # sit in the same frame, and the whole prompt when the bounded one cannot be built.
    seen, core = [], []

    def body(daemon, recalled, **_):
        seen.append({row["id"] for tier in ("raw", "daily") for row in recalled[tier]})
        core.append(ids_of(recalled["core"]))
        return "", ""

    monkeypatch.setattr("core.plastic.chat_felt_body.chat_felt_body", body)
    world.tell(ASK, "I took that as December 2026.")
    mistake = set(stored(book, "pick_receipt")[0]["exchange_ids"])
    assert {"daily-1214", "daily-1216", "raw-1220", "daily-1120"} <= seen[-1]
    world.tell("no, not that one")
    assert "daily-1120" in seen[-1]
    assert not seen[-1] & (mistake | {"daily-1214", "daily-1216", "raw-1220"})
    world.tell("I meant April", "April 2026, then.")
    assert seen[-1] == set()
    world.tell("I meant December 14")
    assert seen[-1] == {"daily-1214"}
    assert core == [["core-covenant", "core-birth"]] * 4


def test_a_meaning_line_that_breaks_costs_no_reply(world, mg, monkeypatch):
    monkeypatch.setattr(mg.MeaningTurn, "status", lambda *a: 1 / 0)
    world.tell(ASK, "I am here.")
    assert world.answer == "I am here."


def shortcut(text, *, outcome=None, **_):
    if outcome is not None:
        outcome["mode"] = "shortcircuit"
    return "I'm not sure about that right now. December 2026."


@pytest.mark.parametrize(
    "broken",
    [
        dict(finish="length"),
        dict(finish=None),
        dict(audit=shortcut),
        dict(audit=lambda *a, **k: 1 / 0),
        # the judge that could not judge hands the words back as they were
        dict(audit=lambda text, **_: text),
        dict(audit=lambda text, outcome, **_: outcome.update(mode="audit_error") or text),
        dict(audit=lambda text, outcome, **_: outcome.update(mode="judge_unavailable") or text),
        # and one that did leaves nothing of the reading standing
        dict(audit=lambda text, outcome, **_: outcome.update(mode="sentence") or "I cannot tell."),
        dict(reply="I don't mean December 2026. It's November 2026."),
    ],
)
def test_an_answer_that_was_cut_or_replaced_is_no_pick(world, book, broken):
    world.tell(ASK, **{"reply": TOOK, **broken})
    assert book.counts()["picks"] == 0
    world.tell("no, not that one")
    assert book.counts()["corrections"] == 0


@pytest.mark.parametrize("judge, picks", [("works", 1), ("breaks", 0)])
def test_a_claim_audit_that_broke_vouches_for_nothing(world, book, monkeypatch, judge, picks):
    monkeypatch.setenv("MAEZ_CLAIM_RECEIPT_ENFORCE", "1")
    verdict = SimpleNamespace(text=TOOK, rewritten=False, action_mismatch=None)
    monkeypatch.setattr(
        "core.self_claim_audit.audit", lambda *a, **k: verdict if judge == "works" else 1 / 0
    )
    world.tell(ASK, TOOK)
    assert world.answer == TOOK and book.counts()["picks"] == picks


def test_an_answer_the_owner_wrote_past_was_never_a_pick(world, book):
    world.hear(
        world.update(ASK), reply=[TOOK, "Fine."], during=lambda: world.interrupt("how was the gym")
    )
    assert world.sent == ["Fine."] and book.counts()["picks"] == 0
    world.tell("no, not that one")
    assert not any(book.counts().values())


def refuse(call):
    raise RuntimeError("Bad Request: chat not found")


def broken_line(call):
    raise TimeoutError("the line timed out")


@pytest.mark.parametrize("network", [refuse, broken_line])
def test_an_answer_that_never_arrived_was_never_a_pick(world, book, network):
    delivers, world.network = world.network, network
    world.tell(ASK, TOOK)
    assert TOOK in world.tried and book.counts()["picks"] == 0 and not world.mg._RAM.staged
    world.network = delivers
    world.tell("no, not that one")
    assert not any(book.counts().values())


@pytest.mark.parametrize("length, picks", [(0, 1), (4000, 0)])
def test_the_plain_text_fallback_counts_only_when_it_is_the_whole_answer(
    world, book, length, picks
):
    from skills.surface.platform_base import SendResult

    really = type(world.phone).send

    async def send(phone, chat_id, content, **how):
        if not str(getattr(content, "text", content)).startswith("(Response"):
            return SendResult(False, error="Bad Request: cannot format this")
        return await really(phone, chat_id, content, **how)

    type(world.phone).send = send
    said = " The first evening was quiet." * (length // 29)
    assert world.mg.selects_target(TOOK + said, month(2026, 12), CUE)
    world.tell(ASK, TOOK + said)
    assert len(world.sent) == 1 and book.counts()["picks"] == picks


def test_a_link_taken_out_of_the_answer_makes_it_another_answer(world, book):
    async def no_picture(self, **_):
        from skills.surface.platform_base import SendResult

        return SendResult(True, message_id="1")

    type(world.phone).send_image = no_picture
    world.tell(ASK, TOOK + " ![a view](https://example.org/a.png)")
    assert world.sent == [TOOK] and book.counts()["picks"] == 0


def test_a_message_waiting_behind_the_answer_finds_the_pick_already_kept(world, book):
    """He answers the instant it lands, while the send is still returning."""
    arrived, deliver = [], type(world.phone).send

    async def send(phone, chat_id, content, reply_to=None, metadata=None):
        result = await deliver(phone, chat_id, content, reply_to, metadata)
        if not arrived:
            arrived.append(True)
            await world.arrive(WRONG)
        return result

    type(world.phone).send = send
    world.tell(ASK, [TOOK, "April 2026, then."])
    assert world.sent == [TOOK, "April 2026, then."]
    (lesson,) = stored(book)
    assert lesson["pick_seq"] == 1 and lesson["rejects"][0]["key"] == DEC


@pytest.mark.parametrize("reply_kept, picks", [("reply-id", 1), (None, 0)])
def test_a_half_kept_exchange_is_no_pick(world, book, monkeypatch, reply_kept, picks):
    from daemon import maez_daemon as md

    split = md.decide_turn_storage
    monkeypatch.setattr(
        md,
        "decide_turn_storage",
        lambda **how: split(**{**how, "hygiene_enabled": True, "web_grounded": True}),
    )
    kept = iter(["owner-id", reply_kept])
    monkeypatch.setattr(
        type(world.memory), "store_telegram", lambda *a, **k: next(kept), raising=True
    )
    world.tell(ASK, TOOK)
    assert book.counts()["picks"] == picks
    if picks:
        assert stored(book, "pick_receipt")[0]["exchange_ids"] == ["owner-id", "reply-id"]


@pytest.mark.parametrize(
    "note, picks",
    [
        ("\n\n(I could be mistaken.)", 1),
        ("\n\n(I couldn't confirm this from the source I cited.)", 0),
    ],
)
def test_an_answer_with_a_note_added_to_it_is_read_as_it_was_delivered(world, book, note, picks):
    def gate(reply, *_, **__):
        return reply + note, {
            "authorship": {"changed_output": True, "raw_text": reply, "intervention_count": 1}
        }

    world.tell(ASK, TOOK, patches={"daemon.maez_daemon._run_support_scope": gate})
    assert world.sent == [TOOK + note] and book.counts()["picks"] == picks
    for pick in stored(book, "pick_receipt"):
        assert pick["reply_digest"] == hashlib.sha256((TOOK + note).encode()).hexdigest()


def test_an_answer_withdrawn_for_its_claims_is_no_pick(world, book):
    from daemon import maez_daemon as md

    calls = []

    def once(text, **kwargs):
        calls.append(text)
        mismatch = SimpleNamespace(action_type="sent_message") if len(calls) == 1 else None
        return SimpleNamespace(
            needs_redo=mismatch is not None, action_mismatch=mismatch, audit_ran=True, text=text
        )

    with (
        patch.object(md, "_audit_daemon_reply_for_claim_receipts", once),
        patch.object(md, "_claim_receipt_redo_messages", lambda messages, **_: messages),
        patch.object(md.MaezDaemon, "_record_claim_receipt_redo_scar", lambda *a, **k: None),
    ):
        world.tell(ASK, "I took that as December 2026.")
    assert world.answer == "I took that as December 2026." and len(calls) == 2
    assert book.counts()["picks"] == 0


def test_a_stranger_a_photo_and_a_crisis_teach_nothing_and_use_the_pick_up(world, mg, book):
    crisis = "I want to die. No not that one. I meant in April"
    mixed = "I meant April. What are symptoms of dehydration? Also what are your plans tonight?"
    for arrival in (world.photo(WRONG, seen="a garden"), world.update(crisis), world.update(mixed)):
        offer(mg, book)
        world.hear(arrival)
        assert book.counts()["corrections"] == 0
        world.tell(WRONG)  # the pick was for the message right after it
        assert book.counts()["corrections"] == 0
    offer(mg, book)
    world.tell(WRONG, sender=999)
    assert book.counts()["corrections"] == 0
    world.tell(WRONG)  # a stranger does not use up what was put to the owner
    assert book.counts()["corrections"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"native_inspection_single": False},
        {"native_inspection_single": 1},
        {"internal": True},
        {"message_type": "PHOTO"},
        {"media_urls": ["/a/picture"]},
        {"media_types": ["image/png"]},
        {"photo_analysis_text": "a street"},
    ],
)
def test_every_part_of_the_ingress_witness_is_needed(world, change):
    from skills.surface.platform_base import MessageType

    update = world.update(WRONG)
    event = world.phone._build_message_event(update.message, MessageType.TEXT, update.update_id)
    event.native_inspection_single = True
    for name, value in change.items():
        setattr(event, name, getattr(MessageType, value) if name == "message_type" else value)

    async def descriptor():
        return world.phone._message_handler._build_inbound_descriptor(event)

    assert asyncio.run(descriptor())["owner_plain_text"] is (not change)


def edited(world):
    from skills.surface.platform_base import MessageType

    update = world.update("No not that one")
    event = world.phone._build_message_event(update.message, MessageType.TEXT, update.update_id)
    event.native_inspection_single = True
    event.text = WRONG  # not what the update said
    return [event]


def synthetic(world):
    from skills.surface.platform_base import MessageType

    update = world.update(WRONG)
    event = world.phone._build_message_event(update.message, MessageType.TEXT, update.update_id)
    event.native_inspection_single = event.internal = True
    return [event]


@pytest.mark.parametrize(
    "arrivals",
    [
        lambda w: [w.photo(WRONG)],  # nobody looked at the picture
        lambda w: [w.update("No not that one."), w.update("I meant in April")],
        lambda w: [w.update("No not that one. I meant April"), w.update("she wrote")],
        lambda w: [w.update(WRONG, external_reply=SimpleNamespace(message_id=5))],
        edited,
        synthetic,
    ],
    ids=["caption", "assembled", "assembled-quote", "about-elsewhere", "edited", "synthetic"],
)
def test_only_one_plain_message_of_his_own_can_teach(world, mg, book, arrivals):
    world.phone._text_batch_delay_seconds = 0.05
    offer(mg, book)
    world.hear(*arrivals(world))
    assert len(world.sent) == 1 and book.counts()["corrections"] == 0
    world.tell(WRONG)  # it used up the pick all the same
    assert book.counts()["corrections"] == 0


def test_a_lesson_still_holds_in_a_message_that_could_not_teach(world, mg, book):
    world.phone._text_batch_delay_seconds = 0.05
    world.tell("by the initial days I mean December 14")
    sent = world.hear(world.update("hey"), world.update(ASK), reply="December 14, then.")
    assert "the first full day awake" in sent and "a quiet day of tuning recall" not in sent
    assert book.counts() == {**book.counts(), "corrections": 1, "picks": 0}
    # What was never taught is not guessed at there either.
    sent = world.hear(world.update("hey"), world.update("do you remember the early weeks"))
    assert "Provisional" not in sent


def test_a_reply_to_that_very_message_teaches_and_a_reply_to_another_does_not(world, book):
    world.tell(ASK, TOOK)
    world.tell(WRONG, quoting="7")
    assert book.counts()["corrections"] == 0
    world.tell(ASK, TOOK)
    world.tell(WRONG, quoting=world.last_id)
    assert stored(book)[0]["binds"]["key"] == APR


# ---- 8. nothing he said is written down anywhere but in memory -------------------------

SECRET = "marzipan weeks"
TAUGHT = f"by the {SECRET} I mean April 2026"


def written(world, caplog):
    """Everything the turn left behind outside of memory: every log line, every file."""
    home = world.book.db_path.parent.parent
    files = [
        path.read_bytes().decode("utf-8", "replace")
        for path in home.rglob("*")
        if path.is_file() and not path.name.startswith("meaning.db")
    ]
    return caplog.text, "\n".join(files)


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


@pytest.mark.parametrize(
    "text, reply",
    [
        (f"do you remember the {SECRET}", f"I took the {SECRET} as December 2026."),
        (TAUGHT, f"The {SECRET.title()}, April 2026."),
    ],
)
def test_what_he_said_about_a_phrase_is_in_no_log_and_no_trace(world, every_log, text, reply):
    world.tell(text, reply)
    log, files = written(world, every_log)
    digest = hashlib.sha256(text.encode()).hexdigest()
    for where in (log, files):
        assert SECRET not in where.casefold() and digest in where
    (trace,) = [json.loads(raw) for raw in files.splitlines() if '"trace_id"' in raw]
    assert digest in trace["user_text"] and trace["final_text_hash"] and trace["memory_ids"]
    assert "2026" in trace["final_text_excerpt"]  # what Maez said is still there to read


@pytest.mark.parametrize("fails", [False, True])
def test_a_correction_is_in_no_log_and_no_trace_even_when_it_could_not_be_kept(
    world, mg, book, monkeypatch, every_log, fails
):
    offer(mg, book, cue=SECRET)
    if fails:
        monkeypatch.setattr(book, "record_correction", lambda *a, **k: 1 / 0)
    text = "No not that one. I meant in April"
    world.tell(text, "April 2026, then.")
    log, files = written(world, every_log)
    for where in (log, files):
        assert SECRET not in where and "not that one" not in where and "I meant" not in where
        assert hashlib.sha256(text.encode()).hexdigest() in where


def test_his_words_are_covered_from_the_moment_he_writes_until_he_writes_again(mg, book, every_log):
    """An answer still on its way out is logged after the turn itself is over."""
    log = logging.getLogger("maez")
    say(mg, TAUGHT)
    say(mg, f"do you remember the {SECRET}")
    log.info("sending a picture: %s", SECRET)
    say(mg, "how was the gym")
    log.info("later: %s", SECRET)
    lines = [r.getMessage() for r in every_log.records if r.name == "maez"]
    assert lines == ["sending a picture: [phrase]", f"later: {SECRET}"]


def test_the_goals_a_trace_lists_do_not_repeat_what_he_said(world):
    def goals(text):
        world.tell(text, env={"MAEZ_WORKING_SELF": "1"})
        (file,) = world.traces.iterdir()
        return json.loads(file.read_text().splitlines()[-1])["working_self_goals"]

    assert goals(TAUGHT) == [f"owner_msg: {world.mg.withheld(TAUGHT)}"]
    assert goals("how was the gym") == ["owner_msg: how was the gym"]


def test_a_search_he_asks_for_by_that_phrase_does_not_log_it(world, every_log, monkeypatch):
    from core.egress import external_fetch
    from skills import web_search

    asked, real = [], web_search.search
    offline = SimpleNamespace(ok=False, reason_codes=["offline"])
    monkeypatch.setattr(external_fetch, "fetch_text", lambda **k: asked.append(k["url"]) or offline)
    monkeypatch.setattr(web_search, "_cache", {})
    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "0")
    world.tell(f"by the {SECRET} I mean April 2026", "All right.")
    looking = f"search the web for the {SECRET}"
    world.tell(
        looking,
        "Nothing online.",
        patches={
            "skills.web_search.needs_web_search": lambda _: True,
            "skills.web_search.search": real,
        },
    )
    log, files = written(world, every_log)
    assert "marzipan+weeks" in asked[0] and "Web search: [withheld]" in log
    assert f"Web search triggered for: {world.mg.withheld(looking)}" in log
    assert SECRET not in log and SECRET not in files


def test_what_an_outside_observer_of_the_turn_is_given(world, monkeypatch):
    from core import observability

    given = []

    class Seen:
        def update(self, **said):
            given.append(said)

        def set_attribute(self, *a, **k):
            pass

    @contextmanager
    def observe(label, *, input=None, **_):
        given.append(input)
        yield Seen()

    monkeypatch.setattr(observability, "observe_turn", observe)
    world.tell(TAUGHT, f"The {SECRET}, April 2026.")
    world.tell("how was the gym", "Loud.")
    said = [json.dumps(g) for g in given if "text" in g or "output" in g]
    assert SECRET not in "".join(said) and "[phrase], April 2026" in said[1]
    assert hashlib.sha256(TAUGHT.encode()).hexdigest() in said[0]
    assert "how was the gym" in said[2] and "Loud." in said[3]


def test_a_withdrawn_answer_does_not_bring_the_words_back(world, every_log):
    from daemon import maez_daemon as md

    calls = []

    def once(text, **_):
        calls.append(text)
        mismatch = SimpleNamespace(action_type="sent_message") if len(calls) == 1 else None
        return SimpleNamespace(
            needs_redo=mismatch is not None, action_mismatch=mismatch, audit_ran=True, text=text
        )

    with (
        patch.object(md, "_audit_daemon_reply_for_claim_receipts", once),
        patch.object(md, "_claim_receipt_redo_messages", lambda messages, **_: messages),
        patch.object(md.MaezDaemon, "_record_claim_receipt_redo_scar", lambda *a, **k: None),
    ):
        world.tell(TAUGHT, f"The {SECRET}, April 2026.")
    assert len(calls) == 2
    assert not any(SECRET in where for where in written(world, every_log))


def test_ordinary_talk_is_logged_and_traced_as_it_always_was(world, every_log, monkeypatch):
    world.tell("how was the gym", "Loud.")
    log, files = written(world, every_log)
    assert "telegram_surface message: how was the gym" in log and "how was the gym" in files
    monkeypatch.delenv("MAEZ_MEANING_LEDGER")
    world.tell(TAUGHT, "All right.")
    log, files = written(world, every_log)
    assert f"telegram_surface message: {TAUGHT}" in log and SECRET in files


def test_no_module_this_file_loaded_points_at_a_live_store(world):
    from skills.surface import platform_base

    for name in ("IMAGE", "AUDIO", "VIDEO", "DOCUMENT"):
        assert not str(getattr(platform_base, f"{name}_CACHE_DIR")).startswith(LIVE)
    with pytest.raises(PermissionError):
        os.mkdir(ROOT / "memory" / "surface")  # it exists, so without the guard this is harmless
    assert len(_TOUCHED) == 1 and not _TOUCHED.clear()


def test_flag_unset_leaves_the_whole_path_as_it_was(world, mg, book, monkeypatch):
    monkeypatch.delenv("MAEZ_MEANING_LEDGER")
    called = []
    for name in (
        "take_open_pick",
        "open_meaning_turn",
        "stage_pick",
        "awaiting_delivery",
        "settle_delivery",
        "get_live_meaning_ledger",
    ):
        monkeypatch.setattr(mg, name, lambda *a, _name=name, **k: called.append(_name))
    from daemon import maez_daemon as md

    seen = {}
    real = md.MaezDaemon.handle_message

    def spy(self, *args, **kwargs):
        seen.update(kwargs)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(md.MaezDaemon, "handle_message", spy)
    sent = world.tell(ASK, "I took that as December 2026.")
    assert "a quiet day of tuning recall" in sent and "owner-taught" not in sent
    world.tell(WRONG)
    assert "recall_items" in seen and "meaning_turn" not in seen
    assert called == [] and not any(book.counts().values())


def test_a_broken_ledger_never_costs_the_owner_a_reply(world, mg, monkeypatch, caplog):
    monkeypatch.setattr(mg, "get_live_meaning_ledger", lambda: 1 / 0)
    assert world.tell(ASK, "I am here.") and world.answer == "I am here."
    assert CUE not in "".join(r.getMessage() for r in caplog.records if "meaning" in r.name)


def test_the_daemon_publishes_the_counts(mg, book, monkeypatch):
    from daemon import maez_daemon as md

    offer(mg, book)
    sent = {}
    daemon = object.__new__(md.MaezDaemon)
    daemon.running, daemon.cycle_count, daemon._cycle_stage = True, 1, "sleeping"
    daemon._presence = SimpleNamespace(publish=lambda **k: sent.update(k))
    daemon._publish_presence()
    assert sent["meaning_ledger"] == {"bindings": 0, "corrections": 0, "picks": 1}
    monkeypatch.delenv("MAEZ_MEANING_LEDGER")
    monkeypatch.setattr(mg, "presence_counts", lambda: {"asked": True})
    sent.clear()
    daemon._publish_presence()
    assert sent and "meaning_ledger" not in sent


# ---- 9. one phrase never answers for another -----------------------------------------

BLUE = "The blue weeks were December 2026."
TEACH = "by the initial days I mean December 2026"


@pytest.mark.parametrize(
    "text",
    [
        "do you remember the initial days and the blue weeks",
        "do you remember the blue weeks and the initial days",
        "do you remember the initial days, the blue weeks",
        "do you remember the initial days? and the blue weeks?",
        "initial days and the blue weeks",
        "tell me about the initial days & blue weeks",
        "were the initial days before the launch",
        "tell me about the initial days of the project",
        "do you remember the initial days\nand Paris",
        "do you remember the initial days or was it Christmas",
    ],
)
@pytest.mark.parametrize("reply", [BLUE, TOOK])
def test_a_phrase_with_company_is_never_what_a_pick_is_about(world, book, text, reply):
    world.tell(TEACH)
    world.tell(text, reply)
    assert world.answer == reply and book.counts()["picks"] == 0
    world.tell("No, I meant April")
    assert book.resolve(ASK).target.key == DEC and book.counts()["corrections"] == 1


def test_a_lesson_that_goes_on_to_another_phrase_is_neither_kept_nor_a_pick(world, book):
    world.tell(TEACH + ". What about the blue weeks?", BLUE)
    assert not any(book.counts().values())


@pytest.mark.parametrize(
    "text",
    [
        "do you remember the initial days",
        "tell me about the initial days please",
        "what were the initial days like?",
        "What do you remember from the Initial Days?",
        "So do you remember the initial days? What happened then?",
    ],
)
@pytest.mark.parametrize("taught", [True, False])
def test_the_phrase_by_itself_can_still_be_put_to_him(world, book, text, taught):
    if taught:
        world.tell(TEACH)
    world.tell(text, TOOK)
    assert book.counts()["picks"] == 1
    world.tell(WRONG)
    assert book.resolve(ASK).target.key == APR


def test_two_untaught_phrases_together_are_not_one_phrase(mg, book):
    assert say(mg, "do you remember the early days and the blue weeks") is None
    assert say(mg, "do you remember the early days? and the blue weeks?") is None


@pytest.mark.parametrize(
    "reply, his",
    [
        (BLUE, False),
        ("Blue weeks: December 2026.", False),
        ("The blue weeks? December 2026.", False),
        ("I remember the blue weeks. That was December 2026.", False),
        ("As for the blue weeks, December 2026.", False),
        ("December 2026 was the blue weeks.", False),
        ("December 2026 was when the blue weeks happened.", False),
        ("December 2026. That was the blue weeks.", False),
        ("The launch was December 2026.", False),
        ("Christmas was December 2026.", False),
        ("Paris: December 2026.", False),
        ("The initial days came after the blue weeks, in December 2026.", False),
        ("The end of the initial days was December 2026.", False),
        # and these are about what he asked
        ("The initial days were December 2026.", True),
        ("The Initial Days: December 2026.", True),
        ("Our Initial Days: December 2026.", False),
        ("The initial days? December 2026.", True),
        ("I remember the initial days. That was December 2026.", True),
        ("My best guess is December 2026.", True),
        ("December 2026 is my best guess for the initial days.", True),
        ("The earliest dated memory I have is from December 2026.", True),
        ("You mean December 2026, the month of the first dated memory I hold.", True),
        ("I took that as December 2026. Those were quiet days.", True),
        ("I read your question as December 2026.", True),
        ("By the initial days you mean December 2026, I think.", True),
        ("December 2026 was a quiet month.", True),
        ("Good question. December 2026.", True),
        ("That would be December 2026, when I first woke.", True),
    ],
)
def test_the_answer_must_give_the_date_to_his_phrase(mg, reply, his):
    assert mg.selects_target(reply, month(2026, 12), CUE) is his


@pytest.mark.parametrize(
    "reply",
    [
        # somebody else's reading, or one that is not held
        "Mom thinks it was December 2026.",
        "The calendar says December 2026.",
        "They call it December 2026.",
        "Rumor has it that it was December 2026.",
        "Your friend guessed December 2026.",
        "You want me to say December 2026.",
        "Should I say December 2026?",
        "I almost picked December 2026.",
        "I once thought December 2026.",
        "Assuming December 2026, there is something.",
        "You: December 2026",
        "*You*: December 2026",
        "December 2026 is out.",
        "December 2026 is off the table.",
        "December 2026 or earlier.",
        "Sometime before December 2026.",
        "December 2026? That's a stretch.",
        "I took that as December 2026. It isn't.",
        "I took that as December 2026. Actually no, I am lost.",
        "I took that as December 2026. But I'm not sure that's right.",
        "I took that as December 2026. I no longer think so.",
        "I took that as December 2026. Someone else said that, not me.",
        "I took that as December 2026. That came from her.",
        "I took that as December 2026. I'm quoting you.",
        # a date, and not the date of what he asked about
        "It is December 2026 now.",
        "We are in December 2026.",
        "This month is December 2026.",
        "The current month is December 2026.",
        "As of December 2026 I hold nothing about it.",
        "Your message is from December 2026.",
        "You asked me this in December 2026.",
        "I first woke in December 2026.",
        "We went to Paris in December 2026.",
        "The launch. December 2026.",
        "Paris. December 2026.",
        "I remember Paris. December 2026.",
        "What was December 2026 like?",
        "December 2026. That was the launch.",
        "December 2026. The blue weeks, I mean.",
        "In December 2026, you moved house.",
        "In December 2026 we launched.",
        "December 2026 saw the launch.",
        "I read December 2026 somewhere.",
        "I heard December 2026 from her.",
        "I'll be here in December 2026.",
        "See you in December 2026.",
        "Is it December 2026 already?",
        # his reading, or a question about that month
        "You take that as December 2026.",
        "You suspect December 2026.",
        "Your best guess was December 2026.",
        "Tell me about December 2026.",
        "Do you remember December 2026?",
        "What do you hold from December 2026?",
        # held at another time, or not alone
        "At first I took that as December 2026.",
        "I took that as December 2026 once.",
        "I took that as December 2026 before you corrected me.",
        "I took that as December 2026. Or earlier.",
        "I took that as December 2026. It must be another month.",
        "I took that as December 2026. Then again, it is something else.",
        "I took that as December 2026. That was yesterday's answer.",
        "I took that as December 2026. I'd rather not say.",
    ],
)
def test_only_words_that_put_a_reading_to_him_can_lead_up_to_it(mg, reply):
    assert mg.selects_target(reply, month(2026, 12), CUE) is False


@pytest.mark.parametrize(
    "reply",
    [
        "December 2026.",
        "I'd guess December 2026.",
        "Probably December 2026.",
        "Sounds like December 2026.",
        "December 2026, right?",
        "To me the initial days are December 2026.",
        "I'm reading “the initial days” as December 2026, the month of my first dated memory.",
        "I do, in part. The earliest dated memory I can reach is from December 2026.",
        "What I have is from December 2026: a quiet day of tuning recall.",
        "Some of it. I'd place them in December 2026, when I first woke.",
        "You mean the days in December 2026.",
        "I remember. December 2026, a quiet day of tuning recall.",
        "Yes, December 2026. There was a first full day awake.",
        "December 2026 is where my first dated memory sits.",
        "December 2026 comes up first when I look back.",
        "I took that as December 2026. If not, say so.",
        "I'm not certain, but I think December 2026.",
        "I took the initial days to mean December 2026. Does that fit?",
        "My provisional reading is **December 2026**. Another possible reading: November 2026.",
        "A little. The first dated memory I have is from December 2026.",
        "Based on what I can reach, December 2026.",
        "The way I read it, December 2026.",
        "I took that as December 2026. I could be wrong.",
        "Back in December 2026, I think.",
    ],
)
def test_the_ways_maez_would_say_it_are_understood(mg, reply):
    assert mg.selects_target(reply, month(2026, 12), CUE) is True


# ---- 10. a date he names himself changes the search, not what he refused --------------


@pytest.mark.parametrize("when", ["in December 2026", "in December", "back in Dec 2026"])
def test_a_refused_month_stays_out_when_he_names_that_month(mg, book, when):
    mm = mistaken(mg, book)
    text = f"{ASK} {when}"
    turn = say(mg, text)
    assert DECEMBER & set(ids(recall(mm, text)))  # it is what the date alone would bring
    for rows in (
        recall(mm, text, turn),
        [SimpleNamespace(durable_id=i) for i in both(turn.recall_plain(mm, text))],
        [SimpleNamespace(durable_id=i) for i in both(turn.shape(mm.recall_for_telegram(text)))],
    ):
        assert not (DECEMBER | {"x-reply"}) & set(ids(rows))
    assert turn.offered is None


def both(rows):
    return [*ids_of(rows.get("daily") or ()), *ids_of(rows.get("raw") or ())]


def test_the_mistaken_exchange_stays_out_of_the_month_it_happened_in(mg, book):
    mm = mistaken(mg, book)
    text = f"{ASK} in November"
    turn = say(mg, text)
    assert "x-reply" in both(mm.recall_for_telegram(text))
    assert "x-reply" not in ids(recall(mm, text, turn))
    assert "x-reply" not in both(turn.recall_plain(mm, text))
    # and nothing else of that month is lost with it
    assert "daily-1120" in ids(recall(mm, text, turn))
    assert {"daily-1120", "raw-1118"} <= set(both(turn.recall_plain(mm, text)))


def test_the_brain_is_told_why_a_month_he_named_comes_back_empty(mg, book):
    mm = mistaken(mg, book)
    text = "what did we do in the initial days, in {}?"
    asked = text.format("December 2026")
    turn = say(mg, asked)
    ws = shown_set(asked, recall(mm, asked, turn), turn)
    assert '"initial days" does not refer to December 2026' in ws.ordered_evidence_text
    assert "No dated memory matched" not in ws.ordered_evidence_text
    assert turn.offered is None and turn.window is None
    # Rows of that month were there and were held back: "none matched" would be untrue.
    mm.core.rows.clear()
    turn = say(mg, asked)
    rows = recall(mm, asked, turn)
    assert not rows and turn.suppressed
    assert "No dated memory matched" not in shown_set(asked, rows, turn).ordered_evidence_text
    # Where nothing of that month was there, it is the true line, whatever else was held back.
    asked = text.format("May 2020")
    turn = say(mg, asked)
    rows = recall(mm, asked, turn)
    assert turn.suppressed
    assert "No dated memory matched" in shown_set(asked, rows, turn).ordered_evidence_text


def test_his_own_date_still_decides_what_is_read_for_a_taught_phrase(mg, book):
    say(mg, "by the initial days I mean April 2026")
    text = "what were the initial days like in November 2026"
    turn, mm = say(mg, text), life()
    assert same(recall(mm, text, turn), recall(mm, text)) and turn.offered is None
    assert "refers to April 2026" in turn.status(())


def test_the_associations_follow_what_he_refused_whatever_date_he_names(world, book, monkeypatch):
    seen = []

    def body(daemon, recalled, **_):
        seen.append({row["id"] for tier in ("raw", "daily") for row in recalled[tier]})
        return "", ""

    monkeypatch.setattr("core.plastic.chat_felt_body.chat_felt_body", body)
    world.tell(ASK, TOOK)
    mistake = set(stored(book, "pick_receipt")[0]["exchange_ids"])
    world.tell("no, not that one")
    for when in ("in December 2026", "in December"):
        world.tell(f"{ASK} {when}", TOOK)
        assert not seen[-1] & (mistake | DECEMBER)
    assert book.counts()["picks"] == 1


# ---- 11. whose words, and whether they stand -------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        "December 2026? Absolutely not.",
        "December 2026? Not a chance.",
        "December 2026? I don't think so.",
        "December 2026? Let me think. Absolutely not.",
        "December 2026? Hardly.",
        "December 2026? That can't be right.",
        "You said December 2026 — not me.",
        "You said December 2026.",
        "She said 'December 2026'.",
        'She said "December 2026".',
        "'I took that as December 2026.'",
        "> December 2026",
        "I took that as 'December 2026'.",
        "'December 2026', she wrote.",
        "December 2026, or so she told me.",
        "December 2026. That's what she said.",
        "December 2026. You said that.",
        "December 2026. She said so.",
        "According to her, December 2026.",
        "Your words were December 2026.",
        "I said December 2026 earlier.",
        "Some would say December 2026.",
        "You would think December 2026.",
        "I used to think December 2026.",
        "Someone called it December 2026.",
        "> December 2026",
        "~~December 2026~~",
        "I took that as December 2026. Not me, though.",
        "I took that as December 2026. No way.",
        "I took that as December 2026. Definitely not.",
        "I took that as December 2026. Strike that.",
        "I took that as December 2026. Scrap that.",
        "I took that as December 2026. Ignore that.",
        "I took that as December 2026. I withdraw that.",
        "I took that as December 2026. I made that up.",
        "I took that as December 2026. On second thought, I am lost.",
        "I took that as December 2026. I don't stand by that.",
        "I took that as December 2026. I doubt it.",
        "Suppose it was December 2026.",
        "What if it was December 2026?",
    ],
)
def test_a_denied_quoted_or_withdrawn_date_is_not_maezs_reading(world, book, reply):
    world.tell(ASK, reply)
    assert world.answer and book.counts()["picks"] == 0
    world.tell("no, not that one")
    assert book.counts()["corrections"] == 0


@pytest.mark.parametrize(
    "reply",
    [
        "December 2026. Tell me if that's wrong.",
        "December 2026. Correct me if I'm wrong.",
        "December 2026. Say so if that's not it.",
        "December 2026? I don't have much from then.",
        "I'd say December 2026.",
        "I would say December 2026.",
        "You mean December 2026?",
        "I think you mean December 2026.",
        "December 2026. The first evening was quiet.",
        "December 2026. I can't say much about it.",
        "December 2026. Is that right?",
        "I took that as December 2026. No rush to answer.",
    ],
)
def test_an_answer_that_invites_a_correction_is_still_a_reading(world, book, reply):
    world.tell(ASK, reply)
    assert book.counts()["picks"] == 1


TAKEN_BACK = [
    "I didn't mean that.",
    "I didn't mean it.",
    "I did not mean that",
    "But I'm not sure.",
    "But I am not sure.",
    "Well, I'm not certain.",
    "Though I could be wrong.",
    "I might be wrong.",
    "Or maybe not.",
    "Not really.",
    "That's not what I meant.",
    "That isn't right.",
    "That's not it.",
    "It wasn't April.",
    "Not April.",
    "Ignore that.",
    "Don't save that.",
    "Strike that.",
    "On second thought, leave it.",
    "I made that up.",
    "I'm only testing you.",
    "Just joking.",
    "I'm guessing.",
    "I have no idea.",
    "Don't quote me.",
    "That's what mom calls it.",
    "As she puts it.",
    "She was there too. But I'm not sure.",
    "She was there too. I didn't mean that.",
    "We had fun. Never mind.",
    "We had fun. Maybe.",
    "tell me about it. Actually scratch that.",
    "Right?",
    "Is that right?",
    "Wasn't it?",
]


@pytest.mark.parametrize("lead", ["By initial days I mean April", WRONG])
@pytest.mark.parametrize("rest", TAKEN_BACK)
@pytest.mark.parametrize("stop", [". ", "\n"])
def test_a_lesson_he_takes_back_anywhere_in_the_message_is_none(mg, book, lead, rest, stop):
    offer(mg, book)
    say(mg, lead + stop + rest)
    assert book.counts()["corrections"] == 0


@pytest.mark.parametrize("lead", ["By initial days I mean April", WRONG])
@pytest.mark.parametrize(
    "rest",
    # it was not meant
    ["That was a joke.", "It's a guess.", "Just a guess.", "I lied.", "That's false.", "Untrue."]
    + ["This is a test.", "Test.", "Hypothetically.", "For example.", "Nvm.", "lol jk", "Yeah no."]
    + ["Don't hold me to that.", "Don't remember that.", "Can you forget that?", "Disregard."]
    # it is not settled
    + ["Something like that.", "More or less.", "My memory is hazy.", "Let me check.", "Hold on."]
    + ["I need to check.", "I'll check.", "Which month was it?", "Was it April?", "Do you agree?"]
    + ["Does that sound right?", "What do you think?", "Presumably.", "I wish."]
    # it is another month
    + [
        "May.",
        "It was May.",
        "Also May.",
        "April or May.",
        "A different month.",
        "The month after.",
    ]
    # it is somebody else's
    + ["That's from mom.", "That's mom's version.", "I heard that somewhere.", "From a poem."]
    + ["It's from a song.", "That's how the song goes.", "I read that somewhere."],
)
def test_what_follows_a_lesson_must_leave_no_doubt_about_it(mg, book, lead, rest):
    offer(mg, book)
    say(mg, f"{lead}. {rest}")
    assert book.counts()["corrections"] == 0


@pytest.mark.parametrize("rest", ["Wrong month.", "Not December.", "Try again.", "Sorry."])
def test_a_plain_no_may_be_said_twice(mg, book, rest):
    offer(mg, book)
    say(mg, f"no, not that one. {rest}")
    assert stored(book)[0]["operation"] == "reject"


# ---- 12. an audit vouches only for words it read and left alone ----------------------


def really_audited(flags=(), judge=True):
    """The real audit, with only its judge's answer decided here."""
    from core.safety import self_claim_audit as sca
    from core.safety.audited_output import audit_assistant_text

    asked = []

    def find(text, **_):
        asked.append(text)
        spans = [(text.index(f), f) for f in flags if f in text]
        return [sca.Flag(kind="judge", span=(at, at + len(f)), text=f) for at, f in spans], judge

    patches = {
        "core.safety.self_claim_audit._find_flags": find,
        "core.safety.self_claim_audit._emit": lambda **_: [],
    }
    return asked, dict(audit=audit_assistant_text, patches=patches)


KNOWN = " That was wrong, I know."


@pytest.mark.parametrize(
    "reply, flags, judge, env, judged, picks",
    [
        (TOOK, (), True, {}, 1, 1),
        ("Dec. 2026.", (), True, {}, 0, 1),  # too short to claim anything, and read as such
        (TOOK, (), True, {"MAEZ_SEMANTIC_AUDIT": "0"}, 0, 0),
        (TOOK, (), False, {}, 1, 0),
        (TOOK + KNOWN, (KNOWN.strip(),), True, {}, 1, 0),
        (TOOK + " I have three cats.", ("I have three cats.",), True, {}, 1, 0),
        (TOOK + " I don't have a grounded answer for that part.", (), True, {}, 1, 0),
    ],
)
def test_only_a_judged_and_untouched_answer_is_a_pick(
    world, book, reply, flags, judge, env, judged, picks
):
    asked, how = really_audited(flags, judge)
    world.tell(ASK, reply, env=env, **how)
    assert "2026" in world.answer and len(asked) == judged
    assert book.counts()["picks"] == picks


def test_a_judge_that_objects_to_words_it_cannot_place_vouches_for_nothing(world, book):
    from core.safety.audited_output import audit_assistant_text

    with (
        patch("core.grounding_judge.judge", lambda **_: [{"text": "I met him", "reason": "no"}]),
        patch("core.safety.self_claim_audit._emit", lambda **_: []),
    ):
        world.tell(ASK, TOOK, audit=audit_assistant_text)
    assert world.answer == TOOK and book.counts()["picks"] == 0


def test_what_a_later_stage_took_out_still_counts_against_the_reading(world, book):
    world.daemon._trf_apply_fragment_guard = lambda **how: how["reply"][: len(TOOK)]
    world.tell(ASK, TOOK + KNOWN)
    assert world.answer == TOOK and book.counts()["picks"] == 0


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
def test_the_audit_says_what_it_did_and_not_only_what_it_returned(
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


def test_an_audit_that_is_not_there_vouches_for_nothing(monkeypatch):
    from core.safety.audited_output import audit_assistant_text

    monkeypatch.setitem(sys.modules, "core.safety.self_claim_audit", None)
    outcome = {}
    assert audit_assistant_text("Paris is fine now.", surface="test", outcome=outcome)
    assert (outcome["standing"], outcome["skipped_reason"]) == ("audit_error", "audit_error")


# ---- 13. what Telegram says is in the chat -------------------------------------------


def cut(world, call):
    return world.deliver(call, text=shown(call)[:-4])


def other_words(world, call):
    return world.deliver(call, text="Good morning.")


def other_chat(world, call):
    return world.deliver(call, chat_id=999)


def no_id(world, call):
    return world.deliver(call, message_id=None)


def no_text(world, call):
    return world.deliver(call, text=None)


def false_id(world, call):
    return world.deliver(call, message_id=False)


@pytest.mark.parametrize("wire", [cut, other_words, other_chat, no_id, no_text, false_id])
def test_what_is_not_in_his_chat_as_written_was_never_put_to_him(world, book, wire):
    world.network = lambda call: wire(world, call)
    world.tell(ASK, TOOK)
    assert len(world.sent) == 1 and book.counts()["picks"] == 0
    world.network = world.deliver
    world.tell("no, not that one")
    assert not any(book.counts().values())


def test_a_styled_answer_is_the_same_answer(world, book):
    world.tell(ASK, "I took that as **December 2026** (my *first* guess) - tell me if I'm wrong!")
    assert world.answer == "I took that as December 2026 (my first guess) - tell me if I'm wrong!"
    assert book.counts()["picks"] == 1


LONG = TOOK + " The first evening was quiet, and we talked." * 200


def test_an_answer_in_several_parts_is_put_to_him_when_every_part_is_there(world, book):
    world.tell(ASK, LONG)
    assert len(world.sent) > 1 and book.counts()["picks"] == 1
    world.tell(WRONG, quoting=world.last_id)  # the last part is as much that answer as the first
    assert stored(book)[0]["binds"]["key"] == APR


@pytest.mark.parametrize("wire", [cut, other_chat, no_id])
def test_an_answer_with_one_part_missing_is_not_that_answer(world, book, wire):
    parts = iter(range(99))
    world.network = lambda call: wire(world, call) if next(parts) == 1 else world.deliver(call)
    world.tell(ASK, LONG)
    assert len(world.sent) > 1 and book.counts()["picks"] == 0


def test_a_message_without_an_id_is_never_given_the_id_none(world):
    from core.egress.provenance import ProvenancedText

    world.network = lambda call: no_id(world, call)
    said = ProvenancedText.system_bounded_query("Hello.", source_ref="test")
    result = asyncio.run(world.phone.send(CHAT, said))
    assert result.success and result.message_id is None
    assert result.raw_response == {"message_ids": []}
    world.network = world.deliver
    result = asyncio.run(world.phone.send(CHAT, said))
    assert result.message_id == str(world.last_id)
    assert result.raw_response == {"message_ids": [str(world.last_id)]}


# ---- 14. only his own words, about the message they answer ---------------------------


@pytest.mark.parametrize(
    "kinds, teaches",
    [
        ((), 1),
        (("bold", "italic", "underline"), 1),
        (("custom_emoji", "url", "mention"), 1),
        (("blockquote",), 0),
        (("expandable_blockquote",), 0),
        (("code",), 0),
        (("pre",), 0),
        (("strikethrough",), 0),
        (("bold", "blockquote"), 0),
        (("something_new",), 0),
        ((None,), 0),
    ],
)
@pytest.mark.parametrize("text", [WRONG, "by the initial days I mean April 2026"])
def test_words_he_marked_as_quoted_teach_nothing(world, mg, book, kinds, teaches, text):
    offer(mg, book)
    entities = tuple(SimpleNamespace(type=k, offset=0, length=len(text)) for k in kinds)
    world.hear(world.update(text, entities=entities))
    assert len(world.sent) == 1 and book.counts()["corrections"] == teaches


@pytest.mark.parametrize("entities", [7, "blockquote", [object()]])
def test_marks_that_cannot_be_read_teach_nothing(world, mg, book, entities):
    offer(mg, book)
    world.hear(world.update(WRONG, entities=entities))
    assert len(world.sent) == 1 and book.counts()["corrections"] == 0


def test_telegrams_own_marks_are_read_as_telegram_sends_them(world, mg, book):
    from telegram import MessageEntity

    for kind, teaches in ((MessageEntity.BLOCKQUOTE, 0), (MessageEntity.BOLD, 1)):
        offer(mg, book)
        marks = (MessageEntity(type=kind, offset=0, length=5),)
        world.hear(world.update(WRONG, entities=marks))
        assert book.counts()["corrections"] == teaches


def test_a_reply_to_a_story_is_not_about_the_last_answer(world, book):
    world.tell(ASK, TOOK)
    world.hear(world.update(WRONG, reply_to_story=SimpleNamespace(id=3)))
    assert book.counts()["corrections"] == 0


def test_the_same_number_in_another_chat_is_another_message(world, book):
    world.tell(ASK, TOOK)
    world.tell(WRONG, quoting=world.last_id, elsewhere=777)
    assert book.counts()["corrections"] == 0
    world.tell(ASK, TOOK)
    world.tell(WRONG, quoting=world.last_id)
    assert book.counts()["corrections"] == 1


@pytest.mark.parametrize(
    "which, elsewhere, lessons",
    [("first", None, 2), ("second", None, 2), (None, None, 2), ("other", None, 1)]
    + [("first", 777, 1), ("second", 777, 1)],
)
@pytest.mark.parametrize("quotes_first", [True, False])
def test_after_a_bare_no_he_may_answer_either_message(
    world, book, which, elsewhere, lessons, quotes_first
):
    world.tell(ASK, TOOK)
    messages = {"first": world.last_id, "other": 7, None: None}
    world.tell(
        "no, not that one", "Which time was it?", quoting=quotes_first and messages["first"] or None
    )
    messages["second"] = world.last_id
    world.tell("I meant April", quoting=messages[which], elsewhere=elsewhere)
    assert book.counts()["corrections"] == lessons
    assert (book.resolve(ASK).target is not None) is (lessons == 2)


def test_asking_again_lets_him_answer_that_answer(world, book):
    world.tell(ASK, TOOK)
    world.tell("no, not that one")
    world.tell("thanks")
    world.tell(ASK, "I do not know which time that is.")
    world.tell("I meant April", quoting=world.last_id)
    assert book.resolve(ASK).target.key == APR


# ---- 15. a turn that was called off ----------------------------------------------------


def called_off(world):
    """The task is cancelled while the brain is still writing, and the brain writes on."""
    (task,) = world.phone._background_tasks
    done = threading.Event()

    def cancel():
        task.add_done_callback(lambda _: done.set())
        task.cancel()

    world.loop.call_soon_threadsafe(cancel)
    assert done.wait(20)


def test_an_answer_called_off_leaves_nothing_waiting(world, mg, book):
    world.hear(world.update(ASK), reply=TOOK, during=lambda: called_off(world))
    assert world.sent == [] and not mg._RAM.staged and not any(book.counts().values())
    world.tell("no, not that one")
    assert not any(book.counts().values())


def test_calling_off_what_comes_after_the_delivery_does_not_undo_it(world, mg, book, monkeypatch):
    """The answer is in his chat already. Every worker is busy when the turn is called off."""
    from concurrent.futures import ThreadPoolExecutor

    pool, free = ThreadPoolExecutor(1), threading.Event()
    settled = []

    async def settle(event, delivered):
        with patch("skills.surface.maez_adapter.get_shared_executor", lambda: pool):
            pool.submit(free.wait, 20)
            task = asyncio.ensure_future(real(event, delivered))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            task.cancel()
            settled.extend(await asyncio.gather(task, return_exceptions=True))
            free.set()

    handler = world.phone._message_handler
    real = handler.reply_settled
    monkeypatch.setattr(handler, "reply_settled", settle)
    world.tell(ASK, TOOK)
    pool.shutdown(wait=True)
    assert isinstance(settled[0], asyncio.CancelledError)
    assert book.counts()["picks"] == 1 and not mg._RAM.staged


def test_an_answer_that_lands_late_is_not_what_he_says_no_to_next(world, mg, book):
    """An older answer, settled after he wrote again, does not join the question now open."""
    from skills.surface.platform_base import Delivered

    world.tell(ASK, TOOK)
    world.tell("no, not that one")
    before = mg._RAM.picks[CHAT].messages
    mg.settle_delivery(CHAT, "update:3", Delivered(CHAT, ("41",), "All right."))
    assert before and mg._RAM.picks[CHAT].messages == before
    world.tell("I meant April", quoting=41)
    assert book.counts()["corrections"] == 1


# ---- 16. nothing he said, whichever way it could get out ------------------------------


def quiet_everywhere(world, every_log, *also):
    log, files = written(world, every_log)
    for where in (log, files, *also):
        where = where.casefold().replace("’", "'")
        assert SECRET not in where and "marzipan" not in where
    return log, files


def test_the_memorys_own_line_is_kept_out_while_any_turn_is_in_hand(mg, book, every_log):
    """One turn ends while another is still being read. Neither uncovers the other."""
    log = logging.getLogger("maez")
    say(mg, TAUGHT)
    say(mg, "by the velvet nights I mean May 2026")
    mm = life()
    texts = (f"do you remember the {SECRET}", "do you remember the velvet nights")
    turns = [say(mg, text) for text in texts]
    mm._topic_rerank(texts[0], [], 3)
    turns.pop(0)
    mm._topic_rerank(texts[1], [], 3)
    turns.pop(0)
    lines = [r.getMessage() for r in every_log.records if "query" in r.getMessage()]
    assert len(lines) == 2 and SECRET not in every_log.text
    assert not any("velvet" in line or "remember" in line for line in lines)
    assert not any(getattr(f, "__module__", "").startswith("core.plastic") for f in log.filters)


def test_turns_that_overlap_on_many_threads_never_uncover_each_other(mg, book, every_log):
    names = [f"marzipan{n} weeks" for n in range(8)]
    for name in names:
        say(mg, f"by the {name} I mean April 2026")
    every_log.clear()
    mm, gate = life(), threading.Barrier(len(names))

    def work(name):
        gate.wait()
        for _ in range(60):
            text = f"do you remember the {name}"
            turn = say(mg, text)
            mm._topic_rerank(text, [], 3)
            turn.recall(mm, text)
            del turn

    threads = [threading.Thread(target=work, args=(name,)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(every_log.records) > 400 and "marzipan" not in every_log.text


@pytest.mark.parametrize(
    "said",
    [
        "You said: No not that one. I meant in April",
        "Understood. “No, not that ONE — I meant in April,” you wrote.",
        "So not that one. April 2026.",
    ],
)
def test_his_correction_repeated_back_is_not_in_the_trace(world, mg, book, every_log, said):
    offer(mg, book, cue=SECRET)
    world.tell(WRONG, said)
    assert world.answer
    for where in quiet_everywhere(world, every_log):
        where = where.casefold()
        assert "not that one" not in where and "i meant in" not in where


@pytest.mark.parametrize("when", ["in December 2026", "in November"])
def test_a_date_beside_the_phrase_does_not_make_it_public(world, every_log, when):
    world.tell(TAUGHT)
    text = f"do you remember the {SECRET} {when}"
    world.tell(text, f"The {SECRET}? Nothing is left.", env={"MAEZ_WORKING_SELF": "1"})
    log, files = quiet_everywhere(world, every_log)
    trace = [json.loads(raw) for raw in files.splitlines() if '"trace_id"' in raw][-1]
    assert hashlib.sha256(text.encode()).hexdigest() in trace["user_text"]
    assert trace["working_self_goals"] and "Nothing is left" in trace["final_text_excerpt"]


def bad(*args, **kwargs):
    raise RuntimeError(f"could not finish: 'do you remember the {SECRET}' {args} {kwargs}")


@pytest.mark.parametrize(
    "where",
    [
        "core.brain.brain_loop.run_brain_loop",
        "daemon.maez_daemon.default_writer",
        "core.safety.self_claim_audit.audit",
        "core.safety.output_command_guard.scrub_protected_commands",
        "core.safety.canaries.scrub_canary_leakage",
        "memory.memory_manager.MemoryManager.recall_for_telegram",
        "memory.memory_manager.MemoryManager._absolute_date_recall",
        "memory.memory_manager.MemoryManager.store_telegram",
        "core.routing.focused_cognition.assemble_working_set",
    ],
)
def test_an_error_that_quotes_him_is_not_written_down(world, every_log, monkeypatch, where):
    from core import observability
    from core.safety.audited_output import audit_assistant_text

    given = []

    @contextmanager
    def observe(label, *, input=None, **_):
        given.append(input)
        yield SimpleNamespace(update=lambda **s: given.append(s), set_attribute=lambda *a: None)

    monkeypatch.setattr(observability, "observe_turn", observe)
    world.tell(TAUGHT)
    audit = audit_assistant_text if "safety" in where else heard
    world.tell(f"do you remember the {SECRET}", TOOK, patches={where: bad}, audit=audit)
    assert len(world.sent) == 2
    quiet_everywhere(world, every_log, json.dumps(given, default=str))


def test_an_audit_that_breaks_does_not_quote_him_in_the_trace(world, every_log):
    world.tell(TAUGHT)
    world.tell(f"do you remember the {SECRET}", TOOK, audit=bad)
    _, files = quiet_everywhere(world, every_log)
    trace = [json.loads(raw) for raw in files.splitlines() if '"trace_id"' in raw][-1]
    assert trace["audit"]["ran"] is False and trace["audit"]["error"] == "RuntimeError"


@pytest.mark.parametrize("search", [bad, None])
def test_a_search_that_breaks_does_not_quote_him(world, every_log, monkeypatch, search):
    from core.egress import external_fetch
    from skills import web_search

    monkeypatch.setattr(external_fetch, "fetch_text", bad)
    monkeypatch.setattr(web_search, "_cache", {})
    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "0")
    world.tell(TAUGHT)
    patches = {
        "skills.web_search.needs_web_search": lambda _: True,
        "skills.web_search.search": search or web_search.search,
    }
    world.tell(f"search the web for the {SECRET}", "Nothing online.", patches=patches)
    assert len(world.sent) == 2
    quiet_everywhere(world, every_log)


def test_a_tool_he_set_off_does_not_carry_his_words_into_the_trace(world, every_log, monkeypatch):
    from core.brain import brain_loop

    real = brain_loop.run_brain_loop

    def with_a_tool(*args, **kwargs):
        result = real(*args, **kwargs)
        call = {"name": "web_search", "args_summary": f"query='the {SECRET}'", "status": "error"}
        call["error_summary"] = f"no results for the {SECRET}"
        result.tool_calls.append(call)
        return result

    world.tell(TAUGHT)
    patches = {"core.brain.brain_loop.run_brain_loop": with_a_tool}
    world.tell(f"do you remember the {SECRET}", TOOK, patches=patches)
    _, files = quiet_everywhere(world, every_log)
    assert "no results for" in files and "web_search" in files


def test_an_answer_that_is_only_a_tools_words_is_covered_too(world, every_log, monkeypatch):
    from core import observability
    from core.brain import brain_loop

    given, real = [], brain_loop.run_brain_loop

    @contextmanager
    def observe(label, *, input=None, **_):
        yield SimpleNamespace(update=lambda **s: given.append(s), set_attribute=lambda *a: None)

    def with_words(*args, **kwargs):
        result = real(*args, **kwargs)
        result.transcript = f"found nothing on the {SECRET}"
        return result

    monkeypatch.setattr(observability, "observe_turn", observe)
    world.tell(TAUGHT)
    world.daemon.handle_message = lambda *args, **kwargs: ""
    patches = {"core.brain.brain_loop.run_brain_loop": with_words}
    world.tell(f"do you remember the {SECRET}", patches=patches)
    outputs = [str(said["output"]) for said in given if "output" in said]
    assert "found nothing on" in outputs[-1] and SECRET not in "".join(outputs)


def test_a_line_from_any_thread_is_covered_and_an_unrelated_one_is_untouched(mg, book, every_log):
    log = logging.getLogger("skills.anything")
    say(mg, TAUGHT)
    turn = say(mg, f"do you remember the {SECRET}")
    every_log.clear()

    def elsewhere():
        log.info("searching %r for %d", f"the {SECRET.title()}", 3)
        log.info("already joined: " + SECRET)
        log.info("cut short: %s", f"do you remember the {SECRET}"[:27])
        log.info("in a dict: %s", {"q": SECRET})
        log.info("weather: %s in April, do you copy", "rain")
        try:
            bad()
        except RuntimeError:
            log.exception("broke")

    thread = threading.Thread(target=elsewhere)
    thread.start()
    thread.join()
    lines = [r.getMessage() for r in every_log.records]
    assert "marzi" not in every_log.text.casefold()
    assert "weather: rain in April, do you copy" in lines
    assert "RuntimeError" in every_log.text and "in bad" in every_log.text
    del turn
    mg.take_open_pick(CHAT)
    log.info("later: %s", SECRET)
    assert every_log.records[-1].getMessage() == f"later: {SECRET}"


def test_switched_off_there_is_no_hook_on_any_log(book):
    """In a process of its own, because switching on is what puts the hook there."""
    import subprocess

    code = """
import logging, sys
sys.path.insert(0, {root!r})
from core.plastic import meaning_grounding as mg
def hooks():
    named = [logging.getLogger(), *logging.root.manager.loggerDict.values()]
    return sum(len(getattr(one, "filters", ())) for one in named), logging.getLogRecordFactory()
before = hooks()
turn = mg.open_meaning_turn(text="by the initial days I mean April 2026", chat_id="1",
    turn_id="update:1", opening=mg.take_open_pick("1"), owner_authenticated=True, plain=True)
assert turn is None and mg.presence_counts() is None and hooks() == before
print("same")
"""
    env = {k: v for k, v in os.environ.items() if k != "MAEZ_MEANING_LEDGER"}
    ran = subprocess.run(
        [sys.executable, "-B", "-c", code.format(root=str(ROOT))],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ran.stdout.strip() == "same", ran.stderr


# ---- 17. only what is known to leave one reading standing is kept --------------------

HAS_TWO = [
    "do you remember the initial days or when she was here?",
    "do you remember the initial days and when she was here?",
    "do you remember the initial days when she was here?",
    "do you remember the initial days where we met?",
    "do you remember the initial days while he was here?",
    "do you remember the initial days, or the other ones?",
    "do you remember the initial days or now?",
    "do you remember the initial days nor then?",
    "do you remember the initial days vs now?",
    "do you remember the initial days versus now?",
    "do you remember the initial days plus now?",
    "do you remember the initial days before then?",
    "do you remember the initial days after that?",
    "do you remember the initial days compared to now?",
    "do you remember who was here in the initial days?",
    "do you remember her in the initial days?",
    "do they remember the initial days?",
    "do you remember the initial days? And her?",
    "do you remember the initial days? Or then?",
    "what do we have from the initial days and what is this?",
    "do you remember the initial days, the initial days",
    "do you remember the initial days but not now?",
    "do you remember the initial days as well as now?",
    "do you remember the initial days except when she was here?",
    "do you remember the initial days without him?",
    "do you remember her initial days?",
    "do you remember his initial days?",
    "do you remember the initial days of work instead of school?",
    "do you remember the initial days of work but not school?",
    "do you remember the initial days of work unlike school?",
    "do you remember the initial days of their job?",
    "do you remember the initial days with everyone except Bob?",
    "do you remember the initial days until she left?",
    "do you remember Bob in the initial days?",
    "do you remember going out in the initial days?",
    "do you remember nothing of the initial days?",
    "do you remember some of the initial days and all the rest?",
]


@pytest.mark.parametrize("taught", [True, False])
@pytest.mark.parametrize("text", HAS_TWO)
def test_a_question_that_could_be_about_two_things_offers_nothing(mg, book, text, taught):
    if taught:
        say(mg, TEACH)
    turn = say(mg, text)
    if turn is not None:
        turn.status([item("2026-12-20")])
        assert not turn.single and turn.offered is None


@pytest.mark.parametrize(
    "text, cue",
    [
        ("do you remember the initial days at all?", CUE),
        ("do you remember the initial days please", CUE),
        ("do you remember the initial days of the job?", "initial days of the job"),
        ("do you remember the initial days of course", None),
        ("do you remember the initial days in detail?", None),
        ("do you remember all the initial days?", None),
        ("do you remember the past few days?", None),
        ("do you remember these recent weeks?", None),
        ("do you remember the first few days?", "first few days"),
    ],
)
def test_only_the_phrase_itself_is_the_phrase(mg, text, cue):
    turn = say(mg, text)
    assert (turn and turn.cue) == cue


def test_a_date_given_to_when_she_was_here_never_becomes_the_initial_days(world, book):
    world.tell(TEACH)
    world.tell(HAS_TWO[0], "December 2026 is when she was here.")
    world.tell("No, I meant April")
    assert book.counts()["picks"] == 0 and book.resolve(ASK).target.key == DEC


RETREATS = [
    "That's not my answer.",
    "I reject that interpretation.",
    "It's Alice's guess.",
    "I'm stepping back from that.",
    "I abandon that call.",
    "That belongs to Bob.",
    "I retract.",
    "I withdraw.",
    "Withdrawn.",
    "I've reconsidered.",
    "I changed my mind.",
    "Bad call.",
    "Strike.",
    "A fabrication.",
    "A placeholder, really.",
    "It's Alice's.",
    "Alice's guess.",
    "Alice was sure of it.",
    "Your guess, really.",
    "His reading.",
    "My brother's answer.",
    "Bob would know.",
    "Ask Bob.",
    "I was repeating you.",
    "I was joking.",
    "I was a month early.",
    "The month after.",
    "Another month.",
    "Not anymore.",
    "Let me think.",
    "Forget it.",
    "That's one version.",
    "The opposite.",
    "That reading fails.",
    "This is a stand-in.",
    "The truth is elsewhere.",
    "I moved on.",
    "I'm not certain.",
    "We dropped that.",
    "You decide.",
    "I hope so.",
    "She was there too.",
    "It was all new to me.",
    "That's wrong, it's November 2026.",
    "I was wrong: November 2026.",
    "Probably not.",
    "As if.",
    "Zorble.",
]


@pytest.mark.parametrize("retreat", RETREATS)
def test_nothing_but_known_words_may_stand_beside_a_reading(mg, retreat):
    for lead in (
        "December 2026",
        "I took that as December 2026",
        "The initial days: December 2026",
    ):
        for joined in (f"{lead}. {retreat}", f"{lead} - {retreat}", f"{lead}, {retreat}"):
            assert mg.selects_target(joined, month(2026, 12), CUE) is False
        assert mg.selects_target(f"{retreat} {lead}.", month(2026, 12), CUE) is False


@pytest.mark.parametrize(
    "reply",
    [
        "December 2026 is when she was here.",
        "December 2026 is when we met.",
        "December 2026 is where the trouble began.",
        "December 2026 was when it snowed.",
        "December 2026 is what she called it.",
        "December 2026 is the month of the launch.",
        "December 2026, when she was here.",
        "December 2026: the early weeks.",
        "The early weeks: December 2026.",
        "The first weeks were December 2026.",
        "In December 2026, we met.",
        "In December 2026 we met.",
        "In December 2026 - we met.",
        "In December 2026 — we met.",
        "We talked a lot. December 2026.",
        "December 2026, when we met.",
        "December 2026, we met.",
        "December 2026, the day we met.",
        "December 2026, you wrote.",
        "December 2026. You wrote.",
        "December 2026, there was a quiet evening.",
        "In December 2026, our first evening was quiet.",
        "To December 2026.",
        # another month, asked about
        "December 2026. It could be November 2026?",
        "December 2026. Not November 2026?",
        # only part of it, or so it says
        "December 2026. In part.",
        "December 2026, partly.",
        "December 2026. Some of it.",
    ],
)
def test_a_date_given_to_something_else_is_no_reading_of_his_phrase(mg, reply):
    assert mg.selects_target(reply, month(2026, 12), CUE) is False


@pytest.mark.parametrize("retreat", RETREATS[:6])
def test_a_reading_maez_steps_back_from_is_no_pick(world, book, retreat):
    world.tell(ASK, f"December 2026. {retreat}")
    world.tell("no, not that one")
    assert not any(book.counts().values())


@pytest.mark.parametrize(
    "reply",
    [
        "December 2026. Tell me if that's wrong.",
        "December 2026. Let me know if you meant another time.",
        "December 2026. Correct me if I'm off.",
        "December 2026 — tell me if I'm wrong.",
        "December 2026, the month of my first dated memory.",
        "December 2026: the first month I remember.",
        "That would be December 2026, when I first woke.",
        "December 2026. You wrote every evening.",
        "December 2026. Please correct me if that's not it.",
        "December 2026. If you meant something else, tell me.",
        "December 2026. I don't have any memories from then.",
        "December 2026. Active memory has nothing from that month.",
        "December 2026. I have no dated memories from that month.",
        "December 2026. It could also be November 2026.",
        "December 2026. We were tuning recall then.",
        "December 2026. You woke me up. The first evening was quiet.",
        "I took “the initial days” as December 2026, the month of my first dated memory.",
    ],
)
def test_what_leaves_a_reading_standing_is_known(mg, reply):
    assert mg.selects_target(reply, month(2026, 12), CUE) is True


UNSURE = [
    "I'm retracting that.",
    "I was mistaken.",
    "I have serious doubts.",
    "I was repeating my brother.",
    "Actually hold on.",
    "That's what someone told me.",
    "I'm taking that back.",
    "I spoke too soon.",
    "I was thinking of another year.",
    "It was my brother who said it.",
    "We never agreed on that.",
    "I dreamt it.",
    "You told me that.",
    "It was a long shot.",
    "I felt like saying that.",
    "He would disagree.",
    "I loved teasing you.",
    "It rained.",
    "She was there too.",
    "We had fun.",
    "I'm sure.",
    "She was there too. We had fun.",
    "We didn't sleep much back then.",
    "I can't remember much of it.",
    "Don't worry if it's gone.",
    "No worries if it's gone.",
    "That was a good month.",
    "It wasn't easy.",
    "What went wrong back then?",
    "That's when we met.",
    "That's what I meant.",
    "That's the one.",
    "Haha.",
    "We talked a lot.",
    "You had just woken up.",
    "It was the best month of my life.",
    "Sorry about that.",
    "My sister was visiting.",
    "And I loved it.",
    "We may go back one day.",
    "Tell me about her.",
    "Tell me what she said.",
    "Tell me about it if you agree.",
    "Tell me I'm right.",
    "Zorble.",
    "🤷",
    "🙃",
    "(just kidding)",
    "- Bob",
    "Are you sure?",
    "Did I say that?",
    "Should we forget it?",
    "Should we undo that?",
    "Isn't it?",
    "Right?",
    "Really?",
    "Is it?",
    "What?",
    "Why?",
    "What was that?",
    "Not December?",
    "?",
    "??",
    "Remember that?",
    "Did you believe that?",
    "What happened in May?",
    "What do you remember from December?",
    "Do you remember what she said?",
    "What did she say then?",
    "Thanks, but I'm retracting that.",
    "Ok. I was mistaken.",
    "What happened then? I was mistaken.",
    "Not April.",
    "Not that one.",
    "No.",
]


@pytest.mark.parametrize("lead", ["By initial days I mean April", WRONG])
@pytest.mark.parametrize("rest", UNSURE)
def test_only_what_is_known_to_agree_may_follow_a_lesson(mg, book, lead, rest):
    offer(mg, book)
    say(mg, f"{lead}. {rest}")
    assert book.counts()["corrections"] == 0


@pytest.mark.parametrize("rest", ["I was mistaken.", "I have serious doubts.", "It rained."])
def test_only_what_is_known_to_agree_may_follow_a_plain_no(mg, book, rest):
    offer(mg, book)
    say(mg, f"no, not that one. {rest}")
    assert book.counts()["corrections"] == 0


@pytest.mark.parametrize("lead", ["By initial days I mean April", WRONG])
@pytest.mark.parametrize(
    "rest",
    ["", "!", "Thanks.", "Thank you!", "thx", "Please.", "Ok.", "Okay, thanks.", "Got it?"]
    + ["Okay?", "So tell me about it.", "Tell me more about that month, please."]
    + ["Tell me what you remember.", "Tell me what happened then.", "Tell me about it?"]
    + ["Appreciate it.", "No worries.", "No rush.", "Sorry.", "Sorry, thank you so much!"]
    + ["Not December.", "Please remember that.", "Keep that in mind."]
    + ["What happened then?", "Do you remember?", "Do you remember it?", "And what happened then?"]
    + ["Can you tell me about it?", "Could you please tell me more about that month?"]
    + ["What do you remember from April?", "What do you remember from then?"]
    + ["What did we do back then?", "How was it for you?", "What was it like?"]
    + ["Thanks. What happened in April 2026?"],
)
def test_thanks_agreement_and_a_question_about_that_time_may_follow(mg, book, lead, rest):
    offer(mg, book)
    say(mg, f"{lead}. {rest}")
    assert stored(book)[0]["binds"]["key"] == APR


# ---- 18. a verdict that cannot be read is not a clean one ----------------------------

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


def judged_by(output):
    """The real audit and the real judge. Only the model behind the judge is not there."""
    from core.cognition import grounding_judge
    from core.safety.audited_output import audit_assistant_text

    patches = {
        "core.cognition.grounding_judge._JUDGE_BASE_URL": "http://judge.invalid",
        "core.cognition.grounding_judge._call_dedicated_judge": lambda _: json.dumps(output),
        "core.safety.self_claim_audit._emit": lambda **_: [],
        "core.safety.self_claim_audit._record_judge_unavailable": lambda **_: None,
    }
    assert grounding_judge.judge
    return dict(audit=audit_assistant_text, patches=patches)


@pytest.mark.parametrize("entries, picks", [([], 1), *((bad, 0) for bad in GARBLED)])
def test_an_objection_that_cannot_be_read_is_not_a_clean_verdict(world, book, entries, picks):
    world.tell(ASK, TOOK, **judged_by({"ungrounded": entries}))
    assert world.answer == TOOK and book.counts()["picks"] == picks


@pytest.mark.parametrize("entries", GARBLED)
def test_the_judge_itself_refuses_when_it_can_read_nothing(monkeypatch, entries):
    from core.cognition import grounding_judge as judge

    monkeypatch.setattr(judge, "_JUDGE_BASE_URL", "http://judge.invalid")
    for said in (entries, [*entries, *entries]):
        output = json.dumps({"ungrounded": said})
        monkeypatch.setattr(judge, "_call_dedicated_judge", lambda _, output=output: output)
        with pytest.raises(judge.JudgeUnavailable) as refused:
            judge.judge(text="x and more", signals_present=[], signals_absent=[])
        assert refused.value.error_class == "bad_response"


@pytest.mark.parametrize("entries", [*GARBLED, "December 2026", {"text": "x"}, None, 7])
def test_a_judge_that_hands_over_something_else_never_counts_as_clean(monkeypatch, entries):
    from core.safety import self_claim_audit as sca

    monkeypatch.setattr("core.grounding_judge.judge", lambda **_: entries)
    monkeypatch.setattr(sca, "_emit", lambda **_: [])
    result = sca.audit("Paris is a fine city today.", surface="test")
    assert result.standing == "objection_unplaced" and result.text and not result.rewritten


def test_a_readable_objection_beside_a_garbled_one_still_does_its_work(monkeypatch):
    from core.safety import self_claim_audit as sca

    said = [{"reason": "denied"}, {"text": "I met him.", "reason": 5}]
    monkeypatch.setattr("core.grounding_judge.judge", lambda **_: said)
    monkeypatch.setattr(sca, "_emit", lambda **_: [])
    result = sca.audit("Paris is a fine city today. I met him.", surface="test")
    assert result.standing == "rewritten" and "met him" not in result.text


# ---- 19. his words in any alphabet, however they were written down -------------------


def spelled(text):
    """The ways one phrase turns up in addresses, records, tracebacks and other people's code."""
    from html import escape
    import unicodedata
    from urllib.parse import quote, quote_plus

    yield from (text, text.upper(), text.title(), unicodedata.normalize("NFD", text))
    for coded in (quote_plus(text), quote(text), quote(quote(text)), quote(text, safe="")):
        yield from (coded, coded.lower())
    yield from (quote_plus(text).replace("+", "%2B"), text.replace(" ", "+"))
    yield from (json.dumps(text), json.dumps(json.dumps(text)), json.dumps(text).upper())
    yield from (repr(text), ascii(text), repr(text.encode()), repr(repr(text.encode())))
    yield escape(text).encode("ascii", "xmlcharrefreplace").decode()
    yield text.encode("ascii", "backslashreplace").decode()
    yield text.encode().decode("latin-1")


PHRASES = [
    "café weeks",
    "naïve Zoë weeks",
    "शुरुआती दिन",
    "первые недели",
    "最初の日々 日",
    "ılık haftaları",
    "𠮷野家 days",
    "mum's weeks",
    "marzipan weeks",
]


@pytest.mark.parametrize("phrase", PHRASES)
def test_a_phrase_is_covered_however_it_is_written_down(mg, phrase):
    import unicodedata

    his = mg._Private(f"do you remember the {phrase}", {phrase})
    for form in spelled(phrase):
        for line in (f"https://x.org/?q={form}&kl=us", f"failed for {form!s}: no", form):
            left = his.without(line)
            assert "[phrase]" in left or "[withheld]" in left, (form, left)
            for word in unicodedata.normalize("NFC", phrase).split():
                assert word.casefold() not in left.casefold(), (form, left)
    assert his.without("100% of 5+5 is \\u0041 &amp; so on") == "100% of 5+5 is \\u0041 &amp; so on"


def test_a_coded_phrase_is_taken_out_and_the_rest_of_the_line_is_not(mg):
    his = mg._Private("do you remember the café weeks", {"café weeks"})
    for line, left in {
        "GET /html/?q=caf%C3%A9+weeks&kl=us-en HTTP/1.1": "GET /html/?q=[phrase]&kl=us-en HTTP/1.1",
        "GET /?q=caf%c3%a9%20weeks&kl=1": "GET /?q=[phrase]&kl=1",
        '{"q": "caf\\u00e9 weeks", "n": 3}': '{"q": "[phrase]", "n": 3}',
        "cut: q=caf%C3%A9+wee": "cut: q=[phrase]",
        "cut: q=caf%C3": "cut: q=caf%C3",
        "cut: q=caf%C3%A9+...": "cut: q=[phrase]+...",
        "cut: the café …": "cut: the [phrase] …",
        "cut: 'the café '": "cut: 'the [phrase] '",
        "not cut: café 'Zorba' is open": "not cut: café 'Zorba' is open",
        "cut: q=caf%C3%A9%20": "cut: q=[phrase]%20",
        "caf%C3%A9 open, weeks ahead": "caf%C3%A9 open, weeks ahead",
        "nothing here": "nothing here",
    }.items():
        assert his.without(line) == left
    his = mg._Private("by the café I mean April", {"café"})
    assert his.without("'caf\\xe9' caf%E9") == "'[phrase]' [phrase]"
    his = mg._Private("do you remember the weeks at the café", {"weeks at the café"})
    assert his.without("weeks at the cafe\u0301, or") == "[phrase], or"
    his = mg._Private("do you remember the первые недели", {"первые недели"})
    first, rest = "%D0%BF%D0%B5%D1%80%D0%B2%D1%8B%D0%B5", "%D0%BD%D0%B5%D0%B4"
    for left_off in ("", "%D0", "%D0%", "%D0%B"):
        assert his.without(f"q={first}+{rest}{left_off}...") == "q=[phrase]..."


@pytest.mark.parametrize("phrase", ["café weeks", "первые недели"])
def test_a_search_that_breaks_on_an_address_does_not_write_it_down(
    world, every_log, monkeypatch, phrase
):
    from core.egress import external_fetch
    from skills import web_search

    tried = []

    def broken(*, url, **_):
        tried.append(url)
        raise OSError(f"cannot reach <{url}> ({url.lower()})")

    real = web_search.search
    monkeypatch.setattr(external_fetch, "fetch_text", broken)
    monkeypatch.setattr(web_search, "_cache", {})
    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "0")
    world.tell(f"by the {phrase} I mean April 2026")
    patches = {
        "skills.web_search.needs_web_search": lambda _: True,
        "skills.web_search.search": real,
    }
    world.tell(f"search the web for the {phrase}", "Nothing online.", patches=patches)
    assert len(tried) == 2
    from urllib.parse import quote_plus

    for where in written(world, every_log):
        for form in (
            phrase,
            quote_plus(phrase),
            quote_plus(phrase.split()[0]),
            ascii(phrase)[1:-1],
        ):
            assert form.casefold() not in where.casefold()


def test_a_search_error_never_quotes_the_query_part_of_an_address(caplog, monkeypatch):
    """With the ledger off nothing else covers it. What was asked for is still logged as asked."""
    from core.egress import external_fetch
    from skills import web_search

    def broken(*, url, **_):
        raise OSError(f"HTTPSConnectionPool: Max retries exceeded with url: {url} (GET {url[8:]})")

    monkeypatch.delenv("MAEZ_MEANING_LEDGER")
    monkeypatch.setattr(external_fetch, "fetch_text", broken)
    monkeypatch.setattr(web_search, "_cache", {})
    caplog.set_level(logging.DEBUG)
    assert web_search._ddg_search("café weeks")["success"] is False
    failures = [r.getMessage() for r in caplog.records if "ailed" in r.getMessage()]
    assert len(failures) == 2 and not any("%C3" in line or "weeks&" in line for line in failures)
    assert all("duckduckgo.com" in line and "Max retries" in line for line in failures)


# ---- 20. every part of an answer is a message of its own -----------------------------


def test_two_parts_under_one_number_are_not_a_whole_answer(world, book):
    world.network = lambda call: world.deliver(call, message_id=900)
    world.tell(ASK, LONG)
    assert len(world.sent) > 1 and book.counts()["picks"] == 0


@pytest.mark.parametrize("number", [0, -900, 900])
def test_the_phone_vouches_only_for_real_numbers_of_their_own(world, number):
    from core.egress.provenance import ProvenancedText

    said = ProvenancedText.system_bounded_query(LONG, source_ref="test")
    assert len(asyncio.run(world.phone.send(CHAT, said)).delivered.message_ids) > 1
    world.network = lambda call: world.deliver(call, message_id=number)
    result = asyncio.run(world.phone.send(CHAT, said))
    assert result.success and result.delivered is None
    said = ProvenancedText.system_bounded_query("Hello.", source_ref="test")
    arrived = asyncio.run(world.phone.send(CHAT, said)).delivered
    assert arrived is None if number < 1 else arrived.message_ids == ("900",)


@pytest.mark.parametrize(
    "ids, picks", [(("77", "78"), 1), (("77", "77"), 0), (("77", "077"), 0), (("-7",), 0)]
)
def test_the_same_number_twice_is_not_two_messages(mg, book, ids, picks):
    turn = say(mg, ASK)
    turn.status([item("2026-12-20")])
    answered(mg, turn, ids=ids)
    assert book.counts()["picks"] == picks


# ---- 21. switched off while running --------------------------------------------------


def test_switched_off_while_running_nothing_of_it_is_left(world, mg, book, every_log, monkeypatch):
    before = logging.getLogRecordFactory()
    log = logging.getLogger("maez")
    world.tell(TAUGHT)
    turn = say(mg, f"do you remember the {SECRET}")
    log.info("on: %s", SECRET)
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")
    log.info("off: %s", SECRET)
    assert [r.getMessage() for r in every_log.records[-2:]] == ["on: [phrase]", f"off: {SECRET}"]
    assert turn.withhold(SECRET) == "[phrase]"  # what already has the turn in hand still can
    offer(mg, book)
    mg._RAM.staged[CHAT, "update:1"] = (turn, None)
    world.tell("how was the gym", "Loud.")
    assert not (mg._RAM.picks or mg._RAM.staged or mg._RAM.last or mg._RAM.closed or mg._IN_HAND)
    assert logging.getLogRecordFactory() is before
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1")
    say(mg, "no, not that one")  # what was open when it was switched off stays closed
    assert book.counts()["corrections"] == 1  # the one it was taught first
    say(mg, f"do you remember the {SECRET}")
    log.info("on again: %s", SECRET)
    assert every_log.records[-1].getMessage() == "on again: [phrase]"


def test_a_message_that_finds_it_switched_off_leaves_nothing_behind(mg, book, monkeypatch):
    say(mg, TAUGHT)
    turn = say(mg, f"do you remember the {SECRET}")
    assert turn and mg._RAM.last and mg._IN_HAND
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")
    assert say(mg, "how was the gym") is None
    assert not (mg._RAM.last or mg._RAM.picks or mg._RAM.staged or mg._IN_HAND)


def test_an_answer_begun_before_it_was_switched_off_is_no_pick_when_it_is_on_again(
    mg, book, monkeypatch
):
    turn = say(mg, ASK)
    turn.status([item("2026-12-20")])
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")
    mg.let_go()  # he wrote something else meanwhile
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1")
    answered(mg, turn)
    say(mg, "no, not that one")
    assert not any(book.counts().values())


def test_a_hook_somebody_else_put_on_top_is_left_where_it_is(mg, book, every_log, monkeypatch):
    log = logging.getLogger("maez")
    say(mg, TAUGHT)
    ours = logging.getLogRecordFactory()
    monkeypatch.setattr(logging, "_logRecordFactory", lambda *a, **k: ours(*a, **k))
    theirs = logging.getLogRecordFactory()
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")
    mg.let_go()
    assert logging.getLogRecordFactory() is theirs
    log.info("off: %s", SECRET)
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1")
    turn = say(mg, f"do you remember the {SECRET}")
    log.info("on: %s", SECRET)
    lines = [r.getMessage() for r in every_log.records[-2:]]
    assert lines[0] == f"off: {SECRET}" and lines[1] == "on: [phrase]" and turn


# ---- 22. whose days they are ---------------------------------------------------------

POINTED = ["this", "that", "these", "those"]
OURS_OR_MINE = ["our", "my", "your"]
SOMEBODYS = ["her", "his", "their"]


def meant(book, cue):
    target = book.resolve_cue(cue, speaker_id="owner").target
    return target and target.key


@pytest.mark.parametrize("picked", [True, False])
@pytest.mark.parametrize(
    "form",
    [
        "By {} initial days I mean April.",
        "By “{} initial days” I mean April.",
        'By "{} initial days" I mean April.',
        "By '{} initial days' I mean April.",
        'By {} "initial days" I mean April.',
        "By {} 'initial days' I mean April.",
        "By the {} initial days I mean April.",
        "When I say {} initial days, I mean April 2026.",
        "No, by {} Initial Days I actually meant April 2026, thanks!",
    ],
)
@pytest.mark.parametrize("whose", [*SOMEBODYS, *OURS_OR_MINE, *POINTED])
def test_a_lesson_about_somebodys_days_never_touches_the_initial_days(
    mg, book, whose, form, picked
):
    say(mg, TEACH)
    if picked:
        offer(mg, book)
    say(mg, form.format(whose))
    _, *more = stored(book)
    assert meant(book, CUE) == DEC and all(e["cue_key"] == f"{whose} {CUE}" for e in more)
    assert not any(e["rejects"] or e["pick_seq"] for e in more)
    assert not more or whose not in POINTED


@pytest.mark.parametrize("whose", [*OURS_OR_MINE, "Bob's", *(f'"{w}' for w in SOMEBODYS)])
def test_whose_days_they_are_is_part_of_the_phrase(mg, book, whose):
    say(mg, TEACH)
    end = '"' if whose.startswith('"') else ""
    say(mg, f"By {whose} initial days{end} I mean April 2026.")
    phrase = f"{whose.strip(chr(34)).casefold()} {CUE}"
    assert meant(book, phrase) == APR and meant(book, CUE) == DEC
    turn = say(mg, f"do you remember {phrase}?")
    assert turn.single and turn.cue == phrase and turn.target.key == APR
    turn = say(mg, ASK)
    assert turn.cue == CUE and turn.target.key == DEC


@pytest.mark.parametrize("whose", [*SOMEBODYS, *OURS_OR_MINE, *POINTED, "Bob's", "whose"])
@pytest.mark.parametrize("ask", ["do you remember {} initial days?", "{} initial days"])
def test_no_answer_about_somebodys_days_can_be_corrected_into_the_initial_days(
    world, book, whose, ask
):
    world.tell(TEACH)
    world.tell(ask.format(whose), TOOK)
    world.tell("No, not that one. I meant April")
    assert meant(book, CUE) == DEC
    assert all(p["cue"] == f"{whose.casefold()} {CUE}" for p in stored(book, "pick_receipt"))


@pytest.mark.parametrize("whose", [*SOMEBODYS, "my", "your", "Bob's", "my sister's"])
def test_what_the_initial_days_mean_says_nothing_about_somebody_elses(mg, book, whose):
    say(mg, TEACH)
    turn = say(mg, f"tell me about {whose} initial days")
    assert turn is None or turn.state == "NONE" and turn.window is None
    both = say(mg, f"were {whose} initial days like the initial days")
    assert both.targets == (month(2026, 12),) and not both.single


def test_our_days_are_a_phrase_of_their_own_and_are_learned_as_one(world, book):
    world.tell(TEACH)
    sent = world.tell("Hey Maez, do you still remember our initial days?", TOOK)
    assert '"our initial days" has no owner-taught meaning' in sent and "refers to" not in sent
    world.tell(WRONG)
    assert (meant(book, f"our {CUE}"), meant(book, CUE)) == (APR, DEC)
    assert "April 2026" in world.tell("do you remember our initial days?")


@pytest.mark.parametrize("text", ["by our days I mean April", "by my April I mean May 2026"])
def test_a_word_for_any_time_is_no_phrase_whoever_it_belongs_to(mg, book, text):
    assert say(mg, text) is None and not any(book.counts().values())


@pytest.mark.parametrize(
    "cue, reply, his",
    [
        (CUE, "The initial days were December 2026.", True),
        (CUE, "Initial days were December 2026.", True),
        (CUE, "Our initial days were December 2026.", False),
        (CUE, "Those initial days were December 2026.", False),
        (CUE, "Her initial days were December 2026.", False),
        (CUE, "Your initial days were December 2026.", False),
        (CUE, "My initial days were December 2026.", False),
        # Maez turns his "my" into "your"
        (f"my {CUE}", "Your initial days were December 2026.", True),
        (f"my {CUE}", "My initial days were December 2026.", False),
        (f"my {CUE}", "The initial days were December 2026.", False),
        (f"your {CUE}", "My initial days were December 2026.", True),
        (f"your {CUE}", "Your initial days were December 2026.", False),
        (f"our {CUE}", "Our initial days were December 2026.", True),
        (f"our {CUE}", "The initial days were December 2026.", False),
        (f"our {CUE}", "Your initial days were December 2026.", False),
        (f"her {CUE}", "Her initial days were December 2026.", True),
        (f"her {CUE}", "The initial days were December 2026.", False),
        (f"her {CUE}", TOOK, True),
    ],
)
def test_the_answer_is_about_the_same_ones_days(mg, cue, reply, his):
    assert mg.selects_target(reply, month(2026, 12), cue) is his


# ---- 23. a bare date and what happened then, however they are held apart -------------

TOGETHER = ["we met", "when we met", "we talked a lot", "the day we met", "you woke me up"]


@pytest.mark.parametrize("told", TOGETHER)
@pytest.mark.parametrize(
    "form",
    [
        "In December 2026 ({}).",
        "December 2026 ({}).",
        "December 2026 ({})",
        "In December 2026\n{}.",
        "In December 2026\n\n{}.",
        "In December 2026 \n - {}.",
        "In December 2026 [{}].",
        "In December 2026\n[{}].",
        "In December 2026 (({})).",
        "In December 2026 (\n{}\n).",
        "(In December 2026) {}.",
        "(December 2026) {}.",
        "In December 2026 (I think) {}.",
        "In December 2026 (my best guess) {}.",
        "In December 2026\nas far as I can tell\n{}.",
        "In December 2026; {}.",
        "In December 2026... {}.",
        "In December 2026… {}.",
        "In December 2026? {}.",
        "In December 2026?! {}.",
        "In Dec. {}.",
        "In Dec. ({}).",
        "In Dec.\n{}.",
        "**In December 2026**\n_{}_.",
        "The initial days\nDecember 2026\n{}.",
        "In December 2026, probably (but {}).",
    ],
)
def test_a_break_that_ends_nothing_does_not_part_a_date_from_what_happened(mg, form, told):
    assert mg.selects_target(form.format(told), month(2026, 12), CUE) is False


@pytest.mark.parametrize("told", TOGETHER)
@pytest.mark.parametrize("form", ["{}, {}.", "{} ({}).", "{}\n{}.", "{} [{}].", "{} - {}."])
@pytest.mark.parametrize(
    "date",
    [
        "Probably in December 2026",
        "I think in December 2026",
        "Maybe December 2026",
        "In the December 2026",
        "From back in December 2026",
        "For me in December 2026",
        "Some of it in December 2026",
        "A little from December 2026",
        "Not November 2026 but in December 2026",
        "In December 2026 then",
        "In December 2026 I think",
        "I'm not sure but in December 2026",
        "December 2026 was a quiet month",
        "I have nothing from December 2026",
        "My memory has little from December 2026",
    ],
)
def test_only_a_reading_that_says_what_it_answers_can_be_told_more_of(mg, date, form, told):
    """The date alone may be when they met. "I took that as December, when we met" is not."""
    assert mg.selects_target(f"{date}.", month(2026, 12), CUE) is True
    assert mg.selects_target(form.format(date, told), month(2026, 12), CUE) is False
    for lead in ("I took that as", "That would be", "My best guess is", "You mean"):
        assert mg.selects_target(f"{lead} December 2026, {told}.", month(2026, 12), CUE) is True


@pytest.mark.parametrize(
    "reply",
    [
        "December 2026.\nWe were tuning recall then.",
        "December 2026.\n\nYou woke me up. The first evening was quiet.",
        "December 2026! We talked a lot.",
        "December. We were tuning recall then.",
        "December 2026 (my best guess). We were tuning recall then.",
        "I took that as December 2026 (when we met).",
        "I took that as December 2026\nWe were tuning recall then.",
        "I took that as Dec. 2026. We were tuning recall then.",
        "The initial days (December 2026).",
        "December 2026 (my best guess)\nIs that right?",
        "I took that as Dec.",
        "Dec. Is that right?",
        "December 2026 (I think)",
    ],
)
def test_a_finished_reading_may_be_followed_by_what_happened(mg, reply):
    assert mg.selects_target(reply, month(2026, 12), CUE) is True


@pytest.mark.parametrize("reply", ["In December 2026 (we met).", "In December 2026\nwe met."])
def test_when_they_met_is_never_corrected_into_the_initial_days(world, book, reply):
    world.tell(ASK, reply)
    world.tell("No, not that one. I meant April")
    assert not any(book.counts().values())


# ---- 24. one objection that cannot be read does not undo another ---------------------

FINE, MADE_UP = "Paris is beautiful.", "I met him."
OBJECTS = {"text": MADE_UP, "reason": "no meeting is on record", "rewrite": ""}


def weighed(entries, said=f"{FINE} {MADE_UP}"):
    """What Maez may say after the real judge and the real audit, and how it was judged."""
    outcome, down = {}, []
    judged = judged_by({"ungrounded": entries})
    judged["patches"]["core.fabrication_memory.few_shots_for"] = lambda *a, **k: []
    judged["patches"]["core.safety.self_claim_audit._record_judge_unavailable"] = lambda **kw: (
        down.append(kw["error_class"])
    )
    with ExitStack() as s:
        for target, value in judged["patches"].items():
            s.enter_context(patch(target, value))
        text = judged["audit"](said, surface="telegram_surface", outcome=outcome)
    return text, outcome, down


def in_any_order(bad, *good):
    return [[*good, *bad], [*bad, *good], [*bad, *good, *bad]]


@pytest.fixture(params=["0", "1", None])
def either_way(request, monkeypatch):
    """The honesty of an answer has nothing to do with the ledger."""
    if request.param is None:
        monkeypatch.delenv("MAEZ_MEANING_LEDGER", raising=False)
    else:
        monkeypatch.setenv("MAEZ_MEANING_LEDGER", request.param)


@pytest.mark.parametrize("bad", [[{"reason": "malformed"}], *GARBLED])
def test_an_unreadable_objection_never_saves_what_a_readable_one_took_out(either_way, bad):
    for entries in in_any_order(bad, OBJECTS):
        text, outcome, down = weighed(entries)
        assert text.strip() == FINE and outcome["rewritten"] is True
        assert outcome["standing"] == "rewritten" and outcome["flag_count"] == 1 and not down


@pytest.mark.parametrize("bad", [[{"reason": "malformed"}], *GARBLED])
def test_an_unreadable_objection_beside_one_that_fits_nowhere_is_not_clean(either_way, bad):
    for entries in in_any_order(bad, {**OBJECTS, "text": "I never said this."}):
        text, outcome, down = weighed(entries)
        assert text == f"{FINE} {MADE_UP}" and outcome["rewritten"] is False and not down
        assert outcome["standing"] == "objection_unplaced"


@pytest.mark.parametrize("bad", [[{"reason": "malformed"}], *GARBLED])
def test_nothing_but_unreadable_objections_is_a_judge_that_did_not_answer(either_way, bad):
    text, outcome, down = weighed(bad)
    assert text == f"{FINE} {MADE_UP}" and outcome["standing"] == "judge_unavailable"
    assert outcome["skipped_reason"] == "judge_unavailable" and down == ["bad_response"]


def test_a_judge_that_answers_well_is_heard_as_before(either_way):
    text, outcome, down = weighed([])
    assert (text, outcome["standing"]) == (f"{FINE} {MADE_UP}", "judged_clean") and not down
    text, outcome, _ = weighed([OBJECTS])
    assert (text.strip(), outcome["standing"]) == (FINE, "rewritten")


def test_the_judge_hands_over_what_it_can_read_and_owns_up_to_the_rest(monkeypatch, caplog):
    from core.cognition import grounding_judge as judge

    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(judge, "_JUDGE_BASE_URL", "http://judge.invalid")
    output = json.dumps({"ungrounded": [{"reason": SECRET}, OBJECTS, None]})
    monkeypatch.setattr(judge, "_call_dedicated_judge", lambda _: output)
    found = judge.judge(text=MADE_UP, signals_present=[], signals_absent=[])
    assert found == [OBJECTS] and isinstance(found, list)
    assert found.malformed == [{"reason": SECRET}, None]
    (line,) = [r.getMessage() for r in caplog.records]
    assert "2 of 3" in line and SECRET not in caplog.text and MADE_UP not in caplog.text


def test_every_objection_nobody_could_place_is_counted(monkeypatch):
    from core.cognition import grounding_judge as judge
    from core.safety import self_claim_audit as sca

    monkeypatch.setattr(judge, "_JUDGE_BASE_URL", "http://judge.invalid")
    monkeypatch.setattr("core.fabrication_memory.few_shots_for", lambda *a, **k: [])
    output = json.dumps({"ungrounded": [{"reason": "malformed"}, OBJECTS, None]})
    monkeypatch.setattr(judge, "_call_dedicated_judge", lambda _: output)
    unplaced = []
    flags, answered_well = sca._find_flags(f"{FINE} {MADE_UP}", unplaced=unplaced)
    assert [flag.text for flag in flags] == [MADE_UP] and answered_well
    assert len(unplaced) == 2


def test_an_answer_with_an_unreadable_objection_to_it_is_never_a_pick(world, book):
    elsewhere = {"text": "I never said this.", "reason": "no"}
    for entries in in_any_order([{"reason": "malformed"}], elsewhere):
        world.tell(ASK, TOOK, **judged_by({"ungrounded": entries}))
        assert world.answer == TOOK and book.counts()["picks"] == 0


# ---- 25. a record factory of somebody else's -----------------------------------------


class Theirs(logging.LogRecord):
    """What some library makes of a log line. It knows nothing of ours."""


def theirs(*args, **kwargs):
    return Theirs(*args, **kwargs)


def switch(monkeypatch, mg, on):
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1" if on else "0")
    if not on:
        mg.let_go()


def test_a_factory_put_in_place_of_ours_is_kept_and_his_words_are_covered_again(
    mg, book, every_log, monkeypatch
):
    say(mg, TAUGHT)
    monkeypatch.setattr(logging, "_logRecordFactory", logging.getLogRecordFactory())
    logging.setLogRecordFactory(theirs)
    switch(monkeypatch, mg, on=False)
    assert logging.getLogRecordFactory() is theirs
    for _ in range(3):
        switch(monkeypatch, mg, on=True)
        text = f"do you remember the {SECRET}"
        turn, seen = say(mg, text), len(every_log.records)
        life()._topic_rerank(text, [], 3)  # memory writes its query out
        logging.getLogger("maez").info("on: %s", SECRET)
        lines = every_log.records[seen:]
        assert turn and any("query" in r.getMessage() for r in lines)
        assert SECRET not in "".join(r.getMessage() for r in lines)
        assert all(type(r) is Theirs for r in lines)
        switch(monkeypatch, mg, on=False)
        assert logging.getLogRecordFactory() is theirs


def test_the_next_message_finds_a_factory_put_in_place_of_ours(mg, book, every_log, monkeypatch):
    say(mg, TAUGHT)
    monkeypatch.setattr(logging, "_logRecordFactory", logging.getLogRecordFactory())
    logging.setLogRecordFactory(theirs)
    turn = say(mg, f"do you remember the {SECRET}")
    logging.getLogger("maez").info("on: %s", SECRET)
    assert turn and every_log.records[-1].getMessage() == "on: [phrase]"
    assert type(every_log.records[-1]) is Theirs


def test_a_line_is_covered_once_however_often_it_was_switched_off_and_on(
    mg, book, every_log, monkeypatch
):
    say(mg, TAUGHT)
    monkeypatch.setattr(logging, "_logRecordFactory", logging.getLogRecordFactory())
    ours = logging.getLogRecordFactory()
    logging.setLogRecordFactory(lambda *a, **k: ours(*a, **k))
    around, covered, real = logging.getLogRecordFactory(), [], mg._cover
    monkeypatch.setattr(mg, "_cover", lambda record: (covered.append(record), real(record)))
    for _ in range(4):
        switch(monkeypatch, mg, on=False)
        assert logging.getLogRecordFactory() is around
        switch(monkeypatch, mg, on=True)
        turn = say(mg, f"do you remember the {SECRET}")
        covered.clear()
        logging.getLogger("maez").info("on: %s", SECRET)
        assert turn and len(covered) == 1
        assert every_log.records[-1].getMessage() == "on: [phrase]"


# ---- 26. switched off and on again while something is under way ----------------------


def left(mg):
    """Everything that is still held between two messages."""
    ram = mg._RAM
    return [*ram.picks, *ram.staged, *ram.closed, *ram.last, *ram.kept, *ram.turns, *mg._IN_HAND]


def about_to_be_a_pick(mg):
    turn = say(mg, ASK)
    turn.status([item("2026-12-20")])
    return turn


def at_the_ledger(monkeypatch, mg, book, happens):
    """Something happens just as the ledger is being looked up. Once."""
    todo = [happens]

    def lookup():
        while todo:
            todo.pop()()
        return book

    monkeypatch.setattr(mg, "get_live_meaning_ledger", lookup)


@pytest.mark.parametrize("again", [True, False])
def test_a_pick_being_settled_does_not_outlive_a_switch_off(mg, book, monkeypatch, again):
    def off():
        switch(monkeypatch, mg, on=False)
        if again:
            switch(monkeypatch, mg, on=True)
            say(mg, "how was the gym")  # the first message of the new life, as that was of the old

    turn = about_to_be_a_pick(mg)
    at_the_ledger(monkeypatch, mg, book, off)
    assert answered(mg, turn) is None
    switch(monkeypatch, mg, on=True)
    assert not mg._RAM.picks and not mg._RAM.staged
    say(mg, "no, not that one")
    assert not any(book.counts().values())


def test_a_switch_off_nobody_was_told_of_still_stops_a_pick(mg, book, monkeypatch):
    turn = about_to_be_a_pick(mg)
    off = lambda: monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")  # noqa: E731
    at_the_ledger(monkeypatch, mg, book, off)
    assert answered(mg, turn) is None and not left(mg) and book.counts()["picks"] == 0


def test_a_switch_off_waits_for_what_is_already_being_written(mg, book, monkeypatch):
    """Written before it was switched off, or not at all; and either way it is not open after."""
    writing, go_on, real = threading.Event(), threading.Event(), book.record_pick

    def slow(receipt):
        writing.set()
        assert go_on.wait(20)
        return real(receipt)

    monkeypatch.setattr(book, "record_pick", slow)
    turn = about_to_be_a_pick(mg)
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


@pytest.mark.parametrize("lesson", [WRONG, "by the initial days I mean April 2026"])
@pytest.mark.parametrize("again", [True, False])
def test_a_lesson_being_kept_does_not_outlive_a_switch_off(mg, book, monkeypatch, lesson, again):
    def off():
        switch(monkeypatch, mg, on=False)
        if again:
            switch(monkeypatch, mg, on=True)
            say(mg, TEACH)  # newer than the one that is still under way

    offer(mg, book)
    at_the_ledger(monkeypatch, mg, book, off)
    turn = say(mg, lesson)
    assert turn is None
    if again:
        assert meant(book, CUE) == DEC and book.counts()["corrections"] == 1
    else:
        assert book.counts()["corrections"] == 0 and not left(mg)


def test_a_message_from_before_it_was_switched_off_is_from_before(mg, book, monkeypatch):
    offer(mg, book)
    before = mg.take_open_pick(CHAT)
    switch(monkeypatch, mg, on=False)
    switch(monkeypatch, mg, on=True)
    turn = mg.open_meaning_turn(
        text=WRONG, chat_id=CHAT, turn_id="update:1", opening=before, owner_authenticated=True,
        plain=True,
    )  # fmt: skip
    assert turn is None and book.counts()["corrections"] == 0 and mg._IN_HAND == ()
    assert mg.take_open_pick(CHAT)[1] != before[1]


def test_switched_off_not_even_the_names_of_his_phrases_are_kept(mg, book, monkeypatch):
    turn = say(mg, TAUGHT)
    assert turn and SECRET in str(mg._RAM.kept)
    switch(monkeypatch, mg, on=False)
    assert not left(mg) and SECRET not in str(vars(mg._RAM))


def test_an_answer_finished_while_it_is_switched_off_is_not_even_held(mg, book, monkeypatch):
    turn = about_to_be_a_pick(mg)
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")
    assert mg.stage_pick(turn, receipts=(receipt(turn),), **GOOD) is False and not mg._RAM.staged


def test_switched_off_while_an_answer_is_on_its_way_nothing_is_left(
    world, mg, book, every_log, monkeypatch
):
    staged = []

    def deliver(call):
        staged.append(len(mg._RAM.staged))
        monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")
        return world.deliver(call)

    world.tell(TAUGHT)
    before = book.counts()
    world.network = deliver
    world.tell(f"do you remember the {SECRET}", "I took that as April 2026.")
    assert staged == [1] and world.answer == "I took that as April 2026."
    assert not left(mg) and book.counts() == before


def test_a_settled_answer_never_loads_what_was_never_switched_on(tmp_path):
    """In a process of its own, because this one has it loaded."""
    import subprocess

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


# ---- 27. what a line costs to read, and what is left of one cut short ----------------

LONG_LINES = {
    "backslashes": lambda n: "\\" * n + "Q",
    "backslashes, quoted": lambda n: "'" + "\\" * n + "'Q'",
    "backslashes before a quote": lambda n: "\\" * n + "'Q'",
    "backslashes and a code": lambda n: "\\" * n + "xZ",
    "backslashes and half a code": lambda n: "\\" * n + "u00",
    "coded backslashes": lambda n: "%5C" * (n // 3) + "Q",
    "short runs": lambda n: ("\\" * 31 + "Q") * (n // 32),
    "percent signs": lambda n: "%" * n + "Q",
    "spaces after a percent sign": lambda n: "%" + " " * n + "Q",
    "spaces": lambda n: "weeks" + " " * n + "Q",
}


@pytest.mark.parametrize("shape", LONG_LINES)
def test_a_long_line_is_read_in_one_go(mg, shape):
    from time import perf_counter

    his = mg._Private("do you remember the café weeks", {"café weeks"})
    line, took = LONG_LINES[shape](8192), []
    for _ in range(5):
        start = perf_counter()
        assert his.without(line) == line
        took.append(perf_counter() - start)
    assert min(took) < (0.025 if "backslash" in shape else 0.1)


@pytest.mark.parametrize("deep", [1, 2, 3, 4, 8, 64, 1024])
def test_a_phrase_is_found_behind_any_number_of_backslashes(mg, deep):
    his, slash = mg._Private("do you remember the café weeks", {"café weeks"}), "\\" * deep
    for line, kept in {
        f"q=caf{slash}u00e9 weeks, 3": "q=[phrase], 3",
        f"q=caf{slash}xc3{slash}xa9 weeks, 3": "q=[phrase], 3",
        f"q={slash}'café weeks{slash}', 3": f"q={slash}'[phrase]{slash}', 3",
        f"q=café{slash}nweeks, 3": "q=[phrase], 3",
        f"C:{slash}cafe{slash}Q": f"C:{slash}cafe{slash}Q",
    }.items():
        assert his.without(line) == kept


def test_a_line_cut_in_the_middle_of_a_row_of_backslashes_is_cut_after_the_phrase(mg):
    his = mg._Private("do you remember the café weeks", {"café weeks"})
    assert his.without("q=caf\\u00e9 weeks\\\\\\...") == "q=[phrase]..."


def test_two_short_words_of_a_phrase_are_as_much_of_it_as_a_long_one(mg):
    his = mg._Private("do you remember my dog days", {"my dog days"})
    for line in ("cut: q=my+d...", "cut: q=my+dog...", "cut: q=my+dog+da..."):
        assert his.without(line) == "cut: q=[phrase]..."
    assert his.without("cut: q=my...") == "cut: q=my..."


CUT_SHORT = ["मेरी याद", "最初の日々 日", "мои дни", "ılık haftaları", "café weeks"]


@pytest.mark.parametrize("phrase", CUT_SHORT)
def test_a_phrase_cut_short_in_its_second_word_is_still_covered(mg, phrase):
    from urllib.parse import quote_plus

    his, (first, second) = mg._Private(f"do you remember {phrase}", {phrase}), phrase.split()
    for coded in (quote_plus, quote_plus_twice, lambda t: ascii(t)[1:-1], str):
        head, rest = coded(f"{first} "), coded(second)
        for end in range(len(rest) + 1):
            for dots in ("...", "…", ""):
                line = f"failed for q={head}{rest[:end]}{dots}"
                kept = his.without(line)
                assert "[phrase]" in kept and coded(first) not in kept, (line, kept)


def quote_plus_twice(text):
    from urllib.parse import quote_plus

    return quote_plus(quote_plus(text))


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("phrase", CUT_SHORT)
def test_a_search_sense_that_breaks_does_not_write_the_question_down(
    mg, book, every_log, monkeypatch, phrase, on
):
    from urllib.parse import quote_plus

    from skills import web_search

    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "1")
    monkeypatch.setattr(web_search, "_cache", {})
    if not on:
        switch(monkeypatch, mg, on=False)
    turn = say(mg, f"by '{phrase}' I mean April 2026")
    assert bool(turn) is on
    coded = quote_plus(phrase)
    for end in range(1, len(coded) + 1):
        address = f"http://127.0.0.1:8888/search?q={coded[:end]}"

        def broken(*_, address=address, **__):
            raise OSError(f"Max retries exceeded with url: {address}…")

        backend = SimpleNamespace(search_detailed=broken)
        monkeypatch.setattr(web_search, "_sense_backend", lambda backend=backend: backend)
        assert web_search.search(f"{phrase} {end}")["organ"]["outcome"] == "unavailable"
        (line,) = [r.getMessage() for r in every_log.records if "failed" in r.getMessage()]
        every_log.clear()
        said = "searxng sense failed: Max retries exceeded with url: "
        assert line == f"{said}http://127.0.0.1:8888/search?..."


def test_no_part_of_a_question_in_an_address_is_written_down():
    from skills.web_search import _without_queries

    for asked in ("q=mom's+weeks&n=1", "q=(her)+weeks", 'q="her"+weeks', "q=<b>&x=1", "q=मेरी+या…"):
        error = _without_queries(OSError(f"no answer from http://x.org/s?{asked} (timed out)"))
        assert error == "no answer from http://x.org/s?... (timed out)"


# ---- 28. one number is one message, however it is written ----------------------------


IN_TWO = TOOK + " The first evening was quiet, and we talked." * 120


@pytest.mark.parametrize(
    "numbers, picks", [(("900", "0900"), 0), ((900, "0900"), 0), (("0900", "00901"), 1)]
)
def test_one_number_written_two_ways_is_not_two_messages(world, mg, book, numbers, picks):
    from core.egress.provenance import ProvenancedText

    given = iter(numbers * 2)
    world.network = lambda call: world.deliver(call, message_id=next(given))
    said = ProvenancedText.system_bounded_query(IN_TWO, source_ref="test")
    result = asyncio.run(world.phone.send(CHAT, said))
    assert result.success and len(world.sent) == 2
    assert result.delivered is None if not picks else result.delivered.message_ids == ("900", "901")
    world.tell(ASK, IN_TWO)
    assert len(world.sent) == 4 and book.counts()["picks"] == picks


def test_a_number_is_kept_the_way_it_will_be_quoted(world, mg, book):
    world.network = lambda call: world.deliver(call, message_id="00900")
    world.tell(ASK, TOOK)
    assert mg._RAM.picks[CHAT].messages == ("900",)
    turn = about_to_be_a_pick(mg)
    assert answered(mg, turn, ids=("0077", "78")) and mg._RAM.picks[CHAT].messages == ("77", "78")
    say(mg, "I meant April", quoting=(CHAT, 77))
    assert meant(book, CUE) == APR


NO_NUMBER = ["000", "-900", "+900", " 900", "9e2", "९००", "٣", "9" * 5000]


@pytest.mark.parametrize("number", NO_NUMBER, ids=lambda number: number[:5])
def test_what_is_no_number_of_a_message_vouches_for_nothing(world, mg, book, number):
    from core.egress.provenance import ProvenancedText

    world.network = lambda call: world.deliver(call, message_id=number)
    said = ProvenancedText.system_bounded_query("Hello.", source_ref="test")
    result = asyncio.run(world.phone.send(CHAT, said))
    assert result.success and result.delivered is None
    assert answered(mg, about_to_be_a_pick(mg), ids=(number,)) is None
    assert book.counts()["picks"] == 0


# ---- 29. two phrases that differ only in whose they are ------------------------------

OUR_CUE = f"our {CUE}"
LETS_HAVE_JUNE = "No, not that one. I meant June."


def both_taught(world):
    world.tell(TEACH)
    world.tell("by our initial days I mean April 2026")


@pytest.mark.parametrize(
    "ask, told, replies",
    [
        (
            "do you remember the initial days",
            "December 2026",
            [
                '"Our initial days" means December 2026.',
                "Our initial days were December 2026.",
                "Our\ninitial days were December 2026.",
                "Our own initial days were December 2026.",
                "December 2026 was our initial days.",
                "I took our initial days as December 2026.",
                "Your initial days were December 2026.",
                "Those initial days were December 2026.",
            ],
        ),
        (
            "do you remember our initial days",
            "April 2026",
            [
                '"Initial days" means April 2026.',
                '"The initial days" means April 2026.',
                "The initial days were April 2026.",
                "April 2026 was the initial days.",
                "I took the initial days as April 2026.",
                "Our own initial days were April 2026.",
                "Your initial days were April 2026.",
                "Those initial days were April 2026.",
            ],
        ),
    ],
)
def test_an_answer_that_names_the_other_phrase_teaches_neither(world, book, ask, told, replies):
    both_taught(world)
    before = book.counts()
    for reply in replies:
        sent = world.tell(ask, reply)
        assert f"refers to {told}" in sent and world.answer == reply
        world.tell(LETS_HAVE_JUNE)
        assert (meant(book, CUE), meant(book, OUR_CUE)) == (DEC, APR), reply
        assert book.counts() == before, reply


@pytest.mark.parametrize(
    "ask, reply, now",
    [
        (ASK, '"The initial days" means December 2026.', ("2026-06", APR)),
        (ASK, TOOK, ("2026-06", APR)),
        (
            "do you remember our initial days",
            '"Our initial days" means April 2026.',
            (DEC, "2026-06"),
        ),
        ("do you remember our initial days", "I took that as April 2026.", (DEC, "2026-06")),
    ],
)
def test_an_answer_that_names_his_phrase_is_corrected_there_and_nowhere_else(
    world, book, ask, reply, now
):
    both_taught(world)
    world.tell(ask, reply)
    assert book.counts()["picks"] == 1
    world.tell(LETS_HAVE_JUNE)
    assert (meant(book, CUE), meant(book, OUR_CUE)) == now


# ---- 30. whose they are, however it is written ---------------------------------------

EVERYBODYS = [*SOMEBODYS, *OURS_OR_MINE, *POINTED, "its", "whose", "Bob's", "the kids'"]
BETWEEN = [
    " ",
    "\n",
    "\n\n",
    "\t",
    "\r\n",
    " \n ",
    "\u00a0",
    "\u2028",
    "\u200b",
    " own ",
    "\nown\n",
    " own\n",
    "\town ",
    " very own ",
    " own first ",
    " very ",
    " _own_ ",
    ' "',
    "\n'",
    ' "own" ',
    " *",
    " (",
    ", ",
    "... ",
    "\n" * 300,
]


@pytest.mark.parametrize("between", BETWEEN)
@pytest.mark.parametrize("whose", EVERYBODYS)
def test_the_initial_days_answer_for_nobody_elses(mg, book, whose, between):
    say(mg, TEACH)
    for ask in ("do you remember {}?", "{}", "how were {} for you", "Remember {}\nTell me more"):
        turn = say(mg, ask.format(f"{whose}{between}initial days"))
        if turn is not None:
            assert turn.state == "NONE" and turn.cue != CUE and not turn.targets
            assert "December 2026" not in (turn.status(()) or "")
        say(mg, "No, I meant April")
    assert meant(book, CUE) == DEC and book.counts()["corrections"] == 1


@pytest.mark.parametrize(
    "phrase", ["her\ninitial days", "her own initial days", "my\ninitial days"]
)
def test_nobody_elses_days_reach_the_brain_as_the_initial_days(world, book, phrase):
    world.tell(TEACH)
    for ask in ("do you remember {}?", "tell me about {}"):
        sent = world.tell(ask.format(phrase), TOOK)
        assert "refers to" not in sent and "Owner-taught" not in sent
    world.tell("No, not that one. I meant April")
    assert meant(book, CUE) == DEC


@pytest.mark.parametrize(
    "text",
    [
        "do you remember the initial days",
        "do you remember the\ninitial days",
        "do you remember initial days",
        "initial days",
        "what about\ninitial days?",
        "after that the initial days began",
        "tell her the initial days were good",
        'she told me that "the initial days" were good',
        "after this, the initial days again",
        "I miss her. Initial days were good.",
        "I miss her!\nInitial days were good.",
        "it's initial days again",
        "were the first initial days good",
        "was his house there in the initial days",
        "were her initial days like the initial days",
    ],
)
def test_the_initial_days_are_still_found_wherever_nobody_owns_them(mg, book, text):
    say(mg, TEACH)
    turn = say(mg, text)
    assert turn.state == "BOUND" and turn.target.key == DEC


def test_a_phrase_taught_with_its_owner_is_found_by_its_owner(mg, book):
    say(mg, TEACH)
    say(mg, "by our initial days I mean April 2026")
    say(mg, "by my own initial days I mean May 2026")
    say(mg, "by when we met I mean October 2026")
    say(mg, "by Bob's party I mean June 2026")
    say(mg, "by the kids' trip I mean July 2026")
    for text, key in {
        "do you remember our initial days": APR,
        "do you remember our\ninitial days": APR,
        "I said that our initial days were good": APR,
        "do you remember my own initial days": "2026-05",
        "do you remember my\nown initial days": "2026-05",
        "do you remember the initial days": DEC,
        "do you remember when we met": "2026-10",
        "I told her when we met": "2026-10",
        "I said that Bob's party was good": "2026-06",
        "I said that kids' trip was good": "2026-07",
    }.items():
        assert say(mg, text).target.key == key, text
    for text in ("our own initial days", "my initial days", "her own initial days"):
        turn = say(mg, f"do you remember {text}")
        assert turn is None or turn.state == "NONE" and turn.cue == text


def test_whose_own_they_are_is_part_of_the_phrase_too(mg, book):
    say(mg, TEACH)
    say(mg, "by my own initial days I mean April 2026")
    say(mg, "by her own initial days I mean April 2026")
    say(mg, "by my own days I mean April 2026")
    assert [event["cue_key"] for event in stored(book)] == [CUE, f"my own {CUE}"]
    april = month(2026, 4)
    assert mg.selects_target("Your own initial days were April 2026.", april, f"my own {CUE}")
    assert not mg.selects_target("Your initial days were April 2026.", april, f"my own {CUE}")


# ---- 31. switched off while a message is being looked up ------------------------------


def nothing_is_there(mg, factory):
    assert mg._HOOK is None and mg._IN_HAND == () and logging.getLogRecordFactory() is factory
    assert not mg._RAM.last and not mg._RAM.picks and not mg._RAM.staged


def off_and_maybe_on(monkeypatch, mg, again):
    def flip():
        switch(monkeypatch, mg, on=False)
        if again:
            switch(monkeypatch, mg, on=True)

    return flip


def after(real, happens):
    """The real one, and then something happens. Once."""
    todo = [happens]

    def call(*args, **kwargs):
        result = real(*args, **kwargs)
        while todo:
            todo.pop()()
        return result

    return call


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("text", [ASK, "were the initial days good", "do you remember early weeks"])
def test_switched_off_during_a_lookup_nothing_comes_of_it(mg, book, monkeypatch, text, again):
    factory = logging.getLogRecordFactory()
    say(mg, TEACH)
    switch(monkeypatch, mg, on=False)
    switch(monkeypatch, mg, on=True)
    nothing_is_there(mg, factory)
    flip = off_and_maybe_on(monkeypatch, mg, again)
    monkeypatch.setattr(book, "snapshot", after(book.snapshot, flip))
    assert say(mg, text) is None
    nothing_is_there(mg, factory)


@pytest.mark.parametrize("again", [False, True])
def test_switched_off_right_after_a_lesson_was_kept_nothing_more_comes_of_it(
    mg, book, monkeypatch, again
):
    factory = logging.getLogRecordFactory()
    monkeypatch.setattr(
        mg, "_commit", after(mg._commit, off_and_maybe_on(monkeypatch, mg, again))
    )  # fmt: skip
    assert say(mg, TEACH) is None
    nothing_is_there(mg, factory)
    assert meant(book, CUE) == DEC  # it was still on when that was written


def test_a_flag_nobody_announced_stops_a_lookup_too(mg, book, monkeypatch):
    factory = logging.getLogRecordFactory()
    off = lambda: monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")  # noqa: E731
    monkeypatch.setattr(book, "snapshot", after(book.snapshot, off))
    say(mg, "how was the gym")
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1")
    monkeypatch.setattr(book, "snapshot", after(book.snapshot, off))
    assert say(mg, ASK) is None
    nothing_is_there(mg, factory)


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("where", ["in the lookup", "just after it"])
def test_what_was_switched_off_does_not_reach_the_brain(world, mg, book, monkeypatch, where, again):
    """Through the ingress, the recall and the frame, to what the brain is shown."""
    factory = logging.getLogRecordFactory()
    world.tell("by the initial days I mean December 14")
    ordinary = world.tell("how was the gym")
    flip = off_and_maybe_on(monkeypatch, mg, again)
    if where == "in the lookup":
        monkeypatch.setattr(book, "snapshot", after(book.snapshot, flip))
    else:
        monkeypatch.setattr(mg, "open_meaning_turn", after(mg.open_meaning_turn, flip))
    sent = world.tell(ASK, "I took that as December 14, 2026.")
    assert "refers to" not in sent and "Owner-taught" not in sent and "Provisional" not in sent
    row = "a quiet day of tuning recall"  # outside the taught day, so only ordinary recall has it
    assert row in sent and row in ordinary
    assert book.counts()["picks"] == 0 and not mg._RAM.staged
    if where == "in the lookup":
        nothing_is_there(mg, factory)


def test_a_meaning_in_use_when_it_is_switched_off_says_nothing_more(mg, book, monkeypatch):
    mm = life()
    offer(mg, book)
    say(mg, "no, not that one")
    say(mg, f"by the {SECRET} I mean December 14")
    unsettled, bound = say(mg, ASK), say(mg, f"do you remember the {SECRET}")
    assert bound.window is not None and bound.status(()) and unsettled.status(())
    switch(monkeypatch, mg, on=False)
    switch(monkeypatch, mg, on=True)
    for turn in (unsettled, bound):
        assert turn.window is None and turn.status([item("2026-12-20")]) is None
        assert turn.offered is None and same(recall(mm, ASK, turn), recall(mm, ASK))
        rows = mm.recall_for_telegram(ASK)
        assert turn.shape(rows) == rows and turn.suppressed == ()
    assert bound.withhold(f"the {SECRET}") == "the [phrase]"  # what it must keep to itself it does


def test_switching_off_never_uncovers_the_first_message_after_it(mg, book, monkeypatch):
    """Everything goes in one step. Otherwise a message in between would lose its cover."""
    held, real = [], mg._HAND

    class Watched:
        def __enter__(self):
            held.append(mg._RAM.lock.locked())
            return real.__enter__()

        def __exit__(self, *exc):
            return real.__exit__(*exc)

    monkeypatch.setattr(mg, "_HAND", Watched())
    say(mg, TEACH)
    mg.let_go()
    assert len(held) == 2 and all(held)


@pytest.mark.parametrize("run", ["." * 4000, "?!" * 2000], ids=["dots", "both"])
def test_a_long_row_of_marks_is_read_in_one_go(mg, run):
    """Reading holds up every other thread, so a row that ends no sentence is tried once."""
    from time import thread_time

    texts = [f"do you remember her{run}{CUE}", f"I took that as December 2026{run}x"]
    started = thread_time()
    assert mg._asked(mg._addressed(texts[0])) is None
    assert not mg.selects_target(texts[1], month(2026, 12), CUE)
    assert thread_time() - started < 0.1


# ---- 32. how it is styled says nothing, and is never part of a phrase ----------------

OWN_CUE = f"my own {CUE}"
STYLED = [
    "_{}_",
    "__{}__",
    "*{}*",
    "**{}**",
    "***{}***",
    "**_{}_**",
    "_**{}**_",
    "`{}`",
]
STRUCK = ["~~{}~~", "~{}~", "**~~{}~~**"]
UNFINISHED = [
    "my _own initial days",
    "my own_ initial days",
    "my **own initial days",
    "my own` initial days",
    "my own _initial days",
    "my own initial_ days",
    "_my_own_ initial days",
    "m*y* own initial days",
    "my o*w*n initial days",
    "my o`wn initial days",
    "my *own * initial days",
    "my 'own' initial days",
    "my -own- initial days",
    "my <i>own</i> initial days",
    "my [own] initial days",
    "her_initial_ days",
    "_her_initial days",
    "*her*initial days",
    "_her_*initial days*",
    "**her**_initial days_",
    "her_*initial days*",
    "*her*_initial days",
    "h_e_~r initial days",
    "m**y** own initial days",
    "the kids` initial days",
    "Bob`s initial days",
    "Bob*'s initial days",
    "Bob'~s initial days",
    "the kids**' initial days",
    "h_e_r_ initial days",
    "h*e*r initial days",
    "**h**er initial days",
    "<b>her</b> initial days",
    "_her initial days",
    "her* initial days",
]


def on_disk(ml, book):
    """What a process that starts now would find: each phrase, and what it means."""
    cold = ml.MeaningLedger(db_path=book.db_path)
    entries = cold.snapshot().entries.items()
    return {cue: entry.target and entry.target.key for (_, _, cue), entry in entries}


@pytest.mark.parametrize("bare", [False, True])
@pytest.mark.parametrize(
    "asked",
    [
        "my _own_ initial days",
        "my __own__ initial days",
        "my *own* initial days",
        "my ~~own~~ initial days",
        "my `own` initial days",
        "_her_ initial days",
        "__her__ initial days",
        "**her** initial days",
        "~~her~~ initial days",
        "my _own initial days",
        "my 'own' initial days",
        "h\u200ber initial days",
        "my o\u200bwn initial days",
        "my o\u200b\u2060wn initial days",
        "my own ini\u00adtial days",
    ],
)
def test_no_phrase_is_ever_learned_with_its_styling(world, ml, book, asked, bare):
    """Through the real dispatcher, and then from the file, as another process reads it."""
    if bare:
        world.tell(TEACH)
    world.tell("by my own initial days I mean May 2026")
    taught = on_disk(ml, book)
    assert taught == {OWN_CUE: "2026-05"} | ({CUE: DEC} if bare else {})
    for ask in ("Do you remember {}?", "tell me about {}"):
        for reply in ("I took that as December 2026.", "I took that as May 2026."):
            sent = world.tell(ask.format(asked), reply)
            assert "refers to December" not in sent and world.answer == reply
            assert "Provisional" not in sent
            offered = "refers to May 2026" in sent
            assert not offered or asked in [
                s.format("own").join(("my ", f" {CUE}")) for s in STYLED
            ]
    assert on_disk(ml, book) == taught
    world.tell(ask.format(asked), "I took that as December 2026.")
    world.tell(LETS_HAVE_JUNE)
    assert on_disk(ml, book) == taught


@pytest.mark.parametrize("style", STYLED)
@pytest.mark.parametrize(
    "shape", ["my {own} {days}", "{my} own {days}", "{my own} {days}", "my {own days}", "{all}"]
)
def test_a_phrase_he_stresses_is_the_phrase_he_taught(mg, book, style, shape):
    say(mg, TEACH)
    say(mg, f"by {OWN_CUE} I mean May 2026")
    parts = {w: style.format(w) for w in ("my", "own", "my own")}
    parts |= {"days": CUE, "own days": style.format(f"own {CUE}"), "all": style.format(OWN_CUE)}
    for old, new in parts.items():
        shape = shape.replace(f"{{{old}}}", new)
    for ask in ("do you remember {}?", "{}", "I was thinking of {} today"):
        turn = say(mg, ask.format(shape))
        assert [cue for cue, _ in turn.readings] == [OWN_CUE] and turn.target.key == "2026-05"
    turn = say(mg, f"do you remember {shape}?")
    turn.status([])
    assert turn.single and turn.offered.key == "2026-05"
    # A mark he began earlier and never finished takes nothing from this one.
    begun = style.partition("{")[0]
    assert say(mg, f"{begun}so, do you remember {shape}?").target.key == "2026-05"


@pytest.mark.parametrize("style", [*STYLED, *STRUCK])
@pytest.mark.parametrize("whose", EVERYBODYS)
def test_whoever_is_stressed_is_still_not_him(mg, ml, book, whose, style):
    say(mg, TEACH)
    for ask in ("do you remember {}?", "{}", "I was thinking of {} today"):
        for said in (
            f"{style.format(whose)} {CUE}",
            f"{whose} {style.format('own')} {CUE}",
            f"{whose} {style.format(CUE)}",
        ):
            turn = say(mg, ask.format(said))
            assert turn is None or turn.state == "NONE" and turn.cue != CUE
            say(mg, "No, I meant April")
    assert on_disk(ml, book) == {CUE: DEC}


@pytest.mark.parametrize("said", UNFINISHED)
def test_styling_that_cannot_be_read_teaches_nothing_and_finds_nothing(mg, ml, book, said):
    say(mg, TEACH)
    for ask in ("do you remember {}?", "{}", "tell me about {}"):
        turn = say(mg, ask.format(said))
        assert turn is None or turn.target is None
        if turn is not None:
            turn.status([item("2026-12-20")])
            assert turn.offered is None
    for lesson in ("by {} I mean April 2026", 'by "{}" I mean April 2026'):
        say(mg, lesson.format(said))
    learned = set(on_disk(ml, book)) - {CUE}
    assert learned <= {"her initial days", OWN_CUE}
    assert meant(book, CUE) == DEC


@pytest.mark.parametrize("style", STYLED)
def test_a_lesson_may_be_stressed_anywhere(mg, ml, book, style):
    s = style.format
    say(mg, f"By {s('the initial days')} I mean {s('April')} 2026")
    say(mg, f"By my {s('own')} initial days I mean {s('May 2026')}")
    assert on_disk(ml, book) == {CUE: APR, OWN_CUE: "2026-05"}
    offer(mg, book, month(2026, 4))
    say(mg, f"No, {s('not')} that one. I meant {s('June')}.")
    assert meant(book, CUE) == "2026-06"


@pytest.mark.parametrize("style", STRUCK)
def test_what_he_crossed_out_he_did_not_say(mg, ml, book, style):
    s = style.format
    offer(mg, book)
    for text in (
        f"By the initial days I mean {s('April')}",
        f"By {s('the initial days')} I mean April",
        f"By my {s('own')} initial days I mean April",
        f"No, not that one. I meant {s('April')}",
        f"No, not that one. I meant {s('April')} June",
        f"{s('No, not that one.')} I meant April",
    ):
        say(mg, text)
        offer(mg, book)
    assert on_disk(ml, book) == {} or not any(on_disk(ml, book).values())
    assert book.counts()["corrections"] == 0


@pytest.mark.parametrize("name", ["foo_bar", "my_cool_project", "launch_v2 week", "snake__case"])
def test_a_name_with_underscores_in_it_is_left_as_it_is(mg, ml, book, name):
    say(mg, f"by {name} I mean April 2026")
    assert on_disk(ml, book) == {name: APR}
    for text in (name, f"_{name}_", f"**{name}**", f"the {name}"):
        assert say(mg, f"do you remember {text}?").target.key == APR, text
    say(mg, TEACH)
    assert say(mg, f"do you remember the {name.split()[0]}_two initial days?").target.key == DEC


@pytest.mark.parametrize("phrase", ["rock 'n' roll days", "summer of '69", "covid-19 days"])
def test_marks_that_belong_to_a_phrase_stay_in_it(mg, ml, book, phrase):
    say(mg, f"by the {phrase} I mean April 2026")
    assert on_disk(ml, book) == {phrase: APR}
    assert say(mg, f"do you remember the **{phrase}**?").target.key == APR


@pytest.mark.parametrize("line", ["* {}", "**{}", "{}_", "* {}\n* {}", "_{}*"])
def test_a_reply_whose_styling_was_not_finished_is_still_read(mg, line):
    reply = "I took that as December 2026."
    assert mg.selects_target(line.replace("{}", reply), month(2026, 12), CUE)


def test_a_name_with_underscores_can_be_answered_and_corrected(world, ml, book):
    world.tell("by foo_bar I mean April 2026")
    world.tell("do you remember _foo_bar_?", "**foo_bar** means _April 2026_.")
    assert book.counts()["picks"] == 1
    world.tell(LETS_HAVE_JUNE)
    assert on_disk(ml, book) == {"foo_bar": "2026-06"}


# ---- 33. what he cannot see in a word ------------------------------------------------

HIDDEN = [
    *"\u200b\u200c\u200d\u2060\ufeff\u00ad\u200e\u200f\u061c\u202e\u2066\u2069\u180e",
    "\U000e0061",
    "\u200b\u200d",
    "\x07",
    "\ue010",
    "\u034f",
    "\ufe0f",
    "\u0301",
    "\u3164",
    "\u115f",
]
HER_CUE = f"her {CUE}"


def split(word, by):
    return [word[:n] + by + word[n:] for n in range(1, len(word))]


@pytest.mark.parametrize("hidden", HIDDEN, ids=lambda c: "+".join(f"{ord(x):04x}" for x in c))
def test_a_word_he_cannot_read_himself_is_never_read_as_nobodys(mg, ml, book, hidden):
    say(mg, TEACH)
    say(mg, f'by "{HER_CUE}" I mean April 2026')
    say(mg, f"by {OUR_CUE} I mean May 2026")
    taught = on_disk(ml, book)
    assert taught == {CUE: DEC, HER_CUE: APR, OUR_CUE: "2026-05"}
    whose = [w for word in ("her", "my", "his", "their", "Bob's") for w in split(word, hidden)]
    whose += [f"her {w}" for w in split("own", hidden)] + [
        f"{w} very" for w in split("her", hidden)
    ]
    whose += [f"{word}{hidden}" for word in ("her", "my")] + [f"her{hidden} own", f"her {hidden}"]
    for one in whose:
        for ask in ("do you remember {} initial days?", "{} initial days", "so, {}\ninitial days"):
            turn = say(mg, ask.format(one))
            assert turn is None or turn.target is None or turn.target.key == APR, one
            assert turn is None or "December" not in (turn.status(()) or ""), one
    # And not as anybody else's either: "your initial days" are not ours.
    for days in (f"y{hidden}{OUR_CUE}", *(f"{one} {CUE}" for one in split("your", hidden))):
        turn = say(mg, f"do you remember {days}?")
        assert turn is None or turn.target is None, days
    for days in split(CUE, hidden):
        for one in ("the", "her", "my own"):
            say(mg, f"do you remember {one} {days}?")
            say(mg, "No, I meant June")
            say(mg, f"by {one} {days} I mean June 2026")
    left = on_disk(ml, book)
    assert not [c for cue in left for c in cue if unicodedata.category(c)[0] == "C"]
    assert left.get(HER_CUE) in (APR, "2026-06") and left[OUR_CUE] == "2026-05"


def test_every_character_that_only_formats_is_known(mg, book):
    every = [c for c in map(chr, range(sys.maxunicode + 1)) if unicodedata.category(c) == "Cf"]
    assert len(every) > 150
    say(mg, TEACH)
    for c in every:
        assert say(mg, f"do you remember h{c}er initial days?") is None, hex(ord(c))
        assert say(mg, f"do you remember {c}the initial{c} {c}days{c}?").target.key == DEC


@pytest.mark.parametrize(
    "whose", ["h\u0435r", "m\u0443", "\u043cy", "\u043eur", "Bob\u00b4s", "Bob\u02bcs"]
)
def test_letters_that_only_look_like_ours_do_not_hide_whose_they_are(mg, book, whose):
    say(mg, TEACH)
    for ask in ("do you remember {} initial days?", "{} initial days"):
        turn = say(mg, ask.format(whose))
        assert turn is None or turn.target is None


@pytest.mark.parametrize("mark", "\u2018\u2019\u201a\u201b\u02bc\u02bb\u2032\u00b4\uff07")
def test_every_way_of_writing_an_apostrophe_is_the_same_one(mg, ml, book, mark):
    say(mg, "by Bob's initial days I mean April 2026")
    assert say(mg, f"do you remember Bob{mark}s initial days?").target.key == APR
    say(mg, f"by Ann{mark}s initial days I mean May 2026")
    assert on_disk(ml, book) == {f"bob's {CUE}": APR, f"ann's {CUE}": "2026-05"}


@pytest.mark.parametrize(
    "text",
    [
        "h\u200ber... initial days",
        "the initial days\u200bish",
        "the initial days\u200b\u200bish",
        "~~the initial days~~",
        '~~"the initial days"~~',
    ],
)
def test_what_touches_his_phrase_or_runs_on_into_it_does(mg, book, text):
    say(mg, TEACH)
    assert say(mg, f"do you remember {text}?") is None


def test_a_phrase_that_says_whose_it_is_can_be_crossed_out_too(mg, book):
    say(mg, f"by {OWN_CUE} I mean May 2026")
    for text in (f"~~{OWN_CUE}~~", f'~~"{OWN_CUE}"~~'):
        assert say(mg, f"do you remember {text}?") is None


@pytest.mark.parametrize(
    "text",
    [
        "\ufeffdo you remember the initial days",
        "\u200edo you remember the initial days\u200e",
        "do you remember \u2068the initial days\u2069?",
        "do you remember the initial\u200b days?",
        "I miss h\u200ber. Initial days were good.",
        "h\u200ber house in the initial days",
        "\U0001f468\u200d\U0001f469\u200d\U0001f467 the initial days",
        "Jos\u00e9 and Bj\u00f8rn loved the initial days",
        "a caf\u00e9 in initial days",
        "he was on his own, the\ninitial days were hard",
    ],
)
def test_what_does_not_touch_his_phrase_does_not_hide_it(mg, book, text):
    say(mg, TEACH)
    assert say(mg, text).target.key == DEC


@pytest.mark.parametrize(
    "phrase", ["h\u200ber initial days", "m\ufeffy initial days", "_her_ initial days"]
)
def test_what_he_cannot_see_brings_no_meaning_to_the_brain(world, ml, book, phrase):
    world.tell(TEACH)
    world.tell(f'by "{HER_CUE}" I mean April 2026')
    taught = on_disk(ml, book)
    sent = world.tell(f"do you remember {phrase}?", TOOK)
    assert "refers to December" not in sent and "Provisional" not in sent
    world.tell(LETS_HAVE_JUNE)
    assert on_disk(ml, book) == taught


@pytest.mark.parametrize(
    "line", ["_a ", "a_ ", "*a ", "**a** ", "_a_ ", "h\u200ber ", "*_~`", "~a ", "`a* ", "\u200b"]
)
def test_a_message_full_of_styling_is_read_in_one_go(mg, line):
    from time import thread_time

    for text in ((line * 4096)[:4000] + f" her {CUE}", f"{line} her {CUE} " * 200):
        started = thread_time()
        said = mg._plain(text)
        assert mg._somebodys(said, CUE)
        mg._asked(said), mg._cue(said[:500])
        assert thread_time() - started < 0.05


# ---- 34. switched off while memory is being read --------------------------------------


@pytest.fixture(params=[True, False], ids=["living", "legacy"])
def reads(request, monkeypatch):
    """The recall branch of the brain, by whichever of its two readers: what it shows."""
    from core.brain import brain_loop
    from core.dispatcher.spec import SubstrateSource

    monkeypatch.setattr(brain_loop, "_living_recall_enabled", lambda *a, **k: request.param)
    source = SubstrateSource.TELEGRAM_SEMANTIC

    def read(mm, text, turn=None):
        extra = {} if turn is None else {"meaning_turn": turn}
        with patch.object(brain_loop, "_dispatcher_memory_manager", return_value=mm):
            run = brain_loop._dispatcher_recall_adapters(text, surface="telegram_surface", **extra)
            return [re.sub(r"(age|ago)[^>\n]*", "", b.text) for b in run[source](source)]

    return read


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("day", ["December 14", "April 2026"])
def test_switched_off_while_the_taught_days_are_read_they_are_not_used(
    mg, book, monkeypatch, reads, day, again
):
    """Held inside the reader, on another thread, as it can happen."""
    from threading import Event, Thread

    mm = life()
    say(mg, f"by the initial days I mean {day}")
    turn = say(mg, ASK)
    ordinary, bound = reads(mm, ASK), reads(mm, ASK, turn)
    assert bound != ordinary and "a quiet day of tuning recall" in "\n".join(ordinary)
    real, inside, go_on, shown = mm._absolute_date_recall, Event(), Event(), []

    def held(*args):
        rows = real(*args)
        inside.set()
        assert go_on.wait(20)
        return rows

    mm._absolute_date_recall = held
    reader = Thread(target=lambda: shown.append(reads(mm, ASK, turn)))
    reader.start()
    assert inside.wait(20)
    off_and_maybe_on(monkeypatch, mg, again)()
    go_on.set()
    reader.join(20)
    assert shown == [ordinary]
    assert turn.suppressed == () and turn.status(()) is None and turn.offered is None


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("living", [True, False], ids=["living", "legacy"])
def test_days_read_before_a_switch_off_do_not_reach_the_brain(
    world, mg, book, monkeypatch, living, again
):
    world.tell("by the initial days I mean December 14")
    mm, flip = world.memory, off_and_maybe_on(monkeypatch, mg, again)
    read = [("core.brain.brain_loop._living_recall_enabled", lambda *a, **k: living)]
    assert "a quiet day of tuning recall" not in world.tell(ASK, patches=read)
    mm._absolute_date_recall = after(mm._absolute_date_recall, flip)
    sent = world.tell(ASK, "I took that as December 14, 2026.", patches=read)
    assert "a quiet day of tuning recall" in sent and "core-covenant" in sent  # all of it
    assert "date_match" not in sent and "December 14, 2026" not in sent  # and no day singled out
    assert "refers to" not in sent
    assert book.counts()["picks"] == 0


@pytest.mark.parametrize("again", [False, True])
def test_switched_off_during_an_ordinary_recall_nothing_is_left_out(
    mg, book, monkeypatch, reads, again
):
    mm = mistaken(mg, book)
    turn, ordinary = say(mg, ASK), reads(mm, ASK)
    assert reads(mm, ASK, turn) != ordinary and turn.suppressed
    turn = say(mg, ASK)
    flip = off_and_maybe_on(monkeypatch, mg, again)
    for name in ("recall_for_telegram", "recall_for_telegram_living"):
        setattr(mm, name, after(getattr(mm, name), flip))
    assert reads(mm, ASK, turn) == ordinary and turn.suppressed == ()


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("lesson", ["no, not that one", "by the initial days I mean December 14"])
def test_switched_off_halfway_through_the_rows_nothing_is_left_out(
    mg, book, monkeypatch, lesson, again
):
    """The rows the body associates with are shaped too, row by row."""
    from memory import memory_manager

    offer(mg, book)
    say(mg, lesson)
    turn, rows = say(mg, ASK), life().recall_for_telegram(ASK)
    assert turn.shape(rows) != rows and turn.suppressed
    turn = say(mg, ASK)
    flip = off_and_maybe_on(monkeypatch, mg, again)
    monkeypatch.setattr(
        memory_manager, "memory_time_for_row", after(memory_manager.memory_time_for_row, flip)
    )
    assert turn.shape(rows) == rows and turn.suppressed == ()


def test_a_row_left_out_is_receipted_as_the_kind_it_would_have_been(mg, book, monkeypatch):
    from core.brain import brain_loop

    monkeypatch.setattr(brain_loop, "_living_recall_enabled", lambda *a, **k: True)
    mm = mistaken(mg, book)
    turn, kinds = say(mg, ASK), {i.durable_id: i.source_type for i in recall(mm, ASK)}
    recall(mm, ASK, turn)
    held = {row["item_id"]: row["source_type"] for row in turn.suppressed}
    assert held == {row: kinds[row] for row in ("x-reply", *DECEMBER)}


# ---- 35. letters that only look like ours --------------------------------------------

LOOKALIKES = {
    "her": ["h\u0435r", "\u04bber", "h\u0117\u0433", "\u029c\u1d07\u0280", "\u13bb\u0435\u1d26"],
    "my": ["m\u0443", "\u043cy", "\u043c\u0443", "\u1d0d\u028f"],
    "our": ["\u043eur", "o\u03c5r", "o\u028br", "\u03bfu\u0433", "\u1d0f\u1d1c\u0280"],
    "marked": ["h\u00e9r", "m\u00fd", "\u00f3ur", "\u0127er", "\u00f8ur", "h\u0131s", "th\u00eds"],
}
LOOKALIKE = [w for words in LOOKALIKES.values() for w in words]


@pytest.mark.parametrize("taught", [(CUE, HER_CUE), (HER_CUE, f"my {CUE}", OUR_CUE), (CUE,), ()])
@pytest.mark.parametrize("whose", LOOKALIKE, ids=ascii)
def test_no_phrase_is_ever_learned_in_letters_that_look_like_ours(world, ml, book, whose, taught):
    """The whole way: his question, what the brain was told, its answer, his correction, and
    what a process that starts now would find."""
    for cue in taught:
        world.tell(f'by "{cue}" I mean {"December" if cue == CUE else "April"} 2026')
    before = on_disk(ml, book)
    assert set(before) == set(taught)
    for said in (f"{whose} {CUE}", f"{whose} own {CUE}", f"{whose} very {CUE}"):
        sent = world.tell(f"Do you remember {said}?", "I took that as December 2026.")
        assert "refers to" not in sent and "Provisional" not in sent
        world.tell(LETS_HAVE_JUNE)
        world.tell(f'By "{said}" I mean June 2026')
    world.tell(f"By {whose} {CUE} I mean June 2026")
    assert on_disk(ml, book) == before and book.counts()["picks"] == 0


@pytest.mark.parametrize(
    "whose",
    [
        "my \u00f3wn",
        "our very o\u0175n",
        "her v\u00e9ry",
        "\u00edts",
        "th\u00e9ir",
        "y\u00f8ur",
        "h_\u00e9r",
        "my_\u00f3wn",
    ],
)
def test_no_word_that_says_whose_is_learned_with_an_accent(mg, ml, book, whose):
    assert say(mg, f"do you remember {whose} initial days?") is None
    say(mg, f'by "{whose} initial days" I mean April 2026')
    assert on_disk(ml, book) == {}


@pytest.mark.parametrize(
    "whose",
    [
        "\u092e\u0947\u0930\u0947",
        "\ub098\uc758",
        "\U0001f17c\U0001f188",
        "\ua4df\ua4ec",
        *LOOKALIKE,
    ],
)
def test_whose_he_said_in_another_alphabet_is_not_nobodys(mg, book, whose):
    """And nothing is offered in place of it: what the ledger could not be sure of stays so."""
    say(mg, TEACH)
    for text in ("do you remember {} initial days?", "{} initial days", "so, {} very initial days"):
        assert say(mg, text.format(whose)) is None


@pytest.mark.parametrize(
    "phrase",
    [
        "days in troms\u00f8",
        "\u0142\u00f3d\u017a week",
        "\u00e6r\u00f8 days",
        "jos\u00e9's first weeks",
        "\u043f\u0435\u0440\u0432\u044b\u0435 \u0434\u043d\u0438",
        "\u0936\u0941\u0930\u0941\u0906\u0924\u0940 \u0926\u093f\u0928",
        "\u0926\u093f\u0935\u093e\u0932\u0940 days",
        "\u6700\u521d\u306e\u65e5\u3005",
        "\u30b5\u30fc\u30d0\u30fc\u306e\u65e5",
        "our \U0001f1ee\U0001f1f3 days",
    ],
)
def test_a_phrase_can_be_in_any_language(mg, ml, book, phrase):
    say(mg, f'by "{phrase}" I mean April 2026')
    assert on_disk(ml, book) == {phrase: APR}
    assert say(mg, f"do you remember {phrase}?").target.key == APR
    assert say(mg, f"so, {phrase} again").target.key == APR
    said = f"{phrase.split()[-1]} {phrase}"  # among others of its own language
    assert say(mg, said).target.key == APR


def test_an_accent_does_not_make_a_name_uncertain(mg, book):
    say(mg, TEACH)
    turn = say(mg, "do you remember Jos\u00e9's initial days?")
    turn.status([item("2026-12-20")])
    assert turn.cue == "jos\u00e9's initial days" and turn.offered.key == DEC


@pytest.mark.parametrize(
    "phrase",
    [
        "initi\u0430l days",
        "g\u03bfa trip",
        "t\u30b7\u30e3\u30c4 days",
        "\u0434\u0430\u0447\u0430 days",
    ],
)
def test_a_phrase_with_letters_of_two_alphabets_is_not_kept(mg, ml, book, phrase):
    for text in (f'by "{phrase}" I mean April 2026', f"by the {phrase} I mean April 2026"):
        say(mg, text)
    turn = say(mg, f"do you remember the {phrase}?")
    assert turn is None and on_disk(ml, book) == {}


# ---- 36. what looks like a space and is not one he types ------------------------------

TYPED = " \t\n\r\u00a0"
EVERY = [chr(n) for n in range(sys.maxunicode + 1)]
UNTYPED = [c for c in EVERY if unicodedata.category(c) in ("Cc", "Cf", "Zs", "Zl", "Zp")]
UNTYPED = [c for c in UNTYPED if c not in TYPED]


def test_no_character_between_his_letters_makes_a_word_nobodys(mg, ml, book):
    assert len(UNTYPED) > 230 and {"\x1c", "\x85", "\u2007", "\u2028", "\u3000"} < set(UNTYPED)
    say(mg, TEACH)
    say(mg, f'by "{HER_CUE}" I mean April 2026')
    taught = on_disk(ml, book)
    for c in UNTYPED:
        for word in ("her", "my", "our"):
            for one in split(word, c):
                turn = say(mg, f"do you remember {one} initial days?")
                assert turn is None, ascii(one)
        turn = say(mg, f"do you remember her{c}initial days?")
        assert turn is None or turn.target is None or turn.target.key == APR, ascii(c)
        assert say(mg, LETS_HAVE_JUNE) is None
        assert mg._cue(f"h{c}er initial days") is None, ascii(c)  # whoever hands it over
    assert on_disk(ml, book) == taught and book.counts()["picks"] == 0


@pytest.mark.parametrize("bare", [True, False])
@pytest.mark.parametrize(
    "c", ["\x00", "\x0b", "\x1c", "\x85", "\u2007", "\u202f", "\u2028", "\u3000"]
)
def test_a_word_broken_by_what_he_cannot_see_is_never_learned(world, ml, book, c, bare):
    if bare:
        world.tell(TEACH)
    world.tell(f'by "{HER_CUE}" I mean April 2026')
    taught = on_disk(ml, book)
    for one in (*split("her", c), *split("my", c), *split("our", c)):
        sent = world.tell(f"Do you remember {one} initial days?", "I took that as December 2026.")
        assert "refers to" not in sent and "Provisional" not in sent
        world.tell(LETS_HAVE_JUNE)
        world.tell(f'By "{one} initial days" I mean June 2026')
    assert on_disk(ml, book) == taught and book.counts()["picks"] == 0


@pytest.mark.parametrize(
    "c", ["\x1c", "\x0b", "\u2007", "\u202f", "\u2028", "\u3000", *"\u115f\u1160\u2800\u3164\uffa0"]
)
def test_beside_a_word_it_changes_nothing(mg, book, c):
    say(mg, TEACH)
    say(mg, f'by "{HER_CUE}" I mean April 2026')
    for text in (
        "{c}{ask}?{c}",
        "good morning!{c}{ask}?",
        "maez,{c}{ask}",
        "ok {c}{c} {ask}",
        "({c}{ask})",
    ):
        assert say(mg, text.format(c=c, ask=ASK.rstrip("?"))).target.key == DEC, text
    assert say(mg, f"so {c}initial{c} days{c}!").target.key == DEC
    for text in (f"her{c} {CUE}", f"her {c}{CUE}", f"'her'{c}{CUE}", f"her,{c}{CUE}"):
        turn = say(mg, f"do you remember {text}?")
        assert turn is None or turn.target is None or turn.target.key == APR, ascii(text)


@pytest.mark.parametrize("space", [" ", "\t", "\n", "\r", "\r\n", "\u00a0", "  "])
def test_a_space_he_types_is_a_space(mg, book, space):
    say(mg, TEACH)
    say(mg, f'by "{HER_CUE}" I mean April 2026')
    assert say(mg, f"do you remember the{space}initial{space}days?").target.key == DEC
    assert say(mg, f"do you remember her{space}initial{space}days?").target.key == APR
    assert say(mg, f"do you remember his{space}initial days?") is None or space not in " \u00a0"


@pytest.mark.parametrize("space", ["\u202f", "\u2009", "\u2007", "\u3000"])
def test_maez_may_write_whatever_space_it_likes(mg, space):
    """Every form its reply can have says all of it, so there no broken word goes unseen."""
    said = month(2026, 12)
    for reply in ("I took that as December 2026.", "The initial days means December 2026."):
        assert mg.selects_target(reply.replace(" ", space), said, CUE)
    for whose in (f"h{space}er", f"o{space}ur", f"her{space}", "h\u0435r", "\u043c\u0443"):
        assert not mg.selects_target(f"{whose} initial days means December 2026.", said, CUE)
