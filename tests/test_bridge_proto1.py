"""Pytest only: CUDA_VISIBLE_DEVICES="" taskset -c 16-31 .venv/bin/python -B -m pytest -p no:cacheprovider tests/test_bridge_proto1.py

Import standalone leaves directly, never the daemon's plastic package.
"""

import ctypes as ct
import importlib
import subprocess
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("/home/rohit/llama.cpp-release/source/llama.cpp-b9596")


@pytest.fixture(scope="module")
def modules():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT / "core/plastic"))
        patch.syspath_prepend(str(ROOT / "scripts/experiments"))
        yield tuple(
            importlib.import_module(m)
            for m in ("native_bridge", "bridge_proto1", "bridge_proto1_eval")
        )


def test_standalone_leaves_exist():
    for name in (
        "core/plastic/native_bridge.py",
        "core/plastic/bridge_proto1.py",
        "scripts/experiments/bridge_proto1_eval.py",
    ):
        assert (ROOT / name).is_file(), name


def test_exact_release_layouts(modules):
    """Compile assertions only. The nearby diffusion header differs from this release."""
    n, _, _ = modules
    src = ['#include "llama.h"', "#include <cstddef>"]
    for cls, name in [
        (n.ModelParams, "llama_model_params"),
        (n.ContextParams, "llama_context_params"),
        (n.Batch, "llama_batch"),
        (n.Traits, "ggml_type_traits"),
        (n.TensorPrefix, "ggml_tensor"),
    ]:
        if cls != n.TensorPrefix:
            src.append(f"static_assert(sizeof({name})=={ct.sizeof(cls)});")
        for field, typ in cls._fields_:
            src.append(f"static_assert(offsetof({name},{field})=={getattr(cls, field).offset});")
            src.append(f"static_assert(sizeof({name}::{field})=={ct.sizeof(typ)});")
    subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-fsyntax-only",
            "-I",
            str(SOURCE / "include"),
            "-I",
            str(SOURCE / "ggml/include"),
            "-x",
            "c++",
            "-",
        ],
        input="\n".join(src),
        check=True,
        text=True,
    )


def test_positions_and_input_contract(modules):
    n, b, _ = modules
    np.testing.assert_array_equal(n.positions(7, 3), [[7, 8, 9]] * 3 + [[0, 0, 0]])
    for args in [([], [], []), ([0], [1, 2], [1]), ([0], [np.nan], [0]), ([[1]], [[1]], [[1]])]:
        with pytest.raises(ValueError):
            b.ExperienceIngredients(*args)
    a = np.array([0.0, -1.0])
    x = b.ExperienceIngredients(a, -a, a)
    a[:] = 9.0
    np.testing.assert_array_equal(x.rows, [[0, -1], [0, 1], [0, -1]])


def test_projection_uses_convex_token_rows_not_words(modules):
    _, b, _ = modules
    anchors = np.eye(4, 7)
    translator = b.Translator(anchors)
    x = b.ExperienceIngredients([0, 2], [1, -1], [0, 0])
    soft = translator.encode(x)
    assert soft.shape == (3, 7)
    np.testing.assert_allclose(soft.sum(axis=1), 1)
    assert (soft >= 0).all() and not soft[:, 4:].any()
    np.testing.assert_allclose(soft[-1], anchors.mean(axis=0))
    np.testing.assert_allclose(translator.encode(x, corrective=True)[:3], soft)
    assert len(translator.encode(x, corrective=True)) > len(soft)
    with pytest.raises(ValueError):
        b.Translator(np.eye(3)).encode(x)


def test_unsteered_resonance_changes_and_ties_abstain(modules):
    _, b, _ = modules
    a = b.ExperienceIngredients([0], [1], [3])
    c = b.ExperienceIngredients([0], [2], [1])
    traces = [a.rows @ np.array([[2.0, -1.0]]), c.rows @ np.array([[1.0, 1.0]])]
    assert b.choose(a, traces).index == 0
    assert b.choose(c, traces).index == 1
    assert b.choose(a, traces * 2).index is None
    assert b.choose(a, [np.ones((3, 2))]).index is None


def test_signed_transfer_against_all_shifts_no_fitted_test_labels(modules):
    _, b, _ = modules
    rng = np.random.default_rng(32)
    train, test = rng.normal(size=(2, 16, 2))
    m = rng.normal(size=(2, 10))
    decoder = b.Readback.fit(train @ m, train)
    pred = decoder.predict(test @ m)
    np.testing.assert_allclose(pred, test, atol=1e-10)
    res = b.survival(test, pred, decoder.prior)
    assert not res.avaktavya and res.rank == 1 and res.shifts == len(test)
    for bad in [-test, np.roll(test, -1, axis=0), np.zeros_like(test)]:
        assert b.survival(test, bad, decoder.prior).avaktavya
    flat = np.ones_like(test)
    assert b.survival(flat, flat, decoder.prior).avaktavya
    assert b.survival(test[:1], test[:1], decoder.prior).avaktavya
    periodic = np.tile(test[:2], (8, 1))
    assert b.survival(periodic, periodic, decoder.prior).avaktavya
    with pytest.raises(ValueError):
        b.survival(test, test * np.inf, decoder.prior)


def test_same_endpoint_collapse_vs_corrected_order_and_pair_failures(modules):
    _, b, run = modules
    data = run.pairs(np.random.default_rng(2), 8)
    x = np.stack([v.rows for v in data])
    np.testing.assert_array_equal(x[::2, -1], x[1::2, -1])
    np.testing.assert_array_equal(x[::2, 0], x[1::2, 1])
    assert not np.array_equal(x[::2, 0], x[1::2, 0])
    truth = run.targets(data)
    assert truth.shape == (16, 2)
    mute = np.repeat(x[:, -1], 2, axis=1)
    assert b.judge(truth, mute, truth.mean(0)).avaktavya
    ok = b.judge(truth, truth, truth.mean(0))
    assert not ok.avaktavya and ok.unsayable_pairs == ()
    hidden = truth.copy()
    hidden[1] = hidden[0]
    partial = b.judge(truth, hidden, truth.mean(0))
    assert partial.avaktavya and partial.unsayable_pairs == (0,)


def test_corrective_route_cannot_leak_test_labels(modules):
    _, b, run = modules
    x = run.pairs(np.random.default_rng(5), 7)
    assert b.judge(run.targets(x), np.ones((14, 2)), np.zeros(2)).avaktavya

    # All messages encoded independently. The nuisance prompt is state independent.
    class Stub:
        def probe(self, prompt, **kwargs):
            calls.append((prompt, kwargs))
            return b.BridgeEcho(np.zeros(3), np.zeros(8))

    calls = []
    tr = b.Translator(np.eye(2, 3))
    for state in x:
        tr.evoke(Stub(), "?", state, "cvec", corrective=True)
    for (prompt, kw), state in zip(calls, x, strict=True):
        assert prompt == "?" and set(kw) == {"cvec"}
        np.testing.assert_allclose(kw["cvec"], tr.encode(state, corrective=True) - tr.center)


@pytest.fixture(scope="module")
def native(modules):
    n, _, _ = modules
    with n.NativeBridge("4b") as api:
        yield api


def test_generation_reads_real_prehead_and_cadence(native):
    assert native.arch == "qwen35" and native.backend == "CPU"
    assert "libggml-cuda" not in Path("/proc/self/maps").read_text()
    gen = native.generate("The sequence begins with", 4)
    assert len(gen.tokens) == 4
    assert gen.hidden.shape == (4, native.width) and np.isfinite(gen.hidden).all()
    assert gen.intervals_s.shape == (4,) and (gen.intervals_s > 0).all()
    assert gen.tokens[0] == np.argmax(gen.before.logits)
    assert gen.before.hidden.shape == (native.width,)
    assert not np.array_equal(gen.before.hidden, gen.hidden[0])
    # Reconstruct selected logits independently, allowing for quantized input dot products.
    ids = np.arange(0, native.vocab_size, native.vocab_size // 128)
    head = native.output_rows(ids)
    for row, logits in [(gen.before.hidden, gen.before.logits), (gen.hidden[-1], gen.after.logits)]:
        assert np.corrcoef(head @ row, logits[ids])[0, 1] > 0.99
    assert gen.tokens[-1] == np.argmax(
        native.probe([*native.tokenize("The sequence begins with"), *gen.tokens[:-1]]).logits
    )


def test_multiplane_embd_matches_text_and_cvec_clears(native):
    ids = native.tokenize("Once upon a time there was a quiet village")
    rows = native.token_rows(ids)
    baseline = native.probe(ids)
    by_input = native.probe(ids[-2:], embd=rows[:-2])
    by_split = native.probe(ids[-2:], prefix=ids[:-2])
    np.testing.assert_allclose(by_input.hidden, by_split.hidden, atol=1e-5, rtol=1e-5)
    assert np.argmax(by_input.logits) == np.argmax(baseline.logits)
    c = rows[:3] - rows[:3].mean(0)
    shifted = native.probe(ids, cvec=c)
    neutral = native.probe(ids, cvec=np.zeros_like(c))
    assert np.linalg.norm(shifted.hidden - neutral.hidden) > 0
    assert np.linalg.norm(shifted.logits - neutral.logits) > 0
    np.testing.assert_array_equal(native.probe(ids).hidden, baseline.hidden)
    for bad in [[], [-1], [native.vocab_size], [1.5], [0] * (native.capacity + 1)]:
        with pytest.raises(ValueError):
            native.probe(bad)
    with pytest.raises(ValueError):
        native.probe(ids, embd=np.ones((2, native.width - 1)))
    with pytest.raises(ValueError):
        native.probe(ids, cvec=c, embd=rows)


def test_disallow_unknown_model_and_use_after_close(modules):
    n, _, _ = modules
    with pytest.raises(ValueError):
        n.NativeBridge("other")


def test_unseen_probe_with_label_free_collapse_and_predeclared_repair(modules):
    _, b, run = modules

    class NumericModel:
        def tokenize(self, s):
            return [0 if s == "+" else 1]

        def probe(self, prompt, *, embd):
            # Same prompt effect for every recipe. Ordered transitions are perceptible
            # only in the correction. The ordinary endpoint carries no sign.
            a, c = np.arctanh(embd[:2, 0] - embd[:2, 1]) if len(embd) > 3 else (0.0, 0.0)
            return b.BridgeEcho(np.array([c - a, abs(c), len(prompt)]), np.zeros(2))

    rng = np.random.default_rng(710)
    fit, trigger, test = [run.pairs(rng, 8) for _ in range(3)]
    result = run.experiment(NumericModel(), b.Translator(np.eye(2)), "embd", fit, trigger, test)
    assert result["trigger"]["avaktavya"] and result["corrective_requested"]
    for report in result["held_out"]:
        assert report["original"]["verdict"]["avaktavya"]
        assert report["corrective"]["verdict"]["distinction"]["rank"] == 1
        assert not report["corrective"]["verdict"]["avaktavya"]
        assert report["corrective"]["preferred_sign_pairs"] == 0


def test_integration_unseen_order_actually_reaches_both_routes(native, modules):
    _, b, _ = modules
    tr = b.Translator(native.token_rows([1000, 2000]))
    a = b.ExperienceIngredients([-1], [1], [0])
    c = b.ExperienceIngredients([1], [-1], [0])
    for route in ("embd", "cvec"):
        first = tr.evoke(native, "?", a, route)
        other = tr.evoke(native, "?", c, route)
        assert not np.array_equal(first.hidden, other.hidden)
        assert not np.array_equal(first.logits, other.logits)
        np.testing.assert_array_equal(tr.evoke(native, "?", a, route).hidden, first.hidden)


def test_fresh_closed_guard(modules):
    n, _, _ = modules
    model = n.NativeBridge.__new__(n.NativeBridge)
    model.ctx = model.model = None
    model.close()
    with pytest.raises(RuntimeError, match="closed"):
        model.tokenize("?")


def test_one_slot_cannot_identify_the_trajectory(modules):
    _, b, run = modules
    data = run.pairs(np.random.default_rng(132), 8)
    truth = run.targets(data)
    x = np.stack([v.rows for v in data])
    for position in (0, 1, 2):
        # Identical readings occur under both changes, even within a held-out set.
        assert any(
            len(set(np.sign(truth[x[:, position, 0] == v, 0]))) == 2 for v in x[:, position, 0]
        )
    assert not np.array_equal(np.abs(truth[::2, 0]), 2 * truth[::2, 1])
    assert not np.array_equal(truth[::2, 1], truth[1::2, 1])
    tr = b.Translator(np.eye(2))
    for state in data:
        first = tr.encode(state)
        repair = tr.encode(state, corrective=True)
        # Re-express only original sensations. Never append the referee's label.
        for row in repair:
            assert (row == first).all(axis=1).any()


def test_working_bridge_never_requests_correction_from_ablated_control(modules):
    _, b, run = modules

    class Model:
        def tokenize(self, s):
            return [0 if s == "+" else 1]

        def probe(self, prompt, *, embd):
            # Invert the two-anchor softmax as a noise-free carrier.
            x, y = np.arctanh(embd[:2, 0] - embd[:2, 1])
            return b.BridgeEcho(np.array([x, y, abs(y)]), np.zeros(2))

    rng = np.random.default_rng(504)
    fit, trigger, test = [run.pairs(rng, 8) for _ in range(3)]
    result = run.experiment(Model(), b.Translator(np.eye(2)), "embd", fit, trigger, test)
    assert result["endpoint_only"]["avaktavya"]
    assert result["order_erased"]["avaktavya"]
    assert not result["trigger"]["avaktavya"]
    assert not result["corrective_requested"]
    assert all(
        not r["original"]["verdict"]["avaktavya"] and r["corrective"] is None
        for r in result["held_out"]
    )


def test_shift_controls_keep_whole_pairs_and_candidate_reuses_silent_states(modules):
    _, b, run = modules
    rng = np.random.default_rng(105)
    states = run.pairs(rng, 7)
    y = run.targets(states)
    verdict = b.judge(y, y, y.mean(0))
    assert verdict.distinction.shifts == verdict.surprise.shifts == 7
    only = y[:2]
    assert b.judge(only, only, y.mean(0)).avaktavya

    from types import SimpleNamespace

    class Unprompted:
        def generate(self, prompt, steps, rng):
            return SimpleNamespace(
                hidden=rng.normal(size=(steps, 8)),
                intervals_s=np.arange(steps),
                tokens=np.arange(steps),
            )

    report = run.unsteered(Unprompted(), rng, states)
    assert len(report["choices"]) == len(states)
    assert all(c["rows"] == 1 + len(c["gaps_s"]) for c in report["cadence"])


def test_residual_calibration_preserves_magnitude_and_center(modules):
    _, b, run = modules
    data = run.pairs(np.random.default_rng(113), 4)
    anchors = np.eye(2, 5)
    raw = b.Translator(anchors)
    tr = b.Translator.match_rms(anchors, data, 3.25)
    measured = np.vstack([tr.recipe(x, "cvec") for x in data])
    np.testing.assert_allclose(np.sqrt(np.mean(measured**2)), 3.25)
    np.testing.assert_allclose(
        measured, tr.gain * np.vstack([raw.encode(x) - raw.center for x in data])
    )
    for x in data:
        np.testing.assert_array_equal(tr.recipe(x, "embd"), raw.encode(x))
        np.testing.assert_array_equal(tr.recipe(x, "cvec")[-1], 0)
    with pytest.raises(ValueError):
        b.Translator.match_rms(np.ones_like(anchors), data, 1.0)


def test_live_cpu_residual_is_from_mid_layer_and_prefix_restores_exactly(native, modules):
    _, b, _ = modules
    prompt = native.tokenize(":")
    baseline = native.probe(prompt)
    observed = native.carrier_residual(3)
    assert observed.shape == (3, native.width)
    assert np.isfinite(observed).all() and np.linalg.norm(observed) > 0
    assert not np.array_equal(observed[0], observed[-1])
    np.testing.assert_array_equal(native.probe(prompt).hidden, baseline.hidden)
    x = b.ExperienceIngredients([0.15], [-0.25], [0])
    z = b.ExperienceIngredients([-0.25], [0.15], [0])
    tr = b.Translator.match_rms(native.token_rows([730, 2800]), [x, z], b.rms(observed))
    for route in ("embd", "cvec"):
        rx, rz = tr.recipe(x, route), tr.recipe(z, route)
        demos = [(rx, native.tokenize(":A\n")), (rz, native.tokenize(":B\n"))]
        cached = list(native.interleaved(route, demos, [rz, rx, rz], prompt))
        for i, query in enumerate([rz, rx]):
            direct = list(native.interleaved(route, demos, [query], prompt))[0]
            np.testing.assert_array_equal(cached[i].logits, direct.logits)
        np.testing.assert_array_equal(cached[0].hidden, cached[-1].hidden)
        assert not np.array_equal(cached[0].hidden, cached[1].hidden)
        np.testing.assert_array_equal(native.probe(prompt).hidden, baseline.hidden)
    with pytest.raises(ValueError):
        list(native.interleaved("cvec", [], [np.ones((2, 1))], prompt))


def test_mapping_score_resists_bias_and_does_not_pool_flips(modules):
    _, b, _ = modules
    # Axes are map, independent pair, opposing queries. Both maps have strong A bias.
    odds = np.array([[[11, 9], [12, 8]], [[9, 11], [8, 12]]], dtype=float)
    votes = np.zeros_like(odds, dtype=int)
    m = b.mapping_score(odds, votes, (0, 1))
    assert m["forced_accuracy"] == m["greedy_accuracy"] == 0.5
    assert m["both_mappings_preferred"] == 2
    assert m["pair_deltas"] == [2, 4]
    assert m["preference_p"] == 0.25 and m["forced_p"] == 1
    # Strong direction fixed across both label mappings earns zero interaction.
    odds[1] = odds[0]
    assert b.mapping_score(odds, votes, (0, 1))["pair_deltas"] == [0, 0]
    assert b.mapping_score(odds, votes, (0, 1))["preference_p"] == 1
    odds[0] -= 10
    odds[1] = -odds[0]
    m = b.mapping_score(odds, (odds < 0).astype(int), (0, 1))
    assert m["forced_accuracy"] == m["greedy_accuracy"] == 1
    assert m["forced_p"] == 0.25
    assert m["forced_swap_p"] == m["greedy_swap_p"] == 0.25
    assert b.mapping_score(odds, votes + 9, (0, 1))["greedy_accuracy"] == 0
    assert b.mapping_score(odds, votes + 9, (0, 1))["greedy_swap_p"] == 1
    assert b.mapping_score(odds, votes, (0, 1))["greedy_swap_p"] == 1
    # Three unequal paired contributions. Exact upper tail for 2+1-1 is 3/8.
    assert b.swap_tail([2, 1, -1], [0, 0, 0]) == 3 / 8


def test_cooccurrence_no_leak_and_all_controls(modules):
    _, b, run = modules

    class Model:
        def tokenize(self, text):
            return np.array([ord(c) for c in text])

        def interleaved(self, route, demos, queries, suffix):
            # Oracle learns sign orientation *only* from the labels in context.
            def direction(x):
                return np.sign(x[1, 0] - x[0, 0])

            labels = [int(tokens[1]) for _, tokens in demos]
            calls.append((np.stack([x for x, _ in demos]), labels, np.stack(queries)))
            assert len(suffix) == 1
            assert all(len(tokens) == 3 for _, tokens in demos)
            mapping = np.mean(
                [
                    direction(x) * (1 if label == ord("A") else -1)
                    for (x, _), label in zip(demos, labels, strict=True)
                ]
            )
            for x in queries:
                odds = mapping * direction(x)
                logits = np.zeros(128)
                logits[ord("A")] = odds
                logits[ord("B")] = -odds
                yield b.BridgeEcho(np.array([odds]), logits)

    calls = []
    support, test, assignments = run.sample_episodes(np.random.default_rng(931))
    assert len(assignments) == len(support) + 1
    for offset in range(len(support)):
        np.testing.assert_array_equal(assignments[offset], np.roll(assignments[0], offset))
    assert all(not np.array_equal(assignments[-1], a) for a in assignments[:-1])
    assert len(set(np.vstack([x.rows for x in test])[:, 0])) == len(test) + 1
    scores = run.cooccurrence(Model(), b.Translator(np.eye(2)), "embd", support, test, assignments)
    assert scores["aligned"]["both_mappings_preferred"] == len(test) // 2
    assert scores["aligned"]["forced_accuracy"] == 1
    assert scores["aligned"]["preference_p"] == 2 ** (-len(test) // 2)
    assert scores["order_erased"]["avaktavya"]
    assert scores["beats_all_preference_controls"]
    assert len(calls) == 2 * (len(assignments) + 1)
    for i, (x, labels, q) in enumerate(calls):
        np.testing.assert_array_equal(x, calls[0][0])
        if i % 2:
            assert all(a != c for a, c in zip(labels, calls[i - 1][1], strict=True))
        if i < 2 * len(assignments):
            np.testing.assert_array_equal(q, calls[0][2])
        else:
            np.testing.assert_array_equal(q[::2], q[1::2])


def test_artifact_provenance_and_smoke(native, modules):
    _, _, run = modules
    import hashlib
    import json

    assert run.SEED not in (1729, 1730)
    assert run.sha256(Path(__file__)) == hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    p = run.protocol()
    assert p["seed"] == run.SEED and p["sources"]["bridge_proto1_eval.py"] == run.sha256(
        Path(run.__file__)
    )
    s = run.smoke(native, np.random.default_rng(49))
    assert s["hidden_shape"] == [2, native.width] and s["reset_exact"]
    assert s["cvec"]["hidden_norm_delta"] > 0 and s["embd"]["logit_norm_delta"] > 0
    json.dumps(s, allow_nan=False)
