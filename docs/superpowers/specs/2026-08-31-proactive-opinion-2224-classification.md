# The 22:24 "Thai basil fried rice" message — classification

**Read-only. Nothing changed.**

## Classification

> **A. PROACTIVE MOUTH — recent-topic autonomous thought.**

Confirmed, with one finding the screenshot could not show: **the owner saw a
remnant, not the thought.**

## Evidence

| check | finding |
|---|---|
| owner-turn trace | **none** — no trace in any file contains the string |
| path | `Cycle 550 stage: proactive_opinion`, id `4f467d243f844bbe` |
| delivery | `Telegram sent envelope … (full 50 chars)` at 22:24:37, then `[OPINION] Unprompted:` |
| autonomous cycle immediately before | yes — cycle 550 ran the full idle sequence; the doorman had just logged `skip_nothing_salient` |
| candidate generation | `stage=candidate origin=model draft_chars=188 decision=speak` |
| mouth/audit disposition | `stage=audit mode=sentence rewritten=True full_substitution=False final_chars=50 survives=True` |
| send origin | `outcome=sent origin=model_rewritten` |
| context supplied | `stage=window item_count=20 pool_size=200`, `oldest_ts 2026-08-31T21:58:59Z`, `newest_ts 2026-09-01T03:19:53Z` |

The context window's newest item is timestamped 22:19:53 CDT — the Thai basil
exchange itself, 4m44s before the send. The recent conversation was in the
autonomous context, exactly as suspected.

## The finding the timing hid: this was a 188-character thought

```
draft_chars=188  decision=speak
  -> self_claim_audit | surface=daemon_proactive flagged=1 mode=sentence kinds=judge
  -> audit_rewrite | event=omission_partial omitted_sentence_count=1
                     remaining_sentence_count=1
  -> final_chars=50  survives=True
```

Maez drafted two sentences. The self-claim audit flagged one (`kinds=judge`) and
**omitted it entirely**. What reached Telegram is the surviving half.

So "sounds like a stray thought rather than a continuation" is **partly an
artifact of the audit**, not purely a property of what Maez chose to say. Any
judgement about whether this thought *earned* unsolicited speech has to be made
against the 188-character draft, which the owner never saw and which is not
recoverable from these logs — only its length is recorded.

## Adjacent authorship question — NOT established

This is the `audit_assistant_text` path (`self_claim_audit` + `audit_rewrite`),
the layer originally suspected for the caveat defect and here demonstrably
active and rewriting on `surface=daemon_proactive`.

`final_text_origin … origin=model_output` is logged **before** the rewrite; the
send line correctly reports `origin=model_rewritten`. The stored row is
`Raw stored: 5d04fa6b (cycle 550, 50 chars)` — the post-audit remnant.

**What origin that stored row carries is UNVERIFIED.** The raw-store path does
carry an `egress_origin_extra` in metadata, but this investigation did not read
the stored row, so nothing is claimed. Flagged only because it is the same class
as the support-gate laundering repaired in `e7a6d09`, on a different layer and a
different surface.

## Not done

No change to the proactive path, the audit, the salience window, or anything
else. The research question — *why did this thought earn unsolicited speech, and
is the autonomous context simply dominated by recency?* — is not answered here
and would need the draft, not the remnant.
