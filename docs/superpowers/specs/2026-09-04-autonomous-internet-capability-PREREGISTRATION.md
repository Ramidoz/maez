# Autonomous Internet Capability v0 — PRE-REGISTRATION. NOT IMPLEMENTED.

> **Maez may choose to use read-only internet capabilities during autonomous cognition.
> The substrate must not decide when or why to browse.**

Frozen before any code exists. Nothing here is built.

## 0. The gap, measured

Verified read-only on the live tree, 2026-09-04:

```
_TOOL_MANIFEST references in autonomous producers:
  daemon/maez_daemon.py            0
  core/evolution/dream_state.py    0
  daemon/wondering_cycle.py        0
```

The manifest lives in `brain_loop.py` and reaches the **planner only**, which is invoked
from the inbound owner-turn path (`inbound_core.py:1189`). The autonomous cycle's own call
is a plain `chat(model, messages, think=False, options)` — text generation, **no manifest,
no tools**.

`web_search` already exists as **`ACTION_TIERS['web_search'] = 0`** and sits in the read-only
list. So the *action* is present and governed. What is absent is any path by which
**autonomous cognition could nominate it**, because autonomous cognition is never told it
exists.

> Today the substrate browses on Maez's behalf by phrase reflex, and Maez cannot browse at
> all. This milestone inverts exactly that, and nothing else.

## 1. Invariants (owner-specified, binding)

| | invariant |
|---|---|
| **W1** | Autonomous cognition receives a **truthful** capability manifest. |
| **W2** | `web_search` / `web_read` are **capabilities, not automatic stages**. |
| **W3** | The **Maez-authored** planner/action must nominate the web action. |
| **W4** | Normal authority / S7 governs execution. Nothing here creates a new authority path. |
| **W5** | **No phrase-triggered or uncertainty-triggered automatic search** is added. |
| **W6** | Web results retain `external_web` / `untrusted` provenance **through cognition and durable storage**. |
| **W7** | The **exact** action request, query, result identities and ancestry are recorded. |
| **W8** | No external content becomes memory, truth, or a causal root **merely because it was retrieved**. |
| **W9** | **No write / post / purchase / message** capabilities in v0. |
| **W10** | **Doing nothing remains a valid outcome.** |
| **W11** | The existing `proactive_search` reflex is **unchanged** by this milestone. |

## 2. On W1 — "truthful" is the load-bearing word

A manifest is a **claim made to Maez about its own body**. A manifest that lists what the
substrate wishes were true, or omits a constraint that will bite at execution, is a lie told
to the thing that has to act on it.

So the manifest must state:

- only actions that are **actually reachable** from that producer, verified by execution and
  not by the registry table;
- the **authority tier** each one carries, so a Lane-0 read is not presented as free when it
  is governed;
- what an action **returns**, and what it does **not** — `web_search` returns untrusted
  external text, never established fact;
- that **declining is available**.

A test must fail if the manifest advertises an action the producer cannot invoke, or omits
one it can.

## 3. On W3 — what counts as Maez nominating

Not sufficient: the substrate detecting a phrase, an uncertainty score, a low-confidence
flag, an empty-evidence condition, or any other condition, and issuing the call.

Sufficient: **the model's own output names the action**, and the substrate's role is to
parse and route that nomination — the same shape as `occurrence_interval_report`, which is
in the manifest and is invoked only when a planner names it.

The receipt must make the difference visible: it records the **producer pass id** whose
output contained the nomination, so a later reader can see that the choice came from
cognition rather than from a condition.

## 4. Gates — frozen, each with what falsifies it

| gate | check | falsified by |
|---|---|---|
| **G-W1** | the manifest handed to an autonomous producer lists exactly the actions that producer can actually invoke, each with its real tier | any advertised-but-unreachable or reachable-but-omitted action |
| **G-W2** | AST + runtime: no cycle stage, dream stage, or scheduler invokes `web_search`/`web_read`; the only call site is the nomination router | a web call reachable without a nomination |
| **G-W3** | every web execution receipt names the producer pass id whose output contained the nomination, and that pass's output actually contains it | a receipt with no nominating pass, or a pass whose output lacks the action |
| **G-W4** | execution goes through the existing tier/S7 path unchanged; a diff shows no new authority branch | any bypass, or a new tier introduced for web |
| **G-W5** | no new phrase list, keyword set, confidence threshold or uncertainty predicate gates a web call | any such trigger present |
| **G-W6** | fetched text carries `provenance_source=external_web`, `trust_tier=untrusted` at cognition entry **and** in the durable row; asserted on a real fetched item end to end | either field absent or altered anywhere in the chain |
| **G-W7** | receipt records: nominating pass id, exact action name, exact query string + hash, result identities + hashes, fetch time, and the ancestry edge from result → nomination | any of these missing or reconstructed after the fact |
| **G-W8** | a retrieved item is never `may_be_causal_root=True` nor `is_independently_grounded_evidence=True` by virtue of retrieval; it is a source-origin artifact only where its own type says so | either standing granted by the act of retrieval |
| **G-W9** | the manifest contains no write, post, purchase, send or message capability, and the router refuses any such action name | any mutating capability reachable |
| **G-W10** | a producer that nominates nothing completes normally, and that outcome is recorded as a decision rather than a failure | a no-action cycle logged as an error, or a retry that forces a nomination |
| **G-W11** | `proactive_search` behaviour is byte-identical before and after; its call site, phrase heuristic and receipts are untouched | any change to the reflex path |

## 5. Live closure

One **natural** witness: an autonomous cycle in which Maez's own output nominates a web
action, it executes under the existing authority path, and the result enters cognition and
durable storage carrying `external_web` / `untrusted`, with the full receipt chain intact.

**Not induced.** No question is manufactured to make Maez browse, exactly as the delivery
witness was not manufactured. If Maez never chooses to, that half stays open — the
capability being available is the deliverable.

## 6. Explicitly out of scope

- **Retiring `proactive_search`.** It stays exactly as it is. Once the Maez-chosen path is
  live-witnessed, retirement comes back as a **separate owner ruling** — never as a
  side effect of this milestone.
- Any write, post, purchase or message capability.
- Any judgement about whether Maez browses *well*, *usefully*, or *often*. Those are later
  questions; v0 asks only whether the choice is genuinely Maez's and the provenance holds.
- Improving the extractor. Making the substrate a better decider on Maez's behalf is the
  thing this milestone exists to stop.
