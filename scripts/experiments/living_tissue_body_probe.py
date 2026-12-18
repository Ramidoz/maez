"""Real desktop body -> Living Tissue v3 -> bridge_proto1 -> offline Qwen 4B (CPU only).

Run, and only like this:

    CUDA_VISIBLE_DEVICES="" taskset -c 16-31 .venv/bin/python -B \\
        scripts/experiments/living_tissue_body_probe.py

The tissue is handed nothing but an anonymous float vector and the real
monotonic ``dt``. The channel ledger is used only AFTER the run, to decode what
happened. Writes only under ``research/living_tissue_body/``. No daemon, no
service, no live ``memory/``, no GPU: Qwen 4B is loaded by the verified b9596
CPU bridge in this process and the run refuses to continue if a CUDA backend
is mapped.

Arc: quiet watching -> a mild CPU pulse on a few already-allowed cores ->
quiet recovery -> rest (Svapna -> Sushupti) -> isolated ``python -I -B``
reload and bit-exact continuation -> one real episode through the bridge.

Experiment constants (budgets, not perception; see the report's audit table):
tick period, phase lengths, pulse worker count, rest length, replay length and
the anchor seed.
"""

from __future__ import annotations

import copy
import json
import multiprocessing as mp
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
PLASTIC = ROOT / "core" / "plastic"
OUT = ROOT / "research" / "living_tissue_body"
sys.path.insert(0, str(PLASTIC))
try:
    import body_stream
    import bridge_proto1
    import living_tissue
finally:
    sys.path.pop(0)

TICK_SECONDS = 0.25
PHASES = (("quiet", 40.0), ("pulse", 25.0), ("recovery", 35.0))
PULSE_WORKERS = 4
REST_SECONDS = 20.0
REPLAY_TICKS = 16
SEED = 0
CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
import numpy as np
import living_tissue as lt
tissue = lt.LivingTissue.load(sys.argv[2])
replay = np.load(sys.argv[3])
for values, dt in zip(replay["values"], replay["dt"]):
    tissue.observe(values, float(dt))
tissue.save(sys.argv[4])
heavy = sorted(m for m in sys.modules if m.split(".")[0] in ("torch", "core", "llama_cpp", "requests"))
print(heavy)
"""


def _burn(cpu, stop):
    """Pure-CPU busy work on one already-allowed core until told to stop."""
    os.sched_setaffinity(0, {cpu})
    x = 1.0
    while not stop.is_set():
        for _ in range(200_000):
            x = x * 1.0000001 + 1e-9
    return x


def _finite(value):
    value = np.asarray(value, dtype=np.float64)
    return [None if not np.isfinite(v) else float(v) for v in value.ravel()]


def _clean(obj):
    """JSON without NaN/inf: non-finite numbers become null."""
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return _clean(obj.tolist())
    if isinstance(obj, (np.floating, float)):
        return float(obj) if np.isfinite(obj) else None
    if isinstance(obj, np.integer):
        return int(obj)
    return obj


def _health(tissue):
    bad = []
    for name in tissue._ARRAYS:
        value = np.asarray(getattr(tissue, name), dtype=np.float64)
        if name in ("level", "lo", "hi"):
            value = value[~np.isnan(value)]
        if not np.isfinite(value).all():
            bad.append(name)
    tau = tissue.time_constants()
    return dict(
        non_finite_fields=bad,
        tau_min=float(tau.min()),
        tau_max=float(tau.max()),
        agni=float(tissue.agni),
        ama=float(tissue.ama),
        intake=float(tissue.intake),
        concepts=tissue.concepts(),
        trials=[tuple(int(v) for v in p) for p in tissue.trial_pair if p[0] >= 0],
    )


class Life:
    """The experimenter's loop. Holds the ledger; hands the tissue only numbers."""

    def __init__(self):
        self.stream = body_stream.BodyStream()
        self.tissue = living_tissue.LivingTissue(self.stream.n, seed=SEED)
        self.last_event = self.stream.stamp
        self.rows = []
        self.failure = None
        self.next_tick = time.monotonic()

    def _pace(self):
        self.next_tick += TICK_SECONDS
        time.sleep(max(0.0, self.next_tick - time.monotonic()))

    def wake_tick(self, phase):
        self._pace()
        values, _ = self.stream.sample()
        dt = self.stream.stamp - self.last_event  # real time since the tissue last lived
        self.last_event = self.stream.stamp
        started = time.perf_counter()
        self.tissue.observe(values, dt)
        t = self.tissue
        not_yet, gone = t.absence()
        self.rows.append(
            dict(
                phase=phase,
                dt=dt,
                values=values,
                err=t.err.copy(),
                present=t.present.copy(),
                tau=t.time_constants(),
                not_yet=not_yet,
                gone=gone,
                agni=t.agni,
                ama=t.ama,
                intake=t.intake,
                gunas=t.gunas.copy(),
                sf=t.sf,
                ss=t.ss,
                trials=int((t.trial_pair[:, 0] >= 0).sum()),
                trial_pairs=t.trial_pair.copy(),
                concepts=t.grown,
                compute_s=time.perf_counter() - started,
            )
        )
        return values, dt

    def waking(self, phase, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.wake_tick(phase)

    def pulse(self, seconds):
        allowed = sorted(os.sched_getaffinity(0))
        cores = allowed[-PULSE_WORKERS:]
        ctx = mp.get_context("fork")
        stop = ctx.Event()
        started = []
        try:
            for cpu in cores:
                worker = ctx.Process(target=_burn, args=(cpu, stop))
                worker.start()
                started.append(worker)  # recorded before the next start can fail
            self.waking("pulse", seconds)
        finally:
            stop.set()
            for worker in started:
                worker.join()
        return cores

    def rest(self, seconds):
        log = []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._pace()
            now = time.monotonic()
            dt = now - self.last_event
            self.last_event = now
            regime = self.tissue.rest(dt)
            t = self.tissue
            log.append(
                dict(
                    regime=regime,
                    dt=dt,
                    agni=t.agni,
                    ama=t.ama,
                    intake=t.intake,
                    dream_gain=t.last_dream_gain,
                    passes=t.passes,
                    gunas=t.gunas.tolist(),
                )
            )
        return log


def reload_check(tissue, rows, stamp):
    """Save, reload in an isolated interpreter, continue both on real recorded ticks."""
    ckpt = OUT / f"tissue-rested-{stamp}.npz"
    tissue.save(ckpt)
    lived = [r for r in rows if r["phase"] == "recovery"][-REPLAY_TICKS:]
    replay = OUT / f"replay-{stamp}.npz"
    np.savez(replay, values=np.stack([r["values"] for r in lived]), dt=[r["dt"] for r in lived])
    child_out, parent_out = OUT / f"reload-child-{stamp}.npz", OUT / f"reload-parent-{stamp}.npz"
    env = {"PATH": "/usr/bin:/bin", "CUDA_VISIBLE_DEVICES": ""}
    run = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            CHILD,
            str(PLASTIC),
            str(ckpt),
            str(replay),
            str(child_out),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    twin = living_tissue.LivingTissue.load(ckpt)
    reload_diff = _max_diff(tissue, twin)
    with np.load(replay) as data:
        for values, dt in zip(data["values"], data["dt"], strict=True):
            twin.observe(values, float(dt))
    twin.save(parent_out)
    with np.load(child_out) as a, np.load(parent_out) as b:
        diffs = {name: _array_diff(a[name], b[name]) for name in a.files}
    for path in (replay, child_out, parent_out):
        path.unlink()
    return dict(
        checkpoint=ckpt.name,
        reload_max_abs_diff=reload_diff,
        continuation_fields=len(diffs),
        continuation_max_abs_diff=max(diffs.values()),
        replayed_real_ticks=len(lived),
        child_heavy_modules=run.stdout.strip(),
    )


def _array_diff(a, b):
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    if a.shape != b.shape or not np.array_equal(np.isnan(a), np.isnan(b)):
        return float("inf")
    both = ~np.isnan(a)
    return float(np.abs(a[both] - b[both]).max()) if both.any() else 0.0


def _max_diff(x, y):
    names = x._SCALARS + x._ARRAYS
    return max(_array_diff(getattr(x, n), getattr(y, n)) for n in names)


def _decode_tokens(m, tokens):
    piece = m.lib.llama_token_to_piece
    from native_bridge import B, I, P  # noqa: PLC0415 - leaf import beside the bridge

    piece.restype = I
    piece.argtypes = [P, I, P, I, I, B]
    import ctypes as ct  # noqa: PLC0415

    out = []
    for tok in tokens:
        length = -piece(m.vocab, int(tok), None, 0, 0, False)
        buf = ct.create_string_buffer(max(length, 1))
        if length > 0:
            piece(m.vocab, int(tok), buf, length, 0, False)
        out.append(buf.raw[: max(length, 0)].decode(errors="replace"))
    return out


def bridge_episode(life):
    """Wake on one real tick, emit that episode, let offline Qwen 4B hear it, echo back."""
    life.wake_tick("bridge")
    tissue = life.tissue
    episode = tissue.emit_experience_ingredients()
    sys.path.insert(0, str(PLASTIC))
    try:
        import native_bridge  # noqa: PLC0415 - loaded only now, CPU-only, offline
    finally:
        sys.path.pop(0)
    with native_bridge.NativeBridge("4b") as m:
        maps = Path("/proc/self/maps").read_text()
        if m.backend != "CPU" or "libggml-cuda" in maps:
            raise RuntimeError("CPU isolation failed")
        width = episode.rows.shape[1]
        ids = np.random.default_rng(SEED).choice(m.vocab_size, size=2 * width, replace=False)
        translator = bridge_proto1.Translator(m.token_rows(ids))
        heard = translator.evoke(m, "?", episode, "embd")
        zero = np.zeros(width)
        silent = translator.evoke(
            m, "?", bridge_proto1.ExperienceIngredients(zero, zero, zero), "embd"
        )
        plain = m.probe("?")
        top = np.argsort(heard.logits)[::-1][:5]
        result = dict(
            backend=m.backend,
            cuda_mapped=False,
            model=native_bridge.FILES["4b"],
            ingredient_shape=list(episode.rows.shape),
            anchor_ids_seed=SEED,
            hidden_shift_vs_silent=float(np.linalg.norm(heard.hidden - silent.hidden)),
            hidden_shift_silent_vs_plain=float(np.linalg.norm(silent.hidden - plain.hidden)),
            hidden_norm=float(np.linalg.norm(heard.hidden)),
            logit_shift_vs_silent=float(np.linalg.norm(heard.logits - silent.logits)),
            top_tokens=top.tolist(),
            top_pieces=_decode_tokens(m, top),
            silent_top_pieces=_decode_tokens(m, np.argsort(silent.logits)[::-1][:5]),
        )
    belief, echo_before = tissue.echo_belief(), tissue.witness()["echo"]
    fast_before = tissue.fast_weights()
    tissue.receive_bridge_echo(heard)
    result.update(
        echo_witness_moved=tissue.witness()["echo"] - echo_before,
        echo_belief_shift=float(np.linalg.norm(tissue.echo_belief() - belief)),
        echo_fast_weight_change=float(np.abs(tissue.fast_weights() - fast_before).max()),
        restraint_trace_norm=float(np.linalg.norm(tissue.restraint_trace())),
        echo_scale=float(tissue.echo_scale),
    )
    return result


def decode(life, cores, rest_log, health):
    """Everything below uses the ledger. None of it was ever shown to the tissue."""
    stream, tissue, rows = (
        life.stream,
        life.tissue,
        [r for r in life.rows if r["phase"] in dict(PHASES)],
    )
    n = stream.n
    label = [
        f"{ch.path}" + (f" [{ch.row}#{ch.column}]" if ch.row or ch.column else "")
        for ch in stream.ledger
    ]
    values = np.stack([r["values"] for r in rows])
    err = np.stack([r["err"][:n] for r in rows])
    present = np.stack([r["present"][:n] for r in rows]) > 0
    phase = np.array([r["phase"] for r in rows])
    dts = np.array([r["dt"] for r in rows])
    final_tau = tissue.time_constants()
    tau = [r for r in rows if r["phase"] == "recovery"][-1]["tau"]  # awake, before rest/bridge
    birth_tau = living_tissue.TAU_BIRTH_TICKS * tissue.birth

    arrivals = present.sum(axis=0)
    # cumulative counters: never decreased between arrivals and rose at least once
    steps = []
    for i in range(n):
        seen = values[:, i][np.isfinite(values[:, i])]
        steps.append(np.diff(seen))
    counter = np.array([len(s) > 0 and (s >= 0).all() and (s > 0).any() for s in steps])
    changed = np.array([len(s) > 0 and (s != 0).any() for s in steps])
    constant = (arrivals > 1) & ~changed

    def mean_abs(mask_rows, i):
        m = mask_rows & present[:, i]
        return float(np.abs(err[m, i]).mean()) if m.any() else float("nan")

    by_phase = {}
    for name, _ in PHASES:
        sel = phase == name
        block = [r for r in rows if r["phase"] == name]
        by_phase[name] = dict(
            ticks=int(sel.sum()),
            mean_abs_surprise_all=float(
                np.nanmean(np.where(present[sel], np.abs(err[sel]), np.nan))
            ),
            intake_mean=float(np.mean([r["intake"] for r in block])),
            intake_end=float(block[-1]["intake"]),
            agni_end=float(block[-1]["agni"]),
            ama_end=float(block[-1]["ama"]),
            gunas_mean=np.mean([r["gunas"] for r in block], axis=0).tolist(),
            not_yet_channels_mean=float(np.mean([(r["not_yet"] > 0).sum() for r in block])),
            gone_channels_mean=float(np.mean([(r["gone"] > 0).sum() for r in block])),
            trials_end=block[-1]["trials"],
            concepts_end=block[-1]["concepts"],
            compute_ms_median=float(np.median([r["compute_s"] for r in block]) * 1e3),
        )
    quiet, pulse, recovery = (phase == p for p, _ in PHASES)
    ripple = []
    for i in range(n):
        q, p, r = mean_abs(quiet, i), mean_abs(pulse, i), mean_abs(recovery, i)
        ripple.append((p - q, q, p, r, i))
    rippled = sorted((x for x in ripple if np.isfinite(x[0])), reverse=True)

    def named(i):
        return dict(channel=int(i), kernel=label[i], arrivals=int(arrivals[i]), tau_s=float(tau[i]))

    live = np.flatnonzero(changed)
    order = live[np.argsort(tau[live])]
    # POST-HOC (chosen after run 1 showed whole-phase means hide a step's onset):
    # 12 ticks = 3 s after each switch, 40 ticks = 10 s at the end of each phase.
    idx = {name: np.flatnonzero(phase == name) for name, _ in PHASES}
    spans = dict(
        late_quiet=idx["quiet"][-40:],
        pulse_onset=idx["pulse"][:12],
        late_pulse=idx["pulse"][-40:],
        pulse_offset=idx["recovery"][:12],
        late_recovery=idx["recovery"][-40:],
    )

    def peak(span, i):
        m = present[span, i]
        return float(np.abs(err[span[m], i]).max()) if m.any() else float("nan")

    windows = {
        name: dict(
            mean_abs_surprise=float(np.nanmean(np.where(present[span], np.abs(err[span]), np.nan))),
            intake=float(np.mean([rows[k]["intake"] for k in span])),
            gunas=np.mean([rows[k]["gunas"] for k in span], axis=0).tolist(),
            changing_channels_peak_above_late_quiet=int(
                sum(peak(span, i) > peak(spans["late_quiet"], i) for i in live)
            ),
        )
        for name, span in spans.items()
    }
    pairs = [{tuple(int(v) for v in p) for p in r["trial_pairs"] if p[0] >= 0} for r in rows]
    ever = set().union(*pairs)
    final_pairs = pairs[-1]
    turnover = dict(
        distinct_trials=len(ever),
        left_without_admission=len(ever - final_pairs - set(tissue.concepts())),
        first_full_tick=next((k for k, x in enumerate(pairs) if len(x) == tissue.k), None),
        pool_size=tissue.k,
    )
    files = {
        path: dict(reads=r, failures=f, mean_cost_ms=None if c is None else c * 1e3)
        for path, (r, f, c) in stream.files().items()
    }
    not_yet_frac = np.mean([r["not_yet"] > 0 for r in rows], axis=0)
    gone_frac = np.mean([r["gone"] > 0 for r in rows], axis=0)
    level, horizon = tissue.ji()
    near = [i for i in np.argsort(horizon) if np.isfinite(horizon[i])][:8]
    return dict(
        channels=dict(
            discovered=stream.discovered,
            handed_to_tissue=n,
            budget=body_stream.CHANNEL_BUDGET,
            by_kernel_object={
                g: sum(ch.group == g for ch in stream.ledger)
                for g in sorted({ch.group for ch in stream.ledger})
            },
            ever_arrived=int((arrivals > 0).sum()),
            never_arrived=[label[i] for i in np.flatnonzero(arrivals == 0)],
            constant_whole_run=int(constant.sum()),
            changed=int(changed.sum()),
            cumulative_counters=int(counter.sum()),
        ),
        dt=dict(
            ticks=len(dts),
            min=float(dts.min()),
            median=float(np.median(dts)),
            p95=float(np.percentile(dts, 95)),
            max=float(dts.max()),
            birth=float(tissue.birth),
        ),
        sampler=dict(duty_used=stream.duty_used(), errors=stream.errors(), files=files),
        health=health,
        tau=dict(
            birth_s=birth_tau,
            moved_from_birth=int((np.abs(np.log(tau[:n] / birth_tau)) > 0).sum()),
            log_dt_channel_s=float(tau[n]),
            fastest_changing=[named(i) for i in order[:8]],
            slowest_changing=[named(i) for i in order[::-1][:8]],
            counters_median_s=float(np.median(tau[:n][counter])) if counter.any() else None,
            non_counters_changing_median_s=float(np.median(tau[:n][changed & ~counter]))
            if (changed & ~counter).any()
            else None,
        ),
        counters=dict(
            mean_signed_surprise=float(
                np.nanmean(np.where(present[:, counter], err[:, counter], np.nan))
            )
            if counter.any()
            else None,
            mean_abs_surprise=float(
                np.nanmean(np.where(present[:, counter], np.abs(err[:, counter]), np.nan))
            )
            if counter.any()
            else None,
            other_changing_mean_abs_surprise=float(
                np.nanmean(
                    np.where(
                        present[:, changed & ~counter], np.abs(err[:, changed & ~counter]), np.nan
                    )
                )
            ),
            other_changing_mean_signed_surprise=float(
                np.nanmean(
                    np.where(present[:, changed & ~counter], err[:, changed & ~counter], np.nan)
                )
            ),
        ),
        phases=by_phase,
        post_hoc_windows=windows,
        trial_turnover=turnover,
        log_dt_tau_s=dict(
            end_quiet=float([r for r in rows if r["phase"] == "quiet"][-1]["tau"][n]),
            end_pulse=float([r for r in rows if r["phase"] == "pulse"][-1]["tau"][n]),
            end_recovery=float(tau[n]),
            after_bridge_tick=float(final_tau[n]),
            bridge_tick_dt=float(life.rows[-1]["dt"]),
        ),
        pulse=dict(
            cores=cores,
            channels_more_surprised_in_pulse=int(sum(x[0] > 0 for x in rippled)),
            channels_less_surprised_in_pulse=int(sum(x[0] < 0 for x in rippled)),
            top=[dict(named(i), quiet=q, pulse=p, recovery=r) for _, q, p, r, i in rippled[:12]],
        ),
        absence=dict(
            most_often_not_yet=[
                dict(named(i), fraction=float(not_yet_frac[i]))
                for i in np.argsort(not_yet_frac)[::-1][:6]
                if not_yet_frac[i] > 0
            ],
            most_often_gone=[
                dict(named(i), fraction=float(gone_frac[i]))
                for i in np.argsort(gone_frac)[::-1][:6]
                if gone_frac[i] > 0
            ],
        ),
        ji_nearest_edge=[
            dict(named(i), level=float(level[i]), horizon_s=float(horizon[i])) for i in near
        ],
        concepts=[
            dict(target=label[j] if j < n else "own tick interval", feature=int(i))
            for j, i in tissue.concepts()
        ],
        rest=dict(
            regimes=[r["regime"] for r in rest_log],
            dream_gains=[r["dream_gain"] for r in rest_log if r["regime"] == "svapna"],
            agni_end=rest_log[-1]["agni"] if rest_log else None,
            ama_end=rest_log[-1]["ama"] if rest_log else None,
            intake_end=rest_log[-1]["intake"] if rest_log else None,
            gunas_end=rest_log[-1]["gunas"] if rest_log else None,
        ),
        witness=tissue.witness(),
    )


def main():
    if os.environ.get("CUDA_VISIBLE_DEVICES") != "" or not os.sched_getaffinity(0) <= set(
        range(16, 32)
    ):
        raise SystemExit("require CUDA_VISIBLE_DEVICES='' taskset -c 16-31")
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    began = time.monotonic()
    life = Life()
    cores, rest_log, report = [], [], {}
    try:
        for name, seconds in PHASES:
            print(name, round(time.monotonic() - began), "s", flush=True)
            if name == "pulse":
                cores = life.pulse(seconds)
            else:
                life.waking(name, seconds)
        print("rest", round(time.monotonic() - began), "s", flush=True)
        rest_log = life.rest(REST_SECONDS)
        health = _health(life.tissue)
        print("reload", flush=True)
        report["reload"] = reload_check(copy.deepcopy(life.tissue), life.rows, stamp)
        print("bridge", flush=True)
        report["bridge"] = bridge_episode(life)
        life.tissue.save(OUT / f"tissue-final-{stamp}.npz")
        report["decoded"] = decode(life, cores, rest_log, health)
    except Exception:  # report honestly whatever broke
        life.failure = traceback.format_exc()
        print(life.failure, flush=True)
    rows = life.rows
    np.savez_compressed(
        OUT / f"trace-{stamp}.npz",
        values=np.stack([r["values"] for r in rows]),
        err=np.stack([r["err"] for r in rows]),
        present=np.stack([r["present"] for r in rows]),
        tau=np.stack([r["tau"] for r in rows]),
        dt=np.array([r["dt"] for r in rows]),
        phase=np.array([r["phase"] for r in rows]),
        intake=np.array([r["intake"] for r in rows]),
        gunas=np.stack([r["gunas"] for r in rows]),
    )
    report.update(
        failure=life.failure,
        stamp=stamp,
        elapsed_s=time.monotonic() - began,
        constants=dict(
            tick_seconds=TICK_SECONDS,
            phases=PHASES,
            pulse_workers=PULSE_WORKERS,
            rest_seconds=REST_SECONDS,
            replay_ticks=REPLAY_TICKS,
            seed=SEED,
            channel_budget=body_stream.CHANNEL_BUDGET,
            sampler_duty=body_stream.SAMPLER_DUTY,
        ),
        ledger=[dict(path=ch.path, row=ch.row, column=ch.column) for ch in life.stream.ledger],
    )
    path = OUT / f"summary-{stamp}.json"
    with path.open("x") as fh:
        json.dump(_clean(report), fh, indent=2, sort_keys=True, allow_nan=False)
    print(path, flush=True)


if __name__ == "__main__":
    main()
