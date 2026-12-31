"""Offline WORKTREE_RED_TEST producer for Decisions 40/41 (ADR 0045/0046).

Supply a standalone clean clone, a packet harvested in the same scratch DB,
one new pytest file, one fix to the nominated module, and committed regressions.
Only the nominated project files are visible to pytest. No caller command,
fallback to host execution, live store, owner verdict or application API.

This is a local evidence protocol, not the worktree_test_airlock provenance
certificate. The trusted host owns the scratch DB. A digest detects changes
relative to its receipts, not a malicious host or forged in-process reports.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from importlib.metadata import distributions
from pathlib import Path

from core.actions.inspection_scope import InspectionScope, ScopeRefused
from core.infra import paths
from core.policies import maintenance_proposals as mp
from core.policies import sandbox_witnesses as sw
from core.self_dev.defect_harvester import (
    DefectHypothesis,
    _protect_rows,
    _protected_roots,
    canonical,
    check_hypothesis,
    check_target,
    digest,
    scratch_database,
)

_KIND = sw.SandboxWitnessKind.WORKTREE_RED_TEST
_ANCHOR = sw.StalenessAnchorKind
_LIMIT = 128 * 1024
_GUEST_VENV = Path("/opt/venv")
_GUEST_PYTHON = str(_GUEST_VENV / "bin/python")
_ENV = {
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
_ISOLATION = (
    "--unshare-all",
    "--unshare-user",
    "--disable-userns",
    "--die-with-parent",
    "--new-session",
    "--cap-drop",
    "ALL",
    "--dev",
    "/dev",
    "--size",
    "16777216",
    "--tmpfs",
    "/tmp",
)
_GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "file",
    "GIT_TERMINAL_PROMPT": "0",
    "HOME": "/tmp",
    "PATH": "/usr/bin:/bin",
}


@dataclass(frozen=True)
class ResourceLimits:
    """Per pytest invocation. The wall deadline includes sandbox startup."""

    address_space_bytes: int = 2 << 30
    cpu_seconds: int = 10
    file_size_bytes: int = 1 << 20
    nofile: int = 128
    timeout_seconds: int = 15

    def __post_init__(self):
        if any(type(n) is not int or not 0 < n < 2**63 for n in asdict(self).values()):
            raise ValueError("positive integer resource limits required")


def _affinity(cpu_mask: str | None) -> tuple[int, ...]:
    allowed = os.sched_getaffinity(0)
    if cpu_mask is None:
        cpu_mask = os.environ.get("MAEZ_WITNESS_CPU_MASK")
    if cpu_mask is None:
        return tuple(sorted(allowed))
    if type(cpu_mask) is not str or not re.fullmatch(
        r"[0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*", cpu_mask
    ):
        raise ValueError("invalid CPU mask")
    requested = set()
    for span in cpu_mask.split(","):
        first, _, last = span.partition("-")
        low, high = int(first), int(last or first)
        if low > high or high - low >= len(allowed):
            raise ValueError("invalid CPU range")
        requested.update(range(low, high + 1))
    if not requested <= allowed:
        raise ValueError("CPU mask exceeds inherited affinity")
    return tuple(sorted(requested))


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise ValueError(f"required tool unavailable: {name}")
    return str(Path(path).resolve())


def _runtime_path(path: Path) -> Path:
    """Allow an installation's libraries, never the installation or a data tree."""
    resolved = path.resolve()
    if {"memory", "logs"}.intersection((*path.parts, *resolved.parts)) or any(
        base.is_relative_to(resolved) for base in _protected_roots()
    ):
        raise ValueError("unsafe witness runtime path")
    return resolved


def _venv() -> Path:
    override = os.environ.get("MAEZ_VENV")
    candidates = [Path(override)] if override else [Path(sys.prefix), paths.home() / ".venv"]
    for candidate in candidates:
        try:
            root = _runtime_path(candidate)
            config = _runtime_path(root / "pyvenv.cfg")
            python = _runtime_path(root / "bin/python")
        except ValueError:
            if override:
                raise
            continue
        if config.is_file() and python.is_file() and os.access(python, os.X_OK):
            return root
    raise ValueError("witness Python venv unavailable")


def _sqlite_lib() -> Path | None:
    override = os.environ.get("MAEZ_SQLITE_LIB")
    lib = _runtime_path(Path(override) if override else paths.home() / "vendor/sqlite/lib")
    return lib if lib.is_dir() else None


def _bwrap() -> list[str]:
    cmd = [_tool("bwrap"), *_ISOLATION]
    for lib in ("/lib", "/lib64"):
        if Path(lib).is_dir():
            cmd.extend(("--ro-bind", lib, lib))
    return cmd


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git(root, *args, writable=False, destination=None, data=b""):
    # Source is read-only even to Git. Hide repository-local helpers, filters
    # and redirects. Only an empty private clone destination is writable.
    mount = "--bind" if writable else "--ro-bind"
    git = _tool("git")
    cmd = [*_bwrap(), "--ro-bind", "/usr", "/usr", mount, str(root), "/repo", "--chdir", "/repo"]
    if not git.startswith("/usr/"):
        cmd.extend(("--ro-bind", git, git))
    if not writable:
        # Empty stdin becomes a read-only regular file, never a device mount.
        cmd.extend(("--ro-bind-data", "0", "/repo/.git/config"))
    if destination is not None:
        # Local clone invokes git-upload-pack through /bin/sh.
        cmd.extend(("--ro-bind", "/bin", "/bin", "--bind", str(destination), "/copy"))
    cmd.extend(
        (
            "--",
            git,
            "--no-optional-locks",
            "--no-replace-objects",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            *args,
        )
    )
    try:
        return subprocess.run(
            cmd, input=data, capture_output=True, env=_GIT_ENV, timeout=20, check=True
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"isolated git {args[0]} refused") from exc


def _source_head(root: Path) -> str:
    if (
        root.anchor != "/"
        or ".." in root.parts
        or any(root.is_relative_to(p) or p.is_relative_to(root) for p in _protected_roots())
        or {"memory", "logs"}.intersection(root.parts)
        or any(p.is_symlink() for p in (*reversed(root.parents), root))
        or (root / ".git").is_symlink()
        or not (root / ".git").is_dir()
        or (root / ".git/config").is_symlink()
        or (root / ".git/objects").is_symlink()
        or (root / ".git/objects/info").is_symlink()
        or (root / ".git/objects/info/alternates").is_symlink()
        or (root / ".git/objects/info/alternates").exists()
    ):
        raise ValueError("expected standalone isolated repository")
    head = _git(root, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    if not re.fullmatch("[a-f0-9]{40}", head) or _git(
        root, "status", "--porcelain", "--untracked-files=all"
    ):
        raise ValueError("clean source required")
    return head


def _test_path(path: str) -> None:
    check_target(path)
    if not path.startswith("tests/") or not Path(path).name.startswith("test_"):
        raise ValueError("explicit pytest file required")


def _patch_path(patch: str, *, new: bool) -> str:
    """Single-file unified text diffs only. Validate both names and Git metadata."""
    if (
        type(patch) is not str
        or len(patch.encode()) > _LIMIT
        or not patch.endswith("\n")
        or "\0" in patch
        or "\r" in patch
    ):
        raise ValueError("invalid patch")
    lines = patch.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.startswith("--- "))
        path = lines[start + 1].removeprefix("+++ b/")
        check_target(path)
        header = lines[:start]
        if header and header.pop(0) != f"diff --git a/{path} b/{path}":
            raise ValueError("inconsistent patch paths")
        if new and header[:1] == ["new file mode 100644"]:
            header.pop(0)
        if header and re.fullmatch(r"index [0-9a-f]+\.\.[0-9a-f]+( 100644)?", header[0]):
            header.pop(0)
        if (
            header
            or lines[start] != ("--- /dev/null" if new else "--- a/" + path)
            or lines[start + 1] != "+++ b/" + path
            or not lines[start + 2].startswith("@@ ")
            or any(
                not line.startswith((" ", "+", "-", "@@ ")) or line.startswith(("--- ", "+++ "))
                for line in lines[start + 3 :]
            )
        ):
            raise ValueError("only a single regular file diff is allowed")
    except (StopIteration, IndexError) as exc:
        raise ValueError("invalid patch headers") from exc
    return path


def _paths(h, red, fix, regressions):
    test = _patch_path(red, new=True)
    _test_path(test)
    target = _patch_path(fix, new=False)
    if target != h.target:
        raise ValueError("fix outside nominated scope")
    if type(regressions) is not tuple or not 1 <= len(regressions) <= 32:
        raise ValueError("committed regressions required")
    for path in regressions:
        _test_path(path)
    if len(set((target, test, *regressions))) != len(regressions) + 2:
        raise ValueError("overlapping patch and test paths")
    return target, test


def _read(root, name):
    try:
        return InspectionScope([root], max_bytes=_LIMIT).read_text(root / name).encode()
    except ScopeRefused as exc:
        raise ValueError("unavailable or non-regular source") from exc


def _base(root, head, target, test, regressions):
    names = (target, *regressions)
    entries = _git(root, "ls-tree", "-z", head, "--", *names, test)
    blobs = {}
    for item in entries.rstrip(b"\0").split(b"\0"):
        mode, kind, blob, path = item.decode().split(maxsplit=3)
        if (mode, kind) != ("100644", "blob"):
            raise ValueError("only committed regular source files")
        blobs[path] = blob
    path = root
    for component in Path(test).parts:
        path /= component
        if path.is_symlink():
            raise ValueError("aliased new test path")
    if set(blobs) != set(names) or path.exists():
        raise ValueError("expected new test and existing target and regressions")
    hashes = {test: None}
    for name in names:
        data = _read(root, name)
        if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != blobs[name]:
            raise ValueError("source differs from HEAD")
        hashes[name] = _sha(data)
    return hashes


def _checkout(source, clone, head, hashes):
    clone.mkdir()
    _git(
        source,
        "clone",
        "--quiet",
        "--local",
        "--no-hardlinks",
        "--no-checkout",
        "--template=",
        "--",
        "/repo",
        "/copy",
        destination=clone,
    )
    # Detached sparse checkout. Do not materialize config, data, other tests
    # or any executable from the rest of the repository.
    _git(clone, "update-ref", "--no-deref", "HEAD", head, writable=True)
    _git(clone, "read-tree", head, writable=True)
    names = [name for name, value in hashes.items() if value is not None]
    included = {name.encode() for name in names}
    omitted = [p for p in _git(clone, "ls-files", "-z").split(b"\0") if p and p not in included]
    if omitted:
        _git(
            clone,
            "update-index",
            "-z",
            "--skip-worktree",
            "--stdin",
            data=b"\0".join(omitted) + b"\0",
            writable=True,
        )
    _git(clone, "checkout-index", "--index", "--", *names, writable=True)
    if (
        _source_head(clone) != head
        or _git(clone, "rev-parse", "--abbrev-ref", "HEAD").strip() != b"HEAD"
        or any(_sha(_read(clone, name)) != hashes[name] for name in names)
    ):
        raise ValueError("clone source mismatch")


def _apply(clone, patch, expected):
    _git(clone, "apply", "--index", "--whitespace=nowarn", "-", data=patch.encode(), writable=True)
    delta = _git(clone, "diff", "--cached", "--no-renames", "--name-status", "-z", "HEAD")
    items = delta.decode().rstrip("\0").split("\0")
    if dict(zip(items[1::2], items[::2], strict=True)) != expected:
        raise ValueError("unexpected paths changed")
    for name in expected:
        _read(clone, name)


# This read-only, host-provided pytest plugin captures actual setup/call/teardown
# reports. Terminal summaries and guest exit status alone are insufficient.
_PLUGIN = """import json, os, resource, sys, pytest
events = []
affinity = sorted(os.sched_getaffinity(0))
limits = [resource.getrlimit(getattr(resource, "RLIMIT_" + name))
          for name in ("AS", "CPU", "FSIZE", "NOFILE", "CORE", "NPROC")]

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    failure, location = "", ""
    if call.excinfo is not None:
        failure = call.excinfo.typename
        frame = call.excinfo.traceback[-1]
        location = str(frame.path).removeprefix("/work/") + ":" + str(frame.lineno + 1)
    events.append([item.nodeid, report.when, report.outcome, failure, location])

def pytest_sessionfinish(session, exitstatus):
    body = [sys.version.split()[0], pytest.__version__, affinity, limits, events]
    os.write(1, b"\\nLEAP3=" + json.dumps(body).encode() + b"\\n")
"""


def _argv(tests):
    # ADR 0046 projects this exact guest command into the observed effect.
    # Host affinity and resource wrappers belong only to execution evidence.
    return [
        _GUEST_PYTHON,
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
        *tests,
    ]


# -S avoids processing shared .pth files. Before Python 3.14 it also disables
# venv prefix detection, so supply the venv base to the selected interpreter.
_LAYOUT = """import json, sys, sysconfig
base = sys.argv[1]
layout = sysconfig.get_paths(scheme="venv", vars={"base": base, "platbase": base})
print(json.dumps([sys.version.split()[0], layout["stdlib"], layout["purelib"],
                  layout["platlib"], sysconfig.get_config_var("MULTIARCH")]))
"""


def _base_libraries(venv: Path) -> list[Path]:
    """Find the base Python libraries needed to start the sysconfig probe."""
    config = _runtime_path(venv / "pyvenv.cfg").read_text(encoding="utf-8")
    home = next(
        (
            line.partition("=")[2].strip()
            for line in config.splitlines()
            if line.partition("=")[0].strip().casefold() == "home"
        ),
        "",
    )
    if not Path(home).is_absolute() or ".." in Path(home).parts:
        raise ValueError("invalid venv home")
    base = Path(home).parent
    return [base / name for name in ("lib", "lib64") if _runtime_path(base / name).is_dir()]


def _python_layout(venv, interpreter):
    """Probe the selected Python without loading any site packages or candidate code."""
    try:
        libraries = _base_libraries(venv)
        base_mounts = [arg for lib in libraries for arg in ("--ro-bind", str(lib), str(lib))]
        result = subprocess.run(
            [
                *_bwrap(),
                *base_mounts,
                *interpreter,
                "--remount-ro",
                "/",
                "--",
                _GUEST_PYTHON,
                "-I",
                "-S",
                "-B",
                "-c",
                _LAYOUT,
                str(venv),
            ],
            env=_ENV,
            capture_output=True,
            timeout=10,
            check=True,
        )
        version, stdlib, purelib, platlib, multiarch = json.loads(result.stdout)
        sites = {_runtime_path(Path(p)) for p in (purelib, platlib)}
        stdlib = Path(stdlib)
        if (
            any(venv not in site.parents for site in sites)
            or stdlib.parent not in libraries
            or not _runtime_path(stdlib).is_dir()
            or (multiarch and not re.fullmatch("[a-zA-Z0-9_-]+", multiarch))
        ):
            raise ValueError("invalid library location")
        return version, stdlib, sites, multiarch
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        raise ValueError("isolated Python discovery refused") from exc


def _packages(sites, python_version):
    """Use the selected wheels' RECORDs, including standalone modules and native libraries."""
    from packaging.requirements import Requirement

    markers = {
        "python_full_version": python_version,
        "python_version": python_version.rsplit(".", 1)[0],
    }
    pending = ["pytest", "numpy"]  # NumPy is optional for numerical repairs.
    versions = {}
    packages = set()
    while pending:
        name = pending.pop()
        if name in versions:
            continue
        found = list(distributions(name=name, path=sorted(sites)))
        if not found and name == "numpy":
            continue
        if len(found) != 1 or not found[0].files:
            raise ValueError(f"missing or ambiguous witness distribution: {name}")
        dist = found[0]
        versions[name] = dist.version
        for spec in dist.requires or ():
            dependency = Requirement(spec)
            if not dependency.marker or dependency.marker.evaluate(markers):
                pending.append(dependency.name.casefold())
        for top in {file.parts[0] for file in dist.files}:
            if top == "__pycache__" or not re.fullmatch(r"[\w]+(?:\.py|\.libs)?", top):
                continue
            path = Path(dist.locate_file(top))
            if path.parent not in sites or path.is_symlink() or not path.exists():
                raise ValueError("invalid witness package path")
            packages.add(path)
    return versions, sorted(packages)


@dataclass(frozen=True)
class _Runtime:
    mounts: tuple[str, ...]
    env: dict[str, str]
    python_version: str
    packages: dict[str, str]
    prlimit: str
    limits: ResourceLimits
    cpus: tuple[int, ...]


def _runtime(limits, cpus):
    """Expose only the selected interpreter, library roots and required packages."""
    prlimit = _tool("prlimit")
    venv = _venv()
    executable = str(_runtime_path(venv / "bin/python"))
    # Preserve the interpreter's origin for builds using relative library paths.
    interpreter = [
        "--ro-bind",
        executable,
        executable,
        "--ro-bind",
        str(_runtime_path(venv / "pyvenv.cfg")),
        str(_GUEST_VENV / "pyvenv.cfg"),
    ]
    if executable != _GUEST_PYTHON:
        interpreter.extend(("--symlink", executable, _GUEST_PYTHON))
    version, stdlib, sites, multiarch = _python_layout(venv, interpreter)
    versions, packages = _packages(sites, version)
    mounts = [*interpreter, "--ro-bind", prlimit, "/opt/prlimit"]
    if multiarch:
        lib = Path("/usr/lib") / multiarch
        if lib.is_dir():
            mounts.extend(("--ro-bind", str(lib), str(lib)))
    for library in stdlib.parent.glob("libpython*.so*"):
        source = _runtime_path(library)
        if source.is_file():
            mounts.extend(("--ro-bind", str(source), str(library)))
    mounts.extend(("--ro-bind", str(_runtime_path(stdlib)), str(stdlib)))
    for name in ("site-packages", "dist-packages"):
        site = stdlib / name
        if site.is_dir():
            mounts.extend(("--tmpfs", str(site), "--remount-ro", str(site)))
    for package in packages:
        guest = _GUEST_VENV / package.relative_to(venv)
        mounts.extend(("--ro-bind", str(package), str(guest)))
    env = _ENV.copy()
    sqlite = _sqlite_lib()
    if sqlite is not None:
        for library in sorted(sqlite.glob("libsqlite*.so*")):
            resolved = library.resolve()
            if resolved.parent != sqlite or not resolved.is_file():
                raise ValueError("aliased SQLite library")
            mounts.extend(("--ro-bind", str(resolved), f"/opt/sqlite/{library.name}"))
            env["LD_LIBRARY_PATH"] = "/opt/sqlite"
        if "LD_LIBRARY_PATH" in env:
            mounts.extend(("--setenv", "LD_LIBRARY_PATH", env["LD_LIBRARY_PATH"]))
    return _Runtime(tuple(mounts), env, version, versions, prlimit, limits, cpus)


def _pytest(clone, target, tests, phase, runtime):
    limits = runtime.limits
    wrapper = []
    allowed = os.sched_getaffinity(0)
    if not allowed.issuperset(runtime.cpus):
        raise ValueError("CPU affinity narrowed since witness admission")
    if len(runtime.cpus) < len(allowed):
        wrapper = [_tool("taskset"), "-c", ",".join(map(str, runtime.cpus))]
    cmd = [
        *_bwrap(),
        *runtime.mounts,
        "--ro-bind-data",
        "0",
        "/work/_witness_report.py",
    ]
    for path in (target, *tests):
        cmd.extend(("--ro-bind", str(clone / path), "/work/" + path))
    cmd.extend(
        (
            "--chdir",
            "/work",
            "--remount-ro",
            "/",
            "--",
            "/opt/prlimit",
            "--nproc=1",
            "--",
            *_argv(tests),
        )
    )
    # Regular, unlinked output handles allow the kernel to cap even a runaway
    # writer. The PID namespace and die-with-parent clear child processes.
    with (
        tempfile.TemporaryFile(dir=clone.parent) as out,
        tempfile.TemporaryFile(dir=clone.parent) as err,
    ):
        try:
            result = subprocess.run(
                [
                    *wrapper,
                    runtime.prlimit,
                    f"--as={limits.address_space_bytes}",
                    f"--cpu={limits.cpu_seconds}",
                    f"--fsize={limits.file_size_bytes}",
                    "--core=0",
                    f"--nofile={limits.nofile}",
                    "--",
                    *cmd,
                ],
                env=_ENV,
                input=_PLUGIN.encode(),
                stdout=out,
                stderr=err,
                timeout=limits.timeout_seconds,
            )
            out.seek(0)
            err.seek(0)
            stdout = out.read()
            markers = [line[6:] for line in stdout.splitlines() if line.startswith(b"LEAP3=")]
            if result.returncode != int(phase == "RED") or err.read(1) or len(markers) != 1:
                raise ValueError("incomplete pytest run")
            version, pytest_version, cpus, applied, events = json.loads(markers[0])
            expected = (
                limits.address_space_bytes,
                limits.cpu_seconds,
                limits.file_size_bytes,
                limits.nofile,
                0,
                1,
            )
            if (
                version != runtime.python_version
                or cpus != list(runtime.cpus)
                or applied != [[n, n] for n in expected]
                or not isinstance(events, list)
            ):
                raise ValueError("guest runtime mismatch")
            return result.returncode, _sha(stdout), pytest_version, events
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise ValueError(f"{phase} execution refused") from exc


def _assertions(clone, path):
    """Each selected node must have an unambiguous unconditional assertion."""
    try:
        tree = ast.parse(_read(clone, path))
    except (SyntaxError, ValueError) as exc:
        raise ValueError("RED or regression test syntax refused") from exc
    found = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            assertions = [n for n in ast.walk(node) if isinstance(n, ast.Assert)]
            test_id = f"{path}::{node.name}"
            if (
                node.decorator_list
                or len(assertions) != 1
                or node.body[-1] != assertions[0]
                or test_id in found
                or any(isinstance(n, ast.Return) for n in ast.walk(node))
            ):
                raise ValueError("RED or regression assertion reason ambiguous")
            reason = sw._digest_json([test_id, ast.dump(tree), ast.dump(assertions[0])])
            found[test_id] = (reason, f"{path}:{assertions[0].lineno}")
    if not found:
        raise ValueError("RED or regression assertion missing")
    return found


def _outcomes(phase, nodes, events=None):
    expected = "failed" if phase == "RED" else "passed"
    if events is None:
        # Predict before launching the guest, using only the selected ASTs.
        events = []
        for name, (_, location) in nodes.items():
            failure = ["AssertionError", location] if phase == "RED" else ["", ""]
            events += [
                [name, "setup", "passed", "", ""],
                [name, "call", expected, *failure],
                [name, "teardown", "passed", "", ""],
            ]
    if not isinstance(events, list) or len(events) != 3 * len(nodes):
        raise ValueError(f"{phase} incomplete collection")
    rows = []
    for i, (name, (reason, _)) in enumerate(nodes.items()):
        setup, call, teardown = events[3 * i : 3 * i + 3]
        if (
            setup != [name, "setup", "passed", "", ""]
            or teardown != [name, "teardown", "passed", "", ""]
            or len(call) != 5
            or call[:3] != [name, "call", expected]
        ):
            raise ValueError(f"{phase} missing or unsuccessful node")
        rows.append(
            dict(
                test_id=phase + ":" + name,
                verdict="failed_red" if call[2] == "failed" else "passed",
                assertion_reason_digest=reason,
                failure_class=call[3],
                normalized_failure_location=call[4],
            )
        )
    return rows


def _transition(clone, h, head, hashes, red, fix, test, regressions, runtime):
    target = h.target
    _apply(clone, red, {test: "A"})
    red_nodes = _assertions(clone, test)
    nodes = red_nodes.copy()
    for path in regressions:
        nodes.update(_assertions(clone, path))
    stages = (
        ("RED", (test,), red_nodes),
        ("GREEN", (test,), red_nodes),
        ("REGRESSION", (test, *regressions), nodes),
    )
    sources = {**hashes, test: _sha(_read(clone, test)), "fix_patch": _sha(fix.encode())}
    pytest_version = runtime.packages["pytest"]
    plan = dict(
        hypothesis=asdict(h),
        base_commit=head,
        base_hashes=hashes,
        source_hashes=sources,
        red_test_patch=red,
        fix_patch=fix,
        regression_tests=regressions,
        red_test_sha256=_sha(red.encode()),
        fix_patch_sha256=_sha(fix.encode()),
        patch_touched_files=sorted([target, test]),
        env_allowlist=runtime.env.copy(),
        resource_limits=asdict(runtime.limits),
        cpu_affinity=list(runtime.cpus),
        package_versions=runtime.packages.copy(),
        isolation="bwrap",
        command_argv=[_argv(selection) for _, selection, _ in stages],
        assertion_extractor="single-assert-ast-v1",
        runner_version=f"worktree-v2/{runtime.python_version}/pytest-{pytest_version}/{_sha(_PLUGIN.encode())}",
    )
    expected = [row for phase, _, cases in stages for row in _outcomes(phase, cases)]
    prediction = sw._observed_effect_digest(_KIND, dict(plan, test_results=expected))
    stdout, results, codes = [], [], {}
    for phase, selection, cases in stages:
        if phase == "GREEN":
            _apply(clone, fix, {test: "A", target: "M"})
            if any(_sha(_read(clone, path)) != sources[path] for path in (test, *regressions)):
                raise ValueError("test material changed")
        # The solo GREEN has the identical argv and mounts as the solo RED.
        # Regressions get their own process so they cannot explain the flip.
        for _ in range(2 if phase == "RED" else 1):
            codes[phase], output, runner, events = _pytest(clone, target, selection, phase, runtime)
            observed = _outcomes(phase, cases, events)
            if runner != pytest_version or observed != _outcomes(phase, cases):
                raise ValueError(f"{phase} assertion outcome mismatch")
            stdout.append(output)
        results.extend(observed)
    return dict(
        plan,
        test_results=results,
        red_exit_code=codes["RED"],
        green_exit_code=codes["GREEN"],
        regression_exit_code=codes["REGRESSION"],
        stdout_sha256=digest(stdout),
        stdout_digests=stdout,
        candidate_sha256=_sha(_read(clone, target)),
    ), prediction


def _execute(source, directory, h, head, hashes, red, fix, test, regressions, runtime):
    with tempfile.TemporaryDirectory(prefix="worktree-witness-", dir=directory) as tmp:
        clone = Path(tmp) / "detached"
        _checkout(source, clone, head, hashes)
        return _transition(clone, h, head, hashes, red, fix, test, regressions, runtime)


def _transcripts(hashes):
    return (
        type(hashes) is list
        and len(hashes) == 4
        and all(type(item) is str and re.fullmatch("[0-9a-f]{64}", item) for item in hashes)
    )


def _reverify(source, directory, h, red, fix, regressions, artifacts, prediction, runtime):
    """Attachment replay from request inputs, never from the producer's plan."""
    target, test = _paths(h, red, fix, regressions)
    head = _source_head(source)
    hashes = _base(source, head, target, test, regressions)
    with tempfile.TemporaryDirectory(prefix="worktree-witness-", dir=directory) as tmp:
        clone = Path(tmp) / "detached"
        _checkout(source, clone, head, hashes)
        replay, predicted = _transition(
            clone, h, head, hashes, red, fix, test, regressions, runtime
        )
    # The timing in pytest stdout can change. Bind both transcripts' digests
    # separately and compare every deterministic field, including the ASTs.
    stdout = replay["stdout_digests"]

    def stable(a):
        return canonical(
            {k: v for k, v in a.items() if k not in {"stdout_digests", "stdout_sha256"}}
        )

    if (
        predicted != prediction
        or sw._observed_effect_digest(_KIND, replay) != predicted
        or not _transcripts(stdout)
        or not _transcripts(artifacts["stdout_digests"])
        or replay["stdout_sha256"] != digest(stdout)
        or artifacts["stdout_sha256"] != digest(artifacts["stdout_digests"])
        or stable(replay) != stable(artifacts)
    ):
        raise ValueError("independent worktree replay mismatch")
    return dict(artifacts, replay_stdout_digests=stdout)


@dataclass(frozen=True)
class SandboxWitness:
    record: sw.SandboxWitnessRecord
    base_commit: str
    red_test_sha256: str
    fix_patch_sha256: str
    red_exit_code: int
    green_exit_code: int
    stdout_sha256: str
    patch_touched_files: tuple[str, ...]
    observed_effect: str
    witness_sha256: str


@dataclass(frozen=True, kw_only=True)
class PendingMaintenanceProposal(mp.MaintenanceProposal):
    """Offline handle to the canonical PROPOSED row and a specific generation."""

    source_repo: Path
    database: Path
    witness_sha256: str

    @property
    def state(self) -> str:
        return "PENDING_OWNER_RATIFICATION"

    def __post_init__(self):
        super().__post_init__()
        if (
            self.status is not mp.ProposalStatus.PROPOSED
            or self.ratified_utc is not None
            or self.sandbox_witness is not None
            or self.legacy_sandbox_witness_json is not None
            or self.decline_reason_digest is not None
            or self.witness_status is not sw.WitnessStatus.WITNESSED
        ):
            raise ValueError("pending offline proposals only")


def _family(a):
    return "worktree-" + digest(
        [
            a[k]
            for k in (
                "hypothesis",
                "base_commit",
                "red_test_sha256",
                "fix_patch_sha256",
                "command_argv",
                "runner_version",
            )
        ]
    )


def _record(a, prediction, now, generation, witness_id):
    family = _family(a)
    anchors = (
        sw.StalenessAnchor(_ANCHOR.COMMIT_HASH, "HEAD", a["base_commit"]),
        sw.StalenessAnchor(
            _ANCHOR.DB_CURSOR, "sandbox_witnesses:" + family, f"{generation}:{witness_id}"
        ),
        sw.StalenessAnchor(_ANCHOR.FILE_HASH_SET, "selected_files", digest(a["base_hashes"])),
    )
    bundle = sw.WitnessArtifactBundle(_KIND, a, prediction, now, anchors)
    record = sw.construct_witness_record(
        bond_id=a["hypothesis"]["bond_id"], proposal_id=family, bundle=bundle
    )
    return replace(record, generation=generation, witness_id=witness_id)


def _receipt(a, record, emitted, source, database):
    h = a["hypothesis"]
    seal = digest(
        [
            record.witness_id,
            record.generation,
            record.bond_id,
            record.proposal_id,
            record.captured_utc.isoformat(),
            record.artifact_digest,
            record.observed_effect_digest,
            record.predicted_effect_digest,
            str(source),
            str(database),
            emitted.isoformat(),
        ]
    )
    witness = SandboxWitness(
        record,
        a["base_commit"],
        a["red_test_sha256"],
        a["fix_patch_sha256"],
        a["red_exit_code"],
        a["green_exit_code"],
        a["stdout_sha256"],
        tuple(a["patch_touched_files"]),
        record.observed_effect_digest,
        seal,
    )
    proposal = PendingMaintenanceProposal(
        source_repo=source,
        database=database,
        witness_sha256=seal,
        proposal_id=record.proposal_id,
        bond_id=record.bond_id,
        emitted_utc=emitted,
        scope_class=mp.ProposalScopeClass(h["scope_class"]),
        diagnosis_digest=sw._digest_json(h),
        proposed_patch_ref="sha256:" + a["fix_patch_sha256"],
        predicted_effect="Reproduce the assertion failure on base, pass the fixed test and regressions.",
        evidence_refs=(
            mp.EvidenceRef(h["kind"], sw._digest_json(h["source_anchors"]), emitted),
            mp.EvidenceRef("predicted_red_green", record.predicted_effect_digest, emitted),
        ),
        sandbox_witness=None,
        status=mp.ProposalStatus.PROPOSED,
        ratified_utc=None,
        decline_reason_digest=None,
        witness_status=record.witness_status,
    )
    return proposal, witness


def _current(db, bond, family):
    return db.execute(
        "SELECT * FROM sandbox_witnesses WHERE bond_id=? AND proposal_id=? ORDER BY generation DESC LIMIT 1",
        (bond, family),
    ).fetchone()


def _fresh(source, a):
    head = _source_head(source)
    regressions = tuple(a["regression_tests"])
    target = a["hypothesis"]["target"]
    test = _patch_path(a["red_test_patch"], new=True)
    if (
        head != a["base_commit"]
        or _base(source, head, target, test, regressions) != a["base_hashes"]
    ):
        raise ValueError("stale isolation reference")


def _publish(database, source, h, artifacts, prediction):
    # Use the same schema and serializers as the policy stores. Their public
    # append methods commit independently, so bind all three rows here.
    mp.MaintenanceProposals(database)
    sw.SandboxWitnesses(database)
    with closing(sqlite3.connect(database)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        check_hypothesis(db, h)
        db.execute("""CREATE TABLE IF NOT EXISTS worktree_artifacts(
            witness_id TEXT PRIMARY KEY, payload TEXT NOT NULL, seal TEXT NOT NULL) WITHOUT ROWID""")
        for table in ("worktree_artifacts", "sandbox_witnesses", "maintenance_proposals"):
            _protect_rows(db, table)
        family = _family(artifacts)
        prior = _current(db, h.bond_id, family)
        row = db.execute(
            "SELECT * FROM maintenance_proposals WHERE proposal_id=?", (family,)
        ).fetchone()
        if (row is None) != (prior is None):
            raise ValueError("incomplete witness family")
        now = datetime.now(UTC)
        record = _record(
            artifacts,
            prediction,
            now,
            prior["generation"] + 1 if prior else 1,
            "witness-" + uuid.uuid4().hex,
        )
        emitted = datetime.fromisoformat(row["emitted_utc"]) if row else now
        proposal, witness = _receipt(artifacts, record, emitted, source, database)
        if row:
            if row["sandbox_witness_json"] is not None or mp._proposal_values(
                mp._row_to_proposal(row)
            ) != mp._proposal_values(proposal):
                raise ValueError("proposal changed")
        else:
            db.execute(
                "INSERT INTO maintenance_proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                mp._proposal_values(proposal),
            )
        db.execute(
            "INSERT INTO sandbox_witnesses VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            sw._record_values(record),
        )
        db.execute(
            "INSERT INTO worktree_artifacts VALUES(?,?,?)",
            (record.witness_id, canonical(artifacts), witness.witness_sha256),
        )
        _fresh(source, artifacts)
        return proposal, witness


def _readonly(database):
    return sqlite3.connect(scratch_database(database).as_uri() + "?mode=ro", uri=True)


def run_worktree_witness(
    source_repo: Path,
    hypothesis: DefectHypothesis,
    red_test_patch: str,
    fix_patch: str,
    *,
    database: Path,
    regression_tests: tuple[str, ...],
    limits: ResourceLimits | None = None,
    cpu_mask: str | None = None,
) -> tuple[PendingMaintenanceProposal, SandboxWitness]:
    """Inherit CPU affinity unless narrowed by cpu_mask or MAEZ_WITNESS_CPU_MASK."""
    if limits is None:
        limits = ResourceLimits()
    if type(limits) is not ResourceLimits:
        raise ValueError("invalid witness limits")
    cpus = _affinity(cpu_mask)
    source = Path(source_repo)
    database = scratch_database(database)
    if database.is_relative_to(source):
        raise ValueError("proof database must be outside source")
    with closing(_readonly(database)) as db:
        check_hypothesis(db, hypothesis)
    target, test = _paths(hypothesis, red_test_patch, fix_patch, regression_tests)
    head = _source_head(source)
    hashes = _base(source, head, target, test, regression_tests)
    runtime = _runtime(limits, cpus)
    artifacts, prediction = _execute(
        source,
        database.parent,
        hypothesis,
        head,
        hashes,
        red_test_patch,
        fix_patch,
        test,
        regression_tests,
        runtime,
    )
    artifacts = _reverify(
        source,
        database.parent,
        hypothesis,
        red_test_patch,
        fix_patch,
        regression_tests,
        artifacts,
        prediction,
        runtime,
    )
    return _publish(scratch_database(database), source, hypothesis, artifacts, prediction)


def load_sandbox_witness(
    source_repo: Path,
    database: Path,
    proposal_id: str,
) -> tuple[PendingMaintenanceProposal, SandboxWitness]:
    """Reopen and re-hash the current generation. Never create a missing store."""
    source = Path(source_repo)
    database = scratch_database(database)
    identity = database.stat()
    with closing(_readonly(database)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        row = db.execute(
            "SELECT * FROM maintenance_proposals WHERE proposal_id=?", (proposal_id,)
        ).fetchone()
        if row is None:
            raise ValueError("missing proposal")
        original = mp._row_to_proposal(row)
        current = _current(db, original.bond_id, proposal_id)
        if not current:
            raise ValueError("missing witness")
        stored = sw._row_to_record(current)
        proof = db.execute(
            "SELECT * FROM worktree_artifacts WHERE witness_id=?", (stored.witness_id,)
        ).fetchone()
        if not proof:
            raise ValueError("missing artifacts")
        a = json.loads(proof["payload"])
        h = DefectHypothesis(
            **{**a["hypothesis"], "source_anchors": tuple(a["hypothesis"]["source_anchors"])}
        )
        check_hypothesis(db, h)
        names = _paths(h, a["red_test_patch"], a["fix_patch"], tuple(a["regression_tests"]))
        record = _record(
            a,
            stored.predicted_effect_digest,
            stored.captured_utc,
            stored.generation,
            stored.witness_id,
        )
        proposal, witness = _receipt(a, record, original.emitted_utc, source, database)
        if (
            record != stored
            or original.legacy_sandbox_witness_json is not None
            or mp._proposal_values(original) != mp._proposal_values(proposal)
            or proof["seal"] != witness.witness_sha256
            or canonical(a) != proof["payload"]
            or a["patch_touched_files"] != sorted(names)
            or a["red_test_sha256"] != _sha(a["red_test_patch"].encode())
            or a["fix_patch_sha256"] != _sha(a["fix_patch"].encode())
            or not _transcripts(a["stdout_digests"])
            or not _transcripts(a["replay_stdout_digests"])
            or a["stdout_sha256"] != digest(a["stdout_digests"])
            or canonical([a["red_exit_code"], a["green_exit_code"], a["regression_exit_code"]])
            != "[1,0,0]"
        ):
            raise ValueError("inconsistent witness evidence")
        # End the original read snapshot before the potentially slow Git checks.
        # A concurrent WAL append must be visible at the final cursor check.
        db.commit()
        _fresh(source, a)
        if (
            not os.path.samestat(identity, scratch_database(database).stat())
            or _current(db, original.bond_id, proposal_id) != current
        ):
            raise ValueError("witness advanced")
        return proposal, witness


def verify_sandbox_witness(proposal, witness) -> bool:
    """Check evidence eligibility only. No test replay, authority or transition."""
    if (
        type(proposal) is not PendingMaintenanceProposal
        or type(witness) is not SandboxWitness
        or type(witness.record) is not sw.SandboxWitnessRecord
        or type(witness.red_exit_code) is not int
        or type(witness.green_exit_code) is not int
        or type(witness.record.generation) is not int
    ):
        return False
    try:
        return load_sandbox_witness(
            proposal.source_repo, proposal.database, proposal.proposal_id
        ) == (proposal, witness)
    except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError, sqlite3.Error):
        return False
