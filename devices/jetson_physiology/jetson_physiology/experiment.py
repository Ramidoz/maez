"""Manually invoked randomized exposure trial. No daemon or journal imports.

A contiguous final third is held out for prequential scoring. Both learners
keep adapting only AFTER each forecast is scored. No future sample, realized
timing or measured power is supplied to either forecast.
"""

import argparse
import json
import math
import time

import numpy as np

from .learner import LifelongBodyCore
from .sensors import Sensors

NAMES = ("VDD_IN_mw", "cpu_c")
CONTROLS = ("persistence", "blind")


def _metrics(errors):
    if not errors:
        return dict(n=0, beats_both=None)
    e = np.asarray(errors)
    result = {"n": len(e)}
    for j, name in enumerate((*CONTROLS, "aware")):
        result[name] = dict(mae=float(np.mean(abs(e[:, j]))), mse=float(np.mean(e[:, j] ** 2)))
    for name in CONTROLS:
        ref = result[name]["mse"]
        result["skill_vs_" + name] = 1 - result["aware"]["mse"] / ref if ref else None
    result["beats_both"] = all(
        result["aware"][metric] < result[name][metric]
        for metric in ("mae", "mse")
        for name in CONTROLS
    )
    return result


def trial(sample, *, steps, seed, interval, mode):
    # Distinct action histories, identical initial conditions and measurement stream.
    blind, aware = (LifelongBodyCore(n_channels=len(NAMES), n_actions=1) for _ in range(2))
    actions = np.random.default_rng(seed).integers(0, 3, size=steps)
    errors = {k: [] for k in NAMES}
    last = None
    start = steps - steps // 3
    for i, action in enumerate(actions):
        u = [float(action) / 2]
        b = blind.predict_next([0], interval)[0]
        a = aware.predict_next(u, interval)[0]
        values, elapsed = sample(u[0])
        y = np.array([values[k] for k in NAMES], dtype=float)
        if i >= start and last is not None:
            for j, k in enumerate(NAMES):
                row = np.array([last[j], b[j], a[j]]) - y[j]
                if np.isfinite(row).all():
                    errors[k].append(row)
        blind.observe([0], elapsed, y)
        aware.observe(u, elapsed, y)
        last = y
    return dict(
        mode=mode,
        seed=seed,
        steps=steps,
        warmup=start,
        channels={k: _metrics(rows) for k, rows in errors.items()},
    )


def simulate(*, steps=1440, seed=7):
    noise = np.random.default_rng(np.random.SeedSequence([seed, 1]))
    temperature = 36.0
    disturbance = 0.0

    def sample(u):
        nonlocal temperature, disturbance
        # First-order thermal RC, power in mW. Correlated uncommanded load
        # and independent thermometer noise are not visible in the action.
        disturbance = 0.84 * disturbance + noise.normal(0, 110)
        power = 3800 + 2800 * u + disturbance + noise.normal(0, 60)
        equilibrium = 24 + 0.004 * power
        temperature += (equilibrium - temperature) * (-math.expm1(-1 / 25))
        return dict(VDD_IN_mw=power, cpu_c=temperature + noise.normal(0, 0.04)), 1.0

    return trial(sample, steps=steps, seed=seed, interval=1.0, mode="simulation")


def guard(temperatures, ceiling):
    if not 0 < ceiling <= 75 or any(temperatures.get(k) is None for k in ("cpu_c", "tj_c")):
        raise RuntimeError("missing CPU/junction thermometer or invalid ceiling")
    for t in temperatures.values():
        if t is not None and (not math.isfinite(t) or t < 0 or t >= ceiling):
            raise RuntimeError("thermal abort")


def live(*, steps, seed, ceiling):
    if not 3 <= steps <= 1440:
        raise ValueError("live trial limited to 1440 intervals")
    dev = Sensors()
    guard(dev.temperatures(), ceiling)
    if dev.read()["VDD_IN_mw"] is None:
        raise RuntimeError("no input power measurement")
    interval = 0.25
    work = np.linspace(0, 1, 32768)
    previous = time.monotonic()
    stop = previous + 400

    def check():
        guard(dev.temperatures(), ceiling)
        if time.monotonic() >= stop:
            raise RuntimeError("trial timeout")

    def sample(u):
        nonlocal previous
        check()
        end = previous + interval
        # Up to 100 ms of one-thread ufunc work, ending at acquisition.
        time.sleep(max(0, end - 0.1 * u - time.monotonic()))
        check()
        executed = False
        while u and time.monotonic() < end:
            until = min(end, time.monotonic() + 0.01)
            while time.monotonic() < until:
                np.cos(work, out=work)
                executed = True
            check()
        if u and not executed:
            raise RuntimeError("missed compute pulse")
        y = dev.read()
        guard({k: v for k, v in y.items() if k.endswith("_c")}, ceiling)
        now = time.monotonic()
        dt = now - previous
        previous = now
        return y, dt

    return trial(sample, steps=steps, seed=seed, interval=interval, mode="live")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate", action="store_true")
    mode.add_argument("--live", action="store_true")
    p.add_argument("--steps", type=int, default=1440)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--ceiling", type=float, default=75.0)
    args = p.parse_args()
    if args.steps < 3:
        p.error("at least three intervals required")
    if args.live:
        result = live(steps=args.steps, seed=args.seed, ceiling=args.ceiling)
    else:
        result = simulate(steps=args.steps, seed=args.seed)
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
