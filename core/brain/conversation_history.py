# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Chat-history → messages[] conversion — 2026-04-24 gap closure.

The incident: on 2026-04-24 04:42 Maez answered an owner question about
`stanford-iris-lab/meta-harness` (grounded via web_search tool, real
repo with 622 stars). At 04:53 the owner asked "You think it'll be
useful for you? How will it make you better in layman's terms" — and
Maez replied "I don't know what 'it' refers to. Our last exchange was
about my general capabilities."

Root cause: `daemon.handle_message` built its synthesis request with
only `[system, user]` in the messages array — no prior-turn context.
Memory recall ran against the new text ("you think it'll be useful")
but had zero semantic overlap with "meta-harness", so recall did not
surface the 04:42 turn. The "AMBIGUOUS REFERENT RULE" prompt fired on
a context that genuinely had no referent. The adapter already pulls
the last 3 exchanges for tool-planning in brain_loop; it wasn't
threading them into synthesis.

This helper parses the adapter-cleaned exchange format
(`"Rohit: <user>\\nMaez: <reply>"`) into a list of alternating
user/assistant messages that can be inserted between the system
prompt and the current turn."""
from __future__ import annotations

from typing import Iterable

# Cleaned exchange shape: "<display_name>: <msg>\nMaez: <reply>" —
# owner prefix is prefix-agnostic (split on first ":" of line 1) so no
# name is hardcoded and future display_name changes don't break
# parsing of historical rows.
_ASSISTANT_MARKER = "\nMaez:"
_LEGACY_ENVELOPE_PREFIX = "the owner ("
_PROTECTED_PROMPT_REFUSAL_MARKERS = (
    "protected covenant",
    "system-prompt",
    "system prompt",
)
# 2026-08-30, D1 defect B. The old placeholder read "[Maez declined to
# quote its private instructions.]" — and Maez did not decline. On the
# 22:06 turn `output_command_guard` discarded a model draft the owner
# never saw and substituted its own refusal. Threading that back as an
# assistant-authored decision taught the next turn a false autobiography:
# at 00:21 the immediately preceding "assistant" message was that
# sentence, and Maez went on to describe itself as a language model with
# no local capability.
#
# The line that must survive is: a model generating a draft is NOT the
# substrate permitting delivery. The replacement text keeps the original
# content-light property (no protected marker words are re-injected) and
# does not reconstruct or speculate about the discarded draft.
# 2026-08-30: ONE definition of authorship, shared with the owner-reply
# provenance repair. Previously this module carried its own wording while
# `delivered_origin` carried another; two definitions of "who said this"
# is exactly the confusion both repairs exist to remove.
try:
    from core.cognition.delivered_origin import (
        ORIGIN_SUBSTRATE_GUARD_REPLACEMENT as _GUARD_ORIGIN,
        substrate_event_text as _substrate_event_text,
    )

    _PROTECTED_PROMPT_REFUSAL_PLACEHOLDER = _substrate_event_text(_GUARD_ORIGIN)
except Exception:  # pragma: no cover - keep history threading alive
    _PROTECTED_PROMPT_REFUSAL_PLACEHOLDER = (
        "[SUBSTRATE DELIVERY EVENT: a safety guard replaced Maez's reply "
        "before it was delivered. Maez did not decline and did not author "
        "these words.]"
    )


def _is_protected_prompt_refusal(text: str) -> bool:
    """True iff this stored reply is a whole-reply substrate substitution.

    Typed identity first: `full_substitution_category` matches the exact
    string the guard writes, so current rows are classified without
    guessing. The lowercase heuristic is retained only for rows stored
    before the guard's substitution text was registered.
    """
    if not text:
        return False
    try:
        from core.safety.output_command_guard import full_substitution_category

        if full_substitution_category(text) is not None:
            return True
    except Exception:  # pragma: no cover - guard import is best-effort
        pass
    lowered = text.lower()
    return (
        "protected" in lowered
        and "refus" in lowered
        and any(marker in lowered for marker in _PROTECTED_PROMPT_REFUSAL_MARKERS)
    )


def _split_exchange(
    content: str, declared_origin: str | None = None
) -> tuple[str, str] | None:
    """Return (user_msg, assistant_reply) for a cleaned exchange, or
    None if the shape doesn't match. Shape requirement: line 1 must
    carry a `Name:` prefix (anything before the first `:`), and
    somewhere below there must be a `\\nMaez:` assistant marker.
    Either field empty → reject (no point polluting messages[] with
    empty turns). Legacy envelope rows (start with
    "the owner (<surface>):") are explicitly rejected because they
    carry hundreds of lines of turn-state / forbidden-rule envelope
    text between the user question and the Maez reply — that noise
    would flood the synthesis prompt if threaded in verbatim."""
    if not content:
        return None
    first_line, _, _ = content.partition("\n")
    if not first_line:
        return None
    if first_line.startswith(_LEGACY_ENVELOPE_PREFIX):
        return None
    colon = first_line.find(":")
    if colon <= 0:
        return None
    pos = content.find(_ASSISTANT_MARKER)
    if pos < 0:
        return None
    user_msg = first_line[colon + 1:].strip()
    assistant_msg = content[pos + len(_ASSISTANT_MARKER):].strip()
    if not user_msg or not assistant_msg:
        return None
    if _is_protected_prompt_refusal(assistant_msg):
        return user_msg, _PROTECTED_PROMPT_REFUSAL_PLACEHOLDER
    # 2026-08-30. Same invariant as the guard repair above, one seam
    # further out: a reply the SUBSTRATE delivered (an error fallback,
    # a guard substitution) must not be threaded back as Maez's speech.
    #
    # On 13:27 an error fallback was stored as "Maez: I hit a local brain
    # error while answering."; at 13:54 focused recall handed that row to
    # the model as Maez's previous answer, and the model repeated it.
    #
    # Typed origin is authoritative when the entry carries it. For rows
    # written before that existed — and for cleaned chat_history strings
    # that carry no metadata — exact identity against the substrate's own
    # constants classifies it. Rendering only: the stored bytes are never
    # touched.
    #
    # Authorship Continuity Pass (2026-09-05). This used to replace the
    # whole reply whenever authorship was not model_output — including
    # when authorship was merely UNKNOWN. That protected the attribution
    # by destroying the record: 45,755 archived rows predate the origin
    # instrument and are not corrupt, they are silent. `render_history_reply`
    # keeps the delivered text and the Maez-side delivery role, and states
    # that nobody recorded who wrote it. Substrate-authored replies are
    # still replaced, because there the first-person wording itself is the
    # false claim.
    try:
        from core.cognition.delivered_origin import (
            render_history_reply,
            resolve_origin,
        )

        origin = resolve_origin(
            declared=declared_origin, delivered_text=assistant_msg
        )
        return user_msg, render_history_reply(assistant_msg, origin)
    except Exception:  # pragma: no cover - never break history threading
        pass
    return user_msg, assistant_msg


def declared_origin_of_entry(entry: dict | None) -> str | None:
    """Authorship stamped on a chat-history entry, by either route.

    Adapter entries stamp it at the top level; rows read back from the raw
    archive carry it inside `metadata`, because that is where the store
    keeps it. Reading only the first route meant every STORED substrate
    reply fell through to identity matching and, not being one of the two
    literals that path knows, was rendered as Maez's own speech (proven
    2026-09-02). Returns None — never a manufactured value — when the
    entry carries nothing, so the caller decides what absence means.
    """
    if not isinstance(entry, dict):
        return None
    from core.cognition.delivered_origin import _ORIGIN_METADATA_KEYS

    for key in _ORIGIN_METADATA_KEYS:
        value = str(entry.get(key) or "").strip()
        if value:
            return value
    meta = entry.get("metadata")
    if isinstance(meta, dict):
        for key in _ORIGIN_METADATA_KEYS:
            value = str(meta.get(key) or "").strip()
            if value:
                return value
    return None


def history_to_messages(
    chat_history: Iterable[dict] | None,
) -> list[dict]:
    """Turn adapter chat-history entries into llm_client messages[]
    pairs. Oldest first, newest last — matches conversational order.

    Each input entry is a dict with a `"content"` field in the shape
    `"Rohit: <user_text>\\nMaez: <reply_text>"` (as produced by
    `skills.surface.maez_adapter._clean_exchange`). Other fields are
    ignored. Entries that don't match the shape (legacy envelope,
    empty, None) are silently skipped rather than flooding the
    synthesis prompt with unparseable noise."""
    if not chat_history:
        return []
    out: list[dict] = []
    for entry in chat_history:
        if not isinstance(entry, dict):
            continue
        # A future adapter may stamp the typed origin on the entry; when
        # it does, that wins over identity matching.
        # The typed origin reaches this renderer by two routes. Adapter
        # entries stamp it at the top level; rows read back from the raw
        # archive carry it inside `metadata`, because that is where the
        # store keeps it. Reading only the first route meant every
        # STORED substrate reply fell through to identity matching and,
        # not being one of the two literals that path knows, was
        # rendered as Maez's own speech — the exact defect the typed
        # origin exists to prevent (proven 2026-09-02).
        pair = _split_exchange(
            entry.get("content") or "",
            declared_origin_of_entry(entry),
        )
        if pair is None:
            continue
        user_msg, assistant_msg = pair
        out.append({"role": "user", "content": user_msg})
        out.append({"role": "assistant", "content": assistant_msg})
    return out


def latest_dialogue_anchor_text(chat_history: Iterable[dict] | None) -> str:
    """Return the newest safe user/Maez pair for continuity evidence.

    Uses `history_to_messages()` so protected-prompt refusals are represented by
    a content-light placeholder, not by the raw refusal string or protected
    marker words.
    """
    messages = history_to_messages(chat_history)
    pairs: list[tuple[str, str]] = []
    pending_user: str | None = None
    for message in messages:
        role = message.get("role")
        content = (message.get("content") or "").strip()
        if not content:
            continue
        if role == "user":
            pending_user = content
        elif role == "assistant" and pending_user:
            pairs.append((pending_user, content))
            pending_user = None
    if not pairs:
        return ""
    user_text, assistant_text = pairs[-1]
    return f"User: {user_text}\nMaez: {assistant_text}"
