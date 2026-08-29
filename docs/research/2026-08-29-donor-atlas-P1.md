# Open-Source Donor Atlas — P1 pass

**Status:** RESEARCH ONLY. Nothing integrated, no dependency added, no file
installed. The action-lane shadow was not touched by this pass.

**Evidence bar:** P0 leaned on documentation. This pass reads source where it
matters and separates *code-confirmed* from *advertised* from *not reached*.

**Established project context (from P0, treated as settled):**
1. `self_dev/workshop.py` has not built the expensive coding-limb pieces —
   sandbox, tool loop, diff, test, evidence, application.
2. Maez already has a capability-acquisition lifecycle (D20 / ADR-0021), so
   OpenClaw is not a lifecycle donor — at most a packaging convention.

---

## P1-0 · MicroDuck runtime — the strongest donor found so far

`pollen-robotics/microduck` · **Rust** · **Apache-2.0** · 642 commits · seven
daemons on one JSON-RPC-over-Unix-socket contract.

Top-level layout is flat, not `crates/`: `robotd`, `configd`, `btd`, `padd`,
`mediad`, `tof`, **`updater`** (not `updaterd`), plus `duck-ipc-proto`,
`duckctl`, `robotctl`, `policies`, `deploy`, `xtask`.

### `updater/src/verify.rs` — CODE-CONFIRMED

- **minisign** (ed25519), depending on `minisign-verify` — *zero-dependency and
  verify-only*, deliberately not the full minisign crate. Good posture: the
  body cannot sign, only check.
- Trust anchor is a **set** of public keys on disk, not one baked-in key:
  `KeyRing::load(dir: &Path, allow_dev_keys: bool)` reads all `*.pub` in a
  directory. Rotation and dev/prod separation fall out of that.
- Ordered gate: **manifest signature → artifact hash → artifact signature**, and
  *"nothing is extracted to a live path before signature and hash both pass"*.
- Functions: `KeyRing::verify_bytes()`, `verify_sha256()`, `KeyRing::verify_file()`.
- **Absent, code-confirmed:** no anti-rollback (no version/counter comparison)
  and no freeze protection (no expiry/timestamp check). This is exactly the gap
  TUF exists to fill, which proves the two are complementary layers rather than
  alternatives.

### `updater/src/engine.rs` — CODE-CONFIRMED

Not A/B slots. **Directory-per-release + symlink pointer**, swapped atomically:
`Store::swap_to(&manifest.version)`, active release at `store.link_path()`.

Install order:

```
preflight (clock sync, disk space, robot availability)
  -> manifest fetch + signature
  -> download to staging
  -> hash + signature verify
  -> extract to non-live extract_dir
  -> pre-install hook
  -> BOOT COUNTER ARMED          <-- before the swap
  -> symlink swap                <-- the atomic operation
  -> post-install hook, apply action, health gate
```

**Health gating** is a `HealthCheck` enum: `Socket` (polls the daemon's health
endpoint, returning `Healthy | Degraded | Unhealthy | Incompatible |
Unreachable`), `Command` (exit 0 / non-zero), or `None`.

**Rollback** triggers on: health-gate failure within timeout, hook failure, or
boot-counter exhaustion (`MAX_BOOT_ATTEMPTS = 2`). The rule is *"any failure at
or after the swap rolls back."*

**Pinning:** `pin(component, Option<semver::Version>)`, stored in `state_dir`
rather than config so it survives updates; `effective_pin()` prefers runtime pin
over config default; a pinned component refuses non-matching installs.

### Two ideas here we would probably have got wrong

1. **The boot counter is armed *before* the swap**, so a crash in the window
   between swap and health check is still recoverable. The naive design arms it
   after, and loses exactly the crash it exists to survive.
2. **`Degraded` is distinct from `Unhealthy`.** Degraded means a hardware fault
   unrelated to this release — *commit anyway*. Unhealthy means revert. Without
   that distinction, a flaky sensor rolls back a perfectly good body, repeatedly.

### Donor test

Helps: the entire "candidate body → live or reverted" span we have not built.
Deletes: staged verification, atomic activation, health gating, automatic
rollback, boot-crash recovery, pinning. Assumes only that it manages *component
releases on one device* — no agent, no goals, no ontology. State is filesystem
(`install_dir`, `state_dir`) and fully replaceable. Owns no authority: it
performs a switch; it never decides one is wanted. Shadow-able trivially (drive
it with a throwaway component). License Apache-2.0, Rust — a subprocess/IPC
boundary from Python, or a design to reimplement rather than link.

**Classification: HIGH-VALUE DONOR.** Realistically a **design donor** — the
sequencing and the two insights above are the valuable part, and reimplementing
that ~ordered pipeline in Python is cheaper than adopting a Rust daemon.

**Narrowest transplant:** the ordered pipeline + boot-counter-before-swap +
Degraded/Unhealthy split, applied to Maez component releases with S7 upstream of
the swap.

---

## P1-1 · MicroDuck RL — NOT SOURCE-INSPECTED

`pollen-robotics/microduck_rl` (MuJoCo / PPO / domain randomisation / sim-to-real)
was **not** inspected this pass. Recorded as a separate donor question —
embodiment/sim-to-real research, explicitly *not* a source of purpose. Its reward
function must never become Maez's telos. Deferred, not assessed.

---

## P1-A · Nix — the layer separation, corrected

The brief was right to insist these are different layers. Writing
"Nix/OSTree/TUF = safe updates" would flatten three distinct guarantees:

| Layer | Donor | Guarantee |
|---|---|---|
| **Build** | Nix | reproducible, sandboxed builds; complete dependency closure; immutable outputs |
| **Deploy** | OSTree (or MicroDuck's symlink model) | versioned filesystem deployments, atomic activation, rollback |
| **Trust** | TUF / Uptane / Aktualizr | authenticated metadata; key-compromise, freeze and rollback-attack resistance |

**Content-addressed derivations — checked, as instructed.** `ca-derivations`
remains an **experimental feature**: the NixOS/nix stabilisation milestone stood
at **67% complete as of April 2026**, availability is unstable-Nix-only, and it
requires explicit opt-in. So the strong claim "Nix builds are content-addressed"
is **false by default** — standard Nix is *input*-addressed: store paths hash the
build inputs, not the outputs. We still get reproducibility and immutability;
we do not get "identical output ⇒ identical path" without opting into an
unstable feature.

For Maez that means Nix is a **build-layer** donor only, and the future chain the
brief sketched is the right decomposition:

```
candidate source -> Nix reproducible build -> immutable candidate artifact
  -> tests -> Maez evaluates -> S7/owner authority
  -> atomic deployment (OSTree- or MicroDuck-style) -> health witness -> keep or roll back
```

**Classification: RESEARCH DONOR** for the build layer. Not urgent: our bottleneck
is activation/rollback, not build reproducibility.

---

## P0 revisit · OpenHands — recommendation remains PROVISIONAL

Confirmed: **MIT**, packages `openhands.sdk` plus `openhands.tools.{terminal,
file_editor,task_tracker}`; agents "can either use the local machine as their
workspace, or run inside ephemeral workspaces (e.g. in Docker or Kubernetes)
using the Agent Server."

Of the six properties required before this becomes an implementation
recommendation, the README supports **one** (isolation exists in some form) and
leaves five **UNPROVEN**:

- how `DockerWorkspace` isolation actually works — not read
- where conversation/event state persists — not documented in README
- whether execution can be *completely* confined to a disposable worktree
- whether it returns diff/test evidence **without applying to the host**
- whether the agent loop can be bypassed or narrowly wrapped for a single task
- full dependency graph

**The P0 recommendation therefore stands as provisional and must not be acted
on.** Next step is reading `agent-sdk` source directly (workspace and
conversation-state modules), not more documentation.

---

## NOT REACHED THIS PASS — stated plainly rather than padded

The following were requested at source level and are **not** assessed. No card is
offered, because a documentation-grade card would violate this pass's evidence
bar:

- **LeRobot** (`Robot.connect` / `get_observation` / `send_action` / calibration
  contracts, BYO-hardware interface)
- **Reachy 2** (gRPC↔ROS 2 bridge, protobuf body contract)
- **Graphiti** (bi-temporal model, supersession/invalidation, traversal —
  requires reading its temporal edge implementation *and* re-reading our
  `lived_graph` / episodes / autobiographical seed to compare honestly)
- **Sigstore / Rekor** (inclusion proofs, Merkle log, attestation formats)
- **Broader search** across A/B update frameworks, small robotics middleware,
  event-sourced state, causal/temporal databases, developmental robotics

These remain open. The MicroDuck source dive consumed the budget this pass, and
it was the right trade: it is the one candidate the brief singled out and it
returned the highest-value code-confirmed material so far.

---

## Ranking 1 — engineering deletion (most code we avoid writing)

1. **MicroDuck updater design** — the whole candidate-body→live-or-reverted span,
   including two failure modes we would have got wrong.
2. **OpenHands runtime** *(provisional)* — sandboxed execution, tool loop, diff +
   test evidence; the unbuilt 80% of `workshop.py`.
3. **OSTree** — atomic versioned deployment if we outgrow symlink-swap.
4. **TUF** — freeze/rollback-attack resistance we would not have invented.
5. **pyudev** — small but immediate.
6. **Nix** — real, but our bottleneck is not builds.

## Ranking 2 — architectural compatibility (cleanest transplant)

1. **pyudev** — a socket and typed events; imports nothing.
2. **MicroDuck updater** — pure mechanism, no agent, no ontology, filesystem
   state, zero authority claims.
3. **TUF** — a specification about metadata; nothing to inherit.
4. **Nix** — a build tool; hermetic by design.
5. **OSTree** — mechanism, but wants to own the filesystem layout.
6. **OpenHands** — most useful, least clean: it assumes it *is* the agent and
   owns conversation state, so the transplant must be a narrow wrapper.

**The rankings disagree exactly where the brief predicted.** OpenHands deletes
the most engineering and transplants the least cleanly; pyudev is the reverse.
MicroDuck's updater is the rare candidate near the top of both — because it is
mechanism rather than agent, which is the whole donor test in one line.
