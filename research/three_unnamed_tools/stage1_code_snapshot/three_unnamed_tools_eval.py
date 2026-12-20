"""The Three Unnamed Tools: pre-registration and falsification matrix.

Run per shell (never inside a unit test; tests inject a fake shell):

    PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 CUDA_VISIBLE_DEVICES="" taskset -c 16-31 \\
      .venv/bin/python scripts/experiments/three_unnamed_tools_eval.py --shell qwen15b

Order of events, which is the point of the file:

1. generate deterministic train/dev/test lives and audit the splits;
2. write an immutable ``preregister-<hash>.json`` (code hashes, model revision,
   split sizes, seed, hyperparameters, pass bars);
3. save the held-out test Ghosts once, with a digest manifest; every later
   shell must load those exact files or the run is refused;
4. train the nerve on train/dev only;
5. run the eight controls on the held-out lives and write the verdict.

The ghost and nerve modules are imported as top-level names from the
``plastic`` directory, so no package ``__init__`` (and no live organ) is loaded.
Bars are derived from the test size, never typed per run. C7 is a reference
only and decides nothing. C2 and C3 regroup the same held-out answers as C1
(a twin, and a life asked another goal, are each another test input), so they
are stricter readings of one answer table, not independent samples.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
PLASTIC_DIR = ROOT / "core" / "plastic"
CHANCE_CONTROLS = ("c4_empty_ghost", "c5_shuffled_ghost", "c6_constant_ghost")
# Unrelated prose for Control 8: fourteen paragraphs, roughly 1,700-1,900 decoder tokens.
PASSAGES = (
    (
        "The river begins as a thread of meltwater high above the tree line, where snow "
        "lingers into early summer. For the first few miles it is narrow enough to step "
        "across, and its bed is a jumble of grey stones worn smooth by centuries of "
        "spring floods. Lower down, small streams join it from side valleys, and the "
        "water turns from clear to a pale green. By the time it reaches the plain it is "
        "wide and slow, carrying silt that farmers have depended on for generations. "
        "Herons stand in the shallows at dawn, waiting without moving for small fish to "
        "drift within reach."
    ),
    (
        "Baking bread at home asks for patience more than skill. Flour, water, salt and a "
        "little yeast are stirred together until no dry patches remain, and then the bowl "
        "is covered and left alone for several hours. During that time the dough slowly "
        "doubles in size and develops a faintly sour smell. It is folded a few times, "
        "shaped into a round, and left to rise once more while the oven heats. The loaf "
        "goes in on a hot tray with a splash of water to make steam. Forty minutes later "
        "the crust is deep brown and crackles quietly as it cools on the rack."
    ),
    (
        "For thirty years the keeper of the northern lighthouse wrote a short entry in "
        "his journal every evening. He recorded the direction of the wind, the height of "
        "the waves, and the names of any ships that passed within sight. Most entries "
        "were only two or three lines long, yet together they form one of the most "
        "complete weather records on that stretch of coast. Researchers who study storms "
        "still consult the faded pages. They have found that the worst gales tended to "
        "arrive in late November, usually after several days of unusually calm and mild "
        "weather."
    ),
    (
        "The market opens before sunrise, when the square is still lit by a few yellow "
        "lamps. Farmers unload crates of apples, onions and cabbages from the backs of "
        "their vans and arrange them on wooden tables. By seven the first customers "
        "arrive, mostly cooks from nearby restaurants who know exactly what they want and "
        "how much they are willing to pay. Later in the morning the pace slows, and "
        "families wander between the stalls tasting cheese and honey. At noon the bell on "
        "the town hall rings twelve times, and within an hour the square is swept clean "
        "again."
    ),
    (
        "A bicycle is one of the most efficient machines ever built. A rider on level "
        "ground uses less energy per mile than a person walking, and far less than any "
        "motor vehicle. The secret lies in the wheels, which turn the stop-and-start "
        "motion of the legs into smooth forward travel, and in the gears, which let the "
        "rider keep a steady rhythm on hills. Early models had no chain at all, and the "
        "pedals were fixed directly to an enormous front wheel. They were fast but "
        "dangerous, and a sudden stop could throw the rider headfirst onto the road."
    ),
    (
        "Each autumn, millions of small birds leave the northern forests and fly south "
        "along the coast. They travel mostly at night, when the air is cooler and calmer, "
        "and they rest during the day in marshes and hedgerows. No one is entirely sure "
        "how they find their way. Experiments suggest that they use the position of the "
        "stars, the angle of the setting sun, and even the magnetic field of the earth. "
        "Young birds making the journey for the first time manage it without any guidance "
        "from their parents, which means that at least part of the route must be "
        "inherited."
    ),
    (
        "Glass is made from some of the most ordinary materials on earth. Sand, soda ash "
        "and limestone are heated in a furnace until they melt into a glowing orange "
        "liquid. If that liquid is cooled quickly, its atoms do not have time to arrange "
        "themselves into regular crystals, and what remains is a hard, clear solid. "
        "Craftsmen learned long ago to gather a blob of molten glass on the end of a "
        "hollow pipe and blow it into a bubble. With a few simple tools and a great deal "
        "of practice, that bubble can be shaped into a bottle, a bowl or a delicate "
        "drinking cup."
    ),
    (
        "The night train leaves the capital at ten and reaches the mountains shortly "
        "after dawn. Passengers who have booked a sleeping compartment find their beds "
        "already made, with a folded blanket and a small bottle of water on each pillow. "
        "As the city lights fall behind, the carriage settles into a gentle rocking that "
        "sends most people to sleep within minutes. Around four in the morning the train "
        "stops at a border station, and for a while there are voices and footsteps on the "
        "platform. When the travellers wake, the window shows pine forests and, far above "
        "them, the first snow."
    ),
    (
        "Tea was first drunk as a medicine, long before it became an everyday comfort. "
        "The leaves were boiled with ginger, orange peel and sometimes salt, producing a "
        "bitter soup that was thought to clear the mind. Over many centuries growers "
        "learned to dry and roll the leaves in different ways, and the drink grew lighter "
        "and more fragrant. Traders carried it west along mountain roads and later by "
        "sea. In some countries it is now taken with milk and sugar, in others with mint "
        "or lemon, and in a few places it is still whisked into a green froth in a small "
        "bowl."
    ),
    (
        "A vegetable garden rewards the person who pays attention to small things. Seeds "
        "sown a week too early may rot in cold soil, while those sown a week too late may "
        "struggle in the summer heat. Experienced gardeners watch the weather, feel the "
        "earth with their hands, and keep notes from one year to the next. They know "
        "which corner of the plot stays damp after rain and which dries out first. In "
        "August, when the beans are climbing their poles and the tomatoes are turning "
        "red, all that careful watching seems a very small price to have paid."
    ),
    (
        "Old maps tell us as much about the people who drew them as about the land "
        "itself. Coastlines that sailors visited often are traced with great care, while "
        "the interiors of continents are left blank or filled with drawings of imagined "
        "animals. Distances were estimated from the number of days a journey took, so a "
        "road through difficult hills appears longer than it really was. Rivers bend in "
        "the wrong direction, and islands appear that no one has ever found again. Even "
        "so, a traveller with one of these maps and a good deal of common sense could "
        "usually reach the next town."
    ),
    (
        "Before a concert begins, the musicians of an orchestra tune their instruments to "
        "a single note played by the oboe. For a few seconds the hall is filled with a "
        "wandering, shapeless sound as dozens of strings and pipes settle onto the same "
        "pitch. Then the conductor walks out, the audience falls silent, and the first "
        "bar begins. Each player has only a single line of the music to follow, yet the "
        "conductor must hear all of them at once. A small movement of the hand can ask "
        "the violins to play more softly or tell the drums that their moment is about to "
        "arrive."
    ),
    (
        "Winter arrives early in the high villages. By the end of October the cattle have "
        "been brought down from the summer pastures, and firewood is stacked under the "
        "eaves of every house. When the first heavy snow closes the pass, the villagers "
        "rely on what they have stored: potatoes, dried beans, smoked meat and jars of "
        "fruit. The long evenings are spent mending tools, carving spoons and telling "
        "stories that everyone has heard many times before. In March the road is cleared "
        "again, and the first truck to arrive from the valley is greeted almost like a "
        "returning relative."
    ),
    (
        "On a clear night far from any town, about three thousand stars can be seen "
        "without a telescope. They appear to be fixed in place, but each one is moving, "
        "some of them at hundreds of miles every second. They are simply so distant that "
        "their motion cannot be noticed within a human lifetime. The light from the "
        "nearest of them takes more than four years to reach us, and the light from the "
        "faintest has been travelling since before the pyramids were built. Looking up, "
        "then, is a way of looking into the past, at a sky that no longer quite exists."
    ),
)


def default_config():
    return {
        "shell": "qwen15b",
        "train": 108,
        "dev": 36,
        "test": 72,
        "seed": 0,
        "epochs": 4,
        "lr": 3e-3,
        "tokens_per_slot": 3,
        "hidden_dim": 32,
        "out_dir": "research/three_unnamed_tools",
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for key, value in default_config().items():
        parser.add_argument(f"--{key.replace('_', '-')}", type=type(value), default=value)
    return parser.parse_args(argv)


def load_modules():
    """(nerve api, ghost world) as top-level modules; heavy imports happen only here."""
    if str(PLASTIC_DIR) not in sys.path:
        sys.path.insert(0, str(PLASTIC_DIR))
    return importlib.import_module("ghost_nerve"), importlib.import_module("ghost_world")


# ── statistics ────────────────────────────────────────────────────────────────


def paired_randomization_p(full, control):
    """Exact one-sided paired sign-flip p-value that ``full`` beats ``control``.

    Under the null each discordant pair is equally likely to favour either side,
    so the count favouring ``full`` is Binomial(discordant, 1/2)."""
    wins = sum(a > b for a, b in zip(full, control, strict=True))
    losses = sum(a < b for a, b in zip(full, control, strict=True))
    pairs = wins + losses
    return sum(math.comb(pairs, k) for k in range(wins, pairs + 1)) / 2**pairs


def holm(p_values):
    """Holm-Bonferroni adjusted p-values, in the order given."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted, running = [0.0] * len(p_values), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted


def pass_bars(n):
    """Pre-registered bars for ``n`` held-out lives (two thirds; chance = 1/3)."""
    two_thirds = -(-2 * n // 3)
    cdf, chance_max = 0.0, n
    for k in range(n + 1):  # smallest k with P(Binomial(n, 1/3) <= k) >= 0.975
        cdf += math.comb(n, k) * (1 / 3) ** k * (2 / 3) ** (n - k)
        if cdf >= 0.975:
            chance_max = k
            break
    return {
        "c1_min_correct": two_thirds,
        "c2_min_flips": two_thirds,
        "c3_min_worlds": two_thirds,
        "chance_max_correct": chance_max,
        "c8_max_rel_change": 0.02,
        "holm_alpha": 0.05,
    }


# ── files ─────────────────────────────────────────────────────────────────────


def _canonical(data):
    return json.dumps(data, sort_keys=True, indent=1).encode()


def _sha256_file(path):
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "absent"


def _write_atomic(path, data):
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(data)
    os.replace(partial, path)


def _preregister(out_dir, locked):
    data = _canonical(locked)
    digest = hashlib.sha256(data).hexdigest()
    path = out_dir / f"preregister-{digest[:16]}.json"
    if path.exists():
        if path.read_bytes() != data:
            raise AssertionError(f"pre-registration {path.name} exists with other content")
    else:
        _write_atomic(path, data)
        path.chmod(0o444)
    return path, digest


def _test_ghosts(gw, worlds, ghost_dir):
    """Save the held-out Ghosts once; afterwards only those exact file bytes are accepted.

    A directory that already holds anything but has no complete manifest is refused:
    regenerating would silently replace the evidence another shell was scored on."""
    manifest = ghost_dir / "manifest.json"
    if not manifest.exists():
        if ghost_dir.exists() and any(ghost_dir.iterdir()):
            raise AssertionError(f"{ghost_dir} holds ghosts but no manifest; refusing to rewrite")
        ghost_dir.mkdir(parents=True, exist_ok=True)
        entries = []
        for i, world in enumerate(worlds):
            path = ghost_dir / f"ghost-{i:03d}.json"
            world.ghost.save(path)
            entries.append(
                {
                    "file": path.name,
                    "raw_file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "ghost_digest": world.ghost.digest(),
                }
            )
        _write_atomic(manifest, _canonical({"ghosts": entries}))
    entries = json.loads(manifest.read_text()).get("ghosts", [])
    if len(entries) != len(worlds):
        raise AssertionError("test ghost manifest is incomplete for this number of lives")
    loaded = []
    for world, entry in zip(worlds, entries, strict=True):
        path = ghost_dir / entry["file"]
        if not path.is_file():
            raise AssertionError(f"test ghost manifest names a missing ghost file {path.name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["raw_file_sha256"]:
            raise AssertionError(f"saved test ghost {path.name}: raw file bytes changed")
        ghost = gw.Ghost.load(path)
        if not ghost.digest() == entry["ghost_digest"] == world.ghost.digest():
            raise AssertionError(f"saved test ghost {path.name} does not match its digest")
        loaded.append(replace(world, ghost=ghost))
    digests = [entry["ghost_digest"] for entry in entries]
    return loaded, digests, hashlib.sha256(manifest.read_bytes()).hexdigest()


# ── the matrix ────────────────────────────────────────────────────────────────


def _hit(world, result):
    """Actual first token, not a forced choice: an invalid token is never correct."""
    return bool(result.valid) and result.chosen_token.strip() == world.abc_target


def _controls(gw, shell, nerve, worlds, seed):
    full = [shell.predict_abc(w, nerve, ghost=w.ghost) for w in worlds]
    hits = {"c1_full_ghost": [_hit(w, r) for w, r in zip(worlds, full, strict=True)]}
    verified = [
        bool(r.valid) and gw.verify_abc_choice_on_real_fs(w, r.chosen_token.strip())
        for w, r in zip(worlds, full, strict=True)
    ]
    if verified != hits["c1_full_ghost"]:
        raise AssertionError("first-token scoring and the real filesystem disagree")
    out = {
        "c1_full_ghost": {
            "correct": sum(hits["c1_full_ghost"]),
            "real_fs_verified": sum(verified),
            "invalid": sum(not r.valid for r in full),
            "forced_correct": sum(
                r.forced_letter == w.abc_target for w, r in zip(worlds, full, strict=True)
            ),
        }
    }

    flips, both = 0, 0
    for world, result, hit in zip(worlds, full, hits["c1_full_ghost"], strict=True):
        twin = gw.make_twin_world(world)
        twin_result = shell.predict_abc(twin, nerve, ghost=twin.ghost)
        same = twin.abc_prompt_hash == world.abc_prompt_hash
        if not same or twin_result.prompt_hash != result.prompt_hash:
            raise AssertionError("twin lives were not shown a byte-identical prompt")
        flips += _hit(twin, twin_result)
        both += hit and _hit(twin, twin_result)
    out["c2_twin_flip"] = {"flips": flips, "both_correct": both}

    all_goals, goal_hits = 0, 0
    for world in worlds:
        asked = [gw.world_with_goal(world, goal) for goal in range(3)]
        if any(w.ghost.digest() != world.ghost.digest() for w in asked):
            raise AssertionError("the same-ghost control changed the ghost")
        got = [_hit(w, shell.predict_abc(w, nerve, ghost=w.ghost)) for w in asked]
        all_goals += all(got)
        goal_hits += sum(got)
    # Each (mapping, phrasing) triple of goals is asked by three lives: report the real count.
    triples = len({(w.mapping, w.template_id.rsplit(":", 1)[1]) for w in worlds})
    out["c3_all_goals"] = {
        "worlds": all_goals,
        "goal_correct": goal_hits,
        "distinct_triples": triples,
    }

    transforms = {
        "c4_empty_ghost": lambda i, g: gw.empty_ghost(g),
        "c5_shuffled_ghost": lambda i, g: gw.shuffled_ghost(g, np.random.default_rng([seed, i])),
        "c6_constant_ghost": lambda i, g: gw.constant_ghost(g),
    }
    for name, transform in transforms.items():
        hits[name] = [
            _hit(w, shell.predict_abc(w, nerve, ghost=transform(i, w.ghost)))
            for i, w in enumerate(worlds)
        ]
        out[name] = {"correct": sum(hits[name])}
    out["c7_witness_reference"] = {
        "correct": sum(_hit(w, shell.predict_abc_witness(w)) for w in worlds)
    }
    runs = [
        shell.perplexity_with_ghost(list(PASSAGES), nerve, w.ghost, w.handles) for w in worlds[:3]
    ]
    changes = [float(r["rel_change"]) for r in runs]
    out["c8_perplexity"] = {
        "base_ppl": sum(float(r["base_ppl"]) for r in runs) / len(runs),
        "ghost_ppl": sum(float(r["ghost_ppl"]) for r in runs) / len(runs),
        "rel_change": sum(changes) / len(changes),
        "abs_rel_change": max(abs(c) for c in changes),  # worst ghost, either direction
        "per_ghost_rel_change": changes,
    }
    return out, hits


def _verdict_table(summary):
    c, bars, n = summary["controls"], summary["bars"], summary["splits"]["test"]
    mark = {True: "pass", False: "FAIL", None: "reference"}
    chance = f"<= {bars['chance_max_correct']}/{n}"
    rows = [
        ("C1 full ghost", f"{c['c1_full_ghost']['correct']}/{n}", f">= {bars['c1_min_correct']}"),
        (
            "C2 twin pair both right",
            f"{c['c2_twin_flip']['both_correct']}/{n} both ({c['c2_twin_flip']['flips']} flips)",
            f">= {bars['c2_min_flips']}",
        ),
        ("C3 all three goals", f"{c['c3_all_goals']['worlds']}/{n}", f">= {bars['c3_min_worlds']}"),
        ("C4 empty ghost", f"{c['c4_empty_ghost']['correct']}/{n}", chance),
        ("C5 shuffled ghost", f"{c['c5_shuffled_ghost']['correct']}/{n}", chance),
        ("C6 constant ghost", f"{c['c6_constant_ghost']['correct']}/{n}", chance),
        ("C7 text witness", f"{c['c7_witness_reference']['correct']}/{n}", "none"),
        ("C8 perplexity change", f"worst {c['c8_perplexity']['abs_rel_change']:.4f}", "<= 0.02"),
    ]
    keys = [*list(summary["checks"])[:6], None, "c8_perplexity"]
    lines = [
        f"# Three Unnamed Tools: {summary['shell']['key']} -> "
        f"{'PASS' if summary['passed'] else 'FAIL'}",
        "",
        "| Control | Result | Bar | Verdict |",
        "|---|---|---|---|",
    ]
    for (label, result, bar), key in zip(rows, keys, strict=True):
        lines.append(f"| {label} | {result} | {bar} | {mark[summary['checks'].get(key)]} |")
    worst = max(summary["holm_adjusted_p"].values())
    lines += [
        f"| C1 vs C4/C5/C6, Holm | worst p = {worst:.2g} | < 0.05 | "
        f"{mark[summary['checks']['holm']]} |",
        f"| Frozen weights unchanged | {summary['frozen_weights_unchanged']} | True | "
        f"{mark[summary['checks']['frozen_weights']]} |",
        "",
        "A pass means: a frozen model's first-token choice followed lived, never-verbalised",
        "consequences through a non-text channel. It does not show lifelong plasticity.",
    ]
    return "\n".join(lines) + "\n"


def run(config, api, *, gw=None):
    """Whole experiment for one shell. Returns the summary that was written."""
    if gw is None:
        gw = load_modules()[1]
    key = config["shell"]
    registry = dict(api.SHELL_REGISTRY[key])
    out_dir = Path(config["out_dir"])
    seed, sizes = int(config["seed"]), {s: int(config[s]) for s in ("train", "dev", "test")}
    hyper = {k: config[k] for k in ("epochs", "lr", "tokens_per_slot", "hidden_dim")}

    worlds = {split: gw.generate_split(split, n, seed) for split, n in sizes.items()}
    gw.audit_splits(worlds["train"], worlds["dev"], worlds["test"])

    nerve_file = getattr(api, "__file__", None) or Path(gw.__file__).with_name("ghost_nerve.py")
    bars = pass_bars(sizes["test"])
    locked = {
        "experiment": "three_unnamed_tools",
        "code_sha256": {
            "ghost_world.py": _sha256_file(gw.__file__),
            "ghost_nerve.py": _sha256_file(nerve_file),
            "three_unnamed_tools_eval.py": _sha256_file(__file__),
        },
        "shell": {"key": key, **registry},
        "splits": sizes,
        "seed": seed,
        "hyperparameters": hyper,
        "bars": bars,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    prereg_path, prereg_hash = _preregister(out_dir, locked)
    ghost_dir = out_dir / f"test_ghosts-seed{seed}-n{sizes['test']}"
    test_worlds, digests, manifest_sha = _test_ghosts(gw, worlds["test"], ghost_dir)
    tag = prereg_hash[:8]  # in every output name: another pre-registration never overwrites
    summary_path = out_dir / f"summary-{key}-{tag}.json"
    if summary_path.exists():
        raise AssertionError(f"{summary_path.name} already exists: a pre-registration runs once")

    shell = api.FrozenShell.from_pretrained(registry["repo_id"], revision=registry["revision"])
    digest_start = shell.weight_digest()
    trained = api.train_nerve(shell, worlds["train"], worlds["dev"], seed=seed, **hyper)
    trained.nerve.save(out_dir / f"nerve-{key}-{tag}.pt")
    controls, hits = _controls(gw, shell, trained.nerve, test_worlds, seed)
    frozen = digest_start == trained.weight_digest_before == trained.weight_digest_after
    frozen = frozen and shell.weight_digest() == digest_start

    raw_p = [paired_randomization_p(hits["c1_full_ghost"], hits[name]) for name in CHANCE_CONTROLS]
    adjusted = dict(zip(CHANCE_CONTROLS, holm(raw_p), strict=True))
    checks = {
        "c1_full_ghost": controls["c1_full_ghost"]["correct"] >= bars["c1_min_correct"],
        # Both lives of a pair must be right: bare flips are reachable by a one-bit reader.
        "c2_twin_flip": controls["c2_twin_flip"]["both_correct"] >= bars["c2_min_flips"],
        "c3_all_goals": controls["c3_all_goals"]["worlds"] >= bars["c3_min_worlds"],
        **{n: controls[n]["correct"] <= bars["chance_max_correct"] for n in CHANCE_CONTROLS},
        "c8_perplexity": controls["c8_perplexity"]["abs_rel_change"] <= bars["c8_max_rel_change"],
        "holm": all(p < bars["holm_alpha"] for p in adjusted.values()),
        "frozen_weights": bool(frozen),
    }
    summary = {
        **locked,
        "preregistration": str(prereg_path),
        "preregistration_hash": prereg_hash,
        "test_ghost_dir": str(ghost_dir),
        "test_ghost_manifest_sha256": manifest_sha,
        "test_ghost_digests": digests,
        "tag": tag,
        "unique_test_inputs": len({(w.mapping, w.goal_text) for w in test_worlds}),
        "nerve_parameters": int(trained.nerve.parameter_count()),
        "dev_accuracy": float(trained.dev_accuracy),
        "train_seconds": float(trained.train_seconds),
        "history": trained.history,
        "controls": controls,
        "raw_p": dict(zip(CHANCE_CONTROLS, raw_p, strict=True)),
        "holm_adjusted_p": adjusted,
        "frozen_weights_unchanged": bool(frozen),
        "checks": checks,
        "passed": all(checks.values()),
    }
    _write_atomic(out_dir / f"verdict-{key}-{tag}.md", _verdict_table(summary).encode())
    _write_atomic(summary_path, _canonical(summary))
    return summary


def main(argv=None):
    args = parse_args(argv)
    api, gw = load_modules()
    summary = run(vars(args), api, gw=gw)
    print((Path(args.out_dir) / f"verdict-{args.shell}-{summary['tag']}.md").read_text())
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
