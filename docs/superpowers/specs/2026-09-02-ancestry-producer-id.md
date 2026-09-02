# Cognitive Ancestry — producer identity — pre-registration

Authorized 2026-09-02 after the `owner_reply` producer classification (`7e7f142`)
showed five distinct cognitive stages collapsing under one gateway label, separable
only by sampling fingerprint and byte-exact system-prompt length.

## Why this precedes the temporal transport

> `purpose` is a gateway scheduling label, not cognitive anatomy.

Without producer identity, the temporal witness would have to prove *which*
`owner_reply` pass received the packet by forensic inference — the same archaeology the
census just had to do. Ancestry must be able to say what computation happened.

## Claim

> Every gateway-governed inference pass carries a stable, producer-supplied
> `producer_id` naming the cognitive stage that generated it.

## Checks

- **A1** `producer_id` is supplied **at the call site**, never derived from sampling,
  token limits, prompt length, line numbers, or stack inspection.
- **A2** every gateway-governed call site (29 across 13 modules) declares a nonempty
  producer id — enforced structurally, not by grep of a curated list.
- **A3** ids are stable strings of the form `<module>.<stage>`, e.g.
  `brain_loop.tool_planner`, `card_reply_classifier.pending_card_intent`,
  `audit.self_claim`, `focused_cognition.synthesis`.
- **A4** `purpose` is unchanged in name, value and scheduling effect. `priority_of`
  behaviour is byte-identical.
- **A5** zero model-visible change: `producer_id` never enters any message, prompt or
  wire payload. Prompt hashes for an unchanged turn are unchanged.
- **A6** the turn trace's `inference_passes` and the canonical sink
  (`logs/inference_passes.jsonl`) carry the same `producer_id` for the same pass.
- **A7** a pass whose producer did not declare an id records `producer_id: ""` and is
  visibly unattributed — never guessed, never back-filled from a fingerprint.
- **A8** known direct-HTTP bypasses stay outside the claim; `KNOWN_BYPASSES` is
  unchanged and `coverage_scope` stays `gateway_governed`.
- **A9 — LIVE.** On the first natural owner turn after activation, the recorded passes
  attribute `brain_loop.tool_planner` and `focused_cognition.synthesis` by id, with no
  fingerprint reasoning required.

## Mechanism

`with_purpose(purpose)` gains an optional `producer=` argument and a parallel
contextvar. One edit per call site, backward compatible; a site that omits it yields
`""` and fails A2's structural check rather than silently inheriting another stage's id.

## Not in scope

No new purposes, no scheduling change, no renaming of existing labels, and no attempt
to attribute the historical 80 passes — those stay as the census left them, identified
by fingerprint in the frozen evidence and explicitly labelled as inference.
