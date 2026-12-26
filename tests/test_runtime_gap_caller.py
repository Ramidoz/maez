"""TEST_ONLY. Synthetic lifecycle files and real inbound dispatch, no live surface."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from unittest.mock import patch

import pytest

from core.body import runtime_presence as rp


# 00:10 in Chicago. The previous message and shutdown precede local midnight.
NOW = datetime(2026, 9, 3, 5, 10, tzinfo=timezone.utc)
ANCHOR = NOW - timedelta(minutes=15)


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    state = tmp_path / "runtime_presence.json"
    monkeypatch.setenv(rp.FLAG, "1")
    monkeypatch.setattr(rp, "_state_path", lambda explicit=None: explicit or state)

    def start(when):
        current = rp.begin_instance(now=when, state_path=state)
        monkeypatch.setattr(rp, "_CURRENT", current)
        return current

    start(NOW - timedelta(days=20))
    return start


def dispatched(*times):
    from tests import test_inbound_core_equivalence as harness

    rows = [{"content": "Owner: test\nMaez: test", "metadata": {"timestamp": ts}} for ts in times]
    with patch.object(harness.FakeDaemon, "handle_message", return_value="fixture") as reply:
        _, trace = harness.InboundCoreEquivalenceTests()._drive(
            flag_on=True, event=harness.FakeEvent(text="fixture"), exchanges=rows
        )
    assert any(t[0] == "run_brain_loop" for t in trace)
    kw = reply.call_args.kwargs
    text, receipt = kw["temporal_packet"], kw["temporal_receipt"]
    assert receipt["sha256"] == sha256(text.encode()).hexdigest()
    return text, receipt["runtime_continuity"]


def test_same_minute_different_days_inbound(runtime, monkeypatch):
    from core.memory import perception

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr(perception, "datetime", Clock)
    packets = [dispatched((ANCHOR - timedelta(days=d)).isoformat()) for d in (0, 1, 9)]
    assert len({gap["since"] for _, gap in packets}) == 3
    assert len({text for text, _ in packets}) == 3


def test_inbound_compares_instants_across_midnight(runtime):
    rp.mark_clean_shutdown(now=NOW - timedelta(minutes=12))
    runtime(NOW)
    latest = (NOW + timedelta(minutes=1)).astimezone(timezone(timedelta(hours=-6))).isoformat()
    text, gap = dispatched(latest, ANCHOR.isoformat())
    assert datetime.fromisoformat(gap["since"]) == NOW + timedelta(minutes=1)
    assert gap["continuity_breaks"] == 0
    assert gap["coverage"] == "exact"
    assert "RUNTIME CONTINUITY" in text


@pytest.mark.parametrize("case", ["clean", "heartbeat", "rollback", "missing_state", "unreadable",
                                  "missing_start", "torn", "missing_middle", "ahead"])
def test_cross_midnight_restart(runtime, case):
    stop = NOW - timedelta(minutes=12)
    if case == "heartbeat":
        rp.heartbeat(now=stop)
    else:
        rp.mark_clean_shutdown(now=stop)
    history = rp._history_path()
    if case == "missing_state":
        rp._state_path().unlink()
    if case == "unreadable":
        runtime(stop + timedelta(minutes=1))
        rp._state_path().write_text("{")
    if case == "torn":
        with history.open("a") as f:
            f.write('{"event":"instance_start"')
    if case in {"missing_middle", "ahead"}:
        runtime(NOW + timedelta(hours=8) if case == "ahead" else stop + timedelta(minutes=1))
        rp.heartbeat(now=stop + timedelta(minutes=2))
    if case == "missing_start":
        with patch.object(rp, "_append_boundary"):
            runtime(NOW)
    else:
        runtime(stop - timedelta(hours=1) if case == "rollback" else NOW)
    if case == "missing_middle":
        rows = history.read_text().splitlines(keepends=True)
        history.write_text("".join(rows[:2] + rows[3:]))
    before = history.read_bytes()
    text, receipt = rp.temporal_packet(ANCHOR.isoformat())
    assert rp.current_block(ANCHOR.isoformat()) in text
    assert history.read_bytes() == before
    gap = receipt["runtime_continuity"]
    if case in {"clean", "heartbeat"}:
        assert gap["coverage"] == ("exact" if case == "clean" else "bounded")
        assert gap["possible_offline_upper_bound"] == 720
        assert gap["known_offline_lower_bound"] == (720 if case == "clean" else 0)
        assert "continuous presence across that interval: no" in text
    else:
        assert gap["coverage"] in {"unknown", "incomplete"}
        assert gap["possible_offline_upper_bound"] is None
        assert "offline total: unknown" in text
        assert "yes, no recorded break" not in text
        assert "completed offline interval: ~0s" not in text
        if case == "unreadable":
            assert "most recent absence: unknown" in text


def test_reply_without_planner_uses_same_anchor(runtime, monkeypatch, tmp_path):
    from types import SimpleNamespace as NS
    from unittest.mock import Mock

    monkeypatch.setenv("MAEZ_HOME", str(tmp_path))
    monkeypatch.setenv("MAEZ_LEDGER_DB_PATH", str(tmp_path / "ledger.db"))
    from daemon import maez_daemon as daemon

    host = object.__new__(daemon.MaezDaemon)
    host.system_prompt = "TEST_ONLY"
    host.memory = Mock()
    host.memory.recall_for_telegram.return_value = {"core": [], "daily": [], "raw": []}
    host.memory.format_for_prompt_with_receipt.return_value = ("", None)
    host._last_screen_obs = host._last_calendar_snap = None
    host._get_public_context = lambda: ""
    monkeypatch.setattr(daemon, "guard_owner_text", lambda *a, **kw: NS(matched=False))
    monkeypatch.setattr(daemon, "perception_snapshot", lambda: object())
    monkeypatch.setattr(daemon, "format_snapshot", lambda *_: "TEST_ONLY")
    monkeypatch.setattr("core.ledger.writer.try_write_turn", lambda *a, **kw: None)
    monkeypatch.setattr("core.cognition.envelope_builder.build_envelope", lambda **kw: None)
    monkeypatch.setattr("core.cognition.envelope_builder.render_envelope_for_prompt", lambda *_: "")

    class AtPacket(BaseException):
        pass

    late = NOW.astimezone(timezone(timedelta(hours=-6))).isoformat()
    rows = [{"content": "fixture", "metadata": {"timestamp": t}} for t in (ANCHOR.isoformat(), late)]
    with patch.object(rp, "temporal_packet", side_effect=AtPacket) as build, pytest.raises(AtPacket):
        host.handle_message("fixture", source="web", chat_history=rows, signals_present=[])
    assert datetime.fromisoformat(build.call_args.args[0]) == NOW


def test_anchor_inside_clean_gap_only_counts_overlap(runtime):
    rp.mark_clean_shutdown(now=NOW - timedelta(hours=2))
    runtime(NOW)
    text, gap = dispatched(ANCHOR.isoformat())
    assert gap["known_offline_lower_bound"] == gap["possible_offline_upper_bound"] == 900
    assert "longest absence: ~15m" in text
    assert "completed offline interval: ~2h" in text


def test_rollback_after_heartbeat_is_not_zero(runtime):
    rp.heartbeat(now=NOW)
    current = runtime(ANCHOR)
    assert current.offline_seconds_upper_bound is None
    assert "at most ~0s" not in rp.current_block(ANCHOR.isoformat())


def test_history_before_anchor_does_not_poison_later_coverage(runtime):
    rp.mark_clean_shutdown(now=NOW - timedelta(hours=3))
    rp._state_path().write_text("{")
    runtime(NOW - timedelta(hours=2))
    text, gap = dispatched(ANCHOR.isoformat())
    assert gap["coverage"] == "exact" and gap["continuity_breaks"] == 0
    assert "yes, no recorded break" in text


def test_partial_correction_and_unmeasured_tail_never_prove_presence(runtime):
    with rp._history_path().open("a") as f:
        f.write('{"event":"lifecycle_boundary_invalidated"}\n')
    text, gap = dispatched(ANCHOR.isoformat())
    assert gap["coverage"] == "unknown"
    assert "yes, no recorded break" not in text
    assert "offline total: unknown" in text


def test_disabled_has_no_runtime_history(runtime, monkeypatch):
    monkeypatch.delenv(rp.FLAG)
    text, gap = dispatched(ANCHOR.isoformat())
    assert not gap and "RUNTIME CONTINUITY" not in text


def test_clock_reversed_across_clean_stop_does_not_publish_zero(runtime):
    rp.mark_clean_shutdown(now=NOW)
    current = runtime(ANCHOR)
    assert current.offline_seconds_exact is None
    assert "completed offline interval: ~0s" not in rp.describe(current)


def test_clock_after_read_and_later_recovery(runtime):
    rp.mark_clean_shutdown(now=NOW - timedelta(minutes=10))
    runtime(NOW + timedelta(hours=1))
    early = rp.summarize_since(ANCHOR, now=NOW)
    assert early.coverage == "unknown" and early.continuity_breaks == 0
    later = rp.summarize_since(ANCHOR, now=NOW + timedelta(hours=2))
    assert later.coverage == "exact" and later.known_offline_lower_bound == 4200


@pytest.mark.parametrize("damage", ['{"event":', "null", '{"event":"instance_start","started_at":"bad"}'])
def test_partial_history_after_restart(runtime, damage):
    rp.mark_clean_shutdown(now=NOW - timedelta(minutes=10))
    runtime(NOW)
    with rp._history_path().open("a") as f:
        f.write(damage + "\n")
    text, gap = dispatched(ANCHOR.isoformat())
    assert gap["coverage"] == "unknown"
    assert "offline total: unknown" in text
    assert "completed offline interval: ~10m" in text


def test_bound_never_rounded_up_at_lower_end_or_down_at_upper_end(runtime):
    rp.mark_clean_shutdown(now=NOW - timedelta(seconds=601))
    runtime(NOW)
    text, _ = dispatched(ANCHOR.isoformat())
    assert "at least 11m" not in text
    assert "at least 10m" in text


def test_heartbeat_before_anchor_gives_a_ceiling_in_the_interval(runtime):
    rp.heartbeat(now=NOW - timedelta(hours=2))
    runtime(NOW)
    text, gap = dispatched(ANCHOR.isoformat())
    assert gap["coverage"] == "bounded"
    assert gap["possible_offline_upper_bound"] == 900
    assert "most recent absence: at most ~15m" in text


@pytest.mark.parametrize("ending", ["stop", "missing"])
def test_focused_transport_after_gap(runtime, monkeypatch, ending):
    from core.routing import focused_cognition as fc
    from tests.test_body_delivery_join_04 import Wire

    wire = Wire(monkeypatch)
    from unittest.mock import Mock
    monkeypatch.setattr("urllib.request.urlopen", Mock(side_effect=OSError("TEST_ONLY offline")))
    monkeypatch.setenv("MAEZ_BODY_INTERVAL_COVERAGE", "1")
    monkeypatch.setenv("MAEZ_CONTEXT_LIMIT_TOKENS", "40960")
    rp.heartbeat(now=NOW - timedelta(minutes=8))
    runtime(NOW)
    temporal, gap = dispatched(ANCHOR.isoformat())
    assert gap["coverage"] == "bounded"
    block = "TEST_ONLY 472"
    wire.plan("fixture", ending=ending)
    result = fc.focused_synthesize(
        fc.WorkingSet([], "", "fixture", 0, 0), surface="web", model="fixture", chat_fn=wire.chat,
        temporal_packet=temporal, body_evidence=block, expected_felt_block=block,
    )
    system, user = wire.sent()
    assert system["content"].count(temporal) == 1
    assert ANCHOR.astimezone().strftime("%Y-%m-%d %H:%M") in system["content"]
    assert user["content"].endswith(block)
    assert result.delivered_felt_chars == (len(block) if ending == "stop" else 0)


@pytest.mark.parametrize("value", [None, False, 0, "false"])
def test_missing_or_contradictory_break_marker(runtime, value):
    import json

    rp.mark_clean_shutdown(now=NOW - timedelta(minutes=10))
    runtime(NOW)
    path = rp._history_path()
    rows = path.read_text().splitlines()
    last = json.loads(rows[-1])
    if value is None:
        del last["continuity_break"]
    else:
        last["continuity_break"] = value
    path.write_text("\n".join(rows[:-1] + [json.dumps(last)]) + "\n")
    text, gap = dispatched(ANCHOR.isoformat())
    assert gap["coverage"] == "unknown"
    assert "completed offline interval: ~10m" in text
    assert "yes, no recorded break" not in text


@pytest.mark.parametrize("seconds,ceiling", [(119.8, "2m"), (48.5 * 3600, "2d 1h")])
def test_never_round_down_a_ceiling(runtime, seconds, ceiling):
    rp.heartbeat(now=NOW - timedelta(seconds=seconds))
    runtime(NOW)
    text, gap = dispatched((NOW - timedelta(days=3)).isoformat())
    assert gap["possible_offline_upper_bound"] == seconds
    assert text.count(f"at most ~{ceiling}") == 4


def test_recovered_history_after_torn_line(runtime):
    rp.heartbeat(now=NOW - timedelta(hours=2))
    with rp._history_path().open("a") as f:
        f.write('{"event":"instance_start"\n')
    runtime(NOW - timedelta(hours=1))
    text, gap = dispatched(ANCHOR.isoformat())
    assert gap["coverage"] == "exact"
    assert "yes, no recorded break" in text
