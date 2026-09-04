# Can idle/proactive cognition reach the web? READ-ONLY AUDIT.

Nothing changed. No capability added, removed, or gated.

> **Answer: web capability on the autonomous path is PRESENT — but Maez is not the one
> choosing to use it, and every use it has ever made was degenerate.**

## 1. Autonomous producers while the owner is absent

From `logs/inference_passes.jsonl` (768 passes):

```
daemon.cycle_reasoning          200
daemon.proactive_opinion         67
dream_state.dream_cycle          28
daemon.journal_entry              2
daemon.developmental_heartbeat    2
```

## 2. Which tool manifests each receives — **none**

`core/routing/llm_client.chat()` accepts `model, messages, stream, think, options,
purpose`. **There is no `tools` parameter.** Every autonomous producer calls it directly.

The manifest (`_TOOL_MANIFEST`, which *does* declare `web_search` and `fetch_url`) lives
in `core/brain/brain_loop.py` and is reachable only through `run_brain_loop`. Its callers
are `daemon/inbound_core.py` (owner turns), `skills/surface/maez_adapter.py`,
`skills/telegram_voice.py`, and `_run_health_server()`. **No autonomous producer is among
them.**

> Maez cannot *invoke* a web tool while the owner is away. It is never handed one.

## 3. But web access exists anyway — as a substrate reflex

`daemon/maez_daemon.py:13022`, cycle stage `proactive_search`:

```python
sq = self._should_search(result)          # result = the cycle's own reasoning output
if sq:
    from skills.web_search import search as _ws
    sr = _ws(sq, max_results=2)
    self._proactive_search_context = f"[PROACTIVE SEARCH: '{sq}']\n  {snippet[:200]}"
```

The snippet is injected into the next cycle prompt (`:7198`) and passed to
`_extend_cycle_candidates("web_context", …, durable_prefix="cycle_proactive_search",
salience=70)`.

## 4. Authority — a keyword reflex, not a decision

`_should_search` (`:5484`) scans the cycle's own output for **six literal phrases** —
`i'm not sure`, `i don't know`, `unclear to me`, `i can't confirm`, `i wonder`,
`i should check` — then slices the **next ≤100 characters** as the "topic".

No model decides. No owner gate. No S7. No flag.

> **The substrate decides to search on Maez's behalf and hands it the result.** This is
> not Maez exercising a capability; it is a reflex firing on Maez's own words.

## 5. Provenance of the results — source type only

```python
@dataclass(frozen=True)
class CycleEvidenceCandidate:
    source_type: str          # "web_context", priority 8 (lowest)
    text: str
    durable_id: str
    temporal_provenance: dict | None
    salience: int
```

**No `trust_tier`. No `provenance_source`.** External web material enters the cycle
candidate set marked only by its source type and lowest priority. Whether it later
acquires an untrusted tier through another path was **not** established by this audit and
is not asserted here.

## 6. Could it become durable? — **yes**

It carries `durable_prefix="cycle_proactive_search"` and `salience=70`, and since
`1bc0338` the cycle's model call is also preserved as an occurrence. So an autonomous
search result can enter durable cycle candidates.

## 7. What actually happened — 30 firings, every one degenerate

Across all log rotations, 2026-07-08 → 2026-09-04:

```
"Proactive search queued"   30
"Proactive search failed"    0
most recent                  2026-08-21 15:00:53
```

**Every single query was the same string:**

```
Proactive search queued: about that right now
```

That is the grammatical tail of *"I'm not sure **about that right now**"*. The extractor
takes the text *after* the uncertainty phrase, which is continuation, not a topic. In
thirty firings across two months it never once produced a meaningful query.

> The path is live, has genuinely reached the internet, and has never asked it anything.

## Reported, not repaired

**Nothing was added and nothing was removed.** No `browse_when_idle`, no periodic
exploration, no curiosity objective, no autonomous web loop. The extractor was **not**
fixed: the owner's standing instruction is that if web capability is present, the choice
belongs to Maez — and repairing the reflex would make the substrate a *better* decider on
Maez's behalf, which is the opposite of that.

Two findings are left on the record for a future ruling, unacted:

1. **Maez is not the chooser.** The only autonomous web access runs through a substrate
   keyword reflex, not through a capability Maez holds.
2. **External material enters cycle candidates without a trust tier** at that structure.
