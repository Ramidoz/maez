# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""
wondering_cycle.py — one exploratory probe per daemon cycle.

Called from daemon/maez_daemon.py after _reason() + store. Picks one open
wondering, asks the LLM for a single shell command that would advance it,
gates the command through safety + read-only checks, runs it (or queues a
pending card), synthesizes an evidence-tied learning, records the probe.

Hard contract:
  - At most ONE probe per daemon cycle. No inner loop.
  - Primary-first ordering: if the passed `deadline` doesn't leave room,
    skip this cycle and return. The primary daemon loop never degrades.
  - Never fabricate a learning. If evidence-tied synthesis fails, store
    the LEARNING_SYNTH_BLOCKED sentinel verbatim.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Optional

from core import llm_client as _llm_client
from core import tool_loop
from core import wonderings as _wonderings
from core.ambient_format import ambient_prompt_block
from core.routing.cancellable_brain_call import BrainPreempted

logger = logging.getLogger("maez.wondering_cycle")
# One-line outcome emits land on the cognition logger so all per-cycle
# probe records live in a single file (cognition.log).
try:
    from core.cognition.cognition_log import ensure_cognition_log_handler

    ensure_cognition_log_handler()
except Exception:
    pass
_cog_logger = logging.getLogger("maez.cognition")


def run_probe_with_identity(cmd: str, *, timeout: int) -> tuple[str, str, Optional[int], str]:
    """Identity Spine V0 closure: a wondering probe is an attempted action.

    It runs through `tool_loop.run_shell`, not the ActionEngine, so until
    now it had no execution root and no receipt. The root is minted here —
    the boundary that owns the attempt — with no turn required, and the
    subprocess's own return (rc/stdout/stderr) is the WC1 receipt.
    """
    from core.actions.execution_identity import (
        build_execution_receipt, new_root_id, record_execution_receipt,
    )
    import time as _t

    root = new_root_id()
    started = _t.time()
    stdout, stderr, rc = tool_loop.run_shell(cmd, timeout=timeout)
    # Match the store's exit-code contract before building the receipt.
    # In particular, False compares equal to a successful exit of zero.
    if type(rc) is not int and _wonderings.outcome_integrity_enabled():
        rc = None
    # rc is None when the process returned no exit code (timeout, runner
    # error): it did not complete, and the reason is tool_loop's stderr marker.
    if rc is None:
        failure_reason = f"no_exit_code: {(stderr or '').strip()[:200]}"
    else:
        failure_reason = "" if rc == 0 else f"exit={rc}"
    try:
        record_execution_receipt(build_execution_receipt(
            execution_root_id=root, action="wondering_probe", params={"cmd": cmd},
            tier=1, authority_decision="permitted", execution_started=True,
            execution_completed=rc is not None,
            result_status="success" if rc == 0 else "runtime_error",
            failure_phase="" if rc == 0 else "runtime",
            failure_reason=failure_reason,
            returncode=rc, stdout=stdout, stderr=stderr,
            started_at=started, ended_at=_t.time(),
        ))
    except Exception:
        logger.debug("wondering probe receipt not written", exc_info=True)
    return stdout, stderr, rc, root


def record_probe_refusal(cmd: str, *, reason: str) -> str:
    """A safety-refused probe: attempt identity, no consequence."""
    from core.actions.execution_identity import (
        build_execution_receipt, new_root_id, record_execution_receipt,
    )

    root = new_root_id()
    try:
        record_execution_receipt(build_execution_receipt(
            execution_root_id=root, action="wondering_probe", params={"cmd": cmd},
            tier=1, authority_decision="refused", execution_started=False,
            execution_completed=False, result_status="authority_refused",
            failure_phase="authority", failure_reason=reason,
        ))
    except Exception:
        logger.debug("wondering probe refusal receipt not written", exc_info=True)
    return root


def _emit_outcome(
    *,
    wondering: Optional[dict],
    action: str,
    evidence_tied: bool = False,
    synth_state: str = "na",
    rc: Optional[int] = None,
    cmd: str = "",
) -> None:
    """One INFO line per advance_one() return path. Greppable shape:
    `wondering | wid=... action=... evidence_tied=0/1 synth_state=... rc=... cmd=...`
    When no probe ran (lock-busy / budget-skip) include `q=<question>`
    so starvation of a specific wondering is obvious at a glance.
    """
    wid = wondering.get("id") if wondering else None
    # Shape matches existing cognition.log lines (`| cycle | ...`,
    # `| policy | ...`) so a grep on `| wondering |` picks up only
    # our rows cleanly.
    # The cognition.log formatter already writes `<ts> | <msg>`, so we
    # start with `wondering |` — resulting line is `<ts> | wondering | ...`
    parts = [
        "wondering |",
        f"wid={wid}",
        f"action={action}",
        f"evidence_tied={1 if evidence_tied else 0}",
        f"synth_state={synth_state}",
        f"rc={rc if rc is not None else 'null'}",
    ]
    if cmd:
        parts.append(f"cmd={cmd[:60].replace(chr(10), ' ')}")
    if action in ("skipped_lock_busy", "skipped_budget") and wondering:
        q = (wondering.get("question") or "").strip().replace("\n", " ")
        parts.append(f"q={q[:50]}")
    _cog_logger.info(" ".join(parts))

# Internal budget. The outer `deadline` param can shrink this further; we
# never extend past it.
_INTERNAL_CAP_SEC = 25.0
_PROBE_LLM_TOKENS = 500
_SYNTH_LLM_TOKENS = 120
_MIN_REMAINING_FOR_ADVANCE = 10.0  # skip if less than this available


# Probe rows whose stored returncode is a legacy synthetic 0 (the probe never ran).
# Bound by probe id in an append-only provenance annotation; the rows themselves
# are never rewritten (R2, 2026-10-01).
LEGACY_SYNTHETIC_RC_ANNOTATION = (
    Path(__file__).resolve().parent.parent
    / "docs" / "provenance" / "wondering_legacy_synthetic_rc_2026-10-01.json"
)


def _legacy_synthetic_rc_probe_ids() -> frozenset[int]:
    try:
        rec = json.loads(LEGACY_SYNTHETIC_RC_ANNOTATION.read_text())
        if rec.get("standing") != "LEGACY_SYNTHETIC_EXIT_CODE_NOT_OS_RETURN":
            raise ValueError("unexpected standing")
        return frozenset(int(r["probe_id"]) for r in rec["rows"])
    except Exception as e:
        logger.warning("legacy synthetic-rc annotation unreadable (%s); "
                       "annotated rows may render with their stored rc", e)
        return frozenset()


def _probe_prompt(wondering: dict, prior_probes: list[dict]) -> str:
    """Build the single-probe prompt. Short on purpose."""
    lines: list[str] = []
    ambient = ambient_prompt_block()
    if ambient:
        lines.append(ambient)
        lines.append("")
    lines.append("You are advancing ONE open wondering with ONE shell probe.")
    lines.append("")
    lines.append(f"Wondering #{wondering['id']}: {wondering['question']}")
    lines.append(f"Status: {wondering['status']}  advances: "
                 f"{wondering['advance_count']}")
    if prior_probes:
        lines.append("")
        lines.append("Prior probes (most recent last):")
        legacy_rc = _legacy_synthetic_rc_probe_ids()
        for p in reversed(prior_probes):
            cmd = (p.get("cmd") or "").strip().splitlines()[0][:120]
            learn = (p.get("learning") or "").strip()[:160]
            rc = p.get("returncode")
            if p.get("id") in legacy_rc:
                # Stored rc=0 was invented for a probe that never ran.
                rc_txt = "no trusted OS exit code"
            else:
                rc_txt = f"rc={rc}" if rc is not None else "no exit code"
            lines.append(f"  - `{cmd}` ({rc_txt}) → {learn}")
    lines.append("")
    lines.append("Reply with EXACTLY ONE of:")
    lines.append("  1. A single ```bash fenced command (one line, no "
                 "explanation before or after) that would meaningfully "
                 "advance the question.")
    lines.append("  2. `RESOLVED: <one-sentence conclusion>` if the "
                 "question is now answered by the probes above.")
    lines.append("  3. `ABANDON: <one-sentence reason>` if the question "
                 "turned out to be unanswerable from this vantage.")
    lines.append("")
    lines.append("Prefer read-only probes (ps, ls, grep, cat, systemctl "
                 "is-active, journalctl, free, du, df, find). Writes and "
                 "sudo will be routed to the owner for approval — that is "
                 "fine when truly needed but costs a cycle.")
    return "\n".join(lines)


def _synthesis_prompt(wondering: dict, cmd: str, stdout: str, stderr: str,
                       rc: Optional[int]) -> str:
    lines: list[str] = []
    lines.append(f"Wondering: {wondering['question']}")
    lines.append(f"Probe: {cmd}")
    if rc is None:
        lines.append("exit code: no exit code (the process did not return one; see stderr)")
    else:
        lines.append(f"exit code: {rc}")
    if stdout.strip():
        lines.append("stdout:")
        lines.append(stdout.strip()[:1500])
    if stderr.strip():
        lines.append("stderr:")
        lines.append(stderr.strip()[:600])
    lines.append("")
    lines.append("In ONE sentence: what did this probe actually show about "
                 "the wondering? Quote or paraphrase concrete tokens from "
                 "the output. Do NOT say 'I've noted' or 'I've recorded' "
                 "or 'manifest'. Do NOT invent fields that aren't in the "
                 "output. If the output is empty, reply exactly: "
                 "probe returned no output")
    return "\n".join(lines)


def _call_llm(system_prompt: str, user_prompt: str,
               num_predict: int, model: str, *, deadline: float | None = None) -> str | None:
    """None means no model decision was available. Preemption propagates."""
    try:
        from core.routing.brain_gateway import with_purpose as _brain_purpose

        with _brain_purpose("daemon_cycle_generation", producer="wondering_cycle.generation"):
            remaining = deadline - time.time() if deadline is not None else None
            if remaining is not None and remaining <= 0:
                return None
            resp = _llm_client.chat(
                timeout_s=remaining,
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                think=False,
                options={"temperature": 0.6, "num_predict": num_predict},
            )
        return (resp.message.content or "").strip()
    except BrainPreempted:
        raise
    except Exception as e:
        logger.warning("wondering LLM call failed: %s", e)
        return None


def _parse_decision(text: str) -> tuple[str, Optional[str]]:
    """Returns (kind, payload). kind ∈ {resolve, abandon, probe, none}."""
    t = text.strip()
    if not t:
        return "none", None
    # Check RESOLVED / ABANDON first — case-insensitive at line starts
    for line in t.splitlines():
        s = line.strip()
        up = s.upper()
        if up.startswith("RESOLVED:"):
            return "resolve", s.split(":", 1)[1].strip()
        if up.startswith("ABANDON:") or up.startswith("ABANDONED:"):
            return "abandon", s.split(":", 1)[1].strip()
    cmds = tool_loop.extract_shell_commands(t)
    if cmds:
        # One probe only — first line of the first block
        first = cmds[0].strip().splitlines()[0].strip()
        if first:
            return "probe", first
    return "none", None


def _queue_card(cmd: str, wondering_id: int, daemon, *, execution_root_id: str) -> Optional[int]:
    """Queue a pending_card with a wondering_id link. Returns card id.

    The card carries the probe's lineage root (R5), so approval executes
    under the same root the probe row records; nothing downstream mints one.
    """
    try:
        pipe = (daemon.telegram._get_pipeline()
                if hasattr(daemon, "telegram")
                and hasattr(daemon.telegram, "_get_pipeline")
                else None)
        store = pipe.card_store if pipe else None
        if store is None:
            from core.pending_cards import PendingCardStore
            store = PendingCardStore()
        card = store.create_card(
            action="run_shell",
            params={"cmd": cmd, "wondering_id": wondering_id},
            reason=f"wondering #{wondering_id} probe needs approval",
            plain_english=f"Run `{cmd}` to advance a wondering.",
            execution_root_id=execution_root_id,
        )
        return getattr(card, "request_id", None) or getattr(card, "id", None)
    except Exception as e:
        logger.warning("could not queue pending card: %s", e)
        return None


def advance_one(daemon, deadline: Optional[float] = None, *, eligible=None, ready=None) -> Optional[dict]:
    """Advance one wondering by one probe. Returns a small result dict
    (for logging / UI) or None if nothing was done.

    `daemon` is the MaezDaemon instance — we need it for system_prompt,
    telegram/pending-card access, LLM backend lock, and the model name.
    `deadline` is an absolute time.time() bound from the caller; we stop
    if we don't have at least _MIN_REMAINING_FOR_ADVANCE seconds.
    The daemon provides an eligibility filter for automatic selection and
    a readiness check for foreground or body changes between steps.

    Invariants enforced here:
      1. Additive cadence: if the daemon's ollama lock is held (primary
         cycle / voice / retry path), we yield the cycle entirely.
         Curiosity never waits on the brain's main lane.
      2. Evidence-tied learning: synthesis-timeout (no time left) and
         synthesis-invalidated (LLM fabricated) write distinct sentinels
         so the second is independently watchable.
      3. One log line per return path on the cognition.log seam.
    """
    start = time.time()
    internal_deadline = start + _INTERNAL_CAP_SEC
    effective_deadline = min(internal_deadline,
                             deadline) if deadline else internal_deadline

    if effective_deadline - start < _MIN_REMAINING_FOR_ADVANCE:
        # No wondering picked yet — no wid to attach. Still emit so
        # starvation-by-budget shows up in the cognition log.
        _emit_outcome(wondering=None, action="skipped_budget")
        return None

    store = _wonderings.get_store()
    wondering = store.pick_next(eligible=eligible)
    if not wondering:
        return None

    # BrainGateway now owns the LLM lane. Wondering enters as background work
    # and yields to owner foreground by preemption instead of by a stale lock
    # check before the request starts.
    return _advance_one_locked(
        daemon, store, wondering, effective_deadline, ready=ready,
    )


def _observe_investigation(daemon, store, wondering, action):
    """Observe the terminal transition without changing its disposition."""
    if wondering.get("source") != "explicit_owner_flag":
        return
    desk = getattr(daemon, "_curiosity", None)
    if desk is None or desk.store is not store:
        return
    try:
        from core.evolution import drive_driven_curiosity as drive

        drive.write_curiosity_resolution_seam_call(
            curiosity_object=drive.project_curiosity_object(store, wondering["id"]),
            temperament=daemon.temperament, subjective_duration=desk.duration, desk=desk,
            ledger=getattr(daemon, "_outreach_ledger", None),
            resolution_marker_type=action, resolution_marker_utc=time.time(),
            diagnostic_sink=drive.DriveCuriosityDiagnosticSink(),
        )
    except Exception:
        logger.warning("Could not observe investigation #%s", wondering["id"], exc_info=True)


def _advance_one_locked(daemon, store, wondering, effective_deadline, *, ready=None):
    """Body of advance_one, run with the ollama lock held. Split out so
    the lock try/finally stays narrow and the normal code path reads
    linearly."""
    wid = wondering["id"]
    prior = store.recent_probes(wid, limit=5)
    system_prompt = getattr(daemon, "system_prompt", "") or ""
    # Model alias flows from core.model_config (/etc/maez/model.env); no
    # hardcoded names. daemon.maez_daemon.MODEL is itself an import of
    # PRIMARY_MODEL from that module — kept as a stable attribute for
    # legacy callers but resolves to the same value.
    from core.model_config import PRIMARY_MODEL as _default_model
    model = getattr(__import__("daemon.maez_daemon", fromlist=["MODEL"]),
                    "MODEL", _default_model)

    def defer_proposal(action):
        # Model unavailability is not an authored decision to stop.
        store.record_probe(
            wid, cmd=f"(proposal {action})", stdout="", stderr="", rc=None,
            learning=_wonderings.LEARNING_MODEL_UNAVAILABLE, evidence_tied=False, deferred=True,
        )
        _emit_outcome(wondering=wondering, action=action)

    # 1) Ask for a probe (or resolve/abandon)
    probe_prompt = _probe_prompt(wondering, prior)
    if ready is not None and not ready():
        return None
    try:
        reply = _call_llm(system_prompt, probe_prompt,
                          _PROBE_LLM_TOKENS, model, deadline=effective_deadline)
        if reply is None:
            defer_proposal("model_unavailable")
            return None
        # A spent proposal still observes the retry floor if the owner
        # arrives or the body must rest before execution.
        if time.time() >= effective_deadline:
            defer_proposal("skipped_budget")
            return None
        if ready is not None and not ready():
            defer_proposal("preempted")
            return None
    except BrainPreempted:
        defer_proposal("preempted")
        raise
    kind, payload = _parse_decision(reply)

    if kind == "resolve":
        conclusion = payload or "(no conclusion text)"
        if wondering.get("source") == "explicit_owner_flag" and _wonderings.outcome_integrity_enabled():
            from core.evolution.drive_driven_curiosity import resolve_curiosity_object

            resolve_curiosity_object(
                store, wondering_id=wid, conclusion=conclusion,
                resolution_marker_type="explicit_self_resolved", resolution_marker_utc=time.time(),
            )
            _observe_investigation(daemon, store, wondering, "explicit_self_resolved")
        else:
            store.resolve(wid, conclusion)
        _emit_outcome(wondering=wondering, action="resolved")
        logger.info("wondering #%d resolved by daemon", wid)
        return {"wondering_id": wid, "action": "resolved",
                "text": payload}
    if kind == "abandon":
        store.abandon(wid, payload or "(no reason text)")
        _observe_investigation(daemon, store, wondering, "abandoned")
        _emit_outcome(wondering=wondering, action="abandoned")
        logger.info("wondering #%d abandoned by daemon", wid)
        return {"wondering_id": wid, "action": "abandoned",
                "text": payload}
    if kind == "none" or not payload:
        store.record_probe(
            wid, cmd="(no command proposed)", stdout="", stderr="",
            rc=None, learning="no probe proposed this cycle",
            evidence_tied=False, deferred=True,
        )
        _emit_outcome(wondering=wondering, action="no_probe")
        return {"wondering_id": wid, "action": "no_probe"}

    cmd = payload

    # 2) Safety gate — covenant + destructive dirs
    refused = tool_loop.safety_check(cmd)
    if refused:
        # A refused probe is still an attempt Maez made; it keeps its root
        # and gains no consequence (no returncode is invented for it).
        _refused_root = record_probe_refusal(cmd, reason=str(refused))
        store.record_probe(
            wid, cmd=cmd, stdout="", stderr=f"refused: {refused}",
            rc=None, learning=_wonderings.LEARNING_SYNTH_BLOCKED,
            evidence_tied=False, deferred=True,
            execution_root_id=_refused_root,
        )
        logger.info("wondering #%d probe refused by safety: %s",
                    wid, refused)
        if store.should_block(wid):
            store.mark_blocked(wid, pending_card_id=0)
        _emit_outcome(wondering=wondering, action="safety_refused",
                       synth_state="na", cmd=cmd)
        return {"wondering_id": wid, "action": "safety_refused",
                "cmd": cmd, "reason": refused}

    # 3) Read-only gate — auto-exec, else queue a card
    if not tool_loop.is_read_only(cmd):
        # The probe/card lineage begins here: mint its root once and carry it
        # on the card and the probe row; approval executes under it (R5).
        # Nothing has executed yet, so no receipt is written here.
        from core.actions.execution_identity import new_root_id
        _card_root = new_root_id()
        card_id = _queue_card(cmd, wid, daemon, execution_root_id=_card_root)
        probe_id = store.record_probe(
            wid, cmd=cmd, stdout="", stderr="",
            rc=None, learning=_wonderings.LEARNING_SYNTH_BLOCKED,
            evidence_tied=False, deferred=True,
            pending_card_id=card_id if isinstance(card_id, int) else None,
            execution_root_id=_card_root,
        )
        if store.should_block(wid):
            store.mark_blocked(
                wid,
                pending_card_id=card_id if isinstance(card_id, int) else 0,
            )
        logger.info("wondering #%d probe queued as card: %s",
                    wid, cmd[:120])
        _emit_outcome(wondering=wondering, action="card_queued",
                       synth_state="na", cmd=cmd)
        return {"wondering_id": wid, "action": "card_queued",
                "cmd": cmd, "probe_id": probe_id}

    # 4) Auto-exec read-only probe
    remaining = effective_deadline - time.time()
    if remaining < 5.0:
        defer_proposal("skipped_budget")
        return None
    exec_timeout = max(3, min(int(remaining - 2), tool_loop.TOOL_TIMEOUT_SEC))
    stdout, stderr, rc, _probe_root = run_probe_with_identity(cmd, timeout=exec_timeout)
    guarded = _wonderings.outcome_integrity_enabled()
    incomplete = guarded and rc is None
    if not incomplete:
        logger.info("wondering #%d probe ran: `%s` (rc=%s, %d bytes stdout)",
                    wid, cmd[:100], rc, len(stdout))

    # 5) Synthesis — evidence-tied learning, split sentinels:
    #    - LEARNING_SYNTH_TIMEOUT: no synth call, out of budget (benign)
    #    - LEARNING_SYNTH_BLOCKED: synth ran, validate_learning rejected
    #      the response (the real drift signal — LLM tried to fabricate)
    remaining = effective_deadline - time.time()
    evidence_tied = False
    learning = _wonderings.LEARNING_SYNTH_TIMEOUT
    synth_state = "timeout"
    interrupted = None
    if incomplete:
        learning = _wonderings.LEARNING_NO_EXIT
        synth_state = "na"
    elif remaining >= 3.0:
        try:
            if ready is None or ready():
                synth_prompt = _synthesis_prompt(wondering, cmd, stdout, stderr, rc)
                synth_reply = _call_llm(system_prompt, synth_prompt,
                                         _SYNTH_LLM_TOKENS, model, deadline=effective_deadline)
                candidate = (synth_reply or "").strip().splitlines()
                candidate = candidate[0].strip() if candidate else ""
                if synth_reply is None:
                    learning = _wonderings.LEARNING_MODEL_UNAVAILABLE
                    synth_state = "unavailable"
                elif candidate and _wonderings.validate_learning(candidate, stdout, stderr, rc):
                    learning = candidate
                    evidence_tied = True
                    synth_state = "tied"
                else:
                    learning = _wonderings.LEARNING_SYNTH_BLOCKED
                    synth_state = "invalidated"
        except BrainPreempted as exc:
            # The shell already returned. Preserve that receipt before yielding.
            interrupted = exc

    # Keep the legacy recorder call shape when the guard is off.
    lineage = {"execution_root_id": _probe_root} if guarded else {}
    probe_id = store.record_probe(
        wid, cmd=cmd, stdout=stdout, stderr=stderr, rc=rc,
        learning=learning, evidence_tied=evidence_tied, deferred=False,
        **lineage,
    )

    if interrupted is not None:
        _emit_outcome(wondering=wondering, action="preempted", synth_state=synth_state, rc=rc)
        raise interrupted

    # 6) Mirror the learning into long-term memory when we actually tied
    # it to evidence. This lets recall_for_cycle surface earned probes
    # alongside other cycle thoughts.
    if evidence_tied:
        try:
            mem = getattr(daemon, "memory", None)
            if mem is not None:
                mem.store(
                    f"wondering #{wid}: {wondering['question']}\n"
                    f"probe: {cmd}\nlearning: {learning}",
                    cycle=getattr(daemon, "cycle_count", 0),
                    snapshot={},
                    metadata={
                        "type": "wondering_advance",
                        "wondering_id": wid,
                    },
                    provenance_source="introspection",
                    trust_tier="lived",
                )
        except Exception as e:
            logger.debug("memory mirror of wondering failed: %s", e)

    action = "incomplete" if incomplete else "advanced"
    # The outer loop logs the returned dict too. Keep interrupted command
    # details in the probe, out of the free-text telemetry fields.
    reported_cmd = "" if incomplete else cmd
    _emit_outcome(wondering=wondering, action=action,
                   evidence_tied=evidence_tied, synth_state=synth_state,
                   rc=rc, cmd=reported_cmd)
    return {
        "wondering_id": wid, "action": action,
        "cmd": reported_cmd, "rc": rc, "evidence_tied": evidence_tied,
        "probe_id": probe_id, "learning": learning,
        "new_evidence": evidence_tied and store.probe_added_evidence(wid, probe_id),
    }
