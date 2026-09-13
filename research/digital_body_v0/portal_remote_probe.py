# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Read-only registry observer for a PORTAL-RESTRICTED PipeWire remote.

ISOLATED RESEARCH ONLY. See the package docstring.

The portal's `OpenPipeWireRemote` hands back a socket onto a permission-scoped
remote that exposes only the ScreenCast nodes the owner allowed. A census of
the ordinary host PipeWire daemon says nothing about what is inside that
remote, so this connects to the remote itself, through the normal
`pw_context_connect_fd` contract, and enumerates its registry.

Why ctypes rather than a binding: there is no GObject-introspection namespace
for libpipewire on this host, and `GstPipeWireDeviceProvider` enumerates
*devices* — a filtered view that could omit a ScreenCast stream node entirely
and produce a false "the node is absent". The registry is the unfiltered list,
and Ubuntu's libpipewire exports the proxy methods as real symbols, so the
supported C contract is reachable directly.

The observer never reads pixels, never starts a stream, and records only the
mechanically exposed identity fields this diagnosis needs.
"""
from __future__ import annotations

import ctypes as C
import time

LIB = "libpipewire-0.3.so.0"

PW_ID_CORE = 0
PW_VERSION_REGISTRY = 3

#: Exactly the identity fields this diagnosis needs. A node's property dict can
#: carry a great deal more; none of it is this experiment's business, and an
#: allowlist keeps the record from quietly becoming a description of the
#: owner's session.
PROP_ALLOWLIST = ("object.serial", "node.name", "media.class", "node.id", "object.path")


# --------------------------------------------------------------------------
# C layouts (validated against a self-opened socket before first use)
# --------------------------------------------------------------------------
class _SpaDictItem(C.Structure):
    _fields_ = [("key", C.c_char_p), ("value", C.c_char_p)]


class _SpaDict(C.Structure):
    _fields_ = [("flags", C.c_uint32), ("n_items", C.c_uint32),
                ("items", C.POINTER(_SpaDictItem))]


_GLOBAL = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_uint32, C.c_char_p,
                      C.c_uint32, C.POINTER(_SpaDict))
_GLOBAL_REMOVE = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32)
_DONE = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_int)
_ERROR = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_int, C.c_int, C.c_char_p)


class _RegistryEvents(C.Structure):
    _fields_ = [("version", C.c_uint32), ("_pad", C.c_uint32),
                ("global_", _GLOBAL), ("global_remove", _GLOBAL_REMOVE)]


class _CoreEvents(C.Structure):
    _fields_ = [("version", C.c_uint32), ("_pad", C.c_uint32),
                ("info", C.c_void_p), ("done", _DONE), ("ping", C.c_void_p),
                ("error", _ERROR), ("remove_id", C.c_void_p),
                ("bound_id", C.c_void_p), ("add_mem", C.c_void_p),
                ("remove_mem", C.c_void_p), ("bound_props", C.c_void_p)]


_SIGNATURES = (
    ("pw_init", None, [C.c_void_p, C.c_void_p]),
    ("pw_main_loop_new", C.c_void_p, [C.c_void_p]),
    ("pw_main_loop_get_loop", C.c_void_p, [C.c_void_p]),
    ("pw_main_loop_quit", C.c_int, [C.c_void_p]),
    ("pw_main_loop_destroy", None, [C.c_void_p]),
    ("pw_loop_iterate", C.c_int, [C.c_void_p, C.c_int]),
    ("pw_loop_enter", None, [C.c_void_p]),
    ("pw_loop_leave", None, [C.c_void_p]),
    ("pw_context_new", C.c_void_p, [C.c_void_p, C.c_void_p, C.c_size_t]),
    ("pw_context_destroy", None, [C.c_void_p]),
    ("pw_context_connect_fd", C.c_void_p, [C.c_void_p, C.c_int, C.c_void_p, C.c_size_t]),
    ("pw_core_disconnect", C.c_int, [C.c_void_p]),
    ("pw_core_get_registry", C.c_void_p, [C.c_void_p, C.c_uint32, C.c_size_t]),
    ("pw_core_add_listener", C.c_int, [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]),
    ("pw_proxy_add_object_listener", None, [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]),
    ("pw_proxy_destroy", None, [C.c_void_p]),
    ("pw_core_sync", C.c_int, [C.c_void_p, C.c_uint32, C.c_int]),
)


def _load():
    lib = C.CDLL(LIB)
    for name, res, args in _SIGNATURES:
        fn = getattr(lib, name)
        fn.restype = res
        fn.argtypes = args
    return lib


def _props_to_dict(props_ptr) -> dict:
    """The allowlisted identity fields, and nothing else."""
    out: dict = {}
    if not props_ptr:
        return out
    d = props_ptr.contents
    for i in range(int(d.n_items)):
        item = d.items[i]
        key = item.key.decode("utf-8", "replace") if item.key else ""
        if key in PROP_ALLOWLIST:
            out[key] = item.value.decode("utf-8", "replace") if item.value else None
    return out


def registry_global_record(*, global_id, permissions, type_name, version, props,
                           observed_mono_ns) -> dict:
    """One `global` the restricted remote exposed. Identity only, no meaning."""
    short = str(type_name or "").rsplit(":", 1)[-1]
    return {
        "record_kind": "pw_global",
        "global_id": int(global_id),
        "permissions": int(permissions),
        "type": str(type_name or ""),
        "type_short": short,
        "interface_version": int(version),
        "props": dict(props or {}),
        "object_serial": (props or {}).get("object.serial"),
        "node_name": (props or {}).get("node.name"),
        "media_class": (props or {}).get("media.class"),
        "observed_mono_ns": int(observed_mono_ns),
    }


def registry_remove_record(*, global_id, observed_mono_ns) -> dict:
    """A `global_remove` — the only mechanical evidence of target lifetime loss."""
    return {
        "record_kind": "pw_global_remove",
        "global_id": int(global_id),
        "observed_mono_ns": int(observed_mono_ns),
    }


class PortalRemoteObserver:
    """A live, read-only view of one portal-restricted PipeWire remote.

    Takes ownership of the fd it is given. The loop is driven incrementally
    (`pw_loop_iterate`) rather than by a blocking main loop, so the observer can
    stay alive and keep recording add/remove events across another client's
    connection attempt, with no threads.
    """

    def __init__(self, fd: int):
        self._lib = _load()
        self._lib.pw_init(None, None)
        self._fd = int(fd)
        self._ml = self._lib.pw_main_loop_new(None)
        self._loop = self._lib.pw_main_loop_get_loop(self._ml)
        self._ctx = self._lib.pw_context_new(self._loop, None, 0)
        self._core = self._lib.pw_context_connect_fd(self._ctx, self._fd, None, 0)
        if not self._core:
            raise RuntimeError("pw_context_connect_fd returned NULL")
        self.globals: dict = {}
        self.events: list = []
        self.errors: list = []
        self._done_seq = None

        def _on_global(_data, gid, perms, gtype, ver, props):
            rec = registry_global_record(
                global_id=gid, permissions=perms,
                type_name=gtype.decode("utf-8", "replace") if gtype else "",
                version=ver, props=_props_to_dict(props),
                observed_mono_ns=time.monotonic_ns(),
            )
            self.globals[int(gid)] = rec
            self.events.append(rec)

        def _on_global_remove(_data, gid):
            rec = registry_remove_record(global_id=gid, observed_mono_ns=time.monotonic_ns())
            self.globals.pop(int(gid), None)
            self.events.append(rec)

        def _on_done(_data, cid, seq):
            self._done_seq = int(seq)

        def _on_error(_data, cid, seq, res, message):
            self.errors.append({
                "record_kind": "pw_core_error",
                "id": int(cid), "seq": int(seq), "res": int(res),
                "message": message.decode("utf-8", "replace") if message else None,
                "observed_mono_ns": time.monotonic_ns(),
            })

        # the CFUNCTYPE objects must outlive the listeners or Python frees them
        self._cb_global = _GLOBAL(_on_global)
        self._cb_global_remove = _GLOBAL_REMOVE(_on_global_remove)
        self._cb_done = _DONE(_on_done)
        self._cb_error = _ERROR(_on_error)
        self._reg_events = _RegistryEvents(
            version=0, global_=self._cb_global, global_remove=self._cb_global_remove)
        self._core_events = _CoreEvents(version=0, done=self._cb_done, error=self._cb_error)
        self._hook_reg = (C.c_byte * 256)()
        self._hook_core = (C.c_byte * 256)()

        self._lib.pw_core_add_listener(
            self._core, C.byref(self._hook_core), C.byref(self._core_events), None)
        self._registry = self._lib.pw_core_get_registry(self._core, PW_VERSION_REGISTRY, 0)
        if not self._registry:
            raise RuntimeError("pw_core_get_registry returned NULL")
        self._lib.pw_proxy_add_object_listener(
            self._registry, C.byref(self._hook_reg), C.byref(self._reg_events), None)
        self._lib.pw_loop_enter(self._loop)
        self._closed = False

    def sync(self, *, timeout_s: float = 3.0) -> dict:
        """Round-trip the core and wait for `done`, so the census is not a race
        against initial registry delivery."""
        self._done_seq = None
        seq = self._lib.pw_core_sync(self._core, PW_ID_CORE, 0)
        deadline = time.monotonic() + float(timeout_s)
        while self._done_seq is None and time.monotonic() < deadline:
            self._lib.pw_loop_iterate(self._loop, 50)
        return {
            "requested_seq": int(seq),
            "done_seq": self._done_seq,
            "synchronized": self._done_seq is not None,
            "observed_mono_ns": time.monotonic_ns(),
        }

    def pump(self, *, seconds: float) -> None:
        """Keep observing for a while, collecting add/remove events."""
        deadline = time.monotonic() + float(seconds)
        while time.monotonic() < deadline:
            self._lib.pw_loop_iterate(self._loop, 50)

    def snapshot(self) -> list:
        return [dict(v) for v in self.globals.values()]

    def nodes(self) -> list:
        return [g for g in self.snapshot() if g["type_short"] == "Node"]

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._lib.pw_loop_leave(self._loop)
            if self._registry:
                self._lib.pw_proxy_destroy(self._registry)
            if self._core:
                self._lib.pw_core_disconnect(self._core)
            if self._ctx:
                self._lib.pw_context_destroy(self._ctx)
            if self._ml:
                self._lib.pw_main_loop_destroy(self._ml)
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# --------------------------------------------------------------------------
# cross-remote identity preflight
# --------------------------------------------------------------------------
IDENTITY_FIELDS = ("global_id", "object_serial", "node_name", "media_class")


def target_identity(snapshot, *, portal_node_id):
    """The identity of the portal's node as ONE remote sees it, or None.

    Ambiguity is refused rather than resolved: if the remote exposes more than
    one Node, or the portal's node is not among them, there is no single target
    identity to report.
    """
    nodes = [g for g in snapshot if g.get("type_short") == "Node"]
    if len(nodes) != 1:
        return None, ("no_nodes_visible" if not nodes else f"ambiguous_{len(nodes)}_nodes_visible")
    node = nodes[0]
    if int(node["global_id"]) != int(portal_node_id):
        return None, "visible_node_is_not_the_portal_node"
    return {f: node.get(f) for f in IDENTITY_FIELDS}, None


def compare_remote_identities(a, b) -> dict:
    """Do two independently opened portal remotes agree on the target?

    Disagreement, absence or ambiguity all stop the experiment before any
    GStreamer attempt: a serial worth targeting is one that two independent
    views of the same session both report.
    """
    if a is None or b is None:
        return {"matched": False, "reason": "identity_unavailable_on_at_least_one_remote",
                "a": a, "b": b, "differing_fields": []}
    differing = [f for f in IDENTITY_FIELDS if a.get(f) != b.get(f)]
    return {
        "matched": not differing,
        "reason": "identities_agree" if not differing else "identities_differ",
        "a": a, "b": b, "differing_fields": differing,
    }


def classify_serial_outcome(*, preflight_matched, buffers, terminal, reached_streaming) -> dict:
    """The S1-S5 tree, frozen before the run."""
    if not preflight_matched:
        return {"case": "S5", "meaning": "target identity differed between portal remotes; "
                                        "stopped before GStreamer"}
    msg = str((terminal or {}).get("error_message") or "")
    if terminal is None and buffers > 0:
        return {"case": "S1", "meaning": "serial target connected and buffers arrived"}
    if terminal is None and reached_streaming and buffers == 0:
        return {"case": "S2", "meaning": "serial target reached streaming state; no buffers arrived"}
    if terminal is not None and "target not found" in msg:
        return {"case": "S3", "meaning": "serial target failed with the same target not found"}
    if terminal is not None:
        return {"case": "S4", "meaning": "serial target failed differently"}
    return {"case": "S2", "meaning": "no terminal error and no buffers within the bound"}
