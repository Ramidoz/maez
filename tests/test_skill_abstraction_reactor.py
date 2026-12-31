"""TEST_ONLY offline rehearsal. No checkpoint, tensor runtime, live journal or model."""

from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from itertools import count, product
import random
import sqlite3
import sys
import tempfile

import pytest

from core.plastic.belief_ledger import digest
from core.self_dev import myelinated_skills as skills, skill_guest as guest
from core.self_dev import workshop_runtime as workshop
from core.self_dev.skill_guest import canonical


@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(workshop, "DEFAULT_WORKSHOP_DIR", tmp_path / "workshop")
    ids = count()

    def verify(name, source, pairs, dependencies=None, external=False):
        spec = dict(
            name=name,
            purpose="offline fixture",
            contract="finite JSON",
            limitations="recorded examples only",
            source=source,
            cases=[dict(input=x, expected=y) for x, y in pairs],
            provenance_origin="maez_solo",
            dependencies=dependencies or {},
        )
        with skills.execution(f"test{next(ids)}"):
            return skills.dispatch("verify", spec, external=external)["version"]

    return tmp_path / ".workshop_skills" / "test.sqlite3", verify


@pytest.fixture(autouse=True)
def no_new_tensor_imports():
    # Other suites may already have imported torch at collection.
    prior = sys.modules.get("torch")
    yield
    assert sys.modules.get("torch") is prior


def test_no_tensor_import():
    from core.self_dev import counterexample_vault, skill_abstraction_reactor

    assert counterexample_vault and skill_abstraction_reactor


def test_failure_memory_retains_only_shape(journal, tmp_path):
    from core.self_dev.counterexample_vault import CounterexampleVault, failure_shape

    path, verify = journal
    secret = "PRIVATE_PAYLOAD"
    with pytest.raises(workshop.WorkshopError, match="passed=1 failed=1"):
        verify("mixed", "def run(x): return x", [(2, 2), ({secret: ["Ω"]}, None)], external=True)
    verify("same", "def run(x): return x", [("ok", "ok")])
    with skills.execution("stress"), pytest.raises(skills.StressFailure):
        skills.dispatch(
            "stress_test",
            dict(
                name="same",
                count=2,
                generator_source="def generate(rng): return []",
                invariant_source="def check(x, y): return False",
            ),
            external=False,
        )
    original = path.read_bytes()
    vault_path = tmp_path / "vault.db"
    vault = CounterexampleVault(vault_path)
    assert vault.mine_snapshot(path) == 2
    shape = failure_shape({secret: ["Ω"]})
    assert (shape.kind, shape.depth) == ("dict", 2)
    assert "unicode" in shape.markers
    assert "duplicate_keys" in failure_shape('{"x":0,"x":1}').markers
    assert "duplicate_keys" in failure_shape([["k", 1], ["k", 2]]).markers
    assert "boundary_numeric" in failure_shape(2**31 - 1).markers
    vault.record_failure([["k", secret], ["k", ""]])
    vault.record_failure(2**31 - 1)
    assert secret.encode() not in vault_path.read_bytes()
    assert b"\\u03a9" not in vault_path.read_bytes()
    assert path.read_bytes() == original
    with closing(sqlite3.connect(vault_path)) as db:
        assert db.execute("SELECT origin, web_tainted FROM failures ORDER BY id").fetchall() == [
            ("verify", 1),
            ("stress", 0),
            ("explicit", 0),
            ("explicit", 0),
        ]
        for op in ("DELETE FROM failures", "UPDATE failures SET origin='explicit'"):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(op)
    base = [{"field": ["text"]}, [1], 5, [["a", "b"]]]
    cases = vault.augment_stress_cases(base, seed=29, limit=128)
    assert cases == CounterexampleVault(vault_path).augment_stress_cases(base, 29, 128)
    assert cases[:4] == base and len(cases) <= 128 and secret not in canonical(cases)
    assert [] in cases and 2**31 - 1 in cases
    assert any("unicode" in failure_shape(x).markers for x in cases if isinstance(x, dict))
    assert any("duplicate_keys" in failure_shape(x).markers for x in cases)
    with pytest.raises(ValueError):
        vault.augment_stress_cases(base, 0, 3)


def test_isolation_and_no_success_or_truncated_false_positives(journal, tmp_path):
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal
    verify("ident", "def run(x): return x", [(1, 1)])
    with skills.execution("stress"), pytest.raises(skills.StressFailure):
        skills.dispatch(
            "stress_test",
            dict(
                name="ident",
                count=1,
                generator_source="def generate(rng): return 'x'*5000",
                invariant_source="def check(x, y): return False",
            ),
            external=False,
        )
    before = path.read_bytes()
    vault = CounterexampleVault(tmp_path / "vault.db")
    assert vault.mine_snapshot(path) == 0
    alias = tmp_path / "link.db"
    alias.symlink_to(path)
    for target in (path, alias):
        with pytest.raises(ValueError):
            CounterexampleVault(target)
    with pytest.raises(ValueError):
        vault.mine_snapshot(alias)
    (path.parent / (path.name + "-wal")).write_bytes(b"pending")
    with pytest.raises(ValueError):
        vault.mine_snapshot(path)
    assert path.read_bytes() == before


def test_adversarial_regression_missed_by_random(tmp_path):
    from core.self_dev.counterexample_vault import CounterexampleVault

    vault = CounterexampleVault(tmp_path / "vault.db")
    source = {"length": "def run(x): return len(x) if x else 1"}
    rng = random.Random(718)
    random_cases = [rng.choices(range(20), k=rng.randrange(0, 128)) for _ in range(16)]
    evidence, outputs = guest.evaluate_batch("length", source, random_cases)
    assert evidence["ok"] and outputs == list(map(len, random_cases))
    assert vault.augment_stress_cases(random_cases, 91, 32) == random_cases
    vault.record_failure([])
    augmented = vault.augment_stress_cases(random_cases, 91, 32)
    evidence, outputs = guest.evaluate_batch("length", source, augmented)
    assert evidence["ok"] and outputs[augmented.index([])] == 1
    assert outputs != list(map(len, augmented))


def _apprentice(path, programs, *, filename="apprentice.db", transition=None, observed=None):
    """Torch-free synthetic solve journal in the native runs/attempts format.

    Derive the stage outputs in real guests, batching like Evaluator.steps.
    A fixture transcript is not evidence of apprentice training or a live solve.
    """
    target = path.parent.parent / filename
    pins = dict(step for program in programs for step in program)
    sources = {}
    versions = dict(pins)
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        for name, version in pins.items():
            _, spec, _ = skills._load(db, name, version)
            sources[name], _ = skills._closure(db, spec, shared_versions=versions)
    closure = digest(canonical([versions, sources]))
    inputs = [[i + 1] for i in range(len(programs))]
    states = inputs.copy()
    trajectory = [inputs]
    traces = [[] for _ in programs]
    for column in zip(*programs, strict=True):
        for name in sorted(pins):
            group = [i for i, (key, _) in enumerate(column) if key == name]
            if not group:
                continue
            evidence, rows = guest.evaluate_skill_steps(
                sources[name], [[name, states[i]] for i in group]
            )
            assert evidence["ok"] and guest.MISSING not in rows
            for i, result in zip(group, rows, strict=True):
                traces[i].append(evidence)
                states[i] = result
        trajectory.append(states.copy())
    report = dict(name="composer", version=1, skills=pins, web_tainted=False, max_depth=4)
    evidence = dict(closure_sha256=closure, web_tainted=False, stages=traces[0])
    payload = tuple(map(canonical, (dict(skills=pins, name="composer"), report, evidence)))
    with closing(sqlite3.connect(target)) as db, db:
        db.execute("""CREATE TABLE attempts(id INTEGER PRIMARY KEY, name, version, candidate,
                    summary, witnesses, receipt)""")
        db.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY, attempt, ok, witness)")
        db.execute(
            "INSERT INTO attempts VALUES(1, 'composer', 1, ?,?,?,?)",
            (*payload, digest(canonical(payload))),
        )
        for i, program in enumerate(programs):
            if transition:
                expected = inputs[i]
                for step in program:
                    expected = transition(expected, step)
                assert canonical(states[i]) == canonical(expected)
            if observed is not None:
                # Keep the actual step inputs/outputs outside the journal. Include
                # overlapping windows as test cases even if MDL can only code one.
                for start in range(len(program)):
                    for end in range(start + 2, len(program) + 1):
                        observed[program[start:end]].append(
                            dict(input=trajectory[start][i], output=trajectory[end][i])
                        )
            request = dict(
                name="composer",
                budget=32,
                max_depth=4,
                examples=[dict(input=inputs[i], output=states[i])],
            )
            witness = dict(
                evidence,
                stages=traces[i],
                request_sha256=digest(canonical(request)),
                pipeline=[dict(name=k, version=v) for k, v in program],
                evaluations_used=len(program),
                budget=32,
                max_depth=4,
            )
            db.execute("INSERT INTO runs(attempt,ok,witness) VALUES(1,1,?)", (canonical(witness),))
        for ok in (None, 0):
            db.execute(
                "INSERT INTO runs(attempt,ok,witness) VALUES(1,?,?)", (ok, canonical(witness))
            )
    return target


def test_pins_nonoverlap_and_exact_mdl_gate(journal, tmp_path):
    from core.self_dev import skill_abstraction_reactor as a
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal
    verify("leaf", "def run(x): return x + [1]", [([], [1])])
    verify("leaf", "def run(x): return x + [2]", [([], [2])])
    first = ("leaf", 1)
    # Three AAA runs contain six overlapping AA windows but only three substitutions.
    apprentice = _apprentice(path, [(first,) * 3] * 3)
    history = a.detect_repeated_compositions(path, apprentice)
    assert len(history.programs) == 3
    pairs = next(c for c in history.candidates if c.steps == (first, first))
    assert pairs.uses == 3 and pairs.delta_mdl == 0
    proposals = a.propose_abstractions(history)
    assert len(proposals) == 1 and proposals[0].steps == (first,) * 3
    assert proposals[0].delta_mdl == 8 - 3 * 4
    vault = CounterexampleVault(tmp_path / "vault.db")
    for bad in (pairs, replace(pairs, after_dl=0)):
        with pytest.raises(ValueError):
            a.verify_abstraction_candidate(history, bad, vault)
    receipt = a.verify_abstraction_candidate(
        history, proposals[0], vault, examples=[dict(input=[], output=[1, 1, 1])]
    )
    assert receipt.matched == receipt.recorded == 2
    with pytest.raises(ValueError):
        a.verify_abstraction_candidate(
            history, proposals[0], vault, examples=[dict(input=[], output=[2, 2, 2])]
        )
    with closing(sqlite3.connect(apprentice)) as db, db:
        db.execute(
            "UPDATE runs SET witness=json_set(witness,'$.request_sha256',?) WHERE id=1",
            (digest("different request"),),
        )
    changed = a.detect_repeated_compositions(path, apprentice)
    assert changed.programs == history.programs
    with pytest.raises(ValueError):
        a.library_prior_weights(changed, [receipt])
    with closing(sqlite3.connect(apprentice)) as db, db:
        db.execute("UPDATE runs SET witness=json_set(witness,'$.pipeline[0].version',2) WHERE id=1")
    with pytest.raises(ValueError):
        a.detect_repeated_compositions(path, apprentice)


def test_call_graph_and_ast_parameterization(journal, tmp_path):
    from core.self_dev import skill_abstraction_reactor as a
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal
    verify("alpha", "def run(x): return x+1", [(0, 1)])
    verify("beta", "def run(x): return x*2", [(1, 2)])
    for i in range(4):
        source = f"""from skills.alpha import run as first
import skills.beta as last
def run(x): return last.run(first(x)) + {i}"""
        verify(f"chain{i}", source, [(2, 6 + i)], {"alpha": 1, "beta": 1})
    for i, var in enumerate(("x", "value", "arg", "v")):
        source = f"""def run({var}):
    return [(({var}+{i}) * ({var}+{i}) + 1234567891) % 2147483647, {i}]"""
        verify(f"compute{i}", source, [(1, [(1 + i) ** 2 + 1234567891, i])], external=i == 0)
    history = a.detect_repeated_compositions(path)
    proposals = a.propose_abstractions(history)
    macro = next(c for c in proposals if c.kind == "macro_skill")
    assert macro.steps == (("alpha", 1), ("beta", 1)) and macro.delta_mdl == -2
    assert any(c.delta_mdl > 0 for c in history.candidates)
    assert all(c.delta_mdl < 0 for c in proposals)
    helper = next(c for c in proposals if c.kind == "ast_helper")
    assert helper.uses == 4 and len(helper.rewrites) == 4
    # A variable and a varying literal, each repeated twice, need just two holes.
    assert helper.helper.startswith("def _h(p0, p1):")
    assert all("_h(" in text for _, text in helper.rewrites)
    assert helper.delta_mdl == helper.after_dl - helper.before_dl
    vault = CounterexampleVault(tmp_path / "vault.db")
    vault.record_failure(0)
    receipt = a.verify_abstraction_candidate(history, helper, vault)
    assert receipt.matched == receipt.recorded + receipt.augmented and receipt.augmented >= 4
    assert receipt.web_tainted and receipt.is_sealed()
    assert not replace(receipt, matched=0).is_sealed()
    with pytest.raises(ValueError):
        a.library_prior_weights(history, [replace(receipt, matched=0)])


def test_vault_blocks_a_real_fusion_bug_and_missing_evidence(journal, tmp_path, monkeypatch):
    from core.self_dev import skill_abstraction_reactor as a
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal
    # Module state persists across calls inside a fused guest. Two independent
    # originals start fresh. Only a repeated empty input distinguishes them.
    source = """seen = False
def run(x):
    global seen
    if not x:
        if seen: return True
        seen = True
    return x
"""
    verify("stateful", source, [([1], [1])])
    pair = (("stateful", 1),) * 2
    apprentice = _apprentice(path, [pair] * 4)
    history = a.detect_repeated_compositions(path, apprentice)
    (candidate,) = a.propose_abstractions(history)
    vault = CounterexampleVault(tmp_path / "vault.db")
    assert a.verify_abstraction_candidate(history, candidate, vault).matched == 1
    vault.record_failure([])
    with pytest.raises(ValueError, match="equivalence"):
        a.verify_abstraction_candidate(history, candidate, vault)
    with pytest.raises(ValueError, match="128"):
        a.verify_abstraction_candidate(
            history, candidate, vault, examples=[dict(input=[i], output=[i]) for i in range(128)]
        )
    monkeypatch.setattr(
        workshop,
        "workshop_exec",
        lambda *a, **k: workshop.ExecResult(True, 0, "[]", "", False, False, 0, False),
    )
    with pytest.raises(ValueError, match="guest"):
        a.verify_abstraction_candidate(history, candidate, vault)


def _search(history, receipts, inputs, goals, *, flat=False):
    """Same greedy prefix search in both arms. One guest per action over all examples.

    Only the visible target sequences inform the prefix check. No task generator,
    hidden program, depth, or training label enters either search.
    """
    from core.self_dev import skill_abstraction_reactor as a

    weights = a.library_prior_weights(history, receipts)
    actions = sorted(weights, key=lambda action: (0 if flat else -weights[action], action))
    used, state, chosen = 0, inputs, []
    while used < 32:
        for action in actions:
            if used == 32:
                return False, used, chosen
            outputs = a.evaluate_action(history, action, state, receipts)
            used += 1
            if all(
                len(x) < len(y) and y == goal[: len(y)]
                for x, y, goal in zip(state, outputs, goals, strict=True)
            ):
                chosen.append(action)
                state = outputs
                if canonical(state) == canonical(goals):
                    return True, used, chosen
                break
        else:
            break
    return False, used, chosen


def test_compounding_at_32_real_guest_evaluations(journal, tmp_path, monkeypatch):
    from core.self_dev import skill_abstraction_reactor as a
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal

    # One procedurally generated family. Every action is useful on some tasks.
    # Take equally spaced ranks across the full flat catalog, including the front.
    def advance(state, salt):
        return state + [(state[-1] * 1664525 + 1013904223 + salt) % 4294967296]

    salts = {}
    for i in range(13):
        name = f"op{i:02d}"
        source = f"def run(state): return state + [(state[-1]*1664525+1013904223+{i})%4294967296]"
        version = verify(name, source, [([1], advance([1], i))])
        salts[name, version] = i
    alphabet = tuple(salts)[1::5]
    training = list(product(alphabet, repeat=3))

    def transition(state, step):
        return advance(state, salts[step])

    examples, periodic = defaultdict(list), defaultdict(list)
    apprentice = _apprentice(path, training, transition=transition, observed=examples)

    # Same corpus size and marginal skill frequencies, but repeated transitions
    # instead of the exhaustive (uninformative about order) Cartesian product.
    def cycle(start, depth):
        return tuple(alphabet[(start + j) % len(alphabet)] for j in range(depth))

    cyclic = [cycle(i, 3) for i in range(len(training))]
    second = _apprentice(
        path, cyclic, filename="cyclic.db", transition=transition, observed=periodic
    )
    frozen = {p: sha256(p.read_bytes()).digest() for p in (path, apprentice, second)}
    history = a.detect_repeated_compositions(path, apprentice)
    repeated = a.detect_repeated_compositions(path, second)
    assert a.library_prior_weights(history) == a.library_prior_weights(repeated)
    assert history.programs == tuple(training)
    proposals = a.propose_abstractions(history)
    assert proposals == a.propose_abstractions(a.detect_repeated_compositions(path, apprentice))
    macros = [c for c in proposals if c.kind == "macro_skill"]
    helper = next(c for c in proposals if c.kind == "ast_helper")
    assert len(macros) == 9 and len(helper.rewrites) == len(salts)
    vault = CounterexampleVault(tmp_path / "vault.db")
    vault.record_failure([0])
    vault.record_failure([2**31 - 1])
    guests = []
    real = workshop.workshop_exec

    def measured(root, **kw):
        assert kw["workspace_read_only"] and kw["skill_guest"] and root.is_relative_to(tmp_path)
        result = real(root, **kw)
        guests.append(result.witness.substrate)
        return result

    monkeypatch.setattr(workshop, "workshop_exec", measured)
    receipts = [
        a.verify_abstraction_candidate(history, c, vault, seed=114, examples=examples[c.steps])
        for c in [*macros, helper]
    ]
    verification_calls = len(guests)
    recurring = [
        a.verify_abstraction_candidate(repeated, c, vault, seed=114, examples=periodic[c.steps])
        for c in a.propose_abstractions(repeated)
        if c.steps or c == helper
    ]
    assert {len(r.candidate.steps) for r in recurring} == {0, 2, 3}
    assert sum(r.recorded for r in receipts) == 13 + 15 + 54
    assert sum(r.recorded for r in recurring) == 13 + 15 + 54 + 27
    second_calls = len(guests) - verification_calls
    with pytest.raises(ValueError):
        a.library_prior_weights(repeated, receipts)
    assert all(
        r.is_sealed()
        and r.candidate.delta_mdl < 0
        and r.augmented > 0
        and r.matched == r.recorded + r.augmented
        for r in [*receipts, *recurring]
    )
    weights = a.library_prior_weights(history, receipts)
    assert all(weights[(pin,)] > 0 for pin in salts)
    assert min(weights[(pin,)] for pin in alphabet) > max(
        weights[(p,)] for p in salts if p not in alphabet
    )
    # All rotations at every depth, with both inputs and full programs held out.
    held = [cycle(start, depth) for depth in (4, 5, 6) for start in range(3)]
    assert len(set(held)) == 9 and set(held).isdisjoint(training)
    results = []
    for library, arm, flat_order in [
        (history, [], True),
        (history, [], False),
        (history, receipts, False),
        (repeated, recurring, False),
    ]:
        solves = used = macro_calls = 0
        per_task = []
        for i, program in enumerate(held):
            inputs = [[100 + i], [200 + i]]
            goals = inputs
            for step in program:
                goals = [advance(state, salts[step]) for state in goals]
            before = len(guests)
            ok, calls, chosen = _search(library, arm, inputs, goals, flat=flat_order)
            assert len(guests) - before == calls <= 32
            if ok:
                assert tuple(p for action in chosen for p in action) == program
                macro_calls += sum(len(action) > 1 for action in chosen)
            solves += ok
            used += calls
            per_task.append((ok, calls))
        results.append((solves, used, macro_calls, per_task))
    flat, prior, uniform, structured = results
    print(
        "search",
        results,
        "verification_guests",
        (verification_calls, second_calls),
        "receipts (DL bytes, recorded, augmented, matched)",
        [
            [(r.candidate.delta_mdl, r.recorded, r.augmented, r.matched) for r in group]
            for group in (receipts, recurring)
        ],
    )
    for compressed in (uniform, structured):
        assert compressed[0] >= 2 * flat[0] > 0 and compressed[2] > 0
        assert compressed[1] / compressed[0] < flat[1] / flat[0]
    assert structured[0] >= prior[0] and structured[1] < prior[1]
    assert set(guests) == {"workshop_bwrap"}
    assert all(sha256(p.read_bytes()).digest() == h for p, h in frozen.items())


def test_cached_results_are_not_new_executions(journal):
    from core.self_dev import skill_abstraction_reactor as a

    path, verify = journal
    verify("leaf", "def run(x): return x + [2]", [([], [2])])
    verify(
        "cached",
        """from skills.leaf import run as f
def run(x):
    value = f(f(x))
    return [value, value, value, value]""",
        [([], [[2, 2]] * 4)],
        {"leaf": 1},
    )
    history = a.detect_repeated_compositions(path)
    assert history.programs == ((("leaf", 1), ("leaf", 1)),)
    assert not history.candidates


def test_slice_direction_is_part_of_the_pattern(journal):
    from core.self_dev import skill_abstraction_reactor as a

    path, verify = journal
    verify("head", "def run(x): return x[:1] + x", [([1, 2], [1, 1, 2])])
    verify("tail", "def run(x): return x[1:] + x", [([1, 2], [2, 1, 2])])
    assert not a.detect_repeated_compositions(path).candidates


def test_verify_full_callers_not_just_constituents(journal, tmp_path):
    from core.self_dev import skill_abstraction_reactor as a
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal
    # The constituent is exact on [1]. Its result on [] is a tuple. A macro
    # round-trips it through JSON. Native callers inspect its Python type.
    verify("left", "def run(x): return x if x else ()", [([1], [1])])
    verify("right", "def run(x): return isinstance(x, tuple)", [([1], False)])
    for i in range(4):
        code = """from skills.left import run as a
from skills.right import run as b
def run(x):
    y = a(x)
    return b(y)
"""
        verify(f"wrapper{i}", code, [([], True)], {"left": 1, "right": 1})
    history = a.detect_repeated_compositions(path)
    (macro,) = a.propose_abstractions(history)
    assert macro.uses == 4
    with pytest.raises(ValueError, match="equivalence"):
        a.verify_abstraction_candidate(history, macro, CounterexampleVault(tmp_path / "vault"))


def test_substituted_case_rejected(journal, tmp_path, monkeypatch):
    from core.self_dev import skill_abstraction_reactor as a
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal
    verify("leaf", "def run(x): return x", [([], [])])
    pair = (("leaf", 1),) * 2
    apprentice = _apprentice(path, [pair] * 4)
    history = a.detect_repeated_compositions(path, apprentice)
    (macro,) = a.propose_abstractions(history)
    vault = CounterexampleVault(tmp_path / "vault")
    with monkeypatch.context() as patch:
        patch.setattr(vault, "augment_stress_cases", lambda *_: [[1]])
        with pytest.raises(ValueError, match="recorded"):
            a.verify_abstraction_candidate(history, macro, vault)


def test_malformed_stage_rejected(journal):
    from core.self_dev import skill_abstraction_reactor as a

    path, verify = journal
    verify("leaf", "def run(x): return x", [([], [])])
    apprentice = _apprentice(path, [(("leaf", 1),) * 2] * 4)
    with closing(sqlite3.connect(apprentice)) as db, db:
        db.execute("UPDATE runs SET witness=json_set(witness,'$.stages[0].timed_out',1) WHERE id=1")
    with pytest.raises(ValueError):
        a.detect_repeated_compositions(path, apprentice)


def test_vault_rechecks_target_on_append(tmp_path):
    from core.self_dev.counterexample_vault import CounterexampleVault

    path = tmp_path / "vault.db"
    vault = CounterexampleVault(path)
    other = tmp_path / "other.db"
    CounterexampleVault(other)
    before = other.read_bytes()
    path.rename(tmp_path / "initial.db")
    path.symlink_to(other)
    with pytest.raises(ValueError):
        vault.record_failure(0)
    assert other.read_bytes() == before


def test_reassignment_does_not_join_unrelated_calls(journal):
    from core.self_dev import skill_abstraction_reactor as a

    path, verify = journal
    verify("leaf", "def run(x): return x+1", [(1, 2)])
    imports = "from skills.leaf import run as f\ndef run(x):\n"
    verify("unrelated", imports + "    y=f(x)\n    y=x\n    return f(y)", [(1, 2)], {"leaf": 1})
    assert not a.detect_repeated_compositions(path).programs
    verify("linked", imports + "    x=f(x)\n    x=f(x)\n    return x", [(1, 3)], {"leaf": 1})
    assert a.detect_repeated_compositions(path).programs == ((("leaf", 1), ("leaf", 1)),)


def test_exceptions_cannot_match_each_other(journal, tmp_path):
    from core.self_dev import skill_abstraction_reactor as a
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal
    verify("leaf", "def run(x): return [x[0]]", [([1], [1])])
    apprentice = _apprentice(path, [(("leaf", 1),) * 2] * 4)
    history = a.detect_repeated_compositions(path, apprentice)
    (candidate,) = a.propose_abstractions(history)
    vault = CounterexampleVault(tmp_path / "vault")
    vault.record_failure([])
    with pytest.raises(ValueError, match="guest"):
        a.verify_abstraction_candidate(history, candidate, vault)


def test_text_call_patterns_preserve_attribute_names(journal, tmp_path):
    from core.self_dev import skill_abstraction_reactor as a
    from core.self_dev.counterexample_vault import CounterexampleVault

    path, verify = journal
    for i, sep in enumerate(",-|;"):
        code = f"def run(s): return s.strip().casefold().replace({sep!r}, ' ').split()"
        verify(f"text{i}", code, [(f" A{sep}B ", ["a", "b"])])
    verify(
        "other",
        "def run(s): return s.strip().upper().replace(',', ' ').split()",
        [("a,b", ["A", "B"])],
    )
    history = a.detect_repeated_compositions(path)
    helper = a.propose_abstractions(history)[0]
    assert helper.kind == "ast_helper" and helper.uses == 4
    assert ".casefold()" in helper.helper
    vault = CounterexampleVault(tmp_path / "vault")
    vault.record_failure("Ω")
    receipt = a.verify_abstraction_candidate(history, helper, vault)
    assert receipt.matched == 8 and receipt.recorded == 4


def test_overwritten_temporaries_and_shadowed_imports_do_not_teach(journal):
    from core.self_dev import skill_abstraction_reactor as a

    path, verify = journal
    verify("leaf", "def run(x): return x+1", [(1, 2)])
    imports = "from skills.leaf import run as f\ndef run(x):\n"
    verify(
        "stored",
        imports + "    y=f(x)\n    saved=y\n    y=x\n    return f(y)",
        [(1, 2)],
        {"leaf": 1},
    )
    verify("shadow", imports + "    f=abs\n    return f(f(x))", [(-3, 3)], {"leaf": 1})
    assert not a.detect_repeated_compositions(path).programs
