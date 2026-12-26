"""TEST_ONLY. Fictional trips. No live accounts, inference, or birth assertions."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
from uuid import uuid4

import pytest

from core.cognition.capability_discovery import dispatch_selected
from core.memory.episodes import EpisodeStore
from core.memory.lived_recall import build_lived_recall_brief
from core.memory.recall_provenance import label_external_recall
from core.memory.relationship_graph import RelationshipGraph
from core.memory.temporal_anchor_recall import build_temporal_anchor_recall_brief
from memory import memory_manager

FLAG = "MAEZ_TEMPORAL_RECALL_GROUNDING"
PLAN = "We still need to book the Alder ferry for Friday. I might borrow the saffron camper."
LATER = "We still need to book the Alder ferry for Sunday instead. The camper went back."
ASK = "What did we decide about the Alder ferry?"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    # ActionEngine initializes its trackers and log handlers at import.
    for key in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CONFIG", "MAEZ_CACHE", "HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("MAEZ_EXECUTION_RECEIPTS_LOG", str(tmp_path / "receipts.jsonl"))
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("MAEZ_OWNER_TIMEZONE", "America/Chicago")
    monkeypatch.setenv("MAEZ_LEDGER_DB_PATH", str(tmp_path / "ledger.db"))
    for key in ("MAEZ_ENTITY_EXPANSION", "MAEZ_NARRATIVE_SPINE", "MAEZ_PLASTIC_BODY_ENABLED"):
        monkeypatch.setenv(key, "0")
    monkeypatch.setattr(memory_manager, "BASE_DB", tmp_path / "db")
    from memory.quality_tracker import QualityTracker

    # This dependency can already be cached with a different constructor default.
    with monkeypatch.context() as mp:
        mp.setattr(QualityTracker.__init__, "__defaults__", (str(tmp_path / "quality.db"),))
        from core.actions import action_engine as actions

    monkeypatch.setattr(actions, "_quality_tracker", QualityTracker(str(tmp_path / "quality.db")))
    monkeypatch.setattr(actions, "_trust_tracker", actions.ActionTrustTracker(str(tmp_path / "trust.db")))
    monkeypatch.setattr(actions, "action_logger", logging.Logger("life03"))
    monkeypatch.setattr(actions, "PENDING_FILE", tmp_path / "pending.json")
    monkeypatch.setattr(actions, "BACKUP_DIR", tmp_path / "backups")


def outside_turn():
    from core.actions.action_engine import remember_turn_context

    return remember_turn_context(saw_external_web=True)


@contextmanager
def conversation():
    """Real collections, writer and selectors. No production constructor or model."""
    from chromadb.api.types import EmbeddingFunction
    from core.actions.action_engine import ActionEngine

    class FixedVector(EmbeddingFunction):
        def __init__(self):
            pass

        def __call__(self, input):
            return [[1.0, 0.0] for _ in input]

        @staticmethod
        def name():
            return "life03-test-only"

        def get_config(self):
            return {}

        @staticmethod
        def build_from_config(config):
            return FixedVector()

    mm = memory_manager.MemoryManager.__new__(memory_manager.MemoryManager)
    mm._core_client = memory_manager._make_client("core")
    try:
        for tier in ("core", "daily", "raw"):
            collection = mm._core_client.get_or_create_collection(
                name=tier, embedding_function=FixedVector(),
            )
            setattr(mm, tier, collection)
        yield ActionEngine(memory=mm)
    finally:
        mm.close()


def remember(engine, text, **params):
    result = dispatch_selected(
        engine, "remember_fact", {"fact": text, "category": "trip", **params}, mode="owner",
    )
    assert result.success, result.error
    row, = [r for r in engine.memory.get_all_core() if r["content"] == "[trip] " + text]
    assert row["id"] in result.output
    return row


def stores(root):
    return EpisodeStore(root / "episodes.db"), RelationshipGraph(root / "graph.db")


def reflect(engine, root):
    from scripts.memory_reflection import nightly_lived_memory as nightly

    episodes, graph = stores(root)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(FLAG, "0")  # pre-existing nightly projections can outlive the writer
        mp.setattr(memory_manager, "MemoryManager", lambda: engine.memory)
        mp.setattr(nightly, "_REPO_ROOT", root)
        report = nightly.run_reflection(
            nightly._load_memories_from_chroma(), episode_store=episodes, graph=graph,
        )
    assert report.extraction_errors == 0
    return episodes.list_active()


def test_cold_changed_plan_uses_full_revision_ids_and_preserves_history(tmp_path):
    with conversation() as first:
        old = remember(first, PLAN)
        old_ep, = reflect(first, tmp_path)
        assert old_ep["source_memory_ids"] == [old["id"]]
    with conversation() as second:
        new = remember(second, LATER, action="revise", supersedes_id=old["id"])
        assert new["metadata"]["supersedes"] == old["id"]
        assert new["metadata"]["provenance_source"] == "introspection"
        assert new["metadata"]["trust_tier"] == "lived"
        assert len(reflect(second, tmp_path)) == 2
    with conversation() as fresh:
        archive = {r["id"]: r for r in fresh.memory.get_all_core()}
        assert archive[old["id"]]["content"] == old["content"]
        assert archive[old["id"]]["metadata"]["superseded_by"] == new["id"]
        recalled = label_external_recall(fresh.memory.recall_for_telegram(ASK))
        block, receipt = fresh.memory.format_for_prompt_with_receipt(recalled)
        assert receipt["delivered_ids"] == [new["id"]]
        assert 'author="maez_self_note"' in block and LATER in block and PLAN not in block
        listed = fresh.remember_fact(action="list").output
        assert LATER in listed and PLAN not in listed
        assert new["metadata"]["timestamp"] in listed
        assert f"supersedes={old['id']}" in listed
        assert "still_current=unknown" in listed


@pytest.mark.parametrize("action,target", [("revise", ""), ("supersede", "  "), ("revise", None), ("remember", "  ")])
def test_revision_requires_an_explicit_target(action, target):
    with conversation() as engine:
        old = remember(engine, PLAN)
        result = engine.remember_fact(action=action, supersedes_id=target, fact=LATER)
        assert not result.success and "supersedes_id" in result.error
        assert engine.memory.get_all_core() == [old]


def test_external_source_cannot_be_revised_into_lived_after_reopen():
    with conversation() as first, outside_turn():
        outside = remember(first, PLAN)
        assert outside["metadata"]["trust_tier"] == "untrusted"
    with conversation() as fresh:
        assert PLAN not in fresh.remember_fact(action="list").output
        result = fresh.remember_fact(fact=LATER, supersedes_id=outside["id"])
        assert not result.success and result.authority_decision == "refused"
        assert fresh.memory.get_all_core() == [outside]


def test_malformed_replacement_cannot_archive_an_existing_note():
    with conversation() as engine:
        row = remember(engine, PLAN)
        for fact in ("  ", {"plan": LATER}, ["Sunday"]):
            result = engine.remember_fact(action="revise", supersedes_id=row["id"], fact=fact)
            assert not result.success
            assert engine.memory.get_all_core() == [row]


def test_duplicate_of_hidden_web_note_does_not_confirm_a_lived_note():
    with conversation() as engine:
        with outside_turn():
            row = remember(engine, PLAN)
        repeated = engine.remember_fact(fact=PLAN)
        assert not repeated.success and "untrusted" in repeated.error
        assert row["id"] not in repeated.error
        assert engine.memory.get_all_core() == [row]


def test_wrong_archived_owner_measurement_and_web_turn_cannot_replace_notes():
    with conversation() as engine:
        old = remember(engine, PLAN)
        new = remember(engine, LATER, supersedes_id=old["id"])
        owner = engine.memory.store_core("I'll decide later.", source="owner_chat_fact")
        tool = engine.memory.store_core(
            "Dock reading", source="maez_remember", provenance_source="tool_observation",
            trust_tier="observed",
        )
        before = engine.memory.get_all_core()
        for target in (old["id"], new["id"][:16], owner, tool):
            result = engine.remember_fact(fact="The ferry sailed.", supersedes_id=target)
            assert not result.success, result.output
        with outside_turn():
            refused = engine.remember_fact(fact="The ferry sailed.", supersedes_id=new["id"])
            assert not refused.success and refused.authority_decision == "refused"
        assert engine.memory.get_all_core() == before


def test_loan_interval_is_half_open_and_past_access_survives(tmp_path):
    episodes, graph = stores(tmp_path)
    with conversation() as first:
        note = remember(first, "I borrowed the saffron camper for the lake trip. It belongs to the boathouse.")
    start = datetime.fromisoformat(note["metadata"]["timestamp"]).replace(microsecond=0) + timedelta(seconds=1)
    end = start + timedelta(days=3)
    source = note["id"]
    ep = episodes.add(
        title="I borrowed the saffron camper for the lake trip.",
        summary="The camper belonged to the boathouse.", participants=[],
        source_kind="core_memory", occurred_at=start.isoformat(), source_memory_ids=[source],
    )
    graph.add_edge(
        subject_id=graph.upsert_node(label="traveller", kind="person"),
        relation="borrowed", object_id=graph.upsert_node(label="saffron camper", kind="vehicle"),
        source_episode_ids=[ep], source_memory_ids=[source],
        valid_from=start.isoformat(), valid_to=end.isoformat(),
    )
    episodes, graph = stores(tmp_path)
    question = "Whose saffron camper is that?"
    with conversation() as fresh:
        core = fresh.memory.recall_for_telegram(question)["core"]
        assert core == [note]

    def ask(at):
        return build_lived_recall_brief(
            question, episode_store=episodes, graph=graph, reference_time=at, core_rows=core,
        )

    assert "— borrowed →" in ask(start)
    assert "— borrowed →" not in ask(end)
    assert "— borrowed →" not in ask(start - timedelta(hours=1))
    assert "I borrowed" in ask(end) and "still_current=unknown" in ask(end)
    assert graph.list_active(at_time=start.isoformat())[0]["source_episode_ids"] == [ep]
    assert graph.list_active()[0]["status"] == "active"


def test_retired_or_external_support_is_not_new_evidence(tmp_path):
    episodes, graph = stores(tmp_path)
    then = datetime(2026, 6, 2, 14, tzinfo=timezone.utc)
    ep = episodes.add(
        title="Alder ferry on Friday", summary=PLAN, participants=[], source_kind="telegram_exchange",
        source_memory_ids=["raw-" + uuid4().hex], occurred_at=then.isoformat(),
    )
    graph.add_edge(
        subject_id=graph.upsert_node(label="traveller", kind="person"),
        relation="plans", object_id=graph.upsert_node(label="Alder ferry", kind="trip"),
        source_episode_ids=[ep], source_memory_ids=[], valid_from=then.isoformat(),
    )
    assert episodes.supersede(ep, reason="The route changed, destination undecided.")
    episodes.add(
        title="Alder ferry already arrived", summary="Claim from an outside listing.",
        participants=[], source_kind="external_web", source_memory_ids=["raw-" + uuid4().hex],
        occurred_at=then.isoformat(),
    )
    episodes, graph = stores(tmp_path)
    assert not build_lived_recall_brief(ASK, episode_store=episodes, graph=graph)
    assert episodes.get(ep)["summary"] == PLAN


def test_temporal_window_does_not_make_outside_claim_a_past_event(tmp_path):
    episodes, _ = stores(tmp_path)
    then = datetime(2026, 6, 2, 14, tzinfo=timezone.utc)
    for kind, title in (("external_web", "Already sailed"), ("telegram_exchange", "Plan")):
        episodes.add(
            title=title, summary=PLAN, participants=[], source_kind=kind,
            source_memory_ids=["raw-" + uuid4().hex], occurred_at=then.isoformat(),
        )
    reopened, _ = stores(tmp_path)
    result = build_temporal_anchor_recall_brief(
        "What did we talk about yesterday?", episode_store=reopened,
        reference_time=then + timedelta(days=1),
    )
    assert result.item_count == 1
    assert "Already sailed" not in result.brief_text
    assert PLAN in result.brief_text and "still_current=unknown" in result.brief_text
    assert not result.memory_absence_established


def test_unresolved_reflection_is_withheld_in_both_projections(tmp_path):
    with conversation() as engine:
        old = remember(engine, PLAN)
        episode, = reflect(engine, tmp_path)
        remember(engine, LATER, action="supersede", supersedes_id=old["id"])
    episodes, graph = stores(tmp_path)
    assert episodes.get(episode["id"])["status"] == "active"
    at = datetime.fromisoformat(episode["created_at"]) + timedelta(days=1)
    brief = build_lived_recall_brief(ASK, episode_store=episodes, graph=graph, reference_time=at)
    anchor = build_temporal_anchor_recall_brief(
        "What did we plan yesterday?", episode_store=episodes, reference_time=at,
    )
    assert (brief, anchor.evidence_ids) == ("", ())


def test_future_morning_is_not_a_past_event(tmp_path):
    episodes, graph = stores(tmp_path)
    now = datetime(2026, 6, 2, 13, tzinfo=timezone.utc)  # 08:00 local
    episodes.add(
        title="Alder ferry scheduled for eleven.", summary=PLAN, participants=[],
        source_kind="telegram_exchange", occurred_at=(now + timedelta(hours=3)).isoformat(),
        source_memory_ids=["raw-" + uuid4().hex],
    )
    brief = build_lived_recall_brief(ASK, episode_store=episodes, graph=graph, reference_time=now)
    anchor = build_temporal_anchor_recall_brief(
        "What happened this morning?", episode_store=episodes, reference_time=now,
    )
    assert (brief, anchor.evidence_ids) == ("", ())
    assert not anchor.memory_absence_established


def test_temporal_receipt_never_credits_a_clipped_citation(tmp_path):
    episodes, _ = stores(tmp_path)
    when = datetime(2026, 6, 2, 14, tzinfo=timezone.utc)
    for i in range(4):
        episodes.add(
            title="Alder ferry plans", summary=PLAN * 3, participants=[],
            source_kind="telegram_exchange", occurred_at=(when + timedelta(minutes=i)).isoformat(),
            source_memory_ids=["raw-" + uuid4().hex for _ in range(4)],
        )
    result = build_temporal_anchor_recall_brief(
        "What happened yesterday?", episode_store=episodes, reference_time=when + timedelta(days=1),
    )
    assert result.truncated and 0 < result.item_count < 4
    assert len(result.brief_text) <= 1200
    assert all(identifier in result.brief_text for identifier in result.evidence_ids)
    assert len(result.evidence_ids) == 5 * result.item_count


def test_legacy_off_keeps_unchanged_listing_and_unresolved_projection(tmp_path, monkeypatch):
    monkeypatch.delenv(FLAG)
    with conversation() as engine:
        note = remember(engine, PLAN)
        ep, = reflect(engine, tmp_path)
        assert engine.remember_fact(action="list").output == (
            "Active notes and measurements (only self-notes can be revised):\n"
            f"  - {note['id']} [self-note]: [trip] {PLAN}"
        )
    episodes, graph = stores(tmp_path)
    legacy = build_lived_recall_brief(ASK, episode_store=episodes, graph=graph)
    assert ep["id"] in legacy and note["id"] in legacy
    monkeypatch.setenv(FLAG, "maybe")
    assert build_lived_recall_brief(ASK, episode_store=episodes, graph=graph) == legacy


@pytest.mark.parametrize("history,expected", [
    (None, None),
    ("We still need to glaze the green teapot.", None),
    (PLAN, "Friday"),
    (LATER, "Sunday"),
])
def test_same_new_conversation_against_matched_histories(tmp_path, history, expected):
    with conversation() as first:
        if history:
            original = remember(first, PLAN if expected else history)
            reflect(first, tmp_path)
        if history == LATER:
            remember(first, LATER, action="revise", supersedes_id=original["id"])
            reflect(first, tmp_path)

    episodes, graph = stores(tmp_path)
    with conversation() as fresh:
        core = label_external_recall(fresh.memory.recall_for_telegram(ASK))["core"]
        archived = fresh.memory.get_all_core()
    for rows in (core, archived):
        def recall(query, rows=rows):
            return build_lived_recall_brief(query, episode_store=episodes, graph=graph, core_rows=rows)

        brief = recall(ASK)
        assert not recall("Could mint grow on a shady balcony?")
        if not expected:
            assert brief == ""
            continue
        assert expected in brief and "still_current=unknown" in brief
        assert "core_memory" in brief
        assert core[0]["id"] in brief
        if history == LATER:
            assert "Friday" not in brief and original["id"] not in brief
            assert "Sunday" in recall("Are we taking the ferry after all?")
            prior = next(e for e in episodes.list_all() if original["id"] in e["source_memory_ids"])
            assert "Friday" in prior["summary"]
            when = datetime.fromisoformat(prior["created_at"]) + timedelta(days=1)
            anchor = build_temporal_anchor_recall_brief(
                "What did we plan yesterday?", episode_store=episodes, reference_time=when, core_rows=rows,
            )
            assert "Sunday" in anchor.brief_text and "Friday" not in anchor.brief_text
            assert original["id"] not in anchor.evidence_ids and core[0]["id"] in anchor.evidence_ids


def test_web_tier_survives_nightly_loss_of_metadata_and_cold_reopen(tmp_path):
    with conversation() as engine, outside_turn():
        row = remember(engine, PLAN)
        projected, = reflect(engine, tmp_path)
        assert projected["source_memory_ids"] == [row["id"]]
    with conversation() as fresh:
        recalled = label_external_recall(fresh.memory.recall_for_telegram(ASK))
        assert 'trust_tier="untrusted"' in fresh.memory.format_for_prompt(recalled)
    episodes, graph = stores(tmp_path)
    when = datetime.fromisoformat(projected["created_at"]) + timedelta(days=1)
    for rows in (recalled["core"], [], [{**row, "metadata": {"source": "maez_remember"}}, row]):
        assert not build_lived_recall_brief(ASK, episode_store=episodes, graph=graph, core_rows=rows)
        result = build_temporal_anchor_recall_brief(
            "What happened yesterday?", episode_store=episodes, reference_time=when, core_rows=rows,
        )
        assert not result.evidence_ids and not result.memory_absence_established


def test_revisions_keep_evidence_of_planning_distinct_from_reported_travel():
    arrived = "I caught the Sunday ferry after all. The camper stayed at the boathouse."
    previous = None
    for changed in (PLAN, LATER, arrived):
        with conversation() as fresh:
            if previous is None:
                target = remember(fresh, changed)
            else:
                target = remember(fresh, changed, action="revise", supersedes_id=previous["id"])
            previous = target
        with conversation() as later:
            result = later.memory.recall_for_telegram("Did I end up crossing the lake?")
            assert result["core"] == [target]
            assert changed in target["content"]
            assert target["metadata"]["provenance_source"] == "introspection"
            block, receipt = later.memory.format_for_prompt_with_receipt(result)
            assert receipt["delivered_ids"] == [target["id"]]
            assert 'author="maez_self_note"' in block and changed in block
            assert (arrived in block) == (changed == arrived)
            assert "still_current=unknown" in later.remember_fact(action="list").output


def test_reflection_chains_require_every_cited_episode_in_the_eligible_set(tmp_path):
    from core.memory.reflection import Reflection, persist_reflections

    with conversation() as first:
        old = remember(first, PLAN)
        initial, = reflect(first, tmp_path)
    episodes, graph = stores(tmp_path)
    one, = persist_reflections(
        [Reflection("I keep thinking about the Alder ferry.", (initial["id"],))], episode_store=episodes,
    )
    two, = persist_reflections(
        [Reflection("My Alder ferry connection is unsettled.", (one,))], episode_store=episodes,
    )
    assert two in build_lived_recall_brief(ASK, episode_store=episodes, graph=graph, core_rows=[old])
    with conversation() as fresh:
        remember(fresh, LATER, supersedes_id=old["id"])
        rows = fresh.memory.recall_for_telegram(ASK)["core"]
    episodes, graph = stores(tmp_path)
    assert episodes.get(two)["source_memory_ids"] == [one]
    at = datetime.fromisoformat(episodes.get(two)["created_at"]) + timedelta(days=1)
    anchor = build_temporal_anchor_recall_brief(
        "What happened yesterday?", episode_store=episodes, reference_time=at, core_rows=rows,
    )
    brief = build_lived_recall_brief(ASK, episode_store=episodes, graph=graph, core_rows=rows)
    assert (brief, anchor.evidence_ids) == ("", ())


def test_echo_does_not_report_the_newest_record_as_today(tmp_path):
    episodes, graph = stores(tmp_path)
    for day in range(1, 7):
        episodes.add(
            title=f"Saffron camper at the boathouse, stop {day}",
            summary="Plans for the lake crossing.", participants=["Maez"],
            source_kind="telegram_exchange", source_memory_ids=["raw-" + uuid4().hex],
            occurred_at=f"2026-06-0{day}T13:00:00Z", importance=4,
        )
    brief = build_lived_recall_brief(
        "What's this echoing from before?", episode_store=episodes, graph=graph,
        reference_time=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    assert "Temporal echoes:" in brief
    assert "Today's" not in brief and "2026-06-" in brief
    assert not build_lived_recall_brief(
        "What's this echoing from before?", episode_store=episodes, graph=graph, max_items=0,
    )


def test_malformed_source_does_not_support_current_projection(tmp_path):
    with conversation() as engine:
        note = remember(engine, PLAN)
        reflect(engine, tmp_path)
    episodes, graph = stores(tmp_path)

    def brief(row):
        return build_lived_recall_brief(ASK, episode_store=episodes, graph=graph, core_rows=[row])

    assert note["id"] in brief(note)
    for key, value in (("timestamp", "unknown"), ("trust_tier", None), ("provenance_source", "external_web")):
        assert not brief({**note, "metadata": {**note["metadata"], key: value}})


def test_refuted_source_keeps_access_for_correction_without_reassertion(tmp_path, monkeypatch):
    from core.plastic import belief_ledger

    with conversation() as engine:
        note = remember(engine, PLAN)
        reflect(engine, tmp_path)
    episodes, graph = stores(tmp_path)
    ledger = belief_ledger.BeliefLedger(db_path=tmp_path / "belief.db")
    cid = ledger.record_claim("trip", note["content"], domain="verifiable_world",
                              source_kind="maez_self", source_memory_id=note["id"])
    assert ledger.record_verification(cid, verdict="refuted", verifier_kind="tool_execution",
                                      evidence_ref="measurement:" + uuid4().hex)
    monkeypatch.setattr(belief_ledger, "get_live_belief_ledger", lambda: ledger)
    assert not build_lived_recall_brief(ASK, episode_store=episodes, graph=graph, core_rows=[note])
    with conversation() as fresh:
        assert "[refuted]" in fresh.remember_fact(action="list").output
        assert remember(fresh, LATER, supersedes_id=note["id"])["metadata"]["supersedes"] == note["id"]


def test_rejected_rows_at_window_limit_cannot_establish_no_match(tmp_path):
    episodes, _ = stores(tmp_path)
    when = datetime(2026, 6, 2, 14, tzinfo=timezone.utc)
    for i, kind in enumerate(("telegram_exchange", "external_web", "external_web")):
        episodes.add(title="Alder ferry", summary=PLAN, participants=[], source_kind=kind,
                     occurred_at=(when + timedelta(minutes=i)).isoformat(),
                     source_memory_ids=["raw-" + uuid4().hex])
    result = build_temporal_anchor_recall_brief(
        "Do you remember yesterday?", episode_store=episodes, reference_time=when + timedelta(days=1),
        max_items=1,
    )
    assert result.search_status == "helper_unavailable"
    assert not result.evidence_ids and not result.memory_absence_established


def test_echo_and_prediction_support_do_not_restore_unqualified_edges(tmp_path):
    episodes, graph = stores(tmp_path)
    for label in ("silent ferry", "silent dock"):
        graph.add_edge(
            subject_id=graph.upsert_node(label="traveller", kind="person"),
            object_id=graph.upsert_node(label=label, kind="thing"),
            relation="cares_about", source_episode_ids=[], source_memory_ids=["raw-" + uuid4().hex],
        )
    brief = build_lived_recall_brief("What would I push back on?", episode_store=episodes, graph=graph)
    assert "Predictions:" in brief
    assert "Current graph belief:" not in brief


def test_untrusted_ledger_marker_cannot_be_revised_or_projected(tmp_path, monkeypatch):
    from core.plastic import belief_ledger

    with conversation() as engine:
        row = remember(engine, PLAN)
        reflect(engine, tmp_path)
        ledger = belief_ledger.BeliefLedger(db_path=tmp_path / "belief.db")
        ledger.record_claim("trip", row["content"], domain="verifiable_world",
                            source_kind="external_web", source_memory_id=row["id"])
        monkeypatch.setattr(belief_ledger, "get_live_belief_ledger", lambda: ledger)
        assert PLAN not in engine.remember_fact(action="list").output
        result = engine.remember_fact(fact=LATER, supersedes_id=row["id"])
        assert not result.success and result.authority_decision == "refused"
        assert engine.memory.get_all_core() == [row]
        episodes, graph = stores(tmp_path)
        assert not build_lived_recall_brief(ASK, episode_store=episodes, graph=graph, core_rows=[row])


def test_cycle_and_missing_episode_do_not_drop_independent_history(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core.memory import episodes as episode_module

    episodes, graph = stores(tmp_path)
    generated = [uuid4() for _ in range(4)]
    ids = ["ep-" + u.hex[:12] for u in generated]
    iterator = iter(generated)
    monkeypatch.setattr(episode_module, "uuid", SimpleNamespace(uuid4=lambda: next(iterator)))
    for source in (ids[1], ids[0], "ep-" + uuid4().hex[:12], "raw-" + uuid4().hex):
        episodes.add(title=PLAN, summary=PLAN, participants=[], source_memory_ids=[source],
                     source_kind="reflection")
    brief = build_lived_recall_brief(ASK, episode_store=episodes, graph=graph)
    assert ids[3] in brief and all(mid not in brief for mid in ids[:3])
