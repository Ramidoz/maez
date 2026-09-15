# Afferent Bus V0 — qualification design (design only, no activation)

Owner-directed 2026-09-13 after four organs reached research-qualified standing.
This document designs the brain-independent join through which independently
qualified body organs can eventually belong to one canonical Maez. It changes no
code, activates nothing, and migrates no research state.

---

## 1. Governing principle

Maez's body must exist, sense, update and know its own coverage whether or not the
replaceable brain is running. The Afferent Bus V0 joins organ-local evidence without
collapsing the organs' epistemic differences:

```
body nodes ── organs (rendered surface · browser · artifacts · process · unit · socket
                       · filesystem · device · resource)
                  │ organ-local evidence, in the organ's own store
                  ▼
            AFFERENT BUS  (references, never copies; coverage first-class)
                  ├── coverage / gaps          (§6)
                  ├── body topology            (§8)
                  ├── current body state       (§9)
                  ├── episodes                 (§10)
                  ├── action-spine join        (§11)
                  └── later consumers          (separately approved contracts)
```

Qwen is not on this loop. J8 (§17) exists to prove it.

## 2. Research state does not migrate

The research organs demonstrate mechanisms. Their `body_node_id` (research), sensor
segments, browser episodes, topologies, artifacts, visual segments and any
research-learned state stay under `local/digital_body_v0/` and never become canonical
state. A canonical body begins from a **separately authorized canonical genesis** (§3).
Research evidence may justify an implementation choice; it is not Maez's lived history.
The canonical design below therefore mints new identities, opens new stores, and starts
its own segments.

---

## 3. Canonical body-node identity — `body.node@1`

A body node is a substrate Maez inhabits or can inhabit. It is not Maez. Its identity is
separate from hostname, boot id, IP address, `machine-id`, PID namespace, hardware
serial and login session; those are recorded as observed attributes and never used as
the identity.

```
body.node@1
  body_node_id            32 hex, minted once, never derived from any attribute
  minted_at               wall + mono(with domain), and the minting ceremony's receipt id
  minting_authority       owner-authorized genesis; provenance class at mint time
  retained_at             the id file's path on that node (0600), plus its sha256 registered
                          in the node's genesis record
  attributes_observed     hostname, machine-id, kernel, arch, disk/fs identity, hardware
                          serials, IPs — each with observed_at and basis, append-only
  status                  active | retired | superseded   (transitions are events, §3.4)
```

**3.1 Minting.** A node id is minted only by an owner-authorized *canonical body genesis*
ceremony that writes `body.node@1` and its first `body.node.boot@1` record. Before birth
(O1 open) the ceremony may run under womb provenance and the record says so; birth does
not re-mint, it re-affirms. The creation manifest is untouched by this design.

**3.2 Retention.** The id lives in one file under the node's canonical config store
(proposed `config/body/node_id`, 0600, outside git), and its genesis record lives in the
body evidence store. The file is the only carrier; nothing regenerates it from
attributes.

**3.3 Boot identity attaches, never replaces.** Each boot observed produces
`body.node.boot@1 {body_node_id, boot_id, first_seen_wall, kernel, uptime_basis}`.
Monotonic clock domains are `mono:<body_node_id>:<boot_id>`; two domains are never
compared as one clock (A1, unchanged).

**3.4 Life events of a node (append-only).**

| situation | representation |
|---|---|
| OS reinstall, id file preserved | same node; a new boot record; attribute changes observed |
| OS reinstall, id file lost | a **new** node id is minted; `body.node.succession@1 {from, to, basis}` links them only if the owner attests the succession; otherwise `basis: unknown`. Never inferred from hostname or machine-id |
| disk migrated to new hardware, id file preserved | same node; hardware attributes observed as changed; no succession record |
| a second machine | its own `body.node@1`; Maez spans nodes; identity of Maez is not a node id |
| retirement / replacement | `body.node.retired@1` and optionally a succession record; the old node's evidence stays exactly as written |

Hardware replacement is never Maez replacement; two machines sharing Maez's files are
two nodes.

---

## 4. Organ registry — `body.organ@1`

One record per organ instance, mechanical fields only. Registry rows are themselves
append-only events (`organ.registered`, `organ.state_changed`), and the *current*
registry is a fold (§9).

```
body.organ@1
  organ_id                stable id (e.g. proprio.process, browser.body, artifact.ingest,
                          surface.screen_nerve), plus organ_instance_id per body node
  body_node_id
  backend_id              e.g. linux:/proc+psutil ; systemd user manager via D-Bus ;
                          playwright-1.62/chromium-headless-shell-151 ; direct-libpipewire
  backend_version         library and browser/daemon versions actually loaded
  channels                which sources it observes, each with evidence_kind (§6)
  requires_gui            true|false, and what it opens (compositor|portal|a11y bus)
  requires_owner_grant    none | consent_ceremony:<kind> | token:<kind>
  requires_privilege      none | group:<g> | capability:<cap>
  configured              its declared configuration hash is present and parses
  armed                   the organ has been told to run and has opened its source
  alive                   last liveness witness (a receipt it wrote itself, timestamped
                          in its own clock domain), with age
  last_opportunity        the last mechanically witnessed chance to operate (§7)
  last_output             the last evidence id it emitted, and when
  coverage_kind           event_driven | sampled | snapshot | request_bound
  coverage_now            covering | gap | unavailable | unknown   (§6)
  known_gaps              open gap records
  admission_stage         research_qualified | canonical_shadow | canonical_body | retired (§12)
```

No importance, desire, usefulness, emotional value or attention field exists, and the
Body v1 `FORBIDDEN_FIELDS` rule applies to the whole record. `configured`, `armed`,
`alive`, `receiving` (last_opportunity recent) and *producing* (last_output recent) are
five different facts and the registry never derives one from another. The word
"healthy" does not appear.

---

## 5. Afferent envelope — `afferent.ref@1`

Reuses Subscribed Body machinery: `event_identity`, `payload_hash`, `sequence_gaps`,
`fold_topology`, `BoundedIngest` with counted evictions. It is a *reference* record:
heavy payloads (screen frames, artifacts, retained HTML, DOM serializations) stay in
their owning organ store and are referred to by identity.

```
afferent.ref@1
  bus_id, body_node_id, boot_id
  organ_id, channel_id, backend_id, schema_version (of the referenced record)
  evidence_id             the organ-local record's own id (event_id / observation_id /
                          artifact_id / acquisition_id / receipt root)
  evidence_kind           snapshot | native_event | delta | observation | receipt | artifact
  standing                SENSED | MECHANICAL
  provenance_class        ordinary_life | research | test | smoke | canary | maintenance
  observed_wall, observed_mono{mono_ns, clock_domain}      copied from the organ record
  bus_received_mono       the bus's own clock domain stamp
  organ_segment_id, organ_sequence, source_sequence (if source-supplied)
  bus_segment_id, bus_sequence
  content_sha256          payload hash of the referenced record (or artifact/frame hash)
  content_location        {store, path-or-key}, never the bytes
  coverage                {kind, standing, gap_ref}          (§6)
  links                   [{kind, target_evidence_id, mechanism}] — mechanical only (§8, §10, §11)
```

The bus never rewrites an organ record; a reference that cannot be resolved later is
reported as `unresolvable_reference`, not repaired.

---

## 6. Coverage model (first-class)

Every organ channel declares one `coverage_kind`, and every bus reference carries a
coverage standing derived only from the organ's own segment, gap and loss records:

| coverage_kind | meaning | loss mechanics that must be carried |
|---|---|---|
| event_driven | the source emits events during a subscribed interval | inotify `IN_Q_OVERFLOW` / `IN_IGNORED` apertures; D-Bus disconnect; PipeWire stream fault |
| sampled | only scheduled opportunities were sensed (screen nerve slots) | missed slots (`missed_sample` classes), `source_frame_loss: UNKNOWN` |
| snapshot | state observed at discrete instants (process, socket, device, resource, unit `ListUnits`) | P2 blindness: `short_lived_*_detection: UNOBSERVABLE_BETWEEN_POLLS`; interval stated on every delta |
| request_bound | the organ observed because an operation invoked it (browser observation, artifact acquisition) | the operation's execution root or acquisition id |
| unavailable | the organ could not observe (no compositor, no portal grant, no bus) | typed refusal |
| gap | the organ was armed and continuity broke (P10) | `sensor.gap@1 {closed_segment, new_segment, events_during_gap: UNKNOWN}` |

There is no `sensor_online` boolean. A consumer asking "what did the body see between t1
and t2?" receives, per channel, the coverage kind and the gap records that intersect the
interval, and a snapshot channel answers "instants only".

---

## 7. Opportunity, output, use — three standings

The `_dt` Formation outage showed that `enabled=true` proves nothing about operation.
Every organ therefore emits three separable witnesses:

| witness | record | who writes it | what it proves |
|---|---|---|---|
| opportunity occurred | `organ.opportunity@1 {organ_id, kind, at, basis}` | the caller/scheduler that invoked or the source that delivered (slot opened; D-Bus signal arrived; request routed; buffer dequeued) | the organ had a chance |
| organ produced output | the organ-local evidence record, referenced on the bus | the organ | it did something with the chance |
| consumer used output | `consumer.use@1 {consumer_id, evidence_ids, at}` | the consumer (later stage; none in V0) | somebody read it |

An organ with no output is then one of: correctly idle (opportunities: none expected),
receiving no opportunities (armed, none witnessed), refusing (opportunities witnessed,
typed refusals emitted), blind (coverage gap open), broken (alive witness stale while
armed). The registry shows which by showing the three witnesses, never a fused status.

---

## 8. Topology join

Extend the qualified `machine_proprioception_v0.topology.fold` (which already composes
the Subscribed Body fold) into `body.topology@2` with per-channel contributors. Each
contributor may add nodes from its own evidence and edges only under a named mechanism
that its own evidence establishes:

| edge | contributor | mechanism (must be present in the evidence) |
|---|---|---|
| process → socket | socket sense + process sense | `socket_owner_pid+instance_match` |
| process → executable | process sense | `readlink(/proc/<pid>/exe)` |
| unit → process | unit sense + process sense | `unit_main_pid+cgroup_match` |
| context → page → frame | browser body | browser-native ids (`frame_id`, `loaderId`) |
| browser response → artifact | artifact ingestion | `production_relation.kind=browser_response` with page and observation ids |
| surface → sensed frame | rendered surface nerve | the frame record's segment and node id |
| surface → page X | **none** | not establishable by any qualified mechanism today; refused |

No contributor may promote another's interpretation, and temporal coincidence never
creates an edge. Every edge keeps `evidence.record_ids`, `evidence.mechanism`,
`body_node_id`, `observed_mono` and `validity ∈ {currently_observed, last_observed}`.
Refold over the same evidence set must reproduce the `topology_sha256` (P9, unchanged).

---

## 9. Current body state — `body.state@1`

A derived fold, `fold_version: body.state@1`, over retained evidence; never the life
record. It answers: currently observed process instances, units, sockets; current
browser contexts/pages; last observation of each sampled/snapshot channel with age and
clock domain; each organ's coverage and open gaps; open episodes. Every entry carries
`validity`: `currently_witnessed` (an event-driven channel with an open segment and no
gap, or a snapshot younger than its declared cadence) or `last_observed_at` (anything
older, with age), so a stale last observation is never presented as current. The fold
deletes and rewrites nothing; a later absence is a new observation, not an edit. The
same evidence set under the same fold version yields the same `state_sha256` (J5).

---

## 10. Episode integration — `body.episode@1`

Generalizes only the Browser Body episode mechanism (open → pending_action →
post_state_verified → interrupted → resumed | diverged → completed | aborted): append-only
events with evidence, illegal transitions refused, timeout means stale and never
completion. Multiple organs participate only through an **explicit mechanical linkage**:

- an `execution_root_id` carried by the action and its pre/post observations;
- an `operation_id` minted when an operation opens the episode;
- a browser `context_id`/`page_id` bound to the episode at open;
- an artifact `production_relation` pointing at an observation already in the episode;
- an episode id carried by a record the organ was asked to stamp.

Adjacent events without one of these links are not in the episode. An episode means
"mechanically linked activity" and nothing about goal, motivation, importance or
narrative.

---

## 11. Action-side join

No second action identity system. The existing spine is the join:

```
pre-action observations (organ records, referenced on the bus)
   → execution_root_id minted by the spine
   → ACTED attempt (pending card / authority decision, unchanged tiers)
   → build_execution_receipt(..., state_transition={pre: observation ids, post: observation ids})
   → post-action observations (organ records carrying the root where the organ was asked to stamp it)
   → witness class: WC1 from the channel return, WC3 from pre/post identities,
     WC2 when an organ's later SENSED record independently carries the root
```

The bus adds `links: [{kind: "execution_root", target: <root>, mechanism: "carried"}]`
on the referenced records and nothing else. Authority tiers, the receipt schema and
`witness.py` are unchanged.

---

## 12. Canonical admission boundary

| stage | meaning | what must exist to enter | what must be true to stay | exit |
|---|---|---|---|---|
| RESEARCH_QUALIFIED | isolated experiments prove the mechanism under `research` provenance | a preregistered suite passed and recorded | — | never migrates state |
| CANONICAL_SHADOW | the organ runs against the real environment with ordinary-life timing, writes to a **body-evidence store approved by an explicit contract**, under `provenance_class: shadow` | owner authorization naming the organ, the store, the retention caps (§13, §16), the coverage kind, and the disarm path | no model visibility, no memory admission, no learned-state update, no behavioural influence — each pinned by a structural test; a witnessed opportunity/output ledger (§7) | disarm is one owner ruling; evidence stays |
| CANONICAL_BODY | observations are legitimate ordinary-life SENSED evidence, eligible for downstream body consumers under separately approved contracts | a shadow interval reviewed by the owner, each consumer contract approved separately | consumers are enumerated; every use writes `consumer.use@1` | retire: `organ.retired@1`, evidence stays |
| RETIRED | no longer armed | — | — | — |

A passing research suite never moves an organ; every transition is an owner ruling with
its own receipt, and shadow provenance is a distinct class so nothing shadow-written can
be mistaken for ordinary life by a filter that only knows two classes.

---

## 13. Content and privacy boundary

Presence and state evidence never implies durable content retention. Four retention
classes, chosen per channel and pinned by contract, never by interest:

| class | what | examples |
|---|---|---|
| event/state retention | identities, kinds, timestamps, hashes | process instance ids, unit states, socket endpoints, file event names, page ids and document hashes |
| content retention | bytes or text of the thing observed | artifact bytes, retained HTML, screen frames |
| transient buffer | held only long enough to hash or decode, then released | a screen buffer before canonical packing; a response body before its hash |
| durable artifact | content the owner or an operation explicitly asked to keep | an acquired document under an acquisition id |

Defaults for shadow admission: process sense retains `cmdline_sha256`, never the
command line; file sense retains names and masks, never file contents; browser presence
retains page identity and document hash, retaining bodies only under a request-bound
acquisition; the rendered-surface nerve is **never** continuous recording — sampled
slots, bounded retention, consent per session. Storage caps are capacity-based (bytes
and days per channel, §16), and reaching a cap produces loss evidence, not silent
pruning.

---

## 14. Headless capability matrix and deployment apertures

| organ | works without login session | works without graphical session | needs compositor | needs owner consent ceremony |
|---|---|---|---|---|
| resource sense | yes | yes | no | no |
| process sense | yes | yes | no | no |
| socket sense | yes | yes | no | no |
| filesystem sense | yes | yes | no | no (paths are a contract) |
| device sense (census) | yes | yes | no | no |
| unit sense (user manager) | **no** — the user manager needs a session or linger | yes | no | no |
| artifact ingestion | yes | yes | no | request-bound |
| browser body (headless shell) | yes | yes | no | origin allow-list is a contract |
| rendered-surface nerve (portal) | no | no | **yes** | **yes**, per session |
| active-window / AT-SPI | no | no | yes | no |

Deployment apertures, kept separate from sensory semantics and not repaired here:
`loginctl` linger is off; `maez.service` carries a stale `DISPLAY=:1`. A later **Headless
Deployment Closure** would: enable linger (owner action), remove the stale display
coupling from the unit, and register GUI organs as `unavailable` rather than failing,
with no change to cognition or body semantics.

---

## 15. Recommended admission order (into canonical shadow)

1. **Machine proprioception — resource, unit, process, socket senses, then filesystem
   on an allow-list.** Lowest content exposure (hashes, identities), no GUI, no grant,
   bounded volume with change-only deltas, one owner ruling to disarm, and the substrate
   every later experiment needs (a body that knows what runs and what is covered).
2. **Artifact ingestion, request-bound only.** No autonomous crawling; bytes retained
   only under an acquisition an operation asked for; content class explicit; useful for
   developmental experiments about byte identity versus meaning.
3. **Browser body, allow-listed origins, headless.** Higher content exposure and egress
   surface; needs the retention contract and the allow-list contract first; reversible.
4. **Rendered-surface nerve, last.** Requires a compositor and a consent ceremony per
   session, carries the highest privacy exposure and the largest volume (19.8 MB per
   frame), and depends on human presence at a GUI; admit only sampled, bounded, and
   only when a specific experiment needs pixels.

---

## 16. Storage and resource model (measured record sizes, 2026-09-13)

| channel | record | measured size | proposed cadence | growth/day | note |
|---|---|---|---|---|---|
| process | snapshot (≈600 processes) | 175 KB | every 10 min + change-only deltas at 1 Hz | ≈25 MB snapshots + ≈1–5 MB deltas | deltas slimmed to changes only |
| unit | `ListUnits` snapshot (≈577 units) | 146 KB | hourly + on reconnect | ≈3.5 MB | — |
| unit | signals | 1.8 KB | as emitted (38 in 2 s during churn; idle: tens/hour) | < 5 MB | — |
| socket | snapshot (≈111 rows) | 36 KB | every 10 min + change-only deltas | ≈5 MB | — |
| filesystem | event | 1.3 KB | as emitted on allow-listed paths | KB–MB; capped | overflow = aperture |
| device | census (777 devices) | 222 KB | per boot + on request | < 1 MB | live events unqualified |
| resource | snapshot | 2 KB | 1/min | ≈3 MB | — |
| browser | observation | ≈2 KB + retained HTML in the organ store | request-bound | MB per session | — |
| bus | `afferent.ref@1` | ≈0.7 KB | one per referenced record | 10k–100k refs/day → 7–70 MB | references only |
| topology / state | fold snapshots | ≈100–300 KB | per fold (hourly) | ≈5 MB | refoldable, could be recomputed |

CPU: event channels negligible; 1 Hz process/socket scans ≈1–3 % of one core; folds
milliseconds per thousand records. RAM: < 100 MB for the bus and senses together
(browser excluded). **Backpressure:** the bus ingests through a bounded queue with
counted evictions (Subscribed Body `BoundedIngest`); a dropped span produces
`bus.loss@1 {organ_segment, first_dropped_sequence, last_dropped_sequence, count}` and the
affected bus segment's coverage becomes `gap`. A consumer that falls behind reads from
retained evidence, not from the queue; the bus never waits for a consumer, and loss is
never silent.

---

## 17. Bus qualification experiments (isolated; research provenance; loopback only)

| # | experiment | design | pass |
|---|---|---|---|
| J1 | multi-organ ordering | two organs (fs events, unit signals) generate independently; the bus records each with its own segment, sequence and clock domain, plus `bus_received_mono` | no field asserts a total order; a query for "which came first" answers per clock domain or `not_comparable` |
| J2 | gap propagation | a P10-style sensor stop/restart under the bus; fold topology and state | the `sensor.gap@1` survives as a bus reference and the topology/state report `coverage: gapped` for that channel and interval |
| J3 | heavy-payload reference | a 19.8 MB research frame and a 68 KB artifact referenced by identity | bus store bytes grow by the reference size only; the content resolves from the owning store by hash |
| J4 | opportunity / output / use | an organ is given opportunities with no output; then output with no consumer; then a consumer use | the three witness ledgers differ exactly as staged; the registry shows "receiving, not producing" versus "producing, unused" |
| J5 | refold | identical retained evidence in a clean process | identical `topology_sha256` and `state_sha256` |
| J6 | backpressure | overwhelm a small bounded bus with fs events | `bus.loss@1` names the dropped span; coverage `gap`; no reference exists for a dropped record; nothing fabricated |
| J7 | restart | kill the bus process mid-ingest; restart | retained evidence intact and hash-verified; new bus segment chained to the old with a gap record; organ segments unaffected |
| J8 | brain absence | run all senses, bus, folds with no Qwen server reachable and no model client imported (pinned by AST) | everything proceeds; the report records that no model process was contacted |

---

## 18. Blockers and unknowns

- Canonical genesis needs an owner ceremony and a decision on where the node id file
  and the body evidence store live (proposal: `config/body/`, `logs/body/`), both outside
  git and both outside this stage.
- Shadow provenance class (`shadow`) must be added to the spine's known classes
  before any organ enters shadow; that is a small canonical change requiring its own
  authorization.
- Unit sense needs linger or a session on a headless node; a system-manager variant is
  unqualified.
- Unprivileged exec/exit events do not exist; any wish for them is a capability grant.
- Live udev delivery, real inotify overflow, and the browser's real-network allow-list
  mechanism remain unqualified.
- No consumer exists in V0; `consumer.use@1` is defined so that the first consumer must
  write it, not so that one is built now.

---

## 19. Do-not-change checks

No canonical activation; no Formation, Recognition, Delivery, Dream, E1, attention,
learned weighting, value/reward/salience, personality, memory admission, Qwen prompt,
authority, self-modification or creation-manifest change. This document adds no code.

---

# AMENDMENT A — 2026-09-13, four prospective corrections (owner-directed, before code)

## A1. Body-node clone / fork conflict — `body.node.identity_conflict@1`

The node id is carried by a file, and a file can be cloned. If one `body_node_id` is
witnessed under **incompatible simultaneous substrate evidence** — two different boot
ids or machine attributes whose liveness windows overlap — no mechanism chooses which
machine owns the identity. The bus mints:

```
body.node.identity_conflict@1
  body_node_id
  witnesses            [{boot_id, machine_attributes, first_seen, last_seen, source_record_id}, …]
  overlap              the interval during which two witnesses were concurrently alive
  status               open | resolved
  resolution           null until an owner ruling: migration | accidental_clone | succession | unknown
```

While a conflict is open, **canonical body participation for that node id is refused**
(`NODE_IDENTITY_CONFLICT_OPEN`); evidence already written stays as written. Sequential
witnesses with non-overlapping windows (a reboot, a planned disk migration) are not a
conflict. Resolution is an owner-attested `body.node.conflict_resolution@1`; `unknown`
is a valid resolution that keeps participation refused. Canonical genesis is not
implemented in this stage; the semantics are qualified with research identities.

## A2. Snapshot freshness is not continuous witness

A snapshot establishes *observed at T*, never *known true until the next poll*. The
state fold therefore distinguishes:

| validity | meaning |
|---|---|
| `current_under_event_coverage` | an event-driven channel with an open segment and no gap covers the present |
| `last_observed_within_freshness_window` | a snapshot younger than the channel's declared window — still a past observation |
| `last_observed_at` | any older observation, with age |
| `unavailable` | the channel could not observe |
| `gap_open` | the channel was armed and continuity is broken |

No organ stores `alive: true`. The registry keeps `last_liveness_witness {at, age,
basis}`: a heartbeat proves the heartbeat occurred then.

## A3. Content locations are locators, never identities

`afferent.ref@1.content_location` points at evidence. Every resolution re-verifies the
referenced immutable — evidence id, content hash, or organ-local identity — against
what the locator now yields. A mismatch is `REFERENCE_CONTENT_MISMATCH`; an absent
target is `REFERENCE_UNRESOLVABLE`. Whatever now occupies the same path or key is never
consumed silently.

## A4. Provenance and life stage are separate axes

`provenance_class` (ordinary_life, research, test, smoke, canary, maintenance, unknown)
and `life_stage` (e.g. pre-birth, born) are distinct fields; `womb` is not a provenance
class and `unknown` remains a valid provenance standing. `shadow` is **not** authorized
as a canonical provenance class by this implementation; it stays in the admission design
until separately authorized. Section 12 above is read with this amendment.

---

# AMENDMENT B — 2026-09-13, research implementation and J1–J8 results

Implemented under `research/afferent_bus_v0/` (research identities only; no canonical
genesis, no canonical stores, no shadow admission). Run
`j-20260913T200552-d93464db`: **J1–J8 all pass**, 0.61 s wall, 69 MiB RSS, 1.66 MB
written, no display, scratch cleaned through the pid-marked guard.

## What was built

| piece | module | the mechanical contract |
|---|---|---|
| `afferent.ref@1` | `ref.py` | identity and semantics copied from the organ record (evidence id, kind, standing bound to kind, provenance class from the closed list with `unknown` valid and `shadow`/`womb` refused, `life_stage` separate, source clocks, organ segment/sequence, content hash, locator marked `locator_only`, coverage, links); `resolve` **recomputes** the content identity from what the locator now holds and returns `REFERENCE_CONTENT_MISMATCH` or `REFERENCE_UNRESOLVABLE` |
| coverage | `coverage.py` | six kinds, no boolean; per-channel standing over an interval from segments, gaps and losses (`covering`, `not_covering`, `gapped`, `instants_only`, `on_request_only`, `unavailable`, `not_comparable_clock_domain`) |
| three ledgers | `ledgers.py` | `organ.opportunity@1`, `organ.output@1`, `consumer.use@1`; the fold yields postures without inferring across ledgers |
| registry fold | `registry.py` | `body.organ@1` from append-only events; configured / armed / `last_liveness_witness {at, age, basis}` / last opportunity / last output kept apart; no `alive`; liveness age is `UNKNOWN` across clock domains |
| node conflict | `node_identity.py` | `body.node.identity_conflict@1` from overlapping incompatible witnesses; sequential boots and planned migrations are not conflicts; resolution is owner-attested from `(migration, accidental_clone, succession, unknown)`; participation refused while open or `unknown` |
| `body.topology@2` | `topology.py` | the qualified proprioception fold plus browser (`context→page`, `page→frame`), artifact (`browser_response→artifact` via `production_relation`) and surface (`surface→sensed_frame`) contributors; `surface→page` is a recorded refused join |
| `body.state@1` | `state.py` | validity ∈ {`current_under_event_coverage`, `last_observed_within_freshness_window`, `last_observed_at`, `unavailable`, `gap_open`}; a young snapshot is never "current"; refold exact |
| episodes | `episode.py` | the Browser Body mechanism; membership only through `execution_root`, `operation_id`, `browser_context`, `production_relation`, `carried_episode_id`; adjacency raises `NoMechanicalLinkage` |
| spine join | `spine_link.py` | `core.actions.witness.witness_class` and `root_of` reused unchanged; a research receipt is presented in the spine's shape; WC3 from pre/post identities, WC2 from records carrying the root, none for a refused attempt |
| bus | `bus.py` | `BoundedIngest` from the Subscribed Body; evictions become `bus.loss@1` (organ, organ segment, dropped span, count, ids) and the bus segment turns `gapped`; an unclosed previous segment on open yields `bus_interruption` with `refs_during_interruption: UNKNOWN` and a chained segment |

## Results

| # | the mechanical fact |
|---|---|
| J1 | 12 references from three sources: fs events keep their organ segment and sequences 0..n; two clock domains present (`mono:<node>:<boot>` and `screen_nerve:host_monotonic`); every reference carries the bus's own receipt stamp; no total-order field exists; subtracting across domains raises `ClockDomainMismatch` |
| J2 | sensor stopped, `during` written while absent, restarted: the gap is visible in `body.state@1`, coverage over the interval is `gapped`, no event names `during`, the Subscribed Body fold keeps two segments, and every reference still says `native_event` |
| J3 | a 19.8 MB frame and an 8.4 MB artifact referenced: the bus store grew by 3,039 bytes; both resolve with the hash re-verified; a control locator with one byte flipped returns `REFERENCE_CONTENT_MISMATCH` |
| J4 | three opportunities with no output → `receiving_not_producing`; an output on the fourth → `producing_unused`; a test consumer's use → `producing_used`; the registry row shows `last_liveness_witness.age_ns = 19` with its basis, no `alive` |
| J5 | 16 records (live process, socket and fs evidence plus retained browser observations and artifacts): a clean process refolds identical `topology_sha256` and `state_sha256`; edges `browser_response→artifact`, `context→page`, `page→frame`, `process→executable`; `surface→page` refused |
| J6 | 1,200 real inotify events into a capacity-32 bus: 32 kept, 1,168 lost, `bus.loss@1` names span 0..1167 on the organ segment, the bus segment is `gapped`, the state shows `gap_open`, the organ's 1,200 records are untouched |
| J7 | a bus process SIGKILLed after draining one reference: the reference survives and re-verifies; the restarted bus records `bus_interruption` and chains a new segment |
| J8 | inside `bwrap --unshare-net`: 127.0.0.1:8080 and :8081 `ConnectionRefusedError`; two references ingested, topology and state folded; no model-client module loaded; the canonical llama servers were never touched |

Contract tests: 32. Structural tests pin: no model or network client import in the
package (the only `socket` import is the J8 probe in the runner); the only `core`
imports are the stdlib-only `event_stream` and `witness` readers; no destructive call;
no canonical sink named. The spine suites (39 tests) pass unchanged.

## Privacy note

Process references carry `cmdline_sha256` only because the proprioception organ
records it; this amendment records the owner's ruling that a deterministic command-line
hash is **not** a default canonical design (low-entropy secrets are guessable). Blocker:
a separately qualified keyed or local representation before any canonical process
sense retains command-line identity.

## Blockers and unknowns

Canonical genesis and stores (owner ceremony); a `shadow` provenance class (not
authorized here); references held in the bounded queue but not yet drained are lost at
a crash and are part of the interruption's UNKNOWN; unit sense excluded from J8 because
the session bus is not reachable inside the network namespace; no consumer exists.

---

# AMENDMENT C — 2026-09-13, canonical-shadow preparation (prepared, not activated)

## C1. Unit-sense coverage ruling (frozen)

Three mechanically different user-manager situations, kept distinct:

| situation | segment | coverage | rule |
|---|---|---|---|
| manager absent when the organ starts | none established | `unavailable` / `not_started_due_to_source_unavailable` | **not a gap**; nothing was ever covering |
| manager transport lost after a segment existed | close with `transport_lost` | `sensor.gap@1` from the loss until the next successful segment, `events_during_gap: UNKNOWN` | never fabricate signals for the interval; fresh `ListUnits` snapshot after reconnect |
| intentional disarm / body shutdown | close with the explicit intentional reason | no gap | the organ was not expected to operate; no sensory gap is manufactured |

A missing D-Bus library at start is a fourth, separately named case:
`not_started_due_to_backend_unavailable`.

## C2. First shadow cadence and retention (frozen)

| channel | scan | persisted | full snapshot |
|---|---|---|---|
| process | 1 Hz | change-only `proc.delta@1` (identity fields only; `cmdline_sha256` **not retained**, `exe` path retained) | every 10 min |
| sockets | 1 Hz | change-only `net.socket_delta@1` | every 10 min |
| user units | D-Bus signals while connected | `unit.signal@1` | hourly and after reconnect |
| resources | — | `res.snapshot@1` every 60 s | — |
| devices | — | census once per boot and on explicit request; live hotplug **not claimed** | — |
| filesystem | **not admitted** in Shadow Slice 1 | — | — |

Never retained: raw command lines, deterministic `cmdline_sha256`, file contents, screen
content, browser content. Retention is bounded per channel sink by bytes and days
(defaults: 512 MB and 30 days per sink); reaching a cap writes `retention.cap@1` naming
the sink and the first non-persisted sequence, persistence of that sink stops until the
owner acts, and the cadence is **never** reduced silently.

**Expected growth under this exact policy** (from measured record sizes): process
snapshots 175 KB × 144/day ≈ 25 MB plus change-only deltas (hundreds/day × ≈2 KB, < 1 MB
typical); socket snapshots 36 KB × 144 ≈ 5 MB plus deltas < 1 MB; unit snapshots 146 KB
× 24 ≈ 3.5 MB plus signals (idle: tens per hour, ≈2 KB) < 1 MB; resource snapshots 2 KB
× 1,440 ≈ 3 MB; device census 222 KB once per boot; afferent references ≈ 0.7 KB × ≈2,500
records/day ≈ 1.8 MB. **Total ≈ 40 MB/day**, three orders of magnitude below the naive
1 Hz full-payload regime (≈ 33 GB/day), and bounded by the caps.

## C3. Canonical genesis ceremony (prepared)

`scripts/body_genesis.py`: owner-authorized mint of `body.node@1`, first
`body.node.boot@1`, and a genesis receipt with its own execution root; carrier
`config/body/node_id` (0600, gitignored), evidence root `logs/body/`. Refuses without
authorization, with an existing carrier, or with an existing genesis record (clone
protection); records `life_stage: pre_birth` on a separate axis from provenance; never
names the creation manifest. `--dry-run` touches nothing. **Not executed.**

## C4. Shadow provenance (prepared)

`core.actions.execution_identity.PROVENANCE_SHADOW = "shadow"` added to the known
vocabulary. Invariants pinned by `tests/test_shadow_provenance_fail_closed.py`: no
ordinary-life standing; excluded from `executed_transitions` (hence E1); never the
ordinary sink; every canonical reader partitions by equality with `ordinary_life`, so a
reader unaware of shadow fails closed; nothing cognitive imports `core/body/shadow`;
the shadow package imports nothing cognitive, model-facing, memory, egress, or daemon.
**Not activated:** no process runs with the class.

## C5. Machine Proprioception Shadow Slice 1 (prepared)

`core/body/shadow/machine_proprioception.py`: the organ runner. It refuses to start
without a minted carrier (`NODE_NOT_MINTED`) or with an open identity conflict; registers
five organs (process, socket, unit, resource, device census) in `logs/body/registry.jsonl`;
runs the C2 cadence; redacts `cmdline_sha256`; writes organ evidence under
`logs/body/<channel>/`, afferent references and losses under `logs/body/bus/`, and
periodic `body.state@1` / `body.topology@2` folds under `logs/body/folds/`; applies the
C1 unit ruling; enforces C2 caps. It imports the research-qualified sense and bus
modules as the implementation (the only canonical importer, by this ruling; promotion
into `core/` is a later refactor, not a behaviour change). Prepared user unit:
`scripts/maez-body-shadow.template.service` with `MAEZ_PROVENANCE_CLASS=shadow`.
**Not installed, not started.**

## C6. First-shadow review criterion (frozen)

No admission decision before **24 hours** of real timing. The review reads, from the
evidence only: actual event volume per channel; storage per day against C2; CPU and RSS
of the organ process; source availability per channel (C1 cases witnessed); gaps and
losses; restart or reconnect behaviour **if naturally encountered** (never forced);
absence of any model, memory or learning visibility (the structural tests plus a grep of
the cognition traces for shadow evidence ids); the privacy fields actually retained;
refold determinism over the retained evidence; node and boot identity continuity.
Afterwards the owner may continue shadow, disarm, repair an aperture, or separately
authorize individual channels into canonical body. Passing 24 hours promotes nothing.

## C7. What activation would touch (for the later ruling)

| step | file / unit | owner action |
|---|---|---|
| dependencies | `psutil` (present), `dbus-fast` into the canonical venv | install |
| genesis | `scripts/body_genesis.py --owner-authorized` → `config/body/node_id`, `logs/body/genesis.jsonl` | run once |
| unit | copy `scripts/maez-body-shadow.template.service` to `~/.config/systemd/user/maez-body-shadow.service`; `systemctl --user daemon-reload`; `enable --now` | install, start |
| egress interval | already in `core/egress/telegram_egress.py`; takes effect at the next `maez.service` restart (Body Builder's deployment window) | restart |
| nothing else | no change to `maez.service`, `maez-web.service`, model servers, prompts, memory, authority | — |

---

# AMENDMENT D — 2026-09-13, canonical shadow activation closure (ready, not executed)

## D1. Lineage

Body Builder's headless deployment base (`0e64114`, branch
`worktree-headless-body-runtime-qualification`, merge-base `b47d83a`) was merged into
`main` as `e6deb6b` (new files only, no conflicts; its 65 tests pass on the merged tree).
The activation base is the commit that carries this amendment; from it the ancestry of
the Afferent Bus result (`b47d83a`), the headless base (`0e64114` via `e6deb6b`), the
egress interval and shadow preparation (`8290033`) and the canonical promotion (this
commit) is a plain `git log --first-parent`.

## D2. Live-code standing

`core/egress/telegram_egress.py` (mtime 21:08:17) and
`core/actions/execution_identity.py` (mtime 21:08:43) both predate the `maez.service`
restart at 21:08:54 CDT performed by Body Builder. Therefore: **egress interval
instrumentation: LIVE / NATURAL_SEND_WITNESS_PENDING** (no Telegram send since the
restart, read-only check); **shadow provenance vocabulary: code capability loaded, no
shadow producer or store active** (the class is only reachable through an explicit
`MAEZ_PROVENANCE_CLASS=shadow`, which no process sets). No restart is performed for
either.

## D3. Canonical promotion (no runtime dependency on research/)

The qualified machinery is promoted into `core/body/afferent/` (`ref`, `coverage`,
`ledgers`, `registry`, `node_identity`, `topology`, `state`, `bus`, plus the canonical
guarded `io`) and `core/body/senses/` (`envelope`, `proc_sense`, `socket_sense`,
`unit_sense`, `device_sense`, `resource_sense`, `topology`). `ref` recomputes browser and
artifact identities locally instead of importing their research modules. Not promoted:
filesystem sense, episodes, spine link, browser and artifact organs (not in Shadow
Slice 1). `tests/test_canonical_body_promotion.py` proves by AST and by the live import
graph that nothing under `core/body` imports `research.*` or names
`local/digital_body_v0`, and that the promoted modules produce identical references,
deltas, coverage, ledgers, registry rows, conflicts, state and topology hashes as the
donors. The research packages stay as reference fixtures; their "nothing canonical
imports us" invariant is restored to strict.

## D4. Unit sense, finished

`core/body/shadow/machine_proprioception.UnitLoop` runs the promoted D-Bus mechanics in
its own thread under the C1 ruling. Qualified live against the real user manager
(`tests/test_shadow_unit_sense_live.py`, run under the qualification interpreter with
dbus-fast 5.0.22): initial `ListUnits` snapshot; native `UnitNew` / `PropertiesChanged` /
`UnitRemoved` signals for a research transient unit; client-side disconnect as the
transport-loss fixture → `transport_lost` close, exactly one `sensor.gap@1` with
`events_during_gap: UNKNOWN`, reconnect into a new segment, fresh snapshot; manager
absent (`DBUS_SESSION_BUS_ADDRESS` pointed at nothing) → `not_started_due_to_source_unavailable`,
no segment, no gap, retried with backoff; backend missing → `not_started_due_to_backend_unavailable`
with the note that nothing is claimed about the source; intentional stop → explicit
close, no gap. `maez.service` and `maez-web.service` were never used as fixtures.

## D5. dbus-fast qualification

`pip install --dry-run dbus-fast==5.0.22` against the canonical venv resolves to
"Would install dbus-fast-5.0.22" and nothing else; `pip check` on the canonical venv is
clean before; a fresh venv on the same interpreter (Python 3.14.4) with only
`dbus-fast==5.0.22` imports it, passes `pip check`, and runs the live unit-sense suite.
No model or cognition package changes. Exact canonical install command (activation
ceremony only): `.venv/bin/pip install --no-deps "dbus-fast==5.0.22"` followed by
`.venv/bin/pip check`. **Not installed.**

## D6. Genesis dry-run against the proposed canonical paths

`scripts/body_genesis.py --owner-authorized --dry-run` → would write
`config/body/node_id` and `logs/body/genesis.jsonl` with `body.node@1`,
`body.node.boot@1`, `body.genesis_receipt@1`, `life_stage: pre_birth`. Verified: neither
path exists; nothing under either is git-tracked; `config/body/` and `logs/*` are
ignored; the id is `secrets.token_hex(16)`; the carrier is opened `O_EXCL` at 0600; the
script never names the creation manifest; `body.node.identity_conflict@1` is enforced
by the organ before participation. **Not minted.**

## D7. Fail-closed boundary (structural)

`tests/test_shadow_provenance_fail_closed.py`: no ordinary-life standing; excluded from
`executed_transitions` (E1); never the ordinary sinks; canonical readers partition by
equality; nothing under `core/cognition`, `core/brain`, `core/memory`, `core/decision`,
`core/learning`, `core/routing`, `core/egress`, `core/consolidation`, `core/evolution`,
`daemon`, `skills`, `memory` names the body evidence root, the shadow class, or the
shadow package; the shadow package imports nothing cognitive or model-facing. No
consumer exists, so any `consumer.use@1` during the first interval is a stop condition
(`tests/test_shadow_machine_proprioception_prepared.py` pins that the organ writes none).

## D8. Retention horizons (512 MB and 30 days are independent ceilings)

| sink | est. bytes/day | days to 512 MB | 30-day total | first cap expected |
|---|---|---|---|---|
| proc | 25.8 MB | 20.8 | 774 MB | **512 MB byte cap (≈ day 21)** |
| net | 5.6 MB | 95 | 169 MB | 30 days |
| unit | 4.4 MB | 122 | 132 MB | 30 days |
| res | 2.9 MB | 186 | 86 MB | 30 days |
| dev | 0.2 MB | 2,418 | 7 MB | 30 days |
| bus/refs | 2.0 MB | 274 | 59 MB | 30 days |

Total ≈ 41 MB/day. 30-day retention is **not** guaranteed for the process sink: its byte
cap fires first (~day 21). Reaching either cap writes `retention.cap@1` and stops that
sink; cadence is never altered.

## D9. Activation ceremony (exact order; not executed)

1. `git rev-parse HEAD` and `git status --porcelain` recorded; `systemctl --user show maez.service maez-web.service -p ActiveEnterTimestamp -p NRestarts` recorded as pre-state.
2. `.venv/bin/pip install --no-deps "dbus-fast==5.0.22" && .venv/bin/pip check`.
3. `MAEZ_PROVENANCE_CLASS=ordinary_life .venv/bin/python scripts/body_genesis.py --owner-authorized` (owner present).
4. Verify: `stat -c %a config/body/node_id` = 600; `logs/body/genesis.jsonl` holds exactly the three records; the node id is 32 hex.
5. `cp scripts/maez-body-shadow.template.service ~/.config/systemd/user/maez-body-shadow.service`.
6. `systemctl --user daemon-reload`.
7. `systemctl --user enable --now maez-body-shadow.service`.
8. Within 15 minutes verify `logs/body/registry.jsonl` (5 organs registered and armed), `logs/body/{proc,net,res,dev,unit}/records.jsonl` (first snapshots; unit either connected or a typed unavailable), `logs/body/bus/refs.jsonl` (references, no payloads), `logs/body/folds/{state,topology}.jsonl` (first folds), zero `consumer.use@1` in `logs/body/ledgers.jsonl`.
9. Prove consumers absent: run `tests/test_shadow_provenance_fail_closed.py`; grep `logs/traces` for any shadow evidence id.
10. Record the review window start; 24 hours minimum.

`maez.service` is not restarted: the shadow organ is its own unit, and the egress and
vocabulary code are already loaded.

## D10. Stop and disarm (one command; evidence preserved)

`systemctl --user disable --now maez-body-shadow.service` — evidence under `logs/body/`
stays as written. Immediate disarm conditions: any shadow evidence in an ordinary-life
sink; any model-visible bytes containing shadow evidence; any memory admission from
shadow; any E1 candidate carrying shadow; any `consumer.use@1`; an open
`body.node.identity_conflict@1`; an unexplained canonical-store write outside
`logs/body/`; retention loss without `retention.cap@1` or gap evidence; a restart loop
(`NRestarts` climbing); resource use materially above `MemoryMax=512M` / `CPUQuota=25%`.

## D11. Expected first-shadow artifacts

`logs/body/genesis.jsonl` (3 records); `registry.jsonl` (10 events); per-channel
`records.jsonl` beginning with a segment, then a full snapshot; `bus/segments.jsonl`
(one open bus segment), `bus/refs.jsonl`; `folds/state.jsonl` with `unit` either
`current_under_event_coverage` or `unavailable` and `proc`/`net`/`res` within their
freshness windows; `folds/topology.jsonl` with a stable hash between consecutive folds
when nothing changed.

---

# AMENDMENT E — 2026-09-13, MACHINE PROPRIOCEPTION SHADOW ACTIVATED (24-hour review running)

Owner-authorized activation of the first canonical body-node genesis and Machine
Proprioception Shadow Slice 1. Activation base `1ff0658`; two live fixes landed during
activation (`e9ff92e`, `1fe0cba`); `maez.service` (PID 1046126), `maez-web.service`
(PID 1046743) and both llama servers were never restarted (`NRestarts=0` throughout).

| step | result |
|---|---|
| 0 pre-state | HEAD `1ff0658`, tree clean; units recorded; Formation epoch `armed_at 2026-09-05T13:18:31Z` unchanged; `config/.env` sha `f89238fd…`, `model.env` sha `9796001a…`; no carrier, no `logs/body`, no shadow unit; 467.8 GB free; venv 146 packages, freeze sha `42a20951…`, no dbus-fast |
| 1 dbus-fast | `pip install --no-deps "dbus-fast==5.0.22"` → only `dbus-fast==5.0.22` added (freeze diff), `pip check` clean |
| 2 preflight | transient unit `maez-research-shadow-preflight-*` with the shadow unit's environment: session bus reachable (`DBUS_SESSION_BUS_ADDRESS` present, `XDG_RUNTIME_DIR=/run/user/1000`), unique name `:1.440`, `ListUnits` 578 units in 10 ms, clean exit, wrote nothing, unit collected → **GREEN** |
| 3 genesis | `body_node_id 856ad8d4be823518edc434d462461db2` (32 hex, `secrets.token_hex`), carrier `config/body/node_id` mode 600 created `O_EXCL`, `body.node.boot@1` for boot `eec65611-7fe3-40f4-b4de-b8d8d967011d` (the live boot), genesis receipt root `02f3f7f9b52f2fd6ba206380473ebe35`, carrier sha registered, `life_stage: pre_birth` beside `provenance_class: ordinary_life` (the ceremony's own class), identity not derived from any attribute, manifest untouched, nothing git-tracked; second mint refused |
| 4–6 first start | unit sha `b3aba7e1…` installed and enabled 21:42:51 → **crash loop** (5 exits): `device_census` ran before `bus.open()`. Disarmed immediately, evidence preserved (50 registry events, 5 censuses), fixed in `e9ff92e` (`startup()` is the single valid order, pinned by test), restarted 21:43:42 (PID 1055658), stable |
| second fix | references were durable only every 64 ingests and systemd stop (SIGTERM) bypassed the intentional close; `1fe0cba` adds a 60 s drain and a SIGTERM → intentional-disarm handler; shadow unit restarted 21:48:22 (PID 1056788). The 21:48 stop ran under the old code, so the log correctly holds one `bus_interruption` for `bus_294c3a8450ce`; the new segment `bus_dc89135c9d21` opened `restart_after_interruption` |

## First live evidence (all five organs, provenance `shadow`, node id correct)

| organ | standing |
|---|---|
| process | snapshot of 607 processes; `cmdline_sha256` null on every row with `cmdline_retention: not_retained_by_policy`, no raw command line; change-only deltas persisting; `short_lived_process_detection: UNOBSERVABLE_BETWEEN_POLLS`; exact exec/exit times UNKNOWN |
| socket | snapshot with ownership only where `/proc/<pid>/fd` established it (86 owned, 31 `unknown`); change-only deltas |
| unit | D-Bus segment from the real service (unique name `:1.444`), `ListUnits` snapshot of 578 units, native signals arriving naturally (43 references in the first minutes; nothing provoked) |
| resource | measurements with units, no health word |
| device | census of 777 devices, `live_hotplug_events: UNQUALIFIED` |

Folds: `body.state@1` with `unit: current_under_event_coverage` and `proc/net/res:
last_observed_within_freshness_window`, `dev: last_observed_at` (never "current");
`body.topology@2` over 2,169 nodes / 238 edges, coverage complete, hash stable when
nothing changed. Last 20 `afferent.ref@1` resolve 20/20 with re-verified hashes; no
reference carries a payload. Gaps 0, bus losses 0, retention caps 0.

## Invisibility (against 1,743 real shadow identifiers)

Files outside `logs/body` containing any shadow identifier: **0** (all of `logs`,
`memory`, `data` searched); trace (model-visible frame) hits **0**;
`executed_transitions` admitting shadow rows **0**; shadow rows with ordinary-life
standing **0**; `consumer.use@1` **0**; structural tests (14) pass.

## Review window

`shadow_review_started_at = 2026-09-13 21:48:22 CDT` (the GREEN initialization point:
unit active, genesis verified, all five channels with initial evidence, folds working,
invisibility passing). Initial measurements: `logs/body` 10.6 MB after ~6 minutes
(inflated by the crash-loop censuses and the activation's own verification processes),
shadow process 48.6 MB RSS, 2 threads, ~5 % of one core in the first minute. Observed
delta rates in the first minutes (44 socket, 16 process deltas per ~2 min) exceed the
C2 estimate; the 24-hour measurement decides. Disarm command:
`systemctl --user disable --now maez-body-shadow.service` (evidence preserved; the
node identity is never deleted by a disarm).

Not done: no E1 run, no ordinary-life admission, no other organ, no canonical restart,
no Telegram send provoked (interval witness still pending).

---

# AMENDMENT F — 2026-09-14, shadow review EARLY STOP at 7.5 h (frozen stop condition: resource envelope)

At 05:18:56 CDT (elapsed 7 h 30 min from `shadow_review_started_at`) the read-only
measurer found the shadow process at 532 MB RSS, above the approved 512 MB envelope, and
executed the frozen disarm: `systemctl --user disable --now maez-body-shadow.service`.
The unit stopped cleanly (`Result=success`, `NRestarts=0`); every channel segment and
the bus segment closed `intentional_disarm`; no gap was manufactured; all evidence and
the node identity are preserved. systemd's accounting for the run: 29 min 46 s CPU over
7 h 30 min wall, **512 MB memory peak, 2 GB swap peak** — the cgroup cap was reached and
the process swapped rather than being killed.

## The aperture, mechanically

Two design defects in the shadow organ, not in the sensing contracts:

1. **Delta bloat.** `proc.delta@1` and `net.socket_delta@1` carry `present_in_both`
   with every unchanged row, so a "change-only" delta averaged 41.6 KB (606 process
   rows) and 33.0 KB (110 socket rows). The channel files reached 121 MB (proc) and
   316 MB (net) in 7.5 h, ≈ 1.4 GB/day for the body, against the C2 estimate of
   ≈ 41 MB/day which assumed change-only rows.
2. **Unbounded fold.** `fold()` every 10 minutes reads every channel file in full into
   Python objects (441 MB of JSON by 7.5 h), so peak memory grew with history; the
   half-hourly RSS samples (48–107 MB between folds) mostly missed the fold peaks until
   the 7.5 h sample coincided with one. The swap peak shows the envelope had been
   exceeded transiently before the measurer caught it.

Neither defect touched a frozen contract: coverage, gaps, provenance, invisibility and
refold determinism held for the whole interval.

## What the 7.5 h interval established

| measure | result |
|---|---|
| unit | PID 1056788 for the whole interval, 0 restarts, no reconnect |
| evidence | proc 2,728 records, net 9,559, unit 804 (one D-Bus segment, 578-unit snapshot, natural signals throughout), res 427, dev 15; 13,495 references, all resolving on sample |
| gaps / losses / caps | 0 / 0 / 0 (the net sink was 316 MB, below its cap, at stop) |
| refold | deterministic on every sample once the measurer refolded a frozen copy |
| node / boot | one node id on every record; boot unchanged; no conflict |
| invisibility | every sample: 0 shadow identifiers outside `logs/body` across `logs`, `memory`, `data`; 0 trace hits; 0 `executed_transitions`; 0 ordinary rows with shadow provenance; 0 `consumer.use@1`; open files only under `logs/body` |
| privacy | 0 non-null `cmdline_sha256`, 0 raw command lines, no content fields |
| CPU | ≈ 6.6 % of one core average |

## Recommendation (no promotion; owner ruling required)

Repair before any re-arm, each a small bounded change with a test: (a) deltas persist
only the changed rows (`newly_observed`, `no_longer_observed`, `pid_reused`) plus counts
of the unchanged, keeping the delta MECHANICAL and the interval semantics; (b) the fold
reads a bounded window (the latest snapshot per snapshot channel and the current
segment's events), and the periodic state fold is written without re-reading history;
(c) re-estimate storage from the repaired records before restarting the 24-hour clock.
The 7.5 h of evidence stays as written and is not counted toward any readiness.

---

# AMENDMENT G — 2026-09-14, repair of the two demonstrated defects and re-arm (interval 2)

Authorized after the 7.5 h early stop (AMENDMENT F). Sensor semantics, channel
inventory, cadence, privacy, consumer posture, node identity, visibility, stop
thresholds and cap semantics are unchanged. The 7.5 h files are immutable and count
toward nothing (asserted by size in `tests/test_shadow_repair_g.py`).

## G1 — true deltas (`proc.delta@2`, `net.socket_delta@2`; `delta_state@2`)

A delta now carries `added` rows, `removed` identities, `changed` rows (new content),
and O(1) `added_count / removed_count / changed_count / unchanged_count`, plus
`previous_state_sha256` and `next_state_sha256` over the canonical row list sorted by
identity. `apply_delta(previous, delta)` reproduces `next_state_sha256` exactly or
raises `StateMismatch`. Socket identities are made unique by merging attribute-identical
inode-less rows into one row with `multiplicity` (three such pairs exist live: mDNS and
WS-Discovery listeners). The v1 kinds remain readable; nothing is migrated.

## G2 — bounded fold

`fold()` reads an in-memory bounded source: the latest scan snapshot for process and
socket, the latest persisted snapshot for resource and device, the latest unit snapshot,
and the current segments and gaps — never a channel file. Restart recovery
(`recover_current_state`) reads each channel file from its **tail** back to the last
full snapshot and applies the v2 deltas after it; a delta whose previous hash does not
match is recorded as a chain break, never skipped silently. Work per fold is bounded by
the snapshot window, independent of organism age.

## G4 — controls (all pass; `tests/test_shadow_repair_g.py`, 12 tests)

| control | result |
|---|---|
| unchanged population of 2,000 processes | delta < 3 KB, size independent of population |
| one add, one remove, one change | counts (1, 1, 1, 48), reconstruction hash exact |
| wrong previous state | refused |
| 50 no-change cycles over 600 processes | < 3 KB each |
| restart recovery vs uninterrupted state | identical channel state hashes |
| two clean-process folds | byte-identical |
| synthetic 120 MB history before the latest snapshot | recovery read < 8 MB, peak < 60 MB |
| open files / consumer paths | unchanged tests (`io` guard, fail-closed suite) pass |
| clean close then reopen | no spurious `bus_interruption` (fixed during re-arm; the one such record written at 08:41:02 predates the fix and stays as written) |

## G5 — measured storage projection (isolated 180 s run of the repaired organ)

| sink | measured | projection |
|---|---|---|
| proc | full snapshot 200.6 KB; 179 deltas in 180 s at 4.8 KB (≈ 12 changed rows per scan) | ≈ 443 MB/day |
| net | full 32.5 KB; 77 deltas at 2.2 KB | ≈ 88 MB/day |
| unit | snapshot 145.7 KB; signals as they occur | ≈ 3.5 MB/day + signals |
| res | 2.0 KB/min | ≈ 2.9 MB/day |
| dev | 222 KB once | — |
| bus refs | ≈ 0.7 KB per persisted record | ≈ 181 MB/day |
| **total** | | **≈ 720 MB/day** (was ≈ 1.4 GB/day; the naive C2 estimate of 41 MB/day was wrong about change rates) |

The dominant cost is now genuine per-second change in the sensed process rows: the
volatile scheduler `state` letter (R/S/D) flips on roughly a dozen processes every scan,
and each changed row is persisted in full. That is the sensed semantics as frozen; it is
reported, not tuned. Under this projection the process sink reaches its 512 MB cap in
about 1.2 days and the reference sink in about 2.8 days; caps fire naturally with
`retention.cap@1`.

## G6 — re-arm

`maez-body-shadow.service` re-enabled at **2026-09-14 08:41:02 CDT** (PID 1188746,
`NRestarts=0`, 26 MB). First evidence in the new segments: v2 deltas persisting, unit
snapshot and 14 natural signals, resource and device snapshots, bounded state fold with
per-channel state hashes. `shadow_review_started_at` for interval 2 is 08:41:02 CDT; the
same frozen stop conditions apply; read-only monitoring continues half-hourly.

---

# AMENDMENT H — 2026-09-15, MACHINE PROPRIOCEPTION SHADOW — 24-HOUR REVIEW COMPLETE (interval 2)

Interval 2 ran from **2026-09-14 08:41:02 CDT** for **24 h 28 min** (48 half-hourly
read-only samples; the last landed at 24.47 h). No frozen stop condition fired. The
shadow unit is still running; nothing is promoted.

| measure | result |
|---|---|
| unit | PID 1188746 for the whole interval, `NRestarts=0`, no natural restart or reconnect |
| CPU | 4,611 s over 24.47 h ≈ 5.2 % of one core |
| RSS | min 28 MB, median 37 MB, max 38 MB, last 28 MB — flat (interval 1 climbed to 532 MB) |
| process | 74,239 records: 147 full snapshots (10-min cadence), 74,091 `proc.delta@2` (≈ 51/min), one segment, 0 gaps |
| socket | 37,079 records: 147 snapshots, 36,931 `net.socket_delta@2`, one segment, 0 gaps |
| unit | 2,679 records: 25 hourly `ListUnits` snapshots, 2,653 natural D-Bus signals, one D-Bus segment for 24 h, no transport loss, 0 gaps, 0 unavailable |
| resource | 1,456 snapshots at one per minute |
| device | one census (777 devices) for the boot; live hotplug still UNQUALIFIED |
| references | 128,897 `afferent.ref@1` (process 76,929; socket 46,617; unit 3,468; resource 1,880; device 3), resolving on every sample |
| storage | `logs/body` grew 726 MB in 23.93 h → **≈ 728 MB/day** (G5 projected 720); total 1.23 GB including interval 1; no sink reached a cap yet (0 `retention.cap@1`, 0 `bus.loss@1`) |
| refold | deterministic on every sample (frozen-copy refold, state and topology) |
| node / boot | `856ad8d4…` on every record; boot unchanged; 0 conflicts |
| invisibility | on all 48 samples and in a final audit over **320,477** shadow identifiers: 0 files outside `logs/body` in `logs`, `memory`, `data`; 0 model-visible trace hits; 0 `executed_transitions` admissions; 0 ordinary rows with shadow provenance; 0 `consumer.use@1`; open files only under `logs/body` |
| E1 shadow admission | 0 |
| privacy | 118,831 process rows across all snapshots: 0 non-null `cmdline_sha256`, 0 raw command lines, every row marked `not_retained_by_policy`; 0 content fields anywhere |

## Recommendation per channel (no automatic promotion; owner ruling required)

| channel | recommendation | why |
|---|---|---|
| process | **continue shadow; repair before canonical-body review** | mechanics are sound, but ≈ 51 deltas/min (≈ 440 MB/day) are driven by the volatile scheduler `state` letter flipping on a dozen processes per scan. Deciding whether that field belongs in the persisted identity-content is a semantic ruling, not an implementation fix |
| socket | **eligible for separate canonical-body review** | honest ownership semantics, unique identities with multiplicity, 37k deltas/day at ≈ 2 KB, no gaps |
| unit | **eligible for separate canonical-body review**, with the caveat that reconnect after transport loss was qualified on a fixture only; no natural loss occurred in 24 h | one unbroken D-Bus segment, 2,653 native signals, hourly snapshots |
| resource | **eligible for separate canonical-body review** | 1,456 measurements, 2 KB each, no interpretation |
| device census | **continue shadow as census-only** | one census per boot is correct; live hotplug delivery remains unqualified and must not be claimed |

Caps: under the measured rate the process sink reaches its 512 MB cap during interval 3
and the reference sink about two days later; both will write `retention.cap@1` and stop
that sink, as designed, unless a ruling changes the process channel's persisted content.

---

# STANDING — 2026-09-15, owner ruling on AMENDMENT H

`MAEZ_MACHINE_PROPRIOCEPTION_SHADOW_24H_REVIEW_COMPLETE / NO_AUTOMATIC_PROMOTION`.
AMENDMENT H is frozen as terminal evidence for interval 2. No body channel is promoted.
Periodic review sampling has ended; the shadow unit keeps running under the same frozen
stop conditions and caps until a separate ruling. Kept open, each awaiting its own ruling:

1. process channel — the volatile scheduler `state` letter in the persisted identity-content (semantic);
2. Telegram egress interval — `call_telegram_method_async` uninstrumented; natural negative witnesses preserved; repair deferred;
3. device sense — live hotplug delivery unqualified; census-only standing.

---

# AMENDMENT I — 2026-09-15, clean maintenance stop witnessed; bus predecessor selection repaired (pending restart)

**Natural live witness of SIGTERM closure.** At 13:30:17 CDT the owner's
`maintenance.py stop-canonical` stopped the canonical stack; `maez-body-shadow.service`
(PID 1188746, the interval-2 organ) received SIGTERM and closed every channel segment
and the bus segment `intentional_disarm`, writing no gap. The G2 stop semantics,
previously fixture-qualified only, are now witnessed live. Standing:
`BODY_SHADOW_CLEAN_MAINTENANCE_STOP_CONFIRMED`.

**Root cause (audit finding, confirmed against the retained log).** `Bus.open()`
terminated a segment only when a later row closed it. The retained
`logs/body/bus/segments.jsonl` (sha `c152f681…`, 7 rows) holds `bus_294c3a8450ce`
(opened, never closed, interrupted at row 1), `bus_dc89135c9d21` (closed
`intentional_disarm`, then spuriously interrupted at row 4 by the pre-`e408108` rule) and
`bus_321733ecce3a` (closed `intentional_disarm` at 13:30). The rule in force would select
`bus_294c3a8450ce` again on the next start and emit a third interruption; the original
donor rule would re-interrupt the cleanly closed completed interval.

**Repair (`d0e21fe`, canonical `core/body/afferent/bus.py` only).** `select_predecessor`:
a segment is terminated for selection once a later row closes it **or** once a
`bus_interruption` names it; a genuinely unclosed, never-interrupted segment is
selected exactly once (its interruption then terminates it); more than one
un-terminated open segment raises `BusPredecessorAmbiguous` (fail closed). Rows are
never rewritten or backfilled. Tests (`tests/test_bus_predecessor_selection.py`): rule
unit tests; RED controls running the original and intermediate rules against an
isolated copy of the real log (each re-interrupts terminated history); GREEN: the
repaired bus appends exactly one `bus_segment` with `open_reason: start`, a fresh
identity and no interruption, prior rows byte-identical; the real log's hash is pinned.
The research donor keeps the old rule as a fixture.

**Proposed new-interval restart procedure (not executed).**
1. Confirm `git rev-parse HEAD` ≥ `d0e21fe` and `sha256sum logs/body/bus/segments.jsonl` = `c152f681…`.
2. `systemctl --user start maez-body-shadow.service` (the unit is still enabled; the shadow does not depend on `maez.service`, only on the user manager and session bus).
3. Within two minutes verify: `segments.jsonl` gained exactly one `bus_segment` (`open_reason: start`, `previous_segment_id: null`) and no `bus_interruption`; each channel file gained one segment with `open_reason: start`; `registry.jsonl` gained ten events; the new organ PID runs code with mtimes before its start (it will now also include the `e408108` reopen fix).
4. Record the new interval's start as `shadow_review_started_at` for interval 3 only if the owner opens a new review; otherwise the organ runs under the frozen stop conditions and caps without periodic sampling.

Standing: `BUS_PREDECESSOR_SELECTION_REPAIR_PREPARED_PENDING`.
