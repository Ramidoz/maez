#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Direct-PipeWire consumer diagnostic. ISOLATED RESEARCH ONLY.

Does the failure belong to the portal/PipeWire screencast stream, or to the
GStreamer `pipewiresrc` consumer path? Same portal contract as every previous
run; the only architectural variable changed is the consumer.

Buffer arrival here is evidence about a transport mechanism. It is not Maez
seeing anything, it creates no SENSED record, and no pixel is retained.
"""
from __future__ import annotations

import argparse
import ctypes as C
import json
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.digital_body_v0 import screen_nerve as sn  # noqa: E402
from research.digital_body_v0 import capture_segment as cs  # noqa: E402
from research.digital_body_v0 import direct_pipewire_probe as dp  # noqa: E402


def _pod_bytes(ptr) -> bytes:
    if not ptr:
        return b""
    head = C.string_at(ptr, 8)
    size = int.from_bytes(head[0:4], "little")
    return C.string_at(ptr, 8 + ((size + 7) & ~7))


class DirectConsumer:
    """Thread-loop owned, core-synced, one input stream. Ownership follows the
    upstream contract: every `pw_*` call from this thread is made with the loop
    locked; callbacks arrive on the loop thread."""

    def __init__(self, fd: int):
        self.lib = dp.load()
        self.lib.pw_init(None, None)
        self.events: list = []
        self.core_errors: list = []
        self.stream_states: list = []
        self.param_changes: list = []
        self.buffers: list = []
        self.added_buffers = 0
        self._done_seq = None
        self._globals: dict = {}
        self._node_params: list = []
        self._keepalive: list = []

        self.tl = self.lib.pw_thread_loop_new(b"maez-research-direct", None)
        self.loop = self.lib.pw_thread_loop_get_loop(self.tl)
        self.ctx = self.lib.pw_context_new(self.loop, None, 0)
        if not self.ctx:
            raise RuntimeError("pw_context_new returned NULL")
        self.core = self.lib.pw_context_connect_fd(self.ctx, int(fd), None, 0)
        if not self.core:
            raise RuntimeError("pw_context_connect_fd returned NULL")

        def _on_done(_d, cid, seq):
            self._done_seq = int(seq)

        def _on_core_error(_d, cid, seq, res, message):
            self.core_errors.append({
                "id": int(cid), "seq": int(seq), "res": int(res),
                "message": message.decode("utf-8", "replace") if message else None,
                "observed_mono_ns": time.monotonic_ns()})

        def _on_global(_d, gid, perms, gtype, ver, props):
            self._globals[int(gid)] = dp.registry_global_record(
                global_id=gid, permissions=perms,
                type_name=gtype.decode("utf-8", "replace") if gtype else "",
                version=ver, props=_props(props), observed_mono_ns=time.monotonic_ns())

        def _props(ptr):
            out = {}
            if not ptr:
                return out
            d = ptr.contents
            for i in range(int(d.n_items)):
                it = d.items[i]
                k = it.key.decode("utf-8", "replace") if it.key else ""
                if k in dp_allow:
                    out[k] = it.value.decode("utf-8", "replace") if it.value else None
            return out

        self._cb_done = dp._DONE(_on_done)
        self._cb_err = dp._CORE_ERROR(_on_core_error)
        self._cb_glob = dp._GLOBAL(_on_global)
        self._cb_globrm = dp._GLOBAL_REMOVE(lambda d, i: None)
        self._core_ev = dp._CoreEvents(version=0, done=self._cb_done, error=self._cb_err)
        self._reg_ev = dp._RegistryEvents(version=0, global_=self._cb_glob,
                                          global_remove=self._cb_globrm)
        self._hook_core = (C.c_byte * 256)()
        self._hook_reg = (C.c_byte * 256)()
        self._hook_node = (C.c_byte * 256)()
        self._hook_stream = (C.c_byte * 256)()

        self.lib.pw_core_add_listener(self.core, C.byref(self._hook_core),
                                      C.byref(self._core_ev), None)
        self.registry = self.lib.pw_core_get_registry(self.core, dp.PW_VERSION_REGISTRY, 0)
        self.lib.pw_proxy_add_object_listener(self.registry, C.byref(self._hook_reg),
                                              C.byref(self._reg_ev), None)
        self.node = None
        self.stream = None
        self.lib.pw_thread_loop_start(self.tl)

    def sync(self, *, timeout_s=3.0) -> dict:
        self._done_seq = None
        self.lib.pw_thread_loop_lock(self.tl)
        try:
            seq = self.lib.pw_core_sync(self.core, dp.PW_ID_CORE, 0)
        finally:
            self.lib.pw_thread_loop_unlock(self.tl)
        deadline = time.monotonic() + timeout_s
        while self._done_seq is None and time.monotonic() < deadline:
            time.sleep(0.01)
        return {"requested_seq": int(seq), "done_seq": self._done_seq,
                "synchronized": self._done_seq is not None}

    def globals_snapshot(self) -> list:
        return [dict(v) for v in self._globals.values()]

    def enum_formats(self, node_id: int, *, timeout_s=3.0) -> list:
        """Bind the portal-visible Node and enumerate its EnumFormat params."""
        def _on_param(_d, seq, pid, index, nxt, param):
            raw = _pod_bytes(param)
            if not raw:
                return
            try:
                value, _ = dp.parse_pod(raw, 0)
            except Exception as exc:
                value = {"parse_error": type(exc).__name__}
            self._node_params.append({
                "param_id": int(pid), "index": int(index), "next": int(nxt),
                "pod_size_bytes": len(raw), "pod_hex": raw.hex(),
                "parsed": value, "summary": dp.summarize_format(value),
                "observed_mono_ns": time.monotonic_ns()})

        self._cb_param = dp._NODE_PARAM(_on_param)
        self._node_ev = dp._NodeEvents(version=0, param=self._cb_param)
        self.lib.pw_thread_loop_lock(self.tl)
        try:
            self.node = self.lib.pw_registry_bind(
                self.registry, int(node_id), b"PipeWire:Interface:Node",
                dp.PW_VERSION_NODE, 0)
            if self.node:
                self.lib.pw_proxy_add_object_listener(
                    self.node, C.byref(self._hook_node), C.byref(self._node_ev), None)
                self.lib.pw_node_enum_params(self.node, 0, dp.SPA_PARAM_EnumFormat,
                                             0, 0, None)
        finally:
            self.lib.pw_thread_loop_unlock(self.tl)
        if not self.node:
            return []
        self.sync(timeout_s=timeout_s)
        time.sleep(0.2)
        return list(self._node_params)

    def connect_stream(self, *, node_id: int, offer_pod: bytes, flags: int) -> dict:
        def _on_state(_d, old, new, error):
            self.stream_states.append({
                "from": dp._STREAM_STATES.get(int(old), int(old)),
                "to": dp._STREAM_STATES.get(int(new), int(new)),
                "error": error.decode("utf-8", "replace") if error else None,
                "observed_mono_ns": time.monotonic_ns()})

        def _on_param_changed(_d, pid, param):
            raw = _pod_bytes(param)
            entry = {"param_id": int(pid), "pod_size_bytes": len(raw),
                     "observed_mono_ns": time.monotonic_ns()}
            if raw:
                try:
                    v, _ = dp.parse_pod(raw, 0)
                    entry["summary"] = dp.summarize_format(v)
                except Exception as exc:
                    entry["parse_error"] = type(exc).__name__
            self.param_changes.append(entry)

        def _on_add_buffer(_d, _b):
            self.added_buffers += 1

        def _on_process(_d):
            # dequeue the newest, record descriptors only, queue straight back
            buf = self.lib.pw_stream_dequeue_buffer(self.stream)
            if not buf:
                return
            try:
                if len(self.buffers) < 12:
                    self.buffers.append(dp.buffer_facts(buf))
                else:
                    self.buffers.append({"observed_mono_ns": time.monotonic_ns(),
                                         "elided": True})
            finally:
                self.lib.pw_stream_queue_buffer(self.stream, buf)

        self._cb_state = dp._STATE_CHANGED(_on_state)
        self._cb_pchg = dp._PARAM_CHANGED(_on_param_changed)
        self._cb_addbuf = dp._ADD_BUFFER(_on_add_buffer)
        self._cb_proc = dp._PROCESS(_on_process)
        self._stream_ev = dp._StreamEvents(
            version=2, state_changed=self._cb_state, param_changed=self._cb_pchg,
            add_buffer=self._cb_addbuf, process=self._cb_proc)

        pod_buf = C.create_string_buffer(offer_pod, len(offer_pod))
        self._keepalive.append(pod_buf)
        params = (C.c_void_p * 1)(C.cast(pod_buf, C.c_void_p))
        self._keepalive.append(params)

        self.lib.pw_thread_loop_lock(self.tl)
        try:
            props = self.lib.pw_properties_new(None)
            self.stream = self.lib.pw_stream_new(self.core, b"maez-research-direct", props)
            if not self.stream:
                return {"created": False, "reason": "pw_stream_new returned NULL"}
            self.lib.pw_stream_add_listener(self.stream, C.byref(self._hook_stream),
                                            C.byref(self._stream_ev), None)
            rc = self.lib.pw_stream_connect(
                self.stream, dp.PW_DIRECTION_INPUT, int(node_id), int(flags), params, 1)
        finally:
            self.lib.pw_thread_loop_unlock(self.tl)
        return {"created": True, "connect_return": int(rc),
                "target_id": int(node_id), "flags": int(flags)}

    def close(self):
        try:
            self.lib.pw_thread_loop_lock(self.tl)
            try:
                if self.stream:
                    self.lib.pw_stream_disconnect(self.stream)
                    self.lib.pw_stream_destroy(self.stream)
                    self.stream = None
                if self.node:
                    self.lib.pw_proxy_destroy(self.node)
                    self.node = None
                if self.registry:
                    self.lib.pw_proxy_destroy(self.registry)
                    self.registry = None
            finally:
                self.lib.pw_thread_loop_unlock(self.tl)
            self.lib.pw_thread_loop_stop(self.tl)
            if self.core:
                self.lib.pw_core_disconnect(self.core)
            if self.ctx:
                self.lib.pw_context_destroy(self.ctx)
            self.lib.pw_thread_loop_destroy(self.tl)
        except Exception:
            pass


#: the same narrow identity allowlist the registry observer uses
dp_allow = dp.PROP_ALLOWLIST if hasattr(dp, "PROP_ALLOWLIST") else (
    "object.serial", "node.name", "media.class", "node.id", "object.path")


def run(*, allow_prompt: bool, seconds: float, out_dir: Path) -> dict:
    report: dict = {
        "schema_version": "screen_nerve.direct_pipewire@1",
        "provenance_class": sn.PROVENANCE_RESEARCH,
        "diagnostic_id": out_dir.name,
        "started_wall_ns": time.time_ns(),
        "consumer": "direct libpipewire pw_stream (no GStreamer)",
        "pixel_retention": ("none — buffers dequeued, descriptors recorded, queued back; "
                            "MAP_BUFFERS not set, image data never mapped"),
        "research_boundary": ("buffer arrival here is evidence about transport, not Maez "
                              "seeing; no SENSED record is created"),
    }
    session = cs.open_portal_session(allow_prompt=allow_prompt)
    consumer = None
    gst_fd = None
    try:
        report["portal"] = {
            "node_id": session.node_id,
            "screencast_version": session.screencast_version,
            "stream_props": session.stream_props,
        }
        gst_fd = session.open_remote_fd()
        if not isinstance(gst_fd, int) or gst_fd < 0:
            report["outcome"] = {"case": "D4",
                                 "meaning": "portal declined an independent remote fd"}
            return _finish(report, out_dir)
        report["fd_origin"] = "independently returned OpenPipeWireRemote for this session"

        consumer = DirectConsumer(gst_fd)
        report["core"] = {"sync": consumer.sync(timeout_s=3.0),
                          "core_errors": consumer.core_errors}
        snapshot = consumer.globals_snapshot()
        report["registry"] = {
            "globals_visible": len(snapshot),
            "visible_node_ids": sorted(g["global_id"] for g in snapshot
                                       if g["type_short"] == "Node"),
            "portal_node_present": session.node_id in {g["global_id"] for g in snapshot},
        }

        formats = consumer.enum_formats(session.node_id, timeout_s=3.0)
        report["source_formats"] = {
            "count": len(formats),
            "entries": [{k: v for k, v in f.items() if k != "parsed"} for f in formats],
        }
        offer, refusal = dp.choose_raw_offer(formats)
        report["offer"] = {"chosen": bool(offer), "refusal": refusal,
                           "summary": (offer or {}).get("summary"),
                           "pod_size_bytes": (offer or {}).get("pod_size_bytes"),
                           "pod_hex": (offer or {}).get("pod_hex")}
        if offer is None:
            report["outcome"] = {"case": "D3", "meaning":
                                 f"no compatible raw format to offer: {refusal}"}
            return _finish(report, out_dir)

        flags = dp.PW_STREAM_FLAG_AUTOCONNECT  # MAP_BUFFERS deliberately not set
        conn = consumer.connect_stream(node_id=session.node_id,
                                       offer_pod=bytes.fromhex(offer["pod_hex"]),
                                       flags=flags)
        report["stream_connect"] = dict(
            conn, flags_named=["PW_STREAM_FLAG_AUTOCONNECT"],
            direction="PW_DIRECTION_INPUT")
        if not conn.get("created") or conn.get("connect_return", 0) < 0:
            report["outcome"] = {"case": "D4", "meaning":
                                 "stream construction/connect failed before negotiation"}
        else:
            deadline = time.monotonic() + float(seconds)
            while time.monotonic() < deadline:
                if consumer.buffers:
                    break
                if any(s["to"] == "error" for s in consumer.stream_states):
                    break
                time.sleep(0.05)
            time.sleep(0.2)
            report["outcome"] = _classify(consumer)

        report["stream_states"] = consumer.stream_states
        report["param_changes"] = consumer.param_changes
        report["buffers"] = {"count": len(consumer.buffers),
                             "add_buffer_events": consumer.added_buffers,
                             "first_mono_ns": (consumer.buffers[0]["observed_mono_ns"]
                                               if consumer.buffers else None),
                             "last_mono_ns": (consumer.buffers[-1]["observed_mono_ns"]
                                              if consumer.buffers else None),
                             "facts": consumer.buffers[:6]}
        report["core_errors"] = consumer.core_errors
    finally:
        if consumer is not None:
            consumer.close()
        session.close()
        if isinstance(gst_fd, int) and gst_fd >= 0:
            try:
                os.close(gst_fd)
            except Exception:
                pass
    return _finish(report, out_dir)


def _classify(consumer) -> dict:
    err = next((s for s in consumer.stream_states if s["to"] == "error"), None)
    streamed = any(s["to"] == "streaming" for s in consumer.stream_states)
    if consumer.buffers and not err:
        return {"case": "D1", "meaning": "direct PipeWire streamed and buffers arrived"}
    if err and "target not found" in str(err.get("error") or ""):
        return {"case": "D2", "meaning": "direct PipeWire hit the same target not found"}
    if err:
        return {"case": "D_other", "meaning": "direct PipeWire failed with a different error",
                "error": err}
    if streamed and not consumer.buffers:
        return {"case": "D1_no_buffers",
                "meaning": "reached streaming state but no buffer arrived in the bound"}
    return {"case": "D_inconclusive",
            "meaning": "no error and no buffers within the bound"}


def _finish(report: dict, out_dir: Path) -> dict:
    report["ended_wall_ns"] = time.time_ns()
    path = out_dir / "diagnostic.json"
    sn.assert_isolated(path)
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    report["out_dir"] = str(out_dir)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Direct PipeWire consumer (research only)")
    parser.add_argument("--seconds", type=float, default=5.0)
    parser.add_argument("--grant", action="store_true")
    args = parser.parse_args(argv)
    try:
        cs.preflight()
        out_dir = (sn.default_sink_dir().parent / "diagnostics"
                   / f"direct-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}")
        sn.assert_isolated(out_dir / "diagnostic.json")
        out_dir.mkdir(parents=True, exist_ok=True)
        report = run(allow_prompt=args.grant, seconds=args.seconds, out_dir=out_dir)
    except cs.Refused as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}))
        return 2
    print(json.dumps({"status": "ok", "diagnostic_id": report["diagnostic_id"],
                      "out_dir": report["out_dir"], "outcome": report["outcome"],
                      "buffers": (report.get("buffers") or {}).get("count"),
                      "formats": (report.get("source_formats") or {}).get("count")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
