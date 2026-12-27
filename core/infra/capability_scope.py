"""Decision 20 card targets. Scope follows the manual and the actual stores.

Stable resource names group repeated proposals. Content digests separately
bind the approval to the reviewed definition and draft, even across upserts.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from contextvars import ContextVar
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from core.infra import capability_acquisition_queue as queue
from core.infra import capability_integration_plans as plans
from core.infra.capability_manual import CapabilityManualError, load_capability, validate_capability

CARD_ACTIONS = frozenset({"capability.acquire", "integration.review_plan"})
_ACQUISITION_KEYS = frozenset({
    "capability_id", "source", "manual_source_path", "acquisition", "proposal_id",
    "fetch_mapping", "requires_external_http",
})
_ROOT = Path(__file__).resolve().parents[2]


# The S7 envelope builder and action handler receive signed action data.
# Carry the pipeline's trusted store separately, never as a tool argument.
_review_cards = ContextVar("review_cards", default=None)


@contextmanager
def review_card_source(store):
    token = _review_cards.set(getattr(store, "db_path", None))
    try:
        yield
    finally:
        _review_cards.reset(token)


def origin_store_path(cards_path=None):
    from core.decision.pending_cards import DEFAULT_DB_PATH

    return Path(cards_path or _review_cards.get() or DEFAULT_DB_PATH).resolve(strict=True)


def _required(params, *names):
    for name in names:
        value = params.get(name)
        if type(value) is not str or not value.strip():
            raise ValueError(f"missing capability field: {name}")


def _manual(params):
    _required(params, "capability_id", "manual_source_path", "acquisition", "proposal_id")
    cid = params["capability_id"]
    if params.get("source") != "manual" or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", cid):
        raise ValueError("invalid capability source")
    relative = f"docs/maez_manual/{cid}.md"
    path = _ROOT / relative
    if (params["manual_source_path"] not in (relative, str(path))
            or path.resolve(strict=True) != path or not path.is_file()):
        raise ValueError("invalid capability manual path")
    entry = load_capability(path)
    if (entry.capability_id != cid or entry.acquisition != params["acquisition"]
            or entry.covenant.consent_card_required is not True or entry.status == "deprecated"
            or any(i.severity == "error" for i in validate_capability(entry, repo_root=_ROOT))):
        raise ValueError("invalid capability manual definition")
    for filename in entry.implementation_files:
        target = _ROOT / filename
        if (Path(filename).is_absolute() or target.resolve(strict=True) != target
                or not target.is_file()):
            raise ValueError("invalid capability implementation path")
    mapping = entry.raw_front_matter.get("fetch_mapping")
    if (mapping is not None or entry.raw_front_matter.get("requires_external_http")
            or "fetch_mapping" in params or "requires_external_http" in params):
        if (not mapping or params.get("requires_external_http") is not True
                or params.get("fetch_mapping") != mapping
                or params["fetch_mapping"].get("class_exists") is not True):
            raise ValueError("capability fetch mapping mismatch")
    if mapping is not None:
        from core.egress.external_fetch import build_fetch_registry

        registered = build_fetch_registry().require_fetch_type(mapping["fetch_type"])
        if (mapping.get("class_exists") is not True or not isinstance(mapping.get("destination_family"), str)
                or not mapping["destination_family"].strip()
                or mapping.get("threat_model_class") != registered.threat_model_class
                or mapping.get("result_origin_class") != registered.result_origin_class):
            raise ValueError("invalid declared fetch mapping")
    return relative, hashlib.sha256(path.read_bytes()).hexdigest(), entry


def read_origin(db, request_id, *, attached=False):
    # Read the same evidence on the caller's connection at both checkpoints.
    schema = "origins" if attached else "main"
    return db.execute(f"""
        SELECT request_id, acquisition_queue_id, params_json, reason, state_hash, resolved_at, executed_at, resolved_via
        FROM {schema}.pending_cards
        WHERE request_id=? AND action='capability.acquire' AND status='done'
          AND execution_success=1 AND resolved_at IS NOT NULL AND executed_at IS NOT NULL
          AND resolved_via IN ('founder_webauthn_capability_card', 'self_mod_dialog')
    """, (request_id,)).fetchone()


def review_scope(params, intent, row, *, queue_path, plans_path, cards_path, origin):
    """Check the same queue, origin and draft facts at signing and under the write lock."""
    from core.governance.operator_user_boundary import canonical_hash
    from core.decision.pending_cards import compute_state_hash
    from core.infra.capability_integration_planner import matches_manual_draft

    qid, cid = params["queue_id"], params["capability_id"]
    if (not intent or intent["id"] != qid or intent["status"] != "queued"
            or intent["capability_id"] != cid):
        raise ValueError("integration review requires matching queued intent")
    _required(intent, "card_request_id", "proposal_id", "payload_json")
    payload = json.loads(intent["payload_json"])
    if (not isinstance(payload, dict)
            or payload.keys() - _ACQUISITION_KEYS - {"card_request_id", "reason"}
            or any(payload.get(k) != intent[k] for k in (
                "capability_id", "card_request_id", "proposal_id", "acquisition", "source", "reason"))):
        raise ValueError("acquisition payload disagrees with queued intent")
    relative, digest, entry = _manual(payload)
    queue_hash = canonical_hash(str(queue_path.resolve()))
    acquisition = {k: v for k, v in payload.items() if k in _ACQUISITION_KEYS}
    if (not origin or origin["request_id"] != intent["card_request_id"]
            or origin["acquisition_queue_id"] != qid or origin["reason"] != intent["reason"]
            or canonical_hash(json.loads(origin["params_json"])) != canonical_hash(acquisition)
            or origin["state_hash"] != compute_state_hash({"queue": queue_hash, "manual_digest": digest})):
        raise ValueError("review requires a matching executed acquisition card")
    # Queue columns store an absolute path even for a relative signed input.
    if intent["manual_source_path"] != str(_ROOT / relative):
        raise ValueError("queued manual changed")
    if (not row or row["plan_status"] != "draft" or row["plan_id"] != params["plan_id"]
            or row["queue_id"] != qid or row["capability_id"] != cid):
        raise ValueError("integration review requires matching draft")
    plan = row["plan_json"]
    if (not matches_manual_draft(plan, row=intent, entry=entry)
            or plan["plan_id"] != row["plan_id"]
            or not row["created_at"] <= plan["created_at"] <= row["updated_at"]):
        raise ValueError("integration draft diverges from intent")
    return relative, {
        "manual_digest": digest, "plan_digest": canonical_hash(plan),
        "intent_digest": canonical_hash(intent), "queue": queue_hash,
        "cards": canonical_hash(str(cards_path)), "origin_digest": canonical_hash(dict(origin)),
        "plans": canonical_hash(str(plans_path.resolve())),
    }


def card_scope(action, params, *, cards_path=None):
    """Return stable affected refs and current preconditions or refuse."""
    from core.governance.operator_user_boundary import canonical_hash

    try:
        if action == "capability.acquire":
            if params.keys() - _ACQUISITION_KEYS:
                raise ValueError("unexpected acquisition parameter")
            relative, digest, _ = _manual(params)
            target = "memory/capability_acquisition_queue.db"
            state = {"queue": canonical_hash(str(queue._default_queue_path().resolve())),
                     "manual_digest": digest}
        elif action == "integration.review_plan":
            if set(params) != {"capability_id", "queue_id", "plan_id"}:
                raise ValueError("invalid integration review parameters")
            _required(params, "queue_id", "capability_id", "plan_id")
            qid = params["queue_id"]
            if not re.fullmatch(r"acq-[0-9a-f]{12}", qid) or not re.fullmatch(
                    r"plan-[0-9a-f]{12}", params["plan_id"]):
                raise ValueError("malformed integration target")
            intents = queue.AcquisitionQueue()
            store = plans.IntegrationPlanStore()
            intent = intents.get(qid)
            if not intent:
                raise ValueError("missing acquisition intent")
            cards_path = origin_store_path(cards_path)
            with closing(sqlite3.connect(cards_path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                origin = read_origin(db, intent["card_request_id"])
            relative, state = review_scope(
                params, intent, store.get_by_queue_id(qid),
                queue_path=intents.db_path, plans_path=store.db_path,
                cards_path=cards_path, origin=origin,
            )
            target = "memory/capability_integration_plans.db"
        else:
            raise ValueError("unknown capability card")
        return ("file:" + relative, "file:" + target), state
    except (OSError, sqlite3.Error, CapabilityManualError, TypeError, AttributeError, KeyError) as exc:
        raise ValueError("cannot validate capability scope") from exc
