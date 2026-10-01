"""Stage 1 transition record, shadow only: decision frame -> action attempt -> mechanically
witnessed outcome. Design: docs/superpowers/specs/2026-09-30-stage1-transition-shadow-design.md.

No predictor, no learning, no consumer, no behaviour change. Readers live in
core.transitions.projection and are class-explicit: joins_of_class(atoms, join_class) and
project(atoms, live_process_instance).

Frame phase (owner amendment A2): every frame is a pre_execution_state record written where
the engine dispatches the action (action_engine._execute_action, before its gates). It is
never a planner-decision snapshot. Queued (tier 1-3) and card-gated actions are dispatched
minutes, or an owner approval, after the upstream decision, so a frame cannot evidence what
information existed when that decision was made. "decision_frame" is the spec's atom-kind
name only; semantic_phase governs its meaning.
"""
