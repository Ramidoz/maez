"""Offline, rebuildable Layer 2 sleep adapters (DNS §8 Ruling 6).

Use train_sleep_adapter on the trusted Phase A handoff and frozen CPU down
projections. The seal detects corruption. As in Phase A, the producer must
retain the original witnesses, manifest and base under separate custody.

The experiment combines witnessed repair supervision (Liu et al.,
arXiv:2611.39784) with sparse, rank- and norm-bounded MLP edits (Wu et al.,
arXiv:2612.35479). It fits a hashed repair task per projection. Neither
language-model improvement nor ownership of the detached S5 replies can be
inferred from that task. No model loading, generation or live authority.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import struct
from typing import NamedTuple

import numpy as np
import torch

from core.infra import paths
from core.plastic import sleep_adapter_compiler as compiler
from core.plastic.sleep_adapter_compiler import (
    AdapterCompilationManifest,
    AdapterTargetSpec,
    ConsentCardRequired,
    S5VoiceContinuityGate,
    VoiceReview,
)


def _check(ok, reason="invalid GGUF LoRA"):
    if not ok:
        raise ValueError(reason)


def _f32(value):
    _check(
        type(value) in (int, float) and 0 < value <= torch.finfo(torch.float32).max,
        "expected positive F32",
    )
    (rounded,) = struct.unpack("<f", struct.pack("<f", value))
    _check(rounded > 0, "F32 underflow")
    return rounded


def _matrix(t):
    _check(
        isinstance(t, torch.Tensor)
        and t.device.type == "cpu"
        and t.layout == torch.strided
        and t.dtype == torch.float32
        and t.ndim == 2
        and t.numel()
        and torch.isfinite(t).all(),
        "expected a finite, nonempty CPU F32 matrix",
    )


def _raw(t):
    # GGUF reverses the dimension list, not the payload. Hash a contiguous
    # little-endian base directly, without making a second model-sized copy.
    values = t.detach().resolve_neg().contiguous().numpy().astype("<f4", copy=False)
    return memoryview(values).cast("B")


# ggml/docs/gguf.md and llama.cpp convert_lora_to_gguf.py. This is a closed
# v3 profile for F32 ffn_down pairs, with no general-purpose model reader.
_U32, _FLOAT32, _STRING, _ARRAY = 4, 6, 8, 9
_HEADER = struct.Struct("<4sIQQ")
_INFO = struct.Struct("<IQQIQ")
_TYPES = {
    "general.architecture": _STRING,
    "general.type": _STRING,
    "adapter.type": _STRING,
    "adapter.lora.alpha": _FLOAT32,
    "general.file_type": _U32,
    "maez.dataset_sha256": _STRING,
    "maez.manifest_sha256": _STRING,
    "maez.procedure_sha256": _STRING,
    "maez.target_blocks": _ARRAY,
}


class GGUFLoRA(NamedTuple):
    metadata: dict
    tensors: dict[str, torch.Tensor]


def _validate_metadata(meta):
    blocks = meta["maez.target_blocks"]
    arch = meta["general.architecture"]
    _check(
        type(arch) is str
        and re.fullmatch(r"[a-zA-Z0-9_.-]+", arch)
        and meta["general.type"] == "adapter"
        and meta["adapter.type"] == "lora"
        and meta["general.file_type"] == 0
        and all(
            compiler._hash(meta[f"maez.{k}_sha256"]) for k in ("dataset", "manifest", "procedure")
        )
        and blocks
        and all(type(i) is int and 0 <= i < 2**32 for i in blocks)
        and blocks == tuple(sorted(set(blocks)))
    )
    _f32(meta["adapter.lora.alpha"])


def _names(block):
    prefix = f"blk.{block}.ffn_down.weight"
    return prefix + ".lora_a", prefix + ".lora_b"


def _string(text):
    raw = text.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _pad(buffer):
    buffer.extend(bytes(-len(buffer) % 32))


def _save(path, blob):
    requested = Path(path)
    parent = requested.parent.resolve()
    private = (paths.memory_dir(), paths.logs_dir())
    if {"memory", "logs"}.intersection(requested.parts + parent.parts) or any(
        parent.is_relative_to(root.resolve()) for root in private
    ):
        raise ValueError("cannot export to memory or logs")
    # Exclusive creation also refuses an existing hard link or final symlink.
    with (parent / requested.name).open("xb") as f:
        f.write(blob)


def write_gguf_lora(
    *,
    architecture: str,
    alpha: float,
    factors: Mapping[int, tuple[torch.Tensor, torch.Tensor]],
    dataset_sha256: str,
    manifest_sha256: str,
    procedure_sha256: str,
    path: Path | None = None,
) -> bytes:
    """Serialize A[rank,in] and B[out,rank] by block. Optionally create a fresh file."""
    _check(isinstance(factors, Mapping) and all(type(i) is int for i in factors))
    blocks = tuple(sorted(factors))
    meta = {
        "general.architecture": architecture,
        "general.type": "adapter",
        "adapter.type": "lora",
        "adapter.lora.alpha": _f32(alpha),
        "general.file_type": 0,
        "maez.dataset_sha256": dataset_sha256,
        "maez.manifest_sha256": manifest_sha256,
        "maez.procedure_sha256": procedure_sha256,
        "maez.target_blocks": blocks,
    }
    _validate_metadata(meta)
    header = bytearray(_HEADER.pack(b"GGUF", 3, 2 * len(blocks), len(meta)))
    for key, kind in _TYPES.items():
        header += _string(key) + struct.pack("<I", kind)
        if kind == _STRING:
            header += _string(meta[key])
        elif kind == _ARRAY:
            header += struct.pack(f"<IQ{len(blocks)}I", _U32, len(blocks), *blocks)
        else:
            header += struct.pack("<f" if kind == _FLOAT32 else "<I", meta[key])

    data = bytearray()
    for i in blocks:
        a, b = factors[i]
        _matrix(a)
        _matrix(b)
        _check(a.shape[0] == b.shape[1], "LoRA rank mismatch")
        for name, tensor in zip(_names(i), (a, b), strict=True):
            rows, cols = tensor.shape
            header += _string(name) + _INFO.pack(2, cols, rows, 0, len(data))
            data += _raw(tensor)
            _pad(data)
    _pad(header)
    blob = bytes(header + data)
    if path is not None:
        _save(path, blob)
    return blob


class _Reader:
    """Advance only after a bounds check, including for untrusted uint64 lengths."""

    def __init__(self, blob):
        self.data = memoryview(blob)
        self.pos = 0

    def take(self, size):
        end = self.pos + size
        _check(end <= len(self.data), "truncated GGUF")
        part = self.data[self.pos : end]
        self.pos = end
        return part

    def unpack(self, fmt):
        return fmt.unpack(self.take(fmt.size))

    def number(self, fmt):
        return self.unpack(struct.Struct("<" + fmt))[0]

    def string(self):
        return bytes(self.take(self.number("Q"))).decode("utf-8")

    def align(self):
        _check(not any(self.take(-self.pos % 32)), "invalid GGUF padding")


def inspect_gguf_lora(blob: bytes) -> GGUFLoRA:
    """Parse the entire canonical v3 profile and reconstruct independent CPU matrices."""
    _check(type(blob) is bytes)
    r = _Reader(blob)
    magic, version, count, n_kv = r.unpack(_HEADER)
    _check(magic == b"GGUF" and version == 3 and n_kv == len(_TYPES) and count > 0)
    meta = {}
    for _ in range(n_kv):
        key, kind = r.string(), r.number("I")
        _check(key not in meta and _TYPES.get(key) == kind)
        if kind == _STRING:
            meta[key] = r.string()
        elif kind == _ARRAY:
            elem, n = r.number("I"), r.number("Q")
            _check(elem == _U32 and 2 * n == count)
            raw = r.take(4 * n)
            meta[key] = struct.unpack(f"<{n}I", raw)
        else:
            meta[key] = r.number("f" if kind == _FLOAT32 else "I")
    _validate_metadata(meta)

    infos = []
    size = 0
    for i in meta["maez.target_blocks"]:
        for name in _names(i):
            _check(r.string() == name)
            ndim, cols, rows, dtype, offset = r.unpack(_INFO)
            _check(ndim == 2 and cols and rows and dtype == 0 and offset == size)
            infos.append((name, rows, cols))
            size += (rows * cols * 4 + 31) // 32 * 32
        _check(infos[-2][1] == infos[-1][2], "LoRA rank mismatch")
    r.align()
    _check(r.pos + size == len(blob), "GGUF payload length mismatch")
    tensors = {}
    for name, rows, cols in infos:
        raw = r.take(4 * rows * cols)
        values = np.frombuffer(raw, dtype="<f4").astype(np.float32, copy=True)
        _check(np.isfinite(values).all(), "nonfinite GGUF tensor")
        tensors[name] = torch.from_numpy(values.reshape(rows, cols))
        r.align()
    return GGUFLoRA(meta, tensors)


@dataclass(frozen=True)
class BaseBlockSpec:
    """A detached ffn_down weight in PyTorch [out_features, in_features] order."""

    architecture: str
    block: int
    weight: torch.Tensor

    def __post_init__(self):
        _check(type(self.block) is int and 0 <= self.block < 2**32, "invalid block")
        _check(compiler._text(self.architecture), "invalid architecture")
        _matrix(self.weight)


@dataclass(frozen=True)
class TrainConfig:
    rank: int = 1
    alpha: float = 1.0
    steps: int = 40
    learning_rate: float = 0.4

    def __post_init__(self):
        _check(
            compiler._positive(self.rank) and compiler._positive(self.steps), "invalid rank/steps"
        )
        # Project with exactly the scale that will survive serialization.
        object.__setattr__(self, "alpha", _f32(self.alpha))
        object.__setattr__(self, "learning_rate", _f32(self.learning_rate))


@dataclass(frozen=True)
class BlockReceipt:
    block: int
    in_features: int
    out_features: int
    base_sha256: str
    base_norm: float
    max_relative_norm: float
    final_relative_norm: float


@dataclass(frozen=True)
class AdapterBuildReceipt:
    """Private rebuild inputs by reference and evidence from the two matching runs."""

    dataset_sha256: str
    manifest_sha256: str
    procedure_sha256: str
    seed: int
    source_atom_ids: tuple[str, ...]
    target_spec: AdapterTargetSpec
    architecture: str
    train_config: TrainConfig
    repair_count: int
    owner_calibration_count: int
    blocks: tuple[BlockReceipt, ...]
    max_relative_norm: float
    gguf_sha256: str
    rebuild_reproducible: bool = False
    receipt_sha256: str = ""

    def to_bytes(self) -> bytes:
        return compiler._wire(asdict(self)).encode()

    def _seal(self) -> str:
        return sha256(replace(self, receipt_sha256="").to_bytes()).hexdigest()


def _keys(value, *keys):
    return type(value) is dict and value.keys() == set(keys)


def _skill_failure(f):
    # Phase A emits either a failed case or a failed stress batch.
    if type(f) is not dict:
        return False
    if "seed" in f:
        hashes = ("first_counterexample_input_sha256", "generator_sha256", "invariant_sha256")
        return (
            _keys(f, "seed", "count", "failed", *hashes)
            and type(f["seed"]) is int
            and -(2**63) <= f["seed"] < 2**63
            and type(f["count"]) is type(f["failed"]) is int
            and 0 < f["failed"] <= f["count"] <= 128
            and all(compiler._hash(f[k]) for k in hashes)
        )
    hashes = ("input_sha256", "expected_sha256", "stdout_sha256", "stderr_sha256")
    return (
        _keys(f, "status", "returncode", *hashes)
        and type(f["returncode"]) is int
        and f["status"] in ("mismatch", "invalid_output", "execution_failed")
        and all(compiler._hash(f[k]) for k in hashes)
    )


def _valid_pair(row):
    """Recognize only the closed Phase A projections. Never interpret a draft as code."""
    if not _keys(row, "input", "output", "partition", "provenance", "source_sha256"):
        return False
    x, y = row["input"], row["output"]
    if row["partition"] == "owner_calibration":
        return (
            row["provenance"] == "owner_correction_calibration"
            and _keys(x, "cue_sha256", "operation")
            and compiler._hash(x["cue_sha256"])
            and x["operation"] in ("confirm", "rebind")
            and _keys(y, "kind", "target_sha256")
            and compiler._hash(y["target_sha256"])
            and y["kind"] in ("month", "day", "range", "memory", "episode", "entity")
        )
    if row["partition"] != "repair" or not compiler._text(y):
        return False
    if row["provenance"] == "sandbox_witness_repair":
        return (
            _keys(x, "draft", "failure")
            and compiler._text(x["draft"])
            and x["draft"] != y
            and _keys(x["failure"], "verdict", "assertion_reason_digest", "stdout_sha256")
            and x["failure"]["verdict"] == "failed_red"
            and compiler.sandbox._is_digest(x["failure"]["assertion_reason_digest"])
            and compiler._hash(x["failure"]["stdout_sha256"])
        )
    return (
        row["provenance"] == "skill_repair_trajectory"
        and type(x) is list
        and x
        and all(
            _keys(attempt, "draft", "failures")
            and compiler._text(attempt["draft"])
            and attempt["draft"] != y
            and type(attempt["failures"]) is list
            and attempt["failures"]
            and all(map(_skill_failure, attempt["failures"]))
            for attempt in x
        )
    )


def _handoff(data, manifest, spec):
    _check(
        type(data) is bytes
        and data
        and type(manifest) is AdapterCompilationManifest
        and type(spec) is AdapterTargetSpec
        and (manifest.target_spec is None or manifest.target_spec == spec)
        and manifest.compiler_version == compiler._VERSION
        and manifest.procedure_sha256 == compiler._PROCEDURE
        and manifest.rebuild_reproducible is True
        and compiler._positive(manifest.admitted_count)
        and type(manifest.seed) is int
        and -(2**63) <= manifest.seed < 2**63
        and manifest.dataset_sha256 == sha256(data).hexdigest()
        and manifest.manifest_sha256 == manifest._seal(),
        "invalid Phase A handoff",
    )
    sources, atoms = manifest.source_digests, manifest.source_atom_ids
    lines = data.splitlines(keepends=True)
    _check(
        type(sources) is type(atoms) is tuple
        and len(lines) == manifest.admitted_count == len(sources) == len(atoms)
        and all(map(compiler._hash, sources))
        and sources == tuple(sorted(set(sources)))
        and all(compiler._text(a) and re.fullmatch(r"[\w.:-]{1,128}", a) for a in atoms)
        and len(set(atoms)) == len(atoms),
        "invalid Phase A source inventory",
    )
    # Phase A seals a sorted inventory but emits JSONL in seeded source order.
    order = sorted(sources, key=lambda d: compiler._digest([manifest.seed, d]))
    repairs = []
    repair_hash = sha256()
    for line, witness in zip(lines, order, strict=True):
        row = json.loads(line)
        _check(
            _valid_pair(row)
            and row["source_sha256"] == witness
            and line == compiler._wire(row).encode() + b"\n",
            "unexpected Phase A projection",
        )
        if row["partition"] == "repair":
            repairs.append(row)
            repair_hash.update(line)
    _check(repairs, "no admitted repairs")
    return repairs, repair_hash.hexdigest()


def _bucket(text, size):
    return int.from_bytes(sha256(text.encode()).digest()[:8], "little") % (2 * size)


def _repair_batch(pairs, width, out):
    """Unit token sketches of failed drafts -> signed buckets of the witnessed fixes.

    As with recall_ranker.text_to_sketch_12, use stable signed hashing. Keep
    punctuation (operators matter here) and omit all witness IDs and digests.
    """
    inputs = []
    targets = []
    for pair in pairs:
        x = [0.0] * width
        drafts = pair["input"]
        for attempt in drafts if isinstance(drafts, list) else [drafts]:
            for token in re.findall(r"\w+|[^\w\s]", attempt["draft"]):
                k = _bucket(token, width)
                x[k % width] += 1.0 if k < width else -1.0
        y = [0.0] * out
        k = _bucket(pair["output"], out)
        y[k % out] = 1.0 if k < out else -1.0
        inputs.append(x)
        targets.append(y)
    features = torch.tensor(inputs, dtype=torch.float32, device="cpu")
    labels = torch.tensor(targets, dtype=torch.float32, device="cpu")
    return torch.nn.functional.normalize(features), labels


def _relative_norm(a, b, scale, base_norm):
    # B = QR. Orthogonal Q preserves ||R A||_F, so even at model widths
    # we need only rank x in_features scratch, never a dense model-sized BA.
    r = torch.linalg.qr(b.double(), mode="r").R
    ratio = (r @ a.double()).norm().item() * scale / base_norm
    _check(math.isfinite(ratio), "nonfinite update")
    return ratio


def _project(a, b, scale, base_norm, cap):
    relative = _relative_norm(a, b, scale, base_norm)
    if relative >= cap:
        # Leave room for F32 rounding and remeasure the actual stored factors.
        b.mul_((cap / relative) * (1 - 1e-5))
        relative = _relative_norm(a, b, scale, base_norm)
        _check(relative < cap, "projection outside norm budget")
    return relative


def _fit_block(block, pairs, seed, config, cap):
    w = block.weight.detach()
    out, width = w.shape
    base_norm = w.norm(dtype=torch.float64).item()
    _check(0 < base_norm < math.inf, "invalid frozen base norm")
    rank = config.rank
    scale = config.alpha / rank
    _check(rank <= min(width, out), "rank exceeds matrix dimensions")
    x, y = _repair_batch(pairs, width, out)
    residual = x @ w.T - y
    # Initialize A in a random sketch of the frozen loss gradient. B=0
    # starts at the exact base even for very small norm budgets.
    rng = torch.Generator(device="cpu").manual_seed(seed)
    probe = torch.randn(out, rank, generator=rng, dtype=torch.float32, device="cpu")
    a = torch.linalg.qr(x.T @ (residual @ probe)).Q.T
    b = torch.zeros(out, rank, dtype=torch.float32, device="cpu")
    peak = 0.0
    # Full-batch SGD on 1/2 mean ||W x + scale B A x - y||².
    # Both gradients use the pre-step factors. The base stays frozen.
    for _ in range(config.steps):
        h = x @ a.T
        grad = (residual + (h @ b.T) * scale) * (scale / len(pairs))
        da = (grad @ b).T @ x
        db = grad.T @ h
        a.add_(da, alpha=-config.learning_rate)
        b.add_(db, alpha=-config.learning_rate)
        # Rebalance without changing the product. If A.T = QR then
        # BA = (B R.T) Q.T. A cannot grow unbounded as B is clipped.
        q, r = torch.linalg.qr(a.T)
        a, b = q.T, b @ r.T
        relative = _project(a, b, scale, base_norm, cap)
        peak = max(peak, relative)
    record = BlockReceipt(
        block.block, width, out, sha256(_raw(w)).hexdigest(), base_norm, peak, relative
    )
    return (a, b), record


@contextmanager
def _deterministic_cpu():
    """Run serially in an offline process. Restore the caller's Torch settings."""
    threads = torch.get_num_threads()
    mode = torch.get_deterministic_debug_mode()
    try:
        torch.set_num_threads(1)
        torch.use_deterministic_algorithms(True)
        with torch.no_grad(), torch.autocast("cpu", enabled=False):
            yield
    finally:
        torch.use_deterministic_algorithms(mode != 0, warn_only=mode == 1)
        torch.set_num_threads(threads)


_PROCEDURE = compiler._digest(
    [
        "sleep_adapter_trainer.v1",
        sha256(Path(__file__).read_bytes()).hexdigest(),
        compiler._PROCEDURE,
        torch.__version__,
        np.__version__,
    ]
)


def _procedure(receipt):
    """Bind the complete rebuild recipe in both GGUF and receipt, before sealing outputs."""
    return compiler._digest(
        [
            _PROCEDURE,
            receipt.seed,
            receipt.source_atom_ids,
            receipt.repair_count,
            receipt.owner_calibration_count,
            receipt.architecture,
            asdict(receipt.target_spec),
            asdict(receipt.train_config),
            [
                (r.block, r.in_features, r.out_features, r.base_sha256, r.base_norm)
                for r in receipt.blocks
            ],
        ]
    )


def _build(blocks, pairs, repair_sha256, manifest, spec, config):
    factors = {}
    records = []
    for block in blocks:
        # For a repair-only dataset this is manifest.dataset_sha256. With
        # calibration present use the digest of the identical repair subsequence.
        seed = int(compiler._digest([manifest.seed, repair_sha256, block.block])[:16], 16)
        factors[block.block], record = _fit_block(
            block, pairs, seed, config, spec.relative_norm_cap
        )
        records.append(record)
    records.sort(key=lambda r: r.block)
    receipt = AdapterBuildReceipt(
        dataset_sha256=manifest.dataset_sha256,
        manifest_sha256=manifest.manifest_sha256,
        procedure_sha256="",
        seed=manifest.seed,
        source_atom_ids=manifest.source_atom_ids,
        target_spec=spec,
        architecture=blocks[0].architecture,
        train_config=config,
        repair_count=len(pairs),
        owner_calibration_count=manifest.admitted_count - len(pairs),
        blocks=tuple(records),
        max_relative_norm=max(r.max_relative_norm for r in records),
        gguf_sha256="",
    )
    procedure = _procedure(receipt)
    blob = write_gguf_lora(
        architecture=receipt.architecture,
        alpha=config.alpha,
        factors=factors,
        dataset_sha256=manifest.dataset_sha256,
        manifest_sha256=manifest.manifest_sha256,
        procedure_sha256=procedure,
    )
    return blob, replace(receipt, procedure_sha256=procedure, gguf_sha256=sha256(blob).hexdigest())


def train_sleep_adapter(
    dataset_bytes: bytes,
    manifest: AdapterCompilationManifest,
    *,
    target_spec: AdapterTargetSpec,
    base_blocks: Sequence[BaseBlockSpec],
    train_config: TrainConfig = TrainConfig(),
) -> tuple[bytes, AdapterBuildReceipt]:
    """Fit twice from scratch. Release a sealed receipt only after exact replay."""
    pairs, repair_sha256 = _handoff(dataset_bytes, manifest, target_spec)
    _check(
        type(train_config) is TrainConfig and train_config.rank <= target_spec.rank_cap,
        "rank outside target specification",
    )
    blocks = tuple(base_blocks)
    _check(
        len(blocks) == len(target_spec.target_mlp_blocks)
        and all(type(b) is BaseBlockSpec for b in blocks)
        and {b.block for b in blocks} == set(target_spec.target_mlp_blocks)
        and len({b.architecture for b in blocks}) == 1,
        "expected exactly the targeted blocks of one architecture",
    )
    with _deterministic_cpu():
        args = (pairs, repair_sha256, manifest, target_spec, train_config)
        blob, receipt = _build(blocks, *args)
        # Replay in a dataset-seeded schedule. Block-local generators must
        # make both the factors and receipt independent of traversal order.
        order = sorted(
            blocks,
            key=lambda b: compiler._digest([manifest.seed, manifest.dataset_sha256, b.block]),
        )
        replay, other = _build(order, *args)
        _check(
            blob == replay and receipt.to_bytes() == other.to_bytes(), "adapter rebuild mismatch"
        )
    receipt = replace(receipt, rebuild_reproducible=True)
    return blob, replace(receipt, receipt_sha256=receipt._seal())


@dataclass(frozen=True)
class AdapterReviewBundle:
    status: str
    build_receipt: AdapterBuildReceipt
    voice_review: VoiceReview
    reasons: tuple[str, ...]

    def activate_live(self, *, consent_card=None):
        raise ConsentCardRequired("consent_card_required: offline trainer cannot activate adapters")


def _build_failure(blob, receipt):
    """Verify the envelope, then remeasure the exported deltas against sealed base norms."""
    if (
        type(receipt) is not AdapterBuildReceipt
        or receipt.rebuild_reproducible is not True
        or receipt.receipt_sha256 != receipt._seal()
    ):
        return "invalid_build_receipt"
    if type(blob) is not bytes or receipt.gguf_sha256 != sha256(blob).hexdigest():
        return "gguf_digest_mismatch"
    spec, config = receipt.target_spec, receipt.train_config
    if type(spec) is not AdapterTargetSpec or type(config) is not TrainConfig:
        return "invalid_build_receipt"
    blocks = tuple(sorted(spec.target_mlp_blocks))
    if (
        config.rank > spec.rank_cap
        or receipt.repair_count <= 0
        or receipt.owner_calibration_count < 0
        or receipt.repair_count + receipt.owner_calibration_count != len(receipt.source_atom_ids)
        or tuple(r.block for r in receipt.blocks) != blocks
        or receipt.procedure_sha256 != _procedure(receipt)
    ):
        return "invalid_build_receipt"
    if not 0 <= receipt.max_relative_norm <= spec.relative_norm_cap or (
        receipt.max_relative_norm != max(r.max_relative_norm for r in receipt.blocks)
    ):
        return "invalid_relative_norm"
    try:
        meta, tensors = inspect_gguf_lora(blob)
    except ValueError:
        return "invalid_gguf"
    if (
        meta["maez.manifest_sha256"] != receipt.manifest_sha256
        or meta["maez.dataset_sha256"] != receipt.dataset_sha256
        or meta["maez.procedure_sha256"] != receipt.procedure_sha256
        or meta["maez.target_blocks"] != blocks
        or meta["general.architecture"] != receipt.architecture
        or meta["adapter.lora.alpha"] != config.alpha
    ):
        return "gguf_provenance_mismatch"
    with _deterministic_cpu():
        for record in receipt.blocks:
            a, b = (tensors[name] for name in _names(record.block))
            if (
                a.shape != (config.rank, record.in_features)
                or b.shape != (record.out_features, config.rank)
                or not compiler._hash(record.base_sha256)
                or not 0 < record.base_norm < math.inf
            ):
                return "invalid_block_receipt"
            norm = _relative_norm(a, b, config.alpha / config.rank, record.base_norm)
            if not (
                0 <= norm <= spec.relative_norm_cap
                and math.isclose(norm, record.final_relative_norm, rel_tol=1e-12)
                and record.final_relative_norm
                <= record.max_relative_norm
                <= receipt.max_relative_norm
            ):
                return "invalid_relative_norm"
    return None


def evaluate_compiled_adapter(
    blob: bytes,
    build_receipt: AdapterBuildReceipt,
    *,
    voice_gate: S5VoiceContinuityGate,
    candidate_replies: Mapping[str, str],
) -> AdapterReviewBundle:
    """Offline canary only (Decisions 19–21, 32, ADRs 0020–0022, 0037).

    Supply a Phase A gate, optionally calibrated with from_baseline_replicates.
    The caller owns candidate provenance and holdout isolation. The preflight
    can reject or request owner review. It cannot issue an identity verdict.
    """
    _check(type(voice_gate) is S5VoiceContinuityGate, "expected a Phase A voice gate")
    voice = voice_gate.evaluate(candidate_replies)
    try:
        failure = _build_failure(blob, build_receipt)
    except (ValueError, TypeError, AttributeError, OverflowError):
        failure = "invalid_build_receipt"
    reasons = ((failure,) if failure else ()) + voice.reasons
    status = "REJECT" if reasons else voice.status
    return AdapterReviewBundle(status, build_receipt, voice, reasons)
