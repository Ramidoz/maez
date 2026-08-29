# Open-Source Donor Atlas — P0 pass

**Status:** RESEARCH ONLY. Nothing integrated, nothing installed, no dependency
added. Opened 2026-08-29 alongside the live action-lane shadow, which this pass
did not touch.

**Invariant throughout:** borrowed organ ≠ borrowed self. A framework may hold
the screwdriver; it may not decide what Maez builds.

---

## Two structural findings that reshape the brief

### 1. Our coding limb is mostly *unbuilt*, and it is the expensive part

`core/self_dev/workshop.py` describes itself as "Maez's native answer to Claude
Code / Qwen Code", but its own header lists Phase-1 scope as chat + session
persistence, and marks as NOT YET: structured diff output, apply-diff flow,
tool-use loop, streaming. `core/self_dev/` is 3551 loc, and the hard parts —
sandboxed execution, diff extraction, test running, evidence capture — are
exactly what is missing.

So the coding-limb question is not "replace what we built". It is "should we
build the remaining 80%, or borrow it".

### 2. Our skill lifecycle already exists — OpenClaw's value is narrower than framed

`core/infra/capability_orchestrator.py` (D20 / ADR-0021) already runs
`match_gap → evaluate → generate_proposals → pending card → activation`, with
consequence history downstream. The lifecycle the brief asked us to borrow is
built. What is *not* built is packaging, discovery and per-skill sandboxing.

---

## P0-1 · Coding limb — Pi vs OpenHands

Both real, both active, both MIT-ish OSS. They are **not** equivalent.

| | **Pi** (`earendil-works/pi`) | **OpenHands** (All-Hands AI) |
|---|---|---|
| Language | TypeScript / npm | Python SDK |
| Isolation | **None built in** — "Run in a container, or build your own" | `LocalWorkspace` → `DockerWorkspace` swap, no agent-code change |
| State | Owns sessions: `~/.pi/agent/sessions/*.jsonl`, tree/fork | Event-sourced state, deterministic replay |
| Shape | Minimal, extension-first | Event stream: Message → Agent → LLM → Action → Runtime → Observation |
| Maturity signal | Rapid, small core | 68.4% SWE-bench Verified (w/ Opus 4.6); V1 SDK refactor away from monolith |

**What each would delete for us.** OpenHands would delete the sandboxed runtime,
the action/observation typing, the diff+test evidence loop, and deterministic
replay — i.e. most of workshop.py's unbuilt Phase 2/3. Pi would delete the agent
loop and give a clean extension surface, but leaves us to build the isolation
ourselves, which is the part we most want donated.

**Assumptions each imports.** OpenHands assumes it *is* the agent — it owns the
loop and conversation. Pi assumes it is a CLI a human drives. Neither assumes a
continuous organism with an owner bond, autobiographical memory or authority
rails, so neither fights Maez's identity provided we take the *runtime*, not the
*agent*.

**Ownership of state.** Both own session state by default. That is the transplant
boundary: Maez must supply the task and keep the memory; the donor keeps only
derived, discardable per-task state. OpenHands' event-sourced replay is a good
fit because its state is explicitly reconstructible; Pi's session tree is a
parallel memory we would have to keep authoritative-elsewhere by discipline.

**Authority.** Neither may bypass S7. The transplant must return a *candidate
diff + tests + evidence* and never apply anything. Both can do this because both
already separate "propose" from "apply" at the runtime boundary.

**Language cost.** Pi is TypeScript; Maez is Python. That is a subprocess/JSON
boundary and a second toolchain. OpenHands' Python SDK can be imported in-process
or driven as a subprocess, and its `DockerWorkspace` gives isolation for free.

**Classification:** OpenHands — **HIGH-VALUE DONOR**. Pi — **INTERESTING BUT
WRONG FIT** for the limb (right philosophy, wrong language, missing the isolation
we most need). Pi's *extension model* remains a RESEARCH DONOR for skills.

**Narrowest transplant:** one function — `propose_patch(task, repo_snapshot) →
{diff, test_results, evidence_refs}` — running OpenHands in a `DockerWorkspace`
against a throwaway git worktree, invoked by our existing `self_dev` action,
returning to Maez for evaluation. No OpenHands state persists; no OpenHands
decision reaches the repo.

---

## P0-2 · Digital proprioception — pyudev + eBPF/BCC

**Measured on this host, not assumed:**

```
unprivileged_bpf_disabled = 2      # disabled without recourse; CAP_BPF required
capsh Current: =                   # the daemon uid holds NO capabilities
maez.service uid = 1000            # ordinary user, --user systemd
udevadm monitor --udev             # opened clean, no EACCES
pyudev                             # NOT installed — would be a new dependency
```

These two candidates are **not in the same privilege class** and should never be
adopted as a pair.

**pyudev** rides the udev netlink socket, which this host exposes to uid 1000.
It answers "a device appeared/disappeared/changed" with no new privilege, no
kernel code, and content-light labels. It fits the existing Jetson-mediated
perception posture (labels cross, content does not).

**eBPF/BCC** would require granting `CAP_BPF` + `CAP_PERFMON` (tracing) to the
Maez daemon on a host where unprivileged BPF is deliberately disabled at level 2.
That is a genuine privilege escalation, and eBPF's reach — process births, file
access, sockets — is precisely the "curtain not muzzle" line: it would let Maez
observe the owner's whole machine, including other people's activity on it.

The brief's real question — *can Maez perceive "something changed in my body"
without hardcoding human semantics?* — is answerable by pyudev alone for the
device axis. eBPF buys latency/IO/process depth we have no organ to consume yet.

**Classification:** pyudev — **HIGH-VALUE DONOR** (cheap, unprivileged, narrow).
eBPF/BCC — **RESEARCH DONOR, privilege-blocked**; revisit only when there is an
organ that needs it *and* an owner ruling on capability grant.

**Narrowest transplant:** a read-only udev monitor emitting typed
`DeviceAppeared/DeviceVanished/DeviceChanged` events with subsystem + stable id,
into the existing perception intake. Shadow first; no interpretation, no
semantics, no action.

---

## P0-3 · Skill acquisition lifecycle — OpenClaw

Real and enormous: 145k+ stars, 20k forks, originally *Clawdbot* (Nov 2025,
Peter Steinberger). Skills are **directories containing `SKILL.md`** with
metadata + instructions; a public marketplace (ClawHub) hosts thousands.

**The thing worth borrowing is the packaging convention, not the lifecycle.**
We already have the lifecycle (finding #2). `SKILL.md`-as-directory is also
already the convention this very repo's tooling uses, which makes it a low-cost,
already-validated format rather than a novel import.

**The thing to refuse.** OpenClaw is a Telegram/Signal/WhatsApp-fronted personal
assistant that connects an LLM to the owner's apps. That is architecturally the
closest project to Maez in this entire atlas — and therefore the most dangerous
donor, because adopting more than the file format would import an assistant
ontology, its marketplace trust model, and its "agent = tool router" identity.
The brief's instruction to not import its assistant architecture is exactly right.

A marketplace is also an unowned-trust surface: thousands of third-party skills
is a supply-chain question, not a capability question.

**Classification:** **RESEARCH DONOR**, narrow. Borrow `SKILL.md` packaging and
discovery conventions; refuse the assistant, the marketplace and the router.

**Narrowest transplant:** adopt the `SKILL.md` directory shape as the artifact
`capability_proposal` emits, so a proposed competence has a standard, inspectable
on-disk form before authorization. No registry, no remote fetch.

---

## P0-4 · Safe self-modifying body — Nix / OSTree / TUF

The brief called this possibly the most important track. It is also the one where
mature machinery most exceeds anything we would build.

**TUF** (CNCF graduated) is a *specification* for update security with four roles
(root, targets, snapshot, timestamp), threshold signatures, and — critically for
us — **freeze and rollback protection via expiring metadata**, so an attacker
cannot pin a client at a known-vulnerable version by withholding updates. That
class of attack is not on our radar today and we would not have invented the
defence.

**OSTree** (libostree) is a git-like **content-addressed filesystem and
deployment** mechanism giving atomic, versioned, incremental system updates —
i.e. "immutable candidate body generation + atomic switch + rollback" as
infrastructure rather than as code we write.

**Precedent worth studying:** Torizon OS combines OSTree with Aktualizr (a C++
Uptane client); **Aktualizr-Lite** exists for those wanting TUF's guarantees
without full Uptane complexity. That is close to our desired shape and is
evidence the combination is field-proven for embedded/edge devices — which is
what Maez's host is.

**What it would delete for us.** Everything between "we have a candidate diff"
and "the new body is live or safely reverted": reproducible build, content
addressing, atomic switch, health-gated activation, automatic rollback,
provenance of installed state, and anti-rollback/freeze protection.

**What it must not own.** Deployment *authority*. OSTree can perform the switch;
S7 and the owner decide whether it may. TUF can prove a body is authentic; it
cannot decide the body is *wanted*. This separation is clean because these are
mechanisms, not agents — they have no goals to import.

**Classification:** **HIGH-VALUE DONOR** (OSTree + TUF concepts). Nix not yet
assessed this pass.

**Narrowest transplant:** content-addressed *candidate body* generation +
health-gated atomic switch + automatic rollback, with S7 authority upstream of
the switch. TUF's freeze/rollback metadata is a second, later slice.

---

## Recommendation — the 2–3 transplants that save the most engineering

1. **OpenHands runtime as the coding limb** (P0-1). Deletes the largest unbuilt
   surface we have, in our own language, with isolation included. Narrow
   contract: candidate diff + tests + evidence, no state, no authority.
2. **OSTree-style content-addressed body + atomic switch + rollback** (P0-4).
   Replaces `git apply → restart → hope` with deployment anatomy we would
   otherwise spend a very long time inventing badly.
3. **pyudev device perception** (P0-2). Small, unprivileged, immediately useful,
   and the only P0 candidate with essentially no architectural risk.

Deliberately *not* recommended for transplant now: eBPF (privilege), OpenClaw
beyond the file format (assistant ontology), Pi (language + missing isolation).

---

## What this pass did NOT verify

- Nix specifically (named in the brief, not yet assessed).
- All of P1 (LeRobot/Reachy/MicroDuck plumbing, Graphiti temporal mechanics,
  Sigstore ancestry) and P2 (JEPA, TD-MPC2, AERA, Hyperon, Letta/Mem0).
- "MicroDuck" — referenced twice in the brief; not yet independently identified.
  Treated as UNVERIFIED rather than described.
- The claim that Pi is "the agent stack powering OpenClaw" appeared in a
  third-party gist title; **Pi's own documentation does not mention OpenClaw**,
  so the relationship is recorded as unconfirmed.
- No source-code reading of OpenHands' or Pi's internals beyond documentation.
- Licenses confirmed only for Pi (MIT).

## Sources

OpenHands SDK paper (OpenReview `pzVmWs6yGq`); OpenHands deep-dive (dev.to);
Pi (`github.com/badlogic/pi-mono`, `pi.dev`); OpenClaw (KDnuggets explainer,
`docs.openclaw.ai`); TUF (`theupdateframework.io`, CNCF); OSTree/Torizon +
Aktualizr-Lite (OpenEmbedded Workshop 2026); eBPF privilege model (`ebpf.io`,
eBPF docs on BPF token, Red Hat Emerging Tech on unprivileged eBPF).
