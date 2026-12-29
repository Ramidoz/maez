"""Option C1. Run directly with --output PATH (offline), add --live for loopback.

Pairs are consecutive, both missions must pass. One independent batch per
world per arm. C gets an extra ungraded notes pass on exactly B's inputs,
then the same schema-constrained answer pass with its own notes appended.
No calls share conversation state, scores, plans or notes across arms.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection
from itertools import product
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import numpy as np

# As in sleeping_writers_eval, bypass the live package initializers.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core/plastic"))
try:
    from delayed_world import DelayedWorld
    from placenta_core import PlacentaMind
finally:
    sys.path.pop(0)

if __package__:
    from .sleeping_writers_eval import NearestHistoryReferee
else:
    from sleeping_writers_eval import NearestHistoryReferee


MODEL = "qwen38-27b"
NOTES = 512
BOOTSTRAP_SEED = 1701
RESAMPLES = 20000


def compact(x):
    return json.dumps(x, separators=(",", ":"))


def prompt(actions, outcomes, probes, missions):
    lines = [
        "Choose action sequences for independent tasks in the same deterministic environment.",
        f"Action IDs={compact(actions)}. Outcome IDs={compact(outcomes)}.",
        "An action gives one outcome and can affect later outcomes. Repetition is allowed.",
    ]
    if probes:
        lines += [
            "Each observation is [prefix, action, outcome]. Start fresh, execute prefix in order, "
            "then executing action gives outcome. [] means no prior actions.",
            "probes=" + compact(probes),
        ]
    lines += [
        "Each task is [start, targets, extras]. Begin fresh and execute start in order. "
        "For each index i choose an action that produces targets[i], then execute extras[i] "
        "in order before continuing. Ignore outcomes during start and extras. "
        "Commit all choices now. A task passes only if ALL its chosen actions produce "
        "the requested outcomes in sequence.",
        "tasks=" + compact(missions),
    ]
    return "\n".join(lines)


def request_body(text, actions, count, *, notes=False):
    body = dict(
        model=MODEL,
        temperature=0,
        seed=0,
        stream=False,
        chat_template_kwargs={"enable_thinking": False},
    )
    if notes:
        text += (
            f"\nYou have up to {NOTES} tokens for analysis before a separate final answer. "
            "Derive useful predictions and candidate plans from the observations. "
            "Write concise working notes for that answer."
        )
        body["max_tokens"] = NOTES
    else:
        text += (
            f'\nReturn only a JSON object with key "plans" containing {count} arrays in task order. '
            "Each array contains exactly 3 integer action IDs, one per target. "
            "Exclude start and extras. Give your best guess for every task."
        )
        item = dict(type="integer", enum=list(actions))
        plan = dict(type="array", items=item, minItems=3, maxItems=3)
        plans = dict(type="array", items=plan, minItems=count, maxItems=count)
        schema = dict(
            type="object",
            properties={"plans": plans},
            required=["plans"],
            additionalProperties=False,
        )
        body["response_format"] = dict(
            type="json_schema", json_schema=dict(name="answer", strict=True, schema=schema)
        )
        body["max_tokens"] = 64 + 24 * count
    body["messages"] = [dict(role="user", content=text)]
    return body


def parse_plans(content, count, actions):
    try:
        plans = json.loads(content)["plans"]
    except (TypeError, ValueError, KeyError):
        return [None] * count
    if not isinstance(plans, list) or len(plans) != count:
        return [None] * count
    return [
        p
        if isinstance(p, list) and len(p) == 3 and all(type(a) is int and a in actions for a in p)
        else None
        for p in plans
    ]


def local(path, body=None):
    connection = HTTPConnection("127.0.0.1", 8080, timeout=90)
    try:
        connection.request(
            "GET" if body is None else "POST",
            path,
            None if body is None else compact(body).encode(),
            {"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        data = json.load(response)
        if response.status != 200:
            raise RuntimeError((response.status, data))
        return data
    finally:
        connection.close()


def chat_local(body):
    sleep(0.35)  # yield the single slot between calls
    return local("/v1/chat/completions", body)


def ask(chat, body):
    start = perf_counter()
    reply = chat(body)
    if reply["model"] != MODEL:
        raise RuntimeError("unexpected model")
    return dict(body=body, reply=reply, seconds=perf_counter() - start)


def qwen(chat, arm, actions, outcomes, probes, missions):
    text = prompt(actions, outcomes, probes if arm != "A" else (), missions)
    calls = []
    if arm == "C":
        notes = ask(chat, request_body(text, actions, len(missions), notes=True))
        calls.append(notes)
        text += (
            "\nYour preliminary notes (possibly incomplete):\n"
            + notes["reply"]["choices"][0]["message"]["content"]
        )
    answer = ask(chat, request_body(text, actions, len(missions)))
    calls.append(answer)
    content = answer["reply"]["choices"][0]["message"]["content"]
    return parse_plans(content, len(missions), actions), calls


def offline(actions, probes, missions, control_seed):
    mind = PlacentaMind(len(actions))
    for probe in probes:
        mind.record_probe(*probe)
    fit = mind.consolidate()
    digest = mind.state_digest()
    nearest = NearestHistoryReferee(probes, len(actions))
    scrambled = mind.scramble_operators(control_seed)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "state.npz"
        mind.save(path)
        restored = PlacentaMind.load(path)
    reload_digest = restored.state_digest()
    plans = {
        "D": [nearest.plan(*m) for m in missions],
        "E": [mind.plan_mission(*m)["actions"] for m in missions],
        "F": [mind.plan_lookahead(*m)["actions"] for m in missions],
        "G": [scrambled.plan_lookahead(*m)["actions"] for m in missions],
        "H": [restored.plan_lookahead(*m)["actions"] for m in missions],
    }
    if not (
        digest == reload_digest == mind.state_digest() == restored.state_digest()
        and plans["F"] == plans["H"]
    ):
        raise RuntimeError("checkpoint or planning mismatch")
    return plans, dict(
        fit=fit, digest=digest, reload_digest=reload_digest, control_seed=control_seed
    )


def score(world, missions, plans):
    rows = []
    for m, plan in zip(missions, plans, strict=True):
        outcomes = world.referee_outcomes(m, plan) if plan is not None else ()
        failure = (
            "invalid"
            if plan is None
            else next(
                (
                    f"step_{i}"
                    for i, (y, t) in enumerate(zip(outcomes, m[1], strict=True), 1)
                    if y != t
                ),
                None,
            )
        )
        rows.append(dict(plan=plan, outcomes=outcomes, failure=failure))
    return rows


def cluster_ci(values):
    # Each element is a whole world's rate or within-world paired difference.
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    samples = rng.choice(values, size=(RESAMPLES, len(values)))
    return np.quantile(samples.mean(axis=1), [0.025, 0.975]).tolist()


def summarize(worlds, pairs):
    counts = {}
    summary = {}
    for arm in sorted(worlds[0]["arms"]):
        calls = [call for w in worlds for call in w["calls"].get(arm, [])]
        rows = [w["arms"][arm] for w in worlds]
        failures = Counter(r["failure"] for batch in rows for r in batch if r["failure"])
        passed = [[r["failure"] is None for r in batch] for batch in rows]
        singles = [sum(batch) for batch in passed]
        counts[arm] = [
            sum(a and b for a, b in zip(batch[::2], batch[1::2], strict=True)) for batch in passed
        ]
        summary[arm] = dict(
            pairs=sum(counts[arm]),
            pair_ci=cluster_ci(np.array(counts[arm]) / pairs),
            missions=sum(singles),
            mission_ci=cluster_ci(np.array(singles) / (2 * pairs)),
            failures=dict(failures),
            calls=len(calls),
            **{
                k: sum(c["reply"]["usage"][k] for c in calls)
                for k in ("prompt_tokens", "completion_tokens")
            },
        )
    for arm, stats in summary.items():
        diffs = (np.array(counts["F"]) - counts[arm]) / pairs
        stats["F_minus_arm"] = float(diffs.mean())
        stats["F_minus_arm_ci"] = cluster_ci(diffs)
    return summary


def evaluate(n_worlds, pairs, *, chat=None):
    if min(n_worlds, pairs) < 1:
        raise ValueError("positive counts required")
    start = perf_counter()
    worlds = []
    for seed in range(n_worlds):
        world = DelayedWorld(seed)
        probes = world.probes()
        missions = world.referee_missions(pairs)
        plans, record = offline(world.actions, probes, missions, 10000 + seed)
        calls = {}
        if chat is not None:
            for arm in "ABC":
                plans[arm], calls[arm] = qwen(
                    chat, arm, world.actions, world.outcomes, probes, missions
                )
        arms = {arm: score(world, missions, batch) for arm, batch in plans.items()}
        # Descriptive audit only, after commitment. Colliding transitions can
        # make one plan work from either start despite distinct initial states.
        wins = [
            {
                p
                for p in product(world.actions, repeat=len(m[1]))
                if world.referee_outcomes(m, p) == m[1]
            }
            for m in missions
        ]
        if not all(wins):
            raise RuntimeError("infeasible mission")
        record["disjoint_pairs"] = sum(
            a.isdisjoint(b) for a, b in zip(wins[::2], wins[1::2], strict=True)
        )
        worlds.append(
            dict(seed=seed, probes=probes, missions=missions, calls=calls, arms=arms, **record)
        )
        if chat is chat_local:
            print(f"{len(worlds)}/{n_worlds} worlds, {perf_counter() - start:.1f}s", flush=True)
    return dict(
        n_worlds=n_worlds,
        pairs_per_world=pairs,
        worlds=worlds,
        summary=summarize(worlds, pairs),
        bootstrap=dict(seed=BOOTSTRAP_SEED, resamples=RESAMPLES, unit="world"),
        eval_seconds=perf_counter() - start,
    )


def probe_and_size(chat):
    """One disjoint B batch. Project 4 prefills, 3 answers and a full notes pass.

    Maximize matched pairs under 320 seconds within the 32-world offline
    sample, breaking ties toward more independent worlds. Never use scores.
    """
    world = DelayedWorld(99999)
    plans, [probe] = qwen(
        chat, "B", world.actions, world.outcomes, world.probes(), world.referee_missions(4)
    )
    if None in plans:
        raise RuntimeError("probe did not produce valid plans")
    reply = probe["reply"]
    timing = reply["timings"]
    decode = timing["predicted_ms"] / 1000
    per_token = decode / timing["predicted_n"]
    prefill = timing["prompt_ms"] / 1000
    overhead = max(0.35, probe["seconds"] - prefill - decode)
    candidates = []
    for pairs in range(4, 7):
        # Include re-reading the analysis, even without prefix caching.
        ratio = pairs / 4
        seconds = 4 * overhead + prefill * (
            4 + 0.5 * (ratio - 1) + NOTES / reply["usage"]["prompt_tokens"]
        )
        seconds += 3 * ratio * decode + NOTES * per_token
        worlds = min(32, int(320 / seconds))
        candidates.append((worlds * pairs, worlds, pairs, worlds * seconds))
    _, n_worlds, pairs, projected = max(candidates)
    if n_worlds < 2:
        raise RuntimeError("probe too slow for multiple worlds")
    return dict(
        probe=probe, probe_seed=99999, n_worlds=n_worlds, pairs=pairs, projected_seconds=projected
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use a new receipt path")
    start = perf_counter()
    files = [
        Path(__file__),
        Path(__file__).with_name("sleeping_writers_eval.py"),
        ROOT / "core/plastic/placenta_core.py",
        ROOT / "core/plastic/delayed_world.py",
    ]
    meta = dict(
        started_utc=datetime.now(timezone.utc).isoformat(),
        code_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in files},
        python=sys.version,
        numpy=np.__version__,
        live=args.live,
    )
    if args.live:
        props = local("/props")
        if props["model_alias"] != MODEL:
            raise RuntimeError("wrong local model")
        meta.update(
            model=MODEL,
            model_path=props["model_path"],
            context=props["default_generation_settings"]["n_ctx"],
            build=props["build_info"],
            endpoint="http://127.0.0.1:8080",
            concurrency=1,
        )
        sizing = probe_and_size(chat_local)
        meta["sizing"] = sizing
        print(
            "Probe seconds",
            sizing["probe"]["seconds"],
            "worlds",
            sizing["n_worlds"],
            "pairs/world",
            sizing["pairs"],
            "projected seconds",
            sizing["projected_seconds"],
            flush=True,
        )
        result = evaluate(sizing["n_worlds"], sizing["pairs"], chat=chat_local)
    else:
        result = evaluate(32, 12)
    result.update(meta, elapsed_seconds=perf_counter() - start)
    with args.output.open("x") as out:
        json.dump(result, out, allow_nan=False, indent=2)
    print(json.dumps(result["summary"], indent=2))
    print("Elapsed seconds", result["elapsed_seconds"])


if __name__ == "__main__":
    main()
