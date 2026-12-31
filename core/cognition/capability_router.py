# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Routing a nomination into the execution path that already governs actions.

    Maez nomination -> parser -> existing authority path -> execution
                    -> result -> cognition

This module is the arrow, not any of the boxes. It decides nothing about
permission: it hands the named action to the engine's ordinary public entry
point and reports what came back. Every safety gate that governs an action
requested in conversation governs this one, unchanged and unaware that the
caller was autonomous. That is deliberate — a second path would be a second
place for the rules to drift.

WHY THE RECEIPT IS THE DELIVERABLE. The claim being tested is not "Maez can
browse". It is "the choice was genuinely Maez's, and the provenance held". Both
halves are only inspectable if the receipt names the inference pass whose output
carried the nomination, a digest of the request, and the bytes returned. A
receipt reconstructed afterwards would prove neither.

WHAT RETRIEVAL DOES NOT CONFER. Fetching text does not make it true, does not
make it Maez's, and does not make it evidence. The result travels as
`external_web` / `untrusted` into cognition and into anything durable that
descends from it. A page is a stranger's claim that Maez went and looked at.

    No external content becomes memory, truth, or a causal root merely because
    it was retrieved.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field, replace

PROVENANCE_EXTERNAL_WEB = "external_web"
TRUST_UNTRUSTED = "untrusted"

# The single argument each declared read capability carries, and the engine
# entry point it belongs to. Kept tiny on purpose: the router knows how to pass
# a nomination along, not what any capability means.
_PRIMARY_PARAM = {"web_search": "query", "fetch_url": "url"}


class RoutingRefused(ValueError):
    """The nomination did not reach execution, and the receipt says why."""


from core.actions.execution_identity import new_root_id as _new_root_id


def _sha(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ExecutionReceipt:
    nominating_pass_id: str
    capability: str
    params: dict
    query_text: str
    query_sha256: str
    result_text: str
    result_sha256: str
    fetched_at: str
    authority_decision: str
    executed: bool
    provenance_source: str
    trust_tier: str
    ancestry: dict = field(default_factory=dict)
    failure_reason: str = ""
    # Identity Spine V0 closure. Executed nominations carry the root the
    # engine minted (the engine call is the boundary that owns the attempt);
    # refused ones mint their own, because the naming still happened.
    execution_root_id: str = ""
    # Handler completion and returning an observation are separate facts.
    web_observed: bool = False
    public_status: tuple | None = None

    def to_dict(self) -> dict:
        row = asdict(self)
        if self.public_status is not None:
            row["public_status"] = list(self.public_status)
        return row


def web_observed(action, result) -> bool:
    """Only this handler's typed return can establish that it obtained data."""
    if action in ("fetch_url", "consult_frontier"):
        return observation_ok(action, getattr(result, "output", ""), web_observed=getattr(result, "web_grounded", False),
                              public_status=getattr(result, "public_status", None))
    search = getattr(result, "search_receipt", None)
    return (action == "web_search" and isinstance(search, dict)
            and search.get("status") == "ok" and search.get("result_count", 0) > 0
            and search.get("outcome") in (None, "results", "partial_results"))


def observation_ok(action, output, *, web_observed=False, public_status=None) -> bool:
    """Require evidence from this call. Unknown contracts confer no wake credit."""
    if action == "consult_frontier":
        return (web_observed is True and isinstance(public_status, tuple)
                and public_status[:1] == ("results",) and isinstance(output, str) and bool(output.strip()))
    if action in _PRIMARY_PARAM:
        if public_status is not None:
            valid = (("text_returned",),) if action == "fetch_url" else (("results",), ("partial_results",))
            if not isinstance(public_status, tuple) or public_status[:1] not in valid:
                return False
        return web_observed is True
    if public_status is not None:
        return isinstance(public_status, tuple) and public_status[:1] == ("results",)
    # Scoped reads raise on failure. Empty files and empty searches are observations.
    if action in ("read_file", "search_files"):
        return True
    if action == "self_dev.propose_tests":
        return isinstance(output, str) and output.startswith("INSPECTED ") and "scope_only=true" in output
    try:
        status = json.loads(output)
    except (ValueError, TypeError):
        return False
    if not isinstance(status, dict):
        return False
    if action in ("workshop_read", "workshop_write", "workshop_list", "workshop_exec"):
        return status.get("ok") is True
    if action == "workshop_apprentice":
        return status.get("ok") is True and status.get("operation") in ("list", "train", "solve")
    if action in ("workshop_reactor", "worktree_lab"):
        operations = (("status", "mine_vault", "propose", "verify", "counterexamples")
                      if action == "workshop_reactor" else
                      ("status", "harvest", "witness", "verify_witness", "advantage"))
        return (status.get("ok") is True and status.get("live_influence") is False
                and status.get("live_applied") is False and status.get("operation") in operations)
    if action == "memory_lens":
        return (status.get("ok") is True and status.get("live_influence") is False
                and status.get("operation") in (
                    "status", "list", "evaluate_l1", "evaluate_l2", "audit", "demote", "census"))
    if action == "workshop_skill":
        return status.get("ok") is True and status.get("operation") in ("list", "verify", "invoke", "stress_test")
    if action == "workshop_process":
        return isinstance(status.get("processes"), list) or bool(status.get("process_id"))
    if action == "self_diagnostic":
        rows = status.get("components")
        observed = ("ok", "degraded", "failed")
        return (isinstance(rows, dict) and any(isinstance(row, list) and row and row[0] in observed
                                                for row in rows.values())) or (
            bool(status.get("component")) and status.get("status") in observed)
    if action == "body_inquire":
        return status.get("status") == "ok"
    if action == "body_probe":
        return "duration_ms" in status
    if action == "body_consolidate":
        return type(status.get("samples_replayed")) is int and status["samples_replayed"] > 0
    if action == "organ_forge":
        if status.get("operation") == "status":
            return isinstance(status.get("active_slots"), dict) and "stubborn_gap" in status
        return (status.get("operation") == "propose" and status.get("kept") is True
                and status.get("status") == "active" and "candidate_rmse" in status)
    if action == "organ_trial":
        # A measured negative verdict is informative. A failed sensor read isn't.
        return "candidate_rmse" in status
    if action == "runtime_observe":
        scopes = status.get("scopes")
        return isinstance(scopes, dict) and any(
            isinstance(row, dict) and row.get("active_state") and not row.get("status")
            for row in scopes.values()
        )
    if action == "capability_discover":
        entry = status.get("entry")
        return not status.get("not_delivered") and (
            "entries" in status or "parts" in status
            or (isinstance(entry, dict) and entry.get("route_reason") != "unknown_capability")
        )
    return False


def nomination_ok(receipt) -> bool:
    return (bool(receipt.executed) and not getattr(receipt, "failure_reason", "")
            and observation_ok(receipt.capability, receipt.result_text,
                               web_observed=getattr(receipt, "web_observed", False),
                               public_status=getattr(receipt, "public_status", None)))


def route_nomination(*, nomination, engine, manifest_capabilities, now=None):
    """Execute a nomination through the engine's existing public entry point.

    The manifest is re-checked here rather than trusted from the parser. The
    two checks look redundant and are not: the parser proves Maez named
    something offered, this proves the thing offered is still a limb at the
    moment of execution.
    """
    capability = str(getattr(nomination, "capability", "") or "")
    if capability not in frozenset(manifest_capabilities or ()):
        raise RoutingRefused(
            f"{capability!r} is not in the manifest at execution time"
        )
    # Closed metadata and additional annotated reads share exact native
    # dispatch. No public queue wrapper, scope/grant fabrication or alias edit.
    if capability not in ('web_search','fetch_url','technical_history'):
        from core.cognition import capability_discovery as discovery
        decision=discovery.route(engine,capability,mode='ambient')
        if not decision['selectable'] or decision['route']!='direct':
            raise RoutingRefused('actual ambient handler contract unavailable; no authority granted')
        params=dict(getattr(nomination,'params',None) or {})
        if capability=='capability_discover' and set(params)-{'operation','name','offset'}:
            raise RoutingRefused('closed discovery params; no authority or invocation fields')
        result=discovery.dispatch_selected(engine,capability,params,mode='ambient',
            reasoning='nominated by Maez in inference pass '+str(getattr(nomination,'producer_pass_id','')))
        completed=bool(getattr(result,'execution_completed',False)) and bool(getattr(result,'success',False))
        output=str(getattr(result,'output','') or '') if completed else ''
        metadata=capability=='capability_discover'
        family=discovery.registry(engine)[capability]['family']
        frontier = capability == "consult_frontier"
        source = 'external_provider' if family == 'public-provider' else 'native_action_result'
        trust = 'returned_observation_not_verified_truth'
        ancestry = {'result_of_pass_id': str(getattr(nomination, 'producer_pass_id', ''))}
        if capability in discovery.WORKSHOP_PROCEDURES:
            source, trust = capability, TRUST_UNTRUSTED
        if frontier:
            source, trust = 'frontier_consult', TRUST_UNTRUSTED
            ancestry.update(getattr(result, 'frontier_receipt', {}))
        if discovery.private_inspection(capability, completed):
            params = {}  # Do not journal caller-supplied text, including rejected values.
        return ExecutionReceipt(nominating_pass_id=str(getattr(nomination,'producer_pass_id','')),
            capability=capability,params=params,query_text='',query_sha256=_sha(''),
            result_text=output,result_sha256=_sha(output) if completed else '',
            fetched_at=time.strftime('%Y-%m-%dT%H:%M:%S%z',time.localtime(now if now is not None else time.time())),
            authority_decision=str(getattr(result,'authority_decision','') or ''),executed=completed,
            public_status=getattr(result, "public_status", None),
            provenance_source='local_capability_contract' if metadata else source,
            trust_tier='construction_metadata_not_identity_or_authority' if metadata else trust,
            ancestry=ancestry, web_observed=frontier and completed and web_observed(capability, result),
            failure_reason=str(getattr(result,'failure_reason','') or getattr(result,'error','') or ''),
            execution_root_id=str(getattr(result,'execution_root_id','') or ''))

    entry=getattr(engine,capability,None)
    if not callable(entry):raise RoutingRefused('no public entry point on this engine')

    if capability == "technical_history":
        from core.cognition import permissioned_history as history
        if nomination.params != {"operation": history.OPERATION}:
            raise RoutingRefused("closed history operation required")
        result = entry(history.OPERATION, "permissioned technical lookup nomination")
        typed = getattr(result, "typed_history", None)
        if not result.success or not isinstance(typed, history.Result):
            active=history._ACTIVE.get()
            history._emit('READ_REFUSED',binding=active[0] if active else None,grant=history.current())
            return history.Routed(None)
        return history.Routed(typed)

    params = dict(getattr(nomination, "params", None) or {})
    primary_key = _PRIMARY_PARAM.get(capability, "")
    if capability == "web_search" and (
        not isinstance(params.get("query"), str) or not params["query"].strip()
    ):
        raise RoutingRefused("web_search requires a nonempty public query")
    primary = str(params.get(primary_key, "") or "")
    pass_id = str(getattr(nomination, "producer_pass_id", "") or "")

    # The engine wants a reason. Recording WHERE the nomination came from is a
    # fact; inventing WHY Maez wanted it would be the substrate narrating on
    # Maez's behalf, so the reason states provenance and stops.
    reasoning = f"nominated by Maez in inference pass {pass_id}"

    stamped = time.strftime("%Y-%m-%dT%H:%M:%S%z",
                            time.localtime(now if now is not None else time.time()))

    from core.search.query import ambient_web_refusal, web_receipt_params

    refusal = ambient_web_refusal(capability, params)
    if refusal:
        from core.self_dev.diagnostic_report import note_selection
        note_selection(engine, capability, refused=True)
        status = (("authority_refused", refusal, None) if capability == "fetch_url"
                  else ("refused", None, None))
        return ExecutionReceipt(
            nominating_pass_id=pass_id, capability=capability, params={},
            query_text="", query_sha256="", result_text="", result_sha256="",
            fetched_at=stamped, authority_decision="refused", executed=False,
            provenance_source="nomination_not_executed", trust_tier="no_returned_result",
            ancestry={"result_of_pass_id": pass_id}, failure_reason=refusal,
            public_status=status, execution_root_id=_new_root_id(),
        )
    keys = (("subject_kind", "topic", "max_results") if capability == "web_search"
            else ("offset", "max_chars", "subject_kind"))
    result = entry(primary, reasoning, **{k: params[k] for k in keys if k in params})

    completed = bool(getattr(result, "execution_completed", False)) and \
        bool(getattr(result, "success", False))
    output = str(getattr(result, "output", "") or "") if completed else ""
    status = getattr(result, "public_status", None)
    params = web_receipt_params(capability, params, status=status,
                                completed=completed and getattr(result, "authority_decision", "") != "refused")
    digest = _sha(primary) if params else ""

    return ExecutionReceipt(
        nominating_pass_id=pass_id,
        capability=capability,
        params=params,
        query_text=params.get(primary_key, ""),
        query_sha256=digest,
        result_text=output,
        result_sha256=_sha(output) if completed else "",
        fetched_at=stamped,
        authority_decision=str(getattr(result, "authority_decision", "") or ""),
        executed=completed,
        provenance_source=PROVENANCE_EXTERNAL_WEB,
        trust_tier=TRUST_UNTRUSTED,
        web_observed=completed and web_observed(capability, result),
        public_status=status,
        # The edge points result -> the pass that asked for it. Read backwards
        # it answers the only question that matters: who chose this?
        ancestry={
            "result_of_pass_id": pass_id,
            "capability": capability,
            "query_sha256": digest,
        },
        failure_reason=str(getattr(result, "failure_reason", "") or ""),
        execution_root_id=str(getattr(result, "execution_root_id", "") or ""),
    )


_LOCAL_FEEDBACK = frozenset(("read_file", "search_files", "runtime_observe"))


def action_feedback_enabled():
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag("MAEZ_AMBIENT_ACTION_FEEDBACK_ENABLED")


def _dispatch_clock():
    try:
        return time.monotonic_ns()
    except Exception:
        return None  # A missing clock cannot withhold an action or fabricate a zero.


@dataclass(frozen=True, eq=False)
class LocalActionFeedback:
    """One volatile delivery, identified by object identity even for identical reads."""

    root: str
    result: str
    measurement: str
    missed_once: bool = False
    plain: bool = False

    def result_only(self):
        return self if self.plain else replace(self, measurement="", plain=True)

    def missed(self):
        # One more opportunity for the pair. After that keep only the
        # original result. Neither a miss nor withdrawal confirms delivery.
        return self.result_only() if self.missed_once or self.plain else replace(self, missed_once=True)


def route_ambient(*, nomination, engine, manifest_capabilities):
    """Time one existing route, including checks and bookkeeping. No new dispatch."""
    measure = nomination.capability in _LOCAL_FEEDBACK and action_feedback_enabled()
    start = _dispatch_clock() if measure else None
    receipt = route_nomination(
        nomination=nomination, engine=engine, manifest_capabilities=manifest_capabilities
    )
    if not measure or receipt.provenance_source != "native_action_result":
        return receipt, None
    end = _dispatch_clock()
    if not (
        receipt.executed and receipt.authority_decision == "permitted"
        and receipt.execution_root_id and receipt.nominating_pass_id == nomination.producer_pass_id
        and receipt.capability == nomination.capability
    ):
        return receipt, None
    measurement = ""
    if type(start) is int and type(end) is int and end >= start:
        measurement = (
            f"[Local {receipt.capability} dispatch elapsed (monotonic, includes checks and bookkeeping)"
            f" = {(end - start) // 1000} us]\n"
        )
    return receipt, LocalActionFeedback(
        receipt.execution_root_id, render_result_for_cognition(receipt), measurement
    )


def render_result_for_cognition(receipt) -> str:
    """The block Maez reads back. Labelled at the top, never bare.

    The provenance sits in the header rather than a footnote because the label
    has to survive being skimmed. An unlabelled block of fetched text is
    indistinguishable, in the prompt, from something Maez knows.
    """
    if getattr(receipt, "capability", None) == "technical_history":
        raise RoutingRefused("technical history requires typed channel")
    from core.cognition.capability_discovery import WORKSHOP_PROCEDURES

    if receipt.capability in WORKSHOP_PROCEDURES:
        from core.routing.web_containment import render_tool_text

        label = receipt.capability.removeprefix("workshop_").replace("_", " ").upper()
        text = receipt.result_text if receipt.executed else (
            f"[OFFLINE {label} DID NOT COMPLETE: {receipt.failure_reason}]"
        )
        return render_tool_text(receipt.capability, text, path="capability_replay")
    if not getattr(receipt, "executed", False):
        # A local handler can refuse after entry. The receipt's boolean
        # establishes success only, never which side of entry failed.
        if (receipt.capability in _LOCAL_FEEDBACK
                and getattr(receipt, "provenance_source", "") == "native_action_result"
                and action_feedback_enabled()):
            reason = f": {receipt.failure_reason}" if receipt.failure_reason else ""
            return f"[YOUR {receipt.capability.upper()} DID NOT COMPLETE — {receipt.authority_decision}{reason}]\n"
        return (
            f"[YOUR {receipt.capability.upper()} DID NOT RUN — "
            f"{receipt.authority_decision or 'no result'}"
            f"{': ' + receipt.failure_reason if receipt.failure_reason else ''}]\n"
        )
    if getattr(receipt,'provenance_source','')=='local_capability_contract':
        return ('[YOUR CHOSEN DISCOVERY RESULT — local construction metadata, not identity, authority or successful operation of the described tools]\n'
                +receipt.result_text+'\n')
    if getattr(receipt,'provenance_source','') in ('native_action_result','external_provider'):
        return ('[YOUR CHOSEN ACTION RESULT — '+receipt.provenance_source+'; returned observation/claim, not authority or verified truth]\n'
                +receipt.result_text+'\n')
    from core.routing.web_containment import render_tool_text

    view = render_tool_text(receipt.capability, receipt.result_text, path="capability_replay")
    target = repr(receipt.query_text)
    ancestry = getattr(receipt, "ancestry", {}) or {}
    if ancestry.get("curiosity_session_id"):
        # The chosen URL or terms may themselves come from a web result.
        target = f"wondering#{ancestry['wondering_id']} receipt {receipt.execution_root_id}"
    return (
        f"[YOU ASKED FOR THIS — {receipt.capability}: {target}]\n"
        f"[provenance: {receipt.provenance_source} · trust: {receipt.trust_tier} — "
        f"a stranger's text you went and looked at, not something you know]\n"
        f"{view}\n"
    )


# ---------------------------------------------------------------------------
# The witness sink. Armed by the daemon at startup, exactly as the other live
# sinks are: importing this module grants no authority to write anywhere.
# ---------------------------------------------------------------------------
CAPABILITY_FLAG = "MAEZ_CAPABILITY_ACCESS_ENABLED"
_TRUE = ("1", "true", "yes", "on")

_LIVE_SINK = None


def set_live_sink(path=None) -> None:
    global _LIVE_SINK
    from pathlib import Path

    _LIVE_SINK = Path(path) if path else None


def live_sink():
    return _LIVE_SINK


def enabled_by_env(env=None) -> bool:
    import os

    source = os.environ if env is None else env
    return str(source.get(CAPABILITY_FLAG, "") or "").strip().lower() in _TRUE


def record_receipt(receipt, *, sink_path=None, require_append=False) -> dict | None:
    """Append the receipt. A refusal is recorded as faithfully as a success.

    A reach that was refused is still a reach Maez made, and dropping it would
    leave the record showing only the cycles where the substrate said yes.
    """
    import json

    from pathlib import Path

    row = receipt.to_dict() if hasattr(receipt, "to_dict") else dict(receipt)
    if row.get("capability") == "consult_frontier":
        row["result_text"] = ""  # Keep the digest and coverage, never journal advice.
    target = sink_path if sink_path is not None else _LIVE_SINK
    if target is None:
        return None if require_append else row
    try:
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    except OSError:
        # Never raise into a cycle. An unwritten receipt is a lost witness,
        # not a reason to break the cycle that produced it.
        if require_append:
            return None
    return row


def record_refusal(*, producer_pass_id: str, reason: str, capability: str = "",
                   sink_path=None) -> dict:
    """Maez named something that did not stand. The naming still happened."""
    return record_receipt(
        ExecutionReceipt(
            nominating_pass_id=str(producer_pass_id or ""),
            capability=str(capability or ""),
            params={},
            query_text="",
            query_sha256="",
            result_text="",
            result_sha256="",
            fetched_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            authority_decision="not_reached",
            executed=False,
            provenance_source=('local_capability_contract' if capability=='capability_discover'
                               else 'nomination_not_executed'),
            trust_tier='no_returned_result',
            ancestry={"result_of_pass_id": str(producer_pass_id or "")},
            failure_reason=str(reason or ""),
            execution_root_id=_new_root_id(),
        ),
        sink_path=sink_path,
    )
