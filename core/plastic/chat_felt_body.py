"""Read-only owner-turn projection of the daemon's already running organs.

ADR 0024: observation earns no attention, recall or wake credit. ADR 0029:
measurements are closed-vocabulary. Recalled prose is a separate introspection.
"""

from __future__ import annotations

from itertools import islice
import logging
import math
import time

from core.infra.presence import SENSORY_CHANNELS, reasoning_telemetry, workshop_identity

logger = logging.getLogger("maez.plastic.chat_felt_body")
MAX_CHARS = 1500
_PREVIEW_CHARS = 140
_ASSOCIATION_HEADER = "UNBIDDEN ASSOCIATIONS (past recall from current sensory state)"


def _trusted(meta):
    from core.memory.recall_provenance import external_untrusted
    from memory.memory_manager import TrustTier, default_tier_for

    # Older external rows can predate the trust annotation. Require positive
    # lineage here, and never turn a separately classified span into plain text.
    if not isinstance(meta, dict) or external_untrusted(meta):
        return False
    if meta.get("egress_origin_class") not in (None, "memory"):
        return False
    try:
        source, tier = meta.get("provenance_source"), meta.get("trust_tier")
        if source and default_tier_for(source) == TrustTier.UNTRUSTED:
            return False
        return TrustTier(tier) != TrustTier.UNTRUSTED if tier else bool(source)
    except ValueError:
        return False


def unbidden_associations(
    organ,
    query,
    recalled,
    *,
    max_chars=500,
    cached_body=False,
    delivered_ids=None,
    allow_text_hash: bool | None = None,
):
    """One provenance filter and learned associative read for both reply and wake.

    Decoupled by default (Step 1): body-trained ``PlasticHippocampus`` no longer
    scores ASCII-hashed text prose unless ``MAEZ_HIPPOCAMPUS_TEXT_RECALL=1`` or
    ``allow_text_hash=True`` is explicitly requested.
    """
    from core.memory.recall_provenance import external_untrusted
    from core.plastic.recall_ranker import (
        _parse_timestamp,
        hippocampus_text_recall_enabled,
        text_to_sketch_12,
    )
    from core.llm_client import sanitize_prompt_text

    enabled = hippocampus_text_recall_enabled() if allow_text_hash is None else bool(allow_text_hash)
    if not enabled or query is None or organ is None:
        return ""
    packed = []
    by_id = {}
    now = time.time()
    for tier in ("raw", "daily"):
        rows = recalled.get(tier) or ()
        # Limit foreground sketch work even when a retriever returns unusually large rows.
        for row in islice(rows, 16) if cached_body else rows:
            meta = row.get("metadata") or {}
            if (
                not row.get("id")
                or not row.get("content")
                or external_untrusted(row)
                or not _trusted(meta)
            ):
                continue
            key = str(row["id"])
            if delivered_ids is not None and key not in delivered_ids:
                continue
            text = str(row["content"])
            if cached_body:
                text = text[:2048]
            text = sanitize_prompt_text(text).strip()
            if not text:
                continue
            by_id[key] = text
            packed.append((key, text_to_sketch_12(text), _parse_timestamp(meta, now)))
    if not packed:
        return ""
    ranked = organ.rank_memory_candidates_nonblocking(query, packed, cached_body=cached_body)
    lines = [_ASSOCIATION_HEADER]
    used = len(lines[0])
    for key, weight in ranked or ():
        if key not in by_id or not math.isfinite(weight):
            continue
        preview = " ".join(by_id[key].split())[:_PREVIEW_CHARS]
        line = f"  - ({weight:.2f}) {preview}"
        if used + 1 + len(line) > max_chars:
            break
        lines.append(line)
        used += 1 + len(line)
    return "\n".join(lines) if len(lines) > 1 else ""


def _num(value):
    return f"{value:.5g}" if type(value) in (float, int) and math.isfinite(value) else "unknown"


def _count(value):
    return str(value) if type(value) is int and 0 <= value < 2**64 else "unknown"


def live_reasoning_telemetry() -> dict[str, int | float | bool]:
    """Sample existing controllers independently for chat and daemon presence."""
    stream = posture = None
    try:
        from core.cognition.continuous_stream import get_live_continuous_stream

        controller = get_live_continuous_stream()
        if controller is not None:
            stream = controller.snapshot()
    except Exception:
        logger.debug("Stream snapshot unavailable")
    try:
        from core.plastic.reasoning_posture import get_live_reasoning_posture

        controller = get_live_reasoning_posture()
        if controller is not None:
            posture = controller.snapshot()
    except Exception:
        logger.debug("Reasoning posture unavailable")
    return reasoning_telemetry(stream=stream, posture=posture)


def _sensory(snap, events):
    from core.plastic.sensory_world import CausalOrigin

    ring = snap["ring"]
    lines = [
        f"FELT SENSORY STREAM steps={_count(snap['total_steps'])} "
        f"elapsed_since_last_s={_num(snap['elapsed_since_last_s'])} "
        f"surprise_pct={_num(snap['last_surprise_pct'])} "
        f"absence_pct={_num(snap['absence_surprise_pct'])} "
        f"ring_bytes={_count(ring['current_bytes'])}/{_count(ring['max_bytes'])} "
        f"dropped_unattended={_count(ring['dropped_unattended'])}"
    ]
    now = time.monotonic()
    for event in reversed(events):
        if event.channel not in SENSORY_CHANNELS or not isinstance(
            event.causal_origin, CausalOrigin
        ):
            continue
        features = ",".join(
            _num(v) if valid else "-"
            for v, valid in zip(event.normalized_features(), event.normalized_mask(), strict=True)
        )
        lines.append(
            f"  -{_num(max(0, now - event.mono_ts))}s {event.channel}/{event.causal_origin.value} ({features})"
        )
    return "\n".join(lines)


def _regulation(regulator, organ):
    if regulator is None:
        return ""
    data = dict(regulator.snapshot())
    mode = data.get("mode")
    if mode not in ("policy", "fallback", "neutral", "control"):
        return ""
    if organ is not None:
        data.update(organ.presence_vitals())
    targets = (
        "target_cycle_s",
        "workshop_cpu_quota_pct",
        "workshop_capacity_pct",
        "bus_poll_s",
        "plastic_torch_threads",
        "thread_cap",
        "background_duty",
    )
    vitals = ("gpu_temp_c", "gpu_headroom_c", "strain", "consolidation_pressure")
    return "\n".join(
        (
            f"BODY REGULATION mode={mode}",
            "targets " + " ".join(f"{k}={_num(data.get(k))}" for k in targets),
            "vitals " + " ".join(f"{k}={_num(data.get(k))}" for k in vitals),
        )
    )


def _garden(jobs, budget):
    rows = []
    for job in jobs or ():
        if identity := workshop_identity(job):
            key, status = identity
            rows.append(
                f"{key} {status} elapsed_s={_num(job.get('elapsed_s'))} bytes={_count(job.get('bytes'))}"
            )
    if not rows:
        return ""
    lines = [f"LIVING WORKSHOP jobs={len(rows)}"]
    used = len(lines[0])
    # Supervisor returns all active jobs first, then newest exits.
    for row in rows:
        if used + 1 + len(row) > budget:
            break
        lines.append(row)
        used += 1 + len(row)
    return "\n".join(lines)


def chat_felt_body(daemon, recalled, *, delivered_ids=None, looks=None) -> tuple[str, str]:
    """Return (measurements, associations). No singleton construction or disk reads.

    ``looks`` collects the continuous-body line prepared here. The caller marks it
    delivered once a reply really used it; this projection never does.
    """
    from core.plastic.bridge import live_plastic_active

    if not live_plastic_active():
        return "", ""
    from core.plastic.event_bus import peek_live_event_bus
    from core.self_dev.living_workshop import SUPERVISOR

    organ = getattr(daemon, "_regulation_organ", None)
    query = None
    parts = []
    try:
        bus = peek_live_event_bus()
        if bus is not None:
            snap, events, projection = bus.chat_snapshot()
            if snap:
                parts.append(_sensory(snap, events))
                query = projection
    except Exception:
        logger.debug("Chat sensory snapshot unavailable")
    try:
        if regulation := _regulation(getattr(daemon, "_body_regulator", None), organ):
            parts.append(regulation)
    except Exception:
        logger.debug("Chat regulation unavailable")
    if telemetry := live_reasoning_telemetry():
        parts.append("COGNITION " + " ".join(f"{k}={str(v).lower()}" for k, v in telemetry.items()))
    # Reserve space for one whole preview before filling with recent exits
    # only when hippocampus text-hash associations are explicitly enabled.
    from core.plastic.recall_ranker import hippocampus_text_recall_enabled

    reserve = (
        len(_ASSOCIATION_HEADER) + _PREVIEW_CHARS + 16
        if query is not None and hippocampus_text_recall_enabled()
        else 0
    )
    try:
        # The continuous body's one line: whole, or not at all, inside the same budget.
        from core.plastic.body_inquiry import prepare_look

        room = MAX_CHARS - len("\n".join(parts)) - reserve - 1
        if look := prepare_look(max_chars=room):
            parts.append(look.line)
            if looks is not None:
                looks.append(look)
    except Exception:
        logger.debug("Chat continuous body unavailable")
    try:
        room = MAX_CHARS - len("\n".join(parts)) - reserve - 1
        if garden := _garden(SUPERVISOR.presence_jobs(), room):
            parts.append(garden)
    except Exception:
        logger.debug("Chat workshop unavailable")
    facts = "\n".join(parts)
    if len(facts) > MAX_CHARS:
        return "", ""
    associations = ""
    try:
        associations = unbidden_associations(
            organ,
            query,
            recalled,
            cached_body=True,
            delivered_ids=delivered_ids,
            max_chars=min(500, MAX_CHARS - len(facts) - 2),
        )
    except Exception:
        logger.debug("Chat association unavailable")
    return facts, associations
