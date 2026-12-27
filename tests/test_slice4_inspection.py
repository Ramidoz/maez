"""Exercise actual discovery, dispatch, S7 and host-selected source roots."""
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.actions.action_engine import ForbiddenActionError, file_window_view
from core.actions.action_identity import execution_fingerprint
from core.actions.inspection_scope import InspectionScope
from core.actions.workspace_lease import request_scope
from core.cognition import capability_discovery as discovery
from core.cognition.capability_manifest import build_manifest, engine_probe, render_manifest
from core.governance import operator_user_boundary as s7
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from tests.test_deliberate_web_search import engine as engine


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_HOME", str(tmp_path))
    for name in ("core/search", "daemon", "skills", "scripts", "docs/maez_manual",
                 "config", "memory", "docs/governance", "tests"):
        (tmp_path / name).mkdir(parents=True)
    return tmp_path


def fields(view):
    assert len(view) <= PLANNER_EVIDENCE_BUDGET
    return dict(re.findall(r"(\w+)=(\w+)", view.splitlines()[0]))


SEARCH_KEYS = "directory, content_query, pattern, offset, limit"
READ_KEYS = "path, start_line, end_line, offset, limit"


def test_inspection_live_search_typo_never_lists_default_root(engine, home, caplog):
    from core.actions import action_engine

    (home / "core/unrelated.py").touch()
    params = dict(path="/home/rohit/maez/daemon", query="_enter_watchdog_safe_standby")
    with caplog.at_level("DEBUG"):
        result = engine._execute_action("search_files", params, "inspect", tier=0)
    assert not result.success and not result.output
    assert not result.execution_started and result.result_status == "input_error"
    assert "path, query" in result.error and SEARCH_KEYS in result.error
    receipt = json.loads((home / "receipts.jsonl").read_text())
    assert receipt["failure_reason"] == result.error and receipt["failure_phase"] == "dispatch"
    evidence = str((receipt, caplog.text, action_engine._quality_tracker.record_proposed.call_args))
    assert all(value not in evidence for value in params.values())
    action_engine._quality_tracker.record_outcome.assert_called_once_with(result.execution_root_id, "failed")


@pytest.mark.parametrize("action,extra,accepted", [
    ("search_files", "scope_only", SEARCH_KEYS),
    ("read_file", "line", READ_KEYS),
    ("read_file", "lines", READ_KEYS),
    ("self_diagnostic", "scope_only", "component"),
    ("self_dev.propose_tests", "path", "module"),
])
def test_inspection_unknown_key_is_a_value_free_dispatch_failure(engine, home, caplog, action, extra, accepted):
    path = home / "core/m.py"
    path.write_text("unrelated")
    params = {extra: "PRIVATE_VALUE", "reason": "PRIVATE_REASON", "reasoning": "PRIVATE_NOTE"}
    if action == "read_file":
        params["path"] = str(path)
    with caplog.at_level("DEBUG"):
        result = discovery.dispatch_selected(engine, action, params)
    assert not result.success and not result.execution_started and not result.output
    assert result.result_status == "input_error" and result.failure_phase == "dispatch"
    assert extra in result.error and accepted in result.error and "reason" not in result.error
    assert "PRIVATE_" not in result.error + caplog.text + (home / "receipts.jsonl").read_text()
    with pytest.raises(ValueError) as exc:
        engine._resolve_action_handler(action)(**params)
    assert str(exc.value) == result.error


def test_inspection_metadata_is_inert_on_direct_and_discovered_calls(engine, home):
    path = home / "core/search/example.py"
    path.write_text("def example(): pass\n")
    for action, params in [
        ("search_files", {"content_query": "example"}),
        ("read_file", {"path": str(path), "start_line": 1}),
        ("self_diagnostic", {}),
        ("self_dev.propose_tests", {"module": "core/search/example.py"}),
    ]:
        request = dict(params, reason="why", reasoning="more")
        assert discovery.dispatch_selected(engine, action, request).success
        assert engine._resolve_action_handler(action)(**request)
        assert all(p["kind"] != "VAR_KEYWORD" for p in discovery.registry(engine)[action]["interface"])


def test_inspection_scoped_dispatch_keeps_its_own_contract(engine, home):
    with request_scope(inspection=InspectionScope([home / "core"])):
        params = dict(operation="status", reason="why", reasoning="more")
        assert engine._execute_action("self_inspect", params, "", 0).success
        result = engine._execute_action("self_inspect", dict(params, query="PRIVATE_VALUE"), "", 0)
        assert not result.success and "query" in result.error and "content_query" in result.error
        assert "PRIVATE_VALUE" not in result.error


def test_inspection_search_pipeline_accepts_the_native_optional_arguments():
    from core.decision.decision_pipeline import _missing_required_params

    assert _missing_required_params("search_files", {"content_query": "signal"}) == []
    assert _missing_required_params("search_files", {}) == []


def test_inspection_invalid_search_never_reaches_pipeline_audit(engine, monkeypatch):
    from core.decision import decision_pipeline as pipeline

    monkeypatch.setattr(pipeline, "audit_action", lambda **kw: pytest.fail("invalid request reached audit"))
    result = pipeline.DecisionPipeline(engine, Mock(), Mock()).handle_action(
        action="search_files", params={"query": "PRIVATE_VALUE"}, reason="inspect")
    assert result.status == pipeline.PipelineStatus.REFUSED_INVALID
    assert "query" in result.message and SEARCH_KEYS in result.message and "PRIVATE_VALUE" not in result.message


def test_inspection_owner_catalogue_includes_native_hints(engine):
    catalogue = discovery.bootstrap(engine)
    for name in ("search_files", "read_file", "self_diagnostic", "self_dev.propose_tests"):
        hint, = discovery.registry(engine)[name]["prerequisites"]
        assert catalogue.count(hint) == 1


@pytest.mark.parametrize("body", [
    '{"action":"search_files","query":"needle"}',
    '{"action":"search_files","arguments":{"query":"needle"}}',
])
def test_inspection_parsers_preserve_the_requested_keys(body):
    from core.brain.brain_loop import _parse_tool_call
    from core.cognition.capability_nomination import parse_nomination
    from core.self_dev.autonomous_explore import parse_tool_call

    text = "TOOL_CALL: " + body
    nomination = parse_nomination(text, manifest_capabilities={"search_files"},
                                  additional_read_capabilities={"search_files"}, producer_pass_id="ip_0123456789abcdef")
    assert nomination.params == _parse_tool_call(text)["params"] == _parse_tool_call(body)["params"] == (
        parse_tool_call(text)[0]["params"]) == {"query": "needle"}
    assert parse_tool_call(text.replace("search_files", " search_files "))[0]["params"] == {"query": "needle"}


@pytest.mark.parametrize("text", [
    'TOOL_CALL: {"action":"search_files","params":{"query":"x","query":"y"}}',
    'TOOL_CALL: {"action":"search_files","params":{},"query":"x"}',
    '<tool_call>search_files {"query":broken}</tool_call>',
])
def test_inspection_ambiguous_input_never_becomes_an_empty_search(text):
    from core.brain.brain_loop import _parse_tool_call
    from core.cognition.capability_nomination import NominationRefused, parse_nomination
    from core.self_dev.autonomous_explore import parse_tool_call

    with pytest.raises(NominationRefused):
        parse_nomination(text, manifest_capabilities={"search_files"}, additional_read_capabilities={"search_files"},
                         producer_pass_id="ip_0123456789abcdef")
    assert _parse_tool_call(text) is None and parse_tool_call(text)[0] is None


def test_inspection_autonomous_continuation_keeps_keys_and_no_values(engine, home):
    from core.self_dev.autonomous_explore import run_autonomous_session

    (home / "core/example.py").write_text("find_me")
    calls = iter([{"query": "PRIVATE_VALUE"}, {"content_query": "find_me"}])
    frames = []

    def step(messages):
        frames.append(str(messages))
        params = next(calls, None)
        return "TOOL_CALL: " + json.dumps(dict(action="search_files", params=params)) if params else "DONE"

    def execute(action, params):
        result = discovery.dispatch_selected(engine, action, params, mode="ambient")
        return result.success, result.output or result.error

    session = run_autonomous_session(seed_prompt="inspect", system_prompt="fixture", llm_step=step,
                                     execute_tool=execute, allowed_actions={"search_files"})
    assert (session.tool_failed, session.tool_succeeded, session.failed_request) == (1, 1, False)
    assert SEARCH_KEYS in frames[1] and "find_me" in session.transcript[1]["output"]
    assert "PRIVATE_VALUE" not in str((frames, session.transcript))


@pytest.mark.parametrize("malformed", [
    '{"action":"search_files","params":{},"query":"PRIVATE_VALUE"}',
    '{"action":" search_files ","query":"PRIVATE_VALUE"}',
])
def test_inspection_malformed_bare_call_never_enters_trace(engine, monkeypatch, malformed):
    from core.brain import brain_loop

    response = SimpleNamespace(message=SimpleNamespace(content=malformed), done_reason="stop")
    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setattr(brain_loop._llm_client, "chat", lambda **kwargs: response)
    turn = Mock()
    result = brain_loop.run_brain_loop(
        "Check the source", action_engine=engine, get_pipeline=lambda: None,
        surface="telegram_surface", user_id="fixture", chat_id="fixture", model="fixture",
        max_iters=1, turn=turn, return_structured=True,
    )
    assert turn.llm_call.call_args.kwargs["output"] == "[tool request omitted]"
    assert "PRIVATE_VALUE" not in str((result.transcript, result.tool_calls))


@pytest.mark.parametrize("repair", [False, True])
def test_inspection_redacted_nomination_allows_one_default_retry(repair):
    from core.self_dev.autonomous_explore import run_autonomous_session

    bad = 'TOOL_CALL: {"action":"search_files","params":{"query":"PRIVATE_VALUE"}}'
    receipt = ("search_files", {}, False, "unknown parameter")
    replies = iter(([bad] if repair else []) + ['TOOL_CALL: {"action":"search_files","params":{}}'] * 2 + ["DONE"])
    execute = Mock(return_value=(False, "scope unavailable"))
    session = run_autonomous_session(
        seed_prompt="inspect", system_prompt="fixture", llm_step=lambda _: next(replies),
        initial_tool_call=None if repair else receipt,
        first_nomination=(lambda *_: receipt) if repair else None,
        execute_tool=execute, allowed_actions={"search_files"},
    )
    execute.assert_called_once_with("search_files", {})
    assert session.tool_failed == 2 and not session.failed_request


@pytest.mark.parametrize("action,typo,value,accepted", [
    ("search_files", "query", "PRIVATE_VALUE", SEARCH_KEYS),
    ("search_files", "query", "--9876", SEARCH_KEYS),
    ("read_file", "lines", "PRIVATE_VALUE", READ_KEYS),
    ("read_file", "why", "PRIVATE_VALUE", READ_KEYS),
])
def test_inspection_planner_gets_safe_schema_then_can_correct(engine, home, monkeypatch, action, typo, value, accepted):
    from core.brain import brain_loop

    path = home / "daemon/probe.py"
    path.write_text("first\nfind_me\n")
    good = (dict(directory=str(path.parent), content_query="find_me") if action == "search_files"
            else dict(path=str(path), start_line=2))
    bad = {} if action == "search_files" else good.copy()
    bad[typo] = value
    replies = iter(["TOOL_CALL: " + json.dumps(dict(action=action, params=p)) for p in (bad, good)] + ["DONE"])
    frames, turn = [], Mock()

    def chat(**kwargs):
        frames.append(str(kwargs["messages"]))
        return SimpleNamespace(message=SimpleNamespace(content=next(replies)), done_reason="stop")

    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    result = brain_loop.run_brain_loop(
        "Can you check the daemon source?", action_engine=engine, get_pipeline=lambda: None,
        surface="telegram_surface", user_id="fixture", chat_id="fixture", model="fixture",
        return_structured=True, max_iters=3, turn=turn,
    )
    assert len(frames) == 3 and len(result.tool_calls) == 2
    first, corrected = result.tool_calls
    assert first["exec_state"]["result_status"] == "input_error"
    assert typo in first["error_summary"] and accepted in first["error_summary"]
    assert first["error_summary"] in frames[1]
    assert value not in str((frames, result.transcript, result.tool_calls, turn.mock_calls))
    assert corrected["status"] == "ok" and "find_me" in corrected["output_summary"]
    for name in ("search_files", "read_file", "self_diagnostic"):
        hint, = discovery.registry(engine)[name]["prerequisites"]
        assert hint in frames[0]


def test_real_daemon_symbol_then_direct_line_jump(engine, home):
    path = home / "daemon/maez_daemon.py"
    path.write_bytes(Path("daemon/maez_daemon.py").read_bytes())
    symbol = "_enter_watchdog_safe_standby"
    source = path.read_text().splitlines()
    expected = [f"daemon/{path.name}:{n}: {line.strip()}"
                for n, line in enumerate(source, 1) if symbol in line]
    result = engine.search_files(directory=str(path.parent), reasoning="inspect", content_query=symbol)
    assert result.success and result.output.splitlines()[1:] == expected
    assert fields(result.output)["observed_matches"] == str(len(expected))
    line = int(next(row for row in expected if "def " in row).split(":")[1])
    view = engine.read_file(str(path), "inspect", start_line=line, end_line=line+1).output
    assert fields(view)["total_lines"] == str(len(source))
    assert view.splitlines()[1:] == [f"L{n}: {source[n-1]}" for n in (line, line+1)]
    start = 5670
    while start <= 5720:
        view = engine._do_read_file(str(path), start_line=start, end_line=5720)
        meta = fields(view)
        stop = int(meta["end_line"])
        assert meta["unit"] == "lines" and int(meta["start_line"]) == start
        assert int(meta["returned_lines"]) == stop-start+1 > 0
        assert view.splitlines()[1:] == [f"L{n}: {source[n-1]}" for n in range(start, stop+1)]
        if stop == 5720:
            assert meta["next_start_line"] == "none" and meta["truncated"] == "false"
            break
        assert meta["truncated"] == "true" and int(meta["next_start_line"]) == stop+1
        start = stop+1
    assert engine._do_read_file(str(path), offset=13, limit=67) == file_window_view(
        path.read_text(), offset=13, limit=67)
    assert str(path) in engine._do_search_files("*.py", str(path.parent))


@pytest.mark.parametrize("bad", [
    {"start_line": n} for n in (0, -1, True, 1.2, "2", None)
] + [{"end_line": 1}, {"start_line": 2, "end_line": 1}, {"start_line": 1, "offset": 1},
     {"start_line": 1, "end_line": False}, {"start_line": 1, "end_line": None}])
def test_invalid_lines_are_input_errors(engine, home, bad):
    path = home / "core/m.py"
    path.write_text("DO NOT GROUND")
    result = engine._execute_action("read_file", {"path": str(path), **bad}, "inspect", tier=0)
    assert not result.success and result.result_status == "input_error"
    assert "line" in result.error and not result.output


def test_no_skipping_a_single_overlong_line_and_no_rewind(engine, home):
    path = home / "core/m.py"
    path.write_text("x" * 5000 + "\nlast\n")
    with pytest.raises(ValueError, match="offset"):
        engine._do_read_file(str(path), start_line=1)
    assert fields(engine._do_read_file(str(path), start_line=3))["returned_lines"] == "0"


def test_scoped_literal_pagination_and_exclusions(engine, home):
    directory = home / "core"
    for target in ("config/secrets.local.env", "memory/db", "docs/governance/policy", "core/.env",
                   "core/secrets.local.env", "core/excluded.py", "core/linked.py"):
        (home / target).write_text("[.*] SECRET")
    (directory / "link").symlink_to(home / "config")
    (directory / "shortcut.py").symlink_to(home / "docs/governance/policy")
    (directory / "hard").hardlink_to(directory / "linked.py")
    path = directory / "m.py"
    path.write_text(("x" * 800 + "[.*]\n") * 50 + "1234\n")
    scope = InspectionScope([directory], excluded=[directory / "excluded.py"])
    with request_scope(inspection=scope):
        for loc in ("config", "memory", "docs/governance", "core/../core", "core/link"):
            with pytest.raises(ForbiddenActionError):
                engine._do_search_files("*", str(home / loc), content_query="[.*]")
        result = engine._do_search_files("*", str(directory), offset=3, limit=20, content_query="[.*]")
        meta = fields(result)
        assert meta["observed_matches"] == "50" and meta["scope_only"] == "true"
        assert meta["truncated"] == "true" and meta["limit"] == "20" and meta["offset"] == "3"
        assert 0 < int(meta["returned"]) <= 20
        assert "core/m.py:4:" in result and "[.*]" in result and "SECRET" not in result
        for bad in ("", 1, None, "a\nb", "a" * 129):
            with pytest.raises(ValueError):
                engine._do_search_files("*", str(directory), content_query=bad)
        for op, options, marker in (("read", {"start_line": 51}, "L51: 1234"),
                                    ("search", {"content_query": "1234"}, "core/m.py:51: 1234")):
            result = engine._execute_action("self_inspect", {
                "operation": op, "path": str(path if op == "read" else directory), **options
            }, "inspect", tier=0)
            assert result.success and marker in result.output


def test_content_query_identity_and_manifest(engine):
    assert execution_fingerprint("search_files", {"content_query": "007"}) != execution_fingerprint(
        "search_files", {"content_query": "7"})
    menu = render_manifest(build_manifest(producer_id="test", probe=engine_probe(engine)))
    for word in ("start_line", "end_line", "content_query", "self_dev.propose_tests", "self_diagnostic"):
        assert word in menu
    for name in ("self_dev.propose_tests", "self_diagnostic"):
        assert discovery.route(engine, name)["route"] == "direct"


def test_coverage_scan_is_pure_local_and_does_not_assume_private_tests(engine, home, monkeypatch):
    name = "self_dev.propose_tests"
    params = {"module": "core/search/provider.py"}
    target = home / params["module"]
    target.write_text("def parse(data):\n    return data\ndef extract(): pass\n")
    (home / "core/search/test_provider.py").write_text("def test_parse(): parse({})\n")
    private = home / "tests/test_private.py"
    private.write_text("def test_SECRET(): extract()\n")
    (home / "core/search/test_alias.py").symlink_to(private)
    assert s7.derive_work_class(action=name, params=params) == "routine_custody"
    assert s7.derive_work_class(action=name, params={"cmd": "no"}) in s7.GUARDED_WORK_CLASSES
    assert name not in s7._NON_GUARDED_DIRECT_ACTIONS
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("shell"))
    result = engine._execute_action(name, params, "inspect", tier=0)
    assert result.success and len(result.output) <= PLANNER_EVIDENCE_BUDGET
    assert "scope_only=true" in result.output and "SECRET" not in result.output
    assert "unreferenced=extract" in result.output and "unreferenced=parse" not in result.output
    assert "sha256=" in result.output
    assert "provider.py" in engine._do_self_dev_propose_tests()
    for rel in ("tests/test_private.py", "core/search/test_alias.py", "../config/x", "memory/x.py"):
        with pytest.raises(ForbiddenActionError):
            engine._do_self_dev_propose_tests(module=rel)
    with request_scope(inspection=InspectionScope([home / "daemon"])):
        with pytest.raises(ForbiddenActionError):
            engine._do_self_dev_propose_tests(**params)


def test_bad_content_input_is_not_a_started_execution(engine, home):
    params = dict(content_query="007", directory=str(home / "core"), offset="1")
    result = engine._execute_action("search_files", params, "inspect", tier=0)
    assert not result.execution_started and result.result_status == "input_error"
    assert execution_fingerprint("search_files", params) != execution_fingerprint(
        "search_files", dict(params, offset=1))


def test_private_names_and_bounded_filename_page(engine, home):
    for i in range(30):
        (home / "core" / ("long" * 25 + str(i) + ".py")).touch()
    for file in ("secrets.local.yaml", "credentials.json", "secret.env", "identity.local.yaml"):
        path = home / "core" / file
        path.write_text("SECRET")
        with pytest.raises(ForbiddenActionError):
            engine._do_read_file(str(path), start_line=1)
    result = engine._do_search_files("*", str(home / "core"))
    assert int(fields(result)["returned"]) == len(result.splitlines()) - 1
    assert "SECRET" not in engine._do_search_files("*", str(home / "core"), content_query="SECRET")


def test_zero_test_scope_cannot_claim_absence(engine, home):
    from core.cognition.capability_router import observation_ok
    target = home / "core/search/provider.py"
    target.write_text("def parse(data): return data\n")
    view = engine._do_self_dev_propose_tests(module="core/search/provider.py")
    assert "tests_scanned=0" in view and "unreferenced=unknown" in view
    assert observation_ok("self_dev.propose_tests", view)


def test_content_search_all_roots_and_manual_relative_path(engine, home):
    for name in ("core", "daemon", "skills", "scripts", "docs/maez_manual", "docs/governance"):
        (home / name / "probe.md").write_text("abc\nneedle")
    view = engine._do_search_files(content_query="needle")
    assert fields(view)["observed_matches"] == "5"
    assert "docs/maez_manual/probe.md:2: needle" in view and "governance" not in view


def test_default_scope_excludes_local_owner_bindings(engine, home):
    path = home / "core/actions/workspace_host.py"
    path.parent.mkdir()
    path.write_text("OWNER_TELEGRAM_USER_ID = 12345678")
    assert "12345678" not in engine._do_search_files(content_query="OWNER_TELEGRAM")
    with pytest.raises(ForbiddenActionError):
        engine._do_read_file(str(path), start_line=1)
    with pytest.raises(ForbiddenActionError):
        engine._do_self_dev_propose_tests(str(path))


def test_streaming_content_physical_lines_and_invalid_utf8(home, monkeypatch):
    root = home / "daemon"
    (root / "a.py").write_bytes(b"one\rtwo\r\nx\fneedle\n")
    (root / "binary").write_bytes(b"needle\n" + 12000 * b"z" + b"\xff")
    scope = InspectionScope([root])
    monkeypatch.setattr(scope, "read_text", lambda *args: pytest.fail("buffered whole file"))
    view = scope.search("*", root, content_query="needle")
    assert fields(view)["observed_matches"] == "1" and fields(view)["truncated"] == "true"
    assert "daemon/a.py:3: " in view and "binary" not in view


def test_manifest_marks_scoped_evidence_as_partial(engine):
    entries = build_manifest(producer_id="inspection", probe=engine_probe(engine))
    for name in ("search_files", "read_file", "self_dev.propose_tests"):
        row = next(item for item in entries if item.capability == name)
        assert "scope_only" in row.evidence_semantics


@pytest.mark.parametrize("all_roots", [False, True], ids=["core", "all"])
@pytest.mark.parametrize("query,rel", [
    ("def derive_work_class", "core/governance/operator_user_boundary.py"),
    ("class InspectionScope", "core/actions/inspection_scope.py"),
    ("def observation_ok", "core/cognition/capability_router.py"),
])
def test_content_finds_real_core_symbols_across_the_full_tree(engine, all_roots, query, rel):
    root = Path(__file__).resolve().parents[1]
    scope = InspectionScope([root / name for name in ("core", "daemon", "scripts", "skills", "docs/maez_manual")],
                            excluded=[root / "core/actions/workspace_host.py"])
    directory = "" if all_roots else str(root / "core")
    with request_scope(inspection=scope):
        result = engine.search_files(directory=directory, content_query=query, reasoning="inspect")
    line = next(i for i, s in enumerate((root / rel).read_text().splitlines(), 1) if s.startswith(query))
    assert result.success and f"{rel}:{line}: {query}" in result.output
    assert fields(result.output)["enumeration_complete"] == "true"


def test_content_walk_has_its_own_bound_and_preserves_filename_limit(home):
    root = home / "daemon"
    scope = InspectionScope([root])
    for i in range(300):
        (root / f"file{i}.py").write_text("needle")
    names = fields(scope.search("*", root))
    assert names["observed_matches"] == "256" and names["enumeration_complete"] == "false"
    content = fields(scope.search("*", root, content_query="needle", offset=299, limit=1))
    assert content["enumeration_complete"] == "true" and content["observed_matches"] == "300"
    assert content["returned"] == "1" and content["truncated"] == "true"
    for i in range(300, 4097):
        (root / f"file{i}.py").touch()
    capped = fields(scope.search("*.md", root, content_query="needle"))
    assert capped["enumeration_complete"] == "false" and capped["truncated"] == "true"


def test_content_walk_discards_binary_hits_and_skips_special_files(home):
    root = home / "daemon"
    os.mkfifo(root / "fifo")
    (root / "binary").write_bytes(b"needle\n" + b"x" * 12000 + b"\x00")
    (root / "too_large").write_bytes(b"needle" + b"x" * 1048576)
    (root / "source").write_text("needle")
    view = InspectionScope([root]).search("*", root, content_query="needle")
    assert fields(view)["observed_matches"] == "1"
    assert view.splitlines()[1:] == ["daemon/source:1: needle"]
