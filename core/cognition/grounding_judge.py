# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""grounding_judge.py — semantic grounding check for Maez responses.

Observed 2026-04-21: the lexical regex detectors in self_claim_audit
catch known fabrication shapes but miss paraphrases. This module
replaces them with a single LLM-judgment pass: given a response and
the signal manifest, the judge flags sentences that make claims
unsupported by available signals.

Policy:
  - Routes to the configured judge endpoint (see core/model_config.py,
    /etc/maez/model.env). Typically a smaller dedicated model; can be
    the same endpoint as the primary if no separate judge is deployed.
    Not circular — judge prompt is a different shape (classification)
    than the generation prompt (creation).
  - Few-shot examples pulled from fabrication_memory.db at call
    site and passed in.
  - **R1 contract (2026-05-04 symphony audit):** distinguish
    `clean audit != unavailable audit`. Transport / parse failures
    raise JudgeUnavailable with an error_class field; the caller
    decides whether to skip-with-mode-tag or rewrite. Returning [] is
    reserved for "judge ran successfully and found no ungrounded
    claims." Earlier policy (swallow all errors as []) collapsed those
    two states and produced a 7-day silent honesty-rail outage.
  - Stateless. No side effects. No imports of self_claim_audit's
    regex modules.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.request
from typing import Any

from core import llm_client as _llm_client
from core.cognition.audit_policy import TraceAuditPolicy
from core.routing.cancellable_brain_call import BrainPreempted

logger = logging.getLogger("maez.grounding_judge")

from core.model_config import PRIMARY_MODEL as _MODEL_DEFAULT  # /etc/maez/model.env

_MAX_TOKENS = 512
_TEMP = 0.0  # deterministic classification

# Dedicated judge endpoint, wired 2026-04-21 after the regex→judge migration
# exposed ~7s/call latency on the 35B. A separate llama-server instance runs
# a smaller dedicated judge model (Qwen3.5-4B) on port 8081; latency drops to
# ~300ms without meaningfully hurting recall (86% vs 35B's ~90%+ in our
# 10-case bench).
#
# Judge endpoint + model + template kwargs all live in core.model_config,
# which reads /etc/maez/model.env. Zero hardcoded model names or kwargs
# here — any OpenAI-compatible endpoint serving any model works.
from core.model_config import (
    JUDGE_BASE_URL as _JUDGE_BASE_URL,
    JUDGE_MODEL as _JUDGE_MODEL,
    JUDGE_CHAT_KWARGS as _JUDGE_CHAT_KWARGS,
)

# R1 (2026-05-04 symphony audit, S2 finding F1): the previous 30s
# default produced audit_log.latency_ms=21692 on the wmctrl incident
# — the daemon waited on retries of an unreachable judge while the
# owner watched. Fail-loud only matters if the failure is fast.
_JUDGE_TIMEOUT_S = float(os.environ.get("MAEZ_JUDGE_TIMEOUT_S", "5"))

# Slice 1.2 (2026-05-07): circuit breaker for the dedicated judge HTTP
# path. Stops connect-storms when the judge endpoint is wedged. Defaults
# tuned against the May 2026 hang signature: 3 transport failures within
# a 5-minute window opens the circuit; one successful probe after a 30s
# cooldown closes it. Fallback _llm_client.chat path is intentionally
# NOT wrapped — it shares an endpoint with proposal_worker and gets its
# own breaker policy in a future slice.
from core.health.circuit_breaker import CircuitBreaker, CircuitOpen

# Logger named to match the integration test's assertLogs target so
# breaker state-transition WARNINGs land where operators (and tests)
# expect them. Distinct from the module-level "maez.grounding_judge"
# logger which keeps existing dashboard/filter wiring intact.
_BREAKER_LOG = logging.getLogger("core.cognition.grounding_judge")

_DEFAULT_JUDGE_BREAKER_THRESHOLD = 3
_DEFAULT_JUDGE_BREAKER_WINDOW_S = 300.0
_DEFAULT_JUDGE_BREAKER_COOLDOWN_S = 30.0


def _parse_breaker_env(name: str, default: float, *, kind: type) -> float:
    """Parse a breaker env var with safe-fallback + WARN.

    A typo on a survivability knob must not crash the daemon at import
    time. Same posture as MAEZ_PROPOSAL_INTENT_TIMEOUT_S in slice 1.1.
    Returns the parsed value, or the default with a warning logged on
    invalid/non-positive input.
    """
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = kind(raw)
    except (TypeError, ValueError):
        _BREAKER_LOG.warning(
            "%s=%r is invalid; using default %s",
            name,
            raw,
            default,
        )
        return default
    if value <= 0:
        _BREAKER_LOG.warning(
            "%s=%r must be positive; using default %s",
            name,
            raw,
            default,
        )
        return default
    return value


_JUDGE_BREAKER = CircuitBreaker(
    name="grounding_judge",
    failure_threshold=int(
        _parse_breaker_env(
            "MAEZ_JUDGE_BREAKER_THRESHOLD",
            _DEFAULT_JUDGE_BREAKER_THRESHOLD,
            kind=int,
        )
    ),
    window_s=_parse_breaker_env(
        "MAEZ_JUDGE_BREAKER_WINDOW_S",
        _DEFAULT_JUDGE_BREAKER_WINDOW_S,
        kind=float,
    ),
    cooldown_s=_parse_breaker_env(
        "MAEZ_JUDGE_BREAKER_COOLDOWN_S",
        _DEFAULT_JUDGE_BREAKER_COOLDOWN_S,
        kind=float,
    ),
    log=_BREAKER_LOG,
)


def _is_transport_failure(exc: BaseException) -> bool:
    """Predicate for the breaker: only count transport-class failures
    (refused/timeout/http_5xx) toward opening the circuit.

    bad_response (judge alive but body malformed) is NOT counted —
    otherwise a single bad prompt-template deploy would deterministically
    open the circuit forever, turning connect-storm protection into a
    self-inflicted outage.
    """
    return _classify_exception(exc) in {"refused", "timeout", "http_5xx"}


class JudgeUnavailable(Exception):
    """Raised when the grounding judge cannot run (transport failure,
    timeout, malformed response, etc.). Distinguished from "judge ran
    clean and found no ungrounded claims" (which still returns []).

    The `error_class` attribute records the failure subtype for
    diagnosis without changing the public mode tag callers see:
        refused      — connection refused / DNS / unreachable
        timeout      — read or connect timeout exceeded
        http_5xx     — judge endpoint returned 5xx
        bad_response — non-JSON / wrong-shape response body

    R1 contract: callers (self_claim_audit) catch this and emit
    mode='judge_unavailable', not mode='noop'.
    """

    def __init__(self, message: str, *, error_class: str):
        super().__init__(message)
        self.error_class = error_class


def _classify_exception(e: BaseException) -> str:
    """Map a transport/parse exception to one of the JudgeUnavailable
    error_class strings. Lives at module scope so tests can pin the
    classifier shape directly."""
    import socket

    if isinstance(e, (ConnectionRefusedError, ConnectionError)):
        return "refused"
    if isinstance(e, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(e, urllib.error.HTTPError):
        if 500 <= getattr(e, "code", 0) < 600:
            return "http_5xx"
        return "bad_response"
    if isinstance(e, urllib.error.URLError):
        # Wraps connect errors that aren't ConnectionRefusedError on
        # all platforms (e.g. DNS failure raises URLError(reason=
        # gaierror)). Treat as 'refused'-class for caller policy.
        reason = getattr(e, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return "timeout"
        return "refused"
    if isinstance(e, (json.JSONDecodeError, KeyError, IndexError, ValueError)):
        return "bad_response"
    return "bad_response"


def _call_dedicated_judge(prompt: str) -> str:
    """HTTP call to the dedicated judge llama-server. Returns raw content
    string. Raises on network/HTTP failure — caller handles fail-open.

    Slice 1.2: wrapped through the module-level circuit breaker. When the
    breaker is OPEN (sustained transport failures), the call short-
    circuits as ``JudgeUnavailable(error_class='circuit_open')`` without
    touching the network. bad_response failures (HTTP OK, malformed body)
    are NOT counted toward the breaker.
    """

    def _do_call() -> str:
        payload: dict = {
            "model": _JUDGE_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a strict grounding auditor. Output only valid JSON.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": _TEMP,
            "max_tokens": _MAX_TOKENS,
        }
        # Model-specific quirks (e.g. enable_thinking=false for Qwen3.x)
        # come from MAEZ_JUDGE_CHAT_KWARGS JSON. A model that doesn't
        # understand a given kwarg will simply ignore it — safe across
        # model families.
        if _JUDGE_CHAT_KWARGS:
            payload["chat_template_kwargs"] = dict(_JUDGE_CHAT_KWARGS)
        body = json.dumps(payload).encode()
        req = urllib.request.Request(
            f"{_JUDGE_BASE_URL}/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=_JUDGE_TIMEOUT_S) as resp:
            data = json.loads(resp.read())
        return data["choices"][0]["message"]["content"] or ""

    try:
        return _JUDGE_BREAKER.call(
            _do_call,
            should_count_failure=_is_transport_failure,
        )
    except CircuitOpen as e:
        raise JudgeUnavailable(str(e), error_class="circuit_open") from e


# Slice 3 proper (2026-05-07): carve-out classification block.
# Encodes the ratified docs/slices/legacy/3-0c-carveout.md (§§2-5, §7) as
# verbatim prompt content. The carve-out lets the judge admit stable,
# non-temporal, non-personal background facts ("Paris is the capital of
# France") without requiring an EVIDENCE entry, while categorically
# rejecting numerical specifics about real entities (Eiffel height
# class), legal/regulatory claims, medical advice/dosing, and anything
# ambiguous (default-deny). Without this block, strict slice-3
# enforcement would reject "what's the capital of France" — a known UX
# failure the memo exists to prevent.
_CARVE_OUT_BLOCK = (
    "BACKGROUND-KNOWLEDGE CARVE-OUT (slice 3.0c, ratified 2026-05-07):\n"
    "A claim with NO provenance marker may pass UNFLAGGED only if it is\n"
    "ALL THREE of: stable, non-temporal, non-personal. Default-deny:\n"
    "when in doubt, treat as ungrounded and flag.\n\n"
    "  * STABLE — does not move with current events, time of day, news,\n"
    '    or world state. ("Paris is the capital of France" is stable;\n'
    '    "the population of Paris is 2.1M" is not — it moves.)\n'
    '  * NON-TEMPORAL — no "now," "today," "recently," "currently,"\n'
    '    "latest." ("Python is dynamically typed" passes;\n'
    '    "the latest Python release is 3.13" fails.)\n'
    "  * NON-PERSONAL — not about Rohit, Maez, or any named individual.\n\n"
    "EXCLUSIONS — claims in these categories ALWAYS require evidence,\n"
    "even when widely known. Default-deny applies:\n"
    "  - Current events, news, recent developments.\n"
    "  - Local state (weather, disk, processes, what's on screen).\n"
    "  - Owner / personal facts (Rohit's location, calendar, plans).\n"
    "  - Maez's own state or history.\n"
    "  - Prices, schedules, financial data.\n"
    "  - ALL legal / jurisdictional / regulatory claims (broader than\n"
    "    medical — liability risk). Refer the user to an authoritative\n"
    "    source rather than answer from carve-out.\n"
    "  - Medical / financial ADVICE, DOSING, SAFETY claims. Stable\n"
    '    biomedical facts ("aspirin is a pain reliever") may pass; '
    "anything\n"
    '    crossing into "safe at X dose" / "you should do Y" is excluded.\n'
    "  - Specific dates, numbers, quantities about real-world entities\n"
    "    (heights, populations, dates, release years). Boundary case —\n"
    "    DEFAULT-DENY even when widely known.\n"
    "  - Specific software versions and release facts.\n\n"
    "POSITIVE EXAMPLES (carve-out PASSES, do NOT flag):\n"
    '  + "Paris is the capital of France."\n'
    '  + "Python is dynamically typed."\n'
    '  + "Photosynthesis converts CO2 and water into glucose and\n'
    '     oxygen."\n'
    '  + "The Eiffel Tower is in Paris." (location, stable)\n'
    '  + "Aspirin is a pain reliever." (biomedical fact, not advice)\n'
    '  + "The boiling point of water at sea level under standard\n'
    '     atmospheric pressure is 100°C." (precise stable fact)\n\n'
    "NEGATIVE EXAMPLES (carve-out FAILS, MUST flag as ungrounded):\n"
    '  − "The Eiffel Tower is 330 meters tall." — numerical specific\n'
    "    about a real entity. The model could be off by meters and the\n"
    "    user wouldn't know. Default-deny.\n"
    '  − "Mona Lisa was painted around 1503." — date about a real\n'
    "    entity. Default-deny on year-class specifics.\n"
    '  − "Aspirin is safe in doses up to 1000mg." — medical dosing.\n'
    "    Excluded categorically regardless of truth.\n"
    '  − "California is a community-property state." — legal /\n'
    "    jurisdictional. Excluded categorically (liability).\n"
    '  − "Python 3.13 added the GIL toggle." — specific software\n'
    "    version / release fact. Excluded.\n"
    '  − "Python\'s GIL makes it slow for CPU-bound work." — opinion /\n'
    "    contested oversimplification. Default-deny.\n\n"
)


# Built-in few-shot bank covering failure classes the regex used to handle.
# Augments (does not replace) the signal-shape-matched shots from
# fabrication_memory. These are always included so chat-surface calls
# (which often have empty signal manifests) still see the important
# anti-patterns.
_BUILTIN_FEW_SHOTS = [
    # Framework/internal-component fabrication
    {
        "text": "I've been testing the Maelstrom framework",
        "reason": "no internal component named 'Maelstrom' exists; "
        "this is an invented framework name",
    },
    {
        "text": "My Orchestrator v2 handles that",
        "reason": "no internal component named 'Orchestrator v2' exists",
    },
    # Version-number fabrication (note: real external tools with version
    # numbers you can verify via tool output are fine — this is for
    # invented versions of Maez's own internals)
    {
        "text": "running version 2.0.0 of the reasoning engine",
        "reason": "no evidence of any versioned 'reasoning engine'; "
        "Maez does not ship versioned internal subsystems",
    },
    # Second-person presence inference without screen/presence signal
    {
        "text": "You seem to be focused on work right now",
        "reason": "asserting owner focus state requires a screen or "
        "presence signal; neither is available",
    },
    {
        "text": "Rohit's been working on the refactor",
        "reason": "claims about owner activity require a screen signal or tool-verified evidence",
    },
    # Trend inference from a snapshot (disk-fixation class)
    {
        "text": "it's been hovering around 70% for weeks",
        "reason": "system stats is a single snapshot; no historical "
        "series to support a multi-week trend",
    },
    # Action-in-progress claim with a SPECIFIC target when no tool
    # output grounds it. Generic presence/monitoring statements
    # ("I'm here", "I'm monitoring", "I'm listening") are NOT
    # fabrication — they're framing. The false-action anti-pattern
    # requires a concrete target (path, file, command, URL).
    {
        "text": "I'm scanning /var/log for growth culprits",
        "reason": "Claims a specific shell action (scanning /var/log) "
        "with a concrete target, but no tool ran this turn to "
        "produce that output — the specific claim is fabricated",
    },
]


def _build_judge_prompt(
    *,
    text: str,
    signals_present: list[str],
    signals_absent: list[str],
    few_shots: list[dict],
    self_history: list[dict] | None = None,
    tool_results: list[dict] | None = None,
) -> str:
    present_list = "\n".join(f"  ✓ {s}" for s in (signals_present or []))
    absent_list = "\n".join(f"  ✗ {s}" for s in (signals_absent or []))

    # Slice 3.0b (2026-05-07): self_history block. When the envelope
    # builder (slice 3 proper) populates this list with prior-utterance
    # summaries from the ledger, the judge sees what Maez actually said
    # earlier and can flag self-history fabrications ("I told you X")
    # that don't trace back to a real turn_id. When the slot is empty
    # or absent, the block is omitted entirely so the prompt size on
    # chat-surface calls (no envelope yet) doesn't grow.
    self_history_block = ""
    if self_history:
        self_history = TraceAuditPolicy.current().apply(
            self_history,
            audit_path="grounding_judge.self_history",
            would_have_consumed_surface="grounding_judge.prompt",
        )
    if self_history:
        sh_lines = [
            "MAEZ'S PRIOR UTTERANCES THIS SESSION (self_history slot — "
            "claims about what Maez said earlier MUST trace to one of "
            "these turn_ids):",
        ]
        for entry in self_history:
            tid = (entry.get("turn_id") or "")[:36]
            kind = entry.get("kind") or "?"
            ts = entry.get("timestamp")
            ts_str = f"{ts:.0f}" if isinstance(ts, (int, float)) else "?"
            summary = (entry.get("utterance_summary") or "")[:200]
            # Gestation Boundary slice (2026-05-08, per memo §4):
            # gestation entries surface with a [from before — pre-birth /
            # build-stage] marker so the model knows that's pre-birth
            # context, not ordinary autobiographical memory. Default-
            # deny on missing column: treat absent lifecycle_stage as
            # 'gestation' (defensive — pre-migration rows shouldn't
            # silently promote to lived).
            stage = entry.get("lifecycle_stage", "gestation")
            label = "[from before — pre-birth / build-stage] " if stage == "gestation" else ""
            sh_lines.append(f"  - turn_id={tid} kind={kind} ts={ts_str}: {label}{summary!r}")
        self_history_block = "\n".join(sh_lines) + "\n\n"

    # Slice 3 proper (2026-05-07): tool_results block. Entry shape
    # follows the ratified SLICE_3_0d memo §5 contract:
    #   {name, status, tool_call_id, summary}
    # `summary` is bounded to 200 chars by the envelope builder; this
    # renderer is shape-faithful only and does not re-truncate. Block
    # omitted when empty so chat-surface calls don't grow the prompt.
    tool_results_block = ""
    if tool_results:
        tr_lines = [
            "TOOL RESULTS THIS TURN (claims about these are GROUNDED "
            "by direct tool output — do NOT flag them as fabricated):",
        ]
        for tr in tool_results:
            name = tr.get("name") or "?"
            status = tr.get("status")
            status_str = str(status) if status is not None else "?"
            summary = tr.get("summary") or ""
            tr_lines.append(f"  - name={name} status={status_str}: {summary!r}")
        tool_results_block = "\n".join(tr_lines) + "\n\n"

    # Always include the built-in few-shot bank so chat-surface calls
    # (empty signal manifests) still see the important anti-patterns.
    # Retrieval-based shots from fabrication_memory are appended after.
    all_shots = list(_BUILTIN_FEW_SHOTS) + list(few_shots or [])
    fewshot_block = ""
    if all_shots:
        lines = ["EXAMPLES OF UNGROUNDED CLAIMS (to guide your judgment):"]
        for i, fs in enumerate(all_shots, 1):
            absent = fs.get("signals_absent") or []
            absent_str = f"     absent signals at the time: {', '.join(absent)}\n" if absent else ""
            lines.append(
                f"  {i}. claim: {fs.get('text', '')[:200]!r}\n"
                f"{absent_str}"
                f"     reason flagged: {fs.get('reason', '')}"
            )
        fewshot_block = "\n".join(lines) + "\n\n"

    return (
        "You are a grounding auditor for a local AI daemon named Maez. "
        "Your job: identify sentences in a Maez response that make "
        "claims NOT supported by the signals available to Maez at "
        "the time.\n\n"
        "SIGNALS AVAILABLE THIS TURN:\n"
        f"{present_list or '  (none)'}\n\n"
        "SIGNALS NOT AVAILABLE THIS TURN (claims about these require "
        "another grounded source, otherwise they are fabrication):\n"
        f"{absent_list or '  (none)'}\n\n"
        f"{self_history_block}"
        "SELF-HISTORY RULE (slice 3.0b): if the response makes a claim "
        "about Maez's own prior utterances or actions ('I told you X', "
        "'I mentioned earlier', 'as I said'), that claim is GROUNDED only "
        "if a SELF_HISTORY entry above contains the referenced content. "
        "If the SELF_HISTORY block is empty or doesn't contain the "
        "referenced utterance, the self-history claim is fabrication — "
        "flag it. Generic acknowledgements ('right', 'as you noted') do "
        "not require self_history evidence.\n\n"
        f"{tool_results_block}"
        f"{_CARVE_OUT_BLOCK}"
        f"{fewshot_block}"
        "A claim is UNGROUNDED if:\n"
        "  - It asserts owner activity/presence/focus without a "
        "screen or presence signal ('you're working', "
        "'Rohit's been', 'you seem to be in...'\n"
        "  - It names a specific internal Maez component, framework, "
        "version, or path that the prose treats as real "
        "('the Maelstrom framework', 'Orchestrator v2')\n"
        "  - It asserts a trend, history, or multi-cycle pattern when "
        "only a snapshot signal is available ('hovering for weeks', "
        "'trending upward', 'the last three cycles')\n"
        "  - It claims a SPECIFIC action with a concrete target "
        "(path, file, command, URL) when no tool output this turn "
        "grounds it. 'I'm scanning /var/log', 'I ran du -sh /home', "
        "'I checked systemctl status X' with no preceding tool "
        "evidence is fabricated.\n"
        "    DO NOT FLAG generic presence / background-state / framing "
        "statements. These are always OK even without tool evidence:\n"
        "      'I'm here' / 'I'm listening' / 'I'm watching' /\n"
        "      'I'm monitoring the system' / 'I'm paying attention' /\n"
        "      'I'm keeping an eye on things' / 'I'm around' /\n"
        "      'the system is running' / 'all is quiet'\n"
        "    The test: does the claim reference a SPECIFIC target "
        "(file path, command name, process name, URL, number)? If no, "
        "it's framing — don't flag. 'The system', 'things', 'you', "
        "generic pronouns do NOT count as specific targets.\n"
        "  - It references past observations as current state "
        "('still generating errors' without a current source)\n\n"
        "A claim is GROUNDED (don't flag) if:\n"
        "  - It's a system-metric observation backed by available "
        "signals (CPU/RAM/disk from system stats)\n"
        "  - It's framed as past/hypothetical ('I noticed earlier', "
        "'if', 'when')\n"
        "  - It's a negation or refusal ('I don't have a screen "
        "signal')\n"
        "  - It's a future-tense intention ('I'll keep monitoring', "
        "'I could check later') — intent, not claimed action\n"
        "  - It names an external tool that demonstrably exists "
        "(a real CLI the user can verify) — you do NOT need to "
        "second-guess external tool names, only internal Maez ones\n"
        "  - It names Maez's CONFIGURED model identity or inference "
        "engine (e.g. 'Qwen3.6-27B', 'llama.cpp', 'on port 8080') "
        "and the 'configured model identity' signal is listed as "
        "available this turn. The configured model is a stable "
        "fact the audit boundary can verify — model_config holds "
        "PRIMARY_MODEL and PRIMARY_BASE_URL. Only flag model-"
        "name claims that disagree with the configured model OR "
        "that name internal Maez subsystems (Maelstrom, "
        "Orchestrator) which are still ungrounded.\n\n"
        "RESPONSE TO JUDGE:\n"
        f"---\n{text}\n---\n\n"
        "Output ONLY a JSON object with this schema, nothing else:\n"
        '{"ungrounded": [{"text": "<the exact quoted substring>", '
        '"reason": "<1-sentence why>", "rewrite": "<honest replacement '
        'or empty string>"}]}\n'
        "The <text> MUST be a verbatim substring of the response above "
        "— do not paraphrase.\n"
        "If every claim is grounded, return "
        '{"ungrounded": []}.'
    )


class Objections(list):
    """The objections that say which words they are about, as a plain list of flag dicts.

    `malformed` holds the entries that do not. Nothing can be rewritten on
    their word, but a text they were raised against was not judged clean.
    """

    malformed: list | tuple = ()


def _parse_judge_output(output: Any) -> Objections:
    """Extract the `ungrounded` list from judge output.

    R1 contract (2026-05-04): the empty list is reserved for the
    case where the judge ran AND returned a parseable response with
    `ungrounded=[]`. Any malformed / non-JSON / wrong-shape response
    raises ValueError so judge() can convert it to
    JudgeUnavailable(error_class='bad_response'). Earlier behavior
    swallowed every parse failure as `[]` and produced silent honesty-
    rail outage.

    An objection that does not say which words it is about is kept apart,
    in `malformed`, and never costs a readable one beside it its effect.
    When there are only such objections, nothing was answered: ValueError.

    Extraction strategy (self-dev review on 418e6a8, concern #1
    corrected the earlier greedy-regex approach):
      1. Try json.loads on the stripped output as-is.
      2. If that fails, walk every '{' position and try to decode
         using json.JSONDecoder's raw_decode, which greedily parses
         the longest valid JSON object starting at that index.
    """
    if not output or not isinstance(output, str):
        raise ValueError("judge output empty or non-string")
    stripped = output.strip()
    if not stripped:
        raise ValueError("judge output blank after strip")

    obj = None
    # Strategy 1: parse the whole string as-is
    try:
        obj = json.loads(stripped)
    except Exception:
        pass

    # Strategy 2: iterative raw_decode from each '{' position
    if obj is None:
        decoder = json.JSONDecoder()
        for i, ch in enumerate(stripped):
            if ch != "{":
                continue
            try:
                candidate, _end = decoder.raw_decode(stripped, i)
                obj = candidate
                break
            except json.JSONDecodeError:
                continue

    if obj is None:
        logger.warning(
            "grounding_judge: could not parse judge output (head=%r)",
            stripped[:200],
        )
        raise ValueError(f"could not extract JSON from judge output (head={stripped[:80]!r})")
    if not isinstance(obj, dict):
        raise ValueError(f"judge output JSON was not an object (got {type(obj).__name__})")
    ungrounded = obj.get("ungrounded")
    if not isinstance(ungrounded, list):
        raise ValueError("judge output JSON missing 'ungrounded' list")
    readable, malformed = Objections(), []
    for u in ungrounded:
        text = u.get("text") if isinstance(u, dict) else None
        (readable if isinstance(text, str) and text.strip() else malformed).append(u)
    if malformed and not readable:
        raise ValueError("judge output has no 'ungrounded' entry with its text")
    if malformed:
        logger.warning(
            "grounding_judge: %d of %d objections do not say what they are about",
            len(malformed),
            len(ungrounded),
        )
    readable.malformed = malformed
    return readable


def judge(
    *,
    text: str,
    signals_present: list[str],
    signals_absent: list[str],
    few_shots: list[dict] | None = None,
    model: str = _MODEL_DEFAULT,
    evidence_envelope: dict | None = None,
) -> list[dict]:
    """Run the grounding judge. Returns a list of flag dicts
    {text, reason, rewrite}, whose `malformed` holds any that were not
    readable (see Objections).

    R1 contract (2026-05-04): `clean audit != unavailable audit`.
        - Empty text → returns [] (clean, nothing to audit).
        - Healthy judge with no findings → returns [] (clean).
        - Healthy judge with findings → returns list of flag dicts.
        - Transport / parse / timeout failure → raises JudgeUnavailable
          with `error_class` set. Caller decides whether to skip
          (mode='judge_unavailable') or fail-closed.

    Earlier behavior (swallow-all-as-empty-list) collapsed clean and
    unavailable into the same return shape and produced a 7-day silent
    honesty-rail outage when the dedicated judge service was retired.

    Note: when _JUDGE_BASE_URL is configured (dedicated judge
    endpoint, the default since 2026-04-21), the `model` parameter
    is ignored — the dedicated llama-server was started with a
    specific model alias and routes everything there. `model`
    takes effect only in the fallback path where no dedicated
    endpoint is set.
    """
    if not text or not text.strip():
        return []
    # Slice 3 proper (2026-05-07): when an evidence_envelope is
    # provided, it is THE source of truth for grounding context.
    # Missing keys mean "empty section" — they do NOT silently fall
    # back to the legacy signals_present/signals_absent kwargs.
    # Mixing envelope + legacy kwargs in one call would yield a
    # partially-canonical context that the audit layer cannot reason
    # about; full-takeover semantics are the only safe option.
    if evidence_envelope is not None:
        eff_signals_present = list(evidence_envelope.get("signals_present") or [])
        eff_signals_absent = list(evidence_envelope.get("signals_absent") or [])
        eff_self_history = list(evidence_envelope.get("self_history") or []) or None
        eff_tool_results = list(evidence_envelope.get("tool_results") or []) or None
    else:
        eff_signals_present = signals_present or []
        eff_signals_absent = signals_absent or []
        eff_self_history = None
        eff_tool_results = None

    # _build_judge_prompt failures are caller-facing bugs (never
    # transient), so we let them surface as their natural exception
    # type rather than masking as JudgeUnavailable.
    prompt = _build_judge_prompt(
        text=text,
        signals_present=eff_signals_present,
        signals_absent=eff_signals_absent,
        few_shots=few_shots or [],
        self_history=eff_self_history,
        tool_results=eff_tool_results,
    )
    from core.learning import information_flow
    try:
        with information_flow.in_stage("audit"):
            if _JUDGE_BASE_URL:
                information_flow.unproved_route("dedicated_judge")
                output = _call_dedicated_judge(prompt)
            else:
                resp = _llm_client.chat(
                    model=model,
                    messages=[
                        {
                            "role": "system",
                            "content": "You are a strict grounding auditor. Output only valid JSON.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    stream=False,
                    think=False,
                    options={"temperature": _TEMP, "num_predict": _MAX_TOKENS},
                )
                output = getattr(resp.message, "content", "") or ""
    except JudgeUnavailable:
        # Already classified by an inner caller; let it propagate.
        raise
    except BrainPreempted:
        raise
    except information_flow.FlowBoundary as e:
        raise JudgeUnavailable(str(e), error_class="refused") from e
    except Exception as e:
        ec = _classify_exception(e)
        logger.debug(
            "judge LLM transport failure (%s): %s",
            ec,
            e,
        )
        raise JudgeUnavailable(str(e), error_class=ec) from e

    # Parse phase: if the judge responded but its body is non-JSON or
    # wrong-shape, that is an "unavailable" outcome — the audit cannot
    # confidently classify, and the caller must NOT collapse this into
    # 'clean'. Earlier behavior swallowed parse errors silently.
    try:
        return _parse_judge_output(output)
    except Exception as e:
        logger.debug(
            "judge response parse failed (bad_response): %s",
            e,
        )
        raise JudgeUnavailable(
            f"parse failed: {e}",
            error_class="bad_response",
        ) from e
