"""Step 5A, Half B. Maez's own look at its continuous body: one ambient line, one question.

The body here is made up and conforms to the frozen Half A contract. Interval
summaries and comparisons are Half A's real code. No live path, GPU or driver is
touched; every store named below is disposable.
"""

import ast
import json
import math
from pathlib import Path
import re
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
NS = 1_000_000_000
MONO, WALL = 50_000.0, 1_800_000_000.0  # of the tick with seq 0
SECRET_PATH = "/sys/devices/pretend/hwmon/hwmon3/temp1_input"
FUTURE, PAST = "2999-01-01T00:00:00+00:00", "2001-01-01T00:00:00+00:00"
FLAGS = (
    "MAEZ_CONTINUOUS_BODY_ENABLED",
    "MAEZ_CONTINUOUS_BODY_ENABLED_UNTIL",
    "MAEZ_CONTINUOUS_BODY_CONSENT_STATE",
)
LINE = re.compile(
    r"CONTINUOUS BODY since_last_s=(?:\d+|unknown)(?: window_s=(?:\d+|unknown))?"
    r" with_own_activity=(?:unknown|-?[\d.e+-]+ \(rank (?:unknown|[\d.e+-]+)\))"
    r" without=(?:unknown|-?[\d.e+-]+ \(rank (?:unknown|[\d.e+-]+)\))"
    r" lived_ticks=\d+ hardware_epoch=\d+"
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CACHE", "MAEZ_CONFIG"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")
    monkeypatch.setenv("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
    monkeypatch.setenv("MAEZ_IPHONE_INGEST_TOKEN", "unused")
    monkeypatch.setenv("MAEZ_TRANSITION_SHADOW", "0")
    monkeypatch.setenv("MAEZ_EXECUTION_RECEIPTS_LOG", str(tmp_path / "receipts.jsonl"))
    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def bi(monkeypatch):
    from core.plastic import body_inquiry

    monkeypatch.setattr(body_inquiry, "_CURSOR", None)
    monkeypatch.setattr(body_inquiry, "_SNAPSHOT_SAID", 0)
    return body_inquiry


class FakeBody:
    """Conforms to the frozen contract. ``grow`` lives one loud busy tick per read."""

    def __init__(self, ticks=240, channels=6, *, grow=False, active=True, state_dir="/life/a"):
        from core.plastic import placenta_experience as xp
        from core.plastic.placenta_live_body import BiographyError

        self.BiographyError = BiographyError
        self.summarize_interval = xp.summarize_interval
        self.compare_intervals = xp.compare_intervals
        self.moved_channels = xp.moved_channels
        self.calls, self.rows = [], []
        self.channels, self.grow, self.on, self.state_dir = channels, grow, active, state_dir
        self.r = np.zeros((0, channels), "f4")
        self.capacity, self.alive, self.epoch = 3600, True, 0
        self.arrivals, self.whole_since = [], MONO - 100
        self.steady = []  # channels that arrive every tick and have never changed
        self.ledger, self.digest = "ok", "d" * 64
        self.coupling = np.zeros((0, channels), "f4")
        self.live(ticks)

    def live(self, ticks, *, loud=False):
        rng = np.random.default_rng(len(self.rows))
        for _ in range(ticks):
            seq = len(self.rows)
            wave = 5.0 if loud else 0.1 + 0.05 * math.sin(seq / 9)
            self.rows.append(
                dict(
                    ticks=seq + 1, regime=self.epoch, channels=self.channels, arrived=3,
                    coverage=0.5, coupling=0.3, self_effect=0.01, coupled_excess=wave,
                    uncoupled_excess=wave / 3, innovation=wave / 2, uncertainty=0.5,
                    cal_bias=-0.1, coupled_supported=True, uncoupled_supported=True, alive=True,
                    published_mono_ns=int((MONO + seq) * NS), seq=seq, wall_ts=WALL + seq, dt=1.0,
                    action_exposure=float(loud), action_u=[float(loud), 0.0, 0.0],
                )
            )  # fmt: skip
        self.r = np.vstack((self.r, rng.uniform(-0.5, 0.5, (ticks, self.channels)).astype("f4")))
        weights = np.linspace(0, 1, self.channels, dtype="f4")
        self.coupling = np.vstack((self.coupling, np.tile(weights, (ticks, 1))))
        return self

    @property
    def now_ns(self):
        return self.rows[-1]["published_mono_ns"]

    # the contract ----------------------------------------------------------
    def active(self):
        self.calls.append("active")
        return self.on

    def peek(self, *, as_of_seq=None, max_rows=None, include_structural=True):
        self.calls.append("peek" if include_structural else "peek rows only")
        if self.grow:
            self.live(1, loud=True)
        last = len(self.rows) - 1 if as_of_seq is None else as_of_seq
        first = max(0, len(self.rows) - self.capacity)
        if not first <= last < len(self.rows) or not self.alive:
            return None
        if max_rows is not None:
            first = max(first, last + 1 - max_rows)
        part = slice(first, last + 1)
        r = self.r[part]
        cut = dict(
            alive=True, as_of_seq=last, n_channels=self.channels, n_actions=3, unfelt_channels=2,
            ledger_digest=self.digest, state_dir=self.state_dir,
            action_weights=np.linspace(0, 1, self.channels), rows=[dict(x) for x in self.rows[part]],
            r=r.copy(), g=(r * r).copy(), mask=np.isfinite(r), pre_coupling=self.coupling[part].copy(),
            seqs=np.arange(first, last + 1, dtype="i8"),
            wall_ts=np.array([x["wall_ts"] for x in self.rows[part]]),
        )  # fmt: skip
        if not include_structural:
            cut.update(r=None, g=None, mask=None, pre_coupling=None)
        else:
            cut["mask"][:, self.steady] = True
        return cut

    def snapshot(self):
        self.calls.append("snapshot")
        return dict(self.rows[-1], alive=self.alive) if self.rows else None

    @staticmethod
    def _require(permitted):
        if permitted is not None and not permitted():
            raise PermissionError("continuous_body_unapproved")

    def read_ledger(self, state_dir, digest, *, permitted=None):
        self.calls.append("read_ledger")
        self._require(permitted)
        assert (state_dir, digest) == (self.state_dir, self.digest)
        if self.ledger == "tampered":
            raise self.BiographyError(f"ledger does not match: {SECRET_PATH}")
        if self.ledger == "absent":
            return None
        return dict(
            channels=[
                dict(index=i, key=f"sys{SECRET_PATH}#{i}", path=SECRET_PATH, row="", column=0,
                     group="g", anchor=f"/sys/devices/pretend/hwmon/*/{i}", hwmon_name="chip")
                for i in range(self.channels)
            ]
        )  # fmt: skip

    def read_biography_window(self, state_dir, *, start_seq=None, end_seq=None, max_records=3600,
                              start_wall=None, end_wall=None, permitted=None):  # fmt: skip
        self.calls.append("read_biography_window")
        self._require(permitted)
        assert state_dir == self.state_dir
        # Gaps are ranked over the whole cut; only ``records`` obeys the allowance.
        held = [SimpleNamespace(seq=r["seq"]) for r in self.rows[: end_seq + 1]][-max_records:]
        if self.ledger == "tampered":
            raise self.BiographyError(f"segment 4 chain broke under {SECRET_PATH}")
        return dict(
            birth=dict(birth_utc="2026-12-21T19:03:11.123456+00:00", core_seed=99),
            total_records=len(self.rows), regimes=1, records=held, truncated=True,
            transitions=[SimpleNamespace(seq=100, wall_ts=WALL + 100, regime=1,
                                         ledger_digest="e" * 64, n_channels=6, n_actions=3)],
            longest_gaps=[dict(seq=9, wall_ts=WALL + 9, dt_s=3600.5, regime=0)],
        )  # fmt: skip

    def dialogue_arrivals(self):
        self.calls.append("dialogue_arrivals")
        return dict(mono_s=list(self.arrivals), whole_since=self.whole_since)


def old_block(row):
    from core.plastic.placenta_live_body import format_continuous_body_facts

    return format_continuous_body_facts(row, now_ns=row["published_mono_ns"] + NS)


# ── the ambient line ───────────────────────────────────────────────────────


def test_one_line_covers_the_time_since_the_last_delivered_look(bi):
    body = FakeBody(240)
    first = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert LINE.fullmatch(first.line) and "\n" not in first.line
    assert "since_last_s=unknown window_s=240 " in first.line  # cold: honest, not "just now"
    assert first.line.endswith("lived_ticks=240 hardware_epoch=0")
    assert bi.mark_look_delivered([first], f"...\n{first.line}\n...")
    body.live(78)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    truth = body.summarize_interval(body.rows, since_seq=239, as_of_seq=317)
    assert truth["n_ticks"] == 78 and truth["reference_windows"] == 3
    assert look.line == (
        "CONTINUOUS BODY since_last_s=78"
        f" with_own_activity={truth['with_own_activity']:.3g}"
        f" (rank {truth['with_own_activity_rank']:.3g})"
        f" without={truth['without_own_activity']:.3g}"
        f" (rank {truth['without_own_activity_rank']:.3g})"
        " lived_ticks=318 hardware_epoch=0"
    )


@pytest.mark.parametrize("extreme", [False, True])
def test_the_line_is_strictly_shorter_than_the_four_lines_it_replaces(bi, extreme):
    body = FakeBody(700)
    if extreme:
        for row in body.rows:
            row.update(ticks=10**9 + row["seq"], coupled_excess=-1.2345e-07, regime=1234)
            row.update(uncoupled_excess=-1.2345e-07 * (1 + row["seq"] % 5))
        body.capacity = 600
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    bi.mark_look_delivered([look], look.line)
    body.live(50 if not extreme else 0)
    if extreme:  # the longest it can say: an old look, a partial window, and wide numbers
        bi._CURSOR = SimpleNamespace(life=body.state_dir, seq=3, mono_ns=MONO * NS, shown={})
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert LINE.fullmatch(look.line)
    assert ("window_s=" in look.line) is extreme
    assert len(look.line) < len(old_block(body.rows[-1]))
    assert old_block(body.rows[-1]).count("\n") == 3


def test_what_is_unsupported_is_unknown_and_never_a_number(bi):
    body = FakeBody(240)
    for row in body.rows:
        row.update(coupled_excess=math.nan, coupled_supported=False)
    line = bi.prepare_look(body=body, now_ns=body.now_ns).line
    assert "with_own_activity=unknown without=" in line and "nan" not in line
    assert "(rank unknown)" in line  # one window, nothing earlier to rank it against


def test_nothing_lived_since_the_last_look_says_nothing(bi):
    body = FakeBody(240)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert bi.prepare_look(body=body, now_ns=body.now_ns)  # prepared is not delivered: say it again
    bi.mark_look_delivered([look], look.line)
    whole, body.peek = body.peek, lambda **_: None
    assert bi.prepare_look(body=body, now_ns=body.now_ns + 40 * NS) is None  # nor from a snapshot
    body.peek = whole
    assert bi.prepare_look(body=body, now_ns=body.now_ns + 40 * NS) is None
    body.live(1)
    assert "since_last_s=1 " in bi.prepare_look(body=body, now_ns=body.now_ns).line


def test_the_line_never_asks_for_the_channel_arrays(bi):
    body = FakeBody(240)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert look and body.calls == ["peek rows only", "active"]

    def older(*, as_of_seq=None, max_rows=None):  # a reader that offers no choice
        return FakeBody.peek(body, as_of_seq=as_of_seq, max_rows=max_rows)

    old = SimpleNamespace(
        peek=older, summarize_interval=body.summarize_interval, active=body.active
    )
    assert bi.prepare_look(body=old, now_ns=body.now_ns).line == look.line
    # A reader that breaks inside is broken. It is not asked a second time another way.
    broken = Mock(side_effect=TypeError("inside the reader"))
    assert bi.prepare_look(body=SimpleNamespace(peek=broken, snapshot=lambda: None)) is None
    assert broken.call_count == 1


def test_a_look_older_than_the_ring_says_how_much_it_really_covers(bi):
    body = FakeBody(100)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    bi.mark_look_delivered([look], look.line)
    body.live(900)
    body.capacity = 300
    assert "since_last_s=900 window_s=300 " in bi.prepare_look(body=body, now_ns=body.now_ns).line


def test_numbers_are_never_averaged_across_two_hardware_bodies(bi):
    body = FakeBody(100)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    bi.mark_look_delivered([look], look.line)
    body.live(20)
    body.epoch = 1
    body.live(30)
    line = bi.prepare_look(body=body, now_ns=body.now_ns).line
    assert "since_last_s=50 window_s=30 " in line and line.endswith("hardware_epoch=1")


def test_off_dead_or_broken_says_nothing(bi):
    def broken(**_):
        raise RuntimeError("reader broke")

    dead = FakeBody()
    dead.alive = False
    absent = SimpleNamespace(peek=lambda **_: None, snapshot=lambda: None)
    failing = SimpleNamespace(peek=broken, snapshot=broken)
    for body in (dead, absent, failing, SimpleNamespace()):
        assert bi.prepare_look(body=body) is None
        assert bi.presence_summary(body=body) == {}
    assert not bi.mark_look_delivered([None], "anything") and bi._CURSOR is None


@pytest.mark.parametrize("missing", ["none", "raises", "not built yet"])
def test_a_live_body_without_a_trajectory_still_reports_what_is_known(bi, missing):
    body = FakeBody()
    if missing == "none":
        body.peek = lambda **_: None
    elif missing == "raises":
        body.peek = Mock(side_effect=AttributeError("peek_live_trajectory"))
    else:
        body = SimpleNamespace(snapshot=body.snapshot, active=body.active)
    look = bi.prepare_look(body=body)
    assert look.line == (
        "CONTINUOUS BODY since_last_s=unknown with_own_activity=unknown without=unknown"
        " lived_ticks=240 hardware_epoch=0"
    )
    assert not bi.mark_look_delivered([look], look.line)  # it covered no interval
    assert bi._CURSOR is None


def test_an_unchanged_snapshot_is_not_said_twice_and_costs_no_history(bi):
    """Without a trajectory only the snapshot speaks, and it has a memory of its own."""
    body = FakeBody(240)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    bi.mark_look_delivered([look], look.line)
    body.live(10)
    whole, body.peek = body.peek, lambda **_: None
    older = bi.prepare_look(body=body)
    assert "since_last_s=unknown" in older.line and "lived_ticks=250" in older.line
    assert bi.prepare_look(body=body).line == older.line  # prepared is not delivered
    bi.mark_look_delivered([older], older.line[:-1])  # nor is a line that was cut
    assert bi.prepare_look(body=body)
    body.live(1)
    newer = bi.prepare_look(body=body)
    for sent in (newer, older):  # the older one arrives late and takes nothing back
        assert not bi.mark_look_delivered([sent], sent.line)
        assert bi.prepare_look(body=body) is None
    body.live(1)
    assert "lived_ticks=252" in bi.prepare_look(body=body).line  # a new tick is news
    assert bi._CURSOR.seq == 239  # no interval was reported, so none was used up
    body.peek = whole
    line = bi.prepare_look(body=body, now_ns=body.now_ns).line
    assert "since_last_s=12 " in line and "window_s" not in line


@pytest.mark.parametrize("last_step", ["summarize_interval", "snapshot"])
def test_a_line_is_not_handed_over_once_permission_has_ended(bi, last_step):
    body = FakeBody(240)
    if last_step == "snapshot":
        body.peek = lambda **_: None
    assert bi.prepare_look(body=body)
    whole = getattr(body, last_step)

    def expires(*args, **kwargs):
        found = whole(*args, **kwargs)
        body.on = False  # everything is in hand, and time is up
        return found

    setattr(body, last_step, expires)
    assert bi.prepare_look(body=body) is None
    if last_step == "snapshot":
        body.on = True
        assert bi.presence_summary(body=body) == {}
    setattr(body, last_step, whole)
    body.on = True
    assert bi.prepare_look(body=body) and bi.presence_summary(body=body)
    body.active = Mock(side_effect=OSError("the posture cannot be read"))
    assert bi.prepare_look(body=body) is None and bi.presence_summary(body=body) == {}


def test_the_line_is_whole_or_absent(bi):
    body = FakeBody()
    size = len(bi.prepare_look(body=body, now_ns=body.now_ns).line)
    assert bi.prepare_look(body=body, now_ns=body.now_ns, max_chars=size)
    assert bi.prepare_look(body=body, now_ns=body.now_ns, max_chars=size - 1) is None


def test_only_a_delivered_line_moves_the_one_cursor(bi):
    body = FakeBody(240)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert bi._CURSOR is None  # preparing is not looking
    assert not bi.mark_look_delivered([look], look.line[:-1])  # cut by a budget
    assert not bi.mark_look_delivered([look], look.line, "the retry prompt dropped it")
    assert not bi.mark_look_delivered([look])  # nothing was sent
    assert not bi.mark_look_delivered([look], None)
    assert bi._CURSOR is None
    assert bi.mark_look_delivered([look], f"a {look.line} b", look.line)
    assert bi._CURSOR.seq == 239
    assert not bi.mark_look_delivered([look], look.line)  # the same look twice is one look


def test_an_older_look_delivered_late_never_rewinds_the_cursor(bi):
    body = FakeBody(240)
    slow = bi.prepare_look(body=body, now_ns=body.now_ns)
    body.live(30)
    quick = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert bi.mark_look_delivered([quick], quick.line)
    assert not bi.mark_look_delivered([slow], slow.line)
    assert bi._CURSOR.seq == 269


def test_another_life_starts_cold_and_can_move_the_cursor_again(bi):
    body = FakeBody(240)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    bi.mark_look_delivered([look], look.line)
    other = FakeBody(50, state_dir="/life/b")
    for row in other.rows:
        row["published_mono_ns"] += 5000 * NS
    look = bi.prepare_look(body=other, now_ns=other.now_ns)
    assert "since_last_s=unknown window_s=50 " in look.line
    assert bi.mark_look_delivered([look], look.line) and bi._CURSOR.seq == 49


# ── the question ───────────────────────────────────────────────────────────

QUESTIONS = (
    dict(operation="interval", window_s=60),
    dict(operation="compare", interval_a=[0, 59], interval_b=[100, 159]),
    dict(operation="moved", window_s=60),
    dict(operation="channel", channel=2, window_s=60),
    dict(operation="life"),
)


@pytest.mark.parametrize("ask", QUESTIONS, ids=lambda q: q["operation"])
def test_a_body_that_is_off_answers_unavailable_and_reads_nothing(bi, ask):
    body = FakeBody(active=False)
    assert bi.inquire(**ask, body=body) == dict(
        operation=ask["operation"], status="unavailable", reason="continuous_body_off"
    )
    assert body.calls == ["active"]


@pytest.mark.parametrize("enabled,until", [(None, None), ("1", None), ("1", PAST), ("0", FUTURE)])
def test_the_real_posture_gate_guards_every_question(bi, monkeypatch, enabled, until):
    from core.plastic import placenta_live_body as lb

    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")
    for name, value in zip(FLAGS, (enabled, until, None), strict=True):
        if value is not None:
            monkeypatch.setenv(name, value)
    opened = Mock(side_effect=AssertionError("a biography file was read"))
    for name in ("read_biography_window", "read_ledger", "read_biography", "default_state_dir"):
        monkeypatch.setattr(lb, name, opened, raising=False)
    for ask in QUESTIONS:
        assert bi.inquire(**ask)["reason"] == "continuous_body_off"
    opened.assert_not_called()


@pytest.mark.parametrize("moment", ["before any file", "while answering"])
@pytest.mark.parametrize("ask", QUESTIONS, ids=lambda q: q["operation"])
def test_consent_that_ends_midway_ends_the_answer(bi, monkeypatch, ask, moment):
    """The deadline can pass between any two steps. No file opens after it, nothing is said."""
    from core.plastic import placenta_live_body as lb

    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")
    monkeypatch.setenv(FLAGS[0], "1")
    monkeypatch.setenv(FLAGS[1], FUTURE)
    body = FakeBody(240)
    body.active = lb.live_continuous_body_active  # the real gate, asked in real time

    def expires_after(name):
        original = getattr(body, name)

        def reader(*args, **kwargs):
            found = original(*args, **kwargs)
            monkeypatch.setenv(FLAGS[1], PAST)
            return found

        monkeypatch.setattr(body, name, reader)

    if moment == "before any file":
        whole = body.peek

        def peek(**kwargs):
            found = whole(**kwargs)
            if kwargs.get("max_rows") is None:  # the trajectory is in hand, and time is up
                monkeypatch.setenv(FLAGS[1], PAST)
            return found

        body.peek = peek
    else:
        for name in ("summarize_interval", "compare_intervals", "read_ledger"):
            expires_after(name)
        expires_after("read_biography_window" if ask["operation"] == "life" else "moved_channels")
    out = bi.inquire(**ask, body=body)
    assert out == dict(
        operation=ask["operation"], status="unavailable", reason="continuous_body_off"
    )
    if moment == "before any file":
        assert not {"read_ledger", "read_biography_window"} & set(body.calls)


@pytest.mark.parametrize(
    "name,ask", [("read_ledger", QUESTIONS[3]), ("read_biography_window", QUESTIONS[4])]
)
def test_consent_that_ends_inside_a_reader_ends_its_reading(bi, caplog, name, ask):
    """Half A's readers open several files, and ask again before each one."""
    body, opened = FakeBody(240), []

    def reader(*args, permitted=None, **kwargs):
        for file in ("first", "second"):
            if permitted is not None and not permitted():
                raise PermissionError("continuous_body_unapproved")
            opened.append(file)
            body.on = False  # time runs out while the first is read
        raise AssertionError("read on without permission")

    setattr(body, name, reader)
    off = dict(operation=ask["operation"], status="unavailable", reason="continuous_body_off")
    assert bi.inquire(**ask, body=body) == off and opened == ["first"]
    assert not caplog.records  # nothing broke, so nothing is reported as broken
    # A file this process may not open is no end of consent, and is not called one.
    body.on, closed = True, Mock(side_effect=PermissionError(13, "denied"))
    setattr(body, name, closed)
    assert bi.inquire(**ask, body=body)["reason"] == "reader_unavailable"
    assert caplog.records and closed.call_args.kwargs["permitted"] == body.active


def test_half_as_real_readers_take_the_permission_they_are_given(tmp_path):
    """A reader without it is still served, so losing the name would go unnoticed."""
    from core.plastic import placenta_live_body as lb

    for read in (
        lambda: lb.read_ledger(tmp_path, "d" * 64, permitted=lambda: False),
        lambda: lb.read_biography_window(tmp_path, max_records=1, permitted=lambda: False),
    ):
        with pytest.raises(PermissionError, match="continuous_body_unapproved"):
            read()


@pytest.mark.parametrize("ask", QUESTIONS, ids=lambda q: q["operation"])
def test_the_question_cannot_see_the_ticks_it_causes(bi, ask):
    quiet = FakeBody(240)
    truth = bi.inquire(**ask, body=quiet)
    body = FakeBody(239, grow=True)  # every read now lives a loud tick of Maez's own activity
    body.r[:] = quiet.r[:239]
    answer = bi.inquire(**ask, body=body)
    assert answer["status"] == "ok" and answer["as_of_seq"] == 239 and len(body.rows) > 240
    if ask["operation"] == "interval":
        assert answer["interval"]["end_seq"] == 239
        assert answer["interval"]["own_activity_ticks"] == 1  # the tick already lived, no more
    if ask["operation"] == "life":
        assert answer["lived_ticks"] == 240
        assert truth["lived_ticks"] == 240


def test_interval_reports_a_window_and_only_counts_who_wrote(bi):
    body = FakeBody(240)
    body.arrivals = [MONO + 20.5, MONO + 190.2, MONO + 200.0, MONO + 900]
    out = bi.inquire("interval", window_s=60, body=body)
    truth = body.summarize_interval(body.rows, since_seq=179, as_of_seq=239)
    assert (out["interval"]["start_seq"], out["interval"]["end_seq"]) == (180, 239)
    assert out["interval"]["n_ticks"] == 60 and out["available"] == [0, 239]
    for key, value in truth.items():
        assert out["interval"][key] == pytest.approx(value, rel=1e-3), key
    assert out["dialogue_arrivals"] == dict(
        count=2,
        covers_window=True,
        recent=[["2027-01-15T08:03:10Z", 191], ["2027-01-15T08:03:20Z", 200]],
    )
    same = bi.inquire("interval", start_seq=180, end_seq=239, body=body)
    assert same["interval"] == out["interval"]
    everything = bi.inquire(body=body)
    assert everything["interval"]["n_ticks"] == 240
    assert everything["interval"]["with_own_activity_rank"] == "unknown"


def test_dialogue_that_may_be_missing_is_not_called_silence(bi):
    body = FakeBody(240)

    def heard():
        return bi.inquire("interval", window_s=60, body=body)["dialogue_arrivals"]

    opened = MONO + 179  # the moment the window opened
    for whole_since, covers in ((opened, True), (opened + 1, False), (math.inf, False)):
        body.whole_since = whole_since
        assert heard() == dict(count=0, covers_window=covers, recent=[])
    body.dialogue_arrivals = lambda: None
    assert heard() == "unknown"


def test_a_window_that_is_partly_or_wholly_gone_is_said_so(bi):
    body = FakeBody(700)
    body.capacity = 300
    out = bi.inquire("interval", start_seq=100, end_seq=450, body=body)
    assert out["clipped"] is True and out["available"] == [400, 699]
    assert out["interval"]["start_seq"] == 400
    out = bi.inquire("interval", start_seq=10, end_seq=20, body=body)
    assert (out["status"], out["reason"]) == ("unavailable", "outside_available_window")
    assert out["available"] == [400, 699] and "interval" not in out


def test_asking_for_more_time_than_is_held_says_so(bi):
    body = FakeBody(10)
    out = bi.inquire("interval", window_s=1e9, body=body)
    assert out["clipped"] is True and out["interval"]["n_ticks"] == 10
    for ask in (dict(operation="moved"), dict(operation="channel", channel=1)):
        assert bi.inquire(**ask, window_s="1e9", body=body)["clipped"] is True
        assert bi.inquire(**ask, body=body)["clipped"] is False  # no span asked, none missing
    assert bi.inquire("interval", window_s=10, body=body)["clipped"] is False
    assert bi.inquire("interval", window_s=10.5, body=body)["clipped"] is True
    # Ending in the past: what lies after the end is no part of the time that was found.
    assert bi.inquire("interval", window_s=5, end_seq=4, body=body)["clipped"] is False
    assert bi.inquire("interval", window_s=6, end_seq=4, body=body)["clipped"] is True


def test_a_past_window_never_shows_a_coupling_learned_after_it(bi):
    body = FakeBody(240)
    body.coupling[:150] *= 0.25  # what had been learned by then; the newest weights are larger
    past = dict(start_seq=100, end_seq=140)
    table = bi.inquire("moved", **past, body=body)["moved"]
    at = table["columns"].index("action_weight")
    assert len(table["rows"]) == 6
    for row in table["rows"]:
        assert row[at] == pytest.approx(row[0] / 5 * 0.25, rel=1e-3)
    out = bi.inquire("channel", channel=5, **past, body=body)
    assert out["coupling"] == dict(window_start=0.25, window_end=0.25)
    out = bi.inquire("channel", channel=5, start_seq=140, end_seq=200, body=body)
    assert out["coupling"] == dict(window_start=0.25, window_end=1.0)


def test_compare_tells_apart_two_experiences_with_the_same_averages(bi):
    body = FakeBody(8, channels=4)
    a = np.array([[1, 1, -1, -1], [-1, -1, 1, 1]] * 2, "f4") / 2
    body.r = np.vstack((a, a[:, [0, 2, 1, 3]]))
    out = bi.inquire("compare", interval_a=[0, 3], interval_b=[4, 7], body=body)
    assert out["mean_innovation_diff"] == 0 and out["comovement_distance"] > 0
    assert out["a"] == dict(start_seq=0, end_seq=3) and out["b"] == dict(start_seq=4, end_seq=7)
    table = out["comovement_shifts"]
    assert table["columns"][:2] == ["ch_i", "ch_j"] and len(table["rows"]) == 6
    alike = bi.inquire("compare", interval_a=[0, 3], interval_b=[0, 3], body=body)
    assert alike["comovement_distance"] == 0


def test_compare_refuses_two_different_hardware_bodies(bi):
    body = FakeBody(50)
    body.epoch = 1
    body.live(50)
    out = bi.inquire("compare", interval_a=[0, 40], interval_b=[60, 99], body=body)
    assert (out["status"], out["reason"]) == ("refused", "crosses_hardware_epochs")
    out = bi.inquire("interval", start_seq=40, end_seq=60, body=body)
    assert (out["status"], out["reason"]) == ("refused", "crosses_hardware_epochs")
    assert bi.inquire("interval", start_seq=50, end_seq=99, body=body)["status"] == "ok"


def test_moved_orders_and_caps_but_never_thresholds(bi):
    body = FakeBody(120, channels=40)
    body.r *= 1e-4  # everything barely moves; none of it is called nothing
    out = bi.inquire("moved", window_s=60, body=body)
    rows, columns = out["moved"]["rows"], out["moved"]["columns"]
    assert columns[:2] == ["channel", "rms_innovation"] and len(rows) == 8
    assert [r[1] for r in rows] == sorted((r[1] for r in rows), reverse=True)
    truth = body.moved_channels(body.r[60:], body.r[60:] ** 2, np.isfinite(body.r[60:]), top_k=8)
    assert [r[0] for r in rows] == [t["channel"] for t in truth]
    assert len(bi.inquire("moved", top_k=10_000, body=body)["moved"]["rows"]) == 16
    assert len(bi.inquire("moved", top_k=3, body=body)["moved"]["rows"]) == 3
    body.r[:] = np.nan
    assert bi.inquire("moved", body=body)["moved"] == dict(columns=[], rows=[])


def test_only_an_explicit_channel_question_ever_names_the_hardware(bi):
    body = FakeBody(240)
    for ask in QUESTIONS:
        out = json.dumps(bi.inquire(**ask, body=body))
        named = ask["operation"] == "channel"
        assert ("hwmon" in out) is named and ("/sys/" in out) is named
        assert ("read_ledger" in body.calls) is named, ask
        body.calls.clear()
    out = bi.inquire("channel", channel=2, window_s=60, body=body)
    assert out["address"] == dict(
        key=f"sys{SECRET_PATH}#2", path=SECRET_PATH, anchor="/sys/devices/pretend/hwmon/*/2",
        hwmon_name="chip",
    )  # fmt: skip
    truth = body.moved_channels(
        body.r[180:, [2]], body.r[180:, [2]] ** 2, np.ones((60, 1), bool), top_k=1
    )[0]
    assert out["stats"]["rms_innovation"] == pytest.approx(truth["rms_innovation"], rel=1e-3)
    assert out["stats"]["support"] == 60 and out["channel"] == 2
    assert out["coupling"] == dict(window_start=0.4, window_end=0.4)
    trace = out["trace"]
    assert trace["ticks_per_point"] == 4 and len(trace["innovation_mean"]) == 15
    assert trace["innovation_mean"][0] == pytest.approx(body.r[180:184, 2].mean(), rel=1e-2)
    peak = max(body.r[180:184, 2], key=abs)
    assert trace["innovation_peak"][0] == pytest.approx(peak, rel=1e-2)


def test_a_missing_ledger_is_unknown_and_a_tampered_one_is_refused(bi):
    body = FakeBody(240)
    body.ledger = "absent"
    out = bi.inquire("channel", channel=0, body=body)
    assert out["status"] == "ok" and out["address"] == "unknown" and out["stats"]["support"] == 240
    body.ledger = "tampered"
    out = bi.inquire("channel", channel=0, body=body)
    assert out["address"] == "refused_ledger_failed_verification"
    assert out["stats"]["support"] == 240 and SECRET_PATH not in json.dumps(out)
    out = bi.inquire("life", body=body)
    assert out == dict(
        operation="life", status="refused", reason="biography_failed_verification", as_of_seq=239
    )


def test_an_earlier_hardware_body_is_never_named_from_the_present_ledger(bi):
    body = FakeBody(50)
    body.epoch = 1
    body.live(50)
    out = bi.inquire("channel", channel=2, start_seq=0, end_seq=40, body=body)
    assert out["address"] == "unknown" and "read_ledger" not in body.calls
    assert out["stats"]["support"] == 41
    assert bi.inquire("channel", channel=2, body=body)["address"]["hwmon_name"] == "chip"


def test_a_silent_channel_is_unknown_and_a_steady_one_is_not_called_silent(bi):
    body = FakeBody(120)
    body.r[:, [1, 2]] = np.nan
    body.steady = [2]  # read on every tick, and never yet changed: nothing to compare
    unscored = dict(
        support=0, rms_innovation="unknown", max_abs_innovation="unknown",
        mean_action_gain="unknown",
    )  # fmt: skip
    for channel, arrived in ((1, 0), (2, 60)):
        out = bi.inquire("channel", channel=channel, window_s=60, body=body)
        assert out["stats"] == dict(unscored, arrived=arrived)
        assert set(out["trace"]["innovation_mean"]) == {None}
    stats = bi.inquire("channel", channel=3, window_s=60, body=body)["stats"]
    assert (stats["arrived"], stats["support"]) == (60, 60)


def test_life_tells_birth_age_gaps_and_changes_of_body(bi):
    body = FakeBody(240)
    body.arrivals = [MONO - 60, MONO + 239.0]
    out = bi.inquire("life", body=body)
    assert out["birth_utc"] == "2026-12-21T19:03:11Z"
    assert (out["lived_ticks"], out["hardware_epoch"], out["unfelt_channels"]) == (240, 0, 2)
    assert out["hardware_transitions"] == dict(
        columns=["seq", "utc", "hardware_epoch"], rows=[[100, "2027-01-15T08:01:40Z", 1]]
    )
    assert out["available"] == [0, 239]  # what RAM holds in detail; the gaps reach further back
    assert out["longest_gaps"] == dict(
        scope="whole_life",
        columns=["seq", "utc", "gap_s", "hardware_epoch"],
        rows=[[9, "2027-01-15T08:00:09Z", 3600.5, 0]],
    )
    assert out["dialogue_arrivals"]["recent"] == [
        ["2027-01-15T07:59:00Z", "unknown"],
        ["2027-01-15T08:03:59Z", 239],
    ]
    assert "seed" not in json.dumps(out)


def test_malformed_questions_are_refused_in_words(bi):
    body = FakeBody(240)
    for ask, reason in (
        (dict(operation="feelings"), "unknown_operation"),
        (dict(operation="channel"), "channel_must_be_0_to_5"),
        (dict(operation="channel", channel=6), "channel_must_be_0_to_5"),
        (dict(operation="channel", channel=-1), "channel_must_be_0_to_5"),
        (dict(operation="channel", channel=True), "channel_must_be_0_to_5"),
        (dict(operation="compare"), "interval_a_and_interval_b_must_be_start_seq_end_seq"),
        (
            dict(operation="compare", interval_a=[5, 1], interval_b=[0, 9]),
            "interval_a_and_interval_b_must_be_start_seq_end_seq",
        ),
        (dict(operation="interval", window_s=-3), "window_s_must_be_positive"),
        (dict(operation="interval", window_s="soon"), "window_s_must_be_positive"),
        (dict(operation="interval", start_seq=9, end_seq=3), "start_seq_after_end_seq"),
        (dict(operation="interval", start_seq="x"), "seq_must_be_a_whole_number"),
        (dict(operation="interval", window_s=10**400), "window_s_must_be_positive"),
    ):
        out = bi.inquire(**ask, body=body)
        assert (out["status"], out["reason"]) == ("refused", reason), ask
    # A model may write a number as text; the meaning is not in doubt.
    out = bi.inquire("channel", channel="2", window_s="60", top_k="3", body=body)
    assert out["status"] == "ok" and out["channel"] == 2 and out["stats"]["support"] == 60


@pytest.mark.parametrize(
    "loose",
    ["1e-1000", "1e0", "2.0", "1.0000000000000000001", " 2", "2 ", "1_0", "\u0662", "", "+", "0x1",
     "9" * 5000, 2.0, 1e-300, math.nan, math.inf, True, [2], {}],
    ids=lambda v: repr(v)[:24],
)  # fmt: skip
def test_what_is_not_exactly_a_whole_number_is_never_rounded_into_one(bi, loose):
    body = FakeBody(240)
    seq = "seq_must_be_a_whole_number"
    pair = "interval_a_and_interval_b_must_be_start_seq_end_seq"
    for ask, reason in (
        (dict(operation="channel", channel=loose), "channel_must_be_0_to_5"),
        (dict(operation="interval", start_seq=loose), seq),
        (dict(operation="interval", end_seq=loose), seq),
        (dict(operation="compare", interval_a=[loose, 9], interval_b=[0, 9]), pair),
        (dict(operation="moved", top_k=loose), "top_k_must_be_a_whole_number"),
    ):
        out = bi.inquire(**ask, body=body)
        assert (out["status"], out.get("reason")) == ("refused", reason), ask


def test_a_reader_that_is_missing_or_breaks_is_unavailable_not_a_crash(bi):
    body = FakeBody(240)
    body.peek = Mock(side_effect=AttributeError("peek_live_trajectory"))
    out = bi.inquire("interval", body=body)
    assert (out["status"], out["reason"]) == ("unavailable", "reader_unavailable")
    body.peek = lambda **_: None
    out = bi.inquire("life", body=body)
    assert (out["status"], out["reason"]) == ("unavailable", "no_live_trajectory")
    assert "read_biography_window" not in body.calls


def test_every_answer_reaches_maez_whole(bi):
    """The planner cuts a result at PLANNER_EVIDENCE_BUDGET characters."""
    from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

    body = FakeBody(3600, channels=256)
    for row in body.rows:
        row.update(ticks=10**9 + row["seq"], coupled_excess=-1.23456e-07 * (1 + row["seq"] % 7))
    body.r *= -1.23456e-05
    body.arrivals = [MONO + i for i in range(0, 3600, 3)]
    long = "/sys/devices/" + "x" * 900
    body.read_ledger = lambda *_: dict(
        channels=[
            dict(index=i, key=long, path=long, anchor=long, hwmon_name=long) for i in range(256)
        ]
    )
    window = body.read_biography_window(body.state_dir, end_seq=3599)
    window.update(transitions=window["transitions"] * 90, longest_gaps=window["longest_gaps"] * 90)
    body.read_biography_window = lambda *a, **k: window
    for ask in (
        dict(operation="interval", window_s=900),
        dict(operation="compare", interval_a=[0, 1700], interval_b=[1800, 3599], top_k=99),
        dict(operation="moved", top_k=99),
        dict(operation="channel", channel=255),
        dict(operation="life"),
    ):
        out = bi.inquire(**ask, body=body)
        text = bi.render(out)
        assert out["status"] == "ok" and len(text) <= PLANNER_EVIDENCE_BUDGET, (ask, len(text))
        seen = json.loads(text)
        assert seen.pop("trimmed", None) == (["address"] if ask["operation"] == "channel" else None)
        assert seen == dict(out, **({"address": seen["address"]} if "address" in seen else {}))
        json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("ugly", ["\x01", '"', "\\", "\u00e9", "\ud800", "/x"], ids=repr)
def test_a_long_hardware_name_costs_detail_and_never_the_answer(bi, ugly):
    from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

    body = FakeBody(240)
    name = f"/sys/devices/{ugly * 5000}/temp1_input"
    body.read_ledger = lambda *_: dict(
        channels=[dict(index=0, key=name, path=name, anchor=name, hwmon_name=name)]
    )
    out = bi.inquire("channel", channel=0, body=body)
    text = bi.render(out)
    text.encode()  # it is logged and sent as UTF-8
    assert len(text) <= PLANNER_EVIDENCE_BUDGET
    seen = json.loads(text)
    assert seen["trimmed"] == ["address"] and set(seen["address"]) == set(out["address"])
    assert "\u2026" in seen["address"]["path"] and seen["address"]["path"].endswith("input")
    for kept in ("status", "as_of_seq", "stats", "coupling", "trace"):
        assert seen[kept] == out[kept]


def test_detail_goes_step_by_step_and_an_answer_that_cannot_fit_says_so(bi):
    from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

    body = FakeBody(240)
    out = bi.inquire("channel", channel=0, body=body)
    wide = dict(out, trace=dict(out["trace"], own_activity=[0.123456789] * 200))
    seen = json.loads(bi.render(wide))  # one series too long: that series goes, the others stay
    assert "trace" in seen["trimmed"] and "own_activity" not in seen["trace"]
    assert seen["trace"]["innovation_mean"] == out["trace"]["innovation_mean"]
    out = bi.inquire("moved", top_k=16, body=FakeBody(240, channels=40))
    wide = dict(
        out, moved=dict(out["moved"], rows=[r + [0.123456789] * 12 for r in out["moved"]["rows"]])
    )
    seen = json.loads(bi.render(wide))  # fmt: skip
    kept = seen["moved"]["rows"]
    assert seen["trimmed"] == ["moved"] and 4 < len(kept) < 16
    assert kept == wide["moved"]["rows"][: len(kept)]  # the least moved are the ones left out
    assert len(bi.render(wide)) <= PLANNER_EVIDENCE_BUDGET
    text = bi.render(dict(operation="life", as_of_seq=7, status="ok", birth_utc="x" * 9999))
    assert json.loads(text) == dict(
        operation="life", as_of_seq=7, status="unavailable", reason="answer_too_long"
    )


# ── the action, and what removing Maez leaves behind ───────────────────────


@pytest.fixture
def engine(monkeypatch):
    from core.actions import action_engine as ae

    for name in ("_quality_tracker", "_trust_tracker", "action_logger", "_covenant_logger"):
        monkeypatch.setattr(ae, name, Mock())
    return ae.ActionEngine()


def test_the_action_is_a_discoverable_tier_zero_read(engine):
    from core.actions import action_engine as ae
    from core.cognition import capability_discovery as discovery

    row = discovery.registry(engine)["body_inquire"]
    assert (row["tier"], row["owner_route"], row["ambient_route"]) == (0, "direct", "direct")
    assert row["family"] == "body-proprioception"
    assert "body_inquire" in ae.ActionEngine._READ_ONLY_ACTIONS
    doc = ae.ActionEngine._do_body_inquire.__doc__
    assert re.search(r"read.only", doc, re.I)
    for word in ("interval", "compare", "moved", "channel", "life", "arrived", "support"):
        assert word in doc
    assert not re.search(r"\b(should|must|try|recommend\w*|useful|helps?|remember to|you)\b", doc)


def test_the_action_returns_the_answer_through_the_real_dispatcher(engine, bi, monkeypatch):
    from core.cognition import capability_discovery as discovery

    monkeypatch.setattr(bi, "LIVE", FakeBody(240))
    for mode in ("owner", "ambient"):
        result = discovery.dispatch_selected(
            engine, "body_inquire", {"operation": "interval", "window_s": 60}, mode=mode
        )
        assert result.success, result.error
        assert json.loads(result.output)["interval"]["n_ticks"] == 60
    assert engine.body_inquire(operation="life").success
    monkeypatch.setattr(bi, "LIVE", FakeBody(active=False))
    result = engine.body_inquire()
    assert result.success and json.loads(result.output)["reason"] == "continuous_body_off"


@pytest.mark.parametrize("ask", QUESTIONS, ids=lambda q: q["operation"])
def test_consent_that_ends_while_the_answer_is_written_ends_the_answer(
    engine, bi, monkeypatch, ask
):
    body, written = FakeBody(240), []
    monkeypatch.setattr(bi, "LIVE", body)

    def dumps(packet, **how):
        written.append(packet["status"])
        body.on = False  # the numbers were read with permission; it ends before they are given
        return json.dumps(packet, **how)

    monkeypatch.setattr(bi, "json", SimpleNamespace(dumps=dumps))
    result = engine.body_inquire(**ask)
    assert result.success and written[0] == "ok"
    assert json.loads(result.output) == dict(
        operation=ask["operation"], status="unavailable", reason="continuous_body_off"
    )


def test_the_tick_in_which_the_host_shows_as_busy_is_not_in_the_answer(engine, bi, monkeypatch):
    """The engine marks the action slot before the question runs. A tick then is Maez asking."""
    from core.plastic import placenta_live_body as lb

    body = FakeBody(240)

    class Busy:
        def __enter__(self):
            body.live(1, loud=True)

        def __exit__(self, *exc):
            body.live(1, loud=True)

    monkeypatch.setattr(lb, "activity_span", lambda slot: Busy())
    monkeypatch.setattr(bi, "LIVE", body)
    out = json.loads(engine.body_inquire(operation="interval", window_s=60).output)
    assert len(body.rows) == 242  # the busy ticks were really lived
    assert out["as_of_seq"] == 239 and out["interval"]["own_activity_ticks"] == 0
    # The next question starts from its own moment, where the last one is honest history.
    out = json.loads(engine.body_inquire(operation="interval", window_s=60).output)
    assert out["as_of_seq"] == 241 and out["interval"]["own_activity_ticks"] == 2
    # Nothing a model writes can choose the tick.
    for name in ("as_of_seq", "as_of", "newest", "body"):
        result = engine.body_inquire(operation="interval", **{name: 3})
        assert not result.success and not result.execution_started, name


def test_the_fixed_tick_belongs_to_one_question_on_one_thread(bi):
    import threading

    body, seen = FakeBody(240), []

    def ask():
        seen.append(bi.inquire(body=body)["as_of_seq"])

    with bi.asking(body=body):
        body.live(3)
        ask()
        other = threading.Thread(target=ask)
        other.start()
        other.join()
        with bi.asking(body=body):
            body.live(1)
            ask()
        ask()
    ask()
    assert seen == [239, 242, 242, 239, 243]
    with pytest.raises(KeyError), bi.asking(body=body):
        raise KeyError("the question broke")
    body.live(1)
    ask()
    assert seen[-1] == 244
    # A host that found nothing to fix gets no answer: a later tick could be its own doing.
    body.alive = False
    with bi.asking(body=body):
        body.alive = True
        assert bi.inquire(body=body)["reason"] == "no_live_trajectory"
    # Off: the host's own preparation reads nothing either.
    off = FakeBody(active=False)
    with bi.asking(body=off):
        assert bi.inquire(body=off)["reason"] == "continuous_body_off"
    assert set(off.calls) == {"active"}


def test_s7_classes_the_read_as_routine_custody():
    from core.governance import operator_user_boundary as s7

    assert s7.derive_work_class(action="body_inquire", params={}) == "routine_custody"


def test_without_maez_nothing_ever_asks(bi, monkeypatch):
    asked = Mock(side_effect=AssertionError("asked without Maez"))
    monkeypatch.setattr(bi, "inquire", asked)
    body = FakeBody(240)
    for _ in range(5):
        look = bi.prepare_look(body=body, now_ns=body.now_ns)
        bi.mark_look_delivered([look], look.line)
        bi.presence_summary(body=body)
        body.live(10)
    asked.assert_not_called()
    callers = set()
    for folder in ("core", "daemon", "skills", "scripts"):
        for path in (ROOT / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "body_inquire" not in text and "body_inquiry" not in text:
                continue
            for node in ast.walk(ast.parse(text)):
                called = getattr(node, "func", None)
                name = getattr(called, "attr", getattr(called, "id", None))
                if name in ("inquire", "answer_text", "body_inquire", "_do_body_inquire"):
                    callers.add((str(path.relative_to(ROOT)), name))
    assert callers == {
        ("core/actions/action_engine.py", "answer_text"),
        ("core/plastic/body_inquiry.py", "inquire"),  # from ``answer_text`` itself
    }


def test_no_prompt_tells_maez_to_look():
    from daemon import maez_daemon as md

    for text in (md._STATIC_CYCLE_INSTRUCTIONS, md._QUIET_CYCLE_INSTRUCTIONS):
        assert "body_inquire" not in text


def test_every_contract_name_binds_to_half_a(bi):
    for name in bi.CONTRACT:
        assert callable(getattr(bi.LIVE, name)), name
    with pytest.raises(AttributeError):
        bi.LIVE.anything_else


@pytest.fixture
def bus(tmp_path, monkeypatch, bi):
    """The real event bus: its producer, queue, drain and ring. Its thread runs and only waits."""
    from core.plastic import event_bus
    from core.plastic.sensory_world import SensoryEvent

    clock = SimpleNamespace(now=MONO - 100)
    monkeypatch.setattr(event_bus, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(event_bus.BodyEventBus, "_run_loop", lambda self: self._stop_evt.wait())
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")
    made = event_bus.BodyEventBus(
        state_dir=tmp_path / "world", workshop_dir=tmp_path / "garden", repo_root=tmp_path
    )
    monkeypatch.setattr(event_bus, "_LIVE_BUS", made)
    made.start()
    made.world.ingest(SensoryEvent(MONO - 90, "net_flow", (0.1,)), train=False)
    body = FakeBody(240)
    body.dialogue_arrivals = bi.LIVE.dialogue_arrivals

    def say(at, size=10):
        return event_bus.enqueue_dialogue(char_len=size, has_media=False, arrival_mono=at)

    def heard():
        """Of the minute from MONO + 179 to MONO + 239."""
        out = bi.inquire("interval", window_s=60, body=body)["dialogue_arrivals"]
        return out["count"], out["covers_window"]

    yield SimpleNamespace(it=made, say=say, clock=clock, heard=heard)
    made.stop()


def test_an_arrival_counts_the_same_at_every_step_of_being_recorded(bi, bus, monkeypatch):
    """Two of one length. While the later one was in neither queue nor ring, the first took
    its time and left the window: 1, 0, 1."""
    ingest, seen = bus.it.world.ingest, []

    def step(*args, **kwargs):
        seen.append(bus.heard())
        ingest(*args, **kwargs)
        seen.append(bus.heard())

    monkeypatch.setattr(bus.it.world, "ingest", step)
    assert bus.heard() == (0, True)
    for at in (MONO + 200, MONO + 300):
        assert bus.say(at)
    seen.append(bus.heard())
    bus.it._drain_dialogue(MONO + 301)
    assert seen == [(1, True)] * 5


def test_an_arrival_keeps_its_own_time_however_late_and_in_whatever_order(bi, bus):
    for at in (110.0, 105.0, 112.0):  # planning held them back, and the second longest
        assert bus.say(at, size=int(at))
    heard = bi.LIVE.dialogue_arrivals()
    # Times, never what was said or how much of it.
    assert heard == dict(mono_s=[105.0, 110.0, 112.0], whole_since=MONO - 100)


def test_older_arrivals_never_push_a_newer_one_out_unsaid(bus):
    assert bus.say(MONO + 230)
    for i in range(2000):  # late reports of a flood that was over before the window opened
        assert bus.say(MONO + i % 170)
    assert bus.heard() == (1, True)
    assert all(bus.say(MONO + 180 + i / 100) for i in range(2000))
    count, whole = bus.heard()
    assert 60 < count < 2000 and whole is False  # RAM is bounded; what it lost is said


def test_an_arrival_the_bus_refused_or_never_heard_is_no_silence(bus, monkeypatch):
    from core.plastic import event_bus

    assert bus.heard() == (0, True)
    thread = bus.it._thread
    bus.it._thread = SimpleNamespace(is_alive=lambda: False)
    assert not bus.say(MONO + 170) and bus.heard() == (0, True)  # before the window opened
    assert not bus.say(MONO + 181) and bus.heard() == (0, False)
    assert not bus.say(MONO + 5) and bus.heard() == (0, False)  # an older gap hides no newer one
    assert not bus.it._dialogue  # refused is refused for learning too
    bus.it._thread = thread
    assert bus.say(MONO + 200) and bus.heard() == (1, False)  # listening again, the gap remains

    def renewed(at):
        bus.it.stop()
        bus.clock.now = at
        bus.it.start()

    renewed(MONO + 179)
    assert bus.heard() == (1, True)
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")
    assert not bus.say(MONO + 190)
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")
    assert bus.heard() == (1, False)
    renewed(MONO + 179)
    bus.clock.now = MONO + 195
    assert not bus.say(float("nan")) and bus.heard() == (1, False)  # by now, at the latest
    renewed(MONO + 180)
    assert bus.heard() == (1, False)  # what came while it was stopped, nobody can tell
    monkeypatch.setattr(event_bus, "_LIVE_BUS", None)
    with pytest.raises(TypeError):
        bus.heard()  # "unknown", and no numbers


def test_a_bus_that_never_listened_certifies_nothing(bi, tmp_path, monkeypatch):
    from core.plastic import event_bus

    made = event_bus.BodyEventBus(
        state_dir=tmp_path / "w", workshop_dir=tmp_path, repo_root=tmp_path
    )
    monkeypatch.setattr(event_bus, "_LIVE_BUS", made)
    assert bi.LIVE.dialogue_arrivals() == dict(mono_s=[], whole_since=math.inf)
    monkeypatch.setattr(event_bus, "_LIVE_BUS", None)
    assert bi.LIVE.dialogue_arrivals() is None


def test_arrivals_reported_at_once_are_all_kept(bi, bus):
    import sys
    import threading

    switch = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        senders = [
            threading.Thread(target=lambda n=n: [bus.say(MONO + n + i / 64) for i in range(30)])
            for n in range(8)
        ]
        for sender in senders:
            sender.start()
        for sender in senders:
            sender.join()
    finally:
        sys.setswitchinterval(switch)
    heard = bi.LIVE.dialogue_arrivals()
    assert len(heard["mono_s"]) == 240 and heard["whole_since"] == MONO - 100
    assert heard["mono_s"] == sorted(heard["mono_s"])


def test_the_message_being_answered_counts_before_its_turn_is_over(bi, bus, monkeypatch):
    """The bus hears of a message when its turn is answered. Maez may look before that."""
    from daemon.dialogue import after_chat_snapshot, inbound_dialogue

    def count():
        return len(bi.LIVE.dialogue_arrivals()["mono_s"])

    def report():
        after_chat_snapshot(source="web", arrival_mono=1.0, char_len=5, has_media=False)

    def reported_meanwhile(whole=bus.it.dialogue_arrivals_snapshot):
        report()
        return whole()

    with inbound_dialogue(char_len=5):
        assert count() == 1
        report()
        assert count() == 1
    assert count() == 1
    with monkeypatch.context() as during, inbound_dialogue(char_len=5):
        during.setattr(bus.it, "dialogue_arrivals_snapshot", reported_meanwhile)
        assert count() == 2  # one more, neither lost nor counted twice
    with inbound_dialogue(char_len=5, internal=True):
        assert count() == 2  # nobody wrote

    # Cross-thread: a background thought looking while another turn is still planning sees it.
    entered, release = threading.Event(), threading.Event()
    seen_other_thread = []

    def other_turn():
        with inbound_dialogue(char_len=7):
            entered.set()
            release.wait(timeout=5.0)

    worker = threading.Thread(target=other_turn)
    worker.start()
    try:
        assert entered.wait(timeout=5.0)
        seen_other_thread.append(count())
    finally:
        release.set()
        worker.join(timeout=5.0)
    assert seen_other_thread == [3]
    assert count() == 3  # still 3 once that turn exits and submits to the bus


def test_unreadable_real_ledger_and_window_files_report_reader_unavailable(bi, tmp_path):
    """Real filesystem PermissionError wrapped by Half A is reader_unavailable, not corruption."""
    import os
    from core.plastic import placenta_lifelong_core as plc
    from core.plastic import placenta_live_body as lb

    if os.geteuid() == 0:
        pytest.skip("root bypasses chmod 000")

    state_dir = tmp_path / "bio"
    rows = [
        dict(
            index=i,
            key=f"sys/fake/temp{i}_input",
            path=f"/sys/fake/temp{i}_input",
            row="",
            column=0,
            group="/sys/fake",
            anchor=f"/sys/fake/temp{i}_input",
            hwmon_name="chip",
        )
        for i in range(4)
    ]
    digest = lb._digest_rows(rows, "key")

    class _Stream:
        n = 4

        def __init__(self):
            self.k = 0

        def sample(self):
            self.k += 1
            return np.arange(4, dtype=np.float64) * self.k + 0.25, 1.0

        def ledger_digest(self):
            return digest

        def ledger_entries(self):
            return list(rows)

        def close(self):
            pass

    clock = [WALL]

    def wall():
        clock[0] += 1.0
        return clock[0]

    life = lb.ContinuousLife(
        state_dir,
        plc.LifelongBodyCore,
        _Stream(),
        wall=wall,
        segment_records=3,
        checkpoint_records=10,
    )
    for _ in range(6):
        life.tick()
    life.close()

    # Build a valid window index & seal by reading once cleanly first.
    lb.read_biography_window(state_dir, end_seq=5, max_records=1)

    ledger_path = state_dir / "ledgers" / f"{digest}.json"
    idx_files = sorted((state_dir / "windows").glob("*.json"))
    seal_files = sorted((state_dir / "windows").glob("*.seal"))
    assert ledger_path.exists() and idx_files and seal_files

    body = FakeBody(6, channels=4, state_dir=str(state_dir))
    body.digest = digest
    body.BiographyError = lb.BiographyError
    body.read_ledger = lb.read_ledger
    body.read_biography_window = lb.read_biography_window

    # Clean baseline works.
    assert bi.inquire("channel", channel=0, body=body)["status"] == "ok"
    assert bi.inquire("life", body=body)["status"] == "ok"

    # Unreadable ledger, window index, or window seal -> reader_unavailable (NOT corruption).
    for locked_path, op_kwargs in (
        (ledger_path, dict(operation="channel", channel=0)),
        (idx_files[0], dict(operation="life")),
        (seal_files[0], dict(operation="life")),
    ):
        orig_mode = locked_path.stat().st_mode & 0o777
        try:
            locked_path.chmod(0o000)
            out = bi.inquire(**op_kwargs, body=body)
            assert out["status"] == "unavailable"
            assert out["reason"] == "reader_unavailable"
        finally:
            locked_path.chmod(orig_mode)

    # Genuine corruption STILL reports verification failure, never masked as reader_unavailable.
    ledger_path.chmod(0o600)
    ledger_path.write_text("{corrupt", encoding="utf-8")
    out = bi.inquire("channel", channel=0, body=body)
    assert out["status"] == "ok" and out["address"] == "refused_ledger_failed_verification"


def test_cancelled_parent_does_not_hide_executor_submitting_arrival(bi, bus, monkeypatch):
    """Parent cancellation while an executor holds the popped arrival never certifies silence."""
    from core.plastic import event_bus
    from core.routing.brain_gateway import copy_current_context_callable
    from daemon.dialogue import after_chat_snapshot, inbound_dialogue

    at = MONO + 200.0
    monkeypatch.setattr("daemon.dialogue.time.monotonic", lambda: at)
    real_enqueue = event_bus.enqueue_dialogue
    entered_submit, release_submit = threading.Event(), threading.Event()

    def slow_enqueue(*args, **kwargs):
        entered_submit.set()
        release_submit.wait(timeout=5.0)
        return real_enqueue(*args, **kwargs)

    monkeypatch.setattr(event_bus, "enqueue_dialogue", slow_enqueue)

    observed = []
    worker = None
    with inbound_dialogue(char_len=9):
        submit_in_executor = copy_current_context_callable(
            lambda: after_chat_snapshot(source="web", arrival_mono=at, char_len=9, has_media=False)
        )
        worker = threading.Thread(target=submit_in_executor)
        worker.start()
        assert entered_submit.wait(timeout=5.0)
        observed.append(bus.heard())  # while executor is mid-submit inside parent scope
    # Parent exited (e.g., asyncio cancellation) while executor is STILL blocked inside submit!
    observed.append(bus.heard())
    release_submit.set()
    worker.join(timeout=5.0)
    observed.append(bus.heard())

    assert observed == [(1, True), (1, True), (1, True)]


def test_failed_enqueue_invalidates_dialogue_coverage(bi, bus, monkeypatch):
    """An enqueue error must abstain on coverage rather than certify silence."""
    from core.plastic import event_bus
    from daemon.dialogue import inbound_dialogue

    at = MONO + 200.0
    monkeypatch.setattr("daemon.dialogue.time.monotonic", lambda: at)
    monkeypatch.setattr(event_bus, "enqueue_dialogue", Mock(side_effect=RuntimeError("boom")))
    with inbound_dialogue(char_len=9):
        pass
    assert bus.heard() == (0, False)


def test_equal_timestamp_pending_arrivals_do_not_collapse(bi, bus, monkeypatch):
    """Two distinct inbound turns sharing a monotonic timestamp stay count=2 across handoff."""
    from daemon.dialogue import after_chat_snapshot, inbound_dialogue

    at = MONO + 200.0
    monkeypatch.setattr("daemon.dialogue.time.monotonic", lambda: at)

    both_entered = threading.Barrier(3)
    release_first = threading.Event()
    release_second = threading.Event()
    first_done = threading.Event()

    def turn_one():
        with inbound_dialogue(char_len=5):
            both_entered.wait(timeout=5.0)
            release_first.wait(timeout=5.0)
            after_chat_snapshot(source="web", arrival_mono=at, char_len=5, has_media=False)
        first_done.set()

    def turn_two():
        with inbound_dialogue(char_len=6):
            both_entered.wait(timeout=5.0)
            release_second.wait(timeout=5.0)
            after_chat_snapshot(source="web", arrival_mono=at, char_len=6, has_media=False)

    t1 = threading.Thread(target=turn_one)
    t2 = threading.Thread(target=turn_two)
    t1.start()
    t2.start()
    try:
        both_entered.wait(timeout=5.0)
        c_both_pending = bus.heard()
        release_first.set()
        assert first_done.wait(timeout=5.0)
        c_one_landed_one_pending = bus.heard()
    finally:
        release_first.set()
        release_second.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
    c_both_landed = bus.heard()

    assert [c_both_pending, c_one_landed_one_pending, c_both_landed] == [
        (2, True),
        (2, True),
        (2, True),
    ]


# ── the hardcoded verdict is gone ──────────────────────────────────────────


def test_the_body_feel_reports_numbers_and_no_verdict_about_a_shift(tmp_path, monkeypatch):
    from core.plastic import bridge

    organ = bridge.LivePlasticOrgan(tmp_path / "organ")
    snapshot, texts = organ.physiology_snapshot(), []
    for shifted in (False, True):
        monkeypatch.setattr(
            organ, "physiology_snapshot", lambda s=shifted: dict(snapshot, body_shift_felt=s)
        )
        texts.append(organ.format_body_feel())
    assert texts[0] == texts[1] and "SHIFT" not in texts[1] and "surprise=" in texts[1]


# ── presence ───────────────────────────────────────────────────────────────


def presence_frame(**extra):
    return dict(
        cycle_count=3, stage="cycle_sleep", sensory={}, regulator=dict(target_cycle_s=30),
        jobs=[], learning={}, now=1000, **extra,
    )  # fmt: skip


def test_presence_carries_the_numbers_of_the_last_delivered_look(bi):
    body = FakeBody(240)
    summary = bi.presence_summary(body=body, now_ns=body.now_ns)
    assert summary == dict(lived_ticks=240, hardware_epoch=0, channels=6, arrived=3)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    bi.mark_look_delivered([look], look.line)
    body.live(12)
    body.calls.clear()
    summary = bi.presence_summary(body=body, now_ns=body.now_ns)
    # Published on every progress step, so it stays cheap: one row, and no channel arrays.
    assert body.calls == ["snapshot", "peek rows only", "active"]
    assert summary["lived_ticks"] == 252 and summary["last_look_age_s"] == 12
    assert summary["with_own_activity"] == look.shown["with_own_activity"]


def test_presence_never_shows_another_hardware_bodys_look_as_this_ones(bi):
    body = FakeBody(240)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert (look.ledger_digest, look.hardware_epoch) == ("d" * 64, 0)
    bi.mark_look_delivered([look], look.line)
    now_only = {"lived_ticks", "hardware_epoch", "channels", "arrived"}
    # Use the same synthetic clock for publication and observation, including after live().
    assert set(bi.presence_summary(body=body, now_ns=body.now_ns - 1)) == now_only
    assert bi.presence_summary(body=body, now_ns=body.now_ns)["last_look_age_s"] == 0
    assert set(bi.presence_summary(body=body, now_ns=body.now_ns)) > now_only
    for change in (dict(digest="e" * 64), dict(epoch=1), dict(state_dir="/life/b")):
        before = {name: getattr(body, name) for name in change}
        vars(body).update(change)
        body.live(1)
        assert set(bi.presence_summary(body=body, now_ns=body.now_ns)) == now_only, change
        vars(body).update(before)
        body.live(1)
        assert set(bi.presence_summary(body=body, now_ns=body.now_ns)) > now_only
    body.peek = lambda **_: None  # what cannot be tied to this body is not shown as its own
    assert set(bi.presence_summary(body=body, now_ns=body.now_ns)) == now_only


def test_presence_projects_a_closed_bounded_summary_and_old_files_still_parse(
    tmp_path, monkeypatch
):
    from core.infra import presence

    path = tmp_path / "presence_snapshot.json"
    monkeypatch.setattr(presence, "snapshot_path", lambda: path)
    publisher = presence.PresencePublisher()
    publisher.publish(
        **presence_frame(
            continuous_body=dict(
                lived_ticks=252, hardware_epoch=0, channels=256, arrived=17, last_look_age_s=12.0,
                with_own_activity=-0.11, with_own_activity_rank=0.89, without_own_activity=math.nan,
                without_own_activity_rank=3.0, path=SECRET_PATH, secret="private",
            )
        )
    )  # fmt: skip
    expected = dict(
        lived_ticks=252, hardware_epoch=0, channels=256, arrived=17, last_look_age_s=12.0,
        with_own_activity=-0.11, with_own_activity_rank=0.89, without_own_activity=None,
        without_own_activity_rank=None,
    )  # fmt: skip
    seen = presence.read_presence(now=1001)
    assert seen["state"] == "live" and seen["continuous_body"] == expected
    assert "private" not in path.read_text() and "hwmon" not in path.read_text()
    old = json.loads(path.read_text())
    old.pop("continuous_body")
    path.write_text(json.dumps(old))
    seen = presence.read_presence(now=1001)
    assert seen["state"] == "live" and seen["continuous_body"] is None
    for damaged in ("text", [1], 7):
        path.write_text(json.dumps(dict(old, continuous_body=damaged)))
        seen = presence.read_presence(now=1001)
        assert seen["state"] == "live" and seen["continuous_body"] is None
    publisher.publish(**presence_frame())  # an older caller, and a body that is off
    assert presence.read_presence(now=1001)["continuous_body"] is None


# ── the daemon: prepared, sent, and only then counted as a look ────────────


def reply(content):
    return SimpleNamespace(
        message=SimpleNamespace(content=content, thinking=""), finish_reason="stop",
        completion_tokens=5, prompt_tokens=5,
    )  # fmt: skip


@pytest.fixture
def cycle(bi, monkeypatch):
    """The daemon's real _reason with scripted memory, manifest and model."""
    from core.cognition import capability_discovery as discovery
    from core.cognition import capability_manifest as manifest
    from core.cognition import envelope_builder
    from core.learning import ordinary_experience
    from core.routing import generation_boundary, llm_client
    from daemon import maez_daemon as md

    daemon = object.__new__(md.MaezDaemon)
    vars(daemon).update(
        cycle_count=11, running=True, _last_owner_interaction_ts=4, actions=Mock(), memory=Mock(),
        system_prompt="system", _cycle_recall_context={}, _last_screen_obs=None,
        _builder_audit_log=None, _builder_hwm=None, _builder_hwm_file=None, _last_git_context="",
        _last_reddit_block="", _last_public_context="", _proactive_search_context="",
        _capability_result_context="", _capability_native_result="",
        _capability_discovery_result="", _github_legacy_enabled=False, _continuity_active=False,
        _get_circadian_context=lambda: "", _cycle_feed_time_sense_line=lambda: "",
        _ordinary_technical_packets=lambda snap: (), _reason_progress=Mock(),
        _prepare_permissioned_history=lambda decision: (decision, None),
        _route_capability_nomination=Mock(return_value=None),
    )  # fmt: skip
    daemon.actions._capability_registry.return_value = {}
    daemon.memory.recall_for_cycle.return_value = {"raw": [], "daily": [], "core": []}
    daemon.memory.format_for_prompt_with_receipt.return_value = ("", {})
    daemon.memory.memory_stats.return_value = {"raw": 0, "daily": 0, "core": 0}
    monkeypatch.setattr(md, "format_snapshot", lambda _: "fixture")
    monkeypatch.setattr(md, "_own_operation_report_text", lambda: "")
    monkeypatch.setattr(md, "_cycle_focused_enabled", lambda: False)
    monkeypatch.setattr(md.time, "sleep", lambda _: None)
    monkeypatch.setattr(envelope_builder, "build_envelope", lambda **k: None)
    monkeypatch.setattr(envelope_builder, "render_envelope_for_prompt", lambda x: "")
    monkeypatch.setattr(ordinary_experience, "runtime_scope", lambda *a, **k: None)
    monkeypatch.setattr(manifest, "build_manifest", lambda **k: [])
    monkeypatch.setattr(manifest, "render_manifest", lambda entries: "tools")
    monkeypatch.setattr(discovery, "bootstrap", lambda *a, **k: "contract")
    monkeypatch.setattr(generation_boundary, "context_window", lambda: 100_000)
    monkeypatch.setattr(generation_boundary, "prompt_size", lambda m: len(repr(m)))
    chat = Mock(return_value=reply("<final>HEARTBEAT_OK</final>"))
    monkeypatch.setattr(llm_client, "chat", chat)
    body = FakeBody(240)
    monkeypatch.setattr(bi, "LIVE", body)
    return SimpleNamespace(
        md=md, daemon=daemon, chat=chat, body=body, bi=bi, settle=lambda: daemon._settle_body_look(),
        run=lambda: daemon._reason({"day_of_week": "Monday", "time_of_day": "night"}),
        sent=lambda: chat.call_args.kwargs["messages"][-1]["content"],
    )  # fmt: skip


@pytest.mark.parametrize("focused", [False, True])
def test_a_finished_cycle_that_carried_the_line_is_a_look(cycle, monkeypatch, focused):
    monkeypatch.setattr(cycle.md, "_cycle_focused_enabled", lambda: focused)
    cycle.run()
    assert cycle.sent().count("CONTINUOUS BODY since_last_s=unknown window_s=240 ") == 1
    assert "\n channels=" not in cycle.sent()
    assert cycle.bi._CURSOR is None  # answered, and not yet audited
    cycle.settle()
    assert cycle.bi._CURSOR.seq == 239
    cycle.body.live(9)
    cycle.run()
    cycle.settle()
    line = re.search(r"CONTINUOUS BODY.*", cycle.sent())[0]
    assert "window_s" not in line and "lived_ticks=249" in line
    assert cycle.bi._CURSOR.seq == 248
    cycle.run()  # nothing lived since: nothing to say, and nothing to settle
    cycle.settle()
    assert "CONTINUOUS BODY" not in cycle.sent() and cycle.bi._CURSOR.seq == 248


def test_a_line_the_evidence_budget_dropped_is_not_a_look(cycle, monkeypatch):
    from functools import partial

    monkeypatch.setattr(cycle.md, "_cycle_focused_enabled", lambda: True)
    monkeypatch.setattr(
        cycle.md,
        "_build_cycle_focused_prompt",
        partial(cycle.md._build_cycle_focused_prompt, budget_tokens=1),
    )
    cycle.daemon._last_git_context = "uncommitted files"
    cycle.run()
    cycle.settle()
    assert cycle.chat.called and "CONTINUOUS BODY" not in cycle.sent()
    assert cycle.bi._CURSOR is None


@pytest.mark.parametrize(
    "failure",
    [
        "backend",
        "preempted",
        "cut",
        "cut and repaired",
        "malformed",
        "empty",
        "preempted later",
        "end unknown",
    ],  # fmt: skip
)
def test_a_cycle_that_never_finished_is_not_a_look(cycle, monkeypatch, failure):
    from core.cognition import capability_manifest
    from core.routing.cancellable_brain_call import BrainPreempted
    from core.self_dev import autonomous_explore

    cut = reply("<final>I was about to")
    cut.finish_reason = "length"
    if failure == "backend":
        cycle.chat.side_effect = ValueError("x")
    elif failure == "preempted":
        cycle.chat.side_effect = BrainPreempted("owner")
    elif failure in ("cut", "cut and repaired"):
        cycle.chat.return_value = cut
    elif failure == "malformed":
        cycle.chat.return_value = SimpleNamespace(message=None, finish_reason="stop")
    elif failure == "empty":
        cycle.chat.return_value = reply("")
    elif failure == "end unknown":  # nobody said that this was all of it
        cycle.chat.return_value.finish_reason = None
    else:
        cycle.daemon._route_capability_nomination.side_effect = BrainPreempted("owner")
    if failure == "cut and repaired":
        # The words that were kept came from another frame, built after the cut one.
        session = autonomous_explore.AutonomousSessionResult(stop_reason="done", final_text="DONE")
        monkeypatch.setattr(autonomous_explore, "run_autonomous_session", lambda **_: session)
        offers = [SimpleNamespace(capability="read_file")]
        monkeypatch.setattr(capability_manifest, "build_manifest", lambda **_: offers)
    raised = dict(malformed=AttributeError).get(failure, BrainPreempted)
    if failure in ("preempted", "malformed", "preempted later"):
        with pytest.raises(raised):
            cycle.run()
    else:
        said = cycle.run()
        kept = {
            "empty": "(empty response)",
            "cut and repaired": "DONE",
            "end unknown": "HEARTBEAT_OK",
        }
        assert said == kept.get(failure)
    assert "CONTINUOUS BODY" in cycle.sent() and cycle.bi._CURSOR is None
    cycle.settle()
    assert cycle.bi._CURSOR is None


def test_the_loop_settles_a_look_only_when_audited_and_kept_and_forgets_all_others(cycle):
    """The loop itself cannot run here. Where it settles, and what it clears, is its source."""
    import inspect
    import textwrap

    cycle.run()
    assert cycle.daemon._body_look_receipt is not None
    cycle.chat.side_effect = ValueError("the next cycle failed")
    cycle.run()
    cycle.settle()
    assert cycle.bi._CURSOR is None

    tree = ast.parse(textwrap.dedent(inspect.getsource(cycle.md.MaezDaemon._loop)))
    settle, forget = "self._settle_body_look()", "self._body_look_receipt = None"
    held = [n for n in ast.walk(tree) if isinstance(n, ast.stmt) and ast.unparse(n) == settle]
    assert len(held) == 2
    # The branch that audits, stores and only then settles, as steps of one block: an audit
    # that raises forgets the look, and a halt or a failed store leaves before the last one.
    branches = [n for n in ast.walk(tree) if isinstance(n, ast.If)]
    blocks = [n.orelse for n in branches if any(x in held for x in n.orelse)]
    assert len(blocks) == 1
    steps = [ast.unparse(step) for step in blocks[0]]
    audit = next(i for i, step in enumerate(steps) if "_sc_audit(" in step)
    kept = next(i for i, step in enumerate(steps) if "self._metabolic_store_cycle_thought(" in step)
    assert audit < kept < steps.index(settle)
    assert isinstance(blocks[0][audit], ast.Try)
    assert [ast.unparse(h.body[0]) for h in blocks[0][audit].handlers] == [forget]
    quiet = [ast.unparse(n.test) for n in branches if any(x in held for x in n.body)]
    assert quiet == ["result.strip() == _HEARTBEAT_OK"]
    source = ast.unparse(tree)
    assert source.index(forget) < source.index("self._maybe_run_lean_idle_heartbeat(")


def test_a_body_that_is_off_leaves_the_cycle_prompt_alone(cycle):
    cycle.body.alive = False
    cycle.run()
    assert cycle.chat.called and "CONTINUOUS" not in cycle.sent() and cycle.bi._CURSOR is None


def test_the_daemon_hands_the_summary_to_presence(cycle):
    cycle.daemon._presence = Mock()
    cycle.daemon._cycle_stage = "cycle_sleep"
    cycle.daemon._publish_presence()
    published = cycle.daemon._presence.publish.call_args.kwargs["continuous_body"]
    assert published["lived_ticks"] == 240
