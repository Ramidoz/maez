"""Lane 04. Fictional, clock-controlled samples, no live stream or inference."""

from contextlib import ExitStack
import json
from types import SimpleNamespace

import numpy as np
import pytest

from tests import test_body_inquiry as original

FakeBody, MONO, NS = original.FakeBody, original.MONO, original.NS
isolated, bi, engine, bus = original.isolated, original.bi, original.engine, original.bus

COVERAGE = "MAEZ_BODY_INTERVAL_COVERAGE"


@pytest.fixture(autouse=True)
def coverage(monkeypatch, bi):
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=lambda: int((MONO + 500) * NS)))
    monkeypatch.setenv(COVERAGE, "1")


@pytest.mark.parametrize("operation", ["interval", "channel", "moved"])
def test_partial_tick_keeps_in_range_reading_and_dialogue_only(bi, operation, monkeypatch):
    body = FakeBody(4)
    for row in body.rows[2:]:
        row["published_mono_ns"] += 89 * NS
        row["wall_ts"] += 89
    body.rows[2].update(dt=90.0, action_u=[1, 0, 0], action_exposure=1.0)
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=lambda: body.now_ns))
    body.arrivals = [MONO + 32, MONO + 80, MONO + 93]
    out = bi.inquire(operation, window_s=60, channel=0, body=body)
    assert out["status"] == "ok"
    assert out["clipped"] is True
    assert out.get("interval", out)["start_seq"] == 2
    if operation == "interval":
        scope = out["interval"]
        assert scope["requested_s"] == scope["elapsed_s"] == 60
        assert scope["dt_sum_s"] == 91
        assert scope["coverage"]["observed_span_s"] == 1
        assert scope["own_activity_ticks"] == 0 and scope["activity_unknown_ticks"] == 1
        assert out["dialogue_arrivals"] == dict(
            count=1, covers_window=True, recent=[["2027-01-15T08:01:20Z", 2]]
        )
    if operation == "channel":
        assert out["trace"]["own_activity"] == [None, 0]
    exact = bi.inquire(operation, window_s=91, channel=0, body=body)
    assert exact["clipped"] is False
    if operation == "interval":
        assert exact["interval"]["own_activity_ticks"] == 1


def test_duration_pins_request_time_even_if_read_is_delayed(bi, monkeypatch):
    body = FakeBody(100)
    clock = SimpleNamespace(now=body.now_ns + 300 * NS)
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=lambda: clock.now))
    for op in ("interval", "moved", "channel"):
        stale = bi.inquire(op, body=body, window_s=60, channel=0)
        assert stale["status"] == "unavailable" and stale["age_s"] == 300
    past = bi.inquire(body=body, end_seq=90, window_s=60)
    assert past["interval"]["n_ticks"] == 60 and past["clipped"] is False
    clock.now = body.now_ns + 2 * NS
    with bi.asking(body=body):
        clock.now += 300 * NS
        out = bi.inquire(body=body, window_s=60)
    assert out["age_s"] == 2 and out["interval"]["n_ticks"] == 58
    assert out["clipped"] is True and not out["dialogue_arrivals"]["covers_window"]


def test_first_tick_cannot_certify_the_time_it_was_charged(bi, monkeypatch):
    body = FakeBody(1)
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=lambda: body.now_ns))
    body.rows[0]["dt"] = 60
    out = bi.inquire(body=body, window_s=60)
    assert out["clipped"] is True and out["interval"]["elapsed_s"] == "unknown"
    assert out["interval"]["coverage"]["observed_span_s"] == 0
    assert out["dialogue_arrivals"]["covers_window"] is False


@pytest.mark.parametrize("dt,offset", [(0.75, 0.1), (1.25, -0.1)])
def test_adjacent_retained_boundaries_do_not_lose_or_duplicate_arrivals(bi, dt, offset):
    body = FakeBody(4)
    body.rows[2]["dt"] = dt
    body.arrivals = [MONO + 1 + offset, MONO + 1, MONO + 2, MONO + 2.1]
    answers = [
        bi.inquire("interval", start_seq=i, end_seq=i, body=body)["dialogue_arrivals"]
        for i in (1, 2)
    ]
    assert [x["count"] for x in answers] == ([1, 2] if offset > 0 else [2, 1])
    assert all(x["covers_window"] for x in answers)
    for index, answer in enumerate(answers, 1):
        assert {x[1] for x in answer["recent"]} == {index}


def test_budget_loss_sanitization_and_late_settlement_keep_the_measured_cut(bi):
    body = FakeBody(4)
    first = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert not bi.mark_look_delivered([first], first.line, "")
    assert not bi.mark_look_delivered([first], first.line + "0")  # epoch 0 changed to 00
    assert bi._CURSOR is None
    body.live(3)
    assert bi.mark_look_delivered([first], first.line)
    delayed = bi.prepare_look(body=body, now_ns=body.now_ns + 300 * NS)
    assert "since_last_s=3 " in delayed.line
    assert "age_s=300 " in delayed.line
    body.live(1)
    newer = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert bi.mark_look_delivered([newer], newer.line)
    assert not bi.mark_look_delivered([delayed], delayed.line)
    assert bi.prepare_look(body=body) is None


@pytest.fixture
def life(tmp_path, monkeypatch, bi):
    """Actual journal, frozen learner, ring and readers with only the hardware replaced."""
    from core.plastic import placenta_live_body as live
    from core.plastic.placenta_lifelong_core import LifelongBodyCore

    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")
    monkeypatch.setenv(live.ENABLE_FLAG, "1")
    monkeypatch.setenv(live.UNTIL_FLAG, original.FUTURE)
    state = tmp_path / "fictional-body"
    clock = SimpleNamespace(mono=MONO, wall=original.WALL)
    monkeypatch.setattr(live, "_mono_ns", lambda: int(clock.mono * NS))
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=live._mono_ns))
    entries = [
        dict(
            index=i,
            key=f"sys/fixture/temp{i}",
            path=f"/sys/fixture/temp{i}",
            row="",
            column=0,
            group="/sys/fixture",
            anchor=f"/sys/fixture/temp{i}",
            hwmon_name="test",
        )
        for i in range(2)
    ]
    stream = SimpleNamespace(
        n=2,
        close=lambda: None,
        ledger_entries=lambda: entries,
        ledger_digest=lambda: live._digest_rows(entries, "key"),
    )
    with ExitStack() as resources:

        def start():
            ring = live.TrajectoryRing.create(capacity=8)
            resources.callback(ring.close)
            board = live.SnapshotBoard.create()
            resources.callback(board.close)
            body = live.ContinuousLife(
                state,
                LifelongBodyCore,
                stream,
                wall=lambda: clock.wall,
                segment_records=2,
                trajectory=ring,
                board=board,
            )
            resources.callback(body.close)
            monkeypatch.setattr(
                live,
                "_ORGAN",
                SimpleNamespace(
                    alive=lambda: True,
                    state_dir=state,
                    _trajectory=ring,
                    peek=board.read,
                ),
            )
            return body

        def sample(*values):
            clock.mono += 1
            clock.wall += 1
            stream.sample = lambda: (np.array(values or [np.nan, np.nan]), 1.0)
            assert running.tick()

        def restart():
            nonlocal running
            resources.close()
            clock.wall += 3600  # survives on disk, no extra monotonic samples
            running = start()

        running = start()
        yield SimpleNamespace(sample=sample, restart=restart, state=state, clock=clock)


def dispatch(engine, **window):
    from core.cognition.capability_discovery import dispatch_selected

    out = dispatch_selected(
        engine, "body_inquire", {"operation": "interval", **window}, mode="owner"
    )
    assert out.success, out.error
    assert len(out.output) <= 1500
    return json.loads(out.output)


def test_no_foreground_real_readout_across_sealed_segments_and_delivery(
    life, engine, bi, bus, monkeypatch
):
    from core.plastic.chat_felt_body import chat_felt_body
    from core.routing.focused_cognition import _measurement_chat
    from tests.test_body_delivery_join_04 import Wire

    # Only the background sampler runs. No foreground read, action or conversation.
    life.sample(2.0, 1.0)
    life.sample()
    life.sample(3.0, np.nan)
    life.sample(4.0, 2.0)
    life.sample()
    assert bi._CURSOR is None
    assert len(list(life.state.glob("seg_*.bin.zlib"))) == 2
    out = dispatch(engine, start_seq=1, end_seq=4)
    assert out["status"] == "ok" and out["as_of_seq"] == 4
    assert out["interval"]["n_ticks"] == 4
    assert out["dialogue_arrivals"] == dict(count=0, covers_window=True, recent=[])
    counts = out["interval"]["coverage"]
    assert counts == dict(
        ticks_with_readings=2,
        readings=3,
        possible_readings=8,
        first_observed_seq=2,
        last_observed_seq=3,
        observed_span_s=1,
        between_samples="unknown",
    )
    assert bus.say(MONO + 3.5)
    heard = dispatch(engine, start_seq=1, end_seq=4)
    assert heard["dialogue_arrivals"]["count"] == 1
    assert heard["interval"] == out["interval"]
    bus.it.note_arrival_lost(MONO + 3.75)
    assert dispatch(engine, start_seq=1, end_seq=4)["dialogue_arrivals"]["covers_window"] is False
    assert bi._CURSOR is None  # even an explicit inquiry does not settle the ambient line

    def render_frame():
        looks = []
        text, _ = chat_felt_body(SimpleNamespace(), {}, looks=looks)
        assert len(looks) == 1 and looks[0].line in text
        return text, looks

    transport = Wire(monkeypatch)

    def send(change):
        text, looks = render_frame()
        transport.plan()

        def capture(**call):
            frame = [dict(m) for m in call["messages"]]
            frame[0]["content"] = change(frame[0]["content"])
            return transport.chat(**dict(call, messages=frame))

        _, kept, end = _measurement_chat(
            capture,
            "fixture",
            system="fixture",
            owner_text="How was the night?",
            measurements=text,
            num_predict=1,
        )
        sent = transport.sent()[0]["content"]
        assert end == "stop" and (kept == len(text)) == (looks[0].line in sent)
        return bi.mark_look_delivered(looks, text[:kept], sent)

    text, _ = render_frame()
    assert "sampled_ticks=3/5 readings=5/10" in text
    assert not send(lambda s: s.split("CONTINUOUS BODY")[0])
    assert not send(lambda s: s.replace("5/10", "4/10"))
    assert not send(lambda s: s.replace("5/10", "<|5/10|>"))
    assert bi._CURSOR is None
    assert send(lambda s: s) and bi._CURSOR.seq == 4
    assert bi.prepare_look() is None
    monkeypatch.delenv(COVERAGE)
    assert "coverage" not in dispatch(engine)["interval"]
    life.sample(5.0, 2.0)
    assert "sampled_ticks=" not in bi.prepare_look().line


def test_no_readings_no_bus_and_no_activity_are_different_evidence(life, engine, bi):
    life.sample()
    life.sample()
    result = dispatch(engine)
    assert result["dialogue_arrivals"] == "unknown"
    data = result["interval"]
    assert data["own_activity_ticks"] == 0 and data["zero_exposure_ticks"] == 1
    assert data["activity_unknown_ticks"] == 1
    assert data["innovation_mean"] == "unknown"
    assert data["coverage"] == dict(
        ticks_with_readings=0,
        readings=0,
        possible_readings=4,
        first_observed_seq="unknown",
        last_observed_seq="unknown",
        observed_span_s="unknown",
        between_samples="unknown",
    )
    assert "sampled_ticks=0/2 readings=0/4" in bi.prepare_look().line


def test_restart_same_ledger_next_seq_never_charges_downtime_as_coverage(life, engine, bi, bus):
    life.sample(2, 1)
    first = bi.prepare_look()
    assert bi.mark_look_delivered([first], first.line)
    life.sample(3, 2)
    late = bi.prepare_look()
    life.restart()
    assert dispatch(engine)["status"] == "unavailable"
    assert not bi.mark_look_delivered([late], late.line)
    life.sample(4, 3)
    assert bus.say(MONO + 1.5)
    answer = dispatch(engine, start_seq=0)
    assert answer["available"] == [2, 2] and answer["clipped"] is True
    assert answer["interval"]["elapsed_s"] == "unknown"
    assert answer["interval"]["dt_sum_s"] == 3601
    assert answer["dialogue_arrivals"] == dict(count=0, covers_window=False, recent=[])
    assert "last_look_age_s" not in bi.presence_summary()
    new = bi.prepare_look()
    assert "since_last_s=unknown window_s=unknown" in new.line
    assert "sampled_ticks=1/1" in new.line
    assert bi.mark_look_delivered([new], new.line)
    life.sample(5, 4)
    assert "since_last_s=1 " in bi.prepare_look().line
    assert bi.inquire("life")["longest_gaps"]["rows"][0][2] == 3601


def test_query_freeze_cannot_join_a_reused_seq_from_another_cut(bi):
    body = FakeBody(4)
    with bi.asking(body=body):
        body.rows[-1]["published_mono_ns"] += NS
        assert bi.inquire(body=body)["status"] == "unavailable"
    with bi.asking(body=body):
        body.digest = "f" * 64
        assert bi.inquire(body=body)["status"] == "unavailable"


def test_reversed_mono_or_utc_never_dates_an_arrival_by_interpolating_across_it(bi):
    body = FakeBody(5)
    body.rows[3]["wall_ts"] -= 300
    body.arrivals = [MONO + 2.5]
    result = bi.inquire(body=body, start_seq=2, end_seq=3)
    assert result["dialogue_arrivals"]["recent"] == [["unknown", 3]]
    body.rows[3]["published_mono_ns"] -= 3 * NS
    assert bi.inquire(body=body, start_seq=2, end_seq=3)["status"] == "unavailable"
    assert bi.prepare_look(body=body) is None


def test_real_cycle_budget_and_settlement_after_ring_eviction(life, bi, engine, monkeypatch):
    from core.cognition.cycle_packet import CycleEvidenceCandidate
    from daemon import maez_daemon as md

    daemon = object.__new__(md.MaezDaemon)
    monkeypatch.setattr(md, "_cycle_focused_enabled", lambda: True)

    def settle(look, budget):
        candidates = [
            CycleEvidenceCandidate("signal_absence", "fixture absent"),
            CycleEvidenceCandidate(
                "fresh_evidence", look.line, provenance_source="own_program_measurement"
            ),
        ]
        frame = md._build_cycle_focused_prompt(
            legacy_prompt=look.line,
            candidates=candidates,
            budget_tokens=budget,
        )
        assert frame.working_set is not None
        # Stand in only for completion. Pass the real focused and retry frames.
        daemon._body_look_receipt = ([look], frame.prompt, look.line)
        daemon._settle_body_look()
        assert daemon._body_look_receipt is None
        return frame.prompt

    life.sample(0, 1)
    old = bi.prepare_look()
    assert old.line in settle(old, 3000) and bi._CURSOR is old
    for i in range(10):
        life.sample(i, i + 1)
    look = bi.prepare_look()
    assert "since_last_s=10 window_s=unknown" in look.line
    assert "sampled_ticks=8/8" in look.line and "observed_span_s=7 " in look.line
    out = dispatch(engine, start_seq=1, end_seq=10)
    assert out["clipped"] and out["available"] == [3, 10]
    assert out["interval"]["coverage"]["observed_span_s"] == 7
    assert look.line not in settle(look, 1) and bi._CURSOR is old
    assert bi.prepare_look().line == look.line
    assert look.line in settle(look, 3000) and bi._CURSOR is look
    assert bi.prepare_look() is None


def test_real_cold_read_unsupported_activity_is_unknown_and_history_stays_identical(
    life, engine, bi
):
    from hashlib import sha256

    def state():
        return {
            path.relative_to(life.state): sha256(path.read_bytes()).digest()
            for path in life.state.rglob("*")
            if path.is_file()
        }

    life.sample(1, 2)
    life.restart()
    life.sample()
    # Simulate a cold foreground process with no remembered delivery.
    assert bi._CURSOR is None
    before = state()
    data = dispatch(engine, window_s=60)["interval"]
    assert data["own_activity_ticks"] == data["zero_exposure_ticks"] == "unknown"
    assert data["activity_unknown_ticks"] == 1
    assert data["coverage"]["readings"] == 0
    assert bi.inquire("life")["status"] == "ok" and state() == before


def test_disabled_projection_preserves_legacy_fields_and_never_grants_access(life, bi, monkeypatch):
    life.sample(1, 2)
    life.sample(2, 3)
    monkeypatch.delenv(COVERAGE)
    old = bi.answer_text(window_s=1)
    assert "coverage" not in old and "age_s" not in old and "idle_ticks" in old
    line = bi.prepare_look().line
    assert original.LINE.fullmatch(line)
    monkeypatch.setenv(COVERAGE, "0")
    assert bi.prepare_look().line == line and bi.answer_text(window_s=1) == old
    monkeypatch.setenv(COVERAGE, "1")
    monkeypatch.delenv(original.FLAGS[0])
    assert bi.prepare_look() is None and bi.inquire()["reason"] == "continuous_body_off"


def test_observations_and_denominators_survive_the_planner_budget(bi, monkeypatch):
    body = FakeBody(360, channels=256)
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=lambda: body.now_ns))
    body.arrivals = [MONO + i for i in range(300, 360)]
    text = bi.answer_text(body=body, window_s=60)
    assert len(text) <= 1500
    out = json.loads(text)
    assert out["status"] == "ok" and out["interval"]["n_ticks"] == 60
    assert out["interval"]["coverage"]["possible_readings"] == 60 * 256
    assert out["dialogue_arrivals"]["count"] == 60


def test_reused_cursor_with_a_different_retained_publication_is_cold(bi):
    body = FakeBody(6)
    look = bi.prepare_look(body=body, now_ns=body.now_ns)
    assert bi.mark_look_delivered([look], look.line)
    body.rows[-1]["published_mono_ns"] -= NS // 4
    body.live(1)
    assert "since_last_s=unknown" in bi.prepare_look(body=body, now_ns=body.now_ns).line


def test_decimal_seconds_keep_the_open_edge_open(bi, monkeypatch):
    body = FakeBody(4)
    for row in body.rows:
        row.update(dt=0.1, published_mono_ns=int(MONO * NS) + row["seq"] * (NS // 10))
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=lambda: body.now_ns))
    out = bi.inquire(body=body, window_s="0.1")
    assert out["interval"]["n_ticks"] == 1 and out["clipped"] is False


def test_legacy_partial_tick_reports_only_charged_time_and_marks_it_short(bi, monkeypatch):
    monkeypatch.delenv(COVERAGE)
    body = FakeBody(4)
    body.rows[2]["dt"] = 90
    for row in body.rows[2:]:
        row["published_mono_ns"] += 89 * NS
        row["wall_ts"] += 89
    out = bi.inquire(body=body, window_s=60)
    assert out["clipped"] is True and out["interval"]["elapsed_s"] == 1
    assert out["dialogue_arrivals"]["covers_window"] is False


def test_no_observation_or_explicitly_unsupported_zero_is_never_a_measurement(bi):
    body = FakeBody(3)
    for row in body.rows:
        row.update(
            arrived=0,
            coupled_supported=False,
            uncoupled_supported=False,
            innovation=0,
            coupled_excess=0,
            uncoupled_excess=0,
        )
    out = bi.inquire(body=body)["interval"]
    assert out["coverage"]["readings"] == 0
    assert out["with_own_activity"] == out["without_own_activity"] == "unknown"
    assert out["innovation_mean"] == "unknown"
    body.rows[-1].update(arrived=2, uncoupled_supported=True)
    supported = bi.inquire(body=body)["interval"]
    assert supported["with_own_activity"] == "unknown"
    assert supported["without_own_activity"] == supported["innovation_mean"] == 0


def test_future_publication_cannot_certify_coverage_or_become_a_cursor(bi, monkeypatch):
    body = FakeBody(4)
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=lambda: int(MONO * NS)))
    for query in (dict(start_seq=1, end_seq=3), dict(end_seq=3, window_s=2), {}):
        packet = bi.inquire(body=body, **query)
        assert packet["status"] == "unavailable" and packet["reason"] == "incomparable_clock"
        assert "dialogue_arrivals" not in packet
    assert bi.prepare_look(body=body) is None
    body.peek = lambda **_: None
    assert bi.prepare_look(body=body) is None
