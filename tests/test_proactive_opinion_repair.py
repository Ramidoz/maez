# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Regressions for the two proactive-opinion defects of 2026-08-30.

DEFECT 1 — `raw.get(limit=20)` has no ordering and returned the twenty
OLDEST rows of a 44,174-row archive: April disk snapshots already tagged
`historical_artifact`, every one quoting 65.6%.

DEFECT 2 — the decision to speak was made about a model candidate, but
the text actually sent could be the audit's whole-reply substitution.
Twice that day the owner received "I'm not sure about that right now."
with no one having decided to say it.
"""
from __future__ import annotations

import hashlib
import json
import os
import unittest
from unittest.mock import Mock, patch
from datetime import datetime, timedelta, timezone

import pytest

from core.cognition import speech_transition
from core.cognition.recent_observations import (
    REFUSED_NONMONOTONIC,
    recent_observation_window,
    render_observation_window,
    window_receipt,
)
from core.safety.self_claim_audit import is_all_flagged_fallback

NOW = datetime(2026, 8, 30, 12, 0, 0, tzinfo=timezone.utc)
APRIL = datetime(2026, 4, 6, 22, 58, 0, tzinfo=timezone.utc)

APRIL_TEXT = (
    "It is Monday evening, and Rohit appears to be engaged in active "
    "development. The `/` partition is at 65.6% capacity, which is "
    "approaching a level that may require cleanup soon."
)


class FakeCollection:
    """Chroma-shaped collection whose get() honours limit/offset over an
    explicit row order — so a test can put new rows anywhere in internal
    id order and prove selection does not depend on it."""

    def __init__(self, rows):
        self._rows = list(rows)  # [(id, text, ts, integrity[, type])]

    def count(self):
        return len(self._rows)

    def get(self, limit=None, offset=0, include=None, **kwargs):
        window = self._rows[offset : offset + limit] if limit else self._rows[offset:]
        return {
            "ids": [r[0] for r in window],
            "documents": [r[1] for r in window],
            "metadatas": [
                {"timestamp": r[2].isoformat(), "integrity": r[3],
                 "type": r[4] if len(r) > 4 else ""} for r in window
            ],
        }


def _april_cluster(n=20):
    """The real cluster: 20 identical 65.6% rows, tagged historical."""
    return [
        (f"apr-{i}", APRIL_TEXT, APRIL + timedelta(minutes=i), "historical_artifact")
        for i in range(n)
    ]


def _filler(n, start):
    return [
        (f"fill-{i}", f"routine observation {i}", start + timedelta(minutes=i), "")
        for i in range(n)
    ]


class TemporalWindowTests(unittest.TestCase):
    def test_44k_history_plus_three_new_rows_surfaces_the_three_newest(self):
        """The witness case. New rows sit at the END of internal id order
        (append-only, as production writes them); selection must come from
        recorded time, and the three newest must be at the recent end."""
        rows = _april_cluster() + _filler(44_000, APRIL + timedelta(days=1))
        fresh = [
            ("new-1", "fresh one", NOW - timedelta(minutes=3), ""),
            ("new-2", "fresh two", NOW - timedelta(minutes=2), ""),
            ("new-3", "fresh three", NOW - timedelta(minutes=1), ""),
        ]
        window, reason = recent_observation_window(
            FakeCollection(rows + fresh), window_size=20
        )

        self.assertEqual(reason, "ok")
        # Newest last, in true time order.
        self.assertEqual(
            [i.row_id for i in window.items[-3:]], ["new-1", "new-2", "new-3"]
        )
        self.assertEqual(window.newest.row_id, "new-3")

    def test_new_rows_found_regardless_of_internal_id_position(self):
        """Same three rows, now shuffled into arbitrary positions inside
        the scanned pool. Internal order must not decide the outcome."""
        fresh = [
            ("new-1", "fresh one", NOW - timedelta(minutes=3), ""),
            ("new-2", "fresh two", NOW - timedelta(minutes=2), ""),
            ("new-3", "fresh three", NOW - timedelta(minutes=1), ""),
        ]
        tail = _filler(150, APRIL + timedelta(days=1))
        # New rows interleaved BACKWARDS and mid-pool: newest first,
        # oldest last, nowhere near the end of internal order.
        scrambled = [fresh[2]] + tail[:60] + [fresh[0]] + tail[60:] + [fresh[1]]
        rows = _april_cluster() + _filler(44_000, APRIL + timedelta(days=1)) + scrambled

        window, reason = recent_observation_window(
            FakeCollection(rows), window_size=20
        )
        self.assertEqual(reason, "ok")
        self.assertEqual(
            [i.row_id for i in window.items[-3:]], ["new-1", "new-2", "new-3"]
        )

    def test_april_65_6_cluster_cannot_become_the_current_window(self):
        """The exact defect: the April cluster is first in internal order.
        It must never again be selected as the recent window."""
        rows = _april_cluster() + _filler(44_000, APRIL + timedelta(days=1))
        window, reason = recent_observation_window(
            FakeCollection(rows), window_size=20
        )

        self.assertEqual(reason, "ok")
        self.assertNotIn("apr-0", window.row_ids)
        for item in window.items:
            self.assertNotEqual(item.timestamp.month, 4, "April row selected")
            self.assertNotIn("65.6%", item.text)
        self.assertEqual(
            sum(1 for i in window.items if i.integrity == "historical_artifact"), 0
        )

    def test_history_is_retained_not_deleted(self):
        """`historical_artifact` rows stay in the archive and may still be
        selected when they genuinely are the newest — they are just
        labelled, never dropped for being old."""
        # The tagged rows here ARE the newest, so they are selected —
        # proving age alone never disqualifies a row.
        rows = _filler(300, APRIL) + [
            (f"hist-{i}", APRIL_TEXT, NOW - timedelta(minutes=5 - i),
             "historical_artifact")
            for i in range(5)
        ]
        window, reason = recent_observation_window(
            FakeCollection(rows), window_size=5
        )
        self.assertEqual(reason, "ok")
        self.assertTrue(all(i.integrity == "historical_artifact" for i in window.items))
        rendered = render_observation_window(window, now=NOW)
        self.assertIn("[historical_artifact]", rendered)

    def test_refuses_when_insertion_order_is_not_time_correlated(self):
        """If the oldest-by-id rows are newer than the whole tail pool,
        the offset assumption is broken. Refuse rather than mislabel."""
        newest_at_head = [("head-new", "newest", NOW, "")]
        rows = newest_at_head + _filler(44_000, APRIL)
        window, reason = recent_observation_window(
            FakeCollection(rows), window_size=20
        )
        self.assertIsNone(window)
        self.assertEqual(reason, REFUSED_NONMONOTONIC)
        self.assertEqual(window_receipt(window, reason)["window"], "refused")

    def test_pool_boundary_is_a_known_limit_not_a_silent_one(self):
        """Honest limit. Chroma cannot range-filter an ISO string
        (`$gte` raises) and a full fetch of this archive fails outright
        ("too many SQL variables"), so only a bounded tail pool is
        scanned. A newer row buried in the UNSCANNED MIDDLE is therefore
        not selected.

        This test exists so that limit is recorded rather than assumed
        away. The head probe covers the case where the archive's oldest
        rows are newer than the tail; the middle is not covered, and the
        cost of that is a stale-but-plausible window, never a mislabelled
        historical one.
        """
        buried = ("buried-new", "newest but mid-archive", NOW, "")
        rows = (
            _filler(20_000, APRIL)
            + [buried]
            + _filler(20_000, APRIL + timedelta(days=40))
        )
        window, reason = recent_observation_window(
            FakeCollection(rows), window_size=20
        )
        self.assertEqual(reason, "ok")
        self.assertNotIn("buried-new", window.row_ids)
        # What it must NOT do is present April as current.
        for item in window.items:
            self.assertNotEqual(item.timestamp.month, 4)

    def test_rendered_window_carries_time_and_age(self):
        rows = _filler(300, NOW - timedelta(hours=5))
        window, _ = recent_observation_window(FakeCollection(rows), window_size=3)
        rendered = render_observation_window(window, now=NOW)
        self.assertIn("2026-08-30T", rendered)
        self.assertRegex(rendered, r"\d+[smhd] ago")


class PostAuditOutboundTests(unittest.TestCase):
    """DEFECT 2: generating a candidate is not choosing a message."""

    FALLBACK = "I'm not sure about that right now."

    def test_full_substitution_is_detected_typed(self):
        self.assertTrue(is_all_flagged_fallback(self.FALLBACK))
        self.assertTrue(is_all_flagged_fallback(f"  {self.FALLBACK}  "))
        self.assertFalse(is_all_flagged_fallback("The disk sat at 65.6% all week."))
        self.assertFalse(is_all_flagged_fallback(""))

    def test_full_audit_omission_produces_no_send(self):
        sent, log = _run_opinion(audited=self.FALLBACK)
        self.assertEqual(sent, [], "fallback was sent through the proactive mouth")
        self.assertIn("outcome=suppressed", log)
        self.assertIn("reason=full_audit_omission", log)
        self.assertIn("sent=false", log)

    def test_partial_rewrite_with_surviving_content_still_sends(self):
        sent, log = _run_opinion(
            draft="Two claims here. One is ungrounded.",
            audited="Two claims here.",
        )
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "Two claims here.")
        self.assertIn("rewritten=True", log)
        self.assertIn("outcome=sent", log)

    def test_empty_after_audit_produces_no_send(self):
        sent, log = _run_opinion(audited="   ")
        self.assertEqual(sent, [])
        self.assertIn("reason=empty_after_audit", log)

    def test_model_returns_nothing_no_send_unchanged(self):
        sent, log = _run_opinion(draft="NOTHING")
        self.assertEqual(sent, [])
        self.assertIn("decision=nothing", log)

    def test_normal_novel_opinion_still_sends_owner_envelope(self):
        sent, log = _run_opinion(
            draft="Your replication unit has been failing since 00:12.",
            audited="Your replication unit has been failing since 00:12.",
        )
        self.assertEqual(len(sent), 1)
        text, source_ref = sent[0]
        self.assertEqual(source_ref, "daemon:proactive_opinion")
        self.assertIn("replication", text)
        self.assertIn("outcome=sent", log)

    def test_refused_window_aborts_before_any_llm_call(self):
        sent, log = _run_opinion(window_refused=True)
        self.assertEqual(sent, [])
        self.assertIn("stage=abort", log)
        self.assertIn(REFUSED_NONMONOTONIC, log)

    def test_every_stage_shares_one_correlation_id(self):
        _sent, log = _run_opinion(
            draft="something worth saying here", audited="something worth saying here"
        )
        ids = {
            line.split("id=")[1].split()[0]
            for line in log.splitlines()
            if "proactive_opinion id=" in line
        }
        self.assertEqual(len(ids), 1, f"expected one correlation id, got {ids}")
        for stage in ("stage=window", "stage=candidate", "stage=audit", "stage=send"):
            self.assertIn(stage, log)


def _run_opinion(**kwargs):
    run = _drive_opinion(**kwargs)
    return run.sent, run.log


def _drive_opinion(*, draft="a genuinely novel observation", audited=None,
                   window_refused=False, audit_mode="noop", deliveries=(True,),
                   interval=None, audit_details=None, rows=None, enabled=True,
                   transition_path=None, envelope=None):
    """Drive the real `_check_proactive_opinion` with stubbed dependencies.

    Stubs only the collaborators (memory, LLM, audit, telegram); the
    method under test is the production one.
    """
    import io
    import logging
    import types

    from daemon import maez_daemon

    sent: list[tuple[str, str]] = []

    daemon = maez_daemon.MaezDaemon.__new__(maez_daemon.MaezDaemon)
    daemon.cycle_count = 500

    def send(envelope):
        sent.append((envelope.content.text, envelope.source_ref))
        return outcomes.pop(0)

    outcomes = list(deliveries)
    daemon.telegram = types.SimpleNamespace(send_envelope=send)
    daemon._record_speech_transition = Mock(wraps=daemon._record_speech_transition)
    daemon._build_audit_evidence_envelope = lambda **kw: envelope
    daemon.memory = types.SimpleNamespace(raw=None, store=Mock())

    if window_refused:
        rows = [("head-new", "newest", NOW, "")] + _filler(500, APRIL)
    elif rows is None:
        rows = _filler(500, NOW - timedelta(hours=3))
    daemon.memory.raw = FakeCollection(rows)
    daemon.memory.raw.add = Mock()

    drafts = [draft] * len(deliveries) if isinstance(draft, str) else draft
    responses = [
        types.SimpleNamespace(message=types.SimpleNamespace(content=text)) for text in drafts
    ]

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("maez")
    logger.addHandler(handler)
    prior_level = logger.level
    logger.setLevel(logging.INFO)

    import core.llm_client as llm_client
    import core.safety.audited_output as audited_output

    def _fake_audit(text, **kw):
        # Mirror the real out-parameter contract so the producer sees the
        # same shape production gives it.
        if audit_mode == "raises":
            raise RuntimeError("audit failed")
        sink = kw.get("outcome")
        if sink is not None:
            sink.update({"mode": audit_mode, "rewritten": audited is not None and audited != text,
                         "flag_count": 0, **(audit_details or {})})
        return text if audited is None else audited

    env = {
        maez_daemon.PROACTIVE_OPINION_FLAG: "1",
        speech_transition.FLAG: "1" if transition_path else "0",
    }
    if interval is not None:
        env["MAEZ_PROACTIVE_MIN_INTERVAL_S"] = str(interval)
    try:
        with (
            patch.dict(os.environ, env),
            patch.object(speech_transition, "_log_path", return_value=transition_path),
            patch.object(llm_client, "chat", side_effect=responses) as chat,
            patch.object(audited_output, "audit_assistant_text", side_effect=_fake_audit) as audit,
            patch("core.memory.root_ancestry.read_all", return_value=[]),
            patch("core.memory.root_ancestry.record"),
            patch("core.cognition.cognitive_ancestry.enabled", return_value=False),
        ):
            if not enabled:
                os.environ.pop(maez_daemon.PROACTIVE_OPINION_FLAG)
            for _ in deliveries:
                daemon._check_proactive_opinion()
        daemon.memory.raw.add.assert_not_called()
        assert daemon.memory.store.call_count == sum(value is True for value in deliveries[:len(sent)])
    finally:
        logger.removeHandler(handler)
        logger.setLevel(prior_level)
    return types.SimpleNamespace(daemon=daemon, chat=chat, audit=audit, sent=sent, log=stream.getvalue())


# Synthetic reproduction of the 217-character message at position 19 of 20.
PREVIOUS = (
    "The river gauge near the old riverside railway bridge has held steady for three "
    "hours despite the rain upstream. The lower footpath is still visible from the "
    "north bank, and the water has stayed below the bottom step."
)
DISTINCT = "The overnight backup finished and the checksum matches."
HISTORICAL = "The disk was at 65.6% capacity."


def _echo_rows(previous=PREVIOUS):
    return _filler(17, NOW - timedelta(minutes=20)) + [
        ("history", HISTORICAL, NOW - timedelta(minutes=2), "historical_artifact"),
        ("sent", previous, NOW - timedelta(minutes=1), "", "proactive_opinion"),
        ("ordinary", DISTINCT, NOW, "", "telegram_exchange"),
    ]


def test_sent_label_is_opt_in_and_aperture_hashes_the_exact_prompt_block():
    from core.cognition.envelope_builder import render_envelope_for_prompt

    rows = _echo_rows()
    window, _ = recent_observation_window(FakeCollection(rows))
    assert "already_sent_to_owner" not in render_observation_window(window, now=NOW)
    envelope = {"signals_present": ["memory window of last 20 raw entries"]}
    run = _drive_opinion(rows=rows, draft=DISTINCT, envelope=envelope)
    prompt = run.chat.call_args.kwargs["messages"][0]["content"]
    assert run.audit.call_args.kwargs["evidence_envelope"] is envelope
    body, rendered = prompt.rsplit("\n\n", 1)
    assert rendered == render_envelope_for_prompt(envelope)
    block, tail = body.split("as a current observation.\n\n")[1].rsplit("\n\n", 1)
    assert tail == (
        "You may send one message to the owner now, or send nothing.\n"
        "If you send one, write only that message in 1-2 sentences.\n"
        "If not, respond with exactly: NOTHING"
    )
    assert block.count("[already_sent_to_owner]") == 1
    assert f") [already_sent_to_owner]\n{PREVIOUS}" in block
    assert f") [historical_artifact]\n{HISTORICAL}" in block
    assert block.endswith(f") [recent_telegram_exchange]\n{DISTINCT}")
    receipt = run.daemon._record_speech_transition.call_args.kwargs
    aperture = receipt["context_aperture"]
    assert aperture["context_block_sha256"] == hashlib.sha256(block.encode()).hexdigest()
    assert aperture["context_block_chars"] == len(block)
    assert receipt["prompt_sha256"] == hashlib.sha256(prompt.encode()).hexdigest()


@pytest.mark.parametrize(("draft", "audited"), [
    (PREVIOUS, None),
    (PREVIOUS.upper().replace(", ", "   ").replace(".", "!"), None),
    ("“" + PREVIOUS.replace("The", "Ｔｈｅ") + "”", None),
    (". ".join(reversed(PREVIOUS.rstrip(".").split(". "))) + ".", None),
    (PREVIOUS.split(". ")[1], None),
    (PREVIOUS.replace(". ", " "), None),
    (PREVIOUS, DISTINCT),
    (DISTINCT, PREVIOUS),
], ids=["exact", "formatting", "nfkc-quotes", "reversed", "one-sentence",
        "removed-period", "draft-only", "audit-only"])
def test_window_echo_in_draft_or_audited_text_is_suppressed(draft, audited, tmp_path):
    assert len(PREVIOUS) == 217
    path = tmp_path / "proactive_speech_transitions.jsonl"
    run = _drive_opinion(rows=_echo_rows(), draft=draft, audited=audited, transition_path=path)
    assert not run.sent
    run.daemon.memory.store.assert_not_called()
    assert not hasattr(run.daemon, "_last_proactive_delivery_mono")
    run.daemon._record_speech_transition.assert_called_once()
    receipt = json.loads(path.read_text())
    assert receipt["decision"] == "speak"
    assert receipt["delivery_state"] == "suppressed"
    assert receipt["delivery_reason"] == "duplicate_recent_proactive"
    assert receipt["final_text"] == ""
    assert receipt["post_audit_text"] == (audited or " ".join(draft.split()))
    assert (f"proactive_opinion id={receipt['candidate_id']} cycle=500 stage=suppress "
            "reason=duplicate_recent_proactive sent=false") in run.log


def test_last_confirmed_audited_delivery_brakes_echo_with_no_archive_row():
    from daemon import maez_daemon

    with patch.object(maez_daemon, "time") as clock:
        clock.monotonic.side_effect = [100, 200, 201]
        run = _drive_opinion(draft=(DISTINCT, PREVIOUS), audited=PREVIOUS,
                             deliveries=(True, True), interval=0)
    assert run.sent == [(PREVIOUS, "daemon:proactive_opinion")]
    assert run.daemon.memory.store.call_count == 1
    assert run.daemon._last_proactive_delivery_mono == 100
    assert run.daemon._record_speech_transition.call_args.kwargs["delivery_reason"] == (
        "duplicate_recent_proactive"
    )


@pytest.mark.parametrize("age, expected_sends", [
    (86_399, 1), (86_400, 2), (30 * 86_400, 2),
], ids=["within-day", "day-boundary", "thirty-days"])
def test_process_local_echo_expires_outside_window(age, expected_sends):
    from daemon import maez_daemon

    with patch.object(maez_daemon, "time") as clock:
        clock.monotonic.side_effect = [100, 100 + age, 101 + age]
        run = _drive_opinion(draft=DISTINCT, deliveries=(True, True), interval=0)
    assert run.sent == [(DISTINCT, "daemon:proactive_opinion")] * expected_sends
    assert run.daemon.memory.store.call_count == expected_sends
    assert run.daemon._last_proactive_delivery_mono == (100 if expected_sends == 1 else 101 + age)


def test_expired_local_history_does_not_disable_window_matching():
    from daemon import maez_daemon

    with patch.object(maez_daemon, "time") as clock:
        clock.monotonic.side_effect = [100, 100 + 30 * 86_400]
        run = _drive_opinion(rows=_echo_rows(), draft=(DISTINCT, PREVIOUS),
                             deliveries=(True, True), interval=0)
    assert run.sent == [(DISTINCT, "daemon:proactive_opinion")]
    assert "reason=duplicate_recent_proactive" in run.log


@pytest.mark.parametrize("previous, update", [
    (DISTINCT, DISTINCT.replace("finished", "failed")),
    ("The front door sensor says the door is closed.",
     "The front door sensor says the door is open."),
    ("The web service is running and responding normally now.",
     "The web service is not running and responding normally now."),
    ("Your meeting with Alice is still on for tomorrow.",
     "Your meeting with Bob is still on for tomorrow."),
    ("The backup has been failing for two nights running.",
     "The backup has been failing for five nights running."),
    (PREVIOUS, PREVIOUS.replace("held steady", "risen sharply").replace("stayed below", "climbed above")),
    (PREVIOUS, PREVIOUS.replace("held steady", "remained stable")),
    (PREVIOUS, "No longer true: " + PREVIOUS),
    (PREVIOUS, "Just a quick note: " + PREVIOUS),
    ("The train leaves at 8 p.m. tomorrow.", "The train leaves at 8 p.m."),
], ids=["backup-failed", "door-open", "negation", "name", "spelled-number",
        "gauge-reversal", "paraphrase", "negated-wrapper", "wrapper", "abbreviation"])
def test_changed_words_are_not_mechanical_echoes(previous, update):
    run = _drive_opinion(rows=_echo_rows(previous), draft=update)
    assert run.sent == [(update, "daemon:proactive_opinion")]
    assert run.daemon.memory.store.call_args.args == (update,)
    assert run.daemon._record_speech_transition.call_args.kwargs["delivery_state"] == "delivered"


def test_percent_spacing_alone_is_an_echo():
    run = _drive_opinion(rows=_echo_rows("Disk usage is 65.6 %."), draft="Disk usage is 65.6%.")
    assert not run.sent
    assert "reason=duplicate_recent_proactive" in run.log


@pytest.mark.parametrize("draft", [
    DISTINCT, HISTORICAL,
    PREVIOUS + " The footbridge upstream has now closed for repairs.",
    PREVIOUS.rstrip(".") + ", but the bridge just closed.",
    PREVIOUS.replace("three hours", "24 hours"),
])
def test_ordinary_history_and_material_updates_still_deliver(draft):
    run = _drive_opinion(rows=_echo_rows(), draft=draft)
    assert run.sent == [(draft, "daemon:proactive_opinion")]
    assert run.daemon.memory.store.call_args.args == (draft,)
    assert run.daemon.memory.store.call_args.kwargs["metadata"]["sent_to_owner"] is True
    assert run.daemon._last_proactive_delivery_mono > 0


def test_change_in_sign_is_a_new_reading():
    rows = _echo_rows("The temperature is -5°C.")
    run = _drive_opinion(rows=rows, draft="The temperature is 5°C.")
    assert run.sent == [("The temperature is 5°C.", "daemon:proactive_opinion")]


def test_proactive_inference_stays_closed_without_the_canonical_flag(monkeypatch):
    monkeypatch.setenv("MAEZ_ENABLE_PROACTIVE_OPINION", "1")
    run = _drive_opinion(rows=_echo_rows(), enabled=False)
    run.chat.assert_not_called()
    assert "stage=fail_closed" in run.log
    assert not run.sent


def test_duplicate_draft_does_not_bypass_degraded_audit():
    run = _drive_opinion(rows=_echo_rows(), draft=PREVIOUS, audit_mode="judge_unavailable")
    assert not run.sent
    assert "reason=judge_unavailable" in run.log
    assert "duplicate_recent_proactive" not in run.log


class JudgeUnavailableProactiveContractTests(unittest.TestCase):
    """Owner ruling, 2026-08-30. The proactive mouth is unsolicited, so a
    degraded audit fails CLOSED at the speech boundary — while cognition,
    the candidate, and the degraded-audit record all continue."""

    def test_judge_unavailable_produces_no_proactive_send(self):
        sent, log = _run_opinion(
            draft="The replication unit has been down since 00:12.",
            audited="The replication unit has been down since 00:12.",
            audit_mode="judge_unavailable",
        )
        self.assertEqual(sent, [], "proactive envelope sent with audit disabled")
        self.assertIn("reason=judge_unavailable", log)
        self.assertIn("sent=false", log)

    def test_candidate_and_audit_events_remain_observable(self):
        """Silence must stay causally legible: the candidate was formed,
        the audit ran degraded, and the send was suppressed — all visible
        under one correlation id."""
        _sent, log = _run_opinion(
            draft="Something genuinely worth saying.",
            audited="Something genuinely worth saying.",
            audit_mode="judge_unavailable",
        )
        self.assertIn("stage=candidate", log)
        self.assertIn("decision=speak", log)
        self.assertIn("stage=audit", log)
        self.assertIn("mode=judge_unavailable", log)
        self.assertIn("stage=send", log)
        ids = {
            line.split("id=")[1].split()[0]
            for line in log.splitlines()
            if "proactive_opinion id=" in line
        }
        self.assertEqual(len(ids), 1)

    def test_healthy_judge_still_sends(self):
        """The gate is scoped to the degraded mode, not to speech itself."""
        sent, _log = _run_opinion(
            draft="A real and novel observation.",
            audited="A real and novel observation.",
            audit_mode="noop",
        )
        self.assertEqual(len(sent), 1)

    def test_general_fail_open_contract_is_unchanged(self):
        """An ordinary owner-facing turn under the SAME degradation must
        behave exactly as before: text returned, nothing suppressed."""
        import core.safety.audited_output as audited_output
        import core.safety.self_claim_audit as sca

        original = "The disk has been flat at 65.6% for a week."

        class _Result:
            text = original
            rewritten = False
            mode = "judge_unavailable"
            flags = ()

        real = sca.audit
        sca.audit = lambda text, **kw: _Result()
        try:
            # No outcome dict — the historical call shape.
            plain = audited_output.audit_assistant_text(
                original, surface="telegram_surface"
            )
            # With one — additive only, same return value.
            sink = {}
            withsink = audited_output.audit_assistant_text(
                original, surface="telegram_surface", outcome=sink
            )
        finally:
            sca.audit = real

        self.assertEqual(plain, original, "owner reply path altered")
        self.assertEqual(withsink, original)
        self.assertEqual(sink["mode"], "judge_unavailable")

    def test_gate_is_scoped_to_the_proactive_producer_only(self):
        """Structural: the suppression lives inside
        `_check_proactive_opinion` and nowhere else, so owner replies,
        cards/receipts, other Telegram surfaces and private thoughts are
        untouched."""
        import inspect

        from daemon import maez_daemon

        source = inspect.getsource(maez_daemon)
        self.assertEqual(source.count("reason=judge_unavailable"), 1)
        producer = inspect.getsource(
            maez_daemon.MaezDaemon._check_proactive_opinion
        )
        self.assertIn("reason=judge_unavailable", producer)
        notice = inspect.getsource(maez_daemon.MaezDaemon._send_telegram_notice)
        self.assertNotIn("judge_unavailable", notice)

    def test_no_retry_queue_added(self):
        import inspect

        from daemon import maez_daemon

        producer = inspect.getsource(
            maez_daemon.MaezDaemon._check_proactive_opinion
        )
        for forbidden in ("retry_queue", "requeue", "_pending_opinion", "deferred_send"):
            self.assertNotIn(forbidden, producer)


class UntouchedSurfacesTests(unittest.TestCase):
    def test_owner_reply_path_untouched(self):
        """`_send_telegram_notice` and the v2 owner-reply flush are not
        modified by this repair; only the proactive producer changed."""
        import inspect

        from daemon import maez_daemon

        notice = inspect.getsource(maez_daemon.MaezDaemon._send_telegram_notice)
        self.assertIn("owner_multispan_envelope", notice)
        self.assertNotIn("is_all_flagged_fallback", notice)
        self.assertNotIn("recent_observation_window", notice)

    def test_no_authority_ledger_or_manifest_touched(self):
        with open("core/cognition/recent_observations.py") as handle:
            source = handle.read()
        for forbidden in ("ledger", "creation_manifest", "s7", "S7", "pending_card"):
            self.assertNotIn(forbidden, source)

    def test_no_quiet_hours_dedup_or_topic_ban_added(self):
        """Explicitly out of scope for this repair."""
        with open("core/cognition/recent_observations.py") as handle:
            source = handle.read().lower()
        for forbidden in ("quiet_hour", "cooldown", "dedup", "topic_ban", "blocklist"):
            self.assertNotIn(forbidden, source)


def test_temporal_strip_both_call_shapes():
    from daemon.maez_daemon import MaezDaemon

    text = "It is Monday evening. the meeting is on Monday."
    expected = "The meeting is on Monday."
    assert MaezDaemon._strip_temporal_phrases(text) == expected
    assert object.__new__(MaezDaemon)._strip_temporal_phrases(text) == expected


def test_stripped_candidate_reaches_audit_then_transport():
    sent, log = _run_opinion(draft="It is Monday evening. the meeting is on Monday.")
    assert sent == [("The meeting is on Monday.", "daemon:proactive_opinion")]
    assert "decision=speak" in log and "stage=audit" in log and "sent=true" in log


def test_only_confirmed_delivery_starts_spacing():
    sent, log = _run_opinion(deliveries=(False, True, True))
    assert len(sent) == 2 and log.count("sent=true") == 1
    assert "delivery_unconfirmed" in log and "min_interval" in log
    sent, _ = _run_opinion(draft=(PREVIOUS, DISTINCT), deliveries=(True, True), interval=0)
    assert len(sent) == 2


def test_spacing_expires_at_the_configured_interval():
    from daemon import maez_daemon

    with patch.object(maez_daemon, "time") as clock:
        clock.monotonic.side_effect = [100, 129, 130, 131]
        sent, log = _run_opinion(draft=(PREVIOUS, DISTINCT), deliveries=(True, True, True), interval=30)
    assert len(sent) == 2 and log.count("min_interval") == 1


def test_unavailable_audit_never_authorizes_outreach():
    for mode in ("judge_unavailable", "audit_error", "raises"):
        sent, log = _run_opinion(audit_mode=mode)
        assert not sent and "decision=speak" in log and "outcome=suppressed" in log


def test_telegram_transport_requires_successful_send():
    import asyncio
    from types import SimpleNamespace

    from core.egress.telegram_egress import owner_multispan_envelope
    from daemon.maez_daemon import MaezDaemon
    from skills import telegram_voice as voice

    sender = object.__new__(voice.TelegramVoice)
    sender._loop = Mock()
    sender.token = "fixture"
    sender.authorized_user = 123
    ref = "daemon:proactive_opinion"
    envelope = owner_multispan_envelope(
        bot_route="voice_owner_private", chat_id="", source_ref=ref,
        content=MaezDaemon._telegram_notice_content("A new observation.", source_ref=ref),
    )

    def run(coro, loop):
        return SimpleNamespace(result=lambda timeout: asyncio.run(coro))

    with (
        patch.object(asyncio, "run_coroutine_threadsafe", run),
        patch.object(voice, "Bot"),
        patch.object(voice, "_bot_send_message", side_effect=[
            SimpleNamespace(sent=False), OSError("offline"), SimpleNamespace(message_id=5),
        ]),
    ):
        assert sender.send_envelope(envelope) is False
        assert sender.send_envelope(envelope) is False
        assert sender.send_envelope(envelope) is True
        sender.token = ""
        assert sender.send_envelope(envelope) is False

def test_disabled_audit_is_not_permission_for_outreach():
    sent, _ = _run_opinion(audit_details={"skipped_reason": "env_disabled"})
    assert not sent


def test_guard_replacement_is_not_maez_speech():
    sent, _ = _run_opinion(audit_mode="guard_substitution", audit_details={
        "scope": "whole_reply", "text_origin": "substrate_guard_replacement"})
    assert not sent


@pytest.mark.parametrize("frame", [
    "the owner (telegram): What changed?\nMaez: ",
    "the owner asked: What changed?\nMaez replied: ",
    "Maez: ",
])
def test_reply_echo_only_and_opt_in_label(frame):
    rows = _echo_rows()[:-1] + [
        ("exchange", frame + DISTINCT + " Details follow.", NOW, "", "telegram_exchange")
    ]
    window, _ = recent_observation_window(FakeCollection(rows))
    assert "[recent_telegram_exchange]" not in render_observation_window(window)
    assert not _drive_opinion(rows=rows, draft=DISTINCT).sent
    assert not _drive_opinion(rows=rows, draft="A different observation.", audited=DISTINCT).sent
    assert _drive_opinion(rows=rows, draft="What changed?").sent
    assert _drive_opinion(rows=rows, draft=DISTINCT.replace("matches", "changed")).sent


if __name__ == "__main__":
    unittest.main()
