"""Phase 2A. Synthetic sensor windows, never a claim about Maez's life or use."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import sysconfig
from time import perf_counter_ns
from types import SimpleNamespace

import numpy as np
import pytest

from core.learning.recognition import holm_bonferroni, paired_bootstrap_ci
from core.memory.lived_recall import _stem
from core.memory.root_ancestry import RootAncestry
from core.plastic.memory_experiment_reader import digest
from core.plastic.memory_lens_evaluator import _paired_p
from core.plastic.memory_lens_forge import _check, validate_output
from scripts.memory_retrospective_miss_census import lexical_baseline


def api():
    from core.plastic import associative_weaver, situation_coder

    return associative_weaver, situation_coder


def situation(i=0):
    return dict(
        entities=["device:usb", "process:mixer"],
        rhythm_features=dict(
            gap_percentile=0.85, time_sin=np.sin(i), time_cos=np.cos(i), cadence_ratio=1.3
        ),
        felt_duration=dict(felt_elapsed_s=103, felt_value=0.6),
        body_state=dict(cpu=0.63, ram=0.8, gpu=0.1, thermal=61, jetson_pulse=1, rtt_ms=12),
        prior_event_kinds=("socket_opened", "file_changed", "process_started"),
        cue_tokens=["listening", "headphones", f"channel{i}"],
        granted_flows=["memory_experiment"],
    )


def test_competing_role_binding_sequence_and_sensed_bins():
    from core.plastic import situation_coder as sc

    row = situation()
    full, structure, lexical = "vsa_full.v1", "vsa_structural_only.v1", "vsa_lexical_only.v1"
    x = sc.encode_situation(row)
    assert x.shape == (8192,) and x.dtype == np.float32
    assert np.linalg.norm(x) == pytest.approx(1, abs=1e-6)
    assert np.array_equal(x, sc.encode_situation(dict(reversed(row.items())), contract=full))
    hashes = {sc.contract_digest(c) for c in (full, structure, lexical)}
    assert len(hashes) == 3 and all(len(bytes.fromhex(h)) == 32 for h in hashes)
    with pytest.raises(ValueError):
        sc.encode_situation(row, contract="invented")
    for key in row.keys() - {"granted_flows"}:
        assert not np.array_equal(
            x, sc.encode_situation({k: v for k, v in row.items() if k != key})
        )
    swapped = dict(row, prior_event_kinds=row["prior_event_kinds"][::-1])
    other = sc.encode_situation(swapped)
    assert not np.array_equal(x, other)
    assert np.allclose(sc.batch_cosine(x, [x, -x, 2 * other]), [1, -1, x @ other])
    assert np.array_equal(
        sc.encode_situation(row, contract=structure),
        sc.encode_situation(dict(row, cue_tokens=[]), contract=structure),
    )
    assert np.array_equal(
        sc.encode_situation(row, contract=lexical), sc.encode_situation(swapped, contract=lexical)
    )
    assert not sc.encode_situation(dict(row, granted_flows=[]), contract=lexical).any()
    assert not sc.encode_situation(dict(row, granted_flow_ids=[]), contract=lexical).any()
    with pytest.raises(ValueError):
        sc.encode_situation(dict(row, body_state={"cpu": float("nan")}))


def test_tier_three_stripped_before_binding_even_in_lexical_channel():
    from core.plastic.situation_coder import encode_situation

    row = situation()
    ref = encode_situation(row)
    person = dict(id="person:42", name="Marigold", third_party=True)
    for update in ({}, {"consent": False}, {"consent": 1}, {"consent": True, "consent_tier": 3}):
        polluted = dict(
            row,
            entities=[*row["entities"], person | update],
            cue_tokens=[*row["cue_tokens"], "marigold"],
        )
        assert np.array_equal(encode_situation(polluted), ref)
    approved = dict(person, consent=True)
    allowed = encode_situation(dict(row, entities=[*row["entities"], approved]))
    assert not np.array_equal(ref, allowed)
    assert np.array_equal(
        allowed, encode_situation(dict(row, entities=[*row["entities"], dict(approved, age=37)]))
    )
    assert not encode_situation(dict(row, third_party=True)).any()
    assert not encode_situation(dict(row, metadata={"decision2_consent_tier": "tier_3"})).any()


def test_denial_wins_across_aliases_and_duplicated_ids():
    _, sc = api()
    denied = dict(id="person:42", name="Marigold", third_party=True, consent=False)
    entities = ["Marigold", dict(denied, consent=True), denied]
    assert not sc.encode_situation(entities=entities, cue_tokens="marigold").any()
    assert not sc.encode_situation(entities=[{"id": "unknown", "name": "Marigold"}]).any()
    assert not sc.encode_situation(entities=[{"id": "unclassified"}]).any()
    assert not sc.encode_situation(
        entities=[{"id": "unknown", "third_party": True, "aliases": ["Marigold"]}],
        prior_event_kinds=["Marigold"],
    ).any()


def test_metadata_entities_share_the_same_redaction_and_provenance_checks():
    aw, sc = api()
    denied = dict(id="person:42", name="Marigold", third_party=True, consent=False)
    assert not sc.encode_situation(
        entities=[dict(denied, consent=True)],
        cue_tokens="Marigold",
        metadata={"entities": [denied]},
    ).any()
    service = dict(id="service:sync", kind="service")
    assert sc.encode_situation(metadata={"entities": [service]}).any()
    pair = small(1)[0]
    for bad in ({"authorship": "brain"}, {"origin": "generated"}, {"source_kind": "reasoning"}):
        item = dict(service, metadata=bad)
        assert not aw.AssociativeWeaver().observe_transition(
            replace(pair, record=dict(pair.record, entities=[item]))
        )


def test_entity_source_markers_cannot_be_laundered_as_a_sensor():
    aw, _ = api()
    pair = small(1)[0]
    service = dict(id="service:sync", type="service", metadata={"origin": "brain_inference"})
    assert not aw.AssociativeWeaver().observe_transition(
        replace(pair, record=dict(pair.record, entities=[service]))
    )


def test_denial_propagates_across_other_id_fields():
    _, sc = api()
    person = dict(id="person:42", kind="person", consent=True)
    denied = dict(person, id="raw:1", canonical_id="person:42", consent=False)
    assert not sc.encode_situation(entities=[person, denied]).any()


def test_no_tainted_nomination_or_cache_identity_for_redacted_fields():
    aw, _ = api()
    lens = aw.AssociativeWeaver().fit_transitions(small(16))
    _, case, bank, _ = list(windows())[-1]
    ctx, row = case["context"], bank[0]
    assert lens.rank(ctx, [dict(row, metadata={"web_tainted": True})]) == []
    assert lens.rank(dict(ctx, metadata={"authorship": "brain"}), bank) == []
    taint = [{"id": "process:x", "kind": "process", "external_untrusted": True}]
    assert lens.rank(ctx, [dict(row, text=None, entities=taint)]) == []
    assert lens.rank(dict(ctx, cue="", entities=taint), bank) == []
    for name in ("Marigold", "Hibiscus"):
        person = dict(id="person:42", name=name, third_party=True)
        assert not lens.rank(ctx, [dict(row, entity=name, entities=[person], text=name)])
        mixed = dict(row, text=name, granted_flows=[], entities=[person, "device:disk"])
        assert lens.rank(ctx, [mixed]) == [row["source_id"]]
    assert len(lens._cache) <= 1


# Synthetic telemetry. Two meanings per ambiguous cue. An unrelated lexical
# neighbour for each pair is in every candidate bank, for every method.
SCENES = (
    ("tuning fork vibrating", "vocal pitch drifting", "pitch deck revision"),
    ("stadium floodlights dimmed", "muddy pitch inspection", "pitch deck revision"),
    ("router handshake refused", "ethernet port unreachable", "port wine inventory"),
    ("cargo lift offline", "vessel awaiting port clearance", "port wine inventory"),
    ("radiator paused", "cold draft upstairs", "draft lottery results"),
    ("autosave frozen", "unfinished draft recovered", "draft lottery results"),
    ("battery warning flashed", "charge almost gone", "legal charge withdrawn"),
    ("payment receipt posted", "card charge pending", "legal charge withdrawn"),
    ("baker weighing flour", "kitchen scale blinking", "map scale adjusted"),
    ("piano lid opened", "minor scale rehearsal", "map scale adjusted"),
    ("door latch jammed", "spare key missing", "answer key uploaded"),
    ("usb disconnected", "shift key stuck", "answer key uploaded"),
    ("platform sign blinking", "last train cancelled", "bridal train fitting"),
    ("accelerator memory depleted", "model train interrupted", "bridal train fitting"),
    ("wind advisory issued", "fallen branch reported", "branch office schedule"),
    ("checkout failed", "remote branch renamed", "branch office schedule"),
)


def stamp(minutes):
    return (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minutes)).isoformat()


def ancestry(key, *roots):
    return RootAncestry(
        artifact_id=key,
        derivation_kind="temporal_cooccurrence",
        authoritative_root_ids=roots or (key,),
        root_coverage="known",
        epistemic_type={"provenance_source": "tool_observation", "trust_tier": "observed"},
    )


def lexical_features(text):
    stems = {_stem(w) for w in text.split()}
    return stems | {("^" + w + "$")[i : i + 3] for w in stems for i in range(len(w))}


def windows():
    """Ten chronological daily windows, new source IDs, roots and order each day."""
    aw, _ = api()
    rng = random.Random(701)
    for day in range(10):
        start = day * 1440
        messages = [r[0] for r in SCENES] + sorted({r[2] for r in SCENES})
        bank = {}
        for j, msg in enumerate(rng.sample(messages, len(messages))):
            bank[msg] = dict(
                source_id=f"s{rng.getrandbits(64):016x}",
                text=msg + rng.choice(("", " hourly", " daily", " at dawn")),
                entity="",
                skill_name="",
                occurred_at_utc=stamp(start + j),
                acquired_at_utc=stamp(start + j + 1),
            )
        for j, scene in enumerate(rng.sample(range(len(SCENES)), len(SCENES))):
            msg, cue, _ = SCENES[scene]
            # A change of wording in the held-out period, for every scene.
            suffix = rng.choice(("", " today", " again")) if day < 7 else " now"
            context = dict(
                cue=cue + suffix, skill_name="", entity="", query_time_utc=stamp(start + 60 + j)
            )
            record = bank[msg]
            assert not set(record["text"].split()) & set(context["cue"].split())
            assert lexical_features(record["text"]).isdisjoint(lexical_features(context["cue"]))
            pair = aw.Transition(
                dict(record, origin="sensor"),
                dict(context, origin="sensor"),
                ancestry(f"window-{day}-{scene}"),
            )
            yield pair, dict(context=context, records=[record]), list(bank.values()), scene


def small(n=8):
    return [w[0] for w in list(windows())[:n]]


@pytest.mark.parametrize("tier", [0, "raw"])
def test_storage_and_action_tiers_are_not_consent(tier):
    _, coder = api()
    row = dict(event_kind="file_changed", tier=tier, metadata={"tier": tier})
    assert coder.encode_situation(row).any()
    for field in ("consent_tier", "decision2_consent_tier"):
        assert not coder.encode_situation(row | {field: 3}).any()


@pytest.mark.parametrize("tag", [{"kind": "service"}, {"type": "tool"}, {"kind": "skill"}])
def test_named_structural_entities_keep_their_identity(tag):
    _, coder = api()
    item = dict(id="unit:42", name="Relay", **tag)
    assert coder.encode_situation(entities=[item]).any()
    for extra in (
        {"id": "person:42"},
        {"id": "third_party:42"},
        {"authorship": "third_party"},
        {"third_party": True},
        {"consent_tier": 1},
        {"decision2_consent_tier": 2},
        {"type": "person"},
        {"kind": "third_party"},
    ):
        assert not coder.encode_situation(entities=[item | extra]).any()
    assert not coder.encode_situation({"name": "Relay", "cue_tokens": "Relay"}).any()


def test_bond_scope_applies_to_rows_entities_and_replayed_lens(tmp_path):
    aw, coder = api()
    scope = "bond-b"
    item = dict(id="service:lamp", kind="service", metadata={"bond_id": scope})
    row = dict(bond_scope=scope, entities=[item])
    assert coder.encode_situation(row, bond_scope=scope).any()
    assert not coder.encode_situation(row).any()
    assert not coder.encode_situation(entities=[item]).any()
    assert not coder.encode_situation(row | {"speaker_id": "owner"}, bond_scope=scope).any()
    pair = small(1)[0]
    pair = replace(pair, record=pair.record | row, context=dict(pair.context, tenant_id=scope))
    lens = aw.AssociativeWeaver(bond_scope=scope)
    assert lens.observe_transition(pair)
    assert not aw.AssociativeWeaver().observe_transition(pair)
    assert lens.spec_sha256 != aw.AssociativeWeaver().spec_sha256
    path = tmp_path / "scoped"
    lens.fit_transitions().save_state(path)
    assert type(lens).load_state(path).bond_scope == scope


def test_frozen_sensor_inventory_and_trust_lineage():
    from core.body.subscribed.event_stream import EVENT_KINDS

    aw, _ = api()
    pair = small(1)[0]
    for kind in EVENT_KINDS | {
        "world_observation",
        "tool_execution_receipt",
        "sensor",
        "tool_observation",
        "screen_observation",
    }:
        assert aw.AssociativeWeaver().observe_transition(
            replace(pair, record=dict(pair.record, source_kind=kind))
        ), kind
    for kind in ("page_read", "telegram_exchange", "reddit_post", "reasoning"):
        assert not aw.AssociativeWeaver().observe_transition(
            replace(pair, record=dict(pair.record, source_kind=kind))
        )


@pytest.mark.parametrize("source", ["system", "covenant"])
@pytest.mark.parametrize("taint", ["process_exit_only", "covenant"])
def test_covenant_sensor_and_nested_lineage(source, taint):
    aw, _ = api()
    pair = small(1)[0]
    trust = dict(provenance_source=source, trust_tier="covenant", trust_and_taint=taint)
    item = dict(id="device:1", kind="device", metadata=trust)
    record = dict(pair.record, entities=[item], metadata=trust, **trust)
    pair = replace(pair, record=record, ancestry=replace(pair.ancestry, epistemic_type=trust))
    assert aw.AssociativeWeaver().observe_transition(pair)
    item["metadata"] = trust | {"external_untrusted": True}
    assert not aw.AssociativeWeaver().observe_transition(pair)


def test_structural_textless_transition_binds_to_projected_views():
    aw, _ = api()
    pair, case, *_ = next(windows())
    item = dict(id="service:db", kind="service")
    pair = replace(
        pair,
        record=dict(pair.record, text=None, entities=[item]),
        context=dict(pair.context, cue="", event_kind="process_exited"),
    )
    case["records"][0]["text"] = None
    case["context"]["cue"] = ""
    lens = aw.AssociativeWeaver()
    assert lens.observe_transition(pair)
    assert lens.fit([case]).receipt.effective_independent_evidence == 1
    item["kind"] = "person"
    item["consent"] = True
    lens.observe_transition(pair)
    assert lens.fit([case]).receipt.effective_independent_evidence == 0


def test_low_rank_input_is_its_own_ceiling():
    aw, _ = api()
    pairs = [
        replace(
            p,
            record=dict(p.record, text=f"reading{i % 2}"),
            context=dict(p.context, cue=f"cue{i % 2}"),
        )
        for i, p in enumerate(small(16))
    ]
    lens = aw.AssociativeWeaver().fit_transitions(pairs)
    assert lens.receipt.collapse_guard_ok
    assert 1 < lens.receipt.input_effective_rank <= 2.0001
    assert lens.receipt.effective_rank_ratio == pytest.approx(
        lens.receipt.svd_effective_rank / lens.receipt.input_effective_rank
    )


def test_weaver_rank_floor_is_sealed():
    aw, _ = api()
    a = aw.AssociativeWeaver()
    b = aw.AssociativeWeaver(spec=aw.WeaverSpec(min_rank_ratio=0.75))
    assert a.spec.min_rank_ratio == 0.5 and a.spec_sha256 != b.spec_sha256
    for bad in (0, 1.1, True, float("nan")):
        with pytest.raises(ValueError):
            aw.WeaverSpec(min_rank_ratio=bad)


def test_prefix_and_exact_phase_one_views_with_bound_evidence_only():
    aw, _ = api()
    training = list(windows())[:16]
    cases = [c for _, c, _, _ in training]
    lens = aw.AssociativeWeaver()
    assert lens.fit(cases).receipt.effective_independent_evidence == 0
    before = lens.state_digest
    for pair, _, _, _ in training:
        assert lens.observe_transition(pair)
    assert lens.state_digest == before
    with lens.session():
        lens.fit(cases)
    assert lens.receipt.effective_independent_evidence == len(cases)
    assert lens.receipt.collapse_guard_ok
    _, case, bank, _ = list(windows())[-1]
    ctx = case["context"]
    ids = _check(ctx, bank)
    assert validate_output(ids, lens.rank(ctx, bank))
    with pytest.raises(ValueError):
        lens.rank(cases[-1]["context"], cases[-1]["records"])
    for key in ("acquired_at_utc", "occurred_at_utc"):
        with pytest.raises(ValueError):
            lens.rank(ctx, [dict(bank[0], **{key: ctx["query_time_utc"]})])
    with pytest.raises(ValueError):
        lens.rank(ctx, [bank[0], bank[0]])
    with pytest.raises(ValueError):
        lens.fit([dict(case, target_ref="hidden")])
    with pytest.raises(ValueError):
        lens.rank(dict(ctx, target_ref="hidden"), bank)
    # A source ID is insufficient to certify a new projection of that source.
    lens.observe_transition(training[0][0])
    altered = dict(cases[0], records=[dict(cases[0]["records"][0], text="substituted")])
    assert lens.fit([altered]).receipt.effective_independent_evidence == 0


def test_phase_one_deepcopy_and_restored_refit_are_idempotent(tmp_path):
    aw, _ = api()
    lens = aw.AssociativeWeaver()
    training = list(windows())[:16]
    cases = [case for _, case, *_ in training]
    for pair, *_ in training:
        lens.observe_transition(pair)
    lens.fit(cases)
    lens.save_state(tmp_path / "snap")
    for clone in (deepcopy(lens), aw.AssociativeWeaver.load_state(tmp_path / "snap")):
        assert clone.fit(cases).state_digest == lens.state_digest
    assert lens.fit_transitions(small(16)).receipt.generation == 1
    assert lens.fit_transitions(small(17)).receipt.generation == 2


def test_late_context_acquisition_defers_training_cutoff():
    aw, _ = api()
    pairs = small(16)
    pairs[0] = replace(pairs[0], context=dict(pairs[0].context, acquired_at_utc=stamp(30000)))
    lens = aw.AssociativeWeaver().fit_transitions(pairs)
    _, case, bank, _ = list(windows())[-1]
    with pytest.raises(ValueError, match="training"):
        lens.rank(case["context"], bank)


def test_phase_one_repeated_fit_with_unbound_views_and_shared_roots(tmp_path):
    aw, _ = api()
    lens = aw.AssociativeWeaver()
    training = list(windows())[:18]
    for pair, *_ in training[:16]:
        lens.observe_transition(pair)
    lens.observe_transition(replace(training[16][0], ancestry=training[0][0].ancestry))
    cases = [case for _, case, *_ in training]
    lens.fit(cases)
    assert lens.receipt.effective_independent_evidence == 16
    lens.save_state(tmp_path / "mixed")
    copy = aw.AssociativeWeaver.load_state(tmp_path / "mixed")
    assert copy.fit(cases).state_digest == lens.state_digest


def test_structural_only_recall_resolves_identical_text_by_history_order():
    aw, _ = api()
    # Same events and identical query across all eight routes. No text flow.
    from itertools import permutations

    histories = list(permutations(("read", "pulse", "close", "write")))[::3]
    training, candidates = [], []
    for i, p in enumerate(small(32)):
        route = i % len(histories)
        row = dict(p.record, text=None, event_kind=f"event:{route}", granted_flows=[])
        ctx = dict(p.context, cue="port", prior_event_kinds=histories[route], granted_flows=[])
        training.append(replace(p, record=row, context=ctx))
        if i < len(histories):
            candidates.append({k: v for k, v in row.items() if k != "origin"})
    spec = aw.WeaverSpec(contract="vsa_structural_only.v1", codebook_sizes=(8,), limit=1)
    model = aw.AssociativeWeaver(spec=spec).fit_transitions(training)
    assert model.receipt.collapse_guard_ok
    for i, history in enumerate(histories):
        ctx = dict(
            cue="port",
            query_time_utc=stamp(5000),
            entity="",
            skill_name="",
            prior_event_kinds=history,
            granted_flows=[],
        )
        assert model.rank(ctx, candidates[::-1]) == [candidates[i]["source_id"]]


def test_echo_weight_is_one_and_external_or_inferred_never_trains():
    aw, _ = api()
    first, *rest = small()
    clean = aw.AssociativeWeaver().fit_transitions([first, *rest])
    copies = [
        replace(first, ancestry=replace(first.ancestry, artifact_id=f"copy{i}")) for i in range(9)
    ]
    reflections = [
        replace(
            p,
            ancestry=replace(p.ancestry, derivation_kind="reasoning"),
            record=dict(p.record, text="a self reflection"),
        )
        for p in copies
    ]
    dirty = [
        replace(first, ancestry=ancestry(str(i)), record=first.record | bad)
        for i, bad in enumerate(
            (
                {"external_untrusted": True},
                {"metadata": {"web_tainted": True}},
                {"trust_and_taint": "untrusted_external"},
                {"origin": "user_utterance"},
                {"source_kind": "external_web"},
                {"authorship": "external"},
                {"provenance_source": "claude_tier_response"},
                {"third_party": True},
                {"metadata": {"bond_scope": "other"}},
                {"granted_flows": []},
                {"source_type": "reasoning"},
                {"speaker_id": "other"},
                {"layer": "INFERRED"},
                {"entities": [{"id": "process:blocked", "external_untrusted": True}]},
            )
        )
    ]
    dirty.extend(
        (
            replace(
                first, context=dict(first.context, origin="brain_inference"), ancestry=ancestry("b")
            ),
            replace(
                first, context=dict(first.context, external_untrusted=True), ancestry=ancestry("c")
            ),
            replace(first, ancestry=replace(ancestry("d"), root_coverage="partial")),
            replace(first, ancestry=replace(ancestry("e"), authoritative_root_ids=())),
            replace(
                first, ancestry=replace(ancestry("f"), epistemic_type={"trust_tier": "untrusted"})
            ),
            replace(first, ancestry=replace(ancestry("missing"), epistemic_type={})),
        )
    )
    lens = aw.AssociativeWeaver()
    for pair in dirty + reflections:
        assert not lens.observe_transition(pair)
    lens.fit_transitions([*dirty, *reflections, first, *copies, *rest])
    assert lens.receipt.effective_independent_evidence == len(rest) + 1
    assert lens.state_digest == clean.state_digest
    overlap = replace(first, ancestry=ancestry("overlap", first.ancestry.artifact_id, "new-root"))
    assert lens.fit_transitions([first, overlap]).receipt.effective_independent_evidence == 2


def test_svd_blocks_rank_one_even_at_zero_contrastive_loss():
    aw, _ = api()
    pairs = small(16)
    repeated = [
        replace(p, record=dict(p.record, text="bell"), context=dict(p.context, cue="bell"))
        for p in pairs
    ]
    lens = aw.AssociativeWeaver().fit_transitions(repeated)
    receipt = lens.receipt
    assert receipt.loss == pytest.approx(0, abs=1e-6)
    assert receipt.svd_effective_rank == pytest.approx(1, abs=1e-4)
    # Even retaining all available rank cannot rescue a rank-one input.
    assert receipt.input_effective_rank == pytest.approx(1, abs=1e-4)
    assert receipt.effective_rank_ratio == pytest.approx(1, abs=1e-4)
    assert not receipt.collapse_guard_ok and lens.collapse_detected
    assert max(receipt.codebook_entropy.values()) == 0
    _, case, records, _ = list(windows())[-1]
    assert lens.rank(case["context"], records) == []
    assert lens.concept_ids(repeated[0]) == []
    tiny = aw.AssociativeWeaver(spec=aw.WeaverSpec(rank_cap=2, codebook_sizes=(2,)))
    assert tiny.fit_transitions(repeated).collapse_detected


def test_unchanged_shuffle_is_not_a_control():
    aw, _ = api()
    pairs = small()
    constant = [replace(p, context=dict(p.context, cue="identical")) for p in pairs]
    with pytest.raises(ValueError, match="shuffle"):
        aw.AssociativeWeaver().fit_time_shuffled_control(constant, seed=1)


def test_symmetric_infonce_handles_sharp_logits_and_repeated_endpoints():
    aw, _ = api()
    # (a,x), (b,x), (b,y) — both x columns are positives for both b rows.
    x = np.array([[1], [2], [2]], dtype=np.float32)
    y = np.array([[3], [3], [4]], dtype=np.float32)
    assert aw._positive_mask(x, y).tolist() == [
        [True, True, False],
        [True, True, True],
        [True, True, True],
    ]
    logits = np.array([[-900, 900], [900, -900]], dtype=np.float32)
    with np.errstate(invalid="raise", divide="raise"):
        loss, grad = aw._contrast(logits, np.eye(2, dtype=bool), np.ones(2, dtype=np.float32))
    assert loss == pytest.approx(1800)
    assert np.allclose(grad, [[-0.5, 0.5], [0.5, -0.5]])


def test_chronological_zero_overlap_against_lexical_cosine_and_shuffle():
    aw, sc = api()
    data = list(windows())
    cut = len(data) * 7 // 10
    train, held = [p for p, *_ in data[:cut]], data[cut:]
    assert max(p.context["query_time_utc"] for p in train) < min(
        r["occurred_at_utc"] for _, _, bank, _ in held for r in bank
    )
    assert {p.ancestry.artifact_id for p in train}.isdisjoint(
        p.ancestry.artifact_id for p, *_ in held
    )
    lens = aw.AssociativeWeaver(spec=aw.WeaverSpec(seed=13, codebook_sizes=(8, 32)))
    lens.fit_transitions(train)
    control = lens.fit_time_shuffled_control(train, seed=304)
    receipt = lens.receipt
    assert receipt.input_manifest_digest == control.receipt.input_manifest_digest
    assert lens.spec_sha256 == control.spec_sha256 and lens.state_digest != control.state_digest
    assert lens.state["parameters"] != control.state["parameters"]
    assert receipt.collapse_guard_ok and control.receipt.collapse_guard_ok
    assert receipt.effective_rank_ratio >= 0.50
    assert set(receipt.codebook_entropy) == {"8", "32"}
    assert all(h > 0 for h in receipt.codebook_entropy.values())
    concepts = lens.concept_ids(train[0])
    assert len(concepts) == 2
    for k, name in zip((8, 32), concepts, strict=True):
        assert re.fullmatch(rf"concept:gen1:k{k}:c[0-9]+", name) and int(name.split(":c")[-1]) < k

    hits = {key: [] for key in ("lexical", "cosine", "shuffle", "pam")}
    scenes = []
    for pair, case, bank, scene in held:
        ctx = case["context"]
        target = pair.record["source_id"]
        words = ctx["cue"]
        lexical = lexical_baseline([SimpleNamespace(**r) for r in bank], words)
        raw = sc.batch_cosine(
            sc.encode_situation(cue_tokens=words),
            [sc.encode_situation(cue_tokens=r["text"]) for r in bank],
        )
        scenes.append(scene)
        hits["lexical"].append(int(lexical[:1] == [target]))
        hits["cosine"].append(int(bank[int(raw.argmax())]["source_id"] == target))
        for method, model in (("shuffle", control), ("pam", lens)):
            ranked = model.rank(ctx, bank)
            assert ranked  # a collapsed or abstaining control would not be evidence
            hits[method].append(int(ranked[0] == target))

    print("hit@1", {k: sum(v) for k, v in hits.items()}, "of", len(held), receipt)
    assert sum(hits["lexical"]) == 0 and sum(hits["cosine"]) <= len(held) * 0.1
    assert sum(hits["pam"]) >= len(held) * 0.75
    p_values = {}
    for baseline in ("lexical", "cosine", "shuffle"):
        diffs = np.subtract(hits["pam"], hits[baseline])
        # Keep repeat windows of the same template together. Conservative
        # paired sign test on scene wins, bootstrap the paired scene means.
        grouped = [float(np.mean(diffs[np.equal(scenes, j)])) for j in range(len(SCENES))]
        interval = paired_bootstrap_ci(grouped, seed=736)
        p_values[baseline] = _paired_p(np.sign(grouped).tolist())
        print(baseline, interval, p_values[baseline])
        assert interval[0] > 0
    assert all(holm_bonferroni(p_values, alpha=0.01).values())


def test_rebuild_receipt_disk_bytes_tamper_and_replay(tmp_path):
    aw, _ = api()
    pairs = small(16)
    lens = aw.AssociativeWeaver().fit_transitions(pairs)
    file, again = tmp_path / "first", tmp_path / "again"
    assert lens.receipt.replay_reproducible is True
    for sha in (
        lens.spec_sha256,
        lens.state_digest,
        lens.receipt.procedure_sha256,
        lens.receipt.input_manifest_digest,
        lens.receipt.contract_digest,
    ):
        assert len(bytes.fromhex(sha)) == 32
    lens.save_state(file)
    assert b"vocal pitch" not in file.read_bytes()
    restored = aw.AssociativeWeaver.load_state(file)
    replay = aw.AssociativeWeaver().fit_transitions(pairs)
    assert restored.receipt == lens.receipt == replay.receipt
    _, case, records, _ = list(windows())[-1]
    for other in (restored, replay):
        other.save_state(again)
        assert again.read_bytes() == file.read_bytes()
        assert other.rank(case["context"], records) == lens.rank(case["context"], records)
        assert other.concept_ids(pairs[0]) == lens.concept_ids(pairs[0])
    state = json.loads(file.read_text())
    state["state"]["receipt"]["collapse_guard_ok"] = False
    file.write_text(json.dumps(state))
    with pytest.raises(ValueError):
        aw.AssociativeWeaver.load_state(file)


def test_guard_cannot_be_changed_by_reference_or_an_inconsistent_resealed_verdict(tmp_path):
    aw, _ = api()
    lens = aw.AssociativeWeaver().fit_transitions(small(16))
    before = lens.state_digest
    entropy = lens.receipt.codebook_entropy
    try:
        entropy["8"] = 0
    except TypeError:
        pass
    assert lens.state_digest == before
    file = tmp_path / "inconsistent"
    lens.save_state(file)
    data = json.loads(file.read_text())
    data.pop("state_digest")
    data["state"]["receipt"]["svd_effective_rank"] = 1
    data["state_digest"] = digest(data)
    file.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        aw.AssociativeWeaver.load_state(file)


def test_wake_cost_and_immutability():
    aw, sc = api()
    data = list(windows())
    lens = aw.AssociativeWeaver().fit_transitions([p for p, *_ in data[:32]])
    assert lens.receipt.collapse_guard_ok
    before = lens.state_digest
    encode, retrieval, capture, uncached = [], [], [], []
    for i in range(256):
        pair, case, bank, _ = data[-1 - i % 48]
        features = situation(i)
        start = perf_counter_ns()
        sc.encode_situation(features)
        encode.append((perf_counter_ns() - start) / 1e6)
        ctx = case["context"] | {k: v for k, v in features.items() if k != "cue_tokens"}
        start = perf_counter_ns()
        ids = lens.rank(ctx, bank)  # includes fresh encoding plus a reusable candidate bank
        retrieval.append((perf_counter_ns() - start) / 1e6)
        assert ids
        if i % 2 == 0:
            lens._cache.clear()  # replay with cold candidate projections
            start = perf_counter_ns()
            cold_ids = lens.rank(ctx, bank)
            uncached.append((perf_counter_ns() - start) / 1e6)
            assert ids == cold_ids
        start = perf_counter_ns()
        assert lens.observe_transition(pair)
        capture.append((perf_counter_ns() - start) / 1e6)
    assert before == lens.state_digest
    p95 = [float(np.percentile(t, 95)) for t in (encode, retrieval, capture, uncached)]
    print("p95 ms (encode, encode+rank, observe, uncached rank)", p95, "bank", len(bank))
    assert p95[0] < 1 and max(p95) < 2


def test_isolated_cpu_subprocess_audit(tmp_path):
    script = """
import sys
sys.path[:0] = sys.argv[1:3]
seen = []
def guard(event, args):
    if event == 'import' and any(t in args[0].lower() for t in
            ('torch', 'cuda', 'llm', 'openai', 'anthropic', 'ollama', 'cupy', 'transformers')):
        seen.append(args[0])
        raise RuntimeError(args[0])
    if event == 'open' and 'entity_semantics.local.yaml' in str(args[0]):
        seen.append('yaml')
        raise RuntimeError('mapping')
sys.addaudithook(guard)
from core.plastic.associative_weaver import AssociativeWeaver, Transition
from core.memory.root_ancestry import RootAncestry
from pathlib import Path
model = AssociativeWeaver()
for i in range(16):
    row = dict(source_id=str(i), text='sound'+str(i), skill_name='', entity='',
               occurred_at_utc='2025-01-01T00:00:00Z', acquired_at_utc='2025-01-01T00:00:00Z')
    ctx = dict(cue='record'+str(i), entity='', skill_name='', query_time_utc='2025-02-01T00:00:00Z')
    proof = RootAncestry(str(i),'temporal_cooccurrence',(),(str(i),),'known',
                         {'provenance_source':'tool_observation','trust_tier':'observed'})
    assert model.observe_transition(Transition(dict(row, origin='sensor'),dict(ctx, origin='sensor'),proof))
model.fit_transitions()
assert model.receipt.collapse_guard_ok
model.save_state(sys.argv[3])
loaded = AssociativeWeaver.load_state(sys.argv[3])
assert loaded.rank(dict(ctx, query_time_utc='2025-03-01T00:00:00Z'), [row]) == ['15']
assert len(list(Path('/proc/self/task').iterdir())) <= 2
assert not seen, seen
"""
    child = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(Path(__file__).resolve().parents[1]),
            sysconfig.get_path("purelib"),
            str(tmp_path / "audit"),
        ],
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert child.returncode == 0, child.stderr
