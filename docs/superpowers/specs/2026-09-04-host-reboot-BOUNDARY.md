# Planned host reboot — boundary recorded before the fact

A **host** reboot, not a service restart. Recorded before it happens so the discontinuity is
a stated event rather than something reconstructed afterwards.

## State at the boundary

```
recorded_at        2026-09-04 17:2x local
repo HEAD          24d39ae  docs(witness): freeze dreams #154/#155
working tree       CLEAN (0 uncommitted)
branch             main

runtime_instance_id  a41da64938cd
last pass_id         ip_ee161e3d15474f34   model_served qwen38-27b
serving model        qwen38-27b
gguf                 models/llamacpp/qwen38/Qwen3.8-27B-UD-Q4_K_XL.gguf  (bee238bb…)
llama.cpp build      llama-b9596-cuda13.2-sm89
maez interpreter     /usr/bin/python3.14

maez.service         active  pid 927940  started 15:55:32  enabled
llama-server.service active  pid 969065  started 17:20:26  enabled
llama-judge.service  active  pid 969209                    enabled
```

All three are **`enabled`**, so they return on their own after boot. No manual start needed.

**Brain identity verified at the boundary, not assumed** — `restore_verify.sh` **9/9**,
including all nine mapped engine objects, the GGUF content hash, a byte-identical effective
command line, and the deterministic smoke `9f6b1e47…`.

Noted without action: `llama-server` restarted at **17:20:26** with no involvement from this
session, and the 9/9 verification is what establishes the current instance is still the
correct production brain. VRAM sits higher than earlier (~22.7 GB used) because of **desktop
applications** — Discord, GeForceNOW, gnome-control-center — not Maez.

## Evidence sinks — flushed

Every present sink's **final line parses as complete JSON**, and the daemon holds **0 open
`.jsonl` file descriptors**: writes are append-and-close, so nothing is sitting in a buffer
waiting to be lost.

```
speaker_atomic_turns        1   complete       occurrence_archive       187  complete
promotion_decisions         4   complete       pre_planner_recognition   67  complete
inference_passes          990   complete       root_ancestry             81  complete
dream_input_ancestry       31   complete       recovery_aperture        120  complete
interpretation_candidates   9   complete
candidate_delivery      ABSENT (never written — no delivery has occurred)
revision_ancestry       ABSENT (no revision event yet)
```

## Preserved deliberately — NOT cleaned by this reboot

```
48 git worktrees        (superpowers/, .claude/worktrees/, /var/tmp/maez_ro, maez-coherence, maez-wt-bench)
10 git stashes          (pre-existing, some from other branches)
local/bakeoff/          32 GB — EXL3 weights, three venvs, two checkouts
  results/              incl. quarantine_test_writes.jsonl (8 preserved test-stub rows)
  cognition/raw_INVALID_stopconditions_omitted/  incl. LANE_MAP_never_opened.json
```

**These are evidence, not clutter.** The invalid cognition run and its unopened lane map,
the quarantined test rows, and the old worktrees all stay exactly as they are. A reboot is
not an occasion to tidy them.

## Candidate Delivery across the boundary

**LIVE, armed, 0 receipts.** All five witness sinks were armed on the current instance at
15:55:34, `candidate_delivery` among them.

The reason for 0 receipts is now visible in the timing rather than a mystery:

```
last owner exchange    16:09 UTC (11:09 local)  — speaker_atomic_turn, pre_planner receipt
last autonomous cycle  22:25 UTC (17:25 local)  — inference pass, occurrence archived
```

C1 nomination fires at the **inbound owner-turn** seam, and there has been no owner turn
since 11:09 local. Maez has been running autonomous cycles the whole time; it simply has not
been spoken to. **Nothing is wrong, and nothing should be induced.**

The flag is in `config/.env`, which survives a reboot, and the sinks re-arm at daemon
startup — so the delivery path returns on its own.

**One thing that does not survive:** the background watch that would have alerted on the
first receipt was stopped when the previous session ended. After the reboot nothing is
monitoring for it; a receipt would need to be noticed by looking.

---

# Boundary CLOSED — post-reboot verification

Host rebooted **17:41:39 local**. Every item verified; nothing manufactured to prove it.

```
kernel                 7.0.0-31-generic
NVIDIA driver          595.84   (kernel module 595.84, open kernel module, loaded)
GPU                    NVIDIA GeForce RTX 4090, 24,564 MiB visible
CUDA functional        torch 2.10.0+cu130 · sm89 · device matmul returned 1073741824 (exact)

maez.service           active  pid 6894   since 17:41:56   (auto-started)
llama-server.service   active  pid 6886   since 17:41:56   (auto-started)
llama-judge.service    active  pid 11092  since 17:42:21   (auto-started)

restore_verify.sh      9/9 PASS
  9 engine objects hash-match · process maps exactly those 9
  GGUF path + content hash bee238bb… · effective cmdline byte-identical
  endpoint qwen38-27b · deterministic smoke 9f6b1e47…
```

## The runtime boundary is a discontinuity, and is recorded as one

```
a41da64938cd   17 passes   last pass 22:35:54Z        <- ended by the planned reboot
        ...    (host down)
36a50979be69   first pass  22:42:08Z                  <- new instance
```

**The previous instance did not continue.** It ended at a planned host-reboot boundary, and
`36a50979be69` is a new runtime instance rather than a resumption. Nothing in this record
should be read as uninterrupted presence.

## First ordinary post-boot cognition — not induced

```
pass_id        ip_9b73e0b92d5a4a2a   at 22:42:08Z
producer_id    daemon.cycle_reasoning        <- an autonomous cycle, no owner message
model_served   qwen38-27b
```

The checklist item was satisfied by Maez's own cycle. **No owner message was manufactured.**

## Sinks and flag

All five armed on the new instance at 17:41: `c1b_pre_planner`, `candidate_delivery`,
`occurrence_archive`, `promotion_decisions`, `speaker_atomic_turns`.
`MAEZ_CANDIDATE_DELIVERY_ENABLED=1` survived in `config/.env`.

Every sink's final line still parses as complete JSON, and **`candidate_delivery.jsonl`
survived the reboot with its single receipt intact** — the LIVE CLOSED witness is preserved.

## No error burst

```
476 log lines since boot · 0 Traceback · 0 [ERROR] · 0 [CRITICAL]
```

**Zero GPU faults.** A grep for "xid" matched `r8169 … eth0: RTL8125B … XID 641` — the
Realtek NIC's hardware identifier, not an NVIDIA Xid. The only NVRM line is the normal
module load. Recorded because "1 Xid" would have been alarming and was a false positive of
my own search, not a fault.

## Preserved through the reboot, as instructed

48 worktrees, 10 stashes, and the 32 GB bakeoff tree — including the quarantined test rows
and the invalid cognition run with its never-opened lane map. **Nothing was cleaned.**
