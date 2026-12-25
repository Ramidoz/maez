"""Step 3B-1: content-free, zero-weight span bookmarks beside the meaning ledger.

A ``SpanAdvice`` points at a half-open character span of an immutable Layer-0
raw document by (raw_turn_id, offsets, SHA-256). It stores no owner text and
has no effect on standing (ADR 0019/0024/0039; append-only life). Bookmarks
live in their own append-only table, ``span_advice_events``, inside the same
0600 ``meaning_ledger.db``; ``meaning_events`` and its sequence never see them.
Every database here lives under ``tmp_path``.
"""

from contextlib import closing
from dataclasses import FrozenInstanceError, asdict, fields, replace
from functools import cache
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "core/plastic/meaning_ledger.py"
CUE = "initial days"
RAW = "We met in the initial days, before the move. Not June — it was April."
START, END = RAW.index("Not June"), RAW.index(" it was")
SPAN = RAW[START:END]
SHA = hashlib.sha256(SPAN.encode("utf-8")).hexdigest()
WHEN = "2026-12-25T10:00:00+00:00"
SCOPE = dict(speaker_id="owner", surface="telegram", chat_id="chat-1")

# The schema every meaning_ledger.db had before Step 3 (commit 40d807c1).
PRE_STEP3_SCHEMA = """
CREATE TABLE IF NOT EXISTS meaning_events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK(kind IN ('pick_receipt','owner_correction','advice')),
    payload TEXT NOT NULL,
    recorded_at REAL NOT NULL
);
CREATE TRIGGER IF NOT EXISTS meaning_no_update BEFORE UPDATE ON meaning_events
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS meaning_no_delete BEFORE DELETE ON meaning_events
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
-- Another connection can disable recursive delete triggers on REPLACE.
CREATE TRIGGER IF NOT EXISTS meaning_no_replace BEFORE INSERT ON meaning_events
    WHEN EXISTS(SELECT 1 FROM meaning_events WHERE seq=NEW.seq OR event_id=NEW.event_id)
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""


@cache
def leaf():
    # Import the standalone leaf without core.plastic's heavy initializer.
    spec = importlib.util.spec_from_file_location("_test_span_meaning", SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def span(eid="span-1", **changes):
    base = leaf().SpanAdvice(
        event_id=eid,
        speaker_id="owner",
        surface="telegram",
        chat_id="chat-1",
        raw_turn_id="raw-42",
        span_start=START,
        span_end=END,
        span_sha256=SHA,
        recorded_at=WHEN,
    )
    return replace(base, **changes)


def month(n):
    end = {3: 31, 4: 30}[n]
    prefix = f"2026-{n:02d}"
    return leaf().TargetRef("month", prefix, prefix + "-01", f"{prefix}-{end}", "America/Chicago")


def correct(book, eid, op="confirm", **kw):
    event = leaf().CorrectionEvent(eid, "owner", "standing", CUE, op, **kw)
    return book.record_correction(event, owner_authenticated=True)


@pytest.fixture
def book(tmp_path):
    return leaf().MeaningLedger(db_path=tmp_path / "private" / "meaning.db")


def hard_rows(path):
    with closing(sqlite3.connect(path)) as con:
        return con.execute("SELECT seq,event_id,kind FROM meaning_events").fetchall()


def span_rows(path):
    with closing(sqlite3.connect(path)) as con:
        return con.execute("SELECT seq,event_id,payload FROM span_advice_events").fetchall()


def table_sql(path, name):
    with closing(sqlite3.connect(path)) as con:
        row = con.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        return None if row is None else row[0]


def inject(path, event_id, payload, *, event_id_sql="?", payload_sql="?"):
    """Forge a row the way a foreign writer could, bypassing every validator.

    ``*_sql`` replace a bound parameter with a raw SQL expression, for bytes
    the Python driver would never write itself (such as invalid UTF-8 TEXT).
    """
    params = tuple(v for v, e in ((event_id, event_id_sql), (payload, payload_sql)) if "?" in e)
    with closing(sqlite3.connect(path, isolation_level=None)) as con:
        con.execute(
            "INSERT INTO span_advice_events(event_id,payload,recorded_at) "
            f"VALUES({event_id_sql},{payload_sql},0)",
            params,
        )


def ids(advices):
    return [e.event_id for e in advices]


# --- shape -------------------------------------------------------------------


def test_span_advice_is_a_frozen_content_free_pointer():
    m = leaf()
    assert [f.name for f in fields(m.SpanAdvice)] == [
        "event_id",
        "speaker_id",
        "surface",
        "chat_id",
        "raw_turn_id",
        "span_start",
        "span_end",
        "span_sha256",
        "recorded_at",
        "advisor_id",
        "prior_exchange_id",
        "relation",
        "evidential_weight",
    ]
    event = span()
    assert (event.advisor_id, event.prior_exchange_id, event.relation) == (
        "intake_faculty",
        None,
        "qualify",
    )
    assert event.evidential_weight == 0.0
    with pytest.raises(FrozenInstanceError):
        event.span_start = 0


def test_advisor_id_defaults_to_the_intake_faculty(book):
    m = leaf()
    event = m.SpanAdvice(
        event_id="d",
        speaker_id="owner",
        surface="telegram",
        chat_id="chat-1",
        raw_turn_id="raw-1",
        span_start=0,
        span_end=1,
        span_sha256=SHA,
        recorded_at=WHEN,
    )
    assert event.advisor_id == "intake_faculty"
    assert book.record_span_advice(event) == 1
    assert book.span_advices(**SCOPE)[0].advisor_id == "intake_faculty"


# --- recording and reading -----------------------------------------------------


def test_record_and_read_scoped_newest_first_with_limit(book):
    seqs = [book.record_span_advice(span(f"s{i}", span_end=END - i)) for i in range(4)]
    assert seqs == [1, 2, 3, 4]
    book.record_span_advice(span("other-chat", chat_id="chat-2"))
    book.record_span_advice(span("other-surface", surface="web"))
    got = book.span_advices(**SCOPE)
    assert ids(got) == ["s3", "s2", "s1", "s0"]
    assert got[-1] == span("s0", span_end=END)
    assert type(got) is tuple
    assert ids(book.span_advices(**SCOPE, limit=2)) == ["s3", "s2"]
    assert ids(book.span_advices(**SCOPE | dict(surface="web"))) == ["other-surface"]
    assert book.span_advices(**SCOPE | dict(chat_id="nope")) == ()
    assert book.span_advices(**SCOPE, limit=0) == ()
    # The default limit is eight.
    for i in range(10):
        book.record_span_advice(span(f"many{i}", chat_id="busy"))
    busy = book.span_advices(**SCOPE | dict(chat_id="busy"))
    assert ids(busy) == [f"many{i}" for i in range(9, 1, -1)]
    # A returned tuple is a copy; later writes never change it.
    book.record_span_advice(span("later", chat_id="busy"))
    assert ids(busy)[0] == "many9"


def test_foreign_speaker_reads_empty_and_cannot_write(book):
    book.record_span_advice(span())
    assert book.span_advices(**SCOPE | dict(speaker_id="other")) == ()
    with pytest.raises(ValueError):
        book.record_span_advice(span("x", speaker_id="other"))
    other = leaf().MeaningLedger(db_path=book.db_path, speaker_id="other")
    assert other.span_advices(**SCOPE) == ()
    assert other.span_advices(**SCOPE | dict(speaker_id="other")) == ()
    other.record_span_advice(span("theirs", speaker_id="other"))
    book.rebuild_from_ledger()
    assert ids(book.span_advices(**SCOPE)) == ["span-1"]
    # A valid row for another speaker is not ours, and it is not corrupt.
    assert book.corrupt_span_advice_count == other.corrupt_span_advice_count == 0


@pytest.mark.parametrize(
    "kw",
    [
        dict(speaker_id=""),
        dict(surface=" "),
        dict(chat_id="a\0b"),
        dict(speaker_id=None),
        dict(limit=-1),
        dict(limit=True),
        dict(limit=1.0),
    ],
)
def test_reader_rejects_malformed_arguments(book, kw):
    with pytest.raises(ValueError):
        book.span_advices(**SCOPE | kw)


# --- validation ----------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        dict(evidential_weight=1.0),
        dict(evidential_weight=-0.1),
        dict(evidential_weight="0"),
        dict(evidential_weight=False),
        dict(evidential_weight=None),
        dict(span_start=-1),
        dict(span_end=START),
        dict(span_end=START - 1),
        dict(span_start=True, span_end=5),
        dict(span_start=0, span_end=True),
        dict(span_start=1.0),
        dict(span_end=float(END)),
        dict(span_start="1"),
        dict(span_sha256=SHA.upper()),
        dict(span_sha256=SHA[:-1]),
        dict(span_sha256=SHA + "0"),
        dict(span_sha256=SHA + "\n"),
        dict(span_sha256="g" * 64),
        dict(span_sha256=""),
        dict(advisor_id="other-shell"),
        dict(advisor_id=""),
        dict(event_id=""),
        dict(event_id=" "),
        dict(surface=""),
        dict(chat_id="\0"),
        dict(raw_turn_id=""),
        dict(raw_turn_id=None),
        dict(recorded_at=""),
        dict(recorded_at="yesterday"),
        dict(recorded_at="2026-12-25T10:00:00"),
        dict(recorded_at="2026-12-25T10:00:00-06:00"),
        dict(recorded_at="2026-12-25X10:00:00+00:00"),
        dict(recorded_at="2026-12-25 10:00:00+00:00"),
        dict(recorded_at="2026-12-25T24:00:00Z"),
        dict(recorded_at="2026-12-25T10:00:00+00:00\n"),
        dict(recorded_at="20261225T100000Z"),
        dict(recorded_at="2026-02-30T10:00:00Z"),
        dict(relation="confirm"),
        dict(relation=""),
        dict(prior_exchange_id=""),
        dict(prior_exchange_id=" "),
        dict(prior_exchange_id=7),
        dict(speaker_id="other"),
    ],
)
def test_invalid_span_advice_is_refused_and_leaves_no_row(book, changes):
    with pytest.raises(ValueError):
        book.record_span_advice(span(**changes))
    assert span_rows(book.db_path) == [] and hard_rows(book.db_path) == []
    assert book.rebuild_from_ledger() == 0


def test_only_span_advice_objects_are_accepted(book):
    m = leaf()
    advice = m.AdviceEvent("a", "intake_faculty", "owner", "standing", CUE, None, "a" * 64)
    with pytest.raises(ValueError):
        book.record_span_advice(advice)
    with pytest.raises(ValueError):
        book.record_span_advice(span().__dict__)


@pytest.mark.parametrize("relation", ["reject", "qualify", "replace"])
def test_every_relation_and_prior_exchange_round_trip(book, relation):
    book.record_span_advice(
        span(relation=relation, prior_exchange_id="turn-7", evidential_weight=0)
    )
    (got,) = book.span_advices(**SCOPE)
    assert got.relation == relation and got.prior_exchange_id == "turn-7"
    assert got.evidential_weight == 0.0 and type(got.evidential_weight) is float
    assert (got.span_start, got.span_end, got.span_sha256) == (START, END, SHA)


@pytest.mark.parametrize(
    "when", ["2026-12-25T10:00:00Z", "2026-12-25T10:00:00.123456+00:00", "2026-12-25T10:00:00.5Z"]
)
def test_extended_utc_timestamps_are_accepted(book, when):
    assert book.record_span_advice(span(recorded_at=when)) == 1


# --- append-only, idempotent, private -------------------------------------------


def test_idempotent_replay_and_conflicting_payload(book):
    assert book.record_span_advice(span()) == 1
    assert book.record_span_advice(span()) == 1
    with pytest.raises(ValueError, match="conflicting"):
        book.record_span_advice(span(span_end=END - 1))
    with pytest.raises(ValueError, match="conflicting"):
        book.record_span_advice(span(relation="reject"))
    assert [r[:2] for r in span_rows(book.db_path)] == [(1, "span-1")]


def test_event_id_is_unique_across_both_tables(book):
    m = leaf()
    correct(book, "owned", binds=month(4))
    book.record_span_advice(span("marked"))
    with pytest.raises(ValueError, match="already used by meaning_events"):
        book.record_span_advice(span("owned"))
    advice = m.AdviceEvent("marked", "x", "owner", "standing", CUE, None, "a" * 64)
    with pytest.raises(ValueError, match="already used by span_advice"):
        book.record_advice(advice)
    with pytest.raises(ValueError, match="already used by span_advice"):
        correct(book, "marked", binds=month(3))
    # A bookmark id stored as BLOB by a foreign writer still occupies the id.
    inject(book.db_path, "blobbed", json.dumps(_good("blobbed")), event_id_sql="CAST(? AS BLOB)")
    with pytest.raises(ValueError, match="already used by span_advice"):
        correct(book, "blobbed", binds=month(3))
    # Same-table idempotent replay is untouched in both tables.
    assert correct(book, "owned", binds=month(4)) == 1
    assert book.record_span_advice(span("marked")) == 1
    assert hard_rows(book.db_path) == [(1, "owned", "owner_correction")]
    assert [r[1] for r in span_rows(book.db_path)] == ["marked", b"blobbed"]
    assert book.resolve(CUE).target == month(4) and book.snapshot().ledger_seq == 1


def test_a_blob_stored_hard_event_id_still_blocks_a_bookmark(book):
    # Mirror of the BLOB check above: a foreign writer stored a hard id as BLOB.
    with closing(sqlite3.connect(book.db_path, isolation_level=None)) as con:
        con.execute(
            "INSERT INTO meaning_events(event_id,kind,payload,recorded_at)"
            " VALUES(CAST(? AS BLOB),'advice','{}',0)",
            ("hard-blob",),
        )
    with pytest.raises(ValueError, match="already used by meaning_events"):
        book.record_span_advice(span("hard-blob"))
    assert span_rows(book.db_path) == []


def test_a_text_and_a_blob_row_with_one_decoded_id_yield_one_bookmark(book):
    book.record_span_advice(span("dup"))
    # TEXT 'dup' and BLOB 'dup' are distinct to UNIQUE, but one logical id.
    inject(book.db_path, "dup", json.dumps(_good("dup")), event_id_sql="CAST(? AS BLOB)")
    with pytest.raises(ValueError, match="conflicting"):
        book.record_span_advice(span("blobbed-only", event_id="dup", relation="reject"))
    reopened = leaf().MeaningLedger(db_path=book.db_path)
    assert ids(reopened.span_advices(**SCOPE)) == ["dup"]
    assert reopened.corrupt_span_advice_count == 1


def test_duplicate_text_ids_in_a_forged_table_yield_one_bookmark(tmp_path):
    # CREATE TABLE IF NOT EXISTS keeps a forger's table, even one without UNIQUE.
    path = tmp_path / "forged.db"
    good = json.dumps(_good("twice"), sort_keys=True)
    with closing(sqlite3.connect(path, isolation_level=None)) as con:
        con.execute(
            "CREATE TABLE span_advice_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,"
            " event_id TEXT NOT NULL, payload TEXT NOT NULL, recorded_at REAL NOT NULL)"
        )
        con.execute(f"PRAGMA user_version={leaf().SCHEMA_VERSION}")
        for _ in range(2):
            con.execute(
                "INSERT INTO span_advice_events(event_id,payload,recorded_at) VALUES(?,?,0)",
                ("twice", good),
            )
    book = leaf().MeaningLedger(db_path=path)
    assert ids(book.span_advices(**SCOPE)) == ["twice"]
    assert book.corrupt_span_advice_count == 1
    correct(book, "c1", binds=month(4))
    assert book.resolve(CUE).state == "BOUND"


def test_span_table_is_append_only_in_the_same_private_file(book):
    book.record_span_advice(span())
    with closing(sqlite3.connect(book.db_path, isolation_level=None)) as con:
        for sql in (
            "UPDATE span_advice_events SET payload='{}'",
            "DELETE FROM span_advice_events",
            "INSERT OR REPLACE INTO span_advice_events SELECT * FROM span_advice_events",
            "INSERT OR REPLACE INTO span_advice_events "
            "SELECT NULL,event_id,payload,recorded_at FROM span_advice_events",
            "INSERT OR REPLACE INTO span_advice_events "
            "SELECT seq,'new',payload,recorded_at FROM span_advice_events",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(sql)
        triggers = {
            name
            for (name,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='span_advice_events'"
            )
        }
    assert triggers == {"span_advice_no_update", "span_advice_no_delete", "span_advice_no_replace"}
    assert len(span_rows(book.db_path)) == 1
    assert sorted(
        p.name for p in book.db_path.parent.iterdir() if p.suffix in (".db", ".lock")
    ) == [
        "meaning.db",
        "meaning.lock",
    ]
    for path in (book.db_path, book.db_path.with_suffix(".lock")):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_payload_is_exactly_the_pointer(book):
    book.record_span_advice(span(prior_exchange_id="turn-7"))
    ((seq, event_id, raw),) = span_rows(book.db_path)
    payload = json.loads(raw)
    # No derived or quoted field. The ledger never receives the raw text.
    assert (seq, event_id) == (1, "span-1")
    assert payload == asdict(span(prior_exchange_id="turn-7"))
    assert set(payload) == {f.name for f in fields(leaf().SpanAdvice)}


# --- the hard meaning ledger is untouched ---------------------------------------


def test_meaning_events_schema_and_rows_never_see_spans(book, tmp_path):
    old = tmp_path / "pre.db"
    with closing(sqlite3.connect(old, isolation_level=None)) as con:
        con.executescript(PRE_STEP3_SCHEMA)
    # A fresh database's hard table is byte-identical to the pre-Step-3 one,
    # so a process running older code reads it exactly as before.
    assert table_sql(book.db_path, "meaning_events") == table_sql(old, "meaning_events")
    correct(book, "c1", binds=month(4))
    for i in range(3):
        book.record_span_advice(span(f"s{i}"))
    assert hard_rows(book.db_path) == [(1, "c1", "owner_correction")]


def test_pre_step3_database_accepts_span_advice_on_open(tmp_path):
    m = leaf()
    path = tmp_path / "v1.db"
    with closing(sqlite3.connect(path, isolation_level=None)) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(PRE_STEP3_SCHEMA + f"PRAGMA user_version={m.SCHEMA_VERSION};")
    before = table_sql(path, "meaning_events")
    assert table_sql(path, "span_advice_events") is None
    book = m.MeaningLedger(db_path=path)
    correct(book, "c1", binds=month(4))
    assert book.record_span_advice(span()) == 1
    assert ids(book.span_advices(**SCOPE)) == ["span-1"]
    assert table_sql(path, "meaning_events") == before
    assert hard_rows(path) == [(1, "c1", "owner_correction")]
    reopened = m.MeaningLedger(db_path=path)
    assert reopened.resolve(CUE).target == month(4)
    assert ids(reopened.span_advices(**SCOPE)) == ["span-1"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_span_advice_alone_leaves_resolution_none(book):
    book.record_span_advice(span(relation="reject"))
    book.record_span_advice(span("s2", relation="replace"))
    snap = book.snapshot()
    assert snap.ledger_seq == 0 and dict(snap.entries) == {}
    for query in (CUE, "do you remember the initial days?", SPAN):
        assert book.resolve(query).state == "NONE"
    assert book.resolve(CUE, [month(3)]).target == month(3)
    assert book.counts() == dict(bindings=0, corrections=0, picks=0, advice=0, rejected_cues=0)
    assert book.rebuild_from_ledger() == 0


def test_hard_ledger_seq_is_literally_unchanged_by_spans(book, tmp_path):
    twin = leaf().MeaningLedger(db_path=tmp_path / "twin.db")
    for b in (book, twin):
        correct(b, "c1", binds=month(4))
    book.record_span_advice(span(relation="reject"))
    book.record_span_advice(span("s2", relation="replace"))
    for b in (book, twin):
        assert correct(b, "c2", "reject", rejects=(month(3),)) == 2
    assert book.snapshot() == twin.snapshot() and book.snapshot().ledger_seq == 2
    for query in (CUE, SPAN):
        assert book.resolve(query, [month(3), month(4)]) == twin.resolve(
            query, [month(3), month(4)]
        )
    assert book.resolve(CUE).state == "BOUND" and book.resolve(CUE).target == month(4)
    assert book.counts() == twin.counts()
    # A bookmark committed after a correction does not republish the snapshot.
    before = book.snapshot()
    book.record_span_advice(span("s3"))
    assert book.snapshot() is before
    assert book.rebuild_from_ledger() == twin.rebuild_from_ledger() == 2


# --- a corrupt bookmark never disables standing ----------------------------------


def _good(eid="bad"):
    return asdict(span(eid))


def corrupt(name):
    good = _good()
    return {
        "not-json": "{",
        "not-object": "[]",
        "deep-nesting": "[" * 200_000 + "]" * 200_000,
        "number": 7,
        "blob": b"\x00\xff",
        "missing-field": json.dumps({k: v for k, v in good.items() if k != "span_sha256"}),
        "extra-text-field": json.dumps(good | {"text": "Not June"}),
        "weighted": json.dumps(good | {"evidential_weight": 1.0}),
        "empty-speaker": json.dumps(good | {"speaker_id": ""}),
        "reversed-span": json.dumps(good | {"span_start": 9, "span_end": 3}),
        "upper-sha": json.dumps(good | {"span_sha256": SHA.upper()}),
        "wrong-advisor": json.dumps(good | {"advisor_id": "model"}),
        # SQL event_id "bad", but the payload claims to be "good-1": a duplicate logical id.
        "id-mismatch": json.dumps(_good("good-1")),
    }[name]


CORRUPT = (
    "not-json",
    "not-object",
    "deep-nesting",
    "number",
    "blob",
    "missing-field",
    "extra-text-field",
    "weighted",
    "empty-speaker",
    "reversed-span",
    "upper-sha",
    "wrong-advisor",
    "id-mismatch",
)


# TEXT that is not UTF-8 fails inside the driver's row fetch, before any decoder.
BAD_UTF8 = {
    "bad-utf8-payload": dict(payload_sql="CAST(x'7bff7d' AS TEXT)"),
    "bad-utf8-event-id": dict(event_id_sql="CAST(x'6261ff64' AS TEXT)"),
    # Our writer stores TEXT only; a BLOB in either column is foreign.
    "blob-event-id": dict(event_id_sql="CAST(? AS BLOB)"),
    "blob-payload-valid-json": dict(payload_sql="CAST(? AS BLOB)"),
}


@pytest.mark.parametrize("name", CORRUPT + tuple(BAD_UTF8))
def test_corrupt_span_row_is_quarantined_and_never_breaks_standing(book, name):
    m = leaf()
    assert book.corrupt_span_advice_count == 0
    correct(book, "c1", binds=month(4))
    book.record_span_advice(span("good-1"))
    if name in BAD_UTF8:
        inject(book.db_path, "bad", json.dumps(_good()), **BAD_UTF8[name])
    else:
        inject(book.db_path, "bad", corrupt(name))
    # Live writes, reads and the next bookmark all keep working.
    assert correct(book, "c2", "reject", rejects=(month(3),)) == 2
    assert book.resolve(CUE).state == "BOUND" and book.resolve(CUE).target == month(4)
    assert book.record_span_advice(span("good-2")) == 3
    assert book.corrupt_span_advice_count == 1
    assert ids(book.span_advices(**SCOPE)) == ["good-2", "good-1"]
    # The corrupt row's id stays occupied; it can never be overwritten.
    if name != "bad-utf8-event-id":
        with pytest.raises(ValueError, match="conflicting"):
            book.record_span_advice(span("bad"))
    # Restart and rebuild quarantine it again, counted once.
    reopened = m.MeaningLedger(db_path=book.db_path)
    assert reopened.snapshot() == book.snapshot()
    assert reopened.corrupt_span_advice_count == 1
    assert reopened.span_advices(**SCOPE) == book.span_advices(**SCOPE)
    assert book.rebuild_from_ledger() == 2 and book.corrupt_span_advice_count == 1
    assert correct(reopened, "c3", "retract", retracts_seq=2) == 3
    assert reopened.resolve(CUE).state == "BOUND" and not reopened.resolve(CUE).rejected


# --- restart and cold replay ------------------------------------------------------


def test_restart_replays_snapshot_and_spans(book):
    correct(book, "c1", binds=month(4))
    for i in range(3):
        book.record_span_advice(span(f"s{i}", prior_exchange_id=f"turn-{i}"))
    expected = book.span_advices(**SCOPE)
    reopened = leaf().MeaningLedger(db_path=book.db_path)
    assert reopened.snapshot() == book.snapshot()
    assert reopened.span_advices(**SCOPE) == expected
    assert book.rebuild_from_ledger() == 1
    assert book.span_advices(**SCOPE) == expected


def test_cold_isolated_replay_without_any_model(book):
    correct(book, "c1", binds=month(4))
    book.record_span_advice(span("s0", relation="reject", prior_exchange_id="turn-1"))
    book.record_span_advice(span("s1"))
    inject(book.db_path, "forged", json.dumps(_good("forged") | {"evidential_weight": 1.0}))
    warm = [
        [e.event_id, e.raw_turn_id, e.span_start, e.span_end, e.span_sha256, e.relation]
        for e in book.span_advices(**SCOPE)
    ]
    script = """
import sys,importlib.util,json
spec=importlib.util.spec_from_file_location("cold",sys.argv[1])
m=importlib.util.module_from_spec(spec);sys.modules["cold"]=m;spec.loader.exec_module(m)
book=m.MeaningLedger(db_path=sys.argv[2])
spans=book.span_advices(speaker_id="owner",surface="telegram",chat_id="chat-1")
r=book.resolve("initial days")
heavy={"torch","numpy","transformers","core","core.plastic","core.plastic.bridge","core.memory"}
assert not set(sys.modules).intersection(heavy), set(sys.modules).intersection(heavy)
print(json.dumps(dict(
    spans=[[e.event_id,e.raw_turn_id,e.span_start,e.span_end,e.span_sha256,e.relation]
           for e in spans],
    state=r.state, key=r.target.key, seq=r.ledger_seq, head=book.rebuild_from_ledger(),
    corrupt=book.corrupt_span_advice_count)))
"""
    out = subprocess.check_output(
        [sys.executable, "-I", "-S", "-B", "-c", script, str(SOURCE), str(book.db_path)],
        text=True,
    )
    assert json.loads(out) == dict(
        spans=warm, state="BOUND", key="2026-04", seq=1, head=1, corrupt=1
    )
