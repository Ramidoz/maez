"""Offline wake/sleep over immutable Workshop copies. No registration or deployment.

DreamCoder (arXiv:2006.08381) and wake-sleep compression (2603.25975)
motivate lifting common expressions and short traces into a library. Charge
the definition as well as every use (catalog dilution, 2612.12330). This is
a particular two-part code, not a claim of globally optimal induction.

Decisions 12, 19–21, 35, 40–41. Receipts concern finite shadow replays only.
Apprentice runs retain request hashes, not examples. Supply any separately
recorded pipeline examples explicitly at verification time.
"""

import ast
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
import json
import re
from types import MappingProxyType

from core.plastic.belief_ledger import digest
from core.self_dev import myelinated_skills as skills, skill_guest as guest
from core.self_dev.counterexample_vault import snapshot
from core.self_dev.skill_guest import canonical

Pin = tuple[str, int]
Program = tuple[Pin, ...]
_SEAL = object()


@dataclass(frozen=True)
class _Skill:
    sources: tuple[tuple[str, str], ...] = field(repr=False)
    versions: tuple[Pin, ...]
    cases: str = field(repr=False)


@dataclass(frozen=True)
class Candidate:
    kind: str
    uses: int
    before_dl: int
    after_dl: int
    steps: Program = ()
    helper: str = field(default="", repr=False)
    rewrites: tuple[tuple[Pin, str], ...] = field(default=(), repr=False)

    @property
    def delta_mdl(self):
        return self.after_dl - self.before_dl


@dataclass(frozen=True)
class History:
    library: MappingProxyType
    programs: tuple[Program, ...]
    candidates: tuple[Candidate, ...]
    corpus_sha256: str
    web_tainted: bool
    _seal: object = field(default=None, init=False, repr=False)


def _resolve(library, program):
    """Union only the requested closures, refusing even transitive pin conflicts."""
    versions, sources = {}, {}
    for pin in program:
        skill = library[pin]
        for name, version in skill.versions:
            if versions.setdefault(name, version) != version:
                raise ValueError("conflicting dependency versions")
        sources.update(skill.sources)
    return versions, sources


def _successful(stage):
    return (
        stage.get("substrate") == "workshop_bwrap"
        and stage.get("ok") is True
        and stage.get("status") == "returned"
        and stage.get("returncode") == 0
        and stage.get("timed_out") is False
        and stage.get("truncated") is False
        and stage.get("stderr_sha256") == digest("")
        and all(
            re.fullmatch("[0-9a-f]{64}", stage.get(k, ""))
            for k in ("input_sha256", "stdout_sha256")
        )
    )


def _solves(path, library):
    """Torch-free counterpart of workshop_apprentice._checked and _resolve."""
    with snapshot(path) as db:
        for row in db.execute("SELECT * FROM attempts WHERE version IS NOT NULL ORDER BY id"):
            payload = [row[k] for k in ("candidate", "summary", "witnesses")]
            spec, report, evidence = map(json.loads, payload)
            pins = report["skills"]
            if not (
                digest(canonical(payload)) == row["receipt"]
                and report["name"] == row["name"] == spec["name"]
                and report["version"] == row["version"]
                and spec["skills"] == pins
                and report["web_tainted"] == evidence["web_tainted"]
            ):
                raise ValueError("inconsistent apprentice evidence")
            for name, version in pins.items():
                skills._name(name)
                skills._version(version)
                if (name, version) not in library:
                    raise ValueError("missing verified skill")
            versions, _ = _resolve(library, pins.items())
            roots = {name: dict(library[name, v].sources) for name, v in pins.items()}
            closure = digest(canonical([versions, roots]))
            if evidence["closure_sha256"] != closure:
                raise ValueError("apprentice closure mismatch")
            for (wire,) in db.execute(
                "SELECT witness FROM runs WHERE attempt=? AND ok=1 ORDER BY id", (row["id"],)
            ):
                run = json.loads(wire)
                program = tuple((step["name"], step["version"]) for step in run["pipeline"])
                if not (
                    run["closure_sha256"] == closure
                    and 1 <= len(program) <= run["max_depth"] <= report["max_depth"]
                    and len(program) <= run["evaluations_used"] <= run["budget"]
                    and all(type(v) is int and pins.get(name) == v for name, v in program)
                    and re.fullmatch("[0-9a-f]{64}", run["request_sha256"])
                    and len(run["stages"]) >= len(program)
                    and all(map(_successful, run["stages"]))
                ):
                    raise ValueError("inconsistent solved pipeline")
                yield (
                    program,
                    report["web_tainted"] or run["web_tainted"],
                    (row["receipt"], digest(wire)),
                )


def _calls(tree, dependencies):
    """Recognize straight-line unary compositions of declared run imports."""
    if not dependencies:
        return
    aliases = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and not node.level:
            for item in node.names:
                alias = item.asname or item.name
                if node.module == "skills":
                    aliases[alias + ".run"] = item.name
                elif node.module and node.module.startswith("skills.") and item.name == "run":
                    aliases[alias] = node.module[7:]
        elif isinstance(node, ast.Import):
            for item in node.names:
                if item.name.startswith("skills."):
                    aliases[(item.asname or item.name) + ".run"] = item.name[7:]

    # A lexical name alone is not a dependency edge. Conservatively discard
    # aliases with conflicting definitions anywhere in the module.
    shadowed = set()
    imports = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            shadowed.add(node.id)
        elif isinstance(node, ast.arg):
            shadowed.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            shadowed.add(node.name)
        elif isinstance(node, ast.alias):
            imports[node.asname or node.name] += 1
    aliases = {
        key: name
        for key, name in aliases.items()
        if key.split(".")[0] not in shadowed and imports[key.removesuffix(".run")] <= 1
    }

    def chain(expr):
        steps = []
        while isinstance(expr, ast.Call) and len(expr.args) == 1 and not expr.keywords:
            name = aliases.get(ast.unparse(expr.func))
            if name not in dependencies:
                break
            steps.append(((name, dependencies[name]), expr))
            expr = expr.args[0]
        return expr, tuple(reversed(steps))

    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name != "run":
            continue
        # Track actual call sites. Four reads of a single cached result
        # contribute one occurrence. Only link single-use temporaries.
        traces, variables = [], {}
        reads, single_use = Counter(), {}
        for stmt in reversed(fn.body):
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
            ):
                name = stmt.targets[0].id
                if reads.pop(name, 0) == 1:
                    single_use[stmt] = name
            reads.update(
                n.id
                for n in ast.walk(stmt)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
            )
        for stmt in fn.body:
            if not isinstance(stmt, (ast.Return, ast.Assign)):
                variables.clear()
                continue
            assigned = None
            pending = [stmt.value] if stmt.value else []
            while pending:
                expr = pending.pop()
                base, steps = chain(expr)
                if steps:
                    trace = variables.pop(base.id, None) if isinstance(base, ast.Name) else None
                    if trace is None:
                        trace = []
                        traces.append(trace)
                    trace.extend(steps)
                    if expr is stmt.value and stmt in single_use:
                        assigned = trace
                pending.extend(ast.iter_child_nodes(base))
            # Process the RHS in the old environment before rebinding x=f(x).
            # A consumed or overwritten binding cannot flow to a later call.
            for node in ast.walk(stmt):
                if isinstance(node, ast.Name):
                    variables.pop(node.id, None)
            if assigned is not None:
                variables[single_use[stmt]] = assigned
            if isinstance(stmt, ast.Return):
                break
        for trace in traces:
            if len(trace) >= 2:
                yield tuple(zip(*trace, strict=True))


def _expression(node):
    """First-order expressions only. Keep operators, attributes and keyword names."""
    allowed = (
        ast.Call,
        ast.keyword,
        ast.Attribute,
        ast.Compare,
        ast.cmpop,
        ast.BinOp,
        ast.UnaryOp,
        ast.operator,
        ast.unaryop,
        ast.Name,
        ast.Load,
        ast.Constant,
        ast.Subscript,
        ast.Slice,
        ast.Tuple,
        ast.List,
    )
    if any(not isinstance(n, allowed) for n in ast.walk(node)):
        return None
    leaves = []

    def shape(n):
        if isinstance(n, list):
            return tuple(shape(item) for item in n)
        if not isinstance(n, ast.AST):
            return n
        if isinstance(n, (ast.Name, ast.Constant)):
            leaves.append(n)
            return type(n.value).__name__ if isinstance(n, ast.Constant) else "name"
        # Include empty fields, notably a[:i] versus a[i:].
        return (type(n).__name__, tuple(shape(value) for _, value in ast.iter_fields(n)))

    return shape(node), leaves


def _helpers(trees, normalized, baseline):
    """First-order anti-unification. Share a hole iff all substitutions agree."""
    groups = defaultdict(list)
    roots = (ast.BinOp, ast.UnaryOp, ast.Compare, ast.Subscript, ast.Call)
    for pin, tree in trees.items():
        if "_h" in normalized[pin]:
            continue
        for node in ast.walk(tree):
            if isinstance(node, roots) and (pattern := _expression(node)):
                key, leaves = pattern
                groups[key].append((pin, node, leaves))
    for matches in groups.values():
        if len(matches) < 2:
            continue
        # Same-shaped proper subtrees cannot overlap. Varying constants
        # become parameters, identical constants stay inside the helper.
        slots, substitutions = {}, {}
        for index, column in enumerate(zip(*(m[2] for m in matches), strict=True)):
            values = tuple(map(ast.dump, column))
            if isinstance(column[0], ast.Constant) and len(set(values)) == 1:
                continue
            arg, _ = slots.setdefault(values, (f"p{len(slots)}", index))
            substitutions[id(column[0])] = ast.Name(id=arg, ctx=ast.Load())
        if not slots:
            continue
        body = ast.unparse(deepcopy(matches[0][1], substitutions))
        params = ", ".join(arg for arg, _ in slots.values())
        helper = f"def _h({params}):\n    return {body}"
        replacements = defaultdict(dict)
        for pin, node, leaves in matches:
            arguments = [leaves[i] for _, i in slots.values()]
            replacements[pin][id(node)] = ast.Call(
                func=ast.Name(id="_h", ctx=ast.Load()), args=arguments, keywords=[]
            )
        rewrites = tuple(
            (pin, ast.unparse(deepcopy(trees[pin], edits))) for pin, edits in replacements.items()
        )
        # A zero u16 tag followed by one length-prefixed UTF-8 helper.
        cost = 2 + 4 + len(helper.encode())
        delta = cost + sum(
            len(code.encode()) - len(normalized[pin].encode()) for pin, code in rewrites
        )
        yield Candidate(
            "ast_helper", len(matches), baseline, baseline + delta, helper=helper, rewrites=rewrites
        )


def _rewrite_calls(tree, edits):
    """Replay the trace decoder at the same syntactic sites in a copied caller."""

    class Rewrite(ast.NodeTransformer):
        def visit_Call(self, node):
            self.generic_visit(node)
            terminal = edits.get((node.lineno, node.col_offset, node.end_col_offset))
            if terminal is None:
                return node
            if terminal:
                node.func = ast.Name(id="_composed", ctx=ast.Load())
                return node
            return node.args[0]

    body = ast.unparse(Rewrite().visit(deepcopy(tree)))
    return body + "\nfrom skills._macro import run as _composed"


def _macros(programs, baseline, sites, trees):
    # With fixed-width symbol IDs the leftmost non-overlapping cover of a
    # single motif minimizes this program's encoded length exactly.
    counts = Counter()
    callers = defaultdict(lambda: defaultdict(dict))
    for index, program in enumerate(programs):
        end = {}
        for i in range(len(program)):
            for width in (2, 3):
                steps = program[i : i + width]
                if len(steps) == width and i >= end.get(steps, 0):
                    counts[steps] += 1
                    end[steps] = i + width
                    if index in sites:
                        pin, nodes = sites[index]
                        for j, node in enumerate(nodes[i : i + width]):
                            location = (node.lineno, node.col_offset, node.end_col_offset)
                            callers[steps][pin][location] = j == width - 1
    for steps, uses in counts.items():
        if uses >= 2:
            cost = 2 + 2 * len(steps)
            savings = 2 * (len(steps) - 1) * uses
            rewrites = tuple(
                (pin, _rewrite_calls(trees[pin], edits)) for pin, edits in callers[steps].items()
            )
            yield Candidate(
                "macro_skill", uses, baseline, baseline + cost - savings, steps, rewrites=rewrites
            )


def detect_repeated_compositions(skill_snapshot, apprentice_snapshot=None):
    """Read only verified versions and successful solves from isolated files."""
    library, trees, programs, hashes = {}, {}, [], []
    sites = {}
    taint = False
    with snapshot(skill_snapshot) as db:
        for row in db.execute(
            "SELECT * FROM attempts WHERE version IS NOT NULL ORDER BY name,version"
        ):
            _, spec, summary = skills._checked(row)
            skills._version(row["version"])
            pin = (row["name"], row["version"])
            versions = dict([pin])
            sources, inherited = skills._closure(db, spec, shared_versions=versions)
            library[pin] = _Skill(
                tuple(sorted(sources.items())),
                tuple(sorted(versions.items())),
                canonical(spec["cases"]),
            )
            taint |= inherited or summary["web_tainted"]
            hashes.append((pin, summary["candidate_sha256"]))
            trees[pin] = ast.parse(spec["source"])
            for program, nodes in _calls(trees[pin], spec.get("dependencies", {})):
                sites[len(programs)] = (pin, nodes)
                programs.append(program)
    solves = []
    if apprentice_snapshot is not None:
        for program, external, ref in _solves(apprentice_snapshot, library):
            programs.append(program)
            solves.append(ref)
            taint |= external
    if len(library) >= 65536 or any(len(p) >= 65536 for p in programs):
        raise ValueError("library or program exceeds u16 encoding")

    # Code in bytes: length-prefixed canonical pin dictionary, u16 extension
    # count, one u32-length UTF-8 normalized source per pin, u32 trace count,
    # then u16-length vectors of u16 dictionary IDs. The next extension slot
    # is implicit. Evidence and the fixed decoder are common side information.
    normalized = {pin: ast.unparse(tree) for pin, tree in trees.items()}
    baseline = (
        4
        + len(canonical(list(library)))
        + 2
        + sum(4 + len(s.encode()) for s in normalized.values())
        + 4
        + sum(2 + 2 * len(p) for p in programs)
    )
    candidates = (
        *_macros(programs, baseline, sites, trees),
        *_helpers(trees, normalized, baseline),
    )
    corpus = digest(canonical([hashes, programs, solves, taint]))
    history = History(MappingProxyType(library), tuple(programs), candidates, corpus, taint)
    object.__setattr__(history, "_seal", _SEAL)
    return history


def propose_abstractions(history):
    """Each proposal is priced independently against the same frozen corpus."""
    return tuple(
        sorted((c for c in history.candidates if c.delta_mdl < 0), key=lambda c: c.delta_mdl)
    )


@dataclass(frozen=True)
class AbstractionReceipt:
    """Process-local seal over a content-addressed, finite equivalence check."""

    candidate: Candidate
    corpus_sha256: str
    evidence_sha256: str
    recorded: int
    augmented: int
    matched: int
    web_tainted: bool
    _seal: object = field(default=None, init=False, repr=False)

    def is_sealed(self):
        return self._seal is _SEAL


def _run(name, sources, inputs, stages):
    # skill_guest checks the actual process seal, canonical stdout and each
    # row's position and input digest. Never count two exceptions as a match.
    if not 1 <= len(inputs) <= 128:
        raise ValueError("expected 1..128 inputs")
    guest._check_batch_depth(inputs)
    evidence, outputs = guest.evaluate_batch(name, sources, inputs)
    if (
        not _successful(evidence)
        or outputs is None
        or len(outputs) != len(inputs)
        or any(x is guest.MISSING for x in outputs)
    ):
        raise ValueError("failed or incomplete Workshop guest")
    stages.append(
        (name, digest(canonical(sources)), evidence["input_sha256"], evidence["stdout_sha256"])
    )
    return outputs


def _fused(history, program):
    # The macro decoder is fixed. Round-trip intermediate results through
    # canonical JSON, as the separate original guests do at every boundary.
    _, sources = _resolve(history.library, program)
    code = ["import json", "def run(x):"]
    for name, _ in program:
        code.extend(
            [
                f"    from skills.{name} import run as step",
                "    x = json.loads(json.dumps(step(x), sort_keys=True, allow_nan=False))",
            ]
        )
    sources["_macro"] = "\n".join([*code, "    return x"])
    return "_macro", sources


def _refactored(history, pin, candidate):
    sources = dict(history.library[pin].sources)
    sources[pin[0]] = dict(candidate.rewrites)[pin]
    if candidate.steps:
        sources["_macro"] = _fused(history, candidate.steps)[1]["_macro"]
    else:
        sources[pin[0]] += "\n" + candidate.helper
    return pin[0], sources


def verify_abstraction_candidate(history, candidate, vault, *, seed=0, examples=()):
    """Require every original and refactor to return the same canonical JSON.

    For a macro replay all constituent cases at their own pins, and compare
    the entire composition on those inputs plus explicit input/output pairs.
    For a helper verify each rewritten root separately. Reserve space for
    *all* recorded cases before allocating any adversarial slots.
    """
    if history._seal is not _SEAL or candidate not in propose_abstractions(history):
        raise ValueError("not a compressing proposal from this snapshot")
    macro = candidate.kind == "macro_skill"
    if examples and not macro:
        raise ValueError("pipeline examples require a macro")
    leaves = tuple(dict.fromkeys(candidate.steps))
    callers = dict(candidate.rewrites)
    cases = {pin: json.loads(history.library[pin].cases) for pin in (*leaves, *callers)}
    recorded = sum(map(len, cases.values())) + len(examples)
    if not 1 <= recorded <= 128:
        raise ValueError("cannot cover all cases within 128")
    stages = []
    remaining = 128 - recorded

    def augmented(inputs):
        nonlocal remaining
        frozen = canonical(inputs)
        limit = len(inputs) + remaining
        batch = vault.augment_stress_cases(json.loads(frozen), seed, limit)
        if not len(inputs) <= len(batch) <= limit or canonical(batch[: len(inputs)]) != frozen:
            raise ValueError("augmentation did not preserve recorded cases")
        remaining -= len(batch) - len(inputs)
        return batch

    def original(pin, inputs):
        return _run(pin[0], dict(history.library[pin].sources), inputs, stages)

    def require_match(actual, expected):
        if canonical(actual) != canonical(expected):
            raise ValueError("behavioral equivalence failed")

    for pin, pairs in cases.items():
        inputs = [pair["input"] for pair in pairs]
        batch = augmented(inputs) if pin in callers else inputs
        outputs = original(pin, batch)
        require_match(outputs[: len(inputs)], [pair["expected"] for pair in pairs])
        if pin in callers:
            require_match(_run(*_refactored(history, pin, candidate), batch, stages), outputs)
    if macro:
        inputs = [pair["input"] for pin in leaves for pair in cases[pin]]
        batch = augmented(inputs + [pair["input"] for pair in examples])
        expected = batch
        for pin in candidate.steps:
            expected = original(pin, expected)
        require_match(
            expected[len(inputs) : len(inputs) + len(examples)],
            [pair["output"] for pair in examples],
        )
        require_match(_run(*_fused(history, candidate.steps), batch, stages), expected)
    matched = 128 - remaining
    receipt = AbstractionReceipt(
        candidate,
        history.corpus_sha256,
        digest(canonical(stages)),
        recorded,
        matched - recorded,
        matched,
        history.web_tainted or vault.web_tainted,
    )
    object.__setattr__(receipt, "_seal", _SEAL)
    return receipt


def _verified(history, receipts):
    if history._seal is not _SEAL:
        raise ValueError("unknown history")
    for receipt in receipts:
        if (
            type(receipt) is not AbstractionReceipt
            or not receipt.is_sealed()
            or receipt.corpus_sha256 != history.corpus_sha256
        ):
            raise ValueError("unsealed or foreign receipt")
        yield receipt.candidate


def library_prior_weights(history, receipts=()):
    """Positive integer ordering weights, never a deletion or eligibility rule.

    Unit pseudocount per primitive, plus observed reuse. For a new macro,
    multiply smoothed reuse by one plus its net byte savings. A helper
    changes the implementation of existing actions, not the vocabulary.
    """
    reuse = Counter(pin for program in history.programs for pin in program)
    weights = {(pin,): 1 + reuse[pin] for pin in history.library}
    for candidate in _verified(history, receipts):
        if candidate.steps:
            weights[candidate.steps] = (1 + candidate.uses) * (1 - candidate.delta_mdl)
    return weights


def evaluate_action(history, action, inputs, receipts=()):
    """One shadow search evaluation. No guest sees any goal or match decision."""
    candidates = tuple(_verified(history, receipts))
    if len(action) == 1:
        (pin,) = action
        for candidate in candidates:
            if pin in dict(candidate.rewrites):
                return _run(*_refactored(history, pin, candidate), inputs, [])
        return _run(pin[0], dict(history.library[pin].sources), inputs, [])
    if not action or not any(c.steps == action for c in candidates):
        raise ValueError("macro needs an equivalence receipt")
    return _run(*_fused(history, action), inputs, [])
