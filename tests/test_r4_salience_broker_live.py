# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""R4: the salience broker is LIVE (owner ruling A, 2026-10-01) and its control arm is real.

Before R4:
  * The broker ran under a flag named MAEZ_SALIENCE_BROKER_SHADOW, yet any pulse with proposals
    set `_last_cycle_salience_marked`, and `evaluate_durability` returned (True, "salience_rescue"):
    a "shadow" component decided which cycle thoughts became durable memory.
  * Its counterfactual arm (salience_ledger.assign_arm, 1 in WITHHOLD_EVERY) was assigned only
    afterwards, inside `_record_salience_outcomes`, and never consulted: a `control_withheld`
    pulse was rescued exactly like a treated one.

After R4: the broker is named and reported as live; the arm is assigned (and its receipt logged)
at the pulse, BEFORE the rescue flag is set and before any durability decision; a
`control_withheld` pulse receives no broker rescue; the ledger records the very assignment that
governed the rescue; nothing carries treatment into a control pulse. Assignment rule, broker
strategy and durability formula are unchanged.

Driven through the real daemon seam (`_maybe_run_lean_idle_heartbeat` -> `_metabolic_cycle_events`
-> `evaluate_durability`) with the heartbeat off, so the broker is the only rescue source.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.cognition import salience_ledger as _sl
from core.memory.metabolic import evaluate_durability

REPO = Path(__file__).resolve().parent.parent
LIVE_STORES = [REPO / p for p in ("memory/salience_ledger.db", "logs/maez.log")]
# The broker flag as the owner's config names it (legacy name). The owner's config ALSO sets
# MAEZ_LEAN_IDLE_HEARTBEAT_ENABLED=1, which intercepts every eligible idle cycle as a silent
# HEARTBEAT_OK cycle that stores no thought: under that posture no rescue can reach storage
# (test_with_the_heartbeat_enabled_no_rescue_reaches_storage). These tests isolate the broker.
LIVE_ENV = {"MAEZ_SALIENCE_BROKER_SHADOW": "1"}


def _stat(paths):
    out = {}
    for p in paths:
        try:
            st = p.stat()
            out[str(p)] = (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            out[str(p)] = None
    return out


class _Seam(unittest.TestCase):
    def setUp(self):
        # logs/maez.log is not live-witnessed here: the running daemon appends to it continuously.
        before = _stat(LIVE_STORES[:1])
        self.addCleanup(lambda: self.assertEqual(_stat(LIVE_STORES[:1]), before, "a live store was touched"))
        td = tempfile.TemporaryDirectory(prefix="r4_")
        self.addCleanup(td.cleanup)
        from daemon.maez_daemon import MaezDaemon
        d = object.__new__(MaezDaemon)
        d.cycle_count = 1
        d._salience_broker_baseline = {"time_facts": "seed"}   # not a cold start
        d._salience_pending = None
        d._salience_pulse_seq = 0
        d._salience_run_id = "r1_1"
        d._salience_ledger = _sl.SalienceLedger(Path(td.name) / "salience.db")
        d._lean_idle_body_state = lambda: {}
        d._lean_idle_time_facts = lambda: {}
        d._lean_idle_recent_private_thoughts = lambda: ()
        d._last_owner_interaction_ts = 0.0
        self.d = d
        self.gate = self._real_gate()

    def _real_gate(self):
        import tests.test_lean_idle_daemon as t
        return t._gate()

    def pulse(self, value, env=LIVE_ENV):
        """One broker pulse whose open_loops fact is {"loop": value}; returns the durability verdict.
        (time_facts is projected to a percentile band before hashing; open_loops is hashed as-is.)"""
        self.d._lean_idle_open_loops = lambda: {"loop": value}
        with mock.patch.dict(os.environ, env, clear=True):
            self.d._maybe_run_lean_idle_heartbeat({}, self.gate)
        events = self.d._metabolic_cycle_events(cycle_start=10**12, tier_results=None,
                                                signal_availability_delta=False, residue_pending=False,
                                                alert_sent=False)
        return evaluate_durability(events)

    def arm_for(self, value):
        """The arm assign_arm gives a pulse whose window has open_loops={"loop": value} (unchanged rule)."""
        from core.cognition.salience_broker import fact_signatures
        window = {"time_facts": {}, "body_state": {}, "open_loops": {"loop": value},
                  "recent_private_thoughts": ()}
        sig = hashlib.sha256(json.dumps(fact_signatures(window), sort_keys=True).encode("utf-8")).hexdigest()[:16]
        return _sl.assign_arm([{"fact_key": "time_facts", "change_kind": "changed"}], sig)[0]

    def value_with_arm(self, arm, start=0):
        for v in range(start, start + 500):
            if self.arm_for(v) == arm:
                return v
        self.fail(f"no window value yields arm {arm}")


class ControlArmIsReallyWithheld(_Seam):
    def test_a_treated_pulse_may_rescue(self):
        """Treatment keeps the historically intended rescue (unchanged)."""
        self.assertEqual(self.pulse(self.value_with_arm("proposed")), (True, "salience_rescue"))

    def test_a_control_withheld_pulse_receives_no_broker_rescue(self):
        v = self.value_with_arm("control_withheld")
        self.assertEqual(self.pulse(v), (False, None), "the control arm must not be rescued by the broker")

    def test_control_never_inherits_from_a_preceding_treated_pulse(self):
        treated, control = self.value_with_arm("proposed"), self.value_with_arm("control_withheld")
        self.assertEqual(self.pulse(treated), (True, "salience_rescue"))
        self.assertEqual(self.pulse(control), (False, None), "treatment carried into the control pulse")
        self.assertEqual(self.pulse(self.value_with_arm("proposed", start=control + 1)), (True, "salience_rescue"))


class AssignmentPrecedesTheDurabilityDecision(_Seam):
    def test_the_assignment_is_recorded_at_the_pulse(self):
        v = self.value_with_arm("control_withheld")
        self.d._lean_idle_open_loops = lambda: {"loop": v}
        with mock.patch.dict(os.environ, LIVE_ENV, clear=True), \
                self.assertLogs("maez", level=logging.INFO) as logs:
            self.d._maybe_run_lean_idle_heartbeat({}, self.gate)
        receipts = [json.loads(m.split("salience_assignment receipt=", 1)[1])
                    for m in logs.output if "salience_assignment receipt=" in m]
        self.assertEqual(len(receipts), 1, "the assignment must be recorded during the pulse, before durability")
        self.assertEqual(receipts[0]["arm"], "control_withheld")
        self.assertIs(receipts[0]["broker_rescue"], False)
        self.assertEqual(self.d._salience_assignment["arm"], "control_withheld")
        self.assertEqual(receipts[0]["pulse_id"], self.d._salience_assignment["pulse_id"])

    def test_the_assignment_receipt_joins_its_ledger_row(self):
        control = self.value_with_arm("control_withheld")
        with self.assertLogs("maez", level=logging.INFO) as logs:
            self.pulse(control)
            self.pulse(self.value_with_arm("proposed", start=control + 1))
        first = next(json.loads(m.split("salience_assignment receipt=", 1)[1])
                     for m in logs.output if "salience_assignment receipt=" in m)
        rows = [r for r in self.d._salience_ledger.recent(limit=5) if r["pulse_id"] == first["pulse_id"]]
        self.assertTrue(rows, "the logged pulse_id must be the ledger row's pulse_id")
        self.assertEqual({r["arm"] for r in rows}, {first["arm"]})

    def test_the_ledger_records_the_assignment_that_governed_the_rescue(self):
        control = self.value_with_arm("control_withheld")
        self.pulse(control)
        governed = self.d._salience_assignment["arm"]
        self.pulse(self.value_with_arm("proposed", start=control + 1))   # resolves the prior pulse's row
        rows = self.d._salience_ledger.recent(limit=5)
        arms = [r["arm"] for r in rows if r["pulse_id"] == "r1_1.seq1"]
        self.assertTrue(arms, "the governed pulse must be recorded")
        self.assertEqual(set(arms), {governed}, "every ledger row of the pulse carries the arm that governed it")

    def test_the_ledger_uses_the_governing_assignment_not_a_recomputation(self):
        """If the recorded arm were re-derived, a divergence between what governed the rescue
        and what the ledger says could never be detected. Hand over a governing assignment whose
        arm differs from what re-deriving the signature would give: the ledger must record it."""
        sig = "governing-signature"
        self.d._salience_pulse_seq = 0
        props = [{"fact_key": "open_loops", "change_kind": "changed"}]
        rederived = _sl.assign_arm(props, sig)[0]
        governing = "control_withheld" if rederived == "proposed" else "proposed"
        assignment = {"pulse_id": "r1_1.seq1", "pulse_signature": sig, "arm": governing,
                      "rows": [dict(props[0])], "broker_rescue": False}
        with mock.patch.dict(os.environ, LIVE_ENV, clear=True):
            self.d._record_salience_outcomes(props, {"note_chars": 0, "stored": False, "skip_reason": "x"},
                                            strategy="changed_since_last", pulse_signature=sig,
                                            cold_start=False, assignment=assignment)
            self.d._record_salience_outcomes([], {"note_chars": 0, "stored": False, "skip_reason": "x"},
                                            strategy="changed_since_last", pulse_signature="next",
                                            cold_start=False)
        rows = [r for r in self.d._salience_ledger.recent(limit=5) if r["pulse_id"] == "r1_1.seq1"]
        self.assertEqual([r["arm"] for r in rows], [governing])


class RescueArms(_Seam):
    def test_only_the_proposed_arm_can_be_rescued(self):
        props = [{"fact_key": "open_loops", "change_kind": "changed"}]
        with mock.patch.object(_sl, "assign_arm", lambda p, s, cold_start=False: ("cold_start", tuple(props))):
            self.assertFalse(self.d._assign_salience_arm(props, pulse_signature="s", cold_start=True)["broker_rescue"],
                             "cold_start is unrandomised: no rescue even if it ever had proposals")
        with mock.patch.object(_sl, "assign_arm", lambda p, s, cold_start=False: ("control_withheld", tuple(props))):
            self.assertFalse(self.d._assign_salience_arm(props, pulse_signature="s", cold_start=False)["broker_rescue"])
        with mock.patch.object(_sl, "assign_arm", lambda p, s, cold_start=False: ("proposed", tuple(props))):
            self.assertTrue(self.d._assign_salience_arm(props, pulse_signature="s", cold_start=False)["broker_rescue"])

    def test_an_assignment_failure_fails_closed(self):
        def boom(*a, **k):
            raise RuntimeError("assignment broke")
        with mock.patch.object(_sl, "assign_arm", boom):
            a = self.d._assign_salience_arm([{"fact_key": "open_loops", "change_kind": "changed"}],
                                            pulse_signature="s", cold_start=False)
        self.assertEqual((a["arm"], a["broker_rescue"]), ("assignment_error", False))

    def test_with_the_heartbeat_enabled_no_rescue_reaches_storage(self):
        """Pins the daemon contract under the owner's heartbeat-enabled posture: when the heartbeat
        returns HEARTBEAT_OK, _maybe_run_lean_idle_heartbeat returns HEARTBEAT_OK (which the cycle
        loop treats as a silent cycle that stores no thought). The heartbeat itself is stubbed, so
        this does not prove the real heartbeat always answers HEARTBEAT_OK; the live evidence is
        logs/maez.log (all enabled receipts silent) and 0 salience_rescue memories ever stored."""
        from daemon import maez_daemon as md
        result_holder = types.SimpleNamespace(stored=False, receipt={}, intercepted=True,
                                              return_text=md._HEARTBEAT_OK, skip_reason="ok")
        self.d.private_thoughts = None
        self.d._lean_idle_self_card_text = lambda: ""
        self.d._lean_idle_private_signal_summary = lambda: ""
        self.d._maybe_record_fresh_moment_receipt = lambda r: None
        env = dict(LIVE_ENV, MAEZ_LEAN_IDLE_HEARTBEAT_ENABLED="1")
        self.d._lean_idle_open_loops = lambda: {"loop": self.value_with_arm("proposed")}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("core.cognition.lean_idle_heartbeat.run_lean_idle_heartbeat", lambda **kw: result_holder):
            out = self.d._maybe_run_lean_idle_heartbeat({}, self.gate)
        self.assertEqual(out, md._HEARTBEAT_OK, "an enabled heartbeat makes the cycle silent: nothing is stored")

    def test_the_silent_cycle_branch_never_reaches_the_metabolic_store(self):
        """Static check of the cycle loop: the HEARTBEAT_OK branch clears the result before the
        store; storage happens only on the non-silent path."""
        src = (REPO / "daemon" / "maez_daemon.py").read_text()
        i = src.index("elif result.strip() == _HEARTBEAT_OK:")
        branch = src[i:src.index("            else:", i)]
        self.assertIn("result = None", branch)
        self.assertNotIn("_metabolic_store_cycle_thought", branch)


class TheBrokerIsLabelledLive(_Seam):
    def test_the_live_flag_name_enables_the_broker(self):
        from daemon import maez_daemon as md
        self.assertTrue(md._salience_broker_enabled({"MAEZ_SALIENCE_BROKER_ENABLED": "1"}))
        self.assertTrue(md._salience_broker_enabled({"MAEZ_SALIENCE_BROKER_SHADOW": "1"}),
                        "the legacy name in the owner's config keeps the broker on")
        self.assertFalse(md._salience_broker_enabled({}))

    def test_status_reports_live_not_shadow(self):
        v = self.value_with_arm("proposed")
        self.d._lean_idle_open_loops = lambda: {"loop": v}
        with mock.patch.dict(os.environ, LIVE_ENV, clear=True), \
                self.assertLogs("maez", level=logging.INFO) as logs:
            self.d._maybe_run_lean_idle_heartbeat({}, self.gate)
        receipt = next(json.loads(m.split("salience_assignment receipt=", 1)[1])
                       for m in logs.output if "salience_assignment receipt=" in m)
        self.assertEqual(receipt["mode"], "live")
        from core.cognition import salience_broker
        self.assertNotIn("shadow", (salience_broker.__doc__ or "").lower(),
                         "a component that decides durable memory must not describe itself as shadow")

    def test_no_daemon_code_names_the_broker_shadow(self):
        tree = ast.parse((REPO / "daemon" / "maez_daemon.py").read_text())
        names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        self.assertNotIn("_salience_broker_shadow_enabled", names)


class NothingTuned(unittest.TestCase):
    def test_assignment_rule_and_formula_are_unchanged(self):
        self.assertEqual(_sl.WITHHOLD_EVERY, 5)
        self.assertEqual(_sl.assign_arm([], "x")[0], "control_none")
        self.assertEqual(_sl.assign_arm([{"fact_key": "a", "change_kind": "b"}], "x", cold_start=True)[0], "cold_start")
        from core.memory.metabolic import CycleEvents
        self.assertEqual(evaluate_durability(CycleEvents(salience_marked=True)), (True, "salience_rescue"))
        self.assertEqual(evaluate_durability(CycleEvents()), (False, None))


if __name__ == "__main__":
    unittest.main()
