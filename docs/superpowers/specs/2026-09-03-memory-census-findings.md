# Memory census — findings

Four read-only censuses authorized by `ac8263a`. **Nothing was altered.** Stops at
findings and design implications; no mechanism is proposed for build.

Archive at time of census: **44,356 raw rows.**

## 1. Root multiplicity / derivative inflation

**Archive-wide composition by author:**

| rows | type | who authored the content |
|---|---|---|
| 39,897 (90.0%) | `reasoning` | **Maez's own inference** |
| 2,830 (6.4%) | `reddit_post` | external |
| 1,562 (3.5%) | `telegram_exchange` | owner + Maez pair |
| 39 (0.1%) | `proactive_opinion` | **Maez's own inference** |

**90% of the archive is Maez reasoning about itself and the world. 3.5% contains
anything the owner said**, and even those rows are half Maez's reply.

**The frozen overnight case.** Across 12h44m of owner silence, 12 rows were created —
10 `proactive_opinion`, 1 `reasoning`, 1 `telegram_exchange`. Nine of them carry the
sleep/boba theme.

```
owner roots inside the interval          0
lived root the theme descends from       1   ("Had some boba tea. Thinking I will head to gym")
apparent supports produced               9
Effective Independent Evidence           1
derivative inflation                     9 : 1
```

Nine rows that read as nine observations are one thing the owner said, plus Maez.

## 2. Epistemic-type propagation and loss

**Where the type exists at all.** 32,618 rows (**73.5%**) carry neither
`provenance_source` nor `trust_tier`. The epistemic type is simply absent for three
quarters of the archive.

Where it does exist, it does not separate the two things that matter:

```
 8,199  provenance=introspection    trust=lived        <- Maez's own inference
   831  provenance=user_utterance   trust=lived        <- the owner
```

**`lived` covers both.** Only `provenance_source` distinguishes them.

**Where it dies before cognition.** Every memory-content render seam was swept, not
only dreams. Two render content with no epistemic type at all:

| seam | carries type? |
|---|---|
| `dream_state.py:475` — `"\n".join(f"- {d[:300]}" for d in docs)` | **NO** |
| `telegram_public.py:300` — `"\n".join(f"- {m}" for m in ...)` | **NO** |
| `focused_cognition` evidence v2 (live) | yes — source, authority, origin trust |
| `memory_manager` `<RECALLED>` envelope | yes — but on the legacy path, 0 of 24 owner turns |
| `conversation_history` | yes — substrate origins render as delivery events |

The second content-only seam is **new**: the public third-party surface renders
`[WHAT YOU REMEMBER ABOUT THIS PERSON]` as a bare bullet list. So the generality the
finding lacked has one more confirmed instance outside dreams — though this is a
different audience and a different risk, and is recorded, not diagnosed.

## 3. Embedder truncation (~256 tokens ≈ 1024 chars)

Globally mild, **concentrated exactly where it hurts**:

| type | over window | share |
|---|---|---|
| `telegram_exchange` | 233 / 1,562 | **14.9%** |
| `reasoning` | 301 / 39,897 | 0.8% |
| `reddit_post`, `proactive_opinion`, others | 0 | 0% |

Only 1.2% of the archive exceeds the window — but **one in seven owner-bearing rows
does**, and those are the scarcest and most authoritative material in the store. Median
overflow 346 chars, max 9,183; ~490,000 characters effectively unretrievable in total.

The truncation is not uniform noise. It preferentially degrades lived roots.

## 4. Causal-replay feasibility

**Dreams: byte-exact replay is possible today.** For dream #141, all 40 members were
recovered from the store, all 40 content hashes still match, and the reconstructed
rendered input reproduced `rendered_input_sha256` **exactly** (8,768 chars). Controlled
ablation of a frozen dream is runnable now.

**Owner turns: verification yes, reconstruction no.** The pass records
`wire_input_sha256` and per-component hashes but no text. Evidence *content* is
recoverable by id; the *scaffold* is not recorded — voice card as rendered that turn,
citation instruction, body-evidence block, question framing, assembly order and
separators. So a synthesis prompt can be *checked* against its hash but not rebuilt.

## Design implications — stated, not authorized

1. The two axes that need separating already exist (`provenance_source`) and the one
   that is rendered (`trust_tier`) is the one that does not separate them. The cheapest
   true fix is not a new field.
2. Two render seams drop epistemic type entirely. Any general repair has to be a
   property of rendering memory, not a patch per consumer.
3. 73.5% of rows have no type at all — a rendering fix reaches only the 26.5% that do.
   Backfill is not proposed; absence would need to render *as* absence.
4. Derivative inflation is measurable per interval, so "Effective Independent Evidence"
   could be computed rather than estimated.
5. Owner-turn replay would need the prompt scaffold recorded, not just its hash.

**No mechanism follows from this document.** C1, graph recall, learned ranking,
consequence credit and dream filtering all remain unauthorized.
