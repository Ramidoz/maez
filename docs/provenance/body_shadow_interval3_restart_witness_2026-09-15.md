# Body shadow — interval 3 restart witness (2026-09-15)

Separate evidence artifact (owner ruling: no further standing appended to the A1-pinned
afferent qualification document). Machine-verified 100 s after a single
`systemctl --user start maez-body-shadow.service`; no retry, no review, no watcher, no
promotion.

## Preconditions
- HEAD `499b223` contains `d0e21fe` (predecessor selection) and `e408108` (closes terminate).
- Pre-restart `logs/body/bus/segments.jsonl` sha256 `c152f681ec268344ec21850902edc8bdaf42308da0bf683ce4c88343065dbba8` (7 rows; segments
  ['bus_294c3a8450ce', 'bus_321733ecce3a', 'bus_dc89135c9d21']; interruptions ['bus_294c3a8450ce', 'bus_dc89135c9d21']); every channel file's byte length and hash recorded.

## Witness
- Unit start `Tue 2026-09-15 13:51:23 CDT`, PID `1693955` (interval 2 was 1188746), `NRestarts=0`.
- Running code: `core/body/afferent/bus.py` mtime precedes the start, its `.pyc` header matches the current source,
  `select_predecessor` (d0e21fe) present, close rows terminate (e408108).
- Bus: appended rows `['bus_segment']` — exactly one fresh `bus_segment` `bus_d89770eb950b`,
  `open_reason=start`, `previous_segment_id=null`, no `bus_interruption`, identity not in interval 1/2.
- Channels: one fresh `start` segment each, identities fresh —
  { proc: +1 records, net: +47 records, unit: +2 records, res: +3 records, dev: +2 records }; gaps 0; unavailable none.
- Registry: 10 events (5 registered, 5 armed).
- Forbidden: `consumer.use@1` 0; E1 admission 0; new losses 0; open files outside `logs/body`: none.
- History: every pre-restart file is a byte-identical prefix of its current file (13/13).
- All 19 checks PASS.

## Observed live cap (designed behaviour, reported not repaired)
The process sink reached its 512 MB byte cap at `2026-09-15 11:42:05` CDT, during interval 2 after the
24-hour review had closed (review 0 caps at 24.47 h; the cap fired at ≈ 27.0 h). `retention.cap@1`
was written and the sink stopped; cadence unchanged. At the interval-3 start the file is still at the
cap, so the first `proc.snapshot@1` was refused and a second `retention.cap@1` was written at `2026-09-15 13:51:23`.
Interval 3 therefore persists **no process evidence** (opportunities recorded, outputs none) until the
owner rules on the cap; this is the frozen cap semantics operating, not a restart defect. Minor note:
a capped sink writes one `retention.cap@1` per process start while capped.

## Standing
`BODY_SHADOW_INTERVAL_3_RESTART_WITNESSED / BUS_PREDECESSOR_REPAIR_LIVE_CLOSED / NO_AUTOMATIC_PROMOTION`
