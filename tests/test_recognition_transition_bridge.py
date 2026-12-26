# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Lane 09. Synthetic transition nomination only, no inference or real E2."""

import json
from dataclasses import fields, replace

import pytest

from core.learning import recognition
from scripts.experiments import recognition_bridge as bridge
from scripts.experiments.recognition_bridge import admit_pool


def test_a_replayed_execution_root_cannot_count_as_two_independent_candidates():
    first = recognition.Candidate("a" * 32, "2026-03-01T00:00:00+00:00")
    replay = recognition.Candidate(first.artifact_id, "2026-03-02T00:00:00+00:00")
    with pytest.raises(recognition.LeakageRefused, match="duplicate_root"):
        admit_pool([first, replay], cutoff="2026-03-03T00:00:00+00:00")


@pytest.mark.parametrize("timestamp", ["", "2026-02-28", "2026-02-28T22:00:00-04:00"])
def test_string_order_cannot_smuggle_unknown_or_future_instants(timestamp):
    with pytest.raises(recognition.LeakageRefused, match="timestamp"):
        admit_pool([recognition.Candidate("b" * 32, timestamp)], cutoff="2026-03-01T00:00:00+00:00")


def test_prose_cannot_enter_the_structural_candidate_gate():
    row = recognition.Candidate("c" * 32, "2026-03-01T00:00:00+00:00", "future answer")
    with pytest.raises(recognition.LeakageRefused, match="prose"):
        admit_pool([row], cutoff="2026-03-02T00:00:00+00:00")


def test_last_row_of_the_whole_pool_passes_through_the_real_cutoff_guard(monkeypatch):
    case = bridge.fixtures()[-1]
    last = case.prior[-1]
    at_cutoff = replace(last, event=replace(last.event, at=case.cue.event.at))
    calls = []
    actual = recognition.eligible_candidates

    def trace(candidates, *, cutoff, strict):
        calls.append((len(candidates), strict))
        return actual(candidates, cutoff=cutoff, strict=strict)

    monkeypatch.setattr(recognition, "eligible_candidates", trace)
    with pytest.raises(recognition.LeakageRefused, match="at or after cutoff"):
        bridge.validate((replace(case, prior=case.prior[:-1] + (at_cutoff,)),))
    assert (len(case.prior), True) in calls


def test_refuse_leaks_before_any_arm_scores(monkeypatch):
    cases = bridge.fixtures()
    case = cases[-1]
    cue, control = case.cue, case.control
    item = case.prior[-1]

    def prior(**changes):
        return replace(case, prior=case.prior[:-1] + (replace(item, **changes),))

    def no_score(*args, **kwargs):
        pytest.fail("scored part of a tainted batch")

    monkeypatch.setattr(bridge, "nominate", no_score)
    for bad, reason in (
        (prior(revisions=(cue.event.at,)), "future_revision"),
        (prior(revisions=(control.event.at + 1,)), "future_revision"),
        (prior(revisions=(item.event.at - 1,)), "revision_order"),
        (prior(event=replace(item.event, root=case.label.root)), "label_source"),
        (prior(event=replace(item.event, root=case.prior[0].event.root)), "duplicate_root"),
        (prior(event=replace(item.event, root=cases[0].cue.event.root)), "duplicate_root"),
        (prior(event=replace(item.event, root=cue.event.root)), "duplicate_root"),
        (prior(event=replace(item.event, source="testimony")), "source"),
        (prior(event=replace(item.event, action=case.label.target)), "feature"),
        (prior(history=(item.history[0], replace(item.history[1], at=cue.event.at))), "history"),
        (prior(word="secret answer"), "surface"),
        (replace(case, cue=replace(cue, event=replace(cue.event, sensed=2))), "target"),
        (replace(case, cue=replace(cue, word=case.prior[6].word)), "label_token"),
        (replace(case, control=replace(control, word=case.prior[6].word)), "control"),
        (
            replace(case, control=replace(control, event=replace(control.event, at=cue.event.at))),
            "control",
        ),
        (replace(case, label=replace(case.label, target=cue.event.root)), "target"),
        (replace(case, label=replace(case.label, at=cue.event.at)), "label_time"),
        (replace(case, rule="pooled"), "rule"),
    ):
        with pytest.raises(recognition.LeakageRefused, match=reason):
            bridge.evaluate(cases[:-1] + (bad,))


def test_label_and_sensed_outcome_are_invisible_to_ranking():
    case = bridge.fixtures()[-1]
    row = case.prior[6]
    altered = replace(row, event=replace(row.event, sensed=(row.event.sensed + 1) % 4))
    other = replace(
        case,
        prior=case.prior[:6] + (altered,) + case.prior[7:],
        label=replace(case.label, target=case.prior[1].event.root),
    )
    bridge.validate((other,))
    actual = bridge.nominate(case.prior, case.cue)
    assert actual == bridge.nominate(other.prior, other.cue)
    for nominations in actual.values():
        assert all(
            set(n.to_dict()) == {"artifact_id", "score", "rank", "has_revision_ancestry"}
            for n in nominations
        )


def test_explicit_contracts_and_distinct_matched_histories():
    case = bridge.fixtures()[0]
    target = case.label.target
    assert case.cue.event.at - case.control.event.at == 86400
    assert target == case.prior[0].event.root
    assert case.cue.history != case.prior[0].history
    assert case.cue.event.sensed is None
    result = bridge.nominate(case.prior, case.cue)
    control = bridge.nominate(case.prior, case.control)
    assert set(result) == {
        "order@1",
        "state@1",
        "order@1/blind",
        "state@1/blind",
        "order@1/shuffled",
        "state@1/shuffled",
        "lexical",
        "dense_proxy",
        "graph@1",
    }
    for name in ("order@1", "state@1"):
        assert result[name][0].artifact_id == target
        assert result[name][0].has_revision_ancestry
        assert control[name][0].artifact_id != target
        assert result[name] != result[name + "/shuffled"]
    assert result["order@1"] != result["state@1"]
    assert target in {n.artifact_id for n in result["lexical"]}
    assert target in {n.artifact_id for n in result["dense_proxy"]}
    assert result["graph@1"] != control["graph@1"]


def test_no_exact_copies_in_either_encoder_even_when_a_situation_recurs():
    for case in bridge.fixtures():
        for contract in bridge.CONTRACTS.values():
            query = bridge._code(bridge.features(case.cue), contract, blind=False)
            assert all(
                bridge._code(bridge.features(ep), contract, blind=False) != query
                for ep in case.prior
            )


def test_every_blind_code_in_the_pool_collides_across_all_entities():
    for contract in bridge.CONTRACTS.values():
        groups = {}
        for ep in bridge.fixtures()[0].prior:
            x = bridge.features(ep)
            key = bridge._code(x, contract, blind=True)
            groups.setdefault(key, set()).add(x.entity)
        assert len(groups) > 1
        assert all(entities == {0, 1, 2, 3} for entities in groups.values())


def test_blinding_and_shuffle_change_only_the_intended_inputs():
    case = bridge.fixtures()[0]
    x = bridge.features(case.cue)
    assert {f.name for f in fields(x)} == {"entity", "action", "state", "clock", "previous"}
    moved = replace(case.cue, event=replace(case.cue.event, entity=2))
    real = bridge.nominate(case.prior, case.cue)
    changed = bridge.nominate(case.prior, moved)
    for name in ("order@1", "state@1"):
        assert real[name + "/blind"] == changed[name + "/blind"]
        assert real[name] != changed[name]
    assert real["graph@1"] != changed["graph@1"]
    original = [bridge.features(item) for item in case.prior]
    shuffled = bridge.shuffle_time(original)
    assert shuffled != original
    assert [x.entity for x in shuffled] == [x.entity for x in original]
    assert [(x.action, x.state) for x in shuffled] == [(x.action, x.state) for x in original]
    assert sorted((x.clock, x.previous) for x in shuffled) == sorted(
        (x.clock, x.previous) for x in original
    )


def test_no_use_absent_irrelevant_and_changed_prior_same_later_input():
    case = bridge.fixtures()[0]
    assert not any(bridge.nominate((), case.cue).values())
    assert not any(bridge.nominate(case.prior, None).values())
    target, *rest = case.prior
    removed = bridge.nominate(tuple(rest), case.cue)
    assert all(n.artifact_id != case.label.target for arm in removed.values() for n in arm)
    # One earlier action changes. The later natural surface and all other events stay fixed.
    history = (target.history[0], replace(target.history[1], action=3))
    altered = (replace(target, history=history), *rest)
    original = bridge.nominate(case.prior, case.cue)
    counterfactual = bridge.nominate(altered, case.cue)
    unrelated = rest[-1]
    other = replace(
        unrelated, history=(unrelated.history[0], replace(unrelated.history[1], action=3))
    )
    irrelevant = bridge.nominate(case.prior[:-1] + (other,), case.cue)
    for name in bridge.CONTRACTS:
        first = original[name][0]
        assert first.artifact_id == target.event.root
        assert removed[name][0].artifact_id != first.artifact_id
        assert removed[name][0].score < first.score
        assert irrelevant[name][0] == first
        changed = next(n for n in counterfactual[name] if n.artifact_id == first.artifact_id)
        assert first.score == pytest.approx(0.8)
        assert changed.score == pytest.approx(first.score - 0.2)
    assert original["lexical"] == counterfactual["lexical"]
    assert original["dense_proxy"] == counterfactual["dense_proxy"]


def test_rankings_use_the_actual_lexical_caller_without_writes(monkeypatch):
    from core.learning import pre_planner_recognition as lexical

    calls = []
    actual = lexical.nominate_at_percept

    def trace(**kwargs):
        calls.append((kwargs["sink_path"], kwargs["enabled"], len(kwargs["candidates"])))
        return actual(**kwargs)

    monkeypatch.setattr(lexical, "nominate_at_percept", trace)
    case = bridge.fixtures()[0]
    bridge.nominate(case.prior, case.cue)
    assert calls == [(None, True, len(case.prior))]


def test_report_keeps_actual_pairs_separate_from_frozen_and_refuses_promotion(monkeypatch):
    calls = []
    original = recognition.holm_bonferroni

    def trace(pvalues, **kwargs):
        calls.append(pvalues)
        return original(pvalues, **kwargs)

    monkeypatch.setattr(recognition, "holm_bonferroni", trace)
    report = bridge.run_test_only()
    assert report["mode"] == "TEST_ONLY"
    assert report["e2"] == "BLOCKED_E1_UNMET"
    assert report["e1_prospective_win"] == "UNVERIFIED"
    assert report["real_transitions"] == "UNEXECUTED"
    assert report["frozen_c1a"] == {
        "status": "UNEXECUTED",
        "owner_back_reference": 39,
        "held_out_future": 39,
        "sha256": "073f72253aff14acbad428fc1f1f8b1340628d155337d3b6587f3ab7e795c108",
    }
    assert report["primary_k"] == 20
    assert report["dense"] == "TEST_ONLY_CHAR_TRIGRAM_PROXY"
    arms = report["synthetic"]
    assert len(arms) == 9
    assert len(calls) == 3
    assert all(set(mapping) == set(arms) - {"dense_proxy"} for mapping in calls)
    for name, arm in arms.items():
        for rule, n in (("owner_back_reference", 4), ("held_out_future", 4), ("pooled", 8)):
            summary = arm[rule]
            assert summary["n"] == n
            assert summary["delta"] == summary["real_hit_rate"] - summary["control_hit_rate"]
            assert summary["hit@1"] <= summary["hit@5"] <= summary["real_hit_rate"]
            for k in (1, 5, 20):
                hits = summary["real_hit_rate"] if k == 20 else summary[f"hit@{k}"]
                assert summary[f"precision@{k}"] == hits / k
                assert summary[f"recall@{k}"] == hits
            assert len(summary["ci95"]) == 2
            if name != "dense_proxy":
                pair = summary["vs_dense_proxy"]
                assert 0 <= pair["p"] <= 1
                assert pair["difference"] == summary["delta"] - arms["dense_proxy"][rule]["delta"]
                assert len(pair["ci95"]) == 2
                assert isinstance(pair["holm_reject"], bool)
    for name in ("order@1", "state@1"):
        held = arms[name]["held_out_future"]
        shuffled = arms[name + "/shuffled"]["held_out_future"]
        assert held["shuffle_at_least_as_large"] == (held["delta"] <= shuffled["delta"])
        # Count every false positive at the requested depth, including those below rank 1.
        controls = [bridge.nominate(c.prior, c.control)[name] for c in bridge.fixtures()[4:]]
        hits = sum(
            any(n.artifact_id == c.label.target for n in ctrl)
            for ctrl, c in zip(controls, bridge.fixtures()[4:], strict=True)
        )
        assert held["control_hit_rate"] == hits / 4
    assert arms["lexical"]["held_out_future"]["delta"] == 0
    assert arms["lexical"]["owner_back_reference"]["delta"] == 1
    assert "I packed" not in json.dumps(report)
    with pytest.raises(TypeError):
        bridge.run_test_only(e1="READY")


def test_high_hit_rate_is_no_discrimination_with_a_cue_blind_caller(monkeypatch):
    cases = bridge.fixtures()
    real = bridge.nominate
    frozen = {c.prior: c.cue for c in cases}

    def blind(prior, cue):
        return real(prior, frozen[prior])

    monkeypatch.setattr(bridge, "nominate", blind)
    arms = bridge.evaluate(cases)
    assert arms["order@1"]["pooled"]["real_hit_rate"] > 0.5
    for name, arm in arms.items():
        assert arm["pooled"]["delta"] == 0
        if name != "dense_proxy":
            stats = arm["pooled"]["vs_dense_proxy"]
            assert stats["p"] == 1 and stats["holm_reject"] is False


def test_paired_ties_and_opposite_effects_do_not_get_spurious_small_pvalues():
    assert bridge.paired_p([0] * 8) == 1
    assert bridge.paired_p([1, -1] * 4) == 1
    assert bridge.paired_p([1, 2, 0, 1]) == pytest.approx(0.25)
    assert bridge.paired_p([-1] * 8) == pytest.approx(2 / 256)


def test_cli_does_not_accept_a_live_or_ready_override(monkeypatch, capsys):
    monkeypatch.setattr(bridge, "run_test_only", lambda: pytest.fail("no fixture requested"))
    for args in ([], ["--e1-ready"], ["--test-only", "--real"], ["--test"]):
        with pytest.raises(SystemExit) as failure:
            bridge.main(args)
        assert failure.value.code == 2
    assert capsys.readouterr().out == ""


def test_no_arm_may_score_a_partially_returned_candidate_set(monkeypatch):
    case = bridge.fixtures()[0]
    monkeypatch.setattr(
        recognition, "eligible_candidates", lambda candidates, **kw: candidates[:-1]
    )
    with pytest.raises(recognition.LeakageRefused, match="incomplete_pool"):
        bridge.nominate(case.prior, case.cue)


def test_strict_batch_rejects_extra_prose_or_answer_fields():
    from types import SimpleNamespace

    case = bridge.fixtures()[0]
    ep = case.prior[0]
    injected = SimpleNamespace(
        **{f.name: getattr(ep, f.name) for f in fields(ep)},
        prose="injected",
        target=case.label.target,
    )
    with pytest.raises(recognition.LeakageRefused, match="episode_schema"):
        bridge.validate((replace(case, prior=(injected, *case.prior[1:])),))


@pytest.mark.parametrize("both_sides", [False, True])
def test_missing_counterpart_or_missing_stratum_must_not_become_zero(monkeypatch, both_sides):
    cases = bridge.fixtures()
    with pytest.raises(recognition.LeakageRefused, match="missing_stratum"):
        bridge.evaluate(cases[:4])
    original = bridge.nominate

    def incomplete(prior, cue):
        answers = original(prior, cue)
        if both_sides or cue is cases[0].control:
            answers.pop("lexical")
        return answers

    monkeypatch.setattr(bridge, "nominate", incomplete)
    with pytest.raises(recognition.LeakageRefused, match="incomplete_pair"):
        bridge.evaluate(cases)


def test_prior_history_survives_a_cold_json_round_trip(tmp_path):
    from dataclasses import asdict
    from scripts.experiments.recognition_fixtures import Episode, Transition

    case = bridge.fixtures()[-1]
    path = tmp_path / "prior.json"
    path.write_text(json.dumps([asdict(ep) for ep in case.prior], sort_keys=True))
    frozen = path.read_bytes()
    assert case.label.root.encode() not in frozen
    assert case.cue.event.root.encode() not in frozen
    prior = tuple(
        Episode(
            tuple(Transition(**step) for step in row["history"]),
            Transition(**row["event"]),
            row["word"],
            tuple(row["revisions"]),
        )
        for row in json.loads(frozen)
    )
    fresh = bridge.fixtures()[-1]
    assert prior == fresh.prior and prior is not fresh.prior
    assert bridge.nominate(prior, fresh.cue) == bridge.nominate(case.prior, case.cue)
    assert path.read_bytes() == frozen


def test_asymmetric_graph_spreads_only_through_a_shared_state_action_node():
    # On the full crossed fixture the indirect mass is uniform. Here just one
    # nonmatching root shares a state/action node with the seed entity.
    case = bridge.fixtures()[0]
    seed, neighbor, other_action, other_state = (case.prior[i] for i in (0, 1, 5, 33))
    others = (neighbor, other_action, other_state)
    assert all(ep.event.entity != seed.event.entity for ep in others)
    assert other_action.event.state == seed.event.state
    assert other_action.event.action != seed.event.action
    assert other_state.event.action == seed.event.action
    assert other_state.event.state != seed.event.state
    graph = bridge.nominate((seed, *others), case.cue)["graph@1"]
    assert [(n.artifact_id, n.score) for n in graph] == [
        (seed.event.root, 0.75),
        (neighbor.event.root, 0.25),
    ]
    assert bridge.nominate(others, case.cue)["graph@1"] == []
