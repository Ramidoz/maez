"""Phase B on synthetic Phase A exports, frozen CPU matrices and detached S5 probes."""

from dataclasses import replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys

import pytest
import torch

from core.plastic import sleep_adapter_compiler as compiler
from tests import test_sleep_adapter_compiler as examples


def api():
    from core.plastic import sleep_adapter_trainer

    assert Path(sleep_adapter_trainer.__file__).resolve() == (
        Path(__file__).resolve().parents[1] / "core/plastic/sleep_adapter_trainer.py"
    )
    return sleep_adapter_trainer


SPEC = compiler.AdapterTargetSpec((37, 1), 3, 0.22)


def compile_rows(rows, spec=SPEC, seed=-17):
    data, manifest = compiler.WitnessedCorpusFirewall(examples.pins(rows)).compile(
        rows, seed=seed, target_spec=spec
    )
    assert manifest.admitted_count == len(rows), manifest.quarantined_by_reason
    return data, manifest


def blocks(architecture="qwen3"):
    rng = torch.Generator(device="cpu").manual_seed(8921)
    return [
        api().BaseBlockSpec(
            architecture, i, torch.randn(out, width, generator=rng, device="cpu") * 0.05
        )
        for i, out, width in [(1, 19, 64), (37, 23, 81)]
    ]


def build(data, manifest, **changes):
    m = api()
    options = dict(
        target_spec=SPEC,
        base_blocks=blocks(),
        train_config=m.TrainConfig(rank=3, alpha=4.25, steps=40, learning_rate=0.4),
    )
    return m.train_sleep_adapter(data, manifest, **{**options, **changes})


def reseal(receipt, **changes):
    updated = replace(receipt, **changes)
    field = (
        "manifest_sha256"
        if isinstance(receipt, compiler.AdapterCompilationManifest)
        else "receipt_sha256"
    )
    return replace(updated, **{field: updated._seal()})


def test_reject_unverified_mismatched_or_empty_handoff():
    m = api()
    data, manifest = compile_rows([examples.skill(), examples.correction()])
    other = replace(SPEC, rank_cap=5)
    for bad, receipt in [
        (data, None),
        (data.decode(), manifest),
        (bytearray(data), manifest),
        (Path("transcript.jsonl"), manifest),
        (data + b" ", manifest),
        (data, replace(manifest, seed=99)),
        (data, replace(manifest, manifest_sha256="")),
        (data, reseal(manifest, rebuild_reproducible=False)),
        (data, reseal(manifest, rebuild_reproducible=1)),
        (data, reseal(manifest, admitted_count=0)),
        (data, reseal(manifest, admitted_count=1)),
        (data, reseal(manifest, procedure_sha256="f" * 64)),
        (data, reseal(manifest, target_spec=other)),
        (data, reseal(manifest, source_atom_ids=())),
        (data, reseal(manifest, source_digests=("1" * 64, "2" * 64))),
        compile_rows([]),
        compile_rows([examples.correction()]),
    ]:
        with pytest.raises(ValueError):
            build(bad, receipt)
    with pytest.raises(ValueError):
        build(data, manifest, target_spec=None)
    with pytest.raises(ValueError):
        build(data, manifest, train_config=m.TrainConfig(rank=4))
    with pytest.raises(TypeError):
        m.train_sleep_adapter(data, manifest, base_blocks=blocks())


def test_matching_hash_alone_does_not_admit_logs_or_mislabeled_pairs():
    data, manifest = compile_rows([examples.skill(), examples.correction()])
    lines = data.splitlines(keepends=True)
    for bad in (
        b'{"role":"user","content":"private"}\n',
        b"".join(reversed(lines)),
        data.replace(b"owner_calibration", b"repair"),
        data.replace(b"skill_repair_trajectory", b"freeform_chat"),
        data.replace(b'"input":', b'"transcript":"private","input":'),
        data.replace(b'"output":', b'"output":"duplicate","output":'),
        data.replace(b'"draft":', b'"unknown":'),
        lines[0] * 2,
        data[:-1],
    ):
        with pytest.raises(ValueError):
            build(bad, reseal(manifest, dataset_sha256=sha256(bad).hexdigest()))


@pytest.mark.parametrize("case", ["nested", "stress", "sandbox", "unchanged", "atom"])
def test_resealed_handoff_must_still_match_phase_a_projections(case):
    factory = {"sandbox": examples.sandbox, "stress": examples.stressed_skill}.get(
        case, examples.skill
    )
    data, manifest = compile_rows([factory()])
    assert build(data, manifest)[1].repair_count == 1
    row = json.loads(data)
    if case == "nested":
        row["input"][0]["failures"][0]["transcript"] = "extra"
    elif case == "stress":
        row["input"][0]["failures"][0]["failed"] = 0
    elif case == "sandbox":
        row["input"]["failure"]["stdout_sha256"] = "unverified"
    elif case == "unchanged":
        row["output"] = row["input"][0]["draft"]
    else:
        manifest = reseal(manifest, source_atom_ids=("bad atom",))
    bad = (examples.wire(row) + "\n").encode()
    with pytest.raises(ValueError):
        build(bad, reseal(manifest, dataset_sha256=sha256(bad).hexdigest()))


def test_calibration_never_changes_repair_features_targets_or_factors():
    m = api()
    rows = [examples.skill(), examples.sandbox()]
    bare, a = build(*compile_rows(rows, spec=None))
    mixed, b = build(*compile_rows(rows + [examples.correction()]))
    assert a.target_spec == b.target_spec == SPEC
    assert a.repair_count == b.repair_count == 2
    assert a.owner_calibration_count == 0 and b.owner_calibration_count == 1
    assert a.dataset_sha256 != b.dataset_sha256 and bare != mixed
    for name, factor in m.inspect_gguf_lora(bare).tensors.items():
        assert torch.equal(factor, m.inspect_gguf_lora(mixed).tensors[name])


def test_invalid_base_or_config_is_refused():
    m = api()
    pair = compile_rows([examples.skill()])
    a, b = blocks()
    for broken in ([a], [a, a], [a, b, b], [a, replace(b, architecture="llama")]):
        with pytest.raises(ValueError):
            build(*pair, base_blocks=broken)
    for w in (
        torch.zeros(3, 4),
        torch.ones(3),
        torch.ones(4, 0),
        torch.ones(3, 4, device="meta"),
        torch.full((4, 8), math.inf),
    ):
        with pytest.raises(ValueError):
            build(*pair, base_blocks=[a, replace(b, weight=w)])
    for changes in (
        dict(rank=True),
        dict(rank=0),
        dict(alpha=0),
        dict(alpha=math.nan),
        dict(alpha=1e-60),
        dict(steps=0),
        dict(learning_rate=math.inf),
    ):
        with pytest.raises(ValueError):
            build(*pair, train_config=m.TrainConfig(**changes))


def task_rows(start, count):
    """Distinct failing drafts and case inputs. The correct repair depends on the operator."""
    rows = []
    for case in range(start, start + count):
        for factor, op in enumerate(("double", "triple", "quadruple"), 2):
            n = case * 10 + factor
            expected = case * factor
            attempts = []
            for ok in (False, True):
                expr = f"x * {factor}" if ok else f"x + {factor}  # {op} example_{case}"
                attempt = examples.attempt(2 * n + int(ok), expr, [3, 0])
                candidate, summary = attempt["candidate"], attempt["summary"]
                for entry in (candidate, summary):
                    entry.update(name=op, purpose=op)
                candidate["cases"] = [dict(input=case, expected=expected)]
                summary.update(
                    candidate_sha256=examples.digest(examples.wire(candidate)),
                    passed=int(ok),
                    failed=int(not ok),
                    version=1 if ok else None,
                )
                attempt["witnesses"] = [
                    examples.process(
                        case,
                        expected if ok else case + factor,
                        ok=ok,
                        expected_sha256=examples.digest(examples.wire(expected)),
                        status="matched" if ok else "mismatch",
                    )
                ]
                attempts.append(attempt)
            rows.append(examples.seal("skill_repair_trajectory", dict(attempts=attempts), f"t:{n}"))
    return rows


def score(pairs, weight):
    # Decode the signed bucket of the whole repair. No generation or target text in X.
    out, width = weight.shape
    x, y = api()._repair_batch(pairs, width, out)
    masked, _ = api()._repair_batch([dict(p, output="masked") for p in pairs], width, out)
    assert torch.equal(x, masked)
    labels = [
        int.from_bytes(sha256(p["output"].encode()).digest()[:8], "little") % (2 * out)
        for p in pairs
    ]
    assert len(set(labels)) == 3
    assert torch.cat([y, -y], 1).argmax(1).tolist() == labels
    values = x @ weight.T
    guesses = torch.cat([values, -values], 1).argmax(1)
    return (values - y).square().sum(1).mean().item(), (
        guesses == torch.tensor(labels)
    ).float().mean().item()


def test_every_update_is_projected_and_export_improves_disjoint_repairs(monkeypatch):
    m = api()
    data, manifest = compile_rows(task_rows(10, 8))
    unseen, held = compile_rows(task_rows(50, 4))
    assert set(held.source_atom_ids).isdisjoint(manifest.source_atom_ids)
    test_pairs = [json.loads(line) for line in unseen.splitlines()]
    assert {examples.wire(p["input"]) for p in test_pairs}.isdisjoint(
        examples.wire(json.loads(line)["input"]) for line in data.splitlines()
    )
    base = blocks("llama")
    original = {b.block: b.weight.clone() for b in base}
    norms = {b.block: [] for b in base}
    project = m._project

    def observe(a, b, *args, **kwargs):
        result = project(a, b, *args, **kwargs)
        assert torch.are_deterministic_algorithms_enabled() and torch.get_num_threads() == 1
        i = next(i for i, w in original.items() if w.shape == (b.shape[0], a.shape[1]))
        relative = (b.double() @ a.double()).norm() * (4.25 / 3) / original[i].double().norm()
        assert relative.item() <= SPEC.relative_norm_cap
        norms[i].append(relative.item())
        return result

    monkeypatch.setattr(m, "_project", observe)
    blob, receipt = build(data, manifest, base_blocks=base)
    assert receipt.rebuild_reproducible is True
    assert receipt.receipt_sha256 == receipt._seal()
    assert receipt.gguf_sha256 == sha256(blob).hexdigest()
    assert receipt.source_atom_ids == manifest.source_atom_ids and receipt.seed == manifest.seed
    assert receipt.max_relative_norm == pytest.approx(max(map(max, norms.values())), rel=1e-9)
    parsed = m.inspect_gguf_lora(blob)
    assert parsed.metadata["general.architecture"] == "llama"
    assert parsed.metadata["maez.procedure_sha256"] == receipt.procedure_sha256
    for block in base:
        i, w = block.block, block.weight
        assert torch.equal(w, original[i])
        assert len(norms[i]) == 2 * 40 and norms[i][:40] == norms[i][40:]
        assert SPEC.relative_norm_cap * 0.99 < max(norms[i]) < SPEC.relative_norm_cap
        name = f"blk.{i}.ffn_down.weight"
        a, b = (parsed.tensors[name + suffix] for suffix in (".lora_a", ".lora_b"))
        assert a.shape == (3, w.shape[1]) and b.shape == (w.shape[0], 3)
        delta = (b @ a) * (parsed.metadata["adapter.lora.alpha"] / 3)
        assert delta.norm() <= SPEC.relative_norm_cap * w.norm()
        frozen_loss, frozen_acc = score(test_pairs, w)
        loss, acc = score(test_pairs, w + delta)
        assert loss < frozen_loss and acc > frozen_acc and acc >= 0.75


def test_replay_mismatch_cannot_issue_a_receipt(monkeypatch):
    m = api()
    write = m.write_gguf_lora
    outputs = []

    def perturb(**kwargs):
        outputs.append(write(**kwargs))
        return outputs[-1] + (b"!" if len(outputs) > 1 else b"")

    monkeypatch.setattr(m, "write_gguf_lora", perturb)
    with pytest.raises(ValueError, match="rebuild"):
        build(*compile_rows([examples.skill()]))
    assert len(outputs) == 2


def test_bit_exact_rebuild_across_processes_and_no_cuda():
    script = """
import sys, torch
def forbidden(name):
    def fail(*args, **kwargs):
        raise AssertionError(f"unexpected CUDA call {name}")
    return fail
for name in ("_lazy_init", "init", "device_count", "current_device", "is_available",
             "manual_seed", "manual_seed_all", "get_rng_state", "_is_in_bad_fork"):
    setattr(torch.cuda, name, forbidden(name))
from tests import test_sleep_adapter_trainer as t
torch.set_num_threads(2)
assert not torch.are_deterministic_algorithms_enabled()
rng = torch.get_rng_state()
blob, receipt = t.build(*t.compile_rows(t.task_rows(10, 3) + [t.examples.correction()]))
assert torch.equal(rng, torch.get_rng_state())
assert not torch.are_deterministic_algorithms_enabled() and torch.get_num_threads() == 2
assert not torch.cuda._initialized
sys.stdout.buffer.write(receipt.to_bytes() + b"\\n" + blob)
"""

    def run(salt):
        return subprocess.run(
            [sys.executable, "-B", "-c", script],
            cwd=Path(__file__).resolve().parents[1],
            env=dict(os.environ, PYTHONHASHSEED=salt, CUDA_VISIBLE_DEVICES=""),
            stdout=subprocess.PIPE,
            timeout=45,
            check=True,
        ).stdout

    first = run("0")
    assert first == run("19873")
    receipt, blob = first.split(b"\n", 1)
    assert (
        blob.startswith(b"GGUF") and json.loads(receipt)["gguf_sha256"] == sha256(blob).hexdigest()
    )
    local, r = build(*compile_rows(task_rows(10, 3) + [examples.correction()]))
    assert blob == local and receipt == r.to_bytes()


def export_options():
    return dict(
        architecture="qwen2",
        alpha=2.5,
        factors={
            9: (torch.arange(10.0).reshape(5, 2).T, torch.arange(-3.0, 3.0).reshape(3, 2)),
            5: (torch.arange(14.0).reshape(2, 7), torch.ones(4, 2)),
        },
        dataset_sha256="d" * 64,
        manifest_sha256="a" * 64,
        procedure_sha256="b" * 64,
    )


def decode_independently(blob, options):
    """Use only struct and the GGUF v3 wire definition to check the writer."""
    pos = 0

    def unpack(fmt):
        nonlocal pos
        result = struct.unpack_from("<" + fmt, blob, pos)
        pos += struct.calcsize("<" + fmt)
        return result

    def string():
        (size,) = unpack("Q")
        return unpack(f"{size}s")[0].decode()

    assert unpack("4sIQQ") == (b"GGUF", 3, 4, 9)
    metadata = {}
    for _ in range(9):
        name = string()
        (kind,) = unpack("I")
        if kind == 9:
            assert unpack("IQ") == (4, 2)  # array of two UINT32s
            metadata[name] = unpack("II")
        elif kind == 8:
            metadata[name] = string()
        else:
            assert kind == (6 if name == "adapter.lora.alpha" else 4)
            (metadata[name],) = unpack("f" if kind == 6 else "I")
    assert metadata == {
        "general.architecture": "qwen2",
        "general.type": "adapter",
        "general.file_type": 0,
        "adapter.type": "lora",
        "adapter.lora.alpha": 2.5,
        "maez.dataset_sha256": "d" * 64,
        "maez.manifest_sha256": "a" * 64,
        "maez.procedure_sha256": "b" * 64,
        "maez.target_blocks": (5, 9),
    }
    factors = {
        f"blk.{block}.ffn_down.weight.lora_{suffix}": tensor
        for block, pair in sorted(options["factors"].items())
        for suffix, tensor in zip(("a", "b"), pair, strict=True)
    }
    infos = []
    size = 0
    for name, tensor in factors.items():
        assert string() == name
        infos.append(pos)
        assert unpack("IQQIQ") == (2, *reversed(tensor.shape), 0, size)
        size += (tensor.numel() * 4 + 31) // 32 * 32
    aligned = (pos + 31) // 32 * 32
    assert not any(blob[pos:aligned])
    assert len(blob) == aligned + size
    pos = aligned
    for tensor in factors.values():
        assert pos % 32 == 0
        assert list(unpack(f"{tensor.numel()}f")) == tensor.flatten().tolist()
        assert not any(unpack(f"{-pos % 32}s")[0])
    assert pos == len(blob)
    return metadata, factors, infos, aligned


def test_gguf_v3_layout_exact_f32_round_trip_and_disk_boundaries(tmp_path):
    m = api()
    options = export_options()
    path = tmp_path / "offline.gguf"
    blob = m.write_gguf_lora(**options, path=path)
    assert path.read_bytes() == blob
    metadata, factors, _, _ = decode_independently(blob, options)
    parsed = m.inspect_gguf_lora(blob)
    assert parsed.metadata == metadata and parsed.tensors.keys() == factors.keys()
    for name, t in parsed.tensors.items():
        assert t.dtype == torch.float32 and t.device.type == "cpu" and torch.equal(t, factors[name])
    for private in ("memory", "logs"):
        root = tmp_path / private
        root.mkdir()
        alias = tmp_path / ("alias-" + private)
        alias.symlink_to(root, target_is_directory=True)
        for folder in (root, alias):
            with pytest.raises(ValueError):
                m.write_gguf_lora(**options, path=folder / "bad.gguf")
        assert not list(root.iterdir())
    with pytest.raises(FileExistsError):
        m.write_gguf_lora(**options, path=path)


def test_gguf_refuses_an_alias_of_relocated_live_data(tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    actual = tmp_path / "live"
    actual.mkdir()
    (tmp_path / "memory").symlink_to(actual, target_is_directory=True)
    with pytest.raises(ValueError):
        api().write_gguf_lora(**export_options(), path=actual / "bad.gguf")
    assert not list(actual.iterdir())


def test_gguf_rejects_unsafe_or_ambiguous_binaries():
    m = api()
    opts = export_options()
    blob = m.write_gguf_lora(**opts)
    _, _, (first, second, third, _), start = decode_independently(blob, opts)

    def damage(offset, fmt, value):
        copy = bytearray(blob)
        struct.pack_into("<" + fmt, copy, offset, value)
        return bytes(copy)

    for bad in (
        b"GGML" + blob[4:],
        damage(4, "I", 2),
        damage(8, "Q", 2**63),
        damage(16, "Q", 8),
        damage(24, "Q", 2**64 - 1),
        blob.replace(b"adapter.type", b"general.type"),
        blob.replace(b"adapter.lora.alpha", b"adapter.lora.alphx"),
        blob.replace(b"qwen2", b"\xffwen2"),
        blob.replace(b"lora", b"xxxx", 1),
        blob.replace(b"a" * 64, b"g" * 64),
        blob.replace(b"blk.9.", b"blk.5."),
        blob.replace(b"weight.lora_b", b"weight.lora_a"),
        damage(blob.index(b"adapter.lora.alpha") + len("adapter.lora.alpha") + 4, "f", math.inf),
        damage(first, "I", 1),
        damage(first + 4, "Q", 0),
        damage(first + 12, "Q", 1),
        damage(first + 20, "I", 1),
        damage(second + 24, "Q", 0),
        damage(third + 24, "Q", 97),
        damage(first + 24, "Q", 32),
        damage(start, "f", math.nan),
        damage(start + 56, "B", 1),
        damage(start + 64, "f", math.inf),
        blob + bytes(32),
        blob + b"garbage",
    ):
        with pytest.raises(ValueError):
            m.inspect_gguf_lora(bad)
    for i in range(len(blob)):
        with pytest.raises(ValueError):
            m.inspect_gguf_lora(blob[:i])


def test_gguf_writer_checks_before_writing(tmp_path):
    m = api()
    opts = export_options()
    a, b = opts["factors"][5]
    path = tmp_path / "bad.gguf"
    for change in (
        dict(factors={}),
        dict(factors={-1: (a, b)}),
        dict(factors={1: (a, b.T)}),
        dict(factors={1: (a, b * math.inf)}),
        dict(factors={1: (a, b.double())}),
        dict(alpha=math.nan),
        dict(architecture=""),
        dict(procedure_sha256="unsealed"),
    ):
        with pytest.raises(ValueError):
            m.write_gguf_lora(**{**opts, **change}, path=path)
        assert not path.exists()


def bench():
    history = examples.baseline(4)
    history["model"] = "frozen-test-model"
    replies = {k: p["reply"] for k, p in history["probes"].items()}
    varied = dict(replies, quiet_return="hey. I was wondering how it went today.")
    gate = compiler.S5VoiceContinuityGate.from_baseline_replicates(
        history, [replies, varied], baseline_sha256=examples.digest(examples.wire(history))
    )
    return gate, replies


def test_s5_calibrated_review_can_reject_but_never_activate():
    m = api()
    blob, receipt = build(*compile_rows([examples.skill(), examples.correction()]))
    gate, clean = bench()
    collapsed = {k: "same." if not k.startswith("held-") else v for k, v in clean.items()}
    for candidate, reason in (
        (clean, None),
        (dict(clean, quiet_return="VERY LOUD AND COMPLETELY DIFFERENT!!!"), "voice_drift"),
        (dict(clean, quiet_care="my pronouns are she/her"), "gendered_self_reference"),
        (collapsed, "mode_collapse"),
        ({**clean, "held-1": "wrong"}, "base_accuracy_regression"),
        ({}, "invalid_evidence"),
    ):
        review = m.evaluate_compiled_adapter(
            blob, receipt, voice_gate=gate, candidate_replies=candidate
        )
        assert review.build_receipt == receipt
        assert review.voice_review == gate.evaluate(candidate)
        assert review.voice_review.thresholds.char_js == gate.thresholds.char_js > 0
        if reason:
            assert review.status == "REJECT" and reason in review.reasons
        else:
            assert review.status == "READY_FOR_OWNER_CONSENT" and not review.reasons
        for card in (None, {"approved": True}):
            with pytest.raises(compiler.ConsentCardRequired):
                review.activate_live(consent_card=card)


def test_voice_cannot_override_binary_receipt_or_norm_failure():
    m = api()
    blob, receipt = build(*compile_rows([examples.skill()]))
    gate, clean = bench()
    changed = bytearray(blob)
    # Replace a whole finite B entry, leaving the GGUF format and provenance intact.
    size = receipt.blocks[-1].out_features * receipt.train_config.rank * 4
    struct.pack_into("<f", changed, len(blob) - (size + 31) // 32 * 32, 10000.0)
    assert m.inspect_gguf_lora(bytes(changed))
    for payload, bad in (
        (blob, replace(receipt, seed=44)),
        (blob, replace(receipt, max_relative_norm=math.nan)),
        (blob, reseal(receipt, max_relative_norm=SPEC.relative_norm_cap + 1e-6)),
        (blob, reseal(receipt, rebuild_reproducible=False)),
        (blob, reseal(receipt, dataset_sha256="0" * 64)),
        (bytes(changed), receipt),
        (bytes(changed), reseal(receipt, gguf_sha256=sha256(changed).hexdigest())),
        (b"", reseal(receipt, gguf_sha256=sha256(b"").hexdigest())),
    ):
        result = m.evaluate_compiled_adapter(payload, bad, voice_gate=gate, candidate_replies=clean)
        assert result.voice_review.status == "READY_FOR_OWNER_CONSENT"
        assert result.status == "REJECT" and result.reasons


@pytest.mark.parametrize(
    "change",
    [
        dict(seed=44),
        dict(source_atom_ids=("other:1", "other:2")),
        dict(repair_count=2, owner_calibration_count=0),
    ],
)
def test_independent_receipt_reseal_cannot_relabel_gguf_inputs(change):
    m = api()
    blob, receipt = build(*compile_rows([examples.skill(), examples.correction()]))
    gate, clean = bench()
    result = m.evaluate_compiled_adapter(
        blob, reseal(receipt, **change), voice_gate=gate, candidate_replies=clean
    )
    assert result.status == "REJECT" and result.reasons
