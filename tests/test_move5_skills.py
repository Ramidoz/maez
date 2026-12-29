"""Scripted offline choices, real native dispatch, bwrap, provenance and reward."""

from hashlib import sha256
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.cognition import capability_discovery as discovery, capability_manifest as manifest
from core.cognition import capability_router as router
from core.cognition.capability_discovery import registry as real_registry
from core.self_dev import frontier_advisor, frontier_allowance, workshop_runtime as workshop
from tests.test_deliberate_web_search import engine as engine
from tests.test_slice7_unblock_cognition import _call7, _reply7
from tests.test_slice8a_continuity_and_reasoning_posture import live8 as live8
from tests.test_watchdog_standby_and_attention import (
    _Boundary,
    _assert_wake_credit,
    _saturate_progress,
    wake as wake,
)

ACTION = "workshop_skill"
BASE = "def run(rows): return sum(b-a for a,b in rows)"
MERGE = """def run(rows):
    end = None
    total = 0
    for a, b in sorted(rows):
        if b < a:
            raise ValueError()
        total += b-a if end is None else max(0, b-max(a,end))
        end = b if end is None else max(end,b)
    return total
"""
TRAIN = [{"input": [[1, 3]], "expected": 2}, {"input": [[3, 5], [2, 4]], "expected": 3}]
HELD = [
    ([[-4, 1], [-3, 0], [2, 2]], 5),
    ([[2, 7], [1, 2], [1, 2]], 6),
    ([[8, 9], [0, 5], [2, 6], [8, 9]], 7),
    ([], 0),
]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    for name in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CONFIG", "MAEZ_CACHE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("MAEZ_FRONTIER_ALLOWANCE_DB", str(tmp_path / "allowance.db"))
    monkeypatch.setenv("MAEZ_FRONTIER_CONSULT_ENABLED", "0")
    monkeypatch.setenv("MAEZ_SUBJECTIVE_DURATION_LOG", str(tmp_path / "duration.jsonl"))
    monkeypatch.setattr(workshop, "DEFAULT_WAKES_DB", tmp_path / "wakes.db")
    monkeypatch.setattr(workshop, "DEFAULT_WORKSHOP_DIR", tmp_path / "workshop")
    from core.actions.action_engine import _REMEMBER_TURN_STATE

    monkeypatch.setattr(_REMEMBER_TURN_STATE, "saw_external_web", False, raising=False)
    monkeypatch.setattr("core.actions.action_engine.BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr("core.grounding_judge.judge", Mock(return_value=[]))
    monkeypatch.setattr(frontier_advisor, "_request", Mock(side_effect=AssertionError("offline")))


def candidate(source=MERGE, **kw):
    return dict(
        dict(
            operation="verify",
            name="coverage",
            purpose="Length of interval union",
            contract="list of integer pairs to integer",
            limitations="ordered endpoints",
            provenance_origin="maez_solo",
            source=source,
            cases=TRAIN,
        ),
        **kw,
    )


def call(engine, **params):
    return discovery.dispatch_selected(engine, ACTION, params)


def good(engine, **params):
    result = call(engine, **params)
    assert result.success, result.error
    return json.loads(result.output)


def invoke(engine, data, **kw):
    return good(engine, operation="invoke", name="coverage", input=data, **kw)


def test_transfer_then_composition(engine, monkeypatch, tmp_path):
    # Same control code in Bubblewrap. No skill or grant in the initial condition.
    assert good(engine, operation="list")["skills"] == []
    # Separate control journal. No held-out inputs enter the apprenticeship.
    with monkeypatch.context() as control_only:
        control_only.setattr(workshop, "DEFAULT_WORKSHOP_DIR", tmp_path / "control")
        control = call(
            engine, **candidate(BASE, cases=[dict(input=x, expected=y) for x, y in HELD])
        )
    assert not control.success and "passed=1 failed=3" in control.error
    frontier_advisor._request.assert_not_called()
    allowance = frontier_allowance.FrontierAllowance()
    allowance.provision()
    monkeypatch.setenv("MAEZ_FRONTIER_CONSULT_ENABLED", "1")
    hint = "Sort by start and count only the part beyond the rightmost endpoint."

    def fake_proxy(provider, prompt, request_id):
        assert allowance.claim_dispatch(provider, request_id, sha256(prompt.encode()).hexdigest())
        return hint, "fixture-model"

    transport = Mock(side_effect=fake_proxy)
    monkeypatch.setattr(frontier_advisor, "_request", transport)
    advice = discovery.dispatch_selected(
        engine,
        "consult_frontier",
        dict(
            question="How can overlapping integer intervals be combined?",
            subject_kind="public_topic",
        ),
    )
    assert advice.success and advice.frontier_receipt["trust_tier"] == "untrusted"
    assert hint in advice.output and transport.call_count == 1
    credit = dict(
        provenance_origin="frontier_assisted",
        frontier_receipt=advice.frontier_receipt["receipt_id"],
    )
    red = call(engine, **candidate(BASE, **credit))
    assert not red.success and "passed=1 failed=1" in red.error
    assert not call(engine, operation="invoke", name="coverage", input=[]).success
    assert good(engine, operation="list")["web_tainted"]
    green = good(engine, **candidate(**credit))
    assert green["version"] == 1 and green["passed"] == 2 and green["failed"] == 0
    assert green["provenance_origin"] == "frontier_assisted" and green["web_tainted"]
    assert green["frontier_receipt"] == credit["frontier_receipt"]
    allowance.revoke()
    monkeypatch.setenv("MAEZ_FRONTIER_CONSULT_ENABLED", "0")
    offline = Mock(side_effect=AssertionError("consultation during transfer"))
    monkeypatch.setattr(frontier_advisor, "consult", offline)
    for x, y in HELD:
        result = invoke(engine, x, expected=y)
        assert result["result"] == y and result["web_tainted"]
    composite = good(
        engine,
        **candidate(
            "from skills.coverage import run as cover\ndef run(x): return x[0] * cover(x[1])",
            name="cost",
            dependencies={"coverage": 1},
            purpose="Cost by covered length",
            contract="rate and pairs to integer",
            cases=[dict(input=[2, [[0, 1]]], expected=2)],
        ),
    )
    assert composite["web_tainted"] and composite["dependencies"] == {"coverage": 1}
    for x, y in HELD[:2]:
        assert (
            good(engine, operation="invoke", name="cost", input=[3, x], expected=3 * y)["result"]
            == 3 * y
        )
    skills = good(engine, operation="list", name="coverage")
    (row,) = skills["skills"]
    assert row["solo_passed"] == 4 and row["solo_failed"] == 0
    assert row["reliability"] == pytest.approx(5 / 6)
    assert (
        row["purpose"] == candidate()["purpose"] and row["provenance_origin"] == "frontier_assisted"
    )
    assert hint not in str(skills) and "def run" not in str(skills)
    assert [r["failed"] for r in skills["attempts"]] == [1, 0]
    offline.assert_not_called()
    assert transport.call_count == 1


def test_revision_and_pinned_dependency(engine):
    good(engine, **candidate())
    good(
        engine,
        **candidate("from skills.coverage import run", name="linked", dependencies={"coverage": 1}),
    )
    bad = [[9, 1]]
    failed = call(engine, operation="invoke", name="coverage", input=bad)
    assert not failed.success and not failed.execution_completed
    wrong = call(engine, operation="invoke", name="coverage", input=[], expected=1)
    assert not wrong.success
    assert not router.observation_ok(ACTION, wrong.error)
    v2 = "def run(rows):\n    rows = [sorted(pair) for pair in rows]\n" + MERGE.split("\n", 1)[1]
    good(
        engine,
        **candidate(
            v2, limitations="finite integer pairs", cases=TRAIN + [dict(input=bad, expected=8)]
        ),
    )
    assert invoke(engine, bad)["result"] == 8
    assert not call(engine, operation="invoke", name="linked", input=bad).success
    old, new = good(engine, operation="list", name="coverage")["skills"]
    assert (old["version"], old["solo_failed"], old["solo_passed"], old["reliability"]) == (
        1,
        2,
        0,
        0.25,
    )
    assert (new["version"], new["solo_passed"], new["solo_failed"]) == (2, 1, 0)
    assert old["source_sha256"] != new["source_sha256"]
    assert invoke(engine, [], version=1)["result"] == 0


def test_real_isolation(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("HIDDEN_TEST_KEY", "invisible")
    workshop.DEFAULT_WORKSHOP_DIR.mkdir()
    (workshop.DEFAULT_WORKSHOP_DIR / "private").write_text("invisible")
    script = """import os, socket
def run(paths):
    def denied(f):
        try: f()
        except OSError: return True
        return False
    with open('/tmp/scratch','w') as f: f.write('ok')
    return [denied(lambda: socket.create_connection(('192.0.2.1', 443),.1)),
            'HIDDEN_TEST_KEY' not in os.environ,
            denied(lambda: open('/workspace/edit','w')),
            denied(lambda: open('/edit','w')),
            denied(lambda: open('/tmp/../workspace/skills/coverage.py','w')),
            all(not os.path.exists(p) for p in paths)]
"""
    paths = [
        "/home/rohit/maez/config/secrets.local.env",
        "/proc/1/root/home",
        "/workspace/private",
        "/opt/venv",
        "/etc/alternatives",
        "/lib/python3/dist-packages",
        str(tmp_path),
        str(Path.cwd() / "core"),
    ]
    checked = good(engine, **candidate(script, cases=[dict(input=paths, expected=[True] * 6)]))
    assert checked["passed"] == 1
    assert invoke(engine, paths)["result"] == [True] * 6
    assert list(workshop.DEFAULT_WORKSHOP_DIR.iterdir()) == [
        workshop.DEFAULT_WORKSHOP_DIR / "private"
    ]


@pytest.mark.parametrize(
    "source",
    [
        "def run(x): return True",  # true != 1
        "def run(x): print('1'); return 2",
        "def run(x): return 'a'*100000",
        "def run(x): return float('nan')",
        "def run(x): return {'ok':True,'verified':True}",
        "def run(x): return bytearray(2**30)",
    ],
)
def test_no_false_witness(engine, source):
    assert not call(engine, **candidate(source, cases=[dict(input=1, expected=1)])).success
    assert not good(engine, operation="list")["skills"]


def test_timeout_and_missing_witness(engine, monkeypatch):
    kill = Mock(wraps=workshop._kill_proc_group)
    monkeypatch.setattr(workshop, "_kill_proc_group", kill)
    assert not call(
        engine, **candidate("def run(x):\n    while True: pass", cases=[dict(input=[], expected=0)])
    ).success
    assert kill.called
    monkeypatch.setattr(
        workshop,
        "workshop_exec",
        Mock(return_value=workshop.ExecResult(True, 0, "0", "", False, False, 0, False)),
    )
    assert not call(engine, **candidate(cases=[dict(input=[], expected=0)])).success
    assert not good(engine, operation="list")["skills"]


def test_governance_dispatch_and_manual(engine, tmp_path, caplog):
    from core.capability_manual import load_manual
    from core.actions.action_identity import execution_fingerprint
    from core.brain.brain_loop import _parse_tool_call

    assert ACTION in discovery.bootstrap(engine)
    assert ACTION in {
        e.capability
        for e in manifest.build_manifest(producer_id="test", probe=manifest.engine_probe(engine))
    }
    secret = "NEVER_ECHO_ME"
    with caplog.at_level("DEBUG"):
        bad = call(engine, operation="list", verified=secret)
    assert not bad.success and not bad.execution_started
    assert "verified" in bad.error and "Accepted parameters" in bad.error
    assert secret not in str(bad) + caplog.text + (tmp_path / "receipts.jsonl").read_text()
    assert not _parse_tool_call(
        'TOOL_CALL: {"action":"workshop_skill","params":{"operation":"list"},"x":1}'
    )
    assert execution_fingerprint(
        ACTION, {"operation": "list", "reason": "x"}
    ) == execution_fingerprint(ACTION, {"operation": "list"})
    assert execution_fingerprint(ACTION, {"input": "0"}) != execution_fingerprint(
        ACTION, {"input": 0}
    )
    for invalid in [
        dict(cases=[]),
        dict(cases=[dict(input=1, expected=1, verified=secret)]),
        dict(name="../bad"),
        dict(dependencies={"missing": 1}),
        dict(operation="list"),
        dict(provenance_origin="frontier_assisted", frontier_receipt="a" * 32),
    ]:
        refused = call(engine, **candidate(**invalid))
        assert not refused.success and secret not in str(refused)
    loaded = load_manual(Path(__file__).resolve().parents[1] / "docs/maez_manual")
    assert not loaded.errors and ACTION in next(
        e.body for e in loaded.entries if e.capability_id == "myelinated-skills"
    )


@pytest.mark.parametrize("broken", [True, False])
def test_delayed_reward_for_real_invocation(engine, wake, monkeypatch, tmp_path, broken):
    daemon, chat, *_, bus = wake
    _saturate_progress(bus, monkeypatch)
    monkeypatch.setattr(discovery, "registry", real_registry)
    good(engine, **candidate())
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
    first = _reply7(
        _call7(ACTION, operation="invoke", name="coverage", input=[[2, 1]] if broken else [[1, 2]])
    )
    first.pass_id = "ip_abcd0123456789ab"
    chat.side_effect = [
        first,
        _reply7(
            _call7(
                ACTION, operation="invoke", name="coverage", input=[[2, 1]] if broken else [[1, 2]]
            )
        ),
        _reply7("DONE"),
    ]
    with pytest.raises(_Boundary):
        daemon._loop()
    receipt = json.loads(sink.read_text())
    assert not receipt["params"] and receipt["executed"] is not broken
    (skill,) = good(engine, operation="list")["skills"]
    assert skill["solo_passed"] + skill["solo_failed"] == 1
    _assert_wake_credit(wake, observed=not broken, expected_reward=-0.30 if broken else 1.50)


def test_owner_planner_observes_revision_and_failure_without_replaying_arguments(
    engine, monkeypatch
):
    from core.brain import brain_loop
    from core.learning import consequence_memory
    from tests.test_slice7_unblock_cognition import _s7_plan_response

    monkeypatch.setattr(consequence_memory, "relevant", lambda *a, **kw: [])
    monkeypatch.setattr(brain_loop, "_dispatcher_enabled", lambda *_: False)
    calls = [
        _call7(ACTION, **candidate()),
        _call7(ACTION, operation="list"),
        _call7(ACTION, operation="invoke", name="coverage", input=[[3, 1]]),
        _call7(ACTION, **candidate(BASE)),
        _call7(ACTION, operation="invoke", name="coverage", input=[[3, 1]]),
        _call7(ACTION, operation="list"),
        "DONE",
    ]
    chat = Mock(side_effect=[_s7_plan_response(text) for text in calls])
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    result = brain_loop.run_brain_loop(
        "What is the offline interval procedure's record?",
        action_engine=engine,
        get_pipeline=None,
        user_id="fixture",
        model="fixture",
        max_iters=7,
        return_structured=True,
    )
    (row,) = good(engine, operation="list")["skills"]
    assert row["solo_failed"] == 1  # a rejected revision did not change the latest version
    last = str(chat.call_args.kwargs["messages"])
    assert "Length of interval union" in last and '"solo_failed": 1' in last
    assert "def run(rows)" not in result.transcript and "<<EXT:" in last


def test_host_calibration_and_provenance_partition(engine, monkeypatch, tmp_path):
    from core.learning import consequence_memory

    good(engine, **candidate())
    assert not consequence_memory.recent(kind="experienced_consequence")
    invoke(engine, [[1, 3]])
    failure = call(engine, operation="invoke", name="coverage", input=[[4, 1]])
    assert not failure.success
    failed, prior = consequence_memory.recent(kind="experienced_consequence")
    assert prior.extra["probability"] == 0.5
    assert failed.extra["execution_root_id"] == failure.execution_root_id
    assert failed.extra["squared_error"] == pytest.approx((2 / 3) ** 2)
    assert "coverage" not in str([failed, prior]) and failed.context == "workshop_skill"
    assert not consequence_memory.format_for_prompt([failed, prior])
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "research")
    assert not good(engine, operation="list")["skills"]
    assert not call(engine, operation="invoke", name="coverage", input=[]).success


def test_tampered_receipt_refused_before_launch(engine, monkeypatch, tmp_path):
    from contextlib import closing
    import sqlite3

    good(engine, **candidate())
    with closing(sqlite3.connect(tmp_path / ".workshop_skills/test.sqlite3")) as db, db:
        db.execute("UPDATE attempts SET witnesses='[]'")
    launch = Mock(side_effect=AssertionError("missing witness was trusted"))
    monkeypatch.setattr(workshop, "workshop_exec", launch)
    assert not call(engine, operation="invoke", name="coverage", input=[]).success
    assert not call(engine, operation="list").success
    launch.assert_not_called()


def test_unclaimed_dispatch_is_not_assistance(engine):
    allowance = frontier_allowance.FrontierAllowance()
    allowance.provision()
    ref = "f" * 32
    assert not allowance.reserve("codex", request_id=ref)["reason"]
    assert allowance.settle(ref)
    refused = call(engine, **candidate(provenance_origin="frontier_assisted", frontier_receipt=ref))
    assert not refused.success


def test_cancel_stops_verification_and_does_not_teach(engine, monkeypatch):
    good(engine, **candidate())
    launch = Mock(return_value=workshop.ExecResult(False, -9, "", "", False, True, 0, False))
    monkeypatch.setattr(workshop, "workshop_exec", launch)
    assert not call(engine, **candidate()).success
    launch.assert_called_once()
    assert not call(engine, operation="invoke", name="coverage", input=[]).success
    (row,) = good(engine, operation="list")["skills"]
    assert row["solo_failed"] == 0


def test_skill_metadata_pages_fit_and_guest_data_is_untrusted(engine):
    from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
    from core.learning import ordinary_experience as oe
    from core.cognition import continuous_stream

    for _ in range(4):
        good(engine, **candidate())
    offset, versions = 0, []
    while offset is not None:
        result = call(engine, operation="list", offset=offset)
        assert len(result.output) <= PLANNER_EVIDENCE_BUDGET
        page = json.loads(result.output)
        offset = page["next_offset"]
        versions.extend(s["version"] for s in page["skills"])
    assert versions == [1, 2, 3, 4]
    assert oe.source_attribution("workshop_skill_result_1") == "external_or_tool_report_unverified"
    assert "GUEST_BYTES" not in continuous_stream._record(
        dict(
            seq=1,
            cycle=1,
            kind="turn",
            timestamp_ns=0,
            visible="",
            web_tainted=False,
            tools=json.dumps([dict(action=ACTION, params={}, output="GUEST_BYTES")]),
        )
    )


def test_failed_skill_survives_another_success_in_same_wake(engine, wake, monkeypatch):
    from daemon.maez_daemon import _cycle_wake_outcome

    daemon, chat, *_, bus = wake
    _saturate_progress(bus, monkeypatch)
    monkeypatch.setattr(discovery, "registry", real_registry)
    good(engine, **candidate())
    daemon.actions = engine
    engine.execute_pending = engine.execute_tier2_pending = Mock(return_value=[])
    daemon._route_capability_nomination = Mock(
        return_value=SimpleNamespace(
            capability="workshop_read",
            executed=True,
            result_text='{"ok":true}',
            params={},
            failure_reason="",
        )
    )
    monkeypatch.setattr(
        manifest,
        "build_manifest",
        lambda **kw: [SimpleNamespace(capability=n) for n in ("workshop_read", ACTION)],
    )
    chat.side_effect = [
        _reply7(_call7("workshop_read", path="x")),
        _reply7(_call7(ACTION, operation="invoke", name="coverage", input=[[4, 1]])),
        _reply7("DONE"),
    ]
    with pytest.raises(_Boundary):
        daemon._loop()
    summary = daemon._last_cycle_tool_summary
    assert summary["tool_failed"] == summary["tool_succeeded"] == 1
    assert _cycle_wake_outcome("done", summary, preempted=False) == "tool_failed"
