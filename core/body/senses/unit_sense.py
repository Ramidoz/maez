# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/machine_proprioception_v0/unit_sense.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""Service sense — the systemd USER manager over D-Bus (dbus-fast), no text.

Two kinds of evidence, kept apart: `unit.snapshot@1` from `ListUnits` (a
snapshot), and `unit.signal@1` from `UnitNew` / `UnitRemoved` /
`PropertiesChanged` after `Subscribe` (native events). The D-Bus connection's
unique name is the segment's connection identity; a disconnect is a gap, and
after reconnecting a fresh snapshot is taken — nothing is synthesized for
the interval. Canonical units are never addressed by name here.
"""
from __future__ import annotations

import asyncio

from core.body.senses import envelope as en

BACKEND_ID = "systemd user manager via D-Bus (dbus-fast)"
SYSTEMD = "org.freedesktop.systemd1"
MANAGER_PATH = "/org/freedesktop/systemd1"
MANAGER_IFACE = "org.freedesktop.systemd1.Manager"
UNIT_IFACE = "org.freedesktop.systemd1.Unit"
SERVICE_IFACE = "org.freedesktop.systemd1.Service"
PROPS_IFACE = "org.freedesktop.DBus.Properties"


class UnitSense:
    def __init__(self, *, node, loop=None):
        self.node = node
        self.bus = None
        self.segment = None
        self.signals: list = []
        self._seq = 0
        self._handler = None

    async def connect(self, *, previous=None, reason="start"):
        from dbus_fast import BusType, Message, MessageType
        from dbus_fast.aio import MessageBus
        self.bus = await MessageBus(bus_type=BusType.SESSION).connect()
        self.segment = en.open_segment(node=self.node, channel_id="unit", backend_id=BACKEND_ID,
                                       previous=previous, reason=reason)
        self.segment["connection_identity"] = {"unique_name": self.bus.unique_name, "bus": "session"}
        self._seq = 0
        await self._call(MANAGER_IFACE, "Subscribe", "", [])
        for rule in (f"type='signal',sender='{SYSTEMD}',interface='{MANAGER_IFACE}'",
                     f"type='signal',sender='{SYSTEMD}',interface='{PROPS_IFACE}'"):
            await self.bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                                        interface="org.freedesktop.DBus", member="AddMatch",
                                        signature="s", body=[rule]))

        def handler(msg):
            if msg.message_type != MessageType.SIGNAL or msg.sender is None:
                return
            if msg.interface not in (MANAGER_IFACE, PROPS_IFACE):
                return
            if msg.interface == PROPS_IFACE:
                iface, changed, invalidated = msg.body
                if not str(iface).startswith(SYSTEMD):
                    return
                payload = {"signal": "PropertiesChanged", "object_path": msg.path, "interface": iface,
                           "changed": {k: _plain(v) for k, v in changed.items()},
                           "invalidated": list(invalidated)}
            elif msg.member in ("UnitNew", "UnitRemoved"):
                payload = {"signal": msg.member, "unit_name": msg.body[0], "object_path": msg.body[1]}
            elif msg.member in ("JobNew", "JobRemoved"):
                payload = {"signal": msg.member, "job": _plain(msg.body)}
            else:
                payload = {"signal": msg.member, "body": _plain(msg.body)}
            self.signals.append(en.sensor_record(
                segment=self.segment, node=self.node, channel_id="unit", backend_id=BACKEND_ID,
                kind="unit.signal@1", evidence_kind="native_event", standing="SENSED",
                payload=payload,
                source_native_identity={"basis": "dbus signal", "sender": msg.sender,
                                        "path": msg.path, "serial": msg.serial},
                sequence=self._next(), coverage={"kind": "native_event", "source_completeness": "dbus_ordered_on_this_connection"},
                source_sequence=msg.serial))

        self._handler = handler
        self.bus.add_message_handler(handler)
        return self.segment

    def _next(self):
        s = self._seq
        self._seq += 1
        return s

    async def _call(self, iface, member, signature, body, path=MANAGER_PATH):
        from dbus_fast import Message, MessageType
        reply = await self.bus.call(Message(destination=SYSTEMD, path=path, interface=iface,
                                            member=member, signature=signature, body=body))
        if reply.message_type == MessageType.ERROR:
            raise RuntimeError(f"{member}: {reply.error_name} {reply.body}")
        return reply.body

    async def _prop(self, path, iface, name):
        from dbus_fast import Message, MessageType
        reply = await self.bus.call(Message(destination=SYSTEMD, path=path, interface=PROPS_IFACE,
                                            member="Get", signature="ss", body=[iface, name]))
        if reply.message_type == MessageType.ERROR:
            return None
        return _plain(reply.body[0])

    async def snapshot(self, *, detail_for=None) -> dict:
        rows = (await self._call(MANAGER_IFACE, "ListUnits", "", []))[0]
        units = []
        for r in rows:
            name, desc, load, active, sub, following, path, job_id, job_type, job_path = r
            u = {"name": name, "load_state": load, "active_state": active, "substate": sub,
                 "object_path": str(path), "job_id": int(job_id)}
            if detail_for and name in detail_for:
                u["main_pid"] = await self._prop(str(path), SERVICE_IFACE, "MainPID")
                u["control_group"] = await self._prop(str(path), SERVICE_IFACE, "ControlGroup")
                u["invocation_id"] = _hex(await self._prop(str(path), UNIT_IFACE, "InvocationID"))
            units.append(u)
        units.sort(key=lambda u: u["name"])
        return en.sensor_record(
            segment=self.segment, node=self.node, channel_id="unit", backend_id=BACKEND_ID,
            kind="unit.snapshot@1", evidence_kind="snapshot", standing="SENSED",
            payload={"units": units, "count": len(units), "manager": "user"},
            source_native_identity={"basis": "ListUnits over the session bus",
                                    "connection": self.segment["connection_identity"]},
            sequence=self._next(), coverage={"kind": "snapshot", "instant_only": True})

    async def disconnect(self, *, reason="sensor_stopped"):
        if self._handler:
            try:
                self.bus.remove_message_handler(self._handler)
            except Exception:
                pass
        self.bus.disconnect()
        closed = en.close_segment(self.segment, node=self.node, reason=reason)
        self.segment = closed
        return closed


def _plain(v):
    from dbus_fast import Variant
    if isinstance(v, Variant):
        return _plain(v.value)
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, bytes):
        return v.hex()
    return v


def _hex(v):
    if isinstance(v, list) and all(isinstance(x, int) for x in v):
        return bytes(v).hex()
    return v
