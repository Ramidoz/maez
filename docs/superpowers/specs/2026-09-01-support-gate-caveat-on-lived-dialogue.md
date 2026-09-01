# "I couldn't confirm this from the source I cited." — provenance traced

**Read-only. Nothing changed. The fallback is untouched.**

Turn `521ea6ce1184d5842403a0c6`, 2026-09-01 03:19:35 UTC (22:19 CDT),
`telegram_surface`. Owner: *"I got thai basil fried rice. Wanted to chow down on
some rice you know."* The phrase appears **three times** in the delivered reply.

## Classification

> **A. AUDIT INSERTION** — clean model output was mutated by the grounding layer.

With one correction to the suspected mechanism: the inserting layer is the
**support gate** (`core/cognition/grounding_shadow.py`), not `audit_assistant_text`.
The audit layer did not run on this turn at all — the trace records
`audit.ran=true, changed_output=false, flags=[]`, and the log shows
`self_claim_audit: grounding judge unavailable (error_class=timeout) — audit
disabled until judge recovers`.

The phrase is a substrate literal at `grounding_shadow.py:265`, returned by
`_caveat_for` when `mode == "cited_support" and verdict == UNSUPPORTED`.

## The causal chain

```
owner: "I got thai basil fried rice..."
  -> a WEB SEARCH fires on the message; "3 results injected (web)"
  -> web_context has _PRIORITY 0, above dialogue_anchor's 1
     => the three web results occupy E1, E2, E3
  -> web_context is in _FRESH_SOURCE_TYPES
     => turn_has_fresh_evidence = True
     => lean declines (reason=fresh_evidence) AND the support gate convenes
        (support_gate_scope fresh_evidence=True path=gated)
  -> Maez writes an ordinary conversational reply and cites the
     top-ranked evidence: [E1] [E2] [E3]
  -> the verifier scores those three sentences against the web results:
     0.035, 0.015, 0.018  -> UNSUPPORTED x3   (correctly: the claims are
     about the owner's headache, couch and treat-yourself, which live in
     the dialogue anchors at E4+)
  -> the gate appends the caveat after each  (caveated_unsupported=3)
  -> render_natural() strips every [E#] marker before delivery
  -> the owner sees three caveats referring to "the source I cited"
     with no citation anywhere in view
```

`support_gate_applied cited=3 caveated_unsupported=3` — the producer reports
exactly three insertions, and exactly three appear.

## The four locations asked about

| location | contains the phrase? |
|---|---|
| raw synthesis output | **No.** It carried `[E1] [E2] [E3]` and no caveats. |
| audited output | n/a — the audit layer was disabled by a judge timeout |
| gated output | **Yes**, three times, inserted by `_caveat_for` |
| final delivered text | **Yes**, three times, citations stripped |
| conversation history for the next turn | **Yes**, and see the authorship defect below |

## Why the wording says "source I cited"

Because Maez *did* cite — `[E1] [E2] [E3]` — and `render_natural` strips citation
markers after the gate has already written its sentence. The caveat is
grammatically correct at the moment it is composed and nonsensical by the time
it is delivered. **The gate and the renderer disagree about whether citations
exist in the delivered artifact.**

## Was the auditor given the dialogue evidence?

Yes. The working set held 11 items across
`web_context, dialogue_anchor, memory_evidence, memory_context`, so the headache
/ couch / treat-yourself anchors were present. The gate never rejected them: it
only judges sentences that *carry* a citation, and it compared each cited
sentence against the evidence Maez actually cited — the web results.

This sharpens the hypothesis. The defect is **not** "the auditor refuses
conversational evidence as grounding." It is a **scope-and-ranking interaction**:

> An ordinary conversational turn had web evidence injected that it never
> needed; that evidence outranked the dialogue actually grounding the claims and
> took the low citation numbers; its mere presence then placed the whole turn
> under a citation contract meant for source-backed answers.

The owner's deeper reading still holds — a citation-grounding contract was
applied to lived dialogue — but the entry point is the web injection and
`_PRIORITY`, not the verifier's treatment of dialogue.

*(E1–E3 being the web results is derived from `_PRIORITY[web_context]=0` plus the
logged "3 results injected", not read from a verbatim evidence map — the map is
not logged. Stated as derived.)*

## The authorship defect, which is the more serious half

`delivered_text_origin = model_output`, and
`final_text_hash == sent_text_hash == stored_text_hash`. So the gated text —
containing three substrate-authored sentences — is **stored and replayed as
Maez's own speech**.

This is the class already fixed once in `core/cognition/delivered_origin.py` for
error fallbacks and guard replacements, whose whole doctrine is *"a substrate
intervention must never become a choice or utterance attributed to Maez."* The
support gate does not declare itself as a substrate origin, so its insertions
are indistinguishable from Maez's words downstream.

**A feedback-loop risk is therefore live, not hypothetical.** The same phrase was
inserted once on turn `4f50e11050a50791d3a72952` (2026-08-31 19:23 UTC, the
masala turn, also `origin=model_output`), which means it has been sitting in
Maez's visible dialogue history for hours and is available to be imitated. This
turn is **A**, but continued operation makes **C** reachable.

## Not done

No change to the fallback wording, the gate, `_PRIORITY`, the web trigger, or
the origin typing. Evidence frozen at
`docs/superpowers/witness/evidence/support-gate-caveat-2026-09-01/`.
