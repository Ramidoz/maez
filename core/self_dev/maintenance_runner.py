"""Offline, proposal-only provider repairs (Decisions 40–41, ADRs 0045–0046).

The host selects a committed provider and a committed single-assert regression.
The only patch input is replacement text for that provider. No command, patch
application, promotion, approval or service interface is accepted. Scratch
stores are explicit. The durable proposal carries the replay material inline.
"""
from __future__ import annotations

import ast
import base64
from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from difflib import unified_diff
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import uuid

from core.actions.inspection_scope import InspectionScope
from core.actions.os_witness import is_sealed_process_witness
from core.policies import maintenance_proposals as mp, sandbox_witnesses as sw
from core.self_dev import workshop_runtime, workshop_scope

_KIND = sw.SandboxWitnessKind.WORKTREE_RED_TEST
_ANCHOR = sw.StalenessAnchorKind
_LIMIT = 128 * 1024
_REF = "data:application/json;base64,"
_NARRATIVE = ("diagnosis", "alternatives", "rationale", "predicted_effect", "rollback")
# No pytest plugins, conftests or imported project harness. Only the same
# committed test, using the same system Python inside each disposable guest.
_DRIVER = """import json, os, runpy, sys, traceback
readonly = bool(os.statvfs('/workspace').f_flag & os.ST_RDONLY)
print(json.dumps([sys.version.split()[0], sorted(os.environ), readonly]))
sys.path.insert(0, '/workspace')
path, name = sys.argv[1:]
test = runpy.run_path(path)[name]
try:
    test()
except AssertionError as exc:
    frame = traceback.extract_tb(exc.__traceback__)[-1]
    if frame.filename != path or frame.name != name:
        raise
    print(json.dumps([name, 'AssertionError', frame.lineno]))
    sys.exit(1)
print(json.dumps([name, '', 0]))
"""


@dataclass(frozen=True)
class WitnessEvidence:
    record: sw.SandboxWitnessRecord
    bundle: sw.WitnessArtifactBundle
    store: sw.SandboxWitnesses
    proposals: mp.MaintenanceProposals
    identities: tuple


def _sha(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _paths(target, test):
    if (not re.fullmatch(r"core/search/[a-z][a-z0-9_]{0,60}_client\.py", target)
            or re.search(r"secret|credential|config|soul|token|password", target)):
        raise ValueError("target outside provider repair scope")
    if test != "tests/test_" + Path(target).name:
        raise ValueError("only the matching committed regression test is admissible")


def _git(root, *args, data=b''):
    return subprocess.run(
        ["/usr/bin/git", "--no-optional-locks", "--no-replace-objects", "-C", str(root), *args],
        check=True, capture_output=True, timeout=5, input=data,
        env={"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_LAZY_FETCH": "1"},
    ).stdout.decode().strip()


def _snapshot(root, target, test):
    _paths(target, test)
    root = Path(root)
    scope = InspectionScope([root / "core/search", root / "tests"], max_bytes=_LIMIT)
    if (root / ".git").is_symlink() or _git(root, "rev-parse", "--show-toplevel") != str(root):
        raise ValueError("expected an exact checkout root")
    commit = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    texts = {path: scope.read_text(root / path) for path in (target, test)}
    for path, source in texts.items():
        if _git(root, "ls-tree", commit, "--", path).split(" ", 1)[0] != "100644":
            raise ValueError("missing or non-regular committed source")
        # Compare Git blobs without attributes, filters or workspace writes.
        blob = _git(root, "rev-parse", "--verify", f"{commit}:{path}")
        identity = _git(root, "hash-object", "--stdin", data=source.encode())
        if identity != blob:
            raise ValueError("stale base: file differs from frozen commit")
    return commit, texts


def _case(source, target, base, candidate):
    """A test calls one response decoder with literal input and compares literal output."""
    match ast.parse(source.encode()).body:
        case [ast.ImportFrom(module=module, names=[ast.alias(name=fn, asname=None)], level=0),
              ast.FunctionDef(name=name, decorator_list=[], body=[ast.Assert(
                  test=ast.Compare(left=ast.Call(func=ast.Name(id=callee), args=[argument], keywords=[]),
                                   ops=[ast.Eq()], comparators=[expected]), msg=None) as assertion])]:
            if module != target[:-3].replace("/", ".") or fn != callee or not name.startswith("test_"):
                raise ValueError("regression must target this provider")
            payload = ast.literal_eval(argument)
            wanted = ast.literal_eval(expected)
        case _:
            raise ValueError("expected a single provider equality assertion")

    # The only permitted edit adds a secondary response field lookup in
    # place of an empty list default. All other bytes must be identical.
    def mapping(node, param):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=obj), attr="get"),
                          args=[ast.Constant(value=key), default], keywords=[]):
                if obj == param and type(key) is str and key.isidentifier():
                    return key, default
        raise ValueError("expected a mapping field lookup")

    def decoder(text):
        tree = ast.parse(text.encode())
        match tree.body:
            case [ast.FunctionDef(name=func, args=args, decorator_list=[], body=[ast.Return(value=expr)])]:
                if func == fn and len(args.args) == 1 and not args.defaults:
                    return args.args[0].arg, expr
        raise ValueError("only a standalone response decoder is admissible")

    param, expr = decoder(base)
    key, default = mapping(expr, param)
    _, candidate_expr = decoder(candidate)
    primary, extra = mapping(candidate_expr, param)
    fallback, empty = mapping(extra, param)
    if (primary != key or fallback == key or not isinstance(default, ast.List) or default.elts
            or ast.dump(default) != ast.dump(empty) or not isinstance(payload, dict)
            or key in payload or not isinstance(wanted, list) or not wanted or payload.get(fallback) != wanted):
        raise ValueError("regression must demonstrate the alternate nonempty response list")
    start = sum(len(line) for line in base.encode().splitlines(True)[:default.lineno-1]) + default.col_offset
    original = ast.get_source_segment(base, default)
    replacement = ast.get_source_segment(candidate, extra)
    if (not original or not replacement or not replacement.isprintable()
            or base.encode()[:start] + replacement.encode() + base.encode()[start+len(original.encode()):]
            != candidate.encode()):
        raise ValueError("unrelated edits outside the decoder fallback")
    return name, assertion.lineno, sw._digest_json([module, fn, name, ast.dump(assertion)])


def _plan(commit, texts, target, test, candidate, notes):
    if (type(candidate) is not str or len(candidate.encode()) > _LIMIT
            or not candidate.endswith("\n") or not texts[target].endswith("\n")):
        raise ValueError("expected bounded newline-terminated provider source")
    if any(type(notes[k]) is not str or not notes[k].strip() or len(notes[k]) > 2048 for k in _NARRATIVE):
        raise ValueError("bounded proposal narrative required")
    name, line, reason = _case(texts[test], target, texts[target], candidate)
    diff = "".join(unified_diff(texts[target].splitlines(True), candidate.splitlines(True),
                                fromfile="a/" + target, tofile="b/" + target))
    hashes = {k: _sha(v) for k, v in texts.items()}
    argv = ["/usr/bin/python3", "-I", "-S", "-B", "-c", _DRIVER, test, name]
    return dict(**notes, target=target, test=test, candidate=candidate, diff=diff,
                affected_resources=[target], base_commit=commit, base_hashes=hashes,
                source_hashes={**hashes, "candidate/" + target: _sha(candidate)},
                command_argv=argv, runner_version="workshop-provider-v1/" + sys.version.split()[0],
                env_allowlist=sorted(["HOME", "LANG", "MKL_NUM_THREADS", "OMP_NUM_THREADS",
                                      "OPENBLAS_NUM_THREADS", "PATH", "PWD", "PYTHONNOUSERSITE", "TMPDIR",
                                      "VIRTUAL_ENV"]),
                predicted_transition=["failed_red", "passed"],
                isolation="workshop_bwrap", fallback=False, assertion_extractor="python-ast-v1",
                test_id=f"{test}::{name}", line=line, assertion_reason_digest=reason)


def _projection(plan, phase, failure, line):
    return dict(test_id=phase + ":" + plan["test_id"], verdict="failed_red" if failure else "passed",
                assertion_reason_digest=plan["assertion_reason_digest"], failure_class=failure,
                normalized_failure_location=f"{plan['test']}:{line}" if failure else "")


def _prediction(plan):
    expected = [_projection(plan, "base", "AssertionError", plan["line"]),
                _projection(plan, "candidate", "", 0)]
    return sw._observed_effect_digest(_KIND, dict(plan, test_results=expected))


def _execute(plan, texts):
    results = []
    for phase in ("base", "candidate"):
        # Separate directories: the guest never sees the immutable host bytes,
        # the other run, the proposal store or the witness database.
        files = texts.copy()
        if phase == "candidate":
            files[plan["target"]] = plan["candidate"]
        with TemporaryDirectory(prefix="maez-provider-", dir="/tmp") as tmp, ExitStack() as cleanup:
            workspace = Path(tmp) / "workspace"
            for path, text in files.items():
                dest = workspace / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(text.encode())
            workshop_scope.track_disposable_pool(cleanup.callback, workspace)
            result = workshop_runtime.workshop_exec(workspace, argv=plan["command_argv"],
                                                    workspace_read_only=phase == "base",
                                                    timeout_s=10, quota_bytes=2**20, quota_files=32)
            channel = result.witness
            if (result.cancelled or result.timed_out or result.truncated
                    or not is_sealed_process_witness(channel) or channel.substrate != "workshop_bwrap"
                    or channel.timed_out or channel.stderr or channel.returncode not in (0, 1)):
                raise ValueError("bwrap execution failed or incomplete")
            # Never read back a guest-created path without descriptor checks.
            scope = InspectionScope([workspace], max_bytes=_LIMIT)
            if any(scope.read_text(workspace / p) != value for p, value in files.items()):
                raise ValueError("source changed inside guest")
            expected = [plan["command_argv"][-1], "AssertionError", plan["line"]] if phase == "base" else [
                plan["command_argv"][-1], "", 0]
            environment, trace = channel.stdout.splitlines()
            version, names, readonly = json.loads(environment)
            if readonly is not (phase == "base"):
                raise ValueError("unexpected guest mount mode")
            if version != sys.version.split()[0] or not set(names) <= set(plan["env_allowlist"]):
                raise ValueError("unexpected guest runtime")
            observed = json.loads(trace)
            if channel.returncode != int(phase == "base") or observed != expected:
                raise ValueError("expected RED at the committed assertion followed by GREEN")
            results.append(dict(_projection(plan, phase, observed[1], observed[2]),
                                workspace_read_only=readonly, returncode=channel.returncode,
                                stdout_sha256=_sha(channel.stdout),
                                stderr_sha256=_sha(channel.stderr)))
    return results


def _anchors(plan, proposal_id, witness_id):
    return (
        sw.StalenessAnchor(_ANCHOR.COMMIT_HASH, "HEAD", plan["base_commit"]),
        sw.StalenessAnchor(_ANCHOR.DB_CURSOR, "sandbox_witnesses:" + proposal_id, f"1:{witness_id}"),
        sw.StalenessAnchor(_ANCHOR.FILE_HASH_SET, "provider_and_regression",
                            sw._digest_json(plan["base_hashes"])),
    )


def _bundle(artifacts, prediction, now, anchors):
    return sw.WitnessArtifactBundle(
        witness_kind=_KIND, artifacts=artifacts, predicted_effect_digest=prediction, captured_utc=now,
        staleness_anchors=anchors, narrative_fields=tuple(artifacts[k] for k in _NARRATIVE),
        external_llm_tainted=True,  # scan every narrative, regardless of claimed provenance
    )


def _proposal(record, artifacts):
    now = record.captured_utc
    raw = json.dumps(artifacts, sort_keys=True, separators=(",", ":")).encode()
    return mp.MaintenanceProposal(
        bond_id=record.bond_id, proposal_id=record.proposal_id, emitted_utc=now,
        scope_class=mp.ProposalScopeClass.BEHAVIORAL_FIX, status=mp.ProposalStatus.PROPOSED,
        diagnosis_digest=sw._digest_json(artifacts["diagnosis"]), predicted_effect=artifacts["predicted_effect"],
        proposed_patch_ref=_REF + base64.b64encode(raw).decode("ascii"),
        evidence_refs=(mp.EvidenceRef("provider_regression", record.artifact_digest, now),
                       mp.EvidenceRef("red_green", record.observed_effect_digest, now)),
        sandbox_witness=None, ratified_utc=None, decline_reason_digest=None,
        witness_status=sw.WitnessStatus.WITNESSED,
    )


def _identity(store, root=None):
    path = store.db_path
    st = path.stat()
    if (not path.is_relative_to("/tmp") or path.resolve() != path or st.st_nlink != 1
            or (root is not None and path.is_relative_to(root))):
        raise ValueError("explicit isolated scratch stores required")
    return st.st_dev, st.st_ino


def _current(proposal, proposals, witnesses, identities):
    """Read only existing scratch rows. Never initialize, migrate or recreate a missing database."""
    rows = []
    for store, identity, table, order in (
        (proposals, identities[0], "maintenance_proposals", ""),
        (witnesses, identities[1], "sandbox_witnesses", "ORDER BY generation DESC"),
    ):
        if _identity(store) != identity:
            raise ValueError("scratch store replaced")
        with closing(sqlite3.connect(store.db_path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(f"SELECT * FROM {table} WHERE bond_id=? AND proposal_id=? {order} LIMIT 1",
                             (proposal.bond_id, proposal.proposal_id)).fetchone()
        if row is None:
            raise ValueError("missing durable proof")
        rows.append(row)
    if proposal.status is not mp.ProposalStatus.PROPOSED or mp._row_to_proposal(rows[0]) != proposal:
        raise ValueError("proposal is no longer current")
    return sw._row_to_record(rows[1])


def run_repair(*, root, target, candidate, test, bond_id, diagnosis, alternatives, rationale,
               predicted_effect, rollback, proposals: mp.MaintenanceProposals, witnesses: sw.SandboxWitnesses):
    """Emit only a proposed row and a first witness generation in explicit scratch stores."""
    identities = (_identity(proposals, root), _identity(witnesses, root))
    commit, texts = _snapshot(root, target, test)
    notes = dict(diagnosis=diagnosis, alternatives=alternatives, rationale=rationale,
                 predicted_effect=predicted_effect, rollback=rollback)
    plan = _plan(commit, texts, target, test, candidate, notes)
    prediction = _prediction(plan)
    proposal_id = "provider-" + uuid.uuid4().hex
    witness_id = "witness-" + uuid.uuid4().hex
    anchors = _anchors(plan, proposal_id, witness_id)
    artifacts = dict(plan, test_results=_execute(plan, texts))
    bundle = _bundle(artifacts, prediction, datetime.now(UTC), anchors)
    record = sw.construct_witness_record(bond_id=bond_id, proposal_id=proposal_id, bundle=bundle)
    sw.assert_divergence_acknowledged(record, None)
    if _snapshot(root, target, test) != (commit, texts):
        raise ValueError("stale base during execution")
    if identities != (_identity(proposals, root), _identity(witnesses, root)):
        raise ValueError("scratch store replaced")
    stored = witnesses.append(replace(record, witness_id=witness_id))
    proposal = mp.emit_maintenance_proposal(_proposal(stored, artifacts), store=proposals)
    return proposal, WitnessEvidence(stored, bundle, witnesses, proposals, identities)


def load_evidence(proposal, witnesses, proposals):
    """Reopen the proposal's exact review material without opening a default store."""
    identities = (_identity(proposals), _identity(witnesses))
    record = _current(proposal, proposals, witnesses, identities)
    ref = proposal.proposed_patch_ref
    if not record or not ref.startswith(_REF) or len(ref) > 4 * 1024 * 1024:
        raise ValueError("missing or invalid provider proof")
    artifacts = json.loads(base64.b64decode(ref[len(_REF):], validate=True))
    bundle = _bundle(artifacts, record.predicted_effect_digest, record.captured_utc, record.staleness_anchors)
    return WitnessEvidence(record, bundle, witnesses, proposals, identities)


def verify_promotion_preconditions(proposal, witness, live_root) -> bool:
    """Technical eligibility only. Never a grant. Re-run in fresh guests, then recheck anchors."""
    try:
        record = witness.record
        if (not record.witness_id or record.generation != 1 or
                load_evidence(proposal, witness.store, witness.proposals) != witness):
            return False
        a = witness.bundle.artifacts
        target, test = a["target"], a["test"]
        commit, texts = _snapshot(live_root, target, test)
        plan = _plan(commit, texts, target, test, a["candidate"], {k: a[k] for k in _NARRATIVE})
        anchors = _anchors(plan, proposal.proposal_id, record.witness_id)
        prediction = _prediction(plan)
        if (record.staleness_anchors != anchors or prediction != record.predicted_effect_digest
                or _proposal(record, a) != proposal or sw._digest_json(a) != record.artifact_digest
                or dict(plan, test_results=a["test_results"]) != a):
            return False
        replay = dict(plan, test_results=_execute(plan, texts))
        actual = sw.construct_witness_record(
            bond_id=proposal.bond_id, proposal_id=proposal.proposal_id,
            bundle=_bundle(replay, prediction, record.captured_utc, anchors))
        if replace(actual, witness_id=record.witness_id, generation=1) != record:
            return False
        sw.assert_divergence_acknowledged(record, None)
        latest_commit, latest = _snapshot(live_root, target, test)
        current = _current(proposal, witness.proposals, witness.store, witness.identities)
        values = {_ANCHOR.COMMIT_HASH: latest_commit,
                  _ANCHOR.FILE_HASH_SET: sw._digest_json({p: _sha(v) for p, v in latest.items()}),
                  _ANCHOR.DB_CURSOR: f"{current.generation}:{current.witness_id}"}
        sw.assert_witness_not_stale(record, lambda anchor: values[anchor.anchor_kind])
        return current == record
    except Exception:
        return False
