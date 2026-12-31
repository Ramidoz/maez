"""TEST_ONLY. Exercise the offline CLI on exports with independently witnessed exits."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest


MODULE = "scripts.memory_organism_shadow_eval"
ROOT = Path(__file__).resolve().parents[1]
SECRET = "private-Qx71-never-publish"
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"


def cli():
    from importlib import import_module

    module = import_module(MODULE)
    assert Path(module.__file__).resolve().parents[1] == ROOT
    return module


def run_cli(*args, env=None):
    return subprocess.run(
        [sys.executable, "-B", "-m", MODULE, *map(str, args)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def atom(key, at=100, **extra):
    return (
        dict(
            source_id=key,
            source_kind="lived_episode",
            occurred_at_utc=at,
            acquired_at_utc=at,
            root_ancestry=[key],
            bond_scope="owner",
            trust_and_taint="observed",
            authorship="owner",
            granted_flows=["memory_experiment"],
            text=f"{SECRET} left a note",
        )
        | extra
    )


def contents(root):
    return {
        str(path.relative_to(root)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    }


def rich_export(root):
    from tests.test_memory_phase2_integration import export

    # Freeze three identical forecasts before observing any outcomes. The
    # duplicate votes are redundant whatever the process does. Pin one.
    ids = [SECRET + suffix for suffix in ("-a", "-b", "-c")]
    archive = [
        atom(
            key,
            source_kind="personal_context" if i == 0 else "user_message",
            metadata=dict(identity_anchor=i == 0, replay_weight=1.0),
        )
        for i, key in enumerate(ids)
    ]
    forecast = dict(
        situation=SECRET,
        recalled_ids=ids,
        probabilities=[0.5] * 3,
        predicted_at=900,
        bond_scope="owner",
        lifecycle_stage="gestation",
    )
    _, exits, popularity, agreement = export(root, rounds=5)
    write_rows(
        root / "replay_traces.jsonl",
        [dict(forecast, root_id=e.execution_root_id) for e in exits[:2]],
    )
    layer = root / "layer0.jsonl"
    sensors = list(map(json.loads, layer.read_text().splitlines()))
    for row in sensors:
        key = row["source_id"]
        if key in popularity:
            row["metadata"] = dict(
                prior_recall_count=popularity[key], prior_agreement_count=agreement[key]
            )
    # Preserve the existing cross-organ fixture's 30% split exactly.
    late = [atom(f"episode-{i}", 10000 + i) for i in range(7)]
    write_rows(layer, [*archive, *sensors, *late])
    return exits[:48]


def test_rich_cli_runs_all_stages_twice_and_only_reports_aggregates(tmp_path, capsys):
    root = tmp_path / SECRET
    root.mkdir()
    outcomes = rich_export(root)
    before = contents(root)
    reports = []
    for i in range(2):
        out, md = tmp_path / f"{i}.json", tmp_path / f"{i}.md"
        args = [
            "--snapshot-dir",
            str(root),
            "--train-fraction",
            "0.3",
            "--k",
            "1",
            "--json-out",
            str(out),
            "--md-out",
            str(md),
        ]
        assert cli().main(args, process_outcomes=outcomes) == 0
        assert capsys.readouterr() == ("", "")
        reports.append(out.read_bytes())
        r = json.loads(reports[-1])
        score = md.read_text()
        for private in (SECRET, "indicator pulse", "relay clicked", "porch light", "sensor-"):
            assert private not in score + out.read_text()
        assert "live_influence: false" in score
        assert "p95" in score and "ms" in score and "Holm" in score
        assert "Hit@1" in score and "F1" in score and "RRR" in score
        assert r["live_influence"] is False and r["verdict"] == "ADMIT_SHADOW"
        assert len(r["input_manifest_digest"]) == 64
        f1 = r["census"]
        assert f1["total_atoms"] == 330
        assert f1["evaluable"] == f1["delivery_basis"]["replayed"] == 160
        assert f1["miss_rate"] > 0.05 and f1["demand_met"]
        t = r["tournament"]
        assert t["plants_rejected"] and t["verdict"] == "ADMIT_SHADOW"
        assert t["training_outcomes"] == 48
        assert set(t["arms"]) == {
            "context",
            "program",
            "weaver",
            "policy",
            "swap",
            "popularity",
            "self_confirmation",
        }
        for name in ("weaver", "policy"):
            arm = t["arms"][name]
            assert arm["verdict"] == "ADMIT_SHADOW"
            assert arm["n"] == 112 and arm["holm_pass"]
            assert arm["placebo_rank"] == 1 and arm["placebo_p_value"] == 0.05
            assert arm["p95_within_limit"] and arm["ci_low"] > 0 and arm["paired_p"] < 0.05
            assert arm["hit_at_k"] > max(
                arm[key] for key in ("time_index", "incumbent", "swap", "untrained", "best_placebo")
            )
            assert arm["independent_root_recall"] > 0 and arm["brier_candidate"] is None
        for name in ("popularity", "self_confirmation"):
            plant = t["arms"][name]
            assert plant["verdict"] == "REJECT" and plant["placebo_rank"] == 20
            assert plant["abstention_rate"] == 0
            # Validation-only arms always get REJECT, even on a high score.
            for primary in ("policy", "weaver"):
                assert t["arms"][primary]["n"] == plant["n"]
                assert t["arms"][primary]["hit_at_k"] > plant["hit_at_k"]
        weave = r["weave"]
        assert weave["verdict"] == "PASS" and weave["episodes_indexed"] == 7
        assert 0 < weave["pairs_evaluated"] <= weave["exhaustive_pairs"] == 21
        sleep = r["sleep"]
        assert sleep["verdict"] == "PASS" and sleep["archive_size"] == 3
        assert sleep["traces"] == 2 and sleep["identity_anchors_preserved"] == 1
        assert sleep["suppressed_count"] == 2
        assert sleep["distractor_suppression_ratio"] == pytest.approx(0.96)
        assert len(sleep["replay_digest"]) == 64
    assert reports[0] == reports[1]
    assert contents(root) == before


def test_disk_journal_cannot_mint_process_witnesses(tmp_path):
    root = tmp_path / "export"
    root.mkdir()
    rich_export(root)
    out = tmp_path / "disk.json"
    result = run_cli("--snapshot-dir", root, "--json-out", out, "--train-fraction", 0.3, "--k", 1)
    assert result.returncode == 0, result.stderr
    assert SECRET not in result.stdout + result.stderr + out.read_text()
    r = json.loads(out.read_bytes())
    assert r["verdict"] == r["sleep"]["verdict"] == r["tournament"]["verdict"] == INSUFFICIENT
    assert r["tournament"]["training_outcomes"] == 0
    assert r["tournament"]["arms"]["weaver"]["n"] == 112
    assert "sealed" in result.stdout.lower()


@pytest.mark.parametrize("small", [False, True])
def test_empty_or_sparse_is_successful_but_insufficient(tmp_path, small):
    root = tmp_path / "snapshot"
    root.mkdir()
    if small:
        from tests.test_memory_phase2_integration import export

        export(root, rounds=1)
    before = contents(root)
    out = tmp_path / "receipt.json"
    result = run_cli("--snapshot-dir", root, "--json-out", out)
    assert result.returncode == 0 and not result.stderr
    assert INSUFFICIENT in result.stdout and "live_influence: false" in result.stdout
    r = json.loads(out.read_bytes())
    assert r["lifecycle_stage"] == "gestation" and not r["live_influence"]
    assert r["verdict"] == INSUFFICIENT
    assert r["census"]["evaluable"] == (32 if small else 0)
    assert r["census"]["miss_rate"] == (1 if small else None)
    for stage in ("tournament", "weave", "sleep"):
        assert r[stage]["verdict"] == INSUFFICIENT
    assert contents(root) == before


def test_weave_native_and_exported_consent_before_encoding(tmp_path, monkeypatch):
    from core.memory import episodes
    from core.memory.scalable_narrative_weave import ScalableNarrativeWeaver

    root = tmp_path / "snapshot"
    root.mkdir()
    hidden = "HiddenParticipant"
    rows = [
        atom("source", source_kind="user_message"),
        atom("tainted", trust_and_taint="untrusted"),
        atom("foreign", bond_scope="another"),
        atom("denied", consent=False),
        atom("blocked", metadata={"text_allowed": False}),
        atom("closed", granted_flows=[]),
        atom("only-person", text=hidden, metadata={"participants": [hidden]}),
        atom("redacted", text=f"{hidden} took the train", participants=[hidden]),
        atom("retired"),
        atom("current", at=110, correction_of="retired"),
    ]
    # Enough episodes that even a dense burst must beat exhaustive search.
    rows.extend(atom(f"e-{i}", 200 + i) for i in range(80))
    write_rows(root / "layer0.jsonl", rows)
    with closing(sqlite3.connect(root / "lived_episodes.db")) as db:
        db.executescript(episodes._SCHEMA)
        db.execute(
            "INSERT INTO episodes (id,created_at,occurred_at,title,summary,participants_json,"
            "source_memory_ids_json,source_kind) VALUES (?,?,?,?,?,?,?,?)",
            (
                "native",
                "2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z",
                "",
                f"{hidden} walked home",
                json.dumps([hidden]),
                '["source"]',
                "telegram_exchange",
            ),
        )
        db.commit()
    encoded = []
    original = ScalableNarrativeWeaver.__init__

    def observe(self, **kwargs):
        original(self, **kwargs)
        encode = self._encoder.encode

        def inspect(text):
            encoded.append(text)
            return encode(text)

        monkeypatch.setattr(self._encoder, "encode", inspect)

    monkeypatch.setattr(ScalableNarrativeWeaver, "__init__", observe)
    out = tmp_path / "result"
    assert cli().main(["--snapshot-dir", str(root), "--json-out", str(out)]) == 0
    weave = json.loads(out.read_text())["weave"]
    assert weave["episodes_indexed"] == len(encoded) == 83
    assert all(hidden not in text for text in encoded)
    assert any("walked home" in text for text in encoded)
    assert weave["exhaustive_pairs"] == 83 * 82 // 2
    assert 0 < weave["pairs_evaluated"] < weave["exhaustive_pairs"]
    assert weave["pair_reduction_pct"] == pytest.approx(
        100 * (1 - weave["pairs_evaluated"] / weave["exhaustive_pairs"])
    )


def test_stage_from_includes_uncheckpointed_commits_without_opening_source_sqlite(
    tmp_path, monkeypatch
):
    source = tmp_path / "source #1?"
    memory = source / "memory"
    logs = source / "logs"
    memory.mkdir(parents=True)
    logs.mkdir()
    write_rows(
        memory / "layer0.jsonl",
        [
            atom("lived", lifecycle_stage="lived"),
            atom("other", lifecycle_stage="rehearsal", bond_scope=SECRET),
        ],
    )
    write_rows(logs / "execution_receipts.jsonl", [])
    (source / "unrelated.key").write_text(SECRET)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))
    with closing(sqlite3.connect(memory / "ledger.db")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE meta (key TEXT, value TEXT)")
        db.execute("INSERT INTO meta VALUES ('birth_event_turn_id', ?)", (SECRET,))
        db.commit()
        assert (memory / "ledger.db-wal").stat().st_size > 0
        before = contents(source)
        dest = tmp_path / "private"
        module = cli()
        connect = sqlite3.connect

        def only_private(path, *args, **kwargs):
            assert str(source) not in str(path) and source.as_uri() not in str(path)
            return connect(path, *args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", only_private)
        module.stage_isolated_snapshot(source, dest)
        assert dest.stat().st_mode & 0o777 == 0o700
        assert (dest / "logs/execution_receipts.jsonl").read_bytes() == b""
        assert not (dest / "unrelated.key").exists()
        assert not (dest / "memory/ledger.db-wal").exists()
        with closing(
            connect((dest / "memory/ledger.db").as_uri() + "?immutable=1", uri=True)
        ) as copy:
            assert copy.execute("SELECT value FROM meta").fetchone()[0] == SECRET
        for i, extra in enumerate(([], ["--lifecycle-stage", "rehearsal", "--bond-scope", SECRET])):
            out = tmp_path / f"r{i}"
            assert module.main(["--stage-from", str(source), "--json-out", str(out), *extra]) == 0
            receipt = json.loads(out.read_text())
            assert receipt["lifecycle_stage"] == ("lived", "rehearsal")[i]
            assert receipt["census"]["total_atoms"] == 1
            assert SECRET not in out.read_text()
            assert not list(scratch.iterdir())
        assert contents(source) == before


@pytest.mark.parametrize("name", ["memory", "logs", "config"])
def test_refuses_live_direct_descendant_and_aliases_before_reports(tmp_path, monkeypatch, name):
    live = tmp_path / "runtime" / name
    nested = live / SECRET
    nested.mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(live, target_is_directory=True)
    monkeypatch.setenv("MAEZ_DATA", str(live.parent))
    monkeypatch.setenv("MAEZ_CONFIG", str(live.parent / "config"))
    out = tmp_path / "report"
    for path in (live, nested, alias, alias / SECRET, "/" + str(nested)):
        assert cli().main(["--snapshot-dir", str(path), "--json-out", str(out)]) != 0
        assert not out.exists()
    clean = tmp_path / "snapshot"
    clean.mkdir()
    assert cli().main(["--snapshot-dir", str(clean), "--md-out", str(live / "out")]) != 0
    assert not (live / "out").exists()


@pytest.mark.parametrize("flag", ["--snapshot-dir", "--stage-from"])
def test_refuses_linked_inputs_unsafe_output_and_scratch_overlap(tmp_path, monkeypatch, flag):
    source = tmp_path / "source"
    source.mkdir()
    private = tmp_path / SECRET
    private.write_text(SECRET)
    out = tmp_path / "receipt"
    link = source / "layer0.jsonl"
    for bind in (link.symlink_to, link.hardlink_to):
        bind(private)
        assert cli().main([flag, str(source), "--json-out", str(out)]) != 0
        assert not out.exists()
        link.unlink()
    args = [flag, str(source), "--json-out", str(out)]
    for bad in (source / "score", private, out):
        assert cli().main([*args, "--md-out", str(bad)]) != 0
        assert not out.exists()
    assert private.read_text() == SECRET
    if flag == "--stage-from":
        with pytest.raises(ValueError):
            cli().stage_isolated_snapshot(source, source / "copy")
        monkeypatch.setenv("TMPDIR", str(source))
        assert cli().main(args) != 0
        assert not list(source.iterdir())


def test_cli_import_and_runtime_cpu_only_in_isolated_subprocess(tmp_path):
    root = tmp_path / "snapshot"
    root.mkdir()
    write_rows(
        root / "layer0.jsonl",
        [
            atom("one", provenance_source="tool_observation"),
            atom("two", metadata={"provenance_source": "user_utterance"}),
        ],
    )
    script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
bad = ("torch", "cuda", "llm", "openai", "ollama", "anthropic", "cupy", "transformers",
       "tensorflow", "jax", "onnxruntime", "memory.embedder")
attempts = []
def audit(event, args):
    if event == "import" and any(word in args[0].lower() for word in bad):
        attempts.append(args[0])
        raise AssertionError(args[0])
    if event == "open" and str(args[0]).endswith((".yaml", ".yml")):
        raise AssertionError("configuration read")
sys.addaudithook(audit)
from scripts import memory_organism_shadow_eval as module
assert Path(module.__file__).resolve().parents[1] == Path(sys.argv[1])
assert module.main(["--snapshot-dir", sys.argv[2], "--json-out", sys.argv[3]]) == 0
from tests.test_memory_organism_shadow_eval import rich_export
rich = Path(sys.argv[2]).parent / "rich"
rich.mkdir()
outcomes = rich_export(rich)
assert module.main(["--stage-from", str(rich), "--train-fraction", "0.3", "--k", "1"],
                   process_outcomes=outcomes) == 0
assert not attempts and not [m for m in sys.modules if any(word in m.lower() for word in bad)]
"""
    out = tmp_path / "receipt"
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", script, str(ROOT), str(root), str(out)],
        cwd=tmp_path,
        env=dict(os.environ, CUDA_VISIBLE_DEVICES=""),
        text=True,
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "**ADMIT_SHADOW**" in result.stdout
    assert SECRET not in result.stdout + result.stderr
    assert json.loads(out.read_text())["weave"]["episodes_indexed"] == 2


def test_config_legacy_ledger_override_and_lexical_aliases_are_protected(tmp_path, monkeypatch):
    from core.infra import paths

    monkeypatch.chdir(tmp_path)
    config = tmp_path / "original" / "config"
    config.mkdir(parents=True)
    monkeypatch.setattr(paths, "_LEGACY_DEFAULT_HOME", str(config.parent))
    monkeypatch.setenv("MAEZ_CONFIG", str(tmp_path / "redirected"))
    live = tmp_path / "custom"
    live.mkdir()
    (live / "ledger.db").touch()
    monkeypatch.setenv("MAEZ_LEDGER_DB_PATH", str(live / "ledger.db"))
    link = tmp_path / "link"
    link.symlink_to(live, target_is_directory=True)
    for path in (config, live, link / "..", ""):
        assert cli().main(["--snapshot-dir", str(path)]) != 0
    assert cli().main(["--stage-from", ""]) != 0
    assert cli().main(["--stage-from", str(config)]) != 0


def test_strict_phase_proof_never_locks_direct_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "snapshot"
    root.mkdir()
    path = root / "ledger.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE meta (key TEXT, value TEXT)")
    before = contents(root)
    module = cli()
    monkeypatch.setenv("MAEZ_S1_PHASE_TRUTH", "1")
    connect = sqlite3.connect
    opens = []

    def watch(database, *args, **kwargs):
        if str(path) in str(database):
            opens.append(str(database))
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", watch)
    # Partial schema must remain UNKNOWN. No plain mode=ro phase lookup.
    assert module.main(["--snapshot-dir", str(root)]) != 0
    assert opens and all("immutable=1" in uri for uri in opens)
    assert contents(root) == before


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_staging_refuses_orphan_sqlite_sidecars(tmp_path, suffix):
    root = tmp_path / "source"
    root.mkdir()
    (root / ("ledger.db" + suffix)).write_text(SECRET)
    before = contents(root)
    assert cli().main(["--stage-from", str(root)]) != 0
    assert contents(root) == before


def test_restricted_parent_and_aliases_never_enter_f1_or_child_weave(tmp_path, monkeypatch):
    from core.memory import episodes
    from scripts import memory_retrospective_miss_census as f1
    from tests.test_memory_phase2_integration import export

    root = tmp_path / "export"
    root.mkdir()
    export(root, rounds=1)
    layer = root / "layer0.jsonl"
    rows = list(map(json.loads, layer.read_text().splitlines()))
    rows[0].update(text=f"{SECRET} train", participants=[SECRET])
    rows.extend(
        [
            atom(
                "parent", text=SECRET, source_kind="user_message", metadata={"text_allowed": False}
            ),
            atom("forbidden", text=SECRET, metadata={"consent_tier": 3}),
        ]
    )
    write_rows(layer, rows)
    with closing(sqlite3.connect(root / "lived_episodes.db")) as db:
        db.executescript(episodes._SCHEMA)
        db.execute(
            "INSERT INTO episodes (id,created_at,occurred_at,title,summary,participants_json,"
            "source_memory_ids_json,source_kind) VALUES (?,?,?,?,?,?,?,?)",
            (
                "native",
                "1970-01-01T00:03:00Z",
                "1970-01-01T00:03:00Z",
                "",
                SECRET,
                "[]",
                '["parent"]',
                "telegram_exchange",
            ),
        )
        db.commit()
    inspected = []
    tokenize = f1._tokenize

    def observe(text):
        inspected.append(text)
        return tokenize(text)

    monkeypatch.setattr(f1, "_tokenize", observe)
    output = tmp_path / "receipt"
    assert cli().main(["--snapshot-dir", str(root), "--json-out", str(output)]) == 0
    assert inspected and not any(SECRET in s for s in inspected)
    assert json.loads(output.read_text())["weave"]["episodes_indexed"] == 0


@pytest.mark.parametrize("issue", ["shared_root", "malformed", "future", "foreign", "unbound"])
def test_sleep_requires_independent_eligible_pre_exit_forecasts(tmp_path, issue):
    root = tmp_path / "export"
    root.mkdir()
    outcomes = rich_export(root)
    receipts = root / "execution_receipts.jsonl"
    path = root / "replay_traces.jsonl"
    rows = list(map(json.loads, path.read_text().splitlines()))
    if issue == "shared_root":
        journal = list(map(json.loads, receipts.read_text().splitlines()))
        for row in journal[:2]:
            row["turn_root_id"] = "shared"
        write_rows(receipts, journal)
    elif issue == "malformed":
        rows[1].pop("probabilities")
    elif issue == "future":
        rows[1]["predicted_at"] = outcomes[1].observed_at
    elif issue == "foreign":
        rows[1]["bond_scope"] = "outside"
    else:
        rows[1]["recalled_ids"][1] = "outside"
    write_rows(path, rows)
    output = tmp_path / "report"
    assert (
        cli().main(
            ["--snapshot-dir", str(root), "--json-out", str(output)],
            process_outcomes=outcomes,
        )
        == 0
    )
    result = json.loads(output.read_text())
    assert result["sleep"]["traces"] < 2
    assert result["sleep"]["suppressed_count"] in (0, None)
    assert result["sleep"]["verdict"] == INSUFFICIENT
    assert result["census"]["evaluable"] == 160


def test_refuses_swapped_parent_at_output_time(tmp_path, monkeypatch):
    source, parent = tmp_path / "export", tmp_path / "dest"
    source.mkdir()
    parent.mkdir()
    module = cli()
    evaluate = module._evaluate

    def swapped(*args):
        result = evaluate(*args)
        parent.rmdir()
        parent.symlink_to(source, target_is_directory=True)
        return result

    monkeypatch.setattr(module, "_evaluate", swapped)
    assert module.main(["--snapshot-dir", str(source), "--md-out", str(parent / "out")]) != 0
    assert not list(source.iterdir())


def test_process_cues_must_respect_explicit_scope_and_phase(tmp_path):
    from tests.test_memory_phase2_integration import export

    root = tmp_path / "export"
    root.mkdir()
    export(root, rounds=1)
    journal = root / "execution_receipts.jsonl"
    rows = list(map(json.loads, journal.read_text().splitlines()))
    rows[0]["privacy_access"] = "private"
    rows[1]["lifecycle_stage"] = "lived"
    rows[2]["metadata"] = {"bond_scope": "other"}
    write_rows(journal, rows)
    out = tmp_path / "report"
    assert cli().main(["--snapshot-dir", str(root), "--json-out", str(out)]) == 0
    assert json.loads(out.read_text())["census"]["witnessed_outcomes"] == 29


def test_cannot_count_a_journal_row_as_sealed_even_on_small_exports(tmp_path):
    from types import SimpleNamespace
    from tests.test_memory_phase2_integration import export

    root = tmp_path / "export"
    root.mkdir()
    _, exits, *_ = export(root, rounds=1)
    bad = SimpleNamespace(execution_root_id=exits[0].execution_root_id)
    assert cli().main(["--snapshot-dir", str(root)], process_outcomes=[bad]) != 0


def test_optional_stages_skip_unselected_work_and_label_filter(tmp_path, monkeypatch, capsys):
    module = cli()

    def unexpected(*args):
        pytest.fail("unselected stage ran")

    monkeypatch.setattr(module, "_tournament", unexpected)
    monkeypatch.setattr(module, "_sleep", unexpected)
    root = tmp_path / "export"
    root.mkdir()
    write_rows(root / "layer0.jsonl", [atom("first"), atom("second")])
    out = tmp_path / "result"
    assert (
        module.main(
            [
                "--snapshot-dir",
                str(root),
                "--json-out",
                str(out),
                "--stage",
                "weave",
                "--stage",
                "census",
                "--lifecycle-stage",
                "rehearsal",
            ]
        )
        == 0
    )
    summary = capsys.readouterr().out
    r = json.loads(out.read_text())
    assert r["verdict"] == INSUFFICIENT
    assert r["weave"]["episodes_indexed"] == 2 and r["census"]["total_atoms"] == 2
    assert r["tournament"]["verdict"] == r["sleep"]["verdict"] == "SKIPPED"
    assert "SKIPPED" in summary and "explicit filter" in summary


def test_real_ledger_and_snapshot_copy_have_identical_receipts(tmp_path, monkeypatch):
    from tests.test_phase0_ledger import _ledger

    root = tmp_path / "snapshot"
    root.mkdir()
    _ledger(root)
    monkeypatch.setenv("MAEZ_S1_PHASE_TRUTH", "1")
    before = contents(root)
    reports = []
    for flag in ("--snapshot-dir", "--stage-from"):
        out = tmp_path / flag
        assert cli().main([flag, str(root), "--json-out", str(out)]) == 0
        reports.append(out.read_bytes())
        assert contents(root) == before
    assert reports[0] == reports[1]
    assert json.loads(reports[0])["census"]["total_atoms"] == 2


def test_phase0_nontext_skill_links_are_preserved(tmp_path):
    row = atom(
        "workshop",
        text=None,
        content_sha256="1" * 64,
        granted_flows=[],
        source_kind="workshop_skill_attempt",
        skill_name="double",
    )
    write_rows(tmp_path / "layer0.jsonl", [row])
    reader = cli()._Reader(tmp_path)
    (record,), _, _ = reader.prefix(knowledge_cutoff_utc=1000)
    assert record.text is None and record.skill_name == "double"
