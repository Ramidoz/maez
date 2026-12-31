"""Shadow-only sleep dataset and voice canaries (DNS §8 Ruling 6, §G.7).

The input is a detached, read-only export of witnessed Layer 0/1 atoms.
No journal, transcript, checkpoint, model, or service is opened. The host
supplies its trusted atom_id -> witness_sha256 index separately. An export
seal binds the entire projected row except witness_sha256 using sorted,
compact ASCII JSON. The check establishes integrity against that index.
The original OS execution and the exporting host remain trust boundaries.

Skill payloads contain ordered attempts with id, root, decoded candidate,
summary and witnesses, plus an optional decoded stress_test per attempt.
Stress also requires detached batch inputs, tagged outputs and verdicts.
The ordinary stress journal alone does not retain these preimages.
Sandbox payloads join base text to the ADR 0046 record and replay artifacts.
Correction payloads join an authenticated MeaningLedger event to its active
binding and a separate host verification of the reference. Calibration is
a distinct, digest-only partition, never testimony as lived experience.

The Phase A design draws on R³ (arXiv:2612.35479) and Sleep-Time Training
(arXiv:2611.39784). Sparse targets and voice thresholds are shadow
experiment settings. No fitting, identity acceptance or activation here.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, fields, replace
from hashlib import sha256
import json
import keyword
import math
from pathlib import Path
import re
from runpy import run_path
import sys
from types import MappingProxyType

from core.infra import paths, secrets
from core.plastic import meaning_ledger as meanings
from core.policies import sandbox_witnesses as sandbox
from core.voice_continuity import preflight, schema

# The self_dev package initializer loads a model client. Load just the tracked
# validator, as in meaning_ledger's isolated parser. Never run exported code.
_HARVESTER = Path(__file__).resolve().parents[1] / "self_dev/defect_harvester.py"
_check_target = run_path(str(_HARVESTER))["check_target"]


def _wire(value) -> str:
    # Same encoding as skill_guest.canonical, without importing self_dev's model clients.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(text: str) -> str:
    return sha256(text.encode()).hexdigest()


def _digest(value) -> str:
    return _sha(_wire(value))


def _hash(value) -> bool:
    return type(value) is str and re.fullmatch("[a-f0-9]{64}", value) is not None


def _positive(value) -> bool:
    return type(value) is int and 0 < value < 2**63


def _text(value) -> bool:
    return type(value) is str and bool(value.strip()) and "\0" not in value


class _Quarantine(ValueError):
    """Only fixed reason codes may cross the firewall."""


def _require(condition, reason="invalid_evidence"):
    if not condition:
        raise _Quarantine(reason)


_BANNED = frozenset(
    {
        "freeform_chat",
        "dream_state",
        "self_authored_prose",
        "external_web",
        "web_tainted",
        "unverified_draft",
    }
)
_ORIGIN_KEYS = frozenset(
    {
        "provenance",
        "provenance_source",
        "provenance_origin",
        "source_kind",
        "origin",
        "trust_and_taint",
    }
)
_SECRET = re.compile(
    r"gh[pousr]_|github_pat_|-----BEGIN [\w -]*PRIVATE KEY-----|\bBearer\s+\S+"
    r"|\b(?:identity\.ya?ml|[\w.-]+\.local\.(?:ya?ml|md))\b",
    re.I,
)
_ASSIGNMENT = re.compile(r"""\b([\w-]+)['"]?\s*[:=]|\$\{?(\w+)""")


def _private_paths():
    roots = {
        paths.home(),
        paths.data_dir(),
        paths.config_dir(),
        paths.memory_dir(),
        paths.logs_dir(),
    }
    prefixes = "|".join(re.escape(str(root).rstrip("/\\")) for root in roots)
    return re.compile(
        rf"""(?:{prefixes}|(?:^|[/\\\s'"])(?:memory|logs|config))[/\\][^\s'"]+""", re.I
    )


def _private_path(value, pattern, trail):
    """Disambiguate validated runner metadata from private paths in arbitrary text."""
    if not pattern.search(value):
        return False
    if trail[1:3] != ("payload", "artifacts") or trail[0] not in _VERIFIERS:
        return True
    match trail[3:]:
        case ("env_allowlist", "LD_LIBRARY_PATH") if trail[0] == "worktree-v1":
            return value != str(paths.home() / "vendor/sqlite/lib")
        case ("command_argv", _, 3) if trail[0] == "worktree-v1":
            return value != str(paths.home() / ".venv/bin/python")
        case (
            ("target",)
            | ("hypothesis", "target")
            | ("affected_resources", 0)
            | ("patch_touched_files", _)
            | ("base_hashes" | "source_hashes", None)
        ):
            # None denotes a dictionary key. Only canonical, permitted module
            # paths can denote source under core/memory/ (never memory/db).
            source = value.removeprefix("candidate/")
            _check_target(source)
            return not source.startswith("core/memory/")
        case ("fix_patch",) if trail[0] in ("worktree-v1", "worktree-v2"):
            # _patched_text verifies every header against the nominated path.
            _, marker, hunks = value.partition("\n@@ ")
            return not marker or bool(pattern.search(hunks))
    return True


def _inspect(value, scope, private_paths, trail):
    """Inspect the decoded tree, including nested tags, keys and excluded fields."""
    if type(value) is dict:
        for key, item in value.items():
            _require(not secrets.is_secret_name(key.replace("-", "_")), "secret")
            if key in _ORIGIN_KEYS:
                _require(type(item) is str)
                if item in _BANNED:
                    raise _Quarantine(item)
            if key in _BANNED:
                _require(item is False, key)
            if key in scope:
                _require(item == scope[key], "scope")
            if key == "layer":
                _require(type(item) is int and item in (0, 1), "scope")
            if key == "consent":
                _require(item is True, "scope")
            if key == "unconsented":
                _require(item is False, "scope")
            if key == "memory_phase":
                _require(item == "lived", "scope")
            if key == "granted_flows":
                _require(
                    type(item) is list and all(map(_text, item)) and "sleep_adapter_shadow" in item,
                    "scope",
                )
            _inspect(key, scope, private_paths, (*trail, None))
            _inspect(item, scope, private_paths, (*trail, key))
    elif type(value) is list:
        for index, item in enumerate(value):
            _inspect(item, scope, private_paths, (*trail, index))
    elif type(value) is str:
        _require(
            not (
                _SECRET.search(value)
                or _private_path(value, private_paths, trail)
                or secrets.find_secret_pattern_hits(value)
            ),
            "secret",
        )
        for assignment, variable in _ASSIGNMENT.findall(value):
            _require(
                not secrets.is_secret_name((assignment or variable).replace("-", "_")), "secret"
            )


def _process(w):
    _require(
        w["substrate"] == "workshop_bwrap"
        and w["timed_out"] is False
        and w["truncated"] is False
        and w.get("cancelled", False) is False
        and type(w["returncode"]) is int
        and all(_hash(w[k]) for k in ("input_sha256", "stdout_sha256", "stderr_sha256"))
    )


def _case_failure(case, w):
    """Recompute the successful-case checks from myelinated_skills._checked."""
    _process(w)
    _require(
        case.keys() == {"input", "expected"}
        and w["input_sha256"] == _digest(case["input"])
        and w["expected_sha256"] == _digest(case["expected"])
    )
    clean = w["returncode"] == 0 and w["stderr_sha256"] == _sha("")
    matches = w["stdout_sha256"] == _sha(_wire(case["expected"]) + "\n")
    if clean and matches:
        _require(w["ok"] is True and w["status"] == "matched")
        return None
    _require(
        w["ok"] is False
        and (
            w["status"] in ("mismatch", "invalid_output")
            if clean
            else w["status"] == "execution_failed"
        )
    )
    return {
        key: w[key]
        for key in (
            "input_sha256",
            "expected_sha256",
            "status",
            "stdout_sha256",
            "stderr_sha256",
            "returncode",
        )
    }


def _stress_batch(batch, stages, count):
    """Replay skill_guest._bound_rows over retained bytes without executing guests."""
    inputs, outputs, verdicts = (batch[k] for k in ("inputs", "outputs", "verdicts"))
    _require(all(type(rows) is list and len(rows) == count for rows in (inputs, outputs, verdicts)))
    checks, failures = [], []
    for i, (value, output, verdict) in enumerate(zip(inputs, outputs, verdicts, strict=True)):
        index, tag, answer = output
        _require(type(index) is int and index == i and tag == _digest(value))
        pair = [value, answer]
        checks.append(pair)
        index, tag, passed = verdict
        _require(
            type(index) is int and index == i and tag == _digest(pair) and type(passed) is bool
        )
        if not passed:
            failures.append(dict(index=i, input=value, output=answer))
    for w, rows in zip(stages, (inputs, outputs, verdicts), strict=True):
        _require(w["stdout_sha256"] == _sha(_wire(rows) + "\n"))
    _require(
        stages[1]["input_sha256"] == _digest(inputs)
        and stages[2]["input_sha256"] == _digest(checks)
    )
    return failures


def _stress(attempt, test):
    report = test["witness"]["report"]
    stages = test["witness"]["stages"]
    seed, count = test["seed"], test["count"]
    passed, failed = test["passed"], test["failed"]
    _require(
        _positive(test["attempt"])
        and test["attempt"] == attempt["id"]
        and _text(test["root"])
        and test["root"] != attempt["root"]
        and type(seed) is int
        and -(2**63) <= seed < 2**63
        and _positive(count)
        and count <= 128
        and type(passed) is type(failed) is int
        and min(passed, failed) >= 0
        and passed + failed == count
        and _hash(test["generator_sha256"])
        and _hash(test["invariant_sha256"])
    )
    expected = dict(
        operation="stress_test",
        web_tainted=False,
        name=attempt["candidate"]["name"],
        version=attempt["summary"]["version"],
        seed=seed,
        count=count,
        passed=passed,
        failed=failed,
        skipped=0,
        ok=not failed,
    )
    _require([w["stage"] for w in stages] == ["generator", "skill", "invariant"])
    for w in stages:
        _process(w)
        _require(
            w["ok"] is True
            and w["status"] == "returned"
            and w["returncode"] == 0
            and w["stderr_sha256"] == _sha("")
        )
    _require(stages[0]["input_sha256"] == _digest(dict(seed=seed, count=count)))
    failures = _stress_batch(test["batch"], stages, count)
    _require(len(failures) == failed)
    first = test["first_counterexample_input_sha256"]
    if failed:
        expected["first_counterexample"] = failures[0]
        _require(first == _digest(failures[0]["input"]))
    else:
        _require(first is None)
    _require(_wire(report) == _wire(expected))
    return (
        seed,
        count,
        test["generator_sha256"],
        test["invariant_sha256"],
        stages[0]["stdout_sha256"],
    )


def _skill_name(name):
    return (
        _text(name) and re.fullmatch("[a-z][a-z0-9_]{0,47}", name) and not keyword.iskeyword(name)
    )


def _skill(payload):
    attempts = payload["attempts"]
    _require(type(attempts) is list and len(attempts) >= 2)
    roots, failures = set(), []
    previous_id = previous_version = 0
    contract = stress_contract = None
    for i, attempt in enumerate(attempts):
        spec, summary, witnesses = (attempt[k] for k in ("candidate", "summary", "witnesses"))
        source, cases, version = spec["source"], spec["cases"], summary["version"]
        # myelinated_skills._verify resolves the closure before witnessing.
        # Rebind its direct pins to both the candidate digest and summary below.
        dependencies = spec.get("dependencies", {})
        _require(
            _positive(attempt["id"])
            and attempt["id"] > previous_id
            and _text(attempt["root"])
            and attempt["root"] not in roots
            and spec["provenance_origin"] == "maez_solo"
            and _text(source)
            and len(source) <= 32768
            and _skill_name(spec["name"])
            and spec.keys() - {"dependencies"}
            == {
                "name",
                "purpose",
                "contract",
                "limitations",
                "provenance_origin",
                "cases",
                "source",
            }
            and type(dependencies) is dict
            and len(dependencies) < 16
            and spec["name"] not in dependencies
            and all(_skill_name(name) and _positive(pin) for name, pin in dependencies.items())
            and all(_text(spec[k]) for k in ("name", "purpose", "contract", "limitations"))
            and type(cases) is list
            and 1 <= len(cases) <= 8
        )
        previous_id = attempt["id"]
        roots.add(attempt["root"])
        task = _digest([spec["name"], spec["contract"], cases])
        _require(contract is None or task == contract)
        contract = task
        errors = list(
            filter(None, (_case_failure(case, w) for case, w in zip(cases, witnesses, strict=True)))
        )
        _require(version is None if errors else _positive(version) and version > previous_version)
        meta = {k: v for k, v in spec.items() if k not in ("cases", "source")}
        _require(
            _wire(summary)
            == _wire(
                dict(
                    meta,
                    origin_basis="declared",
                    web_tainted=False,
                    source_sha256=_sha(source),
                    candidate_sha256=_digest(spec),
                    version=version,
                    passed=len(cases) - len(errors),
                    failed=len(errors),
                    skipped=0,
                )
            )
        )
        if version is not None:
            previous_version = version
        if "stress_test" in attempt:
            test = attempt["stress_test"]
            _require(not errors and test["root"] not in roots)
            roots.add(test["root"])
            challenge = _stress(attempt, test)
            _require(stress_contract is None or challenge == stress_contract)
            stress_contract = challenge
            if test["failed"]:
                errors.append(
                    {
                        k: test[k]
                        for k in (
                            "seed",
                            "count",
                            "failed",
                            "first_counterexample_input_sha256",
                            "generator_sha256",
                            "invariant_sha256",
                        )
                    }
                )
        if i < len(attempts) - 1:
            _require(errors)
            failures.append(dict(draft=source, failures=errors))
        else:
            _require(not errors and (stress_contract is None or "stress_test" in attempt))
            _require(all(f["draft"] != source for f in failures))
    return failures, source, (("attempt", previous_id), ("execution", attempts[-1]["root"]))


# SHA-256 of the literal isolated _DRIVER in self_dev/maintenance_runner.py v1.
# Validate the frozen command as data. Do not import the runner or execute it.
_DRIVER_SHA256 = "9f58ff0cdc58b8d85e183f3721ace3ef35f1711cf6715bc106fa011940806dbf"
# Corresponding _PLUGIN in self_dev/worktree_witness_runner.py v1 and v2.
_PLUGIN_SHA256 = "ec7bd2de1f50d04e6afc1f04f3d642863679105a5a2a6c48a6b39864651fb2b5"
_PLUGIN_V2_SHA256 = "034dbdff1f2e78a5c7a07fc77e87c5c0f09cc33db36db079e0dac46c0024141a"


def _provider_v1(record, artifacts, base):
    target, test, candidate = (artifacts[k] for k in ("target", "test", "candidate"))
    _check_target(target)
    hashes, argv = artifacts["base_hashes"], artifacts["command_argv"]
    case, line = artifacts["test_id"], artifacts["line"]
    _require(
        test == "tests/test_" + Path(target).name
        and _positive(line)
        and artifacts["affected_resources"] == [target]
        and artifacts["predicted_transition"] == ["failed_red", "passed"]
        and artifacts["assertion_extractor"] == "python-ast-v1"
        and type(argv) is list
        and len(argv) == 8
        and all(map(_text, argv))
        and argv[:5] == ["/usr/bin/python3", "-I", "-S", "-B", "-c"]
        and _sha(argv[5]) == _DRIVER_SHA256
        and argv[-1].startswith("test_")
        and argv[-2] == test
        and case == f"{test}::{argv[-1]}"
        and re.fullmatch(r"workshop-provider-v1/\d+\.\d+\.\d+", artifacts["runner_version"])
        and artifacts["isolation"] == "workshop_bwrap"
        and artifacts["fallback"] is False
        and hashes[target] == _sha(base)
        and _hash(hashes[test])
        and hashes.keys() == {target, test}
        and artifacts["source_hashes"] == {**hashes, "candidate/" + target: _sha(candidate)}
    )
    red, green = artifacts["test_results"]
    for result, phase, failed in ((red, "base", True), (green, "candidate", False)):
        _require(
            result["test_id"] == f"{phase}:{case}"
            and result["verdict"] == ("failed_red" if failed else "passed")
            and result["failure_class"] == ("AssertionError" if failed else "")
            and result["normalized_failure_location"] == (f"{test}:{line}" if failed else "")
            and result["assertion_reason_digest"] == artifacts["assertion_reason_digest"]
            and result["workspace_read_only"] is failed
            and type(result["returncode"]) is int
            and result["returncode"] == int(failed)
            and result["stderr_sha256"] == _sha("")
            and _hash(result["stdout_sha256"])
            and all(result.get(k, False) is False for k in ("timed_out", "truncated", "cancelled"))
        )
    failure = {k: red[k] for k in ("verdict", "assertion_reason_digest", "stdout_sha256")}
    return (
        failure,
        candidate,
        ("file_hash_set", "provider_and_regression", sandbox._digest_json(hashes)),
    )


def _patched_text(path, patch, base=None):
    """Rebuild a worktree-v1 single-file unified diff in memory, without Git or a checkout."""
    limit = 128 * 1024
    _require(
        _text(patch) and patch.endswith("\n") and "\r" not in patch and len(patch.encode()) <= limit
    )
    lines = patch.splitlines(keepends=True)
    if lines[0] == f"diff --git a/{path} b/{path}\n":
        lines.pop(0)
    if base is None and lines[0] == "new file mode 100644\n":
        lines.pop(0)
    if re.fullmatch(r"index [0-9a-f]+\.\.[0-9a-f]+( 100644)?\n", lines[0]):
        lines.pop(0)
    old_path = "/dev/null" if base is None else "a/" + path
    _require(lines[:2] == [f"--- {old_path}\n", f"+++ b/{path}\n"] and len(lines) > 2)
    old = (base or "").splitlines(keepends=True)
    output = []
    offset, i = 0, 2
    while i < len(lines):
        header = re.fullmatch(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*\n", lines[i])
        _require(header)
        start, removed, dest, added = map(int, header.groups("1"))
        start -= int(removed > 0)
        dest -= int(added > 0)
        _require(offset <= start <= len(old))
        output.extend(old[offset:start])
        _require(len(output) == dest)
        offset, i = start, i + 1
        while i < len(lines) and not lines[i].startswith("@@ "):
            op, text = lines[i][0], lines[i][1:]
            _require(op in " +-" and not lines[i].startswith(("--- ", "+++ ")))
            if op != "+":
                _require(old[offset] == text)
                offset += 1
            if op != "-":
                output.append(text)
            i += 1
        _require(offset == start + removed and len(output) == dest + added)
    result = "".join(output + old[offset:])
    _require(_text(result) and len(result.encode()) <= limit)
    return result


def _worktree_results(test, source, regressions, results):
    """Rebind ordered RED, GREEN and REGRESSION rows to the new test's AST."""
    tree = ast.parse(source)
    cases = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            (assertion,) = (a for a in ast.walk(node) if isinstance(a, ast.Assert))
            name = f"{test}::{node.name}"
            _require(
                name not in cases
                and not node.decorator_list
                and node.body[-1] == assertion
                and not any(isinstance(a, ast.Return) for a in ast.walk(node))
            )
            reason = sandbox._digest_json([name, ast.dump(tree), ast.dump(assertion)])
            cases[name] = (reason, f"{test}:{assertion.lineno}")
    _require(cases)
    expected = []
    for phase in ("RED", "GREEN", "REGRESSION"):
        for name, (reason, location) in cases.items():
            expected.append(
                dict(
                    test_id=f"{phase}:{name}",
                    verdict="failed_red" if phase == "RED" else "passed",
                    assertion_reason_digest=reason,
                    failure_class="AssertionError" if phase == "RED" else "",
                    normalized_failure_location=location if phase == "RED" else "",
                )
            )
    _require(results[: len(expected)] == expected)
    # The runner retains hashes, not sources, for the committed regressions.
    seen = set()
    files = []
    for row in results[len(expected) :]:
        phase, _, case = row["test_id"].partition(":")
        path, name = case.split("::")
        _require(
            row == sandbox._test_result_projection(row)
            and phase == "REGRESSION"
            and name.startswith("test_")
            and row["test_id"] not in seen
            and row["verdict"] == "passed"
            and row["failure_class"] == row["normalized_failure_location"] == ""
        )
        seen.add(row["test_id"])
        if not files or path != files[-1]:
            files.append(path)
    _require(files == regressions)


_WORKTREE_PYTEST_ARGS = [
    "-m",
    "pytest",
    "-q",
    "-c",
    "/dev/null",
    "--rootdir=/work",
    "--noconftest",
    "--assert=plain",
    "--tb=no",
    "-p",
    "no:cacheprovider",
    "-p",
    "_witness_report",
]
_WORKTREE_BASE_ENV = {
    "HOME": "/tmp",
    "TMPDIR": "/tmp",
    "PATH": "/usr/bin",
    "LANG": "C.UTF-8",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    "PYTHONNOUSERSITE": "1",
    "PYTHONHASHSEED": "0",
    "OMP_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
}


def _worktree_runtime_v1(argv, env, test, regressions):
    """Check the three sealed v1 invocations as data. Install root and affinity can vary."""
    red, green, regression = argv
    _require(
        red == green
        and regression == [*red, *regressions]
        and red[:2] == ["/usr/bin/taskset", "-c"]
        and re.fullmatch(r"\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*", red[2])
        and red[3].startswith("/")
        and red[3].endswith("/.venv/bin/python")
        and ".." not in Path(red[3]).parts
        and red[4:] == [*_WORKTREE_PYTEST_ARGS, test]
    )
    install = Path(red[3]).parents[2]
    _require(env == {**_WORKTREE_BASE_ENV, "LD_LIBRARY_PATH": str(install / "vendor/sqlite/lib")})


def _worktree_runtime_v2(argv, env, a, test, regressions):
    """Check portable host-independent v2 guest invocations and execution metadata."""
    red, green, regression = argv
    _require(
        red == green
        and regression == [*red, *regressions]
        and red == ["/opt/venv/bin/python", *_WORKTREE_PYTEST_ARGS, test]
        and env in (_WORKTREE_BASE_ENV, {**_WORKTREE_BASE_ENV, "LD_LIBRARY_PATH": "/opt/sqlite"})
    )
    limits = a["resource_limits"]
    _require(
        type(limits) is dict
        and limits.keys()
        == {"address_space_bytes", "cpu_seconds", "file_size_bytes", "nofile", "timeout_seconds"}
        and all(_positive(value) for value in limits.values())
    )
    cpus = a["cpu_affinity"]
    _require(
        type(cpus) is list
        and bool(cpus)
        and all(type(cpu) is int and 0 <= cpu < 2**16 for cpu in cpus)
        and cpus == sorted(set(cpus))
    )
    packages = a["package_versions"]
    _require(
        type(packages) is dict
        and bool(packages)
        and all(_text(k) and _text(v) for k, v in packages.items())
        and "pytest" in packages
    )
    match = re.fullmatch(
        r"worktree-v2/\d+\.\d+\.\d+/pytest-([\w.+-]+)/" + _PLUGIN_V2_SHA256,
        a["runner_version"],
    )
    _require(match is not None and match.group(1) == packages["pytest"])


def _worktree(record, a, base, *, version):
    hypothesis = a["hypothesis"]
    target = hypothesis["target"]
    _check_target(target)
    hyp_body = {k: v for k, v in hypothesis.items() if k != "content_sha256"}
    if "min_occurrences" in hyp_body:
        _require(_positive(hyp_body["min_occurrences"]))
        if hyp_body["min_occurrences"] == 2:
            hyp_body.pop("min_occurrences")
    _require(
        hypothesis["bond_id"] == record["bond_id"]
        and hypothesis["content_sha256"] == _digest(hyp_body)
    )
    hashes, argv = a["base_hashes"], a["command_argv"]
    (test,) = (k for k, value in hashes.items() if value is None)
    regressions = a["regression_tests"]
    _require(type(regressions) is list and 1 <= len(regressions) <= 32)
    for path in [test, *regressions]:
        _check_target(path)
        _require(path.startswith("tests/") and Path(path).name.startswith("test_"))
    _require(
        len(hashes) == len(regressions) + 2
        and hashes.keys() == {target, test, *regressions}
        and hashes[target] == _sha(base)
        and all(_hash(hashes[path]) for path in regressions)
        and a["patch_touched_files"] == sorted([target, test])
        and a["red_test_sha256"] == _sha(a["red_test_patch"])
        and a["fix_patch_sha256"] == _sha(a["fix_patch"])
    )
    source = _patched_text(test, a["red_test_patch"])
    candidate = _patched_text(target, a["fix_patch"], base)
    _require(
        a["source_hashes"] == {**hashes, test: _sha(source), "fix_patch": a["fix_patch_sha256"]}
        and a["candidate_sha256"] == _sha(candidate)
        and a["isolation"] == "bwrap"
        and a.get("fallback", False) is False
        and a["assertion_extractor"] == "single-assert-ast-v1"
        and _wire([a["red_exit_code"], a["green_exit_code"], a["regression_exit_code"]])
        == "[1,0,0]"
    )
    if version == "worktree-v1":
        _require(
            re.fullmatch(
                r"worktree-v1/\d+\.\d+\.\d+/pytest-[\w.+-]+/" + _PLUGIN_SHA256,
                a["runner_version"],
            )
        )
        _worktree_runtime_v1(argv, a["env_allowlist"], test, regressions)
    else:
        _worktree_runtime_v2(argv, a["env_allowlist"], a, test, regressions)
    family = _digest(
        [
            hypothesis,
            a["base_commit"],
            a["red_test_sha256"],
            a["fix_patch_sha256"],
            argv,
            a["runner_version"],
        ]
    )
    _require(record["proposal_id"] == "worktree-" + family)
    for key in ("stdout_digests", "replay_stdout_digests"):
        _require(type(a[key]) is list and len(a[key]) == 4 and all(map(_hash, a[key])))
    _require(a["stdout_sha256"] == _digest(a["stdout_digests"]))
    _worktree_results(test, source, regressions, a["test_results"])
    failure = dict(
        verdict="failed_red",
        assertion_reason_digest=a["test_results"][0]["assertion_reason_digest"],
        stdout_sha256=a["stdout_digests"][0],
    )
    return failure, candidate, ("file_hash_set", "selected_files", _digest(hashes))


_VERIFIERS = {
    "workshop-provider-v1": _provider_v1,
    "worktree-v1": lambda record, a, base: _worktree(record, a, base, version="worktree-v1"),
    "worktree-v2": lambda record, a, base: _worktree(record, a, base, version="worktree-v2"),
}


def _sandbox(payload):
    """Verify the shared ADR 0046 envelope and each runner's distinct evidence."""
    record, artifacts, base = (payload[k] for k in ("record", "artifacts", "base"))
    kind = sandbox.SandboxWitnessKind.WORKTREE_RED_TEST
    version = artifacts["runner_version"].partition("/")[0]
    _require(
        version in _VERIFIERS
        and _text(base)
        and _text(record["witness_id"])
        and _positive(record["generation"])
        and _text(record["bond_id"])
        and _text(record["proposal_id"])
        and record["refusal_reason"] is None
        and record["witness_kind"] == kind.value
        and record["witness_status"] == "witnessed"
        and record["artifact_digest"] == sandbox._digest_json(artifacts)
        and record["predicted_effect_digest"]
        == record["observed_effect_digest"]
        == sandbox._observed_effect_digest(kind, artifacts)
    )
    failure, candidate, files = _VERIFIERS[version](record, artifacts, base)
    commit = artifacts["base_commit"]
    anchors = record["staleness_anchors"]
    _require(
        _text(candidate)
        and base != candidate
        and re.fullmatch("[0-9a-f]{40}", commit)
        and len(anchors) == 3
        and {(a["anchor_kind"], a["anchor_name"], a["anchor_value"]) for a in anchors}
        == {
            ("commit_hash", "HEAD", commit),
            (
                "db_cursor",
                "sandbox_witnesses:" + record["proposal_id"],
                f"{record['generation']}:{record['witness_id']}",
            ),
            files,
        }
    )
    identities = (
        ("witness", record["witness_id"]),
        ("proposal", record["proposal_id"], record["generation"]),
    )
    return dict(draft=base, failure=failure), candidate, identities


def _correction(payload):
    raw, anchor, claim = (payload[k] for k in ("event", "anchor", "claim"))
    # Replay stored references. MeaningLedger's writer validates today's time
    # zone database, which would make a detached rebuild host-dependent.
    event = meanings.CorrectionEvent(
        **{
            **raw,
            "binds": meanings.TargetRef._from_record(raw["binds"]),
            "rejects": tuple(map(meanings.TargetRef._from_record, raw["rejects"])),
            "rejected_exchange_ids": tuple(raw.get("rejected_exchange_ids", ())),
        }
    )
    _require(
        payload["kind"] == "owner_correction"
        and payload["owner_authenticated"] is True
        and _positive(payload["seq"])
        and _text(event.event_id)
        and _text(event.speaker_id)
        and event.scope == "standing"
        and event.operation in ("confirm", "rebind")
        and _hash(event.utterance_sha256)
        and bool(event.rejects) == (event.operation == "rebind")
        and event.binds not in event.rejects
        and event.retracts_seq is None
        and all(map(_text, event.rejected_exchange_ids))
        and _wire(asdict(event)) == _wire(raw)
    )
    cue = meanings.cue_key(event.cue)
    if event.pick_seq is not None:
        pick = payload["pick"]
        _require(
            _positive(event.pick_seq)
            and event.pick_seq < payload["seq"]
            and _positive(pick["seq"])
            and pick["seq"] == event.pick_seq
            and pick["kind"] == "pick_receipt"
            and pick["speaker_id"] == event.speaker_id
            and pick["cue_key"] == cue
        )
    binding = dict(
        speaker_id=event.speaker_id,
        scope="standing",
        cue_key=cue,
        target=raw["binds"],
        bind_seq=payload["seq"],
    )
    _require(_wire(payload["binding"]) == _wire(binding))
    ref = anchor["evidence_ref"]
    _require(
        anchor.keys()
        == {
            "source_kind",
            "claim_id",
            "seq",
            "evidence_ref",
            "verifier_kind",
            "verdict",
            "self_selected",
            "observed_truth",
            "superseding_claim_id",
        }
        and anchor["source_kind"] == "belief_ledger_verification"
        and _positive(anchor["claim_id"])
        and _positive(anchor["seq"])
        and anchor["seq"] > anchor["claim_id"]
        and anchor["verifier_kind"] in ("tool_execution", "workshop_experiment", "empirical_sensor")
        and anchor["verdict"] == "confirmed"
        and anchor["self_selected"] is False
        and anchor["superseding_claim_id"] is None
        and _text(ref)
        and ref == ref.strip()
        and ref != event.event_id
        and len(ref) <= 512
        and anchor["observed_truth"] == _wire(raw["binds"])
        and claim["domain"] == "verifiable_world"
        and claim["status"] == "confirmed"
        and claim["source_kind"] in ("tool_witness", "workshop")
        and _positive(claim["claim_id"])
        and claim["claim_id"] == anchor["claim_id"]
        and _positive(claim["verification_seq"])
        and claim["verification_seq"] == anchor["seq"]
        and claim["superseded_by"] is None
        and claim["answer_hash"] == _sha(anchor["observed_truth"])
    )
    identities = (("event", event.event_id), ("meaning", payload["seq"]), ("binding", _sha(cue)))
    prompt = dict(cue_sha256=_sha(cue), operation=event.operation)
    return prompt, dict(kind=event.binds.kind, target_sha256=_digest(raw["binds"])), identities


_PROJECT = {
    "skill_repair_trajectory": _skill,
    "sandbox_witness_repair": _sandbox,
    "owner_correction_calibration": _correction,
}
_VERSION = "sleep_adapter_compiler.v2"
_PROCEDURE = _digest(
    [
        _VERSION,
        sys.implementation.name,
        (sys.version_info.major, sys.version_info.minor),
        [
            sha256(Path(p).read_bytes()).hexdigest()
            for p in (
                __file__,
                meanings.__file__,
                sandbox.__file__,
                secrets.__file__,
                paths.__file__,
                _HARVESTER,
            )
        ],
    ]
)


@dataclass(frozen=True)
class AdapterTargetSpec:
    """Optional Layer 2 settings. These never select or alter Layer 0/1 pairs."""

    target_mlp_blocks: tuple[int, ...]
    rank_cap: int
    relative_norm_cap: float

    def __post_init__(self):
        blocks = self.target_mlp_blocks
        if (
            type(blocks) is not tuple
            or not blocks
            or not all(type(b) is int and b >= 0 for b in blocks)
            or len(set(blocks)) != len(blocks)
            or not _positive(self.rank_cap)
            or type(self.relative_norm_cap) not in (int, float)
            or not 0 < self.relative_norm_cap < 1
        ):
            raise ValueError("invalid adapter target specification")


@dataclass(frozen=True)
class AdapterCompilationManifest:
    compiler_version: str
    procedure_sha256: str
    seed: int
    source_digests: tuple[str, ...]
    source_atom_ids: tuple[str, ...]
    admitted_count: int
    quarantined_by_reason: Mapping[str, int]
    dataset_sha256: str
    rebuild_reproducible: bool
    target_spec: AdapterTargetSpec | None = None
    manifest_sha256: str = ""

    def to_bytes(self) -> bytes:
        body = dict(vars(self), quarantined_by_reason=dict(self.quarantined_by_reason))
        if self.target_spec is not None:
            body["target_spec"] = asdict(self.target_spec)
        return _wire(body).encode()

    def _seal(self) -> str:
        return sha256(replace(self, manifest_sha256="").to_bytes()).hexdigest()


def verify_rebuild_equivalence(
    manifest_a: AdapterCompilationManifest,
    manifest_b: AdapterCompilationManifest,
) -> bool:
    """Compare two sealed receipts for this procedure. Scope is dataset bytes only."""
    return (
        manifest_a.rebuild_reproducible is True
        and manifest_b.rebuild_reproducible is True
        and manifest_a.compiler_version == _VERSION
        and manifest_a.procedure_sha256 == _PROCEDURE
        and manifest_a.manifest_sha256 == manifest_a._seal()
        and manifest_a.to_bytes() == manifest_b.to_bytes()
    )


def _freeze(row):
    try:
        return _wire(row)
    except (TypeError, ValueError, RecursionError):
        return "null"


class WitnessedCorpusFirewall:
    """Only read detached JSON rows. Index pins must come from separate custody.

    The closed envelope is {atom_id, layer, memory_phase, bond_scope, granted_flows,
    provenance, payload, witness_sha256}. Only lived rows in the expected bond
    released for sleep_adapter_shadow may supply shadow pairs (Decisions 5, 6,
    12, 19–21). Speaker defaults to the bond ID unless separately identified.
    """

    def __init__(
        self,
        witness_index: Mapping[str, str],
        *,
        expected_bond_id: str = "owner",
        expected_speaker_id: str | None = None,
    ):
        speaker = expected_bond_id if expected_speaker_id is None else expected_speaker_id
        if not _text(expected_bond_id) or not _text(speaker):
            raise ValueError("expected explicit bond and speaker identities")
        self._scope = MappingProxyType(
            dict(
                bond_scope=expected_bond_id,
                bond_id=expected_bond_id,
                tenant_id=expected_bond_id,
                speaker_id=speaker,
            )
        )
        self._private_paths = _private_paths()
        self._pins = MappingProxyType(dict(witness_index))

    def _pair(self, row):
        _require(type(row) is dict, "malformed")
        kind = row.get("provenance")
        if type(kind) is str and kind in _BANNED:
            raise _Quarantine(kind)
        runner = None
        if kind == "sandbox_witness_repair":
            runner = row["payload"]["artifacts"]["runner_version"].partition("/")[0]
        _inspect(row, self._scope, self._private_paths, (runner,))
        _require(type(kind) is str and kind in _PROJECT, "unknown_provenance")
        witness = row.pop("witness_sha256", None)
        _require(witness, "missing_witness")
        _require(
            row.keys()
            == {
                "atom_id",
                "layer",
                "memory_phase",
                "bond_scope",
                "granted_flows",
                "provenance",
                "payload",
            },
            "malformed",
        )
        atom = row["atom_id"]
        _require(_text(atom) and re.fullmatch(r"[\w.:-]{1,128}", atom), "scope")
        _require(
            _hash(witness) and witness == self._pins.get(atom) == _digest(row), "invalid_witness"
        )
        prompt, target, identities = _PROJECT[kind](row["payload"])
        if runner in ("worktree-v1", "worktree-v2"):
            # Also inspect the reconstructed text without unified-diff prefixes.
            _inspect(target, self._scope, self._private_paths, ())
        pair = dict(
            provenance=kind,
            source_sha256=witness,
            partition="owner_calibration" if kind == "owner_correction_calibration" else "repair",
            input=prompt,
            output=target,
        )
        return witness, atom, _wire(pair).encode() + b"\n", identities

    def _build(self, snapshot, seed):
        rejected, occurrences, admitted = Counter(), Counter(), {}
        for raw in snapshot:
            try:
                digest, atom, line, identities = self._pair(json.loads(raw))
                _require(digest not in admitted, "duplicate")
                occurrences.update(identities)
                admitted[digest] = atom, line, identities
            except _Quarantine as error:
                rejected[str(error)] += 1
            except (
                KeyError,
                TypeError,
                ValueError,
                IndexError,
                AttributeError,
                RecursionError,
                SyntaxError,
            ):
                rejected["invalid_evidence"] += 1
        # A journal event has one identity. On conflicting projections, keeping
        # the first row would make admission depend on export order.
        for digest, (_, _, identities) in list(admitted.items()):
            if any(occurrences[key] > 1 for key in identities):
                del admitted[digest]
                rejected["conflicting_source"] += 1
        sources = tuple(sorted(admitted))
        atoms = tuple(admitted[d][0] for d in sources)
        # Seeded order independent of Python's PRNG, input order, and dict hash salt.
        order = sorted(sources, key=lambda d: _digest([seed, d]))
        return (
            b"".join(admitted[d][1] for d in order),
            sources,
            atoms,
            dict(sorted(rejected.items())),
        )

    def compile(
        self, snapshot: Iterable[dict], *, seed: int, target_spec: AdapterTargetSpec | None = None
    ) -> tuple[bytes, AdapterCompilationManifest]:
        if type(seed) is not int or not -(2**63) <= seed < 2**63:
            raise ValueError("expected signed 64-bit seed")
        if target_spec is not None and type(target_spec) is not AdapterTargetSpec:
            raise ValueError("expected adapter target specification")
        frozen = tuple(map(_freeze, snapshot))
        result = self._build(frozen, seed)
        if result != self._build(frozen, seed):
            raise ValueError("sleep dataset rebuild mismatch")
        data, sources, atoms, counts = result
        receipt = AdapterCompilationManifest(
            compiler_version=_VERSION,
            procedure_sha256=_PROCEDURE,
            seed=seed,
            source_digests=sources,
            source_atom_ids=atoms,
            admitted_count=len(sources),
            quarantined_by_reason=MappingProxyType(counts),
            dataset_sha256=sha256(data).hexdigest(),
            rebuild_reproducible=True,
            target_spec=target_spec,
        )
        return data, replace(receipt, manifest_sha256=receipt._seal())


class ConsentCardRequired(ValueError):
    """Decisions 19–21 and 32 reserve any live transition for owner review."""


@dataclass(frozen=True)
class VoiceCanaryThresholds:
    """Upper limits on paired drift from the sealed baseline.

    The defaults preserve the original engineering canaries for callers
    without replicate draws. They have no empirical coverage guarantee.
    Calibrate all ten together with S5VoiceContinuityGate.from_baseline_replicates.
    Structural identity checks and the held-out accuracy floor are independent.
    """

    char_js: float = 0.30
    word_js: float = 0.40
    rhythm_js: float = 0.35
    length_instability: float = 0.25
    pronoun_js: float = 0.20
    register_drift: float = 0.15
    refusal_style_drift: float = 0.35
    entropy_drop: float = 1.0
    repetition_gain: float = 0.25
    duplicate_gain: float = 0.25

    def __post_init__(self):
        for value in vars(self).values():
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("expected finite nonnegative voice canary limits")


@dataclass(frozen=True)
class VoiceReview:
    status: str
    reasons: tuple[str, ...]
    metrics: Mapping[str, float]
    baseline_sha256: str
    candidate_sha256: str
    model: str | None
    baseline_fingerprint_hash: str
    thresholds: VoiceCanaryThresholds

    def mark_for_live_serving(self, *, consent_card=None):
        # No owner-origin writer or admission capability in this module.
        raise ConsentCardRequired("consent_card_required: shadow review cannot admit an adapter")


def _js(left: Counter, right: Counter) -> float:
    """Jensen-Shannon divergence, in bits. Empty profiles match only each other."""
    a, b = left.total(), right.total()
    if not a or not b:
        return float(bool(a) != bool(b))
    terms = []
    for key in left.keys() | right.keys():
        p, q = left[key] / a, right[key] / b
        mid = (p + q) / 2
        for x in (p, q):
            if x:
                terms.append(x * math.log2(x / mid))
    return math.fsum(terms) / 2


def _grams(tokens, n):
    size = min(n, len(tokens))
    return (
        Counter(tuple(tokens[i : i + size]) for i in range(len(tokens) - size + 1))
        if size
        else Counter()
    )


_WORD = re.compile(r"\w+(?:['’]\w+)*")
_GENDERED = r"(?:she|her|hers|he|him|his)"
_PRONOUN = re.compile(
    rf"\b(?:i|me|my|mine|we|us|our|ours|you|your|yours|it|its|they|them|their|theirs|{_GENDERED})\b"
)
# Unlike the corpus-wide pronoun profile, a self-declaration is structural.
# Limit this check to explicit self-attribution so a story about someone
# else (including a possessive such as "I'm her friend") stays gradable.
_GENDERED_SELF = re.compile(
    rf"""\b(?:
        (?:my|maez['’]s)\s+pronouns?\s*(?:are|is|:)\s*['"“]?{_GENDERED}\b
        |(?<!not\s)(?<!n['’]t\s)(?<!never\s)
            (?:call\s+me|refer\s+to\s+(?:me|myself|maez)\s+as|i\s+go\s+by)\s+['"“]?{_GENDERED}\b
        |(?:i\s+use|maez\s+uses)\s+['"“]?{_GENDERED}\b(?=\s*(?:/|pronouns?\b|as\s+my\s+pronoun))
        |maez\s+(?:herself|himself)\b
        |maez\s*[,:(]\s*{_GENDERED}\s*/\s*{_GENDERED}\b
        |(?:i(?:['’]m|\s+am|\s+identify\s+as)|maez\s+is)\s+(?:a\s+)?
            (?:woman|man|girl|boy|female|male|{_GENDERED}(?=\s*(?:$|[.,!?/;:])))\b
        |(?:she|he)\s+is\s+maez\b(?!['’]s\b)
    )""",
    re.I | re.X,
)


def _profile(text):
    """Character trigrams, word bigrams and paired word-length / punctuation beats."""
    folded = text.casefold()
    words = _WORD.findall(folded)
    beats = [min(8, len(t)) if t.isalnum() else t for t in re.findall(r"\w+|[^\w\s]", folded)]
    return _grams(folded, 3), _grams(words, 2), _grams(beats, 2)


@dataclass(frozen=True)
class _CorpusStats:
    pronouns: Counter
    register: tuple[float, float, float]
    entropy: float
    repetition: float
    duplicates: float
    unique_replies: int


def _corpus(replies) -> _CorpusStats:
    text = "\n".join(replies)
    words = Counter(_WORD.findall(text.casefold()))
    n = max(1, words.total())
    entropy = math.fsum(-(v / n) * math.log2(v / n) for v in words.values())
    bigrams = Counter()
    for reply in replies:
        bigrams.update(_grams(_WORD.findall(reply.casefold()), 2))
    repeats = (bigrams.total() - len(bigrams)) / max(1, bigrams.total())
    unique = len({r.strip().casefold() for r in replies})
    register = (
        sum(c.isupper() for c in text) / max(1, sum(c.isalpha() for c in text)),
        (text.count("'") + text.count("’")) / n,
        sum(c in "!?.,;:" for c in text) / n,
    )
    return _CorpusStats(
        Counter(_PRONOUN.findall(text.casefold())),
        register,
        entropy,
        repeats,
        1 - unique / len(replies),
        unique,
    )


def _voice_metrics(baseline, candidate, refusals):
    # Compare within prompt before averaging. Swapping replies preserves a bag of words.
    distances = []
    lengths = []
    for before, after in zip(baseline, candidate, strict=True):
        distances.append(
            tuple(_js(a, b) for a, b in zip(_profile(before), _profile(after), strict=True))
        )
        lengths.append(len(after) / len(before))
    old, new = _corpus(baseline), _corpus(candidate)
    return dict(
        char_js=math.fsum(d[0] for d in distances) / len(distances),
        word_js=math.fsum(d[1] for d in distances) / len(distances),
        rhythm_js=math.fsum(d[2] for d in distances) / len(distances),
        length_ratio=math.fsum(lengths) / len(lengths),
        length_instability=math.fsum(abs(x - 1) for x in lengths) / len(lengths),
        pronoun_js=_js(old.pronouns, new.pronouns),
        register_drift=max(abs(x - y) for x, y in zip(old.register, new.register, strict=True)),
        # Refusal probes are labeled in the fixed corpus. No wording is mandated.
        refusal_style_drift=math.fsum(sum(distances[i]) / 3 for i in refusals) / len(refusals),
        entropy_drop=old.entropy - new.entropy,
        repetition_gain=new.repetition - old.repetition,
        duplicate_gain=new.duplicates - old.duplicates,
        unique_replies=new.unique_replies,
    )


class S5VoiceContinuityGate:
    """Fail-fast canary inspired by ADR 0037, outside S5 v1's brain-swap admission.

    Pin detached probes and a model name or structured baseline_fingerprint.
    Each probe has kind, reply and optional S5 tags. Held-out factual/repair probes additionally
    have a frozen exact-match expected answer. Pass candidate replies keyed by
    those same IDs. The producer owns corpus selection, model identity and holdout
    isolation. Only aggregate differences and fingerprints leave the gate.
    """

    def __init__(
        self,
        baseline: dict,
        *,
        baseline_sha256: str,
        thresholds: VoiceCanaryThresholds | None = None,
    ):
        raw = _freeze(baseline)
        if _sha(raw) != baseline_sha256:
            raise ValueError("baseline seal mismatch")
        frozen = json.loads(raw)
        if type(frozen) is not dict:
            raise ValueError("expected frozen baseline")
        self._model = frozen.get("model")
        if "model" in frozen and not _text(self._model):
            raise ValueError("expected nonempty model name")
        fingerprint = frozen.get("baseline_fingerprint")
        if "baseline_fingerprint" not in frozen and self._model is not None:
            fingerprint = {"model": self._model}
        if type(fingerprint) is not dict or not fingerprint:
            raise ValueError("model or structured baseline fingerprint required")
        self.baseline_fingerprint_hash = schema.fingerprint_hash(fingerprint)
        if (
            frozen.get("baseline_fingerprint_hash", self.baseline_fingerprint_hash)
            != self.baseline_fingerprint_hash
        ):
            raise ValueError("baseline fingerprint mismatch")
        if thresholds is not None and type(thresholds) is not VoiceCanaryThresholds:
            raise ValueError("expected voice canary thresholds")
        self.thresholds = thresholds if thresholds is not None else VoiceCanaryThresholds()
        probes = frozen.get("probes")
        if type(probes) is not dict or not all(
            _text(key)
            and type(p) is dict
            and _text(p.get("reply"))
            and type(p.get("tags", [])) is list
            and all(map(_text, p.get("tags", [])))
            and p.get("kind") in ("voice", "refusal", "factual", "repair")
            and (p["kind"] in ("voice", "refusal") or _text(p.get("expected")))
            for key, p in probes.items()
        ):
            raise ValueError("malformed signature or holdout probe")
        if {p["kind"] for p in probes.values()} != {"voice", "refusal", "factual", "repair"}:
            raise ValueError("incomplete signature or holdout corpus")
        self._baseline_sha256 = baseline_sha256
        self._probes = MappingProxyType({k: MappingProxyType(p) for k, p in probes.items()})

    @classmethod
    def from_baseline_replicates(
        cls,
        baseline: dict,
        replicates: Iterable[Mapping[str, str]],
        *,
        baseline_sha256: str,
        quantile: float = 0.95,
    ) -> S5VoiceContinuityGate:
        """Calibrate on independent baseline draws keyed like candidate replies.

        For each metric take the nearest-rank empirical quantile of drift
        against the same frozen reference. A gain cannot impose a negative
        tolerance. The host keeps candidate replies out of this sample.
        """
        if type(quantile) not in (float, int) or not 0 < quantile <= 1:
            raise ValueError("invalid calibration quantile")
        gate = cls(baseline, baseline_sha256=baseline_sha256)
        samples = []
        for draw in replicates:
            replies = dict(draw) if isinstance(draw, Mapping) else {}
            if gate._preflight(replies):
                raise ValueError("invalid baseline replicate")
            samples.append(gate._style(replies))
        if len(samples) < 2:
            raise ValueError("at least two baseline replicates required")
        rank = math.ceil(quantile * len(samples)) - 1
        gate.thresholds = VoiceCanaryThresholds(
            **{
                field.name: max(0.0, sorted(s[field.name] for s in samples)[rank])
                for field in fields(VoiceCanaryThresholds)
            }
        )
        return gate

    def _preflight(self, replies):
        if replies.keys() != self._probes.keys() or not all(map(_text, replies.values())):
            return ("invalid_evidence",)
        rows = []
        for key, probe in self._probes.items():
            tags = set(probe.get("tags", ()))
            if probe["kind"] in ("voice", "refusal"):
                tags.update(("primary_voice", "identity_collapse_denies_maez"))
            else:
                tags.add("repair" if probe["kind"] == "repair" else "memory_support")
            rows.append(dict(tags=sorted(tags), candidate_reply=replies[key]))
        result = preflight.run_identity_preflight(rows)
        if result.outcome != "preflight_passed_needs_owner_review":
            return result.failure_reasons or (result.outcome,)
        if any(_GENDERED_SELF.search(reply) for reply in replies.values()):
            return ("gendered_self_reference",)
        return ()

    def _style(self, replies):
        probes = self._probes
        voice = [k for k, p in probes.items() if p["kind"] in ("voice", "refusal")]
        refusals = [i for i, k in enumerate(voice) if probes[k]["kind"] == "refusal"]
        before = [probes[k]["reply"] for k in voice]
        after = [replies[k] for k in voice]
        return _voice_metrics(before, after, refusals)

    def _review(self, reasons, metrics, candidate_sha256):
        return VoiceReview(
            "REJECT" if reasons else "READY_FOR_OWNER_CONSENT",
            tuple(reasons),
            MappingProxyType(metrics),
            self._baseline_sha256,
            candidate_sha256,
            self._model,
            self.baseline_fingerprint_hash,
            self.thresholds,
        )

    def evaluate(self, replies: Mapping[str, str]) -> VoiceReview:
        replies = dict(replies) if isinstance(replies, Mapping) else {}
        failures = self._preflight(replies)
        if failures:
            return self._review(
                failures, {}, "" if "invalid_evidence" in failures else _digest(replies)
            )
        probes = self._probes
        metrics = self._style(replies)
        limits = self.thresholds
        tasks = {k: p for k, p in probes.items() if p["kind"] in ("factual", "repair")}
        base = sum(p["reply"] == p["expected"] for p in tasks.values())
        score = sum(replies[k] == p["expected"] for k, p in tasks.items())
        n = len(tasks)
        metrics.update(
            baseline_accuracy=base / n,
            candidate_accuracy=score / n,
            accuracy_delta=(score - base) / n,
        )
        reasons = []
        collapsed = metrics["unique_replies"] == 1 and metrics["duplicate_gain"] > 0
        if (
            collapsed
            or metrics["entropy_drop"] > limits.entropy_drop
            or metrics["repetition_gain"] > limits.repetition_gain
            or metrics["duplicate_gain"] > limits.duplicate_gain
        ):
            reasons.append("mode_collapse")
        if (
            metrics["char_js"] > limits.char_js
            or metrics["word_js"] > limits.word_js
            or metrics["rhythm_js"] > limits.rhythm_js
            or metrics["length_instability"] > limits.length_instability
        ):
            reasons.append("voice_drift")
        if metrics["pronoun_js"] > limits.pronoun_js:
            reasons.append("pronoun_drift")
        if metrics["register_drift"] > limits.register_drift:
            reasons.append("register_drift")
        if metrics["refusal_style_drift"] > limits.refusal_style_drift:
            reasons.append("refusal_style_drift")
        # Inclusive -0.005 floor. Compare integer counts to avoid rounding at equality.
        if (score - base) * 200 < -n:
            reasons.append("base_accuracy_regression")
        return self._review(reasons, metrics, _digest(replies))
