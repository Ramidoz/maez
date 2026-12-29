"""Passive sampler. Diagnostics use a local JSON dump only, with no listener."""

import argparse
import asyncio
from contextlib import closing
import json
import math
from pathlib import Path
import signal
import sqlite3
import time
import uuid

from .aurora_witness import Probe
from .sensors import Sensors
from .store import Journal, diagnostics
from .wire import Reading, SCHEMA_VERSION, effective_witness_state, sign_envelope


def monotonic():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def status(tick, key, *, stale_after=30.0):
    if not tick:
        return dict(witness_state="unknown")
    data = {k: tick[k] for k in ("seq", "ts", "physiology", "witness")}
    now = time.time()
    state = effective_witness_state(
        Reading(**data), received_at=now, now=now, stale_after=stale_after
    )
    envelope = sign_envelope(dict(schema_version=SCHEMA_VERSION, **data), key) if key else None
    return dict(**tick, witness_state=state, envelope=envelope)


async def run(args, path):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    dev = Sensors(args.sysfs_root, args.proc_root)
    try:
        boot = (
            args.proc_root / "sys/kernel/random/boot_id"
        ).read_text().strip() or uuid.uuid4().hex
    except OSError:
        boot = uuid.uuid4().hex
    probe = Probe(args.health_url, timeout=args.health_timeout) if args.health_url else None

    async def watch():
        while True:
            journal.probed(await probe.sample(), monotonic(), boot)
            await asyncio.sleep(args.health_interval)

    with Journal(path, max_rows=args.max_rows) as journal:
        task = asyncio.create_task(watch()) if probe and not args.once else None
        try:
            start = monotonic()
            if probe and args.once:
                journal.probed(await probe.sample(), monotonic(), boot)
            deadline = start + args.interval
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), max(0, deadline - monotonic()))
                    break
                except asyncio.TimeoutError:
                    pass
                if task and task.done():
                    task.result()
                y = dev.read()
                mono = monotonic()
                # No commanded pulses in this process. Unknown external work stays in y.
                journal.record(
                    y,
                    [0.0],
                    time.time(),
                    mono,
                    boot,
                    initial_dt=mono - start,
                )
                if args.once:
                    break
                deadline += args.interval
                if deadline <= monotonic():
                    deadline = monotonic() + args.interval
            journal.checkpoint()
            return diagnostics(journal.db)
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--state-dir", type=Path, default=Path.home() / ".local/state/maez-jetson-physiology"
    )
    p.add_argument("--sysfs-root", type=Path, default=Path("/sys"))
    p.add_argument("--proc-root", type=Path, default=Path("/proc"))
    p.add_argument("--key-file", type=Path, help="local dedicated binary HMAC key for signed JSON")
    p.add_argument("--interval", type=float, default=1)
    p.add_argument("--max-rows", type=int, default=86400)
    p.add_argument(
        "--health-url", help="operator-attested authenticated loopback forward to Aurora /health"
    )
    p.add_argument("--health-timeout", type=float, default=5.0)
    p.add_argument("--health-interval", type=float, default=10.0)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--once", action="store_true")
    modes.add_argument("--status", action="store_true")
    args = p.parse_args()
    if (
        not math.isfinite(args.interval)
        or args.interval <= 0
        or args.max_rows < 1
        or not math.isfinite(args.health_timeout)
        or not (0 < args.health_timeout <= 10)
        or not math.isfinite(args.health_interval)
        or args.health_interval <= 0
    ):
        p.error("interval, retention, health timeout (0..10s) and health interval must be valid")
    path = args.state_dir / "physiology.db"
    key = args.key_file.read_bytes() if args.key_file else None
    if key is not None and len(key) < 32:
        p.error("key too short")
    if args.status:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            tick = diagnostics(db)
    else:
        args.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        tick = asyncio.run(run(args, path))
    if args.once or args.status:
        stale_after = max(15.0, args.health_interval + args.health_timeout + 5.0)
        print(json.dumps(status(tick, key, stale_after=stale_after), allow_nan=False))


if __name__ == "__main__":
    main()
