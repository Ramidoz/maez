"""TEST_ONLY independent synthetic histories. Nothing here is a live Maez proposal."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import shutil
import sqlite3
import struct
import subprocess
import sys

import pytest


def api():
    assert importlib.util.find_spec("core.plastic.mnemonic_organ_forge"), "missing Phase 4 forge"
    from core.plastic import mnemonic_organ_forge

    assert (
        Path(mnemonic_organ_forge.__file__).resolve().parents[2]
        == Path(__file__).resolve().parents[1]
    )
    return mnemonic_organ_forge


NS = 10**9
DAY = 86_400 * NS
PROGRAM = """
def score(row):
    cycles = row["age_days"] / row["recurrence_days"]
    return 1.0 / (1.0 + cycles ** 1.5)
"""


def proposal(f, scale=1.0):
    return f.MnemonicSpec("age_days", "ratio", "recurrence_days", "decay", scale)


def gap(f):
    return f.detect_stubborn_gap(((6, 0.33), (7, 0.29)))


def world(f, start, size, *, drift=False):
    """A changing mix of slow and volatile claims, including stable numeric readings.

    Changes are independently sampled renewal events. A change before the probe
    invalidates the prior. Neither the latent rate nor the change time is a feature.
    In the audit reversal only the old fixed heuristic is well calibrated.
    """
    rng = random.Random(428 + start)
    rows = []
    for i in range(start, start + size):
        # The mix flips at discovery/holdout and again partway through holdout.
        fast_share = (0.2, 0.85, 0.35, 0.7)[(i // 128) % 4]
        scale = rng.uniform(0.12, 0.8) if rng.random() < fast_share else rng.uniform(18, 60)
        age = rng.uniform(0.4, 14)
        numeric = rng.random() < 0.52
        text = "disk at 72%" if numeric else "the queue is empty"
        # A washout separates even the earliest held-out history from discovery.
        at = (10000 + i * 2 + (200 if i >= 128 else 0)) * DAY
        last = at - round(age * 86_400) * NS
        previous = last - round(scale * 86_400 * rng.uniform(0.8, 1.2)) * NS
        times = (previous - round(scale * 86_400) * NS, previous, last)
        history = tuple(
            f.Observation(
                occurred_at=t,
                acquired_at=t + NS,
                root_ancestry=(f"event-{i}-{j}",),
                text=text,
                source_kind="tool_observation" if numeric else "note",
                authorship="sensor" if numeric else "owner",
                trust_tier="observed" if numeric else "lived",
            )
            for j, t in enumerate(times)
        )
        correct = rng.expovariate(1 / scale) > age
        if drift:
            correct = rng.random() < 2 ** (-age / 14) * (max(0.05, 2**-age) if numeric else 1)
        rows.append(
            f.RecallCase(at, history, at + 8 * NS, f"outcome-{i}", "host_verification", correct)
        )
    return tuple(rows)


def submit(f, forge, spec, *, name="tempo", **kwargs):
    kwargs.setdefault("gap", gap(f))
    kwargs.setdefault("discovery", world(f, 0, 128))
    kwargs.setdefault("heldout", world(f, 128, 320))
    return forge.evaluate_and_register(name=name, spec=spec, **kwargs)


def test_requires_two_consecutive_completed_epochs_even_on_submission(tmp_path):
    f = api()
    for errors in ((), ((1, 0.97),), ((1, 0.01), (2, 0.99)), ((1, 0.9), (2, 0.01))):
        assert f.detect_stubborn_gap(errors) is None
    for errors in (((0, 0.9), (1, 0.9)), ((2, 0.8), (2, 0.9)), ((1, math.nan), (2, 1.0))):
        with pytest.raises(ValueError):
            f.detect_stubborn_gap(errors)
    assert isinstance(gap(f), f.MnemonicGap)
    assert gap(f).total_consolidations == 2
    assert f.detect_stubborn_gap(((1, 0.1), (2, 0.4), (3, 0.5)), target="recall")
    with pytest.raises(ValueError):
        replace(gap(f), epoch_errors=((2, 0.9),))
    db = f.MnemonicOrganForge(tmp_path / "trial.db")
    with pytest.raises(ValueError, match="gap"):
        submit(f, db, proposal(f), gap=None)
    assert db.trials() == []


def test_gap_calibration_is_bound_to_the_whole_trailing_window():
    f = api()
    epochs = ((3, 0.08), (4, 0.13), (5, 0.12))
    assert f.detect_stubborn_gap(epochs, min_epochs=3, residual_threshold=0.1) is None
    gap = f.detect_stubborn_gap(epochs, min_epochs=3, residual_threshold=0.08)
    assert gap == f.MnemonicGap(epochs, min_epochs=3, residual_threshold=0.08)
    assert gap.sha256() != replace(gap, min_epochs=2).sha256()
    assert gap.sha256() != replace(gap, residual_threshold=0.07).sha256()
    assert f.detect_stubborn_gap(epochs, min_epochs=4, residual_threshold=0.01) is None
    for bad in (
        dict(min_epochs=0),
        dict(min_epochs=True),
        dict(residual_threshold=math.nan),
        dict(residual_threshold=-0.1),
        dict(residual_threshold=1.1),
    ):
        with pytest.raises(ValueError):
            f.detect_stubborn_gap(epochs, **bad)
        with pytest.raises(ValueError):
            replace(gap, **bad)


@pytest.mark.parametrize(
    "source,author,tier",
    [
        ("user_message", "owner", "LIVED"),
        ("lived_episode", "bonded_dialogue", "LIVED"),
        ("telegram_exchange", "mixed", "LIVED"),
        ("sensor", "sensor", "OBSERVED"),
        ("screen_observation", "system", "OBSERVED"),
        ("tool_observation", "tool", "OBSERVED"),
        ("belief_claim", "owner", "OBSERVED"),
        ("belief_claim", "owner_testimony", "LIVED"),
        ("belief_claim", "tool_witness", "OBSERVED"),
        ("note", "system", "COVENANT"),
    ],
)
def test_canonical_observations_project_real_tiers(source, author, tier):
    from memory.memory_manager import TrustTier

    assert (
        Path(sys.modules[TrustTier.__module__].__file__).resolve().parents[1]
        == Path(__file__).resolve().parents[1]
    )
    f = api()
    case = world(f, 0, 1)[0]
    for trust in (TrustTier[tier], TrustTier[tier].value):
        obs = replace(case.history[-1], source_kind=source, authorship=author, trust_tier=trust)
        row = f.candidate_statistics(replace(case, history=(obs,)))
        for name in ("lived", "observed", "covenant"):
            field = name + "_trust"
            assert row[field] == (name == trust)
            assert f.MnemonicSpec(field).stat == field
            f.MnemonicProgramSpec(f"def score(row): return row[{field!r}]")
        assert row["owner_trust"] == row["lived_trust"]
        assert row["verified_trust"] == row["observed_trust"]


@pytest.mark.parametrize("tier", ["self_observed", "untrusted", "self_authored", "unknown"])
def test_no_observation_source_rescues_ineligible_tier(tier):
    f = api()
    case = world(f, 0, 1)[0]
    obs = replace(case.history[-1], source_kind="user_message", authorship="owner", trust_tier=tier)
    with pytest.raises(ValueError, match="ineligible"):
        f.candidate_statistics(replace(case, history=(obs,)))


@pytest.mark.parametrize(
    "witness", ["host_verification", "owner_correction", "process_exit_only", "workshop"]
)
def test_independent_witnesses_and_exact_subsecond_utc_statistics(witness):
    f = api()
    start = 1_800_000_000 * NS
    history = tuple(
        f.Observation(
            start + t, start + t, (str(t),), "disk at 42%", "tool_observation", "sensor", "verified"
        )
        for t in (1, 2)
    )
    case = f.RecallCase(start + NS // 2, history, start + NS, "exit", witness, True)
    stats = f.candidate_statistics(case)
    assert stats["recurrence_days"] == 1 / DAY
    assert stats["age_days"] == (NS // 2 - 2) / DAY
    assert f.legacy_scores(case)[1] == pytest.approx(2 ** (-stats["age_days"]))
    with pytest.raises(ValueError):
        f.candidate_statistics(replace(case, history=history[::-1]))
    with pytest.raises(ValueError):
        f.candidate_statistics(
            replace(case, history=(history[0], replace(history[1], occurred_at=start + 1)))
        )


@pytest.mark.parametrize(
    "field",
    [
        "exposure_count",
        "recall_count",
        "prior_agreement",
        "self_authored",
        "confirmed",
        "query_at",
        "text",
        "outcome_root",
        "root_ancestry",
        "__class__",
        "age_days + 1",
    ],
)
def test_popularity_and_self_confirmation_are_unrepresentable(field):
    f = api()
    with pytest.raises(ValueError):
        f.MnemonicSpec(field)
    with pytest.raises(ValueError):
        f.MnemonicSpec("age_days", "ratio", field)
    with pytest.raises(ValueError):
        f.MnemonicProgramSpec(f"def score(row): return row[{field!r}]")


@pytest.mark.parametrize(
    "body",
    [
        "import os",
        "return open('config.yaml')",
        "return row.get('recall_count', 0)",
        "return row['self' + '_authored']",
        "return row.__class__",
        "return score(row)",
        "row['age_days'] = 0",
        "return __import__('socket')",
        "return [1] * 2000000",
        "return lambda: 1",
        "return row",
        "while True: pass",
    ],
)
def test_program_closed_surface(body):
    f = api()
    with pytest.raises(ValueError):
        f.MnemonicProgramSpec("def score(row): " + body)


def test_closed_algebra_and_canonical_receipts():
    f = api()
    for kwargs in (
        dict(scale=True),
        dict(scale=math.inf),
        dict(transform="eval"),
        dict(combine="ratio"),
        dict(other="age_days"),
    ):
        with pytest.raises(ValueError):
            f.MnemonicSpec("age_days", **kwargs)
    case = world(f, 0, 1)[0]
    stats = f.candidate_statistics(case)
    assert set(stats) == {
        "age_days",
        "recurrence_days",
        "transition_surprisal",
        "root_diversity",
        "owner_trust",
        "verified_trust",
        "lived_trust",
        "observed_trust",
        "covenant_trust",
        "is_tool",
        "is_note",
    }
    assert stats["root_diversity"] == 3 and stats["transition_surprisal"] >= 0
    for spec in (proposal(f), f.MnemonicProgramSpec(PROGRAM)):
        frozen = spec.canonical_json()
        assert spec.sha256() == sha256(frozen.encode()).hexdigest()
        assert frozen == json.dumps(json.loads(frozen), sort_keys=True, separators=(",", ":"))
        assert spec == type(spec)(**json.loads(frozen))
        receipt = f.rebuild(spec, (case,))
        assert isinstance(receipt, f.RebuildReceipt)
        assert receipt == f.rebuild(spec, (case,))
        assert receipt.spec_sha256 == spec.sha256()
        changed = f.rebuild(spec, (replace(case, confirmed=not case.confirmed),))
        assert changed.history_sha256 != receipt.history_sha256
        assert changed.scores_sha256 == receipt.scores_sha256
        assert receipt.replay_reproducible
        assert len(receipt.sha256()) == 64


def test_equivalent_scales_cannot_claim_another_slot():
    f = api()
    assert proposal(f, 1).sha256() == proposal(f, 1.0).sha256()


def test_projection_rejects_echoes_even_when_called_directly():
    f = api()
    case = world(f, 0, 1)[0]
    with pytest.raises(ValueError):
        f.candidate_statistics(replace(case, history=case.history * 2))
    with pytest.raises(ValueError):
        f.candidate_statistics(
            replace(case, history=(replace(case.history[0], authorship="maez"),))
        )


def test_legacy_ablations_use_actual_regex_and_floor():
    f = api()
    row = world(f, 0, 1)[0]
    for days, text, stale in (
        (1, "69.8% CPU", 0.5),
        (14, "7 uncommitted", 0.05),
        (14, "32k ctx", 1.0),
    ):
        last = replace(row.history[-1], text=text, occurred_at=row.query_at - days * DAY)
        recency, penalty, combined = f.legacy_scores(replace(row, history=(last,)))
        assert recency == pytest.approx(2 ** (-days / 14))
        assert penalty == pytest.approx(stale)
        assert combined == pytest.approx(recency * penalty)


@pytest.mark.parametrize("kind", ["declarative", "bwrap"])
def test_nonstationary_retirement_benchmark(tmp_path, kind):
    f = api()
    spec = proposal(f) if kind == "declarative" else f.MnemonicProgramSpec(PROGRAM)
    db = f.MnemonicOrganForge(tmp_path / "review.db")
    assert db.trials() == []
    rows = world(f, 128, 320)
    train = world(f, 0, 128)
    assert min(c.history[0].occurred_at for c in rows) > train[-1].witnessed_at
    before = repr(rows)
    result = submit(f, db, spec, discovery=train, heldout=rows)
    assert result["status"] == "SHADOW", result
    assert result["slot"] == 0 and result["live_influence"] is False
    assert len(result["gates"]) == 6 and all(result["gates"].values())
    assert result["n"] == 320 and result["discovery_n"] == 128
    assert result["rebuild"] == json.loads(f.rebuild(spec, rows).canonical_json())
    expected = sha256()
    for c in rows:
        previous, last = c.history[-2:]
        age = (c.query_at - last.occurred_at) / DAY
        interval = (last.occurred_at - previous.occurred_at) / DAY
        ratio = age / interval
        forecast = 2.0**-ratio if kind == "declarative" else 1.0 / (1.0 + ratio**1.5)
        expected.update(struct.pack("!d", forecast))
    assert result["rebuild"]["scores_sha256"] == expected.hexdigest()
    assert result["spec_sha256"] == spec.sha256() and before == repr(rows)
    loss = result["brier"]
    assert loss["candidate"] > 0
    for arm in ("incumbent", "recency", "stale", "time_index", "marginal"):
        assert loss["candidate"] < loss[arm]
    assert len(result["placebos"]) == 19 and min(result["placebos"]) > loss["candidate"]
    assert result["rank"] == 1 and result["p"] == 0.05
    assert 0 < result["ci95"][0] <= result["ci95"][1]
    rent = result["rent"]
    assert rent["batches"] == 80 and rent["batch_size"] == 8
    assert rent["zero_cuda_llm"] and 0 < rent["p95_ms"] <= 2
    if kind == "bwrap":
        assert rent["guests"] == 2 and rent["startup_ms"] > 0
    assert db.verify_integrity()
    stored = f.MnemonicOrganForge(tmp_path / "review.db")
    assert stored.trials() == [result] and stored.slot(0)["spec_sha256"] == spec.sha256()
    print(
        kind,
        json.dumps(
            dict(
                brier=loss,
                best_placebo=min(result["placebos"]),
                ci=result["ci95"],
                p=result["p"],
                rent=rent,
            ),
            sort_keys=True,
        ),
    )


def test_refuse_leakage_echo_roots_and_missing_history(tmp_path):
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "trial.db")
    test = world(f, 128, 128)
    case, last = test[0], test[0].history[-1]
    for bad in (
        replace(last, acquired_at=case.query_at),
        replace(last, authorship="maez"),
        replace(last, trust_tier="unknown"),
        replace(last, source_kind="recall"),
        replace(last, root_ancestry=()),
        replace(last, root_ancestry=(case.outcome_root,)),
        replace(last, root_ancestry=("a", "event-0-0")),
        replace(last, root_ancestry=(case.history[0].root_ancestry[0],)),
    ):
        with pytest.raises(ValueError):
            submit(
                f,
                db,
                proposal(f),
                heldout=(replace(case, history=(*case.history[:-1], bad)), *test[1:]),
            )
    for bad in (
        replace(case, witness_kind="maez_agreement"),
        replace(case, confirmed=1),
        replace(case, witnessed_at=case.query_at - 1),
        replace(case, outcome_root="outcome-4"),
        replace(case, history=()),
        replace(case, outcome_root=test[1].outcome_root),
    ):
        with pytest.raises(ValueError):
            submit(f, db, proposal(f), heldout=(bad, *test[1:]))
    with pytest.raises(ValueError):
        submit(f, db, proposal(f), heldout=test[::-1])
    train = world(f, 0, 128)
    late = replace(train[-1], witnessed_at=case.query_at + 1)
    with pytest.raises(ValueError):
        submit(f, db, proposal(f), discovery=(*train[:-1], late))
    assert not db.trials()


def test_negative_controls_ties_blocks_and_small_samples(tmp_path):
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "review.db")
    small = submit(f, db, proposal(f), heldout=world(f, 128, 32))
    assert not small["gates"]["sufficient"] and small["status"] == "rejected"
    balanced = [replace(c, confirmed=bool(i % 2)) for i, c in enumerate(world(f, 0, 128))]
    constant = submit(
        f, db, f.MnemonicProgramSpec("def score(row): return 0.5"), discovery=balanced
    )
    assert constant["rank"] == 20 and constant["p"] == 1.0 and not constant["gates"]["controls"]
    # A repeated within-block rhythm survives every block permutation exactly.
    values = [float(i % 8) for i in range(128)]
    shuffles = list(f._block_shuffles(values))
    assert len(shuffles) == 19 and all(p == values for p in shuffles)
    orderings = list(f._block_shuffles(list(range(128))))
    assert len(set(map(tuple, orderings))) == 19
    for order in orderings:
        assert sorted(order) == list(range(128))
        assert all(order[i] % 8 == i % 8 for i in range(128))
    assert len(db.trials()) == 2 and db.scars() == []


def test_skewed_discovery_marginal_blocks_a_forecast_that_beats_half_and_trend(tmp_path):
    f = api()
    train = [replace(c, confirmed=i >= 32) for i, c in enumerate(world(f, 0, 128))]
    test = [replace(c, confirmed=i % 5 != 0) for i, c in enumerate(world(f, 128, 320))]
    db = f.MnemonicOrganForge(tmp_path / "marginal.db")
    result = submit(
        f, db, f.MnemonicProgramSpec("def score(row): return 0.65"), discovery=train, heldout=test
    )
    assert not result["gates"]["controls"]
    losses = result["brier"]
    assert losses["marginal"] == pytest.approx(0.8 * 0.25**2 + 0.2 * 0.75**2)
    assert losses["marginal"] < losses["candidate"] < min(0.25, losses["time_index"])


def test_seed_controls_permutations_and_both_bootstrap_paths(tmp_path):
    f = api()
    results = []
    for i, seed in enumerate((77, 77, 78)):
        db = f.MnemonicOrganForge(tmp_path / f"seed-{i}.db", seed=seed)
        result = submit(f, db, proposal(f))
        assert db.trials()[0]["seed"] == seed
        results.append((result["placebos"], result["ci95"]))
    assert results[0] == results[1]
    assert all(a != b for a, b in zip(results[1], results[2], strict=True))
    values = [i**2 / 129**2 for i in range(129)]
    assert f._paired_ci(values, seed=77) != f._paired_ci(values, seed=78)
    with pytest.raises(ValueError):
        f.MnemonicOrganForge(tmp_path / "bad.db", seed=True)


def test_configured_rent_applies_at_admission_and_audit(tmp_path, monkeypatch):
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "rent.db", max_p95_ms=3.0)
    ticks = iter(range(0, 10**12, 2_500_000))
    monkeypatch.setattr(f.time, "perf_counter_ns", lambda: next(ticks))
    assert submit(f, db, proposal(f))["status"] == "SHADOW"
    assert db.audit_shadow(0, world(f, 600, 32))["status"] == "SHADOW"
    ticks = iter(range(0, 10**12, 3_000_001))
    assert db.audit_shadow(0, world(f, 700, 32))["reason"] == "rent"
    assert all(t["max_p95_ms"] == 3.0 for t in db.trials())
    for bad in (True, 0, -1, math.nan, math.inf):
        with pytest.raises(ValueError):
            f.MnemonicOrganForge(tmp_path / "bad.db", max_p95_ms=bad)


def test_incomplete_tail_does_not_shift_the_rhythm_or_get_full_block_weight():
    f = api()
    values = [i % 8 for i in range(129)]
    assert all(p == values for p in f._block_shuffles(values))
    # Even the upper 97.5% quantile must not give one favorable case
    # the weight of several blocks.
    low, high = f._paired_ci([0.0] * 128 + [1.0])
    assert 0 <= low <= 1 / 129 <= high < 0.04
    assert f._paired_ci([0.25] * 129) == (0.25, 0.25)


def test_placebo_tie_alone_blocks_admission(tmp_path):
    f = api()
    cases = []
    for i, c in enumerate(world(f, 128, 128)):
        tool = bool(i % 2)
        last = replace(
            c.history[-1],
            source_kind="tool_observation" if tool else "note",
            authorship="sensor" if tool else "owner",
            trust_tier="verified" if tool else "owner",
        )
        cases.append(replace(c, confirmed=tool, history=(*c.history[:-1], last)))
    db = f.MnemonicOrganForge(tmp_path / "review.db")
    result = submit(f, db, f.MnemonicSpec("is_tool"), heldout=cases)
    assert result["brier"]["candidate"] == 0 and result["rank"] == 20
    assert [k for k, v in result["gates"].items() if not v] == ["placebo"]
    assert result["status"] == "rejected"


def test_zero_confidence_bound_alone_blocks_admission(tmp_path, monkeypatch):
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "review.db")
    monkeypatch.setattr(f, "paired_bootstrap_ci", lambda deltas, **kwargs: (0.0, 0.1))
    result = submit(f, db, proposal(f))
    assert [k for k, v in result["gates"].items() if not v] == ["incumbent"]
    assert result["status"] == "rejected"


def test_adverse_receipts_bind_outcomes_even_without_scores(tmp_path, monkeypatch):
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "review.db")
    rows = world(f, 128, 32)
    a = submit(f, db, proposal(f), heldout=rows)
    b = submit(
        f, db, proposal(f), heldout=(replace(rows[0], confirmed=not rows[0].confirmed), *rows[1:])
    )
    assert a["heldout_sha256"] != b["heldout_sha256"]
    submit(f, db, f.MnemonicProgramSpec(PROGRAM))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    later = world(f, 600, 32)
    audit = db.audit_shadow(0, later)
    assert audit["status"] == "dormant" and audit["heldout_sha256"] == f._manifest(later)


def test_host_refuses_excess_rent_and_unreproducible_output(tmp_path, monkeypatch):
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "review.db")
    with monkeypatch.context() as patch:
        ticks = iter(range(0, 10**12, 2_000_001))
        patch.setattr(f.time, "perf_counter_ns", lambda: next(ticks))
        result = submit(f, db, proposal(f))
        assert result["status"] == "rejected" and not result["gates"]["rent"]
    with monkeypatch.context() as patch:
        original = f._declarative
        count = 0

        def drift(spec, row):
            nonlocal count
            count += 1
            return original(spec, row) if count <= 320 else 0.5

        patch.setattr(f, "_declarative", drift)
        result = submit(f, db, proposal(f))
        assert result["status"] == "rejected" and not result["gates"]["invariants"]
    assert all(t["slot"] is None for t in db.trials())


def test_sandbox_is_required_and_bad_outputs_leave_no_slot(tmp_path, monkeypatch):
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "review.db")
    for expr in ("-1", "1 / 0", "1.1", "1 < 2"):
        r = submit(f, db, f.MnemonicProgramSpec("def score(row): return " + expr))
        assert r["status"] == "rejected" and not r["gates"]["invariants"]
    monkeypatch.setattr(shutil, "which", lambda name: None)
    r = submit(f, db, f.MnemonicProgramSpec(PROGRAM))
    assert r["slot"] is None and not r["gates"]["invariants"]
    assert db.verify_integrity() and len(db.trials()) == 5


def test_guest_uses_host_layout_without_multiarch_or_lib64(tmp_path, monkeypatch):
    f = api()
    executable = tmp_path / "base-python"
    executable.touch()
    stdlib = tmp_path / "stdlib"
    stdlib.mkdir()
    monkeypatch.setattr(sys, "base_executable", str(executable), raising=False)
    monkeypatch.setattr(
        f.sysconfig, "get_path", lambda name: str(stdlib) if name == "stdlib" else None
    )
    monkeypatch.setattr(f.sysconfig, "get_config_var", lambda name: None)
    monkeypatch.setattr(shutil, "which", lambda name: "/opt/bin/bwrap" if name == "bwrap" else None)
    is_dir = Path.is_dir
    monkeypatch.setattr(Path, "is_dir", lambda path: path != Path("/lib64") and is_dir(path))
    commands = []

    def capture(command, **kwargs):
        commands.append(command)
        raise OSError("captured")

    monkeypatch.setattr(subprocess, "Popen", capture)
    with pytest.raises(OSError, match="captured"), f._guest(f.MnemonicProgramSpec(PROGRAM)):
        pytest.fail("unexpected guest")
    (cmd,) = commands
    assert cmd[0] == "/opt/bin/bwrap"
    assert str(executable) in cmd and str(stdlib) in cmd and "/lib64" not in cmd
    assert "--unshare-all" in cmd and "--remount-ro" in cmd


def test_forward_scars_never_recycle_or_disturb_a_neighbor(tmp_path):
    f = api()
    path = tmp_path / "ledger.db"
    db = f.MnemonicOrganForge(path)
    first = submit(f, db, proposal(f))
    neighbor = submit(f, db, proposal(f, 1.1), name="other")
    assert neighbor["slot"] == 1
    assert submit(f, db, f.MnemonicSpec("is_tool"))["status"] == "rejected"
    assert db.slot(0)["status"] == "SHADOW"
    assert submit(f, db, proposal(f, 1.2))["slot"] == 2
    assert db.slot(0)["status"] == "dormant"
    assert db.scars()[0]["reason"] == "superseded"
    assert submit(f, db, proposal(f), name="alias")["status"] == "rejected"
    db.demote(2, "hold")
    for slot in range(3, 16):
        assert submit(f, db, proposal(f, 1 + slot / 1000), name=f"other_{slot}")["slot"] == slot
    full = submit(f, db, proposal(f, 1.3), name="other")
    assert full["reason"] == "slots_full" and full["slot"] is None
    db = f.MnemonicOrganForge(path)
    assert db.trials()[0] == first
    assert db.slot(0)["spec_sha256"] == first["spec_sha256"]
    assert db.slot(1)["status"] == "SHADOW" and db.slot(2)["status"] == "dormant"
    assert len(db.scars()) == 2 and db.verify_integrity()


def test_rolling_audit_is_prospective_and_does_not_refit(tmp_path):
    f = api()
    path = tmp_path / "ledger.db"
    db = f.MnemonicOrganForge(path)
    first = submit(f, db, proposal(f))
    with pytest.raises(ValueError):
        db.audit_shadow(0, world(f, 400, 128))
    later = world(f, 600, 128)
    with pytest.raises(ValueError):
        db.audit_shadow(0, (replace(later[0], outcome_root="event-0-0"), *later[1:]))
    assert db.audit_shadow(0, later)["status"] == "SHADOW"
    drift = world(f, 800, 128, drift=True)
    # Even after reopening, audit evidence must be later and root-disjoint.
    db = f.MnemonicOrganForge(path)
    with pytest.raises(ValueError):
        db.audit_shadow(0, (replace(drift[0], outcome_root=later[-1].outcome_root),))
    assert db.audit_shadow(0, drift[:8])["status"] == "SHADOW"
    audit = db.audit_shadow(0, drift[8:])
    assert audit["status"] == "dormant" and audit["rolling_delta"] < 0
    assert db.slot(0)["status"] == "dormant"
    assert db.scars()[0]["reason"] == "prospective_regression"
    assert db.trials()[0] == first and db.verify_integrity()
    with pytest.raises(ValueError):
        db.audit_shadow(0, world(f, 1000, 128))


def test_legacy_seconds_receipt_stays_readable_but_cannot_start_a_nanosecond_audit(
    tmp_path, monkeypatch
):
    f = api()
    path = tmp_path / "legacy.db"
    db = f.MnemonicOrganForge(path)
    replay = f._replay

    def old_receipt(*args):
        scores, receipt, rent = replay(*args)
        return scores, replace(receipt, procedure="mnemonic.v1"), rent

    with monkeypatch.context() as patch:
        patch.setattr(f, "_replay", old_receipt)
        trial = submit(f, db, proposal(f))
    db = f.MnemonicOrganForge(path)
    with pytest.raises(ValueError, match="procedure"):
        db.audit_shadow(0, world(f, 600, 32))
    assert db.verify_integrity() and db.trials() == [trial]


def test_favorable_tail_cannot_hide_a_regressed_window(tmp_path):
    f = api()
    bad = world(f, 600, 128, drift=True)
    good = world(f, 800, 128)
    for i, rows in enumerate((bad + good, bad)):
        db = f.MnemonicOrganForge(tmp_path / f"ledger-{i}.db")
        submit(f, db, proposal(f))
        result = db.audit_shadow(0, rows)
        assert result["status"] == "dormant" and result["rolling_delta"] < 0
        assert result["regressed_at"] == bad[-1].query_at


def test_no_live_authority_even_after_digest_verified_offline_review(tmp_path):
    from core.policies import maintenance_proposals as mp, sandbox_witnesses as sw

    f = api()
    db = f.MnemonicOrganForge(tmp_path / "review.db")
    trial = submit(f, db, proposal(f))
    with pytest.raises(f.ConsentCardRequired):
        db.activate_live(0)
    with pytest.raises(f.ConsentCardRequired):
        db.activate_live(0, proposal={"ratified": True}, witness="passed")
    now = datetime(2026, 1, 1, tzinfo=UTC)
    bundle = db.witness_bundle(0, captured_utc=now)
    assert bundle.witness_kind is sw.SandboxWitnessKind.DRY_RUN_OBSERVATION
    assert trial["spec_sha256"] in json.dumps(bundle.artifacts)
    witnesses = sw.SandboxWitnesses(tmp_path / "witness.db")
    record = witnesses.append(
        sw.construct_witness_record(bond_id="owner", proposal_id="p1", bundle=bundle)
    )
    ref = mp.EvidenceRef(
        "mnemonic_witness",
        sw._digest_json([record.witness_id, record.generation, record.artifact_digest]),
        now,
    )
    proposed = mp.MaintenanceProposal(
        proposal_id="p1",
        bond_id="owner",
        emitted_utc=now,
        scope_class=mp.ProposalScopeClass.RANKING_REFINEMENT,
        diagnosis_digest=ref.ref_digest,
        proposed_patch_ref="sha256:" + trial["spec_sha256"],
        predicted_effect=bundle.predicted_effect_digest,
        sandbox_witness=None,
        evidence_refs=(ref,),
        status=mp.ProposalStatus.PROPOSED,
        ratified_utc=None,
        decline_reason_digest=None,
        witness_status=sw.WitnessStatus.WITNESSED,
    )
    # Exercise the real policy write and readback on TEST_ONLY stores.
    proposals = mp.MaintenanceProposals(tmp_path / "proposals.db")
    preferences = mp.AutonomyPreferences(tmp_path / "preferences.db")
    mp.emit_maintenance_proposal(proposed, store=proposals)
    mp.ratify_maintenance_proposal(
        bond_id="owner",
        proposal_id="p1",
        ratified_utc=now + timedelta(seconds=1),
        store=proposals,
        preference_store=preferences,
        witness_store=witnesses,
        witness_anchor_resolver=lambda _: (
            db.witness_bundle(0, captured_utc=now).staleness_anchors[0].anchor_value
        ),
    )
    card = proposals.get("owner", "p1")
    (pref,) = preferences.preferences_for_bond_and_class(
        "owner", mp.PreferenceClass.MAINTENANCE_RATIFICATION
    )
    next_record = replace(record, generation=2, witness_id="witness-next")
    next_ref = replace(
        ref,
        ref_digest=sw._digest_json(
            [next_record.witness_id, next_record.generation, next_record.artifact_digest]
        ),
    )
    for p, w, owner in (
        (card, record, None),
        (replace(card, bond_id="other"), record, pref),
        (card, replace(record, artifact_digest="hmac-sha256:" + "0" * 64), pref),
        (card, replace(record, observed_effect_digest="hmac-sha256:" + "0" * 64), pref),
        (card, replace(record, generation=2), pref),
        (replace(card, evidence_refs=(next_ref,)), next_record, pref),
        (card, replace(record, staleness_anchors=()), pref),
        (replace(card, status=mp.ProposalStatus.PROPOSED), record, pref),
        (card, record, replace(pref, expressed_by=mp.PreferenceExpressedBy.OWNER_OBSERVED)),
    ):
        with pytest.raises(f.ConsentCardRequired):
            db.activate_live(0, proposal=p, witness=w, owner_preference=owner)
    # A complete review reaches a separate hard stop. No live state exists.
    with pytest.raises(f.ShadowOnly):
        db.activate_live(0, proposal=card, witness=record, owner_preference=pref)
    assert db.slot(0)["status"] == "SHADOW" and db.trials() == [trial]
    db.audit_shadow(0, world(f, 600, 128))
    with pytest.raises(f.ConsentCardRequired):
        db.activate_live(0, proposal=card, witness=record, owner_preference=pref)


def test_ledger_refuses_linked_storage_and_detects_damage(tmp_path):
    f = api()
    path = tmp_path / "trial.db"
    db = f.MnemonicOrganForge(path)
    submit(f, db, proposal(f))
    db.demote(0, "review")
    alias = tmp_path / "other.db"
    alias.symlink_to(path)
    with pytest.raises(ValueError):
        f.MnemonicOrganForge(alias)
    with closing(sqlite3.connect(path)) as con:
        for table in ("trials", "slots", "scars"):
            for statement in (
                f"DELETE FROM {table}",
                f"UPDATE {table} SET payload='{{}}'",
                f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}",
            ):
                with pytest.raises(sqlite3.IntegrityError):
                    con.execute(statement)
        assert db.verify_integrity()
        # Simulate external corruption after disabling SQLite's row-level guards.
        (restore,) = con.execute(
            "SELECT sql FROM sqlite_master WHERE name='trials_update'"
        ).fetchone()
        con.execute("DROP TRIGGER trials_update")
        con.execute("UPDATE trials SET payload=replace(payload,'tempo','other')")
        con.execute(restore)
        con.commit()
    assert not db.verify_integrity()
    with pytest.raises(ValueError):
        db.slot(0)
    with pytest.raises(ValueError):
        submit(f, db, proposal(f, 1.05))


@pytest.mark.parametrize("damage", ["DROP TABLE scars", "DROP TRIGGER slots_delete"])
def test_damaged_schema_never_reopens_as_empty(tmp_path, damage):
    f = api()
    path = tmp_path / "ledger.db"
    db = f.MnemonicOrganForge(path)
    submit(f, db, proposal(f))
    db.demote(0, "review")
    with closing(sqlite3.connect(path)) as con:
        con.execute(damage)
        con.commit()
    assert not db.verify_integrity()
    with pytest.raises(ValueError):
        f.MnemonicOrganForge(path)


def test_double_slash_cannot_alias_reserved_paths(tmp_path, monkeypatch):
    f = api()
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    for name in ("memory", "logs"):
        root = tmp_path / name
        root.mkdir()
        with pytest.raises(ValueError):
            f.MnemonicOrganForge("/" + str(root / "scratch.db"))
        assert not list(root.iterdir())


@pytest.mark.parametrize("variable", ["MAEZ_DATA", "MAEZ_HOME"])
def test_aliased_runtime_configuration_cannot_expose_a_ledger(tmp_path, monkeypatch, variable):
    f = api()
    base = tmp_path / "runtime"
    base.mkdir()
    link = tmp_path / "link"
    link.symlink_to(base)
    for configured in ("/" + str(base), base / ".." / "runtime", link):
        monkeypatch.setenv(variable, str(configured))
        for name in ("memory", "logs"):
            with pytest.raises(ValueError, match="isolated"):
                f._ledger_path(base / name / "ledger.db")


def test_all_ledger_files_use_the_experiment_reader_boundary(tmp_path, monkeypatch):
    from core.plastic import memory_experiment_reader as reader

    calls = set()
    original = reader._isolated_path

    def check(path):
        calls.add(Path(path))
        return original(path)

    monkeypatch.setattr(reader, "_isolated_path", check)
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "ledger.db")
    assert calls == {Path(str(db.path) + suffix) for suffix in ("", "-wal", "-shm", "-journal")}
    linked = tmp_path / "linked.db"
    linked.hardlink_to(db.path)
    with pytest.raises(ValueError):
        f.MnemonicOrganForge(linked)
    with pytest.raises(ValueError):
        f.MnemonicOrganForge(tmp_path / "settings.yaml")


def test_clean_subprocess(tmp_path):
    """Serial child under the same pinned interpreter, no inherited Phase 1 modules."""
    if os.getenv("MNEMONIC_CHILD") != "1":
        mask = os.getenv("MAEZ_TEST_CPU_MASK")
        result = subprocess.run(
            [
                *(["taskset", "-c", mask] if mask else []),
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--basetemp",
                str(tmp_path / "child"),
                __file__ + "::test_clean_subprocess",
            ],
            env=dict(
                os.environ,
                MNEMONIC_CHILD="1",
                PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                PYTHONDONTWRITEBYTECODE="1",
                OMP_NUM_THREADS="1",
                MKL_NUM_THREADS="1",
                OPENBLAS_NUM_THREADS="1",
            ),
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return

    def forbidden(module):
        return (
            module.split(".")[0]
            in {
                "torch",
                "cupy",
                "cuda",
                "nvidia",
                "transformers",
                "openai",
                "ollama",
                "anthropic",
                "llama_cpp",
            }
            or module == "memory.memory_manager"
            or "llm" in module
            or "claude_tier" in module
        )

    violations = []
    guests = []

    def guard(event, args):
        if event == "import" and forbidden(args[0]):
            violations.append(args[0])
        if event in ("open", "ctypes.dlopen") and isinstance(args[0], (str, bytes)):
            # The Phase 0 path guard imports PyYAML via temporal_spine.identity.
            # Opening any YAML data, including identity/config, is still forbidden.
            path = os.fsdecode(args[0]).lower()
            if (
                path.endswith((".yaml", ".yml", ".gguf", ".safetensors"))
                or any(forbidden(part) for part in Path(path).parts)
                or "/dev/nvidia" in path
                or "libcuda" in path
            ):
                violations.append(path)
        if event == "subprocess.Popen":
            guests.append(args[1])
            if args[0] != shutil.which("bwrap"):
                violations.append(args[0])
        if violations:
            raise RuntimeError(str(violations))

    assert not any(map(forbidden, sys.modules))
    sys.addaudithook(guard)
    f = api()
    db = f.MnemonicOrganForge(tmp_path / "trial.db")
    assert submit(f, db, proposal(f))["status"] == "SHADOW"
    assert submit(f, db, f.MnemonicProgramSpec(PROGRAM), name="sandbox")["status"] == "SHADOW"
    assert len(guests) == 2
    assert all("--unshare-all" in cmd and "--remount-ro" in cmd for cmd in guests)
    assert not violations and not any(map(forbidden, sys.modules))
