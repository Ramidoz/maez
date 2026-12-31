"""Decisions 14 and 37. Synthetic, detached witnesses only."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import pytest


def _api():
    from core.evolution import temperament_producers

    return temperament_producers


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _episode(i, axis="caution"):
    present = i % 4 != 0
    episode = f"episode-{i}"
    owner = dict(event_id=f"owner-{i}", bond_id="bond-1", episode_id=episode, kind="user_message")
    if axis == "curiosity":
        source = "drive_driven_curiosity_resolution"
        owner["progress"] = present
        data = dict(probe_progress=[True, True] if present else [True, False, False])
    else:
        source, data = "delivered_axis_observation", dict(delivered=True)
        owner.update(parameter_name=axis, present=present)
    roots = [f"root-{i}"]
    if axis == "curiosity":
        roots = [f"probe-{i}-{j}" for j in range(len(data["probe_progress"]))]
    return dict(
        episode_id=episode,
        seq=i,
        root_ancestry=roots,
        owner=owner,
        taint_labels=["owner_utterance"],
        source_kind=source,
        measurement=data,
    )


def _history(n, axis="caution"):
    return [_episode(i, axis) for i in range(1, n + 1)]


def _pins(rows):
    return {row["episode_id"]: _digest(row) for row in rows}


def _bridge(rows, **kwargs):
    return _api().TemperamentProducerBridge("bond-1", _pins(rows), **kwargs)


def test_no_baseline_and_floor_is_per_parameter():
    from core.evolution.temperament import PARAMETER_NAMES

    empty = dict.fromkeys(PARAMETER_NAMES)
    assert len(empty) == 12
    rows = [
        _episode(i + 1 + 29 * j, name) for j, name in enumerate(PARAMETER_NAMES) for i in range(29)
    ]
    bridge = _bridge(rows)
    assert list(bridge.propose([])) == list(PARAMETER_NAMES)
    assert bridge.propose([]) == bridge.propose(rows * 2) == empty
    assert _bridge(rows[:29], min_witnessed_events=31).propose(rows[:29]) == empty
    for floor in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            _bridge([], min_witnessed_events=floor)


def test_each_channel_needs_its_own_history_and_can_move_both_ways():
    from core.evolution.temperament import PARAMETER_NAMES

    for axis in PARAMETER_NAMES:
        rows = _history(40, axis)
        bridge = _bridge(rows, min_witnessed_events=40)
        assert bridge.propose(rows[:-1]) == dict.fromkeys(PARAMETER_NAMES)
        result = bridge.propose(rows)
        proposal = result[axis]
        assert isinstance(proposal, _api().TemperamentDeltaProposal)
        assert proposal.parameter_name == axis and proposal.applied is False
        assert proposal.evidence_count == 40
        assert proposal.distinct_roots == (90 if axis == "curiosity" else 40)
        assert proposal.proposed_value == 7.5
        lo, hi = proposal.uncertainty_ci95
        assert 0 <= lo < proposal.proposed_value < hi <= 10
        assert all(result[key] is None for key in result if key != axis)
        assert bridge.propose([]) == dict.fromkeys(PARAMETER_NAMES)


@pytest.mark.parametrize(
    "source,measurement",
    [
        ("verification_uptake", dict(opportunity=True, verified=True)),
        ("delivered_turn", dict(delivered=True, initiated=True)),
        ("repair_persistence", dict(initial_failure=True, verified_retry=True)),
        ("cadence", dict(turn_complete=True, waited_for_turn_end=True)),
        ("competence_proprioceptor", dict(p_error=0.5, error=False)),
        ("competence_proprioceptor", dict(p_error=1.0, error=True)),
    ],
)
def test_even_pinned_mechanics_never_become_temperament(source, measurement):
    rows = _history(40)
    for row in rows:
        del row["owner"]["parameter_name"], row["owner"]["present"]
        row.update(source_kind=source, measurement=measurement)
    assert all(p is None for p in _bridge(rows).propose(rows).values())


@pytest.mark.parametrize("graded", [False, True])
def test_explicit_bonded_observations_cover_all_twelve_axes(graded):
    from core.evolution.temperament import PARAMETER_NAMES

    rows = []
    for axis in PARAMETER_NAMES:
        for _ in range(4):
            row = _episode(len(rows) + 1, "warmth")
            owner = row["owner"]
            owner["parameter_name"] = axis
            if graded:
                del owner["present"]
                owner["value"] = (0, 0.25, 0.5, 1)[len(rows) % 4]
            rows.append(row)
    proposals = _bridge(rows, min_witnessed_events=4).propose(rows)
    assert all(p is not None for p in proposals.values())
    for name, proposal in proposals.items():
        assert proposal.parameter_name == name
        assert proposal.proposed_value == (4.375 if graded else 7.5)
        assert not proposal.applied


@pytest.mark.parametrize("bad", [-0.1, 1.01, "1", True, False, None])
def test_invalid_or_double_graded_observation_abstains(bad):
    rows = _history(30, "warmth")
    owner = rows[-1]["owner"]
    owner.update(value=0.5)
    assert _bridge(rows).propose(rows)["warmth"] is None
    del owner["present"]
    owner["value"] = bad
    assert _bridge(rows).propose(rows)["warmth"] is None


def test_provenance_is_exact_order_independent_and_bound_to_the_witnesses():
    rows = _history(40)
    frozen = deepcopy(rows)
    bridge = _bridge(rows)
    p = bridge.propose(rows)["caution"]
    assert p == bridge.propose(reversed(rows + rows))["caution"]
    assert rows == frozen
    assert p.provenance_digest == _digest(
        ["temperament.v2", "caution", 30, [_digest(r) for r in rows]]
    )
    radius = 10 * math.sqrt(math.log(40) / 80)
    assert p.uncertainty_ci95 == pytest.approx((7.5 - radius, 7.5 + radius))
    with pytest.raises(FrozenInstanceError):
        p.applied = True
    rows[0]["root_ancestry"] = ["different"]
    revised = _bridge(rows).propose(rows)["caution"]
    assert revised.proposed_value == p.proposed_value
    assert revised.provenance_digest != p.provenance_digest
    print("caution", asdict(p))


@pytest.mark.parametrize("observed", [True, False])
def test_no_pseudocount_even_at_the_ends_of_the_scale(observed):
    rows = _history(30)
    for row in rows:
        row["owner"]["present"] = observed
    p = _bridge(rows).propose(rows)["caution"]
    assert p.proposed_value == (10 if observed else 0)
    lo, hi = p.uncertainty_ci95
    assert 0 <= lo <= p.proposed_value <= hi <= 10 and hi > lo


def test_root_overlap_sequence_echoes_and_reused_owner_events_never_buy_sample_size():
    rows = _history(30)
    for i, row in enumerate(rows):
        row["root_ancestry"].append(f"extra-{i}")
    assert _bridge(rows).propose(rows)["caution"].distinct_roots == 60
    for fault in ("overlap", "sequence", "owner", "missing", "duplicate", "blank"):
        bad = deepcopy(rows)
        if fault == "overlap":
            bad[-1]["root_ancestry"][-1] = bad[0]["root_ancestry"][-1]
        elif fault == "sequence":
            bad[-1]["seq"] = bad[0]["seq"]
        elif fault == "owner":
            bad[-1]["owner"]["event_id"] = bad[0]["owner"]["event_id"]
        else:
            bad[-1]["root_ancestry"] = {"missing": [], "duplicate": ["r", "r"], "blank": [" "]}[
                fault
            ]
        assert _bridge(bad).propose(bad)["caution"] is None, fault
    # Conflicts invalidate both projections, even if one would clear the floor.
    rows.append(_episode(31))
    rows[-1]["root_ancestry"].append(rows[0]["root_ancestry"][0])
    assert _bridge(rows).propose(reversed(rows))["caution"] is None


def test_detached_custody_index_is_frozen_and_not_a_claim_in_the_input():
    rows = _history(30)
    index = _pins(rows)
    bridge = _api().TemperamentProducerBridge("bond-1", index)
    assert bridge.propose(rows)["caution"].evidence_count == 30
    assert _bridge(rows[1:]).propose(rows)["caution"] is None
    rows[0]["owner"]["present"] = False
    index.update(_pins(rows))
    assert bridge.propose(rows)["caution"] is None
    assert _bridge(rows).propose(rows)["caution"] is not None


@pytest.mark.parametrize(
    "source",
    ["self_authored_prose", "external_web", "web_tainted", "suppression", "tool_result", "unknown"],
)
def test_even_pinned_disallowed_sources_and_mixed_taint_abstain(source):
    rows = _history(29)
    last = _episode(30)
    for change in (
        dict(source_kind=source),
        dict(taint_labels=["owner_utterance", source]),
        {source: True},
        dict(measurement=dict(last["measurement"], provenance=source)),
    ):
        batch = rows + [dict(last, **change)]
        assert all(p is None for p in _bridge(batch).propose(batch).values())


@pytest.mark.parametrize("tag", ["self_authored_prose", "external_web", "web_tainted"])
def test_clean_projection_cannot_reuse_a_pinned_contaminated_root(tag):
    rows = _history(30)
    other = _episode(31)
    other["taint_labels"].append(tag)
    other["root_ancestry"].append(rows[0]["root_ancestry"][0])
    # Unattested junk has no authority even to disqualify an independent sample.
    assert (
        _bridge(rows).propose(rows + [other])["caution"] == _bridge(rows).propose(rows)["caution"]
    )
    rows.append(other)
    assert _bridge(rows).propose(reversed(rows))["caution"] is None


def test_curiosity_probe_is_not_an_independent_owner_outcome():
    rows = _history(30, "curiosity")
    rows[0]["owner"]["event_id"] = rows[0]["root_ancestry"][0]
    assert _bridge(rows).propose(rows)["curiosity"] is None


def test_axis_observation_cannot_name_a_new_axis():
    for label in ("unknown", "", None):
        rows = _history(30, "warmth")
        for row in rows:
            row["owner"]["parameter_name"] = label
        assert all(p is None for p in _bridge(rows).propose(rows).values())


def test_only_attributed_bonded_closed_measurements_count():
    for axis, invalid in (
        ("caution", {"verified": 1}),
        ("caution", {"opportunity": False}),
        ("confidence", {"error": None}),
        ("confidence", {"p_error": 2.0}),
        ("confidence", {"p_error": True}),
        ("persistence", {"initial_failure": False}),
        ("patience", {"turn_complete": False}),
        ("proactiveness", {"delivered": False}),
        ("curiosity", {"probe_progress": [False, True]}),
        ("warmth", {"delivered": False}),
    ):
        rows = _history(30, axis)
        rows[-1]["measurement"].update(invalid)
        assert _bridge(rows).propose(rows)[axis] is None
    for change in (
        dict(kind="approval"),
        dict(bond_id="other"),
        dict(episode_id="episode-1"),
        dict(event_id=""),
        dict(parameter_name="curiosity"),
        dict(present=None),
        dict(web_tainted=True),
    ):
        rows = _history(30, "joy")
        rows[-1]["owner"].update(change)
        assert _bridge(rows).propose(rows)["joy"] is None
    rows = _history(30, "curiosity")
    rows[-1]["owner"]["progress"] = False
    assert _bridge(rows).propose(rows)["curiosity"] is None


def _signal():
    """Twelve dominant, non-orthonormal known directions plus a weak hidden one."""
    import numpy as np

    rng = np.random.default_rng(177)
    basis, _ = np.linalg.qr(rng.normal(size=(24, 24)))
    known = basis[:12].copy()
    known[1:] += 0.4 * known[0]
    baseline = rng.normal(size=(200, 12)) @ known * 20 + rng.normal(size=24)
    scores = rng.normal(size=(200, 1)) * 3
    noise = rng.normal(size=(200, 24)) * 0.4
    return baseline + scores * basis[12] + noise, known, basis[12], baseline


def test_hidden_axis_orthogonal_wordless_stable_and_beats_all_default_permutations():
    import numpy as np

    telemetry, known, planted, _ = _signal()
    original = telemetry.copy()
    detector = _api().ThirteenthAxisDiscovery()
    p = detector.discover(telemetry, known)
    assert isinstance(p, _api().LatentAxisProposal)
    assert p == detector.discover(telemetry.copy(), known.copy())
    assert np.array_equal(original, telemetry)
    assert isinstance(p.weights, tuple) and len(p.weights) == 24
    assert np.linalg.norm(p.weights) == pytest.approx(1)
    assert np.max(np.abs(known @ p.weights)) < 1e-12
    cosine = abs(planted @ p.weights)
    assert cosine > 0.99
    assert p.weights[np.argmax(np.abs(p.weights))] > 0
    # Independent projection and covariance eigensolve in the original space.
    centered = telemetry - telemetry.mean(axis=0)
    residual = centered - centered @ np.linalg.pinv(known) @ known
    eigen = np.linalg.eigvalsh(residual.T @ residual)
    assert p.explained_variance_ratio == pytest.approx(eigen[-1] / eigen.sum())
    assert 0.70 <= p.split_stability <= 1
    assert len(set(p.placebo_ratios)) == 199
    assert 0 < min(p.placebo_ratios) <= max(p.placebo_ratios) < p.explained_variance_ratio
    assert p.placebo_rank == 1 and p.p_value == 1 / 200
    assert p.applied is False
    values = asdict(p)
    assert values.pop("content_hash") == _digest(values)
    assert len(bytes.fromhex(values.pop("input_digest"))) == 32
    assert not any(isinstance(v, str) for v in values.values())
    assert detector.discover(-telemetry, known).content_hash != p.content_hash
    with pytest.raises(FrozenInstanceError):
        p.applied = True
    print(
        f"200 episodes: cosine={cosine:.9f} explained={p.explained_variance_ratio:.9f} "
        f"stability={p.split_stability:.9f} max_null={max(p.placebo_ratios):.9f} "
        f"rank={p.placebo_rank}/200 p={p.p_value} hash={p.content_hash}"
    )


def test_pure_isotropic_noise_never_admitted_on_seeded_cohort():
    import numpy as np

    detector = _api().ThirteenthAxisDiscovery()
    known = _signal()[1]
    discoveries = [
        seed
        for seed in range(100)
        if detector.discover(np.random.default_rng(seed).normal(size=(200, 24)), known) is not None
    ]
    assert discoveries == []
    print(f"isotropic controls: {len(discoveries)}/100")


def test_no_axis_from_roundoff_or_a_constant_half_or_insufficient_variance():
    import numpy as np

    data, known, _, baseline = _signal()
    detector = _api().ThirteenthAxisDiscovery()
    assert detector.discover(baseline, known) is None
    assert detector.discover(np.full_like(data, 0.1), known) is None
    data[100:] = baseline[100:]
    assert detector.discover(data, known) is None
    assert detector.discover(data[:29], known) is None
    strict = _api().ThirteenthAxisDiscovery(min_excess_over_null=0.99)
    assert strict.discover(_signal()[0], known) is None


def test_strong_but_rotating_factor_fails_chronological_split():
    import numpy as np

    known = np.eye(24)[:12]
    data = np.zeros((200, 24))
    scores = np.random.default_rng(19).normal(size=(200, 1))
    data[:100, 12:18] = 2 * scores[:100]
    data[100:, 18:] = scores[100:]
    detector = _api().ThirteenthAxisDiscovery()
    assert detector.discover(data[:100], known) is not None
    assert detector.discover(data[100:], known) is not None
    assert detector.discover(data, known) is None


def test_split_threshold_and_independent_covariance_check_of_all_placebos():
    import numpy as np

    known = np.eye(24)[:12]
    data = np.zeros((200, 24))
    first, second = np.repeat([1.0, 0.0], 6), np.repeat([0.0, 1.0], 6)
    scores = np.tile([-1.0, 1.0], 50)[:, None]
    data[:100, 12:] = scores * first
    detector = _api().ThirteenthAxisDiscovery(min_stability=0.70, n_permutations=19, seed=14)
    for cosine in (0.699, 0.701):
        data[100:, 12:] = scores * (cosine * first + math.sqrt(1 - cosine**2) * second)
        p = detector.discover(data, known)
        if cosine < 0.70:
            assert p is None
            continue
        assert p.split_stability == pytest.approx(cosine)
        # In these coordinates the complement is exactly the trailing 12 columns.
        rng = np.random.default_rng(14)
        for ratio in p.placebo_ratios:
            shuffled = rng.permuted(data[:, 12:], axis=0)
            eigen = np.linalg.eigvalsh(np.cov(shuffled.T))
            assert ratio == pytest.approx(eigen[-1] / eigen.sum())


def test_between_half_offset_cannot_borrow_stability_from_a_different_direction():
    import numpy as np

    known = np.eye(24)[:12]
    data = np.zeros((200, 24))
    data[:, 12:18] = np.tile([-1.0, 1.0], 100)[:, None]
    detector = _api().ThirteenthAxisDiscovery()
    assert detector.discover(data, known) is not None
    # Both halves agree on the first signal, but the pooled PCA now selects
    # a direction with zero within-half variance in either half.
    data[100:, 18:] = 20
    assert detector.discover(data, known) is None


def test_variance_preserving_null_ties_cannot_win_even_for_a_stable_rank_one_signal():
    import numpy as np

    data = np.zeros((200, 24))
    data[:, -1] = np.arange(200)
    assert _api().ThirteenthAxisDiscovery().discover(data, np.eye(24)[:12]) is None


def test_requires_finite_telemetry_and_at_most_twelve_known_directions():
    import numpy as np

    data, known, _, _ = _signal()
    detector = _api().ThirteenthAxisDiscovery()
    for bad in (np.vstack((known, known[0])), known[:, :-1], known * 0, {"unknown": known[0]}):
        with pytest.raises(ValueError):
            detector.discover(data, bad)
    with pytest.raises(ValueError):
        detector.discover(np.ma.array(data, mask=True), known)
    with pytest.raises(ValueError):
        detector.discover(data, np.ma.array(known, mask=True))
    with pytest.raises(ValueError):
        detector.discover(data, {"warmth": np.ma.array(known[0], mask=True)})
    data[0, 0] = math.nan
    with pytest.raises(ValueError):
        detector.discover(data, known)
    for bad in (
        dict(min_episodes=3),
        dict(min_episodes=True),
        dict(min_stability=1.5),
        dict(min_excess_over_null=-1),
        dict(min_excess_over_null=math.nan),
        dict(n_permutations=18),
        dict(n_permutations=19.5),
        dict(seed=-1),
        dict(seed=False),
    ):
        with pytest.raises(ValueError):
            _api().ThirteenthAxisDiscovery(**bad)
    with pytest.raises(FrozenInstanceError):
        detector.n_permutations = 1


@pytest.mark.parametrize("count", [0, 3, 7, 12])
def test_project_only_the_known_span_and_record_which_axes(count):
    import numpy as np
    from core.evolution.temperament import PARAMETER_NAMES

    rng = np.random.default_rng(36)
    axes = np.eye(16)[:count]
    if count:
        axes[-1] = axes[0]  # fewer independent directions than known labels
    data = rng.normal(size=(150, count)) @ axes
    data[:, -3:] += rng.normal(size=(150, 1))
    names = PARAMETER_NAMES[-count:] if count else ()
    named = dict(zip(names, axes, strict=True))
    detector = _api().ThirteenthAxisDiscovery(n_permutations=19)
    p = detector.discover(data, named)
    assert p.projected_axes == names and p.projected_rank == max(0, count - 1)
    assert p.explained_variance_ratio == pytest.approx(1)
    assert np.allclose(axes @ p.weights, 0)
    positional = detector.discover(data, axes)
    assert positional.projected_axes == PARAMETER_NAMES[:count]
    if not count:
        assert detector.discover(data, []) == positional == p
    elif count < 12:
        assert p.input_digest != positional.input_digest


def test_permutation_margin_split_and_all_settings_are_sealed():
    data, axes, _, _ = _signal()
    settings = dict(
        min_episodes=30, min_stability=0.6, min_excess_over_null=0.01, n_permutations=19, seed=14
    )

    def discover(**changes):
        return _api().ThirteenthAxisDiscovery(**(settings | changes)).discover(data, axes)

    p = discover()
    assert len(p.placebo_ratios) == 19
    assert (
        discover(min_excess_over_null=p.explained_variance_ratio - max(p.placebo_ratios) + 1e-6)
        is None
    )
    assert discover(min_episodes=201) is None
    assert discover(min_stability=1.0) is None
    for key, value in zip(settings, (31, 0.61, 0.02, 20, 15), strict=True):
        assert discover(**{key: value}).input_digest != p.input_digest


def test_wide_cohort_can_beat_null_below_a_quarter_of_residual_variance():
    import numpy as np

    rng = np.random.default_rng(19)
    data = rng.normal(size=(500, 48))
    data += rng.normal(size=(500, 1)) * 0.4
    p = _api().ThirteenthAxisDiscovery(n_permutations=39).discover(data, [])
    assert max(p.placebo_ratios) < p.explained_variance_ratio < 0.25


def test_isolated_shadow_execution():
    root = Path(__file__).resolve().parents[1]
    if not os.environ.get("TEMPERAMENT_TEST_CHILD"):
        result = subprocess.run(
            [
                *(["taskset", "-c", mask] if (mask := os.getenv("MAEZ_TEST_CPU_MASK")) else []),
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--capture=no",
                "--noconftest",
                f"{__file__}::test_isolated_shadow_execution",
            ],
            cwd=root,
            env=dict(
                TEMPERAMENT_TEST_CHILD="1",
                PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                PYTHONDONTWRITEBYTECODE="1",
                OMP_NUM_THREADS="1",
                MKL_NUM_THREADS="1",
                OPENBLAS_NUM_THREADS="1",
                LD_LIBRARY_PATH=os.getenv("LD_LIBRARY_PATH", ""),
                TMPDIR=os.environ.get("TMPDIR", "/tmp"),
            ),
            text=True,
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0 and "1 passed" in result.stdout, result.stdout + result.stderr
        return

    def forbidden(name):
        return any(
            part in name.lower()
            for part in (
                "torch",
                "nvidia",
                "cuda",
                "cupy",
                "llama",
                "llm",
                "transformers",
                "openai",
                "anthropic",
                "claude_tier",
                "core.plastic.bridge",
            )
        )

    attempted = []

    def guard(event, args):
        if (
            (event == "import" and forbidden(args[0]))
            or event in {"socket.connect", "subprocess.Popen", "sqlite3.connect"}
            or (event == "open" and str(args[0]).endswith((".yaml", ".yml", ".db")))
        ):
            attempted.append(event)
            raise AssertionError(event)

    assert "core.evolution.temperament_producers" not in sys.modules
    sys.addaudithook(guard)
    module = _api()
    assert Path(module.__file__).resolve() == root / "core/evolution/temperament_producers.py"
    from core.evolution import temperament

    assert Path(temperament.__file__).resolve() == root / "core/evolution/temperament.py"
    rows = _history(30)
    assert _bridge(rows).propose(rows)["caution"].applied is False
    assert module.ThirteenthAxisDiscovery().discover(*_signal()[:2]).applied is False
    assert not attempted
    assert not [name for name in sys.modules if forbidden(name)]
