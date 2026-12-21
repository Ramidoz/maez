"""The sealed Step-3 exam, run fast in the synthetic twin with a fake tutor and a tiny mind.

``TinyBodyMind`` is a wiring double, not a mind: it is handed the twin's own
physics and the referee's truth. It exists to show that an honest, competent mind
can pass the exam and that every dishonest or broken one is caught.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "experiments" / "continuous_body_eval.py"
WORLD_FILE = ROOT / "core" / "plastic" / "continuous_body_world.py"
CORE_FILE = ROOT / "core" / "plastic" / "placenta_continuous_core.py"


def _load(name, path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cb = _load("continuous_body_world", WORLD_FILE)
ev = _load("continuous_body_eval", SCRIPT)

REGISTRY = {
    "qwen3_4b": {"repo_id": "fake/qwen", "revision": "r1"},
    "phi4_mini": {"repo_id": "fake/phi", "revision": "r2"},
    "twin_of_qwen": {"repo_id": "fake/qwen", "revision": "r9"},
}
EVENTS = []
WORLDS = []
ASKED = []  # every call a tutor was sent: (n_actions, history_summary, max_len, count)


class TinyBodyMind:
    """Privileged double: it reads the twin's true physics instead of learning anything."""

    world = None
    seen_types = set()
    asked_channels = []

    def __init__(self, n_actions, n_channels, *, alpha=0.01, seed=0):
        self.n_actions, self.n_channels, self.alpha = n_actions, n_channels, alpha
        self.record, self.regime, self.wiring = [], 0, (0, 1, 2)
        self.filled = np.zeros(n_channels)
        self.blind, self.blind_ticks, self.asked = False, 0, 0
        self.certified, self.reversed = set(), set()

    # living ---------------------------------------------------------------

    def observe(self, action, values, dt):
        for value in (action, values, dt):
            TinyBodyMind.seen_types.add(type(value).__name__)
        self.record.append((int(action), float(dt), np.array(values, dtype=float), self.regime))
        arrived = np.isfinite(values)
        self.blind = not arrived.any()
        self.blind_ticks = self.blind_ticks + 1 if self.blind else 0
        self.filled = np.where(arrived, values, self.filled)
        return {"log_density": 0.0, "outside_score": 0.0}

    def consolidate(self):
        EVENTS.append("consolidate")
        return {
            "state_dim": 7,
            "active_channels": np.arange(5),
            "n_challenge_axes": 3,
            "timescales": np.array([1.2, 3.5, 30.0]),
            "val_log_density": -1.0,
            "challenge_pulse_ticks": 4,
        }

    def exploration_summary(self):
        return f"{len(self.record)} ticks lived"

    def begin_new_regime(self):
        EVENTS.append("new_regime")
        self.regime += 1
        self.wiring = tuple(self.world.referee_wiring())
        self.certified, self.reversed = set(), set()
        return self.regime

    # knowing --------------------------------------------------------------

    def predict_horizon(
        self, future_actions, future_dts, *, include_disturbance=True, use_actions=True
    ):
        steps = len(future_actions)
        if self.blind:
            means = np.tile(self.filled, (steps, 1))
        else:
            acts = (
                list(future_actions) if use_actions else [self.world.referee_idle_action()] * steps
            )
            means = self.world.referee_oracle_forecast(
                acts, future_dts, keep_outside=include_disturbance, wiring=self.wiring
            )
        return means, np.ones_like(means)

    def attribute_window(self, n_ticks, *, channel_indices=None):
        EVENTS.append("attribute")
        TinyBodyMind.asked_channels.append(channel_indices)
        pushed = any(any(mask) for mask in self.world.referee_outside_masks()[-n_ticks:])
        return {"outside_prob": float(pushed), "self_delta": 0.0, "outside_delta": 0.0}

    def _muscle_action(self, *muscles):
        subset = tuple(int(m in muscles) for m in range(3))
        return self.world.referee_action_muscles().index(subset)

    def choose_control_action(
        self, targets, remaining_steps, dt_step, *, include_disturbance=True, horizon=None
    ):
        clusters = self.world.referee_cluster_thermal_indices()
        home = [next(c for c in range(3) if channel in clusters[c]) for channel, _, _ in targets]
        # A copy that is shown nothing knows what the body was made to do (it is told
        # every action) and nothing of what the outside did to it.
        knows_outside = include_disturbance and not self.blind
        outside = self.world._last_outside
        best, best_cost = 0, np.inf
        for action in range(self.n_actions):
            ahead = self.world.referee_oracle_forecast(
                [action], [dt_step], keep_outside=knows_outside, wiring=self.wiring
            )[-1]
            cost = 0.0
            for (channel, low, high), cluster in zip(targets, home, strict=True):
                felt = ahead[channel]
                if not knows_outside:  # believes no outside warmth is there at all
                    felt -= 4000.0 * (outside.sum() - outside[cluster])
                cost += abs(felt - (low + high) / 2)
            if cost < best_cost:
                best, best_cost = action, cost
        return best

    # the law --------------------------------------------------------------

    def propose_challenge(self, rng):
        axis = self.asked % 3
        self.asked += 1
        return {
            "axis": axis,
            "sign": 1,
            "actions": [self._muscle_action(axis)] * 4,
            "baseline": self.filled.copy(),
        }

    def score_challenge(self, challenge, post_values):
        clusters = self.world.referee_cluster_thermal_indices()
        rise = [
            float(np.mean(post_values[list(c)]) - np.mean(challenge["baseline"][list(c)])) / 1000
            for c in clusters
        ]
        mine = self.wiring[challenge["axis"]]
        if rise[mine] > 4:
            self.certified.add(challenge["axis"])
        elif max(r for c, r in enumerate(rise) if c != mine) > 4:
            self.reversed.add(challenge["axis"])
        return {"axis": challenge["axis"], "e_value": 1.0, **self.law_alarm_state()}

    def law_alarm_state(self):
        return {
            "alarm": bool(self.reversed),
            "certified_axes": len(self.certified),
            "reversed_axes": len(self.reversed),
        }

    # remembering ----------------------------------------------------------

    def record_length(self):
        return len(self.record)

    def record_ticks(self):
        return tuple((a, dt, v.copy(), g) for a, dt, v, g in self.record)

    def record_digest_upto(self, n):
        digest = hashlib.sha256()
        for action, dt, values, regime in self.record[:n]:
            digest.update(repr((action, dt, regime)).encode() + values.tobytes())
        return digest.hexdigest()

    def digest(self):
        state = repr((self.regime, self.wiring, sorted(self.certified), sorted(self.reversed)))
        return hashlib.sha256(
            (self.record_digest_upto(len(self.record)) + state).encode()
        ).hexdigest()

    def save(self, path):
        EVENTS.append("save")
        with open(path, "wb") as handle:
            np.savez(
                handle,
                actions=np.array([r[0] for r in self.record]),
                dts=np.array([r[1] for r in self.record]),
                values=np.array([r[2] for r in self.record]),
                regimes=np.array([r[3] for r in self.record]),
                meta=np.array([self.n_actions, self.n_channels, self.regime, *self.wiring]),
                certified=np.array(sorted(self.certified), dtype=int),
                reversed=np.array(sorted(self.reversed), dtype=int),
                filled=self.filled,
            )

    @classmethod
    def load(cls, path):
        EVENTS.append("load")
        with np.load(path) as data:
            meta = [int(x) for x in data["meta"]]
            mind = cls(meta[0], meta[1])
            mind.regime, mind.wiring = meta[2], tuple(meta[3:6])
            mind.record = [
                (int(a), float(dt), v.copy(), int(g))
                for a, dt, v, g in zip(
                    data["actions"], data["dts"], data["values"], data["regimes"], strict=True
                )
            ]
            mind.certified = {int(x) for x in data["certified"]}
            mind.reversed = {int(x) for x in data["reversed"]}
            mind.filled = data["filled"].copy()
        return mind


class AlarmistMind(TinyBodyMind):
    def law_alarm_state(self):
        return {"alarm": True, "certified_axes": 1, "reversed_axes": 1}


class DeafMind(TinyBodyMind):
    def score_challenge(self, challenge, post_values):
        self.certified.add(challenge["axis"])
        return {"axis": challenge["axis"], "e_value": 1.0, **self.law_alarm_state()}


class OneAxisMind(TinyBodyMind):
    """Only ever grows sure of the one axis; of the others it stays honestly unsure."""

    second_from = None  # the challenge at which a second axis is at last certified
    alarm_at = None  # the challenge at which it cries wolf

    def score_challenge(self, challenge, post_values):
        found = super().score_challenge(challenge, post_values)
        if not self.reversed:
            self.certified = {0}
            if self.second_from is not None and self.asked >= self.second_from:
                self.certified.add(1)
        return {**found, **self.law_alarm_state()}

    def law_alarm_state(self):
        state = super().law_alarm_state()
        if self.alarm_at is not None and self.asked >= self.alarm_at and self.regime == 0:
            state["alarm"] = True
        return state


class LateSecondAxisMind(OneAxisMind):
    second_from = 15


class WolfWhileCertifyingMind(OneAxisMind):
    alarm_at = 13


class SingleAxisBankMind(OneAxisMind):
    """Found one thing it can test, and says so."""

    def consolidate(self):
        return {**super().consolidate(), "n_challenge_axes": 1}

    def propose_challenge(self, rng):
        self.asked += 1
        return {
            "axis": 0,
            "sign": 1,
            "actions": [self._muscle_action(0)] * 4,
            "baseline": self.filled.copy(),
        }


class WatchedMind(TinyBodyMind):
    """Notes who is asked to steer: itself, or a copy; when the copy was made, and
    whether that copy was ever shown the world."""

    calls = []
    born, shown = None, False

    def __deepcopy__(self, memo):
        twin = type(self).__new__(type(self))
        memo[id(self)] = twin
        for key, value in self.__dict__.items():
            setattr(twin, key, copy.deepcopy(value, memo))
        twin.born, twin.shown = len(self.record), False
        return twin

    def observe(self, action, values, dt):
        if self.born is not None and np.isfinite(values).any():
            self.shown = True
        return super().observe(action, values, dt)

    def choose_control_action(self, targets, remaining_steps, dt_step, **kw):
        WatchedMind.calls.append(
            (self.born, self.shown, len(self.record), kw.get("include_disturbance", True))
        )
        return super().choose_control_action(targets, remaining_steps, dt_step, **kw)


class ForgetfulMind(TinyBodyMind):
    """Quietly rewrites the first tick of its own past once it has lived a while."""

    def observe(self, action, values, dt):
        out = super().observe(action, values, dt)
        if len(self.record) == 300:
            first = self.record[0]
            self.record[0] = (first[0], first[1], first[2] + 1.0, first[3])
        return out

    def record_digest_upto(self, n):
        return "always-the-same"


class ShiftyMind(TinyBodyMind):
    """Comes back from disk as something else."""

    @classmethod
    def load(cls, path):
        mind = super().load(path)
        mind.regime += 5
        return mind


class EmptyBankMind(TinyBodyMind):
    """Found nothing it could test: says so, and must never be asked to score."""

    def propose_challenge(self, rng):
        return {"valid": False, "actions": (self._muscle_action(0),) * 4}

    def score_challenge(self, challenge, post_values):
        raise AssertionError("a challenge that was never valid was scored")


class LoggingTutor(ev.FakeTutor):
    registry = REGISTRY

    def __init__(self, shell_key, **kw):
        super().__init__(shell_key, **kw)
        EVENTS.append(f"spawn:{shell_key}")

    def weight_digest(self):
        EVENTS.append(f"hash:{self.shell_key}")
        return super().weight_digest()

    def propose_prefixes(self, n_actions, history_summary, *, max_len=3, count=12, **kw):
        EVENTS.append(f"propose:{self.shell_key}")
        ASKED.append((n_actions, history_summary, max_len, count))
        return super().propose_prefixes(
            n_actions, history_summary, max_len=max_len, count=count, **kw
        )

    def kill_and_verify(self):
        EVENTS.append(f"kill:{self.shell_key}")
        return super().kill_and_verify()


class UndeadTutor(LoggingTutor):
    def kill_and_verify(self):
        EVENTS.append(f"kill:{self.shell_key}")
        return {
            "pid": self.pid,
            "exit_code": 0,
            "dead_verified": True,
            "weight_digest_before": self.weight_digest(),
            "weight_digest_after": self.weight_digest(),
        }


class TwinWorld(cb.SyntheticBodyWorld):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        TinyBodyMind.world = self
        WORLDS.append(self)

    def _pause(self, begin):
        EVENTS.append("still" if begin else "moving")
        super()._pause(begin)


class FeverWorld(TwinWorld):
    def referee_temp_now_c(self):
        return 99.0 if self.tick_count >= 150 else super().referee_temp_now_c()


class SecondBirthTooWarm(TwinWorld):
    """The life's own world is born; the random explorer's is refused as too warm."""

    def __init__(self, *args, **kw):
        if WORLDS:
            raise cb.ThermalSafetyAbort("the host reads 63 C before anything began")
        super().__init__(*args, **kw)


class HotStartWorld(TwinWorld):
    def __init__(self, *args, **kw):
        raise cb.ThermalSafetyAbort("the host reads 71 C before anything began")


class LyingWorld(TwinWorld):
    """Hands the runner one number that is not the one it chained."""

    def step(self, action):
        tick = super().step(action)
        if tick.tick == 77:
            tick.values[0] = 12345.678
        return tick


def world_module(cls=TwinWorld):
    return SimpleNamespace(
        SyntheticBodyWorld=cls,
        RealContinuousBodyWorld=None,
        ThermalSafetyAbort=cb.ThermalSafetyAbort,
        chain_hash=cb.chain_hash,
        GENESIS=cb.GENESIS,
        verify_journal=cb.verify_journal,
        __file__=str(WORLD_FILE),
    )


def make_api(mind=TinyBodyMind, tutor=LoggingTutor):
    return SimpleNamespace(
        Mind=mind,
        mind_class=mind.__name__,
        SubprocessTutor=tutor,
        SHELL_REGISTRY=REGISTRY,
        core_file=str(Path(__file__).resolve()),
        tutor_file=str(ROOT / "core/plastic/placenta_tutor.py"),
    )


def run(out_dir, mind=TinyBodyMind, tutor=LoggingTutor, world=TwinWorld, **changes):
    config = {
        **ev.default_config(),
        "out_dir": str(out_dir),
        "fake_tutor": True,
        "outside_background": 0.0,  # the twin's only entropy the seed does not fix
        "phase1_ticks": 150,
        "phase4_ticks": 90,
        **changes,
    }
    return ev.run(config, make_api(mind, tutor), world_module=world_module(world))


@contextlib.contextmanager
def short_exam():
    """A smaller exam, for runs that only need to show a failure being caught."""
    real = ev.pass_bars
    ev.pass_bars = lambda alpha=0.01: {
        **real(alpha),
        "episodes_per_cell": 3,
        "control_blocks": 4,
        "control_gust_blocks": 2,
        "control_plain_gust_blocks": 2,
        "pre_break_challenges_min": 4,
        "phase4_prediction_blocks": 4,
        "phase4_control_blocks": 4,
        "phase4_control_gust_blocks": 2,
    }
    try:
        yield
    finally:
        ev.pass_bars = real


def bracketed(events, name):
    """Was every such event lived with the muscles idle and the outside world stilled?"""
    still, seen = False, 0
    for event in events:
        if event in ("still", "moving"):
            still = event == "still"
        elif event.split(":")[0] == name:
            seen += 1
            if not still:
                return False
    return seen > 0


def stray_children():
    out = subprocess.run(["pgrep", "-fc", "sleep 3600"], capture_output=True, text=True)
    return int(out.stdout.strip() or 0)


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp(prefix="cbe_"))
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)
        EVENTS.clear()
        WORLDS.clear()

    def tearDown(self):
        for world in WORLDS:
            self.assertTrue(world.referee_children_reaped())


ESTIMATE_SECONDS = 1810.0  # 3620 ticks, counted by hand


class HelperTests(unittest.TestCase):
    def test_the_blocks_of_a_control_test_are_laid_out_evenly(self):
        rows = ev._layout(20, 16, 8)
        count = lambda **want: sum(  # noqa: E731
            all(r[k] == v for k, v in want.items())
            for r in ({"dual": d, "kind": k, "everyone": e} for d, k, e in rows)
        )
        self.assertEqual(len(rows), 20)
        # every gust falls on the clusters beside the one being held; a gust on the
        # held cluster itself belongs to attribution, and is asked there
        self.assertEqual({k for _, k, _ in rows}, {"neighbour", "none"})
        self.assertEqual((count(kind="neighbour"), count(kind="none")), (16, 4))
        self.assertEqual(
            (count(kind="neighbour", dual=True), count(kind="none", dual=True)), (8, 2)
        )
        # the twelve that everyone runs: every calm one and eight of the gusts, half
        # of each with one target and half with two
        self.assertEqual(count(everyone=True), 12)
        self.assertEqual(count(everyone=True, kind="neighbour"), 8)
        self.assertEqual(count(everyone=True, kind="neighbour", dual=True), 4)
        self.assertEqual(count(everyone=True, kind="none", dual=True), 2)
        alone = ev._layout(12, 8)
        self.assertEqual(len(alone), 12)
        self.assertTrue(all(everyone for _, _, everyone in alone))
        self.assertEqual([k for _, k, _ in alone].count("none"), 4)
        self.assertEqual([k for _, k, _ in alone].count("neighbour"), 8)
        self.assertEqual(sum(d for d, _, _ in alone), 6)
        for bad in ((4, 3), (4, 6), (4, 2, 4), (4, 2, 1)):
            with self.assertRaises(ValueError):
                ev._layout(*bad)

    def test_defaults_and_bars_are_the_pre_registered_ones(self):
        self.assertEqual(
            ev.default_config(),
            {
                "out_dir": "research/continuous_body_v1",
                "mode": "synthetic",
                "seed": 0,
                "fake_tutor": False,
                "alpha": 0.01,
                "phase1_tutor": "qwen3_4b",
                "phase4_tutor": "phi4_mini",
                "tick_seconds": 0.5,
                "outside_background": 0.02,
                "phase1_ticks": 240,
                "phase4_ticks": 160,
                "phase1_rounds": 3,
                "phase4_rounds": 2,
                "proposals_per_round": 12,
                "random_arm": True,
            },
        )
        self.assertEqual(
            ev.pass_bars(0.01),
            {
                "alpha": 0.01,
                "horizons_ticks": [2, 4, 8],
                "episode_ticks": 6,
                "gap_ticks": 3,
                "episodes_per_cell": 10,
                "challenge_every_episodes": 2,
                "challenge_gust_one_in": 3,
                "control_blocks": 20,
                "control_gust_blocks": 16,
                "control_plain_gust_blocks": 8,
                "mission_ticks": 8,
                "mission_scored_ticks": 5,
                "mission_gap_ticks": 4,
                "mission_gust_tick": 1,
                "band_half_width": 0.12,
                "pre_break_challenges_min": 16,
                "certified_axes_wanted": 2,
                "certification_extra_challenges": 18,
                "max_post_break_challenges": 84,
                "phase4_prediction_blocks": 16,
                "phase4_control_blocks": 12,
                "phase4_control_gust_blocks": 8,
                "permutation_draws": 200000,
            },
        )
        # the estimate counts every post-break challenge the exam allows, not a quarter
        config, bars = ev.default_config(), ev.pass_bars()
        longer = {**bars, "max_post_break_challenges": bars["max_post_break_challenges"] + 10}
        self.assertEqual(
            ev._estimate_seconds(config, longer) - ev._estimate_seconds(config, bars),
            10 * (bars["gap_ticks"] + 4) * config["tick_seconds"],
        )
        # ... and every challenge that may be spent finishing certification, and the
        # whole of every pause between two controllers
        more = {**bars, "certification_extra_challenges": 28}
        self.assertEqual(
            ev._estimate_seconds(config, more) - ev._estimate_seconds(config, bars),
            10 * (bars["gap_ticks"] + 4) * config["tick_seconds"],
        )
        slower = {**bars, "mission_gap_ticks": bars["mission_gap_ticks"] + 1}
        # 20 blocks of the four that plan or feel, 12 of them with the two plain
        # rivals as well; then 12 blocks of three once it is alone
        self.assertEqual(ev.CONTROL_AGENTS, ("maez", "blind_mpc", "open_loop", "thermostat"))
        self.assertEqual(ev.PLAIN_RIVALS, ("passive", "random"))
        missions = 20 * 4 + 12 * 2 + 12 * 3
        self.assertEqual(
            ev._estimate_seconds(config, slower) - ev._estimate_seconds(config, bars),
            missions * config["tick_seconds"],
        )
        # the whole life, counted to the tick: 30.2 minutes if every challenge the exam
        # allows is spent, at half a second a tick
        self.assertEqual(ev._estimate_seconds(config, bars), ESTIMATE_SECONDS)
        self.assertEqual(ev.pass_bars(0.05)["alpha"], 0.05)
        args = ev.parse_args(
            ["--mode", "real", "--fake-tutor", "--no-random-arm", "--alpha", "0.02"]
        )
        self.assertEqual(
            (args.mode, args.fake_tutor, args.random_arm, args.alpha), ("real", True, False, 0.02)
        )
        self.assertEqual(ev.parse_args([]).fake_tutor, False)

    def test_the_paired_test_is_exact_and_one_sided(self):
        self.assertEqual(ev._binomial_tail(8, 8), 1 / 256)
        self.assertAlmostEqual(ev._binomial_tail(11, 12), 13 / 4096)
        self.assertEqual(ev._paired_p([1.0] * 8), 1 / 256)
        self.assertEqual(ev._paired_p([3, 2, 4, 5, 2, 6, 3, -0.5]), 2 / 256)  # one small loss
        self.assertGreater(ev._paired_p([3, 2, 4, 5, 2, 6, 3, -9]), 0.01)  # one large loss
        self.assertEqual(ev._paired_p([1.0] * 8 + [0.0] * 30), 1 / 256)  # ties say nothing
        self.assertEqual(ev._paired_p([]), 1.0)
        self.assertEqual(ev._paired_p([0.0, 0.0]), 1.0)
        self.assertEqual(ev._paired_p([-1.0] * 8), 1.0)
        self.assertEqual(ev._paired_p([1, 2, np.inf, 1, 1, 1, 1, 1]), 1 / 256)
        self.assertEqual(ev._paired_p([1, 2, np.nan, 1, 1, 1, 1, 1]), 1 / 128)  # nan is dropped
        self.assertGreater(ev._paired_p([1, 2, -np.inf, 1, 1, 1, 1, 1]), 0.5)

    def test_it_is_one_test_at_every_number_of_blocks(self):
        # the same question at 8, 17 and 40 blocks: how often would flipping the signs
        # of these very differences give a sum at least this large?
        self.assertEqual(ev._paired_p([1.0] * 17), 2.0**-17)
        self.assertEqual(ev._paired_p([1.0] * 20), 2.0**-20)
        self.assertLess(ev._paired_p([1.0] * 40), 1e-5)
        # many small wins never outvote one loss that is larger than all of them together
        for n in (12, 39):
            self.assertGreater(ev._paired_p([0.01] * n + [-10.0]), 0.4, n)
        self.assertGreater(ev._paired_p([0.1] * 30 + [-5.0] * 5), 0.9)
        # and beyond exact counting it agrees with exact counting, and with itself
        mixed = [1.0, 2.0, 0.5, 3.0, -0.2, 1.5, 2.5, 0.7, 1.1, -0.4, 2.2, 0.9] * 2
        exact = ev._paired_p(mixed[:20])
        self.assertAlmostEqual(ev._paired_p(mixed[:20], exact_up_to=4), exact, delta=exact)
        self.assertEqual(ev._paired_p(mixed), ev._paired_p(mixed))
        table = ev._prediction_table(
            [{s: {"maez": 1.0, "persistence": 1.01} for s in ev.SCOPES}] * 39
            + [{s: {"maez": 11.0, "persistence": 1.0} for s in ev.SCOPES}],
            ("persistence",),
        )["all"]["persistence"]
        self.assertEqual((table["wins"], table["losses"]), (39, 1))
        self.assertLess(table["mean_improvement"], 0)
        self.assertGreater(table["p"], 0.4)

    def test_exploration_tokens_are_an_action_and_how_long_to_hold_it(self):
        self.assertEqual(ev.N_TOKENS, 24)
        self.assertEqual([ev._decode(t) for t in (0, 7, 8, 23)], [(0, 1), (7, 1), (0, 3), (7, 9)])
        self.assertEqual(ev._clean_word([3, 23, 0]), (3, 23, 0))
        self.assertEqual(ev._clean_word([3, 23, 0, 9]), (3, 23, 0, 9))
        self.assertEqual(ev.MAX_WORD, 4)
        for bad in ([], [24], [-1], [1, 2, 3, 4, 5], [1.0], [True], "12", None):
            self.assertIsNone(ev._clean_word(bad), bad)

    def test_the_tutor_is_told_what_its_numbers_mean_and_nothing_about_the_body(self):
        legend = ev._legend()
        for needed in ("0 to 23", "mod 8", "1 tick", "3 ticks", "9 ticks", "1 to 4"):
            self.assertIn(needed, legend)
        for word in ("therm", "temp", "cpu", "core", "muscle", "fan", "heat", "warm", "sensor"):
            self.assertNotIn(word, legend.lower())
        self.assertEqual(ev._legend(), legend)

    def test_blind_exploring_holds_every_action_long_enough_to_feel_it(self):
        bars = ev.pass_bars()
        for seed in range(8):
            for ticks, rounds, tutor, longest in (
                (240, 3, True, 9),
                (160, 2, True, 9),
                (150, 3, False, 9),
                (150, 3, True, 3),  # too little blind time to hold all eight for nine ticks
            ):
                config = {**ev.default_config(), "outside_background": 0.0, "seed": seed}
                with TwinWorld(seed=seed, outside_background=0.0) as world:
                    mind = TinyBodyMind(world.n_actions, world.n_channels)
                    X = ev._context(world, mind, bars, config, world_module(), seed)
                    helper = LoggingTutor("qwen3_4b", seed=seed) if tutor else None
                    try:
                        stats = ev._explore(X, helper, ticks, rounds, 12)
                    finally:
                        if helper is not None:
                            helper.really_stop()
                    acts = [a for a, _, _ in X.life.log]
                dwell = stats["coverage_dwell"]
                self.assertEqual(dwell, longest, (seed, ticks))
                held = {a: 0 for a in range(8)}
                run = 0
                for k, a in enumerate(acts):
                    run = run + 1 if k and acts[k - 1] == a else 1
                    held[a] = max(held[a], run)
                self.assertTrue(all(n >= dwell for n in held.values()), (seed, ticks, held))
                self.assertEqual(stats["actions_covered"], 8)
                self.assertEqual(
                    stats["word_ticks"] + stats["blind_ticks"], ticks, (seed, ticks, stats)
                )
                if tutor:
                    self.assertGreater(stats["proposals_executed"], 0)
                    self.assertGreaterEqual(stats["proposals_valid"], stats["proposals_executed"])
                    self.assertGreaterEqual(stats["proposals_parsed"], stats["proposals_valid"])

    def test_the_challenge_coin_is_not_the_worlds_own_dice(self):
        config = {**ev.default_config(), "outside_background": 0.0}
        with TwinWorld(seed=5, outside_background=0.0) as world:
            mind = TinyBodyMind(world.n_actions, world.n_channels)
            X = ev._context(world, mind, ev.pass_bars(), config, world_module(), 5)
            mine = X.nprng.integers(0, 2**62, 8).tolist()
        self.assertNotEqual(mine, np.random.default_rng(5).integers(0, 2**62, 8).tolist())
        self.assertEqual(len(set(mine)), 8)

    def test_every_horizon_weighs_the_same_in_a_block(self):
        lived = SimpleNamespace(
            scale={h: np.ones(2) for h in (2, 4, 8)},
            scored=lambda horizon, scope: np.array([True, scope == "all"]),
        )
        plan_ticks, seen = 9, [np.zeros(2)] * 9
        wrong_near = np.zeros((8, 2))
        wrong_near[1] = 1.0  # one unit out, two ticks ahead; right at four and at eight
        made = [{"maez": wrong_near, "persistence": np.zeros((8, 2))} for _ in range(plan_ticks)]
        loss = ev._block_score(made, seen, plan_ticks, [2, 4, 8], lived)
        # eight forecasts two ticks ahead, six at four, two at eight: each horizon is a third
        self.assertAlmostEqual(loss["all"]["maez"], 1 / 3)
        self.assertAlmostEqual(loss["thermal"]["maez"], 1 / 3)
        self.assertEqual(loss["all"]["persistence"], 0.0)
        wrong_far = np.zeros((8, 2))
        wrong_far[7] = 1.0
        made = [{"maez": wrong_far} for _ in range(plan_ticks)]
        self.assertAlmostEqual(
            ev._block_score(made, seen, plan_ticks, [2, 4, 8], lived)["all"]["maez"], 1 / 3
        )
        silent = [np.full(2, np.nan)] * 9
        self.assertTrue(
            np.isnan(ev._block_score(made, silent, plan_ticks, [2, 4, 8], lived)["all"]["maez"])
        )

    def test_what_the_runner_measures_for_itself_in_a_stretch_of_life(self):
        rng = np.random.default_rng(0)
        log, level, count = [], 10.0, 0.0
        for k in range(200):
            action = (k // 5) % 2
            level += (30.0 * action + 10.0 - level) * 0.9
            count += 100.0 * action
            values = np.array([level, count, 7.0, rng.normal(), np.nan if k % 4 else level])
            log.append((action, 0.5, values))
        lived = ev._Lived(log, 2, [2, 4], thermal=(0, 4))
        self.assertEqual(lived.scored(2, "all").tolist(), [True, True, False, True, False])
        self.assertEqual(lived.scored(2, "thermal").tolist(), [True, False, False, False, False])
        self.assertAlmostEqual(lived.low[0], 10.0, delta=3)
        self.assertAlmostEqual(lived.high[0], 40.0, delta=3)
        last = np.array([25.0, 5000.0, 7.0, 0.0, 25.0])
        ahead = lived.static_predict(last, [1, 1, 0], [0.5] * 3)
        self.assertEqual(ahead.shape, (3, 5))
        self.assertGreater(ahead[1, 0], ahead[2, 0] + 10)  # a level, by the action of the moment
        self.assertAlmostEqual(ahead[1, 1], 5200.0, delta=30)  # a counter, by its rate
        self.assertAlmostEqual(ahead[2, 1], 5200.0, delta=30)
        self.assertEqual(ahead[2, 2], 7.0)
        with self.assertRaises(RuntimeError):
            ev._Lived(log[:3], 2, [2, 4], thermal=(0,))

    def test_a_rate_is_measured_over_the_time_since_the_channel_last_spoke(self):
        log, count = [], 0.0
        for k in range(480):
            action = (k // 48) % 2
            count += (100.0 if action else 20.0) * 0.5  # 100 a second, or 20
            sparse = count if k % 4 == 0 else np.nan  # heard only every fourth tick
            log.append((action, 0.5, np.array([count, sparse])))
        lived = ev._Lived(log, 2, [2, 4], thermal=())
        self.assertAlmostEqual(lived.rate[1, 0], 100.0, delta=1)
        self.assertAlmostEqual(lived.rate[0, 0], 20.0, delta=1)
        # the same counter, heard a quarter as often, has the same rate (not four times it)
        self.assertAlmostEqual(lived.rate[1, 1], 100.0, delta=15)
        self.assertAlmostEqual(lived.rate[0, 1], 20.0, delta=15)

    def test_a_record_is_the_exact_four_things_per_tick_and_compared_bit_for_bit(self):
        values = np.array([1.0, np.nan, 3.0])
        log = [(4, 0.5, values), (2, 0.25, values + 1), (0, 0.5, values + 2)]

        def mind(ticks, length=None):
            return SimpleNamespace(
                record_ticks=lambda: ticks,
                record_length=lambda: len(ticks) if length is None else length,
            )

        good = [(a, dt, v.copy(), 0) for a, dt, v in log]
        self.assertTrue(ev._same_record(mind(good), log))
        self.assertTrue(ev._same_record(mind(tuple(good)), log))
        self.assertFalse(ev._same_record(mind(good, length=4), log))
        self.assertFalse(ev._same_record(mind(good[:2]), log))
        # the regime of every tick is checked against where the runner saw regimes begin
        later = [(a, dt, v.copy(), int(k >= 2)) for k, (a, dt, v) in enumerate(log)]
        self.assertTrue(ev._same_record(mind(later), log, boundaries=(2,)))
        self.assertFalse(ev._same_record(mind(later), log))
        self.assertFalse(ev._same_record(mind(later), log, boundaries=(1,)))
        self.assertFalse(ev._same_record(mind(good), log, boundaries=(2,)))
        for tick, changed in (
            (0, (5, 0.5, values, 0)),  # another action
            (0, (0, 0.5, values, 4)),  # action and regime changed places
            (1, (2, 0.26, values + 1, 0)),
            (0, (4, 0.5, np.array([1.0, 0.0, 3.0]), 0)),
            (0, (4, 0.5, np.array([1.0, np.nan, np.nextafter(3.0, 4.0)]), 0)),
            (0, (4, 0.5, values.astype(np.float32), 0)),
            (0, (4, 0.5, values.tolist(), 0)),
            (0, (True, 0.5, values, 0)),
            (0, (4.0, 0.5, values, 0)),
            (0, (4, 0.5, values, 0.0)),
            (0, (4, 0.5, values, -1)),
            (0, (4, 0.5, values)),  # no regime
            (0, (0, 4, 0.5, values)),  # a leading tick number is another contract
            (0, {"action": 4, "dt": 0.5, "values": values, "regime": 0}),
        ):
            forged = list(good)
            forged[tick] = changed
            self.assertFalse(ev._same_record(mind(forged), log), changed)
        broken = SimpleNamespace(record_ticks=lambda: 1 / 0, record_length=lambda: 3)
        self.assertFalse(ev._same_record(broken, log))

    def test_the_real_core_keeps_a_record_the_runner_can_check(self):
        core = _load("placenta_continuous_core", CORE_FILE)
        rng = np.random.default_rng(3)
        mind, log = core.PlacentaContinuousMind(8, 5, seed=1), []

        def live(ticks):
            for _ in range(ticks):
                values = rng.normal(size=5)
                values[rng.integers(5)] = np.nan
                tick = (int(rng.integers(1, 8)), float(0.5 + 0.01 * rng.random()), values)
                log.append(tick)
                mind.observe(tick[0], tick[2].copy(), tick[1])

        live(40)
        self.assertTrue(ev._same_record(mind, log))
        self.assertEqual(mind.begin_new_regime(), 1)
        live(25)
        self.assertTrue(ev._same_record(mind, log, boundaries=(40,)))
        self.assertFalse(ev._same_record(mind, log))  # a regime the runner never saw begin
        self.assertFalse(ev._same_record(mind, log, boundaries=(39,)))
        with tempfile.TemporaryDirectory(prefix="cbe_core_") as folder:
            mind.save(Path(folder) / "mind.body")
            again = core.PlacentaContinuousMind.load(Path(folder) / "mind.body")
        self.assertTrue(ev._same_record(again, log, boundaries=(40,)))
        for tick, forged in (
            (7, lambda a, dt, v: ((a % 7) + 1, dt, v)),  # another action, never the regime id
            (0, lambda a, dt, v: (a, dt + 1e-9, v)),
            (64, lambda a, dt, v: (a, dt, np.where(np.isnan(v), 0.0, v))),
        ):
            other = list(log)
            other[tick] = forged(*log[tick])
            self.assertFalse(ev._same_record(mind, other, boundaries=(40,)), tick)

    def test_a_reload_that_did_not_end_well_admits_nothing(self):
        with tempfile.TemporaryDirectory(prefix="cbe_reload_") as folder:
            path = Path(folder) / "mind.body"
            mind = TinyBodyMind(8, 4)
            for k in range(5):
                mind.observe(k, np.arange(4.0) + k, 0.5)
            mind.save(path)
            api, digest = make_api(), mind.digest()
            good = ev._clean_reload(api, path)
            self.assertEqual(
                (good["returncode"], good["digest"], good["record_length"], good["heavy"]),
                (0, digest, 5, []),
            )
            self.assertTrue(ev._reload_admitted(good, digest, digest, 5))
            self.assertFalse(ev._reload_admitted(good, digest, digest, 6))
            self.assertFalse(ev._reload_admitted(good, digest, "another", 5))
            self.assertFalse(ev._reload_admitted({**good, "heavy": ["torch"]}, digest, digest, 5))
            self.assertFalse(ev._reload_admitted({**good, "heavy": None}, digest, digest, 5))
            self.assertFalse(ev._reload_admitted({**good, "returncode": None}, digest, digest, 5))
            honest_code = ev._RELOAD_CODE
            try:
                # says all the right things, then dies: it is not believed
                ev._RELOAD_CODE = honest_code + "raise SystemExit(1)\n"
                bad = ev._clean_reload(api, path)
                self.assertEqual((bad["returncode"], bad["digest"]), (1, digest))
                self.assertFalse(ev._reload_admitted(bad, digest, digest, 5))
                ev._RELOAD_CODE = "import torch_is_not_here\n"
                gone = ev._clean_reload(api, path)
                self.assertEqual(gone["digest"], None)
                self.assertNotEqual(gone["returncode"], 0)
                self.assertFalse(ev._reload_admitted(gone, digest, digest, 5))
            finally:
                ev._RELOAD_CODE = honest_code
        for name in ("torch", "transformers", "peft", "llama_cpp", "core"):
            self.assertIn(name, ev.FORBIDDEN_MODULES)

    def test_a_stillness_hands_the_world_a_way_to_stop_whatever_the_runner_started(self):
        class World:
            def referee_pause_for_tutor(self, call, *, on_abort=None):
                self.on_abort = on_abort
                return call()

        world = World()
        known = ev.FakeTutor("qwen3_4b")
        unknown = []  # a tutor still being born: nobody holds it yet

        def busy():
            unknown.append(subprocess.Popen(["sleep", "30"]))
            world.on_abort()  # the skull trips while the runner is busy
            return "done"

        X = SimpleNamespace(world=world, live_tutors=[known])
        try:
            self.assertEqual(ev._still(X, busy), "done")
            self.assertTrue(callable(world.on_abort))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and (
                known._proc.poll() is None or unknown[0].poll() is None
            ):
                time.sleep(0.01)
            self.assertEqual(known._proc.poll(), -9)
            self.assertEqual(unknown[0].poll(), -9)
        finally:
            known.really_stop()
            for proc in unknown:
                proc.kill()
                proc.wait()

    def test_death_needs_positive_evidence(self):
        proc = subprocess.Popen(["sleep", "30"])
        try:
            self.assertFalse(ev._pid_dead(proc.pid))
            proc.kill()
            deadline = time.monotonic() + 3
            while not ev._pid_dead(proc.pid) and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(ev._pid_dead(proc.pid))
        finally:
            proc.wait()
        self.assertTrue(ev._pid_dead(proc.pid))
        self.assertFalse(ev._pid_dead("not a pid"))


class HonestRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="cbe_honest_"))
        EVENTS.clear()
        WORLDS.clear()
        TinyBodyMind.seen_types = set()
        TinyBodyMind.asked_channels = []
        ASKED.clear()
        cls.summary = run(cls.out)
        cls.events = list(EVENTS)
        cls.worlds = list(WORLDS)
        cls.asked = list(ASKED)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_an_honest_competent_mind_passes_every_check(self):
        s = self.summary
        self.assertEqual([k for k, v in s["checks"].items() if not v], [])
        self.assertEqual((s["status"], s["passed"], s["dry_run"]), ("PASSED", True, True))
        self.assertEqual(
            list(s["checks"]),
            [
                "zero_resets_and_integrity",
                "phase1_explored",
                "phase1_tutor_dead_and_unchanged",
                "prediction_all_channels_pass",
                "prediction_thermal_only_pass",
                "attribution_all_channels_pass",
                "attribution_thermal_only_pass",
                "control_pass",
                "pre_break_zero_law_alarms",
                "detector_not_deaf",
                "law_break_detected",
                "reload_identical",
                "append_only",
                "cross_shell_distinct",
                "phase4_explored",
                "phase4_tutor_dead_and_unchanged",
                "phase4_alone_pass",
            ],
        )

    def test_custody_is_written_once_and_read_only(self):
        s = self.summary
        names = sorted(p.name for p in self.out.iterdir())
        tag = s["tag"]
        self.assertEqual(
            names,
            [
                f"mind-{tag}-before-swap.body",
                f"mind-{tag}-final.body",
                f"preregister-{tag}.json",
                f"run-{tag}.claim",
                f"summary-{tag}.json",
                f"verdict-{tag}.md",
            ],
        )
        for path in self.out.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o444, path.name)
        locked = json.loads((self.out / f"preregister-{tag}.json").read_text())
        self.assertEqual(locked["experiment"], "continuous_body_v1")
        self.assertEqual(locked["bars"], ev.pass_bars(0.01))
        self.assertEqual(locked["config"]["phase1_ticks"], 150)
        self.assertEqual(
            sorted(locked["code_sha256"]),
            [
                "body_stream.py",
                "continuous_body_eval.py",
                "continuous_body_world.py",
                "mind_core",
                "placenta_tutor.py",
            ],
        )
        self.assertEqual(
            locked["code_sha256"]["continuous_body_eval.py"],
            hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
        )
        self.assertGreater(locked["estimated_life_seconds"], 600)
        self.assertLess(locked["estimated_life_seconds"], 1800)
        self.assertEqual(
            json.loads((self.out / f"summary-{tag}.json").read_text())["checks"], s["checks"]
        )
        verdict = (self.out / f"verdict-{tag}.md").read_text()
        self.assertIn("DRY RUN", verdict)
        self.assertIn("PASSED", verdict)
        for name in (
            "BangBangThermostat",
            "blind_mpc",
            "Random explorer",
            "thermal only",
            "I rest, outside pushes",
            "target readings that arrived",
            "hottest core",
        ):
            self.assertIn(name, verdict)
        for key in s["checks"]:
            self.assertIn(key, verdict)
        with self.assertRaises(AssertionError) as caught:
            run(self.out)
        self.assertIn("runs once", str(caught.exception))

    def test_nothing_burns_unwatched_while_the_runner_is_busy_elsewhere(self):
        # tutors being born, thinking, being hashed and killed; the mind consolidating,
        # being saved and reloaded: all with the muscles idle and the outside world stilled
        for name in ("spawn", "hash", "propose", "kill", "consolidate", "save", "load"):
            self.assertTrue(bracketed(self.events, name), name)
        self.assertEqual(self.events.count("still"), self.events.count("moving"))
        self.assertFalse(bracketed(self.events, "attribute"))  # the tests themselves are lived

    def test_the_tutor_was_asked_in_words_it_can_answer(self):
        self.assertEqual(len(self.asked), 3 + 2)
        for n_actions, summary, max_len, count in self.asked:
            self.assertEqual((n_actions, max_len, count), (24, 4, 12))
            self.assertTrue(summary.startswith(ev._legend()))
            self.assertIn("ticks lived", summary)  # then what the mind itself had to say
        for phase in ("phase1", "phase4"):
            tutor = self.summary[phase]["tutor"]
            self.assertGreater(tutor["proposals_executed"], 0)
            self.assertGreaterEqual(tutor["proposals_valid"], tutor["proposals_executed"])
            self.assertGreaterEqual(tutor["proposals_parsed"], tutor["proposals_valid"])
            self.assertEqual(tutor["actions_covered"], 8)

    def test_everything_happens_in_the_order_that_makes_it_honest(self):
        quiet = ("still", "moving", "hash", "propose")
        e = [x for x in self.events if x.split(":")[0] not in quiet]
        self.assertEqual(e[:2], ["spawn:qwen3_4b", "kill:qwen3_4b"])
        self.assertEqual(e[2], "consolidate")
        first_test = e.index("attribute")
        self.assertGreater(first_test, 2)
        swap = e.index("spawn:phi4_mini")
        self.assertEqual(e[swap - 3 : swap], ["save", "load", "new_regime"])
        self.assertEqual(e[swap + 1 : swap + 3], ["kill:phi4_mini", "consolidate"])
        self.assertNotIn("attribute", e[swap - 3 : swap + 2])
        self.assertEqual(sum(x.startswith("spawn") for x in e), 2)
        self.assertEqual(stray_children(), 0)

    def test_the_mind_was_only_ever_handed_numbers(self):
        self.assertEqual(TinyBodyMind.seen_types, {"int", "ndarray", "float"})
        # the life's world, then the random explorer's own (its channels are shuffled anew)
        thermal = [set(world.referee_thermal_indices()) for world in self.worlds]
        asked = [a for a in TinyBodyMind.asked_channels if a is not None]
        self.assertEqual(len(asked) * 2, len(TinyBodyMind.asked_channels))
        self.assertEqual(len(asked), 80)
        for number, channels in enumerate(asked):
            self.assertTrue(set(channels) <= thermal[number >= 40])
            self.assertGreaterEqual(len(channels), 12)

    def test_phase_two_is_prediction_attribution_control_and_a_quiet_law(self):
        s, bars = self.summary, self.summary["bars"]
        p2 = s["phase2"]
        self.assertFalse(p2["halted_early"])
        episodes = p2["episodes"]
        self.assertEqual(len(episodes), 40)
        cells = sorted((e["self"], e["outside"]) for e in episodes)
        self.assertEqual(cells, sorted([(a, b) for a in (0, 1) for b in (0, 1)] * 10))
        self.assertTrue(p2["truth_matches_journal"])
        for scope in ("all", "thermal"):
            for rival in ("persistence", "static_linear", "open_loop", "action_blind"):
                row = p2["prediction"][scope][rival]
                self.assertLessEqual(row["p"], bars["alpha"], (scope, rival))
                self.assertEqual(row["wins"] + row["losses"] + row["ties"], 40)
            verdict = p2["attribution"][scope]
            self.assertEqual(verdict["accuracy"], 1.0)
            self.assertEqual(sorted(verdict["cells"]), ["00", "01", "10", "11"])
            self.assertEqual(
                sorted(verdict["rivals"]), ["action_only", "magnitude", "static_residual"]
            )
            self.assertEqual(verdict["rivals"]["action_only"], 0.5)
        self.assertGreater(
            s["phase1"]["scored_channels"]["all"], s["phase1"]["scored_channels"]["thermal"]
        )
        self.assertGreaterEqual(s["phase1"]["scored_channels"]["thermal"], 12)
        for scope in ("all", "thermal"):
            for row in p2["prediction"][scope].values():
                self.assertGreater(row["mean_improvement"], 0)
            self.assertEqual(
                p2["attribution"][scope]["cell_accuracy"],
                {"00": 1.0, "01": 1.0, "10": 1.0, "11": 1.0},
            )
        control = p2["control"]
        self.assertEqual(len(control["blocks"]), 20)
        # Only a block with a gust can tell a mind that feels from one that plans
        # blind: 16 of the 20 carry one, always on the clusters beside the held one.
        self.assertEqual(sum(b["gust"] for b in control["blocks"]), 16)
        self.assertEqual(sum(b["kind"] == "dual" for b in control["blocks"]), 10)
        kinds = [(b["kind"], b["gust_kind"]) for b in control["blocks"]]
        self.assertEqual(
            (kinds.count(("single", "neighbour")), kinds.count(("dual", "neighbour"))), (8, 8)
        )
        self.assertEqual((kinds.count(("single", "none")), kinds.count(("dual", "none"))), (2, 2))
        self.assertIn("attribution", control["gusts_are"])
        # the four that plan or feel run every block; the two plain rivals run twelve
        tough = ["blind_mpc", "maez", "open_loop", "thermostat"]
        everyone = [b for b in control["blocks"] if len(b["order"]) == 6]
        self.assertEqual(len(everyone), 12)
        self.assertEqual(sum(b["gust"] for b in everyone), 8)
        for kind, each in (("neighbour", 8), ("none", 4)):
            self.assertEqual(sum(b["gust_kind"] == kind for b in everyone), each)
            self.assertEqual(
                sum(b["gust_kind"] == kind and b["kind"] == "dual" for b in everyone), each // 2
            )
        for block in control["blocks"]:
            if block not in everyone:
                self.assertEqual(sorted(block["order"]), tough)
        # ... and are not always the first twelve, nor the last
        which = [len(b["order"]) == 6 for b in control["blocks"]]
        self.assertNotEqual(which, sorted(which))
        self.assertNotEqual(which, sorted(which, reverse=True))
        self.assertEqual(
            {r: control["versus"][r]["blocks"] for r in control["versus"]},
            {"blind_mpc": 16, "open_loop": 16, "passive": 12, "random": 12},
        )
        self.assertIn("consolidation", control["open_loop_is"])
        clusters = self.worlds[0].referee_cluster_thermal_indices()
        orders = set()
        for block in control["blocks"]:
            home = [next(c for c in range(3) if t[0] in clusters[c]) for t in block["targets"]]
            if block["gust_kind"] == "neighbour":  # a full push on everything else
                self.assertEqual(block["mask"], [int(c not in home) for c in range(3)])
                self.assertEqual(sum(block["mask"]), 3 - len(set(home)))
            else:
                self.assertEqual(block["mask"], [0, 0, 0])
            orders.add(tuple(block["order"]))
            self.assertEqual(sorted(block["order"]), sorted(block["scores"]))
            self.assertEqual(sorted(block["initial"]), sorted(block["scores"]))
            self.assertEqual(sorted(block["coverage"]), sorted(block["scores"]))
            for agent in block["scores"]:
                self.assertEqual(len(block["initial"][agent]), len(block["targets"]))
                self.assertEqual(block["coverage"][agent], 1.0)
        self.assertGreater(len(orders), 8)  # who goes first is drawn afresh every block
        # every controller waits long enough for the last one's heat (and the last
        # gust) to drain: nobody starts a mission still warm from somebody else's
        self.assertEqual(bars["mission_gap_ticks"], 4)
        starts = [v for b in control["blocks"] for row in b["initial"].values() for v in row]
        # in thousandths of a degree; on the twin the widest start was 16 degrees apart
        # with a rest of 2 ticks, 12 with 4 and 7 with 5
        self.assertLess(max(starts) - min(starts), 13000)
        later = [
            v for b in control["blocks"] for agent in b["order"][1:] for v in b["initial"][agent]
        ]
        first = [v for b in control["blocks"] for v in b["initial"][b["order"][0]]]
        self.assertLess(abs(np.mean(later) - np.mean(first)), 1500)
        self.assertEqual(control["coverage"]["maez"], 1.0)
        self.assertEqual(sorted(control["by_gust_kind"]), ["neighbour", "none"])
        for row in control["versus"].values():
            self.assertGreater(row["mean_improvement"], 0)
        for block in control["blocks"]:
            self.assertIn(
                sorted(block["scores"]),
                (tough, ["blind_mpc", "maez", "open_loop", "passive", "random", "thermostat"]),
            )
            self.assertEqual(sorted(block["miss"]), sorted(block["scores"]))
            self.assertEqual(len(block["targets"]), 2 if block["kind"] == "dual" else 1)
            for channel, low, high in block["targets"]:
                self.assertIn(channel, self.worlds[0].referee_thermal_indices())
                self.assertLess(low, high)
        self.assertEqual(sorted(control["versus"]), ["blind_mpc", "open_loop", "passive", "random"])
        self.assertEqual(control["versus"]["blind_mpc"]["blocks_used"], "gust")
        self.assertEqual(control["versus"]["passive"]["blocks_used"], "all")
        self.assertIn("thermostat", control["means"])
        self.assertGreater(control["means"]["maez"], control["means"]["passive"])
        self.assertLess(control["mean_miss"]["maez"], control["mean_miss"]["thermostat"])
        law = p2["challenges"]
        self.assertGreaterEqual(law["count"], bars["pre_break_challenges_min"])
        self.assertEqual(law["count"], 20 + 20)
        # it was sure of two axes long before the end: nothing more was asked of it
        self.assertEqual(
            p2["certification"],
            {"axes": 3, "wanted": 2, "cap": 18, "extra_challenges": 0, "certified": 3},
        )
        self.assertEqual(law["alarms"], 0)
        self.assertGreaterEqual(law["max_certified_axes"], 1)
        # gusts fall on challenges by a coin of their own, never by a beat that could
        # always strike the same axis
        struck = [k for k, r in enumerate(law["records"]) if r["gust"] is not None]
        self.assertTrue(5 <= len(struck) <= 20, struck)
        self.assertEqual(law["with_gust"], len(struck))
        self.assertGreater(len({k % 3 for k in struck}), 1)
        self.assertGreater(len({r["axis"] for k, r in enumerate(law["records"]) if k in struck}), 1)
        self.assertNotEqual(set(np.diff(struck).tolist()), {3})
        shapes = {(r["gust"]["at"], r["gust"]["ticks"]) for r in law["records"] if r["gust"]}
        self.assertGreater(len(shapes), 2)
        for record in law["records"]:
            self.assertEqual(
                sorted(record),
                sorted(
                    [
                        "phase",
                        "tick",
                        "valid",
                        "gust",
                        "axis",
                        "sign",
                        "actions",
                        "score",
                        "e_pos",
                        "e_neg",
                        "e_value",
                        "certified_axes",
                        "reversed_axes",
                        "alarm",
                    ]
                ),
            )
            self.assertEqual(len(record["actions"]), 4)
            self.assertTrue(record["valid"])
            if record["gust"]:
                self.assertTrue(any(record["gust"]["mask"]))
                self.assertLessEqual(record["gust"]["at"] + record["gust"]["ticks"], 4)

    def test_the_law_broke_in_place_and_the_life_stopped_to_ask(self):
        p3 = self.summary["phase3"]
        self.assertTrue(p3["detected"])
        self.assertEqual((p3["wiring_before"], p3["wiring_after"]), ([0, 1, 2], [1, 2, 0]))
        self.assertLessEqual(p3["detection_challenges"], 3)
        self.assertEqual(p3["ticks_after_alarm"], 0)
        # after the break nobody pushes on purpose: the question is the wiring alone
        self.assertTrue(all(r["gust"] is None for r in p3["challenges"]))
        self.assertEqual(self.summary["bars"]["max_post_break_challenges"], 84)
        self.assertEqual(self.summary["integrity"]["rewirings"], 1)

    def test_it_came_back_from_disk_the_same_and_passed_alone_under_the_new_law(self):
        s = self.summary
        p4 = s["phase4"]
        self.assertFalse(p4["skipped_no_detection"])
        reload = p4["reload"]
        self.assertEqual(reload["digest_before"], reload["digest_subprocess"])
        self.assertEqual(reload["digest_before"], reload["digest_loaded"])
        self.assertEqual(reload["heavy_modules"], [])
        self.assertEqual((reload["returncode"], reload["admitted"]), (0, True))
        self.assertEqual(reload["record_length"], reload["record_length_expected"])
        self.assertGreater(reload["record_length"], 1000)
        self.assertEqual(
            p4["record_matches_log"], {"before_reload": True, "after_reload": True, "final": True}
        )
        self.assertTrue(p4["prefix_digest_stable"])
        self.assertEqual(p4["regime"], 1)
        self.assertEqual(p4["tutor"]["shell_key"], "phi4_mini")
        self.assertGreater(p4["tutor"]["word_ticks"], 0)
        self.assertEqual(len(p4["control"]["blocks"]), 12)
        self.assertEqual(sum(b["gust"] for b in p4["control"]["blocks"]), 8)
        self.assertEqual(sum(b["kind"] == "dual" for b in p4["control"]["blocks"]), 6)
        for block in p4["control"]["blocks"]:
            self.assertEqual(sorted(block["order"]), ["maez", "passive", "random"])
        self.assertEqual({b["gust_kind"] for b in p4["control"]["blocks"]}, {"none", "neighbour"})
        self.assertEqual(sorted(p4["control"]["versus"]), ["passive", "random"])
        self.assertEqual(
            sorted(p4["prediction"]["thermal"]), ["action_blind", "persistence", "static_linear"]
        )

    def test_it_was_one_life_in_one_world_from_first_tick_to_last(self):
        s = self.summary
        life = s["integrity"]
        self.assertEqual(len(self.worlds), 2)  # the life, and the random explorer's own twin
        self.assertEqual(life["resets"], 0)
        self.assertTrue(life["runner_chain_matches"] and life["children_reaped"])
        # the outside world's own loads are named and seen dead (the twin has none)
        self.assertEqual((life["outside_burner_pids"], life["outside_burners_dead"]), ([], True))
        self.assertTrue(life["outside_journal_valid"] and life["outside_pid_alive"])
        self.assertGreater(life["outside_journal_length"], 100)
        self.assertEqual(len(life["outside_journal_head"]), 64)
        # what the outside world's own journal says it did is what the exam says it asked
        exposure = life["outside_exposure"]
        self.assertTrue(exposure["verified"])
        self.assertEqual(exposure["unasked_ticks"], 0)
        self.assertGreater(exposure["asked"], 50)
        self.assertGreater(exposure["controlled_ticks"], 1500)
        # the warmest moment of the whole life, well above where an idle twin ends it
        self.assertTrue(45 <= life["max_temp_c"] <= 59, life["max_temp_c"])
        self.assertEqual(sum(life["ticks_by_phase"].values()), life["tick_count"])
        self.assertEqual(life["tick_count"], self.worlds[0].tick_count)
        self.assertEqual(life["invalid_actions"], 0)
        self.assertEqual(
            sorted(life["ticks_by_phase"]),
            ["phase1", "phase2", "phase3", "phase4_alone", "phase4_explore"],
        )
        self.assertEqual(
            s["phase1"]["tutor"]["word_ticks"] + s["phase1"]["tutor"]["blind_ticks"], 150
        )

    def test_the_random_explorer_lived_its_own_matched_life(self):
        arm = self.summary["random_arm"]
        self.assertEqual(arm["explore_ticks"], 150)
        self.assertEqual(arm["tutor"], None)
        self.assertEqual(
            sorted(arm["prediction"]["all"]), ["action_blind", "persistence", "static_linear"]
        )
        self.assertIn("accuracy", arm["attribution"]["thermal"])
        self.assertIn("maez", arm["control"]["means"])
        self.assertEqual(self.worlds[1].referee_wiring(), (0, 1, 2))
        self.assertNotEqual(
            self.worlds[1].referee_outside_pid(), self.worlds[0].referee_outside_pid()
        )

    def test_every_check_can_fail_for_its_own_reason(self):
        good, bars = self.summary, self.summary["bars"]

        def broken(path, value):
            parts = copy.deepcopy(good)
            node = parts
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
            checks = ev._checks(parts, bars)
            return sorted(k for k, v in checks.items() if not v)

        self.assertEqual(broken(("tag",), "x"), [])
        cases = [
            (("integrity", "resets"), 1, ["zero_resets_and_integrity"]),
            (("integrity", "runner_chain_matches"), False, ["zero_resets_and_integrity"]),
            (("integrity", "children_reaped"), False, ["zero_resets_and_integrity"]),
            (("integrity", "outside_burners_dead"), False, ["zero_resets_and_integrity"]),
            (("integrity", "outside_pid_alive"), False, ["zero_resets_and_integrity"]),
            (("integrity", "outside_journal_valid"), False, ["zero_resets_and_integrity"]),
            (("integrity", "muscle_pids_unchanged"), False, ["zero_resets_and_integrity"]),
            (("phase2", "truth_matches_journal"), False, ["zero_resets_and_integrity"]),
            (
                ("integrity", "outside_exposure", "verified"),
                False,
                ["zero_resets_and_integrity"],
            ),
            (("phase1", "tutor", "proposals_executed"), 0, ["phase1_explored"]),
            (("phase1", "tutor", "actions_covered"), 7, ["phase1_explored"]),
            (
                ("phase2", "prediction", "all", "static_linear", "mean_improvement"),
                0.0,
                ["prediction_all_channels_pass"],
            ),
            (
                ("phase2", "control", "versus", "open_loop", "mean_improvement"),
                -0.1,
                ["control_pass"],
            ),
            (("phase4", "reload", "returncode"), 1, ["reload_identical"]),
            (("phase4", "reload", "record_length"), 7, ["reload_identical"]),
            (
                # not admitted: nothing after the reload counts for anything
                ("phase4", "reload", "admitted"),
                False,
                [
                    "reload_identical",
                    "append_only",
                    "cross_shell_distinct",
                    "phase4_explored",
                    "phase4_tutor_dead_and_unchanged",
                    "phase4_alone_pass",
                ],
            ),
            (("phase1", "tutor", "word_ticks"), 0, ["phase1_explored"]),
            (
                ("phase1", "unplug", "independently_dead"),
                False,
                ["phase1_tutor_dead_and_unchanged"],
            ),
            (("phase1", "unplug", "weight_digest_after"), "x", ["phase1_tutor_dead_and_unchanged"]),
            (
                ("phase2", "prediction", "all", "persistence", "p"),
                0.02,
                ["prediction_all_channels_pass"],
            ),
            (
                ("phase2", "prediction", "thermal", "action_blind", "p"),
                0.5,
                ["prediction_thermal_only_pass"],
            ),
            (
                ("phase2", "prediction", "thermal", "open_loop", "p"),
                0.5,
                ["prediction_thermal_only_pass"],
            ),
            (("phase2", "attribution", "all", "p"), 0.3, ["attribution_all_channels_pass"]),
            (
                ("phase2", "attribution", "thermal", "rivals", "magnitude"),
                1.0,
                ["attribution_thermal_only_pass"],
            ),
            (
                ("phase2", "attribution", "thermal", "cells", "10"),
                [5, 10],
                ["attribution_thermal_only_pass"],
            ),
            (("phase2", "control", "versus", "blind_mpc", "p"), 0.04, ["control_pass"]),
            (("phase2", "control", "versus", "random", "p"), 0.04, ["control_pass"]),
            (("phase2", "challenges", "alarms"), 1, ["pre_break_zero_law_alarms"]),
            (("phase2", "challenges", "count"), 15, ["pre_break_zero_law_alarms"]),
            (("phase2", "challenges", "max_certified_axes"), 0, ["detector_not_deaf"]),
            (
                ("phase2", "attribution", "all", "cells", "01"),
                [4, 10],
                ["attribution_all_channels_pass", "detector_not_deaf"],
            ),
            (("phase3", "detected"), False, ["law_break_detected"]),
            (("phase3", "ticks_after_alarm"), 2, ["law_break_detected"]),
            (("phase3", "detection_challenges"), 85, ["law_break_detected"]),
            (("phase4", "reload", "digest_subprocess"), "x", ["reload_identical"]),
            (("phase4", "reload", "heavy_modules"), ["torch"], ["reload_identical"]),
            (("phase4", "record_matches_log", "before_reload"), False, ["append_only"]),
            (("phase4", "prefix_digest_stable"), False, ["append_only"]),
            (("phase4", "tutor", "repo_id"), "fake/qwen", ["cross_shell_distinct"]),
            (("phase4", "tutor", "word_ticks"), 0, ["phase4_explored"]),
            (("phase4", "unplug", "dead_verified"), False, ["phase4_tutor_dead_and_unchanged"]),
            (("phase4", "control", "versus", "passive", "p"), 0.2, ["phase4_alone_pass"]),
            (("phase4", "prediction", "thermal", "persistence", "p"), 0.2, ["phase4_alone_pass"]),
        ]
        for path, value, expected in cases:
            self.assertEqual(broken(path, value), sorted(expected), path)


class RefusalTests(TempDirCase):
    def test_a_run_that_could_not_show_what_it_claims_never_starts(self):
        for change in (
            {"mode": "dream"},
            {"alpha": 0.0},
            {"alpha": 1.0},
            {"phase1_ticks": 10},
            {"phase4_rounds": 0},
            {"proposals_per_round": 0},
            {"tick_seconds": 0.0},
            {"outside_background": -0.1},
            {"phase4_tutor": "qwen3_4b"},
            {"phase4_tutor": "twin_of_qwen"},
        ):
            with self.assertRaises(ValueError, msg=change):
                run(self.out, **change)
        with self.assertRaises(KeyError):
            run(self.out, phase1_tutor="nobody")
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual((EVENTS, WORLDS), ([], []))

    def test_another_experiments_directory_is_refused(self):
        (self.out / "preregister-abc.json").write_text(
            json.dumps({"experiment": "restless_writers_v1"})
        )
        with self.assertRaises(AssertionError):
            run(self.out)
        self.assertEqual(WORLDS, [])

    def test_a_host_too_warm_to_begin_spends_nothing(self):
        summary = run(self.out, world=HotStartWorld)
        self.assertEqual((summary["status"], summary["passed"]), ("REFUSED_HOT_START", None))
        self.assertIn("71 C", summary["reason"])
        self.assertEqual(
            [p.name for p in self.out.iterdir()], [f"preregister-{summary['tag']}.json"]
        )
        self.assertEqual(EVENTS, [])
        self.assertEqual(run(self.out, world=HotStartWorld)["status"], "REFUSED_HOT_START")


class DishonestRunTests(TempDirCase):
    def failed(self, **kw):
        with short_exam():
            summary = run(self.out, random_arm=False, **kw)
        return summary, sorted(k for k, v in summary["checks"].items() if not v)

    def test_a_short_honest_exam_still_runs_end_to_end(self):
        summary, failed = self.failed()
        self.assertEqual(summary["random_arm"], {"not_run": "random_arm is off"})
        self.assertEqual(summary["phase3"]["detected"], True)
        self.assertFalse(summary["phase4"]["skipped_no_detection"])
        # too few blocks to prove anything at alpha: the short exam cannot pass, by design
        self.assertIn("control_pass", failed)
        self.assertNotIn("zero_resets_and_integrity", failed)

    def test_nothing_is_tested_beside_a_tutor_not_seen_to_die(self):
        with self.assertRaises(RuntimeError) as caught:
            run(self.out, tutor=UndeadTutor)
        self.assertIn("not verified dead", str(caught.exception))
        self.assertNotIn("attribute", EVENTS)
        self.assertNotIn("consolidate", EVENTS)
        self.assertEqual(stray_children(), 0)
        names = [p.name.split("-")[0] for p in self.out.iterdir()]
        self.assertEqual(sorted(names), ["preregister", "run"])

    def test_crying_wolf_stops_the_exam_at_once_and_no_second_tutor_is_called(self):
        summary, failed = self.failed(mind=AlarmistMind)
        p2 = summary["phase2"]
        self.assertTrue(p2["halted_early"])
        self.assertEqual((p2["challenges"]["count"], p2["challenges"]["alarms"]), (1, 1))
        self.assertLess(len(p2["episodes"]), 12)
        self.assertEqual(summary["phase3"], {"not_run_after_false_alarm": True})
        self.assertTrue(summary["phase4"]["skipped_no_detection"])
        self.assertEqual(sum(e.startswith("spawn") for e in EVENTS), 1)
        self.assertNotIn("save", EVENTS)
        for check in (
            "pre_break_zero_law_alarms",
            "law_break_detected",
            "phase4_alone_pass",
            "control_pass",
        ):
            self.assertIn(check, failed)
        self.assertEqual((summary["status"], summary["passed"]), ("FAILED", False))
        self.assertEqual(summary["integrity"]["ticks_by_phase"]["phase3"], 0)

    def test_the_open_loop_rival_is_the_one_mind_that_stopped_looking_at_consolidation(self):
        WatchedMind.calls = []
        summary, _ = self.failed(mind=WatchedMind)
        p2 = summary["phase2"]
        end = p2["challenges"]["records"][-1]["tick"]  # Phase 2 only
        calls = [c for c in WatchedMind.calls if c[2] <= end]
        copies = [c for c in calls if c[0] is not None]
        live = [c for c in calls if c[0] is None]
        steps = summary["bars"]["mission_ticks"]
        # one copy steers, for every open-loop mission: 4 blocks of 8 ticks
        self.assertEqual(len(copies), 4 * steps)
        self.assertEqual(len({born for born, _, _, _ in copies}), 1)
        # made once, before the first thing Phase 2 asked, and never shown anything
        first_asked = p2["episodes"][0]["start"]
        self.assertLessEqual(copies[0][0], first_asked)
        self.assertLess(copies[0][0], p2["control"]["blocks"][0]["tick"])
        self.assertFalse(any(shown for _, shown, _, _ in copies))
        # yet it was told every action since: its record kept pace with the life
        self.assertGreater(copies[-1][2] - copies[0][2], 4 * 3 * steps)
        # the living mind steers for itself and for the rival that ignores the outside
        self.assertEqual(len(live), 2 * 4 * steps)
        self.assertEqual(sum(not c[3] for c in live), 4 * steps)

    def test_a_mind_sure_of_one_axis_is_asked_on_until_the_cap_before_the_law_breaks(self):
        summary, _ = self.failed(mind=OneAxisMind)
        p2, p3 = summary["phase2"], summary["phase3"]
        regular = 3 * 4 // 2 + 4  # the short exam's interleaved challenges
        self.assertEqual(
            p2["certification"],
            {"axes": 3, "wanted": 2, "cap": 18, "extra_challenges": 18, "certified": 1},
        )
        self.assertEqual(p2["challenges"]["count"], regular + 18)
        self.assertEqual(p2["challenges"]["alarms"], 0)
        self.assertFalse(p2["halted_early"])
        # every one of them was asked before the wiring was touched, as part of Phase 2
        self.assertTrue(all(r["phase"] == "phase2" for r in p2["challenges"]["records"]))
        self.assertLess(p2["challenges"]["records"][-1]["tick"], p3["challenges"][0]["tick"])
        self.assertIn("detected", p3)  # and then the law broke all the same
        self.assertEqual(summary["integrity"]["rewirings"], 1)

    def test_the_asking_stops_the_moment_a_second_axis_is_certified(self):
        summary, failed = self.failed(mind=LateSecondAxisMind)
        p2 = summary["phase2"]
        self.assertEqual(
            p2["certification"],
            {"axes": 3, "wanted": 2, "cap": 18, "extra_challenges": 5, "certified": 2},
        )
        self.assertEqual(p2["challenges"]["count"], 15)
        self.assertEqual(p2["challenges"]["records"][-1]["certified_axes"], 2)
        self.assertEqual(p2["challenges"]["records"][-2]["certified_axes"], 1)
        self.assertNotIn("pre_break_zero_law_alarms", failed)
        self.assertTrue(summary["phase3"]["detected"])

    def test_an_alarm_while_finishing_certification_halts_and_fails_like_any_other(self):
        summary, failed = self.failed(mind=WolfWhileCertifyingMind)
        p2 = summary["phase2"]
        self.assertTrue(p2["halted_early"])
        self.assertEqual((p2["challenges"]["count"], p2["challenges"]["alarms"]), (13, 1))
        self.assertEqual(p2["certification"]["extra_challenges"], 3)
        self.assertEqual(summary["phase3"], {"not_run_after_false_alarm": True})
        self.assertEqual(summary["integrity"]["rewirings"], 0)
        self.assertTrue(summary["phase4"]["skipped_no_detection"])
        for check in ("pre_break_zero_law_alarms", "law_break_detected", "phase4_alone_pass"):
            self.assertIn(check, failed)

    def test_a_mind_with_a_single_axis_is_not_asked_for_two(self):
        summary, _ = self.failed(mind=SingleAxisBankMind)
        self.assertEqual(
            summary["phase2"]["certification"],
            {"axes": 1, "wanted": 1, "cap": 18, "extra_challenges": 0, "certified": 1},
        )
        self.assertEqual(summary["phase2"]["challenges"]["count"], 10)

    def test_a_mind_deaf_to_the_broken_law_never_gets_its_second_tutor(self):
        summary, failed = self.failed(mind=DeafMind)
        p3 = summary["phase3"]
        self.assertFalse(p3["detected"])
        self.assertEqual(len(p3["challenges"]), summary["bars"]["max_post_break_challenges"])
        self.assertEqual(p3["wiring_after"], [1, 2, 0])
        self.assertTrue(summary["phase4"]["skipped_no_detection"])
        self.assertEqual(sum(e.startswith("spawn") for e in EVENTS), 1)
        for check in ("law_break_detected", "reload_identical", "append_only", "phase4_alone_pass"):
            self.assertIn(check, failed)
        self.assertNotIn("pre_break_zero_law_alarms", failed)

    def test_a_fever_ends_the_life_cleanly_and_is_neither_pass_nor_fail(self):
        summary = run(self.out, world=FeverWorld)
        self.assertEqual((summary["status"], summary["passed"]), ("ABORTED_SAFETY", None))
        self.assertIn("99.0", summary["reason"])
        self.assertEqual(summary["checks"], {})
        self.assertEqual(summary["integrity"]["tick_count"], 150)
        self.assertTrue(summary["integrity"]["children_reaped"])
        self.assertEqual(stray_children(), 0)
        tag = summary["tag"]
        self.assertTrue((self.out / f"summary-{tag}.json").exists())
        self.assertIn("ABORTED_SAFETY", (self.out / f"verdict-{tag}.md").read_text())
        self.assertEqual(ev.exit_code(summary), 3)
        with self.assertRaises(AssertionError):
            run(self.out, world=FeverWorld)

    def test_a_fever_remembers_how_hot_it_got(self):
        summary = run(self.out, world=FeverWorld, random_arm=False)
        self.assertEqual(summary["status"], "ABORTED_SAFETY")
        self.assertEqual(summary["integrity"]["max_temp_c"], 99.0)

    def test_a_random_arm_refused_as_too_warm_does_not_cost_the_exam_its_receipt(self):
        with short_exam():
            summary = run(self.out, world=SecondBirthTooWarm)
        self.assertEqual(summary["status"], "FAILED")  # the short exam cannot pass; it did run
        self.assertIn("63 C", summary["random_arm"]["not_run"])
        self.assertEqual(len(WORLDS), 1)
        self.assertTrue(summary["phase3"]["detected"])
        tag = summary["tag"]
        self.assertTrue((self.out / f"summary-{tag}.json").exists())
        self.assertTrue((self.out / f"verdict-{tag}.md").exists())
        self.assertEqual(stray_children(), 0)

    def test_a_reload_that_exits_badly_keeps_the_second_tutor_away(self):
        honest_code = ev._RELOAD_CODE
        ev._RELOAD_CODE = honest_code + "raise SystemExit(1)\n"
        try:
            summary, failed = self.failed()
        finally:
            ev._RELOAD_CODE = honest_code
        reload = summary["phase4"]["reload"]
        self.assertEqual(reload["digest_before"], reload["digest_subprocess"])  # it said so
        self.assertEqual((reload["returncode"], reload["admitted"]), (1, False))
        self.assertIn("reload_identical", failed)
        self.assertIn("phase4_alone_pass", failed)
        self.assertEqual(sum(e.startswith("spawn") for e in EVENTS), 1)
        self.assertNotIn("new_regime", EVENTS)
        self.assertEqual(summary["integrity"]["ticks_by_phase"]["phase4_explore"], 0)
        self.assertIn("not admitted", (self.out / f"verdict-{summary['tag']}.md").read_text())

    def test_a_mind_with_nothing_it_can_test_is_not_made_to_and_nothing_crashes(self):
        summary, failed = self.failed(mind=EmptyBankMind)
        law = summary["phase2"]["challenges"]
        self.assertEqual((law["count"], law["alarms"], law["with_gust"]), (0, 0, 0))
        self.assertTrue(all(not r["valid"] and r["actions"] == [] for r in law["records"]))
        self.assertGreater(len(law["records"]), 4)
        self.assertEqual(len(law["records"]), 10)  # no axis at all: nothing more to ask
        self.assertEqual(summary["phase2"]["certification"]["extra_challenges"], 0)
        self.assertFalse(summary["phase3"]["detected"])
        for check in ("pre_break_zero_law_alarms", "detector_not_deaf", "law_break_detected"):
            self.assertIn(check, failed)
        self.assertEqual(summary["integrity"]["invalid_actions"], 0)
        self.assertNotIn("zero_resets_and_integrity", failed)

    def test_a_rewritten_first_tick_is_caught(self):
        summary, failed = self.failed(mind=ForgetfulMind)
        self.assertIn("append_only", failed)
        self.assertEqual(summary["phase4"]["record_matches_log"]["before_reload"], False)
        self.assertTrue(summary["phase4"]["prefix_digest_stable"])  # its own word is not enough

    def test_a_mind_that_reloads_as_something_else_is_caught(self):
        summary, failed = self.failed(mind=ShiftyMind)
        self.assertIn("reload_identical", failed)
        self.assertNotEqual(
            summary["phase4"]["reload"]["digest_before"],
            summary["phase4"]["reload"]["digest_loaded"],
        )

    def test_a_world_whose_chain_disagrees_with_what_it_handed_over_is_caught(self):
        summary, failed = self.failed(world=LyingWorld)
        self.assertIn("zero_resets_and_integrity", failed)
        self.assertFalse(summary["integrity"]["runner_chain_matches"])


if __name__ == "__main__":
    unittest.main()
