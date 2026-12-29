"""Option B through the native action, disposable guests and delayed wake outcome."""

from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.actions.action_engine import _REMEMBER_TURN_STATE
from core.cognition import capability_discovery as discovery, capability_router as router
from core.cognition.capability_discovery import registry as real_registry
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.plastic.belief_ledger import digest
from core.self_dev.skill_guest import canonical
from tests.test_move5_skills import (
    ACTION,
    MERGE,
    TRAIN,
    _Boundary,
    _assert_wake_credit,
    _call7,
    _reply7,
    _saturate_progress,
    call,
    candidate,
    engine as engine,
    good,
    isolate as isolate,
    live8 as live8,
    manifest,
    wake as wake,
    workshop,
)

BUG = MERGE.replace("max(end,b)", "b")
CASES = TRAIN + [dict(input=[], expected=0)]
GEN = """def generate(rng):
    return [sorted([rng.randrange(12), rng.randrange(12)]) for _ in range(4)]
"""
CHECK = """def check(inp, out):
    return out == len({i for a,b in inp for i in range(a,b)})
"""
FIRST = [[1, 10], [0, 11], [3, 4], [2, 3]]


def stress(**params):
    return dict(
        dict(
            operation="stress_test",
            name="coverage",
            generator_source=GEN,
            invariant_source=CHECK,
            count=50,
            seed=42,
        ),
        **params,
    )


def journal(tmp_path):
    with closing(sqlite3.connect(tmp_path / ".workshop_skills/test.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        assert not db.execute("SELECT * FROM runs").fetchall()
        assert not db.execute("SELECT * FROM forecasts").fetchall()
        return [dict(row) for row in db.execute("SELECT * FROM stress_tests ORDER BY rowid")]


def failure(engine, **overrides):
    result = call(engine, **stress(**overrides))
    assert not result.success and not result.execution_completed
    assert result.execution_started and len(result.error) <= PLANNER_EVIDENCE_BUDGET
    report = json.loads(result.error)
    assert report["ok"] is False and not router.observation_ok(ACTION, result.error)
    return report


def test_counterexample_replay_and_revision(engine, tmp_path):
    assert good(engine, **candidate(BUG, cases=CASES))["passed"] == 3
    report = failure(engine)
    assert (report["seed"], report["passed"], report["failed"]) == (42, 28, 22)
    assert report["first_counterexample"] == dict(index=0, input=FIRST, output=12)
    (row,) = journal(tmp_path)
    assert row["root"] and row["at"] and row["attempt"] == 1
    assert (row["seed"], row["count"], row["passed"], row["failed"]) == (42, 50, 28, 22)
    assert row["generator_sha256"] == digest(GEN)
    assert row["invariant_sha256"] == digest(CHECK)
    assert row["first_counterexample_input_sha256"] == digest(canonical(FIRST))
    evidence = json.loads(row["witness"])
    assert evidence["report"] == report
    assert [w["substrate"] for w in evidence["stages"]] == ["workshop_bwrap"] * 3

    assert good(engine, **candidate(cases=CASES))["version"] == 2
    green = good(engine, **stress())
    assert (green["version"], green["passed"], green["failed"]) == (2, 50, 0)
    assert router.observation_ok(ACTION, json.dumps(green))
    old, new = good(engine, operation="list", query="INTERVAL")["skills"]
    assert [(s["stress_passed"], s["stress_failed"]) for s in (old, new)] == [(28, 22), (50, 0)]
    for s in (old, new):
        assert s["solo_passed"] == s["solo_failed"] == 0
        assert s["last_stress_seed"] == 42 and s["reliability"] == 0.5 and s["passed"] == 3
    assert failure(engine, version=1) == report
    records = journal(tmp_path)
    assert records[0] == row and [r["attempt"] for r in records] == [1, 2, 1]
    assert good(engine, operation="list")["skills"][0]["stress_failed"] == 44


@pytest.mark.parametrize("broken", [True, False])
def test_stress_wake_credit(engine, wake, monkeypatch, tmp_path, broken):
    daemon, chat, *_, bus = wake
    _saturate_progress(bus, monkeypatch)
    monkeypatch.setattr(discovery, "registry", real_registry)
    good(engine, **candidate(BUG if broken else MERGE, cases=CASES))
    daemon._get_public_context.return_value = ""
    engine.execute_pending = engine.execute_tier2_pending = Mock(return_value=[])
    daemon.actions = engine
    del daemon._route_capability_nomination
    sink = tmp_path / "nominations.jsonl"
    monkeypatch.setenv(router.CAPABILITY_FLAG, "1")
    monkeypatch.setattr(router, "_LIVE_SINK", sink)
    monkeypatch.setattr(
        manifest, "build_manifest", lambda **kw: [SimpleNamespace(capability=ACTION)]
    )
    question = _call7(ACTION, **stress())
    first = _reply7(question)
    first.pass_id = "ip_abcd0123456789ab"
    chat.side_effect = [first, _reply7(question), _reply7("DONE")]
    with pytest.raises(_Boundary):
        daemon._loop()
    receipt = json.loads(sink.read_text())
    assert not receipt["params"] and receipt["executed"] is not broken
    rendered = router.render_result_for_cognition(SimpleNamespace(**receipt))
    assert "<<EXT:" in rendered and (
        "first_counterexample" in rendered if broken else "passed" in rendered
    )
    _assert_wake_credit(wake, observed=not broken, expected_reward=-0.30 if broken else 1.50)


def test_three_private_guests_pinned_dependency_and_host_owned_pairs(engine, monkeypatch):
    monkeypatch.setenv("HOST_ONLY_FIXTURE", "secret")
    source = """import os, socket, importlib
def run(x):
    if x is None: return 1
    def denied(f):
        try: f()
        except (ImportError, OSError): return True
        return False
    x.clear()
    return [denied(lambda: importlib.import_module("skills.generator")),
            denied(lambda: importlib.import_module("skills.invariant")),
            denied(lambda: open("/workspace/skills/invariant.py","w")),
            denied(lambda: socket.create_connection(("192.0.2.1",443),.1)),
            "HOST_ONLY_FIXTURE" not in os.environ,
            not any(os.path.exists(p) for p in ["/proc","/dev","/tmp/shared"]),
            {"ok":True, "passed":128}]
"""
    cases = [dict(input=None, expected=1)]
    good(engine, **candidate(source, name="probe", cases=cases))
    good(
        engine, **candidate("from skills.probe import run", dependencies={"probe": 1}, cases=cases)
    )
    good(engine, **candidate("def run(x): return 1", name="probe", cases=cases))
    original = workshop.workshop_exec
    mounts = []

    def inspect(root, **kwargs):
        assert kwargs["skill_guest"] and kwargs["workspace_read_only"]
        mounts.append({f.read_text() for f in (root / "skills").glob("*.py") if f.stat().st_size})
        return original(root, **kwargs)

    monkeypatch.setattr(workshop, "workshop_exec", inspect)
    generator = "def generate(rng): open('/tmp/shared','w').close(); return [7]"
    checker = "def check(inp,out): return inp == [] or out == 1"
    report = failure(engine, generator_source=generator, invariant_source=checker, count=64)
    assert mounts == [{generator}, {source, "from skills.probe import run"}, {checker}]
    assert report["failed"] == 64
    assert report["first_counterexample"]["input"] == [7]
    assert report["first_counterexample"]["output"] == [True] * 6 + [{"ok": True, "passed": 128}]


def test_filtered_pages_and_taint(engine, monkeypatch):
    for i in range(6):
        monkeypatch.setattr(_REMEMBER_TURN_STATE, "saw_external_web", i == 3)
        good(
            engine,
            **candidate(
                name=f"span_{i}", purpose="Measure" if i != 1 else "Other", cases=TRAIN[:1]
            ),
        )
    monkeypatch.setattr(_REMEMBER_TURN_STATE, "saw_external_web", False)
    assert good(engine, operation="list", query="SPAN_3")["web_tainted"]
    assert good(engine, operation="list", query="integer PAIRS")["skills"]
    assert good(engine, operation="list", query="endpoints")["skills"]
    assert not good(engine, operation="list", query="def run")["attempts"]
    assert not good(engine, operation="list", name="span_1", query="measure")["skills"]
    offset, names = 0, []
    while offset is not None:
        page = good(engine, operation="list", query="measure", offset=offset)
        assert len(json.dumps(page)) <= PLANNER_EVIDENCE_BUDGET
        for row in page["skills"]:
            assert row["stress_passed"] == row["stress_failed"] == 0
            names.append(row["name"])
        offset = page["next_offset"]
        assert offset is None or offset == len(names) <= 5
    assert names == ["span_0", "span_2", "span_3", "span_4", "span_5"]
    monkeypatch.setattr(_REMEMBER_TURN_STATE, "saw_external_web", False)
    assert failure(engine, name="span_3", invariant_source="def check(i,o): return False")[
        "web_tainted"
    ]
    assert _REMEMBER_TURN_STATE.saw_external_web


def test_strict_arguments_and_defaults(engine, monkeypatch):
    good(engine, **candidate())
    with monkeypatch.context() as m:
        launch = Mock(side_effect=AssertionError("invalid parameters admitted"))
        m.setattr(workshop, "workshop_exec", launch)
        for overrides, reason in [
            (dict(count=129), "count"),
            (dict(count=0), "count"),
            (dict(count=True), "count"),
            (dict(seed=True), "seed"),
            (dict(seed="1"), "seed"),
            (dict(seed=2**63), "seed"),
            (dict(seed=1.0), "seed"),
            (dict(version=3), "verified"),
            (dict(name="absent"), "verified"),
            (dict(generator_source=" "), "generator_source"),
            (dict(invariant_source="x" * 32769), "invariant_source"),
            (dict(input=1), "fields"),
            (dict(unexpected=1), "unexpected"),
        ]:
            result = call(engine, **stress(**overrides))
            assert not result.success and reason in result.error
        assert not call(engine, operation="list", query=123).success
        launch.assert_not_called()
    params = stress()
    del params["count"], params["seed"]
    default = good(engine, **params)
    assert (default["passed"], default["seed"]) == (32, 0)
    assert good(engine, **stress(count=128, seed=-1))["passed"] == 128


def test_untrusted_guest_faults_and_bounded_failure(engine, tmp_path):
    good(engine, **candidate())
    for bad in [
        dict(generator_source="def generate(rng): return float('nan')"),
        dict(invariant_source="def check(i,o): return 1"),
        dict(invariant_source="def check(i,o): raise ValueError()"),
        dict(generator_source="def generate(rng): print('[]'); return []"),
        dict(generator_source="def generate(rng): return [[2,1]]"),
    ]:
        assert failure(engine, **bad)["passed"] == 0
    assert len(journal(tmp_path)) == 5
    report = failure(
        engine,
        generator_source="def generate(rng): return [[0,1]]*2000",
        invariant_source="def check(i,o): return False",
        count=1,
    )
    assert report["first_counterexample"]["output"] == 1
    assert report["first_counterexample"]["input_truncated"] is True


def test_cached_views_follow_stress_and_revision():
    views = discovery.SkillViews()
    seen = {"list": 1, "stress": 2}
    views.record(seen, "list", dict(operation="list", query="interval"), ok=True)
    views.record(seen, "stress", stress(), ok=False)
    assert seen == {"stress": 2}
    views.record(seen, "verify", candidate(), ok=True)
    assert not seen


def test_reject_substituted_or_missing_batch(engine, tmp_path):
    for payload in ("[]", '[[0,"wrong",1]]'):
        source = f"""import os
def run(x):
    if x is None: return 1
    print({payload!r}, flush=True)
    os._exit(0)
"""
        good(engine, **candidate(source, cases=[dict(input=None, expected=1)]))
        report = failure(engine, count=1, invariant_source="def check(i,o): return True")
        assert report["error_stage"] == "skill" and report["passed"] == 0
    assert len(journal(tmp_path)) == 2


def test_timeout_journaled_without_inventing_verdicts(engine, tmp_path):
    good(engine, **candidate())
    report = failure(engine, generator_source="def generate(rng):\n    while True: pass")
    assert report["error_stage"] == "generator" and report["skipped"] == 50
    (row,) = journal(tmp_path)
    assert json.loads(row["witness"])["stages"][0]["timed_out"]


def test_planner_receives_contained_counterexample(engine, monkeypatch):
    from core.brain import brain_loop
    from core.learning import consequence_memory
    from tests.test_slice7_unblock_cognition import _s7_plan_response

    good(engine, **candidate(BUG, cases=CASES))
    monkeypatch.setattr(consequence_memory, "relevant", lambda *a, **kw: [])
    monkeypatch.setattr(brain_loop, "_dispatcher_enabled", lambda *_: False)
    calls = [_call7(ACTION, **stress()), "DONE"]
    chat = Mock(side_effect=[_s7_plan_response(text) for text in calls])
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    brain_loop.run_brain_loop(
        "What happened on the interval cases?",
        action_engine=engine,
        get_pipeline=None,
        user_id="fixture",
        model="fixture",
        max_iters=2,
        return_structured=True,
    )
    last = str(chat.call_args.kwargs["messages"])
    assert "<<EXT:" in last and "first_counterexample" in last and '"output": 12' in last
    (event,) = consequence_memory.recent(kind="tool_failure")
    assert "first_counterexample" not in event.outcome


def test_discovery_contract_and_interface_fit(engine):
    contract = json.loads(discovery.describe(engine, operation="contract", name=ACTION))
    assert "stress_test" in contract["parts"][0] and "query" in contract["parts"][0]
    offset, fields = 0, set()
    while offset is not None:
        page = json.loads(
            discovery.describe(engine, operation="detail", name=ACTION, offset=offset)
        )
        assert not page.get("not_delivered")
        fields.update(field["name"] for field in page["entry"]["interface"])
        offset = page["entry"]["next_interface_offset"]
    assert {"generator_source", "invariant_source", "seed", "count", "query"} <= fields


def test_stress_metadata_retains_external_origin(engine, monkeypatch):
    good(engine, **candidate())
    monkeypatch.setattr(_REMEMBER_TURN_STATE, "saw_external_web", True)
    assert good(engine, **stress())["web_tainted"]
    monkeypatch.setattr(_REMEMBER_TURN_STATE, "saw_external_web", False)
    page = good(engine, operation="list", query="coverage integer")
    assert page["web_tainted"] and page["skills"][0]["web_tainted"]


def test_both_values_escaped_and_large(engine):
    good(engine, **candidate("def run(x): return x", cases=[dict(input=1, expected=1)]))
    report = failure(
        engine,
        generator_source="def generate(rng): return chr(92)*10000",
        count=1,
        invariant_source="def check(i,o): return False",
    )
    example = report["first_counterexample"]
    assert example["input_truncated"] and example["output_truncated"]
    assert example["input_sha256"] == example["output_sha256"]


def test_deep_guest_json_fails_with_stage_witness(engine, tmp_path):
    good(engine, **candidate("def run(x): return 1", cases=[dict(input=None, expected=1)]))
    generator = """def generate(rng):
    x = []
    for _ in range(500):
        x = [x]
    return x
"""
    report = failure(
        engine, generator_source=generator, count=1, invariant_source="def check(i,o): return True"
    )
    assert report["error_stage"] == "generator" and report["status"] == "invalid_output"
    (row,) = journal(tmp_path)
    assert json.loads(row["witness"])["report"] == report


def test_checker_outage_keeps_known_skill_failure(engine, tmp_path):
    good(engine, **candidate())
    source = """def generate(rng):
    return [[2, 1]] if rng.randrange(2) else []
"""
    report = failure(
        engine, generator_source=source, invariant_source="raise ValueError()", count=3
    )
    assert report["error_stage"] == "invariant"
    assert (report["passed"], report["failed"], report["skipped"]) == (0, 1, 2)
    assert report["first_counterexample"] == dict(index=2, input=[[2, 1]], error="skill")
    (row,) = journal(tmp_path)
    assert row["failed"] == 1
