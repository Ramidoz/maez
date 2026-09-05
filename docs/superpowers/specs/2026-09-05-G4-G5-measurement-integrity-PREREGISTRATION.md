# G4/G5 — measurement integrity: PRE-REGISTRATION. NOT IMPLEMENTED.

Both defects let a receipt assert more than the evidence supports. Until they
are repaired, **no new recognition or delivery receipt may be relied on**.

**Old receipts are preserved.** Where a past claim exceeded what these
instruments could support, the CLAIM is narrowed in place; no row is edited.

---

## G4 — incomplete population knowledge becomes "complete"

`recovery_aperture.py:149` returns a valid prefix **plus `False`** after
malformed JSON. `inbound_core.py:1130` discards that completeness flag.
`pre_planner_recognition.py:136` then labels the supplied list complete.

Witness (auditor, extracted production functions, in memory):

| input | reader knows population complete | receipt says |
|---|---|---|
| valid candidate | yes | `complete` |
| same candidate + malformed tail | **no** | **`complete`** |

**UNKNOWN whether this ever happened naturally** — no natural malformed-tail
occurrence is established. The defect is in the instrument, not yet in the data.

### Required repair

| # | requirement | falsified by |
|---|---|---|
| **M1** | the completeness flag **propagates** from reader to receipt; it may never be discarded at the caller | any caller dropping the flag |
| **M2** | coverage is a **three-state** value — `complete` / `incomplete` / `unknown` — and downstream may never promote `unknown` to `complete` | any code path deriving `complete` from absence of a known failure |
| **M3** | **malformed-tail control:** a valid prefix followed by malformed JSON yields a receipt that is NOT `complete` | a `complete` receipt under this control |
| **M4** | **read-failure control:** an unreadable store yields `unknown`, never `complete` and never silently empty | a `complete` or empty-but-complete receipt |
| **M5** | uncertainty is **preserved through every downstream consumer**, not just at the reader | any consumer treating `unknown` as `complete` |

---

## G5 — declared-component verification certifies the wrong frame

`cognitive_ancestry.py:416` verifies declared components against the **original**
messages; `llm_client.py:773` transmits a **sanitized** copy. Auditor's
extracted-function controls established both failure modes:

- a token removed **inside** the declared artifact → the verifier still reports verified;
- a token removed **before** the artifact → the recorded coordinates point at the wrong transmitted position;
- an unchanged plain-text control verifies correctly.

**Bounded:** this does not invalidate the 17 candidate records, whose original
and sanitized frame hashes match. It defeats the *universal* on-wire
verification claim.

### Required repair

| # | requirement | falsified by |
|---|---|---|
| **M6** | component identity, span and hash are computed against the **actual sanitized/wire frame that was sent**, never the pre-transform message object | any verification whose input is the original messages |
| **M7** | **negative control A:** a token altered INSIDE the declared artifact must FAIL verification | a pass under this control |
| **M8** | **negative control B:** a token removed BEFORE the artifact must not shift declared coordinates undetected | coordinates that still resolve as if unshifted |
| **M9** | **positive control:** an unchanged frame verifies | a failure under this control |
| **M10** | where the wire frame is unavailable, the record says **`coverage: unknown`** rather than asserting verification | any record asserting verification without the wire frame |

## Standing until repaired

Ancestry component verification is **scoped**, not universal: it holds where
original and sanitized frames are identical, and is UNPROVEN otherwise. The
`inference_passes` records remain valid as pass identity, timing, and served-model
evidence — that part does not depend on component verification.

**Do not implement until this preregistration is returned.**
