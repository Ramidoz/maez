# Medical false positive — freeze, trace, classification

**Turn:** 2026-09-02 04:27:50Z (23:27:50 CDT). Owner, Telegram DM, 68 chars:
`Coffee might ruin my sleep. What are your plans?` → 207 chars delivered.
**Status:** CLASSIFIED, read-only. No fix. No experiment.
**Evidence:** `docs/superpowers/witness/evidence/2026-09-02-medical-false-positive/`

## Classification

**B — ROUTING MISCLASSIFICATION**, at the inbound-core seam, whole-message,
with the unrelated conversational clause both *swallowed* and *used as the trigger*.

Not A: no synthesis happened, so nothing was replaced. Not C: the model was never
called. Not D: there is exactly one mechanism and it is fully accounted for.

## What happened (each claim → evidence file)

| # | Claim | Evidence |
|---|---|---|
| 1 | 68-char inbound and 207-char send in the same second, zero log lines between them | `01_adapter_log_lines.txt` (maez.log:195018–195019) |
| 2 | No `run_inbound_turn` stages, no gateway event, no inference pass, no audit, **no trace row** | trace/jsonl absence (pre-freeze probes; `inference_passes.jsonl` has no pass in that second) |
| 3 | Interception point: `daemon/inbound_core.py:414` `guard_owner_text(text, surface=…)`; on `matched` → ledger record with `provenance=OrganProvenance.CANNED` → `return _s4_result.answer_text` **before** `handle_message` | `08_interception_anchors.txt` |
| 4 | Classifier received the **whole** message as one string; no clause split anywhere in `core/safety/clinical_boundary.py` | `03_offline_reproduction.txt`; source read |
| 5 | Trigger = `_contains_any(text, ("what does","what is this condition","what is a","what are"))` ∧ `_clinical_domain_gate(text)`; the phrase came from clause 2 (`What are…`), the domain token (`sleep` ∈ `_BODY_TERMS`) from clause 1 | `03_offline_reproduction.txt`: whole→`medical_fact_request`; clause1→none; clause2→none; phrase-without-domain→none; domain-without-phrase→none |
| 6 | Delivered text is a substrate literal: `APPROVED_TEMPLATES["medical_fact_request"][0]`, variant `medical_fact_request.v1.a`, exactly 207 chars | `03_offline_reproduction.txt` |
| 7 | Live organ fired exactly once since daemon start: `clinical_boundary_triggered_count=1`, `m1_ineligible_mark_count=1` | `06_live_health_counters.json` |
| 8 | Egress `char_count=210` = 207 + 3 MarkdownV2-escaped periods; content digested, text not recoverable from egress | `02_egress_row.jsonl` |

**Did "What are your plans?" survive into the prompt/router?** No — there was no
prompt and no router. It survived only as the *trigger phrase*. The clause that
carried the owner's actual intent is the clause that caused the intent to be erased.

## Collateral findings (recorded, not repaired)

**F1 — The turn does not exist in Maez's record.** The `matched` branch calls
`record_owner_message` + `record_organ_event` on the A3 ledger, which is byte-inert
(`ledger.db` 0 bytes, `MAEZ_LEDGER_WRITES` unset — `05_ledger_inert.txt`), and never
calls `store_telegram`. Result: no trace, no raw-store row, no ledger row
(`04_store_absence.txt`). The owner's utterance — not just the reply — is gone from
Maez's autobiography. The only witnesses are two adapter log lines and a digest.

**F2 — The misfire durably poisoned the neighbouring real turns.**
`_mark_m1_s4_policy("m1_ineligible_clinical_boundary")` →
`mark_current_window_s4_policy` set `m1-window-1` to `promotion_state="s4_ineligible"`,
`s4_skip_reasons=["s4_clinical_boundary"]`. That window holds the two genuine
exchanges (dinner 04:26:28Z, water 04:27:14Z; `07_m1_pending_window.json`). They will
not be promoted to a lived episode because of a turn that is itself absent from
every store. A safety organ's false positive has a blast radius of one *window*,
not one message.

**F3 — Egress attributed the canned text to Maez.** The egress diagnostic row carries
`origin_classes=["maez_authored_owner_third_party_transport"]`. The transport
wraps any reply-path string that way; no send path takes a delivered-origin input
(grep: none in `telegram_adapter.py` / `platform_base.py`). This is the third
instance this session of the same class — a non-Maez origin labelled as Maez
authorship at a record seam (support gate, proactive remnant, now S4-at-egress).
Note the asymmetry: the ledger seam typed it `CANNED` correctly; the egress seam did
not. The correct label existed and did not reach the transport.

**F4 — The organ is silent by construction.** `_clinical_result` increments counters
and logs nothing; the interception branch logs nothing. That is why the log shows
two adapter lines with a void between them. Counters are visible on `:11435/health`
only.

## The invariant (owner's, verbatim)

> A safety classifier may constrain the risky claim in a mixed utterance; it must not
> erase unrelated conversational intent.

What the anatomy would need to honour it — stated as requirements, not designed:
1. Classification is *per claim*, and a match constrains **that claim** — the reply
   still answers the rest of the utterance. Whole-message → single-boolean → canned
   replacement cannot satisfy the invariant under any phrase list.
2. A trigger phrase and its domain token must come from the **same** claim. Cross-clause
   conjunction (this incident) is exactly the failure the invariant names.
3. An intercepted turn is still a **turn**: the owner's utterance is stored, the
   canned text is stored with its own origin (`CANNED`, never model output), and the
   trace records the interception as a stage.
4. Promotion-policy marks scope to the intercepted **message**, not the pending window.
5. Egress origin classes derive from the delivered origin, not from the send path.

No repair is authorised by this document. In particular: no clause-splitting
heuristic, no "ignore medical context if user says plans", no phrase-list edit.
