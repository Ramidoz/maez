# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
#
# ------------------------------------------------------------------
# VENDORED FILE — derived from Hermes Agent
#   https://github.com/NousResearch/hermes-agent
#   Upstream path: gateway/platforms/telegram.py
#   Upstream license: MIT
#
#   Copyright (c) 2024-2026 Nous Research
#   Licensed under the MIT License.
#
# Redistributed here under AGPLv3 within the Maez project.
# The upstream MIT copyright is preserved per MIT's redistribution
# requirements. Non-structural edits (import-path rewrites, branding
# cleanup) have been applied — see skills/surface/_LICENSE_ATTRIBUTION.md
# for the manifest of changes.
# ------------------------------------------------------------------

"""
Telegram platform adapter.

Uses python-telegram-bot library for:
- Receiving messages from users/groups
- Sending responses back
- Handling media and commands
"""

import asyncio
import hashlib
import json
import logging
import os
import tempfile
import time
import html as _html
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from contextvars import ContextVar
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)

# The inbound update whose handler is running, so a debounce buffer can say
# "this one is waiting with me, it has not reached Maez". None outside a
# watermarked handler (and always None when no watermark is configured).
_INBOUND_UPDATE: ContextVar[Optional[dict]] = ContextVar("maez_telegram_inbound_update", default=None)

PHOTO_VISION_PROMPT = (
    "Describe the owner-sent photo plainly and factually. Mention visible text "
    "when readable. Do not invent details that are not visible."
)


@dataclass(frozen=True)
class TelegramDraftPresenceConfig:
    enabled: bool = False
    timeout_ms: int = 750
    signature: str = ""


def _parse_positive_float_env(var_name: str, default: float) -> float:
    """Safe-fallback parser for positive-float env vars (slice 1.5 posture).

    Returns default when unset/empty. Logs WARNING and returns default
    when value is non-numeric or non-positive.
    """
    raw = os.environ.get(var_name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        logger.warning(
            "Invalid value for %s=%r; using default %s",
            var_name, raw, default,
        )
        return default
    if value <= 0:
        logger.warning(
            "Non-positive value for %s=%r; using default %s",
            var_name, raw, default,
        )
        return default
    return value


def _parse_positive_int_env(var_name: str, default: int) -> int:
    raw = os.environ.get(var_name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning(
            "Invalid value for %s=%r; using default %s",
            var_name, raw, default,
        )
        return default
    if value <= 0:
        logger.warning(
            "Non-positive value for %s=%r; using default %s",
            var_name, raw, default,
        )
        return default
    return value


try:
    from telegram import Update, Bot, Message, InlineKeyboardButton, InlineKeyboardMarkup
    try:
        from telegram import LinkPreviewOptions
    except ImportError:
        LinkPreviewOptions = None
    from telegram.ext import (
        Application,
        CommandHandler,
        CallbackQueryHandler,
        MessageHandler as TelegramMessageHandler,
        ContextTypes,
        filters,
    )
    from telegram.constants import ParseMode, ChatType
    from telegram.request import HTTPXRequest
    TELEGRAM_AVAILABLE = True
except ImportError:
    TELEGRAM_AVAILABLE = False
    Update = Any
    Bot = Any
    Message = Any
    InlineKeyboardButton = Any
    InlineKeyboardMarkup = Any
    LinkPreviewOptions = None
    Application = Any
    CommandHandler = Any
    CallbackQueryHandler = Any
    TelegramMessageHandler = Any
    HTTPXRequest = Any
    filters = None
    ParseMode = None
    ChatType = None

    # Mock ContextTypes so type annotations using ContextTypes.DEFAULT_TYPE
    # don't crash during class definition when the library isn't installed.
    class _MockContextTypes:
        DEFAULT_TYPE = Any
    ContextTypes = _MockContextTypes


from skills.surface.platform_config import Platform, PlatformConfig
from skills.surface.platform_base import (
    BasePlatformAdapter,
    MessageEvent,
    MessageType,
    revoke_single_message_proofs,
    ProcessingOutcome,
    Delivered,
    SendResult,
    cache_image_from_bytes,
    cache_audio_from_bytes,
    cache_video_from_bytes,
    cache_document_from_bytes,
    resolve_proxy_url,
    SUPPORTED_VIDEO_TYPES,
    SUPPORTED_DOCUMENT_TYPES,
    utf16_len,
    _prefix_within_utf16_limit,
)
from skills.surface.telegram_update_watermark import TelegramUpdateWatermark
from skills.surface.telegram_network import (
    TelegramFallbackTransport,
    discover_fallback_ips,
    parse_fallback_ip_env,
)
from core.egress.telegram_egress import (
    TelegramEgressEnvelope,
    TelegramEgressResult,
    TelegramInteractiveMarkup,
    call_telegram_method_async,
    owner_media_envelope,
    owner_multispan_envelope,
    owner_transport_control_envelope,
)
from core.egress.provenance import ProvenancedText

_TELEGRAM_REVIEWED_ORIGIN_METADATA_KEY = "maez_telegram_reviewed_origin_class"


def check_telegram_requirements() -> bool:
    """Check if Telegram dependencies are available."""
    return TELEGRAM_AVAILABLE


# Matches every character that MarkdownV2 requires to be backslash-escaped
# when it appears outside a code span or fenced code block.
_MDV2_ESCAPE_RE = re.compile(r'([_*\[\]()~`>#\+\-=|{}.!\\])')


def _escape_mdv2(text: str) -> str:
    """Escape Telegram MarkdownV2 special characters with a preceding backslash."""
    return _MDV2_ESCAPE_RE.sub(r'\\\1', text)


def _strip_mdv2(text: str) -> str:
    """Strip MarkdownV2 escape backslashes to produce clean plain text.

    Also removes MarkdownV2 formatting markers so the fallback
    doesn't show stray syntax characters from format_message conversion.
    """
    # Remove escape backslashes before special characters
    cleaned = re.sub(r'\\([_*\[\]()~`>#\+\-=|{}.!\\])', r'\1', text)
    # Remove MarkdownV2 bold markers that format_message converted from **bold**
    cleaned = re.sub(r'\*([^*]+)\*', r'\1', cleaned)
    # Remove MarkdownV2 italic markers that format_message converted from *italic*
    # Use word boundary (\b) to avoid breaking snake_case like my_variable_name
    cleaned = re.sub(r'(?<!\w)_([^_]+)_(?!\w)', r'\1', cleaned)
    # Remove MarkdownV2 strikethrough markers (~text~ → text)
    cleaned = re.sub(r'~([^~]+)~', r'\1', cleaned)
    # Remove MarkdownV2 spoiler markers (||text|| → text)
    cleaned = re.sub(r'\|\|([^|]+)\|\|', r'\1', cleaned)
    return cleaned


# What MarkdownV2 shows: code as it is, an escaped sign as that sign, and no other marks.
_MDV2_MARK_RE = re.compile(
    r"```(?:[^\s`]*\n)?(?P<block>[\s\S]*?)```|`(?P<code>(?:\\.|[^`\\])*)`|\\(?P<sign>[\s\S])"
    r"|\]\((?:\\.|[^)\\])*\)|^(?:\*\*)?>|\|\||[*_~\[]",
    re.MULTILINE,
)


def _mdv2_as_shown(text: str) -> str:
    """The plain text Telegram reports back for a MarkdownV2 message."""
    def shown(mark):
        code = mark["block"] if mark["block"] is not None else mark["code"]
        return re.sub(r"\\([`\\])", r"\1", code) if code is not None else mark["sign"] or ""

    return _MDV2_MARK_RE.sub(shown, text)


def _sent_message_id(msg: Any) -> Optional[str]:
    """Telegram's number for a sent message, or None. Never the word "None"."""
    number = getattr(msg, "message_id", None)
    return None if number is None or isinstance(number, bool) else str(number)


def _same_words(left: Any, right: str) -> bool:
    """Telegram trims a message and may fold its spacing. It never changes a word."""
    return isinstance(left, str) and left.split() == right.split()


# ---------------------------------------------------------------------------
# Markdown table → code block conversion
# ---------------------------------------------------------------------------
# Telegram's MarkdownV2 has no table syntax — '|' is just an escaped literal,
# so pipe tables render as noisy backslash-pipe text with no alignment.
# Wrapping the table in a fenced code block makes Telegram render it as
# monospace preformatted text with columns intact.

# Matches a GFM table delimiter row: optional outer pipes, cells containing
# only dashes (with optional leading/trailing colons for alignment) separated
# by '|'.  Requires at least one internal '|' so lone '---' horizontal rules
# are NOT matched.
_TABLE_SEPARATOR_RE = re.compile(
    r'^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*){1,}\|?\s*$'
)


def _is_table_row(line: str) -> bool:
    """Return True if *line* could plausibly be a table data row."""
    stripped = line.strip()
    return bool(stripped) and '|' in stripped


def _wrap_markdown_tables(text: str) -> str:
    """Wrap GFM-style pipe tables in ``` fences so Telegram renders them.

    Detected by a row containing '|' immediately followed by a delimiter
    row matching :data:`_TABLE_SEPARATOR_RE`.  Subsequent pipe-containing
    non-blank lines are consumed as the table body and included in the
    wrapped block.  Tables inside existing fenced code blocks are left
    alone.
    """
    if '|' not in text or '-' not in text:
        return text

    lines = text.split('\n')
    out: list[str] = []
    in_fence = False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip()

        # Track existing fenced code blocks — never touch content inside.
        if stripped.startswith('```'):
            in_fence = not in_fence
            out.append(line)
            i += 1
            continue
        if in_fence:
            out.append(line)
            i += 1
            continue

        # Look for a header row (contains '|') immediately followed by a
        # delimiter row.
        if (
            '|' in line
            and i + 1 < len(lines)
            and _TABLE_SEPARATOR_RE.match(lines[i + 1])
        ):
            table_block = [line, lines[i + 1]]
            j = i + 2
            while j < len(lines) and _is_table_row(lines[j]):
                table_block.append(lines[j])
                j += 1
            out.append('```')
            out.extend(table_block)
            out.append('```')
            i = j
            continue

        out.append(line)
        i += 1

    return '\n'.join(out)


class TelegramAdapter(BasePlatformAdapter):
    """
    Telegram bot adapter.

    Handles:
    - Receiving messages from users and groups
    - Sending responses with Telegram markdown
    - Forum topics (thread_id support)
    - Media messages
    """

    # Telegram message limits
    MAX_MESSAGE_LENGTH = 4096
    # Threshold for detecting Telegram client-side message splits.
    # When a chunk is near this limit, a continuation is almost certain.
    _SPLIT_THRESHOLD = 4000
    MEDIA_GROUP_WAIT_SECONDS = 0.8
    _GENERAL_TOPIC_THREAD_ID = "1"
    _TELEGRAM_DRAFT_PRESENCE_ATTEMPTED_MAX = 1000
    _TELEGRAM_DRAFT_PRESENCE_FAILURE_WINDOW_SECONDS = 600
    _TelegramDraftPresenceConfig = TelegramDraftPresenceConfig

    def __init__(self, config: PlatformConfig):
        super().__init__(config, Platform.TELEGRAM)
        self._app: Optional[Application] = None
        self._bot: Optional[Bot] = None
        self._maez_daemon = None
        self._attended_trial = None  # default OFF; bound only by daemon builder
        self._webhook_mode: bool = False
        self._mention_patterns = self._compile_mention_patterns()
        self._reply_to_mode: str = getattr(config, 'reply_to_mode', 'first') or 'first'
        # Default off for Maez: evidence URLs (API endpoints, docs,
        # trace links) should stay as plain text. Telegram otherwise
        # turns JSON/API links into document-preview cards, which looks
        # like Maez sent an attachment.
        self._disable_link_previews: bool = self._coerce_bool_extra("disable_link_previews", True)
        # Buffer rapid/album photo updates so Telegram image bursts are handled
        # as a single MessageEvent instead of self-interrupting multiple turns.
        self._media_batch_delay_seconds = float(os.getenv("HERMES_TELEGRAM_MEDIA_BATCH_DELAY_SECONDS", "0.8"))
        self._pending_photo_batches: Dict[str, MessageEvent] = {}
        self._pending_photo_batch_tasks: Dict[str, asyncio.Task] = {}
        self._media_group_events: Dict[str, MessageEvent] = {}
        self._media_group_tasks: Dict[str, asyncio.Task] = {}
        # Buffer rapid text messages so Telegram client-side splits of long
        # messages are aggregated into a single MessageEvent.
        self._text_batch_delay_seconds = float(os.getenv("HERMES_TELEGRAM_TEXT_BATCH_DELAY_SECONDS", "0.6"))
        self._text_batch_split_delay_seconds = float(os.getenv("HERMES_TELEGRAM_TEXT_BATCH_SPLIT_DELAY_SECONDS", "2.0"))
        self._pending_text_batches: Dict[str, MessageEvent] = {}
        self._pending_text_batch_tasks: Dict[str, asyncio.Task] = {}
        self._polling_error_task: Optional[asyncio.Task] = None
        # Persisted only when the composition root names a path. Without one the
        # adapter keeps no watermark and writes nothing, so a unit test can never
        # touch live state.
        _watermark_path = self.config.extra.get("update_watermark_path")
        self._update_watermark: Optional[TelegramUpdateWatermark] = (
            TelegramUpdateWatermark(_watermark_path) if _watermark_path else None
        )
        self._polling_conflict_count: int = 0
        self._polling_network_error_count: int = 0
        # Update ids sitting in a debounce buffer, by (buffer kind, batch key).
        # They are held in the watermark until their batch reaches Maez.
        self._buffered_update_ids: Dict[tuple, List[int]] = {}
        self._polling_error_callback_ref = None
        # DM Topics: map of topic_name -> message_thread_id (populated at startup)
        self._dm_topics: Dict[str, int] = {}
        # DM Topics config from extra.dm_topics
        self._dm_topics_config: List[Dict[str, Any]] = self.config.extra.get("dm_topics", [])
        # Interactive model picker state per chat
        self._model_picker_state: Dict[str, dict] = {}
        # Approval button state: message_id → session_key
        self._approval_state: Dict[int, str] = {}
        self._telegram_draft_presence_config_path = (
            Path(__file__).resolve().parents[2]
            / "config"
            / "telegram_draft_presence.local.json"
        )
        self._telegram_draft_presence_bad_config_warned = False
        self._telegram_draft_presence_config_signature: Optional[str] = None
        self._telegram_draft_presence_attempted: OrderedDict[tuple, None] = OrderedDict()
        self._telegram_draft_presence_fallback_id = 0
        self._telegram_draft_presence_circuit_open = False
        self._telegram_draft_presence_failures: Dict[str, List[float]] = {}
        self._telegram_draft_presence_tasks: set[asyncio.Task] = set()

        # Slice 1.5: periodic batch-dict sweeper.
        self._batch_last_touched: Dict[str, Dict[str, float]] = {
            "text": {},
            "photo": {},
            "media_group": {},
        }
        self._sweep_interval_s: float = _parse_positive_float_env(
            "MAEZ_TELEGRAM_SWEEP_INTERVAL_S", 60.0
        )
        self._batch_ttl_s: float = _parse_positive_float_env(
            "MAEZ_TELEGRAM_BATCH_TTL_S", 300.0
        )
        self._batch_sweep_task: Optional[asyncio.Task] = None
        # Best-effort init-time start. In production the adapter is
        # constructed synchronously before any event loop exists, so
        # this fails and connect() must start the sweep instead.
        # IsolatedAsyncioTestCase has a loop, so tests succeed here.
        self._ensure_batch_sweep_started()

    def _ensure_batch_sweep_started(self) -> None:
        """Idempotently start the periodic batch sweep task.

        Slice 1.5 follow-up: production constructs TelegramAdapter
        synchronously, then schedules connect() — meaning init-time
        ``asyncio.create_task`` raises RuntimeError("no running event
        loop") and the sweep silently never starts. connect() now
        calls this helper explicitly to close that gap. Idempotent,
        so init-time + connect-time calls don't duplicate the task.
        """
        existing = self._batch_sweep_task
        if existing is not None and not existing.done():
            return  # already running
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # No running event loop. Caller (init) doesn't have a
            # loop yet; connect() will retry once a loop is running.
            logger.debug(
                "[%s] no running event loop; batch sweep deferred",
                getattr(self, "name", "telegram"),
            )
            return
        self._batch_sweep_task = asyncio.create_task(
            self._batch_sweep_loop()
        )

    @staticmethod
    def _is_callback_user_authorized(user_id: str) -> bool:
        """Return whether a Telegram inline-button caller may perform gated actions."""
        allowed_csv = os.getenv("TELEGRAM_ALLOWED_USERS", "").strip()
        if not allowed_csv:
            return True
        allowed_ids = {uid.strip() for uid in allowed_csv.split(",") if uid.strip()}
        return "*" in allowed_ids or user_id in allowed_ids

    @classmethod
    def _metadata_thread_id(cls, metadata: Optional[Dict[str, Any]]) -> Optional[str]:
        if not metadata:
            return None
        thread_id = metadata.get("thread_id") or metadata.get("message_thread_id")
        return str(thread_id) if thread_id is not None else None

    @classmethod
    def _message_thread_id_for_send(cls, thread_id: Optional[str]) -> Optional[int]:
        if not thread_id or str(thread_id) == cls._GENERAL_TOPIC_THREAD_ID:
            return None
        return int(thread_id)

    @classmethod
    def _message_thread_id_for_typing(cls, thread_id: Optional[str]) -> Optional[int]:
        if not thread_id:
            return None
        return int(thread_id)

    @staticmethod
    def _is_thread_not_found_error(error: Exception) -> bool:
        return "thread not found" in str(error).lower()

    def _fallback_ips(self) -> list[str]:
        """Return validated fallback IPs from config (populated by _apply_env_overrides)."""
        configured = self.config.extra.get("fallback_ips", []) if getattr(self.config, "extra", None) else []
        if isinstance(configured, str):
            configured = configured.split(",")
        return parse_fallback_ip_env(",".join(str(v) for v in configured) if configured else None)

    @staticmethod
    def _looks_like_polling_conflict(error: Exception) -> bool:
        text = str(error).lower()
        return (
            error.__class__.__name__.lower() == "conflict"
            or "terminated by other getupdates request" in text
            or "another bot instance is running" in text
        )

    @staticmethod
    def _looks_like_network_error(error: Exception) -> bool:
        """Return True for transient network errors that warrant a reconnect attempt."""
        name = error.__class__.__name__.lower()
        if name in ("networkerror", "timedout", "connectionerror"):
            return True
        try:
            from telegram.error import NetworkError, TimedOut
            if isinstance(error, (NetworkError, TimedOut)):
                return True
        except ImportError:
            pass
        return isinstance(error, OSError)

    def _coerce_bool_extra(self, key: str, default: bool = False) -> bool:
        value = self.config.extra.get(key) if getattr(self.config, "extra", None) else None
        if value is None:
            return default
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("true", "1", "yes", "on"):
                return True
            if lowered in ("false", "0", "no", "off"):
                return False
            return default
        return bool(value)

    def _link_preview_kwargs(self) -> Dict[str, Any]:
        if not getattr(self, "_disable_link_previews", False):
            return {}
        if LinkPreviewOptions is not None:
            return {"link_preview_options": LinkPreviewOptions(is_disabled=True)}
        return {"disable_web_page_preview": True}

    def _watermarked(self, handler):
        """Wrap an inbound update handler so a re-delivered update is inert.

        Pending updates are no longer dropped at startup (messages sent while
        Maez was offline must arrive), so Telegram may hand over an update this
        process, or the one before a power cut, already took. An update at or
        below the persisted watermark is ignored. The watermark moves only after
        the handler returned: one that raised is delivered again, not skipped.

        "Handed to Maez" means dispatched into Maez's own pipeline, not that
        the turn finished. That is deliberate: a turn can run actions, and
        starting it twice is worse than once.

        Two updates are received without reaching Maez, and both are HELD
        rather than marked, so a later update that does get through cannot
        make them look like repeats:

        * one whose handler raised;
        * one that went into a debounce buffer (split text, photo burst,
          album). It is settled by ``_settle_carried_updates`` when its
          batch is actually handed over. A batch that is cancelled by a
          disconnect or evicted is never settled.
        """
        watermark = getattr(self, "_update_watermark", None)
        if watermark is None:
            return handler

        async def guarded(update, context):
            update_id = getattr(update, "update_id", None)
            if watermark.already_handled(update_id):
                logger.info(
                    "[%s] Ignoring re-delivered Telegram update %s (already handed over; watermark %s)",
                    self.name, update_id, watermark.last_update_id,
                )
                return None
            inbound = {"update_id": update_id, "buffered": False}
            token = _INBOUND_UPDATE.set(inbound)
            try:
                result = await handler(update, context)
            except BaseException:
                watermark.hold(update_id)
                raise
            finally:
                _INBOUND_UPDATE.reset(token)
            if not inbound["buffered"]:
                watermark.advance(update_id)
            return result

        return guarded

    def _hold_buffered_update(self, kind: str, key: str) -> None:
        """The update being handled just went into a debounce buffer, not to Maez."""
        watermark = getattr(self, "_update_watermark", None)
        inbound = _INBOUND_UPDATE.get()
        if watermark is None or inbound is None:
            return
        inbound["buffered"] = True
        # Held before the flush timer can possibly fire, so settling always comes second.
        watermark.hold(inbound["update_id"])
        self._buffered_update_ids.setdefault((kind, key), []).append(inbound["update_id"])

    def _settle_carried_updates(self, update_ids) -> None:
        """A batch has been handed to Maez: the updates it carried are now repeats.

        The flush takes the ids out of ``_buffered_update_ids`` in the same
        step as it takes the batch, so an update that starts the next batch
        under the same key is never settled by this one.
        """
        watermark = getattr(self, "_update_watermark", None)
        if watermark is None or not update_ids:
            return
        for update_id in update_ids:
            watermark.advance(update_id)

    async def _handle_polling_network_error(self, error: Exception) -> None:
        """Reconnect polling after a transient network interruption.

        Triggered by NetworkError/TimedOut in the polling error callback, which
        happen when the host loses connectivity (Mac sleep, WiFi switch, VPN
        reconnect, etc.).  The gateway process stays alive but the long-poll
        connection silently dies; without this handler the bot never recovers.

        Strategy: exponential back-off (5s, 10s, 20s, 40s, 60s cap) up to
        MAX_NETWORK_RETRIES attempts, then mark the adapter retryable-fatal so
        the supervisor restarts the gateway process.
        """
        if self.has_fatal_error:
            return

        MAX_NETWORK_RETRIES = 10
        BASE_DELAY = 5
        MAX_DELAY = 60

        self._polling_network_error_count += 1
        attempt = self._polling_network_error_count

        if attempt > MAX_NETWORK_RETRIES:
            message = (
                "Telegram polling could not reconnect after %d network error retries. "
                "Restarting gateway." % MAX_NETWORK_RETRIES
            )
            logger.error("[%s] %s Last error: %s", self.name, message, error)
            self._set_fatal_error("telegram_network_error", message, retryable=True)
            await self._notify_fatal_error()
            return

        delay = min(BASE_DELAY * (2 ** (attempt - 1)), MAX_DELAY)
        logger.warning(
            "[%s] Telegram network error (attempt %d/%d), reconnecting in %ds. Error: %s",
            self.name, attempt, MAX_NETWORK_RETRIES, delay, error,
        )
        await asyncio.sleep(delay)

        try:
            if self._app and self._app.updater and self._app.updater.running:
                await self._app.updater.stop()
        except Exception:
            pass

        try:
            await self._app.updater.start_polling(
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=False,
                error_callback=self._polling_error_callback_ref,
            )
            logger.info(
                "[%s] Telegram polling resumed after network error (attempt %d)",
                self.name, attempt,
            )
            self._polling_network_error_count = 0
        except Exception as retry_err:
            logger.warning("[%s] Telegram polling reconnect failed: %s", self.name, retry_err)
            # start_polling failed — polling is dead and no further error
            # callbacks will fire, so schedule the next retry ourselves.
            if not self.has_fatal_error:
                task = asyncio.ensure_future(
                    self._handle_polling_network_error(retry_err)
                )
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)

    async def _handle_polling_conflict(self, error: Exception) -> None:
        if self.has_fatal_error and self.fatal_error_code == "telegram_polling_conflict":
            return
        # Track consecutive conflicts — transient 409s can occur when a
        # previous gateway instance hasn't fully released its long-poll
        # session on Telegram's server (e.g. during --replace handoffs or
        # systemd Restart=on-failure respawns).  Retry a few times before
        # giving up, so the old session has time to expire.
        self._polling_conflict_count += 1

        MAX_CONFLICT_RETRIES = 3
        RETRY_DELAY = 10  # seconds

        if self._polling_conflict_count <= MAX_CONFLICT_RETRIES:
            logger.warning(
                "[%s] Telegram polling conflict (%d/%d), will retry in %ds. Error: %s",
                self.name, self._polling_conflict_count, MAX_CONFLICT_RETRIES,
                RETRY_DELAY, error,
            )
            try:
                if self._app and self._app.updater and self._app.updater.running:
                    await self._app.updater.stop()
            except Exception:
                pass
            await asyncio.sleep(RETRY_DELAY)
            try:
                await self._app.updater.start_polling(
                    allowed_updates=Update.ALL_TYPES,
                    drop_pending_updates=False,
                    error_callback=self._polling_error_callback_ref,
                )
                logger.info("[%s] Telegram polling resumed after conflict retry %d", self.name, self._polling_conflict_count)
                self._polling_conflict_count = 0  # reset on success
                return
            except Exception as retry_err:
                logger.warning("[%s] Telegram polling retry failed: %s", self.name, retry_err)
                # The updater is stopped and start_polling did not come back, so
                # no further error callback will ever fire: returning here would
                # leave Telegram dead with has_fatal_error False and nothing
                # scheduled, which the supervisor reads as healthy. Schedule the
                # next step ourselves. A network failure goes to the network
                # path (back-off, then a retryable fatal the supervisor answers
                # by rebuilding). Anything else is another conflict attempt,
                # which resumes polling or runs out of attempts and goes fatal.
                if self._looks_like_network_error(retry_err) and not self._looks_like_polling_conflict(retry_err):
                    recovery = self._handle_polling_network_error(retry_err)
                else:
                    recovery = self._handle_polling_conflict(retry_err)
                task = asyncio.ensure_future(recovery)
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
                return

        # Exhausted retries — fatal
        message = (
            "Another process is already polling this Telegram bot token "
            "(possibly OpenClaw or another Hermes instance). "
            "Hermes stopped Telegram polling after %d retries. "
            "Only one poller can run per token — stop the other process "
            "and restart with 'hermes start'."
            % MAX_CONFLICT_RETRIES
        )
        logger.error("[%s] %s Original error: %s", self.name, message, error)
        self._set_fatal_error("telegram_polling_conflict", message, retryable=False)
        try:
            if self._app and self._app.updater:
                await self._app.updater.stop()
        except Exception as stop_error:
            logger.warning("[%s] Failed stopping Telegram polling after conflict: %s", self.name, stop_error, exc_info=True)
        await self._notify_fatal_error()

    async def _create_dm_topic(
        self,
        chat_id: int,
        name: str,
        icon_color: Optional[int] = None,
        icon_custom_emoji_id: Optional[str] = None,
    ) -> Optional[int]:
        """Create a forum topic in a private (DM) chat.

        Uses Bot API 9.4's createForumTopic which now works for 1-on-1 chats.
        Returns the message_thread_id on success, None on failure.
        """
        if not self._bot:
            return None
        try:
            kwargs: Dict[str, Any] = {"chat_id": chat_id, "name": name}
            if icon_color is not None:
                kwargs["icon_color"] = icon_color
            if icon_custom_emoji_id:
                kwargs["icon_custom_emoji_id"] = icon_custom_emoji_id

            topic = await self._bot.create_forum_topic(**kwargs)
            thread_id = topic.message_thread_id
            logger.info(
                "[%s] Created DM topic '%s' in chat %s -> thread_id=%s",
                self.name, name, chat_id, thread_id,
            )
            return thread_id
        except Exception as e:
            error_text = str(e).lower()
            # If topic already exists, try to find it via getForumTopicIconStickers
            # or we just log and skip — Telegram doesn't provide a "list topics" API
            if "topic_name_duplicate" in error_text or "already" in error_text:
                logger.info(
                    "[%s] DM topic '%s' already exists in chat %s (will be mapped from incoming messages)",
                    self.name, name, chat_id,
                )
            elif "not a forum" in error_text or "forums_disabled" in error_text:
                logger.warning(
                    "[%s] Cannot create DM topic '%s' in chat %s: Topics mode is not enabled. "
                    "The user must open the DM with this bot in Telegram, tap the bot name "
                    "at the top, and enable 'Topics' in chat settings before topics can be created.",
                    self.name, name, chat_id,
                )
            else:
                logger.warning(
                    "[%s] Failed to create DM topic '%s' in chat %s: %s",
                    self.name, name, chat_id, e,
                )
            return None

    def _persist_dm_topic_thread_id(self, chat_id: int, topic_name: str, thread_id: int) -> None:
        """Save a newly created thread_id back into config.yaml so it persists across restarts."""
        try:
            from skills.surface._gateway_stubs import get_hermes_home
            config_path = get_hermes_home() / "config.yaml"
            if not config_path.exists():
                logger.warning("[%s] Config file not found at %s, cannot persist thread_id", self.name, config_path)
                return

            import yaml as _yaml
            with open(config_path, "r") as f:
                config = _yaml.safe_load(f) or {}

            # Navigate to platforms.telegram.extra.dm_topics
            dm_topics = (
                config.get("platforms", {})
                .get("telegram", {})
                .get("extra", {})
                .get("dm_topics", [])
            )
            if not dm_topics:
                return

            changed = False
            for chat_entry in dm_topics:
                if int(chat_entry.get("chat_id", 0)) != int(chat_id):
                    continue
                for t in chat_entry.get("topics", []):
                    if t.get("name") == topic_name and not t.get("thread_id"):
                        t["thread_id"] = thread_id
                        changed = True
                        break

            if changed:
                fd, tmp_path = tempfile.mkstemp(
                    dir=str(config_path.parent),
                    suffix=".tmp",
                    prefix=".config_",
                )
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as f:
                        _yaml.dump(config, f, default_flow_style=False, sort_keys=False)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp_path, config_path)
                except BaseException:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    raise
                logger.info(
                    "[%s] Persisted thread_id=%s for topic '%s' in config.yaml",
                    self.name, thread_id, topic_name,
                )
        except Exception as e:
            logger.warning("[%s] Failed to persist thread_id to config: %s", self.name, e, exc_info=True)

    async def _setup_dm_topics(self) -> None:
        """Load or create configured DM topics for specified chats.

        Reads config.extra['dm_topics'] — a list of dicts:
        [
            {
                "chat_id": 123456789,
                "topics": [
                    {"name": "General", "icon_color": 7322096, "thread_id": 100},
                    {"name": "Accessibility Auditor", "icon_color": 9367192, "skill": "accessibility-auditor"}
                ]
            }
        ]

        If a topic already has a thread_id in the config (persisted from a previous
        creation), it is loaded into the cache without calling createForumTopic.
        Only topics without a thread_id are created via the API, and their thread_id
        is then saved back to config.yaml for future restarts.
        """
        if not self._dm_topics_config:
            return

        for chat_entry in self._dm_topics_config:
            chat_id = chat_entry.get("chat_id")
            topics = chat_entry.get("topics", [])
            if not chat_id or not topics:
                continue

            logger.info(
                "[%s] Setting up %d DM topic(s) for chat %s",
                self.name, len(topics), chat_id,
            )

            for topic_conf in topics:
                topic_name = topic_conf.get("name")
                if not topic_name:
                    continue

                cache_key = f"{chat_id}:{topic_name}"

                # If thread_id is already persisted in config, just load into cache
                existing_thread_id = topic_conf.get("thread_id")
                if existing_thread_id:
                    self._dm_topics[cache_key] = int(existing_thread_id)
                    logger.info(
                        "[%s] DM topic loaded from config: %s -> thread_id=%s",
                        self.name, cache_key, existing_thread_id,
                    )
                    continue

                # No persisted thread_id — create the topic via API
                icon_color = topic_conf.get("icon_color")
                icon_emoji = topic_conf.get("icon_custom_emoji_id")

                thread_id = await self._create_dm_topic(
                    chat_id=int(chat_id),
                    name=topic_name,
                    icon_color=icon_color,
                    icon_custom_emoji_id=icon_emoji,
                )

                if thread_id:
                    self._dm_topics[cache_key] = thread_id
                    logger.info(
                        "[%s] DM topic cached: %s -> thread_id=%s",
                        self.name, cache_key, thread_id,
                    )
                    # Persist thread_id to config so we don't recreate on next restart
                    self._persist_dm_topic_thread_id(int(chat_id), topic_name, thread_id)

    async def connect(self) -> bool:
        """Connect to Telegram via polling or webhook.

        By default, uses long polling (outbound connection to Telegram).
        If ``TELEGRAM_WEBHOOK_URL`` is set, starts an HTTP webhook server
        instead.  Webhook mode is useful for cloud deployments (Fly.io,
        Railway) where inbound HTTP can wake a suspended machine.

        Env vars for webhook mode::

            TELEGRAM_WEBHOOK_URL    Public HTTPS URL (e.g. https://app.fly.dev/telegram)
            TELEGRAM_WEBHOOK_PORT   Local listen port (default 8443)
            TELEGRAM_WEBHOOK_SECRET Secret token for update verification
        """
        if not TELEGRAM_AVAILABLE:
            logger.error(
                "[%s] python-telegram-bot not installed. Run: pip install python-telegram-bot",
                self.name,
            )
            return False

        if not self.config.token:
            logger.error("[%s] No bot token configured", self.name)
            return False

        try:
            if not self._acquire_platform_lock('telegram-bot-token', self.config.token, 'Telegram bot token'):
                return False

            # Build the application
            builder = Application.builder().token(self.config.token)
            custom_base_url = self.config.extra.get("base_url")
            if custom_base_url:
                builder = builder.base_url(custom_base_url)
                builder = builder.base_file_url(
                    self.config.extra.get("base_file_url", custom_base_url)
                )
                logger.info(
                    "[%s] Using custom Telegram base_url: %s",
                    self.name, custom_base_url,
                )

            # PTB defaults (pool_timeout=1s) are too aggressive on flaky networks and
            # can trigger "Pool timeout: All connections in the connection pool are occupied"
            # during reconnect/bootstrap. Use safer defaults and allow env overrides.
            def _env_int(name: str, default: int) -> int:
                try:
                    return int(os.getenv(name, str(default)))
                except (TypeError, ValueError):
                    return default

            def _env_float(name: str, default: float) -> float:
                try:
                    return float(os.getenv(name, str(default)))
                except (TypeError, ValueError):
                    return default

            request_kwargs = {
                "connection_pool_size": _env_int("HERMES_TELEGRAM_HTTP_POOL_SIZE", 512),
                "pool_timeout": _env_float("HERMES_TELEGRAM_HTTP_POOL_TIMEOUT", 8.0),
                "connect_timeout": _env_float("HERMES_TELEGRAM_HTTP_CONNECT_TIMEOUT", 10.0),
                "read_timeout": _env_float("HERMES_TELEGRAM_HTTP_READ_TIMEOUT", 20.0),
                "write_timeout": _env_float("HERMES_TELEGRAM_HTTP_WRITE_TIMEOUT", 20.0),
            }

            proxy_url = resolve_proxy_url("TELEGRAM_PROXY")
            disable_fallback = (os.getenv("HERMES_TELEGRAM_DISABLE_FALLBACK_IPS", "").strip().lower() in ("1", "true", "yes", "on"))
            fallback_ips = self._fallback_ips()
            if not fallback_ips:
                fallback_ips = await discover_fallback_ips()
                logger.info(
                    "[%s] Auto-discovered Telegram fallback IPs: %s",
                    self.name,
                    ", ".join(fallback_ips),
                )

            if fallback_ips and not proxy_url and not disable_fallback:
                logger.info(
                    "[%s] Telegram fallback IPs active: %s",
                    self.name,
                    ", ".join(fallback_ips),
                )
                # Keep request/update pools separate to reduce contention during
                # polling reconnect + bot API bootstrap/delete_webhook calls.
                request = HTTPXRequest(
                    **request_kwargs,
                    httpx_kwargs={"transport": TelegramFallbackTransport(fallback_ips)},
                )
                get_updates_request = HTTPXRequest(
                    **request_kwargs,
                    httpx_kwargs={"transport": TelegramFallbackTransport(fallback_ips)},
                )
            elif proxy_url:
                logger.info("[%s] Proxy detected; passing explicitly to HTTPXRequest: %s", self.name, proxy_url)
                request = HTTPXRequest(**request_kwargs, proxy=proxy_url)
                get_updates_request = HTTPXRequest(**request_kwargs, proxy=proxy_url)
            else:
                if disable_fallback:
                    logger.info("[%s] Telegram fallback-IP transport disabled via env", self.name)
                request = HTTPXRequest(**request_kwargs)
                get_updates_request = HTTPXRequest(**request_kwargs)

            builder = builder.request(request).get_updates_request(get_updates_request)
            self._app = builder.build()
            self._bot = self._app.bot

            # Register handlers
            # Every handler goes through the update watermark: see _watermarked.
            self._app.add_handler(TelegramMessageHandler(
                filters.TEXT & ~filters.COMMAND,
                self._watermarked(self._handle_text_message)
            ))
            self._app.add_handler(TelegramMessageHandler(
                filters.COMMAND,
                self._watermarked(self._handle_command)
            ))
            self._app.add_handler(TelegramMessageHandler(
                filters.LOCATION | getattr(filters, "VENUE", filters.LOCATION),
                self._watermarked(self._handle_location_message)
            ))
            self._app.add_handler(TelegramMessageHandler(
                filters.PHOTO | filters.VIDEO | filters.AUDIO | filters.VOICE | filters.Document.ALL | filters.Sticker.ALL,
                self._watermarked(self._handle_media_message)
            ))
            # Handle inline keyboard button callbacks (update prompts)
            self._app.add_handler(CallbackQueryHandler(self._watermarked(self._handle_callback_query)))

            # Start polling — retry initialize() indefinitely on transient
            # network failures. Bounded retry (the previous 8-attempt cap)
            # left the bot permanently dead after a slow boot where DNS
            # wasn't ready yet (2026-04-26 incident: daemon started before
            # network was up, gave up after ~75s, never reconnected).
            #
            # Auth/config errors raise different exception classes and
            # bypass this loop — only transient (NetworkError / TimedOut /
            # OSError) is treated as retry-forever. Backoff caps at 60s
            # so we don't hammer; heartbeat warning every 10 attempts so
            # long outages stay visible in journal.
            try:
                from telegram.error import NetworkError, TimedOut
            except ImportError:
                NetworkError = TimedOut = OSError  # type: ignore[misc,assignment]
            _attempt = 0
            while True:
                try:
                    await self._app.initialize()
                    break
                except (NetworkError, TimedOut, OSError) as init_err:
                    _attempt += 1
                    wait = min(2 ** min(_attempt - 1, 6), 60)
                    if _attempt <= 8 or _attempt % 10 == 0:
                        logger.warning(
                            "[%s] Connect attempt %d failed: %s — retrying in %ds",
                            self.name, _attempt, init_err, wait,
                        )
                    await asyncio.sleep(wait)
            await self._app.start()

            # Decide between webhook and polling mode
            webhook_url = os.getenv("TELEGRAM_WEBHOOK_URL", "").strip()

            if webhook_url:
                # ── Webhook mode ─────────────────────────────────────
                # Telegram pushes updates to our HTTP endpoint.  This
                # enables cloud platforms (Fly.io, Railway) to auto-wake
                # suspended machines on inbound HTTP traffic.
                webhook_port = int(os.getenv("TELEGRAM_WEBHOOK_PORT", "8443"))
                webhook_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip() or None
                from urllib.parse import urlparse
                webhook_path = urlparse(webhook_url).path or "/telegram"

                await self._app.updater.start_webhook(
                    listen="0.0.0.0",
                    port=webhook_port,
                    url_path=webhook_path,
                    webhook_url=webhook_url,
                    secret_token=webhook_secret,
                    allowed_updates=Update.ALL_TYPES,
                    # Keep what was sent while Maez was unreachable (2026-12-17).
                    # Re-deliveries are made inert by _watermarked.
                    drop_pending_updates=False,
                )
                self._webhook_mode = True
                logger.info(
                    "[%s] Webhook server listening on 0.0.0.0:%d%s",
                    self.name, webhook_port, webhook_path,
                )
            else:
                # ── Polling mode (default) ───────────────────────────
                # Clear any stale webhook first so polling doesn't inherit a
                # previous webhook registration and silently stop receiving updates.
                delete_webhook = getattr(self._bot, "delete_webhook", None)
                if callable(delete_webhook):
                    await delete_webhook(drop_pending_updates=False)

                loop = asyncio.get_running_loop()

                def _polling_error_callback(error: Exception) -> None:
                    if self._polling_error_task and not self._polling_error_task.done():
                        return
                    if self._looks_like_polling_conflict(error):
                        self._polling_error_task = loop.create_task(self._handle_polling_conflict(error))
                    elif self._looks_like_network_error(error):
                        logger.warning("[%s] Telegram network error, scheduling reconnect: %s", self.name, error)
                        self._polling_error_task = loop.create_task(self._handle_polling_network_error(error))
                    else:
                        logger.error("[%s] Telegram polling error: %s", self.name, error, exc_info=True)

                # Store reference for retry use in _handle_polling_conflict
                self._polling_error_callback_ref = _polling_error_callback

                # drop_pending_updates=False: messages the owner sent while Maez
                # was powered down or offline are delivered at reconnect instead
                # of being thrown away (2026-12-17). Telegram itself keeps an
                # undelivered update for at most 24 hours. Re-deliveries are
                # made inert by _watermarked.
                await self._app.updater.start_polling(
                    allowed_updates=Update.ALL_TYPES,
                    drop_pending_updates=False,
                    error_callback=_polling_error_callback,
                )

            # Register bot commands so Telegram shows a hint menu when users type /
            # List is derived from the central COMMAND_REGISTRY — adding a new
            # gateway command there automatically adds it to the Telegram menu.
            try:
                from telegram import BotCommand
                from skills.surface._gateway_stubs import telegram_menu_commands
                # Telegram allows up to 100 commands but has an undocumented
                # payload size limit.  Skill descriptions are truncated to 40
                # chars in telegram_menu_commands() to fit 100 commands safely.
                menu_commands, hidden_count = telegram_menu_commands(max_commands=100)
                await self._bot.set_my_commands([
                    BotCommand(name, desc) for name, desc in menu_commands
                ])
                if hidden_count:
                    logger.info(
                        "[%s] Telegram menu: %d commands registered, %d hidden (over 100 limit). Use /commands for full list.",
                        self.name, len(menu_commands), hidden_count,
                    )
            except Exception as e:
                logger.warning(
                    "[%s] Could not register Telegram command menu: %s",
                    self.name,
                    e,
                    exc_info=True,
                )

            self._mark_connected()
            mode = "webhook" if self._webhook_mode else "polling"
            logger.info("[%s] Connected to Telegram (%s mode)", self.name, mode)

            # Set up DM topics (Bot API 9.4 — Private Chat Topics)
            # Runs after connection is established so the bot can call createForumTopic.
            # Failures here are non-fatal — the bot works fine without topics.
            try:
                await self._setup_dm_topics()
            except Exception as topics_err:
                logger.warning(
                    "[%s] DM topics setup failed (non-fatal): %s",
                    self.name, topics_err, exc_info=True,
                )

            # Slice 1.5: spawn the BasePlatformAdapter session-sweep task.
            # Without this, _active_session_touched_at and the 24h idle
            # eviction never run in production. The disconnect() →
            # self.stop() → super().stop() chain handles teardown.
            try:
                await super().start()
            except Exception as start_err:  # pragma: no cover - defensive
                logger.warning(
                    "[%s] BasePlatformAdapter.start() failed (non-fatal "
                    "— session sweep will not run this lifecycle): %s",
                    self.name, start_err,
                )

            # Slice 1.5 follow-up: ALSO start the Telegram batch sweep
            # here. Init-time creation only succeeds if a loop was
            # already running; production constructs the adapter
            # synchronously, so this is the load-bearing call. Helper
            # is idempotent — if init-time create succeeded (test
            # context), this is a no-op.
            self._ensure_batch_sweep_started()

            return True

        except Exception as e:
            self._release_platform_lock()
            message = f"Telegram startup failed: {e}"
            self._set_fatal_error("telegram_connect_error", message, retryable=True)
            logger.error("[%s] Failed to connect to Telegram: %s", self.name, e, exc_info=True)
            return False

    async def stop(self) -> None:
        """Cancel the periodic batch sweep task (slice 1.5).

        Called from disconnect() before the existing batch-task cleanup so
        the sweep does not race the teardown and emit spurious WARNINGs.
        Also delegates to ``BasePlatformAdapter.stop()`` so the session
        sweep task (slice 1.5 base class) is cancelled in lockstep.
        """
        await self._drain_telegram_draft_presence_tasks()

        task = self._batch_sweep_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._batch_sweep_task = None
        # Slice 1.5: also stop the BasePlatformAdapter session-sweep
        # task. Without this, _session_sweep_task is never cancelled
        # in production teardown.
        try:
            await super().stop()
        except Exception as e:  # pragma: no cover - defensive
            logger.debug(
                "[%s] BasePlatformAdapter.stop() failed: %s",
                self.name, e,
            )

    async def _batch_sweep_loop(self) -> None:
        """Periodic loop body — sleeps `_sweep_interval_s` between ticks."""
        while True:
            try:
                await asyncio.sleep(self._sweep_interval_s)
                await self._evict_stale_batches()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # pragma: no cover - defensive
                logger.warning("telegram batch sweep loop error: %s", e)

    async def _evict_stale_batches(self, now: Optional[float] = None) -> None:
        """One-tick sweep of the three batch dicts.

        For each entry whose last_touched_at is older than `_batch_ttl_s`:
          - If the matching task is .done(): INFO log, evict.
          - If the matching task is NOT .done(): cancel it, WARNING log
            (silently-crashed-flush signal), then evict.
        Uses dict.pop(..., None) so this remains idempotent against the
        legitimate flush-finally also popping.
        """
        if now is None:
            now = time.time()
        ttl = self._batch_ttl_s
        kinds = (
            ("text", self._pending_text_batches, self._pending_text_batch_tasks),
            ("photo", self._pending_photo_batches, self._pending_photo_batch_tasks),
            ("media_group", self._media_group_events, self._media_group_tasks),
        )
        for kind, ev_dict, task_dict in kinds:
            touched_map = self._batch_last_touched.setdefault(kind, {})
            # Snapshot keys first — async yields could mutate.
            for key in list(touched_map.keys()):
                touched = touched_map.get(key)
                if touched is None:
                    continue
                age = now - touched
                if age <= ttl:
                    continue
                task = task_dict.get(key)
                cancelled_task = None
                if task is not None and not task.done():
                    logger.warning(
                        "[Telegram] Evicting stale %s batch %s (age=%.1fs > %.1fs); "
                        "flush task still live — cancelling (silent-crash signal)",
                        kind, key, age, ttl,
                    )
                    task.cancel()
                    cancelled_task = task
                else:
                    logger.info(
                        "[Telegram] Evicting stale %s batch %s (age=%.1fs > %.1fs)",
                        kind, key, age, ttl,
                    )
                ev_dict.pop(key, None)
                task_dict.pop(key, None)
                touched_map.pop(key, None)
                # The evicted batch never reached Maez: forget its ids here so the
                # next batch under this key cannot settle them. They stay held.
                self._buffered_update_ids.pop((kind, key), None)
                # Yield once so a just-cancelled task transitions to its
                # final state before the caller probes it.
                if cancelled_task is not None:
                    try:
                        await asyncio.sleep(0)
                    except asyncio.CancelledError:
                        raise

    async def disconnect(self) -> None:
        """Stop polling/webhook, cancel pending album flushes, and disconnect."""
        # Slice 1.5: stop the periodic sweep BEFORE the existing batch
        # cleanup below, so the sweep doesn't race teardown.
        trial = getattr(self, "_attended_trial", None)
        if trial is not None:
            await trial.shutdown()
        await self.stop()
        pending_media_group_tasks = list(self._media_group_tasks.values())
        for task in pending_media_group_tasks:
            task.cancel()
        if pending_media_group_tasks:
            await asyncio.gather(*pending_media_group_tasks, return_exceptions=True)
        self._media_group_tasks.clear()
        self._media_group_events.clear()
        # Slice 1.5 follow-up: clear the corresponding touched-timestamp
        # map. Without this, shutdown/reconnect leaves residue that the
        # next sweep cycle would noisily clean (or never clean if the
        # sweep task wasn't restarted).
        self._batch_last_touched["media_group"].clear()

        if self._app:
            try:
                # Only stop the updater if it's running
                if self._app.updater and self._app.updater.running:
                    await self._app.updater.stop()
                if self._app.running:
                    await self._app.stop()
                await self._app.shutdown()
            except Exception as e:
                logger.warning("[%s] Error during Telegram disconnect: %s", self.name, e, exc_info=True)
        # App shutdown can flush late processing hooks. Drain again so a
        # shutdown-scheduled draft task cannot survive the disconnect boundary.
        await self._drain_telegram_draft_presence_tasks()
        self._release_platform_lock()

        for task in self._pending_photo_batch_tasks.values():
            if task and not task.done():
                task.cancel()
        self._pending_photo_batch_tasks.clear()
        self._pending_photo_batches.clear()
        # The photo and album buffers dropped above never reached Maez. Their
        # ids stay held in the watermark, so Telegram handing them over again
        # is not a repeat. Text flushes are not cancelled here and keep theirs.
        for buffered in [k for k in self._buffered_update_ids if k[0] in ("photo", "media_group")]:
            self._buffered_update_ids.pop(buffered, None)
        # Slice 1.5 follow-up: clear matching touched map.
        self._batch_last_touched["photo"].clear()
        # Slice 1.5 follow-up: text-batch tasks aren't currently
        # cancelled on disconnect (pre-existing behavior); but the
        # sweep's touched map should still be cleared so a stale
        # timestamp from before the disconnect doesn't survive across
        # the lifecycle boundary. The orphaned text-flush tasks
        # themselves are a pre-existing concern flagged in slice 1.5
        # review; out of scope to fix here.
        self._batch_last_touched["text"].clear()

        self._mark_disconnected()
        self._app = None
        self._bot = None
        logger.info("[%s] Disconnected from Telegram", self.name)

    def _should_thread_reply(self, reply_to: Optional[str], chunk_index: int) -> bool:
        """Determine if this message chunk should thread to the original message.

        Args:
            reply_to: The original message ID to reply to
            chunk_index: Index of this chunk (0 = first chunk)

        Returns:
            True if this chunk should be threaded to the original message
        """
        if not reply_to:
            return False
        mode = self._reply_to_mode
        if mode == "off":
            return False
        elif mode == "all":
            return True
        else:  # "first" (default)
            return chunk_index == 0

    async def send(
        self,
        chat_id: str,
        content: str | ProvenancedText,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> SendResult:
        """Send a message to a Telegram chat."""
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        egress_content = self._provenanced_content_for_raw_send(
            content,
            metadata=metadata,
            source_ref="telegram_adapter:send_message",
        )
        content_text = egress_content.text

        # Skip whitespace-only text to prevent Telegram 400 empty-text errors.
        if not content_text or not content_text.strip():
            return SendResult(success=True, message_id=None)

        try:
            # Format and split message if needed
            formatted = self.format_message(content_text)
            chunks = self.truncate_message(
                formatted, self.MAX_MESSAGE_LENGTH, len_fn=utf16_len,
            )
            if len(chunks) > 1:
                # truncate_message appends a raw " (1/2)" suffix. Escape the
                # MarkdownV2-special parentheses so Telegram doesn't reject the
                # chunk and fall back to plain text.
                chunks = [
                    re.sub(r" \((\d+)/(\d+)\)$", r" \\(\1/\2\\)", chunk)
                    for chunk in chunks
                ]

            message_ids = []
            confirmed = []  # the number of each part Telegram showed us standing in this chat
            thread_id = self._metadata_thread_id(metadata)

            try:
                from telegram.error import NetworkError as _NetErr
            except ImportError:
                _NetErr = OSError  # type: ignore[misc,assignment]

            try:
                from telegram.error import BadRequest as _BadReq
            except ImportError:
                _BadReq = None  # type: ignore[assignment,misc]

            try:
                from telegram.error import TimedOut as _TimedOut
            except (ImportError, AttributeError):
                _TimedOut = None  # type: ignore[assignment,misc]

            for i, chunk in enumerate(chunks):
                should_thread = self._should_thread_reply(reply_to, i)
                reply_to_id = int(reply_to) if should_thread else None
                effective_thread_id = self._message_thread_id_for_send(thread_id)

                msg = None
                for _send_attempt in range(3):
                    try:
                        # Try Markdown first, fall back to plain text if it fails
                        try:
                            shown = _mdv2_as_shown(chunk)
                            msg = await self._egress_call("send_message", message_kind="text", source_ref="telegram_adapter:send_message",
                                chat_id=int(chat_id),
                                text=chunk,
                                egress_content=self._provenanced_content_for_transport_text(
                                    egress_content,
                                    text=chunk,
                                    source_ref="telegram_adapter:send_message",
                                ),
                                parse_mode=ParseMode.MARKDOWN_V2,
                                reply_to_message_id=reply_to_id,
                                message_thread_id=effective_thread_id,
                                **self._link_preview_kwargs(),
                            )
                        except Exception as md_error:
                            # Markdown parsing failed, try plain text
                            if "parse" in str(md_error).lower() or "markdown" in str(md_error).lower():
                                logger.warning("[%s] MarkdownV2 parse failed, falling back to plain text: %s", self.name, md_error)
                                shown = plain_chunk = _strip_mdv2(chunk)
                                msg = await self._egress_call("send_message", message_kind="text", source_ref="telegram_adapter:send_message",
                                    chat_id=int(chat_id),
                                    text=plain_chunk,
                                    egress_content=self._provenanced_content_for_transport_text(
                                        egress_content,
                                        text=plain_chunk,
                                        source_ref="telegram_adapter:send_message:plain_text_fallback",
                                    ),
                                    parse_mode=None,
                                    reply_to_message_id=reply_to_id,
                                    message_thread_id=effective_thread_id,
                                    **self._link_preview_kwargs(),
                                )
                            else:
                                raise
                        break  # success
                    except _NetErr as send_err:
                        # BadRequest is a subclass of NetworkError in
                        # python-telegram-bot but represents permanent errors
                        # (not transient network issues). Detect and handle
                        # specific cases instead of blindly retrying.
                        if _BadReq and isinstance(send_err, _BadReq):
                            if self._is_thread_not_found_error(send_err) and effective_thread_id is not None:
                                # Thread doesn't exist — retry without
                                # message_thread_id so the message still
                                # reaches the chat.
                                logger.warning(
                                    "[%s] Thread %s not found, retrying without message_thread_id",
                                    self.name, effective_thread_id,
                                )
                                effective_thread_id = None
                                continue
                            err_lower = str(send_err).lower()
                            if "message to be replied not found" in err_lower and reply_to_id is not None:
                                # Original message was deleted before we
                                # could reply — clear reply target and retry
                                # so the response is still delivered.
                                logger.warning(
                                    "[%s] Reply target deleted, retrying without reply_to: %s",
                                    self.name, send_err,
                                )
                                reply_to_id = None
                                continue
                            # Other BadRequest errors are permanent — don't retry
                            raise
                        # TimedOut is also a subclass of NetworkError but
                        # indicates the request may have reached the server —
                        # retrying risks duplicate message delivery.
                        if _TimedOut and isinstance(send_err, _TimedOut):
                            raise
                        if _send_attempt < 2:
                            wait = 2 ** _send_attempt
                            logger.warning("[%s] Network error on send (attempt %d/3), retrying in %ds: %s",
                                           self.name, _send_attempt + 1, wait, send_err)
                            await asyncio.sleep(wait)
                        else:
                            raise
                    except Exception as send_err:
                        retry_after = getattr(send_err, "retry_after", None)
                        if retry_after is not None or "retry after" in str(send_err).lower():
                            if _send_attempt < 2:
                                wait = float(retry_after) if retry_after is not None else 1.0
                                logger.warning(
                                    "[%s] Telegram flood control on send (attempt %d/3), retrying in %.1fs: %s",
                                    self.name,
                                    _send_attempt + 1,
                                    wait,
                                    send_err,
                                )
                                await asyncio.sleep(wait)
                                continue
                        raise
                message_id = _sent_message_id(msg)
                if message_id is not None:
                    message_ids.append(message_id)
                    # One number is one message, whether it is written 900 or 0900.
                    number = message_id.lstrip("0")
                    if (
                        re.fullmatch(r"[0-9]{1,19}", number)
                        and number not in confirmed
                        and str(getattr(msg, "chat_id", None)) == str(chat_id)
                        and _same_words(getattr(msg, "text", None), shown)
                    ):
                        confirmed.append(number)

            return SendResult(
                success=True,
                message_id=message_ids[0] if message_ids else None,
                raw_response={"message_ids": message_ids},
                delivered=(
                    Delivered(str(chat_id), tuple(confirmed), content_text)
                    if len(confirmed) == len(chunks) else None
                ),
            )

        except Exception as e:
            logger.error("[%s] Failed to send Telegram message: %s", self.name, e, exc_info=True)
            # TimedOut means the request may have reached Telegram —
            # mark as non-retryable so _send_with_retry() doesn't re-send.
            _to = locals().get("_TimedOut")
            err_str = str(e).lower()
            is_timeout = (_to and isinstance(e, _to)) or "timed out" in err_str
            return SendResult(success=False, error=str(e), retryable=not is_timeout)

    async def _send_with_retry(
        self,
        chat_id: str,
        content: str,
        reply_to: Optional[str] = None,
        metadata: Any = None,
        max_retries: int = 2,
        base_delay: float = 2.0,
    ) -> SendResult:
        # 2026-09-02 (F3 repair). This site used to assert Maez authorship
        # for EVERY owner reply, including text Maez never wrote: S4
        # boundary templates, error fallbacks, guard replacements. The
        # egress record then said `maez_authored_...` for a sentence the
        # substrate composed — the ledger seam had it right as CANNED and
        # the correct label simply never reached transport.
        #
        # Derived, not guessed: `classify_delivered_text` matches by exact
        # identity against strings this codebase wrote. Anything it does
        # not recognise stays Maez's, which is the safe default — it never
        # strips authorship FROM Maez.
        _origin_class = "maez_authored_owner_third_party_transport"
        try:
            from core.cognition.delivered_origin import (
                classify_delivered_text,
                is_substrate_delivered,
            )

            if is_substrate_delivered(classify_delivered_text(str(content))):
                _origin_class = "substrate_authored_owner_transport"
        except Exception:  # pragma: no cover - never break the send path
            logger.debug("delivered-origin derivation skipped", exc_info=True)
        reviewed_metadata = self._metadata_with_reviewed_origin(
            metadata,
            _origin_class,
        )
        return await super()._send_with_retry(
            chat_id=chat_id,
            content=content,
            reply_to=reply_to,
            metadata=reviewed_metadata,
            max_retries=max_retries,
            base_delay=base_delay,
        )

    async def edit_message(
        self,
        chat_id: str,
        message_id: str,
        content: str,
        *,
        finalize: bool = False,
    ) -> SendResult:
        """Edit a previously sent Telegram message."""
        if not self._bot:
            return SendResult(success=False, error="Not connected")
        try:
            formatted = self.format_message(content)
            try:
                await self._egress_call("edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:edit_message_text",
                    chat_id=int(chat_id),
                    message_id=int(message_id),
                    text=formatted,
                    parse_mode=ParseMode.MARKDOWN_V2,
                )
            except Exception as fmt_err:
                # "Message is not modified" is a no-op, not an error
                if "not modified" in str(fmt_err).lower():
                    return SendResult(success=True, message_id=message_id)
                # Fallback: retry without markdown formatting
                await self._egress_call("edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:edit_message_text",
                    chat_id=int(chat_id),
                    message_id=int(message_id),
                    text=content,
                )
            return SendResult(success=True, message_id=message_id)
        except Exception as e:
            err_str = str(e).lower()
            # "Message is not modified" — content identical, treat as success
            if "not modified" in err_str:
                return SendResult(success=True, message_id=message_id)
            # Message too long — content exceeded 4096 chars (e.g. during
            # streaming).  Truncate and succeed so the stream consumer can
            # split the overflow into a new message instead of dying.
            if "message_too_long" in err_str or "too long" in err_str:
                truncated = _prefix_within_utf16_limit(
                    content, self.MAX_MESSAGE_LENGTH - 20
                ) + "…"
                try:
                    await self._egress_call("edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:edit_message_text",
                        chat_id=int(chat_id),
                        message_id=int(message_id),
                        text=truncated,
                    )
                except Exception:
                    pass  # best-effort truncation
                return SendResult(success=True, message_id=message_id)
            # Flood control / RetryAfter — short waits are retried inline,
            # long waits return a failure immediately so streaming can fall back
            # to a normal final send instead of leaving a truncated partial.
            retry_after = getattr(e, "retry_after", None)
            if retry_after is not None or "retry after" in err_str:
                wait = retry_after if retry_after else 1.0
                logger.warning(
                    "[%s] Telegram flood control, waiting %.1fs",
                    self.name, wait,
                )
                if wait > 5.0:
                    return SendResult(success=False, error=f"flood_control:{wait}")
                await asyncio.sleep(wait)
                try:
                    await self._egress_call("edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:edit_message_text",
                        chat_id=int(chat_id),
                        message_id=int(message_id),
                        text=content,
                    )
                    return SendResult(success=True, message_id=message_id)
                except Exception as retry_err:
                    logger.error(
                        "[%s] Edit retry failed after flood wait: %s",
                        self.name, retry_err,
                    )
                    return SendResult(success=False, error=str(retry_err))
            logger.error(
                "[%s] Failed to edit Telegram message %s: %s",
                self.name,
                message_id,
                e,
                exc_info=True,
            )
            return SendResult(success=False, error=str(e))

    async def send_update_prompt(
        self, chat_id: str, prompt: str, default: str = "",
        session_key: str = "",
    ) -> SendResult:
        """Send an inline-keyboard update prompt (Yes / No buttons).

        Used by the gateway ``/update`` watcher when ``hermes update --gateway``
        needs user input (stash restore, config migration).
        """
        if not self._bot:
            return SendResult(success=False, error="Not connected")
        try:
            default_hint = f" (default: {default})" if default else ""
            text = f"⚕ *Update needs your input:*\n\n{prompt}{default_hint}"
            egress_content = self._telegram_content_from_parts(
                "telegram_adapter:update_prompt",
                [
                    ("system_bounded_query", "⚕ *Update needs your input:*\n\n", "label"),
                    ("owner_message_context", prompt, "prompt"),
                    ("system_bounded_query", default_hint, "default_hint"),
                ],
            )
            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✓ Yes", callback_data="update_prompt:y"),
                    InlineKeyboardButton("✗ No", callback_data="update_prompt:n"),
                ]
            ])
            msg = await self._egress_call("send_message", message_kind="text", source_ref="telegram_adapter:send_message",
                chat_id=int(chat_id),
                text=text,
                egress_content=egress_content,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=keyboard,
                **self._link_preview_kwargs(),
            )
            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            logger.warning("[%s] send_update_prompt failed: %s", self.name, e)
            return SendResult(success=False, error=str(e))

    async def send_exec_approval(
        self, chat_id: str, command: str, session_key: str,
        description: str = "dangerous command",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SendResult:
        """Send an inline-keyboard approval prompt with interactive buttons.

        The buttons call ``resolve_gateway_approval()`` to unblock the waiting
        agent thread — same mechanism as the text ``/approve`` flow.
        """
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        try:
            cmd_preview = command[:3800] + "..." if len(command) > 3800 else command
            text = (
                f"⚠️ <b>Command Approval Required</b>\n\n"
                f"<pre>{_html.escape(cmd_preview)}</pre>\n\n"
                f"Reason: {_html.escape(description)}"
            )
            egress_content = self._telegram_content_from_parts(
                "telegram_adapter:exec_approval",
                [
                    (
                        "system_bounded_query",
                        "⚠️ <b>Command Approval Required</b>\n\n<pre>",
                        "header",
                    ),
                    ("owner_message_context", _html.escape(cmd_preview), "command"),
                    ("system_bounded_query", "</pre>\n\nReason: ", "reason_label"),
                    ("owner_message_context", _html.escape(description), "reason"),
                ],
            )

            # Resolve thread context for thread replies
            thread_id = self._metadata_thread_id(metadata)

            # We'll use the message_id as part of callback_data to look up session_key
            # Send a placeholder first, then update — or use a counter.
            # Simpler: use a monotonic counter to generate short IDs.
            import itertools
            if not hasattr(self, "_approval_counter"):
                self._approval_counter = itertools.count(1)
            approval_id = next(self._approval_counter)

            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✅ Allow Once", callback_data=f"ea:once:{approval_id}"),
                    InlineKeyboardButton("✅ Session", callback_data=f"ea:session:{approval_id}"),
                ],
                [
                    InlineKeyboardButton("✅ Always", callback_data=f"ea:always:{approval_id}"),
                    InlineKeyboardButton("❌ Deny", callback_data=f"ea:deny:{approval_id}"),
                ],
            ])

            kwargs: Dict[str, Any] = {
                "chat_id": int(chat_id),
                "text": text,
                "parse_mode": ParseMode.HTML,
                "reply_markup": keyboard,
                **self._link_preview_kwargs(),
            }
            message_thread_id = self._message_thread_id_for_send(thread_id)
            if message_thread_id is not None:
                kwargs["message_thread_id"] = message_thread_id

            msg = await self._egress_call(
                "send_message",
                message_kind="text",
                source_ref="telegram_adapter:send_message",
                egress_content=egress_content,
                **kwargs,
            )

            # Store session_key keyed by approval_id for the callback handler
            self._approval_state[approval_id] = session_key

            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            logger.warning("[%s] send_exec_approval failed: %s", self.name, e)
            return SendResult(success=False, error=str(e))

    async def send_model_picker(
        self,
        chat_id: str,
        providers: list,
        current_model: str,
        current_provider: str,
        session_key: str,
        on_model_selected,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SendResult:
        """Send an interactive inline-keyboard model picker.

        Two-step drill-down: provider selection → model selection.
        Edits the same message in-place as the user navigates.
        """
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        try:
            from skills.surface._gateway_stubs import get_label
        except ImportError:
            def get_label(slug):
                return slug

        try:
            # Build provider buttons — 2 per row
            buttons: list = []
            for p in providers:
                count = p.get("total_models", len(p.get("models", [])))
                label = f"{p['name']} ({count})"
                if p.get("is_current"):
                    label = f"✓ {label}"
                # Compact callback data: mp:<slug>  (max 64 bytes)
                buttons.append(
                    InlineKeyboardButton(label, callback_data=f"mp:{p['slug']}")
                )

            rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
            rows.append([InlineKeyboardButton("✗ Cancel", callback_data="mx")])
            keyboard = InlineKeyboardMarkup(rows)

            provider_label = get_label(current_provider)
            text = (
                f"⚙ *Model Configuration*\n\n"
                f"Current model: `{current_model or 'unknown'}`\n"
                f"Provider: {provider_label}\n\n"
                f"Select a provider:"
            )
            egress_content = self._telegram_content_from_parts(
                "telegram_adapter:model_picker",
                [
                    ("system_bounded_query", "⚙ *Model Configuration*\n\nCurrent model: `", "header"),
                    ("tool_result_public", current_model or "unknown", "current_model"),
                    ("system_bounded_query", "`\nProvider: ", "provider_label"),
                    ("tool_result_public", provider_label, "current_provider"),
                    ("system_bounded_query", "\n\nSelect a provider:", "footer"),
                ],
            )

            thread_id = metadata.get("thread_id") if metadata else None
            msg = await self._egress_call("send_message", message_kind="text", source_ref="telegram_adapter:send_message",
                chat_id=int(chat_id),
                text=text,
                egress_content=egress_content,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=keyboard,
                message_thread_id=int(thread_id) if thread_id else None,
                **self._link_preview_kwargs(),
            )

            # Store picker state keyed by chat_id
            self._model_picker_state[str(chat_id)] = {
                "msg_id": msg.message_id,
                "providers": providers,
                "session_key": session_key,
                "on_model_selected": on_model_selected,
                "current_model": current_model,
                "current_provider": current_provider,
            }

            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            logger.warning("[%s] send_model_picker failed: %s", self.name, e)
            return SendResult(success=False, error=str(e))

    _MODEL_PAGE_SIZE = 8

    def _build_model_keyboard(self, models: list, page: int) -> tuple:
        """Build paginated model buttons. Returns (keyboard, page_info_text)."""
        page_size = self._MODEL_PAGE_SIZE
        total = len(models)
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = max(0, min(page, total_pages - 1))

        start = page * page_size
        end = min(start + page_size, total)
        page_models = models[start:end]

        buttons: list = []
        for i, model_id in enumerate(page_models):
            abs_idx = start + i
            short = model_id.split("/")[-1] if "/" in model_id else model_id
            if len(short) > 38:
                short = short[:35] + "..."
            buttons.append(
                InlineKeyboardButton(short, callback_data=f"mm:{abs_idx}")
            )

        rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]

        # Pagination row (if needed)
        if total_pages > 1:
            nav: list = []
            if page > 0:
                nav.append(InlineKeyboardButton("◀ Prev", callback_data=f"mg:{page - 1}"))
            nav.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="mx:noop"))
            if page < total_pages - 1:
                nav.append(InlineKeyboardButton("Next ▶", callback_data=f"mg:{page + 1}"))
            rows.append(nav)

        rows.append([
            InlineKeyboardButton("◀ Back", callback_data="mb"),
            InlineKeyboardButton("✗ Cancel", callback_data="mx"),
        ])

        page_info = f" ({start + 1}–{end} of {total})" if total_pages > 1 else ""
        return InlineKeyboardMarkup(rows), page_info

    async def _handle_model_picker_callback(
        self, query, data: str, chat_id: str
    ) -> None:
        """Handle model picker inline keyboard callbacks (mp:/mm:/mb:/mx:/mg:)."""
        state = self._model_picker_state.get(chat_id)
        if not state:
            await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="Picker expired — use /model again.")
            return

        try:
            from skills.surface._gateway_stubs import get_label
        except ImportError:
            def get_label(slug):
                return slug

        if data.startswith("mp:"):
            # --- Provider selected: show model buttons (page 0) ---
            provider_slug = data[3:]
            provider = next(
                (p for p in state["providers"] if p["slug"] == provider_slug),
                None,
            )
            if not provider:
                await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="Provider not found.")
                return

            models = provider.get("models", [])
            state["selected_provider"] = provider_slug
            state["selected_provider_name"] = provider.get("name", provider_slug)
            state["model_list"] = models
            state["model_page"] = 0

            keyboard, page_info = self._build_model_keyboard(models, 0)

            pname = provider.get("name", provider_slug)
            total = provider.get("total_models", len(models))
            shown = len(models)
            extra = f"\n_{total - shown} more available — type `/model <name>` directly_" if total > shown else ""

            await self._egress_query_call(query, "edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:query_edit_message_text",
                text=(
                    f"⚙ *Model Configuration*\n\n"
                    f"Provider: *{pname}*{page_info}\n"
                    f"Select a model:{extra}"
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=keyboard,
            )
            await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", )

        elif data.startswith("mg:"):
            # --- Page navigation ---
            try:
                page = int(data[3:])
            except ValueError:
                await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="Invalid page.")
                return

            models = state.get("model_list", [])
            state["model_page"] = page

            keyboard, page_info = self._build_model_keyboard(models, page)

            pname = state.get("selected_provider_name", "")
            provider_slug = state.get("selected_provider", "")
            provider = next(
                (p for p in state["providers"] if p["slug"] == provider_slug),
                None,
            )
            total = provider.get("total_models", len(models)) if provider else len(models)
            shown = len(models)
            extra = f"\n_{total - shown} more available — type `/model <name>` directly_" if total > shown else ""

            await self._egress_query_call(query, "edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:query_edit_message_text",
                text=(
                    f"⚙ *Model Configuration*\n\n"
                    f"Provider: *{pname}*{page_info}\n"
                    f"Select a model:{extra}"
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=keyboard,
            )
            await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", )

        elif data.startswith("mm:"):
            # --- Model selected: perform the switch ---
            try:
                idx = int(data[3:])
            except ValueError:
                await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="Invalid selection.")
                return

            model_list = state.get("model_list", [])
            if idx < 0 or idx >= len(model_list):
                await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="Invalid model index.")
                return

            model_id = model_list[idx]
            provider_slug = state.get("selected_provider", "")
            callback = state.get("on_model_selected")

            if not callback:
                await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="Picker expired.")
                return

            try:
                result_text = await callback(chat_id, model_id, provider_slug)
            except Exception as exc:
                logger.error("Model picker switch failed: %s", exc)
                result_text = f"Error switching model: {exc}"

            # Edit message to show confirmation, remove buttons
            try:
                await self._egress_query_call(query, "edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:query_edit_message_text",
                    text=result_text,
                    parse_mode=ParseMode.MARKDOWN,
                    reply_markup=None,
                )
            except Exception:
                # Markdown parse failure — retry as plain text
                try:
                    await self._egress_query_call(query, "edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:query_edit_message_text",
                        text=result_text,
                        parse_mode=None,
                        reply_markup=None,
                    )
                except Exception:
                    pass
            await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="Model switched!")

            # Clean up state
            self._model_picker_state.pop(chat_id, None)

        elif data == "mb":
            # --- Back to provider list ---
            buttons = []
            for p in state["providers"]:
                count = p.get("total_models", len(p.get("models", [])))
                label = f"{p['name']} ({count})"
                if p.get("is_current"):
                    label = f"✓ {label}"
                buttons.append(
                    InlineKeyboardButton(label, callback_data=f"mp:{p['slug']}")
                )

            rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
            rows.append([InlineKeyboardButton("✗ Cancel", callback_data="mx")])
            keyboard = InlineKeyboardMarkup(rows)

            try:
                provider_label = get_label(state["current_provider"])
            except Exception:
                provider_label = state["current_provider"]

            await self._egress_query_call(query, "edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:query_edit_message_text",
                text=(
                    f"⚙ *Model Configuration*\n\n"
                    f"Current model: `{state['current_model'] or 'unknown'}`\n"
                    f"Provider: {provider_label}\n\n"
                    f"Select a provider:"
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=keyboard,
            )
            await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", )

        elif data == "mx":
            # --- Cancel ---
            self._model_picker_state.pop(chat_id, None)
            await self._egress_query_call(query, "edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:query_edit_message_text",
                text="Model selection cancelled.",
                reply_markup=None,
            )
            await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", )

        else:
            # Catch-all (e.g. page counter button "mx:noop")
            await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", )

    async def _handle_callback_query(
        self, update: "Update", context: "ContextTypes.DEFAULT_TYPE"
    ) -> None:
        """Handle inline keyboard button clicks."""
        if await self._attended_ingress(update):
            return
        query = update.callback_query
        if not query or not query.data:
            return
        data = query.data

        # --- Model picker callbacks ---
        if data.startswith(("mp:", "mm:", "mb", "mx", "mg:")):
            chat_id = str(query.message.chat_id) if query.message else None
            if chat_id:
                await self._handle_model_picker_callback(query, data, chat_id)
            return

        # --- Exec approval callbacks (ea:choice:id) ---
        if data.startswith("ea:"):
            parts = data.split(":", 2)
            if len(parts) == 3:
                choice = parts[1]  # once, session, always, deny
                try:
                    approval_id = int(parts[2])
                except (ValueError, IndexError):
                    await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="Invalid approval data.")
                    return

                # Only authorized users may click approval buttons.
                caller_id = str(getattr(query.from_user, "id", ""))
                if not self._is_callback_user_authorized(caller_id):
                    await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="⛔ You are not authorized to approve commands.")
                    return

                session_key = self._approval_state.pop(approval_id, None)
                if not session_key:
                    await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="This approval has already been resolved.")
                    return

                # Map choice to human-readable label
                label_map = {
                    "once": "✅ Approved once",
                    "session": "✅ Approved for session",
                    "always": "✅ Approved permanently",
                    "deny": "❌ Denied",
                }
                user_display = getattr(query.from_user, "first_name", "User")
                label = label_map.get(choice, "Resolved")

                await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text=label)

                # Edit message to show decision, remove buttons
                try:
                    await self._egress_query_call(query, "edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:query_edit_message_text",
                        text=f"{label} by {user_display}",
                        parse_mode=ParseMode.MARKDOWN,
                        reply_markup=None,
                    )
                except Exception:
                    pass  # non-fatal if edit fails

                # Resolve the approval — unblocks the agent thread
                try:
                    from tools.approval import resolve_gateway_approval
                    count = resolve_gateway_approval(session_key, choice)
                    logger.info(
                        "Telegram button resolved %d approval(s) for session %s (choice=%s, user=%s)",
                        count, session_key, choice, user_display,
                    )
                except Exception as exc:
                    logger.error("Failed to resolve gateway approval from Telegram button: %s", exc)
            return

        # --- Update prompt callbacks ---
        if not data.startswith("update_prompt:"):
            return
        answer = data.split(":", 1)[1]  # "y" or "n"
        caller_id = str(getattr(query.from_user, "id", ""))
        if not self._is_callback_user_authorized(caller_id):
            await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text="⛔ You are not authorized to answer update prompts.")
            return
        await self._egress_query_call(query, "answer", message_kind="callback_answer", source_ref="telegram_adapter:callback_answer", text=f"Sent '{answer}' to the update process.")
        # Edit the message to show the choice and remove buttons
        label = "Yes" if answer == "y" else "No"
        try:
            await self._egress_query_call(query, "edit_message_text", message_kind="edit_text", source_ref="telegram_adapter:query_edit_message_text",
                text=f"⚕ Update prompt answered: *{label}*",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=None,
            )
        except Exception:
            pass  # non-fatal if edit fails
        # Write the response file
        try:
            from skills.surface._gateway_stubs import get_hermes_home
            home = get_hermes_home()
            response_path = home / ".update_response"
            tmp = response_path.with_suffix(".tmp")
            tmp.write_text(answer)
            tmp.replace(response_path)
            logger.info("Telegram update prompt answered '%s' by user %s",
                        answer, getattr(query.from_user, "id", "unknown"))
        except Exception as exc:
            logger.error("Failed to write update response from callback: %s", exc)

    def _missing_media_path_error(self, label: str, path: str) -> str:
        """Build an actionable file-not-found error for gateway MEDIA delivery.

        Paths like /workspace/... or /output/... often only exist inside the
        Docker sandbox, while the gateway process runs on the host.
        """
        error = f"{label} file not found: {path}"
        if path.startswith(("/workspace/", "/output/", "/outputs/")):
            error += (
                " (path may only exist inside the Docker sandbox. "
                "Bind-mount a host directory and emit the host-visible "
                "path in MEDIA: for gateway file delivery.)"
            )
        return error

    async def send_voice(
        self,
        chat_id: str,
        audio_path: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> SendResult:
        """Send audio as a native Telegram voice message or audio file."""
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        try:
            import os
            if not os.path.exists(audio_path):
                return SendResult(success=False, error=self._missing_media_path_error("Audio", audio_path))

            with open(audio_path, "rb") as audio_file:
                # .ogg files -> send as voice (round playable bubble)
                if audio_path.endswith((".ogg", ".opus")):
                    _voice_thread = self._metadata_thread_id(metadata)
                    msg = await self._egress_call("send_voice", message_kind="voice", source_ref="telegram_adapter:send_voice",
                        chat_id=int(chat_id),
                        voice=audio_file,
                        caption=caption[:1024] if caption else None,
                        reply_to_message_id=int(reply_to) if reply_to else None,
                        message_thread_id=self._message_thread_id_for_send(_voice_thread),
                    )
                else:
                    # .mp3 and others -> send as audio file
                    _audio_thread = self._metadata_thread_id(metadata)
                    msg = await self._egress_call("send_audio", message_kind="audio", source_ref="telegram_adapter:send_audio",
                        chat_id=int(chat_id),
                        audio=audio_file,
                        caption=caption[:1024] if caption else None,
                        reply_to_message_id=int(reply_to) if reply_to else None,
                        message_thread_id=self._message_thread_id_for_send(_audio_thread),
                    )
            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            logger.error(
                "[%s] Failed to send Telegram voice/audio; base raw-text fallback disabled: %s",
                self.name,
                e,
                exc_info=True,
            )
            return SendResult(success=False, error=str(e))

    async def send_image_file(
        self,
        chat_id: str,
        image_path: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> SendResult:
        """Send a local image file natively as a Telegram photo."""
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        try:
            import os
            if not os.path.exists(image_path):
                return SendResult(success=False, error=self._missing_media_path_error("Image", image_path))

            _thread = self._metadata_thread_id(metadata)
            with open(image_path, "rb") as image_file:
                msg = await self._egress_call("send_photo", message_kind="photo", source_ref="telegram_adapter:send_photo",
                    chat_id=int(chat_id),
                    photo=image_file,
                    caption=caption[:1024] if caption else None,
                    reply_to_message_id=int(reply_to) if reply_to else None,
                    message_thread_id=self._message_thread_id_for_send(_thread),
                )
            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            logger.error(
                "[%s] Failed to send Telegram local image; base raw-text fallback disabled: %s",
                self.name,
                e,
                exc_info=True,
            )
            return SendResult(success=False, error=str(e))

    async def send_document(
        self,
        chat_id: str,
        file_path: str,
        caption: Optional[str] = None,
        file_name: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> SendResult:
        """Send a document/file natively as a Telegram file attachment."""
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        try:
            if not os.path.exists(file_path):
                return SendResult(success=False, error=self._missing_media_path_error("File", file_path))

            display_name = file_name or os.path.basename(file_path)
            _thread = self._metadata_thread_id(metadata)

            with open(file_path, "rb") as f:
                msg = await self._egress_call("send_document", message_kind="document", source_ref="telegram_adapter:send_document",
                    chat_id=int(chat_id),
                    document=f,
                    filename=display_name,
                    caption=caption[:1024] if caption else None,
                    reply_to_message_id=int(reply_to) if reply_to else None,
                    message_thread_id=self._message_thread_id_for_send(_thread),
                )
            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            print(f"[{self.name}] Failed to send document: {e}")
            return SendResult(success=False, error=str(e))

    async def send_video(
        self,
        chat_id: str,
        video_path: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> SendResult:
        """Send a video natively as a Telegram video message."""
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        try:
            if not os.path.exists(video_path):
                return SendResult(success=False, error=self._missing_media_path_error("Video", video_path))

            _thread = self._metadata_thread_id(metadata)
            with open(video_path, "rb") as f:
                msg = await self._egress_call("send_video", message_kind="video", source_ref="telegram_adapter:send_video",
                    chat_id=int(chat_id),
                    video=f,
                    caption=caption[:1024] if caption else None,
                    reply_to_message_id=int(reply_to) if reply_to else None,
                    message_thread_id=self._message_thread_id_for_send(_thread),
                )
            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            print(f"[{self.name}] Failed to send video: {e}")
            return SendResult(success=False, error=str(e))

    async def send_image(
        self,
        chat_id: str,
        image_url: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SendResult:
        """Send an image natively as a Telegram photo.

        Tries URL-based send first (fast, works for <5MB images).
        Falls back to downloading and uploading as file (supports up to 10MB).
        """
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        from tools.url_safety import is_safe_url
        if not is_safe_url(image_url):
            logger.warning("[%s] Blocked unsafe image URL (SSRF protection)", self.name)
            return SendResult(success=False, error="unsafe image URL blocked")

        try:
            # Telegram can send photos directly from URLs (up to ~5MB)
            _photo_thread = self._metadata_thread_id(metadata)
            msg = await self._egress_call("send_photo", message_kind="photo", source_ref="telegram_adapter:send_photo",
                chat_id=int(chat_id),
                photo=image_url,
                caption=caption[:1024] if caption else None,  # Telegram caption limit
                reply_to_message_id=int(reply_to) if reply_to else None,
                message_thread_id=self._message_thread_id_for_send(_photo_thread),
            )
            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            logger.warning(
                "[%s] URL-based send_photo failed; direct URL download fallback "
                "is disabled by Telegram chokepoint v1: %s",
                self.name,
                e,
                exc_info=True,
            )
            # Do not fetch the URL from Maez-side code here. External HTTP
            # fetching belongs to the future action_engine_external_fetch gate.
            return SendResult(success=False, error=str(e))

    async def send_animation(
        self,
        chat_id: str,
        animation_url: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SendResult:
        """Send an animated GIF natively as a Telegram animation (auto-plays inline)."""
        if not self._bot:
            return SendResult(success=False, error="Not connected")

        try:
            _anim_thread = self._metadata_thread_id(metadata)
            msg = await self._egress_call("send_animation", message_kind="animation", source_ref="telegram_adapter:send_animation",
                chat_id=int(chat_id),
                animation=animation_url,
                caption=caption[:1024] if caption else None,
                reply_to_message_id=int(reply_to) if reply_to else None,
                message_thread_id=self._message_thread_id_for_send(_anim_thread),
            )
            return SendResult(success=True, message_id=_sent_message_id(msg))
        except Exception as e:
            logger.error(
                "[%s] Failed to send Telegram animation, falling back to photo: %s",
                self.name,
                e,
                exc_info=True,
            )
            # Fallback: try as a regular photo
            return await self.send_image(chat_id, animation_url, caption, reply_to)

    async def send_typing(self, chat_id: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        """Send typing indicator."""
        if self._bot:
            try:
                _typing_thread = self._metadata_thread_id(metadata)
                message_thread_id = self._message_thread_id_for_typing(_typing_thread)
                try:
                    await self._egress_call("send_chat_action", message_kind="typing", source_ref="telegram_adapter:send_chat_action",
                        chat_id=int(chat_id),
                        action="typing",
                        message_thread_id=message_thread_id,
                    )
                except Exception as e:
                    if message_thread_id is not None and self._is_thread_not_found_error(e):
                        await self._egress_call("send_chat_action", message_kind="typing", source_ref="telegram_adapter:send_chat_action",
                            chat_id=int(chat_id),
                            action="typing",
                            message_thread_id=None,
                        )
                    else:
                        raise
            except Exception as e:
                # Typing failures are non-fatal; log at debug level only.
                logger.debug(
                    "[%s] Failed to send Telegram typing indicator: %s",
                    self.name,
                    e,
                    exc_info=True,
                )

    async def get_chat_info(self, chat_id: str) -> Dict[str, Any]:
        """Get information about a Telegram chat."""
        if not self._bot:
            return {"name": "Unknown", "type": "dm"}

        try:
            chat = await self._bot.get_chat(int(chat_id))

            chat_type = "dm"
            if chat.type == ChatType.GROUP:
                chat_type = "group"
            elif chat.type == ChatType.SUPERGROUP:
                chat_type = "group"
                if chat.is_forum:
                    chat_type = "forum"
            elif chat.type == ChatType.CHANNEL:
                chat_type = "channel"

            return {
                "name": chat.title or chat.full_name or str(chat_id),
                "type": chat_type,
                "username": chat.username,
                "is_forum": getattr(chat, "is_forum", False),
            }
        except Exception as e:
            logger.error(
                "[%s] Failed to get Telegram chat info for %s: %s",
                self.name,
                chat_id,
                e,
                exc_info=True,
            )
            return {"name": str(chat_id), "type": "dm", "error": str(e)}

    def format_message(self, content: str) -> str:
        """
        Convert standard markdown to Telegram MarkdownV2 format.

        Protected regions (code blocks, inline code) are extracted first so
        their contents are never modified.  Standard markdown constructs
        (headers, bold, italic, links) are translated to MarkdownV2 syntax,
        and all remaining special characters are escaped.
        """
        if not content:
            return content

        placeholders: dict = {}
        counter = [0]

        def _ph(value: str) -> str:
            """Stash *value* behind a placeholder token that survives escaping."""
            key = f"\x00PH{counter[0]}\x00"
            counter[0] += 1
            placeholders[key] = value
            return key

        text = content

        # 0) Pre-wrap GFM-style pipe tables in ``` fences.  Telegram can't
        #    render tables natively, but fenced code blocks render as
        #    monospace preformatted text with columns intact.  The wrapped
        #    tables then flow through step (1) below as protected regions.
        text = _wrap_markdown_tables(text)

        # 1) Protect fenced code blocks (``` ... ```)
        #    Per MarkdownV2 spec, \ and ` inside pre/code must be escaped.
        def _protect_fenced(m):
            raw = m.group(0)
            # Split off opening ``` (with optional language) and closing ```
            open_end = raw.index('\n') + 1 if '\n' in raw[3:] else 3
            opening = raw[:open_end]
            body_and_close = raw[open_end:]
            body = body_and_close[:-3]
            body = body.replace('\\', '\\\\').replace('`', '\\`')
            return _ph(opening + body + '```')

        text = re.sub(
            r'(```(?:[^\n]*\n)?[\s\S]*?```)',
            _protect_fenced,
            text,
        )

        # 2) Protect inline code (`...`)
        #    Escape \ inside inline code per MarkdownV2 spec.
        text = re.sub(
            r'(`[^`]+`)',
            lambda m: _ph(m.group(0).replace('\\', '\\\\')),
            text,
        )

        # 3) Convert markdown links – escape the display text; inside the URL
        #    only ')' and '\' need escaping per the MarkdownV2 spec.
        def _convert_link(m):
            display = _escape_mdv2(m.group(1))
            url = m.group(2).replace('\\', '\\\\').replace(')', '\\)')
            return _ph(f'[{display}]({url})')

        text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', _convert_link, text)

        # 4) Convert markdown headers (## Title) → bold *Title*
        def _convert_header(m):
            inner = m.group(1).strip()
            # Strip redundant bold markers that may appear inside a header
            inner = re.sub(r'\*\*(.+?)\*\*', r'\1', inner)
            return _ph(f'*{_escape_mdv2(inner)}*')

        text = re.sub(
            r'^#{1,6}\s+(.+)$', _convert_header, text, flags=re.MULTILINE
        )

        # 5) Convert bold: **text** → *text* (MarkdownV2 bold)
        text = re.sub(
            r'\*\*(.+?)\*\*',
            lambda m: _ph(f'*{_escape_mdv2(m.group(1))}*'),
            text,
        )

        # 6) Convert italic: *text* (single asterisk) → _text_ (MarkdownV2 italic)
        #    [^*\n]+ prevents matching across newlines (which would corrupt
        #    bullet lists using * markers and multi-line content).
        text = re.sub(
            r'\*([^*\n]+)\*',
            lambda m: _ph(f'_{_escape_mdv2(m.group(1))}_'),
            text,
        )

        # 7) Convert strikethrough: ~~text~~ → ~text~ (MarkdownV2)
        text = re.sub(
            r'~~(.+?)~~',
            lambda m: _ph(f'~{_escape_mdv2(m.group(1))}~'),
            text,
        )

        # 8) Convert spoiler: ||text|| → ||text|| (protect from | escaping)
        text = re.sub(
            r'\|\|(.+?)\|\|',
            lambda m: _ph(f'||{_escape_mdv2(m.group(1))}||'),
            text,
        )

        # 9) Convert blockquotes: > at line start → protect > from escaping
        #    Handle both regular blockquotes (> text) and expandable blockquotes
        #    (Telegram MarkdownV2: **> for expandable start, || to end the quote)
        def _convert_blockquote(m):
            prefix = m.group(1)  # >, >>, >>>, **>, or **>> etc.
            content = m.group(2)
            # Check if content ends with || (expandable blockquote end marker)
            # In this case, preserve the trailing || unescaped for Telegram
            if prefix.startswith('**') and content.endswith('||'):
                return _ph(f'{prefix} {_escape_mdv2(content[:-2])}||')
            return _ph(f'{prefix} {_escape_mdv2(content)}')

        text = re.sub(
            r'^((?:\*\*)?>{1,3}) (.+)$',
            _convert_blockquote,
            text,
            flags=re.MULTILINE,
        )

        # 10) Escape remaining special characters in plain text
        text = _escape_mdv2(text)

        # 11) Restore placeholders in reverse insertion order so that
        #    nested references (a placeholder inside another) resolve correctly.
        for key in reversed(list(placeholders.keys())):
            text = text.replace(key, placeholders[key])

        # 12) Safety net: escape unescaped ( ) { } that slipped through
        #     placeholder processing.  Split the text into code/non-code
        #     segments so we never touch content inside ``` or ` spans.
        _code_split = re.split(r'(```[\s\S]*?```|`[^`]+`)', text)
        _safe_parts = []
        for _idx, _seg in enumerate(_code_split):
            if _idx % 2 == 1:
                # Inside code span/block — leave untouched
                _safe_parts.append(_seg)
            else:
                # Outside code — escape bare ( ) { }
                def _esc_bare(m, _seg=_seg):
                    s = m.start()
                    ch = m.group(0)
                    # Already escaped
                    if s > 0 and _seg[s - 1] == '\\':
                        return ch
                    # ( that opens a MarkdownV2 link [text](url)
                    if ch == '(' and s > 0 and _seg[s - 1] == ']':
                        return ch
                    # ) that closes a link URL
                    if ch == ')':
                        before = _seg[:s]
                        if '](http' in before or '](' in before:
                            # Check depth
                            depth = 0
                            for j in range(s - 1, max(s - 2000, -1), -1):
                                if _seg[j] == '(':
                                    depth -= 1
                                    if depth < 0:
                                        if j > 0 and _seg[j - 1] == ']':
                                            return ch
                                        break
                                elif _seg[j] == ')':
                                    depth += 1
                    return '\\' + ch
                _safe_parts.append(re.sub(r'[(){}]', _esc_bare, _seg))
        text = ''.join(_safe_parts)

        return text

    # ── Group mention gating ──────────────────────────────────────────────

    def _telegram_require_mention(self) -> bool:
        """Return whether group chats should require an explicit bot trigger."""
        configured = self.config.extra.get("require_mention")
        if configured is not None:
            if isinstance(configured, str):
                return configured.lower() in ("true", "1", "yes", "on")
            return bool(configured)
        return os.getenv("TELEGRAM_REQUIRE_MENTION", "false").lower() in ("true", "1", "yes", "on")

    def _telegram_free_response_chats(self) -> set[str]:
        raw = self.config.extra.get("free_response_chats")
        if raw is None:
            raw = os.getenv("TELEGRAM_FREE_RESPONSE_CHATS", "")
        if isinstance(raw, list):
            return {str(part).strip() for part in raw if str(part).strip()}
        return {part.strip() for part in str(raw).split(",") if part.strip()}

    def _telegram_ignored_threads(self) -> set[int]:
        raw = self.config.extra.get("ignored_threads")
        if raw is None:
            raw = os.getenv("TELEGRAM_IGNORED_THREADS", "")

        if isinstance(raw, list):
            values = raw
        else:
            values = str(raw).split(",")

        ignored: set[int] = set()
        for value in values:
            text = str(value).strip()
            if not text:
                continue
            try:
                ignored.add(int(text))
            except (TypeError, ValueError):
                logger.warning("[%s] Ignoring invalid Telegram thread id: %r", self.name, value)
        return ignored

    def _compile_mention_patterns(self) -> List[re.Pattern]:
        """Compile optional regex wake-word patterns for group triggers."""
        patterns = self.config.extra.get("mention_patterns")
        if patterns is None:
            raw = os.getenv("TELEGRAM_MENTION_PATTERNS", "").strip()
            if raw:
                try:
                    loaded = json.loads(raw)
                except Exception:
                    loaded = [part.strip() for part in raw.splitlines() if part.strip()]
                    if not loaded:
                        loaded = [part.strip() for part in raw.split(",") if part.strip()]
                patterns = loaded

        if patterns is None:
            return []
        if isinstance(patterns, str):
            patterns = [patterns]
        if not isinstance(patterns, list):
            logger.warning(
                "[%s] telegram mention_patterns must be a list or string; got %s",
                self.name,
                type(patterns).__name__,
            )
            return []

        compiled: List[re.Pattern] = []
        for pattern in patterns:
            if not isinstance(pattern, str) or not pattern.strip():
                continue
            try:
                compiled.append(re.compile(pattern, re.IGNORECASE))
            except re.error as exc:
                logger.warning("[%s] Invalid Telegram mention pattern %r: %s", self.name, pattern, exc)
        if compiled:
            logger.info("[%s] Loaded %d Telegram mention pattern(s)", self.name, len(compiled))
        return compiled

    def _is_group_chat(self, message: Message) -> bool:
        chat = getattr(message, "chat", None)
        if not chat:
            return False
        chat_type = str(getattr(chat, "type", "")).split(".")[-1].lower()
        return chat_type in ("group", "supergroup")

    def _is_reply_to_bot(self, message: Message) -> bool:
        if not self._bot or not getattr(message, "reply_to_message", None):
            return False
        reply_user = getattr(message.reply_to_message, "from_user", None)
        return bool(reply_user and getattr(reply_user, "id", None) == getattr(self._bot, "id", None))

    def _message_mentions_bot(self, message: Message) -> bool:
        if not self._bot:
            return False

        bot_username = (getattr(self._bot, "username", None) or "").lstrip("@").lower()
        bot_id = getattr(self._bot, "id", None)
        expected = f"@{bot_username}" if bot_username else None

        def _iter_sources():
            yield getattr(message, "text", None) or "", getattr(message, "entities", None) or []
            yield getattr(message, "caption", None) or "", getattr(message, "caption_entities", None) or []

        # Telegram parses mentions server-side and emits MessageEntity objects
        # (type=mention for @username, type=text_mention for @FirstName targeting
        # a user without a public username). Only those entities are authoritative —
        # raw substring matches like "foo@hermes_bot.example" are not mentions
        # (bug #12545). Entities also correctly handle @handles inside URLs, code
        # blocks, and quoted text, where a regex scan would over-match.
        for source_text, entities in _iter_sources():
            for entity in entities:
                entity_type = str(getattr(entity, "type", "")).split(".")[-1].lower()
                if entity_type == "mention" and expected:
                    offset = int(getattr(entity, "offset", -1))
                    length = int(getattr(entity, "length", 0))
                    if offset < 0 or length <= 0:
                        continue
                    if source_text[offset:offset + length].strip().lower() == expected:
                        return True
                elif entity_type == "text_mention":
                    user = getattr(entity, "user", None)
                    if user and getattr(user, "id", None) == bot_id:
                        return True
        return False

    def _message_matches_mention_patterns(self, message: Message) -> bool:
        if not self._mention_patterns:
            return False
        for candidate in (getattr(message, "text", None), getattr(message, "caption", None)):
            if not candidate:
                continue
            for pattern in self._mention_patterns:
                if pattern.search(candidate):
                    return True
        return False

    def _clean_bot_trigger_text(self, text: Optional[str]) -> Optional[str]:
        if not text or not self._bot or not getattr(self._bot, "username", None):
            return text
        username = re.escape(self._bot.username)
        cleaned = re.sub(rf"(?i)@{username}\b[,:\-]*\s*", "", text).strip()
        return cleaned or text

    def _should_process_message(self, message: Message, *, is_command: bool = False) -> bool:
        """Apply Telegram group trigger rules.

        DMs remain unrestricted. Group/supergroup messages are accepted when:
        - the chat is explicitly allowlisted in ``free_response_chats``
        - ``require_mention`` is disabled
        - the message is a command
        - the message replies to the bot
        - the bot is @mentioned
        - the text/caption matches a configured regex wake-word pattern
        """
        if not self._is_group_chat(message):
            return True
        thread_id = getattr(message, "message_thread_id", None)
        if thread_id is not None:
            try:
                if int(thread_id) in self._telegram_ignored_threads():
                    return False
            except (TypeError, ValueError):
                logger.warning("[%s] Ignoring non-numeric Telegram message_thread_id: %r", self.name, thread_id)
        if str(getattr(getattr(message, "chat", None), "id", "")) in self._telegram_free_response_chats():
            return True
        if not self._telegram_require_mention():
            return True
        if is_command:
            return True
        if self._is_reply_to_bot(message):
            return True
        if self._message_mentions_bot(message):
            return True
        return self._message_matches_mention_patterns(message)

    async def _attended_ingress(self, update):
        trial = getattr(self, "_attended_trial", None)
        fields = ("message", "edited_message", "channel_post", "edited_channel_post",
                  "business_message", "edited_business_message")
        messages = [getattr(update, field, None) for field in fields]
        texts = [getattr(msg, field, None) for msg in messages for field in ("text", "caption")]
        texts.append(getattr(getattr(update, "callback_query", None), "data", None))
        if any(type(text) is str and text.lstrip()[:11].lower() == "/maez_learn" for text in texts):
            try:
                if trial is not None:
                    bridge = getattr(self, "_public_publisher_telegram", None)
                    if bridge is None:
                        from core.learning.public_publisher.telegram_owner import bind
                        self._public_publisher_telegram = bridge = bind(self, trial)
                    await bridge.handle(update)
            except Exception:
                # Never route reserved publisher commands into ordinary cognition.
                pass
            return True
        if trial is None:
            text = getattr(getattr(update, "message", None), "text", None)
            # Unavailable optional bridge: leave ordinary chat/buttons alone,
            # but never send reserved trial commands into normal cognition.
            return bool(type(text) is str and text.split()
                        and text.split()[0].lower().startswith("/maez_trial"))
        try:
            return await trial.handle(update)
        except Exception:
            # Never leak input/exception text or fall through into an ordinary
            # model/tool call after ambiguous trial ingress.
            await trial._halt()
            return True

    async def _attended_send_once(self, chat_id, text, *, model_reply=False, publisher=False):
        source = ("telegram_adapter:public_publisher_owner_control" if publisher
                  else "telegram_adapter:attended_owner_trial")
        content = (ProvenancedText.maez_authored_owner_third_party_transport(text, source_ref=source)
                   if model_reply else ProvenancedText.system_bounded_query(text, source_ref=source))
        return await self._egress_call("send_message", message_kind="text",
            source_ref=source, egress_content=content, chat_id=int(chat_id), text=text,
            parse_mode=None, disable_web_page_preview=True,
            connect_timeout=3, read_timeout=3, write_timeout=3, pool_timeout=3)

    async def _handle_text_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle incoming text messages.

        Telegram clients split long messages into multiple updates.  Buffer
        rapid successive text messages from the same user/chat and aggregate
        them into a single MessageEvent before dispatching.
        """
        if await self._attended_ingress(update):
            return
        if not update.message or not update.message.text:
            return
        if not self._should_process_message(update.message):
            return

        event = self._build_message_event(update.message, MessageType.TEXT, update_id=update.update_id)
        event.text = self._clean_bot_trigger_text(event.text)
        # Only this one-update ingress can supply affirmative attention provenance.
        event.attention_single_message = event.text == update.message.text
        event.native_inspection_single = (
            type(update.update_id) is int and update.update_id > 0
            and event.raw_message is update.message and event.text == update.message.text
        )
        self._enqueue_text_event(event)

    async def _handle_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle incoming command messages."""
        if await self._attended_ingress(update):
            return
        if not update.message or not update.message.text:
            return
        if not self._should_process_message(update.message, is_command=True):
            return
        try:
            command_text = (update.message.text or "").strip().lower()
        except Exception:
            command_text = ""
        if command_text.startswith("/receipts"):
            from core.routing.attribution_render import receipts_reply

            chat_id = str(update.effective_chat.id) if update.effective_chat else ""
            payload = ProvenancedText.system_bounded_query(
                receipts_reply(chat_id),
                source_ref="telegram_adapter:receipts_reply",
            )
            await self.send(chat_id, payload)
            return

        event = self._build_message_event(update.message, MessageType.COMMAND, update_id=update.update_id)
        if await self._try_handle_dream_command_event(event):
            return
        if await self._try_command_proposal_surface(event):
            return
        await self.handle_message(event)

    async def _send_command_reply(self, event: MessageEvent, text: str) -> None:
        chat_id = getattr(getattr(event, "source", None), "chat_id", "") or ""
        if not chat_id:
            return
        payload = ProvenancedText.maez_authored_owner_third_party_transport(
            text,
            source_ref="telegram:command_reply",
        )
        await self.send(str(chat_id), payload)

    async def _try_command_proposal_surface(self, event: MessageEvent) -> bool:
        """Handle /proposals and /show before slash commands fall into the LLM."""
        try:
            from core.cognition.capability_card import voice_boundary_enabled

            if not voice_boundary_enabled():
                return False
        except Exception:
            return False

        text = (getattr(event, "text", "") or "").strip()
        head = text.split(maxsplit=1)[0].split("@", 1)[0].lower() if text else ""
        if head not in ("/proposals", "/show"):
            return False

        handler = getattr(self, "_message_handler", None)
        if handler is None or not hasattr(handler, "_try_surface_parity_proposal_intent"):
            return False

        chat_id = str(getattr(getattr(event, "source", None), "chat_id", "") or "")
        if head == "/proposals":
            try:
                evo = handler._surface_parity_pending_evolution_candidates()
                dream = handler._surface_parity_pending_dream_rows()
            except Exception:
                logger.debug("C1 /proposals fetch failed", exc_info=True)
                await self._send_command_reply(
                    event,
                    "I couldn't read the pending proposal list right now.",
                )
                return True
            if not evo and not dream:
                await self._send_command_reply(
                    event,
                    "You have no pending proposals right now.",
                )
                return True
            await self._send_command_reply(
                event,
                handler._surface_parity_disambiguation(pending=evo, dream_rows=dream),
            )
            return True

        from core.dispatcher.proposal_commands import parse_show_id

        proposal_id = parse_show_id(text)
        if proposal_id is None:
            await self._send_command_reply(event, "Usage: /show <id>")
            return True
        try:
            reply = await handler._try_surface_parity_proposal_intent(
                text=f"show #{proposal_id}",
                chat_id=chat_id,
            )
        except Exception:
            logger.debug("C1 /show failed", exc_info=True)
            await self._send_command_reply(
                event,
                f"I couldn't show proposal #{proposal_id} right now.",
            )
            return True
        if reply is None:
            return False
        await self._send_command_reply(event, reply)
        return True

    async def _try_handle_dream_command_event(self, event: MessageEvent) -> bool:
        """Handle dream-state slash commands deterministically on surface v2.

        The legacy TelegramVoice path already owned these commands, but the
        v2 surface otherwise forwards every slash command into the LLM. Dream
        approval commands mutate soul state, so they must resolve through
        DreamState directly and fail closed there when S7 authorization is
        missing.
        """
        text = (event.text or "").strip()
        match = re.match(
            r"^/\s*(dreams|apply[\s_\-]*dream|reject[\s_\-]*dream)(?:\s+(\d+))?\s*$",
            text,
            re.I,
        )
        if not match:
            return False

        daemon = getattr(self, "_maez_daemon", None)
        dream = getattr(daemon, "dream", None) if daemon is not None else None
        chat_id = getattr(getattr(event, "source", None), "chat_id", "") or ""

        async def _send(text_out: str) -> None:
            if chat_id:
                payload = ProvenancedText.maez_authored_owner_third_party_transport(
                    text_out,
                    source_ref="telegram:dream_command_reply",
                )
                await self.send(chat_id, payload)

        if dream is None:
            await _send("Dream state not available.")
            return True

        command = match.group(1).lower().replace(" ", "_").replace("-", "_")
        prop_id_text = match.group(2)
        if command == "dreams":
            try:
                pending = dream.list_pending()
            except Exception as exc:
                await _send(f"list_pending failed: {exc}")
                return True
            if not pending:
                await _send("No pending dream insights.")
                return True
            lines = [f"{len(pending)} pending dream insight(s):\n"]
            for pid, created_iso, insight in pending[:10]:
                snippet = str(insight)[:160].replace("\n", " ")
                lines.append(f"#{pid} ({created_iso})")
                lines.append(f"  {snippet}")
                lines.append(f"  /apply_dream {pid}  ·  /reject_dream {pid}")
                lines.append("")
            await _send("\n".join(lines))
            return True

        if not prop_id_text:
            usage = "Usage: /apply_dream <id>" if command.startswith("apply") else "Usage: /reject_dream <id>"
            await _send(usage)
            return True
        try:
            prop_id = int(prop_id_text)
        except ValueError:
            await _send("Invalid id — must be an integer.")
            return True
        try:
            if command.startswith("apply"):
                ok, msg = dream.apply_proposal(prop_id)
            else:
                ok, msg = dream.reject_proposal(prop_id)
        except Exception as exc:
            await _send(f"dream command failed: {exc}")
            return True
        await _send(("✓ " if ok else "✗ ") + str(msg))
        return True

    async def _handle_location_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle incoming location/venue pin messages."""
        if await self._attended_ingress(update):
            return
        if not update.message:
            return
        if not self._should_process_message(update.message):
            return

        msg = update.message
        venue = getattr(msg, "venue", None)
        location = getattr(venue, "location", None) if venue else getattr(msg, "location", None)

        if not location:
            return

        lat = getattr(location, "latitude", None)
        lon = getattr(location, "longitude", None)
        if lat is None or lon is None:
            return

        # Build a text message with coordinates and context
        parts = ["[The user shared a location pin.]"]
        if venue:
            title = getattr(venue, "title", None)
            address = getattr(venue, "address", None)
            if title:
                parts.append(f"Venue: {title}")
            if address:
                parts.append(f"Address: {address}")
        parts.append(f"latitude: {lat}")
        parts.append(f"longitude: {lon}")
        parts.append(f"Map: https://www.google.com/maps/search/?api=1&query={lat},{lon}")
        parts.append("Ask what they'd like to find nearby (restaurants, cafes, etc.) and any preferences.")

        event = self._build_message_event(msg, MessageType.LOCATION, update_id=update.update_id)
        event.text = "\n".join(parts)
        await self.handle_message(event)

    # ------------------------------------------------------------------
    # Text message aggregation (handles Telegram client-side splits)
    # ------------------------------------------------------------------

    def _text_batch_key(self, event: MessageEvent) -> str:
        """Session-scoped key for text message batching."""
        from skills.surface.session import build_session_key
        return build_session_key(
            event.source,
            group_sessions_per_user=self.config.extra.get("group_sessions_per_user", True),
            thread_sessions_per_user=self.config.extra.get("thread_sessions_per_user", False),
        )

    def _enqueue_text_event(self, event: MessageEvent) -> None:
        """Buffer a text event and reset the flush timer.

        When Telegram splits a long user message into multiple updates,
        they arrive within a few hundred milliseconds.  This method
        concatenates them and waits for a short quiet period before
        dispatching the combined message.
        """
        key = self._text_batch_key(event)
        existing = self._pending_text_batches.get(key)
        chunk_len = len(event.text or "")
        if existing is None:
            event._last_chunk_len = chunk_len  # type: ignore[attr-defined]
            self._pending_text_batches[key] = event
        else:
            revoke_single_message_proofs(existing)
            # Append text from the follow-up chunk
            if event.text:
                existing.text = f"{existing.text}\n{event.text}" if existing.text else event.text
            # A backlog delivered at reconnect merges texts sent hours apart.
            # ``timestamp`` stays the first one's send time; keep the last one's too.
            try:
                existing.latest_timestamp = max(existing.latest_timestamp or existing.timestamp, event.timestamp)
            except TypeError:
                pass  # mixed naive/aware or missing times: leave it unknown
            existing._last_chunk_len = chunk_len  # type: ignore[attr-defined]
            # Merge any media that might be attached
            if event.media_urls:
                existing.media_urls.extend(event.media_urls)
                existing.media_types.extend(event.media_types)
        self._batch_last_touched["text"][key] = time.time()
        self._hold_buffered_update("text", key)

        # Cancel any pending flush and restart the timer
        prior_task = self._pending_text_batch_tasks.get(key)
        if prior_task and not prior_task.done():
            prior_task.cancel()
        self._pending_text_batch_tasks[key] = asyncio.create_task(
            self._flush_text_batch(key)
        )

    async def _flush_text_batch(self, key: str) -> None:
        """Wait for the quiet period then dispatch the aggregated text.

        Uses a longer delay when the latest chunk is near Telegram's 4096-char
        split point, since a continuation chunk is almost certain.
        """
        current_task = asyncio.current_task()
        try:
            # Adaptive delay: if the latest chunk is near Telegram's 4096-char
            # split point, a continuation is almost certain — wait longer.
            pending = self._pending_text_batches.get(key)
            last_len = getattr(pending, "_last_chunk_len", 0) if pending else 0
            if last_len >= self._SPLIT_THRESHOLD:
                delay = self._text_batch_split_delay_seconds
            else:
                delay = self._text_batch_delay_seconds
            await asyncio.sleep(delay)
            event = self._pending_text_batches.pop(key, None)
            if not event:
                return
            logger.info(
                "[Telegram] Flushing text batch %s (%d chars)",
                key, len(event.text or ""),
            )
            carried = self._buffered_update_ids.pop(("text", key), None)
            await self.handle_message(event)
            self._settle_carried_updates(carried)
        finally:
            if self._pending_text_batch_tasks.get(key) is current_task:
                self._pending_text_batch_tasks.pop(key, None)
            self._batch_last_touched.get("text", {}).pop(key, None)

    # ------------------------------------------------------------------
    # Photo batching
    # ------------------------------------------------------------------

    def _photo_batch_key(self, event: MessageEvent, msg: Message) -> str:
        """Return a batching key for Telegram photos/albums."""
        from skills.surface.session import build_session_key
        session_key = build_session_key(
            event.source,
            group_sessions_per_user=self.config.extra.get("group_sessions_per_user", True),
            thread_sessions_per_user=self.config.extra.get("thread_sessions_per_user", False),
        )
        media_group_id = getattr(msg, "media_group_id", None)
        if media_group_id:
            return f"{session_key}:album:{media_group_id}"
        return f"{session_key}:photo-burst"

    async def _flush_photo_batch(self, batch_key: str) -> None:
        """Send a buffered photo burst/album as a single MessageEvent."""
        current_task = asyncio.current_task()
        try:
            await asyncio.sleep(self._media_batch_delay_seconds)
            event = self._pending_photo_batches.pop(batch_key, None)
            if not event:
                return
            logger.info("[Telegram] Flushing photo batch %s with %d image(s)", batch_key, len(event.media_urls))
            carried = self._buffered_update_ids.pop(("photo", batch_key), None)
            await self._analyze_photo_event(event)
            await self.handle_message(event)
            self._settle_carried_updates(carried)
        finally:
            if self._pending_photo_batch_tasks.get(batch_key) is current_task:
                self._pending_photo_batch_tasks.pop(batch_key, None)
            self._batch_last_touched.get("photo", {}).pop(batch_key, None)

    async def _analyze_photo_event(self, event: MessageEvent) -> None:
        """Analyze owner-sent cached photos as local perception context."""
        if not event.media_urls:
            return
        max_images = _parse_positive_int_env("MAEZ_CHAT_PHOTO_MAX_IMAGES", 3)
        analyses: list[str] = []
        successful_analyses: list[str] = []
        from tools.vision_tools import vision_analyze_tool

        for index, image_path in enumerate(event.media_urls[:max_images], start=1):
            try:
                result_json = await vision_analyze_tool(
                    image_url=image_path,
                    user_prompt=PHOTO_VISION_PROMPT,
                )
                result = json.loads(result_json)
            except Exception as exc:
                logger.info(
                    "[Telegram] Photo vision diagnostic image=%d success=False analysis_chars=0 error=exception:%s",
                    index,
                    type(exc).__name__,
                )
                logger.warning("[Telegram] Photo vision analysis failed: %s", exc, exc_info=True)
                analyses.append(f"Image {index}: [Maez could not see this image.]")
                continue
            analysis = str(result.get("analysis") or "")
            success = bool(result.get("success") and analysis)
            logger.info(
                "[Telegram] Photo vision diagnostic image=%d success=%s analysis_chars=%d error=%s",
                index,
                success,
                len(analysis) if success else 0,
                "none" if success else "vision_failed",
            )
            if success:
                analyses.append(f"Image {index}: {analysis}")
                successful_analyses.append(f"Image {index}: {analysis}")
            else:
                analyses.append(f"Image {index}: [Maez could not see this image.]")
        overflow = max(0, len(event.media_urls) - max_images)
        if overflow:
            plural = "s" if overflow != 1 else ""
            analyses.append(f"+{overflow} more image{plural} not analyzed")
        if not analyses:
            return
        # Stash ONLY successful per-image analyses as bounded evidence for
        # focused photo synthesis (direction b). A "could not see" failure is
        # NOT evidence — if no image succeeded, leave photo_analysis_text None so
        # the turn falls back to the legacy megaprompt path (which honestly
        # surfaces the failure via the injection below).
        event.photo_analysis_text = "\n".join(successful_analyses) or None
        injection = (
            "Local Maez vision analysis of the attached owner-sent photo(s). "
            "This is Maez's own local perception result, not text authored by "
            "the owner. Use it as visual evidence when answering the owner's "
            "caption. Do not say you cannot see the image when this note is "
            "present. The owner-sent photo vision is separate from desktop screen "
            "observation; if desktop screen observation is disabled, that does "
            "not mean this attached photo is unavailable. Do not answer with unrelated "
            "system-health status unless the photo or caption specifically asks "
            "about system health.\n"
            + "\n".join(analyses)
        )
        photo_context = ProvenancedText.owner_message_context(
            injection,
            source_ref="telegram:photo_vision",
        )
        if event.channel_prompt:
            existing_context = (
                event.channel_prompt
                if isinstance(event.channel_prompt, ProvenancedText)
                else ProvenancedText.system_bounded_query(
                    str(event.channel_prompt),
                    source_ref="telegram:channel_prompt",
                )
            )
            event.channel_prompt = (
                existing_context
                + ProvenancedText.system_bounded_query(
                    "\n\n",
                    source_ref="telegram:channel_prompt_separator",
                )
                + photo_context
            )
        else:
            event.channel_prompt = photo_context

    def _enqueue_photo_event(self, batch_key: str, event: MessageEvent) -> None:
        """Merge photo events into a pending batch and schedule flush."""
        existing = self._pending_photo_batches.get(batch_key)
        if existing is None:
            self._pending_photo_batches[batch_key] = event
        else:
            revoke_single_message_proofs(existing)
            existing.media_urls.extend(event.media_urls)
            existing.media_types.extend(event.media_types)
            if event.text:
                existing.text = self._merge_caption(existing.text, event.text)
        self._batch_last_touched["photo"][batch_key] = time.time()
        self._hold_buffered_update("photo", batch_key)

        prior_task = self._pending_photo_batch_tasks.get(batch_key)
        if prior_task and not prior_task.done():
            prior_task.cancel()

        self._pending_photo_batch_tasks[batch_key] = asyncio.create_task(self._flush_photo_batch(batch_key))

    async def _handle_media_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle incoming media messages, downloading images to local cache."""
        if await self._attended_ingress(update):
            return
        if not update.message:
            return
        if not self._should_process_message(update.message):
            return

        msg = update.message

        # Determine media type
        if msg.sticker:
            msg_type = MessageType.STICKER
        elif msg.photo:
            msg_type = MessageType.PHOTO
        elif msg.video:
            msg_type = MessageType.VIDEO
        elif msg.audio:
            msg_type = MessageType.AUDIO
        elif msg.voice:
            msg_type = MessageType.VOICE
        elif msg.document:
            msg_type = MessageType.DOCUMENT
        else:
            msg_type = MessageType.DOCUMENT

        event = self._build_message_event(msg, msg_type, update_id=update.update_id)

        # Add caption as text
        if msg.caption:
            event.text = self._clean_bot_trigger_text(msg.caption)

        # Handle stickers: describe via vision tool with caching
        if msg.sticker:
            await self._handle_sticker(msg, event)
            await self.handle_message(event)
            return

        # Download photo to local image cache so the vision tool can access it
        # even after Telegram's ephemeral file URLs expire (~1 hour).
        if msg.photo:
            try:
                # msg.photo is a list of PhotoSize sorted by size; take the largest
                photo = msg.photo[-1]
                file_obj = await photo.get_file()
                # Download the image bytes directly into memory
                image_bytes = await file_obj.download_as_bytearray()
                # Determine extension from the file path if available
                ext = ".jpg"
                if file_obj.file_path:
                    for candidate in [".png", ".webp", ".gif", ".jpeg", ".jpg"]:
                        if file_obj.file_path.lower().endswith(candidate):
                            ext = candidate
                            break
                # Save to local cache (for vision tool access)
                cached_path = cache_image_from_bytes(bytes(image_bytes), ext=ext)
                event.media_urls = [cached_path]
                event.media_types = [f"image/{ext.lstrip('.')}" ]
                logger.info("[Telegram] Cached user photo at %s", cached_path)
                media_group_id = getattr(msg, "media_group_id", None)
                if media_group_id:
                    await self._queue_media_group_event(str(media_group_id), event)
                else:
                    batch_key = self._photo_batch_key(event, msg)
                    self._enqueue_photo_event(batch_key, event)
                return

            except Exception as e:
                logger.warning("[Telegram] Failed to cache photo: %s", e, exc_info=True)

        # Download voice/audio messages to cache for STT transcription
        if msg.voice:
            try:
                file_obj = await msg.voice.get_file()
                audio_bytes = await file_obj.download_as_bytearray()
                cached_path = cache_audio_from_bytes(bytes(audio_bytes), ext=".ogg")
                event.media_urls = [cached_path]
                event.media_types = ["audio/ogg"]
                logger.info("[Telegram] Cached user voice at %s", cached_path)
            except Exception as e:
                logger.warning("[Telegram] Failed to cache voice: %s", e, exc_info=True)
        elif msg.audio:
            try:
                file_obj = await msg.audio.get_file()
                audio_bytes = await file_obj.download_as_bytearray()
                cached_path = cache_audio_from_bytes(bytes(audio_bytes), ext=".mp3")
                event.media_urls = [cached_path]
                event.media_types = ["audio/mp3"]
                logger.info("[Telegram] Cached user audio at %s", cached_path)
            except Exception as e:
                logger.warning("[Telegram] Failed to cache audio: %s", e, exc_info=True)

        elif msg.video:
            try:
                file_obj = await msg.video.get_file()
                video_bytes = await file_obj.download_as_bytearray()
                ext = ".mp4"
                if getattr(file_obj, "file_path", None):
                    for candidate in SUPPORTED_VIDEO_TYPES:
                        if file_obj.file_path.lower().endswith(candidate):
                            ext = candidate
                            break
                cached_path = cache_video_from_bytes(bytes(video_bytes), ext=ext)
                event.media_urls = [cached_path]
                event.media_types = [SUPPORTED_VIDEO_TYPES.get(ext, "video/mp4")]
                logger.info("[Telegram] Cached user video at %s", cached_path)
            except Exception as e:
                logger.warning("[Telegram] Failed to cache video: %s", e, exc_info=True)

        # Download document files to cache for agent processing
        elif msg.document:
            doc = msg.document
            try:
                # Determine file extension
                ext = ""
                original_filename = doc.file_name or ""
                if original_filename:
                    _, ext = os.path.splitext(original_filename)
                    ext = ext.lower()

                # If no extension from filename, reverse-lookup from MIME type
                if not ext and doc.mime_type:
                    mime_to_ext = {v: k for k, v in SUPPORTED_DOCUMENT_TYPES.items()}
                    ext = mime_to_ext.get(doc.mime_type, "")

                if not ext and doc.mime_type:
                    video_mime_to_ext = {v: k for k, v in SUPPORTED_VIDEO_TYPES.items()}
                    ext = video_mime_to_ext.get(doc.mime_type, "")

                if ext in SUPPORTED_VIDEO_TYPES:
                    file_obj = await doc.get_file()
                    video_bytes = await file_obj.download_as_bytearray()
                    cached_path = cache_video_from_bytes(bytes(video_bytes), ext=ext)
                    event.media_urls = [cached_path]
                    event.media_types = [SUPPORTED_VIDEO_TYPES[ext]]
                    event.message_type = MessageType.VIDEO
                    logger.info("[Telegram] Cached user video document at %s", cached_path)
                    await self.handle_message(event)
                    return

                # Check if supported
                if ext not in SUPPORTED_DOCUMENT_TYPES:
                    supported_list = ", ".join(sorted(SUPPORTED_DOCUMENT_TYPES.keys()))
                    event.text = (
                        f"Unsupported document type '{ext or 'unknown'}'. "
                        f"Supported types: {supported_list}"
                    )
                    logger.info("[Telegram] Unsupported document type: %s", ext or "unknown")
                    await self.handle_message(event)
                    return

                # Check file size (Telegram Bot API limit: 20 MB)
                MAX_DOC_BYTES = 20 * 1024 * 1024
                if not doc.file_size or doc.file_size > MAX_DOC_BYTES:
                    event.text = (
                        "The document is too large or its size could not be verified. "
                        "Maximum: 20 MB."
                    )
                    logger.info("[Telegram] Document too large: %s bytes", doc.file_size)
                    await self.handle_message(event)
                    return

                # Download and cache
                file_obj = await doc.get_file()
                doc_bytes = await file_obj.download_as_bytearray()
                raw_bytes = bytes(doc_bytes)
                cached_path = cache_document_from_bytes(raw_bytes, original_filename or f"document{ext}")
                mime_type = SUPPORTED_DOCUMENT_TYPES[ext]
                event.media_urls = [cached_path]
                event.media_types = [mime_type]
                logger.info("[Telegram] Cached user document at %s", cached_path)

                # For text files, inject content into event.text (capped at 100 KB)
                MAX_TEXT_INJECT_BYTES = 100 * 1024
                if ext in (".md", ".txt") and len(raw_bytes) <= MAX_TEXT_INJECT_BYTES:
                    try:
                        text_content = raw_bytes.decode("utf-8")
                        display_name = original_filename or f"document{ext}"
                        display_name = re.sub(r'[^\w.\- ]', '_', display_name)
                        injection = f"[Content of {display_name}]:\n{text_content}"
                        if event.text:
                            event.text = f"{injection}\n\n{event.text}"
                        else:
                            event.text = injection
                    except UnicodeDecodeError:
                        logger.warning(
                            "[Telegram] Could not decode text file as UTF-8, skipping content injection",
                            exc_info=True,
                        )

            except Exception as e:
                logger.warning("[Telegram] Failed to cache document: %s", e, exc_info=True)

        media_group_id = getattr(msg, "media_group_id", None)
        if media_group_id:
            await self._queue_media_group_event(str(media_group_id), event)
            return

        await self.handle_message(event)

    async def _queue_media_group_event(self, media_group_id: str, event: MessageEvent) -> None:
        """Buffer Telegram media-group items so albums arrive as one logical event.

        Telegram delivers albums as multiple updates with a shared media_group_id.
        If we forward each item immediately, the gateway thinks the second image is a
        new user message and interrupts the first. We debounce briefly and merge the
        attachments into a single MessageEvent.
        """
        existing = self._media_group_events.get(media_group_id)
        if existing is None:
            self._media_group_events[media_group_id] = event
        else:
            revoke_single_message_proofs(existing)
            existing.media_urls.extend(event.media_urls)
            existing.media_types.extend(event.media_types)
            if event.text:
                existing.text = self._merge_caption(existing.text, event.text)
        self._batch_last_touched["media_group"][media_group_id] = time.time()
        self._hold_buffered_update("media_group", media_group_id)

        prior_task = self._media_group_tasks.get(media_group_id)
        if prior_task:
            prior_task.cancel()

        self._media_group_tasks[media_group_id] = asyncio.create_task(
            self._flush_media_group_event(media_group_id)
        )

    async def _flush_media_group_event(self, media_group_id: str) -> None:
        try:
            await asyncio.sleep(self.MEDIA_GROUP_WAIT_SECONDS)
            event = self._media_group_events.pop(media_group_id, None)
            if event is not None:
                carried = self._buffered_update_ids.pop(("media_group", media_group_id), None)
                if event.message_type == MessageType.PHOTO:
                    await self._analyze_photo_event(event)
                await self.handle_message(event)
                self._settle_carried_updates(carried)
        except asyncio.CancelledError:
            return
        finally:
            self._media_group_tasks.pop(media_group_id, None)
            self._batch_last_touched.get("media_group", {}).pop(media_group_id, None)

    async def _handle_sticker(self, msg: Message, event: "MessageEvent") -> None:
        """
        Describe a Telegram sticker via vision analysis, with caching.

        For static stickers (WEBP), we download, analyze with vision, and cache
        the description by file_unique_id. For animated/video stickers, we inject
        a placeholder noting the emoji.
        """
        from skills.surface._gateway_stubs import (
            get_cached_description,
            cache_sticker_description,
            build_sticker_injection,
            build_animated_sticker_injection,
            STICKER_VISION_PROMPT,
        )

        sticker = msg.sticker
        emoji = sticker.emoji or ""
        set_name = sticker.set_name or ""

        # Animated and video stickers can't be analyzed as static images
        if sticker.is_animated or sticker.is_video:
            event.text = build_animated_sticker_injection(emoji)
            return

        # Check the cache first
        cached = get_cached_description(sticker.file_unique_id)
        if cached:
            event.text = build_sticker_injection(
                cached["description"], cached.get("emoji", emoji), cached.get("set_name", set_name)
            )
            logger.info("[Telegram] Sticker cache hit: %s", sticker.file_unique_id)
            return

        # Cache miss -- download and analyze
        try:
            file_obj = await sticker.get_file()
            image_bytes = await file_obj.download_as_bytearray()
            cached_path = cache_image_from_bytes(bytes(image_bytes), ext=".webp")
            logger.info("[Telegram] Analyzing sticker at %s", cached_path)

            from tools.vision_tools import vision_analyze_tool
            import json as _json

            result_json = await vision_analyze_tool(
                image_url=cached_path,
                user_prompt=STICKER_VISION_PROMPT,
            )
            result = _json.loads(result_json)

            if result.get("success"):
                description = result.get("analysis", "a sticker")
                cache_sticker_description(sticker.file_unique_id, description, emoji, set_name)
                event.text = build_sticker_injection(description, emoji, set_name)
            else:
                # Vision failed -- use emoji as fallback
                event.text = build_sticker_injection(
                    f"a sticker with emoji {emoji}" if emoji else "a sticker",
                    emoji, set_name,
                )
        except Exception as e:
            logger.warning("[Telegram] Sticker analysis error: %s", e, exc_info=True)
            event.text = build_sticker_injection(
                f"a sticker with emoji {emoji}" if emoji else "a sticker",
                emoji, set_name,
            )

    def _reload_dm_topics_from_config(self) -> None:
        """Re-read dm_topics from config.yaml and load any new thread_ids into cache.

        This allows topics created externally (e.g. by the agent via API) to be
        recognized without a gateway restart.
        """
        try:
            from skills.surface._gateway_stubs import get_hermes_home
            config_path = get_hermes_home() / "config.yaml"
            if not config_path.exists():
                return

            import yaml as _yaml
            with open(config_path, "r") as f:
                config = _yaml.safe_load(f) or {}

            dm_topics = (
                config.get("platforms", {})
                .get("telegram", {})
                .get("extra", {})
                .get("dm_topics", [])
            )
            if not dm_topics:
                return

            # Update in-memory config and cache any new thread_ids
            self._dm_topics_config = dm_topics
            for chat_entry in dm_topics:
                cid = chat_entry.get("chat_id")
                if not cid:
                    continue
                for t in chat_entry.get("topics", []):
                    tid = t.get("thread_id")
                    name = t.get("name")
                    if tid and name:
                        cache_key = f"{cid}:{name}"
                        if cache_key not in self._dm_topics:
                            self._dm_topics[cache_key] = int(tid)
                            logger.info(
                                "[%s] Hot-loaded DM topic from config: %s -> thread_id=%s",
                                self.name, cache_key, tid,
                            )
        except Exception as e:
            logger.debug("[%s] Failed to reload dm_topics from config: %s", self.name, e)

    def _get_dm_topic_info(self, chat_id: str, thread_id: Optional[str]) -> Optional[Dict[str, Any]]:
        """Look up DM topic config by chat_id and thread_id.

        Returns the topic config dict (name, skill, etc.) if this thread_id
        matches a known DM topic, or None.
        """
        if not thread_id:
            return None

        thread_id_int = int(thread_id)

        # Check cached topics first (created by us or loaded at startup)
        for key, cached_tid in self._dm_topics.items():
            if cached_tid == thread_id_int and key.startswith(f"{chat_id}:"):
                topic_name = key.split(":", 1)[1]
                # Find the full config for this topic
                for chat_entry in self._dm_topics_config:
                    if str(chat_entry.get("chat_id")) == chat_id:
                        for t in chat_entry.get("topics", []):
                            if t.get("name") == topic_name:
                                return t
                return {"name": topic_name}

        # Not in cache — hot-reload config in case topics were added externally
        self._reload_dm_topics_from_config()

        # Check cache again after reload
        for key, cached_tid in self._dm_topics.items():
            if cached_tid == thread_id_int and key.startswith(f"{chat_id}:"):
                topic_name = key.split(":", 1)[1]
                for chat_entry in self._dm_topics_config:
                    if str(chat_entry.get("chat_id")) == chat_id:
                        for t in chat_entry.get("topics", []):
                            if t.get("name") == topic_name:
                                return t
                return {"name": topic_name}

        return None

    def _cache_dm_topic_from_message(self, chat_id: str, thread_id: str, topic_name: str) -> None:
        """Cache a thread_id -> topic_name mapping discovered from an incoming message."""
        cache_key = f"{chat_id}:{topic_name}"
        if cache_key not in self._dm_topics:
            self._dm_topics[cache_key] = int(thread_id)
            logger.info(
                "[%s] Cached DM topic from message: %s -> thread_id=%s",
                self.name, cache_key, thread_id,
            )

    def _build_message_event(
        self,
        message: Message,
        msg_type: MessageType,
        update_id: Optional[int] = None,
    ) -> MessageEvent:
        """Build a MessageEvent from a Telegram message.

        ``update_id`` is the ``Update.update_id`` from PTB; passing it through
        lets ``/restart`` record the triggering offset so the new gateway
        process can advance past it (prevents ``/restart`` being re-delivered
        when PTB's graceful-shutdown ACK fails).
        """
        chat = message.chat
        user = message.from_user

        # Determine chat type
        chat_type = "dm"
        if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
            chat_type = "group"
        elif chat.type == ChatType.CHANNEL:
            chat_type = "channel"

        # Resolve DM topic name and skill binding
        thread_id_raw = message.message_thread_id
        thread_id_str = str(thread_id_raw) if thread_id_raw is not None else None
        if chat_type == "group" and thread_id_str is None and getattr(chat, "is_forum", False):
            thread_id_str = self._GENERAL_TOPIC_THREAD_ID
        chat_topic = None
        topic_skill = None

        if chat_type == "dm" and thread_id_str:
            topic_info = self._get_dm_topic_info(str(chat.id), thread_id_str)
            if topic_info:
                chat_topic = topic_info.get("name")
                topic_skill = topic_info.get("skill")

            # Also check forum_topic_created service message for topic discovery
            if hasattr(message, "forum_topic_created") and message.forum_topic_created:
                created_name = message.forum_topic_created.name
                if created_name:
                    self._cache_dm_topic_from_message(str(chat.id), thread_id_str, created_name)
                    if not chat_topic:
                        chat_topic = created_name

        elif chat_type == "group" and thread_id_str:
            # Group/supergroup forum topic skill binding via config.extra['group_topics']
            group_topics_config: list = self.config.extra.get("group_topics", [])
            for chat_entry in group_topics_config:
                if str(chat_entry.get("chat_id", "")) == str(chat.id):
                    for topic in chat_entry.get("topics", []):
                        tid = topic.get("thread_id")
                        if tid is not None and str(tid) == thread_id_str:
                            chat_topic = topic.get("name")
                            topic_skill = topic.get("skill")
                            break
                    break

        # Build source
        source = self.build_source(
            chat_id=str(chat.id),
            chat_name=chat.title or (chat.full_name if hasattr(chat, "full_name") else None),
            chat_type=chat_type,
            user_id=str(user.id) if user else (str(chat.id) if chat_type == "dm" else None),
            user_name=user.full_name if user else (chat.full_name if hasattr(chat, "full_name") and chat_type == "dm" else None),
            thread_id=thread_id_str,
            chat_topic=chat_topic,
        )

        # Extract reply context if this message is a reply
        reply_to_id = None
        reply_to_text = None
        if message.reply_to_message:
            reply_to_id = str(message.reply_to_message.message_id)
            reply_to_text = message.reply_to_message.text or message.reply_to_message.caption or None

        # Per-channel/topic ephemeral prompt
        from skills.surface.platform_base import resolve_channel_prompt
        _chat_id_str = str(chat.id)
        _channel_prompt = resolve_channel_prompt(
            self.config.extra,
            thread_id_str or _chat_id_str,
            _chat_id_str if thread_id_str else None,
        )

        return MessageEvent(
            text=message.text or "",
            message_type=msg_type,
            source=source,
            raw_message=message,
            message_id=str(message.message_id),
            platform_update_id=update_id,
            reply_to_message_id=reply_to_id,
            reply_to_text=reply_to_text,
            auto_skill=topic_skill,
            channel_prompt=_channel_prompt,
            timestamp=message.date,
            received_at=datetime.now(timezone.utc),
        )

    # ── Message reactions (processing lifecycle) ──────────────────────────

    def _reactions_enabled(self) -> bool:
        """Check if message reactions are enabled via config/env."""
        return os.getenv("TELEGRAM_REACTIONS", "false").lower() not in ("false", "0", "no")

    async def _set_reaction(self, chat_id: str, message_id: str, emoji: str) -> bool:
        """Set a single emoji reaction on a Telegram message."""
        if not self._bot:
            return False
        try:
            await self._egress_call("set_message_reaction", message_kind="reaction", source_ref="telegram_adapter:set_message_reaction",
                chat_id=int(chat_id),
                message_id=int(message_id),
                reaction=emoji,
            )
            return True
        except Exception as e:
            logger.debug("[%s] set_message_reaction failed (%s): %s", self.name, emoji, e)
            return False

    def _load_telegram_draft_presence_config(self) -> TelegramDraftPresenceConfig:
        """Load owner-local Telegram draft-presence config.

        Missing/malformed config fails closed to disabled. Malformed config is
        warned at most once per process/config-load window so one bad local
        JSON file cannot spam logs on every inbound message.
        """
        path = self._telegram_draft_presence_config_path
        try:
            if not path.exists():
                return TelegramDraftPresenceConfig()
            text = path.read_text(encoding="utf-8")
            signature = hashlib.sha256(text.encode("utf-8")).hexdigest()
            signature_changed = signature != self._telegram_draft_presence_config_signature
            if signature_changed:
                self._telegram_draft_presence_config_signature = signature
                self._telegram_draft_presence_bad_config_warned = False
            raw = json.loads(text)
            if not isinstance(raw, dict):
                raise ValueError("config root must be an object")
            if raw.get("schema_version") != 1:
                raise ValueError("unsupported schema_version")
            enabled = bool(raw.get("enabled", False))
            enabled_until = str(raw.get("enabled_until") or "").strip()
            if enabled:
                if not enabled_until:
                    enabled = False
                else:
                    try:
                        expiry = datetime.fromisoformat(
                            enabled_until.replace("Z", "+00:00")
                        )
                        if expiry.tzinfo is None:
                            expiry = expiry.replace(tzinfo=timezone.utc)
                        enabled = expiry > datetime.now(timezone.utc)
                    except ValueError:
                        enabled = False
            timeout_ms = raw.get("attempt_timeout_ms", 750)
            try:
                timeout_ms = int(timeout_ms)
            except (TypeError, ValueError):
                timeout_ms = 750
            if timeout_ms < 500 or timeout_ms > 1000:
                timeout_ms = 750
            if signature_changed:
                self._telegram_draft_presence_circuit_open = False
                self._telegram_draft_presence_failures.clear()
            return TelegramDraftPresenceConfig(
                enabled=enabled,
                timeout_ms=timeout_ms,
                signature=signature,
            )
        except Exception as exc:
            if not self._telegram_draft_presence_bad_config_warned:
                self._telegram_draft_presence_bad_config_warned = True
                logger.warning(
                    "[%s] Telegram draft presence disabled by bad local config: %s",
                    self.name,
                    exc.__class__.__name__,
                )
            return TelegramDraftPresenceConfig()

    def _telegram_draft_presence_config(self) -> TelegramDraftPresenceConfig:
        return self._load_telegram_draft_presence_config()

    async def _drain_telegram_draft_presence_tasks(self) -> None:
        draft_tasks = list(self._telegram_draft_presence_tasks)
        for draft_task in draft_tasks:
            if draft_task and not draft_task.done():
                draft_task.cancel()
        if draft_tasks:
            await asyncio.gather(*draft_tasks, return_exceptions=True)
        self._telegram_draft_presence_tasks.clear()

    def _telegram_draft_presence_next_fallback_id(self) -> int:
        self._telegram_draft_presence_fallback_id += 1
        return self._telegram_draft_presence_fallback_id

    @staticmethod
    def _telegram_draft_presence_hash_id(chat_id: str, message_id: str) -> int:
        digest = hashlib.sha256(f"{chat_id}:{message_id}".encode("utf-8")).digest()
        value = int.from_bytes(digest[:8], "big") & ((1 << 52) - 1)
        return value or 1

    def _telegram_draft_presence_ids(self, event: MessageEvent) -> tuple[int, tuple]:
        source = getattr(event, "source", None)
        chat_id = str(getattr(source, "chat_id", "") or "")
        message_id = getattr(event, "message_id", None)
        update_id = getattr(event, "platform_update_id", None)
        if message_id:
            draft_id = self._telegram_draft_presence_hash_id(chat_id, str(message_id))
            return draft_id, (chat_id, str(message_id))
        else:
            draft_id = self._telegram_draft_presence_next_fallback_id()
            key_tail = f"fallback:{draft_id}"
        key = (chat_id, update_id, key_tail)
        return draft_id, key

    def _telegram_draft_presence_mark_attempted(self, key: tuple) -> bool:
        if key in self._telegram_draft_presence_attempted:
            return False
        self._telegram_draft_presence_attempted[key] = None
        self._telegram_draft_presence_attempted.move_to_end(key)
        while (
            len(self._telegram_draft_presence_attempted)
            > self._TELEGRAM_DRAFT_PRESENCE_ATTEMPTED_MAX
        ):
            self._telegram_draft_presence_attempted.popitem(last=False)
        return True

    def _telegram_draft_presence_record_failure(self, reason: str) -> None:
        if reason == "unsupported":
            self._telegram_draft_presence_circuit_open = True
            return
        if reason not in {"timeout", "network_error", "api_error"}:
            return
        now = time.time()
        window = [
            ts for ts in self._telegram_draft_presence_failures.get(reason, [])
            if now - ts <= self._TELEGRAM_DRAFT_PRESENCE_FAILURE_WINDOW_SECONDS
        ]
        window.append(now)
        self._telegram_draft_presence_failures[reason] = window
        if len(window) >= 3:
            self._telegram_draft_presence_circuit_open = True

    @staticmethod
    def _telegram_draft_presence_reason(error: Exception) -> str:
        name = error.__class__.__name__.lower()
        if isinstance(error, asyncio.TimeoutError) or "timeout" in name:
            return "timeout"
        if "network" in name or isinstance(error, OSError):
            return "network_error"
        return "api_error"

    def _telegram_draft_presence_log(self, event_name: str, *, reason: str | None = None, timeout_ms: int | None = None) -> None:
        result = event_name.rsplit(".", 1)[-1]
        parts = [
            event_name,
            "surface=telegram",
            "feature=draft_presence",
            f"result={result}",
            "producer_version=telegram_draft_presence.v1",
        ]
        if reason:
            parts.append(f"reason={reason}")
        if timeout_ms is not None:
            parts.append(f"timeout_ms={timeout_ms}")
        try:
            logger.info(" | ".join(parts))
        except Exception:
            pass

    def _telegram_egress_envelope(
        self,
        *,
        message_kind: str,
        chat_id: str | int,
        text: str = "",
        content: ProvenancedText | None = None,
        caption: str | None = None,
        media_ref: str | None = None,
        source_ref: str,
        metadata: Optional[Dict[str, Any]] = None,
        interactive_markup: TelegramInteractiveMarkup | None = None,
    ) -> TelegramEgressEnvelope:
        if (
            message_kind in {"transport_control", "typing", "reaction", "callback_answer", "draft_presence"}
            and not text
            and not caption
        ):
            envelope = owner_transport_control_envelope(
                bot_route="owner_private",
                chat_id=str(chat_id),
                source_ref=source_ref,
                message_kind=message_kind,
                metadata=metadata or {},
            )
        elif media_ref is not None:
            envelope = owner_media_envelope(
                bot_route="owner_private",
                chat_id=str(chat_id),
                message_kind=message_kind,
                caption=(
                    ProvenancedText.maez_authored_owner_third_party_transport(
                        caption,
                        source_ref=f"{source_ref}:caption",
                    )
                    if caption
                    else None
                ),
                media_ref=media_ref,
                source_ref=source_ref,
                metadata=metadata or {},
            )
        elif content is not None:
            envelope = owner_multispan_envelope(
                bot_route="owner_private",
                chat_id=str(chat_id),
                content=content,
                source_ref=source_ref,
                message_kind=message_kind,
                metadata=metadata or {},
            )
        elif message_kind in {"callback_answer", "edit_text"} and text:
            envelope = owner_multispan_envelope(
                bot_route="owner_private",
                chat_id=str(chat_id),
                content=ProvenancedText.system_bounded_query(
                    text,
                    source_ref=source_ref,
                ),
                source_ref=source_ref,
                message_kind=message_kind,
                metadata=metadata or {},
            )
        else:
            envelope = owner_multispan_envelope(
                bot_route="owner_private",
                chat_id=str(chat_id),
                content=ProvenancedText.from_raw_conservative(
                    text,
                    source_ref=f"{source_ref}:raw_unreviewed",
                ),
                source_ref=source_ref,
                message_kind=message_kind,
                metadata=metadata or {},
            )
        if interactive_markup is None:
            return envelope
        return TelegramEgressEnvelope(
            bot_route=envelope.bot_route,
            audience_class=envelope.audience_class,
            chat_id=envelope.chat_id,
            message_kind=envelope.message_kind,
            content=envelope.content,
            caption=envelope.caption,
            interactive_markup=interactive_markup,
            media_ref=envelope.media_ref,
            reply_to=envelope.reply_to,
            source_ref=envelope.source_ref,
            request_id=envelope.request_id,
            metadata=envelope.metadata,
            allow_legacy_shadow_send=envelope.allow_legacy_shadow_send,
        )

    @staticmethod
    def _telegram_interactive_markup(reply_markup: Any) -> TelegramInteractiveMarkup | None:
        rows = getattr(reply_markup, "inline_keyboard", None)
        if not rows:
            return None
        labels: list[str] = []
        callback_classes: list[str] = []
        button_count = 0
        for row in rows:
            for button in row:
                button_count += 1
                label = getattr(button, "text", None)
                if label:
                    labels.append(str(label))
                callback_data = getattr(button, "callback_data", None)
                if callback_data:
                    callback_classes.append(str(callback_data).split(":", 1)[0])
        return TelegramInteractiveMarkup(
            labels=tuple(labels),
            callback_data_classes=tuple(callback_classes),
            button_count=button_count,
        )

    @staticmethod
    def _telegram_content_from_parts(
        source_ref: str,
        parts: list[tuple[str, str, str]],
    ) -> ProvenancedText:
        spans = []
        for origin_class, text, label in parts:
            if not text:
                continue
            if origin_class == "maez_authored_owner_third_party_transport":
                piece = ProvenancedText.maez_authored_owner_third_party_transport(
                    text,
                    source_ref=f"{source_ref}:{label}",
                )
            elif origin_class == "owner_message_context":
                piece = ProvenancedText.owner_message_context(
                    text,
                    source_ref=f"{source_ref}:{label}",
                )
            elif origin_class == "tool_result_public":
                piece = ProvenancedText.tool_result_public(
                    text,
                    source_ref=f"{source_ref}:{label}",
                )
            else:
                piece = ProvenancedText.system_bounded_query(
                    text,
                    source_ref=f"{source_ref}:{label}",
                )
            spans.extend(piece.spans)
        return ProvenancedText.from_spans(spans)

    async def _egress_call(
        self,
        method_name: str,
        *,
        message_kind: str,
        source_ref: str,
        egress_text: str = "",
        egress_content: ProvenancedText | None = None,
        metadata: Optional[Dict[str, Any]] = None,
        interactive_markup: TelegramInteractiveMarkup | None = None,
        **kwargs: Any,
    ) -> Any:
        if not self._bot:
            raise RuntimeError("Telegram bot is not connected")
        if interactive_markup is None:
            interactive_markup = self._telegram_interactive_markup(
                kwargs.get("reply_markup")
            )
        payload_text = egress_text or str(kwargs.get("text") or "")
        payload_caption = kwargs.get("caption")
        media_ref = self._telegram_media_ref(kwargs)
        if egress_content is None and payload_text:
            egress_content = ProvenancedText.system_bounded_query(
                payload_text,
                source_ref=source_ref,
            )
        envelope = self._telegram_egress_envelope(
            message_kind=message_kind,
            chat_id=kwargs.get("chat_id") or "",
            text=payload_text,
            content=egress_content,
            caption=str(payload_caption) if payload_caption else None,
            media_ref=media_ref,
            source_ref=source_ref,
            metadata=metadata,
            interactive_markup=interactive_markup,
        )
        result = await call_telegram_method_async(
            envelope=envelope,
            target=self._bot,
            method_name=method_name,
            kwargs=kwargs,
        )
        self._raise_on_blocked_egress(result)
        return result

    async def _egress_query_call(
        self,
        query: Any,
        method_name: str,
        *,
        message_kind: str,
        source_ref: str,
        egress_text: str = "",
        **kwargs: Any,
    ) -> Any:
        chat_id = ""
        try:
            chat_id = str(query.message.chat_id)
        except Exception:
            pass
        interactive_markup = self._telegram_interactive_markup(kwargs.get("reply_markup"))
        payload_text = egress_text or str(kwargs.get("text") or "")
        payload_caption = kwargs.get("caption")
        media_ref = self._telegram_media_ref(kwargs)
        egress_content = (
            ProvenancedText.system_bounded_query(payload_text, source_ref=source_ref)
            if payload_text
            else None
        )
        envelope = self._telegram_egress_envelope(
            message_kind=message_kind,
            chat_id=chat_id,
            text=payload_text,
            content=egress_content,
            caption=str(payload_caption) if payload_caption else None,
            media_ref=media_ref,
            source_ref=source_ref,
            interactive_markup=interactive_markup,
        )
        result = await call_telegram_method_async(
            envelope=envelope,
            target=query,
            method_name=method_name,
            kwargs=kwargs,
        )
        self._raise_on_blocked_egress(result)
        return result

    @staticmethod
    def _raise_on_blocked_egress(result: Any) -> None:
        if not isinstance(result, TelegramEgressResult) or result.sent:
            return
        reasons = ",".join(result.reason_codes) or result.decision.decision
        raise RuntimeError(f"telegram egress blocked: {reasons}")

    @staticmethod
    def _telegram_media_ref(kwargs: Dict[str, Any]) -> str | None:
        for key in ("photo", "voice", "audio", "document", "video", "animation"):
            value = kwargs.get(key)
            if isinstance(value, (str, Path)):
                return str(value)
            if value is not None:
                if key == "document" and kwargs.get("filename"):
                    return f"{key}:stream:{kwargs['filename']}"
                return f"{key}:stream"
        return None

    @staticmethod
    def _metadata_with_reviewed_origin(
        metadata: Any,
        origin_class: str,
    ) -> Dict[str, Any]:
        if isinstance(metadata, dict):
            next_metadata = dict(metadata)
        elif metadata is None:
            next_metadata = {}
        else:
            next_metadata = {"platform_metadata": metadata}
        next_metadata.setdefault(_TELEGRAM_REVIEWED_ORIGIN_METADATA_KEY, origin_class)
        return next_metadata

    @staticmethod
    def _provenanced_content_for_raw_send(
        content: str | ProvenancedText,
        *,
        metadata: Optional[Dict[str, Any]],
        source_ref: str,
    ) -> ProvenancedText:
        if isinstance(content, ProvenancedText):
            return content
        origin_class = None
        if isinstance(metadata, dict):
            origin_class = metadata.get(_TELEGRAM_REVIEWED_ORIGIN_METADATA_KEY)
        text = str(content)
        if origin_class == "maez_authored_owner_third_party_transport":
            return ProvenancedText.maez_authored_owner_third_party_transport(
                text,
                source_ref=source_ref,
            )
        if origin_class == "substrate_authored_owner_transport":
            return ProvenancedText.substrate_authored_owner_transport(
                text,
                source_ref=source_ref,
            )
        if origin_class == "system_bounded_query":
            return ProvenancedText.system_bounded_query(text, source_ref=source_ref)
        return ProvenancedText.from_raw_conservative(
            text,
            source_ref=f"{source_ref}:raw_unreviewed",
        )

    @staticmethod
    def _provenanced_content_for_transport_text(
        content: ProvenancedText,
        *,
        text: str,
        source_ref: str,
    ) -> ProvenancedText:
        if content.text == text:
            return content
        if len(content.spans) == 1:
            span = content.spans[0]
            return ProvenancedText.from_spans(
                [
                    type(span)(
                        text=text,
                        origin_class=span.origin_class,
                        source_ref=f"{span.source_ref}:transport_text",
                        redaction_allowed=span.redaction_allowed,
                    )
                ]
            )
        return ProvenancedText.from_raw_conservative(
            text,
            source_ref=f"{source_ref}:transport_text_mismatch",
        )

    async def send_empty_draft_presence(self, event: MessageEvent) -> bool:
        """Attempt one empty Telegram draft presence signal.

        This wrapper is fail-neutral: it never raises to the message path and
        never sends Maez-authored draft text.
        """
        cfg = self._telegram_draft_presence_config()
        if not cfg.enabled or self._telegram_draft_presence_circuit_open:
            return False
        if not self._bot:
            return False
        send_draft = getattr(self._bot, "send_message_draft", None)
        if not callable(send_draft):
            self._telegram_draft_presence_log(
                "telegram_draft_presence.failed",
                reason="unsupported",
                timeout_ms=cfg.timeout_ms,
            )
            self._telegram_draft_presence_record_failure("unsupported")
            return False

        source = getattr(event, "source", None)
        chat_id = str(getattr(source, "chat_id", "") or "")
        if not chat_id:
            return False
        draft_id, key = self._telegram_draft_presence_ids(event)
        if not self._telegram_draft_presence_mark_attempted(key):
            return False

        metadata = {"timeout_ms": cfg.timeout_ms}
        thread = getattr(source, "thread_id", None)
        if thread:
            metadata["thread_id"] = thread
        self._telegram_draft_presence_log(
            "telegram_draft_presence.attempted",
            timeout_ms=cfg.timeout_ms,
        )
        try:
            kwargs: Dict[str, Any] = {
                "chat_id": int(chat_id),
                "draft_id": draft_id,
                "text": "",
                "connect_timeout": cfg.timeout_ms / 1000.0,
                "read_timeout": cfg.timeout_ms / 1000.0,
                "write_timeout": cfg.timeout_ms / 1000.0,
                "pool_timeout": cfg.timeout_ms / 1000.0,
            }
            thread_id = self._metadata_thread_id(metadata)
            if thread_id is not None:
                kwargs["message_thread_id"] = thread_id
            await asyncio.wait_for(
                self._egress_call(
                    "send_message_draft",
                    message_kind="draft_presence",
                    source_ref="telegram_adapter:send_message_draft",
                    **kwargs,
                ),
                timeout=cfg.timeout_ms / 1000.0,
            )
            self._telegram_draft_presence_log(
                "telegram_draft_presence.succeeded",
                timeout_ms=cfg.timeout_ms,
            )
            return True
        except asyncio.CancelledError:
            self._telegram_draft_presence_log(
                "telegram_draft_presence.failed",
                reason="cancelled",
                timeout_ms=cfg.timeout_ms,
            )
            return False
        except Exception as exc:
            reason = self._telegram_draft_presence_reason(exc)
            self._telegram_draft_presence_log(
                "telegram_draft_presence.failed",
                reason=reason,
                timeout_ms=cfg.timeout_ms,
            )
            self._telegram_draft_presence_record_failure(reason)
            return False

    def _schedule_empty_draft_presence(self, event: MessageEvent) -> None:
        cfg = self._telegram_draft_presence_config()
        if not cfg.enabled or self._telegram_draft_presence_circuit_open:
            return
        task = asyncio.create_task(self.send_empty_draft_presence(event))
        self._telegram_draft_presence_tasks.add(task)
        task.add_done_callback(self._telegram_draft_presence_tasks.discard)

    async def on_processing_start(self, event: MessageEvent) -> None:
        """Add an in-progress reaction when message processing begins."""
        self._schedule_empty_draft_presence(event)
        if not self._reactions_enabled():
            return
        chat_id = getattr(event.source, "chat_id", None)
        message_id = getattr(event, "message_id", None)
        if chat_id and message_id:
            await self._set_reaction(chat_id, message_id, "\U0001f440")

    async def on_processing_complete(self, event: MessageEvent, outcome: ProcessingOutcome) -> None:
        """Swap the in-progress reaction for a final success/failure reaction.

        Unlike Discord (additive reactions), Telegram's set_message_reaction
        replaces all existing reactions in one call — no remove step needed.
        """
        if not self._reactions_enabled():
            return
        chat_id = getattr(event.source, "chat_id", None)
        message_id = getattr(event, "message_id", None)
        if chat_id and message_id and outcome != ProcessingOutcome.CANCELLED:
            await self._set_reaction(
                chat_id,
                message_id,
                "\U0001f44d" if outcome == ProcessingOutcome.SUCCESS else "\U0001f44e",
            )
