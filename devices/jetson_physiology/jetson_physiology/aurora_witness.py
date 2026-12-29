"""GET only, through an operator-provisioned authenticated tunnel.

A local forwarding socket accepting TCP is not proof of remote reachability.
An HTTP reply establishes reachability under the tunnel assumption. Even
then 'down' means health unavailable/non-alive, never a proven power loss.
"""

import asyncio
import ipaddress
import json
import time
from urllib.parse import urlsplit

from .wire import ALIVE, DOWN, UNCERTAIN, instant, valid_witness


def _projection(data):
    if not isinstance(data, dict) or data.get("status") != "alive":
        return {}

    def nested(group, key):
        obj = data.get(group, {})
        return obj.get(key) if isinstance(obj, dict) else None

    return dict(
        boot_time=data.get("boot_time"),
        last_cycle=data.get("last_cycle"),
        cycle_count=data.get("cycle_count"),
        watchdog_state=nested("metacognitive_watchdog", "watchdog_state"),
        gpu_temp_c=nested("system", "gpu_temp_c"),
    )


def _invalid_constant(_token):
    raise ValueError("non-JSON number")


def _unique(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("ambiguous health JSON")
    return obj


class Probe:
    def __init__(self, url, *, timeout=2.0):
        dest = urlsplit(url)
        host = dest.hostname
        ip = ipaddress.ip_address("127.0.0.1" if host == "localhost" else host)
        if not (
            dest.scheme == "http"
            and dest.path == "/health"
            and not dest.query
            and not dest.fragment
            and dest.username is None
            and "%" not in str(ip)
            and 0 < timeout <= 10
            and ip.is_loopback
        ):
            raise ValueError("expected /health via authenticated loopback tunnel")
        self.host = str(ip)
        self.port = dest.port if dest.port is not None else 80
        self.timeout = timeout

    async def _get(self):
        # HTTP/1.0 close framing, no redirects, DNS, cookies or proxy inheritance.
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(b"GET /health HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            await writer.drain()
            headers = await reader.readuntil(b"\r\n\r\n")
            line = headers.split(b"\r\n", 1)[0].split()
            if len(line) < 2 or line[0] not in (b"HTTP/1.0", b"HTTP/1.1") or not line[1].isdigit():
                return UNCERTAIN, {}
            if line[1] != b"200":
                return DOWN, {}
            limit = 512 * 1024
            lengths = []
            for header in headers.split(b"\r\n")[1:]:
                name, _, value = header.partition(b":")
                if name.lower() == b"transfer-encoding":
                    return DOWN, {}  # Unsupported framing for HTTP/1.0
                if name.lower() == b"content-length":
                    lengths.append(value.strip())
            if lengths:
                if len(lengths) != 1 or not lengths[0].isdigit() or len(lengths[0]) > 8:
                    return DOWN, {}
                size = int(lengths[0])
                if size > limit:
                    return DOWN, {}
                body = await reader.readexactly(size)
            else:
                body = bytearray()
                while chunk := await reader.read(16384):
                    body.extend(chunk)
                    if len(body) > limit:
                        return DOWN, {}
            try:
                data = json.loads(body, object_pairs_hook=_unique, parse_constant=_invalid_constant)
            except (ValueError, RecursionError):
                return DOWN, {}
            details = _projection(data)
            return (ALIVE, details) if details else (DOWN, {})
        finally:
            writer.close()

    async def sample(self):
        start = time.monotonic()
        try:
            state, details = await asyncio.wait_for(self._get(), self.timeout)
        except (
            OSError,
            asyncio.TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            state, details = UNCERTAIN, {}
        w = dict(
            state=state,
            observed_at=time.time(),
            rtt_ms=1000 * (time.monotonic() - start),
            boot_time=None,
            last_cycle=None,
            cycle_count=None,
            watchdog_state=None,
            gpu_temp_c=None,
        )
        if not valid_witness(w | details):
            return w | {"state": DOWN}
        return w | details


def transition(previous, w, *, mono, boot_id):
    """Append only changes. Duration spans first missed to first recovered probe.
    boot_time belongs to the Aurora daemon. Never subtract across Jetson boots.
    """
    prev = previous or {}
    known = prev.get("last_boot")
    current = w["boot_time"]
    changed = bool(known and current and instant(known) != instant(current))
    if prev.get("state") == w["state"] and not changed:
        return None
    start = prev.get("outage_start") if prev.get("state") != ALIVE else None
    start_mono = (
        prev.get("start_mono") if start is not None and prev["boot_id"] == boot_id else None
    )
    end = duration = None
    if w["state"] != ALIVE and start is None:
        start, start_mono = w["observed_at"], mono
    if w["state"] == ALIVE and start is not None:
        end = w["observed_at"]
        if start_mono is not None and mono >= start_mono:
            duration = mono - start_mono
    return dict(
        **w,
        mono=mono,
        boot_id=boot_id,
        last_boot=current or known,
        boot_changed=changed,
        outage_start=start,
        start_mono=start_mono,
        outage_end=end,
        observed_seconds=duration,
    )
