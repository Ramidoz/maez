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


def video_format_name(format_id) -> str:
    """The SPA video format name for an id, or the id as text. Best effort by
    construction: an unknown id is reported as itself, never guessed."""
    return _VIDEO_FORMAT_NAMES.get(int(format_id), str(format_id))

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


# --------------------------------------------------------------------------
# `spa.fixated_value@1` — reading a negotiated SPA value mechanically
# --------------------------------------------------------------------------
#: A negotiated format is FIXATED: every property has settled on one value.
#: SPA may still transmit that one value wrapped in a `Choice`, because the
#: same property type carries both an offer (a range, a step, an enumeration)
#: and a result (one value). Unwrapping a singleton wrapper CHOOSES NOTHING —
#: the wrapper holds exactly one member, so the wrapped and bare forms denote
#: the same value. That is the only unwrapping this contract performs.
#:
#: Everything else would require SELECTING a value out of a set the source
#: offered, and a selection is a negotiation decision, not a canonicalization
#: step. A range carries its default first; returning that default to make
#: canonicalization succeed is precisely the failure this refuses.
FIXATION_CONTRACT = "spa.fixated_value@1"

#: Choice kinds that MAY denote a single settled value, and then only when
#: they contain exactly one.
FIXATABLE_CHOICE_TYPES = ("None", "Enum")

#: Choice kinds that describe a SET by construction. No arity makes them
#: fixated — a range whose bounds happen to coincide is still a range, and
#: collapsing it is a decision this layer has no standing to make.
NON_FIXATABLE_CHOICE_TYPES = ("Range", "Step", "Flags")

#: Closed refusal vocabulary. A reason may carry a `:detail` suffix; its head
#: is always one of these.
FIXATION_REASONS = (
    "value_absent",
    "empty_choice",
    "choice_not_singleton",
    "not_fixated_choice",
    "unsupported_choice_type",
    "wrong_value_kind",
    "malformed_rectangle",
    "malformed_fraction",
    "malformed_id",
)


def _is_choice(value) -> bool:
    return isinstance(value, dict) and "choice" in value and "values" in value


def resolve_fixated_value(value) -> tuple:
    """(value, None) or (None, reason) under `spa.fixated_value@1`.

    Handles, uniformly and for every property: a bare value; a `Choice(None)`
    holding exactly one value; a single-member `Choice(Enum)`. Fails closed on
    an empty choice, a multi-value choice where nothing has mechanically
    selected one member, a set-shaped choice, and an unrecognised choice kind.
    """
    if value is None:
        return None, "value_absent"
    if not _is_choice(value):
        return value, None
    kind = value.get("choice")
    values = value.get("values") or []
    if kind not in FIXATABLE_CHOICE_TYPES and kind not in NON_FIXATABLE_CHOICE_TYPES:
        return None, f"unsupported_choice_type:{kind}"
    if not values:
        return None, f"empty_choice:{kind}"
    if kind in NON_FIXATABLE_CHOICE_TYPES:
        return None, f"not_fixated_choice:{kind}"
    if len(values) != 1:
        return None, f"choice_not_singleton:{kind}:{len(values)}"
    return resolve_fixated_value(values[0])


def _pos_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _nonneg_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def resolve_rectangle(value) -> tuple:
    """({'width','height'}, None) or (None, reason). Never coerces."""
    got, why = resolve_fixated_value(value)
    if got is None:
        return None, why
    if not isinstance(got, dict) or "width" not in got or "height" not in got:
        return None, "wrong_value_kind:expected_rectangle"
    if not _pos_int(got.get("width")) or not _pos_int(got.get("height")):
        return None, f"malformed_rectangle:{got.get('width')}x{got.get('height')}"
    return {"width": int(got["width"]), "height": int(got["height"])}, None


def resolve_fraction(value) -> tuple:
    """({'num','denom'}, None) or (None, reason).

    A zero numerator is a real reading — a screencast source negotiates 0/1
    for a variable rate — so only a zero or negative denominator is malformed.
    """
    got, why = resolve_fixated_value(value)
    if got is None:
        return None, why
    if not isinstance(got, dict) or "num" not in got or "denom" not in got:
        return None, "wrong_value_kind:expected_fraction"
    if not _nonneg_int(got.get("num")) or not _pos_int(got.get("denom")):
        return None, f"malformed_fraction:{got.get('num')}/{got.get('denom')}"
    return {"num": int(got["num"]), "denom": int(got["denom"])}, None


def resolve_id(value) -> tuple:
    """(int, None) or (None, reason)."""
    got, why = resolve_fixated_value(value)
    if got is None:
        return None, why
    if not isinstance(got, dict) or "id" not in got:
        return None, "wrong_value_kind:expected_id"
    if not _nonneg_int(got.get("id")):
        return None, f"malformed_id:{got.get('id')}"
    return int(got["id"]), None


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
    resolved_format, format_why = resolve_id(p.get(SPA_FORMAT_VIDEO_format))
    resolved_size, size_why = resolve_rectangle(p.get(SPA_FORMAT_VIDEO_size))
    resolved_rate, rate_why = resolve_fraction(p.get(SPA_FORMAT_VIDEO_framerate))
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
        # the raw value is kept so the SAME fixation contract can be applied
        # later, offline, to a format recorded earlier
        "format_raw": p.get(SPA_FORMAT_VIDEO_format),
        # --- `spa.fixated_value@1`, applied identically to format, size and
        # framerate. An EnumFormat OFFER is a set and resolves to nothing here;
        # a negotiated Format resolves to exactly what was settled on.
        "fixation_contract": FIXATION_CONTRACT,
        "resolved_format_id": resolved_format,
        "resolved_format_reason": format_why,
        "resolved_format_name": (
            None if resolved_format is None
            else _VIDEO_FORMAT_NAMES.get(resolved_format, str(resolved_format))
        ),
        "resolved_size": resolved_size,
        "resolved_size_reason": size_why,
        "resolved_framerate": resolved_rate,
        "resolved_framerate_reason": rate_why,
        "is_fixated": resolved_format is not None and resolved_size is not None,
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
