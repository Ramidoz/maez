# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Multi-step autonomous exploration loop for Maez (Pass 4).

Replaces the single-shot "check disk or say HEARTBEAT_OK" cycle with a real
bounded continuation loop:

    Wake -> Reason -> Act -> Observe -> Reconsider
                      ^                  |
                      +------------------+

Properties:
- Bounded to `max_steps` (default 6) and `max_wall_s` (default 90s).
- Voluntary stop on `DONE`, `HEARTBEAT_OK`, or any reply without a `TOOL_CALL:`.
- Yields IMMEDIATELY when `BrainPreempted` fires (owner message arrived) AND
  cancels any running Workshop subprocess via `cancel_active_workshop_jobs()`.
- Tracks untrusted web taint (`web_search`, `fetch_url`) across all steps in
  the session using `remember_turn_context(saw_external_web=...)` so external
  web pages cannot escalate permissions or trigger `deliver_to_owner=True`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import json
import logging
import re
import time

from core.routing.cancellable_brain_call import BrainPreempted
from core.self_dev.workshop_runtime import (
    background_workshop_scope,
    cancel_background_workshop_jobs,
    result_is_web_tainted,
)

logger = logging.getLogger("maez.autonomous_explore")

DEFAULT_MAX_STEPS: int = 6
DEFAULT_MAX_WALL_S: float = 90.0
_MAX_RESULT_CHARS: int = 4000
_WEB_TAINT_ACTIONS = frozenset({"web_search", "fetch_url", "frontier_investigate"})
_TOOL_CALL_RE = re.compile(r"TOOL_CALL:\s*(\{.*)", re.DOTALL)


@dataclass
class AutonomousSessionResult:
    stop_reason: str
    steps_taken: int = 0
    tool_total: int = 0
    tool_succeeded: int = 0
    tool_failed: int = 0
    parse_errors: int = 0
    saw_external_web: bool = False
    preempted: bool = False
    final_text: str = ""
    duration_ms: float = 0.0
    transcript: list[dict[str, object]] = field(default_factory=list)


def _strip_final_tags(text: str) -> str:
    raw = (text or "").strip()
    m = re.search(r"<final>(.*?)</final>", raw, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else raw


def parse_tool_call(text: str) -> tuple[dict[str, object] | None, str | None]:
    """Extract the first balanced JSON object after `TOOL_CALL:`.

    Returns `(call_dict, parse_error)`:
    - `(None, None)` when no `TOOL_CALL:` appears in `text`.
    - `(None, reason)` when `TOOL_CALL:` appears but cannot be parsed.
    - `({"action": ..., "params": {...}}, None)` on valid tool call.
    """
    cleaned = _strip_final_tags(text)
    m = _TOOL_CALL_RE.search(cleaned)
    if not m:
        return None, None
    tail = m.group(1).strip()
    try:
        obj, _end = json.JSONDecoder().raw_decode(tail)
    except Exception as exc:
        return None, f"invalid_json: {exc}"
    if not isinstance(obj, dict):
        return None, "tool_call_not_object"
    action = str(obj.get("action") or obj.get("capability") or obj.get("name") or "").strip()
    if not action:
        return None, "missing_action_name"
    params = obj.get("params")
    if params is None:
        params = {k: v for k, v in obj.items() if k not in ("action", "capability", "name")}
    if not isinstance(params, dict):
        return None, "params_not_object"
    return {"action": action, "params": params}, None


def _call_fingerprint(action: str, params: dict) -> str:
    payload = json.dumps({"a": action, "p": params}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def run_autonomous_session(
    *,
    seed_prompt: str,
    system_prompt: str,
    llm_step: Callable[[list[dict[str, str]]], str],
    execute_tool: Callable[[str, dict], tuple[bool, str]],
    allowed_actions: set[str] | frozenset[str],
    initial_tool_call: tuple[str, dict, bool, str] | None = None,
    initial_web_tainted: bool = False,
    max_steps: int = DEFAULT_MAX_STEPS,
    max_wall_s: float = DEFAULT_MAX_WALL_S,
) -> AutonomousSessionResult:
    """Execute a bounded, preemptible multi-step autonomous exploration session."""
    from core.actions.action_engine import remember_turn_context

    started = time.monotonic()
    deadline = started + max(5.0, float(max_wall_s))
    step_cap = max(1, min(12, int(max_steps)))
    allowed = frozenset(allowed_actions)

    res = AutonomousSessionResult(stop_reason="max_steps", saw_external_web=bool(initial_web_tainted))
    seen_fps: set[str] = set()
    messages: list[dict[str, str]] = [
        {"role": "system", "content": str(system_prompt or "")},
        {"role": "user", "content": str(seed_prompt or "")},
    ]

    if initial_tool_call is not None:
        act0, params0, ok0, out0 = initial_tool_call
        if act0 in _WEB_TAINT_ACTIONS or result_is_web_tainted(act0, out0):
            res.saw_external_web = True
        seen_fps.add(_call_fingerprint(act0, params0))
        res.steps_taken += 1
        res.tool_total += 1
        if ok0:
            res.tool_succeeded += 1
        else:
            res.tool_failed += 1
        res.transcript.append(
            {"step": res.steps_taken, "action": act0, "params": params0, "ok": ok0, "output": out0[:1200]}
        )
        messages.append(
            {
                "role": "assistant",
                "content": f"TOOL_CALL: {json.dumps({'action': act0, 'params': params0})}",
            }
        )
        messages.append(
            {
                "role": "user",
                "content": (
                    f"RESULT ({act0}, ok={ok0}):\n{out0[:_MAX_RESULT_CHARS]}\n\n"
                    "Continue exploring with another TOOL_CALL: {...} if helpful, "
                    "or stop with DONE: <brief summary of what you learned or observed>."
                ),
            }
        )

    for _iter in range(step_cap + 1):
        if time.monotonic() >= deadline:
            res.stop_reason = "wall_timeout"
            break

        try:
            raw_reply = llm_step(messages)
        except BrainPreempted:
            cancel_background_workshop_jobs()
            res.preempted = True
            res.stop_reason = "preempted"
            break
        except Exception as exc:
            logger.warning("autonomous exploration LLM step failed: %s", exc)
            res.stop_reason = f"llm_error:{type(exc).__name__}"
            break

        reply = _strip_final_tags(str(raw_reply or ""))
        if not reply:
            res.stop_reason = "empty_reply"
            break
        if reply.upper() == "HEARTBEAT_OK":
            res.final_text = reply
            res.stop_reason = "heartbeat_ok"
            break

        call, parse_err = parse_tool_call(reply)
        if parse_err is not None:
            res.parse_errors += 1
            messages.append({"role": "assistant", "content": reply[:1500]})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Your TOOL_CALL could not be parsed ({parse_err}). "
                        'Emit one valid line `TOOL_CALL: {"action":"<name>","params":{...}}` '
                        "or finish with `DONE: <summary>`."
                    ),
                }
            )
            if res.parse_errors >= 2:
                res.final_text = reply
                res.stop_reason = "parse_errors"
                break
            continue

        if call is None:
            res.final_text = reply
            res.stop_reason = "done" if reply.upper().startswith("DONE") else "voluntary_stop"
            break

        if res.steps_taken >= step_cap:
            res.final_text = reply
            res.stop_reason = "max_steps"
            break

        action = str(call["action"])
        params = dict(call["params"])
        if action not in allowed:
            messages.append({"role": "assistant", "content": reply[:1500]})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Action {action!r} is not available in this session. "
                        f"Available actions: {', '.join(sorted(allowed))}. "
                        "Choose an available action or finish with `DONE: <summary>`."
                    ),
                }
            )
            res.tool_failed += 1
            res.tool_total += 1
            res.steps_taken += 1
            continue

        fp = _call_fingerprint(action, params)
        dynamic_read = action == "workshop_process" and params.get("action") in ("tail", "list")
        if fp in seen_fps and not dynamic_read:
            messages.append({"role": "assistant", "content": reply[:1500]})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Repeat suppressed: you already ran {action} with identical parameters in this session. "
                        "Try something different or finish with `DONE: <summary>`."
                    ),
                }
            )
            continue
        if action == "workshop_write":
            # Mutating workspace invalidates prior exec/read fingerprints so Maez can edit -> re-run!
            seen_fps.clear()
        seen_fps.add(fp)

        if action in _WEB_TAINT_ACTIONS:
            res.saw_external_web = True

        # Enforce remaining wall-clock budget BEFORE invoking a tool (watchdog safety!).
        rem_wall = deadline - time.monotonic()
        if rem_wall <= 2.0:
            res.stop_reason = "wall_timeout"
            break
        if action == "workshop_exec":
            req_to = int(params.get("timeout_s", 30) or 30)
            params["timeout_s"] = max(1, min(req_to, int(rem_wall - 1.5)))

        res.steps_taken += 1
        res.tool_total += 1
        try:
            with background_workshop_scope(), remember_turn_context(
                saw_external_web=res.saw_external_web
            ):
                ok, output = execute_tool(action, params)
        except BrainPreempted:
            cancel_background_workshop_jobs()
            res.preempted = True
            res.stop_reason = "preempted"
            break
        except Exception as exc:
            ok = False
            output = f"ERROR: {type(exc).__name__}: {exc}"

        out_text = str(output or "")
        if result_is_web_tainted(action, out_text):
            res.saw_external_web = True
        if ok:
            res.tool_succeeded += 1
        else:
            res.tool_failed += 1

        res.transcript.append(
            {
                "step": res.steps_taken,
                "action": action,
                "params": params,
                "ok": bool(ok),
                "output": out_text[:1200],
            }
        )
        messages.append({"role": "assistant", "content": reply[:1500]})
        messages.append(
            {
                "role": "user",
                "content": (
                    f"RESULT ({action}, ok={ok}):\n{out_text[:_MAX_RESULT_CHARS]}\n\n"
                    f"Step {res.steps_taken}/{step_cap}. Continue with another TOOL_CALL: {{...}} "
                    "to follow up, debug, or experiment — or finish with DONE: <concise summary>."
                ),
            }
        )

    res.duration_ms = (time.monotonic() - started) * 1000.0
    return res
