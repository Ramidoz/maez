"""D19/D20 and S7. Real stores, simulated founder, no device or service."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.decision.decision_pipeline import DecisionPipeline
from core.decision.pending_cards import PendingCardStore, CardStoreError
from core.governance import operator_user_boundary as s7
from core.infra import capability_acquisition_queue as queue
from core.infra import capability_integration_plans as plans
from core.infra.capability_gap_matcher import match_gap
from core.infra.capability_manual import load_manual
from core.infra.capability_orchestrator import orchestrate_from_felt_limitation
from tests.test_deliberate_web_search import engine as engine

CAP = "public-web-search"
GAP = "public web search cannot distinguish zero results from a broken search provider"
ACQUIRE = "capability.acquire"
REVIEW = "integration.review_plan"
ROOT = Path(__file__).resolve().parents[1]


def acquisition(cid=CAP, method="external-service"):
    return dict(capability_id=cid, manual_source_path=f"docs/maez_manual/{cid}.md",
                source="manual", acquisition=method, proposal_id="prop-one",
                requires_external_http=True, fetch_mapping=load_manual().find_by_id(cid).raw_front_matter["fetch_mapping"])


@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "_DEFAULT_QUEUE_PATH", tmp_path / "queue.db")
    monkeypatch.setenv("MAEZ_CAPABILITY_PLANS_DB", str(tmp_path / "plans.db"))
    return PendingCardStore(tmp_path / "cards.db"), queue.AcquisitionQueue(), plans.IntegrationPlanStore()


def test_public_manual_matches_and_generates_authorizable_card(stores):
    manual = load_manual()
    assert not manual.errors and not manual.warnings
    assert len(manual.entries) >= 4
    assert manual.find_by_id(CAP).covenant.consent_card_required is True
    assert match_gap(GAP, manual=manual)[0].capability_id == CAP
    cards, *_ = stores
    result = orchestrate_from_felt_limitation(GAP, pending_card_store=cards, limit=1,
        hardware={"vram_available_mb": 32000, "current_context_window": 32000})
    assert len(result.cards_created) == 1, result
    card = cards.get(result.cards_created[0])
    assert card.params["fetch_mapping"]["fetch_type"] == "tavily_search"
    assert "$20" in card.proposed_action_summary
    assert card.params["capability_id"] == CAP
    env = DecisionPipeline.__new__(DecisionPipeline)._s7_request_envelope_for_card(card)
    assert env.derived_aggregation_group.startswith("s7agg_")


def test_resource_groups_are_stable_and_derived_not_proposal_ids(stores):
    cards, intents, drafts = stores
    pipe = DecisionPipeline.__new__(DecisionPipeline)
    groups = []
    for prop in ("prop-a", "prop-b"):
        card = cards.create_card(action=ACQUIRE, params=dict(acquisition(), proposal_id=prop))
        env = pipe._s7_request_envelope_for_card(card)
        assert "file:docs/maez_manual/public-web-search.md" in env.affected_refs
        assert "file:memory/capability_acquisition_queue.db" in env.affected_refs
        groups.append(env.derived_aggregation_group)
    assert groups[0] == groups[1]
    queue.handle_capability_acquire(dict(acquisition(), card_request_id="test-origin"))
    plan_id, = plans.poll_and_plan(queue=intents, plans=drafts)
    review = dict(plan_id=plan_id, queue_id=intents.list_all()[0]["id"], capability_id=CAP)
    card = cards.create_card(action=REVIEW, params=review)
    env = pipe._s7_request_envelope_for_card(card)
    assert "file:memory/capability_integration_plans.db" in env.affected_refs
    assert env.derived_work_class == "capability_acquisition"
    assert env.derived_aggregation_group and env.derived_aggregation_group != groups[0]
    for key in review:
        with pytest.raises(ValueError):
            s7.derive_affected_refs(action=REVIEW, params=dict(review, **{key: "forged"}))
    drafts.upsert(queue_id=review["queue_id"], capability_id=CAP, plan_status="draft",
                  plan_json={**drafts.list_all()[0]["plan_json"], "summary": "changed"})
    assert not pipe._s7_card_precondition_fresh(card)


@pytest.mark.parametrize("bad", [
    {"capability_id": "unknown"}, {"manual_source_path": ""}, {"source": "field"},
    {"manual_source_path": "/tmp/docs/maez_manual/public-web-search.md"},
    {"manual_source_path": "docs/maez_manual/../maez_manual/public-web-search.md"},
    {"manual_source_path": "docs/maez_manual/recursive-context-engine.md"},
    {"acquisition": "self-dev"}, {"proposal_id": ""}, {"queue_path": "/tmp/forged"},
    {"requires_external_http": True, "fetch_mapping": None}, {"requires_external_http": False},
    {"path": "elsewhere"}, {"target": "anything"}, {"fetch_mapping": {}},
])
def test_bad_acquisition_fails_before_card_and_cannot_borrow_scope(stores, bad):
    cards, *_ = stores
    params = dict(acquisition(), **bad)
    with pytest.raises((CardStoreError, ValueError)):
        cards.create_card(action=ACQUIRE, params=params)
    assert not cards.list_open_by_action(ACQUIRE)
    with pytest.raises(ValueError):
        s7.derive_affected_refs(action=ACQUIRE, params=params)


def test_scope_requires_a_real_draft_and_plain_approval_cannot_authorize(stores):
    cards, intents, drafts = stores
    with pytest.raises((CardStoreError, ValueError)):
        cards.create_card(action=REVIEW, params=dict(capability_id=CAP, plan_id="x", queue_id="y"))
    card = cards.create_card(action=ACQUIRE, params=acquisition())
    with pytest.raises(CardStoreError):
        cards.approve(card.request_id, user_id="owner", via="yes")
    assert not intents.list_all() and not drafts.list_all()


def test_founder_ceremony_to_real_queue_then_plan_once(stores, engine, monkeypatch, tmp_path):
    from core.audit_log import AuditLog
    from core.governance.s7_guarded_execution import S7SemanticReaderAttemptEvidence
    from daemon import maez_daemon as md
    from tests import test_s7_1_daemon_internal_channel as fixture
    from tests.s7_store_fixture import bootstrap_with_authorization

    cards, intents, drafts = stores
    pipe = DecisionPipeline(action_engine=engine, card_store=cards, audit_log=AuditLog(tmp_path/"audit.db"))
    monkeypatch.setattr(pipe, "_will_i_check", lambda *a, **kw: None)
    pipe._s7_voice_raw_response_for_card = lambda *a: "I have no objection."
    pipe._s7_semantic_reader_attempt_for_voice_response = lambda *a: S7SemanticReaderAttemptEvidence.reviewed_v1()
    daemon = md.MaezDaemon.__new__(md.MaezDaemon)
    daemon._health_server = None
    daemon.telegram = SimpleNamespace(_get_pipeline=lambda: pipe)
    helper = fixture.S71DaemonInternalChannelTests()
    root = tmp_path / "s7"
    store = bootstrap_with_authorization(root)
    for kind in ("primary", "backup"):
        store.store_credential(helper._credential_record("cred-" + kind, kind=kind))
    monkeypatch.setenv("S7_LIVE_WEBAUTHN_CEREMONY", "1")
    monkeypatch.setenv("S7_INTERNAL_CHANNEL_TOKEN", "test-channel-secret")
    monkeypatch.setenv("S7_WEBAUTHN_STORE_ROOT", str(root))
    signatures = iter((1, 2))

    class Verifier(fixture._RouteAuthenticationVerifier):
        def verify_authentication_response(self, **kwargs):
            return dict(super().verify_authentication_response(**kwargs), sign_count=next(signatures))

    monkeypatch.setattr(md, "S7ProductionWebAuthnVerifier", Verifier)
    client = helper._client_for_daemon(daemon)
    client.environ_base["HTTP_" + md._OWNER_AUTHENTICATED_HEADER.upper().replace("-", "_")] = "1"

    def authorize(card):
        rid = card.request_id
        route = f"/internal/s7/cards/{rid}/execute"
        headers = {md.S7_INTERNAL_CHANNEL_HEADER: "test-channel-secret"}
        assert client.post(route, headers=headers, json={}).status_code == 400
        begin, finish = helper._mint_self_mod_artifact(client=client, daemon=daemon,
                                                       store=store, request_id=rid)
        visible = begin.get_json()["signed_statement"]["text"]
        assert CAP in visible
        if card.action == REVIEW:
            assert card.params["plan_id"] in visible and card.params["queue_id"] in visible
        proof = {"session_binding": "session-auth", "authorization_credential_ref": "cred-primary",
                 "authorization_challenge_id": begin.get_json()["challenge_id"],
                 "s7_authorization_artifact_id": finish.get_json()["artifact_id"]}
        executed = client.post(route, headers=headers, json=proof)
        assert executed.status_code == 200, executed.get_json()
        assert client.post(route, headers=headers, json=proof).status_code != 200

    proposal = orchestrate_from_felt_limitation(GAP, pending_card_store=cards, limit=1,
        hardware={"vram_available_mb": 32000, "current_context_window": 32000})
    card = cards.get(proposal.cards_created[0])
    assert card.params["capability_id"] == CAP
    authorize(card)
    row, = intents.list_all()
    assert row["card_request_id"] == card.request_id and row["proposal_id"] == card.params["proposal_id"]
    plan_id, = plans.poll_and_plan(queue=intents, plans=drafts)
    review = cards.create_card(action=REVIEW, params=dict(plan_id=plan_id,
                               queue_id=row["id"], capability_id=CAP))
    authorize(review)
    assert drafts.list_all()[0]["plan_status"] == "plan_approved"
    audits = pipe.audit_log.recent()
    assert len(audits) == 2
    for approved in (card, review):
        audit, = [a for a in audits if a["action"] == approved.action]
        assert approved.request_id in audit["params_json"]
        assert audit["decision"] == "UNKNOWN" and audit["outcome"] == "approved_and_ran"


def test_last_instant_draft_substitution_is_refused(stores, engine):
    cards, intents, drafts = stores
    queue.handle_capability_acquire(dict(acquisition(), card_request_id="test-origin"))
    pid, = plans.poll_and_plan(queue=intents, plans=drafts)
    row, = drafts.list_all()
    card = cards.create_card(action=REVIEW, params=dict(plan_id=pid, queue_id=row["queue_id"], capability_id=CAP))
    approved = DecisionPipeline._execution_params_for_card(card)
    drafts.upsert(queue_id=row["queue_id"], capability_id=CAP, plan_status="draft",
                  plan_json={**row["plan_json"], "summary": "substitution"})
    with pytest.raises(ValueError):
        engine._do_integration_review_plan(**approved)
    assert drafts.list_all()[0]["plan_status"] == "draft"


def test_identical_reader_evidence_never_overwrites_different_content(tmp_path):
    import sqlite3
    from core.governance.s7_guarded_execution import (
        S7SemanticReaderAttemptStore, S7SemanticReaderAttemptEvidence,
    )
    path = tmp_path / "voice.db"
    store = S7SemanticReaderAttemptStore(path)
    attempt = S7SemanticReaderAttemptEvidence.reviewed_v1()
    store.put(attempt)
    store.put(attempt)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE s7_semantic_reader_attempts SET semantic_reader_provider='changed'")
    with pytest.raises(ValueError):
        store.put(attempt)


def test_acquisition_from_other_working_directory(stores, tmp_path, monkeypatch):
    _, intents, drafts = stores
    monkeypatch.chdir(tmp_path)
    queue.handle_capability_acquire(dict(acquisition(), card_request_id="test-origin"))
    assert len(plans.poll_and_plan(queue=intents, plans=drafts)) == 1


@pytest.mark.parametrize("lane,decision", [("3", None), ("2", "ESCALATE"), ("2", "DENY")])
def test_direct_capability_path_excludes_denials_and_linked_dialogs(stores, lane, decision):
    from dataclasses import replace
    cards, *_ = stores
    card = cards.create_card(action=ACQUIRE, params=acquisition())
    assert DecisionPipeline.direct_s7_intent(card)
    assert not DecisionPipeline.direct_s7_intent(replace(card, lane=lane, audit_decision=decision))


def test_integer_replacement_for_declared_boolean_is_refused(stores):
    cards, *_ = stores
    definition = load_manual().find_by_id(CAP).raw_front_matter["fetch_mapping"]
    params = dict(acquisition(), requires_external_http=True, fetch_mapping=dict(definition, class_exists=1))
    with pytest.raises(CardStoreError):
        cards.create_card(action=ACQUIRE, params=params)


@pytest.mark.parametrize("change", ["no_consent", "symlink", "outside_implementation"])
def test_manual_definition_is_validated_before_issuance(stores, tmp_path, monkeypatch, change):
    from core.infra import capability_scope
    cards, *_ = stores
    monkeypatch.setattr(capability_scope, "_ROOT", tmp_path)
    path = tmp_path / acquisition()["manual_source_path"]
    path.parent.mkdir(parents=True)
    source = ROOT / acquisition()["manual_source_path"]
    if change == "symlink":
        path.symlink_to(source)
    else:
        text = source.read_text()
        for rel in load_manual().find_by_id(CAP).implementation_files:
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / rel).touch()
        if change == "no_consent":
            text = text.replace("consent-card-required: true", "consent-card-required: false")
        else:
            text = text.replace("  - skills/web_search.py", "  - " + str(ROOT / "skills/web_search.py"))
        path.write_text(text)
    with pytest.raises(CardStoreError):
        cards.create_card(action=ACQUIRE, params=acquisition())


@pytest.mark.parametrize("bad", [{"proposed_files": ["/outside"]}, {"required_consents": []}])
def test_plan_target_must_match_manual_before_card(stores, bad):
    cards, intents, drafts = stores
    queue.handle_capability_acquire(dict(acquisition(), card_request_id="test-origin"))
    pid, = plans.poll_and_plan(queue=intents, plans=drafts)
    row, = drafts.list_all()
    drafts.upsert(queue_id=row["queue_id"], capability_id=CAP, plan_status="draft",
                  plan_json={**row["plan_json"], **bad})
    with pytest.raises(CardStoreError):
        cards.create_card(action=REVIEW, params=dict(plan_id=pid, queue_id=row["queue_id"], capability_id=CAP))


def _review_fixture(stores):
    cards, intents, drafts = stores
    origin = cards.create_card(action=ACQUIRE, params=acquisition())
    queue.handle_capability_acquire(DecisionPipeline._execution_params_for_card(origin))
    pid, = plans.poll_and_plan(queue=intents, plans=drafts)
    row, = intents.list_all()
    return dict(plan_id=pid, queue_id=row["id"], capability_id=CAP)


def _alter_intent(intents, change):
    import json
    row, = intents.list_all()
    if change == "cancel":
        intents.transition(row["id"], "cancelled")
        return
    with intents._connect() as db:
        if change in ("capability_id", "manual_source_path", "card_request_id", "proposal_id"):
            db.execute(f"UPDATE acquisition_queue SET {change}='tampered'")
            return
        payload = json.loads(row["payload_json"])
        if change == "mapping":
            payload["fetch_mapping"]["destination_family"] = "elsewhere.test"
        elif change == "omission":
            del payload["fetch_mapping"], payload["requires_external_http"]
        elif change == "extra":
            payload["queue_path"] = "another.db"
        elif change == "payload_card":
            payload["card_request_id"] = "another-card"
        elif change == "payload_path":
            payload["manual_source_path"] = "/tmp/forged.md"
        elif change == "payload_proposal":
            payload["proposal_id"] = "another-proposal"
        db.execute("UPDATE acquisition_queue SET payload_json=?", (json.dumps(payload),))


@pytest.mark.parametrize("change", ["cancel", "capability_id", "manual_source_path", "card_request_id",
                                    "proposal_id", "mapping", "omission", "payload_card", "payload_path",
                                    "payload_proposal"])
def test_final_transition_rechecks_queue_after_last_s7_check(stores, engine, change):
    cards, intents, drafts = stores
    card = cards.create_card(action=REVIEW, params=_review_fixture(stores))
    signed = DecisionPipeline._execution_params_for_card(card)
    assert DecisionPipeline.__new__(DecisionPipeline)._s7_card_precondition_fresh(card)
    _alter_intent(intents, change)
    with pytest.raises(ValueError):
        engine._do_integration_review_plan(**signed)
    assert drafts.list_all()[0]["plan_status"] == "draft"


@pytest.mark.parametrize("change", ["extra", "mapping", "omission", "payload_card", "payload_path", "payload_proposal"])
def test_review_scope_checks_origin_payload(stores, change):
    cards, intents, _ = stores
    params = _review_fixture(stores)
    _alter_intent(intents, change)
    with pytest.raises(CardStoreError):
        cards.create_card(action=REVIEW, params=params)


@pytest.mark.parametrize("change", [
    {"created_at": None}, {"created_at": 1}, {"created_at": 1e12},
    {"plan_id": ""}, {"plan_id": "plan-ffffffffffff"}, {"needs_field_search": 0},
])
def test_review_scope_checks_typed_draft_metadata(stores, change):
    cards, _, drafts = stores
    params = _review_fixture(stores)
    row, = drafts.list_all()
    drafts.upsert(queue_id=params["queue_id"], capability_id=CAP, plan_status="draft",
                  plan_json={**row["plan_json"], **change})
    with pytest.raises(CardStoreError):
        cards.create_card(action=REVIEW, params=params)


def test_acquisition_requires_declared_http_fields(stores):
    params = acquisition()
    params.pop("fetch_mapping", None)
    params.pop("requires_external_http", None)
    with pytest.raises(CardStoreError):
        stores[0].create_card(action=ACQUIRE, params=params)


def test_review_requires_an_originating_card_even_if_draft_agrees(stores):
    cards, intents, drafts = stores
    queue.handle_capability_acquire(acquisition())
    pid, = plans.poll_and_plan(queue=intents, plans=drafts)
    with pytest.raises(CardStoreError):
        cards.create_card(action=REVIEW, params=dict(plan_id=pid, queue_id=intents.list_all()[0]["id"], capability_id=CAP))


def test_final_approval_holds_queue_write_lock_during_validation(stores, engine, monkeypatch):
    import sqlite3
    from core.infra import capability_integration_planner as planner
    cards, intents, drafts = stores
    card = cards.create_card(action=REVIEW, params=_review_fixture(stores))
    checked = []
    verify = planner.matches_manual_draft

    def check(*args, **kwargs):
        with sqlite3.connect(intents.db_path, timeout=0) as competitor:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                competitor.execute("UPDATE acquisition_queue SET status='cancelled'")
        checked.append(True)
        return verify(*args, **kwargs)

    monkeypatch.setattr(planner, "matches_manual_draft", check)
    engine._do_integration_review_plan(**DecisionPipeline._execution_params_for_card(card))
    assert checked and drafts.list_all()[0]["plan_status"] == "plan_approved"


def test_final_transition_rechecks_rejected_draft(stores, engine):
    cards, _, drafts = stores
    params = _review_fixture(stores)
    signed = DecisionPipeline._execution_params_for_card(cards.create_card(action=REVIEW, params=params))
    row, = drafts.list_all()
    drafts.upsert(queue_id=params["queue_id"], capability_id=CAP,
                  plan_status="plan_rejected", plan_json=row["plan_json"])
    with pytest.raises(ValueError):
        engine._do_integration_review_plan(**signed)
    assert drafts.list_all()[0]["plan_status"] == "plan_rejected"
