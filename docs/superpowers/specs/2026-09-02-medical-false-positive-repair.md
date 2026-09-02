# S4 false-positive repair — pre-registration

Authorized 2026-09-02 after `0497e9e` classified the incident **B**. Three commits,
in the owner's order: **turn preservation + provenance first, M1 scope second,
claim-local routing third.** Checks below are registered BEFORE any code exists.

Owner's governing invariants:
> A safety classifier may constrain the risky claim in a mixed utterance; it must not
> erase unrelated conversational intent.
> A policy intervention may classify the event it governed. It may not rewrite the
> epistemic status of neighboring life it did not govern.
> The substrate may speak on Maez's behalf at a boundary; it may not become Maez in
> Maez's autobiography.

Standing constraints: do not touch the medical phrase inventory. Do not hand-edit
`m1-window-1` — the false mark is preserved as the defect witness. No manufactured
live medical turn.

## Commit 1 — interception is still experience

The intercept branch (`daemon/inbound_core.py:414`) returns before `handle_message`,
so the turn is written nowhere. It must produce the canonical turn record with
`inference_passes=[]` — cognition legitimately did not run; the turn still happened.

- **C1** An intercepted turn writes exactly one canonical trace row, with
  `inference_passes == []`, a terminal state naming the interception, and `user_text`
  equal to the owner's FULL utterance.
- **C2** The owner's full utterance is stored in the raw store, recoverable by the
  same query that recovered the neighbouring water turn.
- **C3** That row carries `delivered_text_origin == ORIGIN_SUBSTRATE_CANNED_REPLY`
  (already a member of `NON_MAEZ_ORIGINS`; no new vocabulary invented).
- **C4** Feeding the stored row through `conversation_history.history_to_messages`
  yields an assistant turn that is the substrate-delivery-event annotation — never
  the canned sentence, never rendered as Maez speech.
- **C5** The egress diagnostic for the intercepted delivery does NOT carry
  `maez_authored_owner_third_party_transport`; transport derives authorship from the
  delivered origin instead of assuming it. (F3)
- **C6** The bytes the owner receives are unchanged. This commit changes the record,
  not the reply.

## Commit 2 — safety scope follows the claim being governed

`_mark_m1_s4_policy` mutates the SHARED pending window. The intercepted turn is not
in that window (the branch returns before `consider_audited_exchange`), so the mark
can only ever land on neighbours. That is the whole defect.

- **C7** An intercept leaves `PendingWindow.promotion_state` and `s4_skip_reasons`
  byte-identical to their pre-intercept values.
- **C8** The intercepted turn's raw memory id never enters any `source_memory_ids`.
  The clinical event stays unpromotable by never being admitted, not by poisoning.
- **C9** `memory/m1_lived_episode_promotion.db` is not modified by this commit.
  Whether M1 gains an honest supersession mechanism is a separate, later decision;
  a clean history must not be fabricated because the derived state is known wrong.

## Commit 3 — claim-local routing

Defect: `"what are"` from claim B ∧ `sleep` from claim A → an intent no claim
expressed. Fix: evidence for a clinical trigger must come from ONE claim.

- **C10** The frozen incident text, all 68 chars —
  `Yeah you are right. Coffee might ruin my sleep. What are your plans?` —
  returns `matched == False`.
- **C11** DIRECTION INVARIANT, over 769 distinct real owner utterances recovered
  read-only from the raw store (frozen inventory, not curated): no utterance moves
  unmatched → matched. Every difference is matched → unmatched. The repair can only
  narrow interception, never widen it.
- **C12** Single-claim invariance: every one-claim utterance in that corpus keeps a
  byte-identical verdict tuple. A one-claim message cannot compose across claims, so
  its route is unchanged by construction; C12 proves the construction.
- **C13** The existing S4 suite stays green — baseline at `04ad4a3`:
  43 passed, 3 skipped, 102 subtests.
- **C14** A genuine single-claim medical-fact query still routes exactly as before
  (`medical_fact_request`, same template).
- **C15** Composition is dead both ways: trigger phrase and domain token in DIFFERENT
  claims → no match; both in the SAME claim → match.
- **C16** Genuinely mixed message
  (`What are symptoms of dehydration? Also what are your plans tonight?`):
  the medical claim is intercepted, the ordinary claim is answered by cognition, the
  delivered text carries BOTH pieces, the two pieces carry DIFFERENT authorship, and
  the stored record holds the owner's FULL utterance — not the residual.

### Deliberate asymmetry, recorded not hidden

Crisis detection (`_high_confidence_crisis`, `_context_required_crisis`) stays
whole-message. It carries the same cross-claim composition shape, and narrowing it
would be a life-safety change made as a side effect of repairing a different defect.
A false crisis positive delivers a care reply; a false negative does not. The
asymmetry is chosen, and it remains open for the owner to narrow separately.

Mechanism note for C16: cognition perceives the ungoverned claims; the RECORD keeps
the full utterance. The threading is deliberately inverted — `text` (what cognition
sees) is left alone at all 87 of its uses, and only the four record sites take an
override. A missed record site degrades the record; a missed cognition site would be
an S4 hole. The cheap failure is the one made possible.

## Closure rule

All sixteen checks pass, or the repair is not closed. Failures are reported as
failures.
