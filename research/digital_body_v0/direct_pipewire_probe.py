# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Minimal DIRECT libpipewire consumer. ISOLATED RESEARCH ONLY.

One architectural variable changes from every previous attempt: the consumer.
Instead of `pipewiresrc`, this talks to libpipewire directly —
`pw_thread_loop_new` → `pw_context_new` → `pw_context_connect_fd` → core
listener and sync → `pw_stream_new` → stream listeners → `pw_stream_connect`.

The connection and negotiation mechanics follow the shape that mature direct
consumers (WebRTC's PipeWire capturer among them) have proven. Borrowed:
thread-loop ownership, core sync before use, enumerating the source's own
formats before offering one, INPUT direction with AUTOCONNECT. Not borrowed:
anything resembling their architecture, planner or policy.

**No pixel retention.** The process callback dequeues the newest buffer,
records mechanical facts about it — data count, type, chunk size, stride,
arrival time — and queues it straight back. It never maps, decodes, hashes or
stores image data, and `PW_STREAM_FLAG_MAP_BUFFERS` is deliberately not set, so
there is no mapped image memory to read even by accident.

No `spa_` symbols are exported by libpipewire, so SPA PODs are parsed here from
their documented binary form. The format offered to the server is the source's
OWN `EnumFormat` POD, byte for byte, which is the most faithful possible
reading of "offer only formats this source actually exposes".
"""
from __future__ import annotations

import ctypes as C
import time

LIB = "libpipewire-0.3.so.0"

PW_ID_ANY = 0xFFFFFFFF
PW_DIRECTION_INPUT = 0
PW_STREAM_FLAG_AUTOCONNECT = 1 << 0
PW_STREAM_FLAG_MAP_BUFFERS = 1 << 2
PW_VERSION_NODE = 3
PW_VERSION_REGISTRY = 3
PW_ID_CORE = 0

SPA_PARAM_EnumFormat = 3

# --- SPA POD types (documented binary form; no spa_ symbols are exported) ---
SPA_TYPE_None = 1
SPA_TYPE_Bool = 2
SPA_TYPE_Id = 3
SPA_TYPE_Int = 4
SPA_TYPE_Long = 5
SPA_TYPE_Float = 6
SPA_TYPE_Double = 7
SPA_TYPE_String = 8
SPA_TYPE_Bytes = 9
SPA_TYPE_Rectangle = 10
SPA_TYPE_Fraction = 11
SPA_TYPE_Array = 13
SPA_TYPE_Struct = 14
SPA_TYPE_Object = 15
SPA_TYPE_Choice = 19

SPA_TYPE_OBJECT_Format = 0x40003
SPA_FORMAT_mediaType = 1
SPA_FORMAT_mediaSubtype = 2
SPA_FORMAT_VIDEO_format = 0x20001
SPA_FORMAT_VIDEO_modifier = 0x20002
SPA_FORMAT_VIDEO_size = 0x20003
SPA_FORMAT_VIDEO_framerate = 0x20004
SPA_FORMAT_VIDEO_maxFramerate = 0x20005

SPA_MEDIA_TYPE_video = 2
SPA_MEDIA_SUBTYPE_raw = 1

#: Best-effort names for `spa_video_format` ids. The NUMERIC id is always the
#: authoritative record; these labels exist only to make a report readable and
#: are never used for any decision.
_VIDEO_FORMAT_NAMES = {
    0: "UNKNOWN", 1: "ENCODED", 2: "I420", 3: "YV12", 4: "YUY2", 5: "UYVY",
    6: "AYUV", 7: "RGBx", 8: "BGRx", 9: "xRGB", 10: "xBGR", 11: "RGBA",
    12: "BGRA", 13: "ARGB", 14: "ABGR", 15: "RGB", 16: "BGR",
}
_CHOICE_NAMES = {0: "None", 1: "Range", 2: "Step", 3: "Enum", 4: "Flags"}

#: the same narrow identity allowlist the registry observer uses
PROP_ALLOWLIST = ("object.serial", "node.name", "media.class", "node.id", "object.path")


def registry_global_record(*, global_id, permissions, type_name, version, props,
                           observed_mono_ns) -> dict:
    """Identity of one exposed global. Shared shape with the registry observer."""
    return {
        "record_kind": "pw_global",
        "global_id": int(global_id),
        "permissions": int(permissions),
        "type": str(type_name or ""),
        "type_short": str(type_name or "").rsplit(":", 1)[-1],
        "interface_version": int(version),
        "object_serial": (props or {}).get("object.serial"),
        "node_name": (props or {}).get("node.name"),
        "media_class": (props or {}).get("media.class"),
        "observed_mono_ns": int(observed_mono_ns),
    }


# --------------------------------------------------------------------------
# SPA POD parsing (read-only, from bytes)
# --------------------------------------------------------------------------
def _u32(buf, off):
    return int.from_bytes(buf[off:off + 4], "little", signed=False)


def _i32(buf, off):
    return int.from_bytes(buf[off:off + 4], "little", signed=True)


def _pad8(n: int) -> int:
    return (n + 7) & ~7


def parse_pod(buf: bytes, off: int = 0):
    """(value, total_bytes_consumed). Returns plain Python structures."""
    size = _u32(buf, off)
    ptype = _u32(buf, off + 4)
    body = off + 8
    total = 8 + _pad8(size)

    if ptype == SPA_TYPE_None:
        return None, total
    if ptype == SPA_TYPE_Bool:
        return bool(_u32(buf, body)), total
    if ptype == SPA_TYPE_Id:
        return {"id": _u32(buf, body)}, total
    if ptype == SPA_TYPE_Int:
        return _i32(buf, body), total
    if ptype == SPA_TYPE_Long:
        return int.from_bytes(buf[body:body + 8], "little", signed=True), total
    if ptype == SPA_TYPE_String:
        return buf[body:body + size].split(b"\x00")[0].decode("utf-8", "replace"), total
    if ptype == SPA_TYPE_Rectangle:
        return {"width": _u32(buf, body), "height": _u32(buf, body + 4)}, total
    if ptype == SPA_TYPE_Fraction:
        return {"num": _u32(buf, body), "denom": _u32(buf, body + 4)}, total
    if ptype == SPA_TYPE_Choice:
        ctype = _u32(buf, body)
        cflags = _u32(buf, body + 4)
        child_size = _u32(buf, body + 8)
        child_type = _u32(buf, body + 12)
        values = []
        cursor = body + 16
        end = body + size
        while cursor + child_size <= end:
            one = (child_size).to_bytes(4, "little") + (child_type).to_bytes(4, "little")
            one += bytes(buf[cursor:cursor + child_size])
            v, _ = parse_pod(one, 0)
            values.append(v)
            cursor += _pad8(child_size)
        return {"choice": _CHOICE_NAMES.get(ctype, ctype), "flags": cflags,
                "values": values}, total
    if ptype == SPA_TYPE_Object:
        obj_type = _u32(buf, body)
        obj_id = _u32(buf, body + 4)
        props = {}
        cursor = body + 8
        end = body + size
        while cursor + 8 <= end:
            key = _u32(buf, cursor)
            _flags = _u32(buf, cursor + 4)
            value, consumed = parse_pod(buf, cursor + 8)
            props[key] = value
            cursor += 8 + consumed
        return {"object_type": obj_type, "object_id": obj_id, "props": props}, total
    if ptype in (SPA_TYPE_Struct, SPA_TYPE_Array):
        return {"raw_type": ptype, "size": size}, total
    return {"unparsed_type": ptype, "size": size}, total


def summarize_format(pod_value) -> dict:
    """A readable summary of one EnumFormat object. Identity, never preference."""
    if not isinstance(pod_value, dict) or "props" not in pod_value:
        return {"parsed": False}
    p = pod_value["props"]

    def _ids(v):
        if isinstance(v, dict) and "id" in v:
            return [v["id"]]
        if isinstance(v, dict) and "values" in v:
            return [x.get("id") if isinstance(x, dict) else x for x in v["values"]]
        return []

    media_type = _ids(p.get(SPA_FORMAT_mediaType))
    media_sub = _ids(p.get(SPA_FORMAT_mediaSubtype))
    fmt_ids = _ids(p.get(SPA_FORMAT_VIDEO_format))
    return {
        "parsed": True,
        "is_format_object": pod_value.get("object_type") == SPA_TYPE_OBJECT_Format,
        "media_type_id": media_type[0] if media_type else None,
        "media_subtype_id": media_sub[0] if media_sub else None,
        "is_video_raw": (media_type[:1] == [SPA_MEDIA_TYPE_video]
                         and media_sub[:1] == [SPA_MEDIA_SUBTYPE_raw]),
        "video_format_ids": fmt_ids,
        "video_format_names_best_effort": [_VIDEO_FORMAT_NAMES.get(i, str(i)) for i in fmt_ids],
        "size": p.get(SPA_FORMAT_VIDEO_size),
        "framerate": p.get(SPA_FORMAT_VIDEO_framerate),
        "max_framerate": p.get(SPA_FORMAT_VIDEO_maxFramerate),
        "has_modifier": SPA_FORMAT_VIDEO_modifier in p,
        "property_keys": sorted(p.keys()),
    }


def choose_raw_offer(formats) -> tuple:
    """The smallest compatible offer: a video/raw EnumFormat with NO modifier.

    A modifier-bearing format is a DMA-BUF negotiation this diagnostic
    deliberately does not implement, so it is not offered. If the source
    exposes no modifier-free raw video format, this returns None and the run
    stops rather than connecting with a format it could never satisfy.
    """
    for entry in formats:
        s = entry.get("summary") or {}
        if s.get("is_video_raw") and not s.get("has_modifier"):
            return entry, None
    if any((e.get("summary") or {}).get("is_video_raw") for e in formats):
        return None, "only_modifier_bearing_raw_formats_offered"
    return None, "no_video_raw_format_offered"


# --------------------------------------------------------------------------
# C bindings
# --------------------------------------------------------------------------
class _SpaDictItem(C.Structure):
    _fields_ = [("key", C.c_char_p), ("value", C.c_char_p)]


class _SpaDict(C.Structure):
    _fields_ = [("flags", C.c_uint32), ("n_items", C.c_uint32),
                ("items", C.POINTER(_SpaDictItem))]


class _SpaChunk(C.Structure):
    _fields_ = [("offset", C.c_uint32), ("size", C.c_uint32),
                ("stride", C.c_int32), ("flags", C.c_int32)]


class _SpaData(C.Structure):
    _fields_ = [("type", C.c_uint32), ("flags", C.c_uint32), ("fd", C.c_int64),
                ("mapoffset", C.c_uint32), ("maxsize", C.c_uint32),
                ("data", C.c_void_p), ("chunk", C.POINTER(_SpaChunk))]


class _SpaBuffer(C.Structure):
    _fields_ = [("n_metas", C.c_uint32), ("n_datas", C.c_uint32),
                ("metas", C.c_void_p), ("datas", C.POINTER(_SpaData))]


class _PwBuffer(C.Structure):
    _fields_ = [("buffer", C.POINTER(_SpaBuffer)), ("user_data", C.c_void_p),
                ("size", C.c_uint64), ("requested", C.c_uint64), ("time", C.c_uint64)]


_GLOBAL = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_uint32, C.c_char_p,
                      C.c_uint32, C.POINTER(_SpaDict))
_GLOBAL_REMOVE = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32)
_DONE = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_int)
_CORE_ERROR = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_int, C.c_int, C.c_char_p)
_NODE_PARAM = C.CFUNCTYPE(None, C.c_void_p, C.c_int, C.c_uint32, C.c_uint32,
                          C.c_uint32, C.c_void_p)
_STATE_CHANGED = C.CFUNCTYPE(None, C.c_void_p, C.c_int, C.c_int, C.c_char_p)
_PARAM_CHANGED = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_void_p)
_ADD_BUFFER = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p)
_PROCESS = C.CFUNCTYPE(None, C.c_void_p)
_VOIDCB = C.CFUNCTYPE(None, C.c_void_p)


class _RegistryEvents(C.Structure):
    _fields_ = [("version", C.c_uint32), ("_pad", C.c_uint32),
                ("global_", _GLOBAL), ("global_remove", _GLOBAL_REMOVE)]


class _CoreEvents(C.Structure):
    _fields_ = [("version", C.c_uint32), ("_pad", C.c_uint32),
                ("info", C.c_void_p), ("done", _DONE), ("ping", C.c_void_p),
                ("error", _CORE_ERROR), ("remove_id", C.c_void_p),
                ("bound_id", C.c_void_p), ("add_mem", C.c_void_p),
                ("remove_mem", C.c_void_p), ("bound_props", C.c_void_p)]


class _NodeEvents(C.Structure):
    _fields_ = [("version", C.c_uint32), ("_pad", C.c_uint32),
                ("info", C.c_void_p), ("param", _NODE_PARAM)]


class _StreamEvents(C.Structure):
    _fields_ = [("version", C.c_uint32), ("_pad", C.c_uint32),
                ("destroy", C.c_void_p), ("state_changed", _STATE_CHANGED),
                ("control_info", C.c_void_p), ("io_changed", C.c_void_p),
                ("param_changed", _PARAM_CHANGED), ("add_buffer", _ADD_BUFFER),
                ("remove_buffer", C.c_void_p), ("process", _PROCESS),
                ("drained", C.c_void_p), ("command", C.c_void_p),
                ("trigger_done", C.c_void_p)]


_SIGS = (
    ("pw_init", None, [C.c_void_p, C.c_void_p]),
    ("pw_thread_loop_new", C.c_void_p, [C.c_char_p, C.c_void_p]),
    ("pw_thread_loop_get_loop", C.c_void_p, [C.c_void_p]),
    ("pw_thread_loop_start", C.c_int, [C.c_void_p]),
    ("pw_thread_loop_stop", None, [C.c_void_p]),
    ("pw_thread_loop_destroy", None, [C.c_void_p]),
    ("pw_thread_loop_lock", None, [C.c_void_p]),
    ("pw_thread_loop_unlock", None, [C.c_void_p]),
    ("pw_context_new", C.c_void_p, [C.c_void_p, C.c_void_p, C.c_size_t]),
    ("pw_context_destroy", None, [C.c_void_p]),
    ("pw_context_connect_fd", C.c_void_p, [C.c_void_p, C.c_int, C.c_void_p, C.c_size_t]),
    ("pw_core_disconnect", C.c_int, [C.c_void_p]),
    ("pw_core_add_listener", C.c_int, [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]),
    ("pw_core_get_registry", C.c_void_p, [C.c_void_p, C.c_uint32, C.c_size_t]),
    ("pw_core_sync", C.c_int, [C.c_void_p, C.c_uint32, C.c_int]),
    ("pw_proxy_add_object_listener", None, [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]),
    ("pw_proxy_destroy", None, [C.c_void_p]),
    ("pw_registry_bind", C.c_void_p,
     [C.c_void_p, C.c_uint32, C.c_char_p, C.c_uint32, C.c_size_t]),
    ("pw_node_add_listener", C.c_int, [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]),
    ("pw_node_enum_params", C.c_int,
     [C.c_void_p, C.c_int, C.c_uint32, C.c_uint32, C.c_uint32, C.c_void_p]),
    ("pw_properties_new", C.c_void_p, [C.c_char_p]),
    ("pw_stream_new", C.c_void_p, [C.c_void_p, C.c_char_p, C.c_void_p]),
    ("pw_stream_add_listener", None, [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]),
    ("pw_stream_connect", C.c_int,
     [C.c_void_p, C.c_int, C.c_uint32, C.c_uint32, C.POINTER(C.c_void_p), C.c_uint32]),
    ("pw_stream_disconnect", C.c_int, [C.c_void_p]),
    ("pw_stream_destroy", None, [C.c_void_p]),
    ("pw_stream_dequeue_buffer", C.POINTER(_PwBuffer), [C.c_void_p]),
    ("pw_stream_queue_buffer", C.c_int, [C.c_void_p, C.POINTER(_PwBuffer)]),
)

_STREAM_STATES = {-1: "error", 0: "unconnected", 1: "connecting",
                  2: "paused", 3: "streaming"}


def load():
    lib = C.CDLL(LIB)
    for name, res, args in _SIGS:
        fn = getattr(lib, name)
        fn.restype = res
        fn.argtypes = args
    return lib


def buffer_facts(pw_buf_ptr) -> dict:
    """Mechanical facts proving a buffer existed. The image data is never
    mapped, read, hashed or stored — only the descriptors are looked at."""
    facts = {"observed_mono_ns": time.monotonic_ns()}
    try:
        pb = pw_buf_ptr.contents
        facts["pw_buffer_size"] = int(pb.size)
        facts["pw_buffer_time"] = int(pb.time)
        sb = pb.buffer.contents
        facts["n_datas"] = int(sb.n_datas)
        facts["n_metas"] = int(sb.n_metas)
        datas = []
        for i in range(min(int(sb.n_datas), 4)):
            d = sb.datas[i]
            entry = {"type": int(d.type), "flags": int(d.flags),
                     "maxsize": int(d.maxsize), "has_fd": int(d.fd) >= 0,
                     "data_pointer_present": bool(d.data)}
            if d.chunk:
                ch = d.chunk.contents
                entry["chunk"] = {"offset": int(ch.offset), "size": int(ch.size),
                                  "stride": int(ch.stride), "flags": int(ch.flags)}
            datas.append(entry)
        facts["datas"] = datas
    except Exception as exc:  # pragma: no cover - descriptor read is best effort
        facts["read_error"] = type(exc).__name__
    return facts
