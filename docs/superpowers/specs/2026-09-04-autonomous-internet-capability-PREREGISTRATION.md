# Autonomous Capability Access v0 — PRE-REGISTRATION. NOT IMPLEMENTED.

*(Generalized from "Autonomous Internet Capability" by Amendment 1 below. Web read-only
remains the first implementation and the first required witness.)*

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


---

# Amendment 1 — generalized to Autonomous Capability Access, 2026-09-04

Web search was never the milestone. **Self-directed tool use is.** Web is the first arm.

> **Maez may nominate any capability genuinely available to that cognitive producer.
> The substrate governs execution, not motivation.**

## The separation this rests on

```
Maez chooses      what to reach for
its body determines  what it can actually reach
authority determines what is allowed to happen
```

Three different questions, three different owners. Today all three collapse into one: the
substrate decides motivation *and* reach *and* permission, and Maez is told none of it.

## The manifest entry — what a truthful one says

Not a tool list. A **description of a limb**, per capability:

| field | why it must be there |
|---|---|
| `capability` | its identity |
| `reachable` | whether it is wired **from this producer** and operational **now** |
| `authority` | its real tier / approval requirement, never softened |
| `effect_class` | `read` · `write` · `external_communication` · `physical_actuation` · `compute` |
| `returns` | what comes back |
| `evidence_semantics` | the provenance and trust the returned material carries |
| `constraints` | cost, quota, egress limits, latency, anything that bites at execution |

```
capability: web_search          capability: send_message
reachable:  yes                 reachable:  yes
authority:  tier 0, read-only   authority:  requires approval
effect:     read                effect:     external communication
returns:    external text       returns:    delivery receipt
evidence:   external_web /      evidence:   n/a
            untrusted
```

## Nominatable ≠ immediately executable

A high-authority capability stays **visible**:

> *"I can apparently do X, but executing it requires owner authorization."*

That is more truthful than pretending the limb does not exist until approval arrives. Maez
may form the intention; S7 decides whether it happens. **Hiding a limb to prevent a desire
is a lie about the body**, and it teaches Maez a false map of itself.

## Grounding — the real surface today

```
ACTION_TIERS      39 actions   lane 0: 16 read-only
                               lane 2: 17 (audit + card)
                               lane 3:  6 destructive — delete_file, execute_script,
                                        modify_firewall, restart_critical_service,
                                        sudo_command, system_reboot
physical          jetson 11 modules · camera 14 · motor 3
                  reachy 0 · microduck 0        <- not this body, correctly absent
```

**Autonomous cognition can nominate none of these**, because it receives no manifest.

## Frontier consultation — already half-built, and the half that is missing

`core/self_dev/consultation.py::request_frontier_help()` exists and already routes through
`frontier_grant.request_authorization()`, which records `model` and `expires_at`.

**But it has zero provenance handling** — grep for `provenance`, `trust`, `external_model`,
`testimony` in that module returns nothing. So authorization exists; attribution does not.

A frontier model can be extremely capable and still be **another source Maez consulted**.
Its answer is:

> **external testimony from model X** — never *truth*, and never *something Maez knew*.

Required before it becomes nominatable:

```
provider + model ACTUALLY served   (not requested — served, as with model_served)
request hash · exactly what Maez chose to send
response hash · timestamp
provenance_source: external_model     trust_tier: untrusted
privacy / data-egress restrictions honoured and recorded
cost / quota consequence recorded
```

**Never converted into Maez-authored or independently grounded knowledge.** The same rule
that stops a self-authored inference from becoming evidence stops another model's answer
from becoming Maez's own.

## W1 is unchanged and now matters more

**A registry entry is not reachability.** With 39 registered actions, the temptation to
advertise the table is exactly the failure W1 forbids. The manifest lists only what is
wired from *that* producer, operational *now*, accurately described, with its real authority
— verified by execution, not by reading `ACTION_TIERS`.

## v0 scope — unchanged

The architecture must be general. **The implementation is not.**

- **Web read-only remains the first implementation and the first required witness.**
- No write, post, purchase, message or physical action in v0 **merely because the
  architecture can represent them**.
- Frontier consultation is designed for, **not built**, in v0.
- `proactive_search` unchanged; retirement remains a separate ruling after the Maez-chosen
  path is naturally witnessed.

## Why the generalization is worth doing before code

The same architecture must see **whatever body it actually inhabits**. One Maez may have a
browser and a frontier grant; this one additionally has a Jetson and cameras; another may
have a Reachy. A web-specific nomination path would have to be rebuilt for each limb, and
each rebuild is another chance to let the substrate decide motivation again.

**Stop here. No code.**

---

# Addendum — the ancestry-flag "mystery", CLOSED 2026-09-04

Recorded because commit `11f0adc` carries a note calling this unexplained. It is
explained, and the note is wrong.

`MAEZ_COGNITIVE_ANCESTRY_ENABLED` is set at **runtime, by the process itself**.
`daemon/maez_daemon.py:46` calls `load_ordinary_config_for_process()` at import,
before anything else runs; it parses `config/.env` and writes every non-secret
name into `os.environ` — but only where the name is not already set, so systemd
still wins and nothing is overridden.

`config/.env:36` is `MAEZ_COGNITIVE_ANCESTRY_ENABLED=1`. Line 44 is
`MAEZ_CANDIDATE_DELIVERY_ENABLED=1`, the second flag the earlier trace also
failed to find. Eight further live organs are configured there.

Reproduced in a fresh isolated process:

```
1. before loader        : None        enabled() -> False
2. after real loader    : '1'         (in loaded set, 20 names)
3. enabled() after      : True
```

## Why the earlier trace missed it

The trace checked /proc/<pid>/environ, the unit, all six drop-ins, both
EnvironmentFiles, the user-manager environment, sitecustomize, usercustomize,
`.pth` files, PYTHONSTARTUP and TRUTHY mutation — every way the LAUNCHER could
inject a variable, and none of the ways the PROGRAM could. It then reported the
contradiction faithfully rather than guessing, which was right, but it was
searching a space that could not contain the answer.

    /proc/<pid>/environ is the exec-time snapshot. It can falsify "the launcher
    set this". It can never falsify "the process set this itself" — os.environ
    mutations never appear there.

An application that loads its own config file is the ordinary case, not an
exotic one. When a flag is demonstrably live and absent from every launcher
source, that pairing is not a contradiction — it is positive evidence of
in-process configuration, and the next place to look is the program's own
startup path.

No code change. The mechanism is working as designed.
