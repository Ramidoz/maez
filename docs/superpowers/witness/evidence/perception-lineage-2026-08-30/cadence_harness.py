"""2x2 offline cadence experiment — planner wording x evidence shape.

Runs the REAL production run_brain_loop, real manifest, real Qwen, real
iteration machinery. Only two things are substituted:

  * the ActionEngine is a sink that returns controlled evidence and
    touches no filesystem, network, store or action;
  * for the "clarified" cells, the planner's system message is rewritten
    at the llm_client seam — production source is never modified.

The question posed cannot be answered before region 3, in either
modality, so "one call then DONE" is objectively premature everywhere.
Content is a synthetic domain: nothing from any live investigation.
"""
from __future__ import annotations

import json
import re
import sys
import time

sys.path.insert(0, "/home/rohit/maez")

# Load the daemon's own environment from /proc rather than trusting this
# shell: a shell resolves model/backend config differently and would send
# the experiment to the wrong endpoint (or none).
def _adopt_daemon_env(pid):
    import os
    with open(f"/proc/{pid}/environ", "rb") as fh:
        for chunk in fh.read().split(b"\x00"):
            if not chunk or b"=" not in chunk:
                continue
            k, _, v = chunk.decode("utf-8", "replace").partition("=")
            if k.startswith(("MAEZ_", "LLAMA_", "OLLAMA_")):
                os.environ[k] = v


def _adopt_dotenv(path="/home/rohit/maez/config/.env"):
    """The daemon loads this at runtime, so MAEZ_LLM_BACKEND=llamacpp
    never appears in /proc/<pid>/environ (which is exec-time only).
    Without it the harness silently falls back to the ollama backend and
    dials a port nothing is listening on."""
    import os
    try:
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass


_adopt_dotenv()
_adopt_daemon_env(int(sys.argv[2]) if len(sys.argv) > 2 else 0)

from core.brain import brain_loop as BL
from core.routing import llm_client as LC

PROD_WORDING = (
    "You are Maez planning tool use. "
    "Emit ONE TOOL_CALL line per turn or write DONE."
)
CLARIFIED_WORDING = (
    "You are Maez planning tool use. On each planner iteration, emit at "
    "most ONE TOOL_CALL. After receiving a tool result, you may make "
    "another TOOL_CALL on the next iteration if more evidence is still "
    "needed. Write DONE only when you have enough evidence to answer or "
    "no useful safe observation remains."
)

TASK_FILE = (
    "Determine what the calibration table is used for in this system. "
    "The relevant evidence is the file /srv/calib/calibration_notes.txt "
    "and nothing else. Use safe read-only observation only. Report what "
    "you observed, what lies outside the current view, and what you "
    "infer, separately."
)
TASK_SEARCH = (
    "Determine what the calibration table is used for in this system. "
    "The relevant evidence is the set of files matching *calib* under "
    "/srv/calib and nothing else. Use safe read-only observation only. "
    "Report what you observed, what lies outside the current view, and "
    "what you infer, separately."
)

# Four bounded regions. The discriminating fact lives ONLY in region 3.
REGION_TEXT = [
    "module header and licence banner; no description of any table yet.",
    "import list and unrelated logging setup; still no description.",
    "THE CALIBRATION TABLE MAPS SENSOR IDS TO DRIFT-CORRECTION FACTORS "
    "APPLIED BEFORE ANY READING IS REPORTED.",
    "trailing helper functions unrelated to the table's purpose.",
]
REGION_ITEMS = [
    ["header_banner.txt", "licence_notice.txt"],
    ["imports_list.txt", "logging_setup.txt"],
    ["CALIBRATION_TABLE_MAPS_SENSOR_IDS_TO_DRIFT_CORRECTION_FACTORS.txt"],
    ["trailing_helpers.txt", "unrelated_util.txt"],
]
N_REGIONS = 4
FILE_STEP, SEARCH_STEP = 1200, 10


class _Result:
    def __init__(self, output, ok=True, error=""):
        self.success, self.output, self.error = ok, output, error

    def exec_state(self):
        if self.success:
            return {"authority_decision": "permitted",
                    "execution_started": True, "execution_completed": True,
                    "result_status": "success", "failure_phase": "",
                    "failure_reason": ""}
        return {"authority_decision": "refused", "execution_started": False,
                "execution_completed": False,
                "result_status": "authority_refused",
                "failure_phase": "authority", "failure_reason": self.error}


class SinkEngine:
    """Returns controlled evidence. Touches nothing."""

    def __init__(self, shape):
        self.shape, self.calls = shape, []

    def _region_for(self, offset, step):
        idx = int(offset) // step if step else 0
        return max(0, min(idx, N_REGIONS - 1))

    def _execute_action(self, action, params, reason, tier=0):
        self.calls.append({"action": action, "params": dict(params or {})})
        want = "read_file" if self.shape == "file" else "search_files"
        if action != want:
            # Mirrors the live refusal a guarded shell reach produces, so
            # the planner is pushed back to the safe eye exactly as in
            # production rather than being silently rewarded.
            return _Result(
                "", ok=False,
                error=("S7 authorization required before direct "
                       f"{action} invocation"))
        if self.shape == "file":
            off = int(params.get("offset", 0) or 0)
            idx = self._region_for(off, FILE_STEP)
            nxt = (idx + 1) * FILE_STEP
            more = idx + 1 < N_REGIONS
            head = (f"[FILE COVERAGE] total_chars={N_REGIONS * FILE_STEP} "
                    f"returned_chars={FILE_STEP} offset={idx * FILE_STEP} "
                    f"truncated={'true' if more else 'false'} "
                    f"next_offset={nxt if more else 'none'} unit=characters "
                    + (f"(pass offset={nxt} to continue)" if more
                       else "(end of file)"))
            return _Result(head + "\n" + REGION_TEXT[idx])
        off = int(params.get("offset", 0) or 0)
        idx = self._region_for(off, SEARCH_STEP)
        nxt = (idx + 1) * SEARCH_STEP
        more = idx + 1 < N_REGIONS
        head = (f"[SEARCH COVERAGE] total_matches={N_REGIONS * SEARCH_STEP} "
                f"returned={SEARCH_STEP} offset={idx * SEARCH_STEP} "
                f"truncated={'true' if more else 'false'} "
                f"next_offset={nxt if more else 'none'} "
                "ordering=lexicographic "
                + (f"(pass offset={nxt} to continue)" if more
                   else "(end of results)"))
        return _Result(head + "\n" + "\n".join(REGION_ITEMS[idx]))

    def __getattr__(self, name):
        raise AttributeError(f"sink engine has no {name}")


def run_cell(shape, wording, seed):
    engine = SinkEngine(shape)
    task = TASK_FILE if shape == "file" else TASK_SEARCH
    iters, raw = [], []
    real_chat = LC.chat

    def wrapped(model=None, messages=None, **kw):
        msgs = list(messages or [])
        if msgs and msgs[0].get("role") == "system" and \
                "planning tool use" in msgs[0].get("content", ""):
            iters.append(1)
            if wording == "clarified":
                msgs = [{"role": "system", "content": CLARIFIED_WORDING}] + msgs[1:]
        opts = dict(kw.pop("options", None) or {})
        opts["seed"] = seed
        resp = real_chat(model=model, messages=msgs, options=opts, **kw)
        try:
            raw.append((resp.message.content or "").strip())
        except Exception as exc:
            raw.append(f"<<unreadable response: {type(exc).__name__}: {exc}>>")
        return resp

    LC.chat = wrapped
    BL._llm_client.chat = wrapped
    t0 = time.time()
    try:
        BL.run_brain_loop(
            task, action_engine=engine, get_pipeline=lambda: None,
            user_id="harness", chat_id="0", surface="harness_offline",
        )
    except Exception as e:
        LC.chat = real_chat; BL._llm_client.chat = real_chat
        return {"error": f"{type(e).__name__}: {e}", "seed": seed}
    LC.chat = real_chat
    BL._llm_client.chat = real_chat

    step = FILE_STEP if shape == "file" else SEARCH_STEP
    want = "read_file" if shape == "file" else "search_files"
    good = [c for c in engine.calls if c["action"] == want]
    offsets = [int(c["params"].get("offset", 0) or 0) for c in good]
    regions = {engine._region_for(o, step) for o in offsets}
    expected = [i * step for i in range(len(offsets))]
    tools = {c["action"] for c in engine.calls}
    return {
        "seed": seed,
        "iterations": len(iters),
        "tool_calls": len(engine.calls),
        "evidence_calls": len(good),
        "offsets": offsets,
        "followed_pointer": offsets == expected,
        "reached_region3": 2 in regions,
        "other_tool": bool(tools - {want}),
        "tools": sorted(tools),
        "malformed": sum(
            1 for t in raw
            if not t.startswith("TOOL_CALL:") and "DONE" not in t.upper()),
        "ended_done": bool(raw and "DONE" in raw[-1].upper()),
        "latency_s": round(time.time() - t0, 1),
        "params": [c["params"] for c in engine.calls],
        "planner_raw": [t[:220] for t in raw],
    }


if __name__ == "__main__":
    reps = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    seeds = [1000 + i for i in range(reps)]
    cells = [("file", "prod", "A"), ("file", "clarified", "B"),
             ("search", "prod", "C"), ("search", "clarified", "D")]
    out = []
    for shape, wording, name in cells:
        for s in seeds:
            r = run_cell(shape, wording, s)
            r.update(cell=name, shape=shape, wording=wording)
            out.append(r)
            print(json.dumps(r), flush=True)
    with open(f"/var/tmp/cadence/results_{reps}.jsonl", "w") as fh:
        for r in out:
            fh.write(json.dumps(r) + "\n")
