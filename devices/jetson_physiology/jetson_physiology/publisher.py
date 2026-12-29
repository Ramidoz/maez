"""Publish signed structured observations through the operator's loopback tunnel."""

import asyncio
import ipaddress
import os
import re
import sqlite3
import stat
from urllib.parse import urlsplit

from .aurora_witness import DEFAULT_TICK_S
from .store import encode, unpack
from .wire import (
    CHANNELS,
    MAX_STALE_AFTER_S,
    MAX_TRANSITIONS,
    MODEL_FIELDS,
    REPORT_SCHEMA_VERSION,
    TRANSITION_FIELDS,
    sign_report,
)

_PATH = "/body/jetson_physiology"


def load_key(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ValueError("unsafe key")
        return stream.read()


class Publisher:
    def __init__(self, url, key: bytes):
        dest = urlsplit(url)
        ip = ipaddress.ip_address(dest.hostname)
        host = "[::1]" if ip.version == 6 else "127.0.0.1"
        # Exact round trip also rejects stripped whitespace, empty ?/# and userinfo.
        if not (ip.is_loopback and dest.port and url == f"http://{host}:{dest.port}{_PATH}"):
            raise ValueError("expected loopback tunnel URL with explicit port")
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("dedicated key of at least 32 bytes required")
        self.host, self.port, self.key = str(ip), dest.port, key

    async def _post(self, signed):
        body = encode(signed)
        reader, writer = await asyncio.open_connection(self.host, self.port, limit=8192)
        try:
            headers = (
                f"POST {_PATH} HTTP/1.0\r\nHost: localhost\r\n"
                f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            )
            writer.write(headers.encode("ascii") + body)
            await writer.drain()
            # No redirects, proxy inheritance or response content ingestion.
            response = await reader.readuntil(b"\r\n\r\n")
            return re.match(rb"HTTP/1\.[01] 200 [^\r\n]*\r\n", response) is not None
        finally:
            writer.close()

    def _report(self, journal, publication_s):
        # An immediate recovery can precede the first sensor tick after
        # restart. Never attach restored vitals from a previous session.
        tick = journal.session_tick
        if tick is None:
            if journal.witness is None:
                raise ValueError("no observation this session")
            tick = dict(
                ts=journal.witness["observed_at"],
                mono=journal.probe_mono,
                boot_id=journal.probe_boot_id,
                physiology=dict.fromkeys(CHANNELS),
            )
        model = journal.witness_model.summary(publication_s)
        # Very sparse sensor schedules can exceed the physical wire bound.
        model["stale_after_s"] = min(model["stale_after_s"], MAX_STALE_AFTER_S)
        rows = journal.db.execute(
            "SELECT * FROM events ORDER BY seq DESC LIMIT ?", (MAX_TRANSITIONS,)
        )
        history = [{k: event[k] for k in TRANSITION_FIELDS} for event in map(unpack, rows)]
        return sign_report(
            dict(
                schema_version=REPORT_SCHEMA_VERSION,
                seq=journal.reserve_publish_seq(),
                ts=tick["ts"],
                boot_id=tick["boot_id"],
                uptime_s=tick["mono"],
                physiology=tick["physiology"],
                # Probe completion can be newer than the last sensor tick.
                witness=journal.witness,
                stale_after_s=model["stale_after_s"],
                witness_model={k: model[k] for k in MODEL_FIELDS},
                recent_transitions=history[::-1],
            ),
            self.key,
        )

    async def publish(self, journal, *, publication_s=DEFAULT_TICK_S):
        try:
            signed = self._report(journal, publication_s)
            return await asyncio.wait_for(self._post(signed), journal.witness_model.next_timeout())
        except (
            OSError,
            ValueError,
            KeyError,
            sqlite3.Error,
            asyncio.TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            return False
