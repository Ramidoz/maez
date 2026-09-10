# WITNESSED CONSEQUENCE V1 — frozen witness criterion inventory

**Status:** FROZEN by owner ruling, 2026-09-10, before any E1 predictor
performance has been observed. Versioned: V1. A later version supersedes;
it never rewrites this one.

**Scope:** the Stage 1 prerequisite named in
`docs/superpowers/specs/2026-09-10-developmental-nervous-system-architecture-design.md`
("the witness criterion inventory frozen and versioned"). Nothing here is
implemented. This document records the ruling and the read-only census
population under it.

---

## Owner ruling (verbatim)

WITNESSED requires a mechanically shared identity or an outcome returned
through the exact action execution channel.

Accepted witness classes:

**WC1 — execution-channel witness.** The exact action invocation returns
the result being recorded, with one durable action/execution identity.

**WC2 — minted/carried identity witness.** An ACTED record creates or
carries an identifier, and a later SENSED record independently carries
that exact identifier.

**WC3 — state-transition witness.** The action identifies the exact state
object being changed and mechanically records pre-state and post-state
identity/content, e.g. target path + cryptographic pre/post hashes.

Authority/audit/request records may corroborate these classes but do not
create additional lived transitions.

Maintenance, testing and research transitions retain explicit provenance
and are analyzed separately from ordinary-life transitions.

Not witnessed: temporal adjacency; shared topic/entity without action
identity; status flags written by the actuator itself without an
execution result; inferred causality; SENSED→ACTED chains such as
inbound-message→reply; internal cognition→archive lineage.

Every witnessed transition has one canonical evidential root. Multiple
records joined to that root are corroboration, not multiplicity.

---

## Population under the frozen classes (read-only census, 2026-09-10)

Counts are of canonical evidential roots. Corroborating records are named
but not counted.

### WC1 — execution-channel

| root | store | ordinary-life | maintenance / testing / research | coverage |
|---|---|---|---|---|
| `pending_cards.request_id` (result in row: `execution_success`, `execution_output`, `execution_error`) | `memory/pending_cards.db` | **63** — `run_shell` 61 (23 ok / 38 failed), `write_any_file` 2; all `telegram_text`, owner-approved; 0 test-shaped | 0 | 2026-04-13 → 2026-05-11 |
| `wondering_probes.id` (`cmd`, `returncode`, `stdout` in row) | `memory/wonderings.db` | **3** (`want:*` sources) | 27 (`smoke` 8, `self_test` 8, `cockpit_observation` 8, `window_reseed` 3) | ordinary 2026-06-10 → 06-18; other 2026-04-19 → 04-22 |
| `subscription_proxy.calls.id` (status, prompt hash, reply in row) | `memory/subscription_proxy.db` | **7** (`claude_router/call_claude` 6, `fast_backend_cloud/generate` 1) | 231 (`longmemeval-judge` 190 research; canary/shadow/witness/verify/workshop 24; `self_dev/*` 17 maintenance) — plus 4 `unknown` caller, unclassified | ordinary 2026-05-22 → 05-24 |

Corroboration for the card root, not counted: `audit_log.request_id`
(101/101 join, `outcome`, `outcome_notes` with exit code), and
`consequence_memory.tool_failure.extra_json.request_id` (95 rows).

Excluded from WC1: trace `tool_calls[].exec_state` (91 rows) — no durable
execution identity, `call_id` empty on 278/278; `fast_reply_audit` (107)
— carries a request hash, not an execution identity; `quality.action_outcomes.executed`
(11,618) — a status flag written by the actuator.

### WC2 — minted / carried identity

| root | carried into | ordinary-life | coverage |
|---|---|---|---|
| `github_provider_mirror.fetch_batch_id` `fb-e9eca58fe142` | raw store artifact `be9e8cf5-…` (`body_memory_id`, present) | **1** | 2026-06-04 |

Zero elsewhere: egress `request_id` (10,753 rows) has no later SENSED
carrier; `capability_access.jsonl` has never been written; Telegram
`update:<id>` → delivery (26/26) is a SENSED→ACTED chain and is excluded by
rule; `pass_id` lineage (898 + 16) is internal cognition→archive and is
excluded by rule.

### WC3 — state-transition

| root | pre / post | ordinary-life | maintenance / research | coverage |
|---|---|---|---|---|
| `evolution_track.candidates` id 4 (kept), 6 (rolled_back), 22 (applied) — `target_file` + `pre_patch_hash` + `post_patch_hash` | both present | 0 | **3** (evolution organ; now parked) | 2026-04-08 → 04-17 |
| `evolution_track.candidates` id 8, 25 | post hash absent | — | 2 **not witnessed** | — |
| backup snapshot path `backup ok: <path>` → `backup_drill_*.json.snapshot_path` with 71 typed sha256 checks | path identity + content hashes | 0 | **78** of 80 drills (pass 79 / fail 1; 2 drills name a path absent from the log) | 2026-04-30 → 2026-09-10 |

Excluded from WC3: dream/soul applies (11 applied + 10 rejected rows with
`applied_at`; no hash on the proposal — `identity_ledger.soul_change`
adjacency is temporal); `write_any_file` cards (no pre/post hash; counted
under WC1 only).

### Totals

| stratum | witnessed roots | families | last transition |
|---|---|---|---|
| **ordinary-life** | **74** | card shell/file 63 · probes 3 · cloud calls 7 · GitHub ingest 1 | **2026-06-18** |
| maintenance / testing / research | 339 | probes 27 · proxy 231 · evolution 3 · backup→drill 78 | 2026-09-10 |
| unclassified provenance | 4 | proxy `unknown` caller | 2026-05-04 |

---

## What this means for E1

The ordinary-life witnessed stratum is 74 roots, 61 of them one action
type on one surface, none later than 2026-06-18. It is the honest floor.
It is not a population a count predictor could be evaluated on without
the missing instrumentation landing first — Telegram `message_id`
persisted (returned by the API, dropped on 10,753 rows), `call_id` minted
at execution, `action_id` carried past the queue. Those are Stage 1
schema work and are not authorised by this record.

## Not in this document

No schema, no PREDICTED atoms, no consequence store, no predictor, no
situation codes. Formation, Recognition, Candidate Delivery and their
epochs are unaffected. `creation_manifest.md` remains owner-only and
absent.
