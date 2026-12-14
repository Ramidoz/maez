"""Turn-local witness for an owner-selected native Linux sample."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import wraps
import hashlib
import json
import re
import sys
from weakref import ref

from core.actions import linux_observation

INSPECT = "linux_information_flow"
PREVIOUS = "previous_sampled_turn"
READINESS_SCHEMA = "maez.information_flow_readiness.v1"
_ACTIVE = ContextVar("owner_linux_information_flow", default=(None, ""))
_PREFIX = "linux_kernel_sample_"
_MAX_ACTIONS = 8
_MAX_WIRES = 24
_SEALED_LIMIT = 1500
_STAGES = ("planner", "reply", "audit")


class FlowBoundary(RuntimeError):
    """Scoped automatic transport without an admitted wire."""


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _hash(value, width=64):
    return isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{width}}}", value) is not None


@contextmanager
def in_stage(stage):
    book = current_book()
    token = _ACTIVE.set((book, stage))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def invoke(book, stage, function, /, *args, **kwargs):
    token = _ACTIVE.set((book, stage))
    try:
        return function(*args, **kwargs)
    finally:
        _ACTIVE.reset(token)


def current_book():
    return _ACTIVE.get()[0]


def exact_loopback_route(url):
    return url in ("http://127.0.0.1:8080/v1", "http://127.0.0.1:8080/v1/")


def _loaded_call(module, name, *args):
    """Query an already loaded producer without loading an SDK or a client."""
    try:
        function = getattr(sys.modules.get(module), name, None)
        return function(*args) if callable(function) else None
    except Exception:
        return None


def _fact(value, standing):
    return {"value": value if type(value) is bool else None,
            "standing": standing if type(value) is bool else "unknown"}


def readiness_projection(daemon):
    selected = _loaded_call("daemon.inbound_core", "inbound_core_v2_enabled")
    backend = _loaded_call("core.model_config", "active_backend")
    loopback = None
    if backend == "llamacpp":
        url = _loaded_call("core.model_config", "llamacpp_base_url_from_env")
        if isinstance(url, str):
            loopback = exact_loopback_route(url)
    elif backend == "ollama":
        loopback = False
    history = _loaded_call("core.learning.ordinary_experience", "owner_flow_readiness", daemon)
    admitted, bound, prepared = history if history is not None else (None, None, None)
    trace = _loaded_call("core.cognition.observability", "cached_trace_readiness")
    return {
        "schema": READINESS_SCHEMA,
        "unified_ingress_selected": _fact(selected, "loaded_selector"),
        "unified_owner_admission": _fact(admitted, "historical"),
        "owner_technical_binding": _fact(bound, "historical"),
        "planner_loopback_selected": _fact(loopback, "loaded_selector"),
        "planner_loopback_prepared": _fact(prepared, "historical"),
        "trace": trace if trace is not None else {
            "destination": "unknown", "setup": "unknown",
            "standing": "unknown", "scoped_guard_available": None, "remote_receipt": "unknown",
        },
    }


def note_planner_readiness(*, binding=None, route=None):
    book, stage = _ACTIVE.get()
    if stage == "planner" and book is not None and book.encounter is not None:
        cache, epoch, message_id, _ = book.encounter
        cache.note_planner(epoch, message_id, binding, route)


class RecentOwnerFlow:
    """Single transient receipt, owned by the ordinary-experience cache."""

    def __init__(self, lock):
        self._lock = lock
        self._daemon = None
        self._owner = None
        self._epoch = object()
        self._last_opened = 0
        self._receipt = None
        self._binding = self._route = None

    def open(self, daemon, owner, message_id):
        if any(type(value) is not int or not 0 < value < 2**63 for value in (owner, message_id)):
            return None
        try:
            identity = ref(daemon)
        except TypeError:
            return None
        with self._lock:
            if self._daemon is None or self._daemon() is not daemon or self._owner != owner:
                self._daemon, self._owner = identity, owner
                self._epoch = object()
                self._last_opened, self._receipt = 0, None
            if message_id <= self._last_opened:
                return None
            self._last_opened = message_id
            self._binding = self._route = None
            previous = self._receipt[1] if self._receipt is not None else None
            return TurnFlow(encounter=(self, self._epoch, message_id, previous))

    def note_planner(self, epoch, message_id, binding, route):
        with self._lock:
            if self._epoch is not epoch or self._last_opened != message_id:
                return
            if type(binding) is bool:
                self._binding = binding
            if type(route) is bool:
                self._route = route

    def readiness(self, daemon, owner):
        with self._lock:
            if (self._daemon is None or self._daemon() is not daemon
                    or type(owner) is not int or self._owner != owner or not self._last_opened):
                return None, None, None
            return True, self._binding, self._route

    def previous(self, epoch, snapshot):
        with self._lock:
            return snapshot if self._epoch is epoch else None

    def inspection_current(self, epoch, message_id):
        with self._lock:
            daemon = self._daemon() if self._daemon is not None else None
            return (
                daemon is not None and self._epoch is epoch and self._last_opened == message_id
                and getattr(getattr(daemon, "telegram", None), "authorized_user", None) == self._owner
                and self._binding is True and self._route is True
            )

    def complete(self, epoch, message_id, receipt):
        with self._lock:
            if (self._epoch is not epoch or message_id != self._last_opened
                    or (self._receipt is not None and message_id <= self._receipt[0])):
                return False
            self._receipt = (message_id, receipt)
            return True


def record_reply_audit(function):
    @wraps(function)
    def run(*args, **kwargs):
        book, stage = _ACTIVE.get()
        if book is None or stage != "reply" or not book.scoped:
            return function(*args, **kwargs)
        try:
            result = function(*args, **kwargs)
        except Exception:
            book.last_reply_audit = {"mode": "error", "rewritten": None, "skipped_reason": None}
            raise
        mode = result.mode
        reason = result.skipped_reason
        book.last_reply_audit = {
            "mode": mode if mode in ("noop", "sentence", "shortcircuit", "action_claim_mismatch",
                                     "completion_rail", "judge_unavailable") else "unknown",
            "rewritten": result.rewritten if type(result.rewritten) is bool else None,
            "skipped_reason": reason if reason in ("tool_continuation", "env_disabled",
                                                  "judge_unavailable") else None,
        }
        return result
    return run


def action_result(item):
    book, stage = _ACTIVE.get()
    action, params, text, success, state = item
    if (book is None or stage != "planner" or action != "runtime_observe" or type(params) is not dict
            or params.get("operation") != linux_observation.OPERATION or type(state) is not dict):
        return
    if state.get("authority_decision") == "permitted" and state.get("execution_started") is True:
        book.trace_native_started = True
    root = state.get("execution_root_id")
    if not _hash(root, 32) or root in book.actions or not book.has_room:
        return
    accepted = linux_observation.delivered_observation(item)
    authority = state.get("authority_decision")
    started = state.get("execution_started")
    completed = state.get("execution_completed")
    if state.get("result_status") == "dispatch_error":
        started = completed = None
    book.actions[root] = {
        "authority": authority if authority in ("permitted", "refused") else "unknown",
        "execution_started": started if type(started) is bool else None,
        "execution_completed": completed if type(completed) is bool else None,
        "accepted": accepted,
        "raw": text if accepted else None,
        "source_sha256": _digest(text.encode()) if accepted else None,
    }


def delivered_kind(item):
    book, stage = _ACTIVE.get()
    if (book is None or stage != "planner" or not linux_observation.delivered_observation(item)):
        return None
    root = item[4]["execution_root_id"]
    source = book.actions.get(root)
    if source and source["accepted"] and source["raw"] == item[2]:
        return book.source_kind(root)
    return None


def evidence_label(item):
    kind = delivered_kind(item) if len(item) == 5 else None
    return "LINUX_OCCURRENCE " + kind[len(_PREFIX):] + "\nRESULT: " if kind else ""


def reply_evidence_label(name, state, output):
    book, stage = _ACTIVE.get()
    if book is None or stage != "reply" or name != "runtime_observe":
        return ""
    root = state.get("execution_root_id")
    source = book.actions.get(root) if _hash(root, 32) else None
    if (source and source["accepted"] and source["raw"] == output
            and state.get("authority_decision") == "permitted"
            and state.get("execution_started") is True and state.get("execution_completed") is True
            and state.get("result_status") == "success"):
        return f"LINUX_OCCURRENCE {root}\nRESULT: "
    return ""


def _planner_capture(root, action, matching):
    """Historical planner exposure for this occurrence only, independent of the last request."""
    witness = next((w for w in reversed(matching)
                    if w.stage == "planner" and w.route == "loopback" and w.permission == "permitted"
                    and w.delivered(root) and _hash(w.wire_sha256)), None)
    if witness is None:
        return "unknown"
    try:
        raw = action["raw"]
        row = json.loads(raw)
        end = row["utc_end"]
        if (not action["accepted"] or _digest(raw.encode()) != action["source_sha256"]
                or row["schema"] != linux_observation.SCHEMA or row["origin"] != linux_observation.ORIGIN
                or row["standing"] != "local_sample_at_capture" or row["target"] not in linux_observation._TARGETS
                or row["status"] not in ("observed", "partial")
                or row["coverage"] not in ("selected_fields", "missing_or_invalid_fields", "byte_cap_reached")
                or not isinstance(end, str) or not end.endswith("+00:00")
                or datetime.fromisoformat(end).isoformat(timespec="milliseconds") != end):
            return "unknown"
        return {"standing": "historical_exact_terminal", "origin": row["origin"], "target": row["target"],
                "utc_end": end, "status": row["status"], "coverage": row["coverage"],
                "wire_sha256": witness.wire_sha256}
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return "unknown"


@dataclass
class Wire:
    stage: str
    route: str
    permission: str
    sources: dict
    wire_sha256: str | None
    attempted: bool = False
    submitted_state: str = "not_observed"
    returned: str = "not_observed"
    reasons: tuple = ()
    prior_inclusion: str | None = None
    inspection_included: bool = False

    def connect_entered(self):
        self.attempted = True

    def write_entered(self):
        self.submitted_state = "unknown"

    def submitted(self):
        self.submitted_state = "yes"

    def finish(self, *, return_observed, terminal):
        if self.submitted_state != "yes":
            return
        if terminal and return_observed:
            self.returned = "normal_terminal"
        elif return_observed:
            self.returned = "partial_or_error"
        else:
            self.returned = "unknown"

    def delivered(self, root):
        return (self.sources.get(root) == "exact_unique" and self.submitted_state == "yes"
                and self.returned == "normal_terminal")

    def prior_delivered(self):
        return (self.prior_inclusion == "exact_unique" and self.submitted_state == "yes"
                and self.returned == "normal_terminal")

    def view(self, root):
        return {"route": self.route, "permission": self.permission, "attempted": self.attempted,
                "submitted": self.submitted_state, "returned": self.returned,
                "delivered": "confirmed_terminal" if self.delivered(root) else "unknown",
                "wire_sha256": self.wire_sha256}


@dataclass
class TurnFlow:
    actions: dict = field(default_factory=dict)
    wires: list = field(default_factory=list)
    retained: dict = field(default_factory=dict)
    encounter: tuple | None = None
    prior_read: str | None = None
    last_reply_audit: dict | None = None
    trace: object | None = None
    trace_native_started: bool = False
    native_relationship_inspection: bool = False
    inspection_offer: tuple[str, str] | None = None
    # Sample root, exact retained version (if any), and evaluated notebook head.
    # This evidence stays on the turn book and is never serialized.
    inspection_basis: tuple[str, str | None, str | None] | None = None
    inspection_wire: Wire | None = None
    inspection_recorder_route: bool = False
    inspection_expansion_issued: bool = False
    inspection_grant: tuple | None = None

    @property
    def has_room(self):
        return len(self.actions) < _MAX_ACTIONS

    @property
    def scoped(self):
        return self.prior_read is not None or any(row["accepted"] for row in self.actions.values())

    @property
    def trace_scoped(self):
        return self.trace_native_started or self.scoped

    def _trace_fields(self):
        return {"trace": self.trace.view()} if self.trace is not None and self.trace_scoped else {}

    def _previous(self):
        if self.encounter is None:
            return None
        cache, epoch, _, snapshot = self.encounter
        return cache.previous(epoch, snapshot)

    def has_prior(self):
        return self._previous() is not None

    def read_prior(self):
        book, stage = _ACTIVE.get()
        if book is not self or stage != "planner" or (record := self._previous()) is None:
            raise FlowBoundary("no admitted completed receipt for this encounter")
        self.prior_read = record
        return record

    def complete(self, outcome, *, planner_failed):
        if self.encounter is None or outcome not in ("reply_returned", "quiet_returned", "empty_fallback"):
            return False
        root = next((root for root in reversed(self.actions) if self.actions[root]["accepted"]), None)
        if root is None:
            return False
        matching = [wire for wire in self.wires if root in wire.sources]
        latest = {wire.stage: wire.view(root) for wire in matching}
        action = self.actions[root]
        report = {
            "schema": "linux_information_flow_receipt_v1",
            "occurrence": root,
            "source_sha256": action["source_sha256"],
            "closed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "reply_outcome": outcome,
            "planner_error_observed": planner_failed is True,
            "last_reply_audit": self.last_reply_audit,
            "wires": {stage: latest.get(stage) for stage in _STAGES},
            "wire_attempts": len(matching),
            "retained": self.retained.get(root),
            "cognitive_use": "unknown",
            **self._trace_fields(),
        }
        receipt = _json_view(report)
        # Keep the trace and source identity. Prefer retaining stage outcomes
        # over exact wire digests when the complete projection will not fit.
        for stage in _STAGES:
            if len(receipt) <= _SEALED_LIMIT:
                break
            wire = report["wires"][stage]
            if wire is not None and wire.get("wire_sha256") is not None:
                del wire["wire_sha256"]
                report.setdefault("wire_digests_omitted", []).append(stage)
            receipt = _json_view(report)
        for stage in _STAGES:
            if len(receipt) <= _SEALED_LIMIT:
                break
            if report["wires"][stage] is not None:
                report["wires"][stage] = "omitted_budget"
                receipt = _json_view(report)
        if len(receipt.encode()) > _SEALED_LIMIT:
            return False
        cache, epoch, message_id, _ = self.encounter
        # The native action log copies the first 200 characters of a successful result.
        # Append the optional member AFTER the old object members, keeping that prefix intact.
        # The prior-wire check compares the returned string literally, without re-encoding it.
        if len(receipt) > 200:
            for capture in (_planner_capture(root, action, matching), "omitted_budget"):
                expanded = receipt[:-1] + ',"planner_capture":' + _json_view(capture) + "}"
                if len(expanded.encode()) <= _SEALED_LIMIT:
                    receipt = expanded
                    break
        return cache.complete(epoch, message_id, receipt)

    def source_kind(self, root):
        return _PREFIX + root

    def _relationship_inspection(self, root, action, relevant):
        if not self.native_relationship_inspection or self.encounter is None:
            return {}
        book, stage = _ACTIVE.get()
        cache, epoch, message_id, _ = self.encounter
        if (book is not self or stage != "planner" or not linux_observation.in_owner_planner_request()
                or not cache.inspection_current(epoch, message_id)):
            return {}
        from core.learning.ordinary_experience import (
            inspect_native_relationship, native_relationship_inspection_enabled,
        )

        if not native_relationship_inspection_enabled():
            return {}
        result = {"use": "unknown"}
        version = head = None
        if (action["accepted"] and any(wire.stage == "planner" and wire.route == "loopback"
                                      and wire.permission == "permitted" and wire.delivered(root)
                                      for wire in relevant)):
            try:
                status, version, head = inspect_native_relationship(self.source_kind(root), action["raw"])
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, ImportError):
                status, version = None, None
            if _hash(version) and status in {
                "observed_agreement", "observed_disagreement", "provisional_prediction",
                "incompatible_observation",
            }:
                result = {"use": "used", "comparison": status}
            elif status == "unknown":
                result = {"use": "no_applicable_version"}
        # An owner change, newer encounter or route withdrawal during the
        # read invalidates the projection. There is no effect to retry.
        if not cache.inspection_current(epoch, message_id) or not native_relationship_inspection_enabled():
            return {}
        self.inspection_basis = root, version if _hash(version) else None, head
        return {"native_relationship": result}

    def render(self):
        prior = self._trace_fields()
        if self.prior_read is not None:
            sends = [wire for wire in self.wires if wire.prior_inclusion is not None]
            prior["prior_read"] = {
                "sha256": _digest(self.prior_read.encode()),
                "delivery": ("confirmed_terminal" if any(wire.prior_delivered() for wire in sends)
                             else "unknown" if sends else "not_observed"),
            }
        if not self.actions:
            return _bounded_current(_json_view({"observation": "not_observed",
                                                "cognitive_use": "unknown", **prior}))
        root = next(reversed(self.actions))
        action = self.actions[root]
        relevant = [wire for wire in self.wires if root in wire.sources]
        # Inspect the latest two attempts. Explicit counts expose the bound.
        wires = [{
            "stage": wire.stage, "route": wire.route, "permission": wire.permission,
            "inclusion": wire.sources[root], "attempted": wire.attempted,
            "submitted": wire.submitted_state, "returned": wire.returned,
            "delivered": "confirmed_terminal" if wire.delivered(root) else "unknown",
            "wire_sha256": wire.wire_sha256,
            **({"egress_reasons": wire.reasons} if wire.reasons else {}),
        } for wire in relevant[-2:]]
        report = {
            "occurrence": root, "action_occurrences": len(self.actions),
            **{key: value for key, value in action.items() if key != "raw"},
            "wires": wires, "earlier_wires": max(0, len(relevant) - len(wires)),
            "retained": self.retained.get(root),
            "retention_status": "append_acknowledged" if root in self.retained else "not_observed",
            "unseen_stages": [stage for stage in ("planner", "reply", "audit")
                              if not any(wire.stage == stage for wire in relevant)],
            "cognitive_use": "unknown", **prior,
        }
        rendered = _json_view(report)
        while len(rendered) > _SEALED_LIMIT and wires:
            wires.pop(0)
            report["earlier_wires"] += 1
            rendered = _json_view(report)
        return _bounded_current(rendered)


def planner_inspection_marker(action, params, result, call_root):
    """Join one native comparison to the successful planner inspection."""
    book, stage = _ACTIVE.get()
    if (book is None or stage != "planner" or not book.native_relationship_inspection
            or book.inspection_offer is not None or not book.actions
            or action != "runtime_observe" or params.get("operation") != INSPECT
            or params.get("target") != "current_turn"
            or not _hash(call_root, 32) or result.action != action or result.success is not True
            or result.execution_root_id != call_root or result.authority_decision != "permitted"
            or result.execution_started is not True or result.execution_completed is not True
            or result.result_status != "success"):
        return None
    root = next(reversed(book.actions))
    if type(result.output) is not str or len(result.output) + 200 > _SEALED_LIMIT:
        return None
    relevant = [wire for wire in book.wires if root in wire.sources]
    value = book._relationship_inspection(root, book.actions[root], relevant)
    if not value:
        return None
    marker = "NATIVE_INSPECTION " + call_root
    projection = marker + " " + _json_view(value | {"sample_occurrence": root, "cognitive_use": "unknown"})
    if len(result.output) + 1 + len(projection) > _SEALED_LIMIT:
        return None
    # The planner history holds the marker only. The comparison is injected
    # into a separate message list at the verified local request boundary.
    book.inspection_offer = marker, projection
    return marker


def inspection_delivery():
    """Transient native evidence. No claim about use by the model."""
    book = current_book()
    if book is None or book.inspection_offer is None:
        return "not_observed"
    wire = book.inspection_wire
    if wire is None:
        return "offered"
    if wire.inspection_included and wire.submitted_state == "yes" and wire.returned == "normal_terminal":
        return "confirmed_terminal"
    return "unknown"


def _inspection_current(book):
    from core.learning.ordinary_experience import (
        native_relationship_head_matches, native_relationship_inspection_enabled,
    )

    if book.encounter is None:
        return False
    cache, epoch, message_id, _ = book.encounter
    if not cache.inspection_current(epoch, message_id) or not native_relationship_inspection_enabled():
        return False
    head = book.inspection_basis[2] if book.inspection_basis is not None else None
    if not _hash(head) or not native_relationship_head_matches(head):
        return False
    return cache.inspection_current(epoch, message_id) and native_relationship_inspection_enabled()


def _planner_inspection_messages(url, messages):
    """Expand exactly one native marker in a copy of the admitted request."""
    book, stage = _ACTIVE.get()
    if (book is None or stage != "planner" or book.inspection_offer is None
            or book.inspection_expansion_issued or book.inspection_recorder_route
            or not book.scoped or not exact_loopback_route(url)
            or not _inspection_current(book)):
        return messages
    marker, projection = book.inspection_offer
    if any(type(row) is not dict or type(row.get("content")) is not str for row in messages):
        return messages
    hits = [(index, row) for index, row in enumerate(messages)
            if marker in row["content"].split("\n")]
    if (len(hits) != 1 or hits[0][1].get("role") != "user"
            or hits[0][1]["content"].split("\n").count(marker) != 1):
        return messages
    index, row = hits[0]
    # Use split/join so a lookalike substring cannot be replaced.
    projected = [projection if line == marker else line for line in row["content"].split("\n")]
    if projection not in projected:
        return messages
    updated = list(messages)
    updated[index] = dict(row, content="\n".join(projected))
    return updated


def planner_inspection_body(url, payload):
    """Issue one ephemeral grant for these final serialized bytes and URL."""
    messages = payload["messages"]
    expanded = _planner_inspection_messages(url, messages)
    if expanded is messages:
        return None
    body = json.dumps(dict(payload, messages=expanded)).encode("utf-8")
    book = current_book()
    token = object()
    book.inspection_expansion_issued = True
    book.inspection_grant = token, url, _digest(body)
    return body, token


def _inspection_hits(body, projection):
    """Look in decoded strings, including copied text in other payload fields."""
    try:
        pending = [json.loads(body)]
    except (ValueError, TypeError, RecursionError):
        raise FlowBoundary("native inspection request unverified") from None
    hits = 0
    while pending:
        value = pending.pop()
        if type(value) is str:
            hits += value.count(projection)
        elif type(value) is dict:
            pending.extend(value)
            pending.extend(value.values())
        elif type(value) is list:
            pending.extend(value)
    return hits


def _json_view(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _bounded_current(rendered):
    if len(rendered) > _SEALED_LIMIT:
        return _json_view({"observation": "projection_over_budget", "cognitive_use": "unknown"})
    return rendered


def _message_texts(body):
    texts = ()
    if body is not None:
        try:
            messages = json.loads(body).get("messages", [])
            texts = tuple(row["content"] for row in messages if type(row) is dict
                          and row.get("role") in {"user", "system", "tool"} and type(row.get("content")) is str)
        except (ValueError, TypeError, AttributeError):
            pass
    return texts


def _coverage(book, texts):
    hits = {root: sum(text.count("LINUX_OCCURRENCE " + root + "\nRESULT: " + row["raw"]) for text in texts)
            for root, row in book.actions.items() if row["accepted"]}
    # Equal bytes alone cannot distinguish two source occurrences. A replayed
    # string or duplicate is visible as ambiguity, not attributed delivery.
    raw_counts = {}
    for row in book.actions.values():
        if row["accepted"]:
            raw_counts[row["raw"]] = raw_counts.get(row["raw"], 0) + 1
    return {root: ("exact_unique" if count == 1 and raw_counts[book.actions[root]["raw"]] == 1
                   else "ambiguous_bytes" if count else "same_turn_unproved")
            for root, count in hits.items()}


def _wire(book, stage, route, body, verified_loopback, *, inspection_included=False):
    if len(book.wires) >= _MAX_WIRES:
        raise FlowBoundary("linux flow witness capacity reached")
    texts = _message_texts(body)
    sources = _coverage(book, texts)
    prior_inclusion = None
    if book.prior_read is not None:
        prior_inclusion = ("exact_unique" if sum(text.count(book.prior_read) for text in texts) == 1
                           else "unproved")
    digest = _digest(body) if body is not None else None
    if not verified_loopback:
        from core.egress.gate import EgressRequest, decide_egress
        from core.egress.provenance import ProvenancedText

        # No reviewed classification/grant for this automatic route. Reuse
        # the existing conservative egress ruling; no frontier invocation is
        # routed through this automatic-model preflight.
        segments = [span for root in sources for span in ProvenancedText.from_raw_conservative(
            book.actions[root]["raw"], source_ref=root).to_egress_segments()]
        if book.prior_read is not None:
            segments.extend(ProvenancedText.from_raw_conservative(
                book.prior_read, source_ref=_digest(book.prior_read.encode())).to_egress_segments())
        decision = decide_egress(EgressRequest("cloud_model_inference", route, segments,
                                               "linux_information_flow", "ordinary-sampled-turn"))
        book.wires.append(Wire(stage, route, "held", sources, digest,
                               reasons=tuple(decision.reason_codes), prior_inclusion=prior_inclusion))
        raise FlowBoundary("automatic Linux observation destination unverified")
    ticket = Wire(stage, route, "permitted", sources, digest, prior_inclusion=prior_inclusion,
                  inspection_included=inspection_included)
    if inspection_included:
        book.inspection_wire = ticket
    book.wires.append(ticket)
    return ticket


def prepare_wire(url, body, *, inspection_token=None):
    book, stage = _ACTIVE.get()
    local = exact_loopback_route(url)
    note_planner_readiness(route=local)
    inspection_included = False
    if inspection_token is not None:
        grant = book.inspection_grant if book is not None else None
        if grant is None or grant[0] is not inspection_token:
            raise FlowBoundary("native inspection expansion unproved")
        # Consume before validation. A failed grant cannot be replayed.
        book.inspection_grant = None
        if (not local or stage != "planner" or not book.scoped or book.inspection_wire is not None
                or book.inspection_recorder_route or not _inspection_current(book)
                or (url, _digest(body)) != grant[1:]
                or _inspection_hits(body, book.inspection_offer[1]) != 1):
            raise FlowBoundary("native inspection request no longer admitted")
        inspection_included = True
    elif book is not None and book.inspection_offer is not None:
        if _inspection_hits(body, book.inspection_offer[1]):
            raise FlowBoundary("native inspection expansion unproved")
    if book is not None and book.scoped:
        if book.prior_read is not None and book._previous() != book.prior_read:
            raise FlowBoundary("earlier receipt owner scope changed before wire preparation")
        return _wire(book, stage, "loopback" if local else "unverified_socket", body, local,
                     inspection_included=inspection_included)
    return None


def unproved_route(route):
    book, stage = _ACTIVE.get()
    if route in ("ordinary_other_backend", "ordinary_streaming", "direct_model_client",
                 "generate_client", "alternate_gateway_recorder"):
        # A selected alternate path is observed; invocation/response may still be held.
        note_planner_readiness(route=False)
    if book is not None and book.scoped:
        _wire(book, stage, route, None, False)


def _verified_basis(book, frame, basis):
    for row in basis:
        kind = row["kind"]
        if not kind.startswith(_PREFIX):
            continue
        root = kind[len(_PREFIX):]
        source = book.actions.get(root) if book is not None else None
        if (source and source["accepted"] and source["source_sha256"] == row["source_sha256"] == row["sha256"]
                and any(ticket.wire_sha256 == frame and ticket.delivered(root) for ticket in book.wires)):
            yield root


def notebook_ready(frame, basis):
    book, _ = _ACTIVE.get()
    expected = {row["kind"][len(_PREFIX):] for row in basis if row["kind"].startswith(_PREFIX)}
    return expected == set(_verified_basis(book, frame, basis))


def notebook_append(frame, record_id, basis, operation):
    """Invoked only after the existing notebook append has returned."""
    book, _ = _ACTIVE.get()
    if book is None or not _hash(frame) or not _hash(record_id) or operation not in ("observe", "retain", "revise"):
        return False
    confirmed = tuple(_verified_basis(book, frame, basis))
    for root in confirmed:
        book.retained.setdefault(root, {"operation": operation, "record_id": record_id, "wire_sha256": frame})
    return bool(confirmed)
