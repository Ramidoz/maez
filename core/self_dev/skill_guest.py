"""One disposable Workshop per input (ADR 0046 witness pattern).

Only a run's source closure and input cross the read-only mount. Treat the
entire process, including its Python driver, as untrusted. Equality, counts
and eligibility are decided outside the guest.
"""

from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from core.actions.os_witness import is_sealed_process_witness
from core.plastic.belief_ledger import digest
from core.self_dev import workshop_runtime, workshop_scope

_DRIVER = """
import importlib, json, sys
sys.path.append('/workspace')
with open('/workspace/input.json') as f:
    value = json.load(f)
run = importlib.import_module('skills.' + sys.argv[1]).run
print(json.dumps(run(value), allow_nan=False, sort_keys=True, separators=(',', ':')))
"""
MISSING = object()


def canonical(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _run(name, sources, payload):
    with TemporaryDirectory(prefix="maez-skill-") as tmp, ExitStack() as cleanup:
        root = Path(tmp) / "workspace"
        modules = root / "skills"
        modules.mkdir(parents=True)
        (modules / "__init__.py").touch()
        for module, text in sources.items():
            (modules / f"{module}.py").write_bytes(text.encode())
        (root / "input.json").write_bytes(payload.encode())
        workshop_scope.track_disposable_pool(cleanup.callback, root)
        return workshop_runtime.workshop_exec(
            root,
            argv=["/usr/bin/python3", "-I", "-S", "-B", "-c", _DRIVER, name],
            timeout_s=4,
            workspace_read_only=True,
            skill_guest=True,
            quota_bytes=2**20,
            quota_files=32,
        )


def observe(name, sources, value, expected=MISSING):
    payload = canonical(value)
    evidence = dict(input_sha256=digest(payload), ok=False, status="unavailable")
    if expected is not MISSING:
        evidence["expected_sha256"] = digest(canonical(expected))
    try:
        result = _run(name, sources, payload)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return evidence, None
    if result.cancelled:
        evidence["status"] = "cancelled"
        return evidence, None
    witness = result.witness
    if not is_sealed_process_witness(witness) or witness.substrate != "workshop_bwrap":
        return evidence, None
    evidence.update(
        substrate=witness.substrate,
        returncode=witness.returncode,
        timed_out=witness.timed_out,
        truncated=result.truncated,
        stdout_sha256=digest(witness.stdout),
        stderr_sha256=digest(witness.stderr),
        duration_ms=round(result.duration_ms, 2),
        status="execution_failed",
    )
    if (
        not result.ok
        or witness.timed_out
        or result.timed_out
        or result.truncated
        or witness.returncode != 0
        or witness.stderr
    ):
        return evidence, None
    evidence["status"] = "invalid_output"
    try:
        output = json.loads(witness.stdout)
        wire = canonical(output)
        # Reject extra output, duplicate keys, nonfinite numbers and ambiguous types.
        if witness.stdout != wire + "\n":
            return evidence, None
    except (ValueError, RecursionError):
        return evidence, None
    if expected is not MISSING and canonical(expected) != wire:
        evidence["status"] = "mismatch"
        return evidence, None
    evidence.update(ok=True, status="matched" if expected is not MISSING else "returned")
    return evidence, output
