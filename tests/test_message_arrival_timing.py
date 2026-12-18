# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Every inbound message tells Maez when it was sent and when it arrived.

2026-12-17 outage. With pending updates now kept, a text the owner sent at
14:02 can reach Maez at 19:40. Telegram already stamps every message with the
time it was sent (``Message.date``) and the adapter already copied that onto
``MessageEvent.timestamp`` — but nothing read it, so Maez would answer a
five-hour-old message as if it had just been typed.

What is locked here is a RAW FACT, shown on every message that carries a sent
time (ADR 0034 names: ``event_at`` and ``received_at``): one plain line, the
same line for a message one second old and one six hours old. The substrate
holds no cutoff for "late", no cutoff for "a span", computes no delay, and says
nothing about why or what to do. What a gap means is Maez's to read.

The first cut of this (afb9ae33) gated the fact behind a 120-second delay and a
60-second span threshold. Both were an opinion about what counts as late; both
are gone, and the tests below fail if either comes back.

No network, no live store: events are built by hand and the daemon is a fake.
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from core.body import runtime_presence as rp  # noqa: E402
from skills.surface import (  # noqa: E402
    MaezMessageHandler,
    MessageEvent,
    Platform,
    PlatformConfig,
    SessionSource,
)
from skills.surface.telegram_adapter import TelegramAdapter  # noqa: E402

SENT = datetime(2026, 12, 17, 20, 2, 0, tzinfo=timezone.utc)
ARRIVED = SENT + timedelta(hours=5, minutes=38)

# Every gap the old threshold treated differently, on both sides of it.
_GAPS = [timedelta(0), timedelta(seconds=2), timedelta(seconds=45), timedelta(seconds=119),
         timedelta(hours=6)]

# A raw fact line may not carry any of these. Cheap, blunt, and enough to stop a
# later edit from turning a fact into an instruction or a verdict.
_STEERING = ("should", "must", "please", "apolog", "sorry", "acknowledg", "mention",
             "respond", "reply", "tell ", "remember to", "you may", "consider", "be sure")
_VERDICT = ("late", "delay", "transit", "ago", "arrival", "offline", "backlog", "~")

_STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} [A-Za-z0-9+-]+")


def _local(moment: datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


@pytest.fixture
def chicago(monkeypatch):
    """Pin the host zone so one test can compare against a literal line."""
    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


# ----------------------------------------------------------------- the fact


@pytest.mark.parametrize("gap", _GAPS)
def test_every_message_with_a_sent_time_carries_the_fact_whatever_the_gap(gap):
    fact = rp.message_arrival_fact(SENT, SENT + gap)
    assert fact == {
        "event_at": "2026-12-17T20:02:00+00:00",
        "received_at": _iso(SENT + gap),
        "latest_event_at": None,
    }, "the fact is the two raw times and nothing derived from them"


def test_a_sent_time_after_the_received_time_is_kept_as_it_was_reported():
    """Two clocks disagree by a few seconds. Both readings are still what was read."""
    received = SENT - timedelta(seconds=3)
    assert rp.message_arrival_fact(SENT, received) == {
        "event_at": _iso(SENT), "received_at": _iso(received), "latest_event_at": None,
    }


@pytest.mark.parametrize("sent", [
    None,
    SENT.replace(tzinfo=None),                             # a naive time names no instant
    "2026-12-17T20:02:00+00:00",                           # not a datetime: unknown stays unknown
])
def test_without_a_real_sent_time_there_is_no_fact(sent):
    assert rp.message_arrival_fact(sent, ARRIVED) is None
    assert rp.message_arrival_fact(sent, None) is None


@pytest.mark.parametrize("received", [None, ARRIVED.replace(tzinfo=None), "2026-12-18T01:40:00+00:00"])
def test_an_unknown_received_time_stays_unknown_and_the_sent_time_is_still_kept(received):
    assert rp.message_arrival_fact(SENT, received) == {
        "event_at": _iso(SENT), "received_at": None, "latest_event_at": None,
    }


@pytest.mark.parametrize("apart", [timedelta(seconds=5), timedelta(hours=5)])
def test_texts_delivered_together_keep_both_ends_however_close_they_were_sent(apart):
    fact = rp.message_arrival_fact(SENT, ARRIVED, latest_event_at=SENT + apart)
    assert fact["event_at"] == _iso(SENT)
    assert fact["latest_event_at"] == _iso(SENT + apart)


def test_the_later_end_is_kept_even_when_it_reads_after_the_received_time():
    last = SENT + timedelta(seconds=5)
    fact = rp.message_arrival_fact(SENT, SENT + timedelta(seconds=4), latest_event_at=last)
    assert fact["latest_event_at"] == _iso(last)


@pytest.mark.parametrize("latest", [
    None, SENT, SENT - timedelta(seconds=1), (SENT + timedelta(hours=1)).replace(tzinfo=None),
    "2026-12-17T23:02:00+00:00",
])
def test_one_sent_time_is_one_message_not_a_range(latest):
    assert rp.message_arrival_fact(SENT, ARRIVED, latest_event_at=latest)["latest_event_at"] is None


def test_times_are_recorded_in_utc_whatever_zone_they_arrived_in():
    zone = timezone(timedelta(hours=-6))
    fact = rp.message_arrival_fact(SENT.astimezone(zone), ARRIVED.astimezone(zone),
                                   latest_event_at=(SENT + timedelta(minutes=1)).astimezone(zone))
    assert fact == {
        "event_at": "2026-12-17T20:02:00+00:00",
        "received_at": "2026-12-18T01:40:00+00:00",
        "latest_event_at": "2026-12-17T20:03:00+00:00",
    }


# ----------------------------------------------------------------- how it is shown


@pytest.mark.parametrize("gap", _GAPS)
def test_one_plain_line_in_the_same_shape_whatever_the_gap(gap):
    text = rp.describe_message_arrival(rp.message_arrival_fact(SENT, SENT + gap))
    assert text == f"message sent: {_local(SENT)} (received: {_local(SENT + gap)})"
    assert _STAMP.sub("<t>", text) == "message sent: <t> (received: <t>)"


def test_the_line_reads_exactly_as_written_down(chicago):
    sent = datetime(2026, 12, 18, 3, 4, 12, tzinfo=timezone.utc)
    one = rp.message_arrival_fact(sent, sent + timedelta(seconds=1))
    assert rp.describe_message_arrival(one) == (
        "message sent: 2026-12-17 21:04:12 CST (received: 2026-12-17 21:04:13 CST)")
    assert rp.describe_message_arrival(rp.message_arrival_fact(sent, None)) == (
        "message sent: 2026-12-17 21:04:12 CST")
    several = rp.message_arrival_fact(
        sent, sent + timedelta(minutes=14, seconds=54), latest_event_at=sent + timedelta(minutes=14, seconds=53))
    assert rp.describe_message_arrival(several) == (
        "messages sent: 2026-12-17 21:04:12 CST to 2026-12-17 21:19:05 CST "
        "(received: 2026-12-17 21:19:06 CST)")


@pytest.mark.parametrize("apart", [timedelta(seconds=5), timedelta(hours=5)])
def test_texts_delivered_together_show_their_range_however_close(apart):
    fact = rp.message_arrival_fact(SENT, ARRIVED, latest_event_at=SENT + apart)
    assert rp.describe_message_arrival(fact) == (
        f"messages sent: {_local(SENT)} to {_local(SENT + apart)} (received: {_local(ARRIVED)})")
    no_receipt_time = rp.message_arrival_fact(SENT, None, latest_event_at=SENT + apart)
    assert rp.describe_message_arrival(no_receipt_time) == (
        f"messages sent: {_local(SENT)} to {_local(SENT + apart)}")


def test_a_hand_built_fact_with_its_ends_reversed_never_shows_a_backwards_range():
    reversed_ends = {"event_at": _iso(SENT + timedelta(hours=5)), "latest_event_at": _iso(SENT),
                     "received_at": _iso(ARRIVED)}
    assert rp.describe_message_arrival(reversed_ends) == (
        f"message sent: {_local(SENT + timedelta(hours=5))} (received: {_local(ARRIVED)})")


def test_clock_skew_is_shown_as_the_two_raw_times_and_no_arithmetic():
    received = SENT - timedelta(seconds=3)
    text = rp.describe_message_arrival(rp.message_arrival_fact(SENT, received))
    assert text == f"message sent: {_local(SENT)} (received: {_local(received)})"


@pytest.mark.parametrize("fact", [
    rp.message_arrival_fact(SENT, SENT + timedelta(seconds=1)),
    rp.message_arrival_fact(SENT, ARRIVED),
    rp.message_arrival_fact(SENT, ARRIVED, latest_event_at=SENT + timedelta(hours=5)),
    rp.message_arrival_fact(SENT, SENT - timedelta(seconds=3)),
])
def test_the_line_is_a_fact_and_never_a_verdict_or_a_nudge(fact):
    text = rp.describe_message_arrival(fact)
    assert text and "\n" not in text, "one line, no heading"
    lowered = text.lower()
    assert text.startswith(("message sent: ", "messages sent: ")), "no banner-style heading"
    assert not [word for word in _STEERING if word in lowered], "never an instruction"
    assert not [word for word in _VERDICT if word in lowered], "never a judgement about the gap"
    assert "?" not in text and "!" not in text


@pytest.mark.parametrize("fact", [None, {}, {"event_at": None}, {"event_at": "not a time"},
                                  {"received_at": "2026-12-18T01:40:00+00:00"}])
def test_no_sent_time_renders_as_nothing(fact):
    assert rp.describe_message_arrival(fact) == ""


def test_the_substrate_holds_no_cutoff_for_late_or_for_a_span():
    """No threshold names, and not one number, in the two functions that carry the fact."""
    source = (_REPO / "core" / "body" / "runtime_presence.py").read_text(encoding="utf-8")
    for name in ("MESSAGE_DELAY_THRESHOLD_SECONDS", "_MESSAGE_SPAN_SECONDS"):
        assert name not in source, f"{name} is back in runtime_presence.py"
        assert not hasattr(rp, name)
    functions = {node.name: node for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.FunctionDef)}
    for name in ("message_arrival_fact", "describe_message_arrival"):
        numbers = [n.value for n in ast.walk(functions[name]) if isinstance(n, ast.Constant)
                   and isinstance(n.value, (int, float, complex)) and not isinstance(n.value, bool)]
        assert numbers == [], f"{name} holds a number {numbers}: a cutoff is an opinion"
        calls = {n.func.attr for n in ast.walk(functions[name])
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        assert "total_seconds" not in calls, f"{name} computes a duration; it only relays times"


@pytest.mark.parametrize("gap", [timedelta(seconds=2), timedelta(hours=6)])
def test_the_turn_packet_carries_the_line_and_its_receipt_for_any_message(gap):
    fact = rp.message_arrival_fact(SENT, SENT + gap)
    text, receipt = rp.temporal_packet(None, message_arrival=fact)
    assert text.startswith("TEMPORAL PROPRIOCEPTION")
    assert rp.describe_message_arrival(fact) in text.splitlines()
    assert receipt["message_arrival"] == fact
    assert receipt["sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_a_turn_with_no_message_times_gets_the_packet_it_always_got():
    for plain_text, plain_receipt in (rp.temporal_packet(None),
                                      rp.temporal_packet(None, message_arrival=None)):
        assert "message sent" not in plain_text and "messages sent" not in plain_text
        assert "message_arrival" not in plain_receipt


# ----------------------------------------------------------------- where the times come from


def _telegram_message(sent: datetime, text: str = "are you there"):
    from telegram.constants import ChatType

    return SimpleNamespace(
        chat=SimpleNamespace(id=7, type=ChatType.PRIVATE, title=None, full_name="Owner", is_forum=False),
        from_user=SimpleNamespace(id=42, full_name="Owner"),
        message_thread_id=None, reply_to_message=None, forum_topic_created=None,
        text=text, message_id=1001, date=sent,
    )


def _adapter() -> TelegramAdapter:
    return TelegramAdapter(PlatformConfig(enabled=True, token="fake"))


def test_the_adapter_stamps_when_the_message_reached_it_and_keeps_when_it_was_sent():
    from skills.surface.platform_base import MessageType

    before = datetime.now(timezone.utc)
    event = _adapter()._build_message_event(_telegram_message(SENT), MessageType.TEXT, update_id=5)
    after = datetime.now(timezone.utc)
    assert event.timestamp == SENT
    assert event.received_at.tzinfo is not None
    assert before <= event.received_at <= after
    assert event.latest_timestamp is None


def test_merging_backlog_texts_keeps_the_earliest_sent_time_and_records_the_latest():
    from skills.surface.platform_base import MessageType

    async def scenario():
        adapter = _adapter()
        first = adapter._build_message_event(_telegram_message(SENT, "one"), MessageType.TEXT, update_id=5)
        second = adapter._build_message_event(
            _telegram_message(SENT + timedelta(hours=3), "two"), MessageType.TEXT, update_id=6)
        adapter._enqueue_text_event(first)
        adapter._enqueue_text_event(second)
        held = next(iter(adapter._pending_text_batches.values()))
        for task in list(adapter._pending_text_batch_tasks.values()):
            task.cancel()
        await asyncio.gather(*adapter._pending_text_batch_tasks.values(), return_exceptions=True)
        return held

    held = asyncio.run(scenario())
    assert held.text == "one\ntwo"
    assert held.timestamp == SENT
    assert held.latest_timestamp == SENT + timedelta(hours=3)


# ----------------------------------------------------------------- it reaches the turn


class _RecordingDaemon:
    def __init__(self):
        self.calls: list = []

    def handle_message(self, text, source="unknown", **kwargs):
        self.calls.append(kwargs)
        return "ok"


def _event(sent, received, **extra) -> MessageEvent:
    return MessageEvent(
        text="anyone home?", source=SessionSource(platform=Platform.TELEGRAM, chat_id="c", user_id="rohit"),
        timestamp=sent, received_at=received, **extra,
    )


@pytest.mark.parametrize("gap", _GAPS)
def test_every_message_hands_its_two_times_to_the_turn(gap):
    daemon = _RecordingDaemon()
    asyncio.run(MaezMessageHandler(daemon)(_event(SENT, SENT + gap)))
    assert len(daemon.calls) == 1
    assert daemon.calls[0]["message_arrival"] == rp.message_arrival_fact(SENT, SENT + gap)


def test_a_message_with_no_real_sent_time_reaches_the_daemon_exactly_as_before():
    daemon = _RecordingDaemon()
    asyncio.run(MaezMessageHandler(daemon)(_event(SENT.replace(tzinfo=None), ARRIVED)))
    assert len(daemon.calls) == 1
    assert "message_arrival" not in daemon.calls[0]


@pytest.mark.parametrize("gap", _GAPS)
def test_the_inbound_core_descriptor_carries_the_same_fact_for_every_message(gap):
    handler = MaezMessageHandler(SimpleNamespace(memory=None, actions=None, telegram=None))

    async def build(event):
        return handler._build_inbound_descriptor(event)

    descriptor = asyncio.run(build(_event(SENT, SENT + gap)))
    assert descriptor["message_arrival"] == rp.message_arrival_fact(SENT, SENT + gap)
    naive = asyncio.run(build(_event(SENT.replace(tzinfo=None), ARRIVED)))
    assert "message_arrival" not in naive


def test_a_turn_that_never_reaches_the_planner_still_gets_its_message_times():
    """The inbound core builds the turn packet only on its planner branch.

    A photo turn, or any turn with no planner, skips that branch and used to
    hand ``handle_message`` an empty packet — which reads as "already built", so
    the turn got no temporal facts at all. It must hand over nothing instead,
    plus the raw times, so ``handle_message`` builds the one packet itself.

    Read from the source, not run: importing the daemon module to drive a real
    turn opens the live stores, which a test may never do.
    """
    tree = ast.parse((_REPO / "daemon" / "inbound_core.py").read_text(encoding="utf-8"))
    turn = next(n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "run_inbound_turn")
    dispatches = [c for c in ast.walk(turn) if isinstance(c, ast.Call)
                  and any(isinstance(a, ast.Attribute) and a.attr == "handle_message" for a in c.args)]
    assert len(dispatches) == 1, "the inbound core hands a turn to handle_message in exactly one place"
    keywords = dispatches[0].keywords
    packet = next(ast.unparse(k.value) for k in keywords if k.arg == "temporal_packet")
    assert packet == "_temporal_packet or None", (
        "an empty packet tells handle_message one was already built; it then builds none")
    spreads = [ast.unparse(k.value) for k in keywords if k.arg is None]
    assert "{'message_arrival': message_arrival} if message_arrival else {}" in spreads, (
        "the raw times never reach handle_message on the branch that built no packet")


def _photo_prompt(**extra) -> str:
    """The system prompt a photo turn would send, captured from a fake model call."""
    from core.routing.focused_cognition import synthesize_photo_turn

    seen: dict = {}

    def chat(*, model, messages, think, options):
        seen["system"] = messages[0]["content"]
        return SimpleNamespace(message=SimpleNamespace(content="A cat asleep on a sofa [E1]."))

    result = synthesize_photo_turn(analysis_text="A cat asleep on a sofa.", caption="look at this",
                                   surface="telegram_surface", chat_fn=chat, model="m", **extra)
    assert result.receipt_reason == "cited_ok"
    return seen["system"]


@pytest.mark.parametrize("gap", [timedelta(seconds=2), timedelta(hours=6)])
def test_a_photo_turn_s_prompt_carries_the_same_raw_line(gap):
    """A photo is answered from a bounded prompt of its own; the packet has to be handed in."""
    fact = rp.message_arrival_fact(SENT, SENT + gap)
    packet, _receipt = rp.temporal_packet(None, message_arrival=fact)
    prompt = _photo_prompt(temporal_packet=packet)
    assert prompt.startswith(packet), "the photo turn holds the same packet as a text turn, unedited"
    assert rp.describe_message_arrival(fact) in prompt.splitlines()
    assert "A cat asleep on a sofa." in prompt, "the photo evidence is still there"


def test_a_photo_turn_with_no_packet_is_prompted_exactly_as_before():
    assert _photo_prompt() == _photo_prompt(temporal_packet="")
    assert "TEMPORAL PROPRIOCEPTION" not in _photo_prompt()
    assert "message sent" not in _photo_prompt()


def test_the_daemon_hands_its_one_turn_packet_to_photo_synthesis():
    tree = ast.parse((_REPO / "daemon" / "maez_daemon.py").read_text(encoding="utf-8"))
    turn = next(n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "handle_message")
    calls = [c for c in ast.walk(turn) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Name) and c.func.id == "_synthesize_photo_turn"]
    assert calls, "handle_message no longer synthesizes photo turns here"
    for call in calls:
        handed = {k.arg: ast.unparse(k.value) for k in call.keywords}
        assert handed.get("temporal_packet") == "_temporal_packet", (
            f"daemon/maez_daemon.py:{call.lineno} answers a photo without the turn's temporal packet")


def test_both_packet_builders_pass_the_fact_into_the_one_turn_packet():
    """The daemon and the inbound core each build the turn packet on their own path."""
    for path, function in (("daemon/maez_daemon.py", "handle_message"), ("daemon/inbound_core.py", "run_inbound_turn")):
        tree = ast.parse((_REPO / path).read_text(encoding="utf-8"))
        node = next(n for n in ast.walk(tree)
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == function)
        assert "message_arrival" in {a.arg for a in node.args.kwonlyargs}, f"{function} cannot receive the fact"
        builds = [c for c in ast.walk(node) if isinstance(c, ast.Call)
                  and isinstance(c.func, ast.Name) and c.func.id == "_tp"]
        assert builds, f"{function} no longer builds a temporal packet"
        for call in builds:
            assert "message_arrival" in {k.arg for k in call.keywords}, (
                f"{path}:{call.lineno} builds the turn packet without the arrival fact")
