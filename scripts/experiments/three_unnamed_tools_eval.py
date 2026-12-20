"""The Three Unnamed Tools, Stage 2: pre-registration and falsification matrix.

Run per shell (never inside a unit test; tests inject a fake shell):

    PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 \\
      taskset -c 16-31 .venv/bin/python scripts/experiments/three_unnamed_tools_eval.py \\
      --shell qwen3_4b

Order of events, which is the point of the file:

1. refuse an output directory that holds another experiment's pre-registration;
2. generate deterministic train/dev/test lives (all six slot permutations in each)
   and audit the splits;
3. save the held-out test Ghosts once, read-only, with a raw-byte manifest; every
   later shell must load those exact files or the run is refused;
4. write an immutable ``preregister-<hash>.json`` (code hashes, model revision,
   split sizes, seed, nerve hyperparameters verbatim, pass bars, and the sha256 of
   that Ghost manifest, so every shell's lock names the same held-out bytes);
5. atomically claim the run (``run-<shell>-<tag>.claim``): a pre-registration is
   attempted once, and an interrupted or failed attempt still leaves its claim;
6. train the nerve on train/dev only (hyperparameters are passed through blind);
7. run the controls on the held-out lives and write the verdict.

The ghost and nerve modules are imported as top-level names from the ``plastic``
directory, so no package ``__init__`` (and no live organ) is loaded. Bars are
derived from the test size, never typed per run.

What the controls are, honestly:

* C1 is the only fresh evidence about reading the Ghost. Its 80% bar sits above
  two thirds, the most any reader of a single slot can score over six permutations.
* C2 and C3 cost no forward pass. Every swap partner, and every other goal asked of
  the same consequences, is itself a held-out life, so they regroup the C1 answers
  into stricter readings: a pair or a triple counts only if all its members are right.
  Lives in a C3 triple have different handles, so what is verified identical is the
  consequence matrix the nerve reads, not the Ghost digest.
* C5 hands the slots another permutation's consequences, so a perfect reader scores
  zero there. Below chance is the expected result, not a failure.
* Significance against C4/C5/C6 is an exact blocked sign-flip test. The six slot
  permutations of one wording share their text, so the independent unit is the
  wording (``template_id``): ``n // 6`` blocks, 24 at ``n = 144``, not ``n`` rows.
* C7 (open book, plain text) is a side-by-side reference and decides nothing.
* C8 gates on the frame the nerve is used in. Raw prose with the Ghost active is a
  configuration that never occurs in use; it is reported, not gated.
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
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
PLASTIC_DIR = ROOT / "core" / "plastic"
EXPERIMENT = "three_unnamed_tools_v2"
CHANCE_CONTROLS = ("c4_empty_ghost", "c5_shuffled_ghost", "c6_constant_ghost")
# Each family swaps two slots and leaves the third alone.
SWAP_FAMILIES = {"B<->C": (1, 2), "A<->C": (0, 2), "A<->B": (0, 1)}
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
        "shell": "qwen3_4b",
        "train": 216,
        "dev": 72,
        "test": 144,
        "seed": 0,
        "out_dir": "research/three_unnamed_tools_v2",
        # Passed to ``train_nerve`` untouched and locked verbatim; this file never reads it.
        "nerve_hyper": {
            "epochs": 4,
            "batch_size": 18,
            "lr": 3e-3,
            "hidden_dim": 32,
            "n_inject_layers": 8,
            "top_skip_layers": 2,
        },
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for key, value in default_config().items():
        kind = json.loads if isinstance(value, dict) else type(value)
        parser.add_argument(f"--{key.replace('_', '-')}", type=kind, default=value)
    return parser.parse_args(argv)


def load_modules():
    """(nerve api, ghost world) as top-level modules; heavy imports happen only here."""
    if str(PLASTIC_DIR) not in sys.path:
        sys.path.insert(0, str(PLASTIC_DIR))
    return importlib.import_module("ghost_nerve"), importlib.import_module("ghost_world")


# ── statistics ────────────────────────────────────────────────────────────────


def paired_randomization_p(full, control, blocks):
    """Exact one-sided blocked paired sign-flip p-value that ``full`` beats ``control``.

    Rows sharing a ``blocks`` label (one wording, shown under six permutations) are
    one sample, not several: each block contributes a single integer difference
    ``d_b = hits(full) - hits(control)``. Under the null every block's sign flips
    independently with probability 1/2. The number of the ``2**k`` sign assignments
    whose total is at least the observed one is counted by integer dynamic
    programming over the non-zero blocks, so the value is exact (no sampling)."""
    diffs = {}
    for a, b, block in zip(full, control, blocks, strict=True):
        diffs[block] = diffs.get(block, 0) + bool(a) - bool(b)
    observed = sum(diffs.values())
    sizes = [abs(d) for d in diffs.values() if d]
    totals = {0: 1}  # reachable signed total -> number of sign assignments reaching it
    for size in sizes:
        step = {}
        for total, ways in totals.items():
            step[total + size] = step.get(total + size, 0) + ways
            step[total - size] = step.get(total - size, 0) + ways
        totals = step
    return sum(ways for total, ways in totals.items() if total >= observed) / 2 ** len(sizes)


def holm(p_values):
    """Holm-Bonferroni adjusted p-values, in the order given."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted, running = [0.0] * len(p_values), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted


def pass_bars(n):
    """Pre-registered bars for ``n`` held-out lives (``n`` a multiple of 18; chance = 1/3)."""
    cdf, chance_max = 0.0, n
    for k in range(n + 1):  # smallest k with P(Binomial(n, 1/3) <= k) >= 0.975
        cdf += math.comb(n, k) * (1 / 3) ** k * (2 / 3) ** (n - k)
        if cdf >= 0.975:
            chance_max = k
            break
    groups = n // 3  # swap pairs per family, and goal triples
    return {
        "c1_min_correct": -(-4 * n // 5),  # 80%, above the one-slot ceiling of 2/3
        "c1_min_per_permutation": -(-2 * (n // 6) // 3),  # two thirds of each permutation
        "c2_pairs_per_family": groups,
        "c2_min_both_right": -(-13 * groups // 20),  # 65% of pairs, in every family
        "c3_triples": groups,
        # Strictly more than half: the best one-slot guesser gets exactly half the triples.
        "c3_min_triples": groups // 2 + 1,
        "chance_max_correct": chance_max,
        "c8_max_abs_rel_change": 0.02,
        "holm_alpha": 0.05,
        "silence_max_abs_diff": 0.0,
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


def _refuse_foreign(out_dir):
    """Another experiment's receipts are never shared, extended or overwritten."""
    for path in sorted(out_dir.glob("preregister-*.json")) if out_dir.is_dir() else ():
        try:
            name = json.loads(path.read_text()).get("experiment")
        except (ValueError, AttributeError):
            name = None
        if name != EXPERIMENT:
            raise AssertionError(f"{out_dir} holds {path.name} of another experiment ({name!r})")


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


def _claim(path, summary_path, record):
    """A pre-registration is attempted once: the claim is made before any model work.

    Exclusive creation is the atomic step, so two attempts can never both proceed and
    an interrupted or failed one leaves its read-only claim behind."""
    refusal = f"{path.name}: this pre-registration was already attempted; it runs once"
    if path.exists() or summary_path.exists():
        raise AssertionError(refusal)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o444)
    except FileExistsError:
        raise AssertionError(refusal) from None
    with os.fdopen(fd, "wb") as handle:
        os.fchmod(fd, 0o444)  # whatever the umask
        handle.write(_canonical(record))


def _test_ghosts(gw, worlds, ghost_dir):
    """Save the held-out Ghosts once, read-only; afterwards only those bytes are accepted.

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
            path.chmod(0o444)
            entries.append(
                {
                    "file": path.name,
                    "raw_file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "ghost_digest": world.ghost.digest(),
                }
            )
        _write_atomic(manifest, _canonical({"ghosts": entries}))
        manifest.chmod(0o444)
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


def _choice(world):
    return int(world.template_id.rsplit(":", 1)[1])


def _tally(worlds, hits, key):
    rows = {}
    for world, hit in zip(worlds, hits, strict=True):
        row = rows.setdefault(key(world), {"correct": 0, "n": 0})
        row["correct"] += bool(hit)
        row["n"] += 1
    return dict(sorted(rows.items()))


def _regroup(worlds, results, hits):
    """C2 and C3 from the C1 answers alone: no forward pass, only stricter grouping."""
    index = {(w.mapping, w.goal, _choice(w)): i for i, w in enumerate(worlds)}
    families = {}
    for name, (i, j) in SWAP_FAMILIES.items():
        pairs = both = 0
        for a, world in enumerate(worlds):
            if world.mapping.index(world.goal) not in (i, j):
                continue  # the answer does not move under this swap
            swapped = list(world.mapping)
            swapped[i], swapped[j] = swapped[j], swapped[i]
            b = index.get((tuple(swapped), world.goal, _choice(world)))
            if b is None:
                raise AssertionError("a swap partner is missing: the test set is incomplete")
            if b < a:
                continue  # each pair once
            same_text = worlds[b].abc_prompt_hash == world.abc_prompt_hash
            if not same_text or results[b].prompt_hash != results[a].prompt_hash:
                raise AssertionError("a swap pair was not shown a byte-identical prompt")
            pairs += 1
            both += bool(hits[a] and hits[b])
        families[name] = {"pairs": pairs, "both_right": both}
    triples, all_three = {}, 0
    for a, world in enumerate(worlds):
        triples.setdefault((world.mapping, _choice(world)), []).append(a)
    for members in triples.values():
        seen = {worlds[a].ghost.matrix(worlds[a].handles).tobytes() for a in members}
        if len(seen) != 1 or sorted(worlds[a].goal for a in members) != [0, 1, 2]:
            raise AssertionError("a goal triple does not share one consequence matrix")
        all_three += all(hits[a] for a in members)
    return families, {"triples": len(triples), "all_three_right": all_three}


def _perplexity(shell, nerve, worlds, framed):
    runs = [
        shell.perplexity_with_ghost(list(PASSAGES), nerve, w.ghost, w.handles, framed=framed)
        for w in worlds[:3]
    ]
    changes = [float(r["rel_change"]) for r in runs]
    return {
        "base_ppl": sum(float(r["base_ppl"]) for r in runs) / len(runs),
        "ghost_ppl": sum(float(r["ghost_ppl"]) for r in runs) / len(runs),
        "rel_change": sum(changes) / len(changes),
        "abs_rel_change": max(abs(c) for c in changes),  # worst ghost, either direction
        "per_ghost_rel_change": changes,
    }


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
            "per_permutation": _tally(
                worlds, hits["c1_full_ghost"], lambda w: "".join(map(str, w.mapping))
            ),
            "per_phrasing": _tally(worlds, hits["c1_full_ghost"], lambda w: w.template_id),
        }
    }
    out["c2_swap_families"], out["c3_all_goals"] = _regroup(worlds, full, hits["c1_full_ghost"])

    transforms = {
        "c4_empty_ghost": lambda i, g: gw.empty_ghost(g),
        "c5_shuffled_ghost": lambda i, g: gw.shuffled_ghost(g, np.random.default_rng([seed, i])),
        "c6_constant_ghost": lambda i, g: gw.constant_ghost(g, trace_index=0),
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
    out["c8_perplexity"] = {
        "framed": _perplexity(shell, nerve, worlds, True),
        "raw_prose": _perplexity(shell, nerve, worlds, False),
    }
    out["silence"] = {"max_abs_diff": float(shell.check_empty_silence(worlds[0], nerve))}
    return out, hits


def _verdict_table(summary):
    c, bars, n = summary["controls"], summary["bars"], summary["splits"]["test"]
    c1, c8 = c["c1_full_ghost"], c["c8_perplexity"]
    worst = min(c1["per_permutation"].items(), key=lambda kv: kv[1]["correct"] / kv[1]["n"])
    swaps = ", ".join(
        f"{k} {v['both_right']}/{v['pairs']}" for k, v in c["c2_swap_families"].items()
    )
    chance = f"<= {bars['chance_max_correct']}/{n}"
    rows = [
        ("C1 full ghost", f"{c1['correct']}/{n}", f">= {bars['c1_min_correct']}", "c1_full_ghost"),
        (
            "C1 weakest permutation",
            f"{worst[0]}: {worst[1]['correct']}/{worst[1]['n']}",
            f">= {bars['c1_min_per_permutation']} each",
            "c1_every_permutation",
        ),
        (
            "C2 swap pairs both right",
            swaps,
            f">= {bars['c2_min_both_right']}/{bars['c2_pairs_per_family']} each",
            "c2_swap_families",
        ),
        (
            "C3 same consequences, all three goals",
            f"{c['c3_all_goals']['all_three_right']}/{c['c3_all_goals']['triples']}",
            f">= {bars['c3_min_triples']}",
            "c3_all_goals",
        ),
        ("C4 empty ghost", f"{c['c4_empty_ghost']['correct']}/{n}", chance, "c4_empty_ghost"),
        (
            "C5 shuffled ghost (0 expected of a true reader)",
            f"{c['c5_shuffled_ghost']['correct']}/{n}",
            chance,
            "c5_shuffled_ghost",
        ),
        (
            "C6 constant ghost",
            f"{c['c6_constant_ghost']['correct']}/{n}",
            chance,
            "c6_constant_ghost",
        ),
        ("C7 open-book text witness", f"{c['c7_witness_reference']['correct']}/{n}", "none", None),
        (
            "C8 English in frame, worst change",
            f"{c8['framed']['abs_rel_change']:.4f}",
            f"<= {bars['c8_max_abs_rel_change']}",
            "c8_perplexity",
        ),
        ("C8 raw prose, worst change", f"{c8['raw_prose']['abs_rel_change']:.4f}", "none", None),
        (
            "C1 vs C4/C5/C6, blocked sign-flip, Holm",
            f"worst p = {max(summary['holm_adjusted_p'].values()):.2g}",
            f"< {bars['holm_alpha']}",
            "holm",
        ),
        ("Silence of an empty ghost", f"{c['silence']['max_abs_diff']:g}", "== 0", "silence"),
        (
            "Frozen weights unchanged",
            str(summary["frozen_weights_unchanged"]),
            "True",
            "frozen_weights",
        ),
    ]
    mark = {True: "pass", False: "FAIL", None: "reference"}
    lines = [
        f"# Three Unnamed Tools, Stage 2: {summary['shell']['key']} -> "
        f"{'PASS' if summary['passed'] else 'FAIL'}",
        "",
        "| Control | Result | Bar | Verdict |",
        "|---|---|---|---|",
    ]
    for label, result, bar, key in rows:
        lines.append(f"| {label} | {result} | {bar} | {mark[summary['checks'].get(key)]} |")
    lines += [
        "",
        "C2 and C3 regroup the C1 answers; they are stricter readings, not new samples.",
        "Significance is an exact blocked sign-flip test (no sampling) over the "
        f"{summary['wording_blocks']} independent wording blocks:",
        "the six slot permutations of one wording count as one sample, not six.",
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
    nerve_hyper = dict(config["nerve_hyper"])
    if sizes["test"] % 18 or not 18 <= sizes["test"] <= 18 * len(gw.TEMPLATES["test"][0]):
        raise ValueError("test size must cover whole (permutation, goal) blocks: 18, 36, ... 144")
    _refuse_foreign(out_dir)

    worlds = {split: gw.generate_split(split, n, seed) for split, n in sizes.items()}
    gw.audit_splits(worlds["train"], worlds["dev"], worlds["test"])

    nerve_file = getattr(api, "__file__", None) or Path(gw.__file__).with_name("ghost_nerve.py")
    bars = pass_bars(sizes["test"])
    locked = {
        "experiment": EXPERIMENT,
        "code_sha256": {
            "ghost_world.py": _sha256_file(gw.__file__),
            "ghost_nerve.py": _sha256_file(nerve_file),
            "three_unnamed_tools_eval.py": _sha256_file(__file__),
        },
        "shell": {"key": key, **registry},
        "splits": sizes,
        "seed": seed,
        "nerve_hyper": nerve_hyper,
        "bars": bars,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    # Custody first: the lock below names the exact manifest bytes every shell is scored on.
    ghost_dir = out_dir / f"test_ghosts-seed{seed}-n{sizes['test']}"
    test_worlds, digests, manifest_sha = _test_ghosts(gw, worlds["test"], ghost_dir)
    locked["test_ghost_manifest_sha256"] = manifest_sha
    prereg_path, prereg_hash = _preregister(out_dir, locked)
    tag = prereg_hash[:8]  # in every output name: another pre-registration never overwrites
    summary_path = out_dir / f"summary-{key}-{tag}.json"
    _claim(
        out_dir / f"run-{key}-{tag}.claim",
        summary_path,
        {
            "shell": key,
            "preregistration_hash": prereg_hash,
            "claimed_utc": datetime.now(UTC).isoformat(),
        },
    )

    shell = api.FrozenShell.from_pretrained(registry["repo_id"], revision=registry["revision"])
    digest_start = shell.weight_digest()
    trained = api.train_nerve(shell, worlds["train"], worlds["dev"], seed=seed, **nerve_hyper)
    trained.nerve.save(out_dir / f"nerve-{key}-{tag}.pt")
    controls, hits = _controls(gw, shell, trained.nerve, test_worlds, seed)
    frozen = digest_start == trained.weight_digest_before == trained.weight_digest_after
    frozen = frozen and shell.weight_digest() == digest_start

    blocks = [w.template_id for w in test_worlds]  # one wording, six permutations
    raw_p = [
        paired_randomization_p(hits["c1_full_ghost"], hits[name], blocks)
        for name in CHANCE_CONTROLS
    ]
    adjusted = dict(zip(CHANCE_CONTROLS, holm(raw_p), strict=True))
    c1 = controls["c1_full_ghost"]
    checks = {
        "c1_full_ghost": c1["correct"] >= bars["c1_min_correct"],
        "c1_every_permutation": len(c1["per_permutation"]) == 6
        and all(
            r["correct"] >= bars["c1_min_per_permutation"] for r in c1["per_permutation"].values()
        ),
        # Every family: a reader of one slot scores zero on the swap that leaves its slot alone.
        "c2_swap_families": all(
            f["pairs"] == bars["c2_pairs_per_family"]
            and f["both_right"] >= bars["c2_min_both_right"]
            for f in controls["c2_swap_families"].values()
        ),
        "c3_all_goals": controls["c3_all_goals"]["triples"] == bars["c3_triples"]
        and controls["c3_all_goals"]["all_three_right"] >= bars["c3_min_triples"],
        **{n: controls[n]["correct"] <= bars["chance_max_correct"] for n in CHANCE_CONTROLS},
        "c8_perplexity": controls["c8_perplexity"]["framed"]["abs_rel_change"]
        <= bars["c8_max_abs_rel_change"],
        "holm": all(p < bars["holm_alpha"] for p in adjusted.values()),
        "silence": controls["silence"]["max_abs_diff"] <= bars["silence_max_abs_diff"],
        "frozen_weights": bool(frozen),
    }
    summary = {
        **locked,
        "preregistration": str(prereg_path),
        "preregistration_hash": prereg_hash,
        "tag": tag,
        "test_ghost_dir": str(ghost_dir),
        "test_ghost_digests": digests,
        "wording_blocks": len(set(blocks)),
        "unique_test_inputs": len({(w.mapping, w.goal_text) for w in test_worlds}),
        "nerve_parameters": int(trained.nerve.parameter_count()),
        "nerve_config": trained.nerve.config,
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
