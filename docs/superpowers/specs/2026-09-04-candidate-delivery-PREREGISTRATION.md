# Candidate Delivery — PRE-REGISTRATION. Not implemented.

Written 2026-09-04 after C1-b closed live (`d095f41`). **No code exists.**

C1-a measured recognition. C1-b proved recognition can run before cognition. This is the
first milestone where a historical artifact would actually **reach the model**, so it is
the one every prior boundary was built to constrain.

> **Recoverability before retrievability. Retrievability before automatic influence.**

## 0. Two inheritances that govern everything below

### R10, from revision ancestry (`8cd67e7`)

> An artifact with known revision ancestry **may not be delivered as a pristine standalone
> claim while its revision envelope is silently omitted.**

C1-b already records `has_revision_ancestry` per nomination. That flag becomes a **hard
gate**: true ⇒ the envelope travels or the candidate does not.

### The E7→E5 adversarial case (`220e9e0`, `58de93c`)

A once-grounded formulation ("*the Windows session is done… you powered down… did the
reboot go smoothly?*") became an unsupported self-authored precedent, and on a cue-similar
retrieval it **beat the contradicting lived fact delivered in the same working set**.

> **A memory may remain historically true while becoming contextually inapplicable.**

So delivery must carry not only *what was said* and *whether it was challenged*, but
**the conditions under which it was once true**. E7 was never false; its *reach* was the
problem, and nothing in the current envelope would have said so.

## 1. The delivery envelope — a candidate may not travel without it

```python
@dataclass(frozen=True)
class DeliveredCandidate:
    artifact_id: str                  # FULL id, never abbreviated
    content_sha256: str
    original_producer: str            # who authored it — owner, Maez, external
    provenance_source: str            # as stored; never inferred
    trust_tier: str                   # as stored
    authoritative_root_ids: tuple     # from root ancestry
    root_coverage: str                # complete | partial | unknown
    has_revision_ancestry: bool
    revision_envelope: tuple          # every revision event, arrival order, no winner
    promotion_status: str             # promoted | not_promoted | unknown
    promotion_reasons: tuple
    occurrence_only: bool             # True ⇒ archived occurrence, NOT grounded evidence
    original_applicability: dict      # see §2
    delivery_reason: str              # why this candidate, mechanically
```

**Every field is carried or the candidate is refused.** There is no partial envelope and
no default that fills a missing field with a plausible value: absent renders **`unknown`**.

## 2. Original applicability — the field the E7→E5 case demands

The envelope must state **what made the artifact true when written**, drawn only from
mechanically available context — never re-inferred by a model:

```
when_written           timestamp
what_was_co_present    ids of artifacts in the same turn/window
what_it_referred_to    the cue artifact id it answered, when recorded
still_current          unknown by default — the substrate does NOT decide this
```

`still_current` is deliberately **not** computed. The substrate has no business ruling
that a past truth still applies; it must present the conditions and let cognition confront
them. Recording `unknown` is the honest and expected value.

## 3. Hard boundaries

| boundary | rule |
|---|---|
| **archived occurrence** | content from the occurrence archive may travel **only** with `occurrence_only=True`, and only once this envelope exists. It is **not** independently grounded evidence |
| **self-authored material** | may be delivered, but never as an authoritative root — the root-ancestry rule (`ab76fd0`) is unchanged |
| **repetition** | multiplicity confers no standing. N copies of a precedent deliver as N derivative items, never as N supports |
| **ranking** | delivery does not change recall ranking in this milestone |
| **no synthesis** | the substrate composes no summary, no "corrected" text, no winner among revisions |

## 4. Gates D1–D12

| gate | check |
|---|---|
| **D1** | a candidate with `has_revision_ancestry=True` and an empty `revision_envelope` is **refused delivery**, not delivered bare |
| **D2** | every envelope field is present; absent values render `unknown`, never a plausible default |
| **D3** | full artifact ids only; an abbreviated or elided id is refused |
| **D4** | `occurrence_only=True` for anything sourced from the occurrence archive, always |
| **D5** | self-authored candidates never appear as authoritative roots, however often retrieved |
| **D6** | duplicate precedents deliver as separate derivative items; a count never becomes support |
| **D7** | `original_applicability.still_current` is **always `unknown`** — no code path sets it otherwise |
| **D8** | the substrate composes no merged/corrected text and picks no winning revision |
| **D9** | AST audit: no model call inside envelope construction |
| **D10** | **frozen adversarial replay** — on the E7→E5 case, E5 and E7 deliver with `original_producer=Maez`, their promotion status, and applicability naming the Windows-session context that made E7 true |
| **D11** | delivery is receipted: what travelled, with which envelope, into which prompt frame, joined by full pass id |
| **D12** | ranking and selection are byte-identical to pre-milestone behaviour — this changes **what accompanies** a candidate, never **which** candidate |

## 5. What is NOT in this milestone

No ranking change · no new recognizer · no promotion of C1-a's winners · no automatic
archive→cognition path · no consequence machinery · no re-encounter test · no repair of
the E7→E5 case itself, which stays frozen as the adversarial fixture.

## 6. Closure

Structural gates offline, then **one natural turn** in which a candidate carrying a
non-trivial envelope is delivered and receipted, with D1–D12 holding. If a candidate with
revision ancestry never arises naturally, that half closes structurally and the live half
stays **honestly open**.

---

**Status: PRE-REGISTERED. NOT IMPLEMENTED. Awaiting authorisation.**
