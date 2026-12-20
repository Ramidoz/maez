"""Offline, goal-blind per-handle key/value changes for frozen CPU decoders.

The decoder alone sees the request. The nerve sees each handle's recalled
consequences independently. All interventions are scoped to a single forward.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import inspect
import math
import os
from pathlib import Path
import random
import tempfile
import time

import torch
from torch import nn
from torch.nn import functional as F

if __package__:
    from . import ghost_world as gw
else:
    import ghost_world as gw

SHELL_REGISTRY = {
    "qwen3_4b": {
        "repo_id": "Qwen/Qwen3-4B-Instruct-2507",
        "revision": "cdbee75f17c01a7cc42f958dc650907174af0554",
    },
    "phi4_mini": {
        "repo_id": "microsoft/Phi-4-mini-instruct",
        "revision": "cfbefacb99257ffa30c83adab238a50856ac3083",
    },
    "qwen15b": {
        "repo_id": "Qwen/Qwen2.5-1.5B-Instruct",
        "revision": "989aa7980e4cf806f80c7fef2b1adb7bc71aa306",
    },
    "smollm17b": {
        "repo_id": "HuggingFaceTB/SmolLM2-1.7B-Instruct",
        "revision": "31b70e2e869a7173562077fd711b654946d38674",
    },
}
_FRAME = "".join(f"Option {letter}:\n" for letter in gw.SLOTS)


@dataclass(frozen=True)
class PredictionResult:
    chosen_token: str
    valid: bool
    forced_letter: str
    abc_logits: tuple[float, float, float]
    prompt_hash: str


@dataclass
class TrainResult:
    nerve: DeltaKVNerve
    history: list[dict]
    dev_accuracy: float
    weight_digest_before: str
    weight_digest_after: str
    train_seconds: float


class DeltaKVNerve(nn.Module):
    """Shared over handles. A missing moment is silent even when the mean is nonzero."""

    def __init__(
        self,
        *,
        layer_indices,
        k_dim,
        v_dim,
        feature_dim=gw.FEATURE_DIM,
        hidden_dim=32,
        r_bar=None,
        seed=0,
    ):
        super().__init__()
        self.layer_indices = tuple(layer_indices)
        if (
            not self.layer_indices
            or self.layer_indices != tuple(sorted(set(self.layer_indices)))
            or min(self.layer_indices) < 0
            or min(k_dim, v_dim, feature_dim, hidden_dim) < 1
        ):
            raise ValueError("expected increasing layer indices and positive dimensions")
        self.feature_dim, self.hidden_dim = feature_dim, hidden_dim
        self.k_dim, self.v_dim = k_dim, v_dim
        center = (
            torch.zeros(feature_dim)
            if r_bar is None
            else torch.as_tensor(r_bar, dtype=torch.float32).detach().clone()
        )
        if center.shape != (feature_dim,) or not torch.isfinite(center).all():
            raise ValueError("invalid training mean")
        self.register_buffer("r_bar", center)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            self.fc_in = nn.Linear(feature_dim, hidden_dim, bias=False)
            self.fc_out = nn.Linear(
                hidden_dim, len(self.layer_indices) * (k_dim + v_dim), bias=False
            )
            nn.init.zeros_(self.fc_out.weight)

    def forward(self, observations):
        x = torch.as_tensor(observations, dtype=self.r_bar.dtype)
        if x.shape[-1] != self.feature_dim:
            raise ValueError("unexpected observation width")
        if self.feature_dim == gw.FEATURE_DIM:
            valid = (x[..., gw.MOMENT_DIM - 1 :: gw.MOMENT_DIM] > 0).repeat_interleave(
                gw.MOMENT_DIM, -1
            )
        else:
            valid = x.ne(0).any(-1, keepdim=True)
        x = torch.where(valid, x - self.r_bar, 0.0)
        y = self.fc_out(F.silu(self.fc_in(x)))
        return y.unflatten(-1, (len(self.layer_indices), -1)).split((self.k_dim, self.v_dim), -1)

    @property
    def config(self):
        return dict(
            feature_dim=self.feature_dim,
            hidden_dim=self.hidden_dim,
            layer_indices=list(self.layer_indices),
            k_dim=self.k_dim,
            v_dim=self.v_dim,
            r_bar=self.r_bar.tolist(),
        )

    def parameter_count(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def save(self, path):
        path = Path(path)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            partial = Path(tmp.name)
        try:
            torch.save({"config": self.config, "weights": self.state_dict()}, partial)
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        data = torch.load(path, map_location="cpu", weights_only=True)
        nerve = cls(**data["config"])
        nerve.load_state_dict(data["weights"])
        return nerve.eval()


GoalBlindNerve = DeltaKVNerve


@dataclass
class _Batch:
    first_layer: int
    hidden: torch.Tensor
    kwargs: dict
    positions: torch.Tensor
    ends: torch.Tensor
    observations: torch.Tensor


def _observations(ghost, handles):
    if len(handles) != len(gw.SLOTS):
        raise ValueError("expected one handle per option")
    return torch.stack([torch.as_tensor(ghost.recall(h), dtype=torch.float32) for h in handles])


class FrozenShell:
    """One offline shell, used serially. No persistent hooks or generation cache."""

    def __init__(self, model, tokenizer, *, repo_id="custom", revision="local"):
        self.model = model.eval().requires_grad_(False)
        self.tokenizer, self.repo_id, self.revision = tokenizer, repo_id, revision
        self.layers = model.model.layers
        self.num_layers = len(self.layers)
        self.d_model = model.config.hidden_size
        attn = self.layers[0].self_attn
        if hasattr(attn, "qkv_proj"):
            self.k_dim = self.v_dim = model.config.num_key_value_heads * attn.head_dim
        else:
            self.k_dim, self.v_dim = attn.k_proj.out_features, attn.v_proj.out_features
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

    def layer_indices(self, n_inject_layers=8, top_skip_layers=2):
        if n_inject_layers < 1 or top_skip_layers < 0:
            raise ValueError("invalid injection range")
        end = max(1, self.num_layers - top_skip_layers)
        return tuple(range(max(0, end - n_inject_layers), end))

    def _encode(self, text):
        return list(self.tokenizer.encode(text, add_special_tokens=False))

    def _prompt(self, content):
        render = getattr(self.tokenizer, "apply_chat_template", None)
        if render:
            params = inspect.signature(render).parameters
            opts = {}
            if "enable_thinking" in params or any(p.kind == p.VAR_KEYWORD for p in params.values()):
                opts["enable_thinking"] = False
            content = render(
                [{"role": "user", "content": content}],
                tokenize=False,
                add_generation_prompt=True,
                **opts,
            )
        ids = self._encode(content)
        for letter, idx in self.letter_ids.items():
            if self._encode(content + letter) != ids + [idx]:
                raise ValueError(f"answer token changes at assistant boundary: {letter}")
        return content, torch.tensor(ids, dtype=torch.long)

    def _positions(self, text, ids):
        # The letter may share a token with a leading space. Check the actual
        # rendered prefix and decoded token, never search for a bare letter ID.
        if text.count(_FRAME) != 1:
            raise ValueError("ambiguous option frame")
        start = text.index(_FRAME)
        positions = []
        for letter in gw.SLOTS:
            end = start + _FRAME.index("Option " + letter + ":") + len("Option ") + 1
            prefix = self._encode(text[:end])
            if (
                ids[: len(prefix)].tolist() != prefix
                or self.tokenizer.decode(prefix[-1:]).strip() != letter
            ):
                raise ValueError(f"cannot bind option {letter} to its token")
            positions.append(len(prefix) - 1)
        return torch.tensor(positions)

    @contextmanager
    def _inject(self, nerve, observations, positions):
        if (nerve.k_dim, nerve.v_dim) != (self.k_dim, self.v_dim):
            raise ValueError("nerve dimensions do not match shell")
        dk, dv = nerve(observations)

        def add(out, delta):
            return out.scatter_add(1, positions.unsqueeze(-1).expand_as(delta), delta.to(out.dtype))

        def hook(i, part):
            def apply(module, args, out):
                if part == "k":
                    return add(out, dk[:, :, i])
                if part == "v":
                    return add(out, dv[:, :, i])
                q, k, v = out.split(
                    (module.out_features - self.k_dim - self.v_dim, self.k_dim, self.v_dim), -1
                )
                return torch.cat((q, add(k, dk[:, :, i]), add(v, dv[:, :, i])), -1)

            return apply

        handles = []
        try:
            for i, idx in enumerate(nerve.layer_indices):
                attn = self.layers[idx].self_attn
                if hasattr(attn, "qkv_proj"):
                    handles.append(attn.qkv_proj.register_forward_hook(hook(i, "qkv")))
                else:
                    handles.append(attn.k_proj.register_forward_hook(hook(i, "k")))
                    handles.append(attn.v_proj.register_forward_hook(hook(i, "v")))
            yield
        finally:
            for handle in handles:
                handle.remove()

    def _last(self, ids):
        return self.model(input_ids=ids[None], use_cache=False, logits_to_keep=1).logits[0, -1]

    def forward_abc_logits(self, world, nerve, *, ghost=None):
        text, ids = self._prompt(_FRAME + world.abc_prompt)
        obs = _observations(world.ghost if ghost is None else ghost, world.handles)
        with self._inject(nerve, obs[None], self._positions(text, ids)[None]):
            return self._last(ids), hashlib.sha256(text.encode()).hexdigest()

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
    def predict_abc(self, world, nerve, *, ghost=None):
        return self._prediction(*self.forward_abc_logits(world, nerve, ghost=ghost))

    @torch.no_grad()
    def predict_abc_witness(self, world):
        text, ids = self._prompt(gw.render_abc_witness(world) + "\n" + world.abc_prompt)
        return self._prediction(self._last(ids), hashlib.sha256(text.encode()).hexdigest())

    @torch.no_grad()
    def check_empty_silence(self, world, nerve):
        _, ids = self._prompt(_FRAME + world.abc_prompt)
        bare = self._last(ids)
        empty, _ = self.forward_abc_logits(world, nerve, ghost=gw.empty_ghost(world.ghost))
        return (bare - empty).abs().max().item()

    @torch.no_grad()
    def cache_batch(self, worlds, nerve):
        """Stop at the first injected layer, keeping Transformers' exact mask and RoPE."""
        first = nerve.layer_indices[0]
        prompts = [self._prompt(_FRAME + w.abc_prompt) for w in worlds]
        positions = torch.stack([self._positions(text, ids) for text, ids in prompts])
        seqs = [ids for text, ids in prompts]
        ends = torch.tensor([len(ids) - 1 for ids in seqs])
        # Causal attention makes right padding invisible at each decision position.
        tokens = nn.utils.rnn.pad_sequence(seqs, batch_first=True)
        observations = torch.stack([_observations(w.ghost, w.handles) for w in worlds])

        class Captured(Exception):
            pass

        def capture(module, args, kwargs):
            nonlocal batch
            batch = _Batch(first, args[0], kwargs, positions, ends, observations)
            raise Captured

        batch = None
        handle = self.layers[first].register_forward_pre_hook(capture, with_kwargs=True)
        try:
            self.model.model(input_ids=tokens, use_cache=False)
        except Captured:
            return batch
        finally:
            handle.remove()
        raise RuntimeError("first injected layer never ran")

    def cached_abc_logits(self, batch, nerve):
        if nerve.layer_indices[0] != batch.first_layer:
            raise ValueError("wrong cache boundary")
        h = batch.hidden
        with self._inject(nerve, batch.observations, batch.positions):
            for layer in self.layers[batch.first_layer :]:
                h = layer(h, **batch.kwargs)
        decision = h[torch.arange(len(batch.ends)), batch.ends]
        return self.model.get_output_embeddings()(self.model.model.norm(decision))

    @torch.no_grad()
    def perplexity_with_ghost(self, passages, nerve, ghost, handles, *, framed=True):
        """Score identical passage targets, excluding every prefix and special token."""
        obs = _observations(ghost, handles)[None]
        empty = _observations(gw.empty_ghost(ghost), handles)[None] if framed else None
        totals, count = [0.0, 0.0], 0
        for text in passages:
            passage = self._encode(text)
            if not passage:
                continue
            content = (_FRAME if framed else "") + text
            ids = self._encode(content)
            if ids[-len(passage) :] != passage:
                raise ValueError("frame and passage merged at token boundary")
            bos = getattr(self.tokenizer, "bos_token_id", None)
            with_specials = self.tokenizer.encode(content, add_special_tokens=True)
            start = [bos] if bos is not None and with_specials[0] == bos and ids[0] != bos else []
            if framed:
                positions = self._positions(content, torch.tensor(ids)) + len(start)
            else:
                if len(passage) < len(gw.SLOTS):
                    raise ValueError("need three prose tokens for raw intervention")
                positions = torch.arange(len(gw.SLOTS)) + len(start)
            tokens = torch.tensor(start + ids)[None]
            first = max(1, tokens.size(1) - len(passage))
            for i, rows in enumerate((empty, obs)):
                if rows is None:
                    z = self.model(input_ids=tokens, use_cache=False).logits
                else:
                    with self._inject(nerve, rows, positions[None]):
                        z = self.model(input_ids=tokens, use_cache=False).logits
                totals[i] += F.cross_entropy(
                    z[0, first - 1 : -1].double(), tokens[0, first:], reduction="sum"
                ).item()
            count += tokens.size(1) - first
        if not count:
            raise ValueError("no scoreable passage tokens")
        base, active = (math.exp(total / count) for total in totals)
        return dict(base_ppl=base, ghost_ppl=active, rel_change=(active - base) / base)


def train_nerve(
    shell,
    train_worlds,
    dev_worlds,
    *,
    seed=0,
    epochs=3,
    batch_size=18,
    lr=3e-3,
    hidden_dim=32,
    n_inject_layers=8,
    top_skip_layers=2,
    weight_decay=0.0,
    progress_cb=None,
) -> TrainResult:
    """Shuffle whole balanced batches. Choose the earliest best full-vocabulary dev epoch."""
    start = time.perf_counter()
    train, dev = list(train_worlds), list(dev_worlds)
    if min(batch_size, epochs) < 1 or not train or not dev:
        raise ValueError("need positive epochs and batch size, nonempty training and dev")
    for w in train:
        if not gw.verify_abc_choice_on_real_fs(w, w.abc_target):
            raise ValueError("training target failed filesystem verification")
    before = shell.weight_digest()
    center = torch.cat([_observations(w.ghost, w.handles) for w in train]).mean(0)
    nerve = DeltaKVNerve(
        layer_indices=shell.layer_indices(n_inject_layers, top_skip_layers),
        k_dim=shell.k_dim,
        v_dim=shell.v_dim,
        hidden_dim=hidden_dim,
        r_bar=center,
        seed=seed,
    )
    batches = []
    for i in range(0, len(train), batch_size):
        group = train[i : i + batch_size]
        labels = torch.tensor([gw.SLOTS.index(w.abc_target) for w in group])
        batches.append((shell.cache_batch(group, nerve), labels))
    vocab_ids = torch.tensor(shell._ids)
    optimizer = torch.optim.AdamW(nerve.parameters(), lr=lr, weight_decay=weight_decay)
    rng = random.Random(seed)
    history, best, best_accuracy = [], None, -1
    for epoch in range(1, epochs + 1):
        rng.shuffle(batches)
        total = conditional = 0.0
        for cache, labels in batches:
            optimizer.zero_grad(set_to_none=True)
            z = shell.cached_abc_logits(cache, nerve)
            loss = F.cross_entropy(z, vocab_ids[labels])
            if not torch.isfinite(loss):
                raise FloatingPointError("nonfinite full-vocabulary loss")
            total += loss.item() * len(labels)
            conditional += F.cross_entropy(z.detach()[:, vocab_ids], labels, reduction="sum").item()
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
