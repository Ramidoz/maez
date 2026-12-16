"""Hand off SIGTERM/SIGINT to one prestarted shutdown thread after daemonization."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import os
import signal
import threading


@contextmanager
def shutdown_signals(stop: Callable[[int], None]) -> Iterator[None]:
    """The interrupted thread may already hold any lock the shutdown ladder needs."""
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)

    def notify(signum, _frame):
        try:
            os.write(write_fd, bytes((signum,)))
        except BlockingIOError:
            pass  # A pending shutdown already owns the pipe.

    def reap():
        request = os.read(read_fd, 1)
        if request:
            stop(request[0])

    worker = threading.Thread(target=reap, name="maez-shutdown", daemon=True)
    worker.start()
    previous = {}
    try:
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.signal(sig, notify)
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        os.close(write_fd)  # EOF on ordinary return, no synthetic stop.
        worker.join(timeout=5.0)
        os.close(read_fd)
