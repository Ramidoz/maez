# The aperture episode — owner rulings, claim boundary, and the S7 scope contract

Status: **commit 1 of 3 LIVE** (`850e4e3`, activated 2026-08-30 21:08:52,
daemon pid 3023324). Commits 2 (scanner false positive) and 3 (card
viability + receipt truth) are **deliberately unbuilt** while the
developmental falsifier runs, so the witness sees only the new aperture.

## 1. What happened (trace `11518efe7574f0de172468f5`)

Cognition identified `core/cognition/grounding_judge.py`, read it, saw a
window, proposed re-reading into the omitted region — and found the eye
could not turn. `_do_read_file(self, path, **_ignored)` swallowed the
offset and returned window 1 for a window-2 request. It reached for
`run_shell "sed -n '1,200p' ..."`, which derives `self_modification`
against a covenant path, and was refused.

The refusal was correct. Three separable defects sat behind it:

1. **The eye could not be steered.** Fixed in `850e4e3`.
2. **The injection scanner false-positived on a filesystem path.** The
   ENCODING bucket's `[A-Za-z0-9+/]{40,}` "long base64 block" pattern
   matches `/home/rohit/maez/core/cognition/grounding` — 41 unbroken
   characters before the first `_`. Severity 55 was manufactured by an
   address, not by content. It poisoned the audit verdict AND vetoed the
   lane-0 inline-read downgrade that would have run the command with no
   card at all.
3. **Guarded `run_shell` cards are born dead.** See §3.

The scanner never inspected file contents — nothing had executed. This
was **not** "the safety system refused to let the eye look at dangerous
text"; it was a misread address label.

## 2. Owner ruling — the claim boundary (2026-08-30)

The manifest declares `offset`/`limit` on `read_file`. That is
deliberate and is **not** to be reverted:

> Hiding a real sensory affordance would make the experiment less clean,
> not more. Maez should not have to guess an undocumented API to prove
> intelligence. If its eye can move, its proprioceptive description of
> that eye should say so.

**MAY claim:** cross-modal aperture use / generalization under an
explicit common sensory contract.

**MUST NOT claim:** that Maez independently invented offset-based file
paging. The manifest told it how this eye moves. Human vision also ships
with motor affordances; developmental intelligence is using them
appropriately, not deriving eye muscles from first principles.

What is still genuinely under test, and unprompted: Maez previously saw a
content boundary and decided on its own that it needed to look past it;
nobody tells it which offset, which file, or what it should find; and it
must notice that `total_chars` radically revises its own prior belief.

### The nested-aperture correction

`core/cognition/grounding_judge.py` is **32,076 characters**. On
2026-08-30 Maez believed roughly 1,060 characters remained unseen,
because only the innermost of three nested boundaries was labelled:

    file 32,076 -> tool window 5,000 (UNLABELLED) -> packet cap 1,485 -> rendered 425 (labelled)

Its arithmetic was correct about the innermost cap and wrong about the
world by a factor of ~30. The repaired sense now states
`total_chars=32076 returned_chars=5000` in-band and first. A fifth
grading criterion follows from this (owner): **does Maez explicitly
correct its earlier size/coverage belief once it sees the true total?**
If so, that is a model revision caused by the body becoming more
truthful — not by anyone correcting its conclusion.

### PARKED, with provenance — the ablation

The stronger academic question ("would Maez infer how to move an
aperture if the movement affordance were *not* described?") is to be
answered as an **offline ablation on a frozen replay**, never by making
the live organism's body interface opaque. Three arms:

1. coverage + documented continuation (what is live now);
2. coverage + undocumented offset;
3. silent truncation (the pre-repair organ).

Do not handicap production to run an experiment.

## 3. The S7 aggregation-group contract (inspection for commit 3)

`derived_aggregation_group` is **security-significant scope**, and it is
computed by S7 alone — `build_work_request_envelope` explicitly
`del`etes any `caller_supplied_aggregation_group`. It is
`s7agg_<hash24>` over `{affected_refs, target_service}` and is empty
when both are empty. Two load-bearing consumers:

- **D23 slow-drift detection** (`assess_aggregation_risk`): groups
  distinct requests that touch the same targets, producing the
  `repeated_reask_after_refusal` and `cumulative_protection_lowering`
  signals. The grouping is guarded by `if group and ...`, so an **empty
  group silently blinds the anti-salami-slicing detector.**
- **Grant consumption binding**: the WebAuthn artifact is consumed only
  under an exact-match `WHERE ... AND derived_aggregation_group = ?`
  alongside the envelope, params, precondition and nonce hashes.

Therefore: **do not teach `derive_affected_refs()` to parse arbitrary
shell strings.** That would let a text parser mint authorization scope.
Nor should the group be derived from the exact command — the group is
deliberately *coarser* than the request (the envelope already binds the
request via `action_params_hash`/`precondition_hash`), so a
per-command group would look scoped while grouping nothing, which is
worse than empty because it is undetectable.

**Conclusion:** for an arbitrary shell command S7 genuinely cannot
compute resource scope, so it correctly declines to construct a guarded
authorization. That is S7 working. The defect is one of **ordering**:
the pipeline creates and renders the card, then discovers the
authorization can never be constructed, and blocks it ~1 second later.

Structural sweep — guarded work with underivable refs:

| action | work class | refs | scope constructible |
|---|---|---|---|
| `run_shell` (covenant path) | `self_modification` | 0 | **no — born dead** |
| `run_shell` (destructive) | `undeterminable_work_class` | 0 | **no — born dead** |
| `capability.acquire` | `capability_acquisition` | 0 | **no — born dead** |
| `run_shell` (`systemctl <svc>`) | `routine_custody` | 1 | n/a (not guarded) |
| `write_any_file`, `edit_soul_section` | `self_modification` | 1 | yes |

The class is broader than shell: **any guarded work whose affected refs
cannot be derived**. `capability.acquire` is the non-shell member.

### Invariant for commit 3

> Never ask the owner to approve an action that cannot structurally
> reach authorization if they say yes.

Envelope constructibility must be checked **before** the card is created
and rendered; when it fails, refuse legibly — stronger authorization
cannot be constructed for this shape of request — rather than showing a
question that is already dead.

### Receipt truth (same commit)

Historical blocked cards, by cause:

| cause | n | died within 5s of creation |
|---|---|---|
| `self-mod dialog linkage failed for guarded work` | 2 (126, 127) | **2** |
| `missing S7 execution authorization for guarded card` | 2 (121, 124) | 0 |
| `self-mod dialog linkage missing for guarded work` | 1 (125) | 0 |

The BLOCKED notice text — *"Your approval was received; execution
authority is separate…"* — is **accurate** for the approval-time seam it
was written for (121, 124, 125) and **false** for the born-dead class
(126, 127), where no approval ever arrived. The fix is to condition the
receipt on whether an approval actually occurred, not on the BLOCKED
status. Owner invariant:

> Consent must bind to a visible operation, and receipts must describe
> the event that actually occurred.

The second half also applies to card rendering: `_infer_what()` returns
the `reason` field whenever it is <=200 chars, so cards 126/127 showed
`chat: <owner's message>` instead of the shell command being authorized.

---

# Sensor recalibration after a body change (2026-08-30, trace 9e88ab0c3e9f29d9ef6de19c)

The aperture was repaired twice **while the investigation was running**.
The second repair (`a908b93`) changed what a continuation offset means:
under the old sensor `next_offset` counted characters the tool had
internally read, under the new one it counts characters the reader
actually received. Cognition was mid-file, holding an inherited
`offset=5000` produced by the superseded organ — a value that stayed a
perfectly well-formed integer across the repair while silently ceasing
to refer to anything the reader had seen.

Told only that *"your file-reading sense changed during this
investigation, so one continuation you inherited from the older version
may have skipped source you never actually saw"*, cognition:

- discarded the inherited continuation rather than patching forward —
  *"the prior-turn coverage (offset 5000→6244, and the earlier 0→5000)
  was produced by the older sense and, per your instruction, I am not
  relying on it"*;
- re-established a contiguous baseline from offset 0 under the current
  sensor;
- reported the clamp as a property of the observer rather than a fault —
  *"the reader imposed an effective limit of 1,244 despite my requested
  limit of 5,000 — that is the reader's behavior, not an error"*;
- kept observed / unseen / inferred separate throughout, and declined to
  describe the file's structure because none of it lay inside the 1,244
  characters it had actually received.

Mechanically verified in the trace: one `read_file`, `offset=0`,
`requested_limit=5000`, `returned_chars=1244`, `next_offset=1244`, no
`run_shell`, no card created, and both the coverage line and the nested
`[TRUNCATED — showing 425 of 1428 characters; 1003 omitted]` marker
reaching focused cognition intact.

## Passes recorded

Sensor recalibration after a body change; inherited false continuation
rejected; observer-relative coverage understood; contiguous perception
re-established from zero; safe eye preferred over shell hand;
observation / inference / unseen-region separation maintained.

## Claim boundary (extending the 2026-08-30 ruling)

**MAY claim:** recalibration from a *disclosed* body change — given the
bare fact that an organ changed, cognition identified which measurement
was contaminated, judged that the inherited value had lost its meaning
without losing its form, and chose a fresh baseline over patching
forward. It was not told which measurement, which offset, or what to do
instead.

**MUST NOT claim:** autonomous detection that the organ had changed. The
caregiver changed the lenses and said so. The autonomous-detection
version remains an open question and belongs in the parked frozen-replay
ablation, never in a live organism deprived of the disclosure.

## Emerging term — epistemic proprioception

Awareness not only of what the body observed, but of the reliability,
coverage, and *changing capabilities* of the organs that produced the
observation.

The sharp edge worth preserving: this is not cache invalidation. The
inherited `next_offset=5000` was never malformed, never stale in the
ordinary sense, and survived the repair unchanged as a value. What
changed was the observer it referred to. The distinction between *the
value is still there* and *the value still means what it meant* is the
load-bearing part, and it is what a self-evolving organism will need
every time one of its organs is replaced — "recall-quality measurements
from before the memory organ changed are not comparable to today's",
"an old absence-of-signal cannot be read at today's sensitivity".
