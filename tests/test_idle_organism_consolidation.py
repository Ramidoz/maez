"""TEST_ONLY. Private exports, real Workshop journals and a CPU-only idle pass."""

from contextlib import closing
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

import pytest

from tests.test_memory_organism_shadow_eval import SECRET, atom, contents, rich_export, write_rows
from tests.test_skill_abstraction_reactor import _apprentice, journal as journal
from tests.test_temperament_producers import _history, _pins

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "idle_organism_consolidation.py"
RECEIPT = "consolidation_receipt.json"
SUMMARY = "consolidation_summary.md"
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
PHASES = ("memory", "workshop", "temperament")


def _api():
    assert SCRIPT.is_file(), "idle consolidation runner is missing"
    from scripts import idle_organism_consolidation as idle

    assert Path(idle.__file__).resolve() == SCRIPT
    return idle


def _cli(*args):
    assert SCRIPT.is_file(), "idle consolidation runner is missing"
    return subprocess.run(
        [sys.executable, "-I", "-B", SCRIPT, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    folder = tmp_path / "private-scratch"
    folder.mkdir()
    monkeypatch.setenv("TMPDIR", str(folder))
    yield folder
    assert not list(folder.iterdir())


def _observations(root, n, *, unpinned=False, duplicate=False):
    rows = _history(n)
    for row in rows:
        row["owner"]["bond_id"] = SECRET
    if duplicate:
        rows[-1] = rows[0]
    # Host measurements, with one known direction and two correlated residual channels.
    header = dict(
        bond_id=SECRET,
        witness_index={} if unpinned else _pins(rows),
        known_axes=[[1, 0, 0]],
        telemetry=[[i % 2, i, -i] for i in range(n)],
    )
    write_rows(root / "temperament_observations.jsonl", [header, *rows])


@pytest.fixture
def workshop(tmp_path, monkeypatch):
    from core.self_dev import myelinated_skills as skills, workshop_runtime

    root = tmp_path / SECRET
    root.mkdir()
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(workshop_runtime, "DEFAULT_WORKSHOP_DIR", root / "workshop")
    for i, sep in enumerate(",-|;!"):
        spec = dict(
            name=f"private_skill_{i}",
            purpose=SECRET,
            contract="finite JSON",
            limitations="fixture",
            source=f"def run(s): return s.strip().casefold().replace({sep!r}, ' ').split()",
            cases=[dict(input=f" A{sep}B ", expected=["a", "b"])],
            provenance_origin="maez_solo",
        )
        with skills.execution(f"test-{i}"):
            if i == 4:
                spec["cases"] = [dict(input=SECRET, expected=None)]
                with pytest.raises(workshop_runtime.WorkshopError, match="failed=1"):
                    skills.dispatch("verify", spec, external=False)
            else:
                assert skills.dispatch("verify", spec, external=False)["version"] == 1
    return root


def test_all_phases_are_deterministic_private_and_detached(workshop, scratch, tmp_path):
    rich_export(workshop)
    _observations(workshop, 30)
    before = contents(workshop)
    outputs = []
    for index, flag in enumerate(("--snapshot-dir", "--stage-from")):
        out = tmp_path / f"report-{index}"
        result = _cli(flag, workshop, "--out-dir", out)
        assert result.returncode == 0, result.stderr
        assert {f.name for f in out.iterdir()} == {RECEIPT, SUMMARY}
        assert all(f.stat().st_mode & 0o077 == 0 for f in out.iterdir())
        outputs.append(((out / RECEIPT).read_bytes(), (out / SUMMARY).read_bytes()))
        assert contents(workshop) == before
        assert not list(scratch.iterdir())
        summary = (out / SUMMARY).read_text()
        for private in (
            SECRET,
            "private_skill",
            "casefold",
            "episode-",
            "relay clicked",
            "porch light",
        ):
            assert (
                private not in result.stdout + result.stderr + summary + (out / RECEIPT).read_text()
            )
        for label in (
            "live_influence: false",
            "F1",
            "160 misses",
            "RRR",
            "Workshop",
            "1 counterexample.",
            "1 of 12",
            "30",
        ):
            assert label in summary
    assert outputs[0] == outputs[1]
    report = json.loads(outputs[0][0])
    assert report["preempted"] is report["live_influence"] is False
    assert all(report[phase]["live_influence"] is False for phase in PHASES)
    memory = report["memory"]
    assert memory["census"]["total_atoms"] == 330
    assert memory["census"]["evaluable"] == 160
    assert memory["census"]["misses"] == memory["census"]["replayed"] == 160
    assert memory["census"]["verdict"] == "ADMIT_SHADOW"
    assert memory["weave"]["episodes_indexed"] == 7
    assert memory["weave"]["verdict"] == "ADMIT_SHADOW"
    # Disk receipts alone cannot supply sealed process outcomes.
    assert memory["tournament"]["verdict"] == memory["sleep"]["verdict"] == INSUFFICIENT
    assert memory["sleep"]["archive_size"] == 3
    assert len(bytes.fromhex(memory["input_manifest_digest"])) == 32
    skills = report["workshop"]
    assert skills["skills_scanned"] == 4 and skills["counterexamples_mined"] == 1
    assert 0 < len(skills["candidates"]) <= 5
    assert all(
        c["delta_mdl"] < 0 and len(bytes.fromhex(c["digest"])) == 32 for c in skills["candidates"]
    )
    assert skills["candidates"][0]["uses"] == 4
    readiness = report["temperament"]
    assert readiness["parameters_ready"] == 1
    assert readiness["parameters_null"] == 11
    assert len(bytes.fromhex(readiness["axis_13_digest"])) == 32
    assert "proposed_value" not in str(report) and "weights" not in str(report)


@pytest.mark.parametrize("sparse", [False, True])
def test_sparse_success_and_stdout(sparse, tmp_path, scratch):
    root = tmp_path / "snapshot"
    root.mkdir()
    if sparse:
        write_rows(root / "layer0.jsonl", [atom(SECRET)])
    result = _cli("--snapshot-dir", root)
    assert result.returncode == 0 and not result.stderr
    assert "live_influence: false" in result.stdout and SECRET not in result.stdout
    r = json.loads(result.stdout.split("```json\n")[1].split("```")[0])
    assert not r["preempted"] and not r["live_influence"]
    assert r["memory"]["verdict"] == r["temperament"]["verdict"] == INSUFFICIENT
    assert r["memory"]["census"]["total_atoms"] == int(sparse)
    assert r["workshop"]["verdict"] == "NO_WORKSHOP_SKILLS"
    assert r["temperament"]["parameters_null"] == 12


def test_uninitialized_workshop_database_is_sparse(tmp_path, scratch):
    root = tmp_path / "snapshot"
    folder = root / ".workshop_skills"
    folder.mkdir(parents=True)
    (folder / "empty.sqlite3").touch()
    before = contents(root)
    result = _api().run_idle_consolidation(stage_from=root)
    assert result["workshop"]["verdict"] == INSUFFICIENT
    assert result["workshop"]["skills_scanned"] == 0
    assert contents(root) == before


def test_only_matching_apprentice_provenance_can_supply_compositions(journal, tmp_path, scratch):
    db, verify = journal
    verify("leaf", "def run(x): return x + [1]", [([], [1])])
    root = tmp_path / "detached"
    folder = root / ".workshop_apprentices"
    folder.mkdir(parents=True)
    solved = _apprentice(db, [(("leaf", 1),) * 3] * 3)
    db.parent.rename(root / ".workshop_skills")
    solved = solved.rename(folder / "unrelated.sqlite3")
    api = _api()
    assert not api.run_idle_consolidation(snapshot_dir=root)["workshop"]["candidates"]
    solved.rename(folder / db.name)
    before = contents(root)
    (candidate,) = api.run_idle_consolidation(snapshot_dir=root)["workshop"]["candidates"]
    assert candidate["delta_mdl"] == -4 and candidate["uses"] == 3
    assert contents(root) == before


@pytest.mark.parametrize(
    "n,options", [(29, {}), (30, {"unpinned": True}), (30, {"duplicate": True})]
)
def test_no_proxy_or_duplicate_evidence(n, options, tmp_path, scratch):
    root = tmp_path / "export"
    root.mkdir()
    _observations(root, n, **options)
    r = _api().run_idle_consolidation(snapshot_dir=root)["temperament"]
    assert r["parameters_ready"] == 0 and r["parameters_null"] == 12
    assert r["verdict"] == INSUFFICIENT and r["axis_13_digest"] is None


def test_preempt_before_work(tmp_path, scratch):
    api = _api()
    start = time.perf_counter_ns()
    receipt = api.run_idle_consolidation(snapshot_dir=tmp_path, should_preempt=lambda: True)
    assert time.perf_counter_ns() - start < 5_000_000
    assert receipt["preempted"] and receipt["live_influence"] is False


def _instrument_worker(monkeypatch, code):
    api = _api()
    bootstrap = "import sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\n"
    monkeypatch.setattr(api, "_WORKER", bootstrap + code + api._WORKER)


def test_snapshot_change_between_inventory_and_copy_is_refused(tmp_path, scratch, monkeypatch):
    root = tmp_path / "export"
    root.mkdir()
    _instrument_worker(
        monkeypatch,
        """
from scripts import memory_organism_shadow_eval as shadow
stage = shadow.stage_isolated_snapshot
def concurrent_append(source, target):
    (source / "layer0.jsonl").touch()
    return stage(source, target)
shadow.stage_isolated_snapshot = concurrent_append
""",
    )
    assert _api().main(["--snapshot-dir", str(root)]) != 0
    assert (root / "layer0.jsonl").exists()


def test_abort_during_real_mining_in_under_5ms(workshop, scratch, monkeypatch):
    _instrument_worker(
        monkeypatch,
        """
from core.self_dev import counterexample_vault as vault
shape = vault.failure_shape
def observe(value):
    result = shape(value)
    if not Path("mining").exists():
        Path("mining").touch()
    return result
vault.failure_shape = observe
""",
    )
    db_path = workshop / ".workshop_skills" / "test.sqlite3"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executemany(
            "INSERT INTO attempts(root,at,name,candidate,summary,witnesses) "
            "SELECT ?,at,name,candidate,summary,witnesses FROM attempts WHERE id=5",
            [(f"extra-{i}",) for i in range(1500)],
        )
    before = contents(workshop)
    requested = None

    def stop():
        nonlocal requested
        if any(scratch.glob("*/mining")):
            assert requested is None
            requested = time.perf_counter_ns()
            return True
        return False

    r = _api().run_idle_consolidation(stage_from=workshop, should_preempt=stop)
    elapsed = time.perf_counter_ns() - requested
    print("mining preemption through worker cleanup (ns)", elapsed)
    assert r["preempted"] and not r["live_influence"] and elapsed < 5_000_000
    assert r["memory"] and r["workshop"] is None and r["temperament"] is None
    assert contents(workshop) == before and not list(scratch.iterdir())


@pytest.mark.parametrize(
    "blocked,completed",
    [("shadow._weave", 0), ("ThirteenthAxisDiscovery.discover", 2)],
)
def test_controller_can_interrupt_a_blocked_engine(
    blocked, completed, tmp_path, scratch, monkeypatch
):
    root = tmp_path / "export"
    root.mkdir()
    _observations(root, 30)
    _instrument_worker(
        monkeypatch,
        f"""
import time
from scripts import memory_organism_shadow_eval as shadow
from core.evolution.temperament_producers import ThirteenthAxisDiscovery
def stall(*args, **kwargs):
    Path("blocked").touch()
    time.sleep(1)
    raise AssertionError("controller did not interrupt the engine")
{blocked} = stall
""",
    )
    report = _api().run_idle_consolidation(
        snapshot_dir=root, should_preempt=lambda: any(scratch.glob("*/blocked"))
    )
    assert report["preempted"] and not report["live_influence"]
    assert [key for key in PHASES if report[key] is not None] == list(PHASES[:completed])


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_cli_signal_writes_complete_preempted_pair(sig, tmp_path, scratch):
    assert SCRIPT.is_file()
    root, out = tmp_path / "snapshot", tmp_path / "report"
    root.mkdir()
    with subprocess.Popen(
        [sys.executable, "-I", "-B", SCRIPT, "--stage-from", root, "--out-dir", out],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        deadline = time.monotonic() + 10
        while not list(scratch.iterdir()) and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.001)
        requested = time.perf_counter_ns()
        proc.send_signal(sig)
        _, err = proc.communicate(timeout=5)
        elapsed = time.perf_counter_ns() - requested
    print(sig.name, "through CLI exit (ns)", elapsed)
    assert proc.returncode == 0 and not err
    assert json.loads((out / RECEIPT).read_text())["preempted"] is True
    assert "live_influence: false" in (out / SUMMARY).read_text()
    assert elapsed < 5_000_000


@pytest.mark.parametrize("name", ["memory", "logs", "config"])
def test_live_paths_and_aliases_refused(tmp_path, monkeypatch, name):
    api = _api()
    live = tmp_path / "live" / name
    live.mkdir(parents=True)
    monkeypatch.setenv("MAEZ_DATA", str(live.parent))
    clean = tmp_path / "export"
    clean.mkdir()
    alias = tmp_path / "link"
    alias.symlink_to(live)
    for path in (live, alias, alias / ".." / name, "/" + str(live)):
        assert api.main(["--snapshot-dir", str(path)]) != 0
        assert api.main(["--snapshot-dir", str(clean), "--out-dir", str(Path(path) / SECRET)]) != 0
    assert not list(live.iterdir())


def test_relative_live_root_requires_explicit_staging(tmp_path, monkeypatch, scratch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MAEZ_DATA", "runtime")
    root = tmp_path / "runtime"
    (root / "memory").mkdir(parents=True)
    write_rows(root / "memory" / "layer0.jsonl", [atom(SECRET)])
    assert _api().main(["--snapshot-dir", "runtime"]) != 0
    report = _api().run_idle_consolidation(stage_from="runtime")
    assert report["memory"]["census"]["total_atoms"] == 1


def test_refuses_output_parent_swap_during_work(tmp_path, scratch):
    root, parent = tmp_path / "snapshot", tmp_path / "safe"
    root.mkdir()
    parent.mkdir()

    def swap():
        if not parent.is_symlink() and any(scratch.iterdir()):
            parent.rmdir()
            parent.symlink_to(root)
        return False

    with pytest.raises((ValueError, OSError)):
        _api().run_idle_consolidation(
            snapshot_dir=root, out_dir=parent / "out", should_preempt=swap
        )
    assert not list(root.iterdir())


def test_publication_never_exposes_an_empty_receipt_or_leaves_partial_files(tmp_path, monkeypatch):
    api = _api()
    root, out = tmp_path / "input", tmp_path / "report"
    root.mkdir()
    out.mkdir()
    original = os.fdopen
    observed = []

    def fail_second_write(*args, **kwargs):
        observed.append((out / RECEIPT).exists())
        if len(observed) == 2:
            os.close(args[0])
            raise OSError("no space")
        return original(*args, **kwargs)

    monkeypatch.setattr(os, "fdopen", fail_second_write)
    with pytest.raises(OSError):
        api.run_idle_consolidation(snapshot_dir=root, out_dir=out, should_preempt=lambda: True)
    assert observed == [False, False]
    assert not list(out.iterdir())


def test_source_overlap_and_linked_files_refused(tmp_path, scratch, monkeypatch, capsys):
    api = _api()
    root, out = tmp_path / SECRET, tmp_path / "out"
    root.mkdir()
    out.mkdir()
    target = tmp_path / "target"
    target.write_text(SECRET)
    args = ["--stage-from", str(root), "--out-dir"]
    assert api.main([*args, str(root / "results")]) != 0
    assert not list(root.iterdir())
    (out / SUMMARY).symlink_to(target)
    assert api.main([*args, str(out)]) != 0
    assert not (out / RECEIPT).exists()
    (out / SUMMARY).unlink()
    link = root / "temperament_observations.jsonl"
    link.symlink_to(target)
    assert api.main([*args, str(out)]) != 0
    link.unlink()
    monkeypatch.setenv("TMPDIR", str(root))
    assert api.main([*args, str(out)]) != 0
    assert not list(out.iterdir()) and not list(root.iterdir())
    assert target.read_text() == SECRET
    stdout, stderr = capsys.readouterr()
    assert SECRET not in stdout + stderr


def test_isolated_import_audit_including_wal_staging_and_all_engines(workshop, scratch, tmp_path):
    api = _api()
    memory = workshop / "memory"
    memory.mkdir()
    (workshop / ".workshop_skills").rename(memory / ".workshop_skills")
    _observations(memory, 30)
    write_rows(memory / "layer0.jsonl", [atom(SECRET, lifecycle_stage="lived")])
    # Install the hook in the isolated interpreter that actually executes all three phases.
    audit = """
import sys
bad = ("torch", "cuda", "llm", "transformers", "tensorflow", "cupy", "jax",
       "onnxruntime", "openai", "anthropic", "ollama", "memory.embedder")
def check(event, args):
    if event == "import" and any(token in args[0].lower() for token in bad):
        raise SystemExit(90)
    if event == "sqlite3.connect" and "private-scratch" not in str(args[0]):
        raise SystemExit(91)
    if event == "open" and str(args[0]).endswith((".yaml", ".yml")):
        raise SystemExit(92)
sys.addaudithook(check)
"""
    program = (
        audit
        + """
sys.path.insert(0, sys.argv[1])
from scripts import idle_organism_consolidation as api
api._WORKER = %r + api._WORKER + %r
assert api.main(["--stage-from", sys.argv[2], "--out-dir", sys.argv[3]]) == 0
"""
        % (audit, "\nassert not any(t in m.lower() for m in sys.modules for t in bad)")
    )
    assert api.__file__
    with closing(sqlite3.connect(memory / "ledger.db")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE meta (key TEXT, value TEXT)")
        db.execute("INSERT INTO meta VALUES ('birth_event_turn_id', ?)", (SECRET,))
        db.commit()
        assert (memory / "ledger.db-wal").stat().st_size > 0
        before = contents(workshop)
        out = tmp_path / "report"
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", program, ROOT, workshop, out],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        assert contents(workshop) == before
    r = json.loads((out / RECEIPT).read_text())
    assert r["memory"]["census"]["total_atoms"] == 1
    assert r["workshop"]["skills_scanned"] == 4 and r["temperament"]["parameters_ready"] == 1
