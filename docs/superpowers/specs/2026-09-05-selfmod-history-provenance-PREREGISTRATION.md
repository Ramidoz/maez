# Self-mod dialogue history provenance — PRE-REGISTRATION. NOT IMPLEMENTED.

Continuation is **fail-closed** (`MAEZ_SELF_MOD_DIALOG_CONTINUE_ENABLED`, absent
means off). Model calls remain parked. **No history row is rewritten.**

## Reproduced

| | |
|---|---|
| fallback text | `"I hear what you're saying. I want to check — does this feel resolved to you…"` — substrate-authored wanting in Maez's mouth |
| provenance type | `DialogTurnProvenance(model_id, prompt_material)` with `is_model_generated` — **exists** |
| durable write | `history.append({"role": role, "content": content, "ts": time.time()})` — provenance **discarded** |
| `DialogExchange` fields | `role`, `content`, `ts` |
| durable rows | **28 dialogs · 109 turns · 70 `role="maez"`** |
| keys present across all 109 | `content`, `role`, `ts` — nothing else |
| exact fallback sentence in history | **0** |

So a canned turn would land as an unqualified `role="maez"` utterance. No
historical instance of *this* sentence exists, but because provenance was never
persisted, **the authorship of all 70 maez turns is UNKNOWN** — not
model-attributed.

Terminal acknowledgments are the same class and are recorded, not changed:
`"Ratified. I have your go-ahead and I'll proceed with the change."`,
`"Understood. I won't make the change."`, `"Cancelled. I won't make the change."`

## Condition 1 — neutral fallback (smallest replacement)

> `The advisory classifier suggests this dialog may have reached a resting point. Does this feel resolved to you?`

No *I want*, no bonded-being, no affect, no personality. Retains the operational
purpose: putting the resolution question to the owner, who is the authority.

## Condition 2 — provenance in durable history

The canonical field **does not exist** in the persisted record, so this needs a
schema change and is returned for ruling.

| # | requirement | falsified by |
|---|---|---|
| **H1** | `DialogExchange` gains `origin`, written on every new turn | a new turn persisted without it |
| **H2** | values come from the existing vocabulary — `model_output` for a generated turn, `substrate_canned_reply` for a fallback or terminal ack. **No new vocabulary is invented** | any value outside `core.cognition.delivered_origin` |
| **H3** | `origin` is derived from `DialogTurnProvenance.is_model_generated` at the generation boundary, never inferred later from text | any post-hoc classification of an existing string |
| **H4** | the 28 rows and 109 turns are **not migrated, backfilled or rewritten**. A turn with no `origin` key reads as **UNKNOWN**, never as model-authored | any historical row gaining a field |
| **H5** | the classifier's dialog context distinguishes canned from generated turns | a canned turn presented to the classifier as Maez speech |
| **H6** | reading a legacy row does not crash and does not default to a value | a default of `model_output` on absence |

**Controls:** a generated turn persists `model_output`; a fallback persists
`substrate_canned_reply`; a terminal ack persists `substrate_canned_reply`; a
legacy row loads with origin UNKNOWN; the 28-row/109-turn census is unchanged
after the migration-free change.

---

# Clinical/crisis canned language — AUDIT ONLY. Safety boundary untouched.

**Provenance is not lost. It is unexercised.**

The chain is wired: `clinical_boundary.py` holds the phrases,
`delivered_origin.py:184` maps the crisis phrase to
`ORIGIN_SUBSTRATE_CANNED_REPLY`, `inbound_core.py:332` passes
`delivered_text_origin=ORIGIN_SUBSTRATE_CANNED_REPLY` into `store_telegram`, and
`memory_manager.py:1825` folds it into the persisted metadata.

Census of every chroma store (`memory/db/raw` is the live one at **985,505**
metadata rows, 1,642 `telegram_exchange`):

```
delivered_text_origin present : 245 rows
  model_output                : 242
  model_rewritten             :   2
  substrate_guard_replacement :   1
  substrate_canned_reply      :   0

rows containing either crisis phrase : 0
```

**The mechanism demonstrably persists a non-model origin** — the single
`substrate_guard_replacement` row proves the field survives storage for a
substrate-authored delivery. But **no crisis reply exists in retained history**,
so the crisis-specific chain through storage *and later retrieval* is
**UNVERIFIED for want of an instance**, not broken.

Separate finding, recorded: `store_telegram`'s own comment says rows without the
field "are legacy and read as Maez's own words, which is the safe default." For
attribution that default is **not** safe — absence should read UNKNOWN, not
Maez. It is out of scope here and not changed.

**No crisis wording altered. No intervention removed or delayed.**
