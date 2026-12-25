"""Intake Understanding Faculty shadow telemetry.

Default-off, observation-only. Ingress supplies frozen exchanges or a UTC cutoff.
The background worker handles all archive reads and model work.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hmac
import json
import logging
import os
from pathlib import Path
import queue
import threading
import time
from typing import Any
from urllib.error import URLError

from core.infra.env_flags import strict_env_flag
from core.cognition.intake_faculty import (
    HttpIntakeBackend,
    IntakeRead,
    budget_context,
    correction_enabled,
)
from core.search.search_commitment import is_clear_yes, is_search_offer_worthy


logger = logging.getLogger(__name__)
_OFFER_KEY = os.urandom(32)


@dataclass(frozen=True)
class IntakeExchange:
    exchange_id: str
    content: str = field(repr=False)


def _hash(query: str) -> str:
    """Legacy offer correlation is local to this process."""
    return hmac.digest(_OFFER_KEY, query.encode("utf-8"), "sha256").hex()[:16]


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _bucket_latency(latency_s: float) -> float:
    return round(max(0.0, latency_s) * 1000.0, 1)


def _offer_for_model(offer) -> dict[str, Any] | None:
    """Verbatim OfferReceipt projection for the local 4B judge (Locked Decision #1).

    Disk telemetry retains only offer presence during correction observation.
    Legacy intake uses a process-keyed digest for the offered query.
    """
    if offer is None:
        return None
    if isinstance(offer, dict):
        out: dict[str, Any] = {
            "action_type": offer.get("action_type"),
            "stakes": offer.get("stakes"),
            "egress_class": offer.get("egress_class"),
            "executor": offer.get("executor"),
        }
        if "offered_query" in offer:
            out["offered_query"] = str(offer.get("offered_query") or "")
        elif "query" in offer:
            out["offered_query"] = str(offer.get("query") or "")
        elif "offered_query_hash" in offer:
            out["offered_query_hash"] = offer.get("offered_query_hash")
        return out
    return {
        "action_type": getattr(offer, "action_type", None),
        "stakes": getattr(offer, "stakes", None),
        "egress_class": getattr(offer, "egress_class", None),
        "executor": getattr(offer, "executor", None),
        "offered_query": str(getattr(offer, "offered_query", "") or ""),
    }


def offer_snapshot(offer) -> dict[str, Any] | None:
    snapshot = _offer_for_model(offer)
    if snapshot is None:
        return None
    if correction_enabled():
        return {"present": True}
    query = snapshot.pop("offered_query", None)
    if query is not None:
        snapshot["offered_query_hash"] = _hash(query)
    return snapshot


def _hard_want_verdict(text: str) -> str:
    try:
        from core.evolution.wants import is_hard_want

        return _bool(is_hard_want(text or ""))
    except Exception:
        return "unavailable"


def _continuity_verdict(text: str) -> str:
    try:
        from core.routing.focused_cognition import dialogue_continuity_state

        state = dialogue_continuity_state(text or "")
        return _bool(bool(getattr(state, "needs_dialogue", False)))
    except Exception:
        return "unavailable"


def _continuity_kind(text: str) -> str:
    try:
        from core.routing.focused_cognition import dialogue_continuity_state

        state = dialogue_continuity_state(text or "")
        kind = getattr(getattr(state, "kind", None), "value", None)
        return str(kind or "none")
    except Exception:
        return "unavailable"


def _recall_verdict(text: str) -> str:
    try:
        from core.memory.temporal_arithmetic import is_temporal_question
        from core.memory.temporal_anchor_recall import detect_temporal_anchor

        return _bool(bool(is_temporal_question(text) or getattr(detect_temporal_anchor(text), "anchor_kind", None)))
    except Exception:
        return "unavailable"


def gate_verdicts(text: str, *, controller, channel: str, chat_id: str) -> dict[str, str]:
    """Side-effect-free snapshots of today's gates.

    If a gate cannot be evaluated read-only, log unavailable. Never call a
    method that consumes/pops state.
    """
    verdicts = {
        "is_clear_yes": _bool(is_clear_yes(text or "")),
        "hard_want": _hard_want_verdict(text or ""),
        "continuity": _continuity_verdict(text or ""),
        "continuity_kind": _continuity_kind(text or ""),
        "recall_intent": _recall_verdict(text or ""),
        "search_worthy": _bool(is_search_offer_worthy(text or "")),
        "awaiting_card": "unavailable",
    }
    try:
        if controller is not None:
            verdicts["awaiting_card"] = _bool(controller.has_awaiting_card(channel, chat_id))
    except Exception:
        verdicts["awaiting_card"] = "unavailable"
    return verdicts


def _agreement(faculty_read: IntakeRead, gate_verdicts: dict[str, str]) -> dict[str, str]:
    if faculty_read.status != "ok":
        return {
            "commitment_response": "n_a",
            "boundary": "n_a",
            "continuity": "n_a",
            "recall": "n_a",
            "search": "n_a",
        }

    def cmp(name: str, faculty_bool: bool | None, gate_key: str) -> str:
        del name
        gate = gate_verdicts.get(gate_key)
        if faculty_bool is None or gate not in {"true", "false"}:
            return "n_a"
        return "agree" if (gate == "true") == faculty_bool else "disagree"

    return {
        "commitment_response": cmp(
            "commitment_response",
            faculty_read.turn_kind == "commitment_response" and faculty_read.stance == "yes",
            "is_clear_yes",
        ),
        "boundary": cmp(
            "boundary",
            faculty_read.turn_kind == "boundary" or faculty_read.boundary_signal in {"soft", "hard"},
            "hard_want",
        ),
        "continuity": cmp("continuity", faculty_read.turn_kind == "continuity_reference", "continuity"),
        "recall": cmp("recall", faculty_read.turn_kind == "recall_request" or faculty_read.needs == "recall", "recall_intent"),
        "search": cmp("search", faculty_read.turn_kind == "search_request" or faculty_read.needs == "search", "search_worthy"),
    }


def build_telemetry(
    *,
    message: str,
    context_turns: list[str],
    pending_offer: dict | None,
    faculty_read: IntakeRead,
    gate_verdicts: dict[str, str],
    status: str,
    latency_s: float,
    debug: bool = False,
    event_identity: str = "",
    exchange_ids: tuple[str, ...] = (),
    surface: str = "",
    context_complete: bool = False,
) -> dict[str, Any]:
    correction = faculty_read.correction
    observing = correction_enabled() or correction is not None
    debug = debug and not observing
    rec = {
        "ts": int(time.time()),
        "event_identity": event_identity,
        "exchange_ids": exchange_ids,
        "surface": surface,
        "context_complete": context_complete,
        "turn_len": len(message or ""),
        "context_turn_count": len(context_turns or []),
        "pending_offer": offer_snapshot(pending_offer),
        "faculty_read": faculty_read.to_telemetry(debug=debug),
        "gate_verdicts": dict(gate_verdicts or {}),
        "agreements": _agreement(faculty_read, gate_verdicts or {}),
        "faculty_latency_ms": _bucket_latency(latency_s),
        "status": status,
    }
    if observing:
        rec.update(
            correction_present=correction is not None,
            correction_relation=correction.relation if correction else None,
            antecedent_resolved=bool(correction and correction.prior_exchange_id),
        )
    if debug:
        context_blob = "\n".join(context_turns or [])
        rec["turn_excerpt"] = (message or "")[:160]
        rec["context_summary"] = context_blob[:360]
    return rec


class IntakeShadow:
    """Bounded queue + one-in-flight background worker.

    The live path only calls enqueue(). Model work happens in _run().
    """

    def __init__(
        self,
        backend,
        telemetry_path,
        *,
        maxsize: int = 64,
        # 2026-06-11 hearing fix: the judge finishes the pre-closed-think
        # read in ~8-10s (CPU-offloaded prefill), so 8.0s timed out at the
        # finish line. 20s is safe: the worker is async/off-reply-path, and
        # the bounded queue + one-in-flight still protect the audit judge —
        # a slow read costs shadow throughput, never reply latency.
        timeout_s: float = 20.0,
        debug: bool = False,
        rotate_bytes: int = 2_000_000,
        rotate_keep: int = 3,
    ):
        self._backend = backend
        self._path = Path(telemetry_path)
        self._q: queue.Queue = queue.Queue(maxsize=maxsize)
        self._timeout_s = timeout_s
        self._debug = debug
        self._rotate_bytes = max(1024, int(rotate_bytes))
        self._rotate_keep = max(1, int(rotate_keep))
        self._worker = None
        self._stop = threading.Event()
        self._in_flight = threading.Lock()
        self._emit_lock = threading.Lock()

    def enqueue(self, job: dict) -> str:
        try:
            self._q.put_nowait(dict(job or {}))
            return "enqueued"
        except queue.Full:
            # Overflow runs on the live owner-turn thread: never block on worker fsync.
            self._emit({"ts": int(time.time()), "status": "enqueue_failed"}, sync=False, blocking=False)
            return "enqueue_failed"
        except Exception:
            return "enqueue_failed"

    def start(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, name="intake-shadow", daemon=True)
            self._worker.start()

    def stop(self):
        self._stop.set()
        try:
            self._q.put_nowait(None)
        except Exception:
            pass
        if self._worker is not None:
            self._worker.join(timeout=1.0)

    def _run(self):
        while not self._stop.is_set():
            try:
                job = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            if job is None:
                break
            if not self._in_flight.acquire(blocking=False):
                self._emit({"ts": int(time.time()), "status": "judge_busy"})
                continue
            try:
                self._process(job)
            except Exception:
                self._emit({"ts": int(time.time()), "status": "backend_error"})
            finally:
                try:
                    self._in_flight.release()
                except Exception:
                    pass

    def _process(self, job: dict):
        exchanges = job.get("exchanges")
        complete = exchanges is not None
        if exchanges is None:
            exchanges, complete = _context_provider(
                job.get("memory"), job.get("surface"), job.get("chat_id"), job.get("cutoff_ts")
            )
        turns = [_exchange_text(ex.content) for ex in exchanges]
        context, visible = budget_context(
            {
                "turns": turns,
                "exchanges": exchanges,
                "pending_offer": job.get("pending_offer"),
                "surface": job.get("surface"),
            }
        )
        # The only legal antecedents are the turns actually visible to the judge.
        start = len(turns) - len(context["turns"])
        context.update(
            exchanges=visible,
            event_identity=job.get("event_identity", ""),
            chat_id=job.get("chat_id", ""),
        )
        started = time.monotonic()
        try:
            read, latency_s = self._backend.read(job.get("message", ""), context, self._timeout_s)
        except Exception as exc:
            reason = exc.reason if isinstance(exc, URLError) else exc
            status = "timeout" if isinstance(reason, TimeoutError) else "backend_error"
            read = IntakeRead.ambiguous(status=status)
            latency_s = time.monotonic() - started
        rec = build_telemetry(
            message=job.get("message", ""),
            context_turns=turns[start:],
            pending_offer=context["pending_offer"],
            faculty_read=read,
            gate_verdicts=job.get("gate_verdicts") or {},
            status=read.status,
            latency_s=latency_s,
            debug=self._debug and not job.get("correction_mode"),
            event_identity=context["event_identity"],
            exchange_ids=tuple(ex.exchange_id for ex in visible),
            surface=context["surface"],
            context_complete=(
                complete
                and start == 0
                and all(len(ex.content) <= 1200 for ex in visible)
                and context["pending_offer"] == job.get("pending_offer")
            ),
        )
        self._emit(rec)
        callback = job.get("on_read")
        if callback is not None:
            try:
                callback(read)
            except Exception:
                # Exception messages and tracebacks can contain bonded content.
                logger.warning("intake shadow read callback failed")

    def _rotate_if_needed(self):
        try:
            if not self._path.exists() or self._path.stat().st_size < self._rotate_bytes:
                return
            for idx in range(self._rotate_keep, 0, -1):
                src = self._path.with_name(self._path.name + f".{idx}")
                dst = self._path.with_name(self._path.name + f".{idx + 1}")
                if idx == self._rotate_keep:
                    if src.exists():
                        src.unlink()
                    continue
                if src.exists():
                    src.rename(dst)
            self._path.rename(self._path.with_name(self._path.name + ".1"))
        except Exception:
            pass

    def _emit(self, rec: dict, *, sync: bool = True, blocking: bool = True):
        acquired = False
        try:
            acquired = self._emit_lock.acquire(blocking=blocking)
            if not acquired:
                return
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._rotate_if_needed()
            with self._path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, sort_keys=True) + "\n")
                f.flush()
                if sync:
                    os.fsync(f.fileno())
        except Exception:
            if rec.get("status") == "timeout":
                logger.warning("intake shadow timeout telemetry write failed")
            else:
                logger.warning("intake shadow telemetry write failed")
        finally:
            if acquired:
                try:
                    self._emit_lock.release()
                except Exception:
                    pass


_SHADOW_SINGLETON = None


def _default_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "maez" / "intake_shadow.jsonl"


def _enabled() -> bool:
    return strict_env_flag("MAEZ_INTAKE_FACULTY_SHADOW")


def _debug_enabled() -> bool:
    return strict_env_flag("MAEZ_INTAKE_FACULTY_DEBUG")


def _get_shadow():
    global _SHADOW_SINGLETON
    if not _enabled():
        return None
    if _SHADOW_SINGLETON is None:
        _SHADOW_SINGLETON = IntakeShadow(
            HttpIntakeBackend(),
            _default_path(),
            debug=_debug_enabled(),
        )
        _SHADOW_SINGLETON.start()
    return _SHADOW_SINGLETON


def set_shadow_singleton(shadow):
    global _SHADOW_SINGLETON
    _SHADOW_SINGLETON = shadow


def reset_shadow_singleton():
    global _SHADOW_SINGLETON
    if _SHADOW_SINGLETON is not None:
        try:
            _SHADOW_SINGLETON.stop()
        except Exception:
            pass
    _SHADOW_SINGLETON = None


def _exchange_text(content: str) -> str:
    if len(content) <= 1200:
        return content
    return content[:397] + "..." + content[-800:]


def _context_provider(
    memory, surface: str, chat_id: str, cutoff_ts: str
) -> tuple[tuple[IntakeExchange, ...], bool]:
    """Read only scoped exchanges demonstrably older than the enqueue cutoff."""
    if memory is None or not surface or not chat_id or not cutoff_ts:
        return (), False
    try:
        cutoff = datetime.fromisoformat(cutoff_ts)
        coalesced = getattr(memory, "get_telegram_exchanges_coalesced", None)
        if callable(coalesced):
            rows = coalesced(limit=None, origin_surface=surface, chat_id=chat_id)
        else:
            rows = memory.get_telegram_exchanges(limit=None)
        # Both readers return oldest first. Only eligible rows consume a slot.
        scoped = []
        for row in reversed(rows):
            if not isinstance(row, dict):
                continue
            meta = row.get("metadata")
            if (
                not isinstance(meta, dict)
                or meta.get("origin_surface") != surface
                or meta.get("chat_id") is None
                or str(meta["chat_id"]) != chat_id
            ):
                continue
            try:
                timestamp = datetime.fromisoformat(meta.get("timestamp"))
            except (TypeError, ValueError):
                continue
            if timestamp.tzinfo is None or timestamp >= cutoff:
                continue
            exchange_id = row.get("id")
            content = row.get("content")
            if (
                isinstance(exchange_id, str)
                and exchange_id
                and isinstance(content, str)
                and content
            ):
                scoped.append(IntakeExchange(exchange_id, content))
                if len(scoped) == 6:
                    break
        return tuple(reversed(scoped)), len(scoped) == min(6, len(rows))
    except Exception:
        return (), False


def observe_owner_turn(
    message: str,
    *,
    surface: str,
    chat_id: str,
    controller,
    memory,
    channel: str = "telegram_text",
    event_identity: str = "",
    exchanges: tuple[IntakeExchange, ...] | None = None,
    on_read: Callable[[IntakeRead], None] | None = None,
) -> str:
    """Record the pre-turn cutoff without reading the archive on the caller thread.

    Returns disabled/enqueued/enqueue_failed. Never raises into the surface.
    """
    try:
        shadow = _get_shadow()
        if shadow is None:
            return "disabled"
        cutoff_ts = datetime.now(timezone.utc).isoformat() if exchanges is None else None
        try:
            offer = (
                controller.get_search_offer(channel, chat_id) if controller is not None else None
            )
        except Exception:
            offer = None
        job = {
            "message": message or "",
            "surface": surface,
            "chat_id": chat_id,
            "event_identity": event_identity,
            "exchanges": exchanges,
            "cutoff_ts": cutoff_ts,
            "memory": memory if exchanges is None else None,
            "on_read": on_read,
            "correction_mode": correction_enabled(),
            "pending_offer": _offer_for_model(offer),
            "gate_verdicts": gate_verdicts(
                message or "",
                controller=controller,
                channel=channel,
                chat_id=chat_id,
            ),
        }
        return shadow.enqueue(job)
    except Exception:
        return "enqueue_failed"
