"""Stage 1 transition atoms: canonical bytes, closed field sets, content addresses.

Design: docs/superpowers/specs/2026-09-30-stage1-transition-shadow-design.md (§3, §4).
Three atom kinds keyed by the Identity Spine execution_root_id:

  decision_frame   written at ActionEngine dispatch, before the action's authority gates and
                   before execution (semantic_phase = "pre_execution_state"): identities and a
                   content-addressed commitment to the organ's own prior atoms only.
                   It is NOT a planner-decision snapshot: a queued or card-gated action is
                   dispatched minutes (or an owner approval) after the upstream decision, so a
                   frame can never be evidence of what information existed when that decision
                   was made. Later experiments may use it to predict consequences from
                   pre-execution state; none may reinterpret it as a decision-time record.
  channel_outcome  copied from the action's own execution-receipt-v1 row
  witnessed_join   minted only when the frozen witness inventory admits the pair

Field sets are CLOSED: a frame cannot carry an outcome field, an outcome cannot carry a
prediction or any free text (only hashes and closed vocabularies), and neither carries
reasoning or raw params. Construction from anything other than an execution-receipt-v1
row raises (testimony, classifier output and prose are rejected by type).

Prior art: Bottou et al. arXiv:1209.2355 and Swaminathan & Joachims arXiv:1502.02362 (log
before the act, never reconstruct; Stage 1 logs at dispatch, which is not the upstream decision); Ortega et al. arXiv:2110.10819 (only witnessed
effects get standing).
"""

from __future__ import annotations

import hashlib
import json
import re

SCHEMA_VERSION = "transition-shadow-v1"
PRODUCER = "core.transitions@1"
FRAME_SITE = "action_engine._execute_action:pre_gate"
SEMANTIC_PHASE = "pre_execution_state"     # never "decision_time" (owner amendment A2)
ELIGIBILITY = "transition-shadow-eligibility-v1"
INELIGIBLE_SOURCES = ("execution_receipts_jsonl_other_process", "body_sinks", "ledger", "traces", "memory_stores")
CHAIN_GENESIS = hashlib.sha256(b"transition-shadow-chain-v1").hexdigest()
RECEIPT_SCHEMA = "execution-receipt-v1"
OBSERVED_FROM = "in_process_receipt"

KIND_FRAME, KIND_OUTCOME, KIND_JOIN = "decision_frame", "channel_outcome", "witnessed_join"
KINDS = (KIND_FRAME, KIND_OUTCOME, KIND_JOIN)

JOIN_WITNESSED, JOIN_ATTEMPT, JOIN_ATTRIBUTED = "witnessed", "attempt_outcome", "attributed"
STANDING = {JOIN_WITNESSED: "lived_witnessed", JOIN_ATTEMPT: "attempt_only", JOIN_ATTRIBUTED: "hypothesis"}
# What each standing asserts (Witness Inventory V1). attempt_only is an absence of admissible
# evidence, never evidence of absence.
STANDING_MEANING = {
    "lived_witnessed": "the OS execution substrate itself mechanically evidences that the effectful boundary was crossed "
                       "(real process exit code/timeout or verified file state transition), regardless of tool name",
    "attempt_only": "Stage 1 has no admissible mechanical evidence establishing a world consequence. This standing does not assert that no external effect occurred.",
    "hypothesis": "an attributed, rule-derived join; never minted in Stage 1",
}
V1_LIMITATION = ("V1 limitation: successful non-process actions without a frozen execution-boundary marker, and effectful operations that fail before producing such a marker (e.g. a write_any_file that fails partway, before WC3), are deliberately undercounted as attempt_only.")
V2_LIMITATION = ("V2 limitation: actions without an OS process or file-write boundary marker (e.g. read-only queries, cancelled runs, or writes that fail partway before atomic commit) remain deliberately classified as attempt_only.")

# attempt_class: a closed vocabulary derived mechanically from copied receipt fields and
# the in-process exception CLASS (never its message). Cancellation never reaches a
# receipt: mid-execution it leaves the frame without an outcome (FRAMED/UNRESOLVED), and
# a queue entry cancelled before dispatch is never framed at all.
# "completed_reported_success" claims only what the receipt witnesses: the primitive returned
# without raising and the engine recorded success. Some primitives (e.g. fetch_url) return
# an error as a string, so it never means the world-goal was achieved.
# "post_execution_failed": the process returned (its channel code is kept) and a later
# processing step raised; whatever that step's cause was, the channel itself did not time out.
ATTEMPT_CLASSES = (
    "completed_reported_success", "started_failed", "timed_out", "post_execution_failed", "refused",
    "refused_in_handler", "unavailable_tool", "dispatch_mismatch", "not_started_other",
)
_ACTION_NAME = re.compile(r"[a-z][a-z0-9_.]{0,63}")
_DOTTED_ACTIONS = frozenset(("capability.acquire", "integration.review_plan", "self_dev.propose_tests"))


def _is_engine_action(a: str) -> bool:
    """The same resolution _execute_action uses: _do_<name>, or one of its dotted special cases."""
    if a in _DOTTED_ACTIONS:
        return True
    if not _ACTION_NAME.fullmatch(a) or "." in a:
        return False
    from core.actions.action_engine import ActionEngine
    return callable(getattr(ActionEngine, f"_do_{a}", None))


def action_name(action) -> str:
    """A real engine action name as-is; anything else (brain free text, however shaped) by hash.
    Normalised exactly as the receipt does (str(action or "")), so both sides agree."""
    a = str(action or "")
    if _is_engine_action(a):
        return a
    return "sha256:" + hashlib.sha256(a.encode("utf-8", "surrogatepass")).hexdigest()

ENVELOPE = ("kind", "schema_version", "producer", "procedure_sha256", "provenance_class",
            "execution_root_id", "turn_root_id", "recorded_wall_ns", "recorded_mono_ns",
            "clock_domain", "process_instance")
FRAME_FIELDS = ENVELOPE + ("action", "tier", "execution_fingerprint", "frame_site", "semantic_phase",
                           "evidence_commitment", "predictions")
OUTCOME_FIELDS = ENVELOPE + (
    "source_kind", "source_sha256", "observed_from",
    "action", "tier", "execution_fingerprint", "receipt_turn_root_id", "receipt_provenance_class",
    "authority_decision", "execution_started", "execution_completed", "result_status", "failure_phase",
    "returncode", "returncode_origin", "state_transition", "output_sha256", "stdout_sha256",
    "stderr_sha256", "receipt_started_wall", "receipt_ended_wall", "raised_exception", "attempt_class",
    "execution_boundary",
)
# Mechanical evidence that the execution crossed a real OS boundary (Witness Inventory V2).
# Zero hardcoded tool-name allowlists: ActionEngine only forwards sealed ProcessChannelWitness
# and FileTransitionWitness objects minted by real OS process/write substrates (core/actions/os_witness.py).
# The receipt's execution_started flag is set when the handler is entered, before any guard inside it,
# so it is never boundary evidence on its own; plain string returns remain attempt_only.
EXECUTION_BOUNDARIES = ("state_transition", "process_returncode", "process_timeout", "none")
_PROCESS_TIMEOUT = "subprocess.TimeoutExpired"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def execution_boundary(o: dict) -> str:
    """Derived strictly from copied OS-boundary receipt facts and in-process exception class."""
    if o["authority_decision"] != "permitted" or not o["execution_started"]:
        return "none"
    st = o.get("state_transition")
    if (
        isinstance(st, dict)
        and isinstance(st.get("target_path_sha256"), str)
        and _HEX64.fullmatch(st["target_path_sha256"]) is not None
        and isinstance(st.get("post_sha256"), str)
        and _HEX64.fullmatch(st["post_sha256"]) is not None
        and (
            st.get("pre_sha256") is None
            or (isinstance(st.get("pre_sha256"), str) and _HEX64.fullmatch(st["pre_sha256"]) is not None)
        )
    ):
        return "state_transition"
    if o["returncode_origin"] == "channel":
        return "process_returncode"
    raised = o["raised_exception"] or {}
    if (
        raised.get("origin") == "os_process_channel_timeout"
        and _PROCESS_TIMEOUT in (raised.get("class"), raised.get("cause_class"))
    ):
        return "process_timeout"
    return "none"
JOIN_FIELDS = ENVELOPE + ("frame_atom_id", "outcome_atom_id", "join_class", "witness_rule",
                          "witness_inventory_sha256", "ordering", "standing")
FIELDS = {KIND_FRAME: FRAME_FIELDS, KIND_OUTCOME: OUTCOME_FIELDS, KIND_JOIN: JOIN_FIELDS}

# the exact key set of an execution-receipt-v1 row (core/actions/execution_identity.py)
RECEIPT_KEYS = frozenset((
    "schema_version", "execution_root_id", "turn_root_id", "provenance_class", "action", "tier",
    "execution_fingerprint", "authority_decision", "execution_started", "execution_completed",
    "result_status", "failure_phase", "failure_reason", "started_at", "ended_at", "duration_ms",
    "returncode", "output_sha256", "output_chars", "stdout_sha256", "stdout_chars", "stdout_excerpt",
    "stderr_sha256", "stderr_chars", "stderr_excerpt", "state_transition", "corroboration",
))


class AtomRefused(ValueError):
    """An input that may not become an atom (wrong origin, open field set, testimony)."""


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def atom_id(content: dict) -> str:
    return hashlib.sha256(content["kind"].encode() + b"\0" + canonical(content)).hexdigest()


def receipt_line_sha256(row: dict) -> str:
    """sha256 of the exact line record_execution_receipt appends for this row."""
    return hashlib.sha256((json.dumps(row, sort_keys=True, default=str) + "\n").encode("utf-8")).hexdigest()


def validate(content: dict, *, check_boundary: bool = True) -> dict:
    kind = content.get("kind")
    if kind not in FIELDS:
        raise AtomRefused(f"unknown atom kind {kind!r}")
    keys = set(content)
    want = set(FIELDS[kind])
    if keys != want:
        raise AtomRefused(f"{kind}: field set must be exactly the closed set; extra={sorted(keys - want)} "
                          f"missing={sorted(want - keys)}")
    if content["schema_version"] != SCHEMA_VERSION or content["producer"] != PRODUCER:
        raise AtomRefused("wrong schema or producer")
    root = content["execution_root_id"]
    if not (isinstance(root, str) and len(root) == 32 and all(c in "0123456789abcdef" for c in root)):
        raise AtomRefused("execution_root_id must be a 32-hex Identity Spine root")
    if kind == KIND_FRAME:
        if content["predictions"] != []:
            raise AtomRefused("Stage 1 frames carry no predictions")
        if content["semantic_phase"] != SEMANTIC_PHASE:
            raise AtomRefused("a frame is a pre-execution-state record, never a decision-time snapshot")
        ec = content["evidence_commitment"]
        if set(ec) != {"eligibility", "chain_seq", "chain_head_sha256", "last_atom_id", "ineligible_sources"}:
            raise AtomRefused("evidence commitment must be content-addressed (chain head), never positional")
        if ec["eligibility"] != ELIGIBILITY or list(ec["ineligible_sources"]) != list(INELIGIBLE_SOURCES):
            raise AtomRefused("evidence commitment must name its eligibility and every ineligible source")
    if kind == KIND_OUTCOME:
        if content["source_kind"] != RECEIPT_SCHEMA or content["observed_from"] != OBSERVED_FROM:
            raise AtomRefused("an outcome is admissible only from an in-process execution receipt")
        if content["attempt_class"] not in ATTEMPT_CLASSES:
            raise AtomRefused("attempt_class outside the closed vocabulary")
        if content["execution_boundary"] not in EXECUTION_BOUNDARIES:
            raise AtomRefused("execution_boundary outside the closed vocabulary")
        if check_boundary and content["execution_boundary"] != execution_boundary(content):
            raise AtomRefused("execution_boundary must be the one derived from the copied receipt facts")
        if content["returncode_origin"] not in ("channel", "absent") or (
                (content["returncode"] is None) != (content["returncode_origin"] == "absent")):
            raise AtomRefused("returncode must be the channel's own code or absent")
    if kind == KIND_JOIN:
        jc = content["join_class"]
        if jc not in STANDING or content["standing"] != STANDING[jc]:
            raise AtomRefused("join standing must match its class (only 'witnessed' is lived_witnessed)")
        if jc == JOIN_ATTRIBUTED:
            raise AtomRefused("Stage 1 never mints attributed joins")
    canonical(content)  # no floats NaN, everything serialisable
    return content


def _hash_path(p) -> str | None:
    return hashlib.sha256(str(p).encode("utf-8")).hexdigest() if p is not None else None


def _state_transition(st) -> dict | None:
    if not st:
        return None
    return {"target_path_sha256": _hash_path(st.get("target_path")),
            "pre_sha256": st.get("pre_sha256"), "post_sha256": st.get("post_sha256")}


def _exc_name(cls) -> str | None:
    return f"{cls.__module__}.{cls.__qualname__}" if cls is not None else None


def raised_exception_fact(exc: BaseException | None) -> dict | None:
    """The in-process exception's CLASS facts only (no message: it may hold params/output).
    timeout_family describes this exception chain (the exception or its __cause__), never the
    attempt: a post-execution failure whose cause was a timeout is still post_execution_failed.
    origin is 'os_process_channel_timeout' iff exc carries a sealed ProcessChannelWitness(timed_out=True)
    minted by an OS process substrate (distinguishing real process-channel timeouts from stray
    internal subprocess timeouts without any hardcoded tool-name allowlist)."""
    if exc is None:
        return None
    import subprocess
    from core.actions.os_witness import is_sealed_process_witness
    cause = exc.__cause__
    timeouts = (subprocess.TimeoutExpired, TimeoutError)
    raw_channel = getattr(exc, "channel", None)
    witnessed_timeout = bool(
        is_sealed_process_witness(raw_channel)
        and getattr(raw_channel, "timed_out", False)
        and (isinstance(exc, subprocess.TimeoutExpired) or isinstance(cause, subprocess.TimeoutExpired))
    )
    return {"class": _exc_name(type(exc)), "cause_class": _exc_name(type(cause)) if cause is not None else None,
            "timeout_family": isinstance(exc, timeouts) or isinstance(cause, timeouts),
            "origin": "os_process_channel_timeout" if witnessed_timeout else "in_process_exc_info"}


def classify_attempt(row: dict, raised: dict | None) -> str:
    started, completed = bool(row["execution_started"]), bool(row["execution_completed"])
    if started and completed and row["result_status"] == "success":
        return "completed_reported_success"
    if row["authority_decision"] == "refused":
        return "refused_in_handler" if started else "refused"
    if started:
        if raised and raised["class"] == "core.actions.action_engine.PostExecutionError":
            return "post_execution_failed"
        return "timed_out" if raised and raised["timeout_family"] else "started_failed"
    if row["failure_phase"] == "dispatch" and raised and raised["class"] == "builtins.ValueError":
        return "dispatch_mismatch" if raised["cause_class"] == "builtins.TypeError" else "unavailable_tool"
    return "not_started_other"


def outcome_content_from_receipt(row: dict, *, raised: dict | None, envelope: dict) -> dict:
    """Copy a channel_outcome from the exact receipt row. Anything else is refused."""
    if not isinstance(row, dict) or row.get("schema_version") != RECEIPT_SCHEMA or set(row) != RECEIPT_KEYS:
        raise AtomRefused("only an execution-receipt-v1 row can become a channel_outcome")
    if envelope["execution_root_id"] != row["execution_root_id"]:
        raise AtomRefused("outcome envelope root must be the receipt's root")
    rc = row["returncode"]
    content = dict(envelope, kind=KIND_OUTCOME,
                   source_kind=RECEIPT_SCHEMA, source_sha256=receipt_line_sha256(row), observed_from=OBSERVED_FROM,
                   action=action_name(row["action"]), tier=int(row["tier"]), execution_fingerprint=row["execution_fingerprint"],
                   receipt_turn_root_id=row["turn_root_id"] or "unknown",
                   receipt_provenance_class=row["provenance_class"],
                   authority_decision=row["authority_decision"], execution_started=bool(row["execution_started"]),
                   execution_completed=bool(row["execution_completed"]), result_status=row["result_status"],
                   failure_phase=row["failure_phase"],
                   returncode=int(rc) if rc is not None else None,
                   returncode_origin="channel" if rc is not None else "absent",
                   state_transition=_state_transition(row["state_transition"]),
                   output_sha256=row["output_sha256"], stdout_sha256=row["stdout_sha256"],
                   stderr_sha256=row["stderr_sha256"],
                   receipt_started_wall=repr(float(row["started_at"])), receipt_ended_wall=repr(float(row["ended_at"])),
                   raised_exception=raised, attempt_class=classify_attempt(row, raised))
    content["execution_boundary"] = execution_boundary(content)
    return validate(content)
