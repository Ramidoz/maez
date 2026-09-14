from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field, replace

from core.actions.execution_identity import new_root_id as _new_root_id
from pathlib import Path
from typing import Any, Iterator, Literal, Mapping

from core.egress.gate import (
    EgressDecision,
    EgressRequest,
    decide_egress,
    load_or_create_telemetry_key,
)
from core.egress.provenance import ProvenancedText


BotRoute = Literal["owner_private", "voice_owner_private", "public_stranger"]
AudienceClass = Literal["bonded_owner", "public_stranger"]
CONTENT_FREE_MESSAGE_KINDS = frozenset(
    {
        "transport_control",
        "typing",
        "reaction",
        "callback_answer",
        "draft_presence",
    }
)


@dataclass(frozen=True)
class TelegramInteractiveMarkup:
    """Content-aware shape for Telegram inline keyboards and callbacks."""

    labels: tuple[str, ...] = ()
    callback_data_classes: tuple[str, ...] = ()
    button_count: int = 0


@dataclass(frozen=True)
class TelegramEgressEnvelope:
    bot_route: BotRoute
    audience_class: AudienceClass
    chat_id: str
    message_kind: str
    content: ProvenancedText | None
    caption: ProvenancedText | None
    interactive_markup: TelegramInteractiveMarkup | None
    media_ref: str | None
    reply_to: str | None
    source_ref: str
    request_id: str
    metadata: Mapping[str, object] = field(default_factory=dict)
    allow_legacy_shadow_send: bool = False
    # Identity Spine V0 closure: the identity of THIS send attempt, minted
    # when the envelope is built — the earliest boundary that owns it — and
    # independent of any owner turn. `request_id` stays transport identity
    # and corroborates; it is not a second lived root.
    execution_root_id: str = field(default_factory=_new_root_id)


@dataclass(frozen=True)
class TelegramEgressResult:
    sent: bool
    decision: EgressDecision
    message_id: str | None = None
    reason_codes: tuple[str, ...] = ()
    maez_visible_diagnostic: None = None
    raw_response: Mapping[str, object] = field(default_factory=dict)
    execution_root_id: str = ""


def legacy_text_envelope(
    *,
    bot_route: BotRoute,
    audience_class: AudienceClass,
    chat_id: str,
    text: str,
    source_ref: str,
    request_id: str | None = None,
    message_kind: str = "text",
    metadata: Mapping[str, object] | None = None,
    allow_shadow_send: bool = True,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route=bot_route,
        audience_class=audience_class,
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=ProvenancedText.from_raw_conservative(text, source_ref=source_ref),
        caption=None,
        interactive_markup=None,
        media_ref=None,
        reply_to=None,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
        allow_legacy_shadow_send=allow_shadow_send,
    )


def with_interactive_markup(
    envelope: TelegramEgressEnvelope,
    interactive_markup: TelegramInteractiveMarkup,
) -> TelegramEgressEnvelope:
    return replace(envelope, interactive_markup=interactive_markup)


def owner_multispan_envelope(
    *,
    chat_id: str,
    content: ProvenancedText,
    source_ref: str,
    bot_route: BotRoute = "owner_private",
    request_id: str | None = None,
    message_kind: str = "text",
    metadata: Mapping[str, object] | None = None,
    interactive_markup: TelegramInteractiveMarkup | None = None,
    reply_to: str | None = None,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route=bot_route,
        audience_class="bonded_owner",
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=content,
        caption=None,
        interactive_markup=interactive_markup,
        media_ref=None,
        reply_to=reply_to,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
    )


def public_multispan_envelope(
    *,
    chat_id: str,
    content: ProvenancedText,
    source_ref: str,
    request_id: str | None = None,
    message_kind: str = "text",
    metadata: Mapping[str, object] | None = None,
    interactive_markup: TelegramInteractiveMarkup | None = None,
    reply_to: str | None = None,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route="public_stranger",
        audience_class="public_stranger",
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=content,
        caption=None,
        interactive_markup=interactive_markup,
        media_ref=None,
        reply_to=reply_to,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
    )


def owner_transport_control_envelope(
    *,
    chat_id: str,
    source_ref: str,
    bot_route: BotRoute = "owner_private",
    request_id: str | None = None,
    message_kind: str = "transport_control",
    metadata: Mapping[str, object] | None = None,
    reply_to: str | None = None,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route=bot_route,
        audience_class="bonded_owner",
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=None,
        caption=None,
        interactive_markup=None,
        media_ref=None,
        reply_to=reply_to,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
    )


def public_transport_control_envelope(
    *,
    chat_id: str,
    source_ref: str,
    request_id: str | None = None,
    message_kind: str = "transport_control",
    metadata: Mapping[str, object] | None = None,
    reply_to: str | None = None,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route="public_stranger",
        audience_class="public_stranger",
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=None,
        caption=None,
        interactive_markup=None,
        media_ref=None,
        reply_to=reply_to,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
    )


def owner_media_envelope(
    *,
    chat_id: str,
    message_kind: str,
    caption: ProvenancedText | None,
    media_ref: str,
    source_ref: str,
    bot_route: BotRoute = "owner_private",
    request_id: str | None = None,
    metadata: Mapping[str, object] | None = None,
    interactive_markup: TelegramInteractiveMarkup | None = None,
    reply_to: str | None = None,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route=bot_route,
        audience_class="bonded_owner",
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=None,
        caption=caption,
        interactive_markup=interactive_markup,
        media_ref=str(media_ref),
        reply_to=reply_to,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
    )


def public_media_envelope(
    *,
    chat_id: str,
    message_kind: str,
    caption: ProvenancedText | None,
    media_ref: str,
    source_ref: str,
    request_id: str | None = None,
    metadata: Mapping[str, object] | None = None,
    interactive_markup: TelegramInteractiveMarkup | None = None,
    reply_to: str | None = None,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route="public_stranger",
        audience_class="public_stranger",
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=None,
        caption=caption,
        interactive_markup=interactive_markup,
        media_ref=str(media_ref),
        reply_to=reply_to,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
    )


def owner_text_envelope(
    *,
    bot_route: BotRoute = "owner_private",
    chat_id: str,
    text: str,
    source_ref: str,
    request_id: str | None = None,
    message_kind: str = "text",
    metadata: Mapping[str, object] | None = None,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route=bot_route,
        audience_class="bonded_owner",
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=ProvenancedText.maez_authored_owner_third_party_transport(
            text,
            source_ref=source_ref,
        ),
        caption=None,
        interactive_markup=None,
        media_ref=None,
        reply_to=None,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
    )


def public_text_envelope(
    *,
    chat_id: str,
    text: str,
    source_ref: str,
    request_id: str | None = None,
    message_kind: str = "text",
    metadata: Mapping[str, object] | None = None,
) -> TelegramEgressEnvelope:
    return TelegramEgressEnvelope(
        bot_route="public_stranger",
        audience_class="public_stranger",
        chat_id=str(chat_id),
        message_kind=message_kind,
        content=ProvenancedText.maez_authored_public_third_party_transport(
            text,
            source_ref=source_ref,
        ),
        caption=None,
        interactive_markup=None,
        media_ref=None,
        reply_to=None,
        source_ref=source_ref,
        request_id=request_id or _request_id(),
        metadata=metadata or {},
    )


def send_telegram(
    *,
    envelope: TelegramEgressEnvelope | object,
    bot: object,
) -> TelegramEgressResult:
    return asyncio.run(send_telegram_async(envelope=envelope, bot=bot))


async def send_telegram_async(
    *,
    envelope: TelegramEgressEnvelope | object,
    bot: object,
) -> TelegramEgressResult:
    if not isinstance(envelope, TelegramEgressEnvelope):
        decision = decide_egress(envelope)
        return TelegramEgressResult(
            sent=False,
            decision=decision,
            reason_codes=decision.reason_codes,
            execution_root_id=str(getattr(envelope, "execution_root_id", "") or ""),
        )

    decision = _decide_envelope(envelope)
    await _write_diagnostic(envelope, decision)
    if decision.decision == "block" and not _legacy_shadow_allowed(envelope, decision):
        return TelegramEgressResult(
            sent=False,
            decision=decision,
            reason_codes=decision.reason_codes,
            execution_root_id=str(getattr(envelope, "execution_root_id", "") or ""),
        )

    if envelope.message_kind in {"transport_control", "typing", "reaction", "callback_answer"}:
        return TelegramEgressResult(
            sent=True,
            decision=decision,
            reason_codes=decision.reason_codes,
            execution_root_id=str(getattr(envelope, "execution_root_id", "") or ""),
        )

    text = decision.sanitized_text()
    if not text:
        text = _content_text(envelope)

    # E1 egress interval contract (2026-09-13): the interval is bounded by the
    # transport dispatch and its terminal result. `started_at` is stamped
    # immediately before the external API call begins; `ended_at` at the
    # terminal result — the API return, an explicit transport failure, a
    # timeout, or any other terminal exception. Nothing above this line has
    # dispatched anything, so refused, blocked and non-dispatching kinds never
    # acquire an interval.
    started_at = time.time()
    try:
        try:
            msg = await bot.send_message(chat_id=int(envelope.chat_id), text=text)
        except TypeError:
            msg = await bot.send_message(chat_id=envelope.chat_id, text=text)
    except Exception as exc:
        ended_at = time.time()
        await _write_sent_receipt(envelope, None, failure=f"{type(exc).__name__}: {exc}",
                                  started_at=started_at, ended_at=ended_at)
        raise
    ended_at = time.time()
    message_id = getattr(msg, "message_id", None)
    await _write_sent_receipt(envelope, message_id, started_at=started_at, ended_at=ended_at)
    return TelegramEgressResult(
        sent=True,
        decision=decision,
        message_id=str(message_id) if message_id is not None else None,
        reason_codes=decision.reason_codes,
        raw_response={"message_id": message_id} if message_id is not None else {},
        execution_root_id=str(getattr(envelope, "execution_root_id", "") or ""),
    )


async def call_telegram_method_async(
    *,
    envelope: TelegramEgressEnvelope | object,
    target: object,
    method_name: str,
    kwargs: Mapping[str, Any] | None = None,
) -> Any:
    """Evaluate egress, then call one Telegram library method inside chokepoint.

    Existing producers use many Telegram methods. This helper lets migration
    replace direct library calls without inventing a second transport booth.
    """

    if not isinstance(envelope, TelegramEgressEnvelope):
        decision = decide_egress(envelope)
        return TelegramEgressResult(
            sent=False,
            decision=decision,
            reason_codes=decision.reason_codes,
            execution_root_id=str(getattr(envelope, "execution_root_id", "") or ""),
        )

    kwargs_dict = dict(kwargs or {})
    envelope = _envelope_with_method_payload(envelope, kwargs_dict)
    decision = _decide_envelope(envelope)
    await _write_diagnostic(envelope, decision)
    if decision.decision == "block" and not _legacy_shadow_allowed(envelope, decision):
        return TelegramEgressResult(
            sent=False,
            decision=decision,
            reason_codes=decision.reason_codes,
            execution_root_id=str(getattr(envelope, "execution_root_id", "") or ""),
        )
    if decision.decision == "redact":
        kwargs_dict = _kwargs_with_sanitized_payload(envelope, decision, kwargs_dict)
    method = getattr(target, method_name)
    try:
        result = await method(**kwargs_dict)
    except Exception as exc:
        await _write_sent_receipt(envelope, None, failure=f"{type(exc).__name__}: {exc}")
        raise
    await _write_sent_receipt(envelope, getattr(result, "message_id", None))
    return result


def _legacy_shadow_allowed(
    envelope: TelegramEgressEnvelope,
    decision: EgressDecision,
) -> bool:
    return (
        envelope.allow_legacy_shadow_send
        and decision.decision == "block"
        and "unclassified" in decision.reason_codes
        and (
            (
                bool(decision.origin_classes)
                and all(origin == "unclassified" for origin in decision.origin_classes)
            )
            or (
                not decision.origin_classes
                and envelope.message_kind in CONTENT_FREE_MESSAGE_KINDS
            )
        )
    )


def _envelope_with_method_payload(
    envelope: TelegramEgressEnvelope,
    kwargs: Mapping[str, Any],
) -> TelegramEgressEnvelope:
    text_value = kwargs.get("text")
    caption_value = kwargs.get("caption")
    if text_value is None and caption_value is None:
        return envelope
    content = envelope.content
    caption = envelope.caption
    if text_value is not None:
        content = _payload_text_with_existing_provenance(
            existing=content,
            text=str(text_value),
            source_ref=envelope.source_ref,
        )
    if caption_value is not None:
        caption = _payload_text_with_existing_provenance(
            existing=caption,
            text=str(caption_value),
            source_ref=f"{envelope.source_ref}:caption",
        )
    return replace(envelope, content=content, caption=caption)


def _payload_text_with_existing_provenance(
    *,
    existing: ProvenancedText | None,
    text: str,
    source_ref: str,
) -> ProvenancedText:
    if existing is not None and existing.spans:
        if existing.text == text:
            return existing
    return ProvenancedText.from_raw_conservative(text, source_ref=source_ref)


def _kwargs_with_sanitized_payload(
    envelope: TelegramEgressEnvelope,
    decision: EgressDecision,
    kwargs: Mapping[str, Any],
) -> dict[str, Any]:
    kwargs_dict = dict(kwargs)
    sanitized_iter = iter(decision.sanitized_segments)
    content_text = _sanitized_text_for(envelope.content, sanitized_iter)
    caption_text = _sanitized_text_for(envelope.caption, sanitized_iter)
    if content_text is not None and "text" in kwargs_dict:
        kwargs_dict["text"] = content_text
    if caption_text is not None and "caption" in kwargs_dict:
        kwargs_dict["caption"] = caption_text
    return kwargs_dict


def _sanitized_text_for(
    text: ProvenancedText | None,
    sanitized_iter: Iterator[str],
) -> str | None:
    if text is None:
        return None
    parts: list[str] = []
    for _span in text.spans:
        try:
            parts.append(next(sanitized_iter))
        except StopIteration:
            return text.text
    return "".join(parts)


def _decide_envelope(envelope: TelegramEgressEnvelope) -> EgressDecision:
    call_class = (
        "owner_third_party_transport_send"
        if envelope.audience_class == "bonded_owner"
        else "public_third_party_transport_send"
    )
    if not _segments(envelope) and envelope.message_kind in CONTENT_FREE_MESSAGE_KINDS:
        return EgressDecision(
            decision="allow",
            sanitized_segments=[],
            reason_codes=("content_free_transport_control_allowed",),
            call_class=call_class,
            destination=f"telegram:{envelope.bot_route}:{envelope.audience_class}",
            caller=envelope.source_ref,
            request_id=envelope.request_id,
            origin_classes=(),
            original_char_count=0,
        )
    return decide_egress(
        EgressRequest(
            call_class=call_class,
            destination=f"telegram:{envelope.bot_route}:{envelope.audience_class}",
            caller=envelope.source_ref,
            request_id=envelope.request_id,
            segments=_segments(envelope),
        )
    )


def _segments(envelope: TelegramEgressEnvelope):
    segments = []
    if envelope.content is not None:
        segments.extend(envelope.content.to_egress_segments())
    if envelope.caption is not None:
        segments.extend(envelope.caption.to_egress_segments())
    return segments


async def _write_diagnostic(
    envelope: TelegramEgressEnvelope,
    decision: EgressDecision,
) -> None:
    path = _diagnostic_path()
    row = _diagnostic_row(envelope, decision)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    except Exception:
        if decision.decision != "allow":
            raise


async def _write_sent_receipt(
    envelope: TelegramEgressEnvelope,
    message_id: object,
    *,
    failure: str | None = None,
    started_at: float | None = None,
    ended_at: float | None = None,
) -> None:
    """Identity Spine V0: what the transport actually returned.

    The API hands back a message_id on every successful send; until now it
    was read and dropped. This row binds it to the same `request_id` the
    decision row carries, so the sent artifact can be joined to its cause
    by identity rather than by clock. Never raises: the message is already
    delivered and a receipt failure must not be mistaken for a send failure.
    """
    if message_id is None and failure is None:
        return
    try:
        from core.actions.execution_identity import current_turn_root, provenance_class

        key = load_or_create_telemetry_key()
        chat_digest = hmac.new(key, str(envelope.chat_id).encode("utf-8"), hashlib.sha256).hexdigest()
        row = {
            "schema_version": "telegram-egress-sent-v1",
            # `timestamp` is the historical field and keeps its meaning (the
            # receipt's write instant). The interval fields are NEW and
            # prospective: historical rows are never backfilled.
            "timestamp": time.time(),
            "started_at": started_at,
            "ended_at": ended_at,
            "duration_ms": (int(max(0.0, ended_at - started_at) * 1000)
                            if started_at is not None and ended_at is not None else None),
            "interval_basis": ("transport_dispatch_to_terminal_result"
                               if started_at is not None and ended_at is not None else None),
            "request_id": envelope.request_id,
            "execution_root_id": str(getattr(envelope, "execution_root_id", "") or ""),
            # Terminal evidence of the send OPERATION. The API's own return
            # is the channel's result (WC1 for the send). A transport error
            # is an attempt with no consequence; it never carries a
            # message_id and never reads as completed.
            "execution_started": True,
            "execution_completed": failure is None,
            "result_status": "sent" if failure is None else "transport_error",
            "failure_reason": (failure or "")[:400],
            **({"message_id": str(message_id),
                "transport_return": {"message_id": str(message_id)}}
               if failure is None else {}),
            "turn_root_id": current_turn_root(),
            "provenance_class": provenance_class(),
            "chat_id_digest": f"hmac-sha256:{chat_digest}",
            "message_kind": envelope.message_kind,
            "source_ref": envelope.source_ref,
        }
        path = _sent_receipt_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    except Exception:
        pass


def _sent_receipt_path() -> Path:
    """Sent receipts live beside the decision diagnostics, not inside them.

    The decision file is one schema per line and existing consumers read
    it that way; the transport receipt is a second schema keyed by the same
    `request_id`, so it gets its own file and the join is by identity.
    """
    override = os.environ.get("MAEZ_TELEGRAM_EGRESS_SENT_LOG")
    if override:
        return Path(override)
    from core.actions.execution_identity import isolated_sink

    return isolated_sink(_diagnostic_path().with_name("telegram_egress_sent.jsonl"))


def _diagnostic_row(
    envelope: TelegramEgressEnvelope,
    decision: EgressDecision,
) -> dict[str, object]:
    key = load_or_create_telemetry_key()
    content_text = _content_text(envelope)
    content_digest = hmac.new(key, content_text.encode("utf-8"), hashlib.sha256).hexdigest()
    media_ref_digest = None
    if envelope.media_ref:
        media_digest = hmac.new(
            key,
            str(envelope.media_ref).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        media_ref_digest = f"hmac-sha256:{media_digest}"
    chat_digest = hmac.new(
        key,
        str(envelope.chat_id).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    from core.actions.execution_identity import current_turn_root, provenance_class

    return {
        "schema_version": "telegram-egress-diagnostic-v1",
        "timestamp": time.time(),
        "request_id": envelope.request_id,
        # Identity Spine V0: the turn this send belongs to, and which life
        # the writing process is living. Both mechanical, neither inferred.
        "turn_root_id": current_turn_root(),
        "provenance_class": provenance_class(),
        "execution_root_id": str(getattr(envelope, "execution_root_id", "") or ""),
        "bot_route": envelope.bot_route,
        "audience_class": envelope.audience_class,
        "chat_id_digest": f"hmac-sha256:{chat_digest}",
        "message_kind": envelope.message_kind,
        "origin_classes": list(decision.origin_classes),
        "decision": decision.decision,
        "reason_codes": list(decision.reason_codes),
        "source_ref": envelope.source_ref,
        "char_count": len(content_text),
        "content_digest": f"hmac-sha256:{content_digest}",
        "media_ref_digest": media_ref_digest,
        "interactive_markup": _markup_metadata(envelope.interactive_markup, key),
    }


def _markup_metadata(
    markup: TelegramInteractiveMarkup | None,
    key: bytes,
) -> dict[str, object] | None:
    if markup is None:
        return None
    label_digest = hmac.new(
        key,
        "|".join(markup.labels).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return {
        "button_count": markup.button_count,
        "label_count": len(markup.labels),
        "callback_data_classes": list(markup.callback_data_classes),
        "label_digest": f"hmac-sha256:{label_digest}",
    }


def _content_text(envelope: TelegramEgressEnvelope) -> str:
    parts: list[str] = []
    if envelope.content is not None:
        parts.append(envelope.content.text)
    if envelope.caption is not None:
        parts.append(envelope.caption.text)
    return "".join(parts)


def _diagnostic_path() -> Path:
    override = os.environ.get("MAEZ_TELEGRAM_EGRESS_LOG")
    if override:
        return Path(override)
    try:
        from core.infra import paths as _paths
        default = _paths.logs_dir() / "telegram_egress_diagnostics.jsonl"
    except Exception:
        default = Path(__file__).resolve().parents[2] / "logs" / "telegram_egress_diagnostics.jsonl"
    # Identity Spine V0: 831 historical rows in this file are `test:*`
    # writes from suites that never redirected it. Same repair as the
    # receipts sink — a test process without an override writes elsewhere.
    from core.actions.execution_identity import isolated_sink

    return isolated_sink(default)

def _request_id() -> str:
    return f"tg-{int(time.time() * 1000)}-{secrets.token_hex(4)}"
