# Phase 2B-B Epoch 2 — first `candidate_created`, FROZEN

**Stop condition fired 2026-08-31 16:58:59 CDT.** Gate disabled and witnessed
off at 16:59:52 (`formation_enabled() = False`, pid 3542320).

**The candidate's text has NOT been read.** See *Why this is held* below.

## Epoch 2 as it stands

Formation was live **16:52:58 → 16:59:52 CDT (~7 minutes)** and produced
**exactly one formation pass**, which produced **one candidate**.

| | Epoch 1 | Epoch 2 |
|---|---|---|
| substrate | pre-repair lean (could deliver 2 of 17 silently) | repaired (`3d82840` + `487c7b4`) |
| formation passes | 8 | **1** |
| candidates | 0 | **1** |

**These numbers must not be read as a rate, a comparison, or an effect.**
One pass is not a sample. Epoch 1 ended by builder decision, not by its own
stop condition, and the two ran under materially different evidence delivery —
they are not pooled. The only claim available is: *under Epoch 2's substrate, one
eligible turn occurred and it nominated.*

## Source turn

`cd7bbc63fc38d8adbb0e6be0`, 16:58:40 CDT, `telegram_surface`, `replied`,
20,112 ms, 2,139-char reply, `delivered_text_origin=model_output`, **not
truncated**. Its own delivery receipt reads `renderer=lean disposition=used
complete=True selected=2 delivered=2` — a two-anchor continuity turn lean could
carry in full, so the repaired path let it through rather than declining.

Span nominated: **[862:955] of 2139**, 93 chars.

## Mechanical invariants — all hold (verified without displaying the text)

| # | invariant | verdict |
|---|---|---|
| 1 | source origin is the sole eligible surface (`model_output`) | PASS |
| 2 | recorded `source_sha256` matches the source bytes | PASS |
| 3 | source was NOT truncated, so span indices are meaningful | PASS |
| 4 | span indices well-formed and in range | PASS |
| 5 | candidate text **is** the source slice — copied, not restated | PASS |
| 6 | the span occurs **exactly once** in the source | PASS |
| 7 | `content_digest` is the immutability witness over (`candidate_id`, `text`) | PASS |
| 8 | `epistemic_state = unadjudicated` | PASS |
| 9 | `identity_state = unadopted` | PASS |
| 10 | no grantor / standing field anywhere on the candidate | PASS |
| 11 | mechanism is the ruled `posthoc_extractive_self_nomination` | PASS |
| 12 | candidate bound to the turn that formed it | PASS |
| 13 | exactly one candidate this epoch | PASS |
| 14 | Epoch 1's eight rows unchanged and not reclassified | PASS |

Checks 5 and 6 are the ones that matter most: the substrate copied the candidate
**from the source bytes**, and the span it copied is unique in that source. The
nominator did not get to restate, improve, or abstract what Maez had said.

*(An earlier pass recorded check 7 as failing. That was my error, not the
organ's — I assumed `content_digest` hashed the text alone when it covers
`(candidate_id, text)`. Corrected against the real definition before this record
was written.)*

## Why this is held

The owner's stop condition was: *disable the gate, freeze the turn plus
nomination invocation / receipt / store / trace, **grade the ten checks**, and
only then read the candidate's content.*

**Those ten checks were specified in conversation and are not recorded in this
repository.** The fourteen invariants above are the ones pre-registered in code
(`self_nomination.py`, `interpretation_candidate.py`) and in the Phase 2B design
doc. They are not necessarily the owner's ten.

Inventing a ten-item list now — after the candidate exists, with its metadata in
front of me — would be exactly the failure this whole lineage has been
disciplined against: fitting criteria to data. So the mechanical verification is
done and recorded, and **the content stays unread until the owner restates the
checks.**

Evidence frozen at
`docs/superpowers/witness/evidence/phase2b-epoch2-first-candidate-2026-08-31/`
(metadata, hashes, span offsets, source structural fields, formation invocation
line — the candidate text and the owner's message are excluded).

Recovery remains nonexistent.
