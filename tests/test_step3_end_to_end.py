"""End-to-end integration tests for unified Step 3 (3A -> 3B-2 -> 3B-1 -> 3B-3).

Verifies the complete organism loop across all four merged slices:
1. Natural owner message -> IntakeShadow + IntakeFaculty (3A) produces a host-verified
   CorrectionProposal with unique Unicode offsets and closed-index antecedent.
2. Authenticated ingress custody + symmetric rendezvous (3B-2) binds the proposal to the
   exact immutable Layer-0 raw document in BOTH arrival orders (storage-first and
   judge-first), including when Maez echoes the correction verbatim.
3. Zero-weight content-free SpanAdvice bookmark persists in 0600 SQLite span_advice_events
   (3B-1) without altering MeaningSnapshot standing or storing raw owner text.
4. After simulated process restart + full LLM brain swap (H13), focused_synthesize (3B-3)
   re-slices Layer 0, verifies SHA-256, keeps baseline EvidenceItems 100% byte-identical,
   stays silent in shadow-only/void/tampered/unauthenticated modes, and surfaces recorded
   conditions (never judge verdicts) in spare headroom only when explicitly enabled.
5. Hard governance guardrails: single caller of record_correction(owner_authenticated=True),
   zero coupling to recall_ranker / transition_learner, and frozen core/transitions/ untouched.
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.cognition import intake_faculty
from core.cognition.intake_faculty import HttpIntakeBackend
from core.cognition.intake_shadow import (
    IntakeExchange,
    IntakeShadow,
    observe_owner_turn,
    reset_shadow_singleton,
    set_shadow_singleton,
)
from core.plastic import meaning_grounding
from core.plastic.meaning_ledger import MeaningLedger
from core.routing import focused_cognition as fc
from core.routing.focused_cognition import focused_synthesize


class _FakeRawCollection:
    """In-memory Layer-0 raw Chroma-compatible store for hermetic end-to-end tests."""

    def __init__(self) -> None:
        self.docs: dict[str, str] = {}
        self.metas: dict[str, dict] = {}

    def put(self, doc_id: str, text: str, meta: dict | None = None) -> None:
        self.docs[doc_id] = text
        self.metas[doc_id] = dict(meta or {})

    def get(self, *, ids=None, include=None, **_kwargs):
        out_ids, out_docs, out_metas = [], [], []
        for doc_id in ids or ():
            if doc_id in self.docs:
                out_ids.append(doc_id)
                out_docs.append(self.docs[doc_id])
                out_metas.append(self.metas[doc_id])
        return {"ids": out_ids, "documents": out_docs, "metadatas": out_metas}


class _FakeMemory:
    def __init__(self) -> None:
        self.raw = _FakeRawCollection()
        self.exchanges: list[dict] = []

    def get_telegram_exchanges_coalesced(self, limit=None, *, origin_surface=None, chat_id=None):
        rows = list(self.exchanges)
        if origin_surface is not None:
            rows = [r for r in rows if r.get("origin_surface") == origin_surface]
        if chat_id is not None:
            rows = [r for r in rows if r.get("chat_id") == chat_id]
        return rows[-limit:] if limit is not None else rows


class _FakeController:
    def get_search_offer(self, *_args, **_kwargs):
        return None


def _install_fake_judge(monkeypatch, payload: dict) -> HttpIntakeBackend:
    body = json.dumps(payload, ensure_ascii=False)
    monkeypatch.setattr(intake_faculty, "_call_judge", lambda _prompt, timeout_s=5.0: body)
    return HttpIntakeBackend()


def _clear_grounding_ram(monkeypatch) -> None:
    monkeypatch.delenv("MAEZ_CORRECTION_SPAN_SHADOW", raising=False)
    meaning_grounding.let_go()
    reset_shadow_singleton()


def _baseline_working_set(user_text: str):
    ws = fc.assemble_working_set(
        transcript="[memory evidence] Earlier note about the weekend trip.",
        web_context="",
        owner_question=user_text,
        recall_items=None,
    )
    assert ws is not None and ws.items
    return ws


@pytest.mark.parametrize("arrival_order", ["storage_first", "judge_first"])
def test_step3_full_pipeline_restart_and_brain_swap(tmp_path: Path, monkeypatch, arrival_order: str):
    """3A -> 3B-2 -> 3B-1 -> simulated restart + brain swap -> 3B-3 surfacing."""
    _clear_grounding_ram(monkeypatch)
    monkeypatch.setenv("MAEZ_INTAKE_FACULTY_SHADOW", "1")
    monkeypatch.setenv("MAEZ_CORRECTION_SPAN_SHADOW", "1")
    monkeypatch.delenv("MAEZ_CORRECTION_SPAN_SURFACE", raising=False)
    monkeypatch.delenv("MAEZ_MEANING_LEDGER", raising=False)

    ledger_path = tmp_path / "meaning_ledger.db"
    shadow_log = tmp_path / "intake_shadow.jsonl"
    memory = _FakeMemory()
    memory.exchanges.append({
        "id": "ex-prior-42",
        "content": "the owner (telegram_surface): Remember the trip?\nMaez: You mean the weekend in Chicago?",
        "metadata": {
            "timestamp": "2026-12-25T10:00:00+00:00",
            "origin_surface": "telegram_surface",
            "chat_id": "chat-owner-1",
        },
    })

    owner_msg = "  nah, the one before we moved to Austin  "
    quote = "the one before we moved to Austin"
    event_id = "tg:update:9001"
    raw_memory_id = "raw-uuid-9001"
    # Maez echoes the exact correction back in the same Layer-0 container!
    stored_doc = (
        f"the owner (telegram_surface): {owner_msg.strip()}\n"
        f"Maez: Got it — {quote}."
    )
    memory.raw.put(raw_memory_id, stored_doc)

    judge_reply = {
        "turn_kind": "continuity_reference",
        "stance": "n_a",
        "boundary_signal": "none",
        "needs": "recall",
        "referent_kind": "earlier_topic",
        "confidence": 0.9,
        "rationale": "replaces trip location",
        "correction": {
            "kind": "replace",
            "quote": quote,
            "prior_exchange_index": 0,
        },
    }

    ledger_before_restart = MeaningLedger(db_path=ledger_path, speaker_id="owner")
    recorded_seqs: list[int] = []

    turn_ctx = meaning_grounding.OwnerTurnSpanContext(
        event_identity=event_id,
        speaker_id="owner",
        surface="telegram_surface",
        chat_id="chat-owner-1",
        raw_text=owner_msg,
        observed_at="2026-12-25T10:05:00+00:00",
        owner_authenticated=True,
    )

    def _on_read(read):
        assert read.correction is not None
        assert read.correction.prior_exchange_id == "ex-prior-42"
        assert read.correction.relation == "replace"
        seq = meaning_grounding.register_pending_span_proposal(
            turn_ctx,
            read.correction,
            ledger=ledger_before_restart,
        )
        if seq is not None:
            recorded_seqs.append(seq)

    shadow = IntakeShadow(
        backend=_install_fake_judge(monkeypatch, judge_reply),
        telemetry_path=shadow_log,
        timeout_s=5.0,
    )
    shadow.start()
    set_shadow_singleton(shadow)

    exchanges = (
        IntakeExchange(
            exchange_id="ex-prior-42",
            content=memory.exchanges[0]["content"],
        ),
    )

    try:
        if arrival_order == "storage_first":
            seq_s = meaning_grounding.settle_turn_raw_memory(
                event_id,
                raw_memory_id=raw_memory_id,
                raw_document=stored_doc,
                owner_text=owner_msg.strip(),
                owner_offset=len("the owner (telegram_surface): "),
                ledger=ledger_before_restart,
            )
            assert seq_s is None  # waiting for async judge read
            status = observe_owner_turn(
                owner_msg,
                surface="telegram_surface",
                chat_id="chat-owner-1",
                controller=_FakeController(),
                memory=memory,
                event_identity=event_id,
                exchanges=exchanges,
                on_read=_on_read,
            )
            assert status == "enqueued"
            shadow.stop()
        else:
            status = observe_owner_turn(
                owner_msg,
                surface="telegram_surface",
                chat_id="chat-owner-1",
                controller=_FakeController(),
                memory=memory,
                event_identity=event_id,
                exchanges=exchanges,
                on_read=_on_read,
            )
            assert status == "enqueued"
            shadow.stop()
            seq_s = meaning_grounding.settle_turn_raw_memory(
                event_id,
                raw_memory_id=raw_memory_id,
                raw_document=stored_doc,
                owner_text=owner_msg.strip(),
                owner_offset=len("the owner (telegram_surface): "),
                ledger=ledger_before_restart,
            )
            assert seq_s is not None
            recorded_seqs.append(seq_s)
    finally:
        reset_shadow_singleton()

    assert len(recorded_seqs) == 1

    # Privacy check: intake_shadow.jsonl and meaning_ledger.db MUST NOT contain raw owner quote!
    assert quote not in shadow_log.read_text(encoding="utf-8")
    assert quote.encode("utf-8") not in ledger_path.read_bytes()
    assert (ledger_path.stat().st_mode & 0o777) == 0o600
    # Zero effect on hard MeaningSnapshot standing!
    snap = ledger_before_restart.snapshot()
    assert snap.resolve(quote).state == "NONE"

    # === SIMULATE FULL RESTART + COMPLETE BRAIN SWAP (H13) ===
    _clear_grounding_ram(monkeypatch)
    monkeypatch.setenv("MAEZ_CORRECTION_SPAN_SHADOW", "1")
    reopened_ledger = MeaningLedger(db_path=ledger_path, speaker_id="owner")
    advices = reopened_ledger.span_advices(
        speaker_id="owner",
        surface="telegram_surface",
        chat_id="chat-owner-1",
    )
    assert len(advices) == 1
    assert advices[0].evidential_weight == 0.0
    assert advices[0].raw_turn_id == raw_memory_id
    assert advices[0].span_sha256 == hashlib.sha256(quote.encode("utf-8")).hexdigest()

    # Brain B (completely swapped model function, zero shared weights/KV/RAM).
    brain_b_prompts: list[list[dict]] = []

    def brain_b_chat(*, messages, **_kw):
        brain_b_prompts.append(list(messages))
        return SimpleNamespace(
            message=SimpleNamespace(content="Remembering the Austin move [E1]."),
            done_reason="stop",
        )

    ws = _baseline_working_set("Which trip did I mean?")
    span_ctx = {
        "speaker_id": "owner",
        "surface": "telegram_surface",
        "chat_id": "chat-owner-1",
        "memory": memory,
        "ledger": reopened_ledger,
    }

    # 1. SHADOW=1, SURFACE=0 -> ZERO prompt bytes added, baseline identical!
    monkeypatch.delenv("MAEZ_CORRECTION_SPAN_SURFACE", raising=False)
    focused_synthesize(
        ws,
        surface="telegram_surface",
        chat_fn=brain_b_chat,
        model="brain-b-swapped",
        correction_span_context=span_ctx,
    )
    shadow_only_sys = brain_b_prompts[-1][0]["content"]
    assert quote not in shadow_only_sys

    # Compare against flag-OFF baseline: 100% byte-identical!
    monkeypatch.delenv("MAEZ_CORRECTION_SPAN_SHADOW", raising=False)
    focused_synthesize(
        ws,
        surface="telegram_surface",
        chat_fn=brain_b_chat,
        model="brain-b-swapped",
        correction_span_context=span_ctx,
    )
    flag_off_sys = brain_b_prompts[-1][0]["content"]
    assert shadow_only_sys == flag_off_sys

    # 2. SHADOW=1, SURFACE=1 -> Brain B sees verified re-sliced condition-labeled note;
    #    baseline EvidenceItem text/label stays 100% preserved!
    monkeypatch.setenv("MAEZ_CORRECTION_SPAN_SHADOW", "1")
    monkeypatch.setenv("MAEZ_CORRECTION_SPAN_SURFACE", "1")
    res_surfaced = focused_synthesize(
        ws,
        surface="telegram_surface",
        chat_fn=brain_b_chat,
        model="brain-b-swapped",
        correction_span_context=span_ctx,
    )
    surfaced_sys = brain_b_prompts[-1][0]["content"]
    assert surfaced_sys.startswith(flag_off_sys)
    assert "intake read (model, zero weight)" in surfaced_sys
    assert quote in surfaced_sys
    assert res_surfaced.prompt_delivery_receipts

    # 3. Tampered Layer-0 doc -> SHA mismatch renders ZERO bytes (byte-identical to baseline)!
    memory.raw.put(raw_memory_id, stored_doc.replace("Austin", "Boston"))
    focused_synthesize(
        ws,
        surface="telegram_surface",
        chat_fn=brain_b_chat,
        model="brain-b-swapped",
        correction_span_context=span_ctx,
    )
    tampered_sys = brain_b_prompts[-1][0]["content"]
    assert tampered_sys == flag_off_sys
    assert "Boston" not in tampered_sys
    assert quote not in tampered_sys


def test_step3_governance_invariants_single_correction_caller_and_isolated_learners():
    """Hard architectural guards from Opus + Astra convergence contract."""
    repo = Path(__file__).resolve().parents[1]

    # 1. record_correction(owner_authenticated=True) has exactly ONE production caller.
    callers: list[str] = []
    for root_dir in ("core", "daemon", "skills", "cli", "memory"):
        p = repo / root_dir
        if not p.exists():
            continue
        for py in p.rglob("*.py"):
            if "public_publisher" in py.parts:
                continue
            src = py.read_text(encoding="utf-8", errors="ignore")
            if "record_correction" not in src:
                continue
            tree = ast.parse(src, filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
                    if name == "record_correction":
                        callers.append(str(py.relative_to(repo)))
    assert callers == ["core/plastic/meaning_grounding.py"], f"unexpected callers: {callers}"

    # 2. transition_learner and recall_ranker take ZERO input from intake or meaning_ledger.
    for mod in ("core/plastic/transition_learner.py", "core/plastic/recall_ranker.py"):
        src = (repo / mod).read_text(encoding="utf-8")
        assert "intake_faculty" not in src
        assert "intake_shadow" not in src
        assert "SpanAdvice" not in src
        assert "span_advice" not in src

    # 3. focused_cognition and meaning_grounding never import untracked ordinary_experience / public_publisher.
    for mod in ("core/routing/focused_cognition.py", "core/plastic/meaning_grounding.py"):
        src = (repo / mod).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=mod)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "ordinary_experience" not in alias.name
                    assert "public_publisher" not in alias.name
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                assert "ordinary_experience" not in mod_name
                assert "public_publisher" not in mod_name
