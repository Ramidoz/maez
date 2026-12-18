# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Messages sent while Maez was unreachable are delivered once, not dropped.

2026-12-17 outage. The adapter started polling with
``drop_pending_updates=True``, so everything the owner sent while Maez was
powered down was thrown away at reconnect. Turning that off alone would
trade silence for repeats: Telegram re-delivers any update whose
acknowledgement never landed (a power cut or a dead link between fetch and
the next poll), and nothing remembered which updates had already been
handed to Maez.

These tests lock the pair: pending updates are kept, and a small persisted
watermark makes an update that was already handed over inert on re-delivery.

Every path here is a pytest ``tmp_path``. Nothing reads or writes ``memory/``.
"""

from __future__ import annotations

import ast
import asyncio
import json
import stat
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from skills.surface.platform_base import MessageEvent, SessionSource  # noqa: E402
from skills.surface.platform_config import Platform, PlatformConfig  # noqa: E402
from skills.surface.telegram_adapter import TelegramAdapter  # noqa: E402
from skills.surface.telegram_update_watermark import (  # noqa: E402
    STALE_AFTER_SECONDS,
    TelegramUpdateWatermark,
    live_watermark_path,
)

_ADAPTER_SRC = _REPO / "skills" / "surface" / "telegram_adapter.py"
_DAEMON_SRC = _REPO / "daemon" / "maez_daemon.py"


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


# ----------------------------------------------------------------- the store


def test_nothing_is_already_handled_before_the_first_update(tmp_path):
    mark = TelegramUpdateWatermark(tmp_path / "mark.json")
    assert mark.last_update_id is None
    assert mark.already_handled(1) is False
    assert not (tmp_path / "mark.json").exists(), "reading must not create the file"


def test_an_advanced_watermark_survives_a_restart(tmp_path):
    path = tmp_path / "mark.json"
    TelegramUpdateWatermark(path).advance(41)
    reborn = TelegramUpdateWatermark(path)
    assert reborn.last_update_id == 41
    assert reborn.already_handled(41) is True
    assert reborn.already_handled(40) is True
    assert reborn.already_handled(42) is False


def test_the_watermark_never_moves_backwards_while_fresh(tmp_path):
    path = tmp_path / "mark.json"
    mark = TelegramUpdateWatermark(path)
    mark.advance(9)
    mark.advance(5)
    assert mark.last_update_id == 9
    assert TelegramUpdateWatermark(path).last_update_id == 9


def test_the_file_is_replaced_atomically_and_is_owner_only(tmp_path):
    path = tmp_path / "mark.json"
    mark = TelegramUpdateWatermark(path)
    for update_id in (3, 4, 5):
        mark.advance(update_id)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mark.json"], "a temp file was left behind"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["last_processed_update_id"] == 5
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_corrupt_file_never_deafens_maez(tmp_path):
    path = tmp_path / "mark.json"
    path.write_text("{ not json", encoding="utf-8")
    mark = TelegramUpdateWatermark(path)
    assert mark.last_update_id is None
    assert mark.already_handled(7) is False, "an unreadable watermark must fail open: hear the message"
    mark.advance(7)
    assert TelegramUpdateWatermark(path).last_update_id == 7


@pytest.mark.parametrize("bad", [None, 0, -3, True, "12", 4.0, object()])
def test_only_positive_integers_are_update_ids(tmp_path, bad):
    path = tmp_path / "mark.json"
    mark = TelegramUpdateWatermark(path)
    mark.advance(10)
    assert mark.already_handled(bad) is False
    mark.advance(bad)
    assert mark.last_update_id == 10


def test_a_stale_watermark_stops_judging_so_an_id_reset_cannot_deafen_maez(tmp_path):
    """Telegram restarts update ids from a random number after a week without updates.

    It also forgets an undelivered update after 24 hours, so a re-delivery can only
    happen soon after the original. A watermark nobody has advanced for longer than
    the horizon therefore cannot be naming a duplicate, and must not drop anything.
    """
    clock, path = _Clock(), tmp_path / "mark.json"
    mark = TelegramUpdateWatermark(path, clock=clock)
    mark.advance(900_000)
    clock.advance(STALE_AFTER_SECONDS - 60)
    assert mark.already_handled(120) is True, "still fresh: a lower id is a re-delivery"
    clock.advance(120)
    assert mark.already_handled(120) is False, "stale: a lower id is a new numbering, not a repeat"
    mark.advance(120)
    assert mark.last_update_id == 120, "a stale watermark re-bases instead of pinning the old maximum"
    assert TelegramUpdateWatermark(path, clock=clock).already_handled(120) is True
    assert STALE_AFTER_SECONDS >= 24 * 3600, "must outlast Telegram's 24 h retention of undelivered updates"
    assert STALE_AFTER_SECONDS < 7 * 24 * 3600, "must expire before Telegram's one-week id reset"


def test_a_failed_write_is_not_raised_into_the_message_path(tmp_path):
    missing_parent = tmp_path / "not-a-dir.txt"
    missing_parent.write_text("x", encoding="utf-8")
    mark = TelegramUpdateWatermark(missing_parent / "mark.json")
    mark.advance(5)  # cannot be written: its parent is a regular file
    assert mark.already_handled(5) is True, "this process still remembers what it handed over"


def test_live_path_is_under_the_memory_dir_unless_the_environment_names_another(tmp_path, monkeypatch):
    monkeypatch.delenv("MAEZ_TELEGRAM_UPDATE_WATERMARK", raising=False)
    from core import paths

    assert live_watermark_path() == paths.memory_dir() / "telegram_update_watermark.json"
    monkeypatch.setenv("MAEZ_TELEGRAM_UPDATE_WATERMARK", str(tmp_path / "elsewhere.json"))
    assert live_watermark_path() == tmp_path / "elsewhere.json"


# ----------------------------------------------------------------- the adapter


def _adapter(tmp_path=None) -> TelegramAdapter:
    extra = {"update_watermark_path": str(tmp_path / "mark.json")} if tmp_path is not None else {}
    return TelegramAdapter(PlatformConfig(enabled=True, token="fake", extra=extra))


def _update(update_id):
    return SimpleNamespace(update_id=update_id)


def test_an_adapter_has_no_watermark_unless_one_is_configured():
    """The default must stay disk-free, so a unit test can never write live memory/."""
    adapter = _adapter()
    assert adapter._update_watermark is None

    async def handler(update, context):
        return None

    assert adapter._watermarked(handler) is handler


def test_the_builder_only_persists_a_watermark_when_given_a_path(tmp_path):
    from skills.surface.maez_adapter import build_telegram_adapter

    plain = build_telegram_adapter(token="fake", authorized_users=[42], daemon=SimpleNamespace())
    assert plain._update_watermark is None
    wired = build_telegram_adapter(
        token="fake", authorized_users=[42], daemon=SimpleNamespace(),
        update_watermark_path=tmp_path / "mark.json",
    )
    assert wired._update_watermark is not None
    assert wired._update_watermark.path == tmp_path / "mark.json"


def test_a_redelivered_update_is_not_handed_to_maez_twice(tmp_path):
    adapter, seen = _adapter(tmp_path), []

    async def handler(update, context):
        seen.append(update.update_id)

    guarded = adapter._watermarked(handler)
    asyncio.run(guarded(_update(10), None))
    asyncio.run(guarded(_update(10), None))  # Telegram re-delivers: its ack never landed
    asyncio.run(guarded(_update(11), None))
    assert seen == [10, 11]

    # After a power cut the next process must hold the same line.
    reborn, seen_again = _adapter(tmp_path), []

    async def handler_again(update, context):
        seen_again.append(update.update_id)

    guarded_again = reborn._watermarked(handler_again)
    asyncio.run(guarded_again(_update(11), None))
    asyncio.run(guarded_again(_update(12), None))
    assert seen_again == [12]


def test_an_update_whose_handler_crashed_is_not_marked_handled(tmp_path):
    adapter, calls = _adapter(tmp_path), []

    async def handler(update, context):
        calls.append(update.update_id)
        if len(calls) == 1:
            raise RuntimeError("crashed before the message reached Maez")

    guarded = adapter._watermarked(handler)
    with pytest.raises(RuntimeError):
        asyncio.run(guarded(_update(20), None))
    assert adapter._update_watermark.last_update_id is None
    asyncio.run(guarded(_update(20), None))  # the re-delivery must get through
    assert calls == [20, 20]
    assert adapter._update_watermark.last_update_id == 20


def test_an_update_without_a_usable_id_is_always_delivered(tmp_path):
    adapter, seen = _adapter(tmp_path), []

    async def handler(update, context):
        seen.append(update)

    guarded = adapter._watermarked(handler)
    asyncio.run(guarded(_update(None), None))
    asyncio.run(guarded(_update(None), None))
    assert len(seen) == 2
    assert adapter._update_watermark.last_update_id is None


# ----------------------------------------------------------------- how connect() is wired


# ── an update is settled when Maez has it, not when the adapter has queued it ──────


def test_a_failed_update_is_not_silenced_by_a_later_one_that_succeeded(tmp_path):
    """Update 20 fails, 21 succeeds. One integer would now call 20 a repeat."""
    path = tmp_path / "mark.json"
    mark = TelegramUpdateWatermark(path)
    mark.hold(20)
    mark.advance(21)
    assert not mark.already_handled(20)
    assert mark.already_handled(21)
    reopened = TelegramUpdateWatermark(path)
    assert not reopened.already_handled(20), "the held id must survive a restart"
    assert reopened.unsettled_ids == [20]
    reopened.advance(20)
    assert reopened.already_handled(20)
    assert reopened.last_update_id == 21, "settling an older id never moves the watermark back"
    assert TelegramUpdateWatermark(path).unsettled_ids == []


def test_a_held_update_expires_with_telegrams_own_retention(tmp_path):
    clock = _Clock()
    mark = TelegramUpdateWatermark(tmp_path / "mark.json", clock=clock)
    mark.hold(20)
    mark.advance(21)
    clock.advance(STALE_AFTER_SECONDS - 60)
    mark.advance(22)   # the watermark itself stays fresh
    assert not mark.already_handled(20)
    clock.advance(120)   # 20 was held more than 48 h ago: Telegram cannot still be holding it
    mark.advance(23)
    assert mark.unsettled_ids == []
    assert mark.already_handled(20)


def test_a_fresh_hold_survives_the_rebase_of_a_stale_watermark(tmp_path):
    """Found in the second audit pass. After 49 idle hours update 20 fails and
    21 succeeds. Re-basing the stale watermark onto 21 used to wipe every hold,
    including the one for 20 made a moment earlier."""
    clock = _Clock()
    path = tmp_path / "mark.json"
    mark = TelegramUpdateWatermark(path, clock=clock)
    mark.hold(5)        # an old failure from before the silence
    mark.advance(10)
    clock.advance(49 * 3600)
    mark.hold(20)       # fails now
    mark.advance(21)    # succeeds now: the stale watermark re-bases
    assert not mark.already_handled(20), "the update that just failed was silenced"
    assert mark.unsettled_ids == [20], "only the hold older than Telegram's retention lapses"
    reopened = TelegramUpdateWatermark(path, clock=clock)
    assert not reopened.already_handled(20)
    reopened.advance(20)
    assert reopened.already_handled(20) and reopened.last_update_id == 21


def test_the_held_set_is_bounded(tmp_path):
    from skills.surface.telegram_update_watermark import MAX_UNSETTLED

    mark = TelegramUpdateWatermark(tmp_path / "mark.json")
    for update_id in range(1, MAX_UNSETTLED + 40):
        mark.hold(update_id)
    assert len(mark.unsettled_ids) == MAX_UNSETTLED
    assert mark.unsettled_ids[-1] == MAX_UNSETTLED + 39, "the newest are the ones Telegram can still re-deliver"


def test_a_file_written_before_holds_existed_still_loads(tmp_path):
    path = tmp_path / "mark.json"
    path.write_text(json.dumps({
        "schema": 1, "last_processed_update_id": 7,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }), encoding="utf-8")
    mark = TelegramUpdateWatermark(path)
    assert mark.already_handled(7) and mark.unsettled_ids == []


def test_update_20_fails_21_succeeds_and_redelivered_20_is_still_processed(tmp_path):
    adapter = _adapter(tmp_path)
    seen = []

    async def handler(update, context):
        seen.append(update.update_id)
        if update.update_id == 20 and seen.count(20) == 1:
            raise RuntimeError("handler crashed")

    guarded = adapter._watermarked(handler)

    async def run():
        with pytest.raises(RuntimeError):
            await guarded(_update(20), None)
        await guarded(_update(21), None)
        await guarded(_update(20), None)   # Telegram hands it over again
        await guarded(_update(20), None)   # and once more: now it is a repeat
        await guarded(_update(21), None)

    asyncio.run(run())
    assert seen == [20, 21, 20]


def _text_event(text="hello") -> MessageEvent:
    return MessageEvent(text=text, source=SessionSource(platform=Platform.TELEGRAM, chat_id="c", user_id="rohit"))


def _recording(adapter) -> list:
    handed = []

    async def handle_message(event):
        handed.append(event)

    adapter.handle_message = handle_message
    return handed


def test_a_buffered_text_is_settled_only_when_its_batch_reaches_maez(tmp_path):
    adapter = _adapter(tmp_path)
    adapter._text_batch_delay_seconds = 0.05
    handed = _recording(adapter)

    async def text_handler(update, context):
        adapter._enqueue_text_event(_text_event(f"part {update.update_id}"))

    guarded = adapter._watermarked(text_handler)

    async def run():
        await guarded(_update(20), None)
        await guarded(_update(21), None)   # merged into the same batch
        mark = adapter._update_watermark
        assert handed == [], "still inside the debounce window"
        assert not mark.already_handled(20) and not mark.already_handled(21)
        await asyncio.sleep(0.3)
        assert len(handed) == 1
        assert mark.already_handled(20) and mark.already_handled(21)
        assert mark.unsettled_ids == []

    asyncio.run(run())


def test_a_buffered_photo_cancelled_by_disconnect_is_not_marked_handled(tmp_path):
    """The photo sat in the debounce buffer when the link dropped. It never
    reached Maez, so when Telegram hands it over again it must be heard."""
    adapter = _adapter(tmp_path)
    adapter._media_batch_delay_seconds = 5.0
    handed = _recording(adapter)

    async def photo_handler(update, context):
        adapter._enqueue_photo_event("owner:photo-burst", _text_event("photo caption"))

    async def text_now(update, context):
        await adapter.handle_message(_text_event("immediate"))

    async def run():
        await adapter._watermarked(photo_handler)(_update(20), None)
        await adapter._watermarked(text_now)(_update(21), None)
        await adapter.disconnect()
        await asyncio.sleep(0)

    asyncio.run(run())
    assert [e.text for e in handed] == ["immediate"]

    after_reconnect = _adapter(tmp_path)
    heard = []

    async def photo_again(update, context):
        heard.append(update.update_id)

    async def redeliver():
        await after_reconnect._watermarked(photo_again)(_update(20), None)
        await after_reconnect._watermarked(photo_again)(_update(21), None)

    asyncio.run(redeliver())
    assert heard == [20], "the photo that never reached Maez was suppressed as a repeat"


def test_a_buffered_album_cancelled_before_its_flush_is_not_marked_handled(tmp_path):
    adapter = _adapter(tmp_path)
    handed = _recording(adapter)

    async def album_handler(update, context):
        await adapter._queue_media_group_event("album-1", _text_event("album item"))

    async def run():
        await adapter._watermarked(album_handler)(_update(30), None)
        await adapter._watermarked(album_handler)(_update(31), None)
        for task in list(adapter._media_group_tasks.values()):
            task.cancel()
        await asyncio.sleep(0)

    asyncio.run(run())
    assert handed == []
    mark = TelegramUpdateWatermark(tmp_path / "mark.json")
    assert not mark.already_handled(30) and not mark.already_handled(31)


def test_an_evicted_batch_is_not_settled_by_the_next_batch_under_the_same_key(tmp_path):
    """The stale-batch sweep throws a stuck batch away. Its update never
    reached Maez, and a later message in the same chat must not vouch for it."""
    adapter = _adapter(tmp_path)
    adapter._text_batch_delay_seconds = 0.05
    handed = _recording(adapter)

    async def text_handler(update, context):
        adapter._enqueue_text_event(_text_event(f"part {update.update_id}"))

    guarded = adapter._watermarked(text_handler)

    async def run():
        adapter._text_batch_delay_seconds = 30.0
        await guarded(_update(50), None)
        await adapter._evict_stale_batches(now=time.time() + adapter._batch_ttl_s + 1)
        adapter._text_batch_delay_seconds = 0.05
        await guarded(_update(51), None)
        await asyncio.sleep(0.3)

    asyncio.run(run())
    assert [e.text for e in handed] == ["part 51"]
    mark = adapter._update_watermark
    assert mark.already_handled(51)
    assert not mark.already_handled(50), "an update that was thrown away was marked as handed to Maez"


def test_a_text_batch_that_outlives_disconnect_still_settles_its_updates(tmp_path):
    """Disconnect does not cancel a pending text flush (existing behaviour), so
    that text does reach Maez and must not come back as a second copy."""
    adapter = _adapter(tmp_path)
    adapter._text_batch_delay_seconds = 0.05
    handed = _recording(adapter)

    async def text_handler(update, context):
        adapter._enqueue_text_event(_text_event("late text"))

    async def run():
        await adapter._watermarked(text_handler)(_update(60), None)
        await adapter.disconnect()
        await asyncio.sleep(0.3)

    asyncio.run(run())
    assert len(handed) == 1
    assert adapter._update_watermark.already_handled(60)


def test_a_batch_whose_hand_off_raised_is_not_marked_handled(tmp_path):
    adapter = _adapter(tmp_path)
    adapter._text_batch_delay_seconds = 0.01

    async def exploding(event):
        raise RuntimeError("pipeline refused")

    adapter.handle_message = exploding

    async def text_handler(update, context):
        adapter._enqueue_text_event(_text_event())

    async def run():
        await adapter._watermarked(text_handler)(_update(40), None)
        await asyncio.sleep(0.1)

    asyncio.run(run())
    assert not adapter._update_watermark.already_handled(40)


def _method(tree: ast.AST, cls: str, name: str) -> ast.AST:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name:
                    return item
    raise AssertionError(f"{cls}.{name} not found")


def _calls(node: ast.AST, attribute: str) -> list:
    return [c for c in ast.walk(node) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Attribute) and c.func.attr == attribute]


def test_connect_keeps_updates_that_arrived_while_maez_was_offline():
    connect = _method(ast.parse(_ADAPTER_SRC.read_text(encoding="utf-8")), "TelegramAdapter", "connect")
    starts = _calls(connect, "start_polling") + _calls(connect, "start_webhook")
    assert len(starts) == 2, "expected one polling start and one webhook start in connect()"
    for call in starts:
        keywords = {k.arg: k.value for k in call.keywords}
        value = keywords.get("drop_pending_updates")
        assert isinstance(value, ast.Constant) and value.value is False, (
            f"{call.func.attr} at line {call.lineno} discards messages sent while Maez was offline"
        )


def test_every_inbound_handler_goes_through_the_watermark():
    connect = _method(ast.parse(_ADAPTER_SRC.read_text(encoding="utf-8")), "TelegramAdapter", "connect")
    registrations = _calls(connect, "add_handler")
    assert len(registrations) >= 5
    for call in registrations:
        callback = call.args[0].args[-1]  # add_handler(Handler(<filters...>, callback))
        assert (
            isinstance(callback, ast.Call) and isinstance(callback.func, ast.Attribute)
            and callback.func.attr == "_watermarked"
        ), f"handler registered at line {call.lineno} bypasses the update watermark"


def test_the_daemon_gives_the_live_adapter_its_watermark_path():
    start = _method(ast.parse(_DAEMON_SRC.read_text(encoding="utf-8")), "MaezDaemon", "_start_surface_v2")
    builds = [c for c in ast.walk(start) if isinstance(c, ast.Call)
              and isinstance(c.func, ast.Name) and c.func.id == "build_telegram_adapter"]
    assert builds, "_start_surface_v2 no longer builds the adapter"
    for call in builds:
        assert "update_watermark_path" in {k.arg for k in call.keywords}


def test_no_test_default_points_at_live_memory():
    """A belt for the isolation rule: the adapter module itself names no memory/ path."""
    source = (_REPO / "skills" / "surface" / "telegram_update_watermark.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    literals = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert not [s for s in literals if s.startswith(("memory/", "/home/"))]
