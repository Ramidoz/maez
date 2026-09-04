# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The dream record says which model ANSWERED, not which one was configured.

2026-09-03. Dreams #136-#143 recorded brain_identity=qwen36-27b while a
continuously resident Qwen3.8 server actually generated them. The stale
alias was requested and the server answered anyway, so nothing failed and
nothing noticed. The configured label and the responding model are two
different facts; they were passing for one field.

Those historical records stay exactly as written — append-only. These
tests cover the live capture seam so later records cannot repeat it.
"""
from __future__ import annotations

import ast
from pathlib import Path

from core.evolution.dream_input_ancestry import build

ROOT = Path(__file__).resolve().parents[1]


def _ancestry(**kw):
    base = dict(
        proposal_id="1", generation_time="2026-09-03T00:00:00+00:00",
        brain_identity="qwen36-27b", documents=["a"], ids=["i1"],
        metadatas=[{"type": "telegram_exchange"}], rendered_input="- a",
        output_proposal="out",
    )
    base.update(kw)
    return build(**base)


def test_model_served_is_recorded_when_the_server_says_it():
    a = _ancestry(model_served="qwen38-27b")
    assert a.model_served == "qwen38-27b"
    assert a.to_dict()["model_served"] == "qwen38-27b"


def test_configured_label_survives_beside_the_served_model():
    """Both coordinates are kept. The config label is still a fact about
    what the config believed; it just is not evidence of who answered."""
    a = _ancestry(model_served="qwen38-27b")
    assert a.brain_identity == "qwen36-27b"
    assert a.model_served != a.brain_identity


def test_unknown_is_empty_and_never_backfilled_from_the_config_label():
    a = _ancestry()
    assert a.model_served == ""
    assert a.brain_identity == "qwen36-27b"


def test_dream_cycle_passes_the_responding_model_not_the_constant():
    """AST, not substring: the ancestry call must read model_served off the
    response object. Searching the file text would match this docstring."""
    tree = ast.parse((ROOT / "core/evolution/dream_state.py").read_text())
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not any(k.arg == "model_served" for k in node.keywords):
            continue
        kw = next(k for k in node.keywords if k.arg == "model_served")
        src = ast.dump(kw.value)
        found.append(src)
    assert found, "dream cycle records no model_served"
    joined = " ".join(found)
    assert "model_served" in joined and "response" in joined
    assert "MODEL" not in joined, "must not fall back to the configured constant"


def test_llm_response_carries_model_served_and_defaults_to_none():
    from core.routing.llm_client import _LlmResponse, _LlmMessage

    r = _LlmResponse(message=_LlmMessage(content="x"))
    assert r.model_served is None


def test_openai_path_takes_the_model_off_the_completion():
    """The served model comes from the response, never from the request."""
    tree = ast.parse((ROOT / "core/routing/llm_client.py").read_text())
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and any(
            k.arg == "model_served" for k in node.keywords
        ):
            kw = next(k for k in node.keywords if k.arg == "model_served")
            hits.append(ast.dump(kw.value))
    assert hits, "no call populates model_served"
    assert any("completion" in h for h in hits), (
        "model_served must be read off the completion, not the request"
    )

def test_the_chat_return_carries_model_served_from_the_immutable_pass_record():
    """The served identity must reach callers by EXACT pass ancestry.

    2026-09-04: dream #148 recorded model_served=(unknown) beside
    brain_identity=qwen36-27b, while its own inference pass correctly
    recorded qwen38-27b. The field had been added only to the
    OpenAI-compatible return, which is not the path dream_state uses, so
    the truth existed one layer down and never surfaced.

    The repair is future-only and takes the value from the inference-pass
    record just created — never from config, the unit file, or a guess.
    """
    tree = ast.parse((ROOT / "core/routing/llm_client.py").read_text())
    chat = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "chat")
    returns = [r for r in ast.walk(chat)
               if isinstance(r, ast.Return) and isinstance(r.value, ast.Call)
               and isinstance(r.value.func, ast.Name)
               and r.value.func.id == "_LlmResponse"]
    assert returns, "chat() must return an _LlmResponse"
    for r in returns:
        kw = {k.arg: ast.dump(k.value) for k in r.value.keywords}
        assert "model_served" in kw, "chat() must carry the served identity"
        src = kw["model_served"]
        assert "_rec" in src, "model_served must come from the inference-pass record"
        for banned in ("MODEL", "config", "alias", "getenv"):
            assert banned not in src, f"model_served must not be sourced from {banned}"


def test_no_backfill_of_historical_records():
    """Old dream records keep their (unknown); the discrepancy is history."""
    import json
    from pathlib import Path

    p = Path("/home/rohit/maez/logs/dream_input_ancestry.jsonl")
    if not p.exists():
        return
    rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    older = [r for r in rows if r.get("generation_time", "") < "2026-09-04T05:00"]
    assert all(r.get("model_served", "") == "" for r in older), (
        "historical records must not be backfilled with a served identity"
    )

