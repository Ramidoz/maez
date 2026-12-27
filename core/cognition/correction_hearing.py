"""Which earlier exchange, if any, does the owner's new message correct?

One question to the resident brain, asked in the background after the reply is
finished and only while nobody else is using it. The model returns one number.
The host maps that number to a real Layer 0 id and bookmarks the whole owner
turn. The bookmark has zero weight and changes no standing.

One attempt per turn: a busy or preempted brain means this turn is not heard.
Nothing here logs or stores the owner's words or the model's output.
"""

from __future__ import annotations

from collections import deque
from contextvars import Context
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import queue
import threading
import time

from core.cognition.intake_faculty import budget_context
from core.cognition.intake_shadow import IntakeExchange, _context_provider, _exchange_text
from core.infra.env_flags import strict_env_flag

logger = logging.getLogger(__name__)

FLAG = "MAEZ_CORRECTION_SPAN_SHADOW"
PRODUCER = "correction_hearing.antecedent"
_TIMEOUT_S = 20.0
_MAX_TOKENS = 8
_QUEUE_SIZE = 8
_QUEUE_MAX_AGE_S = 120.0


@dataclass(frozen=True)
class CorrectionProposal:
    """Half-open character offsets in the unchanged ingress message."""

    raw_turn_id: str
    surface: str
    chat_id: str
    span_start: int
    span_end: int
    prior_exchange_id: str
    relation: str = "unspecified"
    advisor_id: str = "correction_hearing"


@dataclass(frozen=True)
class Heard:
    status: str
    index: int | None = None


def answer_grammar(count: int) -> str:
    legal = [*map(str, range(count)), "NONE", "UNCERTAIN"]
    return "root ::= " + " | ".join(f'"{answer}"' for answer in legal)


def parse_answer(text, count: int) -> tuple[str, int | None]:
    """Allow outer whitespace around exactly one grammar alternative."""
    text = text.strip() if isinstance(text, str) else ""
    if text in ("NONE", "UNCERTAIN"):
        return text.lower(), None
    if text in map(str, range(count)):
        return "admitted", int(text)
    return "invalid", None


def build_messages(message: str, exchanges) -> list[dict]:
    earlier = [{"index": i, "content": ex.content} for i, ex in enumerate(exchanges)]
    return [
        {
            "role": "system",
            "content": "Answer with one exchange index, NONE or UNCERTAIN. Output nothing else.",
        },
        {
            "role": "user",
            "content": (
                f"EARLIER_EXCHANGES_JSON:\n{json.dumps(earlier, ensure_ascii=False)}\n\n"
                f"OWNER_MESSAGE_JSON:\n{json.dumps(message, ensure_ascii=False)}\n\n"
                "Which numbered earlier exchange, if any, does the owner's message correct? "
                "Even if the owner's message also discusses other topics, return the index "
                "if any part of it corrects an earlier exchange."
            ),
        },
    ]


def _timed_out(error: BaseException, deadline: float) -> bool:
    if time.monotonic() >= deadline:
        return True
    while error is not None:
        if isinstance(error, TimeoutError):
            return True
        error = error.__cause__
    return False


def ask(message: str, exchanges, *, timeout_s: float = _TIMEOUT_S) -> Heard:
    """One background admission window, at most one request. Never retry preemption."""
    exchanges = tuple(exchanges)
    if not exchanges:
        return Heard("no_prior")
    from core.model_config import PRIMARY_MODEL
    from core.routing import llm_client
    from core.routing.brain_gateway import BrainBusy, BrainPurpose, with_purpose
    from core.routing.cancellable_brain_call import BrainPreempted

    deadline = time.monotonic() + timeout_s
    try:
        with with_purpose(BrainPurpose.NEUTRAL, producer="correction_hearing.antecedent"):
            response = llm_client.chat(
                model=PRIMARY_MODEL,
                messages=build_messages(message, exchanges),
                think=False,
                options={
                    "temperature": 0.0,
                    "num_predict": _MAX_TOKENS,
                    "grammar": answer_grammar(len(exchanges)),
                },
                timeout_s=timeout_s,
                idle_only=True,
            )
    except BrainBusy:
        return Heard("busy")
    except BrainPreempted:
        return Heard("preempted")
    except Exception as error:
        # Its text can quote the response. Only the kind of failure leaves here.
        return Heard("timeout" if _timed_out(error, deadline) else "backend_error")
    if getattr(response, "finish_reason", None) not in (None, "stop"):
        return Heard("invalid")
    return Heard(*parse_answer(response.message.content, len(exchanges)))


def whole_turn(text: str) -> tuple[int, int]:
    """Bounds of the owner's message in its exact ingress, without the outer whitespace."""
    start = len(text) - len(text.lstrip())
    return start, start + len(text.strip())


def telemetry_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "maez" / "correction_hearing.jsonl"


def _row(turn_ctx, status, *, custody=None, exchange_count=0, complete=False, started=None) -> dict:
    return {
        "ts": int(time.time()),
        "event_identity": turn_ctx.event_identity,
        "surface": turn_ctx.surface,
        "status": status,
        "custody": custody,
        "exchange_count": exchange_count,
        "context_complete": complete,
        "latency_ms": round((time.monotonic() - started) * 1000, 1) if started else None,
    }


def _emit(row: dict) -> None:
    # Its own file: the owner's words are covered in log lines, and an owner who
    # wrote "none" would have that status withheld there.
    try:
        path = telemetry_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            os.write(handle, (json.dumps(row, sort_keys=True) + "\n").encode())
        finally:
            os.close(handle)
    except OSError as error:
        logger.warning("correction hearing telemetry write failed: %s", type(error).__name__)


def _hear(turn_ctx, memory) -> None:
    from core.plastic import meaning_grounding

    started = time.monotonic()
    status, custody, visible, complete = "backend_error", None, (), False
    try:
        exchanges, complete = _context_provider(
            memory, turn_ctx.surface, turn_ctx.chat_id, turn_ctx.observed_at
        )
        turns = [_exchange_text(ex.content) for ex in exchanges]
        safe, visible = budget_context({"turns": turns, "exchanges": exchanges})
        complete = (
            complete
            and len(visible) == len(exchanges)
            and all(len(ex.content) <= 1200 for ex in visible)
        )
        # The model sees these positions and never an id.
        shown = tuple(
            IntakeExchange(ex.exchange_id, text) for ex, text in zip(visible, safe["turns"], strict=True)
        )
        heard = ask(turn_ctx.raw_text, shown)
        status = heard.status
        if heard.index is not None:
            seq = meaning_grounding.register_pending_span_proposal(
                turn_ctx,
                CorrectionProposal(
                    turn_ctx.event_identity,
                    turn_ctx.surface,
                    turn_ctx.chat_id,
                    *whole_turn(turn_ctx.raw_text),
                    shown[heard.index].exchange_id,
                ),
            )
            custody = "refused" if seq is None else "bookmarked"
    except Exception as error:
        logger.warning("correction hearing failed: %s", type(error).__name__)
    finally:
        # The other half has nothing left to wait for.
        meaning_grounding.discharge_span(turn_ctx.event_identity)
    _emit(_row(turn_ctx, status, custody=custody, exchange_count=len(visible), complete=complete,
               started=started))


class _Worker:
    """One bounded queue and one thread that carries nothing from the owner's turn."""

    def __init__(self):
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue(maxsize=_QUEUE_SIZE)
        self._seen: deque[str] = deque(maxlen=512)
        self._in_flight: set[str] = set()
        self._unwritten: deque[dict] = deque(maxlen=64)
        self._thread = None

    def schedule(self, turn_ctx, memory) -> str:
        with self._lock:
            if turn_ctx.event_identity in self._seen:
                return "duplicate"
            self._seen.append(turn_ctx.event_identity)
            try:
                self._queue.put_nowait((turn_ctx, memory, time.monotonic()))
            except queue.Full:
                # The caller is the reply path. The busy worker writes this row.
                self._unwritten.append(_row(turn_ctx, "queue_full"))
                return "queue_full"
            self._in_flight.add(turn_ctx.event_identity)
            if self._thread is None:
                self._thread = threading.Thread(
                    target=Context().run, args=(self._run,), name="correction-hearing", daemon=True
                )
                self._thread.start()
            return "scheduled"

    def release(self, identity) -> None:
        """Nobody will ask about this delivery. An original still in flight keeps its half."""
        from core.plastic.meaning_grounding import discharge_span

        with self._lock:
            if identity not in self._in_flight:
                discharge_span(identity)

    def _run(self) -> None:
        while True:
            self._one(*self._queue.get())

    def _one(self, turn_ctx, memory, queued) -> None:
        try:
            if strict_env_flag(FLAG):
                if time.monotonic() - queued > _QUEUE_MAX_AGE_S:
                    _emit(_row(turn_ctx, "expired"))
                else:
                    _hear(turn_ctx, memory)
            while self._unwritten:
                _emit(self._unwritten.popleft())
        except Exception as error:
            logger.warning("correction hearing worker failed: %s", type(error).__name__)
        finally:
            with self._lock:
                self._in_flight.discard(turn_ctx.event_identity)
            self.release(turn_ctx.event_identity)


_WORKER = _Worker()


def release(identity) -> None:
    """This delivery of a turn will not be asked about."""
    _WORKER.release(identity)


def schedule(turn_ctx, memory) -> str:
    """Hand over one finished owner turn. Returns at once, without reading or asking anything."""
    status = _WORKER.schedule(turn_ctx, memory) if strict_env_flag(FLAG) else "disabled"
    if status != "scheduled":
        release(turn_ctx.event_identity)
    return status
