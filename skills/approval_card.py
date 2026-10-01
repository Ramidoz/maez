# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
r"""
Maez Approval Card — Session 11z Part 2, Step 9c.

Transport-agnostic approval card object + renderer(s). Today the only
renderer is TelegramTextRenderer, which posts the card as a Telegram
message and watches the chat for reactions / text replies to resolve
it. A future VoiceRenderer (desk mic + speaker or Telegram voice
message) will slot in at the same interface without changing the
card core, the pending store, or the reply classifier.

The card itself is just a CardRecord from core.pending_cards. The
renderer handles presentation; the reply classifier handles intent;
the pending store handles state. Every layer stays ignorant of the
others' internals so we can swap pieces out independently.

This module provides:

    format_card_text(card) -> str
        Pure function that formats a CardRecord as Telegram-flavored
        Markdown. Unit-testable. No I/O.

    TelegramTextRenderer(send_fn, edit_fn=None, react_fn=None)
        Constructed with plain callables so it never imports a specific
        Telegram library. Tests inject fakes; production wires up
        skills.telegram_voice helpers.

    format_resolution_text(card) -> str
        Formats the outcome notice after a card has been approved/
        denied/executed. Sent as a reply-to-message to keep the thread
        tidy.

    format_reminder_text(card) -> str
        Formats the "you asked me to check back about this" reminder
        when a deferred card's remind_at fires.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional, Protocol

from core.egress.provenance import ProvenancedText
from core.pending_cards import CardRecord, CardStatus

logger = logging.getLogger("maez.approval_card")


# ------------------------------------------------------------------ #
#  Pure formatters                                                     #
# ------------------------------------------------------------------ #

# Emoji header by audit decision
_DECISION_HEADER = {
    "APPROVE":            "🟢 Ready to run — your call",
    "APPROVE_WITH_CARD":  "🟡 Action pending your approval",
    "ESCALATE":           "🔴 Heavy scrutiny — needs your attention",
    "DENY":               "⛔ Blocked by audit",
}

_MAX_CONCERN       = 150


def _truncate(s: str, limit: int) -> str:
    if s is None:
        return ""
    s = str(s)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _infer_what(card: CardRecord) -> str:
    """Plain-English description of what this action does."""
    proposed = getattr(card, "proposed_action_summary", None)
    if proposed:
        return str(proposed).strip()

    plain = getattr(card, "plain_english", None)
    if plain:
        return str(plain).strip()

    params = card.params or {}
    reason = (card.reason or "").strip()

    # 2026-08-30, cards 126/127/128: `reason` won this race whenever it
    # was short, and for a chat-originated action `reason` is the OWNER'S
    # OWN MESSAGE ("chat: Proceed with that safe read-only observation").
    # The card therefore asked the owner to authorise their own sentence
    # while the command it would actually run was never shown.
    #
    # Consent must bind to a visible operation. The operation wins; the
    # reason is explanation, rendered separately by format_card_text.
    cmd = str(params.get("cmd", "")).strip()
    if cmd:
        return _describe_shell(cmd, reason)

    if reason and not reason.startswith("chat:") and len(reason) <= 200:
        return reason

    params = card.params or {}
    action = card.action or ""
    cmd = str(params.get("cmd", "")).strip()
    path = str(params.get("path", ""))

    if action == "run_shell" and cmd:
        return _describe_shell(cmd, reason)

    if action == "write_any_file" and path:
        return f"Write to file: {path}"

    return reason or action


def _describe_shell(cmd: str, reason: str) -> str:
    """Name the operation in plain English, always ending with the
    command itself so the owner authorises what will actually run."""
    label = None
    if True:
        for mgr, mgr_label in [
            ("flatpak install", "Install via Flathub app store"),
            ("snap install",    "Install via Snap"),
            ("apt-get install", "Install package"),
            ("apt install",     "Install package"),
            ("pip install",     "Install Python package"),
            ("npm install",     "Install Node package"),
        ]:
            if mgr in cmd:
                pkg = cmd.split()[-1].split("/")[-1]
                label = f"{mgr_label}: {pkg}"
                break
        else:
            if "add-apt-repository" in cmd:
                label = "Add a third-party software source"
            elif "systemctl" in cmd:
                label = "Control a system service"
            else:
                label = "Run a shell command"
    shown = _truncate(cmd, 300)
    return f"{label}\n\n`{shown}`"


def _infer_impact(card: CardRecord) -> str:
    """Plain-English risk/impact description."""
    decision = card.audit_decision or "APPROVE_WITH_CARD"

    if decision == "APPROVE":
        return "Read-only — nothing on your system changes"
    if decision == "ESCALATE":
        return "High risk — touches core system files"
    if decision == "DENY":
        return "Blocked — this action would be harmful"

    params = card.params or {}
    cmd = str(params.get("cmd", ""))
    path = str(params.get("path", ""))

    if "flatpak install" in cmd:
        return "Adds an app via Flathub. Sandboxed, easy to remove."
    if "snap install" in cmd:
        return "Adds an app via Snap. Sandboxed, easy to remove."
    if "apt-get install" in cmd or "apt install" in cmd:
        return "Installs a package on your system. Can be uninstalled."
    if "add-apt-repository" in cmd:
        return "Adds a third-party software source. Low risk."
    if "systemctl" in cmd:
        if "enable" in cmd or "start" in cmd:
            return "Starts or enables a system service."
        if "disable" in cmd or "stop" in cmd:
            return "Stops or disables a system service."
        return "Changes how a system service runs."
    if card.action == "write_any_file":
        if path.startswith("/etc") or path.startswith("/usr"):
            return "Modifies a system config file. Can be undone."
        return "Writes a file. Can be undone."
    if "sudo" in cmd:
        return "Needs admin access to run."

    return "Makes a change to your system."


def format_card_text(card: CardRecord) -> str:
    """Format a pending action as a conversational plain-English check-in."""
    what = _infer_what(card)
    impact = _infer_impact(card)

    lines = [what, "", f"_{impact}_"]

    if card.audit_decision == "ESCALATE" and card.audit_concerns:
        lines += ["", f"⚠️ {_truncate(str(card.audit_concerns[0]), _MAX_CONCERN)}"]

    lines += ["", "Want me to go ahead?", "", "_(👍 yes · 👎 no · or just reply)_"]
    return "\n".join(lines)


def format_reminder_text(card: CardRecord) -> str:
    """Formatted re-presentation when a deferred card's reminder fires."""
    what = _infer_what(card)
    ago = int(time.time() - card.created_at)
    hrs = ago // 3600
    mins = (ago % 3600) // 60
    ago_str = f"{hrs}h {mins}m ago" if hrs > 0 else f"{mins}m ago"
    defer_note = f" (you said: \"{_truncate(card.defer_reason or '', 60)}\")" if card.defer_reason else ""

    return (
        f"⏰ Checking back from {ago_str}{defer_note}\n\n"
        f"{what}\n\n"
        f"Still want me to go ahead? (👍 yes · 👎 no · or reply)"
    )


def format_resolution_text(card: CardRecord) -> str:
    """Formatted outcome notice after a card resolves. Sent as a reply
    to the original card message so it threads cleanly."""
    if card.status == CardStatus.DONE.value:
        out = _truncate(card.execution_output or "", 400)
        completed = getattr(card, "completed_action_summary", None)
        if completed:
            header = f"✅ {str(completed).strip()}"
            return f"{header}\n```\n{out}\n```" if out else header
        # Enriched user-facing reply for run_shell. The 2026-04-20
        # Telegram conversation surfaced this: a `systemctl is-active`
        # auto-execute rendered as bare `✅ Done.\n```\nactive\n```` —
        # the user had no context for what "active" referred to, and
        # asked "What is active?". Now we include what was intended
        # (plain_english) and what ran (cmd).
        if card.action == "run_shell":
            cmd = ""
            if isinstance(card.params, dict):
                cmd = str(card.params.get("cmd") or "")[:140]
            intent = (card.plain_english or "").strip()
            if intent:
                header = f"✅ {intent}"
            elif cmd:
                header = f"✅ Ran `{cmd}`"
            else:
                header = "✅ Done."
            if out:
                return f"{header}\n```\n{out}\n```"
            return f"{header} (no output)."
        return f"✅ Done.\n```\n{out}\n```" if out else "✅ Done."
    if card.status == CardStatus.FAILED.value:
        err = _truncate(card.execution_error or "(no error)", 400)
        return f"⚠️ Failed.\n```\n{err}\n```"
    if card.status == CardStatus.DENIED.value:
        note = f" ({card.resolution_notes})" if card.resolution_notes else ""
        return f"🛑 Not running this{note}."
    if card.status == CardStatus.EXPIRED.value:
        note = card.resolution_notes or "state changed since the card was created"
        return (
            f"⏹️ Card expired — {note}.\n"
            f"If you still want this, ask again and I'll re-run the audit against the current state."
        )
    if card.status == CardStatus.BLOCKED.value:
        # 2026-08-30. BLOCKED had no branch and fell through to the debug
        # string "(status: blocked)" — and `_block_s7_card` never sent a
        # notice at all, so on card 124 the owner said "Yes", S7 declined,
        # and nothing explained why.
        #
        # This is SUBSTRATE STATUS, not Maez speaking and not Maez
        # refusing. The owner consented; a separate execution authority
        # did not. Those are different things and the text says so.
        note = (card.resolution_notes or "").strip()
        detail = f" ({note})" if note else ""
        if getattr(card, "resolved_via", None) == "lineage":
            # R5b: refused for lacking a lineage identity, not by S7. The
            # stored resolved_via is the structural signal; the note is text.
            approved = bool(str(getattr(card, "resolved_by_user_id", "") or "").strip())
            why = note[len("lineage:"):].strip() if note.startswith("lineage:") else note
            return (
                "⚠️ Not run — this card has no lineage identity to execute under "
                f"({why}).\n"
                + ("Your approval was received; " if approved else "")
                + "nothing ran and nothing was observed."
            )
        # A receipt must describe the event that actually occurred.
        # `resolved_by_user_id` is set only when the owner's approval is
        # what brought the card to this gate. Without it, no approval
        # arrived — saying otherwise invents owner consent, which is the
        # one thing a substrate must never do.
        if str(getattr(card, "resolved_by_user_id", "") or "").strip():
            return (
                "🔒 Not run — this action needs additional S7/WebAuthn "
                f"execution authorization{detail}.\n"
                "Your approval was received; execution authority is "
                "separate and did not authorize it, so nothing ran and "
                "nothing was observed."
            )
        return (
            "🔒 Not run — this action could not be prepared for S7/WebAuthn "
            f"execution authorization{detail}.\n"
            "No approval was requested or received for it, and nothing "
            "ran and nothing was observed."
        )
    if card.status == CardStatus.APPROVED.value:
        return "✅ Approved. Running now."
    if card.status == CardStatus.RUNNING.value:
        return "⏳ Running…"
    if card.status == CardStatus.DEFERRED.value:
        if card.remind_at:
            in_s = int(card.remind_at - time.time())
            if in_s >= 3600:
                when = f"in {in_s // 3600}h {(in_s % 3600) // 60}m"
            elif in_s >= 60:
                when = f"in {in_s // 60}m"
            else:
                when = "shortly"
            return f"⏸️ Deferred — I'll check back {when}."
        return "⏸️ Deferred — I'll hold it until you bring it up."
    return f"(status: {card.status})"


# ------------------------------------------------------------------ #
#  Renderer protocol                                                   #
# ------------------------------------------------------------------ #

def _card_receipt_id(card) -> int:
    """A stable positive int identity for the card's ledger receipt.

    ``pending_card_id`` is an INTEGER column while ``request_id`` is a
    hex token, so the token is folded deterministically. Same card ->
    same id, always; never zero.
    """
    rid = str(getattr(card, "request_id", "") or "")
    return int(hashlib.sha256(rid.encode("utf-8")).hexdigest()[:12], 16) or 1


class CardRenderer(Protocol):
    """Transport-agnostic interface every renderer must satisfy."""

    def present(self, card: CardRecord) -> Optional[str]:
        """Post the card to its channel. Return a channel_message_id
        string that the pending-cards store can later use to look up
        the card when a reply/reaction arrives."""
        ...

    def re_present(self, card: CardRecord) -> Optional[str]:
        """Re-post a deferred card after its reminder fires. May return
        a new channel_message_id if the renderer posts a fresh message."""
        ...

    def send_resolution(self, card: CardRecord) -> None:
        """Post the outcome notice, threaded to the original card if the
        channel supports threading."""
        ...


# ------------------------------------------------------------------ #
#  Telegram text renderer                                              #
# ------------------------------------------------------------------ #

@dataclass
class TelegramTextRenderer:
    """Renders cards to a Telegram chat as text messages.

    Constructed with plain callables so this module never imports the
    Telegram library directly. Production wires these up to
    skills/telegram_voice.py; tests inject fakes.

    send_message_fn signature:
        (chat_id: str, text: str, reply_to: Optional[str] = None) -> str
        returns the posted message_id (as string)
    """

    chat_id: str
    send_message_fn: Callable[..., str]
    edit_message_fn: Optional[Callable[..., None]] = None

    @staticmethod
    def _telegram_payload(text: str, *, source_ref: str) -> ProvenancedText:
        spans = []
        saw_value_line = False
        in_code_fence = False
        for line in str(text).splitlines(keepends=True):
            if line.strip().startswith("```"):
                in_code_fence = not in_code_fence
                spans.extend(
                    ProvenancedText.system_bounded_query(
                        line,
                        source_ref=f"{source_ref}:code_fence",
                    ).spans
                )
                continue
            if in_code_fence:
                spans.extend(
                    ProvenancedText.tool_result_public(
                        line,
                        source_ref=f"{source_ref}:execution_output",
                    ).spans
                )
                continue
            if ": " not in line:
                if line.strip() and not saw_value_line:
                    saw_value_line = True
                    spans.extend(
                        ProvenancedText.owner_message_context(
                            line,
                            source_ref=f"{source_ref}:summary",
                        ).spans
                    )
                    continue
                spans.extend(
                    ProvenancedText.system_bounded_query(
                        line,
                        source_ref=f"{source_ref}:static",
                    ).spans
                )
                continue
            label, value = line.split(": ", 1)
            spans.extend(
                ProvenancedText.system_bounded_query(
                    f"{label}: ",
                    source_ref=f"{source_ref}:label",
                ).spans
            )
            spans.extend(
                ProvenancedText.owner_message_context(
                    value,
                    source_ref=f"{source_ref}:value",
                ).spans
            )
        return ProvenancedText.from_spans(spans)

    def present(self, card: CardRecord) -> Optional[str]:
        text = format_card_text(card)
        try:
            msg_id = self.send_message_fn(
                self.chat_id,
                self._telegram_payload(
                    text,
                    source_ref=f"approval_card:{card.request_id}:present",
                ),
            )
            return str(msg_id) if msg_id is not None else None
        except Exception:
            return None

    def re_present(self, card: CardRecord) -> Optional[str]:
        text = format_reminder_text(card)
        try:
            reply_to = card.channel_message_id
            msg_id = self.send_message_fn(
                self.chat_id,
                self._telegram_payload(
                    text,
                    source_ref=f"approval_card:{card.request_id}:reminder",
                ),
                reply_to=reply_to,
            )
            return str(msg_id) if msg_id is not None else None
        except Exception:
            return None

    def send_resolution(self, card: CardRecord) -> None:
        text = format_resolution_text(card)
        # A3 CLASS CLOSURE (owner-ruled 2026-08-28). Closed HERE, at the
        # single production renderer, rather than at the nine call sites
        # in decision_pipeline — proven owner-facing-only before landing:
        # this is the one production CardRenderer implementation, it
        # sends through a Telegram payload, and the only other
        # implementations are a __main__ self-test double and two test
        # doubles. Future call sites inherit the closure automatically.
        #
        # Recorded as approval_decision, NOT system_event: the schema
        # makes this a first-class kind (requiring audit_verdict +
        # pending_card_id, forbidding event_origin), and flattening
        # approval/rejection AUTHORITY into organ speech was ruled out.
        # The card receipt is preserved as pending_card_id.
        #
        # Recording never gates the send: it runs first only so a
        # transport failure cannot erase the decision from the record,
        # and it never raises (the seam dead-letters durably).
        try:
            from core.ledger.recorder import record_approval_decision

            record_approval_decision(
                surface=str(getattr(card, "channel", "") or "telegram_text"),
                raw_text=text,
                audit_verdict={
                    "decision": card.audit_decision,
                    "confidence": card.audit_confidence,
                    "reasoning": card.audit_reasoning,
                    "summary": card.audit_summary,
                    "concerns": list(card.audit_concerns or []),
                    "mitigations": list(card.audit_mitigations or []),
                    "audit_request_id": card.audit_request_id,
                    "status": card.status,
                },
                pending_card_id=_card_receipt_id(card),
            )
        except Exception:
            logger.exception(
                "A3 approval-decision record failed for card %s; the "
                "resolution ships regardless", getattr(card, "request_id", "?")
            )
        try:
            reply_to = card.channel_message_id
            self.send_message_fn(
                self.chat_id,
                self._telegram_payload(
                    text,
                    source_ref=f"approval_card:{card.request_id}:resolution",
                ),
                reply_to=reply_to,
            )
        except Exception:
            pass


# ------------------------------------------------------------------ #
#  Self-test                                                           #
# ------------------------------------------------------------------ #

if __name__ == "__main__":
    print("=== approval_card self-test ===\n")

    # Build a CardRecord by hand (no sqlite dependency in this test)
    now = time.time()
    card = CardRecord(
        request_id="test_abc",
        created_at=now - 600,
        updated_at=now,
        status="open",
        action="run_shell",
        params={"cmd": "sudo apt install cowsay", "reason": "fun"},
        reason="fun",
        audit_decision="APPROVE_WITH_CARD",
        audit_confidence=0.88,
        audit_reasoning="Standard apt install from a trusted Debian repo. Reversible via apt remove. No covenant paths touched.",
        audit_concerns=["modifies system packages", "requires sudo"],
        audit_mitigations=["apt remove cowsay will undo it"],
        audit_summary="installs cowsay via apt",
        audit_answers={},
        intent_category="SYSTEM_MODIFICATION",
        lane="lane_2",
        state_hash="deadbeef",
        channel="telegram_text",
        chat_id="chat_1",
        user_id="rohit",
    )

    # Format card
    text = format_card_text(card)
    print("-- card text --")
    print(text)
    print()
    assert "sudo apt install cowsay" in text
    assert "modifies system packages" in text
    assert "🟡" in text
    assert "👍" in text and "👎" in text
    print("  ✓ card text contains cmd, concerns, decision emoji, reactions hint")

    # Format reminder
    card.defer_reason = "wait an hour"
    reminder = format_reminder_text(card)
    print("-- reminder text --")
    print(reminder)
    print()
    assert "Checking back" in reminder
    assert "wait an hour" in reminder
    assert "sudo apt install cowsay" in reminder
    print("  ✓ reminder text contains defer reason + cmd")

    # Resolution: done
    card.status = "done"
    card.execution_output = "Reading package lists...\nE: cowsay already installed"
    res = format_resolution_text(card)
    print("-- resolution (done) --")
    print(res)
    print()
    assert "✅ Done" in res
    assert "already installed" in res
    print("  ✓ done resolution")

    # Resolution: failed
    card.status = "failed"
    card.execution_error = "apt: lock file in use"
    res = format_resolution_text(card)
    assert "⚠️ Failed" in res
    print("  ✓ failed resolution")

    # Resolution: denied
    card.status = "denied"
    card.resolution_notes = "changed my mind"
    res = format_resolution_text(card)
    assert "🛑 Not running" in res
    assert "changed my mind" in res
    print("  ✓ denied resolution")

    # Resolution: expired
    card.status = "expired"
    card.resolution_notes = "state hash changed"
    res = format_resolution_text(card)
    assert "expired" in res
    assert "re-run the audit" in res
    print("  ✓ expired resolution")

    # Resolution: deferred with future reminder
    card.status = "deferred"
    card.remind_at = time.time() + 3700
    res = format_resolution_text(card)
    assert "Deferred" in res
    assert ("1h" in res or "61m" in res)
    print("  ✓ deferred resolution with reminder")

    # --- Renderer ---
    sent = []

    def fake_send(chat_id, text, reply_to=None):
        msg_id = f"msg_{len(sent)+1}"
        sent.append({"chat_id": chat_id, "text": text, "reply_to": reply_to, "id": msg_id})
        return msg_id

    renderer = TelegramTextRenderer(chat_id="chat_1", send_message_fn=fake_send)

    # Reset card to open to test present
    card.status = "open"
    card.remind_at = None
    msg_id = renderer.present(card)
    assert msg_id == "msg_1"
    assert "sudo apt install cowsay" in sent[-1]["text"]
    assert sent[-1]["reply_to"] is None
    print(f"  ✓ renderer.present → msg_id={msg_id}")

    # Record the channel message id as the store would
    card.channel_message_id = msg_id

    # Defer + re-present
    card.status = "deferred"
    card.defer_reason = "busy right now"
    card.remind_at = time.time() - 10  # due
    msg_id2 = renderer.re_present(card)
    assert msg_id2 == "msg_2"
    assert sent[-1]["reply_to"] == "msg_1"  # threaded to original
    assert "Checking back" in sent[-1]["text"]
    print("  ✓ renderer.re_present threads to original msg")

    # Resolution notice
    card.status = "done"
    card.execution_output = "installed successfully"
    renderer.send_resolution(card)
    assert sent[-1]["reply_to"] == "msg_1"
    assert "✅" in sent[-1]["text"]
    print("  ✓ renderer.send_resolution threads to original msg")

    print(f"\n{len(sent)} Telegram messages sent during test")
    print("=== approval_card self-test complete ===")
