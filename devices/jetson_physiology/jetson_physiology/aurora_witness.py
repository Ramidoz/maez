"""GET only, through an operator-provisioned authenticated tunnel.

A local forwarding socket accepting TCP is not proof of remote reachability.
An HTTP reply establishes reachability under the tunnel assumption. Even
then 'down' means health unavailable/non-alive, never a proven power loss.
"""

import asyncio
from collections import deque
import ipaddress
import json
import math
import re
from statistics import median
import time
from urllib.parse import urlsplit

from .wire import ALIVE, DOWN, UNCERTAIN, instant, number, valid_witness


# Socket and scheduler liveness bounds in seconds. A cold start can use the
# whole socket budget so our first observation is not censored by a guess.
MIN_TIMEOUT, MAX_TIMEOUT = 1.0, 30.0
MIN_INTERVAL, MAX_INTERVAL = 2.0, 60.0
MAX_BACKOFF = max(MAX_TIMEOUT / MIN_TIMEOUT, MAX_INTERVAL / MIN_INTERVAL)
DEFAULT_TICK_S = 1.0  # Independent sensor publication cadence, overridden by --interval.


class AdaptiveWitness:
    """Local, per-probe timing. Never feed a censored wait into the RTT window."""

    WINDOW = 128

    def __init__(self, state=None):
        state = state or {}
        self.rtts = deque(state.get("rtts", ()), maxlen=self.WINDOW)
        self.srtt = state.get("srtt", 0.0)
        self.rttvar = state.get("rttvar", 0.0)
        self.backoff = state.get("backoff", 1)
        self.phi = state.get("phi")
        self.timeout_cap = MAX_TIMEOUT
        self.interval_cap = MAX_INTERVAL

    def snapshot(self):
        return dict(
            rtts=list(self.rtts),
            srtt=self.srtt,
            rttvar=self.rttvar,
            backoff=self.backoff,
            phi=self.phi,
        )

    def observe(self, witness):
        ms = witness.get("rtt_ms")
        if not number(ms) or ms < 0:
            return  # Historical transition-only observations have no timing.
        rtt = ms / 1000
        # Hayashibara et al. (2004), applied to RTT. Score against the prior
        # empirical survival function with one pseudocount for unseen tails.
        tail = sum(t >= rtt for t in self.rtts)
        self.phi = math.log10((len(self.rtts) + 1) / (tail + 1)) if self.rtts else None
        if witness["state"] == UNCERTAIN:
            self.backoff = min(2 * self.backoff, MAX_BACKOFF)
            return
        # RFC 6298 §2. Measure deviation from the *previous* smoothed RTT.
        self.backoff = 1
        if self.rtts:
            self.rttvar += (abs(self.srtt - rtt) - self.rttvar) / 4
            self.srtt += (rtt - self.srtt) / 8
        else:
            self.srtt, self.rttvar = rtt, rtt / 2
        self.rtts.append(rtt)

    def next_timeout(self):
        if not self.rtts:
            return self.timeout_cap
        # Reserve one typical RTT beyond the observed tail, even after a
        # quiet run drives the Jacobson deviation estimate toward zero.
        tail = max(self.rtts) + median(self.rtts)
        base = max(MIN_TIMEOUT, self.srtt + 4 * self.rttvar, tail)
        return min(self.timeout_cap, base * self.backoff)

    def next_interval(self):
        # Sleep after completion. Four smoothed RTTs idle per RTT in flight.
        return min(self.interval_cap, max(MIN_INTERVAL, 4 * self.srtt) * self.backoff)

    def summary(self, publication_s=DEFAULT_TICK_S):
        timeout, interval = self.next_timeout(), self.next_interval()
        ms = sorted(t * 1000 for t in self.rtts)
        n = len(ms)
        return dict(
            timeout_s=timeout,
            interval_s=interval,
            stale_after_s=interval + timeout + publication_s,
            samples=n,
            sample_count=n,
            phi=self.phi,
            p50_ms=median(ms) if n else None,
            p95_ms=ms[math.ceil(0.95 * n) - 1] if n else None,
        )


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
    def __init__(self, url, *, timeout=MAX_TIMEOUT):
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
            and number(timeout)
            and 0 < timeout <= MAX_TIMEOUT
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
            line, *fields = headers[:-4].split(b"\r\n")
            status = re.fullmatch(rb"HTTP/1\.[01] ([1-5][0-9]{2}) [^\r\n]*", line)
            if not status:
                return UNCERTAIN, {}
            limit = 512 * 1024
            lengths = []
            for header in fields:
                name, separator, value = header.partition(b":")
                if not separator or not re.fullmatch(rb"[!#$%&'*+.^_`|~0-9a-zA-Z-]+", name):
                    return UNCERTAIN, {}
                if re.search(rb"[\x00-\x08\x0a-\x1f\x7f]", value):
                    return UNCERTAIN, {}
                if name.lower() == b"transfer-encoding":
                    return UNCERTAIN, {}  # Unsupported framing for HTTP/1.0
                if name.lower() == b"content-length":
                    lengths.append(value.strip())
            if lengths:
                if len(lengths) != 1 or not lengths[0].isdigit() or len(lengths[0]) > 8:
                    return UNCERTAIN, {}
                size = int(lengths[0])
                if size > limit:
                    return UNCERTAIN, {}
                body = await reader.readexactly(size)
            else:
                body = bytearray()
                while chunk := await reader.read(16384):
                    body.extend(chunk)
                    if len(body) > limit:
                        return UNCERTAIN, {}
            if status[1] != b"200":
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
