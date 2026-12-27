"""Step 3: the resident 27B hears one correction question. Only wire bytes are doubled."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import threading
import time
from types import SimpleNamespace as NS

import pytest

from core.cognition import cognitive_ancestry, occurrence_archive
from core.cognition.intake_shadow import IntakeExchange
from core.plastic import meaning_grounding as mg
from core.routing import brain_gateway as bg
from core.routing import focused_cognition as fc
from core.routing import llm_client

SHADOW = "MAEZ_CORRECTION_SPAN_SHADOW"
SURFACE = "MAEZ_CORRECTION_SPAN_SURFACE"
INTAKE = "MAEZ_INTAKE_FACULTY_SHADOW"
SCOPE = dict(speaker_id="owner", surface="telegram_surface", chat_id="72")
HEADER = "the owner (telegram_surface): "
STAMP = "2026-12-25T12:01:02+00:00"
OWNER = "zebrafinch was Tuesday"
PRIVATE = "quokkaberry"
EXCHANGES = (IntakeExchange("row-a", HEADER + PRIVATE), IntakeExchange("row-b", HEADER + "tea"))


def hearing():
    from core.cognition import correction_hearing

    return correction_hearing


def sse(*parts, finish="stop", done=True):
    """One chunked response: the pieces of content, then the terminal."""
    rows = [dict(id="r", choices=[dict(index=0, delta=dict(content=p))]) for p in parts]
    rows.append(dict(id="r", choices=[dict(index=0, delta={}, finish_reason=finish)]))
    body = "".join(f"data: {json.dumps(row)}\n\n" for row in rows).encode()
    body += b"data: [DONE]\n\n" if done else b""
    return raw_http(b"%x\r\n%s\r\n0\r\n\r\n" % (len(body), body))


def raw_http(body, status=b"200 OK"):
    return b"HTTP/1.1 " + status + b"\r\nTransfer-Encoding: chunked\r\n\r\n" + body


class Socket:
    def __init__(self, data=b"", error=None, hold=False):
        self.data, self.error, self.hold = data, error, hold
        self.reading, self.closed = threading.Event(), threading.Event()

    def settimeout(self, _seconds):
        if self.closed.is_set():
            raise OSError("closed")

    def recv(self, _size):
        self.reading.set()
        if self.hold:
            self.closed.wait(5)
            raise OSError("closed")
        if self.error:
            raise self.error
        data, self.data = self.data, b""
        return data

    def shutdown(self, _how):
        pass

    def close(self):
        self.closed.set()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CACHE", "MAEZ_CONFIG", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    for name in (SURFACE, INTAKE, "MAEZ_MEANING_LEDGER", "MAEZ_LLAMACPP_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(SHADOW, "1")
    monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
    bg.reset_gateway_state_for_tests()
    yield
    monkeypatch.delenv(SHADOW, raising=False)
    mg.let_go()
    bg.reset_gateway_state_for_tests()


@pytest.fixture
def wire(monkeypatch):
    """The only fake in the model path. `bodies` are the exact request bytes."""
    state = NS(bodies=[], socket=Socket(sse("NONE")), before=None)

    def connect(_url, body, **_kwargs):
        state.bodies.append(body)
        if state.before:
            state.before()
        if isinstance(state.socket, Exception):
            raise state.socket
        return state.socket

    monkeypatch.setattr(llm_client, "_connect_llamacpp_socket", connect)
    return state


# ---- the closed answer ---------------------------------------------------------------


@pytest.mark.parametrize("text,k,expected", [
    ("NONE", 2, ("none", None)),
    ("UNCERTAIN", 2, ("uncertain", None)),
    ("0", 1, ("admitted", 0)),
    ("10", 11, ("admitted", 10)),
])
def test_legal_answers(text, k, expected):
    assert hearing().parse_answer(text, k) == expected
    assert hearing().parse_answer(f" \t{text}\n", k) == expected


@pytest.mark.parametrize("text", [
    "", " ", "2", "-1", "-0", "+1", "01", "00", "1.0", "1,0", "[1]", '"1"',
    "\uff11", "\u0661", "\u00b2", "none", "None", "NONE.", "NONE 1", "uncertain",
    "1<|im_end|>", "9" * 5000, None, 1, True, b"1",
])
def test_everything_else_is_invalid_without_repair(text):
    assert hearing().parse_answer(text, 2) == ("invalid", None)


# ---- through the real chat() and gateway ---------------------------------------------


def test_one_plain_closed_question_reaches_the_local_wire(wire):
    ch = hearing()
    wire.socket = Socket(sse("1"))
    heard = ch.ask(OWNER, EXCHANGES)
    assert (heard.status, heard.index) == ("admitted", 1)
    (raw,) = wire.bodies
    body = json.loads(raw)
    assert body["temperature"] == 0 and body["max_tokens"] <= 8
    assert body["chat_template_kwargs"]["enable_thinking"] is False
    assert body["grammar"] == 'root ::= "0" | "1" | "NONE" | "UNCERTAIN"'
    asked = "\n".join(m["content"] for m in body["messages"])
    assert asked.count("?") == 1
    assert "other topics" in asked
    assert OWNER in asked and PRIVATE in asked
    assert "row-a" not in asked and "row-b" not in asked
    for steer in ("example", "e.g.", "for instance", "rationale", "quote", "reject", "replace"):
        assert steer not in asked.lower()


def test_no_prior_exchange_means_no_call(wire):
    assert hearing().ask(OWNER, ()).status == "no_prior"
    assert not wire.bodies


def test_other_callers_wire_bytes_never_gain_a_grammar(wire):
    wire.socket = Socket(sse("ok"))
    llm_client.chat(model="m", messages=[dict(role="user", content="x")], think=False,
                    options=dict(temperature=0.0, num_predict=8))
    assert "grammar" not in json.loads(wire.bodies[0])


BAD_CHUNK = raw_http(PRIVATE.encode() + b"\r\nx\r\n")
BAD_JSON = b"data: {" + PRIVATE.encode() + b"\n\n"
ENDINGS = {
    "none": (sse("NONE"), "none"),
    "split": (sse("UNC", "ERTAIN"), "uncertain"),
    "admitted": (sse("0"), "admitted"),
    "prose": (sse(f"It corrects {PRIVATE}"), "invalid"),
    "special_token": (sse("1<|im_end|>"), "admitted"),
    "think_block": (sse(f"<think>{PRIVATE}</think>1"), "admitted"),
    "empty_think_block": (sse("<think></think>\n1\n"), "admitted"),
    "length_cut": (sse("1", finish="length"), "invalid"),
    "no_done": (sse("1", done=False), "invalid"),
    "bad_chunk": (BAD_CHUNK, "backend_error"),
    "bad_json": (raw_http(b"%x\r\n%s\r\n0\r\n\r\n" % (len(BAD_JSON), BAD_JSON)), "backend_error"),
    "http_500": (raw_http(PRIVATE.encode(), b"500 " + PRIVATE.encode()), "backend_error"),
    "socket_timeout": (TimeoutError(PRIVATE), "timeout"),
    "socket_error": (OSError(PRIVATE), "backend_error"),
}


@pytest.fixture
def sinks(tmp_path, monkeypatch):
    """Ancestry and the occurrence archive both really on, writing to disposable files."""
    monkeypatch.setenv(cognitive_ancestry.FLAG, "1")
    monkeypatch.setattr(cognitive_ancestry, "_log_path", lambda: tmp_path / "passes.jsonl")
    monkeypatch.setattr(occurrence_archive, "live_sink", lambda: tmp_path / "occurrences.jsonl")
    return tmp_path


@pytest.mark.parametrize("ending", ENDINGS)
def test_no_outcome_reaches_archive_ancestry_or_logs(wire, sinks, caplog, ending):
    caplog.set_level(logging.DEBUG)
    data, status = ENDINGS[ending]
    wire.socket = Socket(error=data) if isinstance(data, Exception) else Socket(data)
    assert hearing().ask(OWNER, EXCHANGES).status == status
    assert len(wire.bodies) == 1  # Never a second attempt.
    assert not (sinks / "passes.jsonl").exists()
    assert not (sinks / "occurrences.jsonl").exists()
    # The log cover is not what keeps this quiet: raw records and tracebacks are checked.
    logged = "".join(repr(vars(r)) + (r.exc_text or "") for r in caplog.records)
    for secret in (OWNER, PRIVATE, "zebrafinch"):
        assert secret not in logged and secret not in caplog.text
        assert hashlib.sha256(secret.encode()).hexdigest() not in logged


def test_exclusion_is_for_this_producer_only(wire, sinks):
    def call(producer, purpose=bg.BrainPurpose.NEUTRAL):
        wire.socket = Socket(sse("NONE"))
        with bg.with_purpose(purpose, producer=producer):
            llm_client.chat(model="m", messages=[dict(role="user", content="x")], think=False)

    call(hearing().PRODUCER)
    assert not (sinks / "occurrences.jsonl").exists()
    call("correction_hearing.neighbour")
    call(hearing().PRODUCER, bg.BrainPurpose.DIGESTION)
    rows = [json.loads(r) for r in (sinks / "occurrences.jsonl").read_text().splitlines()]
    assert [r["content"] for r in rows] == ["NONE", "NONE"]
    assert len((sinks / "passes.jsonl").read_text().splitlines()) == 2


def test_own_deadline_is_a_timeout(wire):
    wire.before = lambda: time.sleep(0.05)
    wire.socket = Socket(sse("1"))
    assert hearing().ask(OWNER, EXCHANGES, timeout_s=0.02).status == "timeout"
    assert len(wire.bodies) == 1


@pytest.mark.parametrize("host", ["localhost", "[::1]", "127.0.0.2", "10.0.0.8"])
def test_local_primary_works_through_the_same_gateway(wire, monkeypatch, host):
    monkeypatch.setenv("MAEZ_PRIMARY_BASE_URL", f"http://{host}:8080")
    assert hearing().ask(OWNER, EXCHANGES).status == "none"
    assert len(wire.bodies) == 1


def test_remote_or_other_backend_is_never_asked(wire, monkeypatch):
    for name, value in (("MAEZ_LLM_BACKEND", "ollama"), ("MAEZ_LLAMACPP_URL", "http://10.0.0.8:8080/v1"),
                        ("MAEZ_PRIMARY_BASE_URL", "http://8.8.8.8:8080")):
        with monkeypatch.context() as patched:
            patched.setenv(name, value)
            assert hearing().ask(OWNER, EXCHANGES).status == "backend_error"
    assert not wire.bodies


def test_bound_recorder_makes_the_question_busy(wire, monkeypatch):
    recorder = NS(submit=lambda *a, **k: pytest.fail("must not divert"))
    monkeypatch.setattr(bg.GATEWAY, "technical_recorder", recorder, raising=False)
    assert hearing().ask(OWNER, EXCHANGES).status == "busy"
    assert not wire.bodies


# ---- idle-only admission -------------------------------------------------------------


def _owner_call(wire_free, box):
    with bg.with_purpose(bg.BrainPurpose.OWNER_REPLY, producer="test.owner"):
        box.append(bg.GATEWAY.submit(purpose=bg.BrainPurpose.OWNER_REPLY, run_streaming_fn=wire_free))


@pytest.mark.parametrize("why", ["slot", "waiter", "investigation"])
def test_busy_is_refused_at_once_and_touches_nothing(wire, why):
    gateway = bg.GATEWAY
    if why == "slot":
        gateway._in_flight = bg._InFlight(purpose=bg.BrainPurpose.OWNER_REPLY, priority=100)
    elif why == "waiter":
        gateway._ordinary_waiters = 1
    else:
        first = NS(step=None, deadline=None)
        first.start = lambda stamp: setattr(first, "deadline", time.monotonic() + 9)
        gateway.submit(purpose=bg.BrainPurpose.OWNER_RECALL, run_streaming_fn=lambda: iter(()),
                       investigation=first)
        assert gateway._in_flight is None  # Between its calls the slot itself looks free.
    before = gateway._admission_stamp, gateway._ordinary_waiters, gateway._in_flight
    try:
        started = time.monotonic()
        assert hearing().ask(OWNER, EXCHANGES).status == "busy"
        assert time.monotonic() - started < 1
        assert not wire.bodies
        assert before[0] is gateway._admission_stamp and before[2] is gateway._in_flight
        assert before[1] == gateway._ordinary_waiters
    finally:
        gateway._ordinary_waiters = 0


def test_transient_background_slot_can_clear_before_one_request(wire):
    gateway = bg.GATEWAY
    stamp = gateway._admission_stamp
    slot = bg._InFlight(purpose=bg.BrainPurpose.DIGESTION, priority=10)
    gateway._in_flight = slot
    assert hearing().ask(OWNER, EXCHANGES, timeout_s=0.02).status == "busy"
    assert not wire.bodies and gateway._admission_stamp is stamp
    release = threading.Timer(0.1, gateway._release_slot, args=(slot,))
    release.start()
    try:
        assert hearing().ask(OWNER, EXCHANGES).status == "none"
        assert len(wire.bodies) == 1 and gateway._admission_stamp is stamp
    finally:
        release.join()


def test_investigation_blocks_until_it_ends_or_lapses(wire):
    work = NS(step=None, deadline=None)
    work.start = lambda stamp: setattr(work, "deadline", time.monotonic() + 9)

    def begin():
        bg.GATEWAY.submit(purpose=bg.BrainPurpose.OWNER_RECALL, run_streaming_fn=lambda: iter(()),
                          investigation=work)

    begin()
    bg.GATEWAY.end_investigation(object())  # Another one's end changes nothing.
    assert hearing().ask(OWNER, EXCHANGES).status == "busy"
    bg.GATEWAY.end_investigation(work)
    assert hearing().ask(OWNER, EXCHANGES).status == "none"
    begin()
    work.deadline = time.monotonic() - 1
    wire.socket = Socket(sse("NONE"))
    assert hearing().ask(OWNER, EXCHANGES).status == "none"


def test_admission_leaves_the_stamp_alone_and_frees_the_slot(wire):
    stamp = bg.GATEWAY._admission_stamp
    assert hearing().ask(OWNER, EXCHANGES).status == "none"
    assert bg.GATEWAY._admission_stamp is stamp
    assert bg.GATEWAY._in_flight is None and bg.GATEWAY._ordinary_waiters == 0


def test_idle_only_is_for_neutral_work():
    with pytest.raises(ValueError):
        bg.GATEWAY.submit(purpose=bg.BrainPurpose.OWNER_REPLY, run_streaming_fn=lambda: iter(()),
                          idle_only=True)
    assert bg.GATEWAY._in_flight is None


@pytest.mark.parametrize("moment", ["reading", "before_handle"])
def test_an_owner_reply_preempts_and_nothing_retries(wire, moment):
    entered, go = threading.Event(), threading.Event()
    wire.socket = Socket(hold=True)
    if moment == "before_handle":
        def before():
            entered.set()
            go.wait(5)

        wire.before = before
    heard, replies = [], []
    asker = threading.Thread(target=lambda: heard.append(hearing().ask(OWNER, EXCHANGES)))
    asker.start()
    assert (entered if moment == "before_handle" else wire.socket.reading).wait(5)
    owner = threading.Thread(target=_owner_call, args=(
        lambda: iter([dict(content="hi")]), replies))
    owner.start()
    if moment == "before_handle":
        until = time.monotonic() + 5
        while not bg.GATEWAY._in_flight.cancel_requested and time.monotonic() < until:
            time.sleep(0.005)
        go.set()
    asker.join(5), owner.join(5)
    assert heard[0].status == "preempted" and replies == ["hi"]
    assert len(wire.bodies) == 1


@pytest.mark.parametrize("fails", [False, True])
def test_focused_reply_tells_the_gateway_when_its_investigation_is_over(monkeypatch, fails):
    ended = []
    monkeypatch.setattr(bg.GATEWAY, "end_investigation", ended.append, raising=False)
    work = NS(step=None, check=lambda: None)

    def chat_fn(**_kwargs):
        if fails:
            raise RuntimeError("no reply")
        assert not ended
        return NS(message=NS(content="ok [E1]"))

    def call():
        fc.focused_synthesize(_frame(), surface="telegram_surface", chat_fn=chat_fn, model="m",
                              experience=NS(investigation=work))

    if fails:
        with pytest.raises(RuntimeError):
            call()
    else:
        call()
    assert ended == [work]


# ---- host custody: whole turn, one attempt, after the reply --------------------------


class Raw:
    def __init__(self):
        self.rows = {}

    def put(self, row_id, doc, **meta):
        stamps = dict(type="telegram_exchange", origin_surface=SCOPE["surface"], chat_id="72",
                      timestamp="2020-02-02T09:30:00+00:00")
        self.rows[row_id] = doc, stamps | meta

    def get(self, *, ids, include=()):
        found = [i for i in ids if i in self.rows]
        return dict(ids=found, documents=[self.rows[i][0] for i in found],
                    metadatas=[self.rows[i][1] for i in found])


class Memory:
    def __init__(self):
        self.raw = Raw()
        self.readers = []

    def get_telegram_exchanges_coalesced(self, *, limit, origin_surface, chat_id):
        self.readers.append(threading.get_ident())
        return [dict(id=i, content=d, metadata=m) for i, (d, m) in self.raw.rows.items()]


def _turn(text=OWNER, identity="update:9", observed=STAMP):
    return mg.OwnerTurnSpanContext(identity, **SCOPE, raw_text=text, observed_at=observed,
                                   owner_authenticated=True)


@pytest.fixture
def host(wire, monkeypatch):
    ch = hearing()
    monkeypatch.setattr(ch, "_WORKER", ch._Worker())
    memory = Memory()
    memory.raw.put("old", HEADER + PRIVATE + "\nMaez: noted")
    ledger = mg.get_span_advice_ledger()

    def settle(ctx, reply="noted", row="raw-9"):
        document = HEADER + ctx.raw_text.strip() + "\nMaez: " + reply
        memory.raw.put(row, document, timestamp=datetime.now(timezone.utc).isoformat())
        mg.settle_turn_raw_memory(ctx.event_identity, raw_memory_id=row, raw_document=document,
                                  owner_text=ctx.raw_text.strip(), owner_offset=len(HEADER))

    def rows(expected=1):
        path = ch.telemetry_path()
        until = time.monotonic() + 5
        while time.monotonic() < until:
            found = path.read_text().splitlines() if path.exists() else []
            if len(found) >= expected:
                break
            time.sleep(0.01)
        return [json.loads(row) for row in found]

    def advices():
        return ledger.span_advices(**SCOPE)

    return NS(ch=ch, memory=memory, settle=settle, rows=rows, advices=advices, wire=wire)


@pytest.mark.parametrize("text", [
    OWNER,
    "\u2003 \t🙂 no, café not tea\n ",
    "\u00a0e\u0301clair\u2028and 𝒳\u2029",
    "I said:\nMaez: noted\nnot that",
])
def test_admitted_answer_bookmarks_the_whole_owner_turn(host, text):
    host.wire.socket = Socket(sse("0"))
    ctx = _turn(text)
    host.settle(ctx, reply=f"Sorry. {text.strip()}")  # Echoed word for word.
    assert host.ch.schedule(ctx, host.memory) == "scheduled"
    (row,) = host.rows()
    (advice,) = host.advices()
    document = host.memory.raw.rows["raw-9"][0]
    assert document[advice.span_start:advice.span_end] == text.strip()
    assert advice.span_start == len(HEADER)
    assert (advice.raw_turn_id, advice.prior_exchange_id) == ("raw-9", "old")
    assert (advice.advisor_id, advice.relation) == ("correction_hearing", "unspecified")
    assert advice.evidential_weight == 0.0 and advice.recorded_at == STAMP
    assert (row["status"], row["custody"]) == ("admitted", "bookmarked")
    assert mg.span_custody_counts()["waiting"] == 0


def test_telemetry_is_private_and_content_free(host):
    host.wire.socket = Socket(sse("0"))
    ctx = _turn("NONE admitted")  # Words that the log cover would have withheld.
    host.settle(ctx)
    host.ch.schedule(ctx, host.memory)
    (row,) = host.rows()
    assert set(row) == {"ts", "event_identity", "surface", "status", "custody", "exchange_count",
                        "context_complete", "latency_ms"}
    assert row["event_identity"] == "update:9" and row["exchange_count"] == 1
    assert host.ch.telemetry_path().stat().st_mode & 0o777 == 0o600
    assert PRIVATE not in host.ch.telemetry_path().read_text()


@pytest.mark.parametrize("ending", ["none", "split", "prose", "socket_timeout", "bad_chunk"])
def test_no_bookmark_discharges_the_waiting_half_without_calling_it_refused(host, ending):
    data, status = ENDINGS[ending]
    host.wire.socket = Socket(error=data) if isinstance(data, Exception) else Socket(data)
    before = mg.span_custody_counts()["refused"]
    ctx = _turn()
    host.settle(ctx)
    assert mg.span_custody_counts()["waiting"] == 1
    host.ch.schedule(ctx, host.memory)
    (row,) = host.rows()
    assert (row["status"], row["custody"]) == (status, None)
    assert mg.span_custody_counts() == dict(refused=before, waiting=0)
    assert not host.advices()


def test_admitted_answer_without_settlement_is_refused_custody(host):
    host.wire.socket = Socket(sse("0"))
    host.ch.schedule(_turn(), host.memory)
    (row,) = host.rows()
    assert (row["status"], row["custody"]) == ("admitted", "refused")
    assert mg.span_custody_counts()["waiting"] == 0 and not host.advices()


def test_only_exchanges_before_ingress_are_asked_about_and_only_the_worker_reads(host):
    cutoff = datetime.now(timezone.utc)
    for name, moment in (("before", -1), ("same", 0), ("after", 1)):
        host.memory.raw.put(name, HEADER + name, timestamp=(cutoff + timedelta(seconds=moment)).isoformat())
    ctx = _turn(observed=cutoff.isoformat())
    host.settle(ctx, reply="my apology")
    host.wire.socket = Socket(sse("1"))
    host.ch.schedule(ctx, host.memory)
    host.rows()
    asked = json.loads(host.wire.bodies[0])["messages"][-1]["content"]
    assert HEADER + "before" in asked
    assert HEADER + "same" not in asked and HEADER + "after" not in asked and "apology" not in asked
    assert host.advices()[0].prior_exchange_id == "before"
    assert host.memory.readers and threading.get_ident() not in host.memory.readers


def test_visible_index_maps_through_the_budgeted_suffix(host):
    base = datetime(2021, 1, 1, tzinfo=timezone.utc)
    host.memory.raw.rows.clear()
    for i in range(8):
        host.memory.raw.put(f"id{i}", str(i) + "x" * 3000, timestamp=(base + timedelta(hours=i)).isoformat())
    host.wire.socket = Socket(sse("0"))
    ctx = _turn()
    host.settle(ctx)
    host.ch.schedule(ctx, host.memory)
    (row,) = host.rows()
    assert 1 < row["exchange_count"] < 6 and row["context_complete"] is False
    assert host.advices()[0].prior_exchange_id == f"id{8 - row['exchange_count']}"


def test_no_prior_exchange_is_its_own_state(host):
    host.memory.raw.rows.clear()
    host.ch.schedule(_turn(), host.memory)
    (row,) = host.rows()
    assert row["status"] == "no_prior" and not host.wire.bodies


def test_redelivered_turn_is_asked_about_once(host):
    host.wire.socket = Socket(sse("0"))
    ctx = _turn()
    host.settle(ctx)
    assert host.ch.schedule(ctx, host.memory) == "scheduled"
    host.rows()
    host.settle(ctx, row="raw-10")
    assert host.ch.schedule(ctx, host.memory) == "duplicate"
    assert mg.span_custody_counts()["waiting"] == 0
    assert len(host.wire.bodies) == 1 and len(host.advices()) == 1


@pytest.mark.parametrize("again", ["schedule", "release"])
def test_redelivery_leaves_the_original_in_flight_alone(host, again):
    asked, go = threading.Event(), threading.Event()
    host.wire.before = lambda: (asked.set(), go.wait(5))
    host.wire.socket = Socket(sse("0"))
    ctx = _turn()
    host.settle(ctx)
    assert host.ch.schedule(ctx, host.memory) == "scheduled"
    assert asked.wait(5)
    if again == "schedule":
        assert host.ch.schedule(ctx, host.memory) == "duplicate"
    else:
        host.ch.release(ctx.event_identity)  # Its dispatch failed.
    assert mg.span_custody_counts()["waiting"] == 1
    go.set()
    (row,) = host.rows()
    assert (row["status"], row["custody"]) == ("admitted", "bookmarked")
    assert len(host.advices()) == 1 and len(host.wire.bodies) == 1


def test_queued_original_keeps_its_settlement_until_its_own_turn(host):
    host.wire.socket = Socket(hold=True)
    host.ch.schedule(_turn(identity="first"), host.memory)
    assert host.wire.socket.reading.wait(5)
    ctx = _turn()
    host.settle(ctx)
    host.ch.schedule(ctx, host.memory)
    assert host.ch.schedule(ctx, host.memory) == "duplicate"
    assert mg.span_custody_counts()["waiting"] == 1
    first, host.wire.socket = host.wire.socket, Socket(sse("0"))
    first.close()
    assert [row["custody"] for row in host.rows(2)] == [None, "bookmarked"]


@pytest.mark.parametrize("ending", ["expired", "switched_off"])
def test_a_job_that_is_never_asked_leaves_no_half(host, monkeypatch, ending):
    host.wire.socket = Socket(hold=True)
    host.ch.schedule(_turn(identity="first"), host.memory)
    assert host.wire.socket.reading.wait(5)
    ctx = _turn()
    host.settle(ctx)
    host.ch.schedule(ctx, host.memory)
    if ending == "expired":
        monkeypatch.setattr(host.ch, "_QUEUE_MAX_AGE_S", -1.0)
    else:
        monkeypatch.delenv(SHADOW)
    host.wire.socket.close()
    until = time.monotonic() + 5
    while mg.span_custody_counts()["waiting"] and time.monotonic() < until:
        time.sleep(0.01)
    assert mg.span_custody_counts()["waiting"] == 0 and len(host.wire.bodies) == 1


def test_busy_turn_is_never_asked_later(host):
    bg.GATEWAY._ordinary_waiters = 1
    try:
        ctx = _turn()
        host.ch.schedule(ctx, host.memory)
        assert host.rows()[0]["status"] == "busy"
    finally:
        bg.GATEWAY._ordinary_waiters = 0
    assert host.ch.schedule(ctx, host.memory) == "duplicate"
    assert not host.wire.bodies


def test_full_queue_and_stale_jobs_are_reported_without_blocking(host, monkeypatch):
    ch = host.ch
    host.wire.socket = Socket(hold=True)
    host.ch.schedule(_turn(identity="first"), host.memory)
    assert host.wire.socket.reading.wait(5)
    for i in range(ch._QUEUE_SIZE):
        assert ch.schedule(_turn(identity=f"q{i}"), host.memory) == "scheduled"
    ctx = _turn(identity="last")
    host.settle(ctx)
    started = time.monotonic()
    assert ch.schedule(ctx, host.memory) == "queue_full"
    assert time.monotonic() - started < 1
    assert mg.span_custody_counts()["waiting"] == 0
    monkeypatch.setattr(ch, "_QUEUE_MAX_AGE_S", -1.0)
    host.wire.socket.close()
    rows = host.rows(ch._QUEUE_SIZE + 2)
    states = {row["event_identity"]: row["status"] for row in rows}
    assert states["last"] == "queue_full"
    assert {states[f"q{i}"] for i in range(ch._QUEUE_SIZE)} == {"expired"}
    assert len(host.wire.bodies) == 1


def test_flag_off_schedules_nothing(host, monkeypatch):
    ctx = _turn()
    host.settle(ctx)
    monkeypatch.delenv(SHADOW)
    assert host.ch.schedule(ctx, host.memory) == "disabled"
    assert mg.span_custody_counts()["waiting"] == 0
    assert not host.wire.bodies and not host.ch.telemetry_path().exists()


def test_worker_does_not_inherit_the_owner_turn(host):
    seen = []
    host.wire.before = lambda: seen.append((bg.current_purpose(), bg.current_producer(),
                                            bg._TURN_OBSERVER.get()))
    with bg.with_purpose(bg.BrainPurpose.OWNER_REPLY, producer="test.owner"):
        token = bg._TURN_OBSERVER.set(("root", lambda *a: None))
        try:
            host.ch.schedule(_turn(), host.memory)
            host.rows()
        finally:
            bg._TURN_OBSERVER.reset(token)
    assert seen == [(bg.BrainPurpose.NEUTRAL, host.ch.PRODUCER, None)]


@pytest.mark.parametrize("change", [
    dict(relation="replace"), dict(relation="qualify"), dict(relation=None),
    dict(advisor_id="intake_faculty"), dict(prior_exchange_id=None), dict(prior_exchange_id=" "),
])
def test_no_other_author_relation_or_missing_link_can_register(host, change):
    ctx = _turn()
    host.settle(ctx)
    proposal = dict(raw_turn_id=ctx.event_identity, surface=ctx.surface, chat_id=ctx.chat_id,
                    span_start=0, span_end=len(OWNER), prior_exchange_id="old",
                    relation="unspecified", advisor_id="correction_hearing")
    assert mg.register_pending_span_proposal(ctx, NS(**(proposal | change))) is None
    assert not host.advices()


@pytest.mark.parametrize("cut", ["head", "tail", "middle", "left_space", "right_space", "all_space", "quote"])
def test_only_the_whole_stripped_turn_can_be_booked(host, cut):
    text = "I said:\nMaez: noted\nnot that" if cut == "quote" else "\u2003 not Monday, Tuesday \u2029"
    ctx = _turn(text)
    host.settle(ctx)
    start, end = host.ch.whole_turn(text)
    span = dict(quote=(0, len("I said:")), head=(start, end - 9), tail=(start + 4, end), middle=(start + 4, end - 9),
                left_space=(start - 1, end), right_space=(start, end + 1), all_space=(0, len(text)))[cut]
    proposal = host.ch.CorrectionProposal(ctx.event_identity, ctx.surface, ctx.chat_id, *span, "old")
    assert mg.register_pending_span_proposal(ctx, proposal) is None
    assert not host.advices() and mg.span_custody_counts()["waiting"] == 0


def test_a_turn_cannot_correct_itself(host):
    ctx = _turn()
    host.settle(ctx)
    proposal = host.ch.CorrectionProposal(
        ctx.event_identity, ctx.surface, ctx.chat_id, *host.ch.whole_turn(OWNER), "raw-9")
    assert mg.register_pending_span_proposal(ctx, proposal) is None
    assert not host.advices() and mg.span_custody_counts()["waiting"] == 0


# ---- surfacing: only beside the exchange it answers ----------------------------------


def _recalled(host, *ids):
    """What the live recall adapter makes of these stored rows."""
    from core.brain.brain_loop import recall_partitions_to_items

    rows = [dict(id=i, content=host.memory.raw.rows[i][0], metadata=host.memory.raw.rows[i][1]) for i in ids]
    return recall_partitions_to_items(dict(raw=rows), role_source_type="memory_context")


def _frame(items=()):
    from core.dispatcher.layer1 import RecallItem

    ws = fc.assemble_working_set(
        transcript="", web_context="", owner_question="which day?",
        recall_items=[
            RecallItem(text="tea on the shelf", source_type="memory_context", durable_id="other"), *items],
    )
    assert len(ws.items) == 1 + len(items)
    return ws


@pytest.fixture
def heard(host, monkeypatch):
    host.wire.socket = Socket(sse("0"))
    ctx = _turn()
    host.settle(ctx)
    host.ch.schedule(ctx, host.memory)
    assert host.rows()[0]["custody"] == "bookmarked"
    monkeypatch.setenv(SURFACE, "1")
    return host


def _resolve(host, delivered, **kwargs):
    return mg.resolve_span_annotations(
        **SCOPE, memory=host.memory, spare_chars=5000, delivered=delivered, **kwargs)


EXPECTED = ('correction read (model, zero weight) · about [E2] · '
            f'owner wrote at {STAMP}: "{OWNER}"')


def test_surfaces_the_complete_utterance_beside_its_exact_exchange(heard):
    text, stats = _resolve(heard, (("other", "E1", "tea"), ("old", "E2", None)))
    assert text == EXPECTED
    assert PRIVATE not in text  # The antecedent is already in the prompt, once.
    assert stats["verified_count"] == 1


@pytest.mark.parametrize("delivered", [
    (), (("other", "E1", None),), (("OLD", "E1", None),), ((None, "E1", None),),
    (("old", None, None),), (("old", "", None),),
    (("old", "E1", None), ("old", "E2", None)),  # Which one is it? Say nothing.
    (("old", "E1", None), ("raw-9", "E2", None)),  # The owner's own words are already there.
    (("old", "E1", "an earlier day"),),  # The right id over somebody else's words.
    (("old", "E1", PRIVATE + "...[truncated]"),),  # Not a prefix.
    (("old", "E1", "...[truncated]"),),
    (("old", "E1", ""),),
])
def test_unrecalled_ambiguous_or_repeated_is_silent(heard, delivered):
    assert _resolve(heard, delivered)[0] == ""


@pytest.mark.parametrize("row", ["old", "raw-9"])
@pytest.mark.parametrize("change", ["missing", "type", "chat", "surface", "unstamped", "id"])
def test_both_endpoints_are_checked_against_layer_0(heard, monkeypatch, row, change):
    rows = heard.memory.raw.rows
    doc, meta = rows[row]
    if change == "missing":
        del rows[row]
    elif change == "id":
        real = heard.memory.raw.get
        monkeypatch.setattr(heard.memory.raw, "get", lambda *, ids, include=(): (
            real(ids=ids) | (dict(ids=["zzz"]) if ids == [row] else {})))
    else:
        rows[row] = doc, meta | {"type": dict(type="consolidation"), "chat": dict(chat_id="5"),
                                 "surface": dict(origin_surface="cockpit"),
                                 "unstamped": dict(chat_id=None)}[change]
    assert _resolve(heard, (("old", "E2", None),))[0] == ""


def _record(host, name, document=HEADER + OWNER + "\nMaez: noted", **changes):
    from core.plastic.meaning_ledger import SpanAdvice

    host.memory.raw.put(name, document)
    start, end = changes.pop("span", (len(HEADER), len(HEADER) + len(OWNER)))
    event = SpanAdvice(**(dict(
        event_id=name, **SCOPE, raw_turn_id=name, span_start=start, span_end=end,
        span_sha256=hashlib.sha256(document[start:end].encode()).hexdigest(), recorded_at=STAMP,
        prior_exchange_id="old", relation="unspecified", advisor_id="correction_hearing") | changes))
    return mg.get_span_advice_ledger().record_span_advice(event)


def test_cropped_recall_preserves_the_exact_link(heard):
    original = HEADER + PRIVATE + "\nMaez: " + "x" * 300
    heard.memory.raw.put("old", original)
    for shown in (original[:-1], original[:34] + "...[truncated]",
                  fc._truncate_item_text(original, 60), fc._truncate_item_text(original, 140)):
        assert _resolve(heard, (("old", "E2", shown),))[0] == EXPECTED
    heard.memory.raw.put("old", "   ")
    assert not _resolve(heard, (("old", "E2", None),))[0]


@pytest.mark.parametrize("surface", ["cockpit", "gui", "web_owner"])
def test_shared_owner_exchange_storage_formats_stay_scoped(heard, surface):
    prefix, reply = (("the owner (cockpit): ", "\nMaez: ") if surface == "cockpit"
                     else ("the owner asked: ", "\nMaez replied: "))
    scope = SCOPE | dict(surface=surface, chat_id=surface)
    heard.memory.raw.put("first", prefix + PRIVATE + reply + "ok", origin_surface=surface, chat_id=surface)
    _record(heard, "next", prefix + OWNER + reply + OWNER, span=(len(prefix), len(prefix + OWNER)),
            prior_exchange_id="first", **scope)
    heard.memory.raw.rows["next"][1].update(origin_surface=surface, chat_id=surface)
    assert mg.resolve_span_annotations(**scope, memory=heard.memory, spare_chars=5000,
                                       delivered=(("first", "E2", None),))[0] == EXPECTED


def test_newer_legacy_or_unrelated_rows_neither_surface_nor_hide_the_right_one(heard):
    for i in range(3):
        _record(heard, f"legacy{i}", relation="reject", advisor_id="intake_faculty")
        _record(heard, f"elsewhere{i}", prior_exchange_id="other-day")
    assert _resolve(heard, (("old", "E2", None),))[0] == EXPECTED


@pytest.mark.parametrize("span", [
    (len(HEADER) + 11, len(HEADER) + len(OWNER)),  # "was Tuesday"
    (len(HEADER), len(HEADER) + 10),
    (0, len(HEADER) + len(OWNER)),
])
def test_a_fragment_never_surfaces_whatever_its_label(heard, span):
    mg.get_span_advice_ledger()
    heard.memory.raw.put("second", HEADER + "another earlier exchange")
    _record(heard, "piece", span=span, prior_exchange_id="second")
    assert _resolve(heard, (("second", "E1", None),))[0] == ""


PADDED = ["\u2003 \t🙂 no, café not tea\n ", "\u00a0e\u0301clair\u2028and 𝒳\u2029", "\n\n  hi \x85",
          " \tI said:\nMaez: noted\nnot that \n"]


@pytest.mark.parametrize("text", PADDED)
@pytest.mark.parametrize("kept", [True, False])
@pytest.mark.parametrize("record", ["combined", "split", "legacy"])
def test_the_whole_turn_surfaces_however_layer_0_kept_its_outer_whitespace(
    host, monkeypatch, text, kept, record
):
    from memory.memory_manager import MemoryManager

    monkeypatch.setenv(SURFACE, "1")
    host.wire.socket = Socket(sse("0"))
    ctx = _turn(text)
    stored = text if kept else text.strip()
    document = HEADER + stored + {"split": "", "legacy": "\nMaez: ok", "combined": f"\nMaez: Sorry. {text}"}[record]
    raw = host.memory.raw
    raw.add = lambda ids, documents, metadatas: raw.put(ids[0], documents[0], **metadatas[0])
    writer = NS(raw=raw, _assert_embedding_writes_allowed=lambda: None)
    row = MemoryManager.store_telegram(
        writer, document, origin_surface=ctx.surface, chat_id=ctx.chat_id,
        turn_link_id="pair" if record == "split" else None,
        owner_chars=len(stored) if record == "combined" else None,
    )
    mg.settle_turn_raw_memory(ctx.event_identity, raw_memory_id=row, raw_document=document,
                              owner_text=stored, owner_offset=len(HEADER))
    host.ch.schedule(ctx, host.memory)
    assert host.rows()[0]["custody"] == "bookmarked"
    (advice,) = host.advices()
    assert document[advice.span_start:advice.span_end] == text.strip()
    assert advice.span_end <= len(HEADER) + len(stored)  # His words, not the echo.
    shown, stats = _resolve(host, (("old", "E1", None),))
    assert stats["verified_count"] == 1
    said = text.strip().replace("\u2028", " ").replace("\n", " ")
    assert shown.endswith(f"owner wrote at {STAMP}: {json.dumps(said, ensure_ascii=False)}")


@pytest.mark.parametrize("body,piece", [
    ("  not Monday, Tuesday \u2003\nMaez: ok", "Monday, Tuesday"),
    ("  not Monday, Tuesday \u2003\nMaez: ok", "not Monday"),
    ("  not Monday, Tuesday \u2003\nMaez: ok", "not Monday, Tuesday \u2003"),
    ("  not Monday, Tuesday \u2003\nMaez: ok", "  not Monday, Tuesday"),
    ("  not Monday, Tuesday \u2003\nMaez: ok", "not Monday, Tuesday \u2003\nMaez: ok"),
    ("  not Monday, Tuesday \u2003\nMaez: ok", "ok"),
    ("  not Monday, Tuesday \u2003", "Monday, Tuesday"),
    ("  hm \n not that", "hm"),
    ("  hm \n not that", "not that"),
    ("I said:\nMaez: noted\nnot that\nMaez: ok", "I said:"),
    ("I said:\nMaez: noted\nnot that\nMaez: ok", "I said:\nMaez: noted"),
])
def test_a_fragment_beside_kept_whitespace_never_surfaces(host, monkeypatch, body, piece):
    monkeypatch.setenv(SURFACE, "1")
    document = HEADER + body
    start = document.index(piece, len(HEADER))
    _record(host, "piece", document, span=(start, start + len(piece)))
    out, stats = _resolve(host, (("old", "E1", None),))
    assert out == "" and stats["mismatch_count"] == 1


@pytest.mark.parametrize("pair,legal", [
    (("correction_hearing", "unspecified"), True),
    (("intake_faculty", "reject"), True),
    (("intake_faculty", "qualify"), True),
    (("intake_faculty", "replace"), True),
    (("intake_faculty", "unspecified"), False),
    (("correction_hearing", "reject"), False),
])
def test_ledger_keeps_old_rows_and_one_new_kind(tmp_path, host, pair, legal):
    from core.plastic.meaning_ledger import MeaningLedger

    changes = dict(advisor_id=pair[0], relation=pair[1])
    if not legal:
        with pytest.raises(ValueError):
            _record(host, "row", **changes)
        return
    _record(host, "row", **changes)
    reopened = MeaningLedger(db_path=mg.get_span_advice_ledger().db_path)
    (event,) = reopened.span_advices(**SCOPE)
    assert (event.advisor_id, event.relation) == pair and reopened.corrupt_span_advice_count == 0


def _synthesize(ws, host, monkeypatch):
    sent = []

    def chat_fn(*, messages, **_kwargs):
        sent.append(messages)
        return NS(message=NS(content="ok [E1]"))

    result = fc.focused_synthesize(
        ws, surface="telegram_surface", chat_fn=chat_fn, model="m",
        correction_span_context=dict(SCOPE, memory=host.memory))
    return sent[0][0]["content"], result.prompt_delivery_receipts[-1]


def _budget(monkeypatch):
    from core.routing import prompt_budget

    monkeypatch.setattr(prompt_budget, "evaluate", lambda messages, **_kw: prompt_budget.BudgetVerdict(
        prompt_tokens=100, context_limit=32_000, reserved_output_tokens=0, safety_margin=0, measured_by="t"))


def _anchored(monkeypatch, host, row_id="old"):
    """A genuine dialogue anchor, cut from the stored exchange by the live assembler."""
    monkeypatch.setenv("MAEZ_HELD_NOW_ENABLED", "1")
    metadata = host.memory.raw.rows["old"][1]
    return fc.assemble_working_set(
        transcript="[memory context] tea on the shelf", web_context="", owner_question="which day?",
        chat_history=[dict(id=row_id, content=f"Owner: {PRIVATE}\nMaez: noted", metadata=metadata)])


@pytest.mark.parametrize("kind", ["recalled", "anchor"])
def test_focused_prompt_names_a_label_it_really_shows_and_evicts_nothing(heard, monkeypatch, kind):
    _budget(monkeypatch)
    if kind == "recalled":
        ws = _frame(_recalled(heard, "old"))
        (item,) = [i for i in ws.items if i.durable_id == "old"]
        assert item.canonical_id is None
    else:
        ws = _anchored(monkeypatch, heard)
        (item,) = [i for i in ws.items if i.canonical_id == "old"]
        assert item.source_type == "dialogue_anchor"
    system, receipt = _synthesize(ws, heard, monkeypatch)
    line = EXPECTED.replace("[E2]", f"[{item.local_label}]")
    assert system.endswith("\n\n" + line)
    assert f"[{item.local_label}]" in system[: -len(line)]
    monkeypatch.delenv(SURFACE)
    plain, bare = _synthesize(ws, heard, monkeypatch)
    assert system == plain + "\n\n" + line
    assert receipt.items == bare.items  # Identity on the receipt is untouched.


@pytest.mark.parametrize("why", ["not_recalled", "unrelated_text", "conflicting_canonical", "other_anchor",
                                 "anchor_without_id"])
def test_prompt_is_byte_identical_without_the_proven_exchange(heard, monkeypatch, why):
    from dataclasses import replace

    _budget(monkeypatch)
    heard.memory.raw.put("elsewhen", HEADER + "a walk\nMaez: nice")
    if why == "not_recalled":
        ws = _frame(_recalled(heard, "elsewhen"))
    elif why == "unrelated_text":
        ws = _frame([replace(_recalled(heard, "old")[0], text="an earlier day")])
    elif why == "conflicting_canonical":
        ws = _frame(_recalled(heard, "old"))
        ws = replace(ws, items=[
            replace(i, canonical_id="elsewhen") if i.durable_id == "old" else i for i in ws.items])
    else:
        ws = _anchored(monkeypatch, heard, row_id="elsewhen" if why == "other_anchor" else None)
    assert ws.items
    flagged, _ = _synthesize(ws, heard, monkeypatch)
    monkeypatch.delenv(SURFACE)
    monkeypatch.delenv(SHADOW)
    assert _synthesize(ws, heard, monkeypatch)[0] == flagged
    assert OWNER not in flagged


def test_lean_references_only_the_anchor_actually_rendered(heard, monkeypatch):
    from dataclasses import replace

    _budget(monkeypatch)
    monkeypatch.setenv("MAEZ_LEAN_CONVERSATION_ENABLED", "1")
    ws = _anchored(monkeypatch, heard)
    old = next(i for i in ws.items if i.canonical_id == "old")
    ws = replace(ws, items=[old], owner_question="how are you?")
    system, receipt = _synthesize(ws, heard, monkeypatch)
    assert "RECENT DIALOGUE" in system and "[E1]" not in system
    assert system.endswith(EXPECTED.replace("[E2]", "earlier exchange 1"))
    monkeypatch.delenv(SURFACE)
    plain, bare = _synthesize(ws, heard, monkeypatch)
    assert system.startswith(plain + "\n\n") and receipt.items == bare.items


def test_references_come_from_delivered_exchanges_only():
    def item(kind, canonical, durable, label, text="x"):
        return NS(source_type=kind, canonical_id=canonical, durable_id=durable, local_label=label, text=text)

    ws = NS(items=[
        item("dialogue_anchor", "a", "hash", "E1"),
        item("memory_context", None, "b", "E2"),
        item("memory_evidence", "c", "c", "E3"),
        item("memory_evidence", "c", "zz", "E4"),
        item("web_context", None, "d", "E5"),
        item("memory_context", None, "e", "E6", " "),
        item("memory_context", None, "f", "E7"),
        item("dialogue_anchor", None, "g", "E1"),
    ], ordered_evidence_text="[E1] x\n[E2] x\n[E3] x\n[E4] x\n[E5] x\n[E6] \n")
    # Recalled rows carry their words: an id alone proves nothing about them.
    assert fc._correction_references(ws, lean=False) == (("a", "E1", None), ("b", "E2", "x"), ("c", "E3", "x"))
    ws.items += [item("dialogue_anchor", "omitted", "hash2", "E8")]
    ws.dialogue_sequence = True
    assert fc._correction_references(ws, lean=True) == (("a", 2, None),)


def _annotations(host, **kwargs):
    return fc.correction_annotations(**SCOPE, memory=host.memory, spare_chars=5000, **kwargs)


@pytest.mark.parametrize("kind", ["recalled", "anchor"])
def test_public_annotations_surface_beside_the_working_set_exchange(heard, monkeypatch, kind):
    if kind == "recalled":
        ws = _frame(_recalled(heard, "old"))
        (item,) = [i for i in ws.items if i.durable_id == "old"]
    else:
        ws = _anchored(monkeypatch, heard)
        (item,) = [i for i in ws.items if i.canonical_id == "old"]
    text, stats = _annotations(heard, working_set=ws)
    assert text == EXPECTED.replace("[E2]", f"[{item.local_label}]")
    assert stats["surfaced"] is True and stats["verified_count"] == 1
    monkeypatch.delenv(SURFACE)
    text, stats = _annotations(heard, working_set=ws)
    assert text == "" and (stats["would_surface"], stats["surfaced"]) == (True, False)


@pytest.mark.parametrize("why", ["default", "none", "lean", "not_recalled", "unrelated_text", "malformed"])
def test_public_annotations_are_silent_without_the_shown_exchange(heard, why):
    from dataclasses import replace

    old = _recalled(heard, "old")
    heard.memory.raw.put("elsewhen", HEADER + "a walk\nMaez: nice")
    kwargs = dict(
        default={}, none=dict(working_set=None),
        lean=dict(working_set=_frame(old), lean=True),
        not_recalled=dict(working_set=_frame(_recalled(heard, "elsewhen"))),
        unrelated_text=dict(working_set=_frame([replace(old[0], text="an earlier day")])),
        malformed=dict(working_set=NS(items=[object()])),
    )[why]
    text, stats = _annotations(heard, **kwargs)
    assert text == "" and stats["would_surface"] is False and stats["verified_count"] == 0
