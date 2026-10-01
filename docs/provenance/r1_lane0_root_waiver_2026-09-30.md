# R1 waiver — legacy Lane 0 fixture in tests/test_decision_pipeline.py (owner, 2026-09-30)

The R1 plan (`docs/superpowers/plans/2026-09-30-five-narrow-repairs.md`, R1 test item 5) asked to strengthen the status-only Lane 0
check in `tests/test_decision_pipeline.py:174–188` to assert `execution_success is True`.

**That check is not changed.** Its fixture reads a sandbox path under `/tmp`, which `read_file` refuses at runtime ("Path outside
/home/rohit/"). Strengthening the assertion would require changing that legacy fixture, which is unrelated cleanup under the R1 rule.

**Owner waiver (2026-09-30):** "commit R1 as already approved, including … the explicit waiver for the unrelated legacy fixture
change."

**Coverage of item 5's intent:** `tests/test_decision_pipeline_lane0_root.py` asserts the real outcome on the success path and the
refusal path, the engine receipt under the pipeline root, the audit outcome and root, and the absence of spurious consequence rows.

**Known state of the legacy script, unchanged by R1:** 24 checks pass and 6 fail, then it crashes on the deliberately parked
self-mod dialogue. This is identical before and after R1.
