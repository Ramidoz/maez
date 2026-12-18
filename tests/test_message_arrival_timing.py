# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""When a message reaches Maez long after it was sent, Maez is told both times.

2026-12-17 outage. With pending updates now kept, a text the owner sent at
14:02 can reach Maez at 19:40. Telegram already stamps every message with the
time it was sent (``Message.date``) and the adapter already copied that onto
``MessageEvent.timestamp`` — but nothing read it, so Maez would answer a
five-hour-old message as if it had just been typed.

What is locked here is a FACT, not a behaviour: when it was sent, when it
arrived, how long it was in transit (ADR 0034 names: ``event_at`` and
``received_at``). The block says nothing about why, and nothing about what to
do. Whether and how Maez mentions the gap is Maez's.

No network, no live store: events are built by hand and the daemon is a fake.
"""

from __future__ import annotations

import asyncio
import sys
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

# A factual timing block may not carry any of these. Cheap, blunt, and enough to
# stop a later edit from turning a fact into an instruction.
_STEERING = ("should", "must", "please", "apolog", "sorry", "acknowledg", "mention",
             "respond", "reply", "tell ", "remember to", "you may", "consider", "be sure")


# ----------------------------------------------------------------- the fact


def test_a_message_delivered_promptly_carries_no_arrival_fact():
    assert rp.message_arrival_fact(SENT, SENT + timedelta(seconds=3)) is None
    just_under = SENT + timedelta(seconds=rp.MESSAGE_DELAY_THRESHOLD_SECONDS - 1)
    assert rp.message_arrival_fact(SENT, just_under) is None


def test_a_delayed_message_yields_sent_time_received_time_and_the_gap():
    fact = rp.message_arrival_fact(SENT, ARRIVED)
    assert fact == {
        "event_at": "2026-12-17T20:02:00+00:00",
        "received_at": "2026-12-18T01:40:00+00:00",
        "delay_seconds": 5 * 3600 + 38 * 60,
        "latest_event_at": None,
    }


@pytest.mark.parametrize("sent, received", [
    (None, ARRIVED),
    (SENT, None),
    (SENT.replace(tzinfo=None), ARRIVED),                  # a naive time cannot be compared honestly
    (SENT, ARRIVED.replace(tzinfo=None)),
    (ARRIVED, SENT),                                       # "received before sent" is clock skew, not a delay
    ("2026-12-17T20:02:00+00:00", ARRIVED),                # not a datetime: unknown stays unknown
])
def test_unknown_or_impossible_timing_yields_nothing_rather_than_a_guess(sent, received):
    assert rp.message_arrival_fact(sent, received) is None


def test_several_texts_delivered_together_keep_both_ends_of_their_span():
    last = SENT + timedelta(hours=3)
    fact = rp.message_arrival_fact(SENT, ARRIVED, latest_event_at=last)
    assert fact["latest_event_at"] == "2026-12-17T23:02:00+00:00"
    same_moment = rp.message_arrival_fact(SENT, ARRIVED, latest_event_at=SENT + timedelta(seconds=2))
    assert same_moment["latest_event_at"] is None, "a split long message is one message, not a span"


# ----------------------------------------------------------------- how it is shown


def _local(moment: datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def test_the_block_states_the_two_times_and_the_gap_and_nothing_else():
    text = rp.describe_message_arrival(rp.message_arrival_fact(SENT, ARRIVED))
    lines = text.splitlines()
    assert lines[0] == "MESSAGE ARRIVAL (transport timing; not a claim about why)"
    assert len(lines) == 4
    assert _local(SENT) in lines[1] and "sent" in lines[1]
    assert _local(ARRIVED) in lines[2] and "reached" in lines[2]
    assert "5h 38m" in lines[3]
    lowered = text.lower()
    assert not [word for word in _STEERING if word in lowered], "the block must stay a fact, never a nudge"
    assert "?" not in text and "!" not in text


def test_a_span_of_texts_is_shown_as_a_span():
    fact = rp.message_arrival_fact(SENT, ARRIVED, latest_event_at=SENT + timedelta(hours=3))
    text = rp.describe_message_arrival(fact)
    assert _local(SENT) in text and _local(SENT + timedelta(hours=3)) in text
    assert "between" in text
    assert not [word for word in _STEERING if word in text.lower()]


def test_no_fact_renders_as_nothing():
    assert rp.describe_message_arrival(None) == ""
    assert rp.describe_message_arrival({}) == ""


def test_the_turn_packet_carries_the_arrival_fact_and_its_receipt():
    fact = rp.message_arrival_fact(SENT, ARRIVED)
    plain_text, plain_receipt = rp.temporal_packet(None)
    text, receipt = rp.temporal_packet(None, message_arrival=fact)
    assert "MESSAGE ARRIVAL" not in plain_text
    assert "message_arrival" not in plain_receipt
    assert text.startswith("TEMPORAL PROPRIOCEPTION")
    assert rp.describe_message_arrival(fact) in text
    assert receipt["message_arrival"] == fact
    import hashlib

    assert receipt["sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()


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


def test_a_delayed_message_hands_its_timing_to_the_turn_and_a_prompt_one_adds_nothing():
    daemon = _RecordingDaemon()
    handler = MaezMessageHandler(daemon)
    asyncio.run(handler(_event(SENT, ARRIVED)))
    asyncio.run(handler(_event(SENT, SENT + timedelta(seconds=2))))
    assert len(daemon.calls) == 2
    assert daemon.calls[0]["message_arrival"] == rp.message_arrival_fact(SENT, ARRIVED)
    assert "message_arrival" not in daemon.calls[1], "an ordinary turn must reach the daemon exactly as before"


def test_the_inbound_core_descriptor_carries_the_same_fact_only_when_delayed():
    handler = MaezMessageHandler(SimpleNamespace(memory=None, actions=None, telegram=None))

    async def build(event):
        return handler._build_inbound_descriptor(event)

    delayed = asyncio.run(build(_event(SENT, ARRIVED)))
    prompt = asyncio.run(build(_event(SENT, SENT + timedelta(seconds=2))))
    assert delayed["message_arrival"] == rp.message_arrival_fact(SENT, ARRIVED)
    assert "message_arrival" not in prompt


def test_both_packet_builders_pass_the_fact_into_the_one_turn_packet():
    """The daemon and the inbound core each build the turn packet on their own path."""
    import ast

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
