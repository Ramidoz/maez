# Incident — live `logs/traces/` deleted by a RED-phase test cleanup, restored byte-identical

**When:** 2026-09-11, at about 08:48 CDT, during the owner-authorized
trace-writer test-sink isolation repair.

**What happened.** The new test `test_isolated_write_lands_in_the_sink_with_unchanged_bytes`
registered `shutil.rmtree(writer._base)` as cleanup. Run in its RED phase — before the
writer was routed through `isolated_sink()` — the default writer's base was the
canonical `/home/rohit/maez/logs/traces`, so the cleanup removed the whole live
directory (69 daily files). The test also appended one synthetic row
(`trace_id = "deadbeef"*3`) to `2026-09-11.jsonl` before the deletion.

**Restoration.** `logs/traces/` was restored with `cp -a` from the owner's own
backup snapshot `/home/rohit/maez-backups/2026-09-11T11-00-38/logs/traces`
(taken 06:00 CDT). `diff -rq` against the snapshot: identical, 69 files.
`2026-09-11.jsonl` sha256 after restoration
`f40ea7c66a1a255911063481016446895e697e0bc54eb9c03c0289789f8e745a`, equal to the
hash recorded before the loss. No natural trace was written between the snapshot
and the deletion (last owner turn 2026-09-10 22:43 CDT; no `trace write failed`
in the daemon log), so nothing is missing. The synthetic `deadbeef` row was never
in the backup and is not restored; it was never a trace of anything.

**Guard now in place.** The test refuses to write, and refuses to register any
cleanup, unless the writer's base is under the temp dir and carries this
process's pid. The same class of cleanup elsewhere must follow that rule.

**Standing.** Instrument error, mine. The four quarantined fixture rows are in
the restored file exactly as before (line hashes in
`trace_quarantine_2026-09-11.json`). Actor for those rows remains UNKNOWN.
