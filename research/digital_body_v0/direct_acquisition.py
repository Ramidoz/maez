#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Direct libpipewire acquisition backend for Native Visual Sensor V0.

ISOLATED RESEARCH ONLY. Not canonical activation.

Adopted after the D1 result: the portal/PipeWire source streams cleanly to a
direct consumer, so `pipewiresrc` leaves the acquisition path for this organ.
Why it failed — consumer change or format-offer change — stays **UNKNOWN** and
is not pursued.

The shape, unchanged from D1:

    ScreenCast portal → OpenPipeWireRemote → pw_context_connect_fd
    → source SPA_PARAM_EnumFormat census
    → select a source-offered modifier-free raw format
    → pw_stream → pw_stream_connect

Three rules the callback obeys, and they are the whole design:

1. **Copy before requeue.** PipeWire owns and recycles its pool. A selected
   frame's valid payload is copied into Maez-owned memory *before*
   `pw_stream_queue_buffer`, and no pointer into a PipeWire buffer survives it.
2. **The callback stays small.** It maps, validates, copies and requeues.
   Hashing, canonical packing, PNG encoding and disk I/O all happen afterwards
   on the owned copy, so source delivery never waits for compression.
3. **Sampling is a sensor policy, not a consequence of delivery.** The source
   delivered ~47 buffers/s in D1; the sensor still answers its own scheduled
   slots. Every other buffer is UNCOUNTED_BY_POLICY — not a dropped
   observation.
"""
from __future__ import annotations

import ctypes as C
import hashlib
import threading
import time

from research.digital_body_v0 import direct_pipewire_probe as dp
from research.digital_body_v0 import pw_transport as pt
from research.digital_body_v0 import screen_nerve as sn

ACQUISITION_BACKEND = "direct_pipewire"
CANONICAL_CONVERSION_ID = sn.CANON_PACK_ID

#: MAP_BUFFERS is required to read payload bytes at all. RT_PROCESS is
#: deliberately NOT set: this callback allocates (it copies), which is exactly
#: what a real-time callback must not do.
STREAM_FLAGS = dp.PW_STREAM_FLAG_AUTOCONNECT | dp.PW_STREAM_FLAG_MAP_BUFFERS
STREAM_FLAG_NAMES = ("PW_STREAM_FLAG_AUTOCONNECT", "PW_STREAM_FLAG_MAP_BUFFERS")


def _pod_bytes(ptr) -> bytes:
    if not ptr:
        return b""
    size = int.from_bytes(C.string_at(ptr, 8)[0:4], "little")
    return C.string_at(ptr, 8 + ((size + 7) & ~7))


class SelectedFrame:
    """A frame the sensor policy accepted, owned entirely by Maez.

    Constructed inside the process callback from a copy, so every field here
    remains valid after the PipeWire buffer has been recycled.
    """

    __slots__ = ("payload", "facts", "header", "arrival_mono_ns", "arrival_wall_ns",
                 "slot", "delivery_sequence", "ranges", "block")

    def __init__(self, *, payload, facts, header, arrival_mono_ns, arrival_wall_ns,
                 slot, delivery_sequence, ranges, block):
        self.payload = payload
        self.facts = facts
        self.header = header
        self.arrival_mono_ns = arrival_mono_ns
        self.arrival_wall_ns = arrival_wall_ns
        self.slot = slot
        self.delivery_sequence = delivery_sequence
        self.ranges = ranges
        self.block = block


class DirectAcquisition:
    """One portal remote, one input stream, Maez-owned copies out."""

    def __init__(self, fd: int):
        self.lib = dp.load()
        self.lib.pw_init(None, None)
        self._lock = threading.Lock()
        self.core_errors: list = []
        self.stream_states: list = []
        self.negotiated: dict = {}
        self.source_buffers_delivered = 0
        self.uncounted_by_policy = 0
        self.rejected: list = []
        self.selected: list = []
        self._slot = None            # (slot_index, open_ns, deadline_ns)
        self._slot_answered = False
        self._delivery_sequence = 0
        self._done_seq = None
        self._globals: dict = {}
        self._node_params: list = []
        self._keepalive: list = []
        self.node = None
        self.stream = None

        self.tl = self.lib.pw_thread_loop_new(b"maez-research-acq", None)
        self.loop = self.lib.pw_thread_loop_get_loop(self.tl)
        self.ctx = self.lib.pw_context_new(self.loop, None, 0)
        if not self.ctx:
            raise RuntimeError("pw_context_new returned NULL")
        self.core = self.lib.pw_context_connect_fd(self.ctx, int(fd), None, 0)
        if not self.core:
            raise RuntimeError("pw_context_connect_fd returned NULL")

        self._cb_done = dp._DONE(lambda d, cid, seq: setattr(self, "_done_seq", int(seq)))
        self._cb_err = dp._CORE_ERROR(
            lambda d, cid, seq, res, msg: self.core_errors.append(
                {"id": int(cid), "res": int(res),
                 "message": msg.decode("utf-8", "replace") if msg else None,
                 "observed_mono_ns": time.monotonic_ns()}))
        self._cb_glob = dp._GLOBAL(self._on_global)
        self._cb_globrm = dp._GLOBAL_REMOVE(lambda d, i: None)
        self._core_ev = dp._CoreEvents(version=0, done=self._cb_done, error=self._cb_err)
        self._reg_ev = dp._RegistryEvents(version=0, global_=self._cb_glob,
                                          global_remove=self._cb_globrm)
        self._hooks = {k: (C.c_byte * 256)() for k in ("core", "reg", "node", "stream")}

        self.lib.pw_core_add_listener(self.core, C.byref(self._hooks["core"]),
                                      C.byref(self._core_ev), None)
        self.registry = self.lib.pw_core_get_registry(self.core, dp.PW_VERSION_REGISTRY, 0)
        self.lib.pw_proxy_add_object_listener(self.registry, C.byref(self._hooks["reg"]),
                                              C.byref(self._reg_ev), None)
        self.lib.pw_thread_loop_start(self.tl)

    # -- registry / formats -------------------------------------------------
    def _on_global(self, _d, gid, perms, gtype, ver, props):
        self._globals[int(gid)] = dp.registry_global_record(
            global_id=gid, permissions=perms,
            type_name=gtype.decode("utf-8", "replace") if gtype else "",
            version=ver, props={}, observed_mono_ns=time.monotonic_ns())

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

    def visible_node_ids(self) -> list:
        return sorted(g["global_id"] for g in self._globals.values()
                      if g["type_short"] == "Node")

    def enum_formats(self, node_id: int, *, timeout_s=3.0) -> list:
        def _on_param(_d, seq, pid, index, nxt, param):
            raw = _pod_bytes(param)
            if not raw:
                return
            try:
                value, _ = dp.parse_pod(raw, 0)
            except Exception as exc:
                value = {"parse_error": type(exc).__name__}
            self._node_params.append({
                "param_id": int(pid), "index": int(index),
                "pod_size_bytes": len(raw), "pod_hex": raw.hex(),
                "summary": dp.summarize_format(value)})

        self._cb_param = dp._NODE_PARAM(_on_param)
        self._node_ev = dp._NodeEvents(version=0, param=self._cb_param)
        self.lib.pw_thread_loop_lock(self.tl)
        try:
            self.node = self.lib.pw_registry_bind(
                self.registry, int(node_id), b"PipeWire:Interface:Node",
                dp.PW_VERSION_NODE, 0)
            if self.node:
                self.lib.pw_proxy_add_object_listener(
                    self.node, C.byref(self._hooks["node"]), C.byref(self._node_ev), None)
                self.lib.pw_node_enum_params(self.node, 0, dp.SPA_PARAM_EnumFormat, 0, 0, None)
        finally:
            self.lib.pw_thread_loop_unlock(self.tl)
        if not self.node:
            return []
        self.sync(timeout_s=timeout_s)
        time.sleep(0.2)
        return list(self._node_params)

    # -- slots --------------------------------------------------------------
    def open_slot(self, slot_index: int, *, open_mono_ns: int, deadline_mono_ns: int) -> None:
        with self._lock:
            self._slot = (int(slot_index), int(open_mono_ns), int(deadline_mono_ns))
            self._slot_answered = False

    def close_slot(self) -> None:
        with self._lock:
            self._slot = None
            self._slot_answered = False

    # -- the process callback: map, validate, COPY, requeue -----------------
    def _on_process(self, _d):
        buf = self.lib.pw_stream_dequeue_buffer(self.stream)
        if not buf:
            return
        try:
            arrival = time.monotonic_ns()
            self.source_buffers_delivered += 1
            with self._lock:
                slot = self._slot
                answered = self._slot_answered
            slot_index = slot[0] if slot else None
            accept, why = pt.slot_accepts(
                slot_open_mono_ns=slot[1] if slot else None,
                slot_deadline_mono_ns=slot[2] if slot else None,
                already_answered=answered, arrival_mono_ns=arrival)
            if not accept:
                if why == pt.UNCOUNTED_BY_POLICY:
                    self.uncounted_by_policy += 1
                else:
                    self.rejected.append({"slot": slot_index, "reason": why,
                                          "observed_mono_ns": arrival})
                return

            facts = dp.buffer_facts(buf)
            header = self._read_header(buf)
            refusal = pt.header_refuses_frame(header)
            if refusal:
                self.rejected.append({"slot": slot_index, "reason": refusal,
                                      "observed_mono_ns": arrival})
                return
            blocks = facts.get("datas") or []
            if not blocks:
                self.rejected.append({"slot": slot_index, "reason": "no_data_blocks",
                                      "observed_mono_ns": arrival})
                return
            block = blocks[0]
            chunk = block.get("chunk") or {}
            ranges, reason = pt.resolve_payload_ranges(
                data_type=block["type"], data_pointer_present=block["data_pointer_present"],
                maxsize=block["maxsize"], chunk_offset=chunk.get("offset", 0),
                chunk_size=chunk.get("size", 0), chunk_flags=chunk.get("flags", 0))
            if ranges is None:
                self.rejected.append({"slot": slot_index, "reason": reason,
                                      "observed_mono_ns": arrival})
                return

            # THE COPY. Everything after this point is Maez-owned and survives
            # the requeue below.
            payload = self._copy_payload(buf, ranges, block["maxsize"])
            if payload is None:
                self.rejected.append({"slot": slot_index, "reason": "payload_copy_failed",
                                      "observed_mono_ns": arrival})
                return

            self._delivery_sequence += 1
            with self._lock:
                self._slot_answered = True
                self.selected.append(SelectedFrame(
                    payload=payload, facts=facts, header=header,
                    arrival_mono_ns=arrival, arrival_wall_ns=time.time_ns(),
                    slot=slot_index, delivery_sequence=self._delivery_sequence,
                    ranges=ranges, block=block))
        finally:
            # unconditional: the pool must never be starved by our bookkeeping
            self.lib.pw_stream_queue_buffer(self.stream, buf)

    def _copy_payload(self, buf, ranges, maxsize):
        """Copy the valid bytes out of mapped memory. The same tested code path
        `pw_transport.extract_payload` uses, over a non-owning view."""
        try:
            sb = buf.contents.buffer.contents
            d = sb.datas[0]
            if not d.data:
                return None
            arr = (C.c_ubyte * int(maxsize)).from_address(int(d.data))
            return pt.extract_payload(memoryview(arr), ranges)
        except Exception:
            return None

    def _read_header(self, buf) -> dict:
        try:
            sb = buf.contents.buffer.contents
            if int(sb.n_metas) <= 0 or not sb.metas:
                return {"present": False, "reason": "no_meta"}
            metas = C.cast(sb.metas, C.POINTER(_SpaMeta))
            for i in range(int(sb.n_metas)):
                m = metas[i]
                if int(m.type) == pt.SPA_META_Header and m.data:
                    return pt.parse_meta_header(C.string_at(m.data, min(int(m.size), 64)))
            return {"present": False, "reason": "no_header_meta"}
        except Exception as exc:
            return {"present": False, "reason": f"read_error:{type(exc).__name__}"}

    # -- stream -------------------------------------------------------------
    def connect(self, *, node_id: int, offer_pod: bytes) -> dict:
        def _on_state(_d, old, new, error):
            self.stream_states.append({
                "from": dp._STREAM_STATES.get(int(old), int(old)),
                "to": dp._STREAM_STATES.get(int(new), int(new)),
                "error": error.decode("utf-8", "replace") if error else None,
                "observed_mono_ns": time.monotonic_ns()})

        def _on_param_changed(_d, pid, param):
            raw = _pod_bytes(param)
            if not raw or int(pid) != 4:      # SPA_PARAM_Format
                return
            try:
                value, _ = dp.parse_pod(raw, 0)
                s = dp.summarize_format(value)
                if s.get("is_video_raw"):
                    self.negotiated = {
                        "video_format_ids": s["video_format_ids"],
                        "video_format_names_best_effort": s["video_format_names_best_effort"],
                        "size": s["size"], "framerate": s["framerate"],
                        # the RAW values, so the fixation contract can be
                        # reapplied offline to exactly what was negotiated
                        "format_raw": s.get("format_raw"),
                        "resolved_format_id": s.get("resolved_format_id"),
                        "resolved_size": s.get("resolved_size"),
                        "resolved_framerate": s.get("resolved_framerate"),
                        "fixation_contract": s.get("fixation_contract"),
                        "is_fixated": s.get("is_fixated"),
                        "pod_size_bytes": len(raw)}
            except Exception:
                pass

        self._cb_state = dp._STATE_CHANGED(_on_state)
        self._cb_pchg = dp._PARAM_CHANGED(_on_param_changed)
        self._cb_proc = dp._PROCESS(self._on_process)
        self._stream_ev = dp._StreamEvents(
            version=2, state_changed=self._cb_state, param_changed=self._cb_pchg,
            process=self._cb_proc)

        pod_buf = C.create_string_buffer(offer_pod, len(offer_pod))
        params = (C.c_void_p * 1)(C.cast(pod_buf, C.c_void_p))
        self._keepalive += [pod_buf, params]

        self.lib.pw_thread_loop_lock(self.tl)
        try:
            props = self.lib.pw_properties_new(None)
            self.stream = self.lib.pw_stream_new(self.core, b"maez-research-acq", props)
            if not self.stream:
                return {"created": False, "reason": "pw_stream_new returned NULL"}
            self.lib.pw_stream_add_listener(self.stream, C.byref(self._hooks["stream"]),
                                            C.byref(self._stream_ev), None)
            rc = self.lib.pw_stream_connect(self.stream, dp.PW_DIRECTION_INPUT,
                                            int(node_id), STREAM_FLAGS, params, 1)
        finally:
            self.lib.pw_thread_loop_unlock(self.tl)
        return {"created": True, "connect_return": int(rc), "target_id": int(node_id),
                "flags": int(STREAM_FLAGS), "flags_named": list(STREAM_FLAG_NAMES)}

    def terminal_error(self):
        return next((s for s in self.stream_states if s["to"] == "error"), None)

    def close(self):
        try:
            self.lib.pw_thread_loop_lock(self.tl)
            try:
                for obj, destroy in ((self.stream, self.lib.pw_stream_destroy),
                                     (self.node, self.lib.pw_proxy_destroy),
                                     (self.registry, self.lib.pw_proxy_destroy)):
                    if obj:
                        if obj is self.stream:
                            self.lib.pw_stream_disconnect(obj)
                        destroy(obj)
                self.stream = self.node = self.registry = None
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


class _SpaMeta(C.Structure):
    _fields_ = [("type", C.c_uint32), ("size", C.c_uint32), ("data", C.c_void_p)]


# ---------------------------------------------------------------------------
# outside the callback: identity, canonical packing, records
# ---------------------------------------------------------------------------
def resolve_negotiated_format(negotiated) -> tuple:
    """(pixel_format_name, format_id, None) or (None, None, reason).

    The same `spa.fixated_value@1` rule the size and framerate go through. A
    format recorded before the raw SPA value was retained arrives already
    flattened into a list; the singleton rule is then applied to that list, so
    a flattened multi-member set still refuses rather than taking the first.
    """
    neg = negotiated or {}
    raw = neg.get("format_raw")
    if raw is not None:
        fid, why = dp.resolve_id(raw)
        if fid is None:
            return None, None, why
    else:
        ids = list(neg.get("video_format_ids") or [])
        if not ids:
            return None, None, "value_absent"
        if len(ids) != 1:
            return None, None, f"choice_not_singleton:flattened:{len(ids)}"
        fid = ids[0]
    name = dp.video_format_name(fid)
    if sn.bytes_per_pixel(name) is None:
        return None, None, f"unsupported_pixel_format:{name}"
    return name, int(fid), None


def negotiated_geometry(negotiated) -> tuple:
    """(geometry, None) or (None, reason).

    Geometry is format plus size, each read under the SAME fixation contract.
    The framerate is read under it too and carried along, but a rate that will
    not resolve does not block a packing — no byte of the image depends on it.
    """
    name, fid, why = resolve_negotiated_format(negotiated)
    if name is None:
        return None, f"format:{why}"
    rect, why = dp.resolve_rectangle((negotiated or {}).get("size"))
    if rect is None:
        return None, f"size:{why}"
    rate, rate_why = dp.resolve_fraction((negotiated or {}).get("framerate"))
    return {
        "pixel_format": name,
        "format_id": fid,
        "width": rect["width"],
        "height": rect["height"],
        "framerate": rate,
        "framerate_reason": rate_why,
        "geometry_source": dp.FIXATION_CONTRACT,
    }, None


def stride_from_chunk(chunk) -> tuple:
    """(stride_bytes, stride_source, None) or (None, None, reason).

    On this backend the stride is the one the SOURCE wrote into `spa_chunk`
    for this particular buffer. The record says exactly that. It is not a
    layout read out of a buffer meta, and it is not derived from the width.
    """
    stride = (chunk or {}).get("stride")
    if stride is None:
        return None, None, "chunk_stride_absent"
    if isinstance(stride, bool) or not isinstance(stride, int) or stride <= 0:
        return None, None, f"chunk_stride_not_positive:{stride}"
    return int(stride), sn.STRIDE_SOURCE_SPA_CHUNK, None


def canonical_from_selected(frame, *, negotiated) -> tuple:
    """(canonical_bytes, canonical_sha256, None) or (None, None, reason).

    Refuses rather than guesses when the stride, payload size or declared
    geometry disagree — the Slice 1A padding lesson, kept permanently. The
    reason names the field that refused, so a failure is diagnosable without
    re-running the sensor.
    """
    geom, why = negotiated_geometry(negotiated)
    if geom is None:
        return None, None, why
    stride, _source, why = stride_from_chunk(frame.block.get("chunk"))
    if stride is None:
        return None, None, f"stride:{why}"
    width, height, pixel_format = geom["width"], geom["height"], geom["pixel_format"]
    needed = (height - 1) * stride + width * sn.bytes_per_pixel(pixel_format)
    if len(frame.payload) < needed:
        return None, None, "payload_shorter_than_declared_layout"
    packed, reason = sn.canonical_pack(frame.payload, width=width, height=height,
                                       stride=stride, pixel_format=pixel_format)
    if packed is None:
        return None, None, reason
    return packed, hashlib.sha256(packed).hexdigest(), None


def sensed_record(frame, *, sensor_id, segment_id, negotiated, slot_scheduled_mono_ns,
                  slot_deadline_mono_ns, canonical_sha256, canonical_reason,
                  retained_transport, retained_canonical, stored_ref, retention_policy_id):
    """A research SENSED record: the sensor really received and retained this
    signal. Research sensory evidence, never MAEZ-ACQUIRED, never canonical."""
    geom, geom_reason = negotiated_geometry(negotiated)
    chunk = frame.block.get("chunk") or {}
    stride, stride_source, _stride_reason = stride_from_chunk(chunk)
    return sn.frame_record(
        sensor_id=sensor_id, segment_id=segment_id,
        delivery_sequence=frame.delivery_sequence - 1,
        sample_slot_sequence=frame.slot,
        slot_scheduled_mono_ns=slot_scheduled_mono_ns,
        slot_deadline_mono_ns=slot_deadline_mono_ns,
        dequeue_mono_ns=frame.arrival_mono_ns, dequeue_wall_ns=frame.arrival_wall_ns,
        width=(geom or {}).get("width"), height=(geom or {}).get("height"),
        pixel_format=(geom or {}).get("pixel_format"),
        stride_bytes=stride,
        stride_source=stride_source,
        buffer_size_bytes=len(frame.payload),
        transport_buffer_sha256=None,
        transport_payload_sha256=pt.transport_payload_sha256(frame.payload),
        transport_payload_contract=pt.TRANSPORT_PAYLOAD_CONTRACT,
        canonical_pixel_sha256=canonical_sha256,
        canonical_pack_reason=canonical_reason,
        retained_transport=retained_transport, retained_canonical=retained_canonical,
        retention_policy_id=retention_policy_id, stored_ref=stored_ref,
        capture_status="ok",
        acquisition_backend=ACQUISITION_BACKEND,
        standing="SENSED",
        spa_header=frame.header,
        spa_data_blocks=frame.facts.get("datas"),
    )
