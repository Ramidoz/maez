# Donor Atlas — Graphiti audit, OpenHands partial, MicroDuck principles

**Status:** RESEARCH ONLY. No integration, no dependency, no migration proposed.
Action-lane shadow untouched; D1 paused; ledger dormant.

---

## Part 1 · Graphiti — mechanism audit

Evaluated as a set of mechanisms, not as a memory product.

### A. Temporal model — CODE-CONFIRMED (`graphiti_core/edges.py`)

`EntityEdge` carries **four** temporal fields plus an ancestry list:

| field | verbatim meaning |
|---|---|
| `created_at` | record inserted (transaction time) |
| `expired_at` | "datetime of when the node was invalidated" (transaction time) |
| `valid_at` | "datetime of when the fact became true" (valid time) |
| `invalid_at` | "datetime of when the fact stopped being true" (valid time) |
| `reference_time` | "reference timestamp from the episode that produced this edge" |
| `episodes: list[str]` | "list of episode ids that reference these entity edges" |

This is genuine bi-temporality: valid time (`valid_at`/`invalid_at`) is kept
separate from transaction time (`created_at`/`expired_at`).

**Mapped against Maez's axes — they do NOT match one-to-one:**

| Maez | Graphiti | verdict |
|---|---|---|
| held at T | `valid_at` | close match |
| known ended at T | `invalid_at` | close match |
| **last supported at T** | *(nothing)* | **no equivalent** |

The missing one is the interesting one. Graphiti models when a fact *stopped
being true*; Maez additionally needs when a fact was *last evidenced* — a
statement about the strength and recency of support, not about the world. A fact
can remain true and become unsupported. Graphiti has no field for that, and it
is precisely what an honest recall organ needs to avoid asserting stale beliefs
with undiminished confidence.

Only `EntityEdge` is temporal. `EpisodicEdge`, `CommunityEdge`, `HasEpisodeEdge`
and `NextEpisodeEdge` carry `created_at` only.

### B. Contradiction — CODE-CONFIRMED, and it matches our doctrine

`resolve_edge_contradictions` **closes, it does not delete**: it sets
`edge.invalid_at = resolved_edge.valid_at` and stamps `edge.expired_at` with the
current time if unset. The old edge is *stamped invalid rather than removed*.

So "I once believed A" survives separately from "A is currently supported" — the
exact property Maez requires, implemented as a supersession rather than an
overwrite.

**But detection is LLM-adjudicated:** the system "employs an LLM to compare new
edges against semantically related existing edges to identify potential
contradictions." The *bookkeeping* is sound; the *judgement* is a model call.

### C. Ancestry — THE DIVERGENCE POINT

The substrate exists: every `EntityEdge` carries `episodes: list[str]`, so an
edge can be traced to the episodes that produced it.

The discipline does not. Retrieval is vector + BM25 + graph-distance reranking
(RRF recipes), with MinHash/LSH and entropy filtering for dedup — and **nothing
accounts for shared source episodes when ranking or presenting results.** Three
facts derived from one lived root can surface as three independent
corroborations.

That is exactly the failure our own doctrine names (`labels prove shape, not
support`; co-citation is not grounding). Graphiti gives us the ancestry *field*
and leaves the ancestry *discipline* to us.

### D. LLM extraction — where the seam is

LLMs are used for entity extraction, edge extraction and contradiction
resolution. Deduplication is notably *algorithmic* — MinHash/LSH plus entropy
filtering — not model-driven.

**What survives if we remove Graphiti's interpretation and supply
already-adjudicated experiential events ourselves:** the bi-temporal edge schema,
the close-don't-delete supersession mechanics, the episode-ancestry field, the
MinHash/LSH dedup, and the hybrid retrieval/reranking recipes. That surviving
subset *is* the donor candidate. The extraction layer is not.

### E. Retrieval — separable

Vector similarity · BM25 on names and summaries · graph-distance reranking from
the top result's source node · RRF recipes (`NODE_HYBRID_SEARCH_RRF`). These are
borrowable as multi-path recall algorithms without adopting the store.

### F. State ownership — passes, conditionally

If Graphiti vanished, everything it holds is *derived*: edges, embeddings,
communities. All of it is rebuildable from Maez's authoritative roots (episodes /
lived record) **provided we never let extraction output become a root**. It can
therefore hold derived state, and must never hold authoritative state.

### Verdict buckets

**TRANSPLANTABLE**
- Four-axis temporal schema (valid vs transaction time as separate pairs)
- Close-don't-delete supersession: `invalid_at = new.valid_at`, `expired_at = now`
- `episodes: list[str]` ancestry field on every derived edge
- MinHash/LSH + entropy dedup
- Hybrid retrieval + RRF reranking recipes

**INCOMPATIBLE**
- LLM-as-adjudicator of contradiction (judgement, not bookkeeping)
- LLM-extracted entities/relations treated as facts
- Its entity ontology
- Agent/session identity as an organizing principle
- Retrieval that ignores shared ancestry — would let derivatives masquerade as
  independent evidence

**ALREADY HAVE**
- Episode/lived-record roots; corrections and supersession intent; provenance
  discipline in the recorder seam

**BETTER THAN OURS**
- The *explicit four-field* temporal schema. Ours reasons about validity and
  supersession, but does not carry both time axes as first-class paired columns.
  Theirs is more mature as a data structure.

**EXPERIMENT** (shadow, isolated copy of history, never live)
- Replay a slice of Maez history into the four-axis schema and ask: how many
  supersessions would we detect *without* an LLM, using only our adjudicated
  events? That measures whether the schema earns its keep independent of their
  extraction layer.
- Measure the ancestry-collapse rate: how often would naive hybrid retrieval
  return N descendants of one root? That quantifies the discipline we must add.

**No migration proposed.**

---

## Part 2 · OpenHands — NO RULING ISSUED

The brief requires ending with exactly one of four rulings. **I am not issuing
one, because the evidence does not support it.**

### What was established

Package boundaries are cleanly separated, which is the encouraging structural
finding:

```
openhands-sdk/            core
openhands-tools/          TerminalTool, FileEditorTool, TaskTrackerTool
openhands-workspace/      workspace/sandbox  <-- a SEPARATE package
openhands-agent-server/   the server
```

`openhands-workspace` being its own distributable package is exactly where an
amputation would cut — it suggests the runtime may be usable without the
resident agent loop. License **MIT**.

### What remains unproven

| Brief question | Status |
|---|---|
| A. narrowest importable boundary | **partial** — package split found; standalone use unproven |
| B. every persistent state path | **NOT ANSWERED** |
| C. Docker isolation internals (mounts, socket, user, network, limits, destruction) | **NOT ANSWERED** |
| D. candidate-only mode (diff without host mutation) | **NOT ANSWERED** |
| E. authority escape paths (git push, credentials, host services) | **NOT ANSWERED** |
| F. LLM independence | partial — model-agnostic per P0 |
| G. dependency/runtime burden | **NOT ANSWERED** |

Five of seven unanswered, including every question that decides whether this is a
disposable limb or a second agent living inside Maez. GitHub tree views do not
render source, and I did not have the module filenames to fetch raw files
directly.

**The P0 recommendation therefore remains provisional and must not be acted on.**
What would settle it: reading `openhands-workspace`'s actual `.py` modules and
`pyproject.toml` — best done by cloning into a scratch directory and reading
locally, which is a decision for the owner since it means fetching a large
dependency tree onto this host.

---

## Part 3 · MicroDuck donor principles — enshrined, not authorized

Design lessons from the P1 source read, recorded so they are not lost. **These
are lessons, not implementation authorization.**

1. **Verify before touching live paths.**
   `manifest signature → artifact hash → artifact signature → only then
   extraction/activation`. Nothing reaches a live path until all three pass.

2. **Arm rollback before activation.**
   The boot counter is armed *before* the swap, so a crash immediately after the
   body switch is still recoverable. Arming it after loses exactly the crash it
   exists to survive.

3. **Health must distinguish release failure from unrelated body degradation.**
   `UNHEALTHY ≠ DEGRADED`. Degraded means a fault unrelated to this release —
   commit anyway. Without the split, a bad sensor makes Maez reject a perfectly
   healthy software generation, repeatedly.

4. **MicroDuck provides activation integrity, not chronology integrity.**
   Code-confirmed: no anti-rollback, no freeze protection. TUF remains
   complementary, not redundant.
