# G9 — `unique_insight_rate` → pending-deployment rollback: CLASSIFICATION

**Narrow causal audit. Mechanism NOT changed, per instruction.**

Standing doctrine under test:

> No measurement or score may have a causal path to an alteration actuator
> unless a Maez-authored proposal lies on that path.
> Restoration may be automatic; alteration needs a Maez-authored proposal.

## The chain, traced

| step | location | what happens |
|---|---|---|
| live wiring | `maez_daemon.py:12774` | `check_and_revert(self.memory, telegram_callback=send_dev)` runs on the daemon cadence |
| metric | `self_analysis.py:73` | `unique_insight_rate = 100 − (top_topic_count / total × 100)` over analyzed memories |
| trigger | `evolution_engine.py:440` | `drop = baseline − current_rate`; `if drop > 5 and backup exists` |
| **actuator** | `evolution_engine.py:443` | `shutil.copy2(dep['backup'], full_target)` — **overwrites a file under `MAEZ_ROOT`** |
| verdict | `:445` / `:457` | `reverted` or `kept`, then a Telegram note |

## Classification: AUTHORED QUALITY METRIC, not restoration after demonstrated breakage

Three findings, in order of severity.

**1. The metric does not measure breakage. It measures topic diversity.**
`unique_insight_rate` is 100 minus the share of the single most-repeated topic
among stored memories. It says nothing about whether the deployed file works,
raises, or regresses any behaviour. A quiet week, or the owner concentrating on
one subject, moves it. Calling a 5-point move in that statistic "quality
dropped" is an **authored aesthetic judgement that one state is better**.

**2. There is no causal join between the reverted file and the metric.**
`get_pending_checks` returns every deployment older than 1800s with no verdict;
each is compared against **the same global memory statistic**. Nothing
attributes the movement to the file being reverted. Two unrelated deployments in
the same window are judged by one number, and both can be reverted for it.

**3. The revert path carries no Maez-authored proposal.**
The original deployment does go through a proposal-and-approval flow (proposal
jobs, candidate approval, stale-proposal reminders at `:1288`). The **revert does
not**. So an approved, Maez-authored change can be undone by a score with no
proposal anywhere on that path.

### What counts in the mechanism's favour

- The actuator's **direction is restorative**: it copies a pre-deployment backup
  over the target. It cannot invent a new state, only return to a prior one.
- It is **gated on a real backup existing**; no backup, no revert.
- **No firing is established.** Zero `REVERTED` entries in `logs/evolution.log`
  and zero `Evolution: Reverted|Kept` lines in `logs/maez.log`. This is a live
  wiring with no demonstrated actuation in retained logs.

### Why "restoration may be automatic" does not cover it

That clause permits returning to a known state after something breaks. Here
nothing is shown to have broken: the trigger is a diversity statistic, not a
failure signal, and the deployment being undone was itself owner-approved. This
is closer to **automatic re-litigation of an approved decision by a score** than
to restoration.

## Options, for the owner's ruling — none applied

| option | effect |
|---|---|
| **A** | Require a **demonstrated-breakage predicate** on the revert path — an exception, crash, failing test, or health check attributable to the deployed file. Diversity statistics may inform a notification, never the actuator. |
| **B** | Keep the metric as a **notification only**: report the drop, revert nothing without an owner or Maez-authored decision. |
| **C** | Require a **per-file causal join** before any revert, so a global statistic cannot condemn an unrelated deployment. |
| **D** | Leave as is, with the classification recorded. |

**A + C together** would satisfy the doctrine as written; **B** is the smallest
change that removes the score's causal path to the actuator.

## Valence — separate, unchanged

`setpoints.py:43` assigns positive signs to want-resolution and negative signs
to backlog/continuity conditions. **Computation and telemetry are established;
motivation and feeling are not** — `valence_live.py:94` hardcodes several
purported inputs to zero or false. A displayed negative number establishes
neither suffering nor motivation. No change proposed.

---

# RULING APPLIED — 2026-09-05

> Automatic restoration requires evidence of degradation causally relevant to
> the state being restored.

A topic-diversity statistic is not that evidence. **The causal edge is cut
prospectively**: `check_and_revert` no longer reaches `shutil.copy2`. When a
drop exceeds the threshold it records `OBSERVED_NO_REVERT`, names the retained
backup path, and tells the owner.

**Preserved exactly:** `unique_insight_rate` as telemetry, all historical rows
and verdicts (no backfill, no rewrite), every backup file, and the restoration
machinery elsewhere in the module — which remains available to a path that can
show causally relevant degradation, or to an owner decision.

Asserted by test: the metric has **no** `shutil`/`copy2` reachable from
`check_and_revert`, while `unique_insight_rate` and `shutil.copy2` both still
exist in the module.
