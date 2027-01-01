"""Check Track A ignore rules without creating any live runtime state."""

from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _ignored_by_root_gitignore(path: str) -> bool:
    # --no-index makes Git evaluate the patterns even for tracked source files.
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--verbose", "--", path],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode == 1:
        return False
    result.check_returncode()
    # Verbose output also reports local exclusions and explicit ! exceptions.
    source, _, rule = result.stdout.split(":", 2)
    return source == ".gitignore" and not rule.startswith("!")


@pytest.mark.parametrize(
    "path",
    [
        "memory/.workshop_living.lock",
        "memory/.workshop_shared_taint",
        "memory/.workshop_skills/",
        "memory/.workshop_taint.json",
        "memory/.workshop_versions/",
        "memory/gestation_archive_2026-12-14/",
        "memory/gestation_archive_2027-01-01/ledger.sqlite3",
        "memory/last_external_consolidation.txt",
        "memory/organic_rhythm.json",
        "memory/plastic/",
        "memory/telegram_update_watermark.json",
        "memory/workshop/",
        ".organism_shadow/",
        "memory/.organism_shadow/",
        ".workshop_reactor/test/vault.sqlite3",
    ],
)
def test_track_a_runtime_is_ignored(path):
    assert _ignored_by_root_gitignore(path)


@pytest.mark.parametrize(
    "path",
    [
        "memory/memory_manager.py",
        "memory/__init__.py",
        "memory/embedding_contract.json",
        "memory/gestation_archive_index.py",
        "memory/workshop.py",
        "core/memory/__init__.py",
        "core/plastic/__init__.py",
        "docs/provenance/WITNESSED_CONSEQUENCE_V1.md",
        "research/.organism_shadow/notes.md",
        "scripts/.workshop_reactor/example.py",
        "tests/test_soul_and_birth_truth.py",
        "tests/fixtures/memory/organic_rhythm.json",
    ],
)
def test_source_and_similarly_named_paths_stay_visible(path):
    assert not _ignored_by_root_gitignore(path)


def test_no_additional_tracked_files_match_gitignore():
    # These reports already matched at 826513fd. Allow that set to shrink.
    existing = {
        "docs/eval/runs/longmemeval_oracle_sonnet30_full_2026-04-30.json",
        "docs/eval/runs/longmemeval_s_sonnet30_full_2026-04-30.json",
        "logs/backup_drill_2026-04-30T18-10-01.json",
    }
    # Use the repository's .gitignore files, including nested exceptions,
    # independently of developer-specific global and .git/info/exclude rules.
    matches = subprocess.check_output(
        ["git", "ls-files", "--cached", "--ignored", "--exclude-per-directory=.gitignore"],
        cwd=ROOT,
        text=True,
    )
    assert set(matches.splitlines()) <= existing
