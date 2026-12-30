"""One disposable Workshop per invocation or stress stage (ADR 0046 witness pattern).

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


def _run(name, sources, payload, driver):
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
            argv=["/usr/bin/python3", "-I", "-S", "-B", "-c", driver, name],
            timeout_s=4,
            workspace_read_only=True,
            skill_guest=True,
            quota_bytes=2**20,
            quota_files=32,
        )


def _check_batch_depth(batch):
    # Leave headroom for the pair, counterexample and journal envelopes.
    pending = [(batch, 0)]
    while pending:
        value, depth = pending.pop()
        if isinstance(value, (list, dict)):
            if depth >= 128:
                raise ValueError("batch JSON too deep")
            children = value.values() if isinstance(value, dict) else value
            pending.extend((child, depth + 1) for child in children)


def observe(name, sources, value, expected=MISSING, *, driver=_DRIVER):
    payload = canonical(value)
    evidence = dict(input_sha256=digest(payload), ok=False, status="unavailable")
    if expected is not MISSING:
        evidence["expected_sha256"] = digest(canonical(expected))
    try:
        result = _run(name, sources, payload, driver)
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
        if driver != _DRIVER:
            _check_batch_depth(output)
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


# Freeze each result before another call can mutate a shared object. Only
# canonical JSON crosses stages, never a guest-owned path or Python object.
_BATCH = """
import hashlib, importlib, json, sys
sys.path.append('/workspace')
with open('/workspace/input.json') as f:
    data = json.load(f)

def encode(x):
    return json.dumps(x, allow_nan=False, sort_keys=True, separators=(',', ':'))
"""
_GENERATE = (
    _BATCH
    + """
import random
from skills.generator import generate
rng = random.Random(data['seed'])
print('[' + ','.join(encode(generate(rng)) for _ in range(data['count'])) + ']')
"""
)
_EVALUATE = """
rows = []
for index, value in enumerate(data):
    tag = hashlib.sha256(encode(value).encode()).hexdigest()
    try:
        rows.append(encode([index, tag, evaluate(value)]))
    except Exception:
        # A missing third field distinguishes an exception from JSON null.
        rows.append(encode([index, tag]))
print('[' + ','.join(rows) + ']')
"""
_SKILL = (
    _BATCH
    + """
evaluate = importlib.import_module('skills.' + sys.argv[1]).run
"""
    + _EVALUATE
)
_CHECK = (
    _BATCH
    + """
from skills.invariant import check
def evaluate(pair):
    if len(pair) != 2:
        raise ValueError()
    result = check(*pair)
    if type(result) is not bool:
        raise TypeError()
    return result
"""
    + _EVALUATE
)


def generate_inputs(source, seed, count):
    evidence, inputs = observe(
        "generator", {"generator": source}, dict(seed=seed, count=count), driver=_GENERATE
    )
    if evidence["ok"] and (type(inputs) is not list or len(inputs) != count):
        evidence.update(ok=False, status="invalid_batch")
        inputs = None
    return evidence, inputs


def evaluate_batch(name, sources, values, *, checking=False):
    """Bind each return to the host-held input at that position before use."""
    evidence, rows = observe(name, sources, values, driver=_CHECK if checking else _SKILL)
    return _bound_rows(evidence, rows, values, checking)


_STEPS = (
    _BATCH
    + """
def evaluate(step):
    name, value = step
    return importlib.import_module('skills.' + name).run(value)
"""
    + _EVALUATE
)


def evaluate_skill_steps(sources, steps):
    """Execute [module, input] pairs from one host-resolved, conflict-free closure.

    Include the selected module in the binding so equal inputs for different
    procedures cannot be exchanged. No goal or verdict goes into the guest.
    """
    _check_batch_depth(steps)
    evidence, rows = observe("steps", sources, steps, driver=_STEPS)
    return _bound_rows(evidence, rows, steps, False)


def _bound_rows(evidence, rows, values, checking):
    if not evidence["ok"]:
        return evidence, None
    if (
        type(rows) is not list
        or len(rows) != len(values)
        or not all(
            type(row) is list
            and len(row) in (2, 3)
            and type(row[0]) is int
            and row[0] == index
            and row[1] == digest(canonical(values[index]))
            and (not checking or len(row) == 2 or type(row[2]) is bool)
            for index, row in enumerate(rows)
        )
    ):
        evidence.update(ok=False, status="invalid_batch")
        return evidence, None
    return evidence, [row[2] if len(row) == 3 else MISSING for row in rows]
