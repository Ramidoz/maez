# G3/G7 — Candidate Delivery repair: PRE-REGISTRATION. NOT IMPLEMENTED.

**Delivery is OFF prospectively** (`config/.env:44`
`MAEZ_CANDIDATE_DELIVERY_ENABLED=0`), verified through the real loader rather
than `/proc/environ`. All **17 receipts preserved**, byte-identical
(`sha256 371b8513…`), plus 84 recognition and 9 candidate rows.

## Reclassification (replaces the earlier single "LIVE CLOSED")

| component | standing |
|---|---|
| **envelope transport** | **LIVE CLOSED.** A candidate's identity, digest, producer and recorded conditions cross into the model frame, joined to a planner pass, with original and sanitized frame hashes matching on all 17. |
| **interpretation-content delivery** | **OPEN / DEFECTIVE.** The interpretation itself never crossed. |

The earlier closure claimed the second on the strength of the first. What was
actually witnessed was an envelope arriving empty — and the packet said so, in
words, on all 17: `content: not recorded in the candidate store`.

**Preserved, not rewritten:** the 17 receipts remain valid evidence of envelope
transport. Nothing about them is edited or deleted. The CLAIM narrows; the
records do not move.

## The defect, mechanically

The producer stores the nominated span at `candidate.text`
(`self_nomination.py:245`, `formation_runtime.py:248`); successful nomination
leaves outer `detail` empty. Both consumers read `detail`
(`inbound_core.py:1145`, `delivery_seam.py:189`). Sole successful candidate:
`text` = 93 chars, `detail` = 0. The candidate's own digest verifies against its
canonical digest function, so **the store is not corrupt — the readers address
the wrong field.**

## Required repair — all six must hold before re-activation

| # | requirement | falsified by |
|---|---|---|
| **D1** | delivery carries the **exact canonical `candidate.text`** bytes from the production store — never an inferred, reconstructed or re-serialized copy | any transformation between stored bytes and delivered bytes other than the declared frame wrapper |
| **D2** | the content hash is computed over the **actual model-visible frame**, and matches end to end | a hash taken over the pre-transform message object (this is G5's defect; see that preregistration) |
| **D3** | **no ranking, scoring, ordering, selection or promotion change.** This repair may only alter what accompanies a candidate, never which candidate is chosen | any diff touching selection; recognition score semantics changing |
| **D4** | revision ancestry is **mechanically discoverable by the live caller** — the inbound path must supply revised IDs and a revision lookup rather than defaulting to an empty set | `inbound_core` passing an empty revised-ID set while revisions exist |
| **D5** | a **revised candidate with a missing revision envelope ⇒ REFUSAL**, not bare delivery | any delivery of a revised claim without its revisions |
| **D6** | the existing **15-character `ic-…` identity scheme is not rejected** by a flat-length proxy. Length was only ever a proxy for "this may be a truncated display form", which holds for bare hex and not for a scheme-qualified id minted whole | `ic-6f026a7b8581` or any well-formed scheme-qualified id being refused |

## Witness required before re-activation

1. **Positive:** a candidate whose stored `text` is non-empty is delivered, and
   those exact bytes appear in the transmitted frame — proven by frame hash, not
   by reading the renderer.
2. **Negative (D5):** a revised candidate without its revision envelope is
   REFUSED, witnessed as a refusal receipt.
3. **Negative (D2):** a token altered inside the declared artifact changes the
   verified hash — the control G5 showed currently fails.
4. **Control (D3):** the selected candidate set is identical before and after
   the repair on replayed inputs.

## Explicitly out of scope

Improving which candidate is selected; changing recognition scores (the current
records nominate at score 0 — that is a separate question); any claim that a
delivered interpretation was relevant, useful, believed, or behavior-changing.
Behavioural influence needs its own ablation and is not part of this repair.

**Do not implement until this preregistration is returned by the owner.**
