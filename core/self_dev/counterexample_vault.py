"""Offline failure shapes for Workshop rehearsal (Decisions 12, 35, 40–41).

Only closed-vocabulary type paths, edge classes, origin and taint enter the
vault. In particular, don't persist example values, keys, hashes of secrets,
skill names, code or guest diagnostics. A shape is a mutation hint, never
an expected answer. Inspired by failed-repair reuse (arXiv:2612.35479).
"""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
import random
import sqlite3
import stat

from core.plastic.belief_ledger import digest
from core.plastic.memory_experiment_reader import _isolated_path
from core.self_dev.skill_guest import _check_batch_depth, canonical


def _checked_file(path):
    path = _isolated_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("expected an isolated regular file")
    for suffix in ("-wal", "-journal", "-shm"):
        sidecar = _isolated_path(str(path) + suffix)
        if sidecar.exists() and (not sidecar.is_file() or sidecar.stat().st_size):
            raise ValueError("pending journal, checkpoint the isolated copy first")
    return path, (info.st_dev, info.st_ino)


@contextmanager
def snapshot(path):
    """Read a caller-supplied checkpointed copy. No migrations or WAL creation."""
    path, _ = _checked_file(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        yield db


_BOUNDARIES = (0, -1, 1, -(2**31), 2**31 - 1, 2**31, 2**53 - 1, 2**53, -(2**63), 2**63 - 1)
_KINDS = {
    list: "list",
    dict: "dict",
    str: "str",
    bool: "bool",
    type(None): "null",
    int: "int",
    float: "float",
}


@dataclass(frozen=True)
class FailureShape:
    kind: str
    depth: int
    markers: tuple[str, ...]
    # (ordered ancestor types including self, local edge, boundary class)
    paths: tuple[tuple[tuple[str, ...], str, int], ...]


def _duplicate_keys(value):
    # Canonical JSON objects cannot contain duplicate keys. Encoded JSON
    # strings and sequences of key/value pairs can still exhibit this edge.
    if isinstance(value, list):
        keys = [canonical(p[0]) for p in value if type(p) is list and len(p) == 2]
        return len(keys) != len(set(keys))
    if not isinstance(value, str) or not value.lstrip().startswith(("{", "[")):
        return False
    duplicate = False

    def check(pairs):
        nonlocal duplicate
        duplicate |= len(pairs) != len(dict(pairs))

    try:
        json.loads(value, object_pairs_hook=check)
    except (ValueError, RecursionError):
        return False
    return duplicate


def failure_shape(value):
    wire = canonical(value)
    if len(wire) > 131072 or json.loads(wire) != value:
        raise ValueError("expected bounded JSON")
    _check_batch_depth(value)
    paths = set()

    def visit(x, parent):
        path = (*parent, _KINDS[type(x)])
        edges = []
        if type(x) in (list, dict, str) and not x:
            edges.append("empty")
        if (type(x) is str and not x.isascii()) or (
            type(x) is dict and any(not k.isascii() for k in x)
        ):
            edges.append("unicode")
        if _duplicate_keys(x):
            edges.append("duplicate_keys")
        boundary = -1
        if type(x) in (int, float) and x in _BOUNDARIES:
            boundary = _BOUNDARIES.index(x)
            edges.append("boundary_numeric")
        for edge in edges or [""]:
            paths.add((path, edge, boundary))
        if type(x) in (dict, list):
            for child in x.values() if type(x) is dict else x:
                visit(child, path)

    visit(value, ())
    return FailureShape(
        _KINDS[type(value)],
        max(len(p) - 1 for p, _, _ in paths),
        tuple(sorted({m for _, m, _ in paths if m})),
        tuple(sorted(paths)),
    )


def _mutate(x, path, marker, boundary, rng):
    """Change one matching site. All copied content comes from the base case."""
    if not path or _KINDS[type(x)] != path[0]:
        return x
    if len(path) > 1:
        keys = list(x) if type(x) is dict else list(range(len(x))) if type(x) is list else []
        rng.shuffle(keys)
        for key in keys:
            child = _mutate(x[key], path[1:], marker, boundary, rng)
            if child is not x[key]:
                result = x.copy()
                result[key] = child
                return result
        return x
    if marker == "empty" and type(x) in (list, dict, str):
        return type(x)()
    if marker == "unicode":
        if type(x) is dict:
            return {**x, "Ω": None}
        if type(x) is str:
            return "Ω"
    if marker == "duplicate_keys":
        if type(x) is str:
            return '{"k":0,"k":1}'
        if type(x) is list:
            return (
                [x[0], x[0]]
                if x and type(x[0]) is list and len(x[0]) == 2
                else [["k", 0], ["k", 1]]
            )
    if marker == "boundary_numeric" and type(x) in (int, float):
        return type(x)(_BOUNDARIES[boundary])
    if not marker:
        if type(x) in (str, list):
            return x + x[:1]
        if type(x) in (int, float):
            return -x
        if type(x) is bool:
            return not x
    return x


def _failed_inputs(db):
    for row in db.execute("SELECT * FROM attempts WHERE version IS NULL ORDER BY id"):
        spec, report = json.loads(row["candidate"]), json.loads(row["summary"])
        if digest(canonical(spec)) != report["candidate_sha256"]:
            raise ValueError("inconsistent failed attempt")
        # Cancellation, skipped cases and unavailable guests are not counterexamples.
        for case, witness in zip(spec["cases"], json.loads(row["witnesses"]), strict=False):
            if witness.get("substrate") == "workshop_bwrap" and witness["ok"] is False:
                if digest(canonical(case["input"])) != witness["input_sha256"]:
                    raise ValueError("unbound failure")
                yield "verify", case["input"], report["web_tainted"]
    for row in db.execute("SELECT * FROM stress_tests WHERE failed>0 ORDER BY rowid"):
        report = json.loads(row["witness"])["report"]
        example = report["first_counterexample"]
        if example.get("input_truncated"):
            continue
        if digest(canonical(example["input"])) != row["first_counterexample_input_sha256"]:
            raise ValueError("unbound counterexample")
        yield "stress", example["input"], report["web_tainted"]


class CounterexampleVault:
    """Dedicated append-only store. Never open an existing journal for writing."""

    def __init__(self, path):
        self.path = _isolated_path(path)
        if self.path.exists():
            _, self._identity = _checked_file(self.path)
            with snapshot(self.path) as db:
                self._check_vault(db)
            return
        self.path.touch(mode=0o600, exist_ok=False)
        _, self._identity = _checked_file(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                BEGIN;
                PRAGMA application_id=0x52534931;
                CREATE TABLE failures(
                    id INTEGER PRIMARY KEY, origin TEXT NOT NULL, web_tainted INTEGER NOT NULL,
                    signature TEXT NOT NULL
                ) STRICT;
                CREATE TRIGGER keep_rows BEFORE DELETE ON failures
                    BEGIN SELECT RAISE(ABORT,'append only'); END;
                CREATE TRIGGER keep_values BEFORE UPDATE ON failures
                    BEGIN SELECT RAISE(ABORT,'append only'); END;
                CREATE TRIGGER keep_ids BEFORE INSERT ON failures
                    WHEN EXISTS(SELECT 1 FROM failures WHERE id=NEW.id)
                    BEGIN SELECT RAISE(ABORT,'append only'); END;
                COMMIT;
            """)

    def _check_vault(self, db):
        if (
            db.execute("PRAGMA application_id").fetchone()[0] != 0x52534931
            or _checked_file(self.path)[1] != self._identity
        ):
            raise ValueError("expected the same dedicated counterexample vault")

    def _append(self, failures):
        if _checked_file(self.path)[1] != self._identity:
            raise ValueError("vault changed")
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            self._check_vault(db)
            db.executemany(
                "INSERT INTO failures(origin,web_tainted,signature) VALUES(?,?,?)",
                (
                    (origin, taint is not False, canonical(failure_shape(x).paths))
                    for origin, x, taint in failures
                ),
            )
            return db.total_changes

    def record_failure(self, value, *, web_tainted=False):
        return self._append([("explicit", value, web_tainted)])

    def mine_snapshot(self, path):
        with snapshot(path) as db:
            return self._append(_failed_inputs(db))

    @property
    def web_tainted(self):
        with snapshot(self.path) as db:
            self._check_vault(db)
            return bool(db.execute("SELECT max(web_tainted) FROM failures").fetchone()[0])

    def augment_stress_cases(self, base_cases, seed, limit=128):
        """Preserve every recorded case. Prioritize historical edges over generic shapes."""
        if type(limit) is not int or not len(base_cases) <= limit <= 128:
            raise ValueError("all base cases must fit within the 128 case limit")
        rng = random.Random(seed)
        cases = list(base_cases)
        seen = set(map(canonical, cases))
        with snapshot(self.path) as db:
            self._check_vault(db)
            paths = {
                (tuple(p), m, b)
                for (s,) in db.execute("SELECT DISTINCT signature FROM failures")
                for p, m, b in json.loads(s)
            }
        ordered = sorted(paths)
        rng.shuffle(ordered)
        bases = list(base_cases)
        rng.shuffle(bases)
        for path, marker, boundary in sorted(ordered, key=lambda row: not row[1]):
            for base in bases:
                if len(cases) == limit:
                    return cases
                mutation = _mutate(base, path, marker, boundary, rng)
                wire = canonical(mutation)
                if wire not in seen:
                    cases.append(mutation)
                    seen.add(wire)
                    break
        return cases
