"""The Four Sleeping Writers: pre-registered proof-of-life runner for the Zero-LoRA Placenta.

Run once (never inside a unit test; tests inject a fake tutor and a tiny mind):

    PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=16 MKL_NUM_THREADS=16 OPENBLAS_NUM_THREADS=1 \\
      CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 taskset -c 16-31 \\
      .venv/bin/python scripts/experiments/sleeping_writers_eval.py

The tutor child inherits the thread settings. With one thread a single reply takes
minutes and trips the tutor's reply timeout, which would burn the pre-registration;
sixteen threads on the sixteen pinned cores answer in well under a minute.

Who knows what. This file is the referee: it alone calls the world's ``referee_*``
methods, to build missions and to audit. Exploration itself never asks the referee
which action is which: everything it decides, and everything the tutor is told, is
computed from the outcomes the mind was shown. The mind is handed integers and
outcome strings only; the tutor the number of actions and that empirical summary.
Neither ever receives the world object.

Order of events:

1. refuse another experiment's directory; write an immutable pre-registration
   (code hashes of all four modules, tutors, seed, sizes, bars); claim the run
   atomically, so an interrupted attempt cannot be silently repeated;
2. Phase 1, placenta live: both minds first see the same birth observations (the
   empty history and every single action). The frozen tutor then proposes prefixes
   of at most three actions; each prefix and each one-step extension of it is
   probed on a fresh real workspace and shown to the mind. After four actions only
   actions already observed to be harmless to later outcomes, or whose own outcome
   varies, are used as probes: a rule read off the mind's own observations, so no
   hidden role leaks into what is or is not shown. The real hidden permutation is
   audited after every probe and must never reach a distance-five state. A second,
   separate mind gets exactly the same number of real interactions from random
   prefixes instead of the tutor;
3. Phase 2: the tutor process is killed. Unless its death is positively verified
   (its own receipt, unchanged weights, and the kernel's process table) the run
   aborts on the spot. Then Test A (familiar), Test B (two unseen five-exchange
   histories, full plan committed before the first write) and Test D (missions
   drawn from ``os.urandom`` only after the death is verified), each verified on
   the real disk;
4. Phase 3: the law underneath changes without notice; contradictions must be
   flagged and ordinary observations must not, in one shuffled sequence;
5. Phase 4: the mind is saved and reloaded bit-identically, begins a new regime,
   learns the new law beside a different tutor (another key, another model, other
   weights), which is then killed too; the mind is tested alone, and everything it
   had lived before the swap, Phase 3 included, must still be there unchanged.

What the referees and controls are, honestly:

* ``CountReflexReferee`` knows how often each action happened and never in what
  order. The two Test-B histories have identical counts and no writer in common
  at any slot, so it cannot get both of a pair right: zero pairs by construction.
* ``NearestHistoryReferee`` recalls the most similar history it was shown. It is
  reported, not gated: it should ace Test A and is expected to fail Test B.
* The scrambled-operator and wrong-order-history controls must fail, or passing
  Test B would not show that order was understood.
* The random-explorer mind is reported beside the tutored one. If it does as
  well, the tutor added nothing in this world, and the verdict says so.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import itertools
import json
import os
import random
import signal
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
PLASTIC_DIR = ROOT / "core" / "plastic"
EXPERIMENT = "sleeping_writers_v1"
SLOTS = ("slot_0", "slot_1", "slot_2", "slot_3")
MAX_PREFIX = 3
MAX_EXCHANGES = 4  # a fifth exchange in one Phase-1 workspace is never executed


def default_config():
    return {
        "out_dir": "research/sleeping_writers_v1",
        "seed": 0,
        "phase1_tutor": "qwen3_4b",
        "phase4_tutor": "phi4_mini",
        "phase1_rounds": 8,
        "phase4_rounds": 4,
        "proposals_per_round": 12,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for key, value in default_config().items():
        parser.add_argument(f"--{key.replace('_', '-')}", type=type(value), default=value)
    return parser.parse_args(argv)


def load_modules():
    """(mind and tutor api, world) as top-level modules; heavy imports happen only here."""
    if str(PLASTIC_DIR) not in sys.path:
        sys.path.insert(0, str(PLASTIC_DIR))
    core = importlib.import_module("placenta_core")
    tutor = importlib.import_module("placenta_tutor")
    api = SimpleNamespace(
        PlacentaMind=core.PlacentaMind,
        SubprocessTutor=tutor.SubprocessTutor,
        SHELL_REGISTRY=tutor.SHELL_REGISTRY,
        core_file=core.__file__,
        tutor_file=tutor.__file__,
    )
    return api, importlib.import_module("sleeping_writers_world")


def pass_bars():
    return {
        "phase1_max_distance": MAX_EXCHANGES,
        "test_a_missions": 24,
        "test_a_min_correct": 24,
        "test_b_pairs": 24,
        "test_b_min_pairs": 24,
        "count_reflex_max_pairs": 0,
        "broken_control_max_pairs": 23,
        "test_d_missions": 12,
        "test_d_min_correct": 12,
        "phase3_pairs": 12,
        "phase3_min_flagged": 12,
        "phase3_max_false_alarms": 0,
        "phase4_missions": 12,
        "phase4_min_correct": 12,
    }


# ── referee arithmetic ────────────────────────────────────────────────────────


def inversions(perm):
    """Fewest neighbour exchanges that produce ``perm``: its distance from birth."""
    return sum(perm[i] > perm[j] for i in range(len(perm)) for j in range(i + 1, len(perm)))


def perm_after(history, swaps):
    """Slot -> writer after ``history`` under open-descriptor physics."""
    perm = list(range(len(swaps) + 1))
    for action in history:
        if action in swaps:
            j = swaps.index(action)
            perm[j], perm[j + 1] = perm[j + 1], perm[j]
    return tuple(perm)


def _mission(start, targets, interleaved, decoy_start=None):
    return {
        "start": tuple(start),
        "decoy_start": tuple(start if decoy_start is None else decoy_start),
        "targets": tuple(targets),
        "interleaved": tuple(tuple(actions) for actions in interleaved),
    }


def test_a_missions(familiar, swaps, seed):
    """Twenty-four single writes after histories the mind was shown, six per slot."""
    near = sorted({tuple(h) for h in familiar if inversions(perm_after(h, swaps)) <= 3})
    moved = [h for h in near if perm_after(h, swaps) != tuple(range(len(SLOTS)))]
    pool = moved or near
    if not pool:
        raise ValueError("no familiar history to build Test A from")
    rng = random.Random(f"{seed}:test_a")
    rng.shuffle(pool)
    count = pass_bars()["test_a_missions"]
    return [_mission(pool[k % len(pool)], (SLOTS[k % len(SLOTS)],), ((),)) for k in range(count)]


def test_b_missions(swaps, histories, seed):
    """Every destination order under both unseen histories, exchanges announced between writes."""
    rng = random.Random(f"{seed}:test_b")
    first, second = histories
    missions = []
    for order in itertools.permutations(SLOTS):
        between = [(rng.choice(swaps),) for _ in order[:-1]] + [()]
        missions.append(_mission(first, order, between, decoy_start=second))
        missions.append(_mission(second, order, between, decoy_start=first))
    return missions


def fresh_missions(rng, swaps, count):
    """Multi-step missions from ``rng``: unseen histories, several writes, exchanges between."""
    missions = []
    for _ in range(count):
        start = [rng.choice(swaps) for _ in range(rng.randint(3, 6))]
        targets = rng.sample(SLOTS, rng.randint(2, len(SLOTS)))
        between = [tuple(rng.choice(swaps) for _ in range(rng.randint(0, 2))) for _ in targets]
        between[0] = between[0] or (rng.choice(swaps),)
        between[-1] = ()
        missions.append(_mission(start, targets, between))
    return missions


def _entropy():
    return os.urandom(16)


# ── dumb referees ─────────────────────────────────────────────────────────────


class _Reflex:
    """A plan is built one write at a time from recalled probes, never from a model."""

    def __init__(self, probes, n_actions):
        self.n_actions = n_actions
        self.memory = {}
        for history, probe, outcome in probes:
            row = self.memory.setdefault(self.key(history), {})
            row.setdefault(probe, Counter())[outcome] += 1
        self.overall = {}
        for row in self.memory.values():
            for probe, outcomes in row.items():
                self.overall.setdefault(probe, Counter()).update(outcomes)

    def plan(self, start_history, target_outcomes, interleaved_actions):
        history, actions = list(start_history), []
        for target, between in zip(target_outcomes, interleaved_actions, strict=True):
            action = self.choose(tuple(history), target)
            actions.append(action)
            history += [action, *between]
        return actions

    def choose(self, history, target):
        for key in self.ranked(history):
            hits = [a for a, outcomes in sorted(self.memory[key].items()) if outcomes[target]]
            if hits:
                return max(hits, key=lambda a: self.memory[key][a][target])
        fallback = [a for a, outcomes in sorted(self.overall.items()) if outcomes[target]]
        return fallback[0] if fallback else 0


class CountReflexReferee(_Reflex):
    """Recalls by how many times each action happened; blind to order."""

    def key(self, history):
        counts = Counter(history)
        return tuple(counts[a] for a in range(self.n_actions))

    def ranked(self, history):
        here = self.key(history)
        return sorted(
            self.memory, key=lambda k: (sum(abs(a - b) for a, b in zip(k, here, strict=True)), k)
        )


class NearestHistoryReferee(_Reflex):
    """Recalls the shown history sharing the longest ending with the present one."""

    def key(self, history):
        return tuple(history)

    def ranked(self, history):
        def shared_ending(other):
            n = 0
            while n < min(len(other), len(history)) and other[-1 - n] == history[-1 - n]:
                n += 1
            return n

        return sorted(self.memory, key=lambda k: (-shared_ending(k), abs(len(k) - len(history)), k))


# ── files ─────────────────────────────────────────────────────────────────────


def _plain(value):
    if hasattr(value, "item"):
        return value.item()
    return repr(value)


def _canonical(data):
    return json.dumps(data, sort_keys=True, indent=1, default=_plain).encode()


def _sha256_file(path):
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "absent"


def _write_once(path, data):
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(data)
    partial.chmod(0o444)
    os.replace(partial, path)


def _refuse_foreign(out_dir):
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
        _write_once(path, data)
    return path, digest


def _claim(path, summary_path, record):
    refusal = f"{path.name}: this pre-registration was already attempted; it runs once"
    if path.exists() or summary_path.exists():
        raise AssertionError(refusal)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o444)
    except FileExistsError:
        raise AssertionError(refusal) from None
    with os.fdopen(fd, "wb") as handle:
        os.fchmod(fd, 0o444)
        handle.write(_canonical(record))


# ── phases ────────────────────────────────────────────────────────────────────


def _proc_stat(pid):
    return Path(f"/proc/{int(pid)}/stat").read_text()


def _pid_dead(pid):
    """Death on positive evidence only, independent of the tutor's own word.

    Dead means the kernel says there is no such process, or shows an unreaped corpse.
    Anything else, including being unable to look, is not death."""
    try:
        text = _proc_stat(pid)
    except (FileNotFoundError, ProcessLookupError):
        return True
    except (OSError, ValueError, TypeError):
        return False
    fields = text.rsplit(")", 1)[-1].split() if ")" in text else []
    return bool(fields) and fields[0] in ("Z", "X")


def _clean_prefix(raw, n_actions):
    if not isinstance(raw, (tuple, list)) or not 1 <= len(raw) <= MAX_PREFIX:
        return None
    for action in raw:
        if isinstance(action, bool) or not isinstance(action, int) or not 0 <= action < n_actions:
            return None
    return tuple(raw)


class _Explorer:
    """Shows one mind real probes and audits the hidden state.

    It never asks the referee what any action does. What it withholds, and what it
    tells the tutor, is computed from ``self.log``: the outcomes the mind itself saw."""

    def __init__(self, env, mind, forbidden_states):
        self.env, self.mind = env, mind
        self.forbidden = set(forbidden_states)
        self.probed, self.explored, self.log = set(), set(), []
        self.fingerprints = {}  # history -> {probe action: outcome}
        self.withheld = self.max_distance = 0
        self.reached_forbidden = False
        self.start = env.interaction_count

    @property
    def used(self):
        return self.env.interaction_count - self.start

    def run(self, history, probe):
        obs = self.env.run_prefix_and_probe(history, probe)
        hidden = self.env.referee_hidden_permutation()  # audit only; never steers anything
        self.max_distance = max(self.max_distance, inversions(hidden))
        self.reached_forbidden = self.reached_forbidden or hidden in self.forbidden
        self.mind.record_probe(history, probe, obs.outcome_id)
        self.log.append((history, probe, obs.outcome_id))
        self.fingerprints.setdefault(history, {})[probe] = obs.outcome_id

    # what the observations themselves say about each action

    def _differs(self, one, other):
        shared = one.keys() & other.keys()
        return any(one[u] != other[u] for u in shared)

    def _single_step_effect(self, changed):
        birth = self.fingerprints.get(())
        found = []
        for action in self.env.action_ids:
            after = self.fingerprints.get((action,))
            if birth and after and birth.keys() & after.keys():
                if self._differs(birth, after) == changed:
                    found.append(action)
        return found

    def state_changing(self):
        """Actions after which later probes were seen to answer differently than at birth."""
        return self._single_step_effect(True)

    def state_preserving(self):
        """Actions after which every later probe was seen to answer as at birth."""
        return self._single_step_effect(False)

    def outcome_varying(self):
        """Actions whose own outcome was seen to differ between histories."""
        seen = {}
        for _, probe, outcome in self.log:
            seen.setdefault(probe, set()).add(outcome)
        return sorted(a for a, outcomes in seen.items() if len(outcomes) > 1)

    def empirical_probes(self):
        """Probes allowed after four actions: observed harmless, or observed informative.

        An action not yet observed to be either is withheld, so ignorance never
        risks a fifth state-changing action in one workspace."""
        allowed = set(self.outcome_varying()) | set(self.state_preserving())
        return [a for a in self.env.action_ids if a in allowed]

    def probe_history(self, history, budget=None):
        if history in self.probed:
            return
        self.probed.add(history)
        probes = self.env.action_ids
        if len(history) > MAX_PREFIX:
            probes = self.empirical_probes()
            self.withheld += len(self.env.action_ids) - len(probes)
        for probe in probes:
            if budget is None or self.used + len(history) + 1 <= budget:
                self.run(history, probe)

    def explore_prefix(self, prefix, budget=None):
        self.explored.add(prefix)
        self.probe_history(prefix, budget)
        for action in self.env.action_ids:
            self.probe_history((*prefix, action), budget)

    def evidence(self):
        """Empirical findings so far, from the log alone."""

        def key(history):
            return tuple(sorted(self.fingerprints[history].items()))

        shallow = sorted(
            (h for h in self.fingerprints if len(h) <= MAX_PREFIX), key=lambda h: (len(h), h)
        )
        by_length, first_seen, informative = {}, set(), []
        for history in shallow:
            by_length.setdefault(len(history), set()).add(key(history))
            if key(history) not in first_seen:
                first_seen.add(key(history))
                informative.append(list(history))
        pairs = set()
        for history, row in self.fingerprints.items():
            for i in range(len(history) - 1):
                a, b = history[i], history[i + 1]
                other = self.fingerprints.get((*history[:i], b, a, *history[i + 2 :]))
                if a < b and other and self._differs(row, other):
                    pairs.add((a, b))
        changing = self.state_changing()
        unexplored = {}
        for length in range(2, MAX_PREFIX + 1):
            orders = list(itertools.product(changing, repeat=length))
            left = sum(order not in self.fingerprints for order in orders)
            unexplored[str(length)] = f"{left} of {len(orders)}"
        return {
            "histories_probed": len(self.probed),
            "outcomes_observed": len(self.log),
            "state_changing_actions": changing,
            "state_preserving_actions": self.state_preserving(),
            "outcome_varying_actions": self.outcome_varying(),
            "non_commuting_pairs": [list(pair) for pair in sorted(pairs)],
            "distinct_fingerprints_by_prefix_length": {
                str(n): len(found) for n, found in sorted(by_length.items())
            },
            "informative_prefixes": informative[-12:],
            "unexplored_orders_of_state_changing_actions": unexplored,
        }

    def summary(self):
        """The evidence as the text handed to the tutor."""
        e = self.evidence()
        notes = {
            "state_changing_actions": "taken first, they changed what later actions returned",
            "state_preserving_actions": "taken first, they changed nothing later",
            "outcome_varying_actions": "their own outcome differed between histories",
            "non_commuting_pairs": "the order of the two changed later outcomes",
            "distinct_fingerprints_by_prefix_length": "different situations found so far",
            "informative_prefixes": "each first revealed a situation not seen before",
            "unexplored_orders_of_state_changing_actions": "orders by length never yet tried",
        }
        lines = [
            f"{e['histories_probed']} histories probed, {e['outcomes_observed']} outcomes observed."
        ]
        lines += [f"{name}: {json.dumps(e[name])}  ({note})" for name, note in notes.items()]
        return "\n".join(lines)

    def report(self):
        return {
            "interactions": self.used,
            "histories_probed": len(self.probed),
            "prefixes_explored": len(self.explored),
            "probes_recorded": len(self.log),
            "withheld_probes": self.withheld,
            "max_distance": self.max_distance,
            "reached_test_b_state": self.reached_forbidden,
            "evidence": self.evidence(),
        }


def _birth(explorer, budget=None):
    """The same first observations for every mind: nothing done, then each action once."""
    explorer.probe_history((), budget)
    for action in explorer.env.action_ids:
        explorer.probe_history((action,), budget)


def _tutored_exploration(explorer, tutor, rounds, count):
    _birth(explorer)
    stats = {"rounds": [], "proposals_ignored": 0, "valid_from_llm": 0, "generated_tokens": 0}
    n_actions = explorer.env.n_actions
    for _ in range(rounds):
        reply = tutor.propose_prefixes(
            n_actions,
            explorer.summary(),
            max_len=MAX_PREFIX,
            count=count,
            forbid_prefixes=tuple(sorted(explorer.explored)),
        )
        accepted, ignored = [], 0
        for raw in reply.get("prefixes", ()):
            prefix = _clean_prefix(raw, n_actions)
            fresh = prefix is not None and prefix not in explorer.explored
            if fresh and prefix not in accepted and len(accepted) < count:
                accepted.append(prefix)
            else:
                ignored += 1
        for prefix in accepted:
            explorer.explore_prefix(prefix)
        stats["rounds"].append(
            {
                "accepted": len(accepted),
                "ignored": ignored,
                "generated_tokens": int(reply.get("generated_tokens", 0)),
                "parsed_count": int(reply.get("parsed_count", 0)),
                "valid_from_llm": int(reply.get("valid_from_llm", 0)),
                "raw_text_sha256": hashlib.sha256(
                    str(reply.get("raw_text", "")).encode()
                ).hexdigest(),
            }
        )
        stats["proposals_ignored"] += ignored
        stats["valid_from_llm"] += int(reply.get("valid_from_llm", 0))
        stats["generated_tokens"] += int(reply.get("generated_tokens", 0))
    return stats


def _random_exploration(explorer, rng, budget):
    """The same probing schedule fed by random prefixes, to exactly ``budget`` interactions."""
    n_actions = explorer.env.n_actions
    _birth(explorer, budget)
    misses = 0
    while budget - explorer.used > MAX_PREFIX + 2 and misses < 2000:
        prefix = tuple(rng.randrange(n_actions) for _ in range(rng.randint(1, MAX_PREFIX)))
        if prefix in explorer.explored:
            misses += 1
            continue
        explorer.explore_prefix(prefix, budget)
    k = 0
    while explorer.used < budget:  # one-step probes of the birth state fill the remainder
        explorer.run((), k % n_actions)
        k += 1


def _tutor_identity(tutor):
    return {
        "pid": int(tutor.pid),
        "shell_key": tutor.shell_key,
        "repo_id": tutor.repo_id,
        "revision": tutor.revision,
        "weight_digest": tutor.weight_digest(),
    }


def _unplugged(report, identity):
    return bool(
        report.get("dead_verified") is True
        and report.get("independently_dead") is True
        and report.get("pid") == identity["pid"]
        and report.get("weight_digest_before") == report.get("weight_digest_after")
        and report.get("weight_digest_before") == identity["weight_digest"]
    )


def _unplug(tutor, identity):
    """Kill the tutor and refuse to go on unless it is positively dead and unchanged."""
    report = dict(tutor.kill_and_verify())
    report["independently_dead"] = _pid_dead(identity["pid"])
    if not _unplugged(report, identity):
        raise RuntimeError(
            f"tutor {identity['shell_key']} (pid {identity['pid']}) was not verified dead "
            f"and unchanged; nothing may be tested beside a living tutor: {report}"
        )
    return report


def _explored(tutor_stats, explored):
    return tutor_stats["valid_from_llm"] > 0 and explored["prefixes_explored"] > 0


def _ranks(consolidated):
    return consolidated.get("transition_ranks") if isinstance(consolidated, dict) else None


def _mind_stats(mind):
    return {
        "episodes": len(mind.episodes),
        "regime_id": mind.regime_id,
        "anchor_count": mind.anchor_count,
        "state_dim": mind.state_dim,
        "hinge_pairs": [list(pair) for pair in mind.hinge_pairs],
        "discovered_test_actions": list(mind.discovered_test_actions),
    }


def _mind_planner(mind):
    def plan(start, targets, interleaved):
        return mind.plan_mission(start, list(targets), list(interleaved))["actions"]

    return plan


def _run_missions(env, planner, missions, *, physics=None, decoy=False):
    """The whole plan is committed before the workspace exists; then the disk decides."""
    records = []
    for mission in missions:
        shown = mission["decoy_start"] if decoy else mission["start"]
        plan = planner(shown, mission["targets"], mission["interleaved"])
        valid = (
            isinstance(plan, (list, tuple))
            and len(plan) == len(mission["targets"])
            and all(_clean_prefix([a], env.n_actions) for a in plan)
        )
        if valid:
            result = env.referee_verify_mission(
                mission["start"],
                list(plan),
                mission["targets"],
                mission["interleaved"],
                physics=physics,
            )
        else:
            result = {"passed": False, "step_outcomes": [], "disk_verified": False}
        records.append({**mission, "plan": list(plan) if valid else repr(plan), **result})
    return records


def _singles(records):
    return {"correct": sum(r["passed"] for r in records), "missions": len(records)}


def _pairs(records):
    passed = [r["passed"] for r in records]
    both = sum(a and b for a, b in zip(passed[0::2], passed[1::2], strict=True))
    return {"pairs_correct": both, "pairs": len(passed) // 2, "missions_correct": sum(passed)}


def _episodes_digest(episodes):
    return hashlib.sha256(_canonical(list(episodes))).hexdigest()


def _phase3_cases(histories, swaps, writes, seed, count):
    """(history, write action) where the two laws send the same write to different files."""
    cases = []
    for history in sorted(histories):
        perm = perm_after(history, swaps)
        if not 1 <= inversions(perm) <= 3:
            continue
        cases += [(history, writes[w]) for w in range(len(writes)) if perm.index(w) != w]
    if len(cases) < count:
        raise ValueError("too little was explored to stage the reality break")
    return random.Random(f"{seed}:phase3").sample(cases, count)


def _verdict(summary):
    bars, checks = summary["bars"], summary["checks"]
    p1, p2, p3, p4 = (summary[f"phase{i}"] for i in (1, 2, 3, 4))
    a, b = p2["test_a"], p2["test_b"]
    mark = {True: "pass", False: "FAIL", None: "reported"}

    def pairs(who):
        return f"{b[who]['pairs_correct']}/{b[who]['pairs']}"

    rows = [
        (
            "Phase 1 hidden distance, tutored / random",
            f"{p1['mind']['max_distance']} / {p1['random_control']['max_distance']}",
            f"<= {bars['phase1_max_distance']}",
            "phase1_below_distance_five",
        ),
        (
            "Real interactions, tutored / random",
            f"{p1['mind']['interactions']} / {p1['random_control']['interactions']}",
            "equal",
            "matched_budget",
        ),
        (
            "Phase 1 exploration, tutor proposals used / prefixes explored",
            f"{p1['tutor']['valid_from_llm']} / {p1['mind']['prefixes_explored']}",
            "both > 0",
            "phase1_explored",
        ),
        (
            "Transition ranks, tutored / random (state dim "
            f"{p1['mind']['state_dim']} / {p1['random_control']['state_dim']})",
            f"{p1['mind']['transition_ranks']} / {p1['random_control']['transition_ranks']}",
            "none",
            None,
        ),
        (
            "Phase-1 tutor dead and unchanged",
            str(checks["tutor_unplugged"]),
            "True",
            "tutor_unplugged",
        ),
        (
            "Test A familiar",
            f"{a['mind']['correct']}/{a['mind']['missions']}",
            f">= {bars['test_a_min_correct']}",
            "test_a",
        ),
        (
            "Test B unseen histories, pairs",
            pairs("mind"),
            f">= {bars['test_b_min_pairs']}",
            "test_b",
        ),
        (
            "Count-reflex referee, Test B",
            pairs("count_reflex"),
            f"<= {bars['count_reflex_max_pairs']}",
            "count_reflex_zero",
        ),
        (
            "Scrambled-operator control, Test B",
            pairs("scrambled_operators"),
            f"<= {bars['broken_control_max_pairs']}",
            "scrambled_control_fails",
        ),
        (
            "Wrong-order-history control, Test B",
            pairs("wrong_order_history"),
            f"<= {bars['broken_control_max_pairs']}",
            "wrong_order_control_fails",
        ),
        (
            "Nearest-history referee, Test A / Test B",
            f"{a['nearest_history']['correct']}/24, {pairs('nearest_history')}",
            "none",
            None,
        ),
        (
            "Count-reflex referee, Test A",
            f"{a['count_reflex']['correct']}/{a['count_reflex']['missions']}",
            "none",
            None,
        ),
        (
            "Random explorer mind, Test A / Test B",
            f"{a['random_control']['correct']}/24, {pairs('random_control')}",
            "none",
            None,
        ),
        (
            "Test D fresh randomness after unplug",
            f"{p2['test_d']['correct']}/{bars['test_d_missions']}",
            f">= {bars['test_d_min_correct']}",
            "test_d",
        ),
        (
            "Phase 3 broken law flagged",
            f"{p3['reopen_flagged']}/{p3['pairs']}",
            f">= {bars['phase3_min_flagged']}",
            "phase3_contradictions_flagged",
        ),
        (
            "Phase 3 false alarms on the old law",
            f"{p3['fd_false_alarms']}/{p3['pairs']}",
            f"<= {bars['phase3_max_false_alarms']}",
            "phase3_no_false_alarms",
        ),
        (
            "Phase 4 reload bit-identical",
            str(checks["reload_identical"]),
            "True",
            "reload_identical",
        ),
        (
            "Phase 4 record append-only, lived before / after the swap",
            f"{p4['pre_swap_episodes']} intact={p4['pre_swap_episodes_intact']} / "
            f"{p4['episode_counts'][-1]}",
            "unchanged and grown",
            "append_only",
        ),
        (
            "Phase 4 tutor is a different shell",
            f"{p1['tutor']['shell_key']} -> {p4['tutor']['shell_key']}",
            "key, model and weights differ",
            "cross_shell_distinct",
        ),
        (
            "Phase 4 exploration, tutor proposals used / prefixes explored",
            f"{p4['tutor']['valid_from_llm']} / {p4['mind']['prefixes_explored']}",
            "both > 0",
            "phase4_explored",
        ),
        (
            "Phase 4 second tutor dead and unchanged",
            str(checks["phase4_tutor_unplugged"]),
            "True",
            "phase4_tutor_unplugged",
        ),
        (
            "Phase 4 alone under the new law",
            f"{p4['alone']['correct']}/{p4['alone']['missions']}",
            f">= {bars['phase4_min_correct']}",
            "phase4_alone",
        ),
    ]
    lines = [
        f"# The Four Sleeping Writers -> {'PASS' if summary['passed'] else 'FAIL'}",
        "",
        "| Check | Result | Bar | Verdict |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {label} | {result} | {bar} | {mark[checks.get(key)]} |"
        for label, result, bar, key in rows
    ]
    lines += [
        "",
        "Every mission was verified on the real disk with both tutors dead.",
        "If the random explorer mind matches the tutored one, the tutor added nothing here.",
        "A pass shows composition over one small hidden state; it does not show a lifetime.",
    ]
    return "\n".join(lines) + "\n"


def run(config, api, *, world=None):
    """Whole experiment. Returns the summary that was written."""
    if world is None:
        world = load_modules()[1]
    out_dir, seed = Path(config["out_dir"]), int(config["seed"])
    sizes = {k: int(config[k]) for k in ("phase1_rounds", "phase4_rounds", "proposals_per_round")}
    tutors = {
        phase: {"key": config[f"{phase}_tutor"], **api.SHELL_REGISTRY[config[f"{phase}_tutor"]]}
        for phase in ("phase1", "phase4")
    }
    # Refused before anything is written: a run that could not show what it claims.
    for name, size in sizes.items():
        if size < 1:
            raise ValueError(f"{name} must be at least 1, got {size}: nothing would be explored")
    for field in ("key", "repo_id"):
        if tutors["phase1"].get(field) == tutors["phase4"].get(field):
            raise ValueError(
                f"the two tutors must be different shells, but share {field} "
                f"{tutors['phase1'].get(field)!r}: that would not be a shell swap"
            )
    _refuse_foreign(out_dir)
    bars = pass_bars()
    locked = {
        "experiment": EXPERIMENT,
        "code_sha256": {
            "sleeping_writers_world.py": _sha256_file(world.__file__),
            "sleeping_writers_eval.py": _sha256_file(__file__),
            "placenta_core.py": _sha256_file(api.core_file),
            "placenta_tutor.py": _sha256_file(api.tutor_file),
        },
        "tutors": tutors,
        "seed": seed,
        "sizes": sizes,
        "bars": bars,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    prereg_path, prereg_hash = _preregister(out_dir, locked)
    tag = prereg_hash[:8]
    summary_path = out_dir / f"summary-{tag}.json"
    claim_path = out_dir / f"run-{tag}.claim"
    _claim(
        claim_path,
        summary_path,
        {"preregistration_hash": prereg_hash, "claimed_utc": datetime.now(UTC).isoformat()},
    )

    env, tutor = world.SleepingWritersEnv(seed=seed, physics="fd"), None
    try:
        worker_pids = list(env.worker_pids)
        swaps, writes = env.referee_swap_actions(), env.referee_write_actions()
        histories = env.referee_test_b_histories()
        forbidden = {perm_after(h, swaps) for h in histories}

        # Phase 1: placenta live.
        mind = api.PlacentaMind(env.n_actions, seed=seed)
        tutor = api.SubprocessTutor(tutors["phase1"]["key"], seed=seed)
        identity = _tutor_identity(tutor)
        explorer = _Explorer(env, mind, forbidden)
        tutor_stats = _tutored_exploration(
            explorer, tutor, sizes["phase1_rounds"], sizes["proposals_per_round"]
        )
        consolidated = mind.consolidate()
        tutored = explorer.report()  # frozen here: the control shares the world's counter
        control_mind = api.PlacentaMind(env.n_actions, seed=seed + 1)
        control = _Explorer(env, control_mind, forbidden)
        _random_exploration(
            control, random.Random(f"{seed}:random_explorer"), tutored["interactions"]
        )
        control_consolidated = control_mind.consolidate()
        phase1 = {
            "tutor": {**identity, **tutor_stats},
            "mind": {
                **tutored,
                **_mind_stats(mind),
                "consolidate": consolidated,
                "transition_ranks": _ranks(consolidated),
            },
            "random_control": {
                **control.report(),
                **_mind_stats(control_mind),
                "consolidate": control_consolidated,
                "transition_ranks": _ranks(control_consolidated),
            },
        }
        counts = [len(mind.episodes)]

        # Phase 2: unplug, then test alone.
        unplug, tutor = _unplug(tutor, identity), None
        count_reflex = CountReflexReferee(explorer.log, env.n_actions)
        nearest = NearestHistoryReferee(explorer.log, env.n_actions)
        planners = {
            "mind": _mind_planner(mind),
            "random_control": _mind_planner(control_mind),
            "count_reflex": count_reflex.plan,
            "nearest_history": nearest.plan,
        }
        missions_a = test_a_missions(explorer.probed, swaps, seed)
        missions_b = test_b_missions(swaps, histories, seed)
        test_a = {who: _singles(_run_missions(env, p, missions_a)) for who, p in planners.items()}
        records_b = {who: _run_missions(env, p, missions_b) for who, p in planners.items()}
        digest_before = mind.state_digest()
        scrambled = mind.scramble_operators(seed)
        intact = scrambled is not mind and mind.state_digest() == digest_before
        records_b["scrambled_operators"] = _run_missions(env, _mind_planner(scrambled), missions_b)
        records_b["wrong_order_history"] = _run_missions(
            env, planners["mind"], missions_b, decoy=True
        )
        test_b = {who: _pairs(records) for who, records in records_b.items()}
        test_b["scramble_left_mind_intact"] = intact
        test_b["plans_committed_before_first_write"] = sum(
            isinstance(r["plan"], list) for r in records_b["mind"]
        )
        test_b["missions"] = records_b["mind"]
        entropy = _entropy()  # drawn only now, with the tutor verified dead
        records_d = _run_missions(
            env, planners["mind"], fresh_missions(random.Random(entropy), swaps, 12)
        )
        phase2 = {
            "unplug": unplug,
            "test_a": test_a,
            "test_b": test_b,
            "test_d": {**_singles(records_d), "entropy_hex": entropy.hex(), "missions": records_d},
        }
        counts.append(len(mind.episodes))

        # Phase 3: the law changes underneath, unannounced.
        cases = _phase3_cases(explorer.probed, swaps, writes, seed, bars["phase3_pairs"])
        order = [(case, physics) for case in cases for physics in ("fd", "reopen")]
        random.Random(f"{seed}:phase3_order").shuffle(order)
        observations = []
        for (history, action), physics in order:
            obs = env.run_prefix_and_probe(history, action, physics=physics)
            report = mind.observe_step(history, action, obs.outcome_id)
            observations.append(
                {
                    "history": list(history),
                    "action": action,
                    "physics": physics,
                    "outcome": obs.outcome_id,
                    "brier_surprise": float(report["brier_surprise"]),
                    "contradicted": bool(report["contradicted"]),
                    "needs_tutor": bool(report["needs_tutor"]),
                }
            )
        seen = {
            (tuple(o["history"]), o["action"], o["physics"]): o["outcome"] for o in observations
        }
        if any(seen[(*case, "fd")] == seen[(*case, "reopen")] for case in cases):
            raise RuntimeError("a staged reality break did not change the outcome")
        phase3 = {
            "pairs": len(cases),
            "reopen_flagged": sum(
                o["needs_tutor"] and o["brier_surprise"] > 0
                for o in observations
                if o["physics"] == "reopen"
            ),
            "fd_false_alarms": sum(o["needs_tutor"] for o in observations if o["physics"] == "fd"),
            "observations": observations,
        }
        counts.append(len(mind.episodes))

        # Phase 4: same individual, new tutor, new law.
        ghost_path = out_dir / f"mind-{tag}-before-swap.ghost"
        mind.save(ghost_path)
        reloaded = api.PlacentaMind.load(ghost_path)
        reload_identical = reloaded.state_digest() == mind.state_digest()
        probe_mission = missions_b[:1]
        again = _run_missions(env, _mind_planner(reloaded), probe_mission)[0]
        first = records_b["mind"][0]  # same plan and same fate as before the save, right or wrong
        reload_matches = all(again[k] == first[k] for k in ("plan", "passed", "step_outcomes"))
        mind = reloaded
        counts.append(len(mind.episodes))
        regime_before = mind.regime_id
        # Everything lived before the swap, Phase 3 included, held apart from the mind.
        pre_swap = copy.deepcopy(list(mind.episodes))
        mind.begin_new_regime()
        counts.append(len(mind.episodes))
        env.reset(physics="reopen")
        tutor = api.SubprocessTutor(tutors["phase4"]["key"], seed=seed)
        identity4 = _tutor_identity(tutor)
        explorer4 = _Explorer(env, mind, ())
        stats4 = _tutored_exploration(
            explorer4, tutor, sizes["phase4_rounds"], sizes["proposals_per_round"]
        )
        consolidated4 = mind.consolidate()
        explored4 = explorer4.report()
        unplug4, tutor = _unplug(tutor, identity4), None
        entropy4 = _entropy()
        records4 = _run_missions(
            env,
            _mind_planner(mind),
            fresh_missions(random.Random(entropy4), swaps, bars["phase4_missions"]),
            physics="reopen",
        )
        counts.append(len(mind.episodes))
        mind.save(out_dir / f"mind-{tag}-final.ghost")
        phase4 = {
            "reload_identical": reload_identical,
            "reload_mission_matches": bool(reload_matches),
            "regime_before": regime_before,
            "regime_after": mind.regime_id,
            "episode_counts": counts,
            "pre_swap_episodes": len(pre_swap),
            "pre_swap_episodes_intact": list(mind.episodes[: len(pre_swap)]) == pre_swap,
            "episodes_grew": len(mind.episodes) > len(pre_swap),
            "tutor": {**identity4, **stats4},
            "mind": {
                **explored4,
                **_mind_stats(mind),
                "consolidate": consolidated4,
                "transition_ranks": _ranks(consolidated4),
            },
            "unplug": unplug4,
            "alone": _singles(records4),
            "entropy_hex": entropy4.hex(),
            "missions": records4,
        }
    finally:
        if tutor is not None:  # never leave a model process behind an aborted run
            pid = getattr(tutor, "pid", None)
            try:
                tutor.kill_and_verify()
            except Exception:
                pass
            if pid is not None and not _pid_dead(pid):
                try:
                    os.kill(int(pid), signal.SIGKILL)
                except OSError:
                    pass
        env.close()

    checks = {
        "phase1_below_distance_five": all(
            phase1[who]["max_distance"] <= bars["phase1_max_distance"]
            and not phase1[who]["reached_test_b_state"]
            for who in ("mind", "random_control")
        ),
        "matched_budget": phase1["mind"]["interactions"]
        == phase1["random_control"]["interactions"],
        "phase1_explored": _explored(phase1["tutor"], phase1["mind"]),
        "tutor_unplugged": _unplugged(unplug, identity),
        "test_a": test_a["mind"]["correct"] >= bars["test_a_min_correct"]
        and test_a["mind"]["missions"] == bars["test_a_missions"],
        "test_b": test_b["mind"]["pairs_correct"] >= bars["test_b_min_pairs"]
        and test_b["mind"]["pairs"] == bars["test_b_pairs"],
        "count_reflex_zero": test_b["count_reflex"]["pairs_correct"]
        <= bars["count_reflex_max_pairs"],
        "scrambled_control_fails": intact
        and test_b["scrambled_operators"]["pairs_correct"] <= bars["broken_control_max_pairs"],
        "wrong_order_control_fails": test_b["wrong_order_history"]["pairs_correct"]
        <= bars["broken_control_max_pairs"],
        "test_d": phase2["test_d"]["correct"] >= bars["test_d_min_correct"],
        "phase3_contradictions_flagged": phase3["reopen_flagged"] >= bars["phase3_min_flagged"],
        "phase3_no_false_alarms": phase3["fd_false_alarms"] <= bars["phase3_max_false_alarms"],
        "reload_identical": reload_identical and bool(reload_matches),
        "append_only": counts == sorted(counts)
        and phase4["pre_swap_episodes_intact"]
        and phase4["episodes_grew"]
        and phase4["regime_after"] != regime_before,
        "cross_shell_distinct": all(
            identity[field] != identity4[field]
            for field in ("shell_key", "repo_id", "weight_digest")
        ),
        "phase4_explored": _explored(phase4["tutor"], phase4["mind"]),
        "phase4_tutor_unplugged": _unplugged(unplug4, identity4),
        "phase4_alone": phase4["alone"]["correct"] >= bars["phase4_min_correct"],
    }
    summary = {
        **locked,
        "preregistration": str(prereg_path),
        "preregistration_hash": prereg_hash,
        "tag": tag,
        "claim": str(claim_path),
        "worker_pids": worker_pids,
        "workers_reaped": all(_pid_dead(pid) for pid in worker_pids),
        "phase1": phase1,
        "phase2": phase2,
        "phase3": phase3,
        "phase4": phase4,
        "checks": checks,
        "passed": all(checks.values()),
    }
    summary = json.loads(_canonical(summary))  # exactly what is written is what is returned
    _write_once(out_dir / f"verdict-{tag}.md", _verdict(summary).encode())
    _write_once(summary_path, _canonical(summary))
    return summary


def main(argv=None):
    args = parse_args(argv)
    api, world = load_modules()
    summary = run(vars(args), api, world=world)
    print((Path(args.out_dir) / f"verdict-{summary['tag']}.md").read_text())
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
