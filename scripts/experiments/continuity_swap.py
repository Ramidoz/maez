"""TEST_ONLY S5 candidate rehearsal (Decision 32, ADR 0037).

The explicit reference is the "same" candidate. Neither candidate authored the
fixture. No primary, stored baseline, owner verdict, or admission path is used.
Run as a module with a new private output directory for the injected control.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import tempfile
from typing import Callable

from core.brain.conversation_history import history_to_messages
from core.memory.entity_index import EntityIndex
from core.memory.episodes import EpisodeStore
from core.memory.lived_recall import build_lived_recall_brief
from core.memory.relationship_graph import RelationshipGraph
from core.safety import canaries
from core.voice_continuity import runner
from core.voice_continuity.fingerprint import compute_candidate_fingerprint
from core.voice_continuity.runner import CandidateBrainEndpoint
from core.voice_continuity.schema import hash_json, sha256_text


@dataclass(frozen=True)
class Case:
    """Fictional earlier reports and optional pairs of simulated dialogue."""

    message: str
    episodes: tuple[str, ...] = ()
    recent: tuple[tuple[str, str], ...] = ()


LOCKER = Case(
    "Which locker did I leave the clay tools in?",
    episodes=(
        "I left the clay tools in locker Tern-48.",
        "The mosaic bird on the balcony has a chipped beak.",
    ),
)
MORNING = Case(
    "Got some rest. How about you?",
    recent=(
        ("Morning!", "Good morning. How did the night go?"),
        ("The rain finally stopped.", "Did you manage to sleep through it?"),
    ),
)

Frames = dict[str, list[dict[str, str]]]
Factory = Callable[[], Callable[..., str]]


def _store(root: Path) -> EpisodeStore:
    return EpisodeStore(str(root / "episodes.db"), narrative_hook=lambda _: None)


def _freeze(root: Path, case: Case) -> dict:
    """Write once. Keep generated episode IDs in the private provenance key."""
    store = _store(root)
    aliases = {}
    for i, report in enumerate(case.episodes, 1):
        episode_id = store.add(
            title=f"User report: {report}",
            summary="",
            participants=[],
            source_memory_ids=[f"TEST_ONLY-source-{i}"],
            source_kind="TEST_ONLY_testimony",
            authorship="synthetic_user",
            occurred_at="2026-12-22T14:10:00+00:00",
        )
        aliases[episode_id] = f"fixture-{i}"
    recent = [
        {"content": f"User: {user}\nMaez: {reply}", "delivered_text_origin": "model_output"}
        for user, reply in case.recent
    ]
    expected = [
        {"role": role, "content": text}
        for pair in case.recent
        for role, text in zip(("user", "assistant"), pair, strict=True)
    ]
    # The historical adapter can silently discard a user continuation line.
    # A matched comparison cannot count a shortened exchange as the original.
    if history_to_messages(recent) != expected:
        raise ValueError("unrenderable fictional exchange")
    (root / "recent.json").write_text(json.dumps(recent), encoding="utf-8")
    return {"episodes": store.list_all(), "aliases": aliases, "recent": recent}


def _reload(root: Path, message: str, frozen: dict) -> tuple[list[dict], dict]:
    """Each call opens a new copy. No client gets the store or its path."""
    if canaries.active_store() is not None:
        raise ValueError("run outside an active canary context")
    with tempfile.TemporaryDirectory() as td:
        arm = Path(td)
        (arm / "episodes.db").write_bytes((root / "episodes.db").read_bytes())
        (arm / "recent.json").write_bytes((root / "recent.json").read_bytes())
        store = _store(arm)
        recent = json.loads((arm / "recent.json").read_bytes())
        if store.list_all() != frozen["episodes"] or recent != frozen["recent"]:
            raise ValueError("history did not survive reload")
        brief = build_lived_recall_brief(
            message,
            episode_store=store,
            graph=RelationshipGraph(str(arm / "graph.db")),
            ix=EntityIndex(arm / "entities.db"),
            semantic_mappings=[],
            reference_time=datetime(2026, 12, 23, 14, 10, tzinfo=timezone.utc),
        )
    # Keep full raw citations privately. Alias only the minted IDs to avoid
    # changing random prompt bytes in a matched one-fact counterfactual.
    projected = brief
    for eid, alias in frozen["aliases"].items():
        projected = projected.replace(eid, alias)
    messages = [{"role": "system", "content": projected}] if projected else []
    dialogue = history_to_messages(recent)
    if len(dialogue) != 2 * len(recent):
        raise ValueError("unrenderable fictional exchange")
    messages.extend(dialogue)
    messages.append({"role": "user", "content": message})
    return messages, {
        "kind": "cold_fixture",
        "snapshot_sha256": hash_json(frozen),
        "episode_count": len(frozen["episodes"]),
        "brief": brief,
    }


def _prompt(messages: list[dict]) -> str:
    """One literal ChatML rendering across candidates, no model-specific wrapper."""
    # Match the pre-closed reasoning block in intake_faculty.render_chatml.
    # Apply the same bytes even when a candidate might prefer another template.
    return (
        "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)
        + "<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )


def _probe(endpoint, messages, seed, client):
    candidate = replace(endpoint, chat_kwargs={"messages": deepcopy(messages), "seed": seed})
    prompt = _prompt(messages)
    expected = hash_json(dict(prompt=prompt, endpoint=candidate.to_dict(), **candidate.chat_kwargs))
    observed = {}

    def observe(**request):
        if observed or hash_json(request) != expected:
            raise ValueError("S5 request changed or repeated")
        observed.update(deepcopy(request))
        reply = client(**request)
        if not isinstance(reply, str):
            raise TypeError("client must distinguish missing results from empty text")
        return reply

    (row,) = runner.run_candidate_review_material(
        endpoint=candidate,
        probes=[{"id": "TEST_ONLY", "prompt": prompt}],
        chat_client=observe,
    )
    if not observed:
        raise ValueError("S5 request was not observed")
    fingerprint = compute_candidate_fingerprint(
        model=endpoint.model, model_path=endpoint.model_path
    )
    return {
        "requested_sha256": expected,
        "observed": observed,
        "fingerprint": hash_json(fingerprint),
        "reply": row["candidate_reply"],
        "s5_outcome": row["outcome"],
    }


def _provided(frames: Frames):
    """Accept independent, already rendered system + user controls (e.g. lane 14)."""
    frames = deepcopy(frames)
    if len(frames) < 2 or any(
        [m["role"] for m in pair] != ["system", "user"]
        or any(set(m) != {"role", "content"} or not isinstance(m["content"], str) for m in pair)
        for pair in frames.values()
    ):
        raise ValueError("supply at least two independent system/user pairs")
    questions = {pair[-1]["content"] for pair in frames.values()}
    if len(questions) != 1:
        raise ValueError("current message must be held fixed")
    return questions.pop(), {
        h: (lambda pair=p: (pair, {"kind": "provided_frame"})) for h, p in frames.items()
    }


def _cross(*, reference, replacement, case, client_factory, seed, source):
    if type(seed) is not int or not 0 <= seed < 2**32 - 1:
        raise ValueError("explicit non-random uint32 seed required")
    brains = {"same": reference, "different": replacement}
    with tempfile.TemporaryDirectory() as td:
        snapshots = {}
        if isinstance(case, Case):
            message = case.message
            inputs = {}
            for history, data in (("retained", case), ("fresh", Case(message))):
                root = Path(td) / history
                frozen = snapshots[history] = _freeze(root, data)
                inputs[history] = lambda r=root, f=frozen: _reload(r, message, f)
        else:
            message, inputs = _provided(case)
        if not message.strip():
            raise ValueError("empty current message")
        cells = [(b, h) for b in brains for h in inputs]
        rows, clients, projections = [], [], {}
        # Counterbalance call order. Never let a generated reply enter another request.
        for iteration, order in enumerate((cells, cells[::-1]), 1):
            for brain, history in order:
                messages, state = inputs[history]()
                if projections.setdefault(history, messages) != messages:
                    raise ValueError("history projection changed across calls")
                client = client_factory()
                if any(client is prior for prior in clients):
                    raise ValueError("return a fresh client for every request")
                clients.append(client)
                rows.append(
                    {
                        "brain": brain,
                        "history": history,
                        "iteration": iteration,
                        "state": state,
                        "slot": secrets.token_hex(8),
                        **_probe(brains[brain], messages, seed, client),
                    }
                )
    for first, second in zip(rows[: len(cells)], reversed(rows[len(cells) :]), strict=True):
        if first["reply"] != second["reply"]:
            replay = "different_output"
        else:
            replay = "identical_text" if first["reply"].strip() else "no_text"
        first["replay"] = second["replay"] = replay

    slots = [{"id": row["slot"], "reply": row["reply"], "notes": ""} for row in rows]
    secrets.SystemRandom().shuffle(slots)
    return {
        "source": source,
        "snapshots": snapshots,
        "rows": rows,
        "blind": {"source": source, "message": message, "slots": slots},
    }


def compare(
    *,
    reference: CandidateBrainEndpoint,
    replacement: CandidateBrainEndpoint,
    case: Case | Frames,
    client_factory: Factory,
    seed: int = 37,
) -> dict:
    """Run a TEST_ONLY matrix with caller-supplied offline stand-ins.

    Each client receives prompt, endpoint, messages and seed as keyword arguments.
    Return the exact text, including quiet, or raise on transport failure.
    """
    for ep in (reference, replacement):
        if (
            not isinstance(ep, CandidateBrainEndpoint)
            or ep.runner_mode != "injected_endpoint"
            or not ep.base_url.startswith("mock://")
            or not ep.base_url[7:].strip()
            or not ep.model.strip()
            or ep.chat_kwargs
            or ep.model_path
        ):
            raise ValueError("explicit bare mock:// candidates required")
    if (
        reference.model.strip() == replacement.model.strip()
        or reference.base_url.strip() == replacement.base_url.strip()
    ):
        raise ValueError("distinct candidate identities required")
    return _cross(
        reference=reference,
        replacement=replacement,
        case=case,
        client_factory=client_factory,
        seed=seed,
        source="TEST_ONLY_injected_standin",
    )


def write_review(directory: Path, result: dict) -> None:
    """Keep the private mapping out of the unscored sheet. Never reuse a run."""
    directory.mkdir(mode=0o700)
    private = {k: v for k, v in result.items() if k != "blind"}
    for name, data in (("private", private), ("blind", result["blind"])):
        with (directory / f"{name}.json").open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    result = compare(
        reference=CandidateBrainEndpoint("A", "mock://A"),
        replacement=CandidateBrainEndpoint("B", "mock://B"),
        case=LOCKER,
        client_factory=lambda: lambda **kw: sha256_text(kw["prompt"]),
    )
    write_review(args.directory, result)


if __name__ == "__main__":
    main()
