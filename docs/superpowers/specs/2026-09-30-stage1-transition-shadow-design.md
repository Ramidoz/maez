# Stage 1 — Transition record, shadow only (DESIGN + shadow implementation; not live)

Status: **DESIGN FOR OWNER REVIEW — amendment A2 (owner, 2026-10-01) below SUPERSEDES every conflicting statement in §3–§7 (witness rule, execution boundary, frame phase); built in shadow; Witness Inventory V1 frozen by the owner 2026-10-01; live store not armed. Amendment A1 (owner, 2026-09-30) applied: the evidence-at-frame (pre-execution) marker is a
content-addressed commitment to the exact eligible source records (§3.1, §3.4, I13, T15); B0 deferred until Stage 1 has produced
clean witnessed transitions (§9). Committed with Stage 1 (owner, 2026-10-01); the live store stays unarmed (MAEZ_TRANSITION_SHADOW off).** Implements Stage 1 of
`2026-09-10-developmental-nervous-system-architecture-design.md` (Rev 2.1, accepted; §1 life record, §5 loop, §6 testimony,
§F stage table). The owner's Stage 1 brief (2026-09-30) is binding.

Stage 1 builds no predictor, no learning, no consumer, and no behaviour change.

The spec's own precondition carries over in this form (owner, 2026-10-01): Stage 1 code is built and tested in shadow against a
**pinned, unfrozen** witness inventory; the live store is never armed, and no witnessed standing can arise in ordinary life,
until the owner freezes the inventory (§4). Only the owner can freeze it.

---

## A2. Owner amendment (2026-10-01): execution boundary and frame phase

**A2.1 Witness inventory.** A refusal before the effectful primitive crosses its execution boundary is
always `attempt_only`, including a refusal inside the handler (`refused_in_handler`), whatever the
receipt's broader `execution_started` flag says (that flag is set when the handler is entered).
`lived_witnessed` requires mechanical evidence that the primitive genuinely began:

- a process exit code returned by the channel under a process-channel action (exit success, exit failure, or
  post-execution failure after the process returned);
- `subprocess.TimeoutExpired` under a process-channel action (`run_shell` and its aliases `query_system`,
  `run_readonly_command`, `run_safe_command`, `run_script`, all `_do_run_shell`; only raised after its one process was spawned);
- a WC3 `state_transition` (the file operation crossed its boundary).

Anything else is `attempt_only`. A normal return is **not** boundary evidence: many handlers return a refusal, skip
or error string without raising and the engine records success, so a returned primitive with no channel or state
transition is `attempt_only`. Exit codes and timeouts count only under the process-channel actions, whose shared
primitive `_do_run_shell` spawns exactly one process; a state transition counts only under `write_any_file`. The revised inventory is pinned by hash and was
frozen by the owner as Witness Inventory V1 (A2.3); the daemon arms the live store only when it is frozen AND
MAEZ_TRANSITION_SHADOW=1.

**A2.3 Witness Inventory V1 (owner-approved and frozen, 2026-10-01).** `attempt_only` means: *Stage 1 has no admissible mechanical evidence establishing a world consequence. This standing does not assert that no external effect occurred.* V1 limitation: successful non-process actions without a frozen execution-boundary marker, and effectful operations that fail before producing such a marker (e.g. a write_any_file that fails partway, before WC3), are deliberately undercounted as attempt_only. A shell's own exit code 126/127 is admissible as `process_returncode`: the witnessed fact is the shell/process-channel result, not execution of the requested inner command. The run_shell aliases `query_system`, `run_readonly_command`, `run_safe_command` and `run_script` are process-channel actions.

**A2.2 Frame phase.** Every frame carries `semantic_phase = "pre_execution_state"`. A frame is written at
ActionEngine dispatch, before the gates and before execution. It is **not** a planner-decision snapshot.
Queued and card-gated actions are dispatched substantially after the upstream decision (minutes, or after an
owner approval), so their frames cannot be evidence of what information existed when that decision was made.
Future experiments may use frames to predict consequences from pre-execution state; none may reinterpret a
frame as a decision-time record. No planner hook is added in Stage 1.

---

## 0. One-paragraph summary

The organ is one append-only shadow store with three immutable atom kinds, and a pure projection over them.

**Atom kinds** (all keyed by the existing Identity Spine `execution_root_id`):

- **DecisionFrame** — written in-process, before the action's authority gates run.
- **ChannelOutcome** — written from the action's own terminal execution receipt.
- **WitnessedJoin** — minted only when the frozen witness inventory admits the pair.

**Two hook points, and only two.** Both are in `ActionEngine`, the choke point every engine action already passes through:

- `_execute_action`, right after root resolution;
- `_receipt`, right after the receipt is written.

Both are behind a default-off flag and never raise into the action path.

**What the frame records.** It records what was knowable before the act:

- the identities: root, turn root, action, tier, parameter fingerprint, provenance class, procedure identity;
- a **content-addressed commitment** to the exact eligible source records that existed at that instant (amendment A1).

It deliberately records **no prediction content.** A frame with no predictor is a *pre-execution-state commitment* (A2), not a prediction.
A meaningful prediction needs a predictor. The trivial baseline that would supply one is proposed separately (§9) and is not
part of the record layer.

---

## 1. Code census (read-only; four independent census passes, the load-bearing claims re-verified by hand)

### 1.1 Reusable action identity

- **Root identity:** `core/actions/execution_identity.py`.
  - `new_root_id()` (:76) returns 32 hex from `secrets.token_hex(16)`.
  - The turn axis is the ContextVar `_TURN_ROOT`, read by `current_turn_root()` / `turn_root_or_none()` (:84–116).
  - `provenance_class()` (:133) returns `ordinary_life | test | shadow | unknown`.
  - There is **no root table**; a root lives only as fields on records.
- **Every engine action passes `ActionEngine._execute_action`** (`core/actions/action_engine.py:1161`).
  - The root is passed in or minted at :1171.
  - Every terminal branch calls `_receipt` (:1386), which builds `execution-receipt-v1` (`execution_identity.py:224–286`)
    and appends to `logs/execution_receipts.jsonl`.
- **Families that reach the engine:**
  - `engine.tool_call` (brain_loop :3122);
  - `engine.queued_cycle_action` (:1092);
  - `engine.card_gated_action` (decision_pipeline :420–443, :2194);
  - the public wrappers: run_shell, web_search, fetch_url, write_file, ….
- **Families that do NOT pass the engine,** and so are out of Stage 1 scope:
  - Telegram egress (its own root and receipts);
  - subscription proxy;
  - wondering probes;
  - capability refusals;
  - and rootless paths: chat allowlist refusals (`brain_loop.py:3099`), `skills/dev_notifier.py` direct sends, voice output,
    cockpit restart.

### 1.2 Mechanically witnessed outcomes available today

| Record | Witness basis | Usable in Stage 1 |
|---|---|---|
| `execution-receipt-v1` (engine `_receipt`) | the action's own channel: `authority_decision`, `execution_started/completed`, `result_status`, `failure_phase`, `returncode` (the execution's own channel, R2b), stdout/stderr sha, `output_sha256` | **Yes: the Stage 1 outcome source** |
| WC3 `state_transition` {target_path, pre_sha256, post_sha256} (`_do_write_any_file`) | the action's own write, with content identity | **Yes**, as part of the same receipt |
| Telegram `telegram-egress-sent-v1` (`message_id`, `transport_return`) | channel return | Later family (not engine) |
| pending card `channel_message_id` ← owner `reply_to_message_id` | identity-carried sensed join | Later; how the match was made is not persisted |
| external fetch diagnostics (`status_code`, `request_id`) | channel return, but **no root** | W*: needs root stamping |
| subscription proxy `calls` | own root; caller root lost over HTTP | W*: needs a caller-root header |
| digital-body proc/net/unit senses | **no action identity anywhere** (no pid captured on any action path; `subprocess.run` everywhere) | **No.** Temporal only (H). W* would need Popen pid+starttime → `instance_id`, or `systemd-run` unit names |
| consequence_memory `feedback`, card_rejected `outcome` (LLM classifier), lived episodes, reflections | brain/owner testimony | **Never** a witnessed outcome |
| routing `outcome_quality`, audit_log `outcome`, quality.db `outcome` | mutable self-verdicts or judge-derived labels | **No** |

**Synthetic values that are not channel returns** (must never be read as `returncode`):

- `action_engine.py:1515` — synthetic `returncode=2` in `ShellCommandError`. The receipt keeps the real stash code; the
  consequence text says `exit=2`.
- `tool_loop.py:250,252` — 124 on timeout and 1 on runner error, recorded as `returncode` in wondering receipts.
- `decision_pipeline.py:2307` — `rc = 0 if ok else 1`, a fabricated code in card-resolved probes.

### 1.3 Where the record should live

- **Store:** `memory/transition_shadow.db`, through `core/infra/paths.memory_dir()`, with an env override
  `MAEZ_TRANSITION_SHADOW_DB_PATH`. Template: `core/cognition/salience_ledger.py:17,49–63` (path returned without initialising).
  - Never under `core/` (`core/memory/` already holds three stray DBs; see §10).
- **Live authority by composition:** the module holds `_LIVE_SINK = None`. Only `daemon/maez_daemon.py::_arm_live_witness_sinks`
  (:15018) names the live file, and only when the flag is on. Precedent: `tests/test_c1b_pre_planner_recognition.py:184–215`.
- **Code:** a new package `core/transitions/` (no shim; a new package, not a Phase-3 move).

### 1.4 Fields available before action time (at the `_execute_action` hook)

- **Available:**
  - `execution_root_id`;
  - `turn_root_id` (ContextVar; may be empty → `unknown`);
  - `action`, `tier`;
  - `execution_fingerprint` (sha256[:32] of canonical action+params, `action_identity.py:81`);
  - `provenance_class`;
  - wall clock;
  - a monotonic clock in the body's clock domain `mono:<node>:<boot_id>` (precedent: `core/body/senses/envelope.py`,
    `scripts/body_genesis.py:45–80`).
- **Not available in the engine:**
  - the brain `pass_id` (exists only at the brain_loop site, and only on the pipeline-EXECUTED branch);
  - any situation or state snapshot (none exists anywhere at mint time).
- **Deliberately excluded:**
  - `reasoning`: brain testimony. It must not enter a frame;
  - raw `params`: privacy. The fingerprint is enough to join.

### 1.5 What requires invention

1. The three atom kinds, their store and their append-only triggers.
2. The **evidence commitment** (amendment A1): a content-addressed commitment to the exact eligible source records available at
   frame time, so a later predictor can be scored only on records that provably existed before the act (§3.1, §3.4).
3. The frozen **witness inventory v1** document and its hash.
4. A same-process monotonic ordering proof between frame and outcome. Receipts carry wall floats only, and the spine has no
   monotonic clock (census §5).
5. The pure projection (replay) and its status vocabulary.

### 1.6 Does anything already mutate behaviour from these signals? (yes, and Stage 1 must touch none of it)

| Component | Signal → behaviour | Live? |
|---|---|---|
| Learned routing priors + veto | `routing_observations.outcome_quality` (judge-derived, mutable) → suppresses the web-search reflex (`maez_daemon.py:8436`) | LIVE (`MAEZ_ROUTING_PRIORS_ENABLED=1`) |
| consequence_memory | tool-failure / card / capability_degraded rows → planner prompt `{_consequences_block}` (`brain_loop.py:2786–2856`) | LIVE, unflagged |
| Scar tissue | fabrication/veto/card scars → lived episodes (recallable) | LIVE (`MAEZ_SCAR_TISSUE=1`) |
| Fabrication few-shots | past catches → judge prompt | LIVE, unflagged |
| **Salience broker "SHADOW"** | any proposal → `salience_marked` → `evaluate_durability` returns `salience_rescue` → **decides which thoughts become durable memory** (`metabolic.py:47`, daemon :6914) | **LIVE effect behind a flag named shadow**; its `control_withheld` arm is a label only |
| Candidate delivery / recognition / formation | lexical recognition → delivery packet into the planner | LIVE via `config/.env` |
| `moment_assembly_diagnostic` anticipation/surprise | — | no production caller |

**Nothing today mutates behaviour from a pre-action prediction or a witnessed action→outcome join, because neither exists.**
Stage 1 adds none, and §7's zero-effect tests prove it.

---

## 2. Prior art (paperclip line-verified unless marked)

| Source | Borrowed | Not borrowed |
|---|---|---|
| Bottou et al., *Counterfactual Reasoning and Learning Systems*, JMLR 2013, arXiv:1209.2355 (L167, L174, L66) | log (context, action, scores used, outcome) **before execution** (Stage 1: at dispatch, which A2 distinguishes from the upstream decision); a predictor's output is a variable in the causal graph, not truth | importance weighting; policy optimisation. Without logged randomisation, counterfactual policy value is **not identified**, and the design must not imply it is |
| Swaminathan & Joachims, *CRM*, arXiv:1502.02362 (L41–42) | the record is written before the act (Stage 1: at dispatch, not the upstream decision, A2), **never reconstructed** | the learning objective |
| Li et al., WSDM 2011, arXiv:1003.5956 (L57, L65) | replay as a deterministic ordered fold; unchosen outcomes stay **unknown** | the unbiasedness theorem (needs a random logger) |
| Li et al., geo-distributed feature store, arXiv:2305.20077 (L94–98) | as-of reads; "not materialised" ≠ "no data" → the watermark design and `unknown ≠ absent` | rebuilding as-of state later from mutable tables |
| Kapoor & Narayanan, arXiv:2207.07048 (L54) | the temporal-leakage checklist for the join | — |
| Ortega et al., *Shaking the foundations*, arXiv:2110.10819 (L59, L70) | own actions are interventions; "one cannot learn from one's own actions, but only from their effects" → only witnessed effects get standing; self-generated records are never observations | Thompson-sampling policy |
| *The Log is the Agent* (ActiveGraph), arXiv:2605.21997 (L26–38) | log as source of truth; state = deterministic fold; no wall-clock or random reads at replay | its `caused_by` (trigger lineage ≠ witnessed cause); fork "what-ifs" (simulations, not interventions) |
| Bitemporal store, arXiv:2607.26520 (L38–39); Snodgrass (not on paperclip) | valid time vs transaction time on every atom | update/delete semantics |
| Dual-write recovery, arXiv:2608.00501 (L182–186) | exactly-once = at-least-once + idempotent consumer, **only if dedup memory never expires** → content-addressed ids in the ledger itself | TTL caches |
| Gneiting & Raftery 2007 (not on paperclip; via arXiv:2510.27688 L55); Dawid et al. arXiv:1104.2224 | log score as later *measurement*; pairs are serially dependent | the score as a target |
| W3C PROV-DM (not on paperclip) | Entity/Activity/Agent vocabulary for producers | PROV relations are provenance, **not causation** |
| Counter-examples: Reflexion (arXiv:2303.11366), Speculate-with-Memory (arXiv:2607.12236 L30) | — | both fold prediction errors into self-authored lessons or prompt constraints. No LLM-agent work found keeps prediction and observation as separate immutable records |

---

## 3. Proposed schema (minimum)

All atoms are canonical JSON (sorted keys, no floats except where stated, UTF-8) stored in SQLite.

- `atom_id = sha256(kind || canonical_content)`, which gives content-addressed idempotency.
- Every atom carries the **common envelope**:

```
atom_id            text  primary key (content address)
kind               'decision_frame' | 'channel_outcome' | 'witnessed_join'
schema_version     'transition-shadow-v1'
producer           'core.transitions@1'
procedure_sha256   sha256 of the producing module's source bytes at import (procedure identity)
provenance_class   from execution_identity.provenance_class()  (ordinary_life | test | shadow | unknown)
execution_root_id  32 hex (Identity Spine root; NOT NULL)
turn_root_id       32 hex or 'unknown'
recorded_wall_ns   int (transaction time: when this store learned it)
recorded_mono_ns   int
clock_domain       'mono:<body_node_id>:<boot_id>'
process_instance   '<pid>:<process start ticks>' (so mono comparisons are only made within one process instance)
```

### 3.1 `decision_frame` (pre-action; one per root)

```
action             text           -- engine action name
tier               int
execution_fingerprint text        -- existing action_identity fingerprint (no raw params)
frame_site         'action_engine._execute_action:pre_gate'
semantic_phase     'pre_execution_state'   -- A2: never a planner-decision snapshot
evidence_commitment json          -- amendment A1: content-addressed, never positional:
                                     {"eligibility": "transition-shadow-eligibility-v1",
                                      "chain_seq": n,              -- number of eligible atoms committed
                                      "chain_head_sha256": h_n,    -- hash-chain head over exactly those atoms (see §3.4)
                                      "last_atom_id": a_n | null,  -- content address of the newest committed atom
                                      "ineligible_sources": ["execution_receipts_jsonl_other_process",
                                                             "body_sinks", "ledger", "traces", "memory_stores"]}
predictions        []             -- ALWAYS EMPTY in Stage 1 (see §9); presence of a predictor is a later, separate atom kind
```

### 3.2 `channel_outcome` (terminal; one per root per receipt)

```
source_kind        'execution-receipt-v1'
source_sha256      sha256 of the exact receipt row bytes written by _receipt
observed_from      'in_process_receipt'        -- the only admissible origin in Stage 1
authority_decision, execution_started, execution_completed, result_status, failure_phase   (copied verbatim)
returncode         int | null     -- copied verbatim from the receipt (the execution's own channel, R2b); never a synthetic code
returncode_origin  'channel' | 'absent'
state_transition   {target_path_sha256, pre_sha256, post_sha256} | null   -- path hashed, not raw
raised_exception   {class, cause_class, timeout_family, origin} | null   -- class names only, never a message
attempt_class      closed vocabulary (completed_reported_success, started_failed, timed_out, post_execution_failed,
                   refused, refused_in_handler, unavailable_tool, dispatch_mismatch, not_started_other)
execution_boundary process_returncode | process_timeout | state_transition | none   -- A2, re-derived on every check
output_sha256      text | null
receipt_started_wall, receipt_ended_wall   -- copied wall floats as text (valid time as reported by the channel)
```

The authoritative closed field sets are `schema.FRAME_FIELDS` and `schema.OUTCOME_FIELDS`; the outcome also copies `action`,
`tier`, `execution_fingerprint`, `receipt_turn_root_id`, `receipt_provenance_class`, `stdout_sha256` and `stderr_sha256`.

**Closed field sets:**

- An outcome **cannot** carry `reasoning`, `feedback`, `summary`, `lesson`, `classifier`, or any free text except hashes.
- A frame **cannot** carry any outcome field.

### 3.3 `witnessed_join`

```
frame_atom_id      text
outcome_atom_id    text
join_class         'witnessed' | 'attempt_outcome'   -- A2: attempts are joined as attempt_only
witness_rule       'WI1:same_root_same_process_primitive_boundary' | 'WI2:wc3_state_transition' | 'WA:same_root_same_process_attempt'
witness_inventory_sha256  sha256 of docs/provenance/transition_witness_inventory_v1.json
ordering           {"frame_mono_ns": a, "outcome_mono_ns": b, "basis": "same_process_monotonic"}
standing           'lived_witnessed' (witnessed) | 'attempt_only' (attempt_outcome)   -- by class (A2)
```

The schema also defines, but Stage 1 never mints, `attributed_join` (`join_class='attributed'`, required `rule_id` +
`rule_version`, `standing='hypothesis'`). Its only purpose in Stage 1 is the confusion test (§7, T4).

### 3.3a Eligibility and the evidence commitment (amendment A1)

**Eligible in Stage 1:** exactly the organ's own prior atoms (frames, channel outcomes, witnessed joins), each already a
content address. Every in-process receipt reaches the organ as a `channel_outcome` atom, so the chain covers every prior witnessed
outcome Maez has, byte-identified.

**Ineligible in Stage 1, named rather than silently absent:**
- body sinks;
- other-process receipts;
- ledger, traces and memory stores.

A later stage adds a source only by a new eligibility version, with each record referenced by its content address (body:
`event_id` + `payload_sha256`; receipts: sha256 of the exact line).

**The commitment is a hash chain**, so it stays constant-size while naming an exact set:

```
h_0 = sha256("transition-shadow-chain-v1")
h_k = sha256(h_{k-1} || atom_id_k)        for the k-th eligible atom, in append order
```

- The frame records `(chain_seq = n, chain_head_sha256 = h_n)`, computed **before** the frame's own atom is appended.
- Anyone can recompute `h_n` from the store and get exactly the set of `n` records the frame could have used: nothing more,
  nothing later.
- Altering, removing or reordering any committed atom changes `h_n`.

### 3.4 Storage invariants (SQLite)

- **Append-only:** one table per kind, with unconditional `BEFORE UPDATE` / `BEFORE DELETE` triggers that `RAISE(ABORT)`, plus
  a `no_replace` guard (precedent: `core/evolution/wants.py:277–296`, `core/ledger/migrations/0002_triggers.sql`).
- **Uniqueness:** `UNIQUE(execution_root_id)` on frames; `UNIQUE(execution_root_id, source_sha256)` on outcomes;
  `UNIQUE(frame_atom_id, outcome_atom_id, witness_rule)` on joins.
- **Idempotent insert:** `INSERT … ON CONFLICT DO NOTHING`. A redelivery reports `already_present` and writes nothing.
- **Single writer:** the daemon (see the SQLite WAL multi-writer hazard).
- **The chain:** a `chain` table `(seq INTEGER PRIMARY KEY, atom_id UNIQUE, prev_head, head)`, append-only by the same triggers.
  It is written in the same transaction as the atom it extends, so an atom and its chain link exist together or not at all.

---

## 4. Witness inventory v1 (revised by A2; frozen by the owner as Witness Inventory V1, 2026-10-01)

The authoritative text is `docs/provenance/transition_witness_inventory_v1.json` (hash pinned in
`core/transitions/witness_inventory.py`). In short:

| Rule | Standing | Requires |
|---|---|---|
| **WI1** | `lived_witnessed` | same root, same process instance and clock domain, frame before outcome, same action and fingerprint, authority permitted, execution started, and boundary evidence `process_returncode` or `process_timeout` under a process-channel action (`run_shell`, `query_system`, `run_readonly_command`, `run_safe_command`, `run_script`: all `_do_run_shell`, one spawn) |
| **WI2** | `lived_witnessed` | WI1's pairing, plus boundary evidence `state_transition` under `write_any_file` |
| **WA** | `attempt_only` (no admissible evidence of a world consequence; does not assert that no external effect occurred) | WI1's pairing with no boundary evidence: every refusal (gate or in-handler), dispatch rejection, unavailable tool, a handler returning a refusal/skip/error string, any non-channel return |
| **Never witnessed** | — | temporal proximity; body events without an action-minted identity; any LLM, classifier, judge or owner text; consequence feedback; outcome_quality; audit/quality verdicts; synthetic return codes; cross-process historical receipts; the receipt's `execution_started` flag on its own |

**Deliberate divergence, owner decision D1.** The existing reader `core/actions/witness.py:112` gives no witness class to any
record with `execution_completed = false`. That excludes every started-then-failed command, although the command ran and its
channel returned. WI1 admits them, because failures are the most informative outcomes for E1.

`witness.py` is **not modified**. Its semantics stay as the spine-closure checks rely on them.

---

## 5. State machine (a projection; no state is ever stored, no row is ever updated)

```
                      frame written (pre-gate, pre_execution_state)
   (nothing) ──────────────────────────────► FRAMED
       │                                         │ in-process receipt for same root WITH boundary evidence (A2)
       │ receipt without frame                   ├──────────────────────────────────────────► WITNESSED (join WI1/WI2)
       ▼                                         │ in-process receipt WITHOUT boundary evidence (incl. every refusal)
   UNFRAMED_OUTCOME                              ├──────────────────────────────────────────► ATTEMPT_RESOLVED (attempt_outcome)
   (kept; never joined;                          │ no receipt for this root (crash, raise, process exit)
    excluded from any                            ▼
    prediction scoring)                       UNRESOLVED  (explicit; never inferred as failure or success)
```

- `project(atoms) -> {root: status}` is a **pure function**: no clock reads, no I/O, and it ignores input order.
- **UNRESOLVED** is the projection of "frame exists, no outcome atom". It is never written as an outcome and never scored.
- A later outcome for the same root, if it ever arrives in process, simply makes the projection advance.
- **FRAMED vs UNRESOLVED (A2):** replay takes the replaying process instance as an explicit input; a frame without an outcome is
  FRAMED only if written by that live instance (an outcome can still arrive in process), otherwise UNRESOLVED.
- **CONFLICT also covers (A2):** any atom failing the closed schema on replay, a frame+outcome pair with no admissible join,
  a stored join the pinned inventory does not re-admit, and a join without both its atoms. Replay never raises.
- **Conflicts are recorded, never resolved by overwrite.** Two distinct outcomes for one root (a crash plus re-execution of a
  queued entry under the same root is possible; census §5) → status `CONFLICT`, with both atoms kept.

---

## 6. Invariants (each one maps to a test in §7)

1. **I1:** `frame.recorded_mono_ns < outcome.recorded_mono_ns`, within the same `process_instance`. A join with a different
   process instance or clock domain is refused.
2. **I2:** a frame is written before `_s7_invocation_gate`, `_covenant_gate` and execution, by program order. The test
   observes it through a fake primitive that records the frame count at execution time.
3. **I3:** `frame.execution_root_id == outcome.execution_root_id == receipt.execution_root_id` for every join.
4. **I4:** `join_class ∈ {witnessed, attempt_outcome, attributed}` (A2). Only `witnessed` carries `standing='lived_witnessed'`; `attempt_outcome` is `attempt_only`; `attributed` is never minted in Stage 1. Every reader API
   takes the class as a required argument, and there is no API that returns both mixed.
5. **I5:** atoms are immutable. UPDATE, DELETE and REPLACE abort at the database. Frames hold no outcome fields; outcomes hold
   no prediction fields; neither holds interpretation fields.
6. **I6:** replay is deterministic. `project()` on any permutation of the same atoms gives byte-identical output. Re-ingesting
   the same receipt bytes gives the same `atom_id`.
7. **I7:** idempotent ingestion. Duplicate delivery yields zero new rows.
8. **I8:** a missing outcome is `UNRESOLVED`. Nothing infers it, scores it or drops it.
9. **I9:** outcomes are admissible only from `observed_from='in_process_receipt'`. Text fields, brain-originated records and
   owner testimony are rejected at construction by type.
10. **I10:** zero live effect. With the flag on or off:
    - the engine's `ActionResult` and the receipt bytes are identical;
    - planner prompt bytes are identical (fake `chat_fn`);
    - consequence_memory, routing, salience, recall and durability decisions are unchanged;
    - no module outside `core/transitions/` and the two engine hook lines imports the organ.
11. **I11:** hooks never raise into the action path. Any organ failure is logged and recorded as a loss counter in-process.
    The action proceeds exactly as with the flag off.
12. **I12:** no backfill. Historical receipts written before the organ existed are never ingested (forward-only life).
13. **I13:** the frame's evidence commitment is reproducible and leak-free:
    - recomputing the chain to `chain_seq` gives `chain_head_sha256`;
    - no atom whose `recorded_mono_ns` is later than the frame's (in the same process instance) is inside the committed set;
    - every ineligible source is named explicitly.

---

## 7. Test plan (RED first; one file at a time; never discovery; tmp stores only)

| # | Owner requirement | Test (file) |
|---|---|---|
| T1 | frame (pre-execution state) precedes action | `test_transition_shadow_engine_hooks.py`: fake primitive records `store.count('decision_frame')` and `mono_ns` at execution; assert frame exists and `frame.mono < exec.mono < outcome.mono`. Also gate-refused path: frame exists before the refusal |
| T2 | outcome timestamp follows action | same file: `outcome.recorded_mono_ns > frame.recorded_mono_ns`; a crafted outcome with an earlier mono or a different process instance is refused at join |
| T3 | action root matches | join refuses mismatched roots; every minted join satisfies I3; a receipt with another root never joins |
| T4 | witnessed vs heuristic cannot be confused | `test_transition_shadow_schema.py`: attributed join without rule_id/version is refused; attributed can never carry `lived_witnessed`; reader APIs require the class; mutation test: swapping the class constant fails |
| T5 | prediction and observation cannot overwrite each other | `test_transition_shadow_store.py`: UPDATE/DELETE/REPLACE abort; frame with outcome fields refused; outcome with prediction or interpretation fields refused; a second outcome for the same root gives CONFLICT with both kept |
| T6 | replay is deterministic | `test_transition_shadow_projection.py`: projection hash identical across 50 seeded permutations; projection performs no clock or I/O reads (patched to raise) |
| T7 | duplicate delivery creates no duplicate | store: ingest the same receipt twice → one atom, second returns `already_present` |
| T8 | missing outcome stays unresolved | projection: frame without outcome → `UNRESOLVED`, not failure; engine path that raises before `_receipt` → UNRESOLVED |
| T9 | brain testimony cannot become lived evidence | schema: constructing a `channel_outcome` from a consequence_memory row, a classifier result, an owner utterance or text-bearing input raises; `observed_from` closed set; synthetic return codes (124/1/2, fabricated rc) cannot be ingested as `returncode_origin='channel'` |
| T10 | zero effect on live behaviour | `test_transition_shadow_zero_effect.py`: flag on vs off over a scripted engine run → identical `ActionResult`, receipt bytes, captured planner prompt bytes (template: `test_prompt_delivery_receipt_is_observational.py`), consequence_memory rows, routing/veto decision, `evaluate_durability` result; AST: no import of `core.transitions` outside the organ and the engine hook |
| T11 | hooks never raise | organ store made to raise; action result and receipt identical to flag-off |
| T12 | sink authority by composition | `test_transition_shadow_sink_authority.py`: importing grants no sink; a `None` sink writes nothing; only `daemon/maez_daemon.py` names the live path (template: `test_c1b_pre_planner_recognition.py:184–215`) |
| T13 | no backfill | a pre-existing receipts log is never read by the organ |
| T15 | evidence-at-frame (pre-execution) is content-addressed (amendment A1) | `test_transition_shadow_store.py`: recomputed chain head equals the frame's; tampering with, deleting or reordering any committed atom changes the head (detected); the frame's own atom and the action's outcome are provably outside its committed set; a frame with a positional-only marker is refused |
| T14 | inventory pinned and frozen (Witness Inventory V1) | the code's inventory hash equals the sha of `docs/provenance/transition_witness_inventory_v1.json`; producer and checker rule lists cross-tested |

**Isolation:**

- every test passes explicit tmp paths;
- `isolated_sink` covers receipts;
- row and line counts of live files are checked before and after, as a non-perturbing witness;
- no `PYTEST_CURRENT_TEST` sniffing.

**Mutants** (each must be killed):

- frame written after the gates;
- outcome copied from consequence text;
- join without a process-instance check;
- attributed class allowed `lived_witnessed`;
- trigger dropped;
- projection reading time;
- hook re-raising;
- flag default on.

---

## 8. Exact files

**New:**

- `core/transitions/__init__.py` — public read API (class-explicit)
- `core/transitions/schema.py` — atom dataclasses, canonical bytes, closed field sets, `atom_id`
- `core/transitions/store.py` — path helper, `MAEZ_TRANSITION_SHADOW_DB_PATH`, `_LIVE_SINK`, triggers, idempotent insert
- `core/transitions/witness_inventory.py` — verifies the pinned inventory, reports whether the owner froze it; join admission (WI1/WI2/WA)
- `core/transitions/hooks.py` — `frame_before_action(...)`, `outcome_from_receipt(...)`; never raise; flag check
- `core/transitions/projection.py` — pure replay → status per root
- `docs/provenance/transition_witness_inventory_v1.json` — Witness Inventory V1, `freeze_status: frozen` (owner, 2026-10-01)
- `tests/test_transition_shadow_{organ,engine,authority}.py` (the T-numbered tests above live in these three files)

**Modified (smallest possible; flag default off = byte-identical):**

- `core/actions/action_engine.py`: one call after root resolution in `_execute_action` (~:1174), one call after
  `_record_execution_receipt(row)` in `_receipt` (~:1401), passing the exact row.
- `daemon/maez_daemon.py`: `_arm_live_witness_sinks` arms the store sink only when `MAEZ_TRANSITION_SHADOW=1`.

**Not modified:** `core/actions/witness.py`, `execution_identity.py`, the receipt schema, every cognition/routing/salience/
memory module.

---

## 9. Separately proposed (NOT part of the record layer): baseline B0 — **DEFERRED by owner (2026-09-30)** until Stage 1 has produced clean witnessed transitions

**Finding:** without a predictor, a frame is a pre-execution-state commitment (A2), not a prediction. The owner's requirement 2
("pre-action prediction record") is therefore only *structurally* met by Stage 1. It becomes a real prediction only when some
predictor writes content before the act.

**Proposal B0 — `family_marginal_counts@1`.**

- **What it computes:** at frame time, from witnessed joins already in the store (strictly before the frame's watermark), the
  raw counts of each observed outcome tuple for the same `action`.
- **How it is stored:** as a separate `prediction` atom referencing the frame.
- **What it holds:** counts only. No smoothing and no probabilities in the record; any scoring rule's smoothing lives in the
  later analyser.
- **Cold start:** `n = 0`, an explicit empty distribution.
- **Effect:** it affects nothing, exactly like the frame.

It makes E1's "beats the marginal" comparison a logged-in-advance baseline rather than a retrospective one.

**Owner ruling (2026-09-30):** deferred. It is not built until Stage 1 has produced clean witnessed transitions.

---

## 10. Defects found by the census (outside Stage 1's write scope; owner decides how to proceed)

| # | Defect | Evidence | Relevance |
|---|---|---|---|
| P1 | **Maez is down.** `maez.service` failed 2026-09-29 11:53 CDT: it started while llama-server was held, exhausted 4×4 retries, and nothing restarted it after the brain returned at 23:43 | journal + `logs/maez.log` "Cannot reach LLM backend … aborting" | no natural transitions can accrue while it is down |
| P2 | Lane 0 inline actions raise NameError (`execution_root_id` undefined in `_execute_inline`, `decision_pipeline.py:913`); swallowed as `approved_and_failed` while the status says EXECUTED | verified | a whole action family silently never runs |
| P3 | Wondering card branch raises UnboundLocalError (`_probe_root` read at `wondering_cycle.py:378`, assigned at :401) | verified | probe rows and blocking never happen on that branch |
| P4 | Synthetic return codes indistinguishable from channel codes (`tool_loop.py:250,252`; `decision_pipeline.py:2307`; `action_engine.py:1515`) | verified | must be labelled before any non-engine family enters the inventory |
| P5 | Body proc/net sinks capped since **2026-09-15 11:42 (proc)** and **2026-09-20 00:13 (net)**, the first `retention.cap@1` events (corrected: file mtimes of 09-29 came from later restarts); the cap stops persistence permanently (`machine_proprioception.py:143`) | retention.jsonl, 47 cap events | process sense blind ~15 days, network ~10 |
| P6 | Salience broker "SHADOW" flag changes durable-memory selection (`salience_rescue`); its control arm is not withheld | verified | a shadow that is not a shadow |
| P7 | AGENTS.md says a Phase-5.A test catches DBs under `core/memory/`; it does not (three stray DBs exist) | `ls core/memory/*.db` | doc/guard mismatch |
| P8 | `tests/test_formation_ongoing_patch.py:279–285` asserts delivery flags off, contradicting `config/.env` | census, not run | likely failing test |

## 11. Owner decisions required before any code

- **D1** — freeze witness inventory v1, including WI1's admission of started-then-failed actions.
- **D2** — approve the two engine hook points (live code path, flag default off).
- **D3** — RULED 2026-09-30: B0 deferred until Stage 1 produces clean witnessed transitions.
- **D4** — RULED 2026-09-30: P1–P5 and P6 get separate narrow repair plans, never combined with Stage 1
  (`docs/superpowers/plans/2026-09-30-five-narrow-repairs.md`); the restart waits for the owner after the A1 status check.
