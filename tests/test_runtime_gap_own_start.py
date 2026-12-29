"""TEST_ONLY. What this process measured about its own start survives damage elsewhere in the file."""

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from core.body import runtime_presence as rp

NOW = datetime(2026, 9, 3, 5, 10, tzinfo=timezone.utc)
SAID = NOW - timedelta(minutes=15)
STOP = NOW - timedelta(minutes=12)
PRESENCE = "continuous presence across that interval: "


@pytest.fixture
def start(tmp_path, monkeypatch):
    state = tmp_path / "runtime_presence.json"
    monkeypatch.setenv(rp.FLAG, "1")
    monkeypatch.setattr(rp, "_state_path", lambda explicit=None: explicit or state)

    def begin(when):
        current = rp.begin_instance(now=when, state_path=state)
        monkeypatch.setattr(rp, "_CURRENT", current)
        return current

    begin(NOW - timedelta(days=20))
    return begin


def read(since, now=NOW):
    """What a turn at `now` reads when the previous message was stored at `since`."""
    with patch.object(rp, "_now", lambda value=None: value or now):
        return rp.current_block(since.isoformat())


def test_unreadable_state_does_not_hide_the_restart(start):
    rp.heartbeat(now=STOP)
    rp._state_path().write_text("")
    start(NOW)
    assert PRESENCE + "no" in read(SAID)


@pytest.mark.parametrize("damage", ["stop_line", "stray_line", "bad_correction"])
def test_damage_elsewhere_keeps_the_absence_this_process_measured(start, damage):
    rp.mark_clean_shutdown(now=STOP)
    history = rp._history_path()
    if damage == "stop_line":
        rows = history.read_text().splitlines()
        history.write_text("\n".join([*rows[:-1], rows[-1][:20]]) + "\n")
    else:
        with history.open("a") as f:
            f.write("{\n" if damage == "stray_line" else '{"event":"lifecycle_boundary_invalidated"}\n')
    start(NOW)
    text = read(SAID)
    assert "most recent absence: ~12m" in text
    assert PRESENCE + "no" in text


def lose_own_start(start, how):
    """An unfinished last line swallows the next start: nothing ends it before the append."""
    rp.heartbeat(now=STOP)
    if how == "torn_line":
        with rp._history_path().open("a") as f:
            f.write('{"event":"instance_start"')
        return start(NOW)
    with patch.object(rp, "_append_boundary"):
        return start(NOW)


@pytest.mark.parametrize("how", ["torn_line", "failed_append"])
def test_first_turn_after_own_start_was_lost(start, how):
    lose_own_start(start, how)
    text = read(SAID)
    assert PRESENCE + "no" in text
    assert "offline total: unknown" in text


@pytest.mark.parametrize("how", ["torn_line", "failed_append"])
def test_a_lost_own_start_does_not_blind_the_rest_of_the_run(start, how):
    lose_own_start(start, how)
    text = read(NOW + timedelta(minutes=5), NOW + timedelta(hours=3))
    assert "coverage: exact" in text
    assert PRESENCE + "yes, no recorded break" in text


def test_a_foreign_start_is_not_a_restart_of_this_process(start):
    start(NOW - timedelta(hours=2))
    rp.begin_instance(now=NOW - timedelta(minutes=5), state_path=rp._state_path())
    text = read(SAID)
    assert PRESENCE + "unknown" in text
    assert "most recent absence: unknown" in text


def test_an_earlier_fast_clock_is_not_a_restart_since_the_message(start):
    rp.mark_clean_shutdown(now=NOW - timedelta(hours=3))
    start(NOW - timedelta(minutes=5))
    rp.mark_clean_shutdown(now=NOW - timedelta(minutes=70))
    start(NOW - timedelta(hours=1))
    text = read(SAID)
    assert PRESENCE + "unknown" in text
    assert "most recent absence: unknown" in text


def test_a_damaged_file_does_not_stretch_the_absence_past_the_message(start):
    rp.mark_clean_shutdown(now=NOW - timedelta(hours=2))
    with rp._history_path().open("a") as f:
        f.write("{\n")
    start(NOW - timedelta(minutes=10))
    assert "most recent absence: ~5m" in read(SAID)


def restart_then_foreign_start(start):
    rp.mark_clean_shutdown(now=STOP)
    start(NOW - timedelta(minutes=10))
    rp.begin_instance(now=NOW - timedelta(minutes=5), state_path=rp._state_path())


def test_a_later_foreign_start_does_not_hide_this_process_s_restart(start):
    restart_then_foreign_start(start)
    assert PRESENCE + "no" in read(SAID)


def test_a_foreign_start_does_not_lend_its_figure_to_this_process(start):
    restart_then_foreign_start(start)
    assert "most recent absence: unknown" in read(SAID)


# Three facts the caller patch already gets right, with no check of their own until now.


@pytest.fixture
def chicago(monkeypatch):
    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_the_repeated_hour_is_told_apart_by_its_offset(start, chicago):
    """Clocks go back on 2026-11-01. 06:30Z and 07:30Z both read 01:30."""
    later = datetime(2026, 11, 2, tzinfo=timezone.utc)
    texts = [read(datetime(2026, 11, 1, hour, 30, tzinfo=timezone.utc), later) for hour in (6, 7)]
    assert all("2026-11-01 01:30" in text for text in texts)
    assert texts[0] != texts[1]


def test_an_unverified_history_records_no_older_absence_in_the_receipt(start):
    rp.mark_clean_shutdown(now=STOP)
    start(STOP + timedelta(minutes=1))
    rp._state_path().write_text("")
    start(NOW)
    gap = rp.summarize_since(SAID, now=NOW)
    assert gap.coverage == "unknown"
    assert gap.longest_break_seconds is None and gap.most_recent_break_seconds is None


def test_without_a_previous_message_no_bound_is_recorded(start):
    assert rp.summarize_since(None).possible_offline_upper_bound is None


@pytest.mark.parametrize("anchor", [None, NOW - timedelta(minutes=9), NOW - timedelta(minutes=2)])
def test_recent_blackout_survives_clean_restart(start, anchor, monkeypatch):
    monkeypatch.setattr(rp, "_now", lambda value=None: value or NOW)
    reboot = NOW - timedelta(minutes=16)
    rp.heartbeat(now=reboot - timedelta(hours=2, minutes=10))
    start(reboot)
    rp.mark_clean_shutdown(now=NOW - timedelta(minutes=6, seconds=1))
    start(NOW - timedelta(minutes=6))
    block = rp.current_block(anchor)
    text, receipt = rp.temporal_packet(anchor)
    assert block in text and "completed offline interval: ~1s" in block
    assert "at most ~2h 10m (start unknown)" in block
    assert "reboot" not in block and "blackout" not in block
    assert receipt["runtime_continuity"]["continuity_breaks"] == int(anchor == NOW - timedelta(minutes=9))
    assert "2h 10m" not in read(NOW, NOW + timedelta(days=2))
    with rp._history_path().open("a") as file:
        file.write("{\n")
    assert "2h 10m" not in rp.current_block(anchor)
