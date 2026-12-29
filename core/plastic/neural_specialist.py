"""CPU-only execution-guided synthesis from verified synthetic demonstrations.

Related approach: Execution-Guided Neural Program Synthesis, Chen et al.
No split map, operation descriptions or training examples in a solver.
"""

from dataclasses import dataclass
import hashlib
from itertools import pairwise
import os
from pathlib import Path
import random
import tempfile

import torch
from torch import nn
from torch.nn import functional as F

if __package__:
    from . import composition_world as world
else:
    import composition_world as world

CPU = torch.device("cpu")
N = len(world.ACTIONS)
K = world.DEPTH


@dataclass(frozen=True)
class Trace:
    start: tuple
    goal: tuple
    program: tuple
    passed: bool


@dataclass(frozen=True)
class Choice:
    program: tuple | None
    used: int
    matched: bool


def traces(tasks):
    """Replay visible demos, relabel every contiguous subgoal, perturb predecessors.

    A negative means the same continuation failed from this altered state.
    It does not establish that *no* other program could succeed.
    """
    if any(t.split != "train" for t in tasks):
        raise ValueError("training only")
    edges = {p for t in tasks for p in pairwise(t.program)}
    rng = random.Random(192)
    records = []
    for task in tasks:
        x, y = zip(*task.visible, strict=True)
        p = task.program
        if len(p) != K or world.run(x, p) != y:
            raise ValueError("unverified demonstration")
        states = [x]
        for a in p:
            states.append(world.run(states[-1], (a,)))
        for i in range(K):
            alternatives = []
            if i:
                # Every newly executed adjacency, including across the
                # perturbation boundary, must occur in training.
                legal = [
                    a
                    for a in world.ACTIONS
                    if a != p[i - 1] and (a, p[i]) in edges and (i == 1 or (p[i - 2], a) in edges)
                ]
                for a in rng.sample(legal, min(2, len(legal))):
                    alternatives.append(world.run(states[i - 1], (a,)))
            for j in range(i + 1, K + 1):
                suffix = p[i:j]
                goal = states[j]
                for start in (states[i], *alternatives):
                    passed = world.run(start, suffix) == goal
                    if passed and start != states[i]:
                        continue
                    records.append(Trace(start, goal, suffix, passed))
    return records


def features(starts, goals, remaining):
    """Numeric rows, scale-normalized cross-position comparisons and horizon."""
    x, y = (torch.tensor(z, dtype=torch.float32, device=CPU) for z in (starts, goals))

    def encode(z):
        return z / (1 + z.square().mean(-1, keepdim=True)).sqrt()

    a, b = encode(x), encode(y)
    delta = x.unsqueeze(-1) - y.unsqueeze(-2)
    horizon = F.one_hot(torch.tensor(remaining, device=CPU) - 1, K).float()
    return torch.cat(
        [
            a,
            b,
            x.asinh() / 3,
            y.asinh() / 3,
            (a.unsqueeze(-1) * b.unsqueeze(-2)).flatten(2),
            (1 / (1 + delta.abs())).flatten(2),
            horizon[:, None, :].expand(-1, x.size(1), -1),
        ],
        -1,
    )


class Specialist(nn.Module):
    def __init__(self, seed=59):
        super().__init__()
        with torch.random.fork_rng(devices=[]), torch.device("cpu"):
            torch.random.default_generator.manual_seed(seed)
            self.row = nn.Sequential(
                nn.Linear(32 + 128 + K, 192), nn.GELU(), nn.Linear(192, 128), nn.GELU()
            )
            self.body = nn.Sequential(
                nn.Linear(256, 256), nn.LayerNorm(256), nn.GELU(), nn.Linear(256, 192), nn.GELU()
            )
            self.policy = nn.Linear(192, N)
            self.value = nn.Linear(192, 1)

    def forward(self, h):
        rows = self.row(h)
        z = self.body(torch.cat([rows.mean(1), rows.amax(1)], 1))
        return self.policy(z), self.value(z).squeeze(-1)

    def fit(self, records, *, epochs=24, shuffle=False):
        """D permutes joint (action, outcome) labels once, with identical batch order."""
        x = features(
            [r.start for r in records], [r.goal for r in records], [len(r.program) for r in records]
        )
        actions = torch.tensor([r.program[0] for r in records], device=CPU)
        values = torch.tensor([r.passed for r in records], device=CPU, dtype=torch.float32)
        n = len(records)
        if shuffle:
            perm = torch.randperm(n, generator=torch.Generator().manual_seed(910), device=CPU)
            actions, values = actions[perm], values[perm]
        rng = torch.Generator().manual_seed(911)
        opt = torch.optim.AdamW(self.parameters(), lr=0.002)
        schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs, eta_min=0.00015)
        self.train()
        for _ in range(epochs):
            for ix in torch.randperm(n, generator=rng, device=CPU).split(256):
                logits, v = self(x[ix])
                good = values[ix]
                policy_loss = F.cross_entropy(logits, actions[ix], reduction="none")
                loss = (policy_loss * good).sum() / good.sum().clamp(
                    min=1
                ) + F.binary_cross_entropy_with_logits(v, good)
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
            schedule.step()
        self.eval()

    @torch.inference_mode()
    def solve(self, visible_examples, budget=64):
        """Beam over execution states. Charge even discarded prefixes and aliases."""
        if type(budget) is not int or not K <= budget <= 64:
            raise ValueError("execution budget must be 4..64")
        x, y = zip(*visible_examples, strict=True)
        beam = [((), x, 0.0)]
        used = 0
        best = None
        for depth, width in enumerate((14, 24, 20, 6)):
            n = len(beam)
            h = features([s for _, s, _ in beam], [y] * n, [K - depth] * n)
            policy, v = self(h)
            logp = policy.log_softmax(-1).tolist()
            logv = F.logsigmoid(v).tolist()
            candidates = []
            for i, (_, _, prior) in enumerate(beam):
                for a, score in enumerate(logp[i]):
                    candidates.append((0.35 * prior + logv[i] + score, i, a))
            candidates.sort(reverse=True)
            limit = min(width, budget - used - (K - depth - 1))
            next_beam = {}
            for score, i, a in candidates[:limit]:
                prefix, state, _ = beam[i]
                program = prefix + (a,)
                out = world.run(state, (a,))
                used += 1
                if depth + 1 == K:
                    if out == y:
                        return Choice(program, used, True)
                    if best is None:
                        best = program
                else:
                    next_beam.setdefault(out, (program, out, score))
            beam = list(next_beam.values())
        return Choice(best, used, False)

    def state_digest(self):
        h = hashlib.sha256()
        for key, t in sorted(self.state_dict().items()):
            h.update(str((key, t.dtype, t.shape)).encode())
            h.update(t.numpy().tobytes())
        return h.hexdigest()

    def save(self, path):
        path = Path(path)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            try:
                torch.save(self.state_dict(), f)
                f.flush()
                os.fsync(f.fileno())
                os.replace(f.name, path)
            finally:
                Path(f.name).unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        net = cls()
        net.load_state_dict(torch.load(path, map_location=CPU, weights_only=True))
        return net.eval()
