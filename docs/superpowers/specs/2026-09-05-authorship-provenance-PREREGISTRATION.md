# Authorship provenance — census, reader propagation, web/CLI chains

**Standing doctrine:** `delivered_text_origin` absence may never mean
`model_output`. **Missing origin = UNKNOWN.** UNKNOWN authorship does not delete
the event.

---

## 1. Legacy-origin census — read-only, nothing backfilled

| store | artifacts | origin present | missing | values | era |
|---|---:|---:|---:|---|---|
| `db/raw` | 44,452 | **245** | 44,207 | `model_output` 242 · `model_rewritten` 2 · `substrate_guard_replacement` 1 | 2026-04-06 → 09-05 |
| `db/core` | 241 | 0 | 241 | — | 2026-04-07 → 09-05 |
| `db/daily` | 107 | 0 | 107 | — | 2026-04-07 → 09-05 |
| `db/public_users` | 1,075 | 0 | 1,075 | — | 2026-04-07 → 04-14 |
| `db/` (legacy) | 120 | 0 | 120 | — | 2026-04-06 |
| **total** | **46,000** | **245** | **45,755** | | |

`db/raw` types: `reasoning` 39,901 · `reddit_post` 2,830 · `telegram_exchange`
1,642 · `proactive_opinion` 51.

The field landed 2026-08-30, so everything earlier is **structurally** missing —
not lost. **99.5% of retained history has UNKNOWN authorship.**

### Proposal — UNKNOWN as usable history

1. **Render, never suppress.** An UNKNOWN turn stays in history and stays
   retrievable. It is labelled at the point of rendering, not filtered out.
2. **Label at the boundary, not in the row.** No backfill. The reader marks
   absence — e.g. `maez, authorship unknown` — exactly as the self-mod renderer
   now does.
3. **Never promote on use.** Retrieval, citation, dream and reflection consumers
   must not convert UNKNOWN into Maez-authored by quoting it.
4. **Era is recoverable and should be stated**, not inferred per row: artifacts
   before 2026-08-30 predate the field.
5. **Eligibility fails closed.** Any path deciding "did Maez say this" treats
   UNKNOWN as not-established. Formation already does this — `unknown` is in
   `NON_MAEZ_ORIGINS`.

---

## 2. Reader propagation — the invariant currently FAILS

**Canonical witness reproduced:** `aa263cb7-fa15-4bd4-8c92-d37de33454e8` in
`db/raw`, `2026-08-31T01:33:25Z`, `telegram_surface`, carrying
`delivered_text_origin: substrate_guard_replacement`. It is the single
substrate-origin row in retained history and it is **stored correctly**.

Structural trace of which modules reference the canonical field at all:

| reader | references origin | status |
|---|---|---|
| `core/brain/conversation_history.py` | yes | **preserved** |
| `core/cockpit/turn.py` | yes | preserved |
| `core/memory/speaker_atomic_turn.py` | yes | preserved |
| `core/turn_traces/trace_schema.py` | yes | preserved |
| `memory/memory_manager.py` | yes (3) | preserved at write |
| **`skills/web_interface.py`** | **none** | **LOST AT READ** — private web history, owner-web, guest/public |
| **`core/evolution/dream_state.py`** | **none** | **LOST AT READ** — dream/history consumer |
| **`core/routing/attribution_render.py`** | **none** | **LOST AT READ** — shared-memory renderer |

> A correctly stored substrate origin disappears when the artifact crosses the
> web reader, the dream consumer, or the attribution renderer.

### Smallest shared contract — pre-registered, NOT implemented

| # | requirement | falsified by |
|---|---|---|
| **P1** | one shared accessor resolves origin from canonical metadata; no reader parses text | any origin decided by matching content |
| **P2** | absence returns `ORIGIN_UNKNOWN`, never a model value | any default of `model_output` |
| **P3** | every model-visible rendering distinguishes substrate-authored from Maez/model-authored | a substrate turn rendered as unqualified Maez speech |
| **P4** | the three lossy readers adopt the accessor; no reader keeps a private notion of authorship | a second definition anywhere |
| **P5** | no historical row is modified | any write to an existing artifact |
| **P6** | the witness `aa263cb7…` renders as substrate across **every** reader | it rendering as Maez in any of them |

---

## 3. Web/CLI deterministic fallbacks — status only, no repair

| chain | producer → write | read | status |
|---|---|---|---|
| owner-web fallback | `web_interface` has **no** origin reference | no | **lost at write** (never stamped) and lost at read |
| guest/public fallback | `db/public_users`: 1,075 artifacts, **0** with origin | no | **lost at write** |
| fast-reply lane | `core/routing/fast_backend_local.py` — no origin reference | no | **lost at write** |
| CLI error prose | no origin reference | n/a | **lost at write** |

None of these stamp origin at all, so nothing is lost *in transit* — it is never
created. Distinguishing that from read-loss matters: the web/dream/attribution
readers drop an origin that **does** exist; these four never produce one.

---

## 4. Clinical boundary — frozen positive control

Untouched. `clinical_boundary` phrases → `delivered_origin:184` maps the crisis
phrase → `inbound_core:332` passes `ORIGIN_SUBSTRATE_CANNED_REPLY` →
`memory_manager:1825` persists it. This is the shape every other path should
match. **No intervention wording or timing altered.**
