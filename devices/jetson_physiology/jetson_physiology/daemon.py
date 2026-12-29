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

from .aurora_witness import (
    DEFAULT_TICK_S,
    MAX_INTERVAL,
    MAX_TIMEOUT,
    MIN_INTERVAL,
    MIN_TIMEOUT,
    AdaptiveWitness,
    Probe,
)
from .publisher import Publisher, load_key
from .sensors import Sensors
from .store import Journal, diagnostics
from .wire import Reading, SCHEMA_VERSION, effective_witness_state, sign_envelope


def monotonic():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def status(tick, key, *, stale_after=None):
    if not tick or "seq" not in tick:
        return dict(tick or {"witness_model": AdaptiveWitness().summary()}, witness_state="unknown")
    if stale_after is None:
        stale_after = tick.get("witness_model", {}).get("stale_after_s")
    data = {k: tick[k] for k in ("seq", "ts", "physiology", "witness")}
    now = time.time()
    state = effective_witness_state(
        Reading(**data), received_at=now, now=now, stale_after=stale_after
    )
    envelope = sign_envelope(dict(schema_version=SCHEMA_VERSION, **data), key) if key else None
    return dict(**tick, witness_state=state, envelope=envelope)


async def run(args, path, *, publisher=None):
    if getattr(args, "publish_url", None) and publisher is None:
        publisher = Publisher(args.publish_url, load_key(args.key_file))
    first_tick = asyncio.Event()
    sends = set()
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

    async def sample():
        probe = Probe(args.health_url, timeout=model.next_timeout())
        journal.probed(await probe.sample(), monotonic(), boot)

    async def watch():
        while True:
            if args.health_url:
                await sample()
            if publisher:
                # Send on the same cycle as every transition and unchanged probe.
                # Without probes the first tick is our first actual observation.
                if not args.health_url:
                    await first_tick.wait()
                send = asyncio.create_task(publisher.publish(journal, publication_s=args.interval))
                sends.add(send)
                send.add_done_callback(sends.discard)
            await asyncio.sleep(model.next_interval())

    with Journal(path, max_rows=args.max_rows) as journal:
        model = journal.witness_model
        if args.health_timeout is not None:
            model.timeout_cap = args.health_timeout
        if args.health_interval is not None:
            model.interval_cap = args.health_interval
        task = (
            asyncio.create_task(watch())
            if (args.health_url or publisher) and not args.once
            else None
        )
        try:
            start = monotonic()
            if args.health_url and args.once:
                await sample()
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
                    publication_s=args.interval,
                )
                first_tick.set()
                if args.once:
                    if publisher:
                        await publisher.publish(journal, publication_s=args.interval)
                    break
                deadline += args.interval
                if deadline <= monotonic():
                    deadline = monotonic() + args.interval
            journal.checkpoint()
            return diagnostics(journal.db)
        finally:
            if task:
                task.cancel()
                for send in sends:
                    send.cancel()
                await asyncio.gather(task, *sends, return_exceptions=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--state-dir", type=Path, default=Path.home() / ".local/state/maez-jetson-physiology"
    )
    p.add_argument("--sysfs-root", type=Path, default=Path("/sys"))
    p.add_argument("--proc-root", type=Path, default=Path("/proc"))
    p.add_argument("--key-file", type=Path, help="local dedicated binary HMAC key for signed JSON")
    p.add_argument("--publish-url", help="authenticated loopback forward to Aurora intake")
    p.add_argument("--interval", type=float, default=DEFAULT_TICK_S)
    p.add_argument("--max-rows", type=int, default=86400)
    p.add_argument(
        "--health-url", help="operator-attested authenticated loopback forward to Aurora /health"
    )
    p.add_argument(
        "--health-timeout", type=float, help="optional ceiling on learned patience (seconds)"
    )
    p.add_argument(
        "--health-interval", type=float, help="optional ceiling on learned probe sleep (seconds)"
    )
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--once", action="store_true")
    modes.add_argument("--status", action="store_true")
    args = p.parse_args()
    if (
        not math.isfinite(args.interval)
        or args.interval <= 0
        or args.max_rows < 1
        or (
            args.health_timeout is not None
            and not MIN_TIMEOUT <= args.health_timeout <= MAX_TIMEOUT
        )
        or (
            args.health_interval is not None
            and not MIN_INTERVAL <= args.health_interval <= MAX_INTERVAL
        )
    ):
        p.error(
            f"positive interval and retention required, health timeout {MIN_TIMEOUT}..{MAX_TIMEOUT}s, "
            f"health interval {MIN_INTERVAL}..{MAX_INTERVAL}s"
        )
    path = args.state_dir / "physiology.db"
    publisher = None
    if args.publish_url is not None:
        if not args.key_file:
            p.error("--publish-url requires --key-file")
        try:
            key = load_key(args.key_file)
            publisher = Publisher(args.publish_url, key)
        except (OSError, ValueError):
            p.error("expected loopback publication URL and private binary key (0600, >=32 bytes)")
    else:
        key = args.key_file.read_bytes() if args.key_file else None
    if key is not None and len(key) < 32:
        p.error("key too short")
    if args.status:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            tick = diagnostics(db)
    else:
        args.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        tick = asyncio.run(run(args, path, publisher=publisher))
    if args.once or args.status:
        print(json.dumps(status(tick, key), allow_nan=False))


if __name__ == "__main__":
    main()
