# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Reading a nomination out of Maez's own output — and never inferring one.

    Capability visibility tells Maez what its body can do.
    Nomination tells us what Maez chose to reach for.
    Authority decides whether that reach becomes an action.

This module owns the middle line only. It is a PARSER, not a decider. It reads
what the model actually wrote and reports whether an action was named.

WHAT IS NOT A NOMINATION. A phrase. An uncertainty score. A low-confidence
flag. An empty-evidence condition. A cadence. A question mark. "I wonder", "I'm
not sure", "maybe I should look that up" — none of these are nominations, and a
substrate that treated them as one would be choosing on Maez's behalf while
wearing Maez's name. That is the exact failure this milestone exists to stop,
and it is why this module contains no phrase table, no threshold and no
predicate over the text's meaning.

    Sufficient: the model's own output names the action.

WHY A PASS ID IS MANDATORY. A receipt that cannot name the inference pass whose
output contained the nomination cannot distinguish a choice from a condition.
Without it the whole claim — "Maez chose this" — is unfalsifiable, so a
nomination without one is refused rather than executed.

WHY REFUSAL IS LOUD. A nomination naming something undeclared is not silently
dropped. Silence would let a real reach vanish with no record that Maez tried.
The caller catches the refusal and records it; the reach is preserved even when
the action is not.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from core.cognition import capability_discovery as discovery
from core.cognition.capability_manifest import (
    EFFECT_READ,
    V0_DECLARED,
)

# Structural, not curated. A name is nominatable only if the declaration table
# says it is a read capability. Nothing is refused by being on a bad-name list,
# because a curated list of forbidden names is exactly the guard shape that
# misses the case nobody thought of.
_READ_DECLARED = frozenset(
    d.capability for d in V0_DECLARED if d.effect_class == EFFECT_READ
)

_FORM_LITERAL = re.compile(r'TOOL_CALL\s*[:=]?\s*(\{.*)', re.DOTALL)
_FORM_TAGGED = re.compile(
    r'(?:<\|?tool_call\|?>|<tool_call>|\[tool_call\]|\[TOOL_CALL\])\s*'
    r'(?:call\s*:\s*)?'
    r'(?:[a-zA-Z_]\w*\.)?'
    r'([a-zA-Z_]\w*)'
    r'\s*(\{.*)',
    re.DOTALL,
)
_PASS_ID_RE = re.compile(r'^ip_[0-9a-f]{16}$')


class NominationRefused(ValueError):
    """Maez named something, and it does not stand. The reach still happened."""


def has_tool_control(text: str) -> bool:
    """Detect the control even when there is no complete JSON object."""
    return bool(re.search(r"TOOL_CALL\s*[:={]", text) or _FORM_TAGGED.search(text))


@dataclass(frozen=True)
class Nomination:
    capability: str
    params: dict = field(default_factory=dict)
    producer_pass_id: str = ""
    raw_span: str = ""


def _balanced(blob: str) -> str:
    """Take exactly one JSON object, however much prose follows it."""
    depth = 0
    in_str = False
    esc = False
    for i, ch in enumerate(blob):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return blob[:i + 1]
    return ""


def _candidates(text: str):
    """Every syntactic nomination in the output, in order. No interpretation."""
    from core.search.query import (
        ambiguous_search_call,
        ambiguous_search_params,
        loads_strict_json,
        trailing_search_declaration,
    )

    m = _FORM_LITERAL.search(text)
    if m:
        blob = _balanced(m.group(1))
        if blob:
            duplicate_key = False
            try:
                obj = loads_strict_json(blob)
            except ValueError as exc:
                if "duplicate_" in str(exc):
                    duplicate_key = True
                    try:
                        obj = json.loads(blob)
                    except Exception:
                        obj = None
                else:
                    obj = None
            except Exception:
                obj = None
            if isinstance(obj, dict) and obj.get("action"):
                # The history preflight reads names only. Defer the refusal
                # to parse_nomination where the cycle can record it.
                cand_params = discovery.call_params(obj)
                rest = m.group(1)[len(blob):]
                trailing_ambiguous = str(obj["action"]) in ("web_search", "fetch_url", "consult_frontier") and (
                    trailing_search_declaration(text[:m.start()])
                    or trailing_search_declaration(rest)
                )
                params = (
                    None
                    if duplicate_key
                    or trailing_ambiguous
                    or ambiguous_search_call(obj)
                    or ambiguous_search_params(obj["action"], cand_params)
                    else cand_params
                )
                yield (str(obj["action"]), params,
                       m.group(0)[:len("TOOL_CALL: ") + len(blob)])
                return
            if isinstance(obj, dict):
                return
    m = _FORM_TAGGED.search(text)
    if m:
        blob = _balanced(m.group(2))
        rest = m.group(2)[len(blob):] if blob else m.group(2)
        invalid = False
        try:
            params = loads_strict_json(blob) if blob else {}
        except ValueError as exc:
            invalid = "duplicate_" in str(exc) or m.group(1) in discovery.INSPECTIONS
            params = {}
        except Exception:
            invalid = m.group(1) in discovery.INSPECTIONS
            params = {}
        trailing_ambiguous = m.group(1) in ("web_search", "fetch_url", "consult_frontier") and (
            not blob
            or trailing_search_declaration(text[:m.start()])
            or trailing_search_declaration(rest, inside_tag=True)
        )
        if m.group(1) in discovery.INSPECTIONS and not blob:
            params = None
        if invalid or trailing_ambiguous or ambiguous_search_params(m.group(1), params):
            params = None
        span_end = m.start(2) + (len(blob) if blob else len(m.group(2)))
        yield str(m.group(1)), params, text[m.start(0):span_end]


def parse_nomination(text: str, *, manifest_capabilities,
                     producer_pass_id: str, additional_read_capabilities=()):
    """Return the nomination Maez wrote, or None if it wrote none.

    Raises NominationRefused when an action WAS named but may not stand — so
    the attempt is recordable. Returns None only when nothing was named at all.
    """
    if not text or not str(text).strip():
        return None

    offered = frozenset(manifest_capabilities or ())
    for action, params, span in _candidates(str(text)):
        # Order matters. Identity first, so a refusal for an unnominatable
        # action is never masked by a missing pass id, and vice versa.
        if action not in offered:
            # The refusal reason is journaled. Unrecognized fields may be private.
            raise NominationRefused("capability is not in the manifest handed to this producer")
        if action not in _READ_DECLARED and action not in frozenset(additional_read_capabilities):
            raise NominationRefused(
                f"{action!r} was offered by the caller but is not a declared "
                "read capability in v0; the router does not execute it"
            )
        if not _PASS_ID_RE.match(str(producer_pass_id or "")):
            raise NominationRefused(
                f"{action!r} was named with no inference-pass identity "
                f"({producer_pass_id!r}); a nomination that cannot name the "
                "pass that made it cannot be shown to be a choice"
            )
        if action in ("web_search", "fetch_url") and not isinstance(params, dict):
            raise NominationRefused("ambiguous search subject or argument location")
        if action == "consult_frontier" and not isinstance(params, dict):
            raise NominationRefused("authority_refused ambiguous consult_frontier arguments")
        if action in discovery.INSPECTIONS and not isinstance(params, dict):
            raise NominationRefused("ambiguous inspection arguments")
        if action == "technical_history" and params != {"operation":"recorded_ram_window_v1"}:
            raise NominationRefused("closed history operation required; model cannot supply scope")
        return Nomination(
            capability=action,
            params=dict(params or {}),
            producer_pass_id=str(producer_pass_id),
            raw_span="" if action in ("consult_frontier", "workshop_skill", "workshop_apprentice") else span,
        )
    return None
