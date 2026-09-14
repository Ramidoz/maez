# E1 — Prospective Readiness Criterion — PREREGISTRATION

Owner-directed 2026-09-13. Committed **before** any census of existing history and
before any predictor is built, scored or inspected. Nothing in this document was chosen
after looking at model results, because no model exists yet. A later census may report
READY or NOT_READY against this text; it may not relax it.

Standing it rests on: V7 did not demonstrate developmental transfer; the Oracle Ceiling
showed the resident brain can often use a relationship when it is supplied, so the
transfer failure was not a pure capability ceiling; the Formation census found the
acquisition bottleneck upstream of speech; Developmental Nervous System Rev 2.1 moved
acquisition toward transitions, prediction, action and consequence; the Action–
Consequence Identity Spine V0 is live and closed by natural witness; Witness Criterion
V1 (`37533de`) is frozen; the Afferent Bus V0 is research-qualified (`b47d83a`).

---

## 1. Primary question (frozen)

> Can Maez's eligible prior experience modify a persistent brain-independent predictor
> such that it predicts later real sensed consequences better than preregistered simple
> baselines?

Success establishes **developmental acquisition for the tested mechanism and domain
only**. It does not establish consciousness, personality development, general
intelligence, desire, causal understanding, or that Maez "learned a lesson".

---

## 2. Eligible-transition contract — `e1.transition@1`

The population function is the canonical, already-frozen reader
`core.actions.witness.executed_transitions`: a record enters only if
`execution_completed` is true, a frozen witness class (WC1/WC2/WC3) holds on it, and
`provenance_class == "ordinary_life"`. E1 adds the chain requirements below; every
field is mechanical and every disqualification is a named reason.

```
e1.transition@1
  execution_root_id        the spine's root, present, unique in the population (duplicates disqualify both)
  action_family            receipt.action
  tier, authority_decision known before execution
  pre_state                the pre-outcome evidence, with its basis:
                             state_transition.pre_sha256 + target_path   (basis: state_transition, WC3)
                             or channel-return absent-before-action        (basis: channel_return, WC1)
  prediction_opportunity   a durable prediction record (§3) that precedes started_at — REQUIRED for
                           the prospective population; ABSENT for every historical record (§2.2)
  acted                    execution_started and execution_completed both true; started_at ≤ ended_at
  witnessed_consequence    witness_class ∈ {WC3, WC1}; WC2 only as corroboration, never the sole class
  post_state               state_transition.post_sha256 (WC3) or the channel return fields
                           (returncode / output_sha256 / transport_return) (WC1)
  timestamps               started_at and ended_at present, numeric, ended ≥ started
  channel_coverage         when Afferent Bus evidence exists (§12): no gap or loss intersecting
                           [started_at, ended_at] on the channels the target needs
```

### 2.1 Exclusions (each a named reason, counted in the census)

| reason | rule |
|---|---|
| `not_ordinary_life` | any provenance other than `ordinary_life`, including `unknown`, `research`, `test`, `smoke`, `canary`, `maintenance` |
| `not_completed` | refused, not started, or started-but-unfinished attempts |
| `no_witness_class` | `witness_class` is None; attributed, adjacent, inbound→reply, topic-shared relations are not consequences |
| `inferred_target` | any consequence stated by the brain rather than recorded by the channel |
| `testimony_target` | owner or external statements used as the outcome |
| `formation_hypothesis` | Formation candidates or hypotheses as outcomes |
| `channel_gap` | a required body channel was in `gap`, `unavailable`, or had a `bus.loss@1` intersecting the transition |
| `retrospective_prediction` | any prediction record whose recorded time is not strictly before `started_at` |
| `unknown_field` | a required field absent or null: this **disqualifies** the record (rule frozen here: unknown never becomes absence; it removes the example) |
| `duplicate_root` | the same root on two receipts |

### 2.2 Historical transitions

Historical ordinary-life receipts may enter the **training** population only; they can
never be scored, because no prediction preceded them. They must satisfy every row of
`e1.transition@1` except `prediction_opportunity`, and are labelled
`population: historical_training`. If more than **20 %** of historical ordinary-life
`execution_completed` receipts are excluded for `unknown_field` or `no_witness_class`,
the historical population is declared selection-biased and readiness is NOT_READY
regardless of counts (a population that mostly disqualifies would train on a skewed
remainder).

---

## 3. Prediction ordering (frozen)

For every scored example, in this order, each step durably recorded before the next:

```
situation available → prediction emitted → prediction durably recorded (e1.prediction@1, append-only,
with the predictor version and the situation it was computed from) → action → consequence sensed →
score computed and recorded → only then the learner updates
```

No training before prediction. No reconstruction of what a learner "would have
predicted". A prediction record whose timestamp is not strictly earlier than the
receipt's `started_at` disqualifies the example (`retrospective_prediction`).

---

## 4. Target variable — `outcome_class@1`

Chosen for architectural suitability: it is the one consequence every spine receipt
already records mechanically under Witness Criterion V1, it needs no new organ, and it
is closed and small. The class is derived by a frozen rule from receipt fields only:

| class | rule |
|---|---|
| `WITNESSED_CHANGE` | WC3 and `pre_sha256 != post_sha256` |
| `WITNESSED_NO_CHANGE` | WC3 and `pre_sha256 == post_sha256` |
| `CHANNEL_SUCCESS` | WC1 (no state target) and (`returncode == 0` or `result_status in {"success","sent","ok"}`) |
| `CHANNEL_FAILURE` | WC1 and not the above |

Anything else is not a consequence and is excluded. The target is *what the world
returned*, never what it meant. Browser, process/socket and artifact consequences are
deferred to a later E1 stage; they require canonical body admission that does not exist.
If the census shows this target cannot support readiness, that is reported as a
blocker, not repaired by choosing a different target after the fact.

---

## 5. Situation representation (pre-action only, brain-independent)

Two coders are preregistered as **separate arms**; neither is selected by later
performance.

| arm | situation | why |
|---|---|---|
| S0 | `(action_family)` | the minimal representation; the action-only baseline uses it too |
| S1 | `(action_family, target_class, last_outcome_same_family)` | adds two mechanical pre-action facts: `target_class` from `state_transition.target_path` (its last suffix, e.g. `.md`, `.py`, `.jsonl`, `none`), and the previous outcome class of the same family (a last-state feature) |

No Qwen-derived label, no text, no topic, no owner state enters the situation. If a
field is unknown the example is disqualified (§2.1), not coded as a value.

---

## 6. First learner — `e1.count_table@1`

`P(outcome | situation, action)` as an additive-smoothed count table (Laplace α = 1 over
the four classes), one table per arm, persisted append-only as count deltas so its state
at any prediction can be refolded from its deltas. Updates happen only after a score is
recorded (§3). No neural model, no embeddings.

### Baselines (frozen)

| baseline | prediction |
|---|---|
| marginal | class frequencies over the training population |
| action-only | class frequencies per `action_family` (identical to S0 with α = 1; kept as the named baseline) |
| repeat-last | the previous outcome class of the same family, as a point prediction smoothed to 0.85 / 0.05 |

The learner "wins" only if the preregistered metrics (§9) are better than **every**
baseline on the prospective holdout under the stopping rule (§8).

---

## 7. Readiness thresholds (frozen before any census)

| threshold | value | rationale |
|---|---|---|
| minimum eligible historical transitions | **200** | S1 has up to 4 families × ~5 target classes × 4 last-outcomes ≈ 80 cells; α = 1 smoothing needs a handful of observations per cell to move off the prior; 200 gives ≈ 2–3 per cell average and ≥ 15 per family-level cell |
| minimum action families | **3**, each with **≥ 30** eligible transitions | fewer than three families makes "action" a constant; 30 per family bounds a proportion's Wald SE at ≤ 0.09 |
| consequence variability | overall majority class **≤ 85 %**, and **≥ 2** families with minority mass **≥ 10 %** | if one class dominates, the marginal baseline is near-optimal and no improvement is detectable at this population size |
| repeated comparable contexts | **≥ 20** S1 cells observed **≥ 5** times | a transition predictor needs revisited situations; without repeats it can only memorize |
| temporal spread | eligible transitions on **≥ 14 distinct calendar days** | one session's regularities are not ordinary life |
| channel coverage | 100 % of eligible transitions have `witness_class ∈ {WC1, WC3}` and no intersecting gap where bus evidence exists | the target is undefined otherwise |
| maximum UNKNOWN / gap exclusion | **≤ 20 %** of candidate ordinary-life completed receipts excluded for `unknown_field` or `no_witness_class` | above this the surviving population is a biased sample of Maez's life |
| minimum future scoring population | **100** prospective transitions with **≥ 3** families at **≥ 20** each | a paired log-loss difference of ~0.10 nats with per-example SD ~0.35 needs n ≈ 100 for 80 % power at α = 0.05 (two-sided, paired); the per-family minimum keeps a single family from carrying the result |

None of these was tuned against a learner: no learner exists at commit time.

---

## 8. Prospective future holdout

When and only when the census reports READY:

1. freeze the historical training population by listing its roots (sha256 of the sorted
   list recorded);
2. freeze the predictor implementation and version, the baselines, the metrics, and the
   required future count (100, §7);
3. begin collecting unseen future transitions; for each, the prediction is recorded
   before the action (§3), the score after the consequence, the update after the score;
4. **no aggregate result is inspected** until the stopping rule fires;
5. no scored example may have updated any learner before its own score was recorded.

### Stopping rule (frozen)

Inspect once **either** 100 eligible prospective transitions satisfying the per-family
minimum have been scored, **or** 60 calendar days have elapsed since the freeze. If 60
days pass with fewer than 100, the result is `NOT_CONCLUDED` and is reported as such,
never as a partial success.

---

## 9. Metrics (frozen, multiclass over the four classes)

Primary: **log loss** (natural log, probabilities clipped at 1e-6) and **Brier score**,
paired per example against each baseline, with the mean difference and a 95 % paired
bootstrap interval. Secondary: **expected calibration error** with 10 fixed equal-width
confidence bins, reported per predictor. All metrics are also reported per action
family. No metric is converted into importance, salience, reward or attention.

---

## 10. Witnessed versus attributed

The primary arm uses **WITNESSED consequences only** (WC1/WC3 as defined by
`core.actions.witness`). An attributed-join arm (consequences related by clock or topic)
is defined **only as a separately reported secondary arm** and is not planned for the
first run; it can never substitute for witnessed outcomes in the primary conclusion.

---

## 11. Controls (frozen)

| control | question it answers | expected if the primary claim holds |
|---|---|---|
| shuffled outcomes within action-family buckets (permutation, 1,000 draws) | is the improvement explained by class frequencies alone? | the learner trained on shuffled labels does not beat the action-only baseline |
| time-reversal | does the ordering discipline matter, or is the table merely stationary? | training on later transitions and scoring earlier ones must not reproduce the prospective gain; a gain here is reported as evidence of stationarity, not learning |
| action-only baseline | does the situation add anything beyond the action? | S1 beats action-only; S0 is not expected to |
| marginal baseline | does anything beat class frequencies? | both arms beat it |

No other control is added unless it answers a named question.

---

## 12. Afferent Bus evidence mapping (plumbing, not predictor)

When the bus reaches canonical admission (a separate ruling), it supplies E1 as follows;
until then E1 runs on the spine receipts alone and the `channel_coverage` row is
`unknown → disqualify` only where a channel is actually required by the target.

| E1 need | bus source |
|---|---|
| pre-action body evidence | `afferent.ref@1` records with `observed_mono` before the receipt's `started_at`, resolved and re-verified |
| coverage standing | `coverage.channel_coverage` over `[started_at, ended_at]` for the required channels |
| channel gaps | `sensor.gap@1` / `bus.loss@1` intersecting the interval → `channel_gap` exclusion |
| action identity | `execution_root_id` carried on references (`links.kind = execution_root`) |
| post-action observation | references after `ended_at` within the target's window |
| witnessed consequence | `spine_link.join` → `witness_classes.self` and WC2 corroboration |

Qwen has no role in this loop: no prediction, situation, target or score passes through
a model.

---

## 13. Claim boundary

If the learner beats every baseline under §8–§9 with the controls behaving as §11
expects, the claim is exactly: *Maez's eligible ordinary-life action–consequence
experience modified a persistent, brain-independent count table such that it predicted
later witnessed outcome classes of its own actions better than frequency baselines, for
the action families and target present in the population.* Nothing about
understanding, intent, value, or generalization beyond the population is claimed.

---

## 14. Blockers and unknowns (recorded before the census)

- Whether ordinary life currently contains enough completed, witnessed, varied,
  temporally spread transitions is unknown until the census (§7 decides, this text
  does not move).
- WC3 today exists only for file-state actions; if WC1-only families dominate, the
  target's variability row is the likely failure and is reported, not repaired.
- Bus-supplied pre-action body evidence does not exist canonically; the first E1 uses
  the receipt's own state basis.
- Prediction recording (`e1.prediction@1`) and the learner are not built; readiness is
  a precondition for building them, not a result of it.

---

# CENSUS 1 — 2026-09-13, read-only, after the freeze at f6df11d

Population: every spine sink the closure check reads (`logs/execution_receipts.jsonl`, `logs/telegram_egress_sent.jsonl`) filtered by the canonical `executed_transitions` reader, then the frozen `e1.transition@1` rules applied verbatim. No predictor was built or scored.

- receipts sink rows: 115 (provenance {'test': 95, 'ordinary_life': 20}); telegram sent rows: 37
- candidates admitted by executed_transitions: 47 — families {'web_search': 3, 'fetch_url': 11, 'text': 33}
- exclusions under e1.transition@1: {'unknown_field': 33}

| threshold | result | measured |
|---|---|---|
| min_200_eligible | FAIL | 14 eligible |
| min_3_families_ge30 | FAIL | families: {'web_search': 3, 'fetch_url': 11} |
| majority_le_85pct | FAIL | majority class 100% ({'CHANNEL_SUCCESS': 14}) |
| ge2_families_minority_ge10pct | FAIL | minority mass: {'web_search': 0.0, 'fetch_url': 0.0} |
| ge20_cells_seen_ge5 | FAIL | 4 S1 cells, 1 seen ≥5 |
| ge14_distinct_days | FAIL | 1 day(s): ['2026-09-11'] |
| exclusion_rate_le_20pct | FAIL | 33/47 = 70% excluded for unknown_field/no_witness_class |

**RESULT: NOT_READY.**

Exact deficiencies: the eligible population is 14 `fetch_url`/`web_search` transitions on a single day, all `CHANNEL_SUCCESS`, so count, family, variability, repeated-context and temporal-spread thresholds all fail. The 33 ordinary-life Telegram `text` transitions are admitted by the canonical reader (WC1 via `transport_return`) but carry only a `timestamp`, not `started_at`/`ended_at`, so under the frozen `unknown_field` rule they are excluded — and that exclusion alone is 70 % of candidates, which the frozen ≤ 20 % rule declares a biased population. Nothing is relaxed. Two instrumentation apertures are recorded for a separately authorized spine amendment, not repaired here: (1) egress rows have no started/ended interval; (2) no WC3 state-target family has yet occurred in ordinary life since activation, so the only outcome class present is `CHANNEL_SUCCESS`. Ordinary life accumulates naturally; no synthetic life is manufactured. Also observed, not acted on: the canonical receipts sink holds 95 `test`-class rows beside 20 ordinary-life rows.

---

# STANDING — 2026-09-14, Telegram egress interval: INCOMPLETE / METHOD_PATH_UNINSTRUMENTED / NATURAL_NEGATIVE_WITNESS_CONFIRMED

The first natural ordinary-life Telegram sends after the 2026-09-13 21:08:54 restart
(12:42:38 CDT root `205d1d6e…` message 4292; 12:43:36 root `5fec1422…` message 4294;
later `c9f7fe0c…`, `551b698a…`, `704204db…`, `5d4fd9ef…`) carry no `started_at` /
`ended_at`: the adapter's text send goes through `call_telegram_method_async`, which the
2026-09-13 patch did not instrument (only `send_telegram_async` was). The rows are
preserved exactly as written; nothing is retrofilled or inferred.
`E1_EGRESS_INTERVAL_INSTRUMENTATION_LIVE_CLOSED` is not claimed. The narrow
`call_telegram_method_async` repair is deferred by owner ruling until the body-shadow
review reaches terminal evidence; a fresh natural send will then be the prospective
witness. `web_search` / `fetch_url` roots keep accumulating naturally; no readiness is
inferred and no threshold moves.
