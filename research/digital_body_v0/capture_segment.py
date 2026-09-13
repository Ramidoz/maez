#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Screen Nerve V0 — bounded segment capture. ISOLATED RESEARCH ONLY.

Runs on the SYSTEM python, because `gi`/`Gst` live there and the Maez venv
has neither. It shares one contract module with the venv verifier so the
packing and the hashes are defined in exactly one place.

Three refusals before anything is captured, in this order:

1. **Provenance.** The process must declare ``MAEZ_PROVENANCE_CLASS=research``.
   Nothing here may ever run as ordinary life.
2. **Curtains.** BOTH the live eye's privacy curtain
   (``~/.config/maez/screen_perception.curtain``) and this nerve's own research
   curtain (``~/.config/maez/screen_nerve_research.curtain``) are honoured. Either
   one drawn means no session is created and no frame is requested.
3. **Its own grant.** The research nerve keeps its own restore token at
   ``~/.config/maez/screen_nerve_research_restore_token``. It never reads, writes
   or falls back to the live eye's token, and it never re-prompts on its own: the
   first grant is a ceremony the owner performs deliberately.

What it emits: one ``screen_nerve.v0`` record per delivered buffer, plus the
retained bytes each record claims. No conversion element sits in the pipeline —
``pipewiresrc`` negotiates directly with ``appsink``, so the recorded format IS
the negotiated format. Nothing in this file produces, requests or stores any
interpretation of what a frame contains.

Usage (the owner's grant ceremony is the first portal run):

    MAEZ_PROVENANCE_CLASS=research /usr/bin/python3 \\
        research/digital_body_v0/capture_segment.py --source rehearsal --frames 12

    MAEZ_PROVENANCE_CLASS=research /usr/bin/python3 \\
        research/digital_body_v0/capture_segment.py --source portal --frames 10 --fps 1
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.digital_body_v0 import screen_nerve as sn  # noqa: E402

LIVE_CURTAIN_PATH = os.path.expanduser("~/.config/maez/screen_perception.curtain")
RESEARCH_CURTAIN_PATH = os.path.expanduser("~/.config/maez/screen_nerve_research.curtain")
RESEARCH_TOKEN_PATH = os.path.expanduser("~/.config/maez/screen_nerve_research_restore_token")

PORTAL_BUS_NAME = "org.freedesktop.portal.Desktop"
PORTAL_OBJECT_PATH = "/org/freedesktop/portal/desktop"
PORTAL_REQUEST_PATH = "/org/freedesktop/portal/desktop/request"
SCREENCAST_IFACE = "org.freedesktop.portal.ScreenCast"
REQUEST_IFACE = "org.freedesktop.portal.Request"
PORTAL_TIMEOUT_MS = 120_000

RETENTION_POLICY_ID = "policy.sensor_truth@1"

#: A V0 **sensor observation opportunity** is one scheduled sample slot: an
#: instant, fixed in advance by the cadence, at which the nerve asks the sink
#: for the most recent buffer. The slot is the unit the continuity claim is
#: about. Buffers arriving between slots are discarded by the sink because the
#: policy says so — that is sampling, not loss, and this consumer cannot count
#: them. A slot that yields nothing within its window becomes a
#: `missed_sample` record, so a missed opportunity is written down rather than
#: showing up as an absence nobody can see.
DEFAULT_CADENCE_HZ = 1.0
DEFAULT_SLOT_WINDOW_FRACTION = 0.8


class Refused(RuntimeError):
    """A content-free refusal, raised before any capture is attempted."""


# ---------------------------------------------------------------------------
# preflight
# ---------------------------------------------------------------------------
def preflight() -> None:
    cls = sn.provenance_class()
    if cls != sn.PROVENANCE_RESEARCH:
        raise Refused(
            f"provenance_class={cls}; the screen nerve runs only with "
            f"{sn.PROVENANCE_ENV}=research"
        )
    if os.path.exists(LIVE_CURTAIN_PATH):
        raise Refused("curtain_drawn:live")
    if os.path.exists(RESEARCH_CURTAIN_PATH):
        raise Refused("curtain_drawn:research")


def _load_research_token():
    try:
        with open(RESEARCH_TOKEN_PATH, encoding="utf-8") as fh:
            return fh.read().strip() or None
    except FileNotFoundError:
        return None


def _save_research_token(token: str) -> None:
    """Replace the research token ATOMICALLY, 0600 throughout.

    A restore token is a single-use capability: the portal consumes the one we
    present and hands back its replacement. Writing in place would leave a
    window where the old token is gone and the new one is not yet durable, and
    a crash there would cost a grant ceremony. The live-eye token is never
    touched by this function or any other in this file.
    """
    directory = os.path.dirname(RESEARCH_TOKEN_PATH)
    os.makedirs(directory, exist_ok=True)
    tmp = f"{RESEARCH_TOKEN_PATH}.new.{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(token + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, RESEARCH_TOKEN_PATH)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ---------------------------------------------------------------------------
# portal (session held open for the whole segment)
# ---------------------------------------------------------------------------
def _request_token(prefix: str) -> str:
    return f"maez_nerve_{prefix}_{uuid.uuid4().hex}"


def _request_path(connection, handle_token: str) -> str:
    unique = connection.get_unique_name() or ""
    sender = unique[1:] if unique.startswith(":") else unique
    return f"{PORTAL_REQUEST_PATH}/{sender.replace('.', '_')}/{handle_token}"


def _unwrap(value):
    return value.unpack() if hasattr(value, "unpack") else value


def _wait_response(connection, request_path, call):
    from gi.repository import Gio, GLib

    loop = GLib.MainLoop()
    state = {"seen": False, "response": 2, "results": {}}

    def _on_response(_c, _s, _p, _i, _sig, params, _d):
        response, results = params.unpack()
        state.update(seen=True, response=response, results=results or {})
        loop.quit()

    sub = connection.signal_subscribe(
        PORTAL_BUS_NAME, REQUEST_IFACE, "Response", request_path, None,
        Gio.DBusSignalFlags.NONE, _on_response, None,
    )
    timeout_id = GLib.timeout_add(PORTAL_TIMEOUT_MS, lambda: (loop.quit(), False)[1])
    try:
        call()
        loop.run()
    finally:
        connection.signal_unsubscribe(sub)
        try:
            GLib.source_remove(timeout_id)
        except Exception:
            pass
    if not state["seen"]:
        raise Refused("portal_timeout")
    if state["response"] == 1:
        raise Refused("portal_denied")
    if state["response"] != 0:
        raise Refused("portal_error")
    return state["results"]


def _portal_request(proxy, method, params, *, handle_token):
    from gi.repository import Gio

    connection = proxy.get_connection()
    path = _request_path(connection, handle_token)

    def _call():
        out = proxy.call_sync(method, params, Gio.DBusCallFlags.NONE, PORTAL_TIMEOUT_MS, None)
        if out.unpack()[0] != path:
            raise Refused("portal_handle_mismatch")

    return _wait_response(connection, path, _call)


class PortalSession:
    """Holds the proxy so the session — and its PipeWire node — outlives the
    whole segment. Releasing it early is what tears a live stream down."""

    def __init__(self, proxy, node_id, fd, new_token, stream_props, screencast_version,
                 session_handle=None):
        self._proxy = proxy
        # retained so another PipeWire remote can be requested for the SAME
        # session (portal contract 2A). This is not a lifetime change: the
        # session already lived as long as the proxy did.
        self.session_handle = session_handle
        self.node_id = node_id
        self.fd = fd
        self.new_token = new_token
        # the COMPLETE dictionary the portal returned, verbatim
        self.stream_props = stream_props
        self.screencast_version = screencast_version

    def open_remote_fd(self):
        """Another independently returned fd onto the same restricted remote.

        `dup()` of one socket is a second descriptor for ONE PipeWire remote,
        not a second remote; two clients on it is not a supported arrangement.
        This asks the portal for a genuinely separate one. Returns None if the
        running portal declines a repeat call.
        """
        from gi.repository import GLib

        if self._proxy is None or not self.session_handle:
            return None
        try:
            fd_result, fd_list = self._proxy.call_with_unix_fd_list_sync(
                "OpenPipeWireRemote",
                GLib.Variant("(oa{sv})", (self.session_handle, {})),
                0, 30_000, None, None,
            )
            return fd_list.get(fd_result.unpack()[0])
        except Exception:
            return None

    def close(self):
        self._proxy = None


def open_portal_session(*, allow_prompt: bool) -> PortalSession:
    import gi  # noqa: F401
    from gi.repository import Gio, GLib

    proxy = Gio.DBusProxy.new_for_bus_sync(
        Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
        PORTAL_BUS_NAME, PORTAL_OBJECT_PATH, SCREENCAST_IFACE, None,
    )
    screencast_version = None
    try:
        v = proxy.get_cached_property("version")
        if v is not None:
            screencast_version = int(v.unpack())
    except Exception:
        screencast_version = None
    token = _load_research_token()
    if token is None and not allow_prompt:
        raise Refused("no_research_grant: run once with --grant to let the owner authorize")

    create_token = _request_token("create")
    results = _portal_request(
        proxy, "CreateSession",
        GLib.Variant("(a{sv})", ({
            "handle_token": GLib.Variant("s", create_token),
            "session_handle_token": GLib.Variant("s", _request_token("session")),
        },)),
        handle_token=create_token,
    )
    session_handle = _unwrap(results.get("session_handle"))
    if not session_handle:
        raise Refused("portal_no_session_handle")

    select_token = _request_token("select")
    options = {
        "handle_token": GLib.Variant("s", select_token),
        "types": GLib.Variant("u", 1),        # MONITOR
        "multiple": GLib.Variant("b", False),
        "cursor_mode": GLib.Variant("u", 1),  # hidden: the cursor is a host artifact
        "persist_mode": GLib.Variant("u", 2),
    }
    if token:
        options["restore_token"] = GLib.Variant("s", token)
    _portal_request(
        proxy, "SelectSources",
        GLib.Variant("(oa{sv})", (session_handle, options)),
        handle_token=select_token,
    )

    start_token = _request_token("start")
    start = _portal_request(
        proxy, "Start",
        GLib.Variant("(osa{sv})", (session_handle, "", {"handle_token": GLib.Variant("s", start_token)})),
        handle_token=start_token,
    )
    streams = _unwrap(start.get("streams")) or []
    new_token = _unwrap(start.get("restore_token"))
    if not streams:
        raise Refused("portal_no_streams")
    node_id = _unwrap(streams[0][0])
    stream_props = {k: _unwrap(v) for k, v in (streams[0][1] or {}).items()}

    fd_result, fd_list = proxy.call_with_unix_fd_list_sync(
        "OpenPipeWireRemote", GLib.Variant("(oa{sv})", (session_handle, {})),
        0, 30_000, None, None,
    )
    fd = fd_list.get(fd_result.unpack()[0])
    if new_token:
        # the token we presented has now been consumed; swap in its replacement
        _save_research_token(new_token)
    return PortalSession(proxy, node_id, fd, new_token, stream_props, screencast_version,
                         session_handle=session_handle)


# ---------------------------------------------------------------------------
# the pipeline and the per-buffer record
# ---------------------------------------------------------------------------
_FLAG_NAMES = (
    "DISCONT", "CORRUPTED", "GAP", "DELTA_UNIT", "DROPPABLE",
    "HEADER", "MARKER", "RESYNC", "LIVE", "TAG_MEMORY",
)


def _flag_names(buf, Gst) -> list:
    out = []
    try:
        flags = int(buf.mini_object.flags)
    except Exception:
        return out
    for name in _FLAG_NAMES:
        bit = getattr(Gst.BufferFlags, name, None)
        if bit is not None and flags & int(bit):
            out.append(name)
    return out


def _reference_timestamps(buf) -> list:
    """Whatever reference-timestamp metadata the source actually attached —
    verbatim, or an empty list. Never synthesised."""
    try:
        meta = buf.get_reference_timestamp_meta()
    except Exception:
        return []
    if meta is None:
        return []
    try:
        ref = meta.reference.to_string() if meta.reference is not None else None
    except Exception:
        ref = None
    ts, _ = sn._clock(getattr(meta, "timestamp", None))
    dur, _ = sn._clock(getattr(meta, "duration", None))
    return [{"reference": ref, "timestamp": ts, "duration": dur}]


def _caps_fields(caps) -> dict:
    if caps is None:
        return {}
    st = caps.get_structure(0)
    out = {"negotiated_caps": caps.to_string()}
    ok, width = st.get_int("width")
    out["width"] = width if ok else None
    ok, height = st.get_int("height")
    out["height"] = height if ok else None
    out["pixel_format"] = st.get_string("format")
    out["colorimetry"] = st.get_string("colorimetry")
    out["range"] = st.get_string("chroma-site")
    return out


#: `drop=true max-buffers=1` makes the sink hold only the LATEST buffer, which
#: is what a scheduled sampler wants: each slot takes the most recent signal
#: rather than draining a backlog. It also means between-slot buffers are
#: dropped BY POLICY at the consumer — recorded as `intentional_sampling` and
#: explicitly uncounted, never as loss.
_APPSINK_CONFIG = "sync=false max-buffers=1 drop=true"


def supports_target_object(Gst) -> bool:
    """Does the INSTALLED pipewiresrc expose `target-object`? Asked of the
    element on this host, never assumed from an upstream version."""
    try:
        element = Gst.ElementFactory.make("pipewiresrc", None)
        if element is None:
            return False
        return element.find_property("target-object") is not None
    except Exception:
        return False


def _build_pipeline(Gst, *, source: str, fd, target_decision, rehearsal_caps: str):
    if source == "portal":
        desc = (
            f"pipewiresrc {sn.target_pipeline_fragment(target_decision, fd=fd)} "
            f"! appsink name=nervesink {_APPSINK_CONFIG}"
        )
    else:
        desc = (
            f"videotestsrc is-live=true pattern=smpte ! {rehearsal_caps} "
            f"! appsink name=nervesink {_APPSINK_CONFIG}"
        )
    return desc, Gst.parse_launch(desc)


#: Bus message types worth recording. STATE_CHANGED is kept only for the
#: pipeline itself; every element posts its own and the rest is noise.
def _bus_type_name(Gst, msg) -> str:
    try:
        return Gst.MessageType.get_name(msg.type).replace("-", "_").upper()
    except Exception:
        return "UNKNOWN"


def drain_bus(bus, Gst, *, sensor_id, segment_id, slot, pipeline) -> list:
    """Every message the pipeline's bus has posted since the last drain.

    Non-blocking. The message is recorded as GStreamer stated it — domain,
    code, message, debug string — and nothing is concluded from it here. A
    terminal type ends the capture path; the CAUSE of that ending is whatever
    the message says and no more.
    """
    out = []
    if bus is None:
        return out
    while True:
        try:
            msg = bus.pop()
        except Exception:
            break
        if msg is None:
            break
        kind = _bus_type_name(Gst, msg)
        fields = {}
        try:
            if kind == "ERROR":
                err, debug = msg.parse_error()
                fields.update(
                    error_domain=str(getattr(err, "domain", "") or "") or None,
                    error_code=getattr(err, "code", None),
                    error_message=getattr(err, "message", None),
                    debug_string=debug,
                )
            elif kind == "WARNING":
                err, debug = msg.parse_warning()
                fields.update(
                    error_domain=str(getattr(err, "domain", "") or "") or None,
                    error_code=getattr(err, "code", None),
                    error_message=getattr(err, "message", None),
                    debug_string=debug,
                )
            elif kind == "STATE_CHANGED":
                if msg.src is not pipeline:
                    continue  # element-level churn, not a pipeline transition
                old_s, new_s, pending = msg.parse_state_changed()
                fields.update(
                    state_old=old_s.value_nick if hasattr(old_s, "value_nick") else str(old_s),
                    state_new=new_s.value_nick if hasattr(new_s, "value_nick") else str(new_s),
                    state_pending=(
                        pending.value_nick if hasattr(pending, "value_nick") else str(pending)
                    ),
                )
            elif kind not in ("EOS", "STREAM_START", "ASYNC_DONE", "NEW_CLOCK", "LATENCY"):
                continue  # keep the record stream about the path, not chatter
        except Exception:
            pass
        try:
            src_name = msg.src.get_name() if msg.src is not None else None
        except Exception:
            src_name = None
        out.append(
            sn.bus_message_record(
                sensor_id=sensor_id, segment_id=segment_id, sample_slot_sequence=slot,
                bus_message_type=kind, message_src=src_name,
                observed_mono_ns=time.monotonic_ns(), observed_wall_ns=time.time_ns(),
                **fields,
            )
        )
    return out


def _load_gst_video():
    """The GstVideo namespace, or None. Its absence is a fact about the host,
    recorded in the manifest — never worked around by assuming a layout."""
    try:
        import gi

        gi.require_version("GstVideo", "1.0")
        from gi.repository import GstVideo

        return GstVideo
    except Exception:
        return None


def _video_info(GstVideo, caps):
    """The negotiated layout, via the OWNING constructor.

    `GstVideo.VideoInfo.from_caps` fills a caller-allocated struct which
    PyGObject then releases with the wrong allocator: on this host, reading a
    stride through it and letting the object fall out of scope aborts the
    process with `free(): invalid size`. `new_from_caps` is transfer-full and
    survived 200 allocations under forced collection. A nerve that corrupts the
    heap to learn a row stride is not an instrument.
    """
    if GstVideo is None or caps is None:
        return None
    try:
        return GstVideo.VideoInfo.new_from_caps(caps)
    except Exception:
        return None


def resolve_stride(*, GstVideo, buf, caps, payload_len, width, height, pixel_format) -> tuple:
    """(stride, source) in descending authority, or (None, None) to fail closed.

    1. the buffer's own `GstVideoMeta`;
    2. otherwise `GstVideoInfo` from the negotiated caps — GStreamer's stated
       contract for a meta-less buffer — accepted only when its declared size
       matches the buffer actually delivered;
    3. otherwise the unique layout an exactly-packed size admits.

    There is no step that multiplies width by bytes-per-pixel and hopes.
    """
    if GstVideo is not None and buf is not None:
        try:
            meta = GstVideo.buffer_get_video_meta(buf)
        except Exception:
            meta = None
        if meta is not None:
            try:
                if int(meta.n_planes) >= 1:
                    return int(meta.stride[0]), "video_meta"
            except Exception:
                pass
        info = _video_info(GstVideo, caps)
        if info is not None:
            try:
                stride, src = sn.stride_from_video_info(
                    info_stride=int(info.stride[0]),
                    info_size=int(info.size),
                    buffer_size=int(payload_len),
                )
            except Exception:
                stride, src = None, None
            if stride is not None:
                return stride, src
    return sn.derive_stride(
        buffer_size=payload_len, width=width, height=height, pixel_format=pixel_format
    )


def run_segment(
    *,
    source: str,
    slots: int,
    cadence_hz: float,
    max_seconds: float,
    retain: str,
    rehearsal_caps: str,
    allow_prompt: bool,
    slot_window_fraction: float = DEFAULT_SLOT_WINDOW_FRACTION,
) -> dict:
    import gi

    gi.require_version("Gst", "1.0")
    from gi.repository import Gst

    Gst.init(None)
    GstVideo = _load_gst_video()

    # The session comes FIRST. A sink created for a session we do not have
    # leaves an orphan segment directory behind on every refusal, and then
    # "a segment exists" stops meaning "a capture was attempted".
    session = None
    fd = node_id = None
    stream_props = {}
    target_decision = None
    if source == "portal":
        session = open_portal_session(allow_prompt=allow_prompt)
        fd, node_id = session.fd, session.node_id
        stream_props = session.stream_props
        # one variable changed at a time: the addressing decision is made from
        # what this host offers, and is recorded whichever way it falls
        target_decision = sn.choose_target(
            screencast_version=session.screencast_version,
            stream_props=stream_props,
            node_id=node_id,
            supports_target_object=supports_target_object(Gst),
        )

    segment_id = f"seg-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
    seg_dir = sn.default_sink_dir() / segment_id
    sn.assert_isolated(seg_dir / "frames.jsonl")
    (seg_dir / "transport").mkdir(parents=True, exist_ok=True)
    (seg_dir / "canonical").mkdir(parents=True, exist_ok=True)

    desc, pipeline = _build_pipeline(
        Gst, source=source, fd=fd, target_decision=target_decision,
        rehearsal_caps=rehearsal_caps,
    )
    sink = pipeline.get_by_name("nervesink")
    sensor_id = (
        f"screencast:node{node_id}" if source == "portal" else f"rehearsal:videotestsrc:{rehearsal_caps}"
    )

    manifest = {
        "schema_version": sn.SCHEMA_VERSION,
        "segment_id": segment_id,
        "provenance_class": sn.PROVENANCE_RESEARCH,
        "sensor_id": sensor_id,
        "source": source,
        "pipeline": desc,
        "retention_policy_id": RETENTION_POLICY_ID,
        "retain": retain,
        "canon_pack_id": sn.CANON_PACK_ID,
        "canon_png_codec_id": sn.CANON_PNG_CODEC_ID,
        "gst_version": Gst.version_string(),
        "python": platform.python_version(),
        "host_kernel": platform.release(),
        "started_wall_ns": time.time_ns(),
        "started_mono_ns": time.monotonic_ns(),
        "portal_stream_props": stream_props,
        "portal_node_id": node_id,
        "portal_screencast_version": (session.screencast_version if session else None),
        "target_addressing": target_decision,
        "requested_slots": slots,
        "cadence_hz": cadence_hz,
        "sampling_policy": sn.SAMPLING_POLICY_ID,
        "appsink_config": _APPSINK_CONFIG,
        "slot_window_fraction": slot_window_fraction,
        "gst_video_namespace_available": GstVideo is not None,
        "stride_sources_in_priority_order": list(sn.STRIDE_SOURCES),
        "max_seconds": max_seconds,
    }

    records = []
    status = "ok"
    slots_scheduled = 0
    terminal = None
    bus = pipeline.get_bus()
    try:
        pipeline.set_state(Gst.State.PLAYING)
        # startup messages belong to no slot
        for r in drain_bus(bus, Gst, sensor_id=sensor_id, segment_id=segment_id,
                           slot=None, pipeline=pipeline):
            records.append(r)
            if r["terminal"] and terminal is None:
                terminal = r
        slot_period_ns = int(1e9 / float(cadence_hz))
        slot_window_ns = max(1, int(slot_period_ns * float(slot_window_fraction)))
        t0 = time.monotonic_ns()
        hard_deadline = t0 + int(float(max_seconds) * 1e9)
        delivery_seq = 0

        for slot in range(int(slots)):
            scheduled = t0 + slot * slot_period_ns
            if scheduled >= hard_deadline:
                status = "bounded_by_max_seconds"
                break
            if terminal is not None:
                # the path is already known dead: this slot is NEVER opened,
                # and is therefore not a sensory opportunity at all
                status = "terminal_stream_fault"
                break
            slots_scheduled += 1
            now = time.monotonic_ns()
            if now < scheduled:
                time.sleep((scheduled - now) / 1e9)
            opened = time.monotonic_ns()
            slot_deadline = min(scheduled + slot_window_ns, hard_deadline)
            wait_ns = max(0, slot_deadline - opened)

            for r in drain_bus(bus, Gst, sensor_id=sensor_id, segment_id=segment_id,
                               slot=slot, pipeline=pipeline):
                records.append(r)
                if r["terminal"] and terminal is None:
                    terminal = r

            sample = sink.emit("try-pull-sample", wait_ns) if terminal is None else None

            for r in drain_bus(bus, Gst, sensor_id=sensor_id, segment_id=segment_id,
                               slot=slot, pipeline=pipeline):
                records.append(r)
                if r["terminal"] and terminal is None:
                    terminal = r

            if sample is None:
                records.append(
                    sn.missed_sample_record(
                        sensor_id=sensor_id,
                        segment_id=segment_id,
                        sample_slot_sequence=slot,
                        slot_scheduled_mono_ns=scheduled,
                        slot_deadline_mono_ns=slot_deadline,
                        slot_opened_mono_ns=opened,
                        slot_closed_mono_ns=time.monotonic_ns(),
                        # a slot that yielded nothing while the path was still
                        # viable is a different fact from a slot that yielded
                        # nothing because the path had just died
                        miss_class=(
                            "stream_fault_during_slot" if terminal is not None
                            else "missed_sample"
                        ),
                    )
                )
                if terminal is not None:
                    status = "terminal_stream_fault"
                    break
                continue

            dequeue_mono_ns = time.monotonic_ns()
            dequeue_wall_ns = time.time_ns()
            buf = sample.get_buffer()
            caps_obj = sample.get_caps()
            caps = _caps_fields(caps_obj)
            ok, info = buf.map(Gst.MapFlags.READ)
            if not ok:
                records.append(
                    sn.frame_record(
                        sensor_id=sensor_id, segment_id=segment_id,
                        delivery_sequence=delivery_seq, sample_slot_sequence=slot,
                        slot_scheduled_mono_ns=scheduled, slot_deadline_mono_ns=slot_deadline,
                        dequeue_mono_ns=dequeue_mono_ns, dequeue_wall_ns=dequeue_wall_ns,
                        capture_status="error:buffer_map_failed",
                        retention_policy_id=RETENTION_POLICY_ID,
                        **caps,
                    )
                )
                delivery_seq += 1
                continue
            try:
                payload = bytes(info.data)
            finally:
                buf.unmap(info)

            gst_segment = sample.get_segment()
            running_time_ns = None
            try:
                if gst_segment is not None and buf.pts != Gst.CLOCK_TIME_NONE:
                    running_time_ns = gst_segment.to_running_time(Gst.Format.TIME, buf.pts)
            except Exception:
                running_time_ns = None

            clock = pipeline.get_clock()
            stride, stride_source = resolve_stride(
                GstVideo=GstVideo, buf=buf, caps=caps_obj, payload_len=len(payload),
                width=caps.get("width"), height=caps.get("height"),
                pixel_format=caps.get("pixel_format"),
            )
            transport_hash = sn.transport_buffer_sha256(payload)
            canonical_hash = None
            pack_reason = "stride_unknown"
            canonical_bytes = None
            if stride is not None:
                canonical_bytes, pack_reason = sn.canonical_pack(
                    payload, width=caps["width"], height=caps["height"],
                    stride=stride, pixel_format=caps["pixel_format"],
                )
                if canonical_bytes is not None:
                    canonical_hash = sn.transport_buffer_sha256(canonical_bytes)

            refs = {}
            keep_transport = retain in ("transport", "both")
            keep_canonical = retain in ("canonical", "both") and canonical_bytes is not None
            if keep_transport:
                name = f"transport/{delivery_seq:06d}.bin"
                (seg_dir / name).write_bytes(payload)
                refs["transport"] = name
            if keep_canonical:
                name = f"canonical/{delivery_seq:06d}.png"
                (seg_dir / name).write_bytes(
                    sn.encode_canonical_png(
                        canonical_bytes, width=caps["width"], height=caps["height"]
                    )
                )
                refs["canonical"] = name

            records.append(
                sn.frame_record(
                    sensor_id=sensor_id,
                    segment_id=segment_id,
                    delivery_sequence=delivery_seq,
                    sample_slot_sequence=slot,
                    slot_scheduled_mono_ns=scheduled,
                    slot_deadline_mono_ns=slot_deadline,
                    buffer_pts_ns=buf.pts,
                    buffer_dts_ns=buf.dts,
                    buffer_duration_ns=buf.duration,
                    buffer_offset=buf.offset,
                    buffer_offset_end=buf.offset_end,
                    buffer_flags=_flag_names(buf, Gst),
                    running_time_ns=running_time_ns,
                    base_time_ns=pipeline.get_base_time(),
                    pipeline_clock_type=(clock.get_name() if clock is not None else None),
                    source_clock_meta=(_reference_timestamps(buf) or None),
                    dequeue_mono_ns=dequeue_mono_ns,
                    dequeue_wall_ns=dequeue_wall_ns,
                    stride_bytes=stride,
                    stride_source=stride_source,
                    buffer_size_bytes=len(payload),
                    transport_buffer_sha256=transport_hash,
                    canonical_pixel_sha256=canonical_hash,
                    canonical_pack_reason=pack_reason,
                    retained_transport=keep_transport,
                    retained_canonical=keep_canonical,
                    retention_policy_id=RETENTION_POLICY_ID,
                    stored_ref=refs,
                    capture_status="ok",
                    negotiated_caps=caps.get("negotiated_caps"),
                    width=caps.get("width"),
                    height=caps.get("height"),
                    pixel_format=caps.get("pixel_format"),
                    colorimetry=caps.get("colorimetry"),
                    range_=caps.get("range"),
                )
            )
            delivery_seq += 1
            if terminal is not None:
                # a real buffer arrived AND the path died in the same window:
                # both facts are recorded, and the run ends here
                status = "terminal_stream_fault"
                break
    finally:
        pipeline.set_state(Gst.State.NULL)
        if session is not None:
            session.close()
        if fd is not None:
            try:
                os.close(fd)
            except Exception:
                pass

    sink_path = seg_dir / "frames.jsonl"
    for rec in records:
        sn.write_record(rec, sink_path=sink_path)
    manifest["ended_wall_ns"] = time.time_ns()
    manifest["ended_mono_ns"] = time.monotonic_ns()
    manifest["frames_written"] = sum(
        1 for r in records if r.get("record_kind") == "frame"
    )
    manifest["missed_samples"] = sum(
        1 for r in records if r.get("record_kind") == "missed_sample"
    )
    manifest["segment_status"] = status
    manifest["planned_slots"] = int(slots)
    manifest["slots_opened"] = slots_scheduled
    manifest["bus_messages"] = sum(
        1 for r in records if r.get("record_kind") == "bus_message"
    )
    manifest["terminal_fault"] = sn.terminal_fault(records)
    manifest["sampling_account"] = sn.sampling_account(
        records, cadence_hz=cadence_hz, planned_slots=int(slots)
    )
    manifest["standings"] = sn.segment_standings(records, sn.verify_segment(seg_dir))
    (seg_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    return {
        "segment_id": segment_id,
        "segment_dir": str(seg_dir),
        "frames_written": manifest["frames_written"],
        "missed_samples": manifest["missed_samples"],
        "bus_messages": manifest["bus_messages"],
        "terminal_fault_type": (manifest["terminal_fault"] or {}).get("bus_message_type"),
        "planned_slots": int(slots),
        "slots_opened": slots_scheduled,
        "target_method": (target_decision or {}).get("method"),
        "gst_video_namespace_available": GstVideo is not None,
        "status": status,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Screen Nerve V0 bounded segment (research only)")
    parser.add_argument("--source", choices=("portal", "rehearsal"), default="rehearsal")
    parser.add_argument("--slots", type=int, default=10,
                        help="scheduled sensor observation opportunities")
    parser.add_argument("--cadence-hz", type=float, default=DEFAULT_CADENCE_HZ)
    parser.add_argument("--slot-window-fraction", type=float, default=DEFAULT_SLOT_WINDOW_FRACTION)
    parser.add_argument("--max-seconds", type=float, default=60.0)
    parser.add_argument("--retain", choices=("transport", "canonical", "both", "none"), default="both")
    parser.add_argument(
        "--rehearsal-caps",
        default="video/x-raw,format=BGRx,width=64,height=32,framerate=10/1",
        help="caps for the rehearsal source; never touches the owner's screen",
    )
    parser.add_argument(
        "--grant", action="store_true",
        help="permit the portal consent dialog (the owner's deliberate grant ceremony)",
    )
    args = parser.parse_args(argv)

    try:
        preflight()
        result = run_segment(
            source=args.source,
            slots=args.slots,
            cadence_hz=args.cadence_hz,
            slot_window_fraction=args.slot_window_fraction,
            max_seconds=args.max_seconds,
            retain=args.retain,
            rehearsal_caps=args.rehearsal_caps,
            allow_prompt=args.grant,
        )
    except Refused as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}))
        return 2
    except Exception as exc:  # pragma: no cover - the error name only, never its text
        print(json.dumps({"status": "error", "reason": type(exc).__name__}))
        return 3
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
