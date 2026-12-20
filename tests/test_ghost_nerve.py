"""Offline ΔKV contract with real tiny Transformers attention and temporary filesystem lives."""

from contextlib import ExitStack
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import torch
from torch.nn import functional as F
from transformers import Phi3Config, Phi3ForCausalLM, Qwen2Config, Qwen2ForCausalLM

with patch.object(
    sys, "path", [str(Path(__file__).resolve().parents[1] / "core/plastic"), *sys.path]
):
    import ghost_world as gw
    import ghost_nerve as gn

FRAME = "Option A:\nOption B:\nOption C:\n"


class Bytes:
    bos_token_id = 256

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        assert not tokenize and add_generation_prompt and not enable_thinking
        return "<user>" + messages[0]["content"] + "<assistant>\n"

    def encode(self, text, *, add_special_tokens):
        return ([self.bos_token_id] if add_special_tokens else []) + list(text.encode())

    def decode(self, ids):
        return bytes(i if i < 256 else 63 for i in ids).decode(errors="replace")


def tiny(fused=False, tokenizer=None):
    config, model = (Phi3Config, Phi3ForCausalLM) if fused else (Qwen2Config, Qwen2ForCausalLM)
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(31)
        cfg = config(
            vocab_size=257,
            hidden_size=32,
            intermediate_size=48,
            num_hidden_layers=4,
            num_attention_heads=4,
            num_key_value_heads=2,
            pad_token_id=0,
            bos_token_id=256,
            eos_token_id=255,
            max_position_embeddings=4096,
        )
        return gn.FrozenShell(model(cfg), tokenizer or Bytes())


def nerve(active=True):
    n = gn.DeltaKVNerve(
        layer_indices=(1, 2), k_dim=16, v_dim=16, r_bar=torch.linspace(0, 1, 24), seed=7
    )
    if active:
        with torch.no_grad():
            n.fc_out.weight.copy_(
                torch.linspace(-0.3, 0.3, n.fc_out.weight.numel()).view_as(n.fc_out.weight)
            )
    return n


def hooks(shell):
    return [(len(m._forward_hooks), len(m._forward_pre_hooks)) for m in shell.model.modules()]


class NerveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = gw.generate_world("train", 41, 0)
        cls.other = gw.world_with_goal(cls.w, 1)

    def test_registry_dimensions_and_zero_start(self):
        self.assertIs(gn.GoalBlindNerve, gn.DeltaKVNerve)
        for key, start in (("qwen3_4b", 26), ("phi4_mini", 22)):
            self.assertEqual(len(gn.SHELL_REGISTRY[key]["revision"]), 40)
            n = gn.DeltaKVNerve(layer_indices=range(start, start + 8), k_dim=1024, v_dim=1024)
            self.assertEqual(n.parameter_count(), 525056)
            self.assertEqual(n.fc_out.weight.count_nonzero(), 0)
            for part in n(torch.ones(2, 3, 24)):
                self.assertEqual(part.shape, (2, 3, 8, 1024))
                self.assertEqual(part.count_nonzero(), 0)

    def test_masks_each_moment_and_never_centers_an_empty_handle_into_a_signal(self):
        n = nerve()
        r = torch.tensor(self.w.ghost.matrix(self.w.handles), dtype=torch.float32)
        invalid = r.clone()
        invalid[:, 5::6] = 0
        for x in (invalid, torch.zeros_like(r)):
            for part in n(x):
                self.assertEqual(part.count_nonzero(), 0)
        r[:, 5] = 0
        copied = r.clone()
        copied[:, :5] = 100
        for a, b in zip(n(r), n(copied), strict=True):
            self.assertTrue(torch.equal(a, b))
            self.assertGreater(a.abs().sum(), 0)
        for a, b in zip(n(torch.ones_like(r)), n(torch.ones_like(r).flip(0)), strict=True):
            self.assertTrue(torch.equal(a[0], b[2]))
            self.assertGreater(a[0].abs().sum(), 0)

    def test_slot_locality_and_goal_blindness(self):
        s, n = tiny(), nerve()
        r = torch.tensor(self.w.ghost.matrix(self.w.handles), dtype=torch.float32)
        other = r.clone()
        other[1:] = 0
        for a, b, c in zip(n(r), n(other), n(r.flip(0)), strict=True):
            self.assertTrue(torch.equal(a[0], b[0]))
            self.assertTrue(torch.equal(a.flip(0), c))
        calls = []

        def capture(mod, args, out):
            calls.append(args[0].detach().clone())

        with n.register_forward_hook(capture):
            for w in (self.w, self.other):
                bare = SimpleNamespace(handles=w.handles, ghost=w.ghost, abc_prompt=w.abc_prompt)
                s.predict_abc(bare, n)
        self.assertEqual(len(calls), 2)
        torch.testing.assert_close(calls[0], r[None])
        self.assertTrue(torch.equal(*calls))

    def test_actual_projection_values_and_option_binding(self):
        w, n = self.w, nerve()
        text = "<user>" + FRAME + w.abc_prompt + "<assistant>\n"
        pos = [text.index("Option " + letter + ":") + len("Option ") for letter in gw.SLOTS]
        dk, dv = n(torch.tensor(w.ghost.matrix(w.handles))[None])
        for fused in (False, True):
            s = tiny(fused)
            prior = hooks(s)
            a = s.model.model.layers[1].self_attn
            modules = [a.qkv_proj] if fused else [a.k_proj, a.v_proj]
            seen = []

            def record(m, args, out, seen=seen):
                seen.append((F.linear(args[0], m.weight, m.bias), out))

            handles = []

            def later(*args, handles=handles, modules=modules, record=record):
                handles.extend(m.register_forward_hook(record) for m in modules)

            try:
                with a.register_forward_pre_hook(later):
                    pred = s.predict_abc(w, n)
            finally:
                for h in handles:
                    h.remove()
            self.assertEqual(pred.prompt_hash, hashlib.sha256(text.encode()).hexdigest())
            self.assertEqual(s.predict_abc(gw.make_twin_world(w), n).prompt_hash, pred.prompt_hash)
            self.assertEqual(hooks(s), prior)
            self.assertEqual(len(seen), len(modules))
            base, got = (torch.cat(p, dim=-1) for p in zip(*seen, strict=True))
            if fused:
                self.assertTrue(torch.equal(base[:, :, :32], got[:, :, :32]))
            expected = base.clone()
            expected[:, pos, -32:] += torch.cat([dk[:, :, 0], dv[:, :, 0]], -1)
            torch.testing.assert_close(got, expected, atol=0, rtol=0)

    def test_empty_and_cleanup_after_exceptions_and_witness(self):
        n = nerve()
        for fused in (False, True):
            s = tiny(fused)
            initial = hooks(s)
            self.assertEqual(s.check_empty_silence(self.w, n), 0.0)
            self.assertEqual(hooks(s), initial)
            with patch.object(s.model.model.layers[2], "forward", side_effect=RuntimeError("boom")):
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    s.forward_abc_logits(self.w, n)
            self.assertEqual(hooks(s), initial)
            with patch.object(
                s, "_inject", side_effect=AssertionError("witness must bypass nerve")
            ):
                p = s.predict_abc_witness(self.w)
            text = (
                "<user>"
                + gw.render_abc_witness(self.w)
                + "\n"
                + self.w.abc_prompt
                + "<assistant>\n"
            )
            self.assertEqual(p.prompt_hash, hashlib.sha256(text.encode()).hexdigest())
            self.assertEqual(hooks(s), initial)

    def test_cached_matches_uncached_and_all_gradients(self):
        worlds = [self.w, self.other]
        for fused in (False, True):
            s, n = tiny(fused), nerve()
            initial = hooks(s)
            self.assertFalse(s.model.training)
            self.assertTrue(all(not p.requires_grad for p in s.model.parameters()))
            digest = s.weight_digest()
            cache = s.cache_batch(worlds, n)
            self.assertFalse(cache.hidden.requires_grad)
            self.assertEqual(hooks(s), initial)
            with patch.object(
                s.model.model.layers[0], "forward", side_effect=AssertionError("recache")
            ):
                z = s.cached_abc_logits(cache, n)
            full = torch.stack([s.forward_abc_logits(w, n)[0] for w in worlds])
            torch.testing.assert_close(z, full, atol=1e-5, rtol=0)
            self.assertEqual(hooks(s), initial)
            F.cross_entropy(z, torch.tensor([65, 66])).backward()
            g = n.fc_out.weight.grad.view(2, 2, 16, -1)
            self.assertTrue(torch.isfinite(g).all() and (g.abs().sum((2, 3)) > 0).all())
            self.assertGreater(n.fc_in.weight.grad.abs().sum(), 0)
            self.assertTrue(all(p.grad is None for p in s.model.parameters()))
            self.assertEqual(digest, s.weight_digest())

    def test_raw_generation_is_not_forced_choice(self):
        s = tiny()

        def bias(module, args, out):
            v = torch.zeros_like(out)
            v[..., ord("!")] = 10
            v[..., ord("C")] = 1
            return v

        with s.model.lm_head.register_forward_hook(bias):
            p = s.predict_abc(self.w, nerve())
        self.assertEqual(
            (p.chosen_token, p.valid, p.forced_letter, p.abc_logits),
            ("!", False, "C", (0.0, 0.0, 1.0)),
        )

    def test_rejects_ambiguous_option_tokens_and_bad_answer_boundaries(self):
        class Merged(Bytes):
            def encode(self, text, **kwargs):
                return super().encode(text.replace("Option B:", "Option !:"), **kwargs)

        class Ambiguous(Bytes):
            def encode(self, text, **kwargs):
                return super().encode(text.replace("<assistant>\nA", "<assistant>\na"), **kwargs)

        for tok in (Merged(), Ambiguous()):
            shell = tiny(tokenizer=tok)
            with self.assertRaises(ValueError):
                shell.predict_abc(self.w, nerve())

    def test_partial_registration_failure_also_removes_hooks(self):
        s = tiny()
        before = hooks(s)
        with patch.object(
            s.layers[2].self_attn.k_proj,
            "register_forward_hook",
            side_effect=RuntimeError("bad hook"),
        ):
            with self.assertRaisesRegex(RuntimeError, "bad hook"):
                s.forward_abc_logits(self.w, nerve())
        self.assertEqual(hooks(s), before)

    def test_atomic_checkpoint_and_failed_replacement(self):
        n = nerve()
        x = torch.randn(2, 3, 24)
        self.assertEqual(n.config, json.loads(json.dumps(n.config)))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "nerve.pt"
            n.save(p)
            with patch.object(gn.os, "replace", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    nerve(False).save(p)
            self.assertEqual(list(p.parent.iterdir()), [p])
            with patch.object(torch, "load", wraps=torch.load) as load:
                restored = gn.DeltaKVNerve.load(p)
                self.assertIs(load.call_args.kwargs["weights_only"], True)
            self.assertEqual(restored.config, n.config)
            for a, b in zip(n(x), restored(x), strict=True):
                self.assertTrue(torch.equal(a, b))

    @torch.no_grad()
    def test_perplexity_keeps_bos_targets_and_real_intervention_positions(self):
        s, n, w = tiny(), nerve(), self.w
        texts = ["Once", "A longer passage here."]
        dk, dv = n(torch.tensor(w.ghost.matrix(w.handles))[None])
        for framed in (True, False):
            measured = s.perplexity_with_ghost(texts, n, w.ghost, w.handles, framed=framed)
            for name, active in (("base_ppl", False), ("ghost_ppl", True)):
                total = 0.0
                count = 0
                for text in texts:
                    prefix = FRAME if framed else ""
                    ids = torch.tensor([s.tokenizer.encode(prefix + text, add_special_tokens=True)])
                    positions = (
                        [1 + FRAME.index("Option " + q + ":") + 7 for q in "ABC"]
                        if framed
                        else [1, 2, 3]
                    )

                    def inject(d, active=active, positions=positions):
                        def add(m, args, out):
                            new = out.clone()
                            if active:
                                new[:, positions] += d
                            return new

                        return add

                    with ExitStack() as stack:
                        for j, i in enumerate((1, 2)):
                            attn = s.model.model.layers[i].self_attn
                            stack.enter_context(
                                attn.k_proj.register_forward_hook(inject(dk[:, :, j]))
                            )
                            stack.enter_context(
                                attn.v_proj.register_forward_hook(inject(dv[:, :, j]))
                            )
                        z = s.model(input_ids=ids, use_cache=False).logits
                    first = 1 + len(prefix)
                    total += F.cross_entropy(
                        z[0, first - 1 : -1].double(), ids[0, first:], reduction="sum"
                    ).item()
                    count += len(text)
                self.assertAlmostEqual(measured[name] / math.exp(total / count), 1.0, places=6)
            self.assertNotEqual(measured["rel_change"], 0.0)
            self.assertAlmostEqual(
                measured["rel_change"], measured["ghost_ppl"] / measured["base_ppl"] - 1
            )
        with self.assertRaises(ValueError):
            s.perplexity_with_ghost([], n, w.ghost, w.handles)

    def test_verified_training_center_splits_batches_and_hash(self):
        train = gw.generate_split("train", 5, 78)
        dev = gw.generate_split("dev", 2, 79)
        dev = [
            SimpleNamespace(
                ghost=gw.empty_ghost(w.ghost),
                abc_prompt=w.abc_prompt,
                handles=w.handles,
                abc_target=w.abc_target,
            )
            for w in dev
        ]
        for fused in (False, True):
            s = tiny(fused)
            digest = s.weight_digest()
            reports = []
            with (
                patch.object(
                    gw, "verify_abc_choice_on_real_fs", wraps=gw.verify_abc_choice_on_real_fs
                ) as verify,
                patch.object(s, "cache_batch", wraps=s.cache_batch) as cache,
                patch.object(s, "cached_abc_logits", wraps=s.cached_abc_logits) as cached,
                patch.object(s, "predict_abc", wraps=s.predict_abc) as pred,
            ):
                result = gn.train_nerve(
                    s, train, dev, epochs=2, batch_size=3, progress_cb=reports.append
                )
            self.assertEqual(
                (verify.call_count, cache.call_count, cached.call_count, pred.call_count),
                (5, 2, 4, 4),
            )
            for w in train:
                verify.assert_any_call(w, w.abc_target)
            expected = torch.cat(
                [torch.tensor(w.ghost.matrix(w.handles)).float() for w in train]
            ).mean(0)
            torch.testing.assert_close(result.nerve.r_bar, expected, atol=0, rtol=0)
            self.assertEqual(result.history, reports)
            self.assertLess(reports[-1]["train_loss"], reports[0]["train_loss"])
            self.assertTrue(all(a["train_loss"] > a["train_abc_loss"] for a in reports))
            self.assertEqual(result.dev_accuracy, max(a["dev_accuracy"] for a in reports))
            self.assertEqual(result.weight_digest_before, digest)
            self.assertEqual(result.weight_digest_after, digest)
            self.assertGreater(result.nerve.fc_out.weight.abs().sum(), 0)
            self.assertTrue(all(p.grad is None for p in s.model.parameters()))

    def test_full_vocab_loss_earliest_best_and_mutation(self):
        w = self.w
        s = tiny()
        z = s.forward_abc_logits(w, nerve(False))[0]
        expected = -z.detach().log_softmax(-1)[ord(w.abc_target)].item()
        checkpoints = []

        def dev(world, nerve):
            checkpoints.append(nerve.fc_out.weight.detach().clone())
            chosen = "!" if len(checkpoints) == 1 else w.abc_target
            return gn.PredictionResult(chosen, chosen != "!", w.abc_target, (1, 0, 0), "")

        with patch.object(s, "predict_abc", side_effect=dev):
            result = gn.train_nerve(s, [w], [w], epochs=3)
        self.assertAlmostEqual(result.history[0]["train_loss"], expected, places=5)
        self.assertTrue(torch.equal(result.nerve.fc_out.weight, checkpoints[1]))
        self.assertFalse(torch.equal(checkpoints[1], checkpoints[2]))
        with patch.object(gw, "verify_abc_choice_on_real_fs", return_value=False):
            with self.assertRaisesRegex(ValueError, "verification"):
                gn.train_nerve(s, [w], [w])

        def mutate(row):
            s.model.lm_head.weight[0, 0] += 1

        with self.assertRaisesRegex(RuntimeError, "parameters changed"):
            gn.train_nerve(s, [w], [w], epochs=1, progress_cb=mutate)
