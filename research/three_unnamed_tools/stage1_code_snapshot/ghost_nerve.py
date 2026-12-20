"""Offline, replaceable Ghost → frozen causal decoder interface.

Only the shared per-handle MLP learns. The decoder sees the question, while
the MLP sees just one recalled consequence vector at a time. Targets enter
only at scoring time. Importing this module loads no HF models or tokenizers.
"""

from __future__ import annotations

import hashlib
import inspect
import math
import os
import random
import tempfile
import time
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

if __package__:
    from . import ghost_world as gw
else:
    import ghost_world as gw


SHELL_REGISTRY = {
    "qwen15b": {
        "repo_id": "Qwen/Qwen2.5-1.5B-Instruct",
        "revision": "989aa7980e4cf806f80c7fef2b1adb7bc71aa306",
    },
    "smollm17b": {
        "repo_id": "HuggingFaceTB/SmolLM2-1.7B-Instruct",
        "revision": "31b70e2e869a7173562077fd711b654946d38674",
    },
}


@dataclass(frozen=True)
class PredictionResult:
    chosen_token: str
    valid: bool
    forced_letter: str
    abc_logits: tuple[float, float, float]
    prompt_hash: str


@dataclass
class TrainResult:
    nerve: GoalBlindNerve
    history: list[dict]
    dev_accuracy: float
    weight_digest_before: str
    weight_digest_after: str
    train_seconds: float


class GoalBlindNerve(nn.Module):
    """Bias-free in both layers, so unobserved handles remain silent even after training."""

    def __init__(
        self,
        feature_dim=gw.FEATURE_DIM,
        hidden_dim=32,
        tokens_per_slot=3,
        d_model=None,
        target_rms=1.0,
        seed=0,
    ):
        super().__init__()
        if d_model is None or min(d_model, feature_dim, hidden_dim, tokens_per_slot) < 1:
            raise ValueError("positive feature, hidden, token and decoder dimensions required")
        if not math.isfinite(target_rms) or target_rms <= 0:
            raise ValueError("expected positive finite embedding RMS")
        self.feature_dim, self.hidden_dim = feature_dim, hidden_dim
        self.tokens_per_slot, self.d_model = tokens_per_slot, d_model
        self.target_rms = float(target_rms)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            self.net = nn.Sequential(
                nn.Linear(feature_dim, hidden_dim, bias=False),
                nn.SiLU(),
                nn.Linear(hidden_dim, tokens_per_slot * d_model, bias=False),
            )

    def forward(self, observations):
        x = torch.as_tensor(observations, dtype=self.net[0].weight.dtype)
        y = self.net(x).unflatten(-1, (self.tokens_per_slot, self.d_model))
        rms = torch.linalg.vector_norm(y, dim=-1, keepdim=True, dtype=torch.float64)
        rms = rms / math.sqrt(self.d_model)
        return (y / rms.masked_fill(rms == 0, 1) * self.target_rms).to(y.dtype)

    def parameter_count(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def save(self, path):
        path = Path(path)
        config = dict(
            feature_dim=self.feature_dim,
            hidden_dim=self.hidden_dim,
            tokens_per_slot=self.tokens_per_slot,
            d_model=self.d_model,
            target_rms=self.target_rms,
        )
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            partial = Path(tmp.name)
        try:
            torch.save({"config": config, "weights": self.state_dict()}, partial)
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        data = torch.load(path, map_location="cpu", weights_only=True)
        nerve = cls(**data["config"])
        nerve.load_state_dict(data["weights"])
        return nerve.eval()


class FrozenShell:
    """CPU decoder with gradients through its inputs only. Every call starts cold."""

    def __init__(self, model, tokenizer, *, repo_id="custom", revision="local"):
        self.model = model.eval().requires_grad_(False)
        self.tokenizer, self.repo_id, self.revision = tokenizer, repo_id, revision
        self.embedding = model.get_input_embeddings()
        table = self.embedding.weight
        self.d_model = table.shape[1]
        self.embed_rms = torch.linalg.vector_norm(table, dtype=torch.float64).item() / math.sqrt(
            table.numel()
        )
        self._can_slice = "logits_to_keep" in inspect.signature(model.forward).parameters
        self.letter_ids = {}
        for letter in gw.SLOTS:
            ids = self._encode(letter)
            if len(ids) != 1 or tokenizer.decode(ids) != letter:
                raise ValueError(f"not a single exact token: {letter}")
            self.letter_ids[letter] = ids[0]
        self._ids = list(self.letter_ids.values())

    @classmethod
    def from_pretrained(cls, repo_id, revision=None, local_files_only=False):
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if revision is None:
            revision = next(
                (r["revision"] for r in SHELL_REGISTRY.values() if r["repo_id"] == repo_id), None
            )
        kwargs = dict(revision=revision, local_files_only=local_files_only, trust_remote_code=False)
        tokenizer = AutoTokenizer.from_pretrained(repo_id, **kwargs)
        model = AutoModelForCausalLM.from_pretrained(
            repo_id, **kwargs, dtype=torch.float32, use_safetensors=True
        )
        return cls(model, tokenizer, repo_id=repo_id, revision=revision)

    def weight_digest(self) -> str:
        digest = hashlib.sha256()
        for p in self.model.parameters():
            digest.update(p.detach().contiguous().reshape(-1).view(torch.uint8).numpy())
        return digest.hexdigest()

    def _encode(self, text):
        return list(self.tokenizer.encode(text, add_special_tokens=False))

    def _logits(self, embeds, count):
        # Both pinned decoders can skip the large vocabulary projection on unused rows.
        kwargs = {"logits_to_keep": count} if self._can_slice else {}
        out = self.model(inputs_embeds=embeds.unsqueeze(0), use_cache=False, **kwargs)
        return out.logits[0, -count:]

    def _memory(self, nerve, ghost, handles):
        if len(handles) != len(gw.SLOTS):
            raise ValueError("expected one handle per slot")
        return [nerve(ghost.recall(h)).to(self.embedding.weight.dtype) for h in handles]

    def _decision(self, text, memory):
        # The marker never reaches the tokenizer. Each memory occupies an exact
        # boundary, even if a tokenizer would merge the adjacent whitespace.
        render = getattr(self.tokenizer, "apply_chat_template", None)
        if render is not None:
            text = render(
                [{"role": "user", "content": text}], tokenize=False, add_generation_prompt=True
            )
        parts = text.split("\0")
        if len(parts) != len(memory) + 1:
            raise ValueError("ambiguous memory positions")
        suffix = self._encode(parts[-1])
        for letter, idx in self.letter_ids.items():
            if self._encode(parts[-1] + letter) != suffix + [idx]:
                raise ValueError(f"answer token changes at assistant boundary: {letter}")
        chunks = []
        for part, slot in zip(parts[:-1], memory, strict=True):
            chunks.extend(
                (self.embedding(torch.tensor(self._encode(part), dtype=torch.long)), slot)
            )
        chunks.append(self.embedding(torch.tensor(suffix, dtype=torch.long)))
        digest = hashlib.sha256("".join(parts).encode()).hexdigest()
        return self._logits(torch.cat(chunks), 1)[0], digest

    def forward_abc_logits(self, world, nerve, *, ghost=None) -> tuple[torch.Tensor, str]:
        memory = self._memory(nerve, world.ghost if ghost is None else ghost, world.handles)
        prefix = "".join(f"Option {letter}: \0\n" for letter in gw.SLOTS)
        return self._decision(prefix + world.abc_prompt, memory)

    def _prediction(self, logits, prompt_hash):
        if not torch.isfinite(logits).all():
            raise FloatingPointError("nonfinite decoder logits")
        chosen = self.tokenizer.decode([logits.argmax().item()])
        abc = logits[self._ids]
        return PredictionResult(
            chosen,
            chosen in gw.SLOTS,
            gw.SLOTS[abc.argmax().item()],
            tuple(abc.tolist()),
            prompt_hash,
        )

    @torch.no_grad()
    def predict_abc(self, world, nerve, *, ghost=None) -> PredictionResult:
        return self._prediction(*self.forward_abc_logits(world, nerve, ghost=ghost))

    @torch.no_grad()
    def predict_abc_witness(self, world) -> PredictionResult:
        text = gw.render_abc_witness(world) + "\n" + world.abc_prompt
        return self._prediction(*self._decision(text, []))

    @torch.no_grad()
    def perplexity_with_ghost(self, passages: list[str], nerve, ghost, handles) -> dict:
        """Same targets in both arms: passage tokens 1..end given token 0, no BOS."""
        memory = torch.cat(self._memory(nerve, ghost, handles))
        sums, count = [0.0, 0.0], 0
        for text in passages:
            ids = torch.tensor(self._encode(text), dtype=torch.long)
            n = len(ids) - 1
            if n < 1:
                continue
            context = self.embedding(ids[:-1])
            for i, x in enumerate((context, torch.cat((memory, context)))):
                z = self._logits(x, n)
                sums[i] += F.cross_entropy(z.double(), ids[1:], reduction="sum").item()
            count += n
        if not count:
            raise ValueError("no scoreable passage tokens")
        base, augmented = (math.exp(total / count) for total in sums)
        return dict(base_ppl=base, ghost_ppl=augmented, rel_change=(augmented - base) / base)


def train_nerve(
    shell,
    train_worlds,
    dev_worlds,
    *,
    epochs=4,
    lr=3e-3,
    seed=0,
    tokens_per_slot=3,
    hidden_dim=32,
    weight_decay=0.0,
    progress_cb=None,
) -> TrainResult:
    """Fit full-vocabulary CE, report conditional CE, retain the earliest best raw dev accuracy."""
    start = time.perf_counter()
    train, dev = list(train_worlds), list(dev_worlds)
    if epochs < 1 or not train or not dev:
        raise ValueError("need positive epochs and nonempty training and development sets")
    for w in train:
        if not gw.verify_abc_choice_on_real_fs(w, w.abc_target):
            raise ValueError("training target failed filesystem verification")

    before = shell.weight_digest()
    nerve = GoalBlindNerve(
        hidden_dim=hidden_dim,
        tokens_per_slot=tokens_per_slot,
        d_model=shell.d_model,
        target_rms=shell.embed_rms,
        seed=seed,
    )
    optimizer = torch.optim.AdamW(nerve.parameters(), lr=lr, weight_decay=weight_decay)
    rng = random.Random(seed)
    history, best, best_accuracy = [], None, -1
    for epoch in range(1, epochs + 1):
        rng.shuffle(train)
        total = conditional = 0.0
        for w in train:
            optimizer.zero_grad(set_to_none=True)
            z, _ = shell.forward_abc_logits(w, nerve)
            loss = F.cross_entropy(z, torch.tensor(shell.letter_ids[w.abc_target]))
            if not torch.isfinite(loss):
                raise FloatingPointError("nonfinite full-vocabulary loss")
            total += loss.item()
            conditional -= (
                z.detach()[shell._ids].log_softmax(0)[gw.SLOTS.index(w.abc_target)].item()
            )
            loss.backward()
            optimizer.step()

        predictions = [shell.predict_abc(w, nerve) for w in dev]
        correct = sum(
            p.valid and p.chosen_token == w.abc_target
            for p, w in zip(predictions, dev, strict=True)
        )
        forced = sum(p.forced_letter == w.abc_target for p, w in zip(predictions, dev, strict=True))
        accuracy = correct / len(dev)
        if accuracy > best_accuracy:
            best, best_accuracy = deepcopy(nerve.state_dict()), accuracy
        row = dict(
            epoch=epoch,
            train_loss=total / len(train),
            train_abc_loss=conditional / len(train),
            dev_accuracy=accuracy,
            dev_forced_accuracy=forced / len(dev),
            dev_valid_rate=sum(p.valid for p in predictions) / len(dev),
        )
        history.append(row)
        if progress_cb is not None:
            progress_cb(row.copy())
    after = shell.weight_digest()
    if before != after:
        raise RuntimeError("frozen decoder parameters changed")
    nerve.load_state_dict(best)
    nerve.zero_grad(set_to_none=True)
    return TrainResult(
        nerve.eval(), history, best_accuracy, before, after, time.perf_counter() - start
    )
