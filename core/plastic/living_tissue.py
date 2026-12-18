"""Unified Living Tissue v3 core: one continuously adapting numerical tissue.

Leaf module. numpy only, plus ``bridge_proto1`` for the two socket types. No
language model, no daemon, no service, no file outside the path a caller hands
to ``save``/``load``. Channels are unnamed indices; values have no units. The
only things the tissue is told are arrays of numbers and how much body time
passed (``dt``), and every timescale it has is counted in units of its own
first tick interval, so seconds versus minutes is the same life.

One step (``observe``) moves every part together:

* Liquid predictive units. Each channel has a trace ``h`` relaxing toward the
  normalized value with its own continuous, input-dependent time constant
  ``tau_i = exp(theta_i + liquid_i * |surprise_i|)``, learned online by a scalar
  RTRL-style eligibility on next-tick prediction error (cf. Hasani et al., Liquid
  Time-constant Networks, arXiv 2006.04439). The eligibility is exact with
  respect to theta and liquid at the surprise inputs that occurred; it does NOT
  differentiate through the surprise-dependent feedback (u depends on the
  prediction, which depends on h). One shared birth value, no grid.
* Normalization. A value's surprise is its departure from the channel's own
  lived mean, measured against the lived spread *including* the share this one
  tick earns in that spread (its weight ``max(1/count, one birth tick of the
  slow horizon)``). So it is unit- and offset-free, a first departure from a
  perfectly constant history is felt at full strength, and it can never exceed
  ``1/sqrt(weight)``: the bound is the tissue's own memory length, not a clip.
* Body clock. ``dt`` enters the exponential integration directly, and ``log dt``
  is itself an interoceptive channel: a slow tick is felt as surprise, with no
  guard code.
* Anahata hum. A Hopf limit cycle (exact closed form) that keeps turning in
  silence and is part of every feature vector, so the tissue never boots from
  zero.
* Vasana. Fast surprise-gated synapses (normalized LMS) relax with time; slow
  synapses change only by receiving part of the fast ones in a settled burst
  (Bhavanga -> Javana) when a surprise episode completes. Slow weights are
  never reset or overwritten (Decision 12): the burst MOVES weight from fast to
  slow, so the prediction is unchanged at the moment of imprinting.
* Abhava. Each channel learns its arrival cadence. Overdue but within its own
  lived longest gap is NOT-YET; beyond anything it has ever done is GONE.
  Never-arrived channels carry no expectation. The boundary is the channel's
  own biography, not a constant.
* Three gunas (rajas activity, sattva discernment, tamas stillness) on a
  simplex under replicator dynamics with a cyclic fuel/restrain matrix (Wu
  Xing / rock-paper-scissors). Undriven, they rest at one third each: tamas is
  a third of health. Drives are bounded relative differences of the tissue's
  own quantities against their own slow averages.
* Agni / Ama. Intake ``agni / (agni + ama)`` throttles plasticity. Ama is
  ingested surprise; it is digested only when Svapna replay makes held-out
  replayed experience more predictable, which also feeds Agni. Replay's effect
  is the bounded symmetric relative change ``(before - after) / (before +
  after)`` in held-out error; a pass that made it worse is undone, never
  imprinted, and only dims Agni by at most a factor ``e``. Noise cannot be
  digested, so intake falls; there is no cutoff anywhere.
* Rest regimes (Mandukya). ``observe`` is waking. ``rest`` replays (Svapna)
  while replay keeps helping, then settles objectlessly (Sushupti): no replay,
  no plasticity, fast weights and expectations relax, the hum continues.
* Nirodha restraint. Updates sourced from the tissue's own echo (the bridge
  saying back what it emitted) may never move it along what it believes right
  now: that component is removed exactly. What remains is damped by a soft
  restraint memory ``(I + R / E)^-1``, where ``R`` is a channels x channels
  positive semidefinite sum of the outer products of everything withheld (so
  non-orthogonal withheld directions stay independently represented) and ``E``
  is the running belief energy in the same quadratic units (so the operator is
  scale-free). Replaying a withheld direction is damped in proportion to how
  much of it was withheld; a direction never withheld passes untouched. ``R``
  relaxes on the slow horizon whenever plastic time passes, so the tissue is
  never permanently deaf to the bridge. The summed counter-trace keeps the
  record; nothing is deleted. Reality-sourced learning is not restrained. An echo changes nothing while the tissue rests or
  is ``frozen()``. The echo scale is the ratio of running echo and belief
  energies, each including the current echo's own share (the same self-bounded
  pattern as normalization), so a freak first echo cannot lock in a scale and
  no single echo can be heard louder than ``1/sqrt(its weight)`` beliefs; a
  refused (avaktavya) echo never touches it.
* Sakshin witness. Non-plastic accumulators of interpretation movement by
  source: reality, replay, echo, settling. Read by nobody inside the tissue.
* Anekantavada growth. Each base weight's gradient is decomposed into a
  consistent part, a coherent-but-switching part and sampling noise. When the
  switching part dominates, the pair is only NOMINATED: a shadow latent is put
  on trial and must improve the base prediction prospectively (scored with the
  slope it had BEFORE seeing each tick) over two consecutive windows of SCORED
  evidence before it may claim a slot. A window is counted in scored
  predictions, not in elapsed time: only waking, plastic ticks on which both
  the target and the cue were actually observed advance it. A failed trial frees its slot and clears the
  pair's clash evidence. An admitted concept is a zero-initialised weight
  column fed by a latent that tracks the CURRENT local relation of that pair
  (fast regression of the residual), so both views are held instead of
  averaged. Concept latents are state, so they keep inferring under
  ``frozen()`` (from observed cues only); trials pause there.
* Ji. Lived range, level and velocity per channel give the remaining room in
  the direction of travel and the time to reach it: equal levels with opposite
  headroom are different perceptions.
* Socket. ``emit_experience_ingredients`` -> ``bridge_proto1.ExperienceIngredients``
  describing ONE completed episode: the expectation held before the last tick,
  the departure on that tick (typed absence for channels that did not arrive),
  and the change that tick's learning made to that same expectation.
  ``receive_bridge_echo(echo, avaktavya=)``.
  ``avaktavya=True`` withholds the whole echo: private concepts stay exactly as
  they are and keep growing.

What this is not: it is not wired into Maez, it has never seen a real body, and
every coupling choice below is an architecture decision listed in
``CONSTANT_AUDIT``.
"""

from __future__ import annotations

import contextlib
import math
import os
from pathlib import Path

import numpy as np

if __package__:
    from .bridge_proto1 import ExperienceIngredients
else:
    from bridge_proto1 import ExperienceIngredients

# ── architecture (initial conditions and budgets; see CONSTANT_AUDIT) ─────────
TAU_BIRTH_TICKS = 4.0  # every liquid unit is born with this time constant
FAST_TICKS = 8.0  # horizon of fast synapses, fast surprise, slopes, hum relaxation
SLOW_TICKS = 256.0  # horizon of slow statistics; also Agni's birth size
HUM_PERIOD_TICKS = 64.0  # Anahata limit-cycle period
HUM_AMPLITUDE = 1.0  # Anahata limit-cycle radius (normalized units)
CONCEPT_CAPACITY = 8  # most concepts one tissue may grow
REPLAY_CAPACITY = 64  # recent experiences kept for Svapna
# Cyclic fuel (+1) and restraint (-1) between rajas, sattva, tamas.
GUNA_CYCLE = np.array([[0, -1, 1], [1, 0, -1], [-1, 1, 0]], dtype=np.float64)
SCHEMA = 4

MODES = ("waking", "svapna", "sushupti")

CONSTANT_AUDIT = {
    0: "structural: zero initial state, index, sign comparison, waking mode index",
    1: "structural: unity, index, first-sample rate 1/count, schema version, "
    "guna coupling sign (+1 fuel / -1 restraint)",
    2: "mathematical: two absence types, two-dimensional hum plane, EMA sampling "
    "variance a/(2-a), Hopf radial exponent, svapna even/odd split; structural: "
    "index (tamas, sushupti regime)",
    3: "structural: index of the settling witness sum and of the clash noise statistic",
    4: "structural: four witness sources (reality, replay, echo, settling) and four clash "
    "statistics, checkpoint schema version / architecture-init: TAU_BIRTH_TICKS = 4.0, the "
    "single shared birth time constant",
    8: "architecture-init: FAST_TICKS / budget: CONCEPT_CAPACITY",
    64: "architecture-init: HUM_PERIOD_TICKS / budget: REPLAY_CAPACITY",
    256.0: "architecture-init: SLOW_TICKS, also Agni's birth size in surprise-ticks and "
    "the number of scored predictions in one concept-trial window",
}


def _ease(dt, ticks, birth):
    """Fraction of the way an exponential relaxation of ``ticks`` birth intervals moves in ``dt``."""
    return -math.expm1(-dt / (ticks * birth))


def _rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def _span_part(v, *directions):
    """Orthogonal projection of ``v`` onto the span of ``directions`` (numerical rank).

    Directions are taken as unit vectors first, so the rank test is scale-free."""
    stack = np.stack(directions, axis=1)
    norms = np.linalg.norm(stack, axis=0)
    stack = stack[:, norms > 0] / norms[norms > 0]
    if not stack.size:
        return np.zeros_like(v)
    basis, sizes, _ = np.linalg.svd(stack, full_matrices=False)
    keep = sizes > sizes[0] * max(stack.shape) * np.finfo(np.float64).eps
    basis = basis[:, keep]
    return basis @ (basis.T @ v)


class LivingTissue:
    """One tissue over ``n_channels`` unnamed channels plus its own tick interval."""

    _SCALARS = (
        "birth",
        "t",
        "ticks",
        "regime",
        "plastic",
        "grown",
        "agni",
        "ama",
        "intake_slow",
        "sf",
        "ss",
        "episode",
        "buf_count",
        "passes",
        "have_pred",
        "echo_heard_energy",
        "echo_belief_energy",
        "emitted",
        "heard",
        "unsaid",
        "last_dream_gain",
    )
    _ARRAYS = (
        "mean",
        "var",
        "count",
        "arrivals",
        "last_seen",
        "gap_mean",
        "gap_max",
        "gap_now",
        "h",
        "theta",
        "liquid",
        "elig",
        "time_power",
        "u",
        "hum",
        "slow",
        "fast",
        "mask",
        "pairs",
        "slope",
        "clash",
        "gunas",
        "buf_phi",
        "buf_target",
        "buf_seen",
        "phi",
        "pred",
        "pred_base",
        "err",
        "present",
        "response",
        "level",
        "lo",
        "hi",
        "vel",
        "before_pred",
        "before_phi",
        "before_h",
        "emit_h",
        "emit_phi",
        "trial_pair",
        "trial_slope",
        "trial_gain",
        "trial_left",
        "trial_passed",
        "nirodha",
        "nirodha_cov",
        "witness_sum",
    )

    def __init__(
        self,
        n_channels,
        *,
        seed=0,
        concept_capacity=CONCEPT_CAPACITY,
        replay_capacity=REPLAY_CAPACITY,
        restraint=True,
        concept_growth=True,
    ):
        n, k, b = int(n_channels), int(concept_capacity), int(replay_capacity)
        if n < 1 or k < 0 or b < 1:
            raise ValueError(
                "need at least one channel, a non-negative concept budget and a replay slot"
            )
        self.config = (n, int(seed), k, b, bool(restraint), bool(concept_growth))
        c = n + 1  # the last channel is the tissue's own tick interval
        self.n, self.c, self.k, self.b = n, c, k, b
        self.f0 = c + 2 * c + 2  # values, two absence types, hum plane
        f = self.f0 + k
        self.seed, self.restraint, self.concept_growth = (
            int(seed),
            bool(restraint),
            bool(concept_growth),
        )

        self.birth, self.t, self.ticks, self.regime, self.plastic = 0.0, 0.0, 0, 0, True
        # normalization (per channel, from its own lived statistics)
        self.mean, self.var, self.count = np.zeros(c), np.zeros(c), np.zeros(c)
        # cadence and absence
        self.arrivals, self.last_seen = np.zeros(c), np.zeros(c)
        self.gap_mean, self.gap_max, self.gap_now = np.zeros(c), np.zeros(c), np.zeros(c)
        # liquid units
        self.h, self.theta, self.liquid, self.u = np.zeros(c), np.zeros(c), np.zeros(c), np.zeros(c)
        self.elig, self.time_power = np.zeros((2, c)), np.zeros((2, c))
        # Anahata: born humming
        self.hum = np.array([HUM_AMPLITUDE, 0.0])
        # synapses: slow (biography) + fast (surprise-gated); own value is predicted by h, not by weights
        self.slow, self.fast = np.zeros((c, f)), np.zeros((c, f))
        self.mask = np.ones((c, f))
        self.mask[np.arange(c), np.arange(c)] = 0.0
        # concepts
        self.pairs = np.full((k, 2), -1, dtype=np.int64)
        self.grown = 0
        self.slope = np.zeros((2, k))
        self.clash = np.zeros(
            (4, c, self.f0)
        )  # fast mean, slow mean, slow fast-mean energy, slow noise
        # concept trials: nominated pairs proving themselves prospectively before admission
        self.trial_pair = np.full((k, 2), -1, dtype=np.int64)
        self.trial_slope, self.trial_gain = np.zeros((2, k)), np.zeros(k)
        self.trial_left, self.trial_passed = np.zeros(k), np.zeros(k)
        # regulation
        self.agni, self.ama, self.intake_slow = SLOW_TICKS, 0.0, 1.0
        self.sf, self.ss, self.episode = 0.0, 0.0, False
        self.gunas = np.full(len(GUNA_CYCLE), 1.0 / len(GUNA_CYCLE))
        # Svapna store
        self.buf_phi, self.buf_target, self.buf_seen = (
            np.zeros((b, f)),
            np.zeros((b, c)),
            np.zeros((b, c)),
        )
        self.buf_count, self.passes, self.last_dream_gain = 0, 0, 0.0
        # current moment
        self.phi, self.pred, self.pred_base = np.zeros(f), np.zeros(c), np.zeros(c)
        self.err, self.present, self.response = np.zeros(c), np.zeros(c), np.zeros(c)
        self.have_pred = False
        # the last completed episode: what was expected before it, from which trace and features
        self.before_pred, self.before_h, self.before_phi = np.zeros(c), np.zeros(c), np.zeros(f)
        # ji
        self.level, self.lo, self.hi = np.full(c, np.nan), np.full(c, np.nan), np.full(c, np.nan)
        self.vel = np.zeros(c)
        # socket
        self.emit_h, self.emit_phi = np.zeros(c), np.zeros(f)
        self.echo_heard_energy, self.echo_belief_energy = 0.0, 0.0
        self.emitted, self.heard, self.unsaid = 0, 0, 0
        # Nirodha: summed counter-trace (the record) and soft restraint memory R (relaxes)
        self.nirodha, self.nirodha_cov = np.zeros(c), np.zeros((c, c))
        # Sakshin: reality, replay, echo, settling
        self.witness_sum = np.zeros(4)

    # ── public perception ──────────────────────────────────────────────────

    @property
    def intake(self):
        return self.agni / (self.agni + self.ama)

    def time_constants(self):
        """Current liquid time constants in body-time units (input-dependent)."""
        return np.exp(self.theta + self.liquid * self.u)

    def liquid_sensitivity(self):
        return self.liquid.copy()

    def absence(self):
        """(not_yet, gone) strengths for the unnamed input channels, at this moment."""
        not_yet, gone = self._absence_now()
        return not_yet[: self.n], gone[: self.n]

    def ji(self):
        """(level, horizon): body time until the lived range is left in the direction of travel."""
        room = np.where(self.vel > 0, self.hi - self.level, self.level - self.lo)
        speed = np.abs(self.vel)
        horizon = np.full(self.c, np.inf)
        moving = speed > 0
        horizon[moving] = room[moving] / speed[moving]
        horizon[np.isnan(self.level)] = np.nan
        return self.level[: self.n].copy(), horizon[: self.n]

    def hum_amplitude(self):
        return float(np.hypot(*self.hum))

    def hum_phase(self):
        return float(np.arctan2(self.hum[1], self.hum[0]))

    def slow_weights(self):
        return self.slow.copy()

    def fast_weights(self):
        return self.fast.copy()

    def restraint_trace(self):
        return self.nirodha.copy()

    def restraint_covariance(self):
        """Soft restraint memory R: what has been withheld from echoes, by direction."""
        return self.nirodha_cov.copy()

    def concepts(self):
        return [tuple(int(v) for v in self.pairs[i]) for i in range(self.grown)]

    def concept_state(self):
        cols = slice(self.f0, self.f0 + self.k)
        return {
            "pairs": self.pairs.copy(),
            "grown": np.array(self.grown),
            "slope": self.slope.copy(),
            "slow": self.slow[:, cols].copy(),
            "fast": self.fast[:, cols].copy(),
            "clash": self.clash.copy(),
        }

    def witness(self):
        reality, replay, echo, settling = (float(v) for v in self.witness_sum)
        return {
            "reality": reality,
            "replay": replay,
            "echo": echo,
            "settling": settling,
            "echo_heard": self.heard,
            "unsaid": self.unsaid,
            "replay_passes": self.passes,
        }

    @property
    def mode(self):
        """Current regime: waking, svapna or sushupti."""
        return MODES[self.regime]

    @property
    def echo_scale(self):
        """How loud the bridge speaks relative to belief, from running energies (0 = unheard)."""
        if self.echo_belief_energy > 0:
            return math.sqrt(self.echo_heard_energy / self.echo_belief_energy)
        return 0.0

    def expectation(self):
        """What the tissue expects the next tick to bring, in its own normalized units."""
        return self.pred.copy()

    def echo_belief(self):
        """What the tissue believes NOW about the episode it last emitted."""
        return self.emit_h + ((self.slow + self.fast) * self.mask) @ self.emit_phi

    def predict_with(self, values):
        """Prediction from given normalized channel values with everything else as it is now."""
        z = np.zeros(self.c)
        z[: self.n] = np.asarray(values, dtype=np.float64)
        phi = self._features(z)
        return self.h + ((self.slow + self.fast) * self.mask) @ phi

    @contextlib.contextmanager
    def frozen(self):
        """Measurement instrument: no weight, time-constant, concept-growth or settling change.
        State (traces, concept latents, hum, cadence, normalization) keeps living."""
        before = self.plastic
        self.plastic = False
        try:
            yield self
        finally:
            self.plastic = before

    # ── living ─────────────────────────────────────────────────────────────

    def observe(self, values, dt):
        """Waking intake. ``values``: one number per channel, NaN where nothing arrived."""
        x = np.asarray(values, dtype=np.float64)
        dt = float(dt)
        if x.shape != (self.n,) or np.isinf(x).any() or not math.isfinite(dt) or dt <= 0:
            raise ValueError(
                "expected one finite-or-NaN value per channel and a positive finite dt"
            )
        if self.birth == 0:
            self.birth = dt
            self.theta[:] = math.log(TAU_BIRTH_TICKS * dt)
        self.regime = 0
        self.ticks += 1
        expected, phi_before, h_before = self.pred.copy(), self.phi.copy(), self.h.copy()
        self._pass_time(dt)
        raw = np.append(x, math.log(dt))
        seen = np.isfinite(raw)
        self._cadence(seen, dt)
        z = self._normalise(raw, seen, dt)

        err = np.zeros(self.c)
        delta = np.zeros_like(self.fast)
        moved = 0.0
        if self.have_pred:
            # A feature is evidence only if it was really observed when the prediction was made.
            cue = np.ones(phi_before.size, dtype=bool)
            cue[: self.c] = self.present > 0
            err[seen] = z[seen] - expected[seen]
            self._regulate(float(np.mean(err[seen] ** 2)), dt)
            # Latents first, so a concept admitted below never counts this tick twice.
            self._infer_concepts(z, seen, cue, dt)
            if self.plastic:
                moved += self._learn_time(err, dt)
                delta = self._learn_fast(err, seen, dt)
                self._trial_concepts(z, seen, cue, dt)
                self._learn_clash(err, seen, dt)
                self._remember(z, seen)
            self._imprint_if_settled()
        self._flow(z, err, seen, dt)
        self._feel_ji(raw, seen, dt)
        # One completed episode: the expectation held before this tick, the departure on
        # it (typed absence where nothing arrived), and how this tick's learning moved that
        # same expectation (same features, so it is exactly the fast synapses' answer).
        not_yet, gone = self._absence_now()
        self.err, self.present = np.where(seen, err, not_yet + gone), seen.astype(np.float64)
        self.response = (delta * self.mask) @ phi_before
        self.before_pred, self.before_h, self.before_phi = expected, h_before, phi_before
        self._predict(self._features(z))
        self.witness_sum[0] += moved + float(np.linalg.norm(delta))

    def rest(self, dt):
        """No outward intake for ``dt``. Returns the regime this interval was lived in."""
        dt = float(dt)
        if not math.isfinite(dt) or dt <= 0:
            raise ValueError("expected a positive finite dt")
        if self.birth == 0:
            raise ValueError("a tissue is born by its first observation")
        self._pass_time(dt)
        self._regulate(0.0, dt)
        if self.regime == 0:
            self.regime = 1 if self.buf_count > 1 else 2
        lived = self.regime
        if self.regime == 1:
            if self._dream() <= 0 or self.ama <= self.intake * self.ss:
                self.regime = 2
        else:
            # Sushupti: expectations relax toward the lived mean; nothing is replayed or learned.
            before = self.h.copy()
            self.h *= np.exp(-dt / self.time_constants())
            self.witness_sum[3] += float(np.linalg.norm(self.h - before))
        self._refresh()
        return MODES[lived]

    # ── socket ─────────────────────────────────────────────────────────────

    def emit_experience_ingredients(self):
        if not self.have_pred:
            raise ValueError("nothing has been lived yet")
        # Efference copy: the trace and features that held this episode's expectation.
        self.emit_h, self.emit_phi = self.before_h.copy(), self.before_phi.copy()
        self.emitted += 1
        return ExperienceIngredients(self.before_pred.copy(), self.err.copy(), self.response.copy())

    def echo_basis(self, width):
        """Fixed seeded projection from an echo of ``width`` numbers into channel space."""
        width = int(width)
        if width < 1:
            raise ValueError("empty echo")
        rng = np.random.default_rng([self.seed, width])
        return rng.standard_normal((self.c, width)) / math.sqrt(width)

    def receive_bridge_echo(self, echo, *, avaktavya=False):
        hidden, logits = getattr(echo, "hidden", None), getattr(echo, "logits", None)
        if hidden is None or logits is None:
            raise TypeError("expected a bridge_proto1.BridgeEcho")
        hidden = np.asarray(hidden, dtype=np.float64)
        if hidden.ndim != 1 or not hidden.size or not np.isfinite(hidden).all():
            raise ValueError("invalid echo")
        if not self.emitted:
            raise ValueError("an echo needs an emission to echo")
        if not self.plastic or self.regime != 0:
            # Resting or being measured: nothing sourced from an echo may change the tissue.
            return
        heard = self.echo_basis(hidden.size) @ hidden
        belief = self.echo_belief()
        heard_energy, belief_energy = self._echo_energies(heard, belief)
        if avaktavya:
            # Unsayable: withhold everything, calibrate nothing. Private concepts are not
            # flattened toward what was said; once a scale exists the refusal is remembered,
            # heard on the same self-bounded scale an accepted echo would get (its own share
            # included) but without committing that scale.
            self.unsaid += 1
            if self.restraint and self.echo_scale > 0 and heard_energy > 0:
                self._withhold(heard / math.sqrt(heard_energy / belief_energy) - belief)
            return
        if heard_energy == 0 or belief_energy == 0:
            return
        self.echo_heard_energy, self.echo_belief_energy = heard_energy, belief_energy
        push = heard / self.echo_scale - belief
        if self.restraint:
            # Never along the current belief; elsewhere damped by what was withheld before.
            # Belief is removed on both sides because the solve may rotate toward it.
            admitted = push - _span_part(push, belief)
            energy = self.c * belief_energy  # |belief|^2 units, the units of R
            admitted = np.linalg.solve(np.eye(self.c) + self.nirodha_cov / energy, admitted)
            admitted -= _span_part(admitted, belief)
            self._withhold(push - admitted)
            push = admitted
        rows = self.emit_phi * self.mask
        step = _ease(self.birth, FAST_TICKS, self.birth)
        delta = step * (push / np.sum(rows**2, axis=1))[:, None] * rows
        self.fast += delta
        self.heard += 1
        self.witness_sum[2] += float(np.linalg.norm(delta))
        self._predict(self.phi)

    def _echo_energies(self, heard, belief):
        """Running echo and belief energies, each including this echo's own share (weight as
        in normalization). Pure: the caller decides whether to commit them."""
        weight = max(1.0 / (self.heard + 1), _ease(self.birth, SLOW_TICKS, self.birth))
        heard_energy = self.echo_heard_energy + weight * (
            float(np.mean(heard**2)) - self.echo_heard_energy
        )
        belief_energy = self.echo_belief_energy + weight * (
            float(np.mean(belief**2)) - self.echo_belief_energy
        )
        return heard_energy, belief_energy

    def _withhold(self, withheld):
        """Lay a withheld push into the counter-trace and, by direction, into restraint memory."""
        self.nirodha += withheld
        self.nirodha_cov += np.outer(withheld, withheld)

    # ── persistence ────────────────────────────────────────────────────────

    def save(self, path):
        path = Path(path)
        data = {name: np.asarray(getattr(self, name)) for name in self._SCALARS + self._ARRAYS}
        data["schema"] = np.array(SCHEMA)
        data["config"] = np.array(self.config, dtype=np.int64)
        temp = path.with_name(path.name + ".partial")
        with open(temp, "wb") as fh:
            np.savez(fh, **data)
        os.replace(temp, path)

    @classmethod
    def load(cls, path):
        with np.load(Path(path), allow_pickle=False) as data:
            if (
                "schema" not in data.files
                or int(data["schema"]) != SCHEMA
                or "config" not in data.files
            ):
                raise ValueError("not a living tissue checkpoint of this schema")
            n, seed, k, b, restraint, growth = (int(v) for v in data["config"])
            tissue = cls(
                n,
                seed=seed,
                concept_capacity=k,
                replay_capacity=b,
                restraint=bool(restraint),
                concept_growth=bool(growth),
            )
            for name in cls._SCALARS:
                setattr(tissue, name, type(getattr(tissue, name))(data[name].item()))
            for name in cls._ARRAYS:
                current, value = getattr(tissue, name), data[name]
                if value.shape != current.shape or value.dtype != current.dtype:
                    raise ValueError(f"checkpoint field {name} does not fit this tissue")
                setattr(tissue, name, value.copy())
        return tissue

    # ── internals ──────────────────────────────────────────────────────────

    def _pass_time(self, dt):
        self.t += dt
        omega = math.tau / (HUM_PERIOD_TICKS * self.birth)
        relax = 1.0 / (FAST_TICKS * self.birth)
        radius, phase = self.hum_amplitude(), self.hum_phase()
        if radius > 0:
            ratio = (HUM_AMPLITUDE / radius) ** 2
            radius = HUM_AMPLITUDE / math.sqrt(1 + (ratio - 1) * math.exp(-2 * relax * dt))
        phase += omega * dt
        self.hum = np.array([radius * math.cos(phase), radius * math.sin(phase)])
        if self.plastic:
            # Fast synapses settle; tamas (stillness) sets how quickly.
            settle = math.exp(-dt * len(self.gunas) * self.gunas[2] / (FAST_TICKS * self.birth))
            before = float(np.linalg.norm(self.fast))
            self.fast *= settle
            self.witness_sum[3] += before * (1 - settle)
            # Restraint memory relaxes on the slow horizon: deweighted, never deaf forever.
            self.nirodha_cov *= math.exp(-dt / (SLOW_TICKS * self.birth))

    def _cadence(self, seen, dt):
        rate_floor = _ease(dt, SLOW_TICKS, self.birth)
        known = seen & (self.arrivals > 0)
        gap = self.t - self.last_seen
        self.gap_now = np.where(known, gap, 0.0)
        rate = np.maximum(1.0 / np.maximum(self.arrivals, 1), rate_floor)
        self.gap_mean = np.where(known, self.gap_mean + rate * (gap - self.gap_mean), self.gap_mean)
        self.gap_max = np.where(known, np.maximum(self.gap_max, gap), self.gap_max)
        self.arrivals = self.arrivals + seen
        self.last_seen = np.where(seen, self.t, self.last_seen)

    def _absence_now(self):
        known = self.arrivals > 1
        elapsed = self.t - self.last_seen
        over = known & (elapsed > self.gap_max)
        within = known & (elapsed > self.gap_mean) & ~over
        not_yet, gone = np.zeros(self.c), np.zeros(self.c)
        not_yet[within] = (elapsed[within] - self.gap_mean[within]) / (
            self.gap_max[within] - self.gap_mean[within]
        )
        gone[over] = np.log(elapsed[over] / self.gap_max[over])
        return not_yet, gone

    def _normalise(self, raw, seen, dt):
        """Departure from the lived mean against the lived spread including this tick's share.

        ``|z| <= 1/sqrt(weight)``, finite, and nonzero for any departure from a constant
        history. The first value a channel ever shows has no history to depart from."""
        z = np.zeros(self.c)
        idx = np.flatnonzero(seen)
        lived = self.count[idx] > 0
        d = raw[idx] - self.mean[idx]
        self.count[idx] += 1
        weight = np.maximum(1.0 / self.count[idx], _ease(self.birth, SLOW_TICKS, self.birth))
        spread = self.var[idx] + weight * d * d
        felt = lived & (spread > 0)
        z[idx[felt]] = d[felt] / np.sqrt(spread[felt])
        rate = np.maximum(1.0 / self.count[idx], _ease(dt, SLOW_TICKS, self.birth))
        self.mean[idx] += rate * d
        self.var[idx] = (1 - rate) * (self.var[idx] + rate * d * d)
        return z

    def _regulate(self, surprise, dt):
        fast, slow = _ease(dt, FAST_TICKS, self.birth), _ease(dt, SLOW_TICKS, self.birth)
        if self.ss == 0:
            self.sf = self.ss = surprise
        else:
            self.sf += fast * (surprise - self.sf)
            self.ss += slow * (surprise - self.ss)
        self.agni *= (SLOW_TICKS / self.agni) ** slow
        intake = self.intake
        self.ama += intake * surprise
        self.intake_slow += slow * (intake - self.intake_slow)
        drive = np.zeros(len(self.gunas))
        total = self.sf + self.ss
        if total > 0:
            drive[0] = (self.sf - self.ss) / total
            drive[2] = -drive[0]
        drive[1] = (intake - self.intake_slow) / (intake + self.intake_slow)
        fitness = drive + len(self.gunas) * (GUNA_CYCLE @ self.gunas)
        weighted = self.gunas * np.exp(slow * fitness)
        self.gunas = weighted / weighted.sum()

    def _learn_time(self, err, dt):
        """RTRL-style step on log time constants, normalized by its own gradient power.

        The eligibility is the exact derivative of the trace with respect to theta and
        liquid holding the surprise inputs u fixed; the feedback path (u depends on the
        prediction, which depends on h and so on theta) is deliberately not differentiated."""
        slow = _ease(dt, SLOW_TICKS, self.birth)
        grad = err * self.elig
        self.time_power += slow * (grad**2 - self.time_power)
        step = np.zeros_like(grad)
        live = self.time_power > 0
        step[live] = slow * self.intake * grad[live] / np.sqrt(self.time_power[live])
        self.theta += step[0]
        self.liquid += step[1]
        return float(np.linalg.norm(step))

    def _learn_fast(self, err, seen, dt):
        gate = self.sf / self.ss if self.ss > 0 else 0.0
        drive = (
            _ease(dt, FAST_TICKS, self.birth) * gate * self.intake * len(self.gunas) * self.gunas[0]
        )
        step = -math.expm1(-drive)
        rows = self.phi * self.mask
        delta = step * (np.where(seen, err, 0.0) / np.sum(rows**2, axis=1))[:, None] * rows
        self.fast += delta
        return delta

    def _learn_clash(self, err, seen, dt):
        fast, slow = _ease(dt, FAST_TICKS, self.birth), _ease(dt, SLOW_TICKS, self.birth)
        rows = np.flatnonzero(seen)
        g = err[rows, None] * self.phi[None, : self.f0] * self.mask[rows, : self.f0]
        m_fast, m_slow, energy, noise = (s[rows] for s in self.clash)
        noise += slow * ((g - m_fast) ** 2 - noise)
        m_fast += fast * (g - m_fast)
        m_slow += slow * (g - m_slow)
        energy += slow * (m_fast**2 - energy)
        for s, value in zip(self.clash, (m_fast, m_slow, energy, noise), strict=True):
            s[rows] = value
        trials = self.trial_pair[:, 0] >= 0
        if not self.concept_growth or self.grown + int(trials.sum()) >= self.k:
            return
        sampling = fast / (2 - fast) * self.clash[3]
        consistent = self.clash[1] ** 2
        switching = self.clash[2] - consistent - sampling
        excess = switching - consistent - sampling
        excess[~seen] = 0.0
        excess *= self.mask[:, : self.f0]
        for j, i in self.concepts() + [tuple(p) for p in self.trial_pair[trials]]:
            excess[j, i] = 0.0
        if excess.max() > 0:
            # Clash only NOMINATES: the pair must now prove itself on what it has not seen.
            j, i = np.unravel_index(int(np.argmax(excess)), excess.shape)
            s = int(np.flatnonzero(~trials)[0])
            self.trial_pair[s] = (j, i)
            self.trial_slope[:, s] = 0.0
            self.trial_gain[s], self.trial_passed[s] = 0.0, 0.0
            self.trial_left[s] = SLOW_TICKS

    def _trial_concepts(self, z, seen, cue, dt):
        """Prospective, sequential admission test for nominated concepts.

        Each tick the shadow latent forecasts the base residual with the slope it had
        BEFORE this tick; the squared-error improvement is summed over a window of
        scored predictions. Only a waking, plastic tick whose target AND cue were both
        observed is scored, and only a scored tick brings a window closer to its end:
        absence, measurement and rest add no maturity. A pair is admitted after two
        consecutive windows of net improvement (one replication); one window of no
        improvement rejects it and clears its clash."""
        rate = _ease(dt, FAST_TICKS, self.birth)
        for s in np.flatnonzero(self.trial_pair[:, 0] >= 0):
            j, i = (int(v) for v in self.trial_pair[s])
            if not (seen[j] and cue[i]):
                continue
            x = self.phi[i]
            residual = z[j] - self.pred_base[j]
            num, den = self.trial_slope[:, s]
            guess = num / den * x if den > 0 else 0.0
            self.trial_gain[s] += residual**2 - (residual - guess) ** 2
            self.trial_slope[0, s] += rate * (residual * x - num)
            self.trial_slope[1, s] += rate * (x * x - den)
            self.trial_left[s] -= 1
            if self.trial_left[s] > 0:
                continue
            if self.trial_gain[s] > 0 and self.trial_passed[s] > 0:
                self._grow_concept(j, i, slope=self.trial_slope[:, s])
                self.trial_pair[s] = -1
            elif self.trial_gain[s] > 0:
                self.trial_passed[s], self.trial_gain[s] = 1.0, 0.0
                self.trial_left[s] = SLOW_TICKS
            else:
                self.trial_pair[s] = -1
                self.clash[:, j, i] = 0.0

    def _grow_concept(self, j, i, slope=None):
        """New latent dimension for clash (target j, feature i). Its weight column is zero,
        so the prediction is unchanged at birth whatever latent it starts from."""
        if self.grown >= self.k:
            raise ValueError("concept capacity reached")
        self.pairs[self.grown] = (j, i)
        self.slope[:, self.grown] = 0.0 if slope is None else np.asarray(slope, dtype=np.float64)
        self.clash[:, j, i] = 0.0
        self.grown += 1

    def _infer_concepts(self, z, seen, cue, dt):
        rate = _ease(dt, FAST_TICKS, self.birth)
        for k in range(self.grown):
            j, i = self.pairs[k]
            if seen[j] and cue[i]:
                x = self.phi[i]
                residual = z[j] - self.pred_base[j]
                self.slope[0, k] += rate * (residual * x - self.slope[0, k])
                self.slope[1, k] += rate * (x * x - self.slope[1, k])

    def _imprint_if_settled(self):
        settled_now = not (self.sf > self.ss)
        if self.episode and settled_now:
            self._imprint()
        self.episode = not settled_now

    def _imprint(self):
        if not self.plastic:
            return
        share = -math.expm1(-len(self.gunas) * self.gunas[1] * self.intake)
        moved = share * self.fast
        self.slow += moved
        self.fast -= moved

    def _remember(self, z, seen):
        slot = self.buf_count % self.b
        self.buf_phi[slot] = self.phi
        self.buf_target[slot] = np.where(seen, z - self.h, 0.0)
        self.buf_seen[slot] = seen
        self.buf_count += 1

    def _replay_error(self, slots, weights):
        err = self.buf_target[slots] - (self.buf_phi[slots][:, None, :] * weights).sum(axis=2)
        err *= self.buf_seen[slots]
        return float(np.sum(err**2) / np.sum(self.buf_seen[slots]))

    def _dream(self):
        """One Svapna pass: learn from half the store, judge on the other half."""
        held = min(self.buf_count, self.b)
        if held <= 1 or not self.plastic:
            return 0.0
        order = (
            (self.buf_count + np.arange(held)) % held
            if self.buf_count > self.b
            else np.arange(held)
        )
        parity = self.passes % 2
        learn, judge = order[parity::2], order[1 - parity :: 2]
        before = self._replay_error(judge, (self.slow + self.fast) * self.mask)
        kept = self.fast.copy()
        step = _ease(self.birth, FAST_TICKS, self.birth)
        total = np.zeros_like(self.fast)
        for slot in learn:
            rows = self.buf_phi[slot] * self.mask
            weights = (self.slow + self.fast) * self.mask
            err = (self.buf_target[slot] - weights @ self.buf_phi[slot]) * self.buf_seen[slot]
            delta = step * (err / np.sum(rows**2, axis=1))[:, None] * rows
            self.fast += delta
            total += delta
        after = self._replay_error(judge, (self.slow + self.fast) * self.mask)
        both = before + after
        gain = (before - after) / both if both > 0 else 0.0  # bounded in [-1, 1]
        self.agni *= math.exp(gain)
        self.passes += 1
        self.last_dream_gain = gain
        if gain < 0:
            # This replay made held-out experience less predictable: undo it, imprint nothing.
            self.fast = kept
            return gain
        self.ama -= self.ama * gain
        self.witness_sum[1] += float(np.linalg.norm(total))
        self._imprint()
        return gain

    def _flow(self, z, err, seen, dt):
        u = np.abs(err)
        # log(dt / tau): decay and its log-tau derivative computed without inf * 0.
        lx = math.log(dt) - (self.theta + self.liquid * u)
        with np.errstate(over="ignore"):
            ratio = np.exp(lx)
        decay = np.exp(-ratio)
        d_decay = np.exp(lx - ratio)  # = (dt / tau) * exp(-dt / tau), at most 1/e
        gap = self.h - z
        e0 = decay * self.elig[0] + gap * d_decay
        e1 = decay * self.elig[1] + gap * d_decay * u
        h = z + gap * decay
        self.elig[0] = np.where(seen, e0, self.elig[0])
        self.elig[1] = np.where(seen, e1, self.elig[1])
        self.h = np.where(seen, h, self.h)
        self.u = np.where(seen, u, self.u)

    def _feel_ji(self, raw, seen, dt):
        known = seen & ~np.isnan(self.level) & (self.gap_now > 0)
        idx = np.flatnonzero(known)
        for i in idx:
            rate = _ease(self.gap_now[i], FAST_TICKS, self.birth)
            self.vel[i] += rate * ((raw[i] - self.level[i]) / self.gap_now[i] - self.vel[i])
        self.lo = np.where(seen, np.fmin(self.lo, raw), self.lo)
        self.hi = np.where(seen, np.fmax(self.hi, raw), self.hi)
        self.level = np.where(seen, raw, self.level)

    def _features(self, z):
        c = self.c
        phi = np.zeros(self.f0 + self.k)
        phi[:c] = z
        not_yet, gone = self._absence_now()
        phi[c : 2 * c] = not_yet
        phi[2 * c : 3 * c] = gone
        phi[3 * c : self.f0] = self.hum
        for k in range(self.grown):
            num, den = self.slope[:, k]
            if den > 0:
                phi[self.f0 + k] = num / den * phi[self.pairs[k, 1]]
        return phi

    def _predict(self, phi):
        weights = (self.slow + self.fast) * self.mask
        self.pred_base = self.h + weights[:, : self.f0] @ phi[: self.f0]
        self.pred = self.pred_base + weights[:, self.f0 :] @ phi[self.f0 :]
        self.phi = phi
        self.have_pred = True

    def _refresh(self):
        """After rest: the hum and the absences moved on; so does what is expected."""
        if self.have_pred:
            phi = self.phi.copy()
            c = self.c
            not_yet, gone = self._absence_now()
            phi[c : 2 * c], phi[2 * c : 3 * c], phi[3 * c : self.f0] = not_yet, gone, self.hum
            self._predict(phi)


__all__ = ["CONSTANT_AUDIT", "LivingTissue", "MODES"]
