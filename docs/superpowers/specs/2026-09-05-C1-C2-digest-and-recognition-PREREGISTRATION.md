# C1/C2 — digest contract and recognition content: REPRODUCED, repair PRE-REGISTERED

**Not implemented.** Reproduced independently against
`b5b1b9833bb6a3fd8967f4ca19a6330749f513b0`, clean tree, using the real
production producer and the real aperture reader — not from the Astra report.

**Gates during repair:** Formation **LIVE** (epoch
`2026-09-05T13:18:31.110410+00:00`, unchanged). Recognition and Candidate
Delivery **disabled** through their existing config gates, verified through the
real loader. Revision genesis, the 320-byte instruction, existing candidates and
the 17 historical receipts are untouched.

---

## C1 — the verifier invented its own digest convention. CONFIRMED.

### The canonical producer contract

`interpretation_candidate.InterpretationCandidate.content_digest`:

```python
return _digest({"candidate_id": self.candidate_id, "text": self.text})
# _digest = sha256(json.dumps(value, sort_keys=True, separators=(",", ":")))
```

**The candidate id participates in the canonical contract.** The digest binds
identity to text, so a later row cannot claim this candidate always said
something else *and* cannot silently reattach the text to a different identity.

### What the verifier does instead

`nominated_snapshot.freeze_selected` computes plain `sha256(text)` and compares
it to the stored `content_digest`.

### Reproduction

Real producer object, unmodified, handed to the real verifier:

```
producer content_digest : 2efb64066e81f3741b453c6ba943be1a…
plain sha256(text)      : 94d4093c2db8e148791f7f2b1b325e4b…
equal: False

VERIFIER REFUSED a genuine producer row:
  stored digest 2efb64066e81f374… does not verify against candidate.text
  (94d4093c2db8e148…); refusing rather than reconstructing
```

**The historical candidate is intact.** Recomputing `ic-6f026a7b8581` under the
producer contract reproduces its stored digest exactly
(`479a2be17d21a19388ff4b0458daf893dbb685e24402fb5f0617992d85c39f32`); plain
`sha256(text)` does not. The store is correct and the verifier is wrong.

### Why the existing controls did not catch it

The delivery fixtures computed `content_digest` as `sha256(text)` — **built to
the verifier's convention, not the producer's.** The "intact candidate positive
control" therefore validated the verifier against itself. A real producer row
had never been through it.

    A fixture authored to the checker's expectation cannot falsify the checker.

### Smallest repair — ONE canonical digest definition end to end

| # | requirement | falsified by |
|---|---|---|
| **P1** | the verifier calls the **producer's own** digest function; no digest convention is defined in `nominated_snapshot` | any independent hash definition on the verification path |
| **P2** | that one definition governs producer → stored candidate → recognition snapshot → selection receipt → delivery | two computations of the same digest anywhere |
| **P3** | the producer is **not changed** to satisfy the verifier | any edit to `content_digest` |
| **P4** | no historical candidate is rewritten | any change to the 9 stored rows |
| **P5** | the snapshot's own field names stop implying a plain-text hash where the contract is structural | a field named for a convention it does not use |

### Required controls

| # | control | expected |
|---|---|---|
| C1.1 | a **real producer-generated** row, unmodified | passes |
| C1.2 | one-byte mutation of `text` | fails |
| C1.3 | mutation of `candidate_id` | **fails** — the id participates in the contract |
| C1.4 | fixtures constructed by calling the real producer, never hand-authored digests | asserted structurally |
| C1.5 | `ic-6f026a7b8581` recomputes to its stored digest and is not rewritten | passes |
| C1.6 | the 17 delivery receipts byte-identical, old claim retained | `sha256 371b8513…` |

---

## C2 — recognition scores empty text. CONFIRMED.

### The live path

`interpretation_candidates.jsonl` → `recovery_aperture._read_candidate_store`
(returns whole rows, `candidate.text` present) → `daemon/inbound_core.py`:

```python
PerceptCandidate(
    artifact_id=str(_r.get("candidate_id") or ""),
    ts=str(_r.get("nominated_at") or ""),
    text=str(_r.get("detail") or ""),          # <-- outer detail, always ""
)
```

→ `pre_planner_recognition.nominate_at_percept`.

### Reproduction

Real producer row through the real reader and the exact live mapping:

```
aperture returned rows: 1   population known: True
  row carries canonical text at candidate.text: 'the reboot mattered because the session '
  row outer detail field                     : ''

text handed to recognition: ''   <-- EMPTY

recognition receipt: coverage=complete
  nominations: [{'artifact_id': 'ic-abc123456789', 'score': 0.0, 'rank': 1, …}]
```

**Recognition has been scoring every candidate against an empty string.**

### Consequence for existing evidence

> The recorded score-0 recognition receipts are **not** evidence about
> relevance, similarity, or Maez's memory. They are the arithmetic result of
> scoring against nothing. Their content exposure is in question and no
> relevance claim may rest on them.

This is the same defect as G3 — canonical content at `candidate.text`, consumers
reading `detail` — repaired in delivery and **left unrepaired in recognition**,
because the delivery repair routed around the seam rather than through it.

### Smallest repair

| # | requirement | falsified by |
|---|---|---|
| **R1** | recognition receives the exact canonical `candidate.text` selected from storage | any other field reaching `PerceptCandidate.text` |
| **R2** | **no semantic fallback** from a missing `candidate.text` to `detail` or anything else | any substitution on absence |
| **R3** | a row lacking valid candidate identity or text is **unresolved**, never fabricated | a synthesized or empty-but-scored candidate |
| **R4** | **no change** to ranking algorithm, weights, thresholds, cadence, candidate preference or selection policy | any diff to scoring |
| **R5** | the exact bytes and hash handed to recognition are mechanically witnessed | a claim resting on reading the code |
| **R6** | G4 population coverage semantics unchanged | any coverage state promoted or dropped |
| **R7** | recognition does not rewrite, summarize or regenerate candidate content | any transformation of the span |

### Required controls

| # | control | expected |
|---|---|---|
| C2.1 | real producer row → aperture → mapping → recognition | recognition's input bytes **equal** `candidate.text`, witnessed by hash |
| C2.2 | row with empty `candidate.text` | unresolved; no fallback to `detail` |
| C2.3 | row with no `candidate_id` | unresolved |
| C2.4 | scoring function byte-identical before/after | asserted |
| C2.5 | malformed-tail store | coverage `incomplete`, unchanged from G4 |
| C2.6 | delivered/nominated span identical to stored span | no rewrite |

---

## Ordering

C1 and C2 touch the same seam. C1's repair makes the verifier accept real rows;
C2's makes recognition see real text. **Neither alone produces a working path**,
and either alone would produce a green suite that still cannot carry an
interpretation — which is how both survived this long.

## Claim boundary

Repairing these establishes only that canonical content reaches recognition and
verifies under one contract. It establishes nothing about relevance, similarity
quality, belief, learning, or developmental change, and no existing score-0
receipt gains meaning from it.

**Return for ruling before implementation.** C1 may qualify as a pure
already-preregistered contract substitution under D2; C2 is a new adapter and
does not.
