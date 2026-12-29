"""Option C2 pre-registered fixed-order experiment. Run directly with --directory DIR.

Offline first. --live reuses the exact C-G commitments and does not refit.
Primary metric is all eight hidden cases. Bootstrap tasks, not individual cases.
F wins a specified comparison only if the paired interval is strictly positive.
No model selection on sealed results. Timing alone determines the live prefix.
"""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from itertools import pairwise
import json
from pathlib import Path
import sys
from time import perf_counter, process_time

import numpy as np
import torch

if __package__:
    from . import placenta_vs_qwen_eval as c1
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import placenta_vs_qwen_eval as c1
    finally:
        sys.path.pop(0)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core/plastic"))
try:
    import composition_world as world
    import neural_specialist as neural
finally:
    sys.path.pop(0)

MODEL = c1.MODEL
compact = c1.compact
RESAMPLES = c1.RESAMPLES
K = 5
BUDGET = 64
EPOCHS = 24
TARGET_SECONDS = 320
SEED = 38172


def parse(content):
    try:
        obj = json.loads(content)
    except (ValueError, TypeError):
        return None
    if type(obj) is not dict or set(obj) != {"program"}:
        return None
    p = obj["program"]
    if (
        type(p) is list
        and len(p) == world.DEPTH
        and all(type(i) is int and i in world.ACTIONS for i in p)
    ):
        return tuple(p)
    return None


def request(visible, feedback):
    text = [
        "Find one program transforming EVERY input to its target, generalizing to new inputs.",
        "Use exactly four operation IDs in execution order. Repetitions allowed. Each operation "
        "uses its entire previous input simultaneously. After EACH operation clamp every "
        "integer to [-999,999]. All lists have length 8. No shorter program is equivalent.",
        *(f"{i} = {d}" for i, d in enumerate(world.DEFINITIONS)),
        "Examples [input,target]: " + compact(visible),
        *feedback,
        'Return your best new program as JSON with key "program" and four integer IDs.',
    ]
    plan = dict(
        type="array",
        items=dict(type="integer", enum=list(world.ACTIONS)),
        minItems=world.DEPTH,
        maxItems=world.DEPTH,
    )
    schema = dict(
        type="object",
        properties=dict(program=plan),
        required=["program"],
        additionalProperties=False,
    )
    return dict(
        model=MODEL,
        temperature=0,
        seed=0,
        stream=False,
        max_tokens=80,
        chat_template_kwargs={"enable_thinking": False},
        messages=[dict(role="user", content="\n".join(text))],
        response_format=dict(
            type="json_schema", json_schema=dict(name="answer", strict=True, schema=schema)
        ),
    )


def qwen(visible, chat):
    """Nested arms. Share A as B's first proposal including its cost."""
    x, y = zip(*visible, strict=True)
    calls = []
    feedback = []
    used = 0
    last = None
    for i in range(K):
        call = c1.ask(chat, request(visible, feedback))
        calls.append(call)
        plan = parse(call["reply"]["choices"][0]["message"]["content"])
        call["parse_failure"] = plan is None
        matched = False
        if plan is None:
            feedback.append("Invalid format. Return four valid integer IDs.")
        else:
            last = plan
            out = world.run(x, plan)
            used += 1
            matched = out == y
            call["outputs"] = out
            feedback.append(
                f"Failed program {compact(plan)} gave these actual outputs in example order: {compact(out)}. Correct the mismatches."
            )
        choice = neural.Choice(last, used, matched)
        if i == 0:
            direct = choice
        if matched:
            break
    return direct, choice, calls


def signatures(examples):
    xs, ys = zip(*(tuple(zip(*ex, strict=True)) for ex in examples), strict=True)
    h = neural.features(xs, ys, [world.DEPTH] * len(xs)).numpy()
    return np.concatenate([h.mean(1), h.std(1)], axis=1)


def retrieve(visible, train, budget, index=None):
    if index is None:
        index = signatures([t.visible for t in train])
    distances = np.square(index - signatures([visible])).sum(1)
    ids = distances.argsort(kind="stable")[:budget]
    x, y = zip(*visible, strict=True)
    for used, i in enumerate(ids, 1):
        plan = train[i].program
        if world.run(x, plan) == y:
            return neural.Choice(plan, used, True)
    return neural.Choice(train[ids[0]].program, len(ids), False)


def grade(task, choice):
    x, y = zip(*task.hidden, strict=True)
    out = world.run(x, choice.program) if choice.program else ()
    failure = None
    if not choice.program:
        failure = "invalid"
    elif out != y:
        failure = "visible_only" if choice.matched else "miss"
    return dict(**asdict(choice), passed=out == y, failure=failure, hidden_outputs=out)


def usage(calls):
    return dict(
        calls=len(calls),
        parse_failures=sum(c["parse_failure"] for c in calls),
        **{
            k: sum(c["reply"]["usage"][k] for c in calls)
            for k in ("prompt_tokens", "completion_tokens")
        },
    )


def summarize(rows):
    def outcomes(a):
        return np.array([r["arms"][a]["passed"] for r in rows], dtype=int)

    summary = {}
    for arm in sorted(rows[0]["arms"]):
        results = [r["arms"][arm] for r in rows]
        passed = outcomes(arm)
        diffs = outcomes("F") - passed
        summary[arm] = dict(
            passes=int(passed.sum()),
            rate=float(passed.mean()),
            F_minus_arm=float(diffs.mean()),
            F_minus_arm_ci=c1.cluster_ci(diffs),
            F_only=int((diffs == 1).sum()),
            arm_only=int((diffs == -1).sum()),
            failures=dict(Counter(z["failure"] for z in results if z["failure"])),
            executions=sum(z["used"] for z in results),
            mean_executions=sum(z["used"] for z in results) / len(rows),
            seconds=sum(z["seconds"] for z in results),
            cpu_seconds=None if arm in "AB" else sum(z["cpu_seconds"] for z in results),
            **usage(
                [
                    c
                    for r in rows
                    for c in (r["calls"][:1] if arm == "A" else r["calls"] if arm == "B" else [])
                ]
            ),
        )
    return summary


def timed(fn, *args, **kwargs):
    t, c = perf_counter(), process_time()
    result = fn(*args, **kwargs)
    return result, dict(seconds=perf_counter() - t, cpu_seconds=process_time() - c)


def offline(train, test, path):
    records, preparation = timed(neural.traces, train)
    models = {a: neural.Specialist() for a in "CDF"}
    meta = dict(
        trace_preparation=preparation,
        verified=sum(r.passed for r in records),
        failed=sum(not r.passed for r in records),
        parameters=sum(t.numel() for t in models["F"].parameters()),
    )
    for arm in "FD":
        _, meta[arm] = timed(models[arm].fit, records, epochs=EPOCHS, shuffle=arm == "D")
    models["F"].save(path)
    models["G"] = neural.Specialist.load(path)
    digests = {a: m.state_digest() for a, m in models.items()}
    if digests["G"] != digests["F"] or len(set(digests.values())) != 3:
        raise RuntimeError("checkpoint or control state mismatch")
    meta.update(digests=digests, checkpoint_sha256=sha256(path.read_bytes()).hexdigest())
    index, meta["index"] = timed(signatures, [t.visible for t in train])
    rows = []
    for i, t in enumerate(test):
        plans = {a: timed(m.solve, t.visible, BUDGET) for a, m in models.items()}
        plans["E"] = timed(retrieve, t.visible, train, BUDGET, index)
        if plans["F"][0] != plans["G"][0]:
            raise RuntimeError("reload changed commitment")
        arms = {a: dict(**grade(t, p), **timing) for a, (p, timing) in plans.items()}
        rows.append(dict(index=i, task=asdict(t), arms=arms))
    if digests != {a: m.state_digest() for a, m in models.items()}:
        raise RuntimeError("solver mutated during evaluation")
    return dict(training=meta, rows=rows)


def live(test, probe, prior, chat):
    start = perf_counter()
    _, _, probe_calls = qwen(probe.visible, chat)
    probe_seconds = perf_counter() - start
    if any(c["parse_failure"] for c in probe_calls):
        raise RuntimeError("invalid schema output during probe")
    estimated = probe_seconds * K / len(probe_calls)
    n = min(len(test), max(1, int((TARGET_SECONDS - probe_seconds) / estimated)))
    print(f"Probe {probe_seconds:.3f}s, planned N={n}", flush=True)
    rows = []
    for i, t in enumerate(test[:n]):
        old = prior["rows"][i]
        if compact(old["task"]) != compact(asdict(t)):
            raise ValueError("offline task mismatch")
        a, b, calls = qwen(t.visible, chat)
        arms = old["arms"].copy()
        for arm, p, used_calls in [("A", a, calls[:1]), ("B", b, calls)]:
            arms[arm] = dict(**grade(t, p), seconds=sum(c["seconds"] for c in used_calls))
        rows.append(dict(**{**old, "arms": arms}, calls=calls))
        elapsed = perf_counter() - start
        print(f"Matched {len(rows)}/{n}, {elapsed:.1f}s", flush=True)
        if elapsed + estimated > 350:
            break
    return dict(
        rows=rows,
        probe=dict(
            requests=probe_calls,
            visible=probe.visible,
            seconds=probe_seconds,
            projected_n=n,
            **usage(probe_calls),
        ),
        physical=usage([c for r in rows for c in r["calls"]]),
    )


def fingerprint(obj):
    return sha256(compact(obj).encode()).hexdigest()


def write(path, obj):
    with path.open("x") as f:
        json.dump(obj, f, allow_nan=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    mode = "live" if args.live else "offline"
    prefix = args.directory / "option_c2"
    output = prefix.with_name(f"option_c2_{mode}_receipt.json")
    checkpoint = prefix.with_suffix(".pt")
    if output.exists() or (not args.live and checkpoint.exists()):
        parser.error("use a fresh output path")
    start = perf_counter()
    train, test, probe = world.generate(seed=SEED)
    edges = [{p for t in tasks for p in pairwise(t.program)} for tasks in (train, test)]
    if edges[0] & edges[1]:
        raise RuntimeError("adjacency leakage")
    sources = [Path(__file__), Path(world.__file__), Path(neural.__file__), Path(c1.__file__)]
    design = dict(
        code_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in sources},
        python=sys.version,
        torch=torch.__version__,
        numpy=np.__version__,
        device="cpu",
        threads=4,
        seed=SEED,
        train=len(train),
        sealed=len(test),
        edges=[sorted(e) for e in edges],
        tasks_sha256=fingerprint([asdict(t) for t in [*train, *test, probe]]),
        epochs=EPOCHS,
        budget=BUDGET,
        attempts=K,
        shared_first_call=True,
        target_seconds=TARGET_SECONDS,
        bootstrap=dict(seed=c1.BOOTSTRAP_SEED, resamples=RESAMPLES, unit="task", paired=True),
    )
    meta = dict(mode=mode, design=design, started=datetime.now(timezone.utc).isoformat())
    if args.live:
        raw = prefix.with_name("option_c2_offline_receipt.json").read_bytes()
        prior = json.loads(raw)
        if compact(prior["design"]) != compact(design):
            raise ValueError("different offline design")
        props = c1.local("/props")
        if props["model_alias"] != MODEL:
            raise ValueError("wrong model")
        meta.update(
            model=MODEL,
            model_path=props["model_path"],
            build=props["build_info"],
            endpoint="http://127.0.0.1:8080",
            concurrency=1,
            offline_sha256=sha256(raw).hexdigest(),
        )
    write(prefix.with_name(f"option_c2_{mode}_design.json"), meta)
    result = (
        live(test, probe, prior, c1.chat_local) if args.live else offline(train, test, checkpoint)
    )
    summary = summarize(result["rows"])
    write(
        output,
        dict(
            **meta,
            **result,
            n=len(result["rows"]),
            summary=summary,
            elapsed_seconds=perf_counter() - start,
        ),
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
