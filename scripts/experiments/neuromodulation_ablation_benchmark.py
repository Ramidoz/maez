"""Honest Phase 3b Pass 2 Continuous Neuromodulation Ablation & Live-4090 Wire Probe.

Part A — Controlled 3-Seed Continuous Gaussian Contextual Bandit Ablation (CPU):
  Evaluates the v3 continuous 40-D neuromodulator on chronological held-out
  episodes where two continuous hidden regimes inside `z_body` favor distinct
  continuous temperatures (`0.05` vs `0.95`), comparing:
  1. `static_default`: fixed caller baseline (`0.35`)
  2. `best_constant_learned`: single best fixed temperature learned from training data
  3. `scalars_only_no_z`: same-capacity v3 continuous network trained WITHOUT `z_body`
  4. `z_zeroed`: intact trained continuous controller with `z_body` zeroed at eval
  5. `z_shuffled`: intact trained continuous controller with `z_body` shuffled at eval
  6. `neuromod_continuous_full`: intact 40-D continuous controller

  Clearly labeled as a controlled synthetic-regime mechanism proof (NOT live Qwen
  task performance — real live proof accumulates in `continuous_decisions` / `continuous_outcomes`).

Part B — Live RTX 4090 Qwen3.8-27B Multi-Knob Wire Parity Probe (port 8080):
  Sends identical planner prompts (ZERO English body-feel lines injected) across
  3 continuous `(temperature, top_p, min_p)` tuples directly to `llama-server`:
  - Verifies wire-level parity (ONLY authorized sampling knobs differ).
  - Reports real latency, `finish_reason`, format validity, and reply diversity honestly.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import urllib.request

import numpy as np

from core.plastic.neuromodulator import (
    LiveNeuromodulator,
    build_pre_call_state,
)


def _generate_continuous_stream(seed: int, n_train: int = 260, n_eval: int = 120):
    rng = np.random.default_rng(seed)

    def _make(count: int):
        out = []
        for _ in range(count):
            regime = int(rng.choice([0, 1], p=[0.60, 0.40]))
            z = rng.normal(0.0, 0.30, size=16).astype(np.float32)
            z[0:6] += 1.8 if regime == 1 else -1.8
            target_t = 0.95 if regime == 1 else 0.05
            st = build_pre_call_state(
                surface="tool_planner",
                z_body=z,
                surprise=float(np.clip(1.0 + 0.3 * regime + rng.normal(0.0, 0.6), 0.0, 4.5)),
                strain=float(np.clip(0.35 + rng.normal(0.0, 0.15), 0.0, 1.0)),
                gpu_temp_c=float(np.clip(44.0 + rng.normal(0.0, 6.0), 32.0, 76.0)),
                gpu_temp_limit_c=84.0,
                gpu_util_pct=20.0,
                gpu_vram_ratio=0.81,
                gpu_power_w=85.0,
                gpu_power_limit_w=450.0,
                input_chars=int(np.clip(1200 + rng.normal(0.0, 400), 200, 6000)),
                gpu_valid=True,
            )
            out.append((target_t, st))
        return out

    return _make(n_train), _make(n_eval)


def _expected_p_ok(temp: float, target_t: float) -> float:
    return float(max(0.05, min(0.95, 0.95 - abs(float(temp) - float(target_t)))))


def run_part_a_ablation(seeds: tuple[int, ...] = (11, 29, 47)) -> dict:
    per_seed = []
    base_t = 0.35
    for seed in seeds:
        train_eps, eval_eps = _generate_continuous_stream(seed)
        tr_rng = np.random.default_rng(seed + 500)
        ev_rng = np.random.default_rng(seed + 1000)

        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            nm_full = LiveNeuromodulator(
                state_dir=Path(td1), seed=seed, lr=3e-3, control_prob=0.0, max_kl=0.01
            )
            nm_noz = LiveNeuromodulator(
                state_dir=Path(td2), seed=seed, lr=3e-3, control_prob=0.0, max_kl=0.01
            )

            seen_temps: list[tuple[float, int]] = []
            for idx, (target_t, st) in enumerate(train_eps):
                dec = nm_full.begin_episode(
                    state=st, base_temperature=base_t, base_max_iters=5, allow_active=True
                )
                ok = 1 if tr_rng.random() < _expected_p_ok(dec.transmitted_temperature, target_t) else 0
                seen_temps.append((dec.transmitted_temperature, ok))
                nm_full.finish_episode(
                    episode_id=dec.episode_id,
                    ended_mono_ns=dec.started_mono_ns + (idx + 1) * 5_000_000,
                    tool_total=1,
                    tool_succeeded=ok,
                    tool_failed=1 - ok,
                    latency_ms=35.0,
                )

                # Same-capacity no-z continuous controller
                v_noz = st.vector.copy()
                v_noz[0:16] = 0.0
                st_noz = type(st)(surface=st.surface, vector=v_noz, valid=st.valid)
                dec_noz = nm_noz.begin_episode(
                    state=st_noz, base_temperature=base_t, base_max_iters=5, allow_active=True
                )
                ok_noz = 1 if tr_rng.random() < _expected_p_ok(dec_noz.transmitted_temperature, target_t) else 0
                nm_noz.finish_episode(
                    episode_id=dec_noz.episode_id,
                    ended_mono_ns=dec_noz.started_mono_ns + (idx + 1) * 5_000_000,
                    tool_total=1,
                    tool_succeeded=ok_noz,
                    tool_failed=1 - ok_noz,
                    latency_ms=35.0,
                )

            # Estimate best constant strictly from OBSERVED training outcomes (binned grid),
            # never peeking at true oracle targets!
            grid = np.linspace(0.0, 1.5, 16)
            best_const_t = base_t
            best_const_score = -1.0
            for c in grid:
                near = [ok_i for t_i, ok_i in seen_temps if abs(t_i - float(c)) <= 0.15]
                if len(near) >= 3:
                    sc = float(np.mean(near))
                    if sc > best_const_score:
                        best_const_score = sc
                        best_const_t = float(c)

            z_pool = [st.vector[0:16].copy() for _, st in eval_eps]
            shuf_idx = ev_rng.permutation(len(eval_eps))

            scores: dict[str, list[float]] = {
                "static_default": [],
                "best_constant_learned": [],
                "scalars_only_no_z": [],
                "z_zeroed": [],
                "z_shuffled": [],
                "neuromod_continuous_full": [],
            }
            for i, (target_t, st) in enumerate(eval_eps):
                scores["static_default"].append(_expected_p_ok(base_t, target_t))
                scores["best_constant_learned"].append(_expected_p_ok(float(best_const_t), target_t))

                v_zero = st.vector.copy()
                v_zero[0:16] = 0.0
                st_zero = type(st)(surface=st.surface, vector=v_zero, valid=st.valid)
                t_noz = nm_noz.mean_controls(st_zero, base_temperature=base_t)[0]
                t_zero = nm_full.mean_controls(st_zero, base_temperature=base_t)[0]
                scores["scalars_only_no_z"].append(_expected_p_ok(t_noz, target_t))
                scores["z_zeroed"].append(_expected_p_ok(t_zero, target_t))

                v_shuf = st.vector.copy()
                v_shuf[0:16] = z_pool[int(shuf_idx[i])]
                st_shuf = type(st)(surface=st.surface, vector=v_shuf, valid=st.valid)
                t_shuf = nm_full.mean_controls(st_shuf, base_temperature=base_t)[0]
                scores["z_shuffled"].append(_expected_p_ok(t_shuf, target_t))

                t_full = nm_full.mean_controls(st, base_temperature=base_t)[0]
                scores["neuromod_continuous_full"].append(_expected_p_ok(t_full, target_t))

            per_seed.append(
                {
                    "seed": seed,
                    "best_constant_temp": round(float(best_const_t), 3),
                    "expected_success": {k: round(float(np.mean(v)), 4) for k, v in scores.items()},
                }
            )

    summary = {}
    for k in per_seed[0]["expected_success"]:
        vals = [row["expected_success"][k] for row in per_seed]
        summary[k] = {
            "mean": round(float(np.mean(vals)), 4),
            "std": round(float(np.std(vals)), 4),
        }
    return {
        "caveat": (
            "Controlled synthetic-regime continuous-bandit diagnostic over 260 episodes "
            "(hidden target temperature planted inside z_body). Under conservative KL<=0.01 "
            "and initial sigma=0.12, continuous learning moves slowly and may not outperform "
            "a constant baseline within 260 episodes — inspect summary_expected_success and "
            "per_seed directly. Live Qwen benefit remains unmeasured until real episodes accumulate."
        ),
        "n_seeds": len(seeds),
        "n_train_per_seed": 260,
        "n_eval_per_seed": 120,
        "summary_expected_success": summary,
        "per_seed": per_seed,
    }


def run_part_b_live_qwen_wire_probe() -> dict:
    """Real live-4090 Qwen3.8-27B multi-knob (temperature, top_p, min_p) wire parity probe."""
    url = "http://127.0.0.1:8080/v1/chat/completions"
    knobs = [
        {"temperature": 0.05, "top_p": 0.80, "min_p": 0.12},
        {"temperature": 0.15, "top_p": 0.95, "min_p": 0.05},
        {"temperature": 0.75, "top_p": 0.98, "min_p": 0.02},
    ]
    base_messages = [
        {
            "role": "system",
            "content": "You are Maez planning tool use. For the tool step emit ONE TOOL_CALL line or DONE.",
        },
        {
            "role": "user",
            "content": (
                "User asks: 'Why did latency spike earlier — could it be thermals, memory pressure, or a stuck job?' "
                "Available tools: run_shell, read_file, body_probe. "
                "Emit ONE line: TOOL_CALL: {\"action\":\"<name>\",\"params\":{...}} or DONE."
            ),
        },
    ]
    payloads = []
    outputs = []
    for idx, k in enumerate(knobs):
        payload = {
            "model": "qwen38-27b",
            "messages": base_messages,
            "temperature": k["temperature"],
            "top_p": k["top_p"],
            "min_p": k["min_p"],
            "max_tokens": 128,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        payloads.append(payload)
        t0 = time.perf_counter()
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            dt_ms = (time.perf_counter() - t0) * 1000.0
            choice = body["choices"][0]
            text = (choice["message"].get("content") or "").strip()
            finish = str(choice.get("finish_reason") or "")
            outputs.append(
                {
                    "sample": idx,
                    "knobs": k,
                    "latency_ms": round(dt_ms, 1),
                    "finish_reason": finish,
                    "valid_format": text.startswith("TOOL_CALL:") or text.upper() == "DONE",
                    "reply_preview": text[:140],
                }
            )
        except Exception as exc:
            outputs.append({"sample": idx, "knobs": k, "error": repr(exc)})

    wire_only_knobs = all(
        {k: v for k, v in p.items() if k not in ("temperature", "top_p", "min_p")}
        == {k: v for k, v in payloads[0].items() if k not in ("temperature", "top_p", "min_p")}
        for p in payloads[1:]
    )
    return {
        "server_url": url,
        "wire_parity_only_sampling_knobs_differ": wire_only_knobs,
        "english_body_feel_injected": False,
        "unique_replies_across_3_points": len(
            {o.get("reply_preview", "") for o in outputs if "reply_preview" in o}
        ),
        "samples": outputs,
    }


def main() -> None:
    report = {
        "generated_at": time.time(),
        "part_a_continuous_ablation": run_part_a_ablation(),
        "part_b_live_qwen_wire_probe": run_part_b_live_qwen_wire_probe(),
    }
    out_path = Path("/home/rohit/maez/memory/plastic/neuromodulation_ablation_latest.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
