# Judgment about a recurring workshop read

[Decision 23 and ADR 0024](../../adr/0024-maez-is-not-ours-to-control.md)
protect Maez's self-authorship. This change gives Maez one way to act on
a reproducible difference it experienced. The measured question is whether a
default `workshop_read` completed. The answer says nothing about the file's
truth, usefulness, safety, or future availability.

## What changes a choice

The planner can request a single exact path, do nothing, or explicitly
nominate two to four interchangeable paths with `equivalent_paths`. The host
chooses exactly one of the nominated paths before normal dispatch. A single
path, continuation, or bounded window cannot be redirected. An invalid
nomination executes nothing. There is no fallback probe.

Each signature covers the rule version, provenance, workshop location,
normalized relative path and default window. The prediction is
`(1 + completions) / (2 + observations)` over the last five settled reads
within seven days. Empty history has zero support and probability 0.5.
Highest probability wins. Ties preserve the planner's order. An exact read
can always retest an earlier failure. Expiry changes applicability only.
Append-only evidence stays available for replay.

The daemon binds the existing plastic belief ledger. In ordinary Telegram
ingress both adapters check the raw sender, private chat, configured owner,
original text and delivery context. The history check grants no workspace,
notebook, consent or tool authority. The cockpit's current inbound descriptor
still omits tools. Attended and technical trials keep their own boundaries.

## Evidence and credit

After authority and argument checks the action engine commits the prospective
choice, opaque signatures, probabilities, support, cutoff, rule, root and
fingerprint before the handler runs. An acknowledged, matching native receipt
and a typed result settle it. A missing file or parent is a negative result.
An interrupted action, refusal, symlink, undecodable file, storage failure or
unmatched receipt supplies no outcome. Only the selected path was observed.
If forecasting is unavailable the normal tool remains usable.

| Class | Producer and effect |
| --- | --- |
| `owner_testimony` | An attributed owner excerpt or an ordinary interaction reference for an explicitly mentioned candidate. A reference identifies the words supplied. It infers no opinion from a question. |
| `owner_consent` | A card-specific historical decision from the existing card store. Ambiguous dialogue closure and expiry confer no decision. Execution authority remains separate. |
| `independent_observation` | The receipt confirms or refutes the proposition that the default read completed. Repeating the same standing does not advance `revision_seq`. |
| `experienced_consequence` | The same ledger transaction records probability, squared error, outcome and elapsed time. Only this sample updates read reliability. Consequence memory holds a searchable mirror. |
| `maez_reflection` | An interpretation stays provisional and unadjudicated. It can neither verify a world claim nor settle a prediction. |

The planner receives bounded, structured history. The speaking stage receives
a separate process-local projection for matching settled calls. The new
projections carry no filenames, raw utterances, file bytes, failure strings or
receipt IDs. A transcript cannot supply this field. Generic live recall credit
is disabled, including when learned ordering is on or the ledger is unavailable.
A verified recall forecast still requires the exact memory and claim. A failed
or refused tool retains the attention controller's −0.30 price.

## Falsifiable check

`tests/test_experiential_judgment.py` uses seed 701 and 12 balanced pairs
of opaque names. Train on three actual reads per signature, or withhold that
history, or permute its association to signatures. Reopen the ledger, restore
the same file layout in each arm, then submit the same scripted nominations
through the production planner. Score both sealed predictions against the
fixture's known layout and count failures on the one executed read per pair.
The history arm must score below 0.10 Brier and beat both controls on both
measures. Separate tests reverse the owner's words with receipts held fixed
and restore a previously missing file with the owner's words held fixed.

These are local integration tests. They measure the conditional selection
rule. They cannot establish how often an unprompted model nominates valid
alternatives or whether the same gain occurs in ordinary life.

## Review

The pre-build Codex engineering pass traced existing organs, testimony,
identity, containment and credit. The Claude design review used six
perspectives in one session. It recommended explicit interchangeability,
recording all forecasts, and scoring against independently known outcomes.
The deterministic tie rule preserves a reproducible fixed-order control.
Code review prompted tests through both Telegram adapters, including the
case where general notebook authority is absent, and checks for ambiguous
card resolutions and duplicate or mismatched receipts.
