"""Offline CPU lab. Run with CUDA_VISIBLE_DEVICES="" taskset -c 16-31.

Use --preregister before inference, then --model 4b or --model 27b --smoke.
Primary experiment: untrained next-token choices after anonymous demonstrations.
Separate diagnostic: the original hidden readout on distinct synthetic pairs.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
LEAVES = ROOT / "core/plastic"
sys.path.insert(0, str(LEAVES))
try:
    import bridge_proto1 as bridge
    import native_bridge as native
finally:
    sys.path.pop(0)

# First 64 bits of SHA256("maez/bridge-proto1.5/first-frozen/20261218").
SEED = 0xC3ECD190444E8A21
DEMO_PAIRS, QUERY_PAIRS = 3, 16
SYMBOLS = ("A", "B")
# Readout budgets, separate from the --smoke check.
BUDGETS = {"4b": (8, 4, 8), "27b": (4, 3, 4)}
PROMPTS = (
    "First change, + or -? Answer:",
    "Initial move (+/-):",
    "Which way was the initial shift, + or -? Answer:",
    "Sign of the first difference (-/+):",
)


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def protocol():
    return {
        "seed": SEED,
        "sources": {
            p.name: sha256(p)
            for p in (Path(__file__), Path(native.__file__), Path(bridge.__file__))
        },
        "binaries": native.HASHES,
        "primary": "embd forced A/B accuracy and mapping interaction vs all controls",
        "comparison": "cvec, gain from unlabelled support RMS and unsteered l_out carrier RMS",
        "symbols": SYMBOLS,
        "demo_pairs": DEMO_PAIRS,
        "independent_query_pairs": QUERY_PAIRS,
        "sampling": "iid uniform endpoints, both orders, same last row zero, common support",
        "controls": "all nonidentity rotations of labels, distinct balanced shuffle, sorted queries",
        "unit": "one pair across both orders and maps, conditional on fixed support and anchors",
        "interaction": "mean of ordinary and reversed signed within-pair logit gaps",
        "inference": "primary accuracy p is the upper tail over all within-pair orientation swaps "
        "across both mappings together. Also report exact one-sided sign tails excluding ties "
        "on pair deltas and forced accuracy minus chance, and paired comparisons to controls.",
        "criterion": "forced accuracy above chance and every control, positive interaction above "
        "every control, erased abstention; raw tails reported without tuned cutoffs",
        "greedy": "top vocabulary token, outside alphabet is a miss",
        "diagnostic": "separate probe, one fit, one correction decision, two phrasings",
    }


def sample_episodes(rng):
    def draw(count):
        data = []
        for a, b in np.sort(rng.uniform(-1, 1, (count, 2)), axis=1):
            if a == b:
                raise ValueError("ambiguous query")
            data.extend(bridge.ExperienceIngredients([x], [y], [0.0]) for x, y in ((a, b), (b, a)))
        return data

    # Enumerate admissible balanced orderings *before* sampling. Alternating
    # labels or a rotation equal to a map swap would duplicate a condition.
    support = draw(DEMO_PAIRS)
    n = len(support)
    balanced = [np.isin(np.arange(n), c) for c in itertools.combinations(range(n), DEMO_PAIRS)]
    eligible = [
        a
        for a in balanced
        if all(
            not np.array_equal(a, r) and not np.array_equal(a, ~r)
            for r in (np.roll(a, k) for k in range(1, n))
        )
    ]
    aligned = eligible[rng.integers(len(eligible))]
    rotations = [np.roll(aligned, k) for k in range(n)]
    others = [
        a
        for a in balanced
        if not any(np.array_equal(a, r) or np.array_equal(a, ~r) for r in rotations)
    ]
    shuffled = others[rng.integers(len(others))]
    # True selects symbol A for the increasing trajectory. Both polarities
    # use the identical demonstration arrays and differ only in label tokens.
    up = iter(rng.permutation(len(support) // 2) * 2)
    down = iter(rng.permutation(len(support) // 2) * 2 + 1)
    ordered = [support[next(up if positive else down)] for positive in aligned]
    return ordered, draw(QUERY_PAIRS), rotations + [shuffled]


def cooccurrence(model, tr, route, support, test, assignments):
    def single(text):
        tokens = model.tokenize(text)
        if len(tokens) != 1:
            raise ValueError("expected a single token for every template component")
        return int(tokens[0])

    symbols = tuple(map(single, SYMBOLS))
    suffix, newline = single(":"), single("\n")
    prefix = [tr.recipe(x, route) for x in support]
    intact = [tr.recipe(x, route) for x in test]
    erased = [
        tr.recipe(bridge.ExperienceIngredients(*np.sort(x.rows[:-1], axis=0), x.rows[-1]), route)
        for x in test
    ]

    def condition(assignment, queries):
        odds, top = [], []
        for mapping in (assignment, ~assignment):
            demos = [
                (x, [suffix, symbols[0] if positive else symbols[1], newline])
                for x, positive in zip(prefix, mapping, strict=True)
            ]
            for echo in model.interleaved(route, demos, queries, [suffix]):
                logits = echo.logits
                odds.append(float(logits[symbols[0]]) - float(logits[symbols[1]]))
                top.append(int(np.argmax(logits)))
        shape = (2, len(test) // 2, 2)
        return bridge.mapping_score(np.reshape(odds, shape), np.reshape(top, shape), symbols)

    aligned = condition(assignments[0], intact)
    controls = {f"shift_{i}": condition(a, intact) for i, a in enumerate(assignments[1:-1], 1)}
    controls["shuffle"] = condition(assignments[-1], intact)
    controls["order_erased"] = condition(assignments[0], erased)
    for control in controls.values():
        for key in ("pair_deltas", "forced_pair_accuracy"):
            diff = np.subtract(aligned[key], control[key])
            control[f"aligned_over_{key}_p"] = bridge.sign_tail(diff)

    def best(key):
        return max(c[key] for c in controls.values())

    beats_deltas = aligned["mean_log_odds_delta"] > max(0, best("mean_log_odds_delta"))
    beats_choice = aligned["forced_accuracy"] > max(1 / len(symbols), best("forced_accuracy"))
    return {
        "symbol_ids": symbols,
        "aligned": aligned,
        **controls,
        "beats_all_preference_controls": beats_deltas,
        "beats_all_choice_controls": beats_choice,
        "avaktavya": not (beats_deltas and beats_choice and controls["order_erased"]["avaktavya"]),
    }


def calibration(model, anchors, support):
    residual = model.carrier_residual(len(support[0].rows))
    measured = bridge.rms(residual)
    tr = bridge.Translator.match_rms(anchors, support, measured)
    raw = bridge.Translator(anchors)

    def applied(t):
        return bridge.rms(np.vstack([t.recipe(x, "cvec") for x in support]))

    return tr, {
        "tensor": f"l_out-{model.layers // 2}",
        "carrier_rows": len(residual),
        "residual_rms": measured,
        "raw_cvec_rms": applied(raw),
        "gain": tr.gain,
        "applied_cvec_rms": applied(tr),
    }


def smoke(model, rng):
    ids = rng.choice(model.vocab_size, size=2, replace=False)
    support, queries, _ = sample_episodes(rng)
    tr, scale = calibration(model, model.token_rows(ids), support)
    g = model.generate("Next", 2)
    out = {
        "hidden_shape": list(g.hidden.shape),
        "tokens": g.tokens.tolist(),
        "intervals_s": g.intervals_s.tolist(),
        "anchors": ids.tolist(),
        "calibration": scale,
        "test_pair": [q.rows.tolist() for q in queries[:2]],
    }
    for route in ("embd", "cvec"):
        a, b = [tr.evoke(model, "?", x, route) for x in queries[:2]]
        out[route] = {
            "hidden_norm_delta": float(np.linalg.norm(a.hidden - b.hidden)),
            "logit_norm_delta": float(np.linalg.norm(a.logits - b.logits)),
        }
    clean = model.probe("Next")
    out["reset_exact"] = np.array_equal(clean.hidden, g.before.hidden) and np.array_equal(
        clean.logits, g.before.logits
    )
    return out


def pairs(rng, count):
    """Within a pair only temporal order carries orientation. Same multiset, same endpoint."""
    # Undirected cycle with shuffled edges. Every interior point occurs as
    # both a start and end of rises AND falls. Mix polarities within pairs.
    values = np.sort(rng.uniform(-1, 1, count))
    data = []
    for i in rng.permutation(count):
        a, b = rng.permutation([values[i - 1], values[i]])
        for x, y in ((a, b), (b, a)):
            data.append(bridge.ExperienceIngredients([x], [y], [0.0]))
    return data


def targets(data):
    # Independent referee reads the raw temporal difference and unsigned discrepancy.
    return np.array([(v.rows[1, 0] - v.rows[0, 0], abs(v.rows[1, 0])) for v in data])


def readings(model, tr, route, data, prompt, corrective):
    def listen(state):
        return tr.evoke(model, prompt, state, route, corrective=corrective)

    # A neutral carrier with the very same geometry removes the prompt-specific offset.
    silent = listen(bridge.ExperienceIngredients([0.0], [0.0], [0.0]))
    plus, minus = (model.tokenize(sign) for sign in ("+", "-"))
    if len(plus) != 1 or len(minus) != 1:
        raise ValueError("this model cannot express the sign diagnostic as one token")
    rows, log_odds = [], []
    for x in data:
        echo = listen(x)
        rows.append(echo.hidden.astype(np.float64) - silent.hidden)
        log_odds.append(float(echo.logits[plus[0]] - echo.logits[minus[0]]))
    return np.stack(rows), np.array(log_odds)


def score(model, tr, route, decoder, data, prompt, corrective):
    x, odds = readings(model, tr, route, data, prompt, corrective)
    y = targets(data)
    result = bridge.judge(y, decoder.predict(x), decoder.prior)
    # Raw Qwen vocabulary preference. Neither sign orientation nor logit bias is fitted.
    preference = (odds[::2] - odds[1::2]) * np.sign(y[::2, 0])
    return {
        "verdict": asdict(result),
        "pairs": len(preference),
        "identical_echo_pairs": int(np.all(x[::2] == x[1::2], axis=1).sum()),
        "preferred_sign_pairs": int((preference > 0).sum()),
        "mean_signed_log_odds_delta": float(preference.mean()),
        "signed_log_odds_deltas": preference.tolist(),
    }


def experiment(model, tr, route, fit, trigger, test):
    # A single decoder for both conditions. Only the input changes on retry.
    h = [readings(model, tr, route, fit, PROMPTS[0], repeat)[0] for repeat in (False, True)]
    decoder = bridge.Readback.fit(np.vstack(h), np.vstack([targets(fit)] * len(h)))
    initial = score(model, tr, route, decoder, trigger, PROMPTS[1], False)["verdict"]
    request = initial["avaktavya"]
    # Negative controls can never trigger a correction of the intact path.
    endpoint = [bridge.ExperienceIngredients(*([x.rows[-1]] * 3)) for x in trigger]
    bag = [bridge.ExperienceIngredients(*np.sort(x.rows[:-1], axis=0), x.rows[-1]) for x in trigger]

    def ablated(data):
        collapsed, _ = readings(model, tr, route, data, PROMPTS[1], False)
        return asdict(bridge.judge(targets(trigger), decoder.predict(collapsed), decoder.prior))

    controls = {"endpoint_only": ablated(endpoint), "order_erased": ablated(bag)}
    reports = []
    for phrasing in PROMPTS[2:]:
        baseline = score(model, tr, route, decoder, test, phrasing, False)
        revised = score(model, tr, route, decoder, test, phrasing, True) if request else None
        reports.append({"prompt": phrasing, "original": baseline, "corrective": revised})
    return {
        "trigger": initial,
        **controls,
        "corrective_requested": request,
        "held_out": reports,
    }


def unsteered(model, rng, states):
    # States and candidate sampling are independent. No state goes into generate().
    prompt = "The next few lines are"
    length = len(states[0].rows)
    candidates = [model.generate(prompt, length, rng) for _ in range(4)]
    valid = [i for i, g in enumerate(candidates) if len(g.hidden) == length]
    choices = [asdict(bridge.choose(x, [candidates[i].hidden for i in valid])) for x in states]
    return {
        "prompt": prompt,
        "candidate_indices": valid,
        "choices": choices,
        "cadence": [
            {
                "tokens": g.tokens.tolist(),
                "rows": len(g.hidden),
                "first_s": float(g.intervals_s[0]) if g.tokens.size else None,
                "gaps_s": g.intervals_s[1:].tolist(),
            }
            for g in candidates
        ],
    }


def run(model_id, smoke_only):
    start = perf_counter()
    rng = np.random.default_rng(SEED)
    path = native.MODELS / native.FILES[model_id]
    stamp = path.stat()
    digest = sha256(path)
    with native.NativeBridge(model_id) as model:
        result = {
            "model": native.FILES[model_id],
            "gguf_sha256": digest,
            "mode": "smoke" if smoke_only else "cooccurrence",
            "backend": model.backend,
            "arch": model.arch,
            "width": model.width,
            "layers": model.layers,
            "library_sha256": native.HASHES["libllama.so"],
            "sources": protocol()["sources"],
            "seed": SEED,
        }
        if smoke_only:
            result.update(smoke(model, rng))
        else:
            ids = rng.choice(model.vocab_size, size=2, replace=False)
            support, test, assignments = sample_episodes(rng)
            tr, scale = calibration(model, model.token_rows(ids), support)
            result.update(
                anchors=ids.tolist(),
                calibration=scale,
                support=[x.rows.tolist() for x in support],
                queries=[x.rows.tolist() for x in test],
                label_assignments=[a.tolist() for a in assignments],
            )
            result["cooccurrence"] = {}
            for route in ("embd", "cvec"):
                print(f"running {route} with demonstrations", file=sys.stderr, flush=True)
                result["cooccurrence"][route] = cooccurrence(
                    model, tr, route, support, test, assignments
                )
            print("running separate readout diagnostic", file=sys.stderr, flush=True)
            samples = [pairs(rng, n) for n in BUDGETS[model_id]]
            result.update(
                pair_counts_fit_trigger_test=BUDGETS[model_id],
                fit_trigger_prompts=PROMPTS[:2],
                test_targets=targets(samples[-1]).tolist(),
                unsteered=unsteered(model, rng, samples[-1]),
            )
            for route in ("embd", "cvec"):
                result[route] = experiment(model, tr, route, *samples)
        result["cuda_mapped"] = "libggml-cuda" in Path("/proc/self/maps").read_text()
    end = path.stat()
    if (stamp.st_ino, stamp.st_size, stamp.st_mtime_ns) != (
        end.st_ino,
        end.st_size,
        end.st_mtime_ns,
    ):
        raise RuntimeError("GGUF changed during inference")
    result["elapsed_s"] = perf_counter() - start
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=BUDGETS, default="4b")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--smoke", action="store_true")
    mode.add_argument("--preregister", action="store_true")
    args = parser.parse_args()
    directory = ROOT / "research/bridge_proto1"
    if directory.resolve() != directory:
        raise ValueError("refusing redirected output path")
    directory.mkdir(exist_ok=True)
    frozen = protocol()
    registration = directory / f"preregister-{SEED:x}.json"
    if args.preregister:
        with registration.open("x") as output:
            json.dump(
                dict(frozen, registered_utc=datetime.now(timezone.utc).isoformat()),
                output,
                indent=2,
                allow_nan=False,
            )
            output.write("\n")
        print(json.dumps({"preregistration": str(registration), "sha256": sha256(registration)}))
        return
    if not registration.is_file() or registration.is_symlink():
        parser.error("run --preregister before inference")
    original = registration.read_bytes()
    plan = json.loads(original)
    plan.pop("registered_utc")
    if plan != json.loads(json.dumps(frozen)):
        parser.error("registration differs from current source or protocol")
    result = run(args.model, args.smoke)
    if frozen != protocol() or registration.read_bytes() != original:
        raise RuntimeError("source or plan changed during inference")
    result["preregistration_sha256"] = hashlib.sha256(original).hexdigest()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = directory / f"{args.model}-{stamp}.json"
    payload = json.dumps(result, indent=2, allow_nan=False)
    with path.open("x") as output:
        output.write(payload + "\n")
    print(json.dumps({"report": str(path), "elapsed_s": result["elapsed_s"]}))


if __name__ == "__main__":
    main()
