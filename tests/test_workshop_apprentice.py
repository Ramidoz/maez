"""Option C2b through real private action dispatch and disposable Workshop guests."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import torch

from core.actions.action_engine import _REMEMBER_TURN_STATE
from core.actions.action_identity import execution_params, fingerprint_summary
from core.cognition import capability_discovery as discovery, capability_router as router
from core.learning import consequence_memory
from core.self_dev import frontier_advisor, skill_guest
from tests.test_move5_skills import (
    _Boundary,
    _assert_wake_credit,
    _call7,
    _reply7,
    _saturate_progress,
    candidate,
    engine as engine,
    good,
    isolate as isolate,
    manifest,
    real_registry,
    wake as wake,
    live8 as live8,
    workshop,
)

ACTION = "workshop_apprentice"
TRAIN = dict(
    name="composer",
    purpose="compose numeric transforms",
    skills={"alpha": 1, "beta": 1},
    sample_inputs=list(range(8)),
)
ERROR = workshop.WorkshopError


def api():
    from core.self_dev import workshop_apprentice

    return workshop_apprentice


def call(engine, operation, **params):
    result = engine.workshop_apprentice(operation=operation, **params)
    assert result.success, result.error
    assert result.tier == 0
    return json.loads(result.output)


def verify(engine, name, expr, x, y, **kw):
    return good(
        engine,
        **candidate(
            "def run(x): return " + expr, name=name, cases=[dict(input=x, expected=y)], **kw
        ),
    )["version"]


def test_schema_and_roots(engine):
    organ = api()
    with pytest.raises(ERROR, match="root"):
        organ.dispatch("list", {}, external=False)
    deep = 0
    for _ in range(130):
        deep = [deep]
    with organ.execution("fixture"):
        for edits in [
            dict(name="class"),
            dict(name="X"),
            dict(purpose=" "),
            dict(skills={"x": 1}),
            dict(skills={"x": True, "y": 1}),
            dict(generator_source="def generate(rng): return 1"),
            dict(sample_inputs=[0] * 7),
            dict(sample_inputs=[0] * 65),
            dict(max_depth=1),
            dict(train_episodes=23),
            dict(epochs=33),
            dict(seed=2**63),
            dict(heldout_tasks=False),
            dict(extra=1),
        ]:
            with pytest.raises(ERROR, match="invalid|expected|exactly"):
                organ.dispatch("train", TRAIN | edits, external=False)
        with pytest.raises(ERROR, match="exactly"):
            organ.dispatch(
                "train", {k: v for k, v in TRAIN.items() if k != "sample_inputs"}, external=False
            )
        for x in [deep, float("inf"), float("nan"), {1: "x"}, (1,)]:
            with pytest.raises(ERROR, match="JSON"):
                organ.dispatch(
                    "solve",
                    dict(name="composer", examples=[dict(input=x, output=1)]),
                    external=False,
                )
        for p in [
            dict(examples=[]),
            dict(examples=[{"input": 3}]),
            dict(budget=65),
            dict(version=True),
        ]:
            with pytest.raises(ERROR, match="invalid|expected"):
                organ.dispatch(
                    "solve",
                    dict(name="composer", examples=[dict(input=1, output=2)]) | p,
                    external=False,
                )
        with pytest.raises(ERROR, match="verified skill"):
            organ.dispatch("train", TRAIN, external=False)


def test_dependency_conflict(engine):
    for v, name in enumerate(("alpha", "beta"), 1):
        assert verify(engine, "common", "x+1", 1, 2) == v
        verify(engine, name, "x", 1, 1, dependencies={"common": v})
    with api().execution("conflict"), pytest.raises(ERROR, match="conflicting"):
        api().dispatch("train", TRAIN, external=False)


def test_unsafe_journal(tmp_path):
    journal = tmp_path / ".workshop_apprentices"
    journal.symlink_to(tmp_path)
    with api().execution("unsafe"), pytest.raises(ERROR):
        api().dispatch("list", {}, external=False)
    journal.unlink()
    journal.mkdir(mode=0o700)
    (journal / "test.sqlite3").symlink_to(tmp_path / "target")
    with api().execution("unsafe"), pytest.raises(ERROR):
        api().dispatch("list", {}, external=False)
    assert not (tmp_path / "target").exists()


def test_encoder():
    a = api()
    starts = [None, True, 1, [-2, 0, 8], {"title": ["Hello!", 2.5]}]
    goals = [3, "", False, [0, 1, 3], {"title": ["hello!", 2.5]}]
    x = a.encode_json_state(starts, goals, 2, 3)
    assert x.device.type == "cpu" and x.isfinite().all() and x.shape[0] == 5
    assert torch.equal(x, a.encode_json_state(starts, goals, 2, 3))
    assert not torch.equal(x, a.encode_json_state(starts, goals, 1, 3))
    assert not torch.equal(x[-1], a.encode_json_state(goals, starts, 2, 3)[-1])
    net = a.ApprenticeNet(16, 3)
    assert sum(p.numel() for p in net.parameters()) < 250000
    logits, value = net(torch.stack([x, x.flip(0)]))
    assert logits.shape == (2, 16) and value.shape == (2,)
    torch.testing.assert_close(logits[0], logits[1])


def test_numeric_learning_reload_and_custody(engine, tmp_path, monkeypatch):
    from core.brain import brain_loop

    chat = Mock(side_effect=AssertionError("offline"))
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    cuda = Mock(side_effect=AssertionError("CPU only"))
    monkeypatch.setattr(torch.cuda, "_lazy_init", cuda)
    probe = Mock(return_value=False)
    monkeypatch.setattr(torch.cuda, "is_available", probe)
    threads = torch.get_num_threads()
    forward = api().ApprenticeNet.forward
    phases = set()

    def checked_forward(model, batch):
        phases.add(model.training)
        assert batch.device == torch.device("cpu")
        assert torch.get_num_threads() <= min(4, threads)
        return forward(model, batch)

    monkeypatch.setattr(api().ApprenticeNet, "forward", checked_forward)
    load = Mock(wraps=torch.load)
    monkeypatch.setattr(torch, "load", load)
    skills = {}
    for name, expr, y in [
        ("alpha", "[v*2 for v in x]", [2, 4, 6]),
        ("beta", "[v+3 for v in x]", [4, 5, 6]),
        ("gamma", "[-v for v in x]", [-1, -2, -3]),
        ("delta", "x[::-1]", [3, 2, 1]),
        ("eta", "x[1:]+x[:1]", [2, 3, 1]),
    ]:
        _REMEMBER_TURN_STATE.saw_external_web = name == "eta"
        skills[name] = verify(engine, name, expr, [1, 2, 3], y)
    _REMEMBER_TURN_STATE.saw_external_web = False
    params = dict(
        name="composer",
        purpose=TRAIN["purpose"],
        skills=skills,
        train_episodes=192,
        heldout_tasks=24,
        epochs=24,
        seed=42,
        generator_source="def generate(rng): return [rng.randint(-12,12) for _ in range(6)]",
    )
    report = call(engine, "train", **params)
    print("numeric", report)
    assert report["web_tainted"] and _REMEMBER_TURN_STATE.saw_external_web
    assert report["heldout_total"] == 24 and report["heldout_solved"] > report["untrained_solved"]
    assert report["train_trajectories"] > 0 and report["param_count"] < 250000
    journal = tmp_path / ".workshop_apprentices"
    path = journal / "checkpoints" / "test" / (report["checkpoint_sha256"] + ".pt")
    assert path.stat().st_mode & 0o777 == 0o600 and journal.stat().st_mode & 0o777 == 0o700
    assert sha256(path.read_bytes()).hexdigest() == report["checkpoint_sha256"]
    assert not engine.workshop_apprentice(
        operation="train", **(params | dict(generator_source="raise ValueError()"))
    ).success
    with closing(sqlite3.connect(journal / "test.sqlite3")) as db:
        rows = db.execute("SELECT version,witnesses FROM attempts ORDER BY id").fetchall()
        assert [v for v, _ in rows] == [1, None]
        evidence = json.loads(rows[0][1])
        assert set(map(tuple, evidence["training"])).isdisjoint(map(tuple, evidence["heldout"]))
        assert set(evidence["training_inputs"]).isdisjoint(evidence["heldout_inputs"])
        assert len(set(map(tuple, evidence["heldout"]))) == 24
        for key in ("trained", "untrained"):
            assert len(evidence[key]) == report["heldout_total"]
            assert all(0 < used <= evidence["budget"] for _, used in evidence[key])
        assert all(w["substrate"] == "workshop_bwrap" for w in evidence["stages"])
    assert call(engine, "list", query="NUMERIC alpha")["apprentices"][0]["reliability"] == 0.5
    verify(engine, "alpha", "x", [1], [1])
    examples = [
        dict(input=x, output=[2 * v + 3 for v in x]) for x in [[81, 43, -22], [15, 2, -71, 9]]
    ]
    solve = dict(name="composer", examples=examples, max_depth=2, budget=32)
    out = call(engine, "solve", **solve)
    assert out["matched"] and out["pipeline"] == [
        dict(name=k, version=1) for k in ["alpha", "beta"]
    ]
    assert out["evaluations_used"] <= 32 and out["reliability"] == pytest.approx(2 / 3)
    miss = call(
        engine, "solve", name="composer", examples=[dict(input=[1], output=[True])], budget=4
    )
    assert miss["ok"] and not miss["matched"] and miss["pipeline"] is None
    assert miss["solo_attempted"] == 2 and miss["solo_solved"] == 1 and miss["reliability"] == 0.5
    failed, first = consequence_memory.recent(kind="experienced_consequence")
    assert failed.context == ACTION and first.extra["probability"] == 0.5
    with monkeypatch.context() as patch:
        patch.setenv("MAEZ_PROVENANCE_CLASS", "ordinary_life")
        with api().execution("split"):
            assert not api().dispatch("list", {}, external=False)["apprentices"]
            with pytest.raises(ERROR, match="verified skill"):
                api().dispatch("train", params, external=False)
    with monkeypatch.context() as patch:
        patch.setattr(
            workshop,
            "workshop_exec",
            Mock(return_value=workshop.ExecResult(True, 0, "0", "", False, False, 0, False)),
        )
        assert not engine.workshop_apprentice(operation="solve", **solve).success
    assert call(engine, "list")["apprentices"][0]["solo_attempted"] == 2
    with closing(sqlite3.connect(journal / "test.sqlite3")) as db:
        results = db.execute(
            "SELECT probability,ok FROM forecasts JOIN runs USING(root) ORDER BY runs.id"
        ).fetchall()
        assert results == [(0.5, 1), (pytest.approx(2 / 3), 0), (0.5, None)]
    with monkeypatch.context() as patch:
        patch.setattr(api().ApprenticeNet, "state_digest", lambda self: "0" * 64)
        refusal = engine.workshop_apprentice(operation="solve", **solve)
        assert not refusal.success and "state digest" in refusal.error
    assert load.call_count == 5  # save round trip, hit, miss, unsealed, wrong state
    assert all(
        c.kwargs["weights_only"] and c.kwargs["map_location"] == torch.device("cpu")
        for c in load.call_args_list
    )
    load.reset_mock()
    actual = path.rename(path.with_suffix(".bak"))
    path.symlink_to(actual)
    assert not engine.workshop_apprentice(operation="solve", **solve).success
    path.unlink()
    actual.rename(path)
    path.write_bytes(path.read_bytes() + b"changed")
    assert not engine.workshop_apprentice(operation="solve", **solve).success
    load.assert_not_called()
    assert phases == {True, False}
    assert torch.get_num_threads() == threads
    cuda.assert_not_called()
    probe.assert_not_called()
    chat.assert_not_called()
    frontier_advisor._request.assert_not_called()


def test_text_record(engine, monkeypatch):
    from core.brain import brain_loop

    chat = Mock(side_effect=AssertionError("offline"))
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    skills = {}
    for name, expr, y in [
        ("strip", "x.strip()", "ABC"),
        ("lower", "x.lower()", " abc "),
        ("record", "{'words':x.split()}", {"words": ["ABC"]}),
        ("join", "'-'.join(x['words'])", "Hi-There"),
    ]:
        x = {"words": ["Hi", "There"]} if name == "join" else " ABC "
        skills[name] = verify(engine, name, expr, x, y)
    _REMEMBER_TURN_STATE.saw_external_web = True
    report = call(
        engine,
        "train",
        name="format",
        purpose="format records",
        skills=skills,
        sample_inputs=[f" WORD {i}  Foo " for i in range(20)],
    )
    assert report["web_tainted"]
    _REMEMBER_TURN_STATE.saw_external_web = False
    out = call(
        engine,
        "solve",
        name="format",
        examples=[
            dict(input=" CAp  A ", output="cap-a"),
            dict(input=" hello  WORLD", output="hello-world"),
        ],
        budget=64,
    )
    assert out["matched"] and out["web_tainted"]
    assert out["pipeline"] == [dict(name=k, version=1) for k in ("lower", "record", "join")]
    chat.assert_not_called()
    frontier_advisor._request.assert_not_called()


def test_discovery_router_manual(engine):
    from core.capability_manual import load_manual

    loaded = load_manual(Path.cwd() / "docs/maez_manual")
    assert not loaded.errors and not loaded.warnings
    assert ACTION in next(
        e.body for e in loaded.entries if e.capability_id == "workshop-apprentice"
    )
    assert execution_params(ACTION, {"reason": "x", "purpose": "private"}) == {"purpose": "private"}
    assert "private" not in fingerprint_summary(ACTION, {"purpose": "private"})
    names = []
    for op in ["list", "detail", "contract"]:
        offset = 0
        parts = []
        while offset is not None:
            page = json.loads(
                discovery.describe(
                    engine, operation=op, name=ACTION if op != "list" else "", offset=offset
                )
            )
            assert not page.get("not_delivered")
            names.extend(r["name"] for r in page.get("entries", []))
            parts += page.get("parts", [])
            if op == "detail":
                assert page["entry"]["handler_bound"]
            offset = page.get("next_offset")
    assert ACTION in names and "sample_inputs" in "".join(parts)
    assert ACTION in {
        e.capability
        for e in manifest.build_manifest(producer_id="test", probe=manifest.engine_probe(engine))
    }
    receipt = router.route_nomination(
        nomination=SimpleNamespace(capability=ACTION, params=dict(operation="list")),
        engine=engine,
        manifest_capabilities=[ACTION],
    )
    assert receipt.provenance_source == ACTION and receipt.trust_tier == router.TRUST_UNTRUSTED
    assert router.nomination_ok(receipt) and not receipt.params
    assert "<<EXT:" in router.render_result_for_cognition(receipt)


def test_brain_loop(engine, monkeypatch):
    from core.brain import brain_loop
    from tests.test_slice7_unblock_cognition import _s7_plan_response

    monkeypatch.setattr(consequence_memory, "relevant", lambda *a, **kw: [])
    monkeypatch.setattr(brain_loop, "_dispatcher_enabled", lambda *_: False)
    calls = [
        _call7(ACTION, operation="list"),
        _call7(
            ACTION,
            operation="solve",
            name="missing",
            examples=[dict(input="SECRET_VALUE", output=1)],
        ),
        "DONE",
    ]
    chat = Mock(side_effect=[_s7_plan_response(text) for text in calls])
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    res = brain_loop.run_brain_loop(
        "What was the result?",
        action_engine=engine,
        get_pipeline=None,
        user_id="fixture",
        model="fixture",
        max_iters=3,
        return_structured=True,
    )
    assert "SECRET_VALUE" not in res.transcript
    assert res.transcript.count("<<EXT:") >= 2 and "verified apprentice" in res.transcript


def test_failed_wake(engine, wake, tmp_path, monkeypatch):
    daemon, chat, *_, bus = wake
    _saturate_progress(bus, monkeypatch)
    monkeypatch.setattr(discovery, "registry", real_registry)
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
    question = _call7(ACTION, operation="solve", name="missing", examples=[dict(input=1, output=2)])
    first = _reply7(question)
    first.pass_id = "ip_abcd0123456789ab"
    chat.side_effect = [first, _reply7(question), _reply7("DONE")]
    with pytest.raises(_Boundary):
        daemon._loop()
    receipt = json.loads(sink.read_text())
    assert not receipt["params"] and not receipt["executed"]
    assert "verified apprentice" in receipt["failure_reason"]
    _assert_wake_credit(wake, observed=False, expected_reward=-0.30)


def test_step_binding(monkeypatch):
    steps = [["alpha", 3], ["beta", 3]]
    sources = {"alpha": "def run(x): return x", "beta": "def run(x): return x+1"}
    evidence, out = skill_guest.evaluate_skill_steps(sources, steps)
    assert evidence["ok"] and out == [3, 4]
    tags = [sha256(skill_guest.canonical(s).encode()).hexdigest() for s in steps]
    for rows in [[[0, tags[1], 3], [1, tags[0], 4]], [[1, tags[0], 3], [0, tags[1], 4]]]:
        monkeypatch.setattr(skill_guest, "observe", Mock(return_value=({"ok": True}, rows)))
        evidence, out = skill_guest.evaluate_skill_steps(sources, steps)
        assert not evidence["ok"] and out is None


def test_bound_pages_and_exact_imports(engine):
    # A verified procedure must see exactly the same imports as when invoked
    # on its own, even if the policy has another skill on its menu.
    from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

    source = """def run(x):
    try:
        import skills.beta
    except ImportError:
        return x+1
    return 99
"""
    good(engine, **candidate(source, name="alpha", cases=[dict(input=1, expected=2)]))
    verify(engine, "beta", "x+2", 1, 3)
    params = TRAIN | dict(
        max_depth=2, purpose="🌍" * 160, train_episodes=24, epochs=8, heldout_tasks=6
    )
    raw = engine.workshop_apprentice(operation="train", **params)
    assert raw.success, raw.error
    assert len(raw.output) <= PLANNER_EVIDENCE_BUDGET
    out = call(
        engine, "solve", name=params["name"], examples=[dict(input=7, output=99)], max_depth=1
    )
    assert not out["matched"]
    for version in (2, 3, 4):
        assert call(engine, "train", **params)["version"] == version
    offset, versions = 0, []
    while offset is not None:
        result = engine.workshop_apprentice(operation="list", offset=offset)
        assert result.success and len(result.output) <= PLANNER_EVIDENCE_BUDGET
        page = json.loads(result.output)
        versions.extend(
            row["version"] for row in page["apprentices"] if row["purpose"] == params["purpose"]
        )
        offset = page["next_offset"]
    assert versions == [1, 2, 3, 4]


def test_external_solve_taints_aggregate(engine):
    verify(engine, "alpha", "x+1", 1, 2)
    verify(engine, "beta", "x+2", 1, 3)
    report = call(
        engine, "train", **TRAIN, max_depth=2, train_episodes=24, epochs=8, heldout_tasks=6
    )
    assert not report["web_tainted"]
    _REMEMBER_TURN_STATE.saw_external_web = True
    args = dict(name=TRAIN["name"], examples=[dict(input=9, output=10)])
    assert call(engine, "solve", **args)["web_tainted"]
    _REMEMBER_TURN_STATE.saw_external_web = False
    listing = call(engine, "list")
    assert listing["web_tainted"] and listing["apprentices"][0]["web_tainted"]
    _REMEMBER_TURN_STATE.saw_external_web = False
    assert call(engine, "solve", **args)["web_tainted"]
