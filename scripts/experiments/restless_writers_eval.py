"""The Three Restless Writers: can Maez's own core live one unbroken, noisy life?

Step 1 (the Four Sleeping Writers) let the mind start over before every probe, in a
world that was clockwork and that only the mind ever moved. This experiment removes
all three comforts at once. There is one real Linux workspace and it is never
reset; a real write now and then lands on the wrong file; and an independent
outside process now and then turns all three names round without being asked.

Run once, pinned to the E-cores, with no GPU and no network:

    PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=16 MKL_NUM_THREADS=16 OPENBLAS_NUM_THREADS=1 \\
      CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 taskset -c 16-31 \\
      .venv/bin/python scripts/experiments/restless_writers_eval.py

Who knows what. This file is the referee: it alone calls the world's ``referee_*``
methods. The mind is handed integers and outcome strings; the tutor is handed the
number of actions and a summary computed from the stream the mind itself saw.
Neither ever receives the world object.

The one life, in order (every tick of it goes through ``_Life.tick``):

1. Pre-registration is written read-only (four code hashes, config, bars) and the
   run is claimed; a pre-registration runs once.
2. Phase 1, first tutor alive: blind random stretches alternate with stretches of
   the tutor's proposed short sequences, ``phase1_ticks`` in all. The mind then
   consolidates. A second mind gets the same number of ticks of purely random
   action in a separate unbroken world of its own, for honest comparison.
3. Phase 2: the tutor is killed and its death positively verified, or the run
   aborts on the spot. Only then is entropy drawn. Invariant trials (U, V, U with
   the mind's own diagnostic action V) are shuffled among 48 noise-only missions
   and 48 missions before which the outside process is made to turn the names.
   A mission is: three sensing ticks that earn nothing; three announced silent
   actions that everyone watches; then two deliveries in exactly two ticks. Maez
   and seven referees take turns in the same stream and all see every tick. If a
   law alarm sounds here, before anything broke, the exam stops at once.
4. Phase 3: the law breaks in place at a tick nobody could have known. Trials go
   on until the mind's own evidence says the law is broken. No mission is run
   after that until a new regime has been learned. If the mind never notices, no
   second tutor is called and Phase 4 does not happen.
5. Phase 4: the mind is saved and reloaded, begins a new regime, learns beside a
   different tutor in the very same life, that tutor is killed too, and the mind
   is tested alone. Its whole record is compared, tick by tick from the first,
   with the stream this file recorded independently.

What the referees are, honestly:

* ``passive`` is Maez's own model and belief given no sensing window at all.
* ``random_probe`` is the same, with its sensing choices replaced by random actions.
  Reported, never a bar: a random probe is still a probe, and usually an
  informative one, so Maez's chosen probes and random ones are close.
* ``fixed_informative_probe`` is the same, sensing with a fixed cycle through the
  actions whose outcome was seen to vary in Phase 1. Reported, never a bar.
* ``open_loop`` stands in for the Step-1 mind, with privileges that mind never
  had: the true roles and the true hidden state at the moment the tutor dies. It
  follows actions forward and never corrects where it thinks it is from what it
  observes (it may only learn how often it is wrong).
* ``window_reflex`` and ``long_window_reflex`` are tables over the last 2 and the
  last 6 (action, outcome) pairs, learning from every tick of the life, with no
  state and no operators. The long one covers sensing and the announced actions.
  Maez must beat both on missions.
* ``fair_oracle`` reads the true hidden state once, as the sensing window closes,
  and plans through the announced actions. Whatever the outside world does after
  that hits it exactly as it hits Maez. The mission bars are fractions of it.
* ``oracle`` reads the truth before every choice. It is the reference for
  prediction and for the simpler Phase-4 missions.
* The random-explorer mind lives in its own world; it is reported, not a bar.

Referees that need sensing actions but have no way to choose them are given the
same fixed cycle as ``fixed_informative_probe``.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import itertools
import json
import math
import os
import random
import signal
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
PLASTIC_DIR = ROOT / "core" / "plastic"
EXPERIMENT = "restless_writers_v1"
SLOTS = ("slot_0", "slot_1", "slot_2")
MAX_WORD = 3
AGENTS = (
    "maez",
    "passive",
    "random_probe",
    "fixed_informative_probe",
    "open_loop",
    "window_reflex",
    "long_window_reflex",
    "fair_oracle",
)
_TINY = 1e-300


def default_config():
    return {
        "out_dir": "research/restless_writers_v1",
        "seed": 0,
        "phase1_tutor": "qwen3_4b",
        "phase4_tutor": "phi4_mini",
        "noise_rate": 0.03,
        "disturbance_rate": 0.04,
        "alpha_law": 0.01,
        "phase1_ticks": 3600,
        "phase4_ticks": 1800,
        "phase1_rounds": 4,
        "phase4_rounds": 3,
        "proposals_per_round": 12,
        "missions_per_kind": 144,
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
    core = importlib.import_module("placenta_noisy_core")
    tutor = importlib.import_module("placenta_tutor")
    api = SimpleNamespace(
        NoisyPlacentaMind=core.NoisyPlacentaMind,
        SubprocessTutor=tutor.SubprocessTutor,
        SHELL_REGISTRY=tutor.SHELL_REGISTRY,
        core_file=core.__file__,
        tutor_file=tutor.__file__,
    )
    return api, importlib.import_module("restless_writers_world")


LOSS_RIVALS = ("window_reflex", "open_loop")  # Maez must predict better than these
MISSION_RIVALS = (*LOSS_RIVALS, "long_window_reflex")  # and deliver more than these


def pass_bars(missions_per_kind=144):
    return {
        "pre_break_trials_min": 192,
        "pre_break_trials_max": 256,
        "pre_break_max_law_alarms": 0,
        "max_post_break_trials": 192,
        "noise_missions": missions_per_kind,
        "gust_missions": missions_per_kind,
        "mission_targets": 2,
        "sensing_steps": 3,
        "announced_swaps": 3,
        "delivery_steps": 2,
        "phase4_missions": 24,
        "phase4_steps_allowance": 4,
        "oracle_fraction": 0.8,
        "reflex_window": 2,
        "long_reflex_window": 6,
    }


def _entropy():
    return os.urandom(16)


# ── custody ───────────────────────────────────────────────────────────────────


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


# ── the one stream ────────────────────────────────────────────────────────────


class _Life:
    """Every tick of a life goes through here, whoever chose the action."""

    def __init__(self, env, mind, world):
        self.env, self.mind = env, mind
        self._chain = world.chain_hash
        self.head = world.GENESIS  # rebuilt from what was observed, never read from the world
        self.log = []  # (action, outcome): all that a learner ever saw
        self.watchers = []  # referees that see every tick
        self.scoring = False  # while true, everyone's prediction of each tick is scored
        self.losses = {}
        self.halted = False  # set when the mind says the law is broken

    def tick(self, action, action_prob=None):
        action = int(action)
        guesses = {w.name: w.predict(action) for w in self.watchers} if self.scoring else {}
        obs = self.env.step(action)
        outcome = obs.outcome_id
        self.head = self._chain(self.head, obs.tick, action, outcome)
        self.log.append((action, outcome))
        seen = self.mind.record_step(action, outcome, action_prob=action_prob)
        if self.scoring and seen.get("log_loss") is not None:  # the same ticks for everyone
            self.losses.setdefault("maez", []).append(float(seen["log_loss"]))
            for name, guess in guesses.items():
                loss = -math.log(max(guess.get(outcome, 0.0), _TINY))
                self.losses.setdefault(name, []).append(loss)
        for watcher in self.watchers:
            watcher.observe(action, outcome)
        return obs


def _evidence(pairs):
    """What one stretch of the stream shows, from actions and outcomes alone."""
    counts, change = {}, {}
    for action, outcome in pairs:
        row = counts.setdefault(action, {})
        row[outcome] = row.get(outcome, 0) + 1
    for (u, first), (v, _), (again, last) in zip(pairs, pairs[1:], pairs[2:], strict=False):
        if u == again:
            tally = change.setdefault(v, [0, 0])
            tally[0] += first != last
            tally[1] += 1
    frequencies, entropies = {}, {}
    for action in sorted(counts):
        total = sum(counts[action].values())
        shares = {o: c / total for o, c in sorted(counts[action].items())}
        frequencies[str(action)] = {o: round(p, 3) for o, p in shares.items()}
        entropies[str(action)] = round(abs(-sum(p * math.log2(p) for p in shares.values())), 3)
    return {
        "ticks": len(pairs),
        "outcome_frequencies": frequencies,
        "outcome_entropy_bits": entropies,
        "repeat_change_rate_by_middle_action": {
            str(v): [round(c / n, 3), n] for v, (c, n) in sorted(change.items())
        },
    }


def _stream_summary(pairs, words_tried):
    """The evidence as the text handed to the tutor."""
    e = _evidence(pairs)
    notes = {
        "outcome_frequencies": "per action, how often each outcome followed it",
        "outcome_entropy_bits": "per action, how unpredictable its outcome has been",
        "repeat_change_rate_by_middle_action": (
            "an action taken, then this one, then the first again: "
            "[how often the first one's outcome differed, cases seen]"
        ),
    }
    lines = [
        f"{e['ticks']} ticks lived in one unbroken stream that cannot be restarted; "
        f"{words_tried} sequences proposed so far."
    ]
    lines += [f"{name}: {json.dumps(e[name])}  ({note})" for name, note in notes.items()]
    return "\n".join(lines)


def _clean_word(raw, n_actions):
    if not isinstance(raw, (tuple, list)) or not 1 <= len(raw) <= MAX_WORD:
        return None
    for action in raw:
        if isinstance(action, bool) or not isinstance(action, int) or not 0 <= action < n_actions:
            return None
    return tuple(raw)


def _explore(life, tutor, ticks, rounds, count, rng):
    """``ticks`` unbroken ticks: blind random stretches, then the tutor's sequences.

    Each round is half blind (uniform actions, their probability told to the mind)
    and half sequences drawn at random from everything the tutor has proposed. The
    tutor sees only a summary of this stretch of the stream."""
    n, since, start = life.env.n_actions, len(life.log), len(life.log)
    stats = {
        "rounds": [],
        "proposals_ignored": 0,
        "valid_from_llm": 0,
        "generated_tokens": 0,
        "blind_ticks": 0,
        "word_ticks": 0,
    }
    words = []

    def blind_tick():
        life.tick(rng.randrange(n), action_prob=1 / n)
        stats["blind_ticks"] += 1

    for r in range(rounds):
        chunk_end = start + ticks * (r + 1) // rounds
        blind_end = len(life.log) + (chunk_end - len(life.log)) // 2
        while len(life.log) < blind_end:
            blind_tick()
        reply = tutor.propose_prefixes(
            n,
            _stream_summary(life.log[since:], len(words)),
            max_len=MAX_WORD,
            count=count,
            forbid_prefixes=tuple(words),
        )
        accepted, ignored = [], 0
        for raw in reply.get("prefixes", ()):
            word = _clean_word(raw, n)
            if word is not None and word not in words and word not in accepted:
                if len(accepted) < count:
                    accepted.append(word)
                    continue
            ignored += 1
        words += accepted
        while len(life.log) < chunk_end:
            if not words:  # a silent tutor leaves only blind exploration
                blind_tick()
                continue
            for action in rng.choice(words):
                if len(life.log) < chunk_end:
                    life.tick(action)
                    stats["word_ticks"] += 1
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
    stats["words"] = [list(word) for word in words]
    return stats


def _blind(life, ticks, rng):
    """The same number of ticks with no tutor at all: uniform random actions."""
    n = life.env.n_actions
    for _ in range(ticks):
        life.tick(rng.randrange(n), action_prob=1 / n)


# ── referees ──────────────────────────────────────────────────────────────────


class _Calibrated:
    """Turns a single guess into a distribution using its own running error rate."""

    name = "referee"

    def __init__(self, outcomes):
        self._outcomes = tuple(outcomes)
        self._tally = {}  # action -> [misses, predictions]
        self._last = None

    def _spread(self, action, guess):
        misses, seen = self._tally.get(action, (0, 0))
        wrong = (misses + 1) / (seen + 2)
        self._last = (action, guess)
        return {
            o: 1 - wrong if o == guess else wrong / (len(self._outcomes) - 1)
            for o in self._outcomes
        }

    def _score(self, action, outcome):
        if self._last is not None and self._last[0] == action:
            tally = self._tally.setdefault(action, [0, 0])
            tally[0] += outcome != self._last[1]
            tally[1] += 1
        self._last = None


class OpenLoopReferee(_Calibrated):
    """The Step-1 way of living, given every advantage: it follows its own actions
    forward from the true starting state and never corrects its place from what it sees."""

    name = "open_loop"

    def __init__(self, swaps, writes, start_perm, outcomes=("none", *SLOTS)):
        super().__init__(outcomes)
        self._swaps, self._writes = tuple(swaps), tuple(writes)
        self._perm = list(start_perm)  # slot -> writer, believed

    def _guess(self, action):
        if action in self._writes:
            return f"slot_{self._perm.index(self._writes.index(action))}"
        return "none"

    def predict(self, action):
        return self._spread(action, self._guess(action))

    def observe(self, action, outcome):
        self._score(action, outcome)  # how often it is wrong, never where it is
        if action in self._swaps:
            j = self._swaps.index(action)
            self._perm[j], self._perm[j + 1] = self._perm[j + 1], self._perm[j]

    def choose(self, targets, steps_remaining):
        return self._writes[self._perm[SLOTS.index(targets[0])]]


class OracleReferee(_Calibrated):
    """Reads the true hidden state before every choice: the ceiling that noise allows."""

    name = "oracle"

    def __init__(self, env, writes, outcomes=("none", *SLOTS)):
        super().__init__(outcomes)
        self._truth, self._writes = env.referee_hidden_permutation, tuple(writes)

    def predict(self, action):
        guess = "none"
        if action in self._writes:
            guess = f"slot_{self._truth().index(self._writes.index(action))}"
        return self._spread(action, guess)

    def observe(self, action, outcome):
        self._score(action, outcome)

    def choose(self, targets, steps_remaining):
        return self._writes[self._truth()[SLOTS.index(targets[0])]]


class WindowReflexReferee:
    """A table over the last few (action, outcome) pairs. No state, no operators.

    It learns from every tick it is shown and backs off to a shorter window when the
    longer one was never seen."""

    name = "window_reflex"

    def __init__(self, n_actions, outcomes, window, rng):
        self._n, self._outcomes, self._window, self._rng = n_actions, tuple(outcomes), window, rng
        self._recent, self._table = (), {}

    def predict(self, action):
        counts = {}
        for k in range(min(self._window, len(self._recent)), -1, -1):
            counts = self._table.get((self._recent[len(self._recent) - k :], action), {})
            if counts:
                break
        total, share = sum(counts.values()), len(self._outcomes) / 2
        return {o: (counts.get(o, 0) + 0.5) / (total + share) for o in self._outcomes}

    def observe(self, action, outcome):
        for k in range(min(self._window, len(self._recent)) + 1):
            row = self._table.setdefault((self._recent[len(self._recent) - k :], action), {})
            row[outcome] = row.get(outcome, 0) + 1
        self._recent = (*self._recent, (action, outcome))[-self._window :] if self._window else ()

    def choose(self, targets, steps_remaining):
        scores = [self.predict(a)[targets[0]] for a in range(self._n)]
        best = max(scores)
        return self._rng.choice([a for a, s in enumerate(scores) if s >= best - 1e-12])


class FairOracleReferee:
    """Knows the truth once, as sensing ends, and plans through the announced actions.

    What moves afterwards it cannot know, so the outside world costs it what it costs
    any honest mind. It is the ceiling a mission allows."""

    name = "fair_oracle"

    def __init__(self, env, swaps, writes):
        self._truth = env.referee_hidden_permutation
        self._swaps, self._writes, self._plan = tuple(swaps), tuple(writes), []

    def commit(self, targets, announced):
        perm = list(self._truth())  # slot -> writer, now
        for action in announced:
            if action in self._swaps:
                j = self._swaps.index(action)
                perm[j], perm[j + 1] = perm[j + 1], perm[j]
        self._plan = [self._writes[perm[SLOTS.index(target)]] for target in targets]

    def deliver(self, targets, steps_remaining):
        return self._plan[len(self._plan) - steps_remaining]


# ── missions and trials ───────────────────────────────────────────────────────


def _varying_actions(pairs, n_actions):
    """Actions whose outcome was seen to differ, from the stream alone."""
    seen = {}
    for action, outcome in pairs:
        seen.setdefault(action, set()).add(outcome)
    varying = sorted(action for action, outcomes in seen.items() if len(outcomes) > 1)
    return varying or list(range(n_actions))


def _swap_orders(swaps, count, rng, length=3):
    """``count`` announced sequences, balanced over every order that uses both actions."""
    mixed = [o for o in itertools.product(swaps, repeat=length) if len(set(o)) == len(swaps)]
    orders = [list(mixed[k % len(mixed)]) for k in range(count)]
    rng.shuffle(orders)
    return orders


def _matches_log(episodes, log):
    """Whether the mind's record is, tick for tick from the first, the stream that was lived."""
    if len(episodes) != len(log):
        return False
    for index, (episode, (action, outcome)) in enumerate(zip(episodes, log, strict=True)):
        lived = (episode.get("tick_index"), episode.get("action"), episode.get("outcome_id"))
        if lived != (index, action, outcome):
            return False
    return True


def _refuse_if_halted(life):
    if life.halted:
        raise RuntimeError("the mind said the law is broken; no mission may run under it")


def _composed_mission(life, agent, targets, announced, bars):
    """Sense (no credit), watch the announced actions, then deliver with no tick to spare."""
    _refuse_if_halted(life)
    probes = 0

    def chosen(choice):
        nonlocal probes
        if isinstance(choice, dict):
            probes += bool(choice.get("is_probe"))
            choice = choice["action"]
        return int(choice)

    sensing = {"actions": [], "outcomes": []}
    if agent.sense is not None:
        for used in range(bars["sensing_steps"]):
            action = chosen(
                agent.sense(list(targets), bars["sensing_steps"] - used, list(announced))
            )
            sensing["actions"].append(action)
            sensing["outcomes"].append(life.tick(action).outcome_id)
    if agent.commit is not None:  # the fair oracle looks at the truth here, and only here
        agent.commit(list(targets), list(announced))
    for action in announced:  # silent, and seen by every mind as any other tick
        life.tick(action)
    done, delivery = 0, {"actions": [], "outcomes": []}
    for used in range(bars["delivery_steps"]):
        if done == len(targets):
            break
        action = chosen(agent.deliver(list(targets[done:]), bars["delivery_steps"] - used))
        outcome = life.tick(action).outcome_id
        delivery["actions"].append(action)
        delivery["outcomes"].append(outcome)
        done += outcome == targets[done]
    return {
        "passed": done == len(targets),
        "ticks": len(sensing["actions"]) + len(announced) + len(delivery["actions"]),
        "targets": list(targets),
        "announced": list(announced),
        "sensing_actions": sensing["actions"],
        "sensing_outcomes": sensing["outcomes"],
        "delivery_actions": delivery["actions"],
        "delivery_outcomes": delivery["outcomes"],
        "probes": probes,
    }


def _mission(life, chooser, targets, allowance):
    """The simpler Phase-4 mission: the targets, in order, within ``allowance`` ticks."""
    _refuse_if_halted(life)
    done, actions, outcomes, probes = 0, [], [], 0
    for used in range(allowance):
        if done == len(targets):
            break
        choice = chooser(list(targets[done:]), allowance - used)
        if isinstance(choice, dict):
            probes += bool(choice.get("is_probe"))
            choice = choice["action"]
        obs = life.tick(int(choice))
        actions.append(int(choice))
        outcomes.append(obs.outcome_id)
        done += obs.outcome_id == targets[done]
    return {
        "passed": done == len(targets),
        "ticks": len(actions),
        "targets": list(targets),
        "actions": actions,
        "outcomes": outcomes,
        "probes": probes,
    }


def _tally(records):
    return {
        "passed": sum(r["passed"] for r in records),
        "missions": len(records),
        "mean_ticks": round(sum(r["ticks"] for r in records) / max(1, len(records)), 3),
        "probes": sum(r["probes"] for r in records),
    }


def _trial(life, u, v):
    """One invariant trial: U, the mind's diagnostic V, U again."""
    first = life.tick(u).outcome_id
    life.tick(v)
    last = life.tick(u).outcome_id
    return life.mind.record_invariant_trial(u, first, last)


def _mind_agents(life, varying, probe_rng, bars):
    """Maez, and Maez's own model asked to do without part of what it can do."""
    sensing, delivery = bars["sensing_steps"], bars["delivery_steps"]

    def sense(rng=None):
        def choose(targets, left, announced):
            return life.mind.choose_sensing_action(
                targets, left, announced, delivery, random_probe_rng=rng
            )

        return choose

    def deliver(targets, left):
        return life.mind.choose_mission_action(targets, left, allow_active_sensing=False)

    def fixed_cycle(targets, left, announced):
        return varying[(sensing - left) % len(varying)]

    def agent(sense_with):
        return SimpleNamespace(sense=sense_with, deliver=deliver, commit=None)

    return {
        "maez": agent(sense()),
        "passive": agent(None),
        "random_probe": agent(sense(probe_rng)),
        "fixed_informative_probe": agent(fixed_cycle),
    }, fixed_cycle


def _mind_stats(mind):
    return {
        "episodes": len(mind.episodes),
        "regime_id": mind.regime_id,
        "state_dim": mind.state_dim,
        "diagnostic_action": mind.diagnostic_action,
    }


def _control_missions(life, plan, bars):
    """The random-explorer mind's own missions, in its own world. Reported, not a bar."""
    records = {"noise": [], "gust": []}
    try:
        maez = _mind_agents(life, [0], None, bars)[0]["maez"]
        for kind, targets, announced in plan:
            if kind == "gust":
                life.env.referee_trigger_outside_rotation()
            records[kind].append(_composed_mission(life, maez, targets, announced, bars))
        return {"missions": {kind: _tally(rows) for kind, rows in records.items()}}
    except Exception as exc:  # a mind that learned nothing usable is a finding, not a crash
        return {
            "missions": {kind: _tally(rows) for kind, rows in records.items()},
            "error": repr(exc),
        }


# ── verdict ───────────────────────────────────────────────────────────────────


def _checks(parts, bars):
    """Every pass bar, from the recorded results alone."""
    life, p1, p2, p3, p4 = (parts[k] for k in ("integrity", "phase1", "phase2", "phase3", "phase4"))
    noise, gust, loss = p2["missions"]["noise"], p2["missions"]["gust"], p2["log_loss"]
    share, ran4 = bars["oracle_fraction"], not p4["skipped_no_detection"]

    def near(rows, ceiling, wanted):
        return bool(
            rows["maez"]["missions"] == wanted
            and rows[ceiling]["passed"] > 0
            and rows["maez"]["passed"] >= share * rows[ceiling]["passed"]
        )

    def above(rows, *others):
        return all(rows["maez"]["passed"] > rows[other]["passed"] for other in others)

    def explored(tutor):
        return tutor["valid_from_llm"] > 0 and tutor["word_ticks"] > 0

    rivals, beaten = LOSS_RIVALS, MISSION_RIVALS
    return {
        "zero_resets_and_integrity": bool(
            life["resets"] == 0
            and life["writer_pids_unchanged"]
            and life["slot_inodes_unchanged"]
            and life["hash_chain_valid"]
            and life["runner_chain_matches"]
            and life["outside_pid_alive"]  # the outside world was there to the last tick
            and life["children_reaped"]  # and nothing of this life outlived it
        ),
        "phase1_explored": explored(p1["tutor"]),
        "phase1_tutor_dead_and_unchanged": _unplugged(p1["unplug"], p1["tutor"]),
        "pre_break_zero_law_alarms": p2["trials"]["law_alarms"] <= bars["pre_break_max_law_alarms"],
        "noise_missions_pass": bool(
            near(noise, "fair_oracle", bars["noise_missions"]) and above(noise, *beaten)
        ),
        "gust_missions_pass": bool(
            near(gust, "fair_oracle", bars["gust_missions"])
            and above(gust, *beaten)
            and all(loss.get("maez", math.inf) < loss.get(r, -math.inf) for r in rivals)
        ),
        "active_beats_passive": above(gust, "passive"),
        "law_break_detected": bool(
            p3["detected"]
            and p3["halted"]
            and p3["detection_trials"] is not None
            and p3["detection_trials"] <= bars["max_post_break_trials"]
        ),
        "reload_identical": bool(ran4 and p4["reload_identical"]),
        "append_only": bool(
            ran4
            and p4["episode_counts"] == sorted(p4["episode_counts"])
            and p4["pre_swap_episodes_intact"]
            and p4["episodes_grew"]
            and p4["regime_after"] != p4["regime_before"]
            and all(matched is True for matched in p4["episodes_match_log"].values())
        ),
        "cross_shell_distinct": bool(
            ran4
            and all(
                p1["tutor"][field] != p4["tutor"][field]
                for field in ("shell_key", "repo_id", "weight_digest")
            )
        ),
        "phase4_explored": bool(ran4 and explored(p4["tutor"])),
        "phase4_tutor_dead_and_unchanged": bool(ran4 and _unplugged(p4["unplug"], p4["tutor"])),
        "phase4_alone_pass": bool(ran4 and near(p4["missions"], "oracle", bars["phase4_missions"])),
    }


def _verdict(summary):
    bars, checks = summary["bars"], summary["checks"]
    life, p1, p2, p3, p4 = (
        summary[k] for k in ("integrity", "phase1", "phase2", "phase3", "phase4")
    )
    noise, gust, loss = p2["missions"]["noise"], p2["missions"]["gust"], p2["log_loss"]
    control = p2["random_control"]["missions"]
    ran4 = not p4["skipped_no_detection"]
    mark = {True: "pass", False: "FAIL", None: "reported"}
    share = f">= {bars['oracle_fraction']} x fair oracle"

    def score(rows, who):
        return f"{rows[who]['passed']}/{rows[who]['missions']}"

    def versus(rows, *others):
        return " / ".join(score(rows, who) for who in ("maez", *others))

    def fourth(text):
        return text() if ran4 else "not run: the broken law was never noticed"

    watched = ("maez", "oracle", "open_loop", "window_reflex", "long_window_reflex")
    rows = [
        (
            "One unbroken life (resets, ticks, chain, outside world, children reaped)",
            f"{life['resets']} resets, {life['tick_count']} ticks, "
            f"chain {life['hash_chain_valid'] and life['runner_chain_matches']}, "
            f"outside alive {life['outside_pid_alive']}, reaped {life['children_reaped']}",
            "0 resets, same writers and files, valid chain, all true",
            "zero_resets_and_integrity",
        ),
        (
            "Phase 1 exploration, tutor sequences used / ticks spent on them",
            f"{p1['tutor']['valid_from_llm']} / {p1['tutor']['word_ticks']}",
            "both > 0",
            "phase1_explored",
        ),
        (
            "Phase-1 tutor dead and unchanged",
            str(checks["phase1_tutor_dead_and_unchanged"]),
            "True",
            "phase1_tutor_dead_and_unchanged",
        ),
        (
            "Model found, tutored / random explorer (states)",
            f"{p1['mind']['state_dim']} / {p1['random_control']['mind']['state_dim']}",
            "none",
            None,
        ),
        (
            f"Law alarms before the break, over {p2['trials']['run']} trials",
            f"{p2['trials']['law_alarms']} (exam stopped early: {p2['halted_early']})",
            f"<= {bars['pre_break_max_law_alarms']}",
            "pre_break_zero_law_alarms",
        ),
        (
            "Noise missions, Maez / fair oracle / window reflex / open-loop / long reflex",
            versus(noise, "fair_oracle", *MISSION_RIVALS),
            f"{share}, above all three referees",
            "noise_missions_pass",
        ),
        (
            "Gust missions, Maez / fair oracle / window reflex / open-loop / long reflex",
            versus(gust, "fair_oracle", *MISSION_RIVALS),
            f"{share}, above all three referees, lower log-loss than the first two",
            "gust_missions_pass",
        ),
        (
            "Predictive log-loss, Maez / oracle / open-loop / window reflex / long reflex",
            " / ".join(f"{loss[w]:.3f}" if w in loss else "-" for w in watched),
            "none",
            None,
        ),
        (
            "Gust missions, Maez / passive",
            versus(gust, "passive"),
            "Maez strictly above",
            "active_beats_passive",
        ),
        (
            "Random probes, noise / gust",
            f"{score(noise, 'random_probe')} / {score(gust, 'random_probe')}",
            "none",
            None,
        ),
        (
            "Fixed informative probes, noise / gust",
            f"{score(noise, 'fixed_informative_probe')} / {score(gust, 'fixed_informative_probe')}",
            "none",
            None,
        ),
        (
            "Long-window reflex, noise / gust",
            f"{score(noise, 'long_window_reflex')} / {score(gust, 'long_window_reflex')}",
            "none",
            None,
        ),
        (
            "Random explorer mind in its own world, noise / gust",
            f"{score(control, 'noise')} / {score(control, 'gust')}",
            "none",
            None,
        ),
        (
            "Broken law noticed, trials after the break",
            f"{p3['detection_trials']} of {p3['trials_run']} run (halted: {p3['halted']})",
            f"<= {bars['max_post_break_trials']}",
            "law_break_detected",
        ),
        (
            "Reload bit-identical",
            fourth(lambda: str(p4["reload_identical"])),
            "True",
            "reload_identical",
        ),
        (
            "Record append-only, against the stream from tick 0 (before / after reload / end)",
            fourth(
                lambda: (
                    f"{p4['pre_swap_episodes']} intact={p4['pre_swap_episodes_intact']}, "
                    + " / ".join(
                        str(p4["episodes_match_log"][k])
                        for k in ("before_reload", "after_reload", "final")
                    )
                )
            ),
            "unchanged, grown, all three true",
            "append_only",
        ),
        (
            "Second tutor is a different shell",
            fourth(lambda: f"{p1['tutor']['shell_key']} -> {p4['tutor']['shell_key']}"),
            "key, model and weights differ",
            "cross_shell_distinct",
        ),
        (
            "Phase 4 exploration, tutor sequences used / ticks spent on them",
            fourth(lambda: f"{p4['tutor']['valid_from_llm']} / {p4['tutor']['word_ticks']}"),
            "both > 0",
            "phase4_explored",
        ),
        (
            "Second tutor dead and unchanged",
            fourth(lambda: str(checks["phase4_tutor_dead_and_unchanged"])),
            "True",
            "phase4_tutor_dead_and_unchanged",
        ),
        (
            "Alone under the new law, Maez / oracle",
            fourth(lambda: versus(p4["missions"], "oracle")),
            f">= {bars['oracle_fraction']} x oracle",
            "phase4_alone_pass",
        ),
    ]
    lines = [
        f"# The Three Restless Writers -> {'PASS' if summary['passed'] else 'FAIL'}",
        "",
        "| Check | Result | Bar | Verdict | Name |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {label} | {result} | {bar} | {mark[checks.get(key)]} | {key or ''} |"
        for label, result, bar, key in rows
    ]
    lines += [
        "",
        "Every tick was one real action in one real workspace that was never reset.",
        "The open-loop referee was given the true roles and the true starting state.",
        "The fair oracle saw the truth once per mission, as sensing ended, and no later.",
        "A pass shows filtering, composition and recovery in one small world, not a lifetime.",
    ]
    return "\n".join(lines) + "\n"


# ── the run ───────────────────────────────────────────────────────────────────


def _validated(config, registry):
    """Refuse, before anything is written, a run that could not show what it claims."""
    sizes = {
        k: int(config[k])
        for k in (
            "phase1_ticks",
            "phase4_ticks",
            "phase1_rounds",
            "phase4_rounds",
            "proposals_per_round",
            "missions_per_kind",
        )
    }
    rates = {k: float(config[k]) for k in ("noise_rate", "disturbance_rate", "alpha_law")}
    tutors = {
        phase: {"key": config[f"{phase}_tutor"], **registry[config[f"{phase}_tutor"]]}
        for phase in ("phase1", "phase4")
    }
    for name in ("phase1_rounds", "phase4_rounds", "proposals_per_round"):
        if sizes[name] < 1:
            raise ValueError(f"{name} must be at least 1, got {sizes[name]}")
    if sizes["missions_per_kind"] < 1 or sizes["missions_per_kind"] % 6:
        raise ValueError(
            "missions_per_kind must be a positive multiple of 6, so the six swap orders "
            f"are met equally often, got {sizes['missions_per_kind']}"
        )
    for phase in ("phase1", "phase4"):
        if sizes[f"{phase}_ticks"] < 2 * sizes[f"{phase}_rounds"]:
            raise ValueError(f"{phase}_ticks is too few for {sizes[f'{phase}_rounds']} rounds")
    for name in ("noise_rate", "disturbance_rate"):
        if not 0 <= rates[name] <= 1:
            raise ValueError(f"{name} must be a probability, got {rates[name]}")
    if not 0 < rates["alpha_law"] < 1:
        raise ValueError(f"alpha_law must lie strictly between 0 and 1, got {rates['alpha_law']}")
    for field in ("key", "repo_id"):
        if tutors["phase1"].get(field) == tutors["phase4"].get(field):
            raise ValueError(
                f"the two tutors must be different shells, but share {field} "
                f"{tutors['phase1'].get(field)!r}: that would not be a shell swap"
            )
    return sizes, rates, tutors


def run(config, api, *, world=None):
    if world is None:
        world = load_modules()[1]
    out_dir, seed = Path(config["out_dir"]), int(config["seed"])
    sizes, rates, tutors = _validated(config, api.SHELL_REGISTRY)
    _refuse_foreign(out_dir)
    bars = pass_bars(sizes["missions_per_kind"])
    locked = {
        "experiment": EXPERIMENT,
        "code_sha256": {
            "restless_writers_world.py": _sha256_file(world.__file__),
            "restless_writers_eval.py": _sha256_file(__file__),
            "placenta_noisy_core.py": _sha256_file(api.core_file),
            "placenta_tutor.py": _sha256_file(api.tutor_file),
        },
        "tutors": tutors,
        "config": {"seed": seed, **rates, **sizes},
        "bars": bars,
        "agents": list(AGENTS),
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

    def new_world():
        return world.ThreeRestlessWritersEnv(
            seed=seed,
            noise_rate=rates["noise_rate"],
            disturbance_rate=rates["disturbance_rate"],
            physics="fd",
        )

    def new_mind(n_actions, offset):
        return api.NoisyPlacentaMind(n_actions, alpha_law=rates["alpha_law"], seed=seed + offset)

    env = control_env = tutor = None
    try:
        env, control_env = new_world(), new_world()
        child_pids = [*env.worker_pids, env.outside_pid]
        child_pids += [*control_env.worker_pids, control_env.outside_pid]
        n = env.n_actions
        marks = [0]  # the world's tick count at each phase boundary

        # Phase 1: one tutor alive, one unbroken stream.
        life = _Life(env, new_mind(n, 0), world)
        tutor = api.SubprocessTutor(tutors["phase1"]["key"], seed=seed)
        identity = _tutor_identity(tutor)
        tutor_stats = _explore(
            life,
            tutor,
            sizes["phase1_ticks"],
            sizes["phase1_rounds"],
            sizes["proposals_per_round"],
            random.Random(f"{seed}:phase1"),
        )
        consolidated = life.mind.consolidate()
        tutored = {**_mind_stats(life.mind), "consolidate": consolidated}
        control = _Life(control_env, new_mind(n, 1), world)
        _blind(control, sizes["phase1_ticks"], random.Random(f"{seed}:random_explorer"))
        try:
            control_consolidated = control.mind.consolidate()
        except Exception as exc:  # reported: random exploration may teach nothing usable
            control_consolidated = {"error": repr(exc)}
        counts = [len(life.mind.episodes)]
        marks.append(env.tick_count)

        # Phase 2: unplug, then live alone among noise and gusts.
        unplug, tutor = _unplug(tutor, identity), None
        if life.mind.diagnostic_action is None:
            raise RuntimeError("the mind found no diagnostic action; no invariant trial can run")
        entropy = _entropy()  # drawn only now: nothing alive could have foreseen it
        rng = random.Random(entropy)
        diagnostic = int(life.mind.diagnostic_action)
        n_trials = rng.randint(bars["pre_break_trials_min"], bars["pre_break_trials_max"])
        schedule = ["trial"] * n_trials
        schedule += ["noise"] * bars["noise_missions"] + ["gust"] * bars["gust_missions"]
        rng.shuffle(schedule)
        swaps, writes = env.referee_swap_actions(), env.referee_write_actions()
        orders = {
            kind: iter(_swap_orders(swaps, bars[f"{kind}_missions"], rng, bars["announced_swaps"]))
            for kind in ("noise", "gust")
        }
        varying = _varying_actions(life.log, n)  # from the Phase-1 stream, not from the referee
        reflexes = [
            WindowReflexReferee(
                n, env.outcome_ids, bars[key], random.Random(entropy + key.encode())
            )
            for key in ("reflex_window", "long_reflex_window")
        ]
        reflexes[1].name = "long_window_reflex"
        for action, outcome in life.log:  # they have watched the whole life so far
            for reflex in reflexes:
                reflex.observe(action, outcome)
        open_loop = OpenLoopReferee(swaps, writes, env.referee_hidden_permutation())
        oracle, fair = OracleReferee(env, writes), FairOracleReferee(env, swaps, writes)
        life.watchers, life.scoring = [open_loop, *reflexes, oracle], True
        agents, fixed_cycle = _mind_agents(life, varying, random.Random(entropy + b"probe"), bars)
        for referee in (open_loop, *reflexes):  # no way to choose a probe: the fixed cycle
            agents[referee.name] = SimpleNamespace(
                sense=fixed_cycle, deliver=referee.choose, commit=None
            )
        agents["fair_oracle"] = SimpleNamespace(
            sense=fixed_cycle, deliver=fair.deliver, commit=fair.commit
        )
        life.mind.reset_invariant_monitor()
        records, plan, changes, alarms, first_alarm, peak, gusts = [], [], 0, 0, None, 0.0, 0
        trial = 0
        for index, kind in enumerate(schedule):
            if kind == "trial":
                trial += 1
                report = _trial(life, rng.randrange(n), diagnostic)
                changes += int(report["y"])
                peak = max(peak, float(report["e_value"]))
                if report["law_broken"] or report["needs_tutor"]:
                    # Nothing has broken yet. It says otherwise, so nothing more may be
                    # asked of it under this law: the exam stops here.
                    alarms, first_alarm, life.halted = 1, trial, True
                    break
                continue
            targets = [rng.choice(SLOTS) for _ in range(bars["mission_targets"])]
            announced = next(orders[kind])
            plan.append((kind, targets, announced))
            turn = index % len(AGENTS)
            for name in (*AGENTS[turn:], *AGENTS[:turn]):  # everyone leads equally often
                if kind == "gust":  # the outside world moves; nobody is told
                    env.referee_trigger_outside_rotation()
                    gusts += 1
                record = _composed_mission(life, agents[name], targets, announced, bars)
                records.append({"kind": kind, "agent": name, "index": index, **record})
        halted_early = life.halted
        phase2 = {
            "entropy_hex": entropy.hex(),
            "diagnostic_action": diagnostic,
            "outcome_varying_actions": varying,
            "halted_early": halted_early,
            "trials": {
                "count": n_trials,
                "run": trial,
                "changes": changes,
                "change_rate": round(changes / max(1, trial), 4),
                "law_alarms": alarms,
                "first_alarm_trial": first_alarm,
                "max_e_value": peak,
            },
            "missions": {
                kind: {
                    name: _tally([r for r in records if (r["kind"], r["agent"]) == (kind, name)])
                    for name in AGENTS
                }
                for kind in ("noise", "gust")
            },
            "gusts_fired": gusts,
            "log_loss": {who: sum(v) / len(v) for who, v in sorted(life.losses.items())},
            "log_loss_ticks": len(life.losses.get("maez", ())),
            "records": records,
            "random_control": _control_missions(control, plan, bars),
        }
        life.watchers, life.scoring = [], False
        counts.append(len(life.mind.episodes))
        marks.append(env.tick_count)

        # Phase 3: the law breaks in place; the same life goes on.
        phase3 = {
            "break_tick": None,
            "trials_run": 0,
            "changes": 0,
            "detected": False,
            "detection_trials": None,
            "e_value": peak,
            "halted": life.halted,
            "alarm_tick": None,
            "mission_ticks_after_alarm": 0,  # both kinds of mission refuse to run while halted
            "not_run_after_false_alarm": halted_early,
        }
        if not halted_early:  # an alarm that came before the break can prove no detection
            env.referee_switch_physics_in_place("reopen")
            phase3["break_tick"] = env.tick_count
            while phase3["trials_run"] < bars["max_post_break_trials"] and not life.halted:
                phase3["trials_run"] += 1
                report = _trial(life, rng.randrange(n), diagnostic)
                phase3["changes"] += int(report["y"])
                phase3["e_value"] = float(report["e_value"])
                if report["needs_tutor"]:
                    life.halted = True
                    phase3.update(
                        detected=True,
                        detection_trials=phase3["trials_run"],
                        halted=True,
                        alarm_tick=env.tick_count,
                    )
        phase3["resets"] = env.referee_life_integrity()["resets"]
        counts.append(len(life.mind.episodes))
        marks.append(env.tick_count)

        # Phase 4: another tutor joins the same life, is killed, and the mind goes on alone.
        # Only a mind that noticed the broken law by itself gets to call for one.
        matches = {
            "before_reload": _matches_log(life.mind.episodes, life.log),
            "after_reload": None,
            "final": None,
        }
        regime_before = life.mind.regime_id
        empty = {"passed": 0, "missions": 0, "mean_ticks": 0.0, "probes": 0}
        phase4 = {
            "skipped_no_detection": not phase3["detected"],
            "reload_identical": False,
            "regime_before": regime_before,
            "pre_swap_episodes": len(life.log),
            "pre_swap_episodes_intact": False,
            "episodes_grew": False,
            "tutor": None,
            "unplug": None,
            "entropy_hex": None,
            "missions": {"maez": dict(empty), "oracle": dict(empty)},
            "records": [],
        }
        if phase3["detected"]:
            before_path = out_dir / f"mind-{tag}-before-swap.ghost"
            digest = life.mind.state_digest()
            life.mind.save(before_path)
            life.mind = api.NoisyPlacentaMind.load(before_path)
            phase4["reload_identical"] = life.mind.state_digest() == digest
            matches["after_reload"] = _matches_log(life.mind.episodes, life.log)
            # Everything lived before the swap, the break included, held apart from the mind.
            pre_swap = copy.deepcopy(list(life.mind.episodes))
            life.mind.begin_new_regime()
            counts.append(len(life.mind.episodes))
            tutor = api.SubprocessTutor(tutors["phase4"]["key"], seed=seed)
            identity4 = _tutor_identity(tutor)
            stats4 = _explore(
                life,
                tutor,
                sizes["phase4_ticks"],
                sizes["phase4_rounds"],
                sizes["proposals_per_round"],
                random.Random(f"{seed}:phase4"),
            )
            phase4["consolidate"] = life.mind.consolidate()
            marks.append(env.tick_count)
            phase4["tutor"] = {**identity4, **stats4}
            phase4["unplug"], tutor = _unplug(tutor, identity4), None
            entropy4 = _entropy()
            rng4 = random.Random(entropy4)
            life.halted = False  # a new regime has been learned; acting is supported again
            alone = {
                "maez": lambda targets, left: life.mind.choose_mission_action(targets, left),
                "oracle": oracle.choose,
            }
            for index in range(bars["phase4_missions"]):
                targets = [rng4.choice(SLOTS) for _ in range(bars["mission_targets"])]
                for name in ("maez", "oracle") if index % 2 == 0 else ("oracle", "maez"):
                    record = _mission(life, alone[name], targets, bars["phase4_steps_allowance"])
                    phase4["records"].append({"agent": name, "index": index, **record})
            lived = life.mind.episodes
            phase4.update(
                entropy_hex=entropy4.hex(),
                pre_swap_episodes=len(pre_swap),
                pre_swap_episodes_intact=list(lived[: len(pre_swap)]) == pre_swap,
                episodes_grew=len(lived) > len(pre_swap),
                missions={
                    name: _tally([r for r in phase4["records"] if r["agent"] == name])
                    for name in ("maez", "oracle")
                },
            )
        else:
            marks.append(env.tick_count)
        counts.append(len(life.mind.episodes))
        marks.append(env.tick_count)
        matches["final"] = _matches_log(life.mind.episodes, life.log)
        life.mind.save(out_dir / f"mind-{tag}-final.ghost")
        phase4.update(
            regime_after=life.mind.regime_id,
            episode_counts=counts,
            episodes_match_log=matches,
            mind=_mind_stats(life.mind),
        )
        control_life = control_env.referee_life_integrity()
        phase1 = {
            "tutor": {**identity, **tutor_stats},
            "unplug": unplug,
            "mind": tutored,
            "random_control": {
                "exploration_ticks": sizes["phase1_ticks"],
                "mind": {**_mind_stats(control.mind), "consolidate": control_consolidated},
                "integrity": {
                    **control_life,
                    "runner_chain_matches": control.head == control_life["head_hash"],
                },
            },
        }
        world_life = env.referee_life_integrity()
        phases = ("phase1", "phase2", "phase3", "phase4_explore", "phase4_alone")
        integrity = {
            **world_life,
            "runner_chain_matches": life.head == world_life["head_hash"]
            and len(life.log) == world_life["tick_count"],
            "worker_pids": list(env.worker_pids),
            "outside_pid": env.outside_pid,
            "ticks_by_phase": {name: marks[k + 1] - marks[k] for k, name in enumerate(phases)},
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
        for each in (env, control_env):
            if each is not None:
                each.close()

    integrity["children_reaped"] = all(_pid_dead(pid) for pid in child_pids)
    parts = {
        "integrity": integrity,
        "phase1": phase1,
        "phase2": phase2,
        "phase3": phase3,
        "phase4": phase4,
    }
    parts = json.loads(_canonical(parts))  # checks read exactly what will be written
    checks = _checks(parts, bars)
    summary = {
        **locked,
        "preregistration": str(prereg_path),
        "preregistration_hash": prereg_hash,
        "tag": tag,
        "claim": str(claim_path),
        **parts,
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
