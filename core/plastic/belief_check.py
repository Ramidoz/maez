"""Host-only verification for remember_fact(action='check').

A single typed predicate, not a prose entailment judge. Offset is the first
zone minus the second at the stated UTC instant. Only the grammar below can
bind an existing memory. No scripts, model-supplied IDs or verdicts.
"""

from datetime import datetime
from functools import partial
import logging
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.plastic.belief_ledger import digest
from core.plastic.recall_ranker import get_live_recall_ranker, is_untrusted_meta

logger = logging.getLogger(__name__)
_ZONE = r"(?:UTC|[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+){1,3})"
_OFFSET = re.compile(
    rf"offset_minutes ({_ZONE}) ({_ZONE}) "
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z) (0|-?[1-9][0-9]{0,3})"
)


def _parse(text):
    if type(text) is not str or len(text) > 256:
        return None
    match = _OFFSET.fullmatch(text)
    if not match:
        return None
    first, second, instant, minutes = match.groups()
    try:
        utc = datetime.fromisoformat(instant)
    except ValueError:
        return None
    return text.rsplit(" ", 1)[0], first, second, utc, int(minutes)


def enqueue_check(engine, fact, owner_input):
    spec = _parse(fact)
    if spec is None:
        raise ValueError("Expected offset_minutes ZONE_A ZONE_B YYYY-MM-DDTHH:MM:SSZ INTEGER")
    worker = getattr(engine, "_belief_worker", None)
    ranker = get_live_recall_ranker()
    if worker is None or ranker is None or ranker.belief_ledger is None:
        raise ValueError("Belief checks are inactive.")
    # Only the exact structured host input can be attributed to its speaker.
    # Never pass arbitrary chat text or model-proposed authorship to the worker.
    owner = _parse(owner_input)
    if not worker.submit(partial(_verify, engine.memory, ranker, spec, owner)):
        raise ValueError("Belief checker busy.")
    return "Check queued. Use remember_fact(action=list) to inspect completed measurements."


def _verify(memory, ranker, spec, owner):
    topic, first, second, utc, predicted = spec
    try:
        zones = ZoneInfo(first), ZoneInfo(second)
    except (ZoneInfoNotFoundError, ValueError):
        logger.info("Unknown zone, no belief update")
        return
    ledger = ranker.belief_ledger
    commit = partial(
        ledger.record_claim, topic, domain="verifiable_world", predicate="offset_minutes"
    )
    predictions, candidates, observations = {}, [], {}
    # Retrieve only exact structured predictions. A category or a reference
    # supplied by Qwen can never convert a self-note to personal testimony.
    for row in memory.get_all_core() or ():
        meta = row.get("metadata") or {}
        if (
            not row.get("id")
            or meta.get("superseded_by")
            or row.get("web_tainted")
            or is_untrusted_meta(meta)
        ):
            continue
        source = meta.get("source")
        lineage = meta.get("provenance_source")
        content = row.get("content")
        if not isinstance(content, str):
            continue
        if source == "maez_remember" and lineage == "tool_observation":
            observations[content] = row["id"]
            continue
        if source == "owner_chat_fact" and lineage == "user_utterance":
            kind = "owner"
        elif source == "maez_remember" and lineage in (None, "introspection"):
            kind = "maez_self"
        else:
            continue
        parsed = _parse(content.removeprefix("[owner_fact] ").removeprefix("[world] "))
        if parsed is None or parsed[0] != topic:
            continue
        cid = commit(content, source_kind=kind, source_memory_id=row["id"])
        predictions[cid] = parsed[-1]
        candidates.append(row)

    # Only a matching, literal inbound prediction establishes an externally
    # supplied question. The tool's fact and any stored notes cannot do so.
    inbound_topic = owner is not None and owner[0] == topic
    proposed = {}
    if inbound_topic:
        proposed["owner"] = owner[-1]
    if proposed.get("owner") != predicted:
        proposed["maez_self"] = predicted
    for kind, value in proposed.items():
        if not any(
            ledger.get_claim(i).source_kind == kind and n == value for i, n in predictions.items()
        ):
            text = f"{topic} {value}"
            cid = commit(text, source_kind=kind, source_ref="prediction:" + digest(text))
            predictions[cid] = value

    self_selected = {
        cid
        for cid in predictions
        if not inbound_topic and ledger.get_claim(cid).source_kind == "maez_self"
    }
    forecast = None
    if candidates:
        selected = ranker.rank_candidates(
            query=topic, candidates=candidates, use_hippocampus=False
        )[0]
        if ledger.get_memory_epistemic(selected["id"]).claim_id not in self_selected:
            forecast = ranker.forecast_recall(selected["id"])

    # Evaluate only AFTER the prediction and retrieval have been committed.
    try:
        left, right = (utc.astimezone(z).utcoffset() for z in zones)
    except (OverflowError, ValueError):
        return
    seconds = int((left - right).total_seconds())
    if seconds % 60:
        return  # Historical sub-minute offsets cannot be expressed by this predicate.
    actual = seconds // 60
    truth = f"{topic} {actual}"
    ref = "zoneinfo:" + digest(truth)
    for cid, value in predictions.items():
        ledger.record_verification(
            cid,
            verdict="confirmed" if value == actual else "refuted",
            verifier_kind="tool_execution",
            evidence_ref=ref,
            observed_truth=truth,
            self_selected=cid in self_selected,
        )
    if forecast:
        ranker.record_verified_recall_outcome(forecast)

    # Use the existing remembered-notes bucket, including in large core
    # stores. The text is rendered solely from the typed measurement. Its
    # separate ID and tool lineage never upgrade the original prediction.
    note = "[zoneinfo] " + truth
    mid = observations.get(note)
    if not mid:
        # Single-flight worker, reserved category. Do not hold the foreground
        # self-note lock across embedding or storage.
        mid = memory.store_core(
            note,
            source="maez_remember",
            provenance_source="tool_observation",
            trust_tier="observed",
        )
    observed = commit(note, source_kind="zoneinfo", source_memory_id=mid)
    ledger.record_verification(
        observed,
        verdict="confirmed",
        verifier_kind="tool_execution",
        evidence_ref=ref,
        observed_truth=truth,
    )
