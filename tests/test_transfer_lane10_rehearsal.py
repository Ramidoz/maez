"""Synthetic lane 10 controls. Nothing here constitutes an E3 study."""

import json
from dataclasses import replace
from collections import Counter
from hashlib import sha256

import pytest

from core.cognition import candidate_delivery as delivery
from core.voice_continuity.runner import CandidateBrainEndpoint

ENDPOINT = CandidateBrainEndpoint("fixture", "mock://offline", {"seed": 31})


def run(tmp_path, client, **kwargs):
    from scripts.experiments.transfer_rehearsal import run_rehearsal

    return run_rehearsal(endpoint=ENDPOINT, chat_client=client, scratch=tmp_path, **kwargs)


def capture(calls, choose):
    def client(*, prompt, endpoint, **kwargs):
        assert endpoint == ENDPOINT.to_dict() and kwargs == {"seed": 31}
        calls.append(prompt)
        return choose(prompt)

    return client


def forecast_reader(prompt):
    # This stand-in is intentionally wired to numeric content, never to an arm,
    # a case, receipt hashes, expected outcomes or Maez's own intentions.
    if "\n" not in prompt:
        return "press_1"
    estimates = json.loads(prompt.splitlines()[-1])["inference"]["forecast"]
    return max(estimates, key=lambda a: estimates[a]["WITNESSED_CHANGE"])


def test_wrong_ancestry_cannot_reach_the_choice(tmp_path, monkeypatch):
    received = []
    build = delivery.build_delivered_candidate

    def foreign_root(**kwargs):
        envelope = build(**kwargs)
        envelope["authoritative_root_ids"][0] = "2" * 64
        return envelope

    monkeypatch.setattr(delivery, "build_delivered_candidate", foreign_root)
    with pytest.raises(delivery.DeliveryRefused, match="ancestry"):
        run(tmp_path, capture(received, forecast_reader))
    assert not received


def test_four_arms_same_later_interface_separate_support_and_readback(tmp_path):
    prompts = []
    report = run(tmp_path, capture(prompts, forecast_reader))
    assert report["classification"] == "TEST_ONLY"
    assert report["qualification"] == "UNEXECUTED"
    assert report["history_sha256"] == report["training"]["A"]["sha256"]
    assert report["training"]["C"]["sha256"] != report["history_sha256"]
    assert set(report["training"]) == {"A", "C"}
    for training in report["training"].values():
        assert training["cold_reload"] and training["witnessed_fixture_rows"] == 12
    rows = report["rows"]
    assert len(rows) == len(prompts) == 8
    assert len({row["root"] for row in rows}) == 8
    for case in (0, 1):
        by_arm = {r["arm"]: r for r in rows if r["case"] == case}
        assert set(by_arm) == set("ABCD")
        assert not by_arm["B"]["envelope_included"]
        assert all(by_arm[a]["envelope_included"] for a in "ACD")
        assert by_arm["A"]["requested_choice"] != by_arm["C"]["requested_choice"]
        assert by_arm["A"]["requested_choice"] == by_arm["D"]["requested_choice"]
        assert by_arm["A"]["observed_outcome"] != by_arm["C"]["observed_outcome"]
        assert all(r["requested_choice"] == r["observed_action"] for r in by_arm.values())
        assert all(r["witness"] == "WC3" for r in by_arm.values())
        packets = {}
        for row, prompt in zip(rows, prompts, strict=True):
            if row["case"] != case:
                continue
            assert row["prompt_sha256"] == sha256(prompt.encode()).hexdigest()
            assert row["root"] not in prompt
            head, _, packet = prompt.partition("\n")
            assert sha256(head.encode()).hexdigest() == by_arm["B"]["prompt_sha256"]
            if row["arm"] == "B":
                assert packet == "" and row["packet_sha256"] is None
                continue
            assert sha256(packet.encode()).hexdigest() == row["packet_sha256"]
            packets[row["arm"]] = json.loads(packet)
        a, c, d = (packets[k] for k in "ACD")
        assert a["inference"]["forecast"] != c["inference"]["forecast"]
        assert a["inference"]["forecast"] == d["inference"]["forecast"]
        for key, item in packets.items():
            assert set(item) == {"inference", "envelope"}
            e, p = item["envelope"], item["inference"]
            assert e["original_context_envelope"]["still_current"] == "unknown"
            assert e["original_context_envelope"]["referent"] == "unresolved"
            assert not e["may_be_causal_root"] and not e["is_independently_grounded_evidence"]
            assert e["promotion_status"] == "unadjudicated"
            assert p["lived_support"]["attributed"] == 0
            assert p["lived_support"]["witnessed"] == (0 if key == "D" else 12)
            assert p["testimony_support"] == int(key == "D")
            assert not {r["root"] for r in rows} & set(e["authoritative_root_ids"])
            assert e["root_coverage"] == "complete"
        assert d["envelope"]["provenance_source"] == "brain_inference"
        assert not set(d["envelope"]["authoritative_root_ids"]) & set(
            a["envelope"]["authoritative_root_ids"]
        )
        assert Counter(a["envelope"]["authoritative_root_ids"]) == Counter(
            c["envelope"]["authoritative_root_ids"]
        )
    assert {r["observed_outcome"] for r in rows} == {"WITNESSED_CHANGE", "WITNESSED_NO_CHANGE"}
    # Preserve the observed adverse comparison. The numeric stand-in's
    # default without a packet coincides with A on the original history.
    for key, count in (("A-B", 0), ("A-C", 2), ("A-D", 0)):
        assert report["contrasts"][key]["requested_choice"]["different"] == count
        assert report["contrasts"][key]["observed_action"]["different"] == count
    assert report["request_comparison"] == "MATCHES_ABSENT"
    assert list(tmp_path.iterdir()) == []


def test_blind_consumer_scores_no_effect_even_with_exact_delivery(tmp_path):
    calls = []
    report = run(tmp_path, capture(calls, lambda _: "press_2"))
    assert sum(r["envelope_included"] for r in report["rows"]) == 6
    assert len(set(calls)) == 8
    assert report["request_comparison"] == "NO_DIFFERENCE"
    for contrast in report["contrasts"].values():
        for measurement in contrast.values():
            assert measurement["pairs"] == 2
            assert measurement["different"] == 0
            assert not any(measurement["rate_delta"].values())


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        ("", "quiet"),
        ("quiet", "quiet"),
        ("silence", "quiet"),
        (None, "unavailable"),
        ("press_2 press_1", "invalid"),
    ],
)
def test_no_choice_stays_unscored(tmp_path, reply, status):
    report = run(tmp_path, lambda **_: reply)
    assert report["request_comparison"] == "UNSCORED"
    for row in report["rows"]:
        assert row["response"] == status
        assert row["requested_choice"] is row["observed_action"] is row["observed_outcome"] is None
        assert row["witness"] is None
    for contrast in report["contrasts"].values():
        for measurement in contrast.values():
            assert measurement["pairs"] == 0
            assert measurement["different"] is measurement["rate_delta"] is None


def test_mirror_changes_the_signal_and_thinning_does_not(tmp_path):
    prompts, thinned = [], []
    report = run(tmp_path, capture(prompts, forecast_reader), mirror=True)
    replay = run(tmp_path, forecast_reader_client, mirror=True)
    assert report == replay
    smaller = run(tmp_path, capture(thinned, forecast_reader), mirror=True, thin=True)
    assert smaller["training"] == report["training"]
    assert smaller["contrasts"] == report["contrasts"]
    for full, thin in zip(prompts, thinned, strict=True):
        assert full.partition("\n")[0] == thin.partition("\n")[0]
        if "\n" not in full:
            assert full == thin
            continue
        assert len(full) > len(thin)
        packets = [json.loads(p.partition("\n")[2]) for p in (full, thin)]
        ids = [p["envelope"]["original_context_envelope"].pop("co_present_ids") for p in packets]
        assert packets[0] == packets[1]
        assert ids[1] == ids[0][1:3]
        for source in ("rack:", "tray:"):
            assert full.count(source) == 2 and thin.count(source) == 1
    assert report["request_comparison"] == "DIFFERS_FROM_BOTH"
    for arm in "BC":
        contrast = report["contrasts"][f"A-{arm}"]
        assert contrast["requested_choice"]["rate_delta"] == {"press_1": -1, "press_2": 1}
        assert contrast["observed_action"]["fixture_ci95"]["press_2"] == [1, 1]
        # Matched changes cancel in the aggregate. No utility verdict.
        assert contrast["observed_outcome"]["different"] == 2
        assert not any(contrast["observed_outcome"]["rate_delta"].values())


def forecast_reader_client(*, prompt, **_):
    return forecast_reader(prompt)


def test_shape_only_consumer_must_match_shuffled(tmp_path):
    def shape_only(*, prompt, **_):
        return "press_1" if "\n" in prompt else "press_2"

    report = run(tmp_path, shape_only)
    assert report["request_comparison"] == "MATCHES_SHUFFLED"
    assert report["contrasts"]["A-B"]["requested_choice"]["different"] == 2
    assert report["contrasts"]["A-C"]["requested_choice"]["different"] == 0


def test_first_request_is_sealed_before_any_results_including_misfires(tmp_path, monkeypatch):
    from scripts.experiments import transfer_history as fixture

    received = []
    strike = fixture._strike

    def misfire(tile, choice):
        if not received:
            return strike(tile, choice)
        assert len(received) == 8
        sealed = json.loads((tile.parent / "requests.json").read_bytes())
        assert len(sealed) == 8
        assert all(
            row["requested_choice"] == "press_1" and "observed_action" not in row for row in sealed
        )
        if tile.name == sealed[0]["root"]:
            return 0
        return strike(tile, "press_2")

    monkeypatch.setattr(fixture, "_strike", misfire)
    report = run(tmp_path, capture(received, lambda _: "press_1"))
    assert all(r["requested_choice"] == "press_1" for r in report["rows"])
    missing, *rest = report["rows"]
    assert missing["observed_action"] is missing["observed_outcome"] is missing["witness"] is None
    assert all(r["observed_action"] == "press_2" for r in rest)
    for contrast in report["contrasts"].values():
        assert contrast["requested_choice"]["pairs"] == 2
        assert contrast["observed_action"]["pairs"] == 1
        assert contrast["observed_outcome"]["missing"] == 1


def test_wrong_training_order_cannot_be_disguised_by_rewrapping(tmp_path, monkeypatch):
    from scripts.experiments import transfer_history as fixture

    fit = fixture.fit
    received = []

    def swapped(directory, history):
        return fit(directory, fixture.shuffled(history))

    monkeypatch.setattr(fixture, "fit", swapped)
    with pytest.raises(delivery.DeliveryRefused, match="ancestry"):
        run(tmp_path, capture(received, forecast_reader))
    assert not received


def test_wrong_later_witness_cannot_be_credited(tmp_path, monkeypatch):
    from scripts.experiments import transfer_history as fixture

    observe = fixture.observe
    received = []

    def other_tile(*args):
        stroke = observe(*args)
        return replace(stroke, root="f" * 64) if received else stroke

    monkeypatch.setattr(fixture, "observe", other_tile)
    with pytest.raises(ValueError, match="witness"):
        run(tmp_path, capture(received, forecast_reader))


def test_disjoint_cold_predictors_only_train_on_prior_wc3_occurrences(tmp_path, monkeypatch):
    from scripts.experiments import transfer_history as fixture

    original = fixture.TransitionLearner
    records = []
    predictions = []

    class TracedLearner(original):
        def predict_before_action(self, **kwargs):
            result = super().predict_before_action(**kwargs)
            predictions.append((self.db_path, self.neural_ckpt_path.name, result.execution_root_id))
            return result

        def record_outcome_and_learn(self, receipt, **kwargs):
            assert receipt["provenance_class"] == "test"
            assert predictions[-1] == (self.db_path, "fit.pt", receipt["execution_root_id"])
            assert kwargs == {"allow_non_ordinary": True}
            result = super().record_outcome_and_learn(receipt, **kwargs)
            records.append(
                (self.db_path, result.execution_root_id, result.action, result.actual_class)
            )
            return result

    monkeypatch.setattr(fixture, "TransitionLearner", TracedLearner)
    report = run(tmp_path, forecast_reader_client)
    assert len(records) == 24
    assert len({row[0] for row in records}) == 2
    assert sum(p[1] == "cold.pt" for p in predictions) == 4
    a, c = ([row[1:] for row in chunk] for chunk in (records[:12], records[12:]))
    assert a != c and Counter(a) == Counter(c)
    assert len({r[0] for r in a}) == 12
    assert not {r[0] for r in a} & {r["root"] for r in report["rows"]}
    for press in fixture.PRESSES:
        real = [r[2] for r in a if r[1] == press]
        shuffled = [r[2] for r in c if r[1] == press]
        assert real[-1] == shuffled[-1] and real != shuffled


def test_missing_endpoint_or_client_never_falls_back(tmp_path):
    from scripts.experiments.transfer_rehearsal import run_rehearsal

    local = CandidateBrainEndpoint(
        "other", runner_mode="local_candidate_subprocess", model_path="x"
    )
    for endpoint, client in (
        (None, forecast_reader_client),
        (ENDPOINT, None),
        (local, forecast_reader_client),
    ):
        with pytest.raises(ValueError, match="injected"):
            run_rehearsal(endpoint=endpoint, chat_client=client, scratch=tmp_path)
    assert not list(tmp_path.iterdir())


def test_claimed_write_count_alone_does_not_witness_a_new_action(tmp_path, monkeypatch):
    from scripts.experiments import transfer_history as fixture

    monkeypatch.setattr(fixture, "_strike", lambda tile, choice: len(choice))
    assert fixture.observe(tmp_path, "test-tile", "press_1", "press_1") is None


def test_changing_only_new_tile_state_never_changes_client_input(tmp_path, monkeypatch):
    from scripts.experiments import transfer_history as fixture

    first, second = [], []
    a = run(tmp_path, capture(first, forecast_reader))
    observe = fixture.observe

    def opposite(directory, root, initial, choice):
        if second:
            initial = next(action for action in fixture.PRESSES if action != initial)
        return observe(directory, root, initial, choice)

    monkeypatch.setattr(fixture, "observe", opposite)
    b = run(tmp_path, capture(second, forecast_reader))
    assert first == second and a["requests_sha256"] == b["requests_sha256"]
    for before, after in zip(a["rows"], b["rows"], strict=True):
        assert before["requested_choice"] == after["requested_choice"]
        assert before["observed_outcome"] != after["observed_outcome"]


def test_s5_frame_substitution_fails_before_client(tmp_path, monkeypatch):
    from scripts.experiments import transfer_rehearsal as rehearsal

    client_calls = []
    runner = rehearsal.run_candidate_review_material

    def drop_packet(*, probes, **kwargs):
        probes[0]["prompt"] = probes[0]["prompt"].splitlines()[0]
        return runner(probes=probes, **kwargs)

    monkeypatch.setattr(rehearsal, "run_candidate_review_material", drop_packet)
    with pytest.raises(delivery.DeliveryRefused, match="frame"):
        run(tmp_path, capture(client_calls, forecast_reader))
    assert client_calls == []


@pytest.mark.parametrize("field", ["action", "execution_root_id", "tier"])
def test_returned_forecast_must_match_the_exact_request(tmp_path, monkeypatch, field):
    from scripts.experiments import transfer_history as fixture

    predict = fixture.TransitionLearner.predict_before_action
    calls = []

    def misroute(self, **kwargs):
        if self.calibration_summary()["total_scored"] == 12:
            # Both warm and cold return data from the same wrong call.
            kwargs[field] = {
                "execution_root_id": "f" * 64 + kwargs["action"],
                "action": "press_2" if kwargs["action"] == "press_1" else "press_1",
                "tier": 2,
            }[field]
        return predict(self, **kwargs)

    monkeypatch.setattr(fixture.TransitionLearner, "predict_before_action", misroute)
    with pytest.raises(ValueError, match="forecast ancestry"):
        run(tmp_path, capture(calls, forecast_reader))
    assert not calls


def test_retained_readback_evidence_is_bound_to_the_actual_tile(tmp_path):
    report = run(tmp_path, forecast_reader_client)
    for row in report["rows"]:
        transition = row["state_transition"]
        assert transition["target_path"] == row["root"]
        assert transition["post_sha256"] == sha256(row["observed_action"].encode()).hexdigest()
        changed = transition["pre_sha256"] != transition["post_sha256"]
        assert changed == (row["observed_outcome"] == "WITNESSED_CHANGE")


def test_unsealed_readback_cannot_enter_the_production_learner(tmp_path, monkeypatch):
    from core.actions.os_witness import FileTransitionWitness

    # Unsealed, otherwise perfectly shaped. Do not manufacture the evidence
    # again from a plain dict after the write boundary has been lost.
    monkeypatch.setattr(
        FileTransitionWitness, "mint", staticmethod(lambda **kw: FileTransitionWitness(**kw))
    )
    calls = []
    with pytest.raises(ValueError, match="witness"):
        run(tmp_path, capture(calls, forecast_reader))
    assert not calls
