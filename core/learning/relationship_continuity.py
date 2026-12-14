"""Optional source-linked conditional claims over typed native observations.

Lineage: acquired_relation_continuity_dev_001 (27470812...) -> firsthand_relationship_learning_bridge_dev_001
(90dfe951...) -> dev002 (bfb78c16...) -> dev003 (this file), revised after the independent dev002 review
(firsthand_relationship_learning_bridge_dev_002_review_001/REVIEW.md, 824c44e0...).

Semantics:
- Only OBSERVED values enter a case. Unread, unavailable, unsettled or "unknown" values are absent.
- A comparison is made only on a present value of a comparable type. Absent -> "unobserved"; present but of a
  type the condition cannot compare -> "incompatible". Neither is agreement, disagreement or a learned value.
- eq/ne compare symbols or numbers; lt/le/gt/ge compare numbers. The AUTHOR chooses any constant; nothing here
  encodes a band, threshold or meaning for any field.
- Linux samples carry a native execution root in their source kind. The own-operation text has only a weak,
  text-derived key (preparation second + attempt ordinal). Matching weak keys are treated conservatively as
  the SAME (or unresolved) occurrence, so re-renders of one attempt are never fresh evidence; distinct attempts
  that happen to share a key are suppressed too (a stated limitation, not cured).
- Every function here is total over untrusted JSON-shaped input: invalid input yields refusal (authored),
  skip-and-count (saved rows) or None (cases), never an escaping exception.
Trusted-writer boundary: saved rows come from the notebook journal written by this process's own admission.
Claims keep the support source ID, its content hash and lineage, not a full copy of the support sample, so a
cold evaluation relies on that prior trusted admission and cannot recompute the original support. Nothing here
claims protection against a deliberate journal rewrite by an authorized writer.
The module only stores and applies claims an author chose to write. It induces nothing, authors nothing,
retains nothing by itself, and grants no instruction, action or authority.
"""
import json
import math
import re

from core.learning.public_publisher.vendor.journal import digest

SYMBOL = re.compile(r"[a-zA-Z0-9_.-]{1,64}")
SHA256 = re.compile(r"[a-f0-9]{64}")
ROOT32 = re.compile(r"[a-f0-9]{32}")
WEAK_KEY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z#[0-9]{1,6}")
NATIVE = "native_report_current"
NATIVE_ID, WEAK_ID = "native_execution_root", "text_derived_weak"
STANDING = "historical_hypothesis_no_instruction_or_authority"
REPLACING = {"supersedes", "contradicts"}
RELATIONS = {"qualifies", "narrows", "supersedes", "contradicts", "other"}
OPS = frozenset({"eq", "ne", "lt", "le", "gt", "ge"})
ORDER_OPS = frozenset({"lt", "le", "gt", "ge"})
INT_BOUND = 2 ** 64
MAX_CONDITIONS = 4
MAX_FIELDS = 48
LINUX_PREFIX = "linux_kernel_sample_"
OWN_KIND = "own_program_operation"
GUIDE = (
    'Optional retain/revise field relationship: {"when":[{"field":f,"op":op,"value":v}],'
    '"expect":{"field":f,"op":op,"value":v}}. op: eq ne lt le gt ge (lt/le/gt/ge numbers only). '
    "Cite the case source. A field missing from the case was not observed. The claim stays provisional."
)
CLAIM_KEYS = frozenset({"when", "expect", "context", "support_kind", "support_occurrence", "support_identity",
                        "support_source", "support_source_sha256"})


def symbol(value):
    return type(value) is str and SYMBOL.fullmatch(value) is not None


def number(value):
    # Bound ints BEFORE any float conversion; bool is excluded by exact type.
    if type(value) is int:
        return -INT_BOUND <= value <= INT_BOUND
    if type(value) is float:
        return math.isfinite(value) and -INT_BOUND <= value <= INT_BOUND
    return False


def observed_value(value):
    return symbol(value) or number(value)


def hexdigest(value):
    return type(value) is str and SHA256.fullmatch(value) is not None


# ---------------- readers: one delivered NATIVE source -> observed fields only ----------------
_OWN = re.compile(
    r"Own program measurement \(this running process, in-process monotonic clock; not a host or outside report\)\. "
    r"Measured interval: notebook offer prepared for an ambient reasoning request until that request settled\. "
    r"Counted cycles are only those that reached reasoning composition\. "
    r"Latest measured cycle: (?:(?P<previous>the previous composed reasoning cycle)|an earlier composed reasoning "
    r"cycle; the (?P<later>[0-9]{1,9}) composed reasoning cycle\(s\) after it had no measured attempt)\. "
    r"Its last attempt was prepared (?P<age>[0-9]{1,12}\.[0-9]) s before this cycle's measurement step "
    r"\((?P<utc>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z)\)\."
    r"(?: Attempts before attempt [0-9]{1,6} in that cycle are not retained\.)?"
    r"(?P<attempts>(?: Attempt [0-9]{1,6}: [^.]*\.)+)"
    r" This cycle's request is not yet measured\.")
_ATTEMPT = re.compile(
    r" Attempt (?P<n>[0-9]{1,6}): (?:settled after (?P<ms>[0-9]{1,15}) ms; terminal (?P<terminal>confirmed|unconfirmed); "
    r"notebook result (?P<notebook>[a-z_]{1,64})|no settlement recorded \(outcome unknown\); a daemon retry, if any, "
    r"does not pass the notebook and is not measured)\.")


def own_operation_case(kind, text):
    match = _OWN.fullmatch(text) if kind == OWN_KIND and len(text) <= 4096 else None
    if match is None:
        return None
    attempts = list(_ATTEMPT.finditer(match["attempts"]))
    if not attempts or "".join(item.group(0) for item in attempts) != match["attempts"]:
        return None
    last = attempts[-1]
    fields = {"measured_cycle": "previous" if match["previous"] else "earlier",
              "later_unmeasured_cycles": 0 if match["previous"] else int(match["later"]),
              "attempts_in_cycle": len(attempts), "last_attempt_age_s": float(match["age"])}
    if last["ms"] is not None:     # settled: observed; unsettled leaves these ABSENT
        fields.update(elapsed_ms=int(last["ms"]), terminal=last["terminal"], notebook_result=last["notebook"])
    return {"context": "ambient_reasoning_request", "occurrence": f"{match['utc']}#{last['n']}",
            "identity": WEAK_ID, "fields": fields}


def linux_sample_case(kind, text):
    root = kind[len(LINUX_PREFIX):] if kind.startswith(LINUX_PREFIX) else ""
    if ROOT32.fullmatch(root) is None or len(text) > 800:
        return None
    row = json.loads(text)
    if (type(row) is not dict or row.get("schema") != "maez.linux_system_sample.v1"
            or row.get("origin") != "local_daemon_procfs_view" or not symbol(row.get("target"))
            or row.get("status") not in ("observed", "partial") or type(row.get("values")) is not dict):
        return None
    fields = {"target": row["target"], "status": row["status"]}
    if symbol(row.get("coverage")):
        fields["coverage"] = row["coverage"]
    orders = {"ticks": row.get("tick_order")} if row["target"] == "cpu" else {}
    if row["target"].endswith("_pressure"):
        orders = {name: row.get("row_order") for name in row["values"] if type(name) is str}
    for name, value in sorted(row["values"].items()):
        if not symbol(name) or value is None:
            continue                                   # unread field: absent, not "unknown"
        if number(value):
            fields["values." + name] = value
        elif type(value) is list:
            labels = orders.get(name)
            if not (type(labels) is list and len(labels) == len(value) and all(symbol(x) for x in labels)):
                labels = [str(i) for i in range(len(value))]
            for label, item in zip(labels, value):
                if number(item):
                    fields["values." + name + "." + label] = item
    return {"context": "linux_system_sample." + row["target"], "occurrence": root,
            "identity": NATIVE_ID, "fields": fields}


def _reader(kind):
    if kind == OWN_KIND:
        return own_operation_case
    if type(kind) is str and kind.startswith(LINUX_PREFIX):
        return linux_sample_case
    return None


def _identity_for(kind, occurrence):
    """The only identity/occurrence pairing a supported kind can have; None if inconsistent."""
    if kind == OWN_KIND:
        return WEAK_ID if type(occurrence) is str and WEAK_KEY.fullmatch(occurrence) else None
    if type(kind) is str and kind.startswith(LINUX_PREFIX):
        root = kind[len(LINUX_PREFIX):]
        return NATIVE_ID if ROOT32.fullmatch(root) and occurrence == root else None
    return None


def valid_case(case):
    return (type(case) is dict and set(case) == {"context", "occurrence", "identity", "fields"}
            and symbol(case["context"]) and type(case["occurrence"]) is str and 0 < len(case["occurrence"]) <= 64
            and case["identity"] in (NATIVE_ID, WEAK_ID)
            and type(case["fields"]) is dict and 1 <= len(case["fields"]) <= MAX_FIELDS
            and all(symbol(k) and observed_value(v) for k, v in case["fields"].items()))


def case_from_source(kind, text, attribution):
    """A typed case from one delivered NATIVE current source, or None. Never from external reports."""
    try:
        reader = _reader(kind)
        if attribution != NATIVE or reader is None or type(text) is not str:
            return None
        case = reader(kind, text)
        if not valid_case(case) or _identity_for(kind, case["occurrence"]) != case["identity"]:
            return None
        return dict(case, kind=kind)
    except Exception:
        return None


# ---------------- claims ----------------
def _condition(value):
    return (type(value) is dict and set(value) == {"field", "op", "value"} and symbol(value["field"])
            and type(value["op"]) is str and value["op"] in OPS and observed_value(value["value"])
            and (value["op"] not in ORDER_OPS or number(value["value"])))


def valid_rule(rule):
    try:
        if not (type(rule) is dict and set(rule) == {"when", "expect"} and type(rule["when"]) is list
                and 1 <= len(rule["when"]) <= MAX_CONDITIONS and all(_condition(c) for c in rule["when"])
                and _condition(rule["expect"])):
            return False
        names = [c["field"] for c in rule["when"]]
        return len(set(names)) == len(names) and rule["expect"]["field"] not in names
    except Exception:
        return False


def compare(condition, fields):
    """("observed", bool) | ("unobserved", None) | ("incompatible", None). Caller passes a valid condition."""
    if condition["field"] not in fields:
        return "unobserved", None
    left, op, right = fields[condition["field"]], condition["op"], condition["value"]
    if number(left) and number(right):
        return "observed", {"eq": left == right, "ne": left != right, "lt": left < right,
                            "le": left <= right, "gt": left > right, "ge": left >= right}[op]
    if symbol(left) and symbol(right) and op in ("eq", "ne"):
        return "observed", (left == right) if op == "eq" else (left != right)
    return "incompatible", None


def holds(condition, fields):
    return compare(condition, fields)[1]


def applies(rule, case):
    """("applies", bool) | ("unobserved", None) | ("incompatible", None) over all conditions."""
    states = [compare(c, case["fields"]) for c in rule["when"]]
    if any(state == "incompatible" for state, _ in states):
        return "incompatible", None
    if any(state == "unobserved" for state, _ in states):
        return "unobserved", None
    return "applies", all(value for _, value in states)


def supported_claim(rule, case, source, source_sha256):
    """Admit an author's rule only if the cited case OBSERVES every condition and the expected relation.

    Raises ValueError only; never another exception type."""
    try:
        if not valid_rule(rule) or not valid_case({k: case[k] for k in ("context", "occurrence", "identity", "fields")}):
            raise ValueError("RELATIONSHIP_INVALID")
        state, value = applies(rule, case)
        if state != "applies" or value is not True:
            raise ValueError("RELATIONSHIP_CURRENT_REPORT_MISMATCH" if state == "applies"
                             else "RELATIONSHIP_CONDITION_" + state.upper())
        state, value = compare(rule["expect"], case["fields"])
        if state != "observed":
            raise ValueError("RELATIONSHIP_OUTCOME_" + state.upper())
        if value is not True:
            raise ValueError("RELATIONSHIP_CURRENT_REPORT_MISMATCH")
        if not (hexdigest(source) and hexdigest(source_sha256)):
            raise ValueError("RELATIONSHIP_SOURCE")
        return {"when": rule["when"], "expect": rule["expect"], "context": case["context"],
                "support_kind": case["kind"], "support_occurrence": case["occurrence"],
                "support_identity": case["identity"], "support_source": source,
                "support_source_sha256": source_sha256}
    except ValueError:
        raise
    except Exception:
        raise ValueError("RELATIONSHIP_INVALID") from None


def valid_saved_claim(claim, lineage):
    """Total. Joins kind-specific identity, root/kind, source-ID derivation and lineage; False on anything else."""
    try:
        if (type(claim) is not dict or set(claim) != CLAIM_KEYS
                or not valid_rule({"when": claim["when"], "expect": claim["expect"]})
                or not symbol(claim["context"]) or _reader(claim["support_kind"]) is None):
            return False
        identity = _identity_for(claim["support_kind"], claim["support_occurrence"])
        if identity is None or identity != claim["support_identity"]:
            return False                                # None marks an unrecognized pairing, never a match
        source, content = claim["support_source"], claim["support_source_sha256"]
        if not (hexdigest(source) and hexdigest(content)):
            return False
        if digest({"kind": claim["support_kind"], "content": content}) != source:
            return False                                # same derivation as ordinary_experience.source_id
        if type(lineage) not in (list, tuple):
            return False
        return any(type(row) is dict and row.get("id") == source and row.get("sha256") == row.get("source_sha256") == content
                   and row.get("kind") == claim["support_kind"] and row.get("attribution") == NATIVE
                   and row.get("offset") == 0 for row in lineage)
    except Exception:
        return False


def _same_occurrence(claim, case, source):
    if claim["support_source"] == source:
        return True
    # Native roots identify an occurrence exactly. A weak key cannot tell re-renders of one attempt apart from
    # different attempts, so a matching weak key is treated as the same (unresolved) occurrence.
    return claim["support_kind"] == case["kind"] and claim["support_occurrence"] == case["occurrence"]


def _row_claim(row):
    """(claim, valid) for one saved row; total."""
    try:
        if "relationship" not in row:
            return None, False
        claim = row["relationship"]
        return claim, valid_saved_claim(claim, row.get("source_lineage", ()))
    except Exception:
        return None, False


def evaluate(records, case, source, lane):
    """One provisional expectation from an applicable stored claim, or an explicit unknown. No side effects."""
    result = {"status": "unknown", "expected": None, "observed_value": None, "standing": STANDING,
              "case_source": source, "case_identity": case["identity"], "reason": "no_applicable_hypothesis",
              "invalid_hypotheses_skipped": 0, "conditions_unobserved": 0, "conditions_incompatible": 0,
              "same_or_unresolved_occurrence_skipped": 0}
    owned, invalid = [], 0
    for row in (records.values() if type(records) is dict else ()):
        try:
            if (type(row) is dict and row.get("origin_lane") == lane and row.get("kind") == "interpretation"
                    and row.get("authorship") == "Maez" and hexdigest(row.get("id"))):
                owned.append(row)
        except Exception:
            invalid += 1
    # Validate first; only a VALID successor may replace its predecessor.
    claims = {}
    for row in owned:
        claim, ok = _row_claim(row)
        if claim is not None:
            if ok:
                claims[row["id"]] = claim
            else:
                invalid += 1
    # Only a well-formed saved edge may suppress: a known relation, a distinct target among this lane's own
    # interpretations, and (where the row carries it) revision metadata naming the same target and relation.
    owned_ids = {row["id"] for row in owned}
    replaced = set()
    for row in owned:
        try:
            previous, relation = row.get("previous"), row.get("revision_relation")
            if (not hexdigest(previous) or previous == row["id"] or previous not in owned_ids
                    or type(relation) is not str or relation not in RELATIONS):
                continue
            if "revision" in row:
                edge = row["revision"]
                if (type(edge) is not dict or edge.get("target_artifact_id") != previous
                        or edge.get("relation_to_target") != relation):
                    continue
            if row["id"] in claims or (relation in REPLACING and "relationship" not in row):
                replaced.add(previous)
        except Exception:
            continue
    selected, unobserved, incompatible, same = None, 0, 0, 0
    for row in owned:
        claim = claims.get(row["id"])
        if claim is None or row["id"] in replaced or claim["context"] != case["context"]:
            continue
        if _same_occurrence(claim, case, source):
            same += 1
            continue
        state, value = applies(claim, case)
        if state == "unobserved":
            unobserved += 1
            continue
        if state == "incompatible":
            incompatible += 1
            continue
        if not value:
            continue
        if selected is not None:
            return result | {"reason": "multiple_applicable_hypotheses", "invalid_hypotheses_skipped": invalid,
                             "conditions_unobserved": unobserved, "conditions_incompatible": incompatible,
                             "same_or_unresolved_occurrence_skipped": same}, None
        selected = row
    result.update(invalid_hypotheses_skipped=invalid, conditions_unobserved=unobserved,
                  conditions_incompatible=incompatible, same_or_unresolved_occurrence_skipped=same)
    if selected is None:
        return result, None
    claim = claims[selected["id"]]
    state, value = compare(claim["expect"], case["fields"])
    status = {"unobserved": "provisional_prediction", "incompatible": "incompatible_observation"}.get(
        state, "observed_agreement" if value else "observed_disagreement")
    comparison = {"unobserved": "not_made_outcome_unobserved",
                  "incompatible": "not_made_outcome_present_but_incompatible"}.get(state, "made_on_observed_value")
    del result["reason"]
    return result | {"status": status, "expected": claim["expect"],
                     "observed_value": case["fields"].get(claim["expect"]["field"]), "comparison": comparison,
                     "claim": claim, "support": "single_cited_occurrence", "support_count": 1,
                     "support_identity": claim["support_identity"]}, selected
