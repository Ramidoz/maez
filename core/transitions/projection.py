"""Pure replay of transition atoms into one status per root (§5).

project(atoms, live_process_instance) reads no clock, does no I/O, and ignores input
order. Statuses:

  WITNESSED         one frame, one outcome, a stored join the frozen inventory re-admits as 'witnessed'
  ATTEMPT_RESOLVED  same, admitted as 'attempt_outcome' (standing attempt_only: Stage 1 has no admissible
                    mechanical evidence establishing a world consequence. This standing does not assert
                    that no external effect occurred.)
  FRAMED            a frame without an outcome, written by the live process (still in flight)
  UNRESOLVED        a frame without an outcome whose process is not the live one; never
                    inferred as success or failure
  UNFRAMED_OUTCOME  an outcome without a frame (kept; never joined)
  CONFLICT          more than one distinct frame or outcome for a root, or a stored join the
                    inventory does not re-admit, or a frame+outcome pair with no admissible join
"""

from __future__ import annotations

import hashlib

from core.transitions import schema as sc
from core.transitions import witness_inventory as wi

STATUSES = ("WITNESSED", "ATTEMPT_RESOLVED", "FRAMED", "UNRESOLVED", "UNFRAMED_OUTCOME", "CONFLICT")


def project(atoms, live_process_instance: str | None = None) -> dict[str, dict]:
    return _replay(atoms, live_process_instance)[0]


def _replay(atoms, live_process_instance):
    by_id, invalid = {}, set()
    sources = {}
    for a in atoms:
        try:
            aid = sc.atom_id(a)
        except Exception:                        # not even addressable: unrootable, cannot be placed
            continue
        by_id[aid] = a
        try:                                     # replay re-checks every atom; nothing is trusted
            # Non-boundary closed-schema invariants are always enforced up front; an outcome's
            # execution_boundary is checked per-root against the exact frozen inventory referenced
            # by its join (current V2 by default, historical V1 only for valid V1 joins).
            if isinstance(a, dict) and a.get("kind") == sc.KIND_OUTCOME:
                sc.validate(a, check_boundary=False)
                if a["raised_exception"] is not None and not isinstance(a["raised_exception"], dict):
                    invalid.add(aid)
                # A receipt digest commits to its root. Identical redelivery
                # collapses by atom id, but one source cannot prove two roots.
                src = a["source_sha256"]
                if not isinstance(src, str) or not src:
                    invalid.add(aid)
                else:
                    prior = sources.setdefault(src, aid)
                    if by_id[prior]["execution_root_id"] != a["execution_root_id"]:
                        invalid.update((prior, aid))
            else:
                sc.validate(a)
        except Exception:
            invalid.add(aid)
    slot = {sc.KIND_FRAME: "frames", sc.KIND_OUTCOME: "outcomes", sc.KIND_JOIN: "joins"}
    roots: dict[str, dict] = {}
    for aid in sorted(by_id):
        a = by_id[aid]
        r = roots.setdefault(str(a.get("execution_root_id")), {"frames": [], "outcomes": [], "joins": [], "other": []})
        r[slot.get(a.get("kind"), "other")].append(aid)
    out = {}
    for root in sorted(roots):
        r = roots[root]
        f, o, j = r["frames"], r["outcomes"], r["joins"]
        status, reasons = None, []
        if any(x in invalid for x in f + o + j + r["other"]) or r["other"]:
            reasons.append("an atom fails the closed schema (e.g. phase or boundary)")
        for jid in j:
            jn = by_id[jid]
            if any(not isinstance(jn.get(k), str) or jn[k] not in by_id for k in ("frame_atom_id", "outcome_atom_id")):
                reasons.append("join references an absent atom")
        if len(f) > 1:
            reasons.append("more than one decision frame for this root")
        if len(o) > 1:
            reasons.append("more than one distinct outcome for this root")
        is_v1_joined = (
            not reasons
            and len(f) == 1
            and len(o) == 1
            and len(j) == 1
            and str(by_id[j[0]].get("witness_inventory_sha256") or "") == wi.INVENTORY_V1_SHA256
        )
        if not is_v1_joined:
            for oid in o:
                if oid not in invalid:
                    oc = by_id[oid]
                    if oc.get("execution_boundary") != sc.execution_boundary(oc):
                        reasons.append("an atom fails the closed schema (e.g. phase or boundary)")
                        break
        if not reasons and f and o:
            frame, outcome = by_id[f[0]], by_id[o[0]]
            stored = [by_id[x] for x in j]
            if len(stored) != 1:
                rule, join_class = wi.admit(frame, outcome)
                if rule is None:
                    reasons.append(f"outcome not admissible for its frame: {join_class}")
                else:
                    reasons.append("stored join absent or not re-admitted by the frozen inventory")
            else:
                jn = stored[0]
                rule, join_class = wi.admit_for_replay(frame, outcome, str(jn.get("witness_inventory_sha256") or ""))
                if rule is None:
                    reasons.append(f"outcome not admissible for its frame: {join_class}")
                elif (
                    jn["frame_atom_id"] != f[0]
                    or jn["outcome_atom_id"] != o[0]
                    or jn["witness_rule"] != rule
                    or jn["join_class"] != join_class
                    or jn["standing"] != sc.STANDING.get(join_class)
                    or jn["ordering"] != wi.ordering(frame, outcome)
                    or type(jn["recorded_mono_ns"]) is not int
                    or jn["recorded_mono_ns"] < outcome["recorded_mono_ns"]
                    or any(jn[k] != outcome[k] for k in sc.ENVELOPE
                           if k not in ("kind", "recorded_wall_ns", "recorded_mono_ns"))
                ):
                    reasons.append("stored join absent or not re-admitted by the frozen inventory")
                else:
                    status = "WITNESSED" if join_class == sc.JOIN_WITNESSED else "ATTEMPT_RESOLVED"
        elif not reasons and j:
            reasons.append("join without both a frame and an outcome")
        elif not reasons and f:
            status = "FRAMED" if by_id[f[0]]["process_instance"] == live_process_instance else "UNRESOLVED"
        elif not reasons and o:
            status = "UNFRAMED_OUTCOME"
        if reasons:
            status = "CONFLICT"
        out[root] = {"status": status, "frames": f, "outcomes": o, "joins": j, "reasons": sorted(set(reasons))}
    return out, by_id


def projection_sha256(projection: dict) -> str:
    return hashlib.sha256(sc.canonical(projection)).hexdigest()


def joins_of_class(atoms, join_class: str) -> list[dict]:
    """Class-explicit read API: there is no reader that returns classes mixed (I4). Only
    joins that replay re-admits are returned: a join whose root projects to CONFLICT (or
    a forged/unadmitted join) is never handed out with its standing."""
    if join_class not in sc.STANDING:
        raise ValueError("a join class is required")
    want = {sc.JOIN_WITNESSED: "WITNESSED", sc.JOIN_ATTEMPT: "ATTEMPT_RESOLVED"}.get(join_class)
    if want is None:
        return []
    roots, by_id = _replay(atoms, None)
    out = []
    for r in roots.values():
        if r["status"] == want:
            out += [by_id[j] for j in r["joins"] if by_id[j]["join_class"] == join_class]
    return sorted(out, key=sc.atom_id)
