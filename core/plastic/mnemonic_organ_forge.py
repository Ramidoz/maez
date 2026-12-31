"""Offline Memory Phase 4. Decisions 12, 19–21, 35, 40–41, ADRs 0045–0046.

The host supplies frozen, already eligible Layer 0 prefixes and independent
outcomes for one bond. It owns attribution, consent to experiment and the
discovery cutoff. A replay proves reproducibility of that input, not source
authenticity. No reader, proposer, preinstalled scorer or live retrieval hook.

Each submission is one frozen probability forecast per held-out case. A lower
Brier score is better. The rank test is per proposal, not family-wise evidence
after searching the holdout. Keep evaluation cohorts blind to the proposer.
The ledger detects local damage, not wholesale replacement by its operator.
"""

from __future__ import annotations

import ast
from collections import deque
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import re
import select
import shutil
import sqlite3
import struct
import subprocess
import sys
import sysconfig
import time

from core.infra import paths
from core.learning.recognition import paired_bootstrap_ci
from core.memory import memory_scoring
from core.plastic import memory_experiment_reader
from core.policies import maintenance_proposals as mp, sandbox_witnesses as sw

_BATCH = 8
_BLOCK = 8
_WINDOW = 128
_PROCEDURE = "mnemonic.v2.utc_ns"
_NS_PER_SECOND = 10**9
_NS_PER_DAY = 86_400 * _NS_PER_SECOND
_MIN_EPOCHS = 2
_RESIDUAL_THRESHOLD = 0.20
# Mirror memory.memory_manager.TrustTier without loading its live client dependencies.
_TRUSTED = ("lived", "observed", "covenant")
_SENSOR_AUTHORS = ("sensor", "system", "tool")
_AUTHORS = {
    "user_message": ("owner",),
    "lived_episode": ("owner", "bonded_dialogue", "mixed"),
    "telegram_exchange": ("owner", "mixed"),
    "sensor": _SENSOR_AUTHORS,
    "screen_observation": _SENSOR_AUTHORS,
    "tool_observation": _SENSOR_AUTHORS,
    "belief_claim": ("owner", "owner_testimony", "tool_witness", *_SENSOR_AUTHORS),
    "note": ("owner", "system"),
}
_WITNESSES = ("host_verification", "owner_correction", "process_exit_only", "workshop")
_FIELDS = frozenset(
    {
        "age_days",
        "recurrence_days",
        "transition_surprisal",
        "root_diversity",
        "lived_trust",
        "observed_trust",
        "covenant_trust",
        "owner_trust",
        "verified_trust",
        "is_tool",
        "is_note",
    }
)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


class _Canonical:
    __slots__ = ()

    def canonical_json(self):
        return _json(asdict(self))

    def sha256(self):
        return sha256(self.canonical_json().encode()).hexdigest()


def _probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def _sustained(errors, min_epochs, residual_threshold):
    if type(min_epochs) is not int or min_epochs < 1 or not _probability(residual_threshold):
        raise ValueError("expected a positive epoch count and normalized residual threshold")
    last = None
    for epoch, residual in errors:
        if (
            type(epoch) is not int
            or epoch < 1
            or (last is not None and epoch != last + 1)
            or not _probability(residual)
        ):
            raise ValueError("expected consecutive completed epochs and normalized residuals")
        last = epoch
    return len(errors) >= min_epochs and all(
        residual >= residual_threshold for _, residual in errors[-min_epochs:]
    )


@dataclass(frozen=True, slots=True)
class MnemonicGap(_Canonical):
    """One post-sleep mean residual per completed epoch, never a per-turn value."""

    epoch_errors: tuple[tuple[int, float], ...]
    target: str = "calibration"
    min_epochs: int = _MIN_EPOCHS
    residual_threshold: float = _RESIDUAL_THRESHOLD

    def __post_init__(self):
        if (
            self.target not in ("recall", "calibration")
            or type(self.epoch_errors) is not tuple
            or any(type(pair) is not tuple for pair in self.epoch_errors)
            or not _sustained(self.epoch_errors, self.min_epochs, self.residual_threshold)
        ):
            raise ValueError("no sustained mnemonic gap")

    @property
    def total_consolidations(self):
        return len(self.epoch_errors)


def detect_stubborn_gap(
    epoch_errors,
    *,
    target="calibration",
    min_epochs: int = _MIN_EPOCHS,
    residual_threshold: float = _RESIDUAL_THRESHOLD,
):
    errors = tuple(tuple(pair) for pair in epoch_errors)
    if _sustained(errors, min_epochs, residual_threshold):
        return MnemonicGap(errors, target, min_epochs, residual_threshold)
    return None


@dataclass(frozen=True, slots=True)
class Observation:
    """Host-cleared observation with integer UTC epoch nanosecond clocks.

    A mixed exchange or bonded dialogue requires a separately cleared
    projection. Its source label alone grants no access to the original text.
    """

    occurred_at: int
    acquired_at: int
    root_ancestry: tuple[str, ...]
    text: str
    source_kind: str
    authorship: str
    trust_tier: str

    @property
    def tier(self):
        # Only the two original fixture triples have legacy spellings.
        if (self.source_kind, self.authorship, self.trust_tier) == ("note", "owner", "owner"):
            return "lived"
        if (self.source_kind, self.authorship, self.trust_tier) == (
            "tool_observation",
            "sensor",
            "verified",
        ):
            return "observed"
        return self.trust_tier


@dataclass(frozen=True, slots=True)
class RecallCase:
    """Chronological prefix in integer UTC epoch nanoseconds. Text stays host-side."""

    query_at: int
    history: tuple[Observation, ...]
    witnessed_at: int
    outcome_root: str
    witness_kind: str
    confirmed: bool


def _claim(roots, key):
    if type(key) is not str or not key.strip() or key != key.strip() or key in roots:
        raise ValueError("missing or repeated evidence root")
    roots.add(key)


def _check(cases, roots):
    """Reject an entire bad cohort, including duplicates within either side."""
    previous = 0
    for c in cases:
        if (
            type(c) is not RecallCase
            or type(c.query_at) is not int
            or type(c.witnessed_at) is not int
            or not previous < c.query_at <= c.witnessed_at
            or type(c.history) is not tuple
            or not c.history
            or type(c.confirmed) is not bool
            or c.witness_kind not in _WITNESSES
        ):
            raise ValueError("invalid chronological case or witness")
        previous = c.query_at
        _claim(roots, c.outcome_root)
        prior = 0
        for obs in c.history:
            if (
                type(obs) is not Observation
                or type(obs.occurred_at) is not int
                or type(obs.acquired_at) is not int
                or not prior < obs.occurred_at <= obs.acquired_at < c.query_at
                or type(obs.root_ancestry) is not tuple
                or not obs.root_ancestry
                or type(obs.text) is not str
                or type(obs.source_kind) is not str
                or obs.authorship not in _AUTHORS.get(obs.source_kind, ())
                or not isinstance(obs.trust_tier, str)
                or obs.tier not in _TRUSTED
            ):
                raise ValueError("ineligible history")
            prior = obs.occurred_at
            for root in obs.root_ancestry:
                _claim(roots, root)


def candidate_statistics(case):
    """Recompute from independent occurrences only. No retrieval or agreement counters."""
    _check((case,), set())
    history = case.history
    last = history[-1]
    interval = surprise = 0.0
    if len(history) > 1:
        prev = history[-2]
        interval = (last.occurred_at - prev.occurred_at) / _NS_PER_DAY
        # Conditional surprise of the last transition under the earlier prefix.
        same, total = 1, 2
        for i in range(1, len(history) - 1):
            if history[i - 1].source_kind == prev.source_kind:
                total += 1
                same += history[i].source_kind == last.source_kind
        surprise = -math.log2(same / total)
    tier = last.tier
    return dict(
        age_days=(case.query_at - last.occurred_at) / _NS_PER_DAY,
        recurrence_days=interval,
        transition_surprisal=surprise,
        root_diversity=sum(len(o.root_ancestry) for o in history),
        lived_trust=int(tier == "lived"),
        observed_trust=int(tier == "observed"),
        covenant_trust=int(tier == "covenant"),
        owner_trust=int(tier == "lived"),
        verified_trust=int(tier == "observed"),
        is_tool=int(last.source_kind == "tool_observation"),
        is_note=int(last.source_kind == "note"),
    )


def legacy_scores(case):
    """Ablate exposure. Use last observation as the recency clock, unit weight.

    The product is an experimental joint control. Production defines these
    signals independently. Neither scorer here opens the recall sidecar.
    """
    last = case.history[-1]
    # Subtract on the integer clock first. The incumbent takes seconds and
    # reserves zero for "never recalled", so give it a positive relative origin.
    elapsed = (case.query_at - last.occurred_at) / _NS_PER_SECOND
    recency = memory_scoring.promotion_score(
        memory_scoring.RecallStats("", last_recalled_at=1.0),
        weights=memory_scoring.PromotionWeights(recency=1.0),
        now=1.0 + elapsed,
    )
    stale = memory_scoring.stale_number_weight(last.text, age_hours=elapsed / 3600)
    return recency, stale, recency * stale


@dataclass(frozen=True, slots=True)
class MnemonicSpec(_Canonical):
    """Closed two-input algebra. No expressions, constants as labels, or callbacks."""

    stat: str
    combine: str = "identity"
    other: str | None = None
    transform: str = "identity"
    scale: float = 1.0

    def __post_init__(self):
        if (
            type(self.stat) is not str
            or self.stat not in _FIELDS
            or type(self.combine) is not str
            or self.combine not in ("identity", "ratio", "multiply", "add", "distance")
            or (self.other is None) != (self.combine == "identity")
            or (
                self.other is not None
                and (type(self.other) is not str or self.other not in _FIELDS)
            )
            or type(self.transform) is not str
            or self.transform not in ("identity", "decay", "saturate", "complement")
            or type(self.scale) not in (float, int)
            or not 0 < self.scale <= 1e6
        ):
            raise ValueError("invalid mnemonic operator or statistic")
        object.__setattr__(self, "scale", float(self.scale))


def _declarative(spec, row):
    x = row[spec.stat]
    if spec.other is not None:
        y = row[spec.other]
        match spec.combine:
            case "ratio":
                x /= y
            case "multiply":
                x *= y
            case "add":
                x += y
            case "distance":
                x = abs(x - y)
    x *= spec.scale
    match spec.transform:
        case "decay":
            return 2.0**-x
        case "saturate":
            return x / (1 + x)
        case "complement":
            return 1 - x
    return x


def _numeric(node, names):
    """Only the optional Python tier has syntax. All field accesses are literal."""
    match node:
        case ast.Constant(value=v) if type(v) in (int, float) and abs(v) <= 1e6:
            return
        case ast.Name(id=name) if name in names:
            return
        case ast.Subscript(value=ast.Name(id="row"), slice=ast.Constant(value=key)) if (
            key in _FIELDS
        ):
            return
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            _numeric(operand, names)
        case ast.BinOp(
            left=x, op=ast.Add() | ast.Sub() | ast.Mult() | ast.Div() | ast.Pow(), right=y
        ):
            _numeric(x, names)
            _numeric(y, names)
        case ast.Compare(
            left=x, ops=[ast.Lt() | ast.Gt() | ast.Eq() | ast.LtE() | ast.GtE()], comparators=[y]
        ):
            _numeric(x, names)
            _numeric(y, names)
        case ast.IfExp(test=test, body=x, orelse=y):
            for part in (test, x, y):
                _numeric(part, names)
        case ast.Call(func=ast.Name(id="abs" | "min" | "max"), args=args, keywords=[]):
            for arg in args:
                _numeric(arg, names)
        case _:
            raise ValueError("unsupported program operation")


@dataclass(frozen=True, slots=True)
class MnemonicProgramSpec(_Canonical):
    """Pure scalar score(row). The guest sees no indices, roots, labels, text or other rows."""

    source: str

    def __post_init__(self):
        if type(self.source) is not str or len(self.source) > 4096 or not self.source.isascii():
            raise ValueError("invalid source")
        try:
            tree = ast.parse(self.source)
        except (SyntaxError, RecursionError) as exc:
            raise ValueError("invalid program") from exc
        if len(list(ast.walk(tree))) > 192 or len(tree.body) != 1:
            raise ValueError("one bounded function required")
        fn = tree.body[0]
        if (
            not isinstance(fn, ast.FunctionDef)
            or fn.name != "score"
            or fn.decorator_list
            or fn.returns
            or fn.type_params
            or fn.args.posonlyargs
            or fn.args.defaults
            or fn.args.kwonlyargs
            or fn.args.kwarg
            or fn.args.vararg
            or len(fn.args.args) != 1
            or fn.args.args[0].arg != "row"
            or fn.args.args[0].annotation
            or not isinstance(fn.body[-1], ast.Return)
        ):
            raise ValueError("expected def score(row)")
        names = set()
        for stmt in fn.body[:-1]:
            if (
                not isinstance(stmt, ast.Assign)
                or len(stmt.targets) != 1
                or not isinstance(stmt.targets[0], ast.Name)
                or stmt.targets[0].id == "row"
            ):
                raise ValueError("only local numeric assignments allowed")
            _numeric(stmt.value, names)
            names.add(stmt.targets[0].id)
        _numeric(fn.body[-1].value, names)


Spec = MnemonicSpec | MnemonicProgramSpec


# Same sealed startup checks as memory_lens_forge._Guest and self_dev/skill_guest.py.
# Only the trusted driver sees the stream.
_DRIVER = r"""
import json, os, resource, socket, sys
for key, limit in [(resource.RLIMIT_CPU, 2), (resource.RLIMIT_AS, 96 << 20),
                   (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0)]:
    resource.setrlimit(key, (limit, limit))
if not os.statvfs('/').f_flag & os.ST_RDONLY or [n for _, n in socket.if_nameindex()] != ['lo']:
    raise RuntimeError('isolation')
ns = {'__builtins__': {'abs': abs, 'min': min, 'max': max}}
exec(json.loads(sys.stdin.readline()), ns)
print('ready', flush=True)
for line in sys.stdin:
    values = [ns['score'](row) for row in json.loads(line)]
    print(json.dumps(values, allow_nan=False, separators=(',', ':')), flush=True)
"""


def _exchange(proc, payload):
    deadline = time.monotonic() + 1.0
    data = memoryview(_json(payload).encode() + b"\n")
    result = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("guest timeout")
        read, write, _ = select.select([proc.stdout], [proc.stdin] if data else [], [], remaining)
        if write:
            data = data[os.write(proc.stdin.fileno(), data[:4096]) :]
        if read:
            part = os.read(proc.stdout.fileno(), 4096)
            if not part or data or len(result) + len(part) > 4096:
                raise ValueError("guest failed or oversized response")
            result.extend(part)
            if result.endswith(b"\n"):
                return bytes(result[:-1])


@contextmanager
def _guest(spec):
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise ValueError("bwrap unavailable")
    executable = getattr(sys, "base_executable", None) or getattr(sys, "_base_executable", None)
    python = str(Path(executable or sys.executable).resolve(strict=True))
    stdlib = sysconfig.get_path("stdlib")
    if not stdlib or not Path(stdlib).is_dir():
        raise ValueError("guest stdlib unavailable")
    cmd = [
        bwrap,
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--cap-drop",
        "ALL",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--ro-bind",
        python,
        python,
        "--ro-bind",
        stdlib,
        stdlib,
    ]
    # A multiarch loader may itself live directly in /lib (e.g. aarch64).
    arch = sysconfig.get_config_var("MULTIARCH")
    lib = Path("/lib")
    if arch and (lib / arch).is_dir():
        for loader in sorted(lib.glob("ld-*.so*")):
            if loader.is_file():
                cmd.extend(("--ro-bind", str(loader), str(loader)))
        lib /= arch
    for directory in dict.fromkeys((str(lib), "/lib64", sysconfig.get_config_var("LIBDIR"))):
        if directory and Path(directory).is_dir():
            cmd.extend(("--ro-bind", directory, directory))
    cmd += [
        "--remount-ro",
        "/",
        python,
        "-ISB",
        "-c",
        _DRIVER,
    ]
    with subprocess.Popen(
        cmd,
        env={},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as proc:
        try:
            if _exchange(proc, spec.source) != b"ready":
                raise ValueError("guest isolation refused")
            yield proc
        finally:
            proc.kill()


@dataclass(frozen=True, slots=True)
class RebuildReceipt(_Canonical):
    procedure: str
    history_sha256: str
    spec_sha256: str
    scores_sha256: str
    replay_reproducible: bool


def _pass(spec, cases, latencies):
    start = time.perf_counter_ns()
    program = type(spec) is MnemonicProgramSpec
    values = []
    with _guest(spec) if program else nullcontext() as proc:
        startup = (time.perf_counter_ns() - start) / 1e6
        for offset in range(0, len(cases), _BATCH):
            start = time.perf_counter_ns()
            rows = [candidate_statistics(c) for c in cases[offset : offset + _BATCH]]
            if program:
                scores = json.loads(_exchange(proc, rows))
            else:
                scores = [_declarative(spec, row) for row in rows]
            if (
                type(scores) is not list
                or len(scores) != len(rows)
                or not all(map(_probability, scores))
            ):
                raise ValueError("invalid score batch")
            values.extend(map(float, scores))
            latencies.append((time.perf_counter_ns() - start) / 1e6)
    return values, startup


def _manifest(cases):
    return _digest([asdict(c) for c in cases])


def _replay(spec, cases, before):
    if type(spec) not in (MnemonicSpec, MnemonicProgramSpec) or replace(spec) != spec:
        raise ValueError("unrecognized mnemonic spec")
    modules = set(sys.modules)
    times = []
    values, startup = _pass(spec, cases, times)
    replay, second = _pass(spec, cases, times)
    forbidden = {
        "torch",
        "cupy",
        "cuda",
        "nvidia",
        "openai",
        "ollama",
        "anthropic",
        "transformers",
        "llama_cpp",
        "yaml",
    }
    if any(
        name.split(".")[0] in forbidden or "llm" in name or "claude_tier" in name
        for name in set(sys.modules) - modules
    ):
        raise ValueError("prohibited runtime")
    binary = struct.Struct(f"!{len(values)}d")
    raw = binary.pack(*values)
    if raw != binary.pack(*replay) or before != _manifest(cases):
        raise ValueError("non-reproducible replay")
    receipt = RebuildReceipt(_PROCEDURE, before, spec.sha256(), sha256(raw).hexdigest(), True)
    rent = dict(
        batch_size=_BATCH,
        batches=len(times),
        p95_ms=sorted(times)[math.ceil(len(times) * 0.95) - 1],
        startup_ms=(startup + second) / 2,
        zero_cuda_llm=True,
        guests=2 if type(spec) is MnemonicProgramSpec else 0,
    )
    return values, receipt, rent


def rebuild(spec: Spec, history) -> RebuildReceipt:
    cases = tuple(history)
    if not cases:
        raise ValueError("empty history")
    _check(cases, set())
    return _replay(spec, cases, _manifest(cases))[1]


def _blocks(values):
    return [values[i : i + _BLOCK] for i in range(0, len(values), _BLOCK)]


def _block_shuffles(values, *, seed: int = 0):
    """Exactly 19 distinct nonidentity permutations on the frozen held-out side."""
    blocks = _blocks(values)
    # Moving a short block into the middle would also shift the phase.
    tail = blocks.pop() if len(values) % _BLOCK else []
    if len(blocks) < 4:
        raise ValueError("insufficient blocks")
    rng = random.Random(seed)
    order = list(range(len(blocks)))
    seen = {tuple(order)}
    while len(seen) < 20:
        rng.shuffle(order)
        if tuple(order) not in seen:
            seen.add(tuple(order))
            yield [item for i in order for item in blocks[i]] + tail


def _mean(values):
    return math.fsum(values) / len(values)


def _paired_ci(deltas, *, seed: int = 0):
    """Paired percentile bootstrap, keeping loss differences in time blocks."""
    blocks = _blocks(deltas)
    if len(deltas) % _BLOCK == 0:
        return paired_bootstrap_ci([_mean(block) for block in blocks], seed=seed)
    # With a partial tail, each bootstrap draw has a different case count.
    totals = [(math.fsum(block), len(block)) for block in blocks]
    rng = random.Random(seed)
    means = []
    for _ in range(10000):
        sample = rng.choices(totals, k=len(blocks))
        means.append(math.fsum(s for s, _ in sample) / sum(n for _, n in sample))
    means.sort()
    return means[250], means[9750]


def _losses(scores, cases):
    return [(v - c.confirmed) ** 2 for v, c in zip(scores, cases, strict=True)]


def _trend(discovery, n):
    """Least-squares monotonic time-index forecast fit only on discovery."""
    center = (len(discovery) - 1) / 2
    intercept = _mean([c.confirmed for c in discovery])
    slope = math.fsum((i - center) * c.confirmed for i, c in enumerate(discovery))
    slope /= math.fsum((i - center) ** 2 for i in range(len(discovery)))
    return [min(1, max(0, intercept + slope * (len(discovery) + i - center))) for i in range(n)]


def _judge(spec, discovery, cases, *, max_p95_ms, seed):
    n = len(cases)
    gates = dict(
        sufficient=len(discovery) >= 64 and n >= _WINDOW,
        invariants=False,
        rent=False,
        incumbent=False,
        controls=False,
        placebo=False,
    )
    result = dict(
        gates=gates,
        max_p95_ms=max_p95_ms,
        seed=seed,
        n=n,
        discovery_n=len(discovery),
        discovery_sha256=_manifest(discovery),
        heldout_sha256=_manifest(cases),
    )
    if not gates["sufficient"]:
        return dict(result, reason="insufficient_evidence")
    try:
        values, receipt, rent = _replay(spec, cases, result["heldout_sha256"])
    except (ArithmeticError, OSError, ValueError, RecursionError) as exc:
        return dict(result, reason=f"replay_failed:{exc}")
    gates["invariants"] = True
    gates["rent"] = rent["p95_ms"] <= max_p95_ms

    recency, stale, combined = zip(*(legacy_scores(c) for c in cases), strict=True)
    arms = dict(
        candidate=values,
        incumbent=combined,
        recency=recency,
        stale=stale,
        time_index=_trend(discovery, n),
        marginal=[_mean([c.confirmed for c in discovery])] * n,
    )
    losses = {key: _losses(arm, cases) for key, arm in arms.items()}
    brier = {key: _mean(loss) for key, loss in losses.items()}
    candidate = brier["candidate"]
    # Resample paired contiguous blocks, retaining short-range dependence.
    deltas = [a - b for a, b in zip(losses["incumbent"], losses["candidate"], strict=True)]
    ci = _paired_ci(deltas, seed=seed)
    gates["incumbent"] = ci[0] > 0 and candidate < min(
        brier[k] for k in ("incumbent", "recency", "stale")
    )
    gates["controls"] = candidate < min(brier["time_index"], brier["marginal"])
    placebos = [_mean(_losses(p, cases)) for p in _block_shuffles(values, seed=seed)]
    rank = 1 + sum(p <= candidate for p in placebos)
    gates["placebo"] = len(placebos) == 19 and rank == 1
    return dict(
        result,
        rebuild=asdict(receipt),
        rent=rent,
        brier=brier,
        ci95=list(ci),
        placebos=placebos,
        rank=rank,
        p=rank / 20,
        reason=next((key for key, passed in gates.items() if not passed), "passed"),
    )


_TABLES = ("trials", "slots", "scars")


def _ledger_path(path):
    # Linux treats a double leading slash as /, abspath preserves it.
    path = Path("/" + os.path.abspath(path).lstrip("/"))
    # Phase 0 compares configured roots literally. Also cover aliased roots.
    if path.suffix.lower() in {".yaml", ".yml"} or any(
        path.is_relative_to(base / name)
        for base in {paths.home().resolve(), paths.data_dir().resolve()}
        for name in ("memory", "logs")
    ):
        raise ValueError("isolated ledger required")
    path = memory_experiment_reader._isolated_path(path)
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("isolated regular file required")
    return path


def _schema(db, *, initialize=False):
    objects = set(
        db.execute("SELECT type,name FROM sqlite_master WHERE type IN ('table','trigger')")
    )
    if objects or not initialize:
        required = {("table", t) for t in (*_TABLES, "sqlite_sequence")}
        required.update(
            ("trigger", f"{t}_{op}") for t in _TABLES for op in ("update", "delete", "replace")
        )
        if objects != required:
            raise ValueError("incomplete or unrelated ledger")
        return
    # Never silently reconstruct a missing tail of an existing ledger.
    db.execute("BEGIN IMMEDIATE")
    for table in _TABLES:
        db.execute(f"""
            CREATE TABLE IF NOT EXISTS {table}(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, step INTEGER NOT NULL UNIQUE,
                payload TEXT NOT NULL, receipt TEXT NOT NULL);
        """)
        for action in ("update", "delete"):
            db.execute(f"""
                CREATE TRIGGER IF NOT EXISTS {table}_{action} BEFORE {action} ON {table}
                    BEGIN SELECT RAISE(ABORT,'immutable'); END;
            """)
        db.execute(f"""
            CREATE TRIGGER IF NOT EXISTS {table}_replace BEFORE INSERT ON {table}
                WHEN EXISTS(SELECT 1 FROM {table} WHERE seq=NEW.seq OR step=NEW.step)
                BEGIN SELECT RAISE(ABORT,'immutable'); END;
        """)


class _Ledger:
    """One hash chain across all three tables, verified inside the writer lock."""

    def __init__(self, db):
        self.db = db
        self.rows = {t: [] for t in _TABLES}
        self.step = 0
        self.head = ""
        sql = " UNION ALL ".join(f"SELECT '{t}',seq,step,payload,receipt FROM {t}" for t in _TABLES)
        for table, seq, step, raw, receipt in db.execute(sql + " ORDER BY step"):
            row = json.loads(raw)
            if (
                seq != len(self.rows[table]) + 1
                or step != self.step + 1
                or not isinstance(row, dict)
                or raw != _json(row)
                or receipt != _digest([self.head, table, seq, step, row])
                or row["live_influence"] is not False
            ):
                raise ValueError("corrupt mnemonic ledger")
            self.rows[table].append(row)
            self.head, self.step = receipt, step
        high = dict(db.execute("SELECT name,seq FROM sqlite_sequence"))
        if any(high.get(t, 0) != len(rows) for t, rows in self.rows.items()):
            raise ValueError("truncated mnemonic ledger")

    def append(self, table, row):
        row["live_influence"] = False
        self.step += 1
        seq = len(self.rows[table]) + 1
        self.head = _digest([self.head, table, seq, self.step, row])
        self.db.execute(
            f"INSERT INTO {table}(step,payload,receipt) VALUES (?,?,?)",
            (self.step, _json(row), self.head),
        )
        self.rows[table].append(row)

    def slot(self, index):
        if type(index) is not int or not 0 <= index < len(self.rows["slots"]):
            raise ValueError("unknown slot")
        row = self.rows["slots"][index]
        dormant = any(s["slot"] == index for s in self.rows["scars"])
        return dict(row, status="dormant" if dormant else "SHADOW")

    def shadow(self, index):
        row = self.slot(index)
        if row["status"] != "SHADOW":
            raise ValueError("slot dormant")
        return row, [t for t in self.rows["trials"] if t["slot"] == index]

    def scar(self, slot, reason):
        row, trials = self.shadow(slot)
        if type(reason) is not str or not reason.strip():
            raise ValueError("reason required")
        self.append(
            "scars",
            dict(
                slot=slot,
                reason=reason,
                status="dormant",
                spec_sha256=row["spec_sha256"],
                trial_sha256=_digest(trials[-1]),
            ),
        )


class ConsentCardRequired(ValueError):
    """Missing or unbound ADR 0045/0046 review."""


class ShadowOnly(RuntimeError):
    """Even verified offline evidence cannot cross to live retrieval."""


class MnemonicOrganForge:
    """Only host evaluations can allocate a position. No live slot consumer."""

    def __init__(self, db_path, *, bond_id="owner", max_p95_ms: float = 2.0, seed: int = 0):
        if type(bond_id) is not str or not bond_id.strip():
            raise ValueError("bond required")
        if type(seed) is not int:
            raise ValueError("integer seed required")
        if type(max_p95_ms) not in (int, float) or not 0 < max_p95_ms < math.inf:
            raise ValueError("positive finite max_p95_ms required")
        self.max_p95_ms = max_p95_ms
        self.seed = seed
        self.bond_id = bond_id
        self.path = _ledger_path(db_path)
        with self._db() as db:
            _schema(db, initialize=True)

    @contextmanager
    def _db(self):
        for suffix in ("", "-wal", "-shm", "-journal"):
            _ledger_path(str(self.path) + suffix)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            yield db

    @contextmanager
    def _ledger(self, *, write=False):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            _schema(db)
            ledger = _Ledger(db)
            if any(r["bond_id"] != self.bond_id for r in ledger.rows["trials"]):
                raise ValueError("wrong bond")
            yield ledger

    def verify_integrity(self):
        try:
            with self._ledger():
                return True
        except (ValueError, KeyError, TypeError, OSError, RecursionError, sqlite3.Error):
            return False

    def trials(self):
        with self._ledger() as ledger:
            return ledger.rows["trials"]

    def scars(self):
        with self._ledger() as ledger:
            return ledger.rows["scars"]

    def slot(self, index):
        with self._ledger() as ledger:
            return ledger.slot(index)

    def evaluate_and_register(self, *, name, spec: Spec, gap: MnemonicGap, discovery, heldout):
        if type(name) is not str or not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", name):
            raise ValueError("invalid mnemonic name")
        if type(gap) is not MnemonicGap or replace(gap) != gap:
            raise ValueError("gap required")
        if type(spec) not in (MnemonicSpec, MnemonicProgramSpec):
            raise ValueError("closed spec required")
        spec = replace(spec)
        discovery, cases = tuple(discovery), tuple(heldout)
        roots = set()
        _check(discovery, roots)
        _check(cases, roots)
        if discovery and cases and max(c.witnessed_at for c in discovery) >= cases[0].query_at:
            raise ValueError("discovery not closed before holdout")
        result = _judge(spec, discovery, cases, max_p95_ms=self.max_p95_ms, seed=self.seed)
        result.update(
            name=name,
            bond_id=self.bond_id,
            gap_id=gap.sha256(),
            gap=json.loads(gap.canonical_json()),
            spec=asdict(spec),
            spec_sha256=spec.sha256(),
            root_hashes=sorted(map(_digest, roots)),
            window_end=max((c.witnessed_at for c in cases), default=None),
            status="rejected",
            slot=None,
        )
        with self._ledger(write=True) as ledger:
            slots = ledger.rows["slots"]
            if all(result["gates"].values()):
                if len(slots) >= 16:
                    result["reason"] = "slots_full"
                elif any(s["spec_sha256"] == spec.sha256() for s in slots):
                    result["reason"] = "already_assigned"
                else:
                    result.update(status="SHADOW", slot=len(slots))
            ledger.append("trials", result)
            if result["status"] == "SHADOW":
                for old in slots:
                    if old["name"] == name and ledger.slot(old["slot"])["status"] == "SHADOW":
                        ledger.scar(old["slot"], "superseded")
                ledger.append(
                    "slots",
                    dict(
                        name=name,
                        slot=result["slot"],
                        spec_sha256=spec.sha256(),
                        trial_sha256=_digest(result),
                    ),
                )
        return result

    def demote(self, slot, reason):
        with self._ledger(write=True) as ledger:
            ledger.scar(slot, reason)

    def audit_shadow(self, slot, heldout):
        """Roll the latest 128 new paired losses forward, without fitting or reusing roots."""
        cases = tuple(heldout)
        roots = set()
        _check(cases, roots)
        hashes = sorted(map(_digest, roots))
        with self._ledger(write=True) as ledger:
            row, past = ledger.shadow(slot)
            if past[0]["rebuild"]["procedure"] != _PROCEDURE:
                raise ValueError("incompatible mnemonic procedure or clock")
            if not cases or cases[0].query_at <= past[-1]["window_end"]:
                raise ValueError("fresh window required")
            if not set(hashes).isdisjoint(h for t in past for h in t["root_hashes"]):
                raise ValueError("audit root already seen")
            data = past[0]["spec"]
            spec = MnemonicProgramSpec(**data) if "source" in data else MnemonicSpec(**data)
            if spec.sha256() != row["spec_sha256"]:
                raise ValueError("spec drift")
            result = dict(
                slot=slot,
                bond_id=self.bond_id,
                max_p95_ms=self.max_p95_ms,
                spec_sha256=spec.sha256(),
                window_end=max(c.witnessed_at for c in cases),
                root_hashes=hashes,
                n=len(cases),
                heldout_sha256=_manifest(cases),
                rolling_delta=None,
            )
            reason = None
            try:
                values, receipt, rent = _replay(spec, cases, result["heldout_sha256"])
                incumbent = _losses([legacy_scores(c)[2] for c in cases], cases)
                window = deque(past[-1].get("window", []), maxlen=_WINDOW)
                for case, a, b in zip(cases, incumbent, _losses(values, cases), strict=True):
                    window.append(a - b)
                    if len(window) == _WINDOW and math.fsum(window) < 0:
                        result["regressed_at"] = case.query_at
                        reason = "prospective_regression"
                        break
                result.update(
                    rebuild=asdict(receipt),
                    rent=rent,
                    window=list(window),
                    rolling_delta=_mean(window),
                )
                if reason is None and rent["p95_ms"] > self.max_p95_ms:
                    reason = "rent"
            except (ArithmeticError, ValueError, OSError, RecursionError) as exc:
                reason = f"replay_failed:{exc}"
            result.update(status="dormant" if reason else "SHADOW", reason=reason)
            ledger.append("trials", result)
            if reason:
                ledger.scar(slot, reason)
            return result

    def _bundle(self, ledger, slot, captured_utc):
        row, trials = ledger.shadow(slot)
        latest = _digest(trials[-1])
        kind = sw.SandboxWitnessKind.DRY_RUN_OBSERVATION
        prediction = [dict(spec_sha256=row["spec_sha256"], slot=slot, status="SHADOW")]
        observations = [
            dict(
                spec_sha256=trials[-1]["spec_sha256"],
                slot=trials[-1]["slot"],
                status=trials[-1]["status"],
            )
        ]
        return sw.WitnessArtifactBundle(
            witness_kind=kind,
            captured_utc=captured_utc,
            predicted_effect_digest=sw._digest_json(dict(kind=kind.value, observations=prediction)),
            artifacts=dict(
                bond_id=self.bond_id,
                observations=observations,
                admission=row["trial_sha256"],
                latest=latest,
            ),
            staleness_anchors=(
                sw.StalenessAnchor(sw.StalenessAnchorKind.DB_CURSOR, f"mnemonic:{slot}", latest),
            ),
        )

    def witness_bundle(self, slot, *, captured_utc):
        with self._ledger() as ledger:
            return self._bundle(ledger, slot, captured_utc)

    def activate_live(self, slot, *, proposal=None, witness=None, owner_preference=None):
        """Review supplied offline records only. There is no activation implementation.

        Recompute the ADR 0046 projection against a single snapshot. The exact
        witness generation must be referenced by the ratified proposal. Even
        matching records cannot authenticate the operator, establish external
        store freshness, or confer authority over retrieval.
        """
        refused = ConsentCardRequired("consent_card_required (ADRs 0045–0046)")
        if (
            type(proposal) is not mp.MaintenanceProposal
            or type(witness) is not sw.SandboxWitnessRecord
            or type(owner_preference) is not mp.AutonomyPreference
        ):
            raise refused
        with self._ledger() as ledger:
            try:
                bundle = self._bundle(ledger, slot, witness.captured_utc)
                expected = sw.construct_witness_record(
                    bond_id=self.bond_id, proposal_id=proposal.proposal_id, bundle=bundle
                )
                ref = mp.EvidenceRef(
                    "mnemonic_witness",
                    sw._digest_json(
                        [witness.witness_id, witness.generation, expected.artifact_digest]
                    ),
                    witness.captured_utc,
                )
                if (
                    not witness.witness_id
                    or type(witness.generation) is not int
                    or witness.generation < 1
                    or replace(
                        expected, generation=witness.generation, witness_id=witness.witness_id
                    )
                    != witness
                    or witness.observed_effect_digest != witness.predicted_effect_digest
                    or proposal.status is not mp.ProposalStatus.RATIFIED
                    or proposal.scope_class is not mp.ProposalScopeClass.RANKING_REFINEMENT
                    or proposal.bond_id != self.bond_id
                    or proposal.ratified_utc is None
                    or max(proposal.emitted_utc, witness.captured_utc) > proposal.ratified_utc
                    or proposal.witness_status is not sw.WitnessStatus.WITNESSED
                    or proposal.sandbox_witness is not None
                    or proposal.legacy_sandbox_witness_json is not None
                    or proposal.decline_reason_digest is not None
                    or proposal.proposed_patch_ref != "sha256:" + ledger.slot(slot)["spec_sha256"]
                    # ADR 0045's owner preference binds diagnosis_digest. Include
                    # generation and witness ID, even for identical observations.
                    or proposal.diagnosis_digest != ref.ref_digest
                    or proposal.predicted_effect != expected.predicted_effect_digest
                    or proposal.evidence_refs != (ref,)
                    or owner_preference != mp._ratification_preference(proposal)
                ):
                    raise ValueError("unbound review")
            except (ValueError, AttributeError, TypeError) as exc:
                raise refused from exc
        raise ShadowOnly("verified offline review only, live retrieval is unavailable")
