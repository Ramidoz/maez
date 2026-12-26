"""Seeding an eval fixture must not leave the store it opened running.

Chroma's native worker threads outlive the Python object; only close() ends them
(see MemoryManager.close). One store left open per seeded probe adds up over a run.
"""
import re
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from scripts.recall_flip_eval import sandbox

STATUS = Path("/proc/self/status")


def thread_count() -> int:
    return int(re.search(r"^Threads:\s+(\d+)$", STATUS.read_text(), re.M)[1])


@unittest.skipUnless(STATUS.exists(), "needs the kernel's thread count")
class SeedingReleasesItsStoreTest(unittest.TestCase):
    """Real stores, real threads. Only the write is replaced, so no embedding model is needed."""

    def setUp(self):
        import memory.memory_manager  # noqa: F401 - loaded first, so the snapshot includes its store path

        self.enterContext(sandbox.sandbox_env(self.enterContext(tempfile.TemporaryDirectory())))
        brain_loop = sys.modules.get("core.brain.brain_loop")
        if brain_loop is not None:
            # Seeding closes the dispatcher's store. Set aside one that is already open, then put it back.
            self.enterContext(mock.patch.object(brain_loop, "_DISPATCHER_MEMORY_MANAGER", None))
        self.addCleanup(sandbox.restore_memory_patch_snapshot, sandbox.memory_patch_snapshot())
        self.before = thread_count()

    def seed(self, write):
        from chromadb.api.models.Collection import Collection

        def add(*_args, **_kwargs):
            self.while_open = thread_count()
            write()

        with mock.patch.object(Collection, "add", add):
            return sandbox.seed_dated_memory(
                "release", "v1", date=date(2026, 4, 27), content="TEST_ONLY", run_id="run-release"
            )

    def assert_released(self):
        self.assertGreater(self.while_open, self.before, "an open store should show its threads")
        deadline = time.monotonic() + 5
        while thread_count() > self.before and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertLessEqual(thread_count(), self.before)

    def test_store_is_released_after_seeding(self):
        self.assertTrue(self.seed(lambda: None).startswith("eval-release-v1-"))
        self.assert_released()

    def test_store_is_released_when_the_write_fails(self):
        with self.assertRaisesRegex(RuntimeError, "TEST_ONLY write failure"):
            self.seed(mock.Mock(side_effect=RuntimeError("TEST_ONLY write failure")))
        self.assert_released()


if __name__ == "__main__":
    unittest.main()
