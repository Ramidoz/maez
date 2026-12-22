"""Meaning is acquired from authenticated corrections. All databases here are disposable."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import FrozenInstanceError, replace
import fcntl
from functools import cache
import importlib.util
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "core/plastic/meaning_ledger.py"
CUE = "initial days"
STANDING = "standing"
HERE = "occasion:launch"


@cache
def leaf():
    # Import the actual leaf without executing core.plastic's heavy initializer.
    assert SOURCE.is_file(), "the standalone correction-grounded meaning ledger is missing"
    spec = importlib.util.spec_from_file_location("_test_meaning", SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def month(n):
    end = {3: 31, 4: 30, 6: 30}[n]
    prefix = f"2026-{n:02d}"
    return leaf().TargetRef("month", prefix, prefix + "-01", f"{prefix}-{end}", "America/Chicago")


def correction(eid, op="confirm", *, who="owner", scope=STANDING, cue=CUE, **fields):
    return leaf().CorrectionEvent(eid, who, scope, cue, op, **fields)


def correct(book, eid, op="confirm", **kw):
    return book.record_correction(correction(eid, op, **kw), owner_authenticated=True)


def pick(eid="pick", **changes):
    return replace(
        leaf().PickReceipt(
            eid,
            "owner",
            STANDING,
            CUE,
            month(3),
            alternatives=(month(6),),
            delivered_ids=("evidence",),
            exchange_ids=("turn-1", "turn-2"),
            reply_digest="a" * 64,
            advice=({"confidence": 1.0, "suggested": "June"},),
        ),
        **changes,
    )


def advice(eid="advice", **kw):
    return leaf().AdviceEvent(eid, "other-shell", "owner", STANDING, CUE, month(3), "a" * 64, **kw)


@pytest.fixture
def book(tmp_path):
    return leaf().MeaningLedger(db_path=tmp_path / "private" / "meaning.db")


def test_cue_matching():
    m = leaf()
    assert (m.SCHEMA_VERSION, m.CUE_NORM_VERSION) == (1, 1)
    assert m.cue_key("  “FOO’s  CAFe\u0301-STRAßE!”  ") == "foo’s café-strasse"
    assert m.cue_key(" 'can't' / A-B. ") == "can't' / a-b"
    for bad in ("", "  ", " .?! ", "a\0b", "x" * 513, 1, None):
        with pytest.raises(ValueError):
            m.cue_key(bad)
    choices = ["days", "initial days", "initial", "a+b", "birth", "new days", "café"]
    q = "Birthday, in the INITIAL  DAYS A+B, new days and CAFÉ. Initial days."
    assert (
        m.match_cues(q, choices)
        == m.match_cues(q, reversed(choices))
        == (CUE, "a+b", "new days", "café")
    )
    assert m.match_cues("abcx caféine aaab", ["abc", "café", "a+b"]) == ()
    assert m.match_cues("a b c d", ["a b", "b c d"]) == ("b c d",)
    assert m.match_cues("x " * 600 + "Birth", ["birth"]) == ("birth",)
    assert m.match_cues("", choices) == ()
    # The first "go go" overlaps a longer cue, the second is independent.
    assert m.match_cues("ready go go go", ["ready go", "go go"]) == ("ready go", "go go")


@pytest.mark.parametrize(
    "args",
    [
        ("month", "bad"),
        ("day", "d", "2026-02-30", "2026-02-30", "UTC"),
        ("range", "r", "2026-02-01", "2026-01-01", "UTC"),
        ("range", "r", "20260201", "2026-02-02", "UTC"),
        ("range", "2026-01-01..2026-01-03", "2026-01-01", "2026-01-03", "Not/A_Zone"),
        ("range", "2026-01-01..2026-01-03", "2026-01-01", "2026-01-03", None),
        ("entity", "X", None, None, "UTC"),
        ("memory", ""),
        ("verb", "turn"),
        ("episode", "id", "2026-01-01", "2026-02-02", "UTC"),
    ],
)
def test_invalid_targets(args):
    with pytest.raises(ValueError):
        leaf().TargetRef(*args)


def test_flags_require_host_and_explicit_isolation(tmp_path, monkeypatch):
    m = leaf()
    monkeypatch.delenv("MAEZ_MEANING_LEDGER", raising=False)
    bridge = SimpleNamespace(
        live_plastic_active=lambda: False, DEFAULT_STATE_DIR=tmp_path / "gated"
    )
    monkeypatch.setitem(sys.modules, "core.plastic.bridge", bridge)
    assert not m.meaning_ledger_enabled() and m.get_live_meaning_ledger() is None
    with pytest.raises(RuntimeError):
        m.MeaningLedger()
    for setting in ("0", "no", "off", "true-ish", ""):
        monkeypatch.setenv("MAEZ_MEANING_LEDGER", setting)
        assert not m.meaning_ledger_enabled()
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", " YeS ")
    assert m.meaning_ledger_enabled() and m.get_live_meaning_ledger() is None
    assert not bridge.DEFAULT_STATE_DIR.exists()
    bridge.live_plastic_active = lambda: True
    live = m.get_live_meaning_ledger()
    assert live.db_path == bridge.DEFAULT_STATE_DIR / "meaning_ledger.db"
    assert live is m.get_live_meaning_ledger()
    correct(live, "permitted", binds=month(3))
    before = live.snapshot()
    bridge.live_plastic_active = lambda: False
    with pytest.raises(RuntimeError):
        live.record_pick(pick())
    bridge.live_plastic_active = lambda: True
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")
    assert m.get_live_meaning_ledger() is None
    with pytest.raises(RuntimeError):
        correct(live, "revoked", binds=month(4))
    with pytest.raises(RuntimeError):
        live.rebuild_from_ledger()
    for read in (
        live.snapshot,
        live.counts,
        lambda: live.resolve(CUE),
        lambda: live.resolve_cue(CUE),
        lambda: live.lookup_refs(CUE),
    ):
        with pytest.raises(RuntimeError):
            read()
    with pytest.raises(RuntimeError):
        m.MeaningLedger()
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1")
    assert live.rebuild_from_ledger() == 1 and live.snapshot() == before


def test_one_correction_and_disclosed_day_one_guess(book):
    mar, apr, jun = month(3), month(4), month(6)
    q = "Do you remember the INITIAL days?"
    none = book.resolve(q, [mar, mar, jun, apr])
    assert (none.state, none.target, none.alternatives, none.support_seqs) == (
        "NONE",
        mar,
        (jun,),
        (),
    )
    assert none.disclose_alternative and not none.matched_cues
    p = book.record_pick(pick())
    book.record_advice(advice())
    assert book.resolve(q, [mar, jun, apr]) == none
    assert book.lookup_refs(q) == ()
    seq = correct(
        book,
        "no-april",
        "rebind",
        pick_seq=p,
        binds=apr,
        rejects=(mar,),
        rejected_exchange_ids=("turn-2", "turn-3"),
    )
    r = book.resolve(q, [mar, jun])
    assert (r.state, r.target, r.unavailable, r.support_seqs) == ("BOUND", apr, (apr,), (seq,))
    assert r.matched_cues == (CUE,) and r.rejected == (mar,)
    assert set(r.rejected_exchange_ids) == {"turn-1", "turn-2", "turn-3"}
    assert book.lookup_refs(q) == (apr,)
    assert book.resolve(q, []).target == apr and not book.resolve(q).unavailable
    assert book.resolve(q, [apr]).unavailable == ()
    assert book.resolve_cue(" “Initial  days!” ") == book.resolve(q)
    assert book.counts() == dict(bindings=1, corrections=1, picks=1, advice=1, rejected_cues=1)


@pytest.mark.parametrize("auth", [False, 0, 1, None, "yes", object()])
def test_authenticated_is_identity_not_truthiness(book, auth):
    event = correction("c", binds=month(4))
    with pytest.raises(PermissionError):
        book.record_correction(event, owner_authenticated=auth)
    assert not any(book.counts().values())
    book.record_correction(event, owner_authenticated=True)
    with pytest.raises(PermissionError):
        book.record_correction(event, owner_authenticated=auth)


def test_reject_does_not_revert_and_restoration_clears_only_its_own_exchanges(book):
    mar, apr, jun = month(3), month(4), month(6)
    p = book.record_pick(pick())
    correct(book, "a", binds=mar)
    correct(book, "b", binds=apr)
    r = correct(book, "c", "reject", rejects=(apr,))
    out = book.resolve_cue(CUE, candidates=[apr, mar, jun])
    assert (out.state, out.target, out.alternatives) == ("REJECTED_ONLY", None, (mar, jun))
    assert out.support_seqs == (r,) and out.disclose_alternative
    assert book.resolve_cue(CUE, candidates=[apr]).target is None
    correct(book, "d", "reject", pick_seq=p, rejects=(mar, jun))
    assert set(book.resolve(CUE).rejected_exchange_ids) == {"turn-1", "turn-2"}
    correct(book, "e", binds=mar)
    active = book.resolve(CUE)
    assert active.target == mar and set(active.rejected) == {apr, jun}
    assert not active.rejected_exchange_ids
    correct(book, "f", "rebind", rejects=(apr,), binds=jun)
    assert book.resolve(CUE).rejected == (apr,)


def test_retract_is_withdrawal_never_time_travel(book):
    mar, apr, jun = month(3), month(4), month(6)
    a = correct(book, "a", binds=mar)
    b = correct(book, "b", binds=apr)
    correct(book, "c", "retract", retracts_seq=b)
    assert book.resolve(CUE).state == "NONE"
    assert book.resolve(CUE).target is None
    d = correct(book, "d", "rebind", binds=jun, rejects=(apr,))
    e = correct(book, "e", "reject", rejects=(jun,))
    correct(book, "f", "retract", retracts_seq=e)
    assert book.resolve(CUE).state == "REJECTED_ONLY"
    assert book.resolve(CUE).rejected == (apr,)
    correct(book, "g", "retract", retracts_seq=a)
    assert book.resolve(CUE).support_seqs == (d,)
    last = correct(book, "h", "retract", retracts_seq=d)
    assert book.rebuild_from_ledger() == last
    assert book.resolve(CUE).state == "NONE" and book.counts()["corrections"] == 8


def test_target_identity_scope_speaker_and_split_tiebreak(book):
    mar, apr = month(3), month(4)
    other = leaf().TargetRef(
        "range", "2026-03-01..2026-03-31", mar.start_date, mar.end_date, mar.tz
    )
    s1 = correct(book, "a", binds=mar)
    s2 = correct(book, "b", cue="Launch", binds=apr)
    correct(book, "c", scope=HERE, binds=apr)
    second = leaf().MeaningLedger(db_path=book.db_path, speaker_id="other")
    correct(second, "d", who="other", binds=other)
    book.rebuild_from_ledger()
    q = "Launch and initial days"
    out = book.resolve(q, [apr])
    assert out.state == "SPLIT" and out.target == mar and out.alternatives == (apr,)
    assert out.disclose_alternative and out.support_seqs == (s1, s2)
    assert set(book.lookup_refs(q)) == {mar, apr}
    assert book.resolve(CUE, scope=HERE).target == apr
    assert book.resolve(CUE, speaker_id="other").target == other
    assert book.resolve("launch", scope=HERE).state == "NONE"
    assert book.resolve("days").state == "NONE"
    assert book.resolve(CUE, [other]).unavailable == (mar,)
    assert book.resolve(CUE, [replace(mar, tz="UTC")]).unavailable == ()
    correct(book, "longer", cue="beginnings!!", binds=other)
    correct(book, "later", cue="first time", binds=apr)
    assert book.resolve("beginnings and first time").target == apr
    correct(book, "short", cue="days", binds=other)
    assert book.resolve(CUE).target == mar
    correct(book, "same", cue="Launch", binds=mar)
    assert book.resolve(q).state == "BOUND" and book.resolve(q).alternatives == ()


def test_reference_admission_and_operation_invariants(book):
    mar, apr = month(3), month(4)
    p = book.record_pick(pick())
    c = correct(book, "first", binds=apr)
    invalid = [
        ("wrong", dict(binds=mar)),
        ("confirm", {}),
        ("confirm", dict(binds=mar, rejects=(apr,))),
        ("confirm", dict(binds=mar, retracts_seq=c)),
        ("reject", {}),
        ("reject", dict(rejects=(mar,), binds=apr)),
        ("reject", dict(rejects=(mar,), retracts_seq=c)),
        ("rebind", dict(binds=mar)),
        ("rebind", dict(rejects=(mar,))),
        ("rebind", dict(binds=mar, rejects=(replace(mar, tz="UTC"),))),
        ("rebind", dict(binds=mar, rejects=(apr,), retracts_seq=c)),
        ("retract", dict(retracts_seq=c, binds=apr)),
        ("retract", dict(retracts_seq=c, rejects=(mar,))),
        ("retract", {}),
        ("retract", dict(retracts_seq=p)),
        ("retract", dict(retracts_seq=999)),
        ("retract", dict(retracts_seq=c, scope=HERE)),
        ("retract", dict(retracts_seq=c, cue="other")),
        ("retract", dict(retracts_seq=c, who="other")),
        ("confirm", dict(pick_seq=True, binds=mar)),
        ("confirm", dict(pick_seq=p, who="other", binds=mar)),
        ("confirm", dict(pick_seq=c, binds=mar)),
        ("reject", dict(pick_seq=991, rejects=(mar,))),
        ("confirm", dict(scope="occasion:", binds=mar)),
        ("confirm", dict(binds=mar, scope="lonely")),
        ("confirm", dict(binds="raw text")),
    ]
    for op, kw in invalid:
        with pytest.raises(ValueError):
            correct(book, "bad", op, **kw)
    assert book.counts()["corrections"] == 1
    correct(book, "valid", "retract", cue="INITIAL DAYS!", retracts_seq=c)
    assert book.resolve(CUE).target is None


def test_idempotency_conflicts_and_malformed_inputs(book):
    m = leaf()
    for weight in (True, False, "0", None, float("nan"), float("inf"), -1, 0.1):
        with pytest.raises(ValueError):
            book.record_advice(advice(evidential_weight=weight))
    for kw in (
        dict(selected=None),
        dict(scope="x"),
        dict(event_id=""),
        dict(speaker_id=" "),
        dict(exchange_ids="text"),
        dict(alternatives=("bad",)),
        dict(advice=({"w": float("nan")},)),
    ):
        with pytest.raises(ValueError):
            book.record_pick(replace(pick(), **kw))
    assert book.record_pick(pick()) == book.record_pick(pick()) == 1
    assert book.record_advice(advice()) == book.record_advice(advice(evidential_weight=0)) == 2
    assert correct(book, "commit", binds=month(4)) == 3
    with pytest.raises(ValueError):
        book.record_pick(pick(selected=month(4)))
    with pytest.raises(ValueError):
        book.record_advice(replace(advice(), proposed=None))
    with pytest.raises(ValueError):
        book.record_advice(advice("commit"))
    with pytest.raises(ValueError):
        correct(book, "commit", binds=month(6))
    assert m.MeaningLedger(db_path=book.db_path).record_pick(pick()) == 1
    assert correct(book, "commit", binds=month(4)) == 3


def test_storage_trigger_barriers_and_commit_before_publish(book):
    assert stat.S_IMODE(book.db_path.stat().st_mode) == 0o600
    with closing(book._connect()) as db:
        assert [
            db.execute("PRAGMA " + k).fetchone()[0]
            for k in ("journal_mode", "synchronous", "recursive_triggers")
        ] == ["wal", 2, 1]
    correct(book, "a", binds=month(4))
    with closing(sqlite3.connect(book.db_path, isolation_level=None)) as db:
        db.execute("PRAGMA recursive_triggers=OFF")
        for sql in (
            "UPDATE meaning_events SET payload='{}'",
            "DELETE FROM meaning_events",
            "INSERT OR REPLACE INTO meaning_events SELECT * FROM meaning_events",
            "INSERT OR REPLACE INTO meaning_events SELECT NULL,event_id,kind,payload,recorded_at FROM meaning_events",
            "INSERT OR REPLACE INTO meaning_events SELECT seq,'new',kind,payload,recorded_at FROM meaning_events",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="append"):
                db.execute(sql)
        db.execute("""CREATE TRIGGER deny BEFORE INSERT ON meaning_events
                    BEGIN SELECT RAISE(ABORT,'denied'); END""")
        before = book.snapshot()
        with pytest.raises(sqlite3.IntegrityError):
            correct(book, "b", binds=month(6))
        assert book.snapshot() == before
        assert db.execute("SELECT count(*) FROM meaning_events").fetchone() == (1,)


def test_immutable_snapshot_is_sql_free_never_rewrites_old_views(book):
    t = leaf().TargetRef("entity", "ent-42")
    correct(book, "a", binds=t)
    frozen = book.snapshot()
    before = frozen.resolve(CUE)
    correct(book, "b", binds=month(6))
    with patch.object(sqlite3, "connect", side_effect=AssertionError("foreground I/O")):
        assert frozen.lookup_refs(CUE) == (t,)
        assert frozen.resolve_cue(CUE) == before
        assert book.resolve(CUE).target == month(6)
        assert book.lookup_refs(CUE) == (month(6),)
        with pytest.raises(FrozenInstanceError):
            before.target = None
        with pytest.raises(FrozenInstanceError):
            t.key = "changed"
        with pytest.raises(TypeError):
            frozen.entries[("owner", STANDING, CUE)] = None


def test_no_pick_or_advice_projection_and_replay_from_corrections_only(book, tmp_path):
    seq = book.record_pick(pick())
    correct(book, "a", "rebind", pick_seq=seq, binds=month(4), rejects=(month(3),))
    before = book.snapshot()
    for n in range(10):
        book.record_advice(advice(f"advice-{n}"))
        book.record_pick(pick(f"pick-{n}"))
    assert book.snapshot() == before
    assert book.rebuild_from_ledger() == 22
    # A separate counterfactual copy retains correction sequence IDs and materialized
    # exchange provenance. Nothing is ever deleted from the source.
    twin = leaf().MeaningLedger(db_path=tmp_path / "only.db")
    with closing(sqlite3.connect(twin.db_path, isolation_level=None)) as db:
        db.execute("ATTACH DATABASE ? AS original", (str(book.db_path),))
        db.execute(
            "INSERT INTO meaning_events SELECT * FROM original.meaning_events WHERE kind='owner_correction'"
        )
    assert twin.rebuild_from_ledger() == 2
    assert before == book.snapshot() == twin.snapshot()
    assert twin.resolve(CUE) == book.resolve(CUE)
    assert book.resolve(CUE).rejected_exchange_ids == ("turn-1", "turn-2")


def test_two_writers_and_idempotent_race(book):
    other = leaf().MeaningLedger(db_path=book.db_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda b: correct(b, "same", binds=month(4)), [book, other] * 4))
    assert ids == [1] * 8
    correct(book, "new", binds=month(6))
    assert other.rebuild_from_ledger() == 2
    assert other.snapshot() == book.snapshot()


def test_cold_twins_identical_inputs_different_acquired_meanings(tmp_path):
    results = []
    for n in (4, 6):
        path = tmp_path / f"life-{n}.db"
        b = leaf().MeaningLedger(db_path=path)
        p = b.record_pick(pick())
        correct(b, "no-actually", "rebind", rejects=(month(3),), binds=month(n), pick_seq=p)
        b.record_advice(advice())
        script = """
import sys,importlib.util,json
from unittest.mock import patch
spec=importlib.util.spec_from_file_location("cold",sys.argv[1])
m=importlib.util.module_from_spec(spec);sys.modules["cold"]=m;spec.loader.exec_module(m)
with patch("time.time",return_value=9999999999):
    book=m.MeaningLedger(db_path=sys.argv[2])
    book.rebuild_from_ledger()
    import os
    for setting, enabled in [("0", False), (" true ", True)]:
        os.environ["MAEZ_MEANING_LEDGER"]=setting
        assert m.meaning_ledger_enabled() is enabled
        assert not m.get_live_meaning_ledger()
    refs=[m.TargetRef("month","2026-"+n,"2026-"+n+"-01","2026-"+n+"-30","America/Chicago") for n in ("06","04")]
    for choices in (refs,refs[::-1]):
        q=book.resolve("Do you remember the initial days?",choices)
        assert q.state=="BOUND" and q.target==book.lookup_refs("initial days")[0]
        assert q.support_seqs==(2,) and not q.unavailable
assert not set(sys.modules).intersection({"torch","numpy","transformers","core.plastic","core.plastic.bridge","core.memory"})
print(json.dumps([q.target.key,q.target.start_date,q.target.end_date,q.target.tz]))
"""
        results.append(
            json.loads(
                subprocess.check_output(
                    [sys.executable, "-I", "-B", "-S", "-c", script, str(SOURCE), str(path)],
                    text=True,
                )
            )
        )
    assert results == [
        [f"2026-{n}", f"2026-{n}-01", f"2026-{n}-30", "America/Chicago"] for n in ("04", "06")
    ]


def test_deferred_commit_failure_leaves_previous_snapshot_and_history(book, monkeypatch):
    correct(book, "first", binds=month(4))
    before = book.snapshot()
    connect = book._connect
    with closing(connect()) as db:
        db.executescript("""
            CREATE TABLE required(id INTEGER PRIMARY KEY);
            CREATE TABLE missing(ref INTEGER REFERENCES required(id) DEFERRABLE INITIALLY DEFERRED);
            CREATE TRIGGER check_at_commit AFTER INSERT ON meaning_events
                BEGIN INSERT INTO missing VALUES(NEW.seq); END;
        """)

    def deferred(**kwargs):
        db = connect(**kwargs)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    monkeypatch.setattr(book, "_connect", deferred)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        correct(book, "second", binds=month(6))
    assert book.snapshot() is before
    assert book.rebuild_from_ledger() == 1
    assert book.resolve(CUE).target == month(4)


def test_unicode_boundaries_and_canonical_equivalence(book):
    m = leaf()
    assert m.match_cues("rebirth", ["birth"]) == ()
    assert m.match_cues("रामायण", ["राम", "यण"]) == ()
    assert m.match_cues("राम, रामायण", ["राम"]) == ("राम",)
    # Nonspacing, spacing combining and enclosing marks, on both edges.
    for mark in ("\u0338", "\u093e", "\u20dd"):
        assert m.match_cues(f"q{mark}z", ["q", "z"]) == ()
    assert m.cue_key("CAFÉ") == m.cue_key("CAFE\u0301") == "café"
    correct(book, "unicode", cue="Cafe\u0301", binds=month(4))
    assert book.resolve("Le CAFÉ?").target == month(4)
    assert book.resolve_cue("café") == book.resolve_cue("cafe\u0301")


def test_absent_cues_do_not_build_patterns():
    m = leaf()
    with patch.object(m.re, "finditer", wraps=m.re.finditer) as scan:
        assert m.match_cues("different words", (f"unused {i}" for i in range(5000))) == ()
        scan.assert_not_called()


@pytest.mark.parametrize(
    "kind,key,start,end",
    [
        ("month", "2026-04", "2026-03-01", "2026-03-31"),
        ("month", "2026-3", "2026-03-01", "2026-03-31"),
        ("month", "2026-03", "2026-03-02", "2026-03-31"),
        ("month", "2024-02", "2024-02-01", "2024-02-28"),
        ("month", "2026-03", "2026-03-01", "2026-04-30"),
        ("day", "2026-03-01", "2026-03-01", "2026-03-02"),
        ("day", "2026-03-02", "2026-03-01", "2026-03-01"),
        ("range", "2026-03-01..2026-03-03", "2026-03-01", "2026-03-02"),
        ("range", "2026-03-01..2026-03-03", "2026-03-02", "2026-03-03"),
    ],
)
def test_calendar_identity_requires_exact_bounds(kind, key, start, end):
    with pytest.raises(ValueError):
        leaf().TargetRef(kind, key, start, end, "UTC")


def test_missing_zone_does_not_disable_cold_rebuild_or_incremental_replay(book):
    m = leaf()
    reader = m.MeaningLedger(db_path=book.db_path)
    feb = m.TargetRef("month", "2024-02", "2024-02-01", "2024-02-29", "Asia/Kolkata")
    leap = m.TargetRef("day", "2024-02-29", "2024-02-29", "2024-02-29", "Asia/Kolkata")
    correct(book, "leap", "rebind", binds=leap, rejects=(feb,))
    before = book.resolve(CUE)
    with patch.object(m, "ZoneInfo", side_effect=AssertionError("replay consulted host tzdata")):
        cold = m.MeaningLedger(db_path=book.db_path)
        assert cold.rebuild_from_ledger() == 1
        correct(reader, "separate", cue="elsewhere", binds=m.TargetRef("entity", "elsewhere"))
        for view in (cold, reader):
            result = view.resolve(CUE)
            assert result.target == before.target and result.rejected == (feb,)
            assert result.target.start_date == "2024-02-29"
            assert result.target.tz == result.rejected[0].tz == "Asia/Kolkata"
            assert result.rejected[0].end_date == "2024-02-29"


def test_missing_zone_still_refused_at_admission(book):
    m = leaf()
    receipt, proposal, target = pick(), advice(), month(4)
    with patch.object(m, "ZoneInfo", side_effect=m.ZoneInfoNotFoundError("missing")):
        with pytest.raises(ValueError):
            month(4)
        with pytest.raises(ValueError):
            book.record_pick(receipt)
        with pytest.raises(ValueError):
            book.record_advice(proposal)
        with pytest.raises(ValueError):
            correct(book, "confirm", binds=target)
        with pytest.raises(ValueError):
            correct(book, "reject", "reject", rejects=(target,))
    assert not any(book.counts().values())


def test_pick_link_requires_same_cue_but_allows_occasion(book):
    p = book.record_pick(pick(cue="Café"))
    with pytest.raises(ValueError):
        correct(book, "wrong", "reject", cue="coffee break", rejects=(month(3),), pick_seq=p)
    seq = correct(
        book,
        "once",
        "rebind",
        cue=" CAFE\u0301!",
        scope=HERE,
        rejects=(month(3),),
        binds=month(4),
        pick_seq=p,
    )
    assert seq == 2
    assert book.resolve("café").state == "NONE"
    scoped = book.resolve("café", scope=HERE)
    assert scoped.target == month(4)
    assert scoped.rejected_exchange_ids == ("turn-1", "turn-2")


def test_mixed_query_has_per_cue_standing_even_when_targets_overlap(book):
    apr = month(4)
    correct(book, "deny", "reject", cue="launch", rejects=(apr,), rejected_exchange_ids=("e",))
    correct(book, "first", "reject", rejects=(apr,))
    correct(book, "restore", binds=apr)
    snap = book.snapshot()
    mixed = snap.resolve("launch and initial days")
    assert mixed.matched_cues == ("launch", CUE)
    assert mixed.target == apr and mixed.rejected == (apr,)
    launch, initial = map(snap.resolve_cue, mixed.matched_cues)
    assert launch.state == "REJECTED_ONLY" and launch.rejected_exchange_ids == ("e",)
    assert initial.state == "BOUND" and initial.target == apr
    assert initial.target not in initial.rejected and not initial.rejected_exchange_ids


def test_withdraw_old_rejection_preserves_current_binding(book):
    old = correct(book, "deny", "reject", rejects=(month(3),), rejected_exchange_ids=("x",))
    now = correct(book, "new", binds=month(4))
    correct(book, "undo-denial", "retract", retracts_seq=old)
    result = book.resolve(CUE)
    assert (result.state, result.target, result.support_seqs) == ("BOUND", month(4), (now,))
    assert result.rejected == result.rejected_exchange_ids == ()
    book.rebuild_from_ledger()
    assert book.resolve(CUE) == result


def test_only_handle_speaker_can_correct_even_without_pick(book):
    with pytest.raises(ValueError):
        correct(book, "spoof", who="other", binds=month(4))
    pick_id = book.record_pick(pick())
    owner_seq = correct(book, "owner", binds=month(4))
    other = leaf().MeaningLedger(db_path=book.db_path, speaker_id="other")
    with pytest.raises(ValueError):
        correct(other, "borrow", who="other", pick_seq=pick_id, binds=month(6))
    with pytest.raises(ValueError):
        correct(other, "erase", "retract", who="other", retracts_seq=owner_seq)
    assert other.resolve(CUE).state == "NONE" and other.resolve(
        CUE, speaker_id="owner"
    ).target == month(4)


@pytest.mark.parametrize("weight", [1, -0.1, "0", False, None])
def test_no_weight_smuggled_in_pick_advice(book, weight):
    with pytest.raises(ValueError):
        book.record_pick(pick(advice=({}, {"evidential_weight": weight})))
    assert book.record_pick(pick(advice=({"evidential_weight": 0.0}, {}))) == 1
    assert book.resolve(CUE).state == "NONE"


@pytest.mark.parametrize("version", [0, 2])
def test_schema_version_guard_on_rebuild_and_reopen(book, version):
    correct(book, "first", binds=month(4))
    before = book.snapshot()
    with closing(sqlite3.connect(book.db_path, isolation_level=None)) as con:
        con.execute(f"PRAGMA user_version={version}")
    with pytest.raises(ValueError, match="schema"):
        book.rebuild_from_ledger()
    assert book.snapshot() is before
    with pytest.raises(ValueError, match="schema"):
        leaf().MeaningLedger(db_path=book.db_path)
    with closing(sqlite3.connect(book.db_path)) as con:
        assert con.execute("PRAGMA user_version").fetchone() == (version,)


def test_normalization_version_guard_on_rebuild_and_reopen(book, monkeypatch):
    m = leaf()
    correct(book, "first", binds=month(4))
    before = book.snapshot()
    monkeypatch.setattr(m, "CUE_NORM_VERSION", m.CUE_NORM_VERSION + 1)
    with pytest.raises(ValueError, match="normalization"):
        book.rebuild_from_ledger()
    assert book.snapshot() is before
    with pytest.raises(ValueError, match="normalization"):
        m.MeaningLedger(db_path=book.db_path)


def test_reopen_repairs_permissions_on_both_files(book):
    paths = (book.db_path, book.db_path.with_suffix(".lock"))
    for path in paths:
        path.chmod(0o644)
    leaf().MeaningLedger(db_path=book.db_path)
    assert [stat.S_IMODE(p.stat().st_mode) for p in paths] == [0o600, 0o600]


@pytest.mark.parametrize("external", [False, True])
def test_writer_lock_contention_expires_and_readers_do_not_wait(tmp_path, external):
    book = leaf().MeaningLedger(db_path=tmp_path / "timed.db", lock_timeout_s=0.05)
    correct(book, "first", binds=month(4))
    before = book.snapshot()
    guard = book.db_path.with_suffix(".lock").open("rb") if external else book._lock
    with ThreadPoolExecutor(max_workers=2) as pool:
        with guard as held:
            if external:
                fcntl.flock(held.fileno(), fcntl.LOCK_EX)
            writer = pool.submit(correct, book, "blocked", binds=month(6))
            assert pool.submit(book.resolve, CUE).result(timeout=1).target == month(4)
            assert isinstance(writer.exception(timeout=1), TimeoutError)
            assert book.snapshot() is before
    assert correct(book, "after", binds=month(6)) == 2


def test_invalid_lock_budgets_are_rejected_before_open(tmp_path):
    path = tmp_path / "invalid.db"
    for budget in (-1, True, "5", float("nan"), float("inf")):
        with pytest.raises(ValueError):
            leaf().MeaningLedger(db_path=path, lock_timeout_s=budget)
    assert not path.exists()


def test_noninteger_normalization_version_never_publishes(book):
    correct(book, "valid", binds=month(4))
    before = book.snapshot()
    with closing(sqlite3.connect(book.db_path, isolation_level=None)) as con:
        payload = json.loads(con.execute("SELECT payload FROM meaning_events").fetchone()[0])
        payload.update(event_id="bad-version", cue_norm_version=True)
        con.execute(
            "INSERT INTO meaning_events(event_id,kind,payload,recorded_at) VALUES(?,?,?,?)",
            ("bad-version", "owner_correction", json.dumps(payload), 1.0),
        )
    with pytest.raises(ValueError, match="normalization"):
        book.rebuild_from_ledger()
    assert book.snapshot() is before


def test_sqlite_writer_ignoring_advisory_lock_also_times_out(tmp_path):
    book = leaf().MeaningLedger(db_path=tmp_path / "busy.db", lock_timeout_s=0.05)
    with closing(sqlite3.connect(book.db_path, isolation_level=None)) as blocker:
        blocker.execute("BEGIN IMMEDIATE")
        with pytest.raises(TimeoutError):
            correct(book, "busy", binds=month(4))
        assert book.resolve(CUE).state == "NONE"
    assert correct(book, "after", binds=month(6)) == 1


def test_live_gate_rechecked_after_acquiring_file_lock(tmp_path, monkeypatch):
    m = leaf()
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1")
    bridge = SimpleNamespace(live_plastic_active=lambda: True, DEFAULT_STATE_DIR=tmp_path)
    monkeypatch.setitem(sys.modules, "core.plastic.bridge", bridge)
    live = m.MeaningLedger()
    flock = fcntl.flock

    def lock_and_revoke(fd, flags):
        flock(fd, flags)
        monkeypatch.setenv("MAEZ_MEANING_LEDGER", "0")

    with patch.object(fcntl, "flock", lock_and_revoke), pytest.raises(RuntimeError):
        live.record_pick(pick())
    monkeypatch.setenv("MAEZ_MEANING_LEDGER", "1")
    assert live.rebuild_from_ledger() == 0
