"""Phase 0 credit isolation and chronology through the actual planner views."""

import json
from unittest.mock import Mock

import pytest
import torch

from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.plastic import recall_ranker as rr
from core.self_dev import myelinated_skills as skills
from core.self_dev import workshop_apprentice as apprentice


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "DEFAULT_RECALL_DB", tmp_path / "default.db")
    monkeypatch.setattr(rr, "DEFAULT_RECALL_CKPT", tmp_path / "default.pt")
    monkeypatch.setattr(skills.wr, "DEFAULT_WORKSHOP_DIR", tmp_path / "workshop")
    return tmp_path


def test_exposure_score_delta_is_exactly_zero(isolated):
    ranker = rr.ConsequenceRecallRanker(db_path=isolated / "fixture.db")
    # A checkpoint whose residual depends exclusively on exposure.
    with torch.no_grad():
        ranker.net.fc1.weight.zero_()
        ranker.net.fc1.weight[0, 4] = 1
        ranker.net.fc2.weight[0, 0] = 1
    ranker.total_updates = 1
    scores = []
    ranker.net.register_forward_hook(lambda _, inputs, output: scores.append(output.item()))
    for n in (0, 1000):
        ranker._utility_cache = {"m": (0.2, n)}
        ranker.rank_candidates(
            query="hey you good?",
            candidates=[{"id": "m", "distance": 0.3}],
            now_ts=99,
            apply_order=True,
            use_hippocampus=False,
        )
    assert scores[1] - scores[0] == 0.0
    features = ranker._last_features["m"][0]
    assert len(features) == rr.RECALL_FEATURE_DIM == 8 and features[4] == 0.0


@pytest.mark.parametrize(
    "destination", ["_LIVE_RANKER", "DEFAULT_RECALL_DB", "DEFAULT_RECALL_CKPT"]
)
def test_legacy_reward_unreachable_for_protected_destinations(isolated, monkeypatch, destination):
    ranker = rr.ConsequenceRecallRanker(db_path=isolated / "test.db")
    target = {
        "_LIVE_RANKER": ranker,
        "DEFAULT_RECALL_DB": ranker.db_path,
        "DEFAULT_RECALL_CKPT": ranker.checkpoint_path,
    }[destination]
    monkeypatch.setattr(rr, destination, target)
    reward = Mock(side_effect=AssertionError("legacy grading reached"))
    monkeypatch.setattr(rr, "compute_recall_reward", reward)
    assert ranker.record_outcome(
        delivered_ids=["m"], outcome_kind="productive_tool", tool_succeeded=True
    ) == {"recorded": False, "reason": "verified_recall_required"}
    reward.assert_not_called()


def test_offline_credit_cannot_enter_default_ranker_via_checkpoint_or_replay(isolated, monkeypatch):
    fixture = rr.ConsequenceRecallRanker(db_path=isolated / "fixture.db")
    assert fixture.record_outcome(
        delivered_ids=["m"],
        outcome_kind="productive_tool",
        tool_succeeded=True,
        features_by_id={"m": [0.5] * 8},
    )["recorded"]
    assert fixture.utility_of("m") > 0
    monkeypatch.setattr(rr, "DEFAULT_RECALL_DB", fixture.db_path)
    monkeypatch.setattr(rr, "DEFAULT_RECALL_CKPT", fixture.checkpoint_path)
    live = rr.ConsequenceRecallRanker()
    assert live.utility_of("m") == live.total_updates == 0
    live.rebuild_from_ledger()
    assert live.utility_of("m") == live.total_updates == 0


@pytest.mark.parametrize("organ", [skills, apprentice])
def test_paged_attempt_chronology_and_taint(isolated, organ):
    with organ._journal() as journal:
        db = journal if organ is skills else journal[0]
        for i in range(1, 21):
            summary = dict(name="example", web_tainted=i % 4 == 0)
            if organ is skills:
                summary.update(version=None, failed=1, passed=0, skipped=0)
                db.execute(
                    "INSERT INTO attempts(name,at,summary) VALUES(?,?,?)",
                    ("example", 1700000000.25 + i, json.dumps(summary)),
                )
            else:
                summary.update(
                    version=i, purpose="p" * 120, skills=[], train_ms=3, train_trajectories=10
                )
                with apprentice.execution(str(i)):
                    apprentice._append(db, dict(name="example"), summary, [])
        expected = [tuple(r) for r in db.execute("SELECT id,at FROM attempts ORDER BY id")]
        seen = []
        offset = 0
        while offset is not None:
            if organ is skills:
                page = skills._list(db, offset=offset)
                rows, render = page["attempts"], json.dumps
            else:
                page = apprentice._list(db, False, offset)
                rows, render = page["apprentices"], apprentice.render
            assert len(render(page)) <= PLANNER_EVIDENCE_BUDGET
            assert page["web_tainted"] is any(row["id"] % 4 == 0 for row in rows)
            seen.extend((row["id"], row["at"]) for row in rows)
            offset = page["next_offset"]
        assert seen == expected


def test_protected_ranker_reloads_verified_credit(isolated):
    from tests.test_slice5b_belief_revision import check, claim, rank, row

    ledger = rr.BeliefLedger(db_path=isolated / "belief.db")
    live = rr.ConsequenceRecallRanker(belief_ledger=ledger)
    assert check(ledger, claim(ledger, "prior", row("old", "prior"), "peer"), True)
    target = row("target", "expected")
    cid = claim(ledger, "future", target, "peer")
    rank(live, target)
    token = live.forecast_recall("target")
    assert token and check(ledger, cid, True)
    assert live.record_verified_recall_outcome(token)["recorded"]
    reloaded = rr.ConsequenceRecallRanker(belief_ledger=ledger)
    assert reloaded.utility_of("target") == live.utility_of("target") > 0
    reloaded.rebuild_from_ledger()
    assert reloaded.utility_of("target") == live.utility_of("target")
