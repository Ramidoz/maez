# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The last Telegram update handed to Maez, remembered across restarts.

Why it exists. Telegram keeps an update until a later poll acknowledges it.
If the acknowledgement never lands (power cut, dead link) Telegram delivers
the same update again on reconnect. Since 2026-12-17 the adapter no longer
discards pending updates at startup, so without this record a re-delivered
message would be answered, and acted on, a second time.

What it promises. An update whose id is at or below the watermark was already
handed to Maez's pipeline and is ignored. The watermark is advanced only after
that hand-off returned, so an update whose handler crashed first is delivered
again rather than skipped.

One integer cannot say that by itself. If update 20 fails and 21 succeeds, the
watermark is 21 and 20 would look like a repeat. The same happens when 20 is
sitting in the adapter's debounce buffer (not yet with Maez) while 21 goes
straight through. So an update that was received but has not reached Maez is
HELD: listed by id beside the watermark, and never called a repeat while it
is listed. Reaching Maez settles it. A hold lapses after
``STALE_AFTER_SECONDS``, by which time Telegram has forgotten the update, and
the list is capped at ``MAX_UNSETTLED`` ids.

What it does not promise. python-telegram-bot acknowledges an update on its
next poll, milliseconds after fetching it, not when Maez finishes the turn.
A crash in the middle of a turn therefore loses that message at Telegram's
end whatever is written here. Closing that would take a durable inbox; this
file is only a watermark.

Two rules keep the watermark from ever deafening Maez:

* Unreadable, corrupt or unwritable state fails OPEN: the message is heard.
* Telegram restarts update ids from a random number after a week without
  updates, and forgets an undelivered update after 24 hours. So a watermark
  that has not moved for ``STALE_AFTER_SECONDS`` cannot be naming a duplicate;
  it stops judging, and the next update re-bases it.
  (https://core.telegram.org/bots/api#update, #getupdates)
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

ENV_PATH = "MAEZ_TELEGRAM_UPDATE_WATERMARK"
FILE_NAME = "telegram_update_watermark.json"
SCHEMA = 2
# Twice Telegram's 24 h retention of undelivered updates, well under its one-week id reset.
STALE_AFTER_SECONDS = 48 * 3600
# Held ids are kept only until Telegram would have dropped them, so this is a
# backstop against a flood, not a working limit.
MAX_UNSETTLED = 256


def live_watermark_path() -> Path:
    """Where the running daemon keeps its watermark. Resolved when called, never at import.

    Only the daemon's own start-up calls this. An adapter built without a path
    keeps no watermark at all, which is what every unit test gets.
    """
    override = os.environ.get(ENV_PATH, "").strip()
    if override:
        return Path(override)
    from core import paths

    return paths.memory_dir() / FILE_NAME


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _is_update_id(value) -> bool:
    return type(value) is int and value > 0


class TelegramUpdateWatermark:
    """A high-water id, the ids held below it, and when each was written; replaced atomically."""

    def __init__(self, path, *, clock: Callable[[], datetime] = _utc_now) -> None:
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.Lock()
        self._last: Optional[int] = None
        self._recorded_at: Optional[datetime] = None
        self._unsettled: dict[int, datetime] = {}
        self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            last = saved["last_processed_update_id"]
            if last is None and saved["recorded_at"] is None:
                recorded = None   # only holds so far: nothing has reached Maez yet
            else:
                recorded = datetime.fromisoformat(saved["recorded_at"])
                if not _is_update_id(last) or recorded.tzinfo is None:
                    raise ValueError("unexpected watermark contents")
            unsettled = {}
            for key, held_at in dict(saved.get("unsettled") or {}).items():
                held = datetime.fromisoformat(held_at)
                if not _is_update_id(int(key)) or held.tzinfo is None:
                    raise ValueError("unexpected held update")
                unsettled[int(key)] = held
        except FileNotFoundError:
            return
        except Exception as exc:
            logger.warning(
                "telegram update watermark at %s is unreadable (%s); starting without one, "
                "so nothing is dropped", self.path, exc.__class__.__name__,
            )
            return
        self._last, self._recorded_at, self._unsettled = last, recorded, unsettled

    @property
    def last_update_id(self) -> Optional[int]:
        return self._last

    @property
    def unsettled_ids(self) -> list[int]:
        """Ids received but not yet handed to Maez, oldest id first."""
        with self._lock:
            self._drop_lapsed_holds()
            return sorted(self._unsettled)

    def _drop_lapsed_holds(self) -> None:
        now = self._clock()
        for update_id, held_at in list(self._unsettled.items()):
            if (now - held_at).total_seconds() >= STALE_AFTER_SECONDS:
                del self._unsettled[update_id]

    def _save(self) -> None:
        try:
            self._write()
        except Exception as exc:
            logger.warning(
                "telegram update watermark could not be saved to %s (%s: %s); "
                "it is held in memory until the next update", self.path, exc.__class__.__name__, exc,
            )

    def _fresh(self) -> bool:
        if self._last is None or self._recorded_at is None:
            return False
        # A clock that jumped backwards gives a negative age: treat that as fresh.
        return (self._clock() - self._recorded_at).total_seconds() < STALE_AFTER_SECONDS

    def already_handled(self, update_id) -> bool:
        """True only for an update this watermark can honestly call a repeat."""
        with self._lock:
            if not _is_update_id(update_id):
                return False
            self._drop_lapsed_holds()
            if update_id in self._unsettled:
                return False
            return self._fresh() and update_id <= self._last

    def hold(self, update_id) -> None:
        """Record that ``update_id`` was received but has NOT reached Maez. Never raises.

        Called when its handler raised, or when it went into a debounce buffer.
        Until ``advance`` settles it, it is not a repeat however far the
        watermark moves past it.
        """
        if not _is_update_id(update_id):
            return
        with self._lock:
            self._drop_lapsed_holds()
            if update_id in self._unsettled:
                return
            self._unsettled[update_id] = self._clock()
            if len(self._unsettled) > MAX_UNSETTLED:
                # Keep the newest: they are the ones Telegram can still re-deliver.
                for dropped in sorted(self._unsettled)[: len(self._unsettled) - MAX_UNSETTLED]:
                    del self._unsettled[dropped]
                logger.warning(
                    "telegram update watermark is holding more than %d unsettled updates; "
                    "the oldest were let go", MAX_UNSETTLED,
                )
            self._save()

    def advance(self, update_id) -> None:
        """Record that ``update_id`` has been handed to Maez. Never raises."""
        if not _is_update_id(update_id):
            return
        with self._lock:
            self._drop_lapsed_holds()
            was_held = self._unsettled.pop(update_id, None) is not None
            if self._fresh() and update_id <= self._last:
                if was_held:
                    self._save()
                return
            # Re-basing a stale watermark leaves the holds alone. Each hold has
            # its own clock: one from before the silence lapsed above, and one
            # made a moment ago (update 20 failed, 21 is succeeding now) must
            # survive this.
            self._last, self._recorded_at = update_id, self._clock()
            self._save()

    def _write(self) -> None:
        payload = json.dumps({
            "schema": SCHEMA,
            "last_processed_update_id": self._last,
            "recorded_at": self._recorded_at.isoformat() if self._recorded_at else None,
            "unsettled": {str(k): v.isoformat() for k, v in sorted(self._unsettled.items())},
        })
        directory = self.path.parent
        handle, temp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as temp:  # mkstemp creates it 0600
                temp.write(payload)
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp_name, self.path)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
        try:  # make the rename itself survive a power cut
            directory_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass


__all__ = [
    "ENV_PATH", "FILE_NAME", "MAX_UNSETTLED", "STALE_AFTER_SECONDS",
    "TelegramUpdateWatermark", "live_watermark_path",
]
