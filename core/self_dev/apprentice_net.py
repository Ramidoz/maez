"""CPU policy and value model for verified Workshop traces.

Adapted from core/plastic/neural_specialist.py. The input vocabulary is
finite JSON and remaining depth. Only the policy output indexes skills.
"""

from contextlib import contextmanager
import hashlib
import math
import threading

import torch
from torch import nn
from torch.nn import functional as F
from torch.optim.adamw import adamw

CPU = torch.device("cpu")
_SLOTS = 8
_SKETCH = 64
_LOCK = threading.Lock()


@contextmanager
def bounded_cpu():
    # Intra-op thread count and the CPU RNG are process resources. Serialize
    # apprentice jobs and restore both even when a guest or checkpoint fails.
    with _LOCK:
        previous = torch.get_num_threads()
        try:
            torch.set_num_threads(min(previous, 4))
            with torch.device(CPU):
                yield
        finally:
            torch.set_num_threads(previous)


def _channels(value):
    numbers = []
    sketch = [0.0] * _SKETCH

    def add(token):
        tag = hashlib.blake2s(token, digest_size=2).digest()
        sketch[tag[0] % _SKETCH] += 1 if tag[1] & 1 else -1

    def visit(x, depth):
        length = len(x) if isinstance(x, (list, dict, str)) else 0
        add(f"{type(x).__name__}:{depth}:{length}".encode())
        if isinstance(x, dict):
            for k in sorted(x):
                visit(k, depth + 1)
                visit(x[k], depth + 1)
        elif isinstance(x, list):
            for child in x:
                visit(child, depth + 1)
        elif isinstance(x, str):
            # Bound work per string and preserve both boundaries.
            data = (
                b"^"
                + (x if length <= 256 else x[:128] + x[-128:]).encode("utf8", "surrogatepass")
                + b"$"
            )
            for n in (1, 2, 3):
                for i in range(len(data) - n + 1):
                    add(data[i : i + n])
        elif type(x) is bool:
            add(str(x).encode())
        elif type(x) in (float, int) and len(numbers) < _SLOTS:
            numbers.append(float(max(-1e15, min(1e15, x))))

    visit(value, 0)
    norm = math.sqrt(1 + sum(v * v for v in sketch))
    return numbers + [0.0] * (_SLOTS - len(numbers)), [v / norm for v in sketch]


def encode_json_state(starts, goals, remaining, max_depth):
    """One row per example, pooled only inside the network."""
    numbers, sketches = zip(*(_channels(x) for x in [*starts, *goals]), strict=True)
    x, y = torch.tensor(numbers, device=CPU, dtype=torch.float32).chunk(2)
    u, v = torch.tensor(sketches, device=CPU, dtype=torch.float32).chunk(2)
    a, b = (z / (1 + z.square().mean(-1, keepdim=True)).sqrt() for z in (x, y))
    delta = x.unsqueeze(-1) - y.unsqueeze(-2)
    horizon = torch.zeros((len(starts), max_depth), device=CPU, dtype=torch.float32)
    horizon[:, remaining - 1] = 1
    return torch.cat(
        [
            a,
            b,
            x.asinh() / 3,
            y.asinh() / 3,
            (a.unsqueeze(-1) * b.unsqueeze(-2)).flatten(1),
            (1 / (1 + delta.abs())).flatten(1),
            (a.unsqueeze(-1) - b.unsqueeze(-2)).flatten(1),
            u,
            v,
            v - u,
            horizon,
        ],
        -1,
    )


class ApprenticeNet(nn.Module):
    def __init__(self, count, max_depth, seed=0):
        super().__init__()
        self.max_depth = max_depth
        width = 4 * _SLOTS + 3 * _SLOTS**2 + 3 * _SKETCH + max_depth
        with torch.random.fork_rng(devices=[]), torch.device(CPU):
            torch.random.default_generator.manual_seed(seed)
            self.row = nn.Sequential(
                nn.Linear(width, 160), nn.GELU(), nn.Linear(160, 96), nn.GELU()
            )
            self.body = nn.Sequential(
                nn.Linear(192, 160), nn.LayerNorm(160), nn.GELU(), nn.Linear(160, 128), nn.GELU()
            )
            self.policy = nn.Linear(128, count)
            self.value = nn.Linear(128, 1)

    def forward(self, h):
        rows = self.row(h)
        z = self.body(torch.cat([rows.mean(1), rows.amax(1)], 1))
        return self.policy(z), self.value(z).squeeze(-1)

    def state_digest(self):
        h = hashlib.sha256()
        for key, t in sorted(self.state_dict().items()):
            h.update(str((key, t.dtype, t.shape)).encode())
            h.update(t.numpy().tobytes())
        return h.hexdigest()

    def fit(self, records, epochs, seed):
        features = torch.stack(
            [encode_json_state(x, y, d, self.max_depth) for x, y, d, _, _ in records]
        )
        actions = torch.tensor([r[3] for r in records], device=CPU)
        outcomes = torch.tensor([r[4] for r in records], device=CPU, dtype=torch.float32)
        rng = torch.Generator(device=CPU).manual_seed(seed)
        # AdamW.step probes CUDA availability even with CPU-only weights.
        # The functional kernel accepts explicit CPU moments and counters.
        params = list(self.parameters())
        first = [torch.zeros_like(p) for p in params]
        second = [torch.zeros_like(p) for p in params]
        steps = [torch.zeros((), device=CPU) for _ in params]
        for epoch in range(epochs):
            lr = 0.00015 + (0.002 - 0.00015) * (1 + math.cos(math.pi * epoch / epochs)) / 2
            for ix in torch.randperm(len(records), generator=rng, device=CPU).split(128):
                logits, value = self(features[ix])
                success = outcomes[ix]
                policy = F.cross_entropy(logits, actions[ix], reduction="none")
                loss = (policy * success).sum() / success.sum().clamp(
                    min=1
                ) + F.binary_cross_entropy_with_logits(value, success)
                self.zero_grad(set_to_none=True)
                loss.backward()
                with torch.no_grad():
                    adamw(
                        params,
                        [p.grad for p in params],
                        first,
                        second,
                        [],
                        steps,
                        foreach=False,
                        fused=False,
                        amsgrad=False,
                        beta1=0.9,
                        beta2=0.999,
                        lr=lr,
                        weight_decay=0.01,
                        eps=1e-8,
                        maximize=False,
                    )
        self.eval()
