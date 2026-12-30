"""Host-owned trajectory generation and execution-guided search (ADR 0046).

Only [skill, input] pairs cross into a step guest. Goals, split membership,
forecasts and match decisions stay on the host.
"""

from collections import defaultdict
from itertools import product
import random

import torch
from torch.nn import functional as F

from core.plastic.belief_ledger import digest
from core.self_dev import skill_guest as guest
from core.self_dev.apprentice_net import ApprenticeNet, encode_json_state
from core.self_dev.skill_guest import MISSING, canonical
from core.self_dev.workshop_runtime import WorkshopError


def _observed(stages, result):
    evidence, values = result
    stages.append(evidence)
    if not evidence["ok"]:
        raise WorkshopError(f"apprentice guest failed: {evidence['status']}")
    return values


class Evaluator:
    def __init__(self, pins, sources, stages):
        # Canonical journal serialization must never change the policy order.
        self.names = sorted(pins)
        self.sources = sources
        self.stages = stages

    def steps(self, requests):
        """Each request charges one candidate across its entire example set."""
        # As in workshop_skill.invoke, expose only the selected procedure's
        # declared closure. A sibling on the policy menu is not an import.
        groups = defaultdict(list)
        outputs = [[None] * len(state) for _, state in requests]
        for i, (action, state) in enumerate(requests):
            for j, x in enumerate(state):
                groups[self.names[action]].append((i, j, x))
        for name, group in groups.items():
            for start in range(0, len(group), 192):
                chunk = group[start : start + 192]
                result = guest.evaluate_skill_steps(
                    self.sources[name], [[name, x] for _, _, x in chunk]
                )
                for (i, j, _), value in zip(chunk, _observed(self.stages, result), strict=True):
                    outputs[i][j] = value
        return [None if any(v is MISSING for v in row) else row for row in outputs]

    def trajectories(self, programs, inputs, rng):
        traces = [(p, [rng.sample(inputs, min(3, len(inputs)))]) for p in programs]
        for i in range(len(programs[0])):
            if not traces:
                break
            states = self.steps([(p[i], trace[-1]) for p, trace in traces])
            traces = [
                (p, [*trace, state])
                for (p, trace), state in zip(traces, states, strict=True)
                if state is not None
            ]
        return [(p, t) for p, t in traces if canonical(t[0]) != canonical(t[-1])]

    @torch.inference_mode()
    def search(self, net, tasks, depth, budget):
        """Run independent beams in lockstep. Charge aliases and the entire
        dispatched batch even if an early row already matches the goal.
        """
        beams = [[((), x, 0.0)] for x, _ in tasks]
        goals = [canonical(y) for _, y in tasks]
        used = [0] * len(tasks)
        matches = [None] * len(tasks)
        for remaining in range(depth, 0, -1):
            rows = [(i, p, x, prior) for i, beam in enumerate(beams) for p, x, prior in beam]
            if not rows:
                break
            h = torch.stack(
                [encode_json_state(x, tasks[i][1], remaining, net.max_depth) for i, _, x, _ in rows]
            )
            policy, value = net(h)
            candidates = [[] for _ in tasks]
            for j, (logp, logv) in enumerate(
                zip(policy.log_softmax(-1).tolist(), F.logsigmoid(value).tolist(), strict=True)
            ):
                i, p, _, prior = rows[j]
                for a, score in enumerate(logp):
                    candidates[i].append((score + logv + 0.35 * prior, j, a))
            selected = []
            for i, options in enumerate(candidates):
                width = (budget - used[i]) // remaining
                selected.extend(sorted(options, reverse=True)[:width])
                used[i] += min(len(options), width)
            outputs = self.steps([(a, rows[j][2]) for _, j, a in selected])
            unique = [{} for _ in tasks]
            for (score, j, a), state in zip(selected, outputs, strict=True):
                i, p, _, _ = rows[j]
                if state is None or matches[i] is not None:
                    continue
                wire = canonical(state)
                if wire == goals[i]:
                    matches[i] = p + (a,)
                else:
                    unique[i].setdefault(wire, (p + (a,), state, score))
            beams = [
                list(u.values()) if m is None else [] for u, m in zip(unique, matches, strict=True)
            ]
        return list(zip(matches, used, strict=True))


def _records(training):
    """Hindsight subgoals and witnessed counterexamples.

    Rotate the example predecessors *and their observed continuations*
    together. Score against the original goal. Only an actual differing
    outcome is negative. No new program, held-out input or invented label.
    """
    for program, trace in training:
        for i, action in enumerate(program):
            for j in range(i + 1, len(trace)):
                x, y = trace[i], trace[j]
                yield x, y, j - i, action, True
                if canonical(y[1:] + y[:1]) != canonical(y):
                    yield x[1:] + x[:1], y, j - i, action, False


def train(evaluator, params, witness):
    seed, depth = params["seed"], params["max_depth"]
    n, total = params["train_episodes"], params["heldout_tasks"]
    rng = random.Random(seed)
    inputs = params.get("sample_inputs")
    if inputs is None:
        inputs = _observed(
            evaluator.stages, guest.generate_inputs(params["generator_source"], seed, 64)
        )
    inputs = list({canonical(x): x for x in inputs}.values())
    rng.shuffle(inputs)
    split = max(1, len(inputs) // 4)
    train_inputs = inputs[split:] or inputs
    test_inputs = inputs[:split]
    # Split complete fixed-length compositions BEFORE executing anything.
    # All proper subgoals are shorter. Reuse programs on different examples
    # when the finite vocabulary cannot supply enough distinct compositions.
    programs = list(product(range(len(evaluator.names)), repeat=depth))
    rng.shuffle(programs)
    cut = min(len(programs) // 3, total * 2)
    reserved, pool = programs[:cut], programs[cut:]
    training = evaluator.trajectories([pool[i % len(pool)] for i in range(n)], train_inputs, rng)
    if len(training) < 4:
        raise WorkshopError("insufficient valid training trajectories")
    witness.update(
        training=[p for p, _ in training],
        training_inputs=[digest(canonical(x)) for x in train_inputs],
        heldout_inputs=[digest(canonical(x)) for x in test_inputs],
    )
    initial = ApprenticeNet(len(evaluator.names), depth, seed).eval()
    net = ApprenticeNet(len(evaluator.names), depth, seed)
    net.fit(list(_records(training)), params["epochs"], seed)

    held = evaluator.trajectories(
        [reserved[i % len(reserved)] for i in range(total * 3)], test_inputs, rng
    )
    if not held:
        raise WorkshopError("insufficient valid held-out trajectories")
    if len(held) < total:
        more = rng.choices([p for p, _ in held], k=total - len(held))
        held.extend(evaluator.trajectories(more, test_inputs, rng))
    if len(held) < total:
        raise WorkshopError("insufficient valid held-out trajectories")
    held = held[:total]
    witness["heldout"] = [p for p, _ in held]
    tasks = [(t[0], t[-1]) for _, t in held]
    budget = depth * 2
    witness["budget"] = budget
    for key, model in (("trained", net), ("untrained", initial)):
        witness[key] = evaluator.search(model, tasks, depth, budget)

    def solved(key):
        return sum(p is not None for p, _ in witness[key])

    return net, dict(
        train_trajectories=len(training),
        heldout_total=total,
        heldout_solved=solved("trained"),
        untrained_solved=solved("untrained"),
    )
