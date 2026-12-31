"""Passive sampler. Diagnostics use a local JSON dump only, with no listener."""

import argparse
import asyncio
from contextlib import closing
import json
import logging
import math
from pathlib import Path
import signal
import sqlite3
import stat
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
from .wire import (
    Reading,
    SCHEMA_VERSION,
    effective_witness_state,
    jetson_innovation_shadow_enabled,
    sign_envelope,
)

_LOG = logging.getLogger(__name__)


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


class _InnovationShadow:
    """Numeric filter state only, under the sampler journal's single-writer lock."""

    def __init__(self, path, boot):
        # The Phase 2 staging manifest lacks this optional module. Import only
        # on opt-in so an older installation can always run its sampler.
        from .innovation_filter import EdgeInnovationFilter

        if not boot:
            raise ValueError("no kernel boot id")
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            model = None
        else:
            # load() reads the whole file. A 64-channel numeric checkpoint
            # fits comfortably in 1 MiB. Never wait on a pipe at startup.
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024**2:
                raise ValueError("invalid innovation checkpoint file")
            model = EdgeInnovationFilter.load(self.path)
        if model is None or model.boot_id != boot:
            model = EdgeInnovationFilter(boot_id=boot)
        self.model = model
        self.saved = model.ticks

    async def checkpoint(self):
        if self.saved != self.model.ticks:
            # Serialize saves with steps. Let the witness run during fsync.
            await asyncio.to_thread(self.model.save, self.path)
            self.saved = self.model.ticks

    async def record(self, tick, publisher, timeout):
        cue = self.model.step(tick["physiology"], tick["mono"])
        if cue is not None or self.model.ticks - self.saved >= 300:
            # Commit the sequence before offering it to the network. A crash
            # or full queue can skip a cue but cannot reuse its sequence.
            await self.checkpoint()
            if cue is not None and publisher:
                if not publisher.enqueue_innovation(cue, timeout=timeout):
                    _LOG.warning("Jetson innovation queue full, skipping cue")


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
        kernel_boot = (args.proc_root / "sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        kernel_boot = None
    # Retain the witness fallback, but a session UUID cannot prove a new boot.
    boot = kernel_boot or uuid.uuid4().hex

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
        enabled = getattr(args, "innovation_shadow", False) or jetson_innovation_shadow_enabled()
        shadow = None
        if enabled:
            state = getattr(args, "innovation_state", None) or Path(path).with_name(
                "innovation.json"
            )
            try:
                shadow = _InnovationShadow(state, kernel_boot)
            except ImportError:
                _LOG.warning(
                    "Jetson innovation shadow requires innovation_filter.py in the package"
                )
            except (OSError, ValueError, RecursionError) as exc:
                # Preserve unreadable state instead of resetting a same-boot sequence.
                _LOG.warning("Jetson innovation shadow unavailable (%s)", type(exc).__name__)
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
                tick = journal.record(
                    y,
                    [0.0],
                    time.time(),
                    mono,
                    boot,
                    initial_dt=mono - start,
                    publication_s=args.interval,
                )
                first_tick.set()
                if shadow is not None:
                    try:
                        await shadow.record(tick, publisher, model.next_timeout())
                    except (OSError, ValueError, ArithmeticError) as exc:
                        _LOG.warning("Jetson innovation shadow suspended (%s)", type(exc).__name__)
                        shadow = None
                if args.once:
                    if publisher:
                        await publisher.publish(journal, publication_s=args.interval)
                    break
                deadline += args.interval
                if deadline <= monotonic():
                    deadline = monotonic() + args.interval
            journal.checkpoint()
            if shadow is not None:
                try:
                    await shadow.checkpoint()
                except (OSError, ValueError) as exc:
                    _LOG.warning("Jetson innovation checkpoint failed (%s)", type(exc).__name__)
            return diagnostics(journal.db)
        finally:
            if task:
                task.cancel()
                for send in sends:
                    send.cancel()
                await asyncio.gather(task, *sends, return_exceptions=True)
            if enabled and publisher:
                await publisher.finish_innovations(drain=args.once)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--state-dir", type=Path, default=Path.home() / ".local/state/maez-jetson-physiology"
    )
    p.add_argument("--sysfs-root", type=Path, default=Path("/sys"))
    p.add_argument("--proc-root", type=Path, default=Path("/proc"))
    p.add_argument("--key-file", type=Path, help="local dedicated binary HMAC key for signed JSON")
    p.add_argument("--publish-url", help="authenticated loopback forward to Aurora intake")
    p.add_argument(
        "--innovation-shadow",
        action="store_true",
        help="step the optional innovation filter and publish cues over --publish-url "
        "(also MAEZ_JETSON_INNOVATION_SHADOW=1)",
    )
    p.add_argument(
        "--innovation-state",
        type=Path,
        help="filter checkpoint (default: innovation.json under --state-dir)",
    )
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
