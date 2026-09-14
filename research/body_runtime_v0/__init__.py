# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Body Runtime V0 — ISOLATED RESEARCH ONLY.

Runtime and deployment mechanics for Maez's body organs: what the runtime must
supply for an organ to start, how organs are supervised so one failing does not
take the others down, and what changes between a logged-in desktop and a
headless node.

This package owns no evidence semantics. It produces raw runtime facts only —
process states, exit codes, signals, timestamps, precondition presence — and
never a judgement word (`healthy`, `degraded`, `ok`, `available` as a verdict).
Coverage, standing, topology, body-node and afferent semantics belong to Core
and are not touched here.
"""
