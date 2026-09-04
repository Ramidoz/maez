# Speaker-Atomic Turn Storage — PRE-REGISTRATION (forward only)

**Status: NOT IMPLEMENTED.** Candidate Delivery remains **OFF**. No code written.
Frozen before the mechanism exists so the gates cannot be fitted to the result.

Companion to `2026-09-04-speaker-segment-provenance-PREREGISTRATION.md`. That amendment
taught the **reader** to refuse an unproved boundary. This one is about the **writer**:
stop destroying the boundary in the first place.

> A container records that voices co-occurred. It does not make their epistemic
> identities interchangeable.

---

## 0. Why the reader was not enough

`segment_envelope` verifies three legs — exact owner bytes/hash, exact reply bytes/hash,
and a deterministic projection reproducing the parent. **Zero historical rows can supply
them**, because `decide_turn_storage`'s ordinary branch stores one string,
`f"the owner ({source}): {text}\nMaez: {reply}"`, and persists no per-speaker hash. The
boundary is destroyed at creation, so the reader is permanently correct and permanently
uninformative for history.

The fix is forward. **History is not migrated.**

---

## 1. Invariants (owner-specified, binding)

| | invariant |
|---|---|
| **T1** | **Separate bytes at creation.** Owner bytes and Maez bytes are preserved as distinct records at write time, each with its own exact content and content hash. |
| **T2** | **Stable segment occurrence identity.** Every segment carries a durable identity that is stable across reads and distinct for identical text in different turns. |
| **T3** | **Structural parent turn identity.** Each segment names the turn event it belongs to, minted at the event, never reconstructed. |
| **T4** | **Actual producer provenance per segment.** Each segment carries the provenance and trust of *its own* producer, not the turn's. |
| **T5** | **External evidence ancestry retained separately.** Where a reply was informed by external material, that ancestry is its own record. It is neither folded into the reply's provenance nor allowed to restate the reply as external evidence. |
| **T6** | **No inference from text.** Segments come from the producer's own structures — the inbound message object, the generated output string — never from parsing a combined record, a speaker prefix, similarity, or a model. |
| **T7** | **No historical migration or backfill.** Existing durable rows and ancestry records are untouched. This changes only turns written after activation. |

---

## 2. Two consequences that are part of the design

**The container keeps existing.** S1 of the companion amendment makes
`telegram_exchange` the immutable historical **and selection** container, and D12 requires
selection to stay byte-identical. So this is a **dual write**: the combined row continues
to be written exactly as today, and the segments are *additional* linked records. Replacing
the combined row would change what retrieval selects, which this milestone may not do.

**The parent projection hash must be persisted.** Leg 3 is unverifiable unless the writer
records `parent_projection_sha256` — the sha256 of the ordered concatenation of the segment
bytes — alongside the segments. Without it the reader still refuses, and the milestone
buys nothing.

---

## 3. The open question this milestone must NOT answer by default

`decide_turn_storage`'s existing two-record branch is structurally right and
**semantically narrow**: it stamps the reply `self_web_claim` / `untrusted` because that
branch fires only for web-grounded turns. **Those semantics are not automatically valid for
an ordinary reply.**

An ordinary Maez reply is neither a web claim nor `lived` owner evidence. Recorded as open,
for an owner ruling before implementation:

| question | wrong answers, and why |
|---|---|
| what is an ordinary reply's `provenance_source`? | `self_web_claim` — false, no web material was involved. `user_utterance` — false, and the exact defect being repaired. |
| what is an ordinary reply's `trust_tier`? | `lived` — would re-grant grounding to self-authored text through the new path. `untrusted` — imports a web-claim judgment onto ordinary speech. |
| does the owner segment keep `user_utterance` / `lived`? | probably yes, but it is a ruling, not an inference. |

**T-G0, blocking:** implementation may not begin until those values are ruled. A default
chosen by the builder is exactly the substrate deciding on Maez's behalf.

---

## 4. Gates — frozen before implementation

| gate | check | falsified by |
|---|---|---|
| **T-G0** | ordinary-reply provenance and trust values are owner-ruled and recorded before code | any value chosen by the builder |
| **T-G1** | a written turn yields ≥ 2 segment records whose bytes are byte-exact slices of the producers' own outputs, each with a matching `content_sha256` | any segment whose bytes were obtained by parsing a combined string |
| **T-G2** | segment identity = sha256(parent ‖ position ‖ content_sha256); identical reply text in two turns yields two identities; re-reading yields the same identity | collision across turns, or instability across reads |
| **T-G3** | every segment names a parent turn identity minted at the turn event; no segment carries a reconstructed or back-filled parent | a parent id derived after the fact |
| **T-G4** | owner and reply segments carry **different** `provenance_source`/`trust_tier` values reflecting their own producers | both segments sharing the turn's stamp |
| **T-G5** | a web-informed reply's external ancestry is a **separate** record; the reply segment's own provenance does not name it as evidence | external ancestry folded into the reply's provenance |
| **T-G6** | AST audit of the writer: no `.split(`, `.partition(`, speaker-prefix constant, regex, similarity or model call is used to obtain a segment boundary | any boundary derived from text |
| **T-G7** | `parent_projection_sha256` is persisted, and feeding the stored segments to `segment_envelope` returns `segment_coverage="structural"` with one record per voice | the reader still returning `unknown` for a newly written turn |
| **T-G8** | **D12 unchanged.** The combined row is still written and selection replay is byte-identical (`SELECTION_SHA256` / `FULL_SHA256` from the companion result) | any change to selected candidates or order |
| **T-G9** | zero historical rows read, altered, or created; row counts for every pre-activation artifact unchanged | any write outside the new turn path |

---

## 5. Prospective prediction

After activation, for turns written from that moment:

- every new `telegram_exchange` turn produces the combined row **plus** ≥ 2 segment records;
- `segment_envelope` over those segments returns `segment_coverage="structural"`, and a
  delivered candidate for such a turn carries `len(segments) >= 2` with
  `whole_row_standing_permitted=False`;
- the owner segment may be ancestry-root eligible; the reply segment is **never** grounded
  evidence;
- pre-activation rows continue to return `mixed_authorship` / `unknown` **forever**, and
  their count does not change;
- D12 replay stays byte-identical.

Falsified if any of these fails.

---

## 6. Not in scope

- **No broadening of `decide_turn_storage` yet** — blocked on T-G0.
- **No migration, no backfill, no re-stamping** of historical rows.
- **No change to selection.**
- **No Candidate Delivery activation.** That remains a separate owner decision.
- **No repair of the 816** rootable mixed containers. They stay `unknown`; that is the
  honest state, and it is permanent.

---

# Amendment 1 — T-G0 RULED, 2026-09-04

Supersedes §3. **Still NOT IMPLEMENTED.** Candidate Delivery still **OFF**.

## The ruling

> Ordinary finalized Maez replies may receive **mechanically established Maez authorship.
> That is provenance, not a behavioral judgment.**

So the writer preserves:

| segment | as |
|---|---|
| owner bytes | an **owner-authored** occurrence |
| finalized Maez reply bytes | a **Maez / model-output-authored** occurrence |
| the turn | structural parent turn identity **and** projection hash |
| external / tool evidence | **ancestry of the Maez segment**, never its authorship |

**Ordinary replies are never stamped `self_web_claim`.**

## The canonical value already exists

No new provenance value is needed. [`delivered_origin.py:53`](core/cognition/delivered_origin.py#L53)
defines `ORIGIN_MODEL_OUTPUT = "model_output"` in a module whose stated subject is *"Who
authored the text the owner actually saw."* It is already persisted on turns as
`delivered_text_origin`, and it already distinguishes Maez's output from substrate-authored
deliveries:

```
model_output                     · model_rewritten
substrate_error_fallback         · substrate_canned_reply
substrate_guard_replacement      · substrate_role_violation      · unknown
```

**T4 therefore reads: the Maez segment's `provenance_source` is the value
`delivered_origin` already computed for that delivery.** That is what makes the authorship
*mechanically established* rather than assumed — and it carries the 2026-08-30 lesson
forward: a substrate fallback that reached the owner under Maez's name must not be recorded
as Maez-authored, because it was not.

## The separation that must survive

> A Maez reply being a **lived occurrence** must never imply its proposition is
> **independently grounded**.

Already structurally enforced, and asserted by the implemented delivery: grounding requires
`content_authorship ∈ {owner, external}`, so a self-authored segment is ungrounded **at any
trust tier** — the enforcement point is authorship, not the tier. So the writer may honestly
record that the reply happened without that record ever becoming evidence for what it said.

And `model_output ∉ {user_utterance, external_web, tool_observation}`, so a Maez segment is
never a causal root either. Both refusals hold without a behavioural judgment about the
reply.

## Added gates

| gate | check | falsified by |
|---|---|---|
| **T-G0** | **RULED** — values fixed above; implementation unblocked | a value chosen outside this ruling |
| **T-G10** | only deliveries classified `model_output` (or `model_rewritten`) receive Maez authorship; substrate-authored deliveries carry their own origin value | a substrate fallback segment stamped as Maez-authored |
| **T-G11** | `self_web_claim` never appears on an ordinary reply segment | one occurrence on a non-web-grounded turn |
| **T-G12** | a Maez-authored segment returns `is_independently_grounded_evidence=False` at every trust tier, and `may_be_causal_root=False` | either True for a `model_output` segment |
| **T-G13** | a web-informed reply's external material appears as an **ancestry edge** of the reply segment; the reply's own `provenance_source` stays `model_output` | external material written as the reply's provenance |

## Prediction, restated

After activation, for turns written from that moment:

- each new turn writes the combined row **plus** an owner segment (`user_utterance`) and a
  reply segment (`model_output`, or the substrate origin value where the delivery was not
  Maez's);
- `segment_envelope` over those segments returns `segment_coverage="structural"`;
- the owner segment may be `may_be_causal_root=True`; the reply segment is **never** a
  causal root and **never** independently grounded evidence;
- no reply segment carries `self_web_claim` unless the delivery genuinely was one;
- pre-activation rows stay `mixed_authorship` / `unknown` **forever**;
- D12 digests `0fb7f896…` / `27336f82…` unchanged.
