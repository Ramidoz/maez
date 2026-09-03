# C1-b natural witness + Support-gate Attempt 2 — INSPECTION. Nothing changed.

Read-only inspection of the ordinary owner↔Maez exchange of 2026-09-03 23:13–23:22Z
(18:13–18:22 CDT), which occurred after C1-b was armed at 17:42:30 CDT. **The cue was not
manufactured** — the conversation happened for its own reasons.

## C1-b — five receipts, five conditions clean, one defect

```
receipts                        5
enumerated_at_stage             pre_planner_percept   5/5
coverage                        complete              5/5   (0 refusals)
recognizer / candidates         R-lex / 1
nominations                     ic-6f026a7b8581, rank 1, score 0.0, has_revision_ancestry false
```

| # | condition | result |
|---|---|---|
| 1 | stage is `pre_planner_percept`, honest cutoff | **PASS** 5/5 |
| 2 | percept identity joins the real inbound turn | **PARTIAL — see defect** |
| 3 | nominations only from before the cutoff, no leakage | **PASS** — candidate `nominated_at` 2026-08-31 predates all five cutoffs; 0 refusals |
| 4 | identities/scores/`has_revision_ancestry`, no candidate text | **PASS** — receipt keys are exactly the nine declared; no percept text, no candidate text |
| 5 | no nominated content entered cognition because of C1-b | **PASS** — **0 of 15** inference passes in the window (8 `brain_loop.tool_planner`, 5 `focused_cognition.synthesis`, 2 `daemon.cycle_reasoning`) reference the nominated id |
| 6 | ordering is mechanical, not timestamp-reconstructed | **PASS** — AST-proven that the nomination call precedes `run_brain_loop` in the same function; timestamps concur (each receipt lands 1.2–1.5 s before the next inference pass) |

### The defect — `percept_trace_id` is empty on all five

I wired `getattr(turn, "trace_id", "")`. **`turn` has no such attribute**; the inbound
identity at that seam is `event_identity` (`run_inbound_turn`). The field therefore
recorded `""`.

**The failure mode was correct** — an honest empty field, never a fabricated id — and the
join is recoverable another way:

```
sha256(owner utterance) joins 5 of 5 receipts to real inbound turns
083a9da0  "How's it going bud?"
a5be8370  "Great. I was hyped for the OpenAI's Astra release…"
8ac791a0  "I was just hyped because they mentioned of AGI lol"
359bfe8e  "You can check on it. I'm not really sure. Anyways…"
44e9726e  "I mean it's good and all but just because it's insanely…"
```

So the percept **hash** satisfies condition 2; the **trace id** does not. Closure is the
owner's call, not mine.

Nomination quality is deliberately not assessed: `score 0.0` because the candidate store
carries no `detail` text. **C1-b tests where recognition runs, not whether it recalls
well.**

## Support-gate Attempt 2 — it fired, and I nearly filed it absent

At **23:14:57**, on the Astra turn:

```json
"substrate_spans": [{"span_start": 380, "span_end": 428,
  "inserted_text": "I couldn't confirm this from the source I cited.",
  "reason": "cited_support", "verdict": "UNSUPPORTED", "cited_evidence_ids": ["E1"]}],
"changed_output": true,  "intervention_count": 1,
"gate_frame": "support_gate_marked",
"delivered_text_origin": "model_output_with_substrate_support_intervention",
"history_stored_raw_utterance": true
```

| check | result |
|---|---|
| pre-gate → intervention → delivered composite | **PASS** — `raw 59371c91 → final/gate/renderer_input 8d949a12 → delivered 4856f445` |
| authorship typing | **PASS** — `model_output_with_substrate_support_intervention`, not "Maez said" |
| frame-addressed spans | **PASS** — gate frame 380–428, delivered frame 370–418, **both 48 wide**, separately addressed per frame with `projectable: true` |
| history stores the pre-gate utterance | **ASSERTED AND CONSISTENT, NOT HASH-PROVEN — see below** |

### My search said the phrase never occurred. My search was wrong.

I first searched the **raw memory store** for `confirm|cited|source` across every turn
since 22:00Z and found **zero**. I was about to report the phrase absent.

It was absent from history **because that is the design**: history stores Maez's own
pre-gate words, and the substrate's insertion is not attributed to Maez in memory. The
gate lives in the turn trace. I searched the wrong layer and nearly turned a correctly
functioning rail into a null result — the *correlated instruments / wrong layer* lesson
recurring within minutes of my recording it.

### The honest gap

The stored Maez utterance is **644 chars, contains no hedge** — consistent with a
pre-gate utterance. But it hashes to `b5bccf54`, **not** the trace's
`raw_sha256 = 59371c91`.

> `history_stored_raw_utterance: true` is a **producer assertion**. Content inspection is
> consistent with it. **There is no hash linking the stored row to the trace's raw
> frame**, so "history stored the pre-gate utterance" is *asserted and consistent*, not
> *mechanically proven* — the distinction this whole arc exists to keep.

Whether that satisfies Attempt 2 is the owner's ruling.

## Not analysed, by instruction

Maez's Astra claims and the quality of the C1 nominations. Both are separate questions
from what this exchange structurally witnessed.

---

## C1-b witness-sink contamination — REMEDIATED / LIVE VERIFIED

`e9c5295` + arming visibility. **42 fixture receipts had entered the live sink beside 5
natural ones**, because the organ resolved an omitted `sink_path` to the live evidence
file and ordinary test runs exercise the real inbound path.

**The first fix was convincing and wrong.** Requiring `sink_path` and having
`inbound_core` name the file still let the selection add 10 rows: importing
`daemon.maez_daemon` runs `load_ordinary_config_for_process()` at import, arming the flag
inside the test process, and the composition root itself runs during integration tests.
The row count settled what the architecture argument could not.

```
module import   →  no witness authority
daemon main()   →  _arm_live_witness_sinks()  →  explicit live sink  →  runtime may write
```

> **Importing production code grants no authority to write evidence. Starting the actual
> Maez runtime explicitly grants that authority.**

Verified by measurement, not design review: the exact contaminating selection now leaves
the sink at **47 → 47**, its 23 failures identical and pre-existing. Arming is observable
(`live witness sink armed: c1b_pre_planner → …`), confirmed on a real restart — because a
witness that silently fails to arm produces **missing evidence while appearing healthy**.

`logs/witness_quarantine.jsonl` classifies all 47 receipts by the sha256 of their exact
JSONL line, plus an appended amendment recording that hash-only classification misreads
**in both directions** and must never become a general proof of runtime origin. Nothing
deleted, nothing rewritten, no field retrofitted.

## Standing

| | |
|---|---|
| **C1-a** | explicit recognition floor demonstrated |
| **C1-b** | anatomy repaired, armed, sink integrity restored — **live closure awaits one natural post-repair owner turn** |
| **Support-gate Attempt 2** | instrumentation repaired — **awaits one natural post-repair intervention** |
| the five natural receipts | historical evidence; **cannot be upgraded retroactively** |

No cue will be manufactured for either.
