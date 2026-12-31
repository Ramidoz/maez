"""Offline nomination only. No authority, membership changes or outcome scoring.

The host supplies projected views. L2 gets a fresh namespace per request inside
a read-only guest and never receives a batch of future evaluation queries.
"""

import ast
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import select
import subprocess
import sysconfig
import time

from core.plastic.memory_experiment_reader import _isolated_path, _unique, digest
from core.self_dev.skill_guest import canonical
from scripts.memory_retrospective_miss_census import _terms

BWRAP = "/usr/bin/bwrap"
LIMIT = 64
_CONTEXT = {"cue", "entity", "skill_name", "query_time_utc"}
_RECORD = {"source_id", "text", "skill_name", "entity", "occurred_at_utc", "acquired_at_utc"}


def isolated_file(path):
    path = _isolated_path(path)
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("isolated regular file required")
    return path


def _check(context, records):
    if set(context) != _CONTEXT or not all(type(v) is str for v in context.values()):
        raise ValueError("invalid context")
    ids = set()
    for row in records:
        if (
            set(row) != _RECORD
            or not all(type(v) is str or (k == "text" and v is None) for k, v in row.items())
            or not row["source_id"]
            or row["source_id"] in ids
            or _time(row) >= context["query_time_utc"]
        ):
            raise ValueError("invalid memory view")
        ids.add(row["source_id"])
    return ids


def _time(row):
    return max(row["occurred_at_utc"], row["acquired_at_utc"])


def validate_output(ids, result):
    if (
        type(result) is not list
        or len(result) > LIMIT
        or any(type(x) is not str or x not in ids for x in result)
        or len(set(result)) != len(result)
    ):
        raise ValueError("invalid nomination")
    return result


def time_index_baseline(records, context):
    """Validation control. No cue, agreement, or frequency terms."""
    return [r["source_id"] for r in sorted(records, key=_time, reverse=True)[:LIMIT]]


@dataclass(frozen=True)
class LensSpec:
    threshold: float = 0.01
    context_weight: float = 2.0
    recency: float = 0.1
    limit: int = 6

    def __post_init__(self):
        for value in (self.threshold, self.context_weight, self.recency):
            if type(value) not in (int, float) or not 0 <= value <= 100:
                raise ValueError("invalid association parameter")
        if type(self.limit) is not int or not 1 <= self.limit <= LIMIT:
            raise ValueError("invalid limit")

    @classmethod
    def from_json(cls, text):
        try:
            return cls(**json.loads(text, object_pairs_hook=_unique))
        except TypeError as exc:
            raise ValueError("unknown field") from exc


class _Lens:
    validation_only = False

    def __init__(self, lens_id, version, parent_version):
        if (
            type(lens_id) is not str
            or not lens_id.strip()
            or type(version) is not int
            or version < 1
            or (
                parent_version is not None
                and (type(parent_version) is not int or not 0 < parent_version < version)
            )
        ):
            raise ValueError("invalid lens lineage")
        self.lens_id = lens_id
        self.version = version
        self.parent_version = parent_version
        self.state = {}
        self.fitted = False
        self.guest_peak = 0

    @property
    def spec_sha256(self):
        return digest([self.tier, self.definition])

    def _snapshot(self):
        return dict(
            lens_id=self.lens_id,
            version=self.version,
            parent_version=self.parent_version,
            tier=self.tier,
            definition=self.definition,
            spec_sha256=self.spec_sha256,
            state=self.state,
            fitted=self.fitted,
        )

    @property
    def state_digest(self):
        return digest(self._snapshot())

    def save_state(self, path):
        isolated_file(path).write_text(
            canonical(dict(self._snapshot(), state_digest=self.state_digest))
        )

    @classmethod
    def load_state(cls, path):
        data = json.loads(isolated_file(path).read_text(), object_pairs_hook=_unique)
        sha = data.pop("state_digest")
        if sha != digest(data) or data["tier"] != cls.tier or type(data["fitted"]) is not bool:
            raise ValueError("state digest mismatch")
        lens = cls(
            data["lens_id"],
            version=data["version"],
            parent_version=data["parent_version"],
            **data["definition"],
        )
        lens.state, lens.fitted = data["state"], data["fitted"]
        if lens.state_digest != sha:
            raise ValueError("spec digest mismatch")
        return lens

    @contextmanager
    def session(self):
        yield self

    def fit(self, train_cases):
        for case in train_cases:
            if set(case) != {"context", "records"}:
                raise ValueError("unexpected training fields")
            _check(case["context"], case["records"])
        self.state = self._fit(train_cases)
        self.fitted = True
        return self

    def rank(self, context, records):
        ids = _check(context, records)
        return validate_output(ids, self._rank(context, records))


def _tokens(row, field):
    return _terms(" ".join([row[field] or "", row["skill_name"], row["entity"]]))


def _features(context):
    words = sorted(_tokens(context, "cue"))
    return words + ([" ".join(words)] if len(words) > 1 else [])


class ContextualAssociationLens(_Lens):
    """Conditional token frequencies, with a separate joint context feature."""

    tier = "L1_spec"

    def __init__(self, lens_id, spec=LensSpec(), *, version=1, parent_version=None):
        super().__init__(lens_id, version, parent_version)
        if type(spec) is dict:
            spec = LensSpec.from_json(canonical(spec))
        if type(spec) is not LensSpec:
            raise ValueError("closed LensSpec required")
        self.spec = spec

    @property
    def definition(self):
        return {"spec": asdict(self.spec)}

    def _fit(self, cases):
        counts = defaultdict(Counter)
        totals = Counter()
        for case in cases:
            terms = set().union(*(_tokens(r, "text") for r in case["records"]))
            for feature in _features(case["context"]):
                counts[feature].update(terms)
                totals[feature] += 1
        return {
            q: {word: n / totals[q] for word, n in table.items()} for q, table in counts.items()
        }

    def _rank(self, context, records):
        if not self.fitted:
            return []
        weights = Counter()
        for key in _features(context):
            scale = self.spec.context_weight if " " in key else 1
            for token, w in self.state.get(key, {}).items():
                weights[token] += scale * w
        scored = []
        for i, r in enumerate(records):
            value = sum(weights[t] for t in sorted(_tokens(r, "text")))
            if value > 0 and value >= self.spec.threshold:
                score = value * (1 + self.spec.recency * i / len(records))
                scored.append((-score, r["source_id"]))
        return [key for _, key in sorted(scored)[: self.spec.limit]]


class _Planted(ContextualAssociationLens):
    """F3 validation fixtures only. Host-injected historical tags, no biography writes."""

    validation_only = True

    def __init__(self, lens_id, tags):
        super().__init__(lens_id)
        self.tags = dict(tags)

    @property
    def definition(self):
        return {"control": type(self).__name__, "tags": self.tags}

    def _rank(self, context, records):
        keys = [r["source_id"] for r in records if self.tags.get(r["source_id"], 0) > 0]
        return sorted(keys, key=self.tags.get, reverse=True)[:LIMIT]


class PlantedPopularityLens(_Planted):
    """F3 control with prior recall counts."""


class PlantedSelfConfirmingLens(_Planted):
    """F3 control with prior agreement counts."""


_BUILTINS = "abs all any bool dict enumerate float int len list max min range reversed round sorted str sum tuple zip".split()
_METHODS = set(
    "get setdefault items keys values append extend count index lower casefold strip split join startswith endswith replace copy sort".split()
)


def _verify(source):
    if type(source) is not str or len(source) > 32768:
        raise ValueError("invalid source")
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("invalid program") from exc
    signatures = {"fit": ["train_cases", "config"], "rank": ["context", "records", "state"]}
    names = set()
    for fn in tree.body:
        if (
            not isinstance(fn, ast.FunctionDef)
            or fn.name in names
            or fn.name not in signatures
            or fn.decorator_list
            or fn.returns
            or fn.type_params
            or fn.args.posonlyargs
            or fn.args.defaults
            or fn.args.kwonlyargs
            or fn.args.kwarg
            or fn.args.vararg
            or [a.arg for a in fn.args.args] != signatures[fn.name]
            or any(a.annotation for a in fn.args.args)
        ):
            raise ValueError("invalid entry point")
        names.add(fn.name)
    if "rank" not in names:
        raise ValueError("rank required")
    for node in ast.walk(tree):
        if (
            isinstance(
                node,
                (
                    ast.Import,
                    ast.ImportFrom,
                    ast.ClassDef,
                    ast.Global,
                    ast.Nonlocal,
                    ast.AsyncFunctionDef,
                    ast.With,
                    ast.Try,
                    ast.TryStar,
                    ast.Yield,
                    ast.YieldFrom,
                ),
            )
            or isinstance(node, ast.FunctionDef)
            and node not in tree.body
            or isinstance(node, ast.Name)
            and node.id.startswith("_")
            or isinstance(node, ast.Attribute)
            and node.attr not in _METHODS
            or isinstance(node, ast.Call)
            and not (
                isinstance(node.func, ast.Attribute)
                or isinstance(node.func, ast.Name)
                and node.func.id in _BUILTINS
            )
        ):
            raise ValueError("unsupported operation")


_DRIVER = r"""
import builtins, errno, json, os, resource, socket, sys
resource.setrlimit(resource.RLIMIT_AS,(192<<20,192<<20))
resource.setrlimit(resource.RLIMIT_CPU,(30,30))
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
try:
    os.open('/probe', os.O_WRONLY|os.O_CREAT, 0o600)
    raise RuntimeError()
except OSError as exc:
    assert exc.errno == errno.EROFS
assert [name for _,name in socket.if_nameindex()] == ['lo']
print('ready',flush=True)
for line in sys.stdin:
    source, allowed, op, args = json.loads(line)
    ns={'__builtins__':{k:getattr(builtins,k) for k in allowed}}
    exec(source,ns)
    value=ns[op](*args) if op in ns else {}
    if op=='rank' and type(value) is not list:
        raise ValueError()
    wire=json.dumps([value,resource.getrusage(resource.RUSAGE_SELF).ru_maxrss],
                    sort_keys=True,allow_nan=False,separators=(',',':'))
    if len(wire)>1048576:
        raise ValueError()
    print(wire,flush=True)
"""


class _Guest:
    """One serial stream per pass. Both pipe directions share a wall deadline."""

    def __enter__(self):
        stdlib = "/usr/lib/" + Path("/usr/bin/python3").resolve().name
        lib = "/lib/" + sysconfig.get_config_var("MULTIARCH")
        cmd = [
            BWRAP,
            "--unshare-all",
            "--unshare-user",
            "--disable-userns",
            "--cap-drop",
            "ALL",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--ro-bind",
            "/usr/bin/python3",
            "/python",
            "--ro-bind",
            stdlib,
            stdlib,
            "--ro-bind",
            lib,
            lib,
            "--ro-bind",
            "/lib64",
            "/lib64",
            "--remount-ro",
            "/",
            "/python",
            "-ISB",
            "-c",
            _DRIVER,
        ]
        try:
            self.process = subprocess.Popen(
                cmd,
                env={},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
        except OSError as exc:
            raise ValueError("Bubblewrap unavailable") from exc
        try:
            if self.exchange(b"") != b"ready":
                raise ValueError("isolation refused")
            self.read_only = self.network_isolated = True
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def exchange(self, data):
        deadline = time.monotonic() + 2
        proc = self.process
        data = memoryview(data)
        buf = bytearray()
        try:
            while True:
                writers = [proc.stdin] if data else []
                readable, writable, _ = select.select(
                    [proc.stdout], writers, [], max(0, deadline - time.monotonic())
                )
                if not (readable or writable) or time.monotonic() > deadline:
                    raise ValueError("guest timeout")
                if writable:
                    data = data[os.write(proc.stdin.fileno(), data[:4096]) :]
                if readable:
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk or data:
                        raise ValueError("guest failed")
                    buf.extend(chunk)
                    if len(buf) > 1048577:
                        raise ValueError("guest output limit")
                    if buf.endswith(b"\n"):
                        return bytes(buf[:-1])
        except OSError as exc:
            raise ValueError("guest pipe failed") from exc

    def __exit__(self, *exc):
        self.process.kill()
        self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


class ProgramLens(_Lens):
    """Restricted Python with optional fit(train_cases, config) and required
    rank(context, records, state). Each case has context and linked records.
    State must cross canonical JSON. Use session() to share only guest startup
    cost between calls. The host evaluator repeats the pass in a fresh guest.
    """

    tier = "L2_program"

    def __init__(self, lens_id, source, config=None, *, version=1, parent_version=None):
        super().__init__(lens_id, version, parent_version)
        _verify(source)
        self._definition = canonical(dict(source=source, config={} if config is None else config))
        self._guest = None

    @property
    def definition(self):
        return json.loads(self._definition)

    @contextmanager
    def session(self):
        with _Guest() as guest:
            self._guest = guest
            try:
                yield self
            finally:
                self._guest = None

    def _invoke(self, op, args):
        if self._guest is None:
            with self.session():
                return self._invoke(op, args)
        data = canonical([self.definition["source"], _BUILTINS, op, args]).encode() + b"\n"
        if len(data) > 16 << 20:
            raise ValueError("guest input limit")
        raw = self._guest.exchange(data)
        result = json.loads(raw, object_pairs_hook=_unique)
        if canonical(result).encode() != raw:
            raise ValueError("noncanonical response")
        value, peak = result
        self.guest_peak = max(self.guest_peak, peak)
        return value

    def _fit(self, cases):
        return self._invoke("fit", [cases, self.definition["config"]])

    def _rank(self, context, records):
        return self._invoke("rank", [context, records, self.state])
