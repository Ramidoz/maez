"""Zero-label Linux body sampler for Living Tissue v3.

Leaf imports (like test_living_tissue): ``core/plastic/__init__`` eagerly
imports torch organs, so the sampler and the tissue are imported as leaves.
Synthetic fixtures use temp-dir ``sys``/``proc`` trees; one read-only smoke
test touches the real host's kernel files.
"""

from __future__ import annotations

import ast
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PLASTIC = ROOT / "core" / "plastic"
SOURCE = PLASTIC / "body_stream.py"
PROBE = ROOT / "scripts" / "experiments" / "living_tissue_body_probe.py"


def _leaf():
    if str(PLASTIC) not in sys.path:
        sys.path.insert(0, str(PLASTIC))
    import body_stream
    import living_tissue

    return body_stream, living_tissue


FILES = {
    "sys/class/hwmon/hwmon0/name": "anything\n",
    "sys/class/hwmon/hwmon0/temp1_input": "41000\n",
    "sys/class/hwmon/hwmon0/temp1_label": "Core 0\n",
    "sys/class/hwmon/hwmon0/temp1_max": "100000\n",
    "sys/class/hwmon/hwmon0/fan1_input": "900\n",
    "sys/class/hwmon/hwmon1/in0_input": "1200\n",
    "proc/stat": "cpu 1 2 3\ncpu0 1 1 1\nctxt 99\n",
    "proc/loadavg": "0.50 0.40 0.30 2/300 4567\n",
    "proc/meminfo": "MemTotal:  100 kB\nMemFree:   50 kB\n",
    "proc/vmstat": "pgfault 10\n",
    "proc/diskstats": "   8       0 sda 1 2 3\n",
    "proc/net/dev": "Inter-|   Receive |  Transmit\n face |bytes packets|bytes\n"
    "    lo: 5 6 7\n  eth0:8 9 10\n",
}
TOTAL = 3 + 7 + 6 + 2 + 1 + 5 + 6  # every numeric field above, *_input only in sysfs


class Clock:
    def __init__(self, t=10.0):
        self.t = t

    def __call__(self):
        return self.t


def _host(tmp):
    for rel, text in FILES.items():
        path = Path(tmp) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return Path(tmp) / "sys", Path(tmp) / "proc"


def _channel(stream, tail, row="", column=0):
    for index, ch in enumerate(stream.ledger):
        if ch.path.endswith(tail) and ch.row == row and ch.column == column:
            return index
    raise KeyError((tail, row, column))


def _literal_violations(tree, audit):
    """Every numeric literal must be audited; a comparison may use only 0 or 1 and
    no module constant as an ordering cut-off."""
    audit = set(audit)
    found = []
    literals = {
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float)
    }
    found += [f"unaudited literal {v!r}" for v in sorted(literals - audit)]
    named = {
        t.id
        for node in tree.body
        if isinstance(node, ast.Assign)
        for t in node.targets
        if isinstance(t, ast.Name) and t.id.isupper()
    }
    arithmetic = (ast.BinOp, ast.UnaryOp)
    for node in ast.walk(tree):
        # A constant-only expression (``1 + 1``, ``-1``) is a literal in disguise: its value
        # must itself be audited, as in test_living_tissue's guard.
        if isinstance(node, arithmetic) and all(
            isinstance(leaf, (ast.Constant, ast.operator, ast.unaryop, *arithmetic))
            for leaf in ast.walk(node)
        ):
            value = eval(compile(ast.Expression(node), "<guard>", "eval"))  # noqa: S307
            if value not in audit:
                found.append(f"disguised literal {ast.unparse(node)} = {value!r}")
        if isinstance(node, ast.Compare):
            ordering = any(isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for op in node.ops)
            for inner in ast.walk(node):
                if isinstance(inner, arithmetic) and all(
                    isinstance(leaf, (ast.Constant, ast.operator, ast.unaryop, *arithmetic))
                    for leaf in ast.walk(inner)
                ):
                    value = eval(compile(ast.Expression(inner), "<guard>", "eval"))  # noqa: S307
                    if value not in (0, 1):
                        found.append(f"disguised cut-off {ast.unparse(node)}")
                if isinstance(inner, ast.Constant) and type(inner.value) in (int, float):
                    if inner.value not in (0, 1):
                        found.append(f"cut-off {ast.unparse(node)}")
                if ordering and isinstance(inner, ast.Name) and inner.id in named:
                    found.append(f"named cut-off {ast.unparse(node)}")
    return found


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bs, cls.lt = _leaf()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sys_root, self.proc_root = _host(self.tmp.name)
        self.clock = Clock()

    def tearDown(self):
        self.tmp.cleanup()

    def _stream(self, **kw):
        kw.setdefault("clock", self.clock)
        return self.bs.BodyStream(sys_root=self.sys_root, proc_root=self.proc_root, **kw)

    def _tick(self, stream, step=0.25):
        self.clock.t += step
        return stream.sample()

    def _warm(self, stream):
        """Each never-read file is read on its own tick (no burst of unknown-cost reads)."""
        for _ in range(len(stream.files())):
            self._tick(stream)
        return self._tick(stream)

    def test_discovers_every_numeric_field_and_orders_deterministically(self):
        stream = self._stream()
        self.assertEqual(stream.n, TOTAL)
        again = self._stream()
        self.assertEqual(stream.ledger, again.ledger)
        keys = [(ch.path, ch.row, ch.column) for ch in stream.ledger]
        self.assertEqual(keys, sorted(keys))
        names = {Path(ch.path).name for ch in stream.ledger}
        self.assertNotIn("temp1_label", names)  # only the kernel's *_input measurements
        self.assertNotIn("temp1_max", names)

    def test_values_are_the_raw_kernel_numbers(self):
        stream = self._stream()
        values, _ = self._warm(stream)
        self.assertEqual(values[_channel(stream, "hwmon0/temp1_input")], 41000.0)
        self.assertEqual(values[_channel(stream, "proc/meminfo", "MemTotal")], 100.0)
        self.assertEqual(values[_channel(stream, "proc/loadavg", "", 3)], 2.0)
        self.assertEqual(values[_channel(stream, "proc/loadavg", "", 4)], 300.0)
        self.assertEqual(values[_channel(stream, "proc/net/dev", "eth0", 2)], 10.0)
        self.assertEqual(values[_channel(stream, "proc/diskstats", "sda", 0)], 8.0)
        self.assertTrue(np.isfinite(values).all())

    def test_first_reads_are_spread_one_unknown_file_per_tick(self):
        stream = self._stream()
        values, _ = self._tick(stream)
        fresh = {stream.ledger[i].path for i in np.flatnonzero(np.isfinite(values))}
        self.assertEqual(len(fresh), 1)

    def test_missing_or_vanishing_is_nan_never_filled(self):
        stream = self._stream()
        self._warm(stream)
        fan = _channel(stream, "hwmon0/fan1_input")
        eth = _channel(stream, "proc/net/dev", "eth0", 0)
        (self.sys_root / "class/hwmon/hwmon0/fan1_input").unlink()
        (self.proc_root / "net/dev").write_text(
            FILES["proc/net/dev"].replace("  eth0:8 9 10\n", "")
        )
        values, _ = self._tick(stream)
        self.assertTrue(math.isnan(values[fan]))
        self.assertTrue(math.isnan(values[eth]))
        self.assertEqual(values[_channel(stream, "proc/net/dev", "lo", 0)], 5.0)
        self.assertEqual(np.isnan(values).sum(), 1 + 3)
        (self.sys_root / "class/hwmon/hwmon0/fan1_input").write_text("950\n")
        values, _ = self._tick(stream)
        self.assertEqual(values[fan], 950.0)
        self.assertGreaterEqual(stream.errors(), 1)

    def test_unparseable_value_is_nan(self):
        stream = self._stream()
        self._warm(stream)
        (self.sys_root / "class/hwmon/hwmon1/in0_input").write_text("nan\n")
        (self.proc_root / "vmstat").write_text("pgfault inf\n")
        values, _ = self._tick(stream)
        self.assertTrue(math.isnan(values[_channel(stream, "hwmon1/in0_input")]))
        self.assertTrue(math.isnan(values[_channel(stream, "proc/vmstat", "pgfault")]))

    def test_dt_is_the_real_clock_difference(self):
        stream = self._stream()
        dts, times = [], [self.clock.t]
        for step in (0.25, 0.3, 1.7):
            dts.append(self._tick(stream, step)[1])
            times.append(self.clock.t)
        self.assertEqual(dts, list(np.diff(times)))  # exactly the clock's own differences
        self.assertEqual(stream.stamp, times[-1])  # when the last tick was taken
        self.assertTrue(all(isinstance(d, float) for d in dts))
        real = self.bs.BodyStream(sys_root=self.sys_root, proc_root=self.proc_root)
        self.assertGreater(real.sample()[1], 0.0)

    def test_expensive_files_are_read_less_often_within_the_duty_budget(self):
        costly = "hwmon0/fan1_input"

        def read(path):
            if str(path).endswith(costly):
                self.clock.t += 0.01  # each read of this file costs 10 ms of wall time
            return Path(path).read_bytes()

        stream = self._stream(read=read, duty=0.02)
        self._warm(stream)
        fan = _channel(stream, costly)
        temp = _channel(stream, "hwmon0/temp1_input")
        start, got_fan, got_temp = self.clock.t, 0, 0
        for _ in range(400):
            values, _ = self._tick(stream, 0.1)
            got_fan += math.isfinite(values[fan])
            got_temp += math.isfinite(values[temp])
        self.assertEqual(got_temp, 400)  # costless files arrive every tick
        self.assertGreater(got_fan, 0)
        self.assertLess(got_fan, 400)
        wall = self.clock.t - start
        self.assertLessEqual(got_fan * 0.01 / wall, 0.02)  # never more than the duty budget
        self.assertLessEqual(stream.duty_used(), 0.02)

    def test_one_slow_read_does_not_starve_a_cheap_file(self):
        """Cadence follows each file's lifetime mean read cost, not its last read, so one
        outlier read (a scheduling hiccup) cannot open an artificial absence."""
        spike = {"left": 0}
        target = "hwmon0/temp1_input"

        def read(path):
            if str(path).endswith(target) and spike["left"]:
                spike["left"] -= 1
                self.clock.t += 0.01
            elif str(path).endswith(target):
                self.clock.t += 0.0001
            return Path(path).read_bytes()

        stream = self._stream(read=read, duty=0.02)
        self._warm(stream)
        temp = _channel(stream, target)
        for _ in range(60):
            self._tick(stream, 0.1)
        spike["left"] = 1
        gaps, since = [], 0
        for _ in range(60):
            values, _ = self._tick(stream, 0.1)
            since = 0 if math.isfinite(values[temp]) else since + 1
            gaps.append(since)
        # Last-cost cadence would skip 0.01 * files / 0.02 s = 65 ticks; mean cost a few.
        self.assertLess(max(gaps), 10)
        self.assertEqual(gaps[-1], 0)

    def _jumping(self, costly, cheap=None, step=0.25, ticks=400):
        """Every file matching ``costly`` costs 1 ms per read, then suddenly 16 ms.

        Returns per-phase spend, the budget checks made at each read start, and the
        ticks on which ``cheap`` (0.1 ms per read) arrived."""
        cost = {"c": 0.001}
        spent, phase_spent, broke = {}, {}, []
        live = {"on": False, "born": 0.0, "share": 0.0}

        def read(path):
            key = str(path)
            if costly(key):
                if live["on"]:
                    allowed = live["share"] * (self.clock.t - live["born"])
                    used = spent.get(key, 0.0)
                    if used > allowed and not math.isclose(used, allowed):
                        broke.append((key, used, allowed))
                self.clock.t += cost["c"]
                spent[key] = spent.get(key, 0.0) + cost["c"]
                phase_spent[key] = phase_spent.get(key, 0.0) + cost["c"]
            elif cheap and key.endswith(cheap):
                self.clock.t += 0.0001
            return Path(path).read_bytes()

        stream = self._stream(read=read, duty=0.02)
        spent.clear()
        phase_spent.clear()
        live.update(on=True, born=stream.stamp, share=stream.duty / len(stream.files()))
        arrived = []
        index = _channel(stream, cheap) if cheap else None
        walls = []
        phases = []
        for c in (0.001, 0.016):
            cost["c"] = c
            phase_spent.clear()
            start = self.clock.t
            for _ in range(ticks):
                values, _ = self._tick(stream, step)
                if index is not None:
                    arrived.append(math.isfinite(values[index]))
            walls.append(self.clock.t - start)
            phases.append(dict(phase_spent))
        return stream, live["share"], phases, walls, broke, arrived

    def test_every_file_jumping_from_1ms_to_16ms_stays_inside_the_duty(self):
        """Astra's reproduction: a sudden cost jump must not overspend the host budget,
        overall or in the expensive phase, because each file is scheduled against its
        own cumulative wall-time budget, not against a lagging mean cost."""
        step = 0.25
        stream, share, phases, walls, broke, _ = self._jumping(lambda key: True, step=step)
        files = len(stream.files())
        self.assertEqual(broke, [])  # no read ever starts with the file over its budget
        # Bounded by the budget plus, per file, one read already in flight (its cost is
        # unknowable before it happens) and one tick of lateness against its due time.
        expensive = sum(phases[1].values())
        self.assertLessEqual(expensive, stream.duty * (walls[1] + step) + files * 0.016)
        lived = sum(walls)  # the stream was born at the start of the cheap phase
        self.assertLessEqual(stream.duty_used(), stream.duty + files * 0.016 / lived)
        self.assertEqual(len(phases[1]), files)  # no file starved in the expensive phase

    def test_one_file_jumping_keeps_its_own_share_and_never_starves_a_cheap_file(self):
        step = 0.25
        costly = "hwmon0/fan1_input"
        stream, share, phases, walls, broke, arrived = self._jumping(
            lambda key: key.endswith(costly), cheap="hwmon0/temp1_input", step=step
        )
        self.assertEqual(broke, [])
        (spent,) = phases[1].values()
        self.assertLessEqual(spent, share * (walls[1] + step) + 0.016)
        # After its first read (unknown-cost files are introduced one per tick), the cheap
        # file arrives on every tick of both phases.
        self.assertTrue(all(arrived[len(stream.files()) :]))

    def test_water_filled_channel_budget_is_meaning_free(self):
        stream = self._stream(budget=12)
        self.assertEqual(stream.n, 12)
        self.assertEqual(stream.discovered, TOTAL)
        groups = {}
        for ch in self._stream().ledger:
            groups.setdefault(ch.group, []).append(ch)
        kept = {}
        for ch in stream.ledger:
            kept[ch.group] = kept.get(ch.group, 0) + 1
        full = [g for g in groups if kept.get(g, 0) == len(groups[g])]
        capped = [kept[g] for g in groups if g not in full]
        self.assertTrue(capped)
        self.assertLessEqual(max(capped) - min(capped), 1)  # equal shares
        self.assertTrue(all(len(groups[g]) <= max(capped) for g in full))
        self.assertEqual(stream.ledger, self._stream(budget=12).ledger)

    def test_tissue_receives_only_anonymous_floats_and_real_dt(self):
        stream = self._stream()
        seen = []

        class Spy:
            def observe(self, values, dt):
                seen.append((values, dt))

        spy, tissue = Spy(), self.lt.LivingTissue(stream.n)
        for _ in range(30):
            values, dt = self._tick(stream)
            spy.observe(values, dt)
            tissue.observe(values, dt)
        for values, dt in seen:
            self.assertIsInstance(values, np.ndarray)
            self.assertEqual(values.dtype, np.float64)
            self.assertEqual(values.shape, (stream.n,))
            self.assertIsInstance(dt, float)
            self.assertGreater(dt, 0.0)
        for name in tissue._ARRAYS:
            value = np.asarray(getattr(tissue, name), dtype=np.float64)
            if name in ("level", "lo", "hi"):
                value = value[~np.isnan(value)]
            self.assertTrue(np.isfinite(value).all(), name)


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bs, _ = _leaf()

    def test_every_numeric_literal_is_audited_and_no_magic_cutoff(self):
        tree = ast.parse(SOURCE.read_text())
        self.assertEqual(_literal_violations(tree, self.bs.CONSTANT_AUDIT), [])

    def test_literal_guard_sees_through_constant_arithmetic(self):
        audit = self.bs.CONSTANT_AUDIT
        for disguised in (
            "if x < 1 + 1:\n    pass\n",  # 2 hidden in a comparison
            "y = z > -1\n",  # -1 hidden in a comparison
            "w = 1 + 1\n",  # 2 hidden outside any comparison
            "v = (0.02 + 0.02) * x\n",  # 0.04 assembled from audited parts
        ):
            self.assertTrue(_literal_violations(ast.parse(disguised), audit), disguised)
        clean = "if x < 1:\n    pass\nv = -math.inf\nu = n - 1\nt = 256 * x\n"
        self.assertEqual(_literal_violations(ast.parse(clean), audit), [])

    def test_no_sensor_meaning_in_code(self):
        tree = ast.parse(SOURCE.read_text())
        docs = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        }
        words = []
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docs
            ):
                words.append(node.value.lower())
            elif isinstance(node, ast.Name):
                words.append(node.id.lower())
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                words.append(node.name.lower())
            elif isinstance(node, ast.Attribute):
                words.append(node.attr.lower())
        text = " ".join(words)
        for word in (
            "temp", "fan", "power", "curr", "volt", "celsius", "rpm", "cpu", "core",
            "nvme", "dell", "smm", "gpu", "nvidia", "thermal", "jiffies", "throttle",
        ):  # fmt: skip
            self.assertNotIn(word, text, word)

    def test_stream_never_imports_the_tissue_and_probe_never_hands_it_the_ledger(self):
        tree = ast.parse(SOURCE.read_text())
        imported = {
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        }
        self.assertNotIn("living_tissue", imported)
        probe = ast.parse(PROBE.read_text())
        for node in ast.walk(probe):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("observe", "rest", "receive_bridge_echo")
            ):
                passed = {
                    n.id for arg in node.args for n in ast.walk(arg) if isinstance(n, ast.Name)
                }
                passed |= {
                    n.attr
                    for arg in node.args
                    for n in ast.walk(arg)
                    if isinstance(n, ast.Attribute)
                }
                self.assertFalse(passed & {"ledger", "path", "row", "name"}, ast.unparse(node))


@unittest.skipUnless(Path("/proc/stat").is_file() and Path("/sys/class").is_dir(), "needs Linux")
class RealHostSmokeTests(unittest.TestCase):
    """Read-only. Reads at most three real kernel files, one per tick."""

    @classmethod
    def setUpClass(cls):
        cls.bs, _ = _leaf()

    def test_discovers_and_samples_the_real_body(self):
        allowed = os.sched_getaffinity(0)
        self.assertTrue(allowed <= set(range(16, 32)), "run with taskset -c 16-31")
        stream = self.bs.BodyStream()
        self.assertGreater(stream.n, 0)
        self.assertLessEqual(stream.n, self.bs.CHANNEL_BUDGET)
        for _ in range(3):
            values, dt = stream.sample()
            self.assertEqual(values.shape, (stream.n,))
            self.assertGreater(dt, 0.0)
            self.assertFalse(np.isinf(values).any())
        self.assertTrue(np.isfinite(values).any())


if __name__ == "__main__":
    unittest.main()


class ProbeHarnessTests(unittest.TestCase):
    """The probe's pulse must never leave a worker running, whatever fails."""

    @classmethod
    def setUpClass(cls):
        import importlib.util

        spec = importlib.util.spec_from_file_location("_living_tissue_body_probe", PROBE)
        cls.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.probe)

    def _fake_mp(self, fail_at):
        """Mirrors the real contract: ``join`` on a never-started process refuses."""
        log = {"started": [], "joined": [], "stop": None}

        class Event:
            def __init__(self):
                self.flag = False
                log["stop"] = self

            def set(self):
                self.flag = True

            def is_set(self):
                return self.flag

        class Process:
            def __init__(self, target, args):
                self.args, self.alive = args, False

            def start(self):
                if len(log["started"]) == fail_at:
                    raise OSError("fork refused")
                self.alive = True
                log["started"].append(self)

            def join(self):
                if not self.alive:
                    raise AssertionError("can only join a started process")
                log["joined"].append(self)

        class Context:
            pass

        ctx = Context()
        ctx.Event, ctx.Process = Event, Process

        class FakeMP:
            @staticmethod
            def get_context(method):
                return ctx

        return FakeMP, log

    def _life(self):
        life = self.probe.Life.__new__(self.probe.Life)
        life.woke = []
        life.waking = lambda phase, seconds: life.woke.append((phase, seconds))
        return life

    def test_failed_second_worker_start_still_stops_and_joins_the_first(self):
        from unittest import mock

        fake, log = self._fake_mp(fail_at=1)
        life = self._life()
        with mock.patch.object(self.probe, "mp", fake), self.assertRaises(OSError):
            life.pulse(1.0)
        self.assertEqual(len(log["started"]), 1)
        self.assertTrue(log["stop"].is_set())
        self.assertEqual(log["joined"], log["started"])  # every started worker joined
        self.assertEqual(life.woke, [])  # no pulse phase was lived with a partial pulse

    def test_successful_pulse_stops_and_joins_every_worker(self):
        from unittest import mock

        fake, log = self._fake_mp(fail_at=-1)
        life = self._life()
        with mock.patch.object(self.probe, "mp", fake):
            cores = life.pulse(1.0)
        self.assertEqual(len(log["started"]), self.probe.PULSE_WORKERS)
        self.assertEqual(cores, [p.args[0] for p in log["started"]])
        self.assertTrue(log["stop"].is_set())
        self.assertEqual(log["joined"], log["started"])
        self.assertEqual(life.woke, [("pulse", 1.0)])


class PinnedLedgerTests(unittest.TestCase):
    def test_normalize_flat_nested_and_already_masked(self):
        bs, _ = _leaf()
        for fmt in ("hwmon2", "hwmon/hwmon77", "hwmon/*"):
            self.assertEqual(
                bs.normalize_sysfs_anchor(f"/dev/path/{fmt}/a_input"), "/dev/path/hwmon/*/a_input"
            )

    def test_physical_reopen_survives_renumbering_loop_drop_and_new_channels(self):
        bs, _ = _leaf()
        with tempfile.TemporaryDirectory() as td:
            sysroot, procroot = Path(td) / "sys", Path(td) / "proc"
            klass = sysroot / "class/hwmon"
            klass.mkdir(parents=True)
            procroot.mkdir()
            for i, owner in enumerate(("a", "b")):
                dev = sysroot / "devices" / owner / f"hwmon{i}"
                dev.mkdir(parents=True)
                (dev / "name").write_text("same")
                (dev / "x_input").write_text(str(30 + i))
                (klass / dev.name).symlink_to(dev)
            disk = procroot / "diskstats"
            disk.write_text("loop1 8\nloop7 3\n")
            clock = Clock()

            def open_stream(**kw):
                return bs.BodyStream(sys_root=sysroot, proc_root=procroot, clock=clock, **kw)

            stream = open_stream()
            entries = stream.ledger_entries()
            for i, owner in enumerate(("a", "b")):
                dev = sysroot / "devices" / owner / f"hwmon{i}"
                (klass / dev.name).unlink()
                dev.rename(dev.with_name(f"hwmon{1 - i}"))
            for i, owner in enumerate(("a", "b")):
                (klass / f"hwmon{1 - i}").symlink_to(sysroot / "devices" / owner / f"hwmon{1 - i}")
            disk.write_text("loop7 4\nloop3 11\n")
            reopened = open_stream(pinned_ledger=entries, budget=1)
            self.assertEqual(reopened.ledger_digest(), stream.ledger_digest())
            self.assertEqual(reopened.unfelt_channels, 1)
            for _ in range(6):
                clock.t += 1
                values, _ = reopened.sample()
            np.testing.assert_equal(values, [np.nan, 4, 30, 31])
            self.assertEqual(reopened.ledger_entries(), entries)

    def test_hwmon_name_disambiguates_shared_device_or_abstains(self):
        bs, _ = _leaf()
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "class/hwmon"
            for i in range(2):
                obj = base / f"hwmon{i}"
                obj.mkdir(parents=True)
                (obj / "name").write_text(str(i))
                (obj / "x_input").write_text(str(80 + i))

            def open_stream(**kw):
                return bs.BodyStream(sys_root=td, proc_root=td, clock=Clock(), **kw)

            entries = open_stream().ledger_entries()
            for i in range(2):
                (base / f"hwmon{i}" / "name").write_text(str(1 - i))
            pinned = open_stream(pinned_ledger=entries)
            for _ in range(2):
                v, _ = pinned.sample()
            np.testing.assert_equal(v, [81, 80])
            for i in range(2):
                (base / f"hwmon{i}" / "name").write_text("same")
            v, _ = open_stream(pinned_ledger=entries).sample()
            self.assertTrue(np.isnan(v).all())

    def test_unique_anchor_still_requires_the_saved_name(self):
        bs, _ = _leaf()
        for replacement in (("iwlwifi_1", "acpitz"), ("other", "iwlwifi_1"), (None, "iwlwifi_1")):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory() as td:
                base = Path(td)
                links = base / "class/hwmon"
                links.mkdir(parents=True)
                dirs = []
                for j, (zone, name) in enumerate(((0, "acpitz"), (5, "iwlwifi_1"))):
                    hw = base / f"devices/virtual/thermal/thermal_zone{zone}/hwmon{j}"
                    hw.mkdir(parents=True)
                    (hw / "name").write_text(name)
                    (hw / "x_input").write_text(str(10 + j))
                    (links / hw.name).symlink_to(hw)
                    dirs.append(hw)
                saved = bs.BodyStream(sys_root=td, proc_root=td, clock=Clock())
                ledger = saved.ledger_entries()
                for j, (hw, name) in enumerate(zip(dirs, replacement, strict=True)):
                    (hw / "name").unlink()
                    if name:
                        (hw / "name").write_text(name)
                    (hw / "x_input").write_text(str(90 + j))
                reopened = bs.BodyStream(
                    sys_root=td, proc_root=td, clock=Clock(), pinned_ledger=ledger
                )
                values, _ = reopened.sample()
                assert reopened.ledger_digest() == saved.ledger_digest()
                gone = sum(
                    e["hwmon_name"] != name for e, name in zip(ledger, replacement, strict=True)
                )
                self.assertEqual(reopened.unfelt_channels, gone)
                np.testing.assert_equal(values, [np.nan, np.nan if gone == 2 else 91])
