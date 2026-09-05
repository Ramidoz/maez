# G8 — reply-ledger model provenance: BACKLOG (downgraded from P0)

**Downgraded per owner ruling.** Current persisted misattribution is **not
demonstrated**, because the reply ledger's writes are dormant.

## The conditional defect, documented

The inference response now preserves **server-reported** identity through its
exact pass record (`llm_client.py:984`) — taken from the immutable
inference-pass record the call just created, never from config, the unit file,
or an alias. That repair is real and is the reason dream #148's
`model_served=(unknown)` beside `brain_identity=qwen36-27b` cannot recur there.

The separate **reply-ledger writer** (`maez_daemon.py:10734`) still receives the
**configured** `MODEL` name and caller-built prompt material.

**Why it matters when writes resume:** requested and served identity are
observably capable of diverging on this system — one recorded planner pass
requested `qwen36-35b-sft` and recorded `qwen38-27b` as served. A ledger row
labelled with the configured name would attribute a reply to a model that did
not produce it.

## Why it is not P0 now

The ledger's durable writes are inactive (ledger activation is birth-gated).
No incorrect persisted row is established — the databases were not inspected,
and absence of inspection is not evidence of correctness either. The defect is
**conditional on writes resuming**.

## Precondition before ledger writes resume

Each persisted reply must join to its **actual inference pass**, and the row must
distinguish three things that are currently conflated:

1. the **configured** model name,
2. the **server-reported** served identity,
3. the **verified model artifact** (checksum/provenance) — currently UNKNOWN for
   the resident weights; a server-reported name and a process filename do not
   establish it.

Blocks: durable ledger activation. Does not block: anything currently live.
