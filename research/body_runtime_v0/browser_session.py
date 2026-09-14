#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""One supervised Browser Body session, as a process. ISOLATED RESEARCH ONLY.

Launches the already-qualified Browser Body harness headless against a loopback
fixture, records the runtime facts a supervisor needs (the browser's own pid,
its child pids, the profile directories it opened), holds the session open, and
cleans up on exit or on the browser vanishing under it.

The harness's observation schema, target_ref, receipts and episode semantics are
imported and used unchanged. This file adds process facts and shutdown
mechanics; it adds no observation and no meaning.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.browser_body_v0 import body_node as bn  # noqa: E402
from research.browser_body_v0 import fixture_server as fs  # noqa: E402
from research.browser_body_v0 import harness as hz  # noqa: E402
from research.browser_body_v0 import isolation as iso  # noqa: E402

_STOP = {"requested": False}


def _on_term(signum, frame):
    _STOP["requested"] = True


def _emit(sink: Path, event: str, **fields):
    rec = {"schema": "body_runtime.browser_session@1", "event": event,
           "pid": os.getpid(),
           "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "mono_s": round(time.monotonic(), 6)}
    rec.update(fields)
    sink.parent.mkdir(parents=True, exist_ok=True)
    with sink.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True, separators=(",", ":"), default=str) + "\n")
    return rec


def _children(pid: int) -> list:
    """Direct children of a pid, read from /proc — no psutil dependency here."""
    out = []
    try:
        for task in Path(f"/proc/{pid}/task").iterdir():
            kids = task / "children"
            if kids.exists():
                out += [int(x) for x in kids.read_text().split()]
    except (OSError, ValueError):
        pass
    return sorted(set(out))


def _descendants(pid: int, depth: int = 6) -> list:
    """The whole descendant tree. Playwright's node driver sits between this
    process and Chromium, so the browser is a grandchild, not a child; looking
    only one level down reports no browser while one is plainly running."""
    seen, frontier = [], [pid]
    for _ in range(depth):
        nxt = []
        for p in frontier:
            for kid in _children(p):
                if kid not in seen:
                    seen.append(kid)
                    nxt.append(kid)
        if not nxt:
            break
        frontier = nxt
    return seen


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    except OSError:
        return ""


def _exe(pid: int) -> str:
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return ""


def _pid_alive(pid) -> bool | None:
    """Is the pid still a live process? A zombie is not alive for this purpose."""
    if pid is None:
        return None
    try:
        stat = Path(f"/proc/{int(pid)}/stat").read_bytes()
    except (OSError, ValueError, TypeError):
        return False
    try:
        state = stat.rsplit(b")", 1)[1].split()[0].decode()
    except (IndexError, UnicodeDecodeError):
        return True
    return state != "Z"


def _browser_pid_and_dirs(body) -> tuple:
    """The launched browser's pid and the profile directories it holds open.

    Playwright does not publish the browser pid, so it is read from /proc. The
    browser is the descendant whose exe lives in the Playwright bundle and whose
    command line is not a renderer/zygote/utility child — i.e. the one that owns
    `--user-data-dir`. The profile directories come from that process's own
    command line, which is the browser's own statement about where it writes.
    """
    bpid, dirs, candidates = None, [], []
    for pid in _descendants(os.getpid()):
        exe = _exe(pid)
        if "ms-playwright" not in exe:
            continue
        cmd = _cmdline(pid)
        parts = cmd.split("\0")
        is_child_proc = any(p.startswith("--type=") for p in parts)
        udd = [p.split("=", 1)[1] for p in parts if p.startswith("--user-data-dir=")]
        candidates.append({"pid": pid, "exe": exe, "type_child": is_child_proc,
                           "user_data_dirs": udd})
        if not is_child_proc and bpid is None:
            bpid, dirs = pid, udd
    if bpid is None and candidates:      # every candidate was a --type= child
        bpid = candidates[0]["pid"]
        dirs = candidates[0]["user_data_dirs"]
    return bpid, dirs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sink", required=True)
    ap.add_argument("--hold", type=float, default=0.0,
                    help="seconds to hold the session open after observing")
    args = ap.parse_args(argv)

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)
    iso.require_research()
    sink = Path(args.sink)

    for var in ("DISPLAY", "WAYLAND_DISPLAY"):
        if var in os.environ:
            _emit(sink, "refused", reason=f"{var} is set; this session must run headless")
            return 2

    run_dir = iso.sink(iso.RESEARCH_ROOT / "runtime" / "browser_runs" /
                       f"s{os.getpid()}_{int(time.time())}")
    run_dir.mkdir(parents=True, exist_ok=True)
    node = bn.body_node()
    srv = fs.FixtureServer(control_file=run_dir / "resume.ctl").start()
    body = hz.BrowserBody(run_dir=run_dir, allowed_origin=srv.base, node=node)
    exit_code = 0
    try:
        facts = body.launch()
        bpid, dirs = _browser_pid_and_dirs(body)
        _emit(sink, "launched", browser_pid=bpid, child_pids=_descendants(os.getpid()),
              direct_children=_children(os.getpid()),
              user_data_dirs=dirs, launch_facts=facts, fixture_origin=srv.base)

        ctx = body.new_context()
        page_id = body.new_page(ctx)
        body.goto(page_id, f"{srv.base}/a.html")
        obs = body.observe(page_id)
        _emit(sink, "observed", page_id=page_id,
              document_sha256=obs.get("document_sha256"),
              url=obs.get("url"))

        # Three independent liveness surfaces, polled together, so the report can
        # say WHICH one notices a killed browser rather than assuming the library
        # does. The OS surface is the ground truth; the other two are the
        # library's opinion and are measured against it.
        deadline = time.monotonic() + args.hold
        page = body.pages[page_id].page if page_id in body.pages else None
        while time.monotonic() < deadline and not _STOP["requested"]:
            time.sleep(1.0)
            probe = {"elapsed_s": round(args.hold - (deadline - time.monotonic()), 1)}

            try:
                probe["os_process_alive"] = _pid_alive(bpid)
            except Exception as exc:
                probe["os_process_alive"] = f"probe_failed:{type(exc).__name__}"

            try:
                probe["playwright_is_connected"] = bool(body.browser.is_connected())
            except Exception as exc:
                probe["playwright_is_connected"] = f"raised:{type(exc).__name__}"

            try:
                page.evaluate("1+1") if page is not None else None
                probe["page_operation"] = "returned"
            except Exception as exc:
                probe["page_operation"] = f"raised:{type(exc).__name__}: {str(exc)[:120]}"

            _emit(sink, "liveness_probe", **probe)

            if probe["os_process_alive"] is False:
                _emit(sink, "browser_process_gone",
                      detail="the browser pid no longer exists; the OS is the ground truth",
                      playwright_is_connected=probe["playwright_is_connected"],
                      page_operation=probe["page_operation"])
                exit_code = 5
                break
            if probe["playwright_is_connected"] is False:
                _emit(sink, "browser_disconnected",
                      detail="playwright reports the browser connection is gone")
                exit_code = 5
                break
            if str(probe["page_operation"]).startswith("raised:"):
                _emit(sink, "operation_failed_after_kill", detail=probe["page_operation"])
                exit_code = 5
                break
    except Exception as exc:
        _emit(sink, "session_error", detail=f"{type(exc).__name__}: {str(exc)[:300]}")
        exit_code = 6
    finally:
        try:
            body.close()
            _emit(sink, "cleanup", detail="harness close() returned")
        except Exception as exc:
            _emit(sink, "cleanup", detail=f"close raised: {type(exc).__name__}: {str(exc)[:160]}")
        try:
            srv.stop()
        except Exception:
            pass
        _emit(sink, "exit", exit_code=exit_code,
              residual_children=_descendants(os.getpid()))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
