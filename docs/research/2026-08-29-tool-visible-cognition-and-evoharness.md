# Tool-visible cognition beats the pre-gate — and EvoHarness-RL as design donor

**Status:** RESEARCH. No implementation, no training, no new organ, no
production change. `maez.service` untouched throughout.

---

## Part 1 · The experiment that falsified the gate's necessity

528 unique historical owner utterances replayed through the **real** production
planner prompt shape and the **real** tool manifest, with a hard no-side-effect
sink — the replay script contains zero references to `action_engine`,
`get_pipeline`, `subprocess` or `_execute_action`. It calls `llm_client.chat`
and `_parse_tool_call`, records the parsed action as text, and discards it.

120 utterances labelled by intended meaning, independent of historical router
behaviour. The owner's real distribution:

| label | n | share |
|---|---|---|
| CONVERSATION_NO_ACTION | 81 | 68% |
| CAPABILITY_REQUIRED | 20 | 17% |
| AMBIGUOUS | 19 | 16% |

### Result

| metric | value |
|---|---|
| action-request recall | **15/20 = 75.0%** |
| conversational unnecessary-tool rate | **1/81 = 1.2%** |
| ambiguous band tool use | 2/19 = 10.5% |
| malformed / prose-instead-of-DONE | 2/528 = 0.4% |
| errors | 0 |
| whole-population tool-choice rate | 89/528 = 16.9% |

Tools chosen across all 528: `web_search` 52, `run_shell` 26, `quote_stock` 3,
`self_dev.propose_tests` 2, `fetch_url` 2, `convert_currency` 2,
`lookup_proposal` 1, `write_any_file` 1.

### Against the pre-gate we spent the arc building

| | semantic gate (Route 1) | Qwen shown its own hands |
|---|---|---|
| fires on conversational language | 22–25% | **1.2%** |
| whole-population rate vs 17% true need | 22–25% | **16.9%** |

The classifier built to protect cognition from over-reaching fires on ordinary
talk roughly **20x more often** than the model does when simply shown its
capabilities. Its whole-population rate (16.9%) lands almost exactly on the
labelled true rate (17%).

**The single false positive is instructive:** *"I just got the openrouter api
key. What can I use it with on my iPhone? Are there any apps?"* — a defensible
call, arguably ambiguous rather than wrong.

**The five misses share one family:** all are fresh-external-state asks phrased
conversationally — *"What's going on in the world?"*, *"How's the Reddit
community doing?"*, *"Have you seen the news about anthropic?"* Recall failure
is concentrated in **indirect world-state questions**, not spread evenly. That
is a promptable gap, not an architectural one.

### Reading

This supports **Branch A**: retire the semantic action-opportunity pre-gate
rather than replace it with another handcrafted classifier. Architecture becomes

```
owner turn -> cognition always knows available capabilities
           -> cognition chooses tool or no tool
           -> existing ActionEngine / cards / S7 decide authority
```

Not yet run, and required before any proposal: the **ordinary-conversation
control** — same turns through the dispatcher path vs tool-capable cognition,
comparing response quality, latency, fake narration of actions, and
coding-agent personality leakage. Showing Qwen its hands may cost something in
ordinary conversation that a tool-choice metric cannot see.

---

## Part 2 · EvoHarness-RL — RESEARCH / DESIGN DONOR

`arXiv:2608.05446`, **VERIFIED** against the arXiv record (title, authors,
abstract) rather than taken on description — an August 2026 identifier is past
this assistant's training cutoff, and a standing note warns that 26xx citations
must be checked, not assumed.

Ning, Fu, Wei, Zeng, Bei, Li, Li, Wang, Shen, Wu, Liu, Li, Xia, Fan, Tong, He.

### The relevant mechanism

Their move is the **opposite** of a pre-gate. Instead of a small classifier
deciding whether cognition may see capabilities, the model is exposed to an
external harness and *learns when to use it*. Harness state is organised as
**Belief** (world/state), **Progress** (done / outstanding), **Experience**
(reusable lessons), and the model jointly chooses to inspect state, recall
experience, update progress, act, or simply keep reasoning.

Reported on ALFWorld with Qwen3-8B: ReAct ~47.9% -> harness at inference ~56.4%
-> supervised ~68.6% -> RL-coordinated **96.9%**. **One task environment; this is
not evidence that 8B equals a frontier model generally.** What transfers is the
mechanism: a relatively small model becomes dramatically more capable when it
learns to coordinate with external state.

**Harness annealing** — early frequent harness calls become selective as
recurring patterns internalise — suggests a developmental shape for Maez:
consult explicit memory/tools constantly at first, accumulate successful
trajectories, form reusable coordination, become fluent. **The developmental
mechanism is the donor; "minimize harness calls" is not adopted as a goal.**

### Loose correspondence — where it holds and breaks

| theirs | Maez | holds? |
|---|---|---|
| Belief | current evidence / proprioception / sensory state | reasonably |
| Progress | open loops / action state / consequences / pending work | reasonably |
| Experience | lived episodes / corrections / consequence memory | **breaks** |

Experience breaks hardest, and the break is the important part. Their experience
set is optimised for task success and may be pruned toward whatever helps the
reward. Maez's authoritative life is **append-only and never optimised**; only
*derived* competence views may consolidate, recur or deweight. Their forgetting
policy is not imported.

Three further Maez invariants the analogy must not erode: memory is not an
oracle; current observation may contradict remembered expectation; and
prediction/error is machinery, never purpose.

### The brain-downgrade question this raises

Their SFT/RL modifies Qwen's weights, so learned coordination **dies with the
model**. For Maez that is the wrong direction — competence must not evaporate
when a strong resident brain is replaced by a weaker one.

The stronger version worth investigating later:

```
strong brain -> lived Maez trajectories -> successful tool/memory/state use
             -> MAEZ-OWNED examples / skills / coordination data
             -> a later weaker brain can use or learn from those roads
```

**Strong brains should leave competence behind in the organism**, not carry it
away in their weights. Recorded as a developmental research direction only.

### Bearing on the 86-noticing queue

Their separation of enduring event history from a smaller working
experience set matches a distinction reached independently here: authoritative
life never needs deletion, while active derived competence may merge,
consolidate, recur, deweight or be rebuilt. Convergent, not borrowed.

### NOT borrowed

ALFWorld task completion as an analogue of Maez's purpose; reward maximisation
as telos; efficient harness use as an intrinsic drive; B/P/E as Maez's canonical
internal representation.

**Borrow learning anatomy, not purpose.**

---

## Standing classification

- **Route 1 semantic action-opportunity organ — RESEARCH FALSIFIED, DO NOT ACTIVATE**
- Parser/Unicode work — **VALID AND PRESERVED** (144/144 population pairs invariant)
- Tool-visible cognition — **evidence favours Branch A**, pending the ordinary-conversation control
- EvoHarness-RL — **RESEARCH / DESIGN DONOR**, no implementation
