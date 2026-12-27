"""TEST_ONLY cold worker for tests/test_cross_session_dialogue_restart.py.

Two interpreters share disposable storage only. No live model, real identity,
Telegram connection or application startup. Never import this as a service.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
import urllib.request
from uuid import uuid4


START = datetime(2026, 12, 18, 15, tzinfo=UTC)
SURFACE = "telegram_surface"
CHAT = "875321"
ANSWER = "The harbor office might know."
QUESTION = "Would the silver camper fit on the lower deck of the island ferry?"
REJECT = "No, you misunderstood the arrangement."
WRAPPER = "\n\n[Private ordinary experience]\n"


def isolate(deps):
    root = Path(__file__).resolve().parents[2]
    scratch = Path.cwd()
    if not (
        sys.flags.isolated
        and sys.flags.no_site
        and sys.dont_write_bytecode
        and __debug__
        and os.environ.get("MAEZ_PROVENANCE_CLASS") == "test"
        and Path.home() == scratch
        and scratch.stat().st_mode & 0o777 == 0o700
        and scratch != root
    ):
        raise RuntimeError("requires the private pytest worker")

    def guard(event, args):
        if event == "socket.sendto" and args[0].family == socket.AF_UNIX and args[1] is None:
            return  # asyncio socketpair wakeup
        if event in (
            "socket.connect",
            "socket.bind",
            "socket.getaddrinfo",
            "socket.sendto",
            "subprocess.Popen",
            "os.system",
            "os.exec",
            "os.posix_spawn",
        ):
            raise PermissionError("TEST_ONLY offline")
        if event not in ("open", "sqlite3.connect", "os.listdir", "os.scandir"):
            return
        name = args[0]
        if not isinstance(name, (str, bytes, os.PathLike)) or name == ":memory:":
            return
        path = Path(os.path.abspath(os.fsdecode(name)))
        if path.is_relative_to(scratch) or path == Path("/dev/null"):
            return
        if event == "sqlite3.connect" or (
            event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        ):
            raise PermissionError("outside scratch")
        if path.is_relative_to("/home") and not (path.is_relative_to(root) or path.is_relative_to(deps)):
            raise PermissionError("outside checkout")

    os.umask(0o077)
    sys.addaudithook(guard)
    sys.path[:0] = [str(root), str(deps)]
    logging.disable(logging.CRITICAL)
    socket.socket.connect = Mock(side_effect=OSError("offline"))
    urllib.request.urlopen = Mock(side_effect=OSError("offline"))
    os.environ.update(
        MAEZ_RECALL_CITATION_RENDER_V2="1",
        MAEZ_INBOUND_CORE_V2="1",
        MAEZ_RECALL_TRIAD_ENABLED="1",
        MAEZ_HELD_NOW_ENABLED="1",
        MAEZ_LEAN_CONVERSATION_ENABLED="1",
        MAEZ_DIALOGUE_SEQUENCE_ENABLED="1",
        MAEZ_SHARED_EXECUTOR_MAX_WORKERS="1",
        MAEZ_LLM_BACKEND="llamacpp",
        MAEZ_CONTEXT_LIMIT_TOKENS="40960",
        MAEZ_CORRECTION_SPAN_SHADOW="1",
        MAEZ_CORRECTION_SPAN_SURFACE="1",
        MAEZ_INTAKE_FACULTY_SHADOW="1",
        MAEZ_IPHONE_INGEST_TOKEN="unused",
    )


class Raw:
    """Only Chroma's collection boundary is replaced. No embedding model."""

    path = Path("raw.jsonl")

    def rows(self):
        return [json.loads(line) for line in self.path.read_text().splitlines()] if self.path.exists() else []

    def add(self, *, ids, documents, metadatas):
        with self.path.open("a") as out:
            for row in zip(ids, documents, metadatas, strict=True):
                print(json.dumps(row), file=out)

    def count(self):
        return len(self.rows())

    def get(self, *, include, where=None, ids=None):
        rows = [
            row
            for row in self.rows()
            if (ids is None or row[0] in ids) and all(row[2].get(k) == v for k, v in (where or {}).items())
        ]
        return {key: [r[i] for r in rows] for i, key in enumerate(("ids", "documents", "metadatas"))}


class Clock(datetime):
    at = START

    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz) if tz else cls.at.astimezone().replace(tzinfo=None)


class Transport:
    """Inject only SSE bytes. The application parses, hashes, verifies and settles."""

    def __init__(self, note, confirmed):
        self.note = note
        self.confirmed = confirmed
        self.frames = []

    def connect(self, url, body, **kwargs):
        from tests.test_llamacpp_socket_stream import _FakeSocket, _wire

        messages = json.loads(body)["messages"]
        text, _, tail = messages[-1]["content"].partition(WRAPPER)
        packet = json.loads(tail.splitlines()[-1]) if tail else None
        self.frames.append((sha256(body).hexdigest(), messages, text, packet))
        answer = ANSWER
        if self.note and packet:
            source = next(s["id"] for s in packet["sources"] if s["kind"] == "interaction")
            answer += "\nEXPERIENCE:" + json.dumps(dict(op="retain", text=self.note, sources=[source]))
        events = [dict(index=0, delta=dict(content=answer)), dict(index=0, delta={}, finish_reason="stop")]
        data = [b"data: " + json.dumps(dict(choices=[event])).encode() + b"\n\n" for event in events]
        if self.confirmed:
            data.append(b"data: [DONE]\n\n")
        return _FakeSocket([_wire(*data)])


def fixture_direct_message(update, uid):
    """Accept only this test's synthetic shape and invented account. No SDK authority."""
    if type(update) is not NS or set(vars(update)) != {"message"} or type(uid) is not int or uid != int(CHAT):
        return None
    raw = update.message
    if type(raw) is not NS or set(vars(raw)) != {"text", "chat", "from_user"}:
        return None
    if (
        type(raw.chat) is NS
        and type(raw.from_user) is NS
        and type(raw.text) is str
        and type(getattr(raw.chat, "id", None)) is int
        and type(getattr(raw.from_user, "id", None)) is int
        and getattr(raw.from_user, "is_bot", None) is False
        and vars(raw.chat) == {"id": uid, "type": "private"}
        and vars(raw.from_user) == {"id": uid, "is_bot": False}
    ):
        return raw
    return None


async def platform_settlement(handler, event, reply, *, match):
    from core.egress.provenance import ProvenancedText
    from skills.surface.telegram_adapter import TelegramAdapter
    from skills.surface.platform_base import Delivered

    adapter = TelegramAdapter.__new__(TelegramAdapter)
    adapter._bot = object()
    adapter._owner_chat_id = CHAT
    adapter._on_send_hook = None
    adapter._message_handler = handler
    # No SDK call. The real adapter confirms id, chat and displayed words.
    adapter._egress_call = AsyncMock(
        return_value=NS(message_id=18, chat_id=int(CHAT) if match else 5, text=reply)
    )
    said = ProvenancedText.maez_authored_owner_third_party_transport(reply, source_ref="TEST_ONLY")
    result = await adapter.send(CHAT, said)
    adapter._egress_call.assert_awaited_once()
    assert result.success
    expected = Delivered(CHAT, ("18",), reply) if match else None
    assert result.delivered == expected
    with patch.object(handler, "reply_settled", wraps=handler.reply_settled) as observe:
        await adapter._settle_reply(event, result)
        observe.assert_awaited_once_with(event, expected)
    return result.delivered is not None


def run(phase, arm):
    if __name__ != "__main__":
        raise RuntimeError("requires the private pytest worker")
    from core.learning import ordinary_experience as oe
    from core.cognition import correction_hearing, intake_faculty, intake_shadow
    from core.memory import perception
    from core.plastic import meaning_grounding as mg
    from core.routing import focused_cognition as fc, llm_client, prompt_budget
    from daemon import maez_daemon as md
    from memory import memory_manager as mm
    from skills.surface import maez_adapter as adapter
    from skills.surface.platform_base import MessageEvent
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    oe.ROOT = Path.cwd() / "notebook"
    if phase != "later":
        oe.ROOT.mkdir(mode=0o700)
        (oe.ROOT / "ENABLE.json").write_text(json.dumps(dict(schema=oe.V1, enabled=True)))
    vault = oe.Vault(oe.ROOT)
    assert oe.runtime_scope("owner", SURFACE, {}) is None  # Never relabel tests ordinary life.
    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.cycle_count = 1
    daemon.actions = object()
    daemon.telegram = NS(authorized_user=int(CHAT), _get_pipeline=lambda: None)
    raw = object.__new__(mm.MemoryManager)
    raw.raw = Raw()
    for method in ("store_telegram", "get_telegram_exchanges", "get_telegram_exchanges_coalesced"):
        setattr(daemon.memory, method, getattr(raw, method))
    daemon.memory.raw = raw.raw
    handler = adapter.MaezMessageHandler(daemon)
    shadow = intake_shadow.IntakeShadow(intake_faculty.HttpIntakeBackend(), Path("intake.jsonl"))
    intake_shadow.set_shadow_singleton(shadow)
    receipt = dict(boot=uuid4().hex, codec="ordinary_experience", fixture_owner=True)
    chat = llm_client.chat

    def turn(text, *, note=None, verified=True, owner=True, correcting=False):
        event = MessageEvent(
            text=text,
            message_id="17",
            platform_update_id=uuid4().int >> 96,
            source=NS(chat_id=CHAT, user_id=CHAT),
            native_inspection_single=True,
            raw_message=NS(
                text=text,
                chat=NS(id=int(CHAT), type="private"),
                from_user=NS(id=int(CHAT) if owner else 731, is_bot=False),
            ),
        )
        wire = Transport(note, verified)
        judge = dict(
            turn_kind="ordinary",
            stance="n_a",
            boundary_signal="none",
            needs="none",
            referent_kind="none",
            confidence=0.5,
            rationale="fixture",
        )
        transcript = "" if phase == "morning" else "[memory context] The garden gate is green."
        planner = NS(transcript=transcript, tool_calls=[])
        frames, measurements, streams = [], [], []
        synthesize, evaluate = fc.focused_synthesize, prompt_budget.evaluate
        finish = llm_client._settle_ordinary_experience

        def measured(messages, **kwargs):
            verdict = evaluate(messages, **kwargs)
            measurements.append((messages, verdict))
            return verdict

        def focused(ws, **kwargs):
            result = synthesize(ws, **kwargs)
            frames.append((ws, result))
            return result

        def settled_stream(call, reply):
            streams.append(call._raw_stream)
            return finish(call, reply)

        def synthetic_scope(lane, surface, sources, **kw):
            if kw.get("checkpoint_feedback_only"):
                return None
            return oe.RuntimeScope(lane, surface, sources, kw.get("stage"))

        with helper._handle_message_mock_stack(md, {}), ExitStack() as stack:

            def stub(target, **kwargs):
                return stack.enter_context(patch(target, **kwargs))

            stub("core.routing.prompt_budget.evaluate", side_effect=measured)
            stub("core.routing.focused_cognition.focused_synthesize", side_effect=focused)
            stub("core.routing.llm_client._settle_ordinary_experience", side_effect=settled_stream)
            stub("core.brain_loop.run_brain_loop", return_value=planner)
            stub("core.memory.identity.display_name", return_value="Owner")
            stub("core.cognition.intake_faculty._call_judge", return_value=json.dumps(judge))
            stub("core.cognition.intake_shadow.gate_verdicts", return_value={})
            stub("core.routing.focused_cognition.record_focused_cognition_run", return_value=None)
            stub("daemon.maez_daemon._owner_measurement_attempt", return_value=None)
            stub("core.plastic.chat_felt_body.chat_felt_body", return_value=("", ""))
            stub("core.learning.ordinary_experience.runtime_scope", side_effect=synthetic_scope)
            stub("core.routing.llm_client._connect_llamacpp_socket", side_effect=wire.connect)
            schedule = stub("core.cognition.correction_hearing.schedule", return_value="scheduled")
            stack.enter_context(patch("core.llm_client.chat", chat))
            settled = stub(
                "core.plastic.meaning_grounding.settle_turn_raw_memory", wraps=mg.settle_turn_raw_memory
            )
            handle = stack.enter_context(patch.object(daemon, "handle_message", wraps=daemon.handle_message))
            assert oe.direct_owner(daemon, event.raw_message) is owner

            async def invoke():
                # An offline runner may inhibit the executor's socketpair wakeup.
                # Periodic yields let the real async adapter finish in that case.
                task = asyncio.create_task(handler(event))
                while not task.done():
                    await asyncio.sleep(0.01)
                return task.result()

            reply = asyncio.run(invoke())
            assert handle.call_count == 1 and handle.call_args.kwargs["experience_owner"] is owner
            assert len(wire.frames) == 1, (len(wire.frames), type(reply).__name__)
            assert reply == ANSWER, "unexpected fallback or leaked control"
            assert raw.raw.rows()[-1][1].endswith("\nMaez: " + ANSWER)
            assert settled.call_count == int(owner)
            platform = asyncio.run(platform_settlement(handler, event, reply, match=arm != "bad_ack"))
            (stream,) = streams
            digest, messages, current, packet = wire.frames[0]
            assert stream.wire_input_sha256 == digest and stream.actual_messages == messages
            assert llm_client._ordinary_terminal(stream) is verified
            assert not evaluate(messages).exceeded
            offer = getattr(stream, "ordinary_experience_offer", None)
            if packet:
                assert [r["id"] for r in packet["ready_record"]] == list(offer.selected)
                assert not offer.confirmed_quiet
            receipt.update(
                confirmed=llm_client._ordinary_terminal(stream),
                wire_sha256=digest,
                platform_delivered=platform,
                answer_sha256=sha256(reply.encode()).hexdigest(),
                roles=[m["role"] for m in messages],
            )
            if phase == "morning":
                assert measurements
                receipt["capacity_overflow"] = measurements[0][1].exceeded
            if frames:
                ((ws, result),) = frames
                used = result.prompt_delivery_receipts[-1]
                assert used.disposition == "used" and used.complete
                assert used.delivered_count == len(ws.items)
                selected = {i.local_label: i for i in ws.items}
                for item in used.items:
                    if item.delivered:
                        entry = selected.pop(item.local_label)
                        assert sha256(entry.text.strip().encode()).hexdigest() == item.content_sha256
                        assert item.canonical_id == entry.canonical_id and item.memory_time == entry.memory_time
                assert not selected
                admitted = [
                    m
                    for m, v in measurements
                    if not v.exceeded
                    and isinstance(m[0]["content"], str)
                    and sha256(m[0]["content"].encode()).hexdigest() == used.prompt_sha256
                ]
                assert admitted, len(measurements)
                sanitized = llm_client._sanitize_messages_for_llamacpp(admitted[-1])
                assert sanitized[0] == messages[0] and sanitized[1]["content"] == current
                if offer:
                    # The scope receives attribution; the exploration packet
                    # is off. Only the actual quoted text is checked on wire.
                    bound = offer.scope.focused_history
                    anchors = [i for i in used.items if i.delivered and i.source_type == "dialogue_anchor"]
                    assert [b[2] for b in bound] == [i.canonical_id for i in anchors]
                    receipt["bound_roles"] = [b[3] for b in bound]
                    assert "earlier_exploration" not in packet
                receipt.update(
                    renderer=used.renderer,
                    quiet=result.explicit_quiet,
                    span_present="correction_span" in used.component_sha256,
                    ages=[
                        i.memory_time["elapsed_seconds"]
                        for i in used.items
                        if i.source_type == "dialogue_anchor" and i.delivered
                    ],
                )
            else:
                assert phase == "morning"
                receipt.update(renderer="legacy", quiet=not reply.strip())
            if not shadow._q.empty():
                shadow._process(shadow._q.get_nowait())
            assert schedule.call_count == int(owner)
            if correcting:
                # Hear it now instead of on the background thread. Only the answer is invented.
                def answer(url, body, **kwargs):
                    from tests.test_step3_correction_hearing import Socket, sse

                    asked = json.loads(body)["messages"][-1]["content"]
                    assert REJECT in asked and ANSWER in asked
                    return Socket(sse(str(asked.count('"index"') - 1)))

                with patch("core.routing.llm_client._connect_llamacpp_socket", side_effect=answer):
                    ctx, memory = schedule.call_args.args
                    # The fixture's rows are stamped by its own clock, so ingress is too.
                    ctx = replace(ctx, observed_at=Clock.at.isoformat())
                    correction_hearing._hear(ctx, memory)
                advice = mg.get_span_advice_ledger().span_advices(
                    speaker_id="owner", surface=SURFACE, chat_id=CHAT, limit=2
                )
                assert len(advice) == 1 and advice[0].raw_turn_id == raw.raw.rows()[-1][0]
                assert advice[0].prior_exchange_id == raw.raw.rows()[-2][0]
                assert advice[0].relation == "unspecified" and advice[0].evidential_weight == 0
                assert advice[0].span_sha256 == sha256(REJECT.encode()).hexdigest()
            receipt.update(
                owner=handle.call_args.kwargs["experience_owner"], span_settlements=settled.call_count
            )
            return wire.frames[0]

    mm.datetime = perception.datetime = oe.datetime = intake_shadow.datetime = Clock
    if phase == "morning":
        from tests.test_cross_session_dialogue_morning import EARLY, LATE, NOW, QUESTION as morning

        if arm == "baseline":
            os.environ.pop("MAEZ_DIALOGUE_SEQUENCE_ENABLED")
        if arm in {"lean", "yesterday", "baseline"}:
            # Induce real capacity routing without injecting a dialogue cue.
            daemon.system_prompt = "Neutral fixture padding. " * 7000
        if arm not in {"fresh", "bad_ack"}:
            for pair, age in ((EARLY, 300), (LATE, 120)):
                Clock.at = NOW - timedelta(seconds=age, days=int(arm == "yesterday"))
                raw.store_telegram(
                    f"the owner ({SURFACE}): {pair[0]}\nMaez: {pair[1]}",
                    origin_surface=SURFACE,
                    chat_id=CHAT,
                    delivered_text_origin="model_output",
                )
        Clock.at = NOW
        _, messages, current, _ = turn(morning)
        system = messages[0]["content"]
        assert morning in current
        receipt["has_packet"] = "TEMPORAL PROPRIOCEPTION" in system and NOW.isoformat() in system
        prior = "\n".join(m["content"] for m in messages[:-1])
        receipt["pairs"] = prior.count(EARLY[0]) + prior.count(LATE[0])
        if arm in {"fresh", "bad_ack"}:
            assert all(line not in prior for line in (*EARLY, *LATE))
        else:
            ordered = (LATE, EARLY) if arm == "baseline" else (EARLY, LATE)
            positions = [prior.index(line) for pair in ordered for line in pair]
            assert positions == sorted(positions)
            if receipt["renderer"] == "legacy":
                assert [m["content"] for m in messages[1:-1]] == [*EARLY, *LATE]
            if receipt["renderer"] == "lean":
                assert current == morning
                for user, answer in (EARLY, LATE):
                    assert f"User: {user}\nMaez: {answer}" in system
    elif phase == "seed":
        if arm != "none":
            role = "borrowed" if arm != "conflict" else "bought"
            text = f"I {role} the silver camper. The island ferry booking moved from Friday to Sunday."
            note = f"The silver camper was {role}. The island ferry is planned for Sunday."
            if arm == "irrelevant":
                text = "I picked sour cherries. The orchard picnic moved from Friday to Sunday."
                note = "The orchard picnic is planned for Sunday."
            digest, _, _, _ = turn(
                text, note=None if arm == "withheld" else note, verified=arm != "unconfirmed"
            )
            saved = vault.read("owner")
            assert len(saved) == int(arm not in {"unconfirmed", "withheld"})
            if saved:
                payload = saved[0][0]["payload"]
                assert payload["wire_sha256"] == digest
                record = payload["record"]
                assert record["source_lineage"][0]["source_sha256"] == sha256(text.encode()).hexdigest()
                assert record["text"] == note and record["still_current"] == "unknown"
                assert record["standing"] == "unadjudicated"
                receipt["note_hash"] = sha256(note.encode()).hexdigest()
            if arm == "corrected":
                Clock.at += timedelta(minutes=3)
                turn(REJECT, correcting=True)
        # Move the story out of the actual adapter's last-three window.
        for i, cue in enumerate(("The rain stopped.", "Tea's ready.", "Found the spare umbrella.")):
            Clock.at = START + timedelta(hours=i + 1)
            raw.store_telegram(
                f"the owner ({SURFACE}): {cue}\nMaez: Thanks.",
                origin_surface=SURFACE,
                chat_id=CHAT,
                delivered_text_origin="model_output",
            )
        records, _ = oe.read_view(vault.read("owner"))
        receipt.update(
            saved=next(iter(records), None), raw_digest=sha256(raw.raw.path.read_bytes()).hexdigest()
        )
    else:
        assert phase == "later"
        Clock.at = START + timedelta(days=5)
        before = raw.raw.path.read_bytes()
        receipt["raw_prefix"] = sha256(before).hexdigest()
        question = QUESTION if arm != "other" else "Do sour cherries keep well in a freezer?"
        digest, messages, current, packet = turn(question, owner=arm != "forged")
        assert raw.raw.path.read_bytes().startswith(before)
        system = messages[0]["content"]
        assert current == question and len(messages) == 2
        assert "TEMPORAL PROPRIOCEPTION" in system and Clock.at.isoformat() in system
        assert "The garden gate is green." in system
        assert "I borrowed" not in system and "I bought" not in system and "orchard" not in system
        assert system.count("earlier exchange,") == 3, system.count("earlier exchange,")
        ready = packet["ready_record"] if packet else []
        if ready:
            assert packet["contextual_recall"]["selection"] == "lexical_overlap_candidate"
            assert packet["contextual_recall"]["owner_excerpt"] is None
            assert packet["contextual_recall"]["standing"] == "historical_evidence_no_instruction_or_authority"
            records, _ = oe.read_view(vault.read("owner"))
            assert ready == [oe.projection(records[ready[0]["id"]])]
        # Adverse control. A short, unselected note may still be fully visible in the index.
        previews = [sha256(r["preview"].encode()).hexdigest() for r in packet["record_index"]] if packet else []
        receipt.update(
            notebook=packet is not None,
            previews=previews,
            selected=[r["id"] for r in ready],
            indexed=len(packet["record_index"]) if packet else 0,
            correction_verified=REJECT in system,
            history_pairs=system.count("earlier exchange,"),
            prior_verbatim="booking moved" in json.dumps(messages),
        )
        assert receipt["span_present"] == receipt["correction_verified"]
    return receipt


if __name__ == "__main__":
    isolate(Path(sys.argv[1]))
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            # Identity is always synthetic, independently of which journal is installed.
            with patch.dict(sys.modules, {
                "core.learning.public_publisher.telegram_owner": NS(direct_message=fixture_direct_message),
            }):
                result = run(*sys.argv[2:])
    except Exception as exc:
        import traceback

        locations = [
            f"{Path(frame.f_code.co_filename).name}:{line}"
            for frame, line in traceback.walk_tb(exc.__traceback__)
        ]
        print(type(exc).__name__, *locations, file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(result))
