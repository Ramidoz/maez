# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Autonomous Capability Access v0 — gates G-W1..G-W11.

Pre-registered at
docs/superpowers/specs/2026-09-04-autonomous-internet-capability-PREREGISTRATION.md
(Amendment 1: Autonomous Capability Access).
"""
import ast
import hashlib
import json
import pathlib
import re

import pytest

from core.cognition import capability_manifest as cm
from core.cognition import capability_nomination as cn
from core.cognition import capability_router as cr

REPO = pathlib.Path(__file__).resolve().parents[1]
PASS_ID = "ip_0123456789abcdef"


def _all_reachable(_capability):
    return True


def _none_reachable(_capability):
    return False


# ---------------------------------------------------------------- G-W1

def test_manifest_omits_capability_whose_executor_is_unreachable():
    entries = cm.build_manifest(producer_id="daemon.cycle_reasoning",
                                probe=_none_reachable)
    assert entries == ()


def test_manifest_lists_reachable_capability_with_its_real_tier():
    entries = cm.build_manifest(producer_id="daemon.cycle_reasoning",
                                probe=_all_reachable)
    names = {e.capability for e in entries}
    assert "web_search" in names
    from core.actions.action_engine import ACTION_TIERS
    for e in entries:
        if e.capability == "capability_discover":
            assert "no authority granted" in e.authority
        elif e.capability == "technical_history":
            assert "explicit active host snapshot grant required" in e.authority
        else:
            assert str(ACTION_TIERS[e.capability]) in e.authority


def test_registry_membership_alone_never_puts_a_capability_in_the_manifest():
    """The owner's precision point: a globally registered action is not a limb."""
    from core.actions.action_engine import ACTION_TIERS
    assert "sudo_command" in ACTION_TIERS          # it really is registered
    entries = cm.build_manifest(producer_id="daemon.cycle_reasoning",
                                probe=_all_reachable)
    names = {e.capability for e in entries}
    assert "sudo_command" not in names
    assert names <= set(cm.declared_capability_names())


def test_every_entry_carries_all_seven_fields():
    for e in cm.build_manifest(producer_id="daemon.cycle_reasoning",
                               probe=_all_reachable):
        for field in ("capability", "reachable", "authority", "effect_class",
                      "returns", "evidence_semantics", "constraints"):
            assert str(getattr(e, field)).strip(), field


# ---------------------------------------------------------------- G-W9

def test_v0_declares_no_mutating_capability():
    for decl in cm.V0_DECLARED:
        assert decl.effect_class == cm.EFFECT_READ


def test_manifest_renders_evidence_semantics_and_the_option_to_decline():
    text = cm.render_manifest(
        cm.build_manifest(producer_id="daemon.cycle_reasoning",
                          probe=_all_reachable))
    assert "external_web" in text and "untrusted" in text
    assert "nothing" in text.lower()


# ---------------------------------------------------------------- G-W3

def test_parses_an_explicit_nomination_and_records_the_producer_pass_id():
    out = 'I want to check this.\nTOOL_CALL: {"action":"web_search","params":{"query":"kernel 7.0 regressions"}}'
    nom = cn.parse_nomination(out, manifest_capabilities=("web_search",),
                              producer_pass_id=PASS_ID)
    assert nom.capability == "web_search"
    assert nom.params["query"] == "kernel 7.0 regressions"
    assert nom.producer_pass_id == PASS_ID


def test_a_pass_id_is_required_for_a_nomination_to_stand():
    out = 'TOOL_CALL: {"action":"web_search","params":{"query":"x"}}'
    with pytest.raises(cn.NominationRefused):
        cn.parse_nomination(out, manifest_capabilities=("web_search",),
                            producer_pass_id="")


# ---------------------------------------------------------------- G-W5

@pytest.mark.parametrize("text", [
    "I'm not sure what the owner is doing right now.",
    "I wonder whether that kernel bug was ever fixed. Maybe I should look it up.",
    "I have no evidence about this. I don't know.",
    "It might be worth searching the web for the answer.",
    "",
])
def test_uncertainty_without_an_explicit_nomination_yields_nothing(text):
    assert cn.parse_nomination(text, manifest_capabilities=("web_search",),
                               producer_pass_id=PASS_ID) is None


def _module_level_string_collections(tree):
    """Name -> members, for every module-level constant holding strings."""
    out = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        value = node.value
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) \
                and value.func.id in ("frozenset", "set", "tuple", "list"):
            value = value.args[0] if value.args else None
        if not isinstance(value, (ast.Set, ast.Tuple, ast.List)):
            continue
        members = [e.value for e in value.elts
                   if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        if members:
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = members
    return out


def test_no_membership_test_in_the_path_matches_against_a_phrase():
    """G-W5, structurally.

    A substring scan cannot tell a phrase TABLE from prose ABOUT phrase tables
    — the parser's own docstring names the phrases it refuses to trigger on,
    and a text guard flagged it. What actually matters is narrower and
    checkable: every membership test in this path compares against single-token
    identifiers (capability names), never against multi-word phrases, so no
    decision here can be reached from what Maez's text SAYS.
    """
    for mod in (cn, cr, cm):
        tree = ast.parse(pathlib.Path(mod.__file__).read_text())
        collections = _module_level_string_collections(tree)
        for members in collections.values():
            for m in members:
                assert " " not in m.strip(), m
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            if not any(isinstance(o, (ast.In, ast.NotIn)) for o in node.ops):
                continue
            for comp in node.comparators:
                if isinstance(comp, (ast.Set, ast.Tuple, ast.List)):
                    for e in comp.elts:
                        if isinstance(e, ast.Constant) and isinstance(e.value, str):
                            assert " " not in e.value.strip(), e.value


# ------------------------------------------------------- G-W3 / G-W9 refusal

def test_refuses_a_capability_absent_from_the_manifest():
    out = 'TOOL_CALL: {"action":"read_file","params":{"path":"/etc/passwd"}}'
    with pytest.raises(cn.NominationRefused):
        cn.parse_nomination(out, manifest_capabilities=("web_search",),
                            producer_pass_id=PASS_ID)


def test_refuses_a_mutating_capability_even_if_a_caller_offers_it():
    out = 'TOOL_CALL: {"action":"git_push","params":{}}'
    with pytest.raises(cn.NominationRefused):
        cn.parse_nomination(out, manifest_capabilities=("web_search", "git_push"),
                            producer_pass_id=PASS_ID)


# ---------------------------------------------------------------- G-W4

class _FakeResult:
    def __init__(self, success=True, output="hello world", error="",
                 authority_decision="granted"):
        self.action = "web_search"
        self.tier = 0
        self.success = success
        self.output = output
        self.error = error
        self.duration = 0.1
        self.authority_decision = authority_decision
        self.execution_started = success
        self.execution_completed = success
        self.result_status = "ok" if success else "authority_refused"
        self.failure_phase = ""
        self.failure_reason = error


class _Registry:
    def _capability_registry(self):
        return {"tiers": {"web_search": 0, "fetch_url": 0}}

    def _resolve_action_handler(self, name):
        return getattr(self, "_do_" + name, None)


class _FakeEngine(_Registry):
    """Records which public entry point the router used."""

    def __init__(self, result=None):
        self.calls = []
        self._result = result or _FakeResult()

    def web_search(self, query, reasoning, max_results=5, *, subject_kind):
        assert subject_kind == "public_topic"
        self.calls.append(("web_search", query, reasoning))
        return self._result

    def fetch_url(self, url, reasoning, max_chars=3000):
        self.calls.append(("fetch_url", url, reasoning))
        return self._result

    # The probe requires the executor too, because the real engine has one and
    # a fake that omits it would let a manifest advertise a half-wired limb.
    def _do_web_search(self, query="", max_results=5, **_):
        return "hello world"

    def _do_fetch_url(self, url="", max_chars=3000, **_):
        return "hello world"


def _nomination(capability="web_search", **params):
    if capability == "web_search":
        params.setdefault("subject_kind", "public_topic")
    return cn.Nomination(capability=capability, params=params,
                         producer_pass_id=PASS_ID, raw_span="TOOL_CALL: {...}")


def test_router_executes_through_the_engines_existing_public_entry_point():
    engine = _FakeEngine()
    cr.route_nomination(nomination=_nomination(query="btrfs raid1"),
                        engine=engine, manifest_capabilities=("web_search",))
    assert engine.calls[0][0] == "web_search"
    assert engine.calls[0][1] == "btrfs raid1"


def test_router_has_no_authority_branch_of_its_own():
    """G-W4: the router must not decide tiers or approvals itself.

    Checked over identifiers rather than raw text: a substring scan for
    ``tier=`` flagged ``trust_tier=``, which is provenance, not authority.
    """
    tree = ast.parse(pathlib.Path(cr.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                assert kw.arg != "tier", "router set an authority tier itself"
        if isinstance(node, ast.Name):
            assert node.id != "ACTION_TIERS"
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            where = getattr(node, "module", "") or ""
            names = " ".join(a.name for a in node.names)
            blob = (where + " " + names).lower()
            for banned in ("s7", "authority", "covenant", "governance",
                           "approval", "action_engine"):
                assert banned not in blob, banned
        for attr in ("id", "attr"):
            ident = getattr(node, attr, None)
            if isinstance(ident, str):
                low = ident.lower()
                assert not low.startswith("s7_"), ident
                assert "approve" not in low and "authorize" not in low, ident


def test_router_records_an_authority_refusal_and_delivers_no_result():
    engine = _FakeEngine(_FakeResult(success=False, output="",
                                     error="covenant refused",
                                     authority_decision="refused"))
    receipt = cr.route_nomination(nomination=_nomination(query="x"),
                                  engine=engine,
                                  manifest_capabilities=("web_search",))
    assert receipt.executed is False
    assert receipt.authority_decision == "refused"
    assert receipt.result_text == ""


# ---------------------------------------------------------------- G-W7

def test_receipt_carries_every_required_field():
    engine = _FakeEngine()
    receipt = cr.route_nomination(nomination=_nomination(query="zfs vs btrfs"),
                                  engine=engine,
                                  manifest_capabilities=("web_search",))
    d = receipt.to_dict()
    for field in ("nominating_pass_id", "capability", "params",
                  "query_text", "query_sha256", "result_sha256",
                  "fetched_at", "authority_decision", "executed",
                  "provenance_source", "trust_tier", "ancestry"):
        assert field in d, field
    assert d["nominating_pass_id"] == PASS_ID
    assert d["query_sha256"] == hashlib.sha256(b"zfs vs btrfs").hexdigest()
    assert d["result_sha256"] == hashlib.sha256(b"hello world").hexdigest()
    assert d["ancestry"]["result_of_pass_id"] == PASS_ID


# ---------------------------------------------------------------- G-W6

def test_result_enters_cognition_as_external_web_untrusted():
    engine = _FakeEngine()
    receipt = cr.route_nomination(nomination=_nomination(query="q"),
                                  engine=engine,
                                  manifest_capabilities=("web_search",))
    assert receipt.provenance_source == "external_web"
    assert receipt.trust_tier == "untrusted"
    block = cr.render_result_for_cognition(receipt)
    assert "external_web" in block and "untrusted" in block


# ---------------------------------------------------------------- G-W8

def test_retrieval_grants_no_epistemic_standing():
    from core.cognition.candidate_delivery import build_delivered_candidate
    engine = _FakeEngine()
    receipt = cr.route_nomination(nomination=_nomination(query="q"),
                                  engine=engine,
                                  manifest_capabilities=("web_search",))
    row = build_delivered_candidate(
        artifact_id="ic-" + "a" * 12,
        content_sha256=receipt.result_sha256,
        original_producer="daemon.cycle_reasoning",
        provenance_source=receipt.provenance_source,
        trust_tier=receipt.trust_tier,
        source_type="reasoning",          # a derived row that merely carried it
        content_authorship="external",
    )
    assert row["is_independently_grounded_evidence"] is False
    assert row["may_be_causal_root"] is False


# ---------------------------------------------------------------- G-W11

def test_only_the_nominated_ambient_search_can_deliver_results():
    src = (REPO / "daemon" / "maez_daemon.py").read_text()
    assert "self._should_search(" not in src
    assert "_proactive_search_context" not in src
    assert "_capability_result_context" in src


# ---------------------------------------------------------------- sink

def test_receipt_is_appended_to_the_armed_sink(tmp_path):
    sink = tmp_path / "capability_access.jsonl"
    engine = _FakeEngine()
    receipt = cr.route_nomination(nomination=_nomination(query="q"),
                                  engine=engine,
                                  manifest_capabilities=("web_search",))
    cr.record_receipt(receipt, sink_path=sink)
    row = json.loads(sink.read_text().strip())
    assert row["nominating_pass_id"] == PASS_ID


def test_a_refused_reach_is_recorded_not_dropped(tmp_path):
    sink = tmp_path / "capability_access.jsonl"
    cr.record_refusal(producer_pass_id=PASS_ID, capability="git_push",
                      reason="not a declared read capability", sink_path=sink)
    row = json.loads(sink.read_text().strip())
    assert row["executed"] is False
    assert row["capability"] == "git_push"
    assert "declared" in row["failure_reason"]


def test_importing_the_router_arms_no_sink():
    assert cr.live_sink() is None


def test_an_unwritable_sink_never_raises_into_a_cycle(tmp_path):
    bad = tmp_path / "nope"
    bad.write_text("i am a file, not a directory")
    cr.record_refusal(producer_pass_id=PASS_ID, reason="x",
                      sink_path=bad / "sub" / "receipts.jsonl")


# ---------------------------------------------------------------- G-W2

def _calls_to(tree, names):
    """Every call of the form <anything>.<name>(...), with its function scope."""
    hits = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr in names:
                hits.append((fn.name, node.func.attr))
    return hits


def test_the_nomination_router_is_the_only_caller_of_a_web_limb():
    """No cycle stage, dream stage or scheduler reaches these on its own."""
    for rel in ("daemon/maez_daemon.py", "core/evolution/dream_state.py"):
        tree = ast.parse((REPO / rel).read_text())
        for scope, attr in _calls_to(tree, {"web_search", "fetch_url"}):
            assert scope == "_route_capability_nomination", f"{rel}:{scope} -> {attr}"


def test_the_capability_path_is_gated_and_the_gate_is_read_before_any_probe():
    src = (REPO / "daemon" / "maez_daemon.py").read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef)
              and n.name == "_route_capability_nomination")
    body = ast.unparse(fn)
    gate = body.index("enabled_by_env")
    assert gate < body.index("build_manifest")
    assert gate < body.index("parse_nomination")


def test_daemon_imports_the_real_modules_not_a_stub():
    src = (REPO / "daemon" / "maez_daemon.py").read_text()
    for mod in ("capability_manifest", "capability_nomination", "capability_router"):
        assert re.search(rf"from core\.cognition import {mod} as ", src), mod


# ------------------------------------------------- the wired component itself

class _Resp:
    def __init__(self, pass_id):
        self.pass_id = pass_id


def _daemon_method():
    """The real bound method off the real class — not a re-implementation."""
    from daemon.maez_daemon import MaezDaemon
    return MaezDaemon._route_capability_nomination


class _Host:
    """Minimal stand-in for the daemon's own state, nothing more."""

    def _route_permissioned_history(self, content, response):
        from daemon.maez_daemon import MaezDaemon
        return MaezDaemon._route_permissioned_history(self, content, response)

    def __init__(self, engine):
        self.actions = engine
        self.cycle_count = 7
        self._capability_result_context = ""


def test_the_daemon_method_executes_a_real_nomination(monkeypatch, tmp_path):
    monkeypatch.setenv(cr.CAPABILITY_FLAG, "1")
    cr.set_live_sink(tmp_path / "capability_access.jsonl")
    try:
        engine = _FakeEngine()
        host = _Host(engine)
        out = 'TOOL_CALL: {"action":"web_search","params":{"query":"nvidia 595 xid","subject_kind":"public_topic"}}'
        _daemon_method()(host, out, _Resp(PASS_ID))
        assert engine.calls[0][:2] == ("web_search", "nvidia 595 xid")
        assert "external_web" in host._capability_result_context
        row = json.loads((tmp_path / "capability_access.jsonl").read_text().strip())
        assert row["nominating_pass_id"] == PASS_ID
    finally:
        cr.set_live_sink(None)


def test_the_daemon_method_does_nothing_when_maez_names_nothing(monkeypatch):
    monkeypatch.setenv(cr.CAPABILITY_FLAG, "1")
    engine = _FakeEngine()
    host = _Host(engine)
    _daemon_method()(host, "Quiet cycle. Nothing to report.", _Resp(PASS_ID))
    assert engine.calls == []
    assert host._capability_result_context == ""


def test_the_daemon_method_is_inert_while_the_flag_is_off(monkeypatch):
    monkeypatch.delenv(cr.CAPABILITY_FLAG, raising=False)
    engine = _FakeEngine()
    host = _Host(engine)
    out = 'TOOL_CALL: {"action":"web_search","params":{"query":"x"}}'
    _daemon_method()(host, out, _Resp(PASS_ID))
    assert engine.calls == []


def test_a_nomination_without_a_pass_id_is_refused_not_executed(monkeypatch, tmp_path):
    """Ancestry off -> pass_id empty -> the reach is recorded, never run."""
    monkeypatch.setenv(cr.CAPABILITY_FLAG, "1")
    cr.set_live_sink(tmp_path / "capability_access.jsonl")
    try:
        engine = _FakeEngine()
        host = _Host(engine)
        out = 'TOOL_CALL: {"action":"web_search","params":{"query":"x"}}'
        _daemon_method()(host, out, _Resp(""))
        assert engine.calls == []
        row = json.loads((tmp_path / "capability_access.jsonl").read_text().strip())
        assert row["executed"] is False
        assert "inference-pass identity" in row["failure_reason"]
    finally:
        cr.set_live_sink(None)


def test_no_reachable_declared_capability_is_silently_omitted():
    """G-W1's other falsifier: advertised-but-unreachable AND reachable-but-omitted."""
    entries = cm.build_manifest(producer_id="daemon.cycle_reasoning",
                                probe=_all_reachable)
    assert {e.capability for e in entries} == cm.declared_capability_names()
    assert all(e.reachable for e in entries)


def test_a_partially_wired_limb_is_omitted_rather_than_advertised():
    class _HalfWired(_Registry):
        def web_search(self, query, reasoning, max_results=5): ...
        def _do_web_search(self, query="", **_): ...
        def fetch_url(self, url, reasoning, max_chars=3000): ...
        # no _do_fetch_url: the public entry exists, the executor does not
    names = {e.capability for e in cm.build_manifest(
        producer_id="daemon.cycle_reasoning",
        probe=cm.engine_probe(_HalfWired()))}
    assert names == {"web_search"}


# ------------------------------------------- the focused-packet swap hazard

def test_focused_cognition_really_does_discard_the_legacy_prompt(monkeypatch):
    """Characterises the hazard the next test guards against.

    MAEZ_CYCLE_FOCUSED_ENABLED is live. When it is on, the cycle's legacy
    megaprompt is thrown away and the prompt is rebuilt from the evidence
    candidates alone — so anything appended to the legacy text before the swap
    is never seen by the model.
    """
    from daemon.maez_daemon import _build_cycle_focused_prompt
    monkeypatch.setenv("MAEZ_CYCLE_FOCUSED_ENABLED", "1")
    decision = _build_cycle_focused_prompt(
        legacy_prompt="CAPABILITIES AVAILABLE TO YOU THIS CYCLE:\n  • web_search",
        candidates=[],
    )
    assert "CAPABILITIES AVAILABLE" not in decision.prompt


def test_the_manifest_is_added_after_the_packet_replaces_the_prompt():
    """The body manifest is not evidence and must not compete for the budget.

    It has to be appended to the prompt that is actually sent, which means
    after `prompt = _cycle_prompt_decision.prompt`, not before it.
    """
    src = (REPO / "daemon" / "maez_daemon.py").read_text().splitlines()
    swap = next(i for i, l in enumerate(src)
                if l.strip() == "prompt = _cycle_prompt_decision.prompt")
    render = next(i for i, l in enumerate(src) if "_cm.render_manifest(" in l)
    assert render > swap, (
        "manifest appended to the legacy prompt, which focused cognition discards"
    )
    sent = next(i for i, l in enumerate(src)
                if l.strip() == "self._last_reasoning_prompt = prompt")
    assert render < sent, "manifest added after the sent prompt was recorded"


# ------------------------------------------------- model-visible language

# Frozen pre-image. The manifest is a DESCRIPTION of Maez's body, and every
# word of it reaches the model. Changing this text is allowed; changing it
# without noticing is not — the hash makes an edit a deliberate act.
MANIFEST_FRAMING = (
    "  To use one, write it in your own output on its own line:\n"
    '      TOOL_CALL: {"action":"<name>","params":{...}}\n'
    "  Nothing else invokes these. No phrase of yours is a trigger, and\n"
    "  nothing runs because you sounded uncertain — only because you\n"
    "  named it. Doing nothing is a complete and ordinary outcome."
)
MANIFEST_FRAMING_SHA = (
    "3b5751dff13ed43f4461c6738a0fee7dc5ccec15334d4678bc31e270c28244ae"
)


def test_the_model_visible_framing_is_frozen():
    text = cm.render_manifest(cm.build_manifest(
        producer_id="daemon.cycle_reasoning", probe=_all_reachable))
    assert MANIFEST_FRAMING in text
    assert hashlib.sha256(
        MANIFEST_FRAMING.encode("utf-8")).hexdigest() == MANIFEST_FRAMING_SHA


def test_each_capability_renders_exactly_four_labelled_lines():
    """No free-form guidance line can be slipped in beside a capability.

    Identity+authority, then three labelled fields. A renderer that could emit
    an unlabelled fifth line could emit advice.
    """
    text = cm.render_manifest(cm.build_manifest(
        producer_id="daemon.cycle_reasoning", probe=_all_reachable))
    body = text.split("\n\n")[0].splitlines()[1:]      # drop header, framing
    assert len(body) == 4 * len(cm.V0_DECLARED)
    for i in range(0, len(body), 4):
        assert body[i].startswith("  • ")
        assert body[i + 1].startswith("      returns: ")
        assert body[i + 2].startswith("      evidence: ")
        assert body[i + 3].startswith("      constraints: ")
