# G6 — consequence semantics: PRE-REGISTRATION. NOT IMPLEMENTED.

`brain_loop.py:2765` marks retrieved consequences `heeded` **immediately after
formatting them and before calling the model**. The documented meaning of the
field (`consequence_memory.py:280`) is incorporation into a later decision.

A planner that fails, is preempted, or repeats the very action the consequence
warned against still leaves the flag set.

    No field may claim influence merely because the consequence appeared in a
    prompt.

## Historical rows: PRESERVED, reinterpreted

Existing `heeded` rows are **not edited, backfilled or deleted**. Their meaning
is restated:

> Historical `heeded` means **exposed** — retrieved and formatted into a prompt
> before inference. It does **not** mean a decision was affected.

**UNKNOWN:** how much actual successful learning existing flags represent. That
is not recoverable from the rows, and no attempt may be made to infer it.

## Forward states — five, strictly ordered, each independently witnessed

| state | means | established by |
|---|---|---|
| `retrieved` | the consequence was selected from the store | a retrieval receipt |
| `exposed` | its bytes are in the frame actually sent | frame hash containing it (depends on **G5 M6**) |
| `decision` | the model's output references or acts on it | a join from the output to the consequence, not proximity |
| `action` | an action was executed as a result | an action receipt joined to that decision |
| `outcome` | the action's real-world result | an outcome record joined to the action |

### Binding rules

| # | rule | falsified by |
|---|---|---|
| **C1** | no state may be set **before the event it names has occurred** — `exposed` may not be written before the call, `decision` not before the output | any state stamped ahead of its event |
| **C2** | states are **not inferred from adjacency**. A consequence in the frame and a plausibly related action do not make a `decision` | any join by co-occurrence or ordering alone |
| **C3** | **planner-failure control:** a failed or preempted planner leaves the chain at `exposed` | a `decision` recorded when no output was produced |
| **C4** | **repeated-action control:** a planner that repeats the warned-against action must NOT record `decision` as heeding | a heeded-shaped record under this control |
| **C5** | no aggregate may sum across states as though they were the same thing | any count mixing `exposed` with `decision` |

## What still would not be established

Even a complete `retrieved → outcome` chain shows a consequence was present and
an action followed. **Learning requires a counterfactual**: delivered-vs-withheld
on matched inputs, or the same action and narrative with a varied observed
outcome. Until such an ablation runs, no field, receipt, or summary may say
Maez learned from a consequence.

**Do not implement until this preregistration is returned.**
