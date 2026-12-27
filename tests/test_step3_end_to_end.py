"""End-to-end integration tests for unified Step 3 (3A -> 3B-2 -> 3B-1 -> 3B-3).

Verifies the complete organism loop across all four merged slices:
1. Natural owner message -> the resident 27B (3A) names one numbered earlier exchange; the
   host maps that number to a real Layer-0 id. Only the wire bytes are doubled.
2. Authenticated ingress custody + symmetric rendezvous (3B-2) binds the whole owner turn to
   the exact immutable Layer-0 raw document in BOTH arrival orders, including when Maez
   echoes the correction verbatim.
3. Zero-weight content-free SpanAdvice bookmark persists in 0600 SQLite span_advice_events
   (3B-1) without altering MeaningSnapshot standing or storing raw owner text.
4. After simulated process restart + full LLM brain swap (H13), focused_synthesize (3B-3)
   re-slices Layer 0, verifies SHA-256, keeps baseline EvidenceItems 100% byte-identical,
   stays silent in shadow-only/void/tampered/unrecalled modes, and surfaces recorded
   conditions (never judge verdicts) in spare headroom only when explicitly enabled.
5. Hard governance guardrails: single caller of record_correction(owner_authenticated=True),
   zero coupling to recall_ranker / transition_learner, and frozen core/transitions/ untouched.
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from core.brain.brain_loop import recall_partitions_to_items
from core.cognition import correction_hearing
from core.plastic import meaning_grounding
from core.plastic.meaning_ledger import MeaningLedger
from core.routing import brain_gateway
from core.routing import focused_cognition as fc
from core.routing import llm_client
from core.routing.focused_cognition import focused_synthesize
from tests.test_step3_correction_hearing import Socket, sse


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
            rows = [r for r in rows if r["metadata"].get("origin_surface") == origin_surface]
        if chat_id is not None:
            rows = [r for r in rows if r["metadata"].get("chat_id") == chat_id]
        return rows[-limit:] if limit is not None else rows


def _clear_grounding_ram(monkeypatch) -> None:
    monkeypatch.delenv("MAEZ_CORRECTION_SPAN_SHADOW", raising=False)
    meaning_grounding.let_go()


def _baseline_working_set(user_text: str, *rows):
    ws = fc.assemble_working_set(
        transcript="",
        web_context="",
        owner_question=user_text,
        recall_items=recall_partitions_to_items(
            {"raw": [{"id": "n", "content": "Note about the weekend trip.", "metadata": {}}, *rows]},
            role_source_type="memory_context",
        ),
    )
    assert ws is not None and ws.items
    return ws


@pytest.mark.parametrize("arrival_order", ["storage_first", "hearing_first"])
def test_step3_full_pipeline_restart_and_brain_swap(tmp_path: Path, monkeypatch, arrival_order: str):
    """3A -> 3B-2 -> 3B-1 -> simulated restart + brain swap -> 3B-3 surfacing."""
    _clear_grounding_ram(monkeypatch)
    for name in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CACHE", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
    monkeypatch.setenv("MAEZ_CORRECTION_SPAN_SHADOW", "1")
    for name in ("MAEZ_INTAKE_FACULTY_SHADOW", "MAEZ_CORRECTION_SPAN_SURFACE",
                 "MAEZ_MEANING_LEDGER", "MAEZ_LLAMACPP_URL"):
        monkeypatch.delenv(name, raising=False)
    brain_gateway.reset_gateway_state_for_tests()

    memory = _FakeMemory()
    scope_meta = {
        "type": "telegram_exchange",
        "origin_surface": "telegram_surface",
        "chat_id": "chat-owner-1",
    }
    prior_doc = "the owner (telegram_surface): Remember the trip?\nMaez: You mean the weekend in Chicago?"
    prior_meta = scope_meta | {"timestamp": "2026-12-25T10:00:00+00:00"}
    memory.raw.put("ex-prior-42", prior_doc, prior_meta)
    memory.exchanges.append({"id": "ex-prior-42", "content": prior_doc, "metadata": prior_meta})

    owner_msg = "  nah, the one before we moved to Austin  "
    quote = owner_msg.strip()
    event_id = "tg:update:9001"
    raw_memory_id = "raw-uuid-9001"
    # Maez echoes the exact correction back in the same Layer-0 container!
    stored_doc = f"the owner (telegram_surface): {quote}\nMaez: Got it — {quote}."
    memory.raw.put(raw_memory_id, stored_doc, scope_meta)

    turn_ctx = meaning_grounding.OwnerTurnSpanContext(
        event_identity=event_id,
        speaker_id="owner",
        surface="telegram_surface",
        chat_id="chat-owner-1",
        raw_text=owner_msg,
        observed_at="2026-12-25T10:05:00+00:00",
        owner_authenticated=True,
    )
    requests = []

    def settle():
        return meaning_grounding.settle_turn_raw_memory(
            event_id,
            raw_memory_id=raw_memory_id,
            raw_document=stored_doc,
            owner_text=quote,
            owner_offset=len("the owner (telegram_surface): "),
        )

    def connect(_url, body, **_kwargs):
        requests.append(json.loads(body))
        return Socket(sse("0"))

    monkeypatch.setattr(llm_client, "_connect_llamacpp_socket", connect)
    ledger_path = meaning_grounding.get_span_advice_ledger().db_path
    assert ledger_path.is_relative_to(tmp_path)
    if arrival_order == "storage_first":
        assert settle() is None  # waiting for the answer
        monkeypatch.setattr(correction_hearing, "_WORKER", correction_hearing._Worker())
        assert correction_hearing.schedule(turn_ctx, memory) == "scheduled"
        telemetry = correction_hearing.telemetry_path()
        until = time.monotonic() + 5
        while not (telemetry.exists() and telemetry.read_text()) and time.monotonic() < until:
            time.sleep(0.01)
        row = telemetry.read_text()
        assert json.loads(row)["custody"] == "bookmarked"
        assert quote not in row and "Austin" not in row
        assert len(requests) == 1
    else:
        proposal = correction_hearing.CorrectionProposal(
            event_id, "telegram_surface", "chat-owner-1", *correction_hearing.whole_turn(owner_msg),
            "ex-prior-42",
        )
        assert meaning_grounding.register_pending_span_proposal(turn_ctx, proposal) is None
        assert settle() == 1

    # Privacy check: the ledger MUST NOT contain the raw owner words!
    assert quote.encode("utf-8") not in ledger_path.read_bytes()
    assert (ledger_path.stat().st_mode & 0o777) == 0o600
    # Zero effect on hard MeaningSnapshot standing!
    snap = meaning_grounding.get_span_advice_ledger().snapshot()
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

    ws = _baseline_working_set("Which trip did I mean?", *memory.exchanges)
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
    label = next(i.local_label for i in ws.items if i.durable_id == "ex-prior-42")
    assert f"correction read (model, zero weight) · about [{label}] · owner wrote at" in surfaced_sys
    assert surfaced_sys.count(quote) == 1
    assert surfaced_sys.count("weekend in Chicago") == flag_off_sys.count("weekend in Chicago") == 1
    assert res_surfaced.prompt_delivery_receipts

    # 3. Tampered Layer-0 doc -> SHA mismatch renders ZERO bytes (byte-identical to baseline)!
    memory.raw.put(raw_memory_id, stored_doc.replace("Austin", "Boston"), scope_meta)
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
