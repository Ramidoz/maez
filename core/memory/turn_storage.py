"""Preserve the boundary between an owner's words and web-grounded replies."""
import collections

from core.infra.env_flags import strict_env_flag

# All owner surfaces use the same historical Layer 0 tag.
OWNER_EXCHANGE_TYPE = "telegram_exchange"

StoreSpec = collections.namedtuple(
    "StoreSpec",
    ["content", "provenance_source", "trust_tier", "turn_link_id",
     "is_owner_record", "delivered_text_origin"],
    # `delivered_text_origin` defaults to model_output so every existing
    # construction keeps its meaning: unless a producer says otherwise,
    # the reply is Maez's own words.
    defaults=("model_output",),
)


def decide_turn_storage(*, source, text, reply, web_grounded, hygiene_enabled,
                        delivered_text_origin="model_output"):
    """Decide how to persist a finished Telegram turn.

    Web-grounded turns (flag on) split into two linked records so Maez's reply is
    stored untrusted under self_web_claim WITHOUT the owner's words inheriting that
    downgrade — and WITHOUT writing the old combined record (no duplicate). All other
    cases keep the single combined lived record."""
    # 2026-08-30: the delivered text is stored verbatim either way — what
    # the owner saw is history and is never rewritten. What travels with
    # it now is WHO produced it, so dialogue rendering can stop
    # attributing substrate output to Maez.
    if hygiene_enabled and web_grounded:
        import uuid as _uuid
        link = _uuid.uuid4().hex
        return [
            StoreSpec(f"the owner ({source}): {text}", "user_utterance", "lived",
                      link, True, "model_output"),
            StoreSpec(f"Maez: {reply}", "self_web_claim", "untrusted", link,
                      False, delivered_text_origin),
        ]
    return [
        StoreSpec(f"the owner ({source}): {text}\nMaez: {reply}",
                  "user_utterance", "lived", None, True, delivered_text_origin),
    ]


def store_surface_turn(memory, *, source, text, reply, chat_id, search_receipts,
                       delivered_text_origin="model_output"):
    """Apply the same provenance rule on the standalone GUI and legacy Telegram."""
    specs = decide_turn_storage(
        source=source, text=text, reply=reply,
        web_grounded=any(
            isinstance(r, dict) and r.get("status") == "ok"
            for r in (search_receipts or ())
        ),
        hygiene_enabled=strict_env_flag("MAEZ_SELF_CLAIM_HYGIENE_ENABLED"),
        delivered_text_origin=delivered_text_origin,
    )
    for spec in specs:
        # Preserve these surfaces' original transcript format for ordinary chat.
        content = spec.content if spec.turn_link_id else f"the owner asked: {text}\nMaez replied: {reply}"
        memory.store_telegram(
            content, provenance_source=spec.provenance_source, trust_tier=spec.trust_tier,
            delivered_text_origin=spec.delivered_text_origin, turn_link_id=spec.turn_link_id,
            origin_surface=source, chat_id=chat_id, owner_chars=len(text),
        )
