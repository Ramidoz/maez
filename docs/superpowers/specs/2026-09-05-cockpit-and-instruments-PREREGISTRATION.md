# Cockpit `applied` + two instrument findings — reproduced, repairs PRE-REGISTERED

Reproduced independently against current main, clean tree. Formation,
Recognition, Candidate Delivery and their epochs are untouched.

---

# P0 — cockpit false `applied`. CONFIRMED, and worse than reported.

## The sequence, reproduced

`POST /api/v1/dreams/<id>/approve` → `skills/web_interface.py::api_dream_action`
executes a bare SQL statement:

```sql
UPDATE candidates SET state='applied', applied_at=?, resolved_at=? WHERE id=?
```

No application occurs. Its docstring claimed *"the daemon's evolution worker
handles actual file edits when it sees state=applied"* — **nothing in the
repository consumes `state='applied'` to apply anything.** That sentence is the
reason a status-only write looked safe, and it has been corrected in place.

**It does not merely fail to apply — it forecloses application.** The canonical
path, `evolution_engine.apply_candidate`, accepts only:

```python
if state not in ('validated', 'queued'):
    return {'error': f'Candidate {candidate_id} state={state}, expected validated/queued'}
```

A candidate flipped to `applied` can never afterwards be applied by the
canonical path. The UI operation permanently removes the candidate from the only
route that could have executed it.

## Fail-close applied

The **approve** branch returns `409` with `parked: true` before any database
work: no `UPDATE`, no `.execute(`, no `commit` reachable from it, asserted
structurally. **Rejection is untouched** — refusing a candidate manufactures no
execution claim. The replacement transition is deliberately **not guessed**.

## What canonical application actually leaves behind

`evolution_engine.apply_candidate` writes, in one transaction:

| artifact | source |
|---|---|
| `state='applied'` + `applied_at` as an **ISO string** | `_dt.now(_tz.utc).isoformat()` |
| `pre_patch_score_avg` | measured before the patch |
| a `watchdog_context` row keyed by candidate | `INSERT OR REPLACE` |
| a backup file | `shutil.copy2` before replacement |

## The two existing `applied` rows — standing UNKNOWN, preserved

| id | `applied_at` | format | `pre_patch_score_avg` | `watchdog_context` | `backup_path` |
|---|---|---|---|---|---|
| 22 | `2026-04-17T03:24:01.377849` | **ISO** | 48.55 | **absent** | NULL |
| 25 | `1776748265.34678` | **unix float** | 57.4 | **absent** | NULL |

`watchdog_context` holds rows for candidates **4 and 8 only** — neither applied
row.

The canonical writer emits ISO; the cockpit emits `_time.time()`. Row 25's
format therefore **matches the cockpit's signature** and row 22's matches the
canonical writer's. **This is a lead, not a determination.** Their execution
standing remains **UNKNOWN**, neither upgraded nor downgraded, and both rows are
preserved byte-for-byte.

## Preregistration — the canonical lifecycle

| question | to be answered by ruling |
|---|---|
| what an owner approval **means** | consent to *attempt* application, or a *record* that the owner assented? |
| which durable artifact represents approval | a new `approved_at` + approver identity, or an existing queue row? |
| what the transition should be | leave `validated`; move to existing `queued`; enqueue an existing canonical job (`proposal_jobs` exists); or invoke the existing authorized apply path |
| how execution is separately witnessed | `watchdog_context` row + backup file + ISO `applied_at` + `pre_patch_score_avg`, all four present |
| how `applied` becomes reachable | **only** as an outcome written by `apply_candidate` after those artifacts exist |

**Required invariant:** *`applied` means the application event occurred and its
required execution evidence exists.* A status-only UI operation may never
manufacture that state.

**Controls to accompany any repair:** approval writes no `applied`; a candidate
approved through the UI remains eligible for the canonical path; `applied`
without a `watchdog_context` row fails a verifier; rows 22 and 25 unchanged.

---

# Instrument 1 — trace harness. CONFIRMED.

## Producer contract, as it actually is

`daemon/inbound_core.py` sets `terminal_state` to `s4_intercept` (`:348`) and
`s4_intercept_partial` (`:359`), and populates `_trace.s4_intercept`
(`trace_schema.py:216`).

## Validator contract, as it actually is

```python
_VALID_TERMINAL_STATES = frozenset({"replied", "errored", "timed_out", "denied"})
```

Both producer states are rejected. **Census of the live store: 1,023 trace rows
across 67 files — `replied` 968, `s4_intercept` 54, `errored` 1.** The 54 are
producer-valid evidence the instrument calls invalid.

## Second defect — an obsolete hash relationship

`scripts/validate/trace_harness.py::check_hash_invariant` asserts
`final_text_hash == sent_text_hash == stored_text_hash`.

`trace_schema.py` states the opposite, explicitly:

> *"each hash a NAMED artifact. **Equality is not the invariant.** … On a
> support-gate-transformed turn the owner saw a co-authored composite while
> history kept Maez's own pre-gate words, so they legitimately differ …
> `stored_text_hash` predates this distinction … It is retained and deprecated,
> never redefined."*

The validator enforces an equality the schema retired, against a field the
schema deprecated, ignoring `history_stored_text_hash` which replaced it.

## Preregistration

| # | requirement | falsified by |
|---|---|---|
| T1 | terminal-state set is derived from the **producer**, including `s4_intercept` and `s4_intercept_partial` | a producer-emitted state the validator rejects |
| T2 | the hash check asserts each named hash **describes its named artifact**, not mutual equality | any equality assertion across differently-named artifacts |
| T3 | `stored_text_hash` is read as deprecated; `history_stored_text_hash` is the current field | a check treating the deprecated field as authoritative |
| T4 | a legitimate support-gate divergence **passes** | a FAIL on a turn `support_gate_intervention` explains |
| T5 | all 1,023 historical rows preserved; the 54 are **not rewritten** | any edit to a trace row |
| T6 | the validator's contract is asserted against the producer, so drift fails the instrument | a validator constant with no producer-derived test |

---

# Instrument 2 — ledger tests. **Reported cause NOT reproduced.**

The report states the independent test hash recipes are stale. I could not
confirm that, and say so rather than repairing to the report.

**What I did establish:**

- The canonical contract is `chain.compute_chain_hash` / `chain.verify_chain`.
- `tests/test_ledger_chain.py` consumes it **55 times** and, with
  `test_ledger_append_only.py`, **83 tests pass**.
- `test_ledger_append_only.py`'s two `hashlib.sha256` uses mint **synthetic
  fixture seeds** (`"seed-turn-" + turn_id`), not chain recipes.
- The **7 real failures are all in `tests/test_ledger_spool.py`** — drainer,
  redrive, quarantine, stale-temp-file — failing as `0 != 1` / `0 != 2`: nothing
  drains.
- **A tempting hypothesis, disproven:** `ledger_writes_enabled()` is `False`
  (writes are birth-gated), but the spool tests set
  `MAEZ_LEDGER_WRITES=1` themselves via `patch.dict` at eight sites. The gate is
  not the cause.

## Preregistration

| # | requirement |
|---|---|
| L1 | **reproduce the actual cause of the 7 spool failures first.** No test is changed before its failure is explained |
| L2 | where a test does maintain an independent recipe, it consumes `compute_chain_hash` / `verify_chain` instead |
| L3 | **no production chain row is modified** to satisfy any test |
| L4 | if production and the canonical verifier agree and only the oracle disagrees, the oracle changes — but that agreement is demonstrated, not assumed |

**L1 is the load-bearing one.** Changing tests to match production without
knowing why they fail is exactly how a stale instrument becomes an unfalsifiable
one — and an instrument that agrees with production by construction is the
defect these audits keep finding.

**No implementation beyond the cockpit fail-close.**
