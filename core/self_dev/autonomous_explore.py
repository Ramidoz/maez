# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Preemptible autonomous exploration over the measured llama.cpp window."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import json
import logging
import re
import time

from core.cognition import capability_discovery as discovery
from core.routing.cancellable_brain_call import BrainPreempted
from core.routing.generation_boundary import length_feedback, prompt_size
from core.routing.llm_client import visible_content
from core.self_dev.workshop_runtime import (
    background_workshop_scope,
    cancel_background_workshop_jobs,
    result_is_web_tainted,
)

logger = logging.getLogger("maez.autonomous_explore")

_WEB_TAINT_ACTIONS = frozenset({"web_search", "fetch_url", "frontier_investigate", "consult_frontier"})
_TOOL_CALL_RE = re.compile(r"TOOL_CALL\s*[:=]\s*(.*)", re.DOTALL)


@dataclass
class AutonomousSessionResult:
    stop_reason: str
    steps_taken: int = 0
    tool_total: int = 0
    tool_succeeded: int = 0
    tool_failed: int = 0
    truncations: int = 0
    feedback: str = ""
    parse_errors: int = 0
    failed_request: bool = False
    saw_external_web: bool = False
    preempted: bool = False
    final_text: str = ""
    duration_ms: float = 0.0
    transcript: list[dict[str, object]] = field(default_factory=list)


def _strip_final_tags(text: str) -> str:
    raw = (text or "").strip()
    m = re.fullmatch(r"<final>(.*?)</final>", raw, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else raw


def parse_tool_call(text: str) -> tuple[dict[str, object] | None, str | None]:
    """Extract the first balanced JSON object after `TOOL_CALL:`.

    Returns `(call_dict, parse_error)`:
    - `(None, None)` when no `TOOL_CALL:` appears in `text`.
    - `(None, reason)` when `TOOL_CALL:` appears but cannot be parsed.
    - `({"action": ..., "params": {...}}, None)` on valid tool call.
    """
    return _parse_visible_call(_strip_final_tags(visible_content(text)))


def _parse_visible_call(cleaned):
    m = _TOOL_CALL_RE.search(cleaned)
    if not m:
        from core.cognition.capability_nomination import has_tool_control

        if has_tool_control(cleaned):
            return None, "malformed_tool_control"
        return None, None
    tail = m.group(1).strip()
    try:
        obj, end = json.JSONDecoder().raw_decode(tail)
    except Exception as exc:
        return None, f"invalid_json: {exc}"
    if not isinstance(obj, dict):
        return None, "tool_call_not_object"
    from core.search.query import (
        ambiguous_search_call,
        ambiguous_search_params,
        loads_strict_json,
        trailing_search_declaration,
    )

    try:
        obj = loads_strict_json(tail[:end])
    except ValueError:
        return None, "ambiguous_search_call"
    if ambiguous_search_call(obj, allow_flat=True):
        return None, "ambiguous_search_call"
    selector = "action" if obj.get("action") else "capability" if obj.get("capability") else "name"
    action = obj.get(selector)
    if not isinstance(action, str) or not action.strip():
        return None, "missing_action_name"
    action = action.strip()
    if not discovery.NAME.fullmatch(action):
        return None, "invalid_action_name"
    params = obj.get("params")
    if action in discovery.INSPECTIONS or action == "consult_frontier":
        params = discovery.call_params(obj, selector=selector)
    elif params is None:
        params = {k: v for k, v in obj.items() if k not in ("action", "capability", "name")}
    if not isinstance(params, dict):
        return None, "params_not_object"
    if ambiguous_search_params(action, params) or (
        action in ("web_search", "fetch_url", "consult_frontier")
        and (
            trailing_search_declaration(cleaned[:m.start()])
            or trailing_search_declaration(tail[end:])
        )
    ):
        return None, "ambiguous_search_call"
    return {"action": action, "params": params}, None


def _call_fingerprint(action: str, params: dict) -> str:
    if action in ("consult_frontier", "workshop_skill", "workshop_apprentice"):
        from core.actions.action_identity import execution_fingerprint

        return execution_fingerprint(action, params)
    if action in ("web_search", "fetch_url") and "wondering_id" in params:
        params = {k: v for k, v in params.items() if k != "wondering_id"}
    payload = json.dumps({"a": action, "p": params}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _page_result(action, params, output):
    """Page file contents, never the serialized JSON (escapes aren't file offsets)."""
    if action == "consult_frontier":
        from core.routing.web_containment import frontier_prefix
        if page := frontier_prefix(output):
            return page
    if action == "fetch_url":
        from core.infra.bounded_text import page_prefix
        page = page_prefix(output)
        if page:
            return page
    if action == "workshop_read":
        try:
            page = json.loads(output)
        except ValueError:
            page = None
        if isinstance(page, dict) and isinstance(page.get("content"), str):
            text = page["content"]
            offset = int(page.get("offset", params.get("offset", 0)))
            byte_mode = page.get("offset_unit") == "bytes"

            def render(n):
                prefix = text[:n]
                consumed = len(prefix.encode()) if byte_mode else n
                return json.dumps(
                    {
                        **page,
                        "content": prefix,
                        "truncated": True,
                        "omitted_chars": len(text) - n,
                        "next_offset": offset + consumed,
                        "resume": "workshop_read with offset=next_offset",
                    },
                    ensure_ascii=False,
                )

            def receipt(n):
                prefix = text[:n]
                consumed = len(prefix.encode()) if byte_mode else n
                return (
                    f"workshop_read omitted {len(text) - n} characters. Resume at "
                    f"offset={offset + consumed} ({'bytes' if byte_mode else 'chars'})."
                )

            return len(text), render, receipt

    def receipt(n):
        note = f"{len(output) - n} characters omitted at context boundary"
        if action == "workshop_read":
            note += f", workshop_read offset={int(params.get('offset', 0)) + n} chars"
        return note

    def render(n):
        return f"{output[:n]}\n[{receipt(n)}]"

    return len(output), render, receipt


def _largest_page(size, fits):
    """Return the length of a measured fitting prefix, including its resume receipt."""
    low, high = 0, size
    while low < high:
        mid = (low + high + 1) // 2
        if fits(mid):
            low = mid
        else:
            high = mid - 1
    return low


def fit_native_replay(block, *, action, system, ordinary, selected, completion_tokens=None,
                      count_tokens=None):
    """Fit deferred native observations after wakeups and the manifest are present.

    Keep the host provenance header intact. Never submit a permissioned-history
    lease to an auxiliary tokenizer. Count the ordinary frame and bound the
    alternative user text by its UTF-8 byte size on the byte-fallback tokenizer.
    """
    from core.routing import generation_boundary as budget

    header, sep, output = block.partition("\n")
    if not sep or not header.startswith("[YOUR "):
        header, output = "", block
    else:
        header += sep
    size, render, receipt = _page_result(action, {}, output)
    withheld = f"[DEFERRED OBSERVATION] {receipt(0)}"
    capacity = budget.context_window()
    if capacity is None:
        return withheld

    count = count_tokens or budget.prompt_size

    def measure(prompt):
        return count(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ]
        )

    def fits(candidate):
        addition = "\n" + candidate
        if measure(ordinary + addition) + reserve > capacity:
            return False
        return selected == ordinary or (
            measure(addition) + len(selected.encode("utf-8")) + reserve <= capacity
        )

    try:
        minimum = count([{"role": "user", "content": "<final>DONE</final>"}])
        reserve = max(minimum, completion_tokens) if type(completion_tokens) is int else minimum
        if fits(block):
            return block
        if not fits(header + render(0)):
            reserve = minimum
            if not fits(header + render(0)):
                return withheld if fits(withheld) else ""
        n = _largest_page(size, lambda length: fits(header + render(length)))
        return header + render(n)
    except BrainPreempted:
        raise
    except Exception:
        # Keep only the numeric cursor on measurement failure, never the file.
        logger.warning("Native result measurement unavailable")
        return withheld


def run_autonomous_session(
    *,
    seed_prompt: str,
    system_prompt: str,
    llm_step: Callable[[list[dict[str, str]]], object],
    execute_tool: Callable[[str, dict], tuple[bool, str] | tuple[bool, str, tuple | None]],
    allowed_actions: set[str] | frozenset[str],
    initial_tool_call: tuple[str, dict, bool, str] | None = None,
    first_nomination: Callable[[str, object], tuple[str, dict, bool, str] | None] | None = None,
    linked_nomination: Callable[[str, object], tuple[str, dict, bool, str] | None] | None = None,
    initial_completion_tokens: int | None = None,
    initial_web_tainted: bool = False,
    initial_feedback: str = "",
    prefix_messages: tuple | list = (),
    external_actions: frozenset[str] = frozenset(),
    visible_control: Callable[[str, bool], str] | None = None,
    n_ctx: int | None = None,
    require_window: bool = False,
    count_tokens: Callable = prompt_size,
    on_progress: Callable[[], None] | None = None,
    boundary_check: Callable[[], str | None] | None = None,
    max_steps: int | None = None,
    max_wall_s: float | None = None,
) -> AutonomousSessionResult:
    """Only explicit legacy callers impose a step or wall budget."""
    from core.actions.action_engine import remember_turn_context

    started = time.monotonic()
    res = AutonomousSessionResult(stop_reason="", saw_external_web=initial_web_tainted)
    seen: dict[str, int | None] = {}
    skill_views = {name: discovery.SkillViews() for name in discovery.WORKSHOP_PROCEDURES}
    failures: set[str] = set()
    page_note = ""
    minimum = None
    messages = [
        {"role": "system", "content": system_prompt},
        *prefix_messages,
        {"role": "user", "content": seed_prompt},
    ]

    def stopped():
        if not res.stop_reason and boundary_check:
            res.stop_reason = boundary_check() or ""
        if (
            not res.stop_reason
            and max_wall_s is not None
            and time.monotonic() - started >= max_wall_s
        ):
            res.stop_reason = "wall_timeout"
        return bool(res.stop_reason)

    def fits(reserve=None):
        nonlocal minimum
        # Keep enough space for a framed DONE even when usage is absent.
        # Check for owner arrivals between calls to the local tokenizer.
        if stopped():
            return False
        if n_ctx is None:
            if require_window:
                res.stop_reason = "context_unavailable"
                res.feedback += " Loaded n_ctx unavailable. Continuation paused."
                return False
            return True
        try:
            if minimum is None:
                minimum = count_tokens([{"role": "user", "content": "<final>DONE</final>"}])
                if stopped():
                    return False
            room = max(minimum, reserve) if type(reserve) is int else minimum
            return count_tokens(messages) + room <= n_ctx
        except BrainPreempted:
            raise
        except Exception as exc:
            res.stop_reason = "context_unavailable"
            res.feedback += f" Could not measure the continuation prompt ({type(exc).__name__})."
            return False

    def exhausted():
        if not res.stop_reason:
            res.stop_reason = "context_exhausted"
            res.feedback += f" No room for the next request within n_ctx={n_ctx}."

    def observed(action, params, ok, output, reply, reserve, public_status=None, *, from_receipt=False):
        nonlocal page_note
        page_note = ""
        if action == "consult_frontier":
            ok = ok and bool(output.strip()) and (
                public_status is None or public_status[:1] == ("results",)
            )
            res.failed_request |= not ok
        res.steps_taken += 1
        res.tool_total += 1
        res.tool_succeeded += int(ok)
        res.tool_failed += int(not ok)
        res.saw_external_web |= action in external_actions or action in _WEB_TAINT_ACTIONS or result_is_web_tainted(
            action, output
        )
        if action == "organ_forge":
            res.failed_request |= not ok
        if action in skill_views:
            res.failed_request |= not ok
            skill_views[action].record(seen, _call_fingerprint(action, params), params, ok=ok)
        if action == "workshop_write":
            seen.clear()
        private = discovery.private_inspection(action, ok)
        # An initial receipt with withheld arguments cannot identify a
        # subsequent request for the default view.
        if not (from_receipt and private and not ok and not params):
            seen[_call_fingerprint(action, params)] = params.get("wondering_id")
        failures.clear()
        if action == "consult_frontier":
            params = {}
            reply = "[consult_frontier arguments omitted]"
        elif private:
            params = {}
            reply = "[inspection arguments omitted]"
        elif action in ("web_search", "fetch_url"):
            from core.search.query import web_receipt_params

            res.failed_request |= not ok
            params = web_receipt_params(action, params, completed=ok, status=public_status)
            reply = "TOOL_CALL: " + json.dumps(dict(action=action, params=params), ensure_ascii=False)
        res.transcript.append(
            dict(step=res.steps_taken, action=action, params=params, ok=ok, output=output)
        )
        if stopped():
            return
        if on_progress:
            on_progress()
        messages.append({"role": "assistant", "content": reply})
        prefix = f"RESULT ({action}, ok={ok}). Continue with TOOL_CALL or finish with DONE.\n"
        from core.routing import web_containment

        contained = action in web_containment.WEB_TOOLS or action in skill_views
        nonce = web_containment.new_nonce() if contained else None
        messages.append({"role": "user", "content": ""})

        def show(text, *, final=False):
            messages[-1]["content"] = prefix + web_containment.render_tool_text(
                action, text, path="autonomous_explore", nonce=nonce, emit=final,
            )

        show(output)
        if fits(reserve):
            show(output, final=True)
            return
        if res.stop_reason:
            return
        size, render, receipt = _page_result(action if ok else "", params, output)
        # Fit the complete envelope. Never cut the closing marker or emit a
        # receipt for an intermediate candidate measured by the tokenizer.
        show(render(0))
        if not fits(reserve):
            reserve = minimum
            show(output)
            if fits():
                show(output, final=True)
                return
            show(render(0))
            if not fits():
                page_note = receipt(0)
                exhausted()
                return

        def page_fits(length):
            show(render(length))
            return fits(reserve)

        n = _largest_page(size, page_fits)
        if not res.stop_reason:
            show(render(n), final=True)
            page_note = receipt(n)

    def correction(kind, reply, feedback, *, action=None, failed=True):
        # Keep failed steps in the count. A corrected local typo can still
        # yield evidence, but a rejected external or malformed request sticks.
        unverified = action is None or action in _WEB_TAINT_ACTIONS or action in external_actions
        if failed:
            res.tool_failed += 1
            res.tool_total += 1
            res.steps_taken += 1
            res.failed_request |= unverified
        if kind in failures:
            res.stop_reason = kind
            res.feedback = feedback
            return
        failures.add(kind)
        # No request in this branch has passed public-topic screening.
        if unverified or action in discovery.INSPECTIONS:
            reply = "[unexecuted tool request omitted]"
        messages.extend([{"role": "assistant", "content": reply}, {"role": "user", "content": feedback}])

    def run():
        nonlocal first_nomination
        if initial_tool_call is not None:
            act, params, ok, output = initial_tool_call
            reply = "TOOL_CALL: " + json.dumps(dict(action=act, params=params), ensure_ascii=False)
            observed(act, params, ok, output, reply, initial_completion_tokens, from_receipt=True)
        if initial_feedback:
            res.feedback = initial_feedback
            messages[-1]["content"] += "\n" + initial_feedback

        while not stopped():
            if not fits():
                exhausted()
                return
            if stopped():
                return
            try:
                response = llm_step(messages)
            except BrainPreempted:
                raise
            except Exception as exc:
                res.stop_reason = f"llm_error:{type(exc).__name__}"
                logger.warning("autonomous exploration %s", res.stop_reason)
                return
            note = length_feedback(response)
            if note:
                res.truncations += 1
                res.feedback = note
                if stopped():
                    return
                if "length" in failures:
                    res.stop_reason = "length"
                    return
                # Do not replay a cut write (or fill the very window it exhausted).
                failures.add("length")
                # Retain the current task and its observed outcomes. Historical
                # replay is optional on repair, its taint remains in force.
                if prefix_messages and messages[1 : 1 + len(prefix_messages)] == list(
                    prefix_messages
                ):
                    del messages[1 : 1 + len(prefix_messages)]
                messages[-1]["content"] += "\n" + note
                continue
            if stopped():
                return
            res.feedback = ""
            text = (
                visible_content(response)
                if isinstance(response, str)
                else getattr(getattr(response, "message", None), "content", "")
            )
            reply = _strip_final_tags(text)
            if visible_control is not None:
                reply = visible_control(reply, res.saw_external_web)
            if not reply:
                res.stop_reason = "empty_reply"
                return
            if reply.upper() == "HEARTBEAT_OK":
                res.final_text, res.stop_reason = reply, "heartbeat_ok"
                return
            call, err = _parse_visible_call(reply)
            if err:
                res.parse_errors += 1
                correction(
                    "parse_errors",
                    reply,
                    f"Invalid TOOL_CALL ({err}). Send one complete JSON object or DONE.",
                )
                continue
            if call is None:
                res.final_text = reply
                res.stop_reason = "done" if reply.upper().startswith("DONE") else "voluntary_stop"
                return
            if max_steps is not None and res.steps_taken >= max_steps:
                res.stop_reason = "max_steps"
                return
            action, params = str(call["action"]), dict(call["params"])
            if action not in allowed_actions:
                correction(
                    "unavailable_action",
                    reply,
                    f"Action unavailable. Available: {', '.join(sorted(allowed_actions))}.",
                    action=action,
                )
                continue
            repeatable = (
                action == "workshop_process" and params.get("action") in ("tail", "list")
            ) or (action == "workshop_write" and params.get("mode") == "append")
            fingerprint = _call_fingerprint(action, params)
            if not repeatable and fingerprint in seen:
                # Suppression of an identical request is neutral. Changing
                # its link cannot transfer credit or force another dispatch.
                wid = params.get("wondering_id")
                correction(
                    "repeated_call",
                    reply,
                    f"Repeated identical {action} suppressed. Try a different call or DONE.",
                    action=action,
                    failed=("wondering_id" in params and (type(wid) is not int or wid != seen[fingerprint])),
                )
                continue
            if stopped():
                return
            if on_progress:
                on_progress()
            if stopped():
                return
            res.saw_external_web |= action in external_actions or action in _WEB_TAINT_ACTIONS
            public_status = None
            from_receipt = first_nomination is not None
            try:
                with (
                    background_workshop_scope(),
                    remember_turn_context(saw_external_web=res.saw_external_web),
                ):
                    if first_nomination is not None:
                        # A repair of a cut first turn has not yet earned the
                        # pass-bound receipt required to start a session.
                        admitted = first_nomination(reply, response)
                        if admitted is None:
                            res.stop_reason = "nomination_refused"
                            return
                        action, params, ok, output = admitted
                        first_nomination = None
                    elif (action in ("web_search", "fetch_url") and "wondering_id" in params
                          and linked_nomination is not None):
                        # The same parser, pass identity and durable receipt as
                        # the first choice. No inferred link on later calls.
                        admitted = linked_nomination(reply, response)
                        if admitted is None:
                            ok, output = False, "Linked nomination unavailable"
                        else:
                            action, params, ok, output = admitted
                    else:
                        # A handler may complete with a policy refusal. Preserve
                        # that distinction for replay without changing counts.
                        ok, output, *status = execute_tool(action, params)
                        public_status = status[0] if status else None
            except BrainPreempted:
                raise
            except Exception as exc:
                # Unhandled transport errors can include sensitive arguments.
                ok = False
                output = ("route_unavailable: consultation failed" if action == "consult_frontier"
                          else f"ERROR: {type(exc).__name__}: {exc}")
            reserve = getattr(response, "completion_tokens", None)
            observed(
                action,
                params,
                bool(ok),
                str(output or ""),
                reply,
                reserve,
                public_status,
                from_receipt=from_receipt,
            )

    try:
        run()
    except BrainPreempted:
        cancel_background_workshop_jobs()
        res.preempted = True
        res.stop_reason = "preempted"
    if page_note and res.feedback:
        res.feedback += " " + page_note
    res.duration_ms = (time.monotonic() - started) * 1000
    return res
