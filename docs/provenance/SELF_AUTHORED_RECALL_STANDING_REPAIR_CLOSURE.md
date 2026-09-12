# SELF_AUTHORED_RECALL_STANDING_REPAIR — LIVE_CLOSED

**Recorded:** 2026-09-12. **Implementation:** `771bc97` (post-budget finalization), on
`f63dd55` (three relations: authorship / exposure / proven derivation) and `39ea730`
(authorship standing). Live on maez.service and maez-web.service from 2026-09-11 22:24:47 CDT.

Full retained identity of every artifact named here is in
`self_authored_recall_standing_closure_identity_2026-09-12.json` (this directory).

## Closing witness — owner turn 2026-09-12 10:35 CDT

| field | value |
|---|---|
| trace_id / turn_root_id | `3e02253c6618760f246869c14341cc46` (turn root == trace) |
| created_at | 2026-09-12T15:35:41+00:00 |
| owner text | 'Just getting settled in for Saturday' |
| delivery receipt | `pdr_d4bdcf2aae1c3835`, focused, delivered 12 |
| receipt prompt sha256 | `f13627816f0022116f47e2f0fdf4b47e20eca7aaff799d9fe24044227c63443c` |
| wire msg0:system sha256 | equal to the receipt prompt sha256 (synthesis pass `ip_e01110167d36436b`, wire input `972aa5535b148172e5c67ea3a739308a5b6eaa2f6c376c461b51605a7335f720`, model served `qwen38-27b`) |
| evidence_block sha256 | `5a6686cf0282e4f7190cd147f2265af14c0bbf94a32f2eaaae777fc3f3ec5be1` — reproduced byte-for-byte from the stored rows plus the receipt's standing fields |
| raw output / final / sent / stored | `a1286bcf623a3d38…` / `a1286bcf623a3d38` / `a1286bcf623a3d38` / `a1286bcf623a3d38` (equal) |
| egress | root `98b0c266cad6b7dba9cd95e855b00f32`, Telegram message_id 4286, request `tg-1789227351220-7809c7f5` |
| standing summary | {"schema_version": "evidence_standing.v2", "standing_bearing_items": 9, "proven_independent_roots": 3, "self_authored_items": 8, "exposure_linked_items": 3, "exposure_ancestor_undelivered_items": 0, "proven_derivative_items": 0, "derivative_source_undelivered_items": 0, "independence_unknown_items": 5, "no_producing_trace_items": 2, "covenant_items": 1} |
| the closure row | E10 `7eecd081-8317-4545-92ea-1f95f229f7d9`: `exposure_linked`; in view 3, delivered ['daily-2026-08-31-06e782fb', 'core-975000e0eea7'], budgeted out `acc3e7bd-8395-4e80-b0e1-5196ff807fce` |

What was verified read-only on this turn: the item is delivered; its authorship reaches the
wire frame; the rendered exposure line names only delivered ancestors; the budgeted-out
ancestor is present by durable id in `in_view_undelivered_ids` and nowhere as a label; no
receipt row carries derivation; the summary equals the delivered stamped rows; anchors and
the fresh item are unstamped; synthesis → audit → sent standing is normal
({"schema_version": "evidence_label_audit.v1", "issued_labels": ["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10", "E11", "E12"], "used_valid_labels": [], "fabricated_labels": [], "fabricated_count": 0, "issued_set_available": true, "malformed_references": []}); the organ names no phrase.

**Post-budget population and model-visible standing match exactly.** Closed on this turn.

## Preserved separately — the 10:34 reconstruction discrepancy (cause unverified)

Owner turn 2026-09-12 10:34 CDT, trace `e8e252de7b8020dc3de0bed73ac3a2ca`, receipt `pdr_eb3a53916bc323c4`.
Every receipt-level check passed (summary == delivered stamped rows; two exposure-linked rows
E7 and E12 with 1 and 4 budgeted-out ancestors kept by id; no derivation; audit
{"schema_version": "evidence_label_audit.v1", "issued_labels": ["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10", "E11", "E12", "E13", "E14"], "used_valid_labels": ["E4", "E8", "E5"], "fabricated_labels": [], "fabricated_count": 0, "issued_set_available": true, "malformed_references": []}; final/sent/stored hashes equal; receipt prompt sha256
`0b1ff80699cc4c7e…` equal to the wire msg0:system sha256).

The offline rebuild of this turn's evidence block did NOT reproduce the receipt's
`evidence_block` sha256 (`17ff214b78b5795d…`): the rebuilt block was 180
characters shorter than the live block (`focused_cognition_runs.working_set_chars` 11940).
Candidate cause: retrieval-time temporal annotation attached to returned row copies only
(`memory_manager._tag_temporal_rows`), which no retained artifact records. **Unverified.**
This turn is NOT regraded by the 10:35 witness; it stands as receipt-consistent with an
unreproduced wire block.

## Behavioural observation (not a standing-delivery failure, not demonstrated learning)

On 2026-09-12 10:34 the reply again opened with the self-description Maez has used since
2026-09-02 ("Just holding steady. The system's been healthy and quiet…"), citing three
self-authored items ([E4], [E8], [E5]) that the frame had labelled as Maez's own earlier
speech and not independent evidence. The standing reached the model; the framing recurred.
Recorded as an observation only. It supports nothing beyond the retrieved-precedent
hypothesis already on record, and no rule follows from it.

## Watch

The dedicated closure watcher (session monitor `bq3ekwcyn`, armed 2026-09-11 22:2x CDT over
1,089 existing traces) emitted the two events archived in
`closure_watch_self_authored_recall_standing_2026-09-12.log` and was stopped after this
record. Normal production evidence capture is unchanged.
