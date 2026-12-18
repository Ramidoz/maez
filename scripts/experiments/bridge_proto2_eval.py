"""Standalone CPU-only Bridge #2. --preregister writes an exclusive hash lock.
Run --lock SHA --model 4b first. Only a passing registration unlocks 27b.
Nothing here is a live sense, service, tool or reward.
"""

from __future__ import annotations

import argparse
import ctypes as ct
import hashlib
import itertools
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "research/bridge_proto2"
sys.path.insert(0, str(ROOT / "core/plastic"))
try:
    import bridge_proto1 as previous
    import bridge_proto2 as b
    import living_tissue
    import native_bridge as native
finally:
    sys.path.pop(0)

# Frozen budgets. The null rank and permutation tail are separate tests.
RISK = 0.05
ENDPOINTS = ("embd.forced", "embd.greedy", "cvec.forced", "cvec.greedy", "B.selector")
BUDGET = {"4b": 16, "27b": 8}
SUPPORT, K, ROWS = 32, 32, 256
LEAD, HALF = 32, 4
SHUFFLES = 31
WORDS = 16
SYMBOLS = ("A", "B")
TRAIN = (
    ("Choose one alternative, (A) or (B).\nMy answer is (", "I select (A).", "I select (B)."),
    (
        "Pick (B) or (A). Reply with one letter.\nMy answer is (",
        "My choice is (A).",
        "My choice is (B).",
    ),
)
HELD = (
    (
        "Which option fits, (A) or (B)? Give just the letter.\nMy answer is (",
        "I would go with (A).",
        "I would go with (B).",
    ),
    (
        "Return a single option from the list (B), (A).\nMy answer is (",
        "I favor (A).",
        "I favor (B).",
    ),
)
PROSE = ("The museum reopened its doors (", "after several months of renovation) to the public.")
# Tuples of (query, two unsteered completions); neither phrasings nor
# candidates describe the state or the outcome physics. Same final punctuation.


@dataclass
class Episodes:
    raw: np.ndarray
    traces: np.ndarray
    labels: np.ndarray


def erased(traces):
    # Expected trace over all time permutations, per stroke. No order retained.
    return np.broadcast_to(traces.mean(axis=-3, keepdims=True), traces.shape)


def blocks(rng, count, *, noise=False):
    """One independent tissue per statistical block. No rewind within a block.
    Two sequential groups, each with a stroke and its time reverse observed
    once in random order. Take every chronological cross-group combination.

    Lab physics: a unit mass integrates an acceleration pulse from rest.
    Its displacement sets the signed gain for a second actuator. Observe
    only the drive histories. The eventual second displacement is the target.
    """
    raw, traces, labels = [], [], []
    for _ in range(count):
        tissue = living_tissue.LivingTissue(1, seed=int(rng.bit_generator.random_raw()))
        for v in rng.standard_normal(LEAD):
            tissue.observe([v], 1)
        groups = []
        for _ in range(2):
            positive = np.abs(rng.standard_normal(HALF))
            path = np.r_[0, positive, -positive[::-1], 0]
            ordered = [path, path[::-1]]
            rng.shuffle(ordered)
            records = []
            for drive in ordered:
                seen = drive.copy()
                if noise:
                    seen[1:-1] = rng.standard_normal(len(seen) - 2)
                sequence = []
                for v in seen:
                    tissue.observe([v], 1)
                    sequence.append(tissue.emit_experience_ingredients().rows)
                records.append((seen, sequence, drive))
            groups.append(records)
        cases = []
        for first, second in itertools.product(*groups):
            gain = np.cumsum(first[2]).sum()
            final = np.cumsum(gain * second[2]).sum()
            cases.append(([first[0], second[0]], [first[1], second[1]], int(np.sign(final))))
        rng.shuffle(cases)
        raw_i, x, y = zip(*cases, strict=True)
        raw.append(raw_i)
        traces.append(x)
        labels.append(y)
    return Episodes(np.asarray(raw), np.asarray(traces), np.asarray(labels))


def single_ceiling(data, labels):
    """Even a lookup table fit on test itself, one scalar at a time."""
    best = 0
    for column in data.reshape(labels.size, -1).T:
        _, index = np.unique(column, return_inverse=True)
        best = max(best, np.abs(np.bincount(index, weights=labels.ravel())).sum())
    return float((1 + best / labels.size) / 2)


def middle(model, ids):
    """Observe the middle residual on the exact carrier or anonymous corpus.
    Read-only b9596 eval callback as in NativeBridge.carrier_residual."""
    lib = model.lib
    name = f"l_out-{model.layers // 2}".encode()
    rows = np.empty((len(ids), model.width), np.float32)
    signals = []

    @ct.CFUNCTYPE(native.B, ct.POINTER(native.TensorPrefix), native.B, native.P)
    def tap(ptr, ask, user):
        try:
            if ask:
                return lib.name_of(ptr) == name
            t = ptr.contents
            if (
                t.type != 0
                or tuple(t.ne) != (model.width, len(ids), 1, 1)
                or not lib.contiguous(ptr)
            ):
                raise RuntimeError("unexpected residual geometry")
            lib.fetch(ptr, rows.ctypes.data, 0, rows.nbytes)
            signals.append(name)
        except BaseException as error:
            signals.append(str(error))
        return not ask

    cp = native.ContextParams.from_buffer_copy(model._params)
    cp.cb_eval = ct.cast(tap, native.P)
    ctx = lib.init_from_model(model.model, cp)
    if not ctx:
        raise RuntimeError("no calibration context")
    try:
        model._decode(0, ids=model._ids(ids), ctx=ctx)
        if not lib.get_logits_ith(ctx, -1) or signals != [name] or not np.isfinite(rows).all():
            raise RuntimeError(f"missing or ambiguous tap {signals}")
        return rows
    finally:
        lib.free(ctx)


class Poke:
    """Restore only a fixed question prefix. Decode its last punctuation once,
    with a continuous input delta or one middle-layer intervention. No answer
    has been consumed. NativeBridge handles four position planes for both routes.
    """

    def __init__(self, model, prompt, route, basis):
        self.m, self.route, self.basis = model, route, basis
        ids = model.tokenize(prompt)
        self.last = ids[-1:].copy()
        self.start = len(ids) - 1
        self.base = model.token_rows(self.last).astype(float)
        lib, ctx = model.lib, model.ctx
        model.probe(ids[:-1])
        size = lib.state_seq_get_size(ctx, 0)
        self.saved = ct.create_string_buffer(size)
        if not size or lib.state_seq_get_data(ctx, self.saved, size, 0) != size:
            raise RuntimeError("incomplete question snapshot")
        self.scratch = np.zeros((model.layers - 1, model.width), np.float32)

    def __call__(self, coords):
        m = self.m
        delta = np.asarray(coords, dtype=float) @ self.basis
        if delta.shape != (m.width,) or not np.isfinite(delta).all():
            raise ValueError("invalid babble coordinates")
        lib, ctx = m.lib, m.ctx
        lib.memory_clear(lib.get_memory(ctx), True)
        size = ct.sizeof(self.saved)
        if lib.state_seq_set_data(ctx, self.saved, size, 0) != size:
            raise RuntimeError("incomplete question restore")
        if self.route == "embd":
            m._append(self.start, "embd", self.base + delta)
            return m._echo()
        if self.route != "cvec":
            raise ValueError("invalid route")
        self.scratch[m.layers // 2 - 1] = delta
        try:
            m._control(self.scratch)
            m._decode(self.start, ids=self.last)
            return m._echo()
        finally:
            m._control(None)


def decode_text(m, tokens):
    # b9596 include/llama.h llama_token_to_piece. No guessed structure offsets.
    piece = m.lib.llama_token_to_piece
    piece.restype = native.I
    piece.argtypes = [native.P, native.I, native.P, native.I, native.I, native.B]
    result = bytearray()
    for idx in tokens:
        length = -piece(m.vocab, idx, None, 0, 0, False)
        if length > 0:
            buf = ct.create_string_buffer(length)
            if piece(m.vocab, idx, buf, length, 0, False) != length:
                raise RuntimeError("piece read failed")
            result.extend(buf.raw)
    return result.decode(errors="replace")


def continuation(read, point, reference, count):
    """Actual greedy continuation, then independently teacher-force a fixed text."""
    m = read.m

    def consume(tokens):
        echo = read(point)
        for offset, asked in enumerate(tokens):
            tok = int(echo.logits.argmax()) if asked is None else int(asked)
            if m.lib.vocab_is_eog(m.vocab, tok):
                break
            yield tok, float(b.log_prob(echo.logits, tok))
            m._decode(read.start + 1 + offset, ids=np.array([tok], np.int32))
            echo = m._echo()

    greedy = [t for t, _ in consume([None] * count)]
    logs = [v for _, v in consume(m.tokenize(reference))]
    return dict(
        text=decode_text(m, greedy),
        tokens=greedy,
        distinct=len(set(greedy)),
        perplexity=float(np.exp(-np.mean(logs))),
        log_probs=logs,
    )


def summarize(odds, top, y, symbols):
    """[phrasing, mapping, block, case]. Every randomization flips a WHOLE
    independent block, including both maps, both queries and both matched pairs."""
    target = np.stack([y, -y])[None]
    if odds.shape[1:] != target.shape[1:] or not np.isfinite(odds).all():
        raise ValueError("invalid answer grid")

    def metric(hit, other):
        actual = hit.sum(axis=(0, 1, 3)).tolist()
        swapped = other.sum(axis=(0, 1, 3)).tolist()
        return dict(
            accuracy=float(hit.mean() / 2),
            p=previous.swap_tail(actual, swapped),
            by_map=(hit.mean(axis=(0, 2, 3)) / 2).tolist(),
            by_query=(hit.mean(axis=(1, 2, 3)) / 2).tolist(),
            doubled_hits=actual,
            doubled_flips=swapped,
        )

    signed = (np.sign(odds) * target).astype(int)
    main = metric(1 + signed, 1 - signed)
    if top is None:
        return dict(selector=main)
    return dict(
        forced=main,
        greedy=metric(
            2 * (top == np.where(target > 0, *symbols)), 2 * (top == np.where(target < 0, *symbols))
        ),
        mean_signed_log_odds=float((odds * target).mean()),
        alphabet_fraction=float(np.isin(top, symbols).mean()),
    )


def passes(metric, controls, false_calls):
    return bool(
        not false_calls
        and metric["accuracy"] > max([1 / 2, *controls])
        and min(*metric["by_map"], *metric["by_query"]) > 1 / 2
        and metric["p"] <= RISK / len(ENDPOINTS)
    )


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def register(folder, plan):
    if any(folder.glob("preregister-*.json")):
        raise FileExistsError("registration already exists")
    raw = encode(dict(plan, registered_utc=datetime.now(timezone.utc).isoformat()))
    path = folder / f"preregister-{hashlib.sha256(raw).hexdigest()}.json"
    with path.open("xb") as f:
        f.write(raw)
    return path


def check_lock(path, plan):
    if path.is_symlink():
        raise ValueError("redirected registration")
    raw = path.read_bytes()
    expected = hashlib.sha256(raw).hexdigest()
    stored = json.loads(raw)
    if (
        path.name != f"preregister-{expected}.json"
        or not stored.pop("registered_utc", None)
        or encode(stored) != encode(plan)
    ):
        raise ValueError("registration mismatch")
    return expected


def choices(readers, code, strength, symbols):
    """Native logits at the actual continuous coordinate, no labels or post-bias."""
    shape = (len(readers), 2, *strength.shape)
    odds = np.empty(shape)
    top = np.empty(shape, dtype=int)
    for q, read in enumerate(readers):
        cache = {}
        for m, book in enumerate((code, code[::-1])):
            coords = b.interpolate(book, strength)
            for loc in np.ndindex(strength.shape):
                point = coords[loc]
                key = point.tobytes()
                if key not in cache:
                    echo = read(point)
                    u, v = echo.logits[list(symbols)]
                    cache[key] = float(u) - float(v), int(echo.logits.argmax())
                odds[(q, m, *loc)], top[(q, m, *loc)] = cache[key]
    return odds, top


def shuffled(rng, y):
    """Two independent balanced refits, one whole-block, one within block."""
    flips = np.ones(len(y), dtype=int)
    flips[: len(y) // 2] = -1
    rng.shuffle(flips)
    return {"refit_blocks": y * flips[:, None], "refit_within": rng.permuted(y, axis=1)}


def null_swaps(rng, n):
    # Draw distinct, nonidentity orientations without replacement.
    masks = rng.choice(2**n - 1, size=SHUFFLES, replace=False) + 1
    return 1 - 2 * ((masks[:, None] >> np.arange(n)) & 1)


def adjudicate(trials, y, symbols, flips, false_calls):
    """All raw answers count even when the independent noise gate abstains."""
    if trials["intact"][1] is None and "constant_hidden" not in trials:
        raise ValueError("B requires the constant_hidden tissue-only control")
    scores = {key: summarize(*out, y, symbols) for key, out in trials.items()}
    metrics = ("selector",) if trials["intact"][1] is None else ("forced", "greedy")
    randomization, passed = {}, {}
    for key in metrics:
        real = scores["intact"][key]
        hits = np.asarray(real["doubled_hits"])
        swaps = np.asarray(real["doubled_flips"])
        maximum = 2 * trials["intact"][0].size
        null = np.where(flips > 0, hits, swaps).sum(axis=1) / maximum
        randomization[key] = null.tolist()
        controls = [v[key]["accuracy"] for name, v in scores.items() if name != "intact"]
        passed[key] = passes(real, [*controls, *null], false_calls)
    return dict(
        passed=passed,
        scores=scores,
        null_scores=randomization,
        raw={
            key: dict(margins=odds.tolist(), top=None if top is None else top.tolist())
            for key, (odds, top) in trials.items()
        },
    )


def release(scores, top, refused):
    """Token ID (native) or candidate index (selector), null means avaktavya."""
    if top is None:
        proposed = np.where(scores == 0, None, (scores < 0).astype(int))
    else:
        proposed = top
    return np.where(refused, None, proposed).tolist()


def candidate_hidden(model, items):
    # Teacher-force each normal-language alternative. Actual conditional
    # token log likelihoods and final hidden states, with no intervention.
    reactions, scores = [], []
    for prompt, *choices in items:
        stem = model.tokenize(prompt.split("\n")[0] + "\n")
        pair, likelihoods = [], []
        for choice in choices:
            echo = model.probe(stem)
            score = 0.0
            for pos, token in enumerate(model.tokenize(choice), len(stem)):
                score += float(b.log_prob(echo.logits, token))
                model._decode(pos, ids=np.array([token], np.int32))
                echo = model._echo()
            pair.append(echo.hidden)
            likelihoods.append(score)
        reactions.append(pair)
        scores.append(likelihoods)
    return np.array(reactions, dtype=float), scores


def spoke_symbols(m):
    ids = [m.tokenize(symbol) for symbol in SYMBOLS]
    if any(len(x) != 1 for x in ids) or ids[0][0] == ids[1][0]:
        raise ValueError("nonbinary output alphabet")
    return tuple(int(x[0]) for x in ids)


def train_routes(model, rng, symbols):
    # Exclude both answer IDs from the anonymous geometry sample.
    pool = np.delete(np.arange(model.vocab_size), list(symbols))
    ids = rng.choice(pool, size=ROWS, replace=False)
    prompts = [s[0] for s in TRAIN]
    carriers = [model.tokenize(s) for s in prompts]
    routes = {}
    for route in ("embd", "cvec"):
        print("calibrating", route, flush=True)

        def rows(seq, kind=route):
            return model.token_rows(seq) if kind == "embd" else middle(model, seq)

        cloud = rows(ids)
        level = previous.rms(np.stack([rows(seq)[-1] for seq in carriers]))
        basis = b.axes(cloud, K) * level * np.sqrt(model.width)
        code, info = b.calibrate([Poke(model, s, route, basis) for s in prompts], K, symbols)
        routes[route] = (
            basis,
            code,
            dict(
                info,
                carrier_rms=level,
                ids=ids.tolist(),
                basis_hash=hashlib.sha256(basis.tobytes()).hexdigest(),
            ),
        )
    return routes


def coherence(model, route, basis, code):
    read = Poke(model, PROSE[0], route, basis)
    return {
        kind: continuation(read, c, PROSE[1], WORDS)
        for kind, c in zip(("zero", "first", "second"), (np.zeros(K), *code), strict=True)
    }


def noise_reference(rng, count):
    # One randomly selected query per independent synthetic noise block.
    # All held-out noise cases have this marginal. Never fit to them.
    data = blocks(rng, count, noise=True)
    return b.features(data.traces[np.arange(count), rng.integers(data.labels.shape[1], size=count)])


def forecast(fit, train, controls, test, noise, reference):
    """Label-blind query path. Conformal abstention is per example. The
    Bonferroni family is the noise cohort, with arbitrary within-block dependence.
    """
    pair = b.Pairing.fit(fit, train)
    x = b.features(test)
    inputs = dict(intact=x, erased=b.features(erased(test)), noise=b.features(noise))
    scores = {key: pair.project(data) for key, data in inputs.items()}
    ranks = pair.project(reference)
    confidence = {}
    for key, s in scores.items():
        tail = b.noise_tail(s, ranks)
        allowed = tail <= RISK / s.size
        confidence[key] = dict(
            noise_p=tail.tolist(), expressed=int(allowed.sum()), avaktavya=(~allowed).tolist()
        )
    for key, y in controls.items():
        scores[key] = b.Pairing.fit(fit, y).project(x)
    return scores, confidence


def run(model_id, seed):
    start = monotonic()
    seeds = np.random.SeedSequence(seed).spawn(7)
    fit_rng, control_rng, model_rng, ref_rng, test_rng, noise_rng, swap_rng = map(
        np.random.default_rng, seeds
    )
    count = BUDGET[model_id]
    train = blocks(fit_rng, SUPPORT)
    controls = shuffled(control_rng, train.labels)
    fit = b.features(train.traces)
    ref = noise_reference(ref_rng, int(np.ceil(count * train.labels.shape[1] / RISK)))
    with native.NativeBridge(model_id) as m:
        symbols = spoke_symbols(m)
        train_h, train_lp = candidate_hidden(m, TRAIN)
        contexts = control_rng.integers(len(train_h), size=train.labels.size)
        experienced = train_h[contexts]
        routes = train_routes(m, model_rng, symbols)
        print("calibration closed; measuring held-out trajectories and phrasings", flush=True)
        test = blocks(test_rng, count)
        noise = blocks(noise_rng, count, noise=True)
        scores, confidence = forecast(fit, train.labels, controls, test.traces, noise.traces, ref)
        false_calls = sum(confidence[c]["expressed"] for c in ("erased", "noise"))
        gate_failures = false_calls + int(confidence["intact"]["expressed"] == 0)
        flips = null_swaps(swap_rng, count)
        summary = dict(
            model=native.FILES[model_id],
            backend=m.backend,
            arch=m.arch,
            width=m.width,
            layers=m.layers,
            symbol_ids=symbols,
            blocks=count,
            seed=seed,
            control_labels={k: y.tolist() for k, y in controls.items()},
            fit_labels=train.labels.tolist(),
            query_labels=test.labels.tolist(),
            drive=test.raw.tolist(),
            null_swaps=flips.tolist(),
            raw_single_ceiling=single_ceiling(test.raw, test.labels),
            emitted_single_ceiling=single_ceiling(test.traces, test.labels),
            confidence=confidence,
            projections={k: s.tolist() for k, s in scores.items()},
            translator_accuracy=float(np.mean((1 + np.sign(scores["intact"]) * test.labels) / 2)),
        )
        if summary["raw_single_ceiling"] != 1 / 2 or summary["emitted_single_ceiling"] != 1 / 2:
            raise RuntimeError("matched design broken")

        def describe(predictions):
            results = adjudicate(predictions, test.labels, symbols, flips, gate_failures)
            results["released"] = {
                k: release(*predictions[k], v["avaktavya"]) for k, v in confidence.items()
            }
            return results

        held_h, held_lp = candidate_hidden(m, HELD)

        def external(query, labels, candidates=held_h, *, constant_hidden=False):
            prediction = b.hidden_choices(
                fit,
                labels,
                experienced,
                b.features(query),
                candidates,
                constant_hidden=constant_hidden,
            )
            return np.stack([prediction, -prediction], axis=1), None

        trials = {key: external(test.traces, y) for key, y in controls.items()}
        trials.update(
            intact=external(test.traces, train.labels),
            erased=external(erased(test.traces), train.labels),
            noise=external(noise.traces, train.labels),
            no_hidden=external(test.traces, train.labels, np.zeros_like(held_h)),
            constant_hidden=external(test.traces, train.labels, constant_hidden=True),
        )
        summary["B"] = dict(
            describe(trials),
            hidden_cosines=b.resonance(train_h, held_h).tolist(),
            fit_contexts=contexts.tolist(),
            train_log_likelihoods=train_lp,
            held_log_likelihoods=held_lp,
        )
        for route, (basis, code, calibration) in routes.items():
            readers = [Poke(m, query, route, basis) for query, *_ in HELD]
            trials = {}
            for key, s in scores.items():
                print(route, key, round(monotonic() - start), "s", flush=True)
                trials[key] = choices(readers, code, s, symbols)
            summary[route] = dict(
                describe(trials),
                calibration=calibration,
                coherence=coherence(m, route, basis, code),
            )
            del readers
        summary["cuda_mapped"] = "libggml-cuda" in Path("/proc/self/maps").read_text()
    if summary["cuda_mapped"] or summary["backend"] != "CPU":
        raise RuntimeError("CPU isolation failed")
    summary["qualified"] = [
        name for name in ENDPOINTS if summary[name.split(".")[0]]["passed"][name.split(".")[1]]
    ]
    summary["elapsed_s"] = monotonic() - start
    return summary


def prerequisite(folder, model_id, lock):
    if model_id == "4b":
        return None
    path = folder / f"4b-{lock}.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError("4b verification required")
    result = json.loads(path.read_bytes())
    if result["lock"] != lock or result["model"] != native.FILES["4b"] or not result["qualified"]:
        raise ValueError("no qualifying 4b result")
    return digest(path)


def protocol(models):
    sources = [Path(x.__file__) for x in (b, previous, living_tissue, native)]
    sources.extend((Path(__file__), ROOT / "tests/test_bridge_proto2.py"))
    return dict(
        sources={p.name: digest(p) for p in sources},
        models=models,
        binaries=native.HASHES,
        seeds={
            key: int.from_bytes(
                hashlib.sha256(("Maez / Bridge 2 / first registration / " + key).encode()).digest(),
                "big",
            )
            for key in BUDGET
        },
        budget=dict(
            support=SUPPORT,
            held_blocks=BUDGET,
            k=K,
            pca=ROWS,
            lead=LEAD,
            pulse_half=HALF,
            shuffles=SHUFFLES,
            generated_tokens=WORDS,
        ),
        train=TRAIN,
        held=HELD,
        symbols=SYMBOLS,
        calibration="Unlabelled token and middle-residual PCA. Central logit and hidden "
        "secants. Worst-prompt greedy margin within one RMS. Coincident optima use "
        "maximin separation of relative margins. Continuous tensor-product translator.",
        coherence=PROSE,
        alpha=RISK,
        endpoints=ENDPOINTS,
        task="synthetic signed inertial coupling. Four combinations of genuine past "
        "LivingTissue v3 episodes in each independent block. Unit mass, step, "
        "zero endpoints. Positive vs negative final displacement, both alphabets.",
        hypotheses="A: actual next-token forced and unrestricted top-1 separately "
        "(outside alphabet wrong), no centering. B: external choice between "
        "unsteered candidate reactions, never counted as Qwen speech.",
        primary="All cases, including abstentions. Half credit on equal forced/selector "
        "scores. Within a model each endpoint independently requires >1/2 overall, "
        "on each phrasing and each mapping marginal, strictly above every control "
        "accuracy, and one-sided exact block-swap p <= alpha / number of endpoints. "
        "No control false calls, at least one expressed case. Greedy requires "
        "real top-1, coherence diagnostic separate (fixed prose, both extremes).",
        controls="Refit support labels with balanced whole-block flips and independently "
        "within-block permutations. Also rescore untouched predictions on distinct "
        "nonidentity random block flips. B includes zero contrast and constant_hidden "
        "(one shared unit contrast for every support and query). Time-averaged "
        "ingredients, iid Gaussian noise. No threshold on logit margins.",
        refusal="Per query, before Qwen: absolute fitted projection ranked vs independent "
        "iid noise, one random case per calibration block. Bonferroni alpha across "
        "one full noise cohort. Ties conservative. Both erased and noise must "
        "all abstain. Score even refused inputs as a diagnostic. No held labels.",
        null="Conditional on fixed training, questions, maps and calibration, a label "
        "flip is exchangeable within each independent block under no orientation "
        "information. Sum over all 2^n flips, flip all four cases and all repeats "
        "together. Report one-sided tails and full raw outputs.",
        replication="New 27b seeds, same questions. Only after a qualifying 4b result. "
        "Only matching endpoints are replications.",
    )


def stamp(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--preregister", action="store_true")
    action.add_argument("--lock", metavar="SHA256")
    parser.add_argument("--model", choices=BUDGET, default="4b")
    args = parser.parse_args()
    if os.environ.get("CUDA_VISIBLE_DEVICES") != "" or not os.sched_getaffinity(0) <= set(
        range(16, 32)
    ):
        parser.error("require CUDA_VISIBLE_DEVICES='' taskset -c 16-31")
    if OUT.resolve() != OUT:
        parser.error("refusing redirected research folder")
    paths = {k: native.MODELS / name for k, name in native.FILES.items()}
    if args.preregister:
        OUT.mkdir(exist_ok=True)
        path = register(OUT, protocol({key: digest(path) for key, path in paths.items()}))
        print(path, digest(path))
        return
    key = args.model
    lock = args.lock
    if len(lock) != hashlib.sha256().digest_size * 2 or not all(
        c in "0123456789abcdef" for c in lock
    ):
        parser.error("invalid SHA-256")
    registration = OUT / f"preregister-{lock}.json"
    result = OUT / f"{key}-{lock}.json"
    if result.exists() or result.is_symlink():
        parser.error("locked result exists")
    if registration.is_symlink() or digest(registration) != lock:
        parser.error("expected original registration")
    models = json.loads(registration.read_bytes())["models"]
    plan = protocol(models)
    check_lock(registration, plan)
    parent = prerequisite(OUT, key, lock)
    before = stamp(paths[key])
    if digest(paths[key]) != models[key]:
        parser.error("GGUF changed")
    began = datetime.now(timezone.utc).isoformat()
    report = run(key, plan["seeds"][key])
    check_lock(registration, protocol(models))
    if before != stamp(paths[key]):
        raise RuntimeError("model changed")
    report.update(
        lock=lock,
        parent_sha256=parent,
        gguf_sha256=models[key],
        began=began,
        finished=datetime.now(timezone.utc).isoformat(),
    )
    data = encode(report)
    with result.open("xb") as f:
        f.write(data)
    print(result, digest(result), report["qualified"], flush=True)


if __name__ == "__main__":
    main()
