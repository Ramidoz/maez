# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""C1-b — recognition at the ACTUAL pre-planner percept.

The claim is narrow and anatomical:

    recognition can occur from the percept available BEFORE the action
    planner begins cognition.

It is NOT a claim that the nominated memory is correct, useful, subtle or
causally influential. A poor nomination witnesses the seam as well as a good
one. Nothing nominated may reach the planner or synthesis prompt.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from core.learning.pre_planner_recognition import (
    PRE_PLANNER_FLAG,
    PerceptCandidate,
    nominate_at_percept,
)

ROOT = Path(__file__).resolve().parents[1]
SEAM = ROOT / "daemon/inbound_core.py"


def _cands():
    return [
        PerceptCandidate(artifact_id="a" * 36, ts="2026-01-01T00:00:00+00:00",
                         text="boba tea and the gym"),
        PerceptCandidate(artifact_id="b" * 36, ts="2026-02-01T00:00:00+00:00",
                         text="unrelated material"),
    ]


def _call(**kw):
    args = dict(percept_text="thinking about boba again",
                percept_trace_id="trace-1", cutoff="2026-03-01T00:00:00+00:00",
                candidates=_cands(), enabled=True)
    args.update(kw)
    return nominate_at_percept(**args)


# ---------------- the receipt ----------------

def test_the_receipt_records_the_stage_as_the_pre_planner_percept(tmp_path):
    r = _call(sink_path=tmp_path / "r.jsonl")
    assert r["enumerated_at_stage"] == "pre_planner_percept"


def test_the_receipt_carries_identity_hash_cutoff_and_coverage(tmp_path):
    r = _call(sink_path=tmp_path / "r.jsonl")
    for k in ("percept_trace_id", "percept_text_sha256", "corpus_cutoff",
              "recognizer", "nominations", "coverage", "candidate_count"):
        assert k in r, f"receipt missing {k}"
    assert len(r["percept_text_sha256"]) == 64


def test_the_receipt_never_contains_the_percept_text_or_candidate_text(tmp_path):
    r = _call(sink_path=tmp_path / "r.jsonl")
    blob = json.dumps(r)
    assert "thinking about boba again" not in blob
    assert "boba tea and the gym" not in blob
    for n in r["nominations"]:
        assert set(n) == {"artifact_id", "score", "rank", "has_revision_ancestry"}


def test_nominated_ids_are_full_never_abbreviated(tmp_path):
    r = _call(sink_path=tmp_path / "r.jsonl")
    for n in r["nominations"]:
        assert len(n["artifact_id"]) == 36 and "…" not in n["artifact_id"]


# ---------------- the boundaries ----------------

def test_a_candidate_at_or_after_the_cutoff_makes_the_pass_refuse(tmp_path):
    future = _cands() + [PerceptCandidate(artifact_id="c" * 36,
                                          ts="2026-06-01T00:00:00+00:00", text="later")]
    r = _call(candidates=future, sink_path=tmp_path / "r.jsonl")
    assert r["coverage"] == "refused_leakage"
    assert r["nominations"] == []


def test_the_pass_is_flag_gated_and_silent_when_off(tmp_path):
    assert _call(enabled=False, sink_path=tmp_path / "r.jsonl") is None


def test_the_pass_never_raises_into_the_turn(tmp_path):
    r = _call(candidates=None, sink_path=tmp_path / "r.jsonl")
    # G4, 2026-09-05: coverage is three-state and a caller that does not say
    # what it knew gets `unknown`, never `complete`. Operational failure moved
    # to its own dimension.
    assert r is not None
    assert r["coverage"] in {"unknown", "incomplete", "complete", "refused_leakage"}
    assert r.get("operation") in {"ok", "failed", None}


def test_an_empty_store_witnesses_the_seam_honestly(tmp_path):
    r = _call(candidates=[], sink_path=tmp_path / "r.jsonl")
    assert r["candidate_count"] == 0 and r["nominations"] == []
    # G4: an empty LIST is not a known-complete POPULATION. The caller did not
    # declare what it knew, so coverage is `unknown` — the whole point of the
    # three-state repair.
    assert r["coverage"] == "unknown"


# ---------------- the seam itself ----------------

def _seam_func():
    tree = ast.parse(SEAM.read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            src = ast.dump(node)
            if "nominate_at_percept" in src and "run_brain_loop" in src:
                return node
    return None


def test_recognition_runs_before_the_planner_in_the_same_function():
    fn = _seam_func()
    assert fn is not None, "no function contains both the nomination and the planner"
    nom = min(n.lineno for n in ast.walk(fn)
              if isinstance(n, ast.Name) and n.id == "nominate_at_percept")
    plan = min(n.lineno for n in ast.walk(fn)
               if isinstance(n, ast.Attribute) and n.attr == "run_brain_loop")
    assert nom < plan, f"recognition at line {nom} must precede the planner at {plan}"


def test_no_nomination_result_is_passed_into_the_planner():
    """The seam may RUN recognition; it may not FEED it to cognition."""
    fn = _seam_func()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "run_brain_loop":
            dumped = ast.dump(node)
            for banned in ("_c1b", "nomination", "nominate_at_percept"):
                assert banned not in dumped, f"{banned} reaches the planner call"

def test_the_seam_uses_the_canonical_inbound_identity_not_a_lookalike():
    """The receipt must carry event_identity — the inbound turn's own id.

    2026-09-03: the first wiring read getattr(turn, "trace_id", ""), which does
    not exist on that object, so five natural receipts recorded an empty id and
    could only be joined to their turns by percept hash. Content agreement is
    evidence; identity linkage is proof of ancestry.
    """
    fn = _seam_func()
    call = None
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "nominate_at_percept":
            call = node
    assert call is not None
    kw = {k.arg: ast.dump(k.value) for k in call.keywords}
    assert "percept_trace_id" in kw
    assert "event_identity" in kw["percept_trace_id"], (
        "the receipt must carry the canonical event_identity"
    )
    assert "trace_id" not in kw["percept_trace_id"], "turn.trace_id does not exist"
    assert "sha256" not in kw["percept_trace_id"], "identity must not be a text-hash lookup"

class SinkIsAnAuthorityBoundary:
    """A witness sink is an authority boundary.

    2026-09-03 incident: the organ resolved sink_path=None to the live
    evidence file, so ordinary test runs of handle_message wrote 30 fixture
    receipts into logs/pre_planner_recognition.jsonl beside 5 natural ones.

        A code path must not acquire authority to write into the live
        evidence sink merely because the caller omitted an argument.

    The fix is NOT to detect pytest inside production machinery — that is
    another hidden context-sensitive behaviour, and the next harness that
    is not pytest contaminates the sink again. The destination is an
    explicit dependency of the caller.
    """


def test_omitting_the_sink_is_a_loud_error_not_a_live_write():
    with pytest.raises(TypeError):
        nominate_at_percept(                      # noqa: PIE790 - sink omitted on purpose
            percept_text="x", percept_trace_id="t",
            cutoff="2026-03-01T00:00:00+00:00", candidates=[], enabled=True,
        )


def test_the_organ_cannot_name_the_production_destination():
    """The recognition organ must not know where the live evidence lives."""
    src = (ROOT / "core/learning/pre_planner_recognition.py").read_text()
    assert "pre_planner_recognition.jsonl" not in src
    assert "logs_dir" not in src


def test_importing_production_code_grants_no_write_authority():
    """Only the running daemon may hold the live sink; an import may not."""
    from core.learning.pre_planner_recognition import live_sink

    assert live_sink() is None


def test_only_the_composition_root_names_the_live_sink():
    """Only startup arms the sink. Two cockpit projections read the same file."""
    filename = "pre_planner_recognition.jsonl"
    daemon = "daemon/maez_daemon.py"
    readers = {"core/cockpit/life.py", "core/cockpit/turn.py"}
    named = {}
    setters = []
    arms = []
    for path in list(ROOT.glob("core/**/*.py")) + list(ROOT.glob("daemon/**/*.py")):
        src = path.read_text()
        if filename not in src and "set_live_sink" not in src:
            continue
        name = path.relative_to(ROOT).as_posix()
        if filename in src:
            named[name] = src.count(filename)
        tree = ast.parse(src)
        aliases = {alias.asname or alias.name for node in ast.walk(tree)
                   if isinstance(node, (ast.Import, ast.ImportFrom))
                   for alias in node.names if alias.name.split(".")[-1] == "pre_planner_recognition"}
        for node in ast.walk(tree):
            if (isinstance(node, ast.ImportFrom)
                    and (node.module or "").split(".")[-1] == "pre_planner_recognition"):
                setters.extend((name, a.asname or a.name) for a in node.names if a.name == "set_live_sink")
            if isinstance(node, ast.Attribute) and node.attr == "set_live_sink":
                receiver = ast.unparse(node.value)
                assert receiver not in aliases and receiver.split(".")[-1] != "pre_planner_recognition", name
            if (name == daemon and isinstance(node, ast.FunctionDef)
                    and node.name == "_arm_live_witness_sinks"):
                assignment, = (stmt for stmt in node.body if isinstance(stmt, ast.Assign)
                               and isinstance(stmt.value, ast.BinOp) and isinstance(stmt.value.op, ast.Div)
                               and isinstance(stmt.value.right, ast.Constant) and stmt.value.right.value == filename)
                binding, = assignment.targets
                assert isinstance(binding, ast.Name)
                for call in ast.walk(node):
                    if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                            and call.func.id == "set_live_sink"):
                        argument, = call.args
                        assert assignment.lineno < call.lineno and not call.keywords
                        assert isinstance(argument, ast.Name) and argument.id == binding.id
                        arms.append(call)
            if name in readers and isinstance(node, ast.Call):
                method = getattr(node.func, "attr", getattr(node.func, "id", None))
                assert method not in {"set_live_sink", "write_text", "write_bytes", "touch", "unlink"}
                if method == "open":
                    assert isinstance(node.func, ast.Attribute)
                    assert node.args and ast.literal_eval(node.args[0]) == "rb"
    assert named == dict.fromkeys(readers | {daemon}, 1)
    assert setters == [(daemon, "set_live_sink")]
    assert len(arms) == 1


def test_both_cockpit_projections_only_read_recognition(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo

    from core.cockpit import life, turn
    from core.learning.pre_planner_recognition import live_sink

    row = {"percept_text_sha256": "fixture"}
    sink = tmp_path / "pre_planner_recognition.jsonl"
    original = (json.dumps(row) + "\n").encode()
    sink.write_bytes(original)
    opens = []
    real_open = Path.open

    def observe(path, mode="r", *args, **kwargs):
        if path == sink:
            opens.append(mode)
            assert mode == "rb"
        return real_open(path, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        # Even an enabled recognition organ does not grant the cockpit a sink.
        patch.setenv(PRE_PLANNER_FLAG, "1")
        patch.setattr(Path, "open", observe)
        result = life.build_life(life.CockpitLifePaths(tmp_path, tmp_path), tz=ZoneInfo("UTC"))
        assert result["sources"]["pre_planner_recognition"]["status"] == "ok"
        assert opens == ["rb"]
        rows, _ = turn._recognition_for_trace(
            turn.CockpitTurnPaths(tmp_path).recognition,
            percept_hash="fixture", trace_at=None, max_bytes=4096,
        )
        assert rows == [row]
        assert opens == ["rb", "rb"]
    assert sink.read_bytes() == original
    assert live_sink() is None


def test_a_none_sink_writes_nothing(tmp_path):
    r = nominate_at_percept(percept_text="x", percept_trace_id="t",
                            cutoff="2026-03-01T00:00:00+00:00", candidates=[],
                            enabled=True, sink_path=None)
    assert r is not None


def test_an_explicit_sink_writes_exactly_one_line(tmp_path):
    sink = tmp_path / "r.jsonl"
    _call(sink_path=sink)
    assert len([l for l in sink.read_text().splitlines() if l.strip()]) == 1


def test_the_durable_receipt_makes_no_claim_about_its_own_persistence(tmp_path):
    """A record cannot truthfully attest to the success of the write that
    creates it.

    2026-09-03: receipt["receipt_written"] = _write(receipt, ...) serialized
    the dict BEFORE assigning the result, so every durable row said
    receipt_written=false while demonstrably existing. Persistence is proved
    by the write artifact, never by a pre-write assertion inside itself.
    """
    sink = tmp_path / "r.jsonl"
    _call(sink_path=sink)
    stored = json.loads(sink.read_text().splitlines()[0])
    for banned in ("receipt_written", "persisted", "write_ok", "stored"):
        assert banned not in stored, f"{banned} is a self-referential persistence claim"


def test_write_reports_persistence_out_of_band_with_the_line_hash(tmp_path):
    import hashlib

    from core.learning.pre_planner_recognition import _write

    sink = tmp_path / "r.jsonl"
    result = _write({"a": 1}, sink)
    assert set(result) == {"persisted", "line_sha256", "sink"}
    assert result["persisted"] is True
    line = sink.read_text().splitlines()[0]
    assert result["line_sha256"] == hashlib.sha256(line.encode()).hexdigest()


def test_write_to_no_sink_reports_not_persisted_and_no_hash():
    from core.learning.pre_planner_recognition import _write

    result = _write({"a": 1}, None)
    assert result["persisted"] is False and result["line_sha256"] == ""

