"""Step 4 Half A: zero-label NVML stream, activity register, live continuous body organ.

Leaf imports only: ``core/plastic/__init__`` eagerly imports torch organs, so the
modules under test are loaded by file path. Every biography lives in a pytest temp
directory; no test reads or writes the live ``memory/`` tree, starts the live
singleton, or touches a GPU beyond one read-only field query in the smoke test.
"""

from __future__ import annotations

import ast
import ctypes
import errno
import importlib.util
import json
import math
import os
import signal
import stat
import struct
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
PLASTIC = ROOT / "core" / "plastic"
SOURCE = PLASTIC / "placenta_live_body.py"
QUARANTINED = {6, 7}

FAKE_CORE = """
import hashlib, json, struct
import numpy as np


class LifelongBodyCore:
    def __init__(self, n_channels, n_actions, seed=0, workspace_capacity=2048, fit_cadence=240, alpha=0.01):
        self.n_channels, self.n_actions, self.seed = int(n_channels), int(n_actions), int(seed)
        self.ticks, self.regime, self.elapsed, self.arrived = 0, 0, 0.0, 0
        self.digest = hashlib.sha256(str(int(seed)).encode()).hexdigest()
        self.last_u, self.last_dt = [0.0] * self.n_actions, 0.0

    def observe(self, action_u, dt, values):
        action_u = np.asarray(action_u, dtype=np.float64)
        values = np.asarray(values, dtype=np.float64)
        assert action_u.shape == (self.n_actions,), action_u.shape
        assert values.shape == (self.n_channels,), values.shape
        if not (np.isfinite(dt) and dt > 0):  # the real core's refusals are the fake's
            raise ValueError("dt must be positive and finite")
        if not np.all(np.isfinite(action_u)):
            raise ValueError("action_u must be finite")
        self.ticks += 1
        self.elapsed += float(dt)
        self.arrived = int(np.isfinite(values).sum())
        self.digest = hashlib.sha256(
            bytes.fromhex(self.digest) + action_u.tobytes() + struct.pack("<d", dt) + values.tobytes()
        ).hexdigest()
        self.last_u, self.last_dt = action_u.tolist(), float(dt)
        return {}

    def snapshot(self):
        return dict(
            ticks=self.ticks, regime=self.regime, channels=self.n_channels, arrived=self.arrived,
            coverage=self.arrived / self.n_channels, coupling=max(self.last_u), self_effect=0.5,
            coupled_excess=0.25, uncoupled_excess=float("nan"), innovation=self.last_dt,
            uncertainty=0.125, cal_bias=-0.75, coupled_supported=True, uncoupled_supported=False,
        )

    def begin_new_regime(self, *, n_channels=None, n_actions=None):
        self.regime += 1
        if n_channels is not None:
            self.n_channels = int(n_channels)
        if n_actions is not None:
            self.n_actions = int(n_actions)

    def state_bytes(self):
        return json.dumps(self.__dict__, sort_keys=True).encode()

    @classmethod
    def from_state_bytes(cls, data):
        try:
            state = json.loads(data)
            assert set(state) >= {"ticks", "digest", "regime"}
        except Exception as exc:
            raise ValueError("corrupt core state") from exc
        self = cls.__new__(cls)
        self.__dict__.update(state)
        return self
"""

HOST = {
    "sys/class/hwmon/hwmon0/temp1_input": "41000\n",
    "sys/class/hwmon/hwmon0/fan1_input": "900\n",
    "proc/stat": "cpu 1 2 3\nctxt 99\n",
    "proc/loadavg": "0.50 0.40 0.30 2/300 4567\n",
    "proc/meminfo": "MemTotal:  100 kB\nMemFree:   50 kB\n",
}


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def bs():
    return _load("body_stream", PLASTIC / "body_stream.py")


@pytest.fixture(scope="module")
def lb():
    module = _load("placenta_live_body", SOURCE)
    yield module
    assert module._ORGAN is None and module._REGISTER is None


@pytest.fixture
def core_path(tmp_path):
    path = tmp_path / "fake_core" / "placenta_lifelong_core.py"
    path.parent.mkdir()
    path.write_text(FAKE_CORE)
    return path


@pytest.fixture
def Core(core_path):
    return _load("fake_lifelong_core", core_path).LifelongBodyCore


@pytest.fixture
def host(tmp_path):
    for rel, text in HOST.items():
        path = tmp_path / "host" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path / "host" / "sys", tmp_path / "host" / "proc"


class Clock:
    def __init__(self, t=10.0):
        self.t = t

    def __call__(self):
        return self.t


# ── NVML: generic field values only, sentinel-initialised ───────────────────


class FakeNvml:
    """Stands in for the driver library. Like the real one, it leaves entries it does
    not support untouched, so a caller that skips the sentinel reads stale success."""

    def __init__(self, devices=2, supported=None, clock=None, cost=0.0, endless=False):
        self.devices = devices
        self.supported = dict(supported or {3: (1, 7), 70: (0, 2.5), 130: (4, -9)})
        self.calls, self.unsentinelled, self.shutdowns, self.inits = [], 0, 0, 0
        self.clock, self.cost, self.endless = clock, cost, endless
        self.fail, self.kinds = set(), {}
        self.rc, self.raises = 0, {}

    def _maybe(self, name):
        if name in self.raises:
            raise self.raises[name]

    def nvmlInit_v2(self):
        self.inits += 1
        return 0

    def nvmlShutdown(self):
        self.shutdowns += 1
        return 0

    def nvmlDeviceGetCount_v2(self, ref):
        self._maybe("count")
        ref._obj.value = self.devices
        return 0

    def nvmlDeviceGetHandleByIndex_v2(self, index, ref):
        self._maybe("handle")
        ref._obj.value = 1000 + int(getattr(index, "value", index))
        return 0

    def nvmlDeviceGetFieldValues(self, handle, count, rows):
        self._maybe("values")
        if self.rc:
            return self.rc
        count = int(getattr(count, "value", count))
        device = int(handle.value) - 1000
        ids = []
        for i in range(count):
            row = rows[i]
            names = [name for name, _ in row._fields_]
            ident, kind, status, value = names[0], names[4], names[5], names[6]
            if getattr(row, kind) != -1 or getattr(row, status) != -1:
                self.unsentinelled += 1
            field = getattr(row, ident)
            ids.append(field)
            if self.endless:
                setattr(row, kind, 1)
                setattr(row, status, 0)
                continue
            if field not in self.supported:
                continue  # untouched: whatever the caller left there stays there
            if (device, field) in self.fail:
                setattr(row, status, 9)
                continue
            code, number = self.supported[field]
            code = self.kinds.get((device, field), code)
            setattr(row, kind, code)
            setattr(row, status, 0)
            union = getattr(row, value)
            members = [name for name, _ in union._fields_]
            if 0 <= code < len(members):
                setattr(union, members[code], number + device)
        self.calls.append((device, tuple(ids)))
        if self.clock is not None:
            self.clock.t += self.cost
        return 0


def _nvml_channels(stream):
    return [(i, ch) for i, ch in enumerate(stream.ledger) if ch.path.startswith("nvml:")]


def _drain(stream, clock, ticks=12, step=0.25):
    seen = np.full(stream.n, np.nan)
    for _ in range(ticks):
        clock.t += step
        values, _ = stream.sample()
        seen = np.where(np.isnan(values), seen, values)
    return seen


def test_default_stream_never_touches_the_library_and_keeps_its_ledger(bs, host):
    class Poison:
        def __getattr__(self, name):
            raise AssertionError(name)

    sys_root, proc_root = host
    plain = bs.BodyStream(sys_root=sys_root, proc_root=proc_root)
    same = bs.BodyStream(sys_root=sys_root, proc_root=proc_root, nvml_library=Poison())
    assert plain.ledger == same.ledger and not _nvml_channels(plain)
    digest = plain.ledger_digest()
    assert digest == same.ledger_digest() and len(digest) == 64 and int(digest, 16) >= 0
    plain.close()
    plain.close()


def test_absent_library_is_a_graceful_no_op(bs, host):
    sys_root, proc_root = host
    plain = bs.BodyStream(sys_root=sys_root, proc_root=proc_root)
    for library in (None, "libmaez-no-such-library.so.0"):
        stream = bs.BodyStream(
            sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=library
        )
        assert stream.ledger == plain.ledger
        stream.close()


def test_sweep_sentinel_inits_every_entry_and_stops_after_four_empty_blocks(bs, host):
    sys_root, proc_root = host
    fake = FakeNvml()
    stream = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=fake
    )
    sweep = [ids for device, ids in fake.calls if device == 0]
    assert bs.NVML_QUIET_BLOCKS == 4 and bs.NVML_BLOCK == 64
    assert [ids[0] for ids in sweep] == [0, 64, 128, 192, 256, 320, 384]
    assert all(len(ids) == 64 and ids == tuple(range(ids[0], ids[0] + 64)) for ids in sweep)
    assert fake.unsentinelled == 0
    found = _nvml_channels(stream)
    assert sorted((ch.path, ch.column) for _, ch in found) == [
        (f"nvml:{d}", f) for d in range(2) for f in (3, 70, 130)
    ]
    assert {ch.group for _, ch in found} == {"nvml:0", "nvml:1"}
    assert len({ch.key for _, ch in found}) == 6
    plain = bs.BodyStream(sys_root=sys_root, proc_root=proc_root)
    assert stream.ledger_digest() != plain.ledger_digest()
    assert stream.n == plain.n + 6
    stream.close()
    stream.close()
    assert fake.shutdowns == 1


def test_live_reads_sentinel_init_decode_by_kind_and_turn_every_failure_into_nan(bs, host):
    sys_root, proc_root = host
    clock, fake = Clock(), FakeNvml()
    stream = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=fake, clock=clock
    )
    index = {(ch.path, ch.column): i for i, ch in _nvml_channels(stream)}
    seen = _drain(stream, clock)
    assert seen[index["nvml:0", 3]] == 7 and seen[index["nvml:1", 3]] == 8
    assert seen[index["nvml:0", 70]] == 2.5 and seen[index["nvml:0", 130]] == -9
    live = [ids for _, ids in fake.calls[14:]]
    assert live and all(ids == (3, 70, 130) for ids in live)
    fake.fail.add((0, 3))  # the driver reports an error for one field
    fake.kinds[0, 70] = 99  # a value kind this reader cannot decode
    del fake.supported[130]  # the driver stops answering: the entry stays untouched
    clock.t += 3600.0
    values, _ = stream.sample()
    for key in (("nvml:0", 3), ("nvml:0", 70), ("nvml:0", 130), ("nvml:1", 130)):
        assert math.isnan(values[index[key]]), key
    assert values[index["nvml:1", 3]] == 8
    assert fake.unsentinelled == 0
    stream.close()


def test_a_gap_wider_than_a_block_never_ends_discovery_early(bs, host):
    sys_root, proc_root = host
    # this host's own driver has a gap from id 6 to id 74; wider ones must survive too
    for ids in ((3, 74), (3, 200), (6, 270), (1, 255 + 64)):
        fake = FakeNvml(devices=1, supported={i: (1, i) for i in ids})
        stream = bs.BodyStream(
            sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=fake
        )
        assert sorted(ch.column for _, ch in _nvml_channels(stream)) == list(ids), ids
        stream.close()
    # four whole empty blocks (256 ids in a row) is where looking stops
    fake = FakeNvml(devices=1, supported={3: (1, 3), 3 + 64 * 5: (1, 9)})
    stream = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=fake
    )
    assert [ch.column for _, ch in _nvml_channels(stream)] == [3]
    assert [ids[0] for _, ids in fake.calls] == [0, 64, 128, 192, 256]
    stream.close()


@pytest.mark.parametrize("stage", ["count", "handle"])
def test_a_library_that_fails_after_initialising_is_always_shut_down(bs, host, stage):
    sys_root, proc_root = host
    plain = bs.BodyStream(sys_root=sys_root, proc_root=proc_root)
    fake = FakeNvml()
    fake.raises[stage] = OSError("driver went away")
    stream = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=fake
    )
    assert stream.ledger == plain.ledger and fake.inits == 1 and fake.shutdowns == 1
    stream.close()
    assert fake.shutdowns == 1
    other = FakeNvml()
    other.raises[stage] = RuntimeError("not a failure this reader understands")
    with pytest.raises(RuntimeError):
        bs.BodyStream(sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=other)
    assert other.shutdowns == 1


def test_a_failed_call_is_the_objects_failure_and_a_failed_field_is_only_absent(bs, host):
    sys_root, proc_root = host
    clock, fake = Clock(), FakeNvml(devices=1)
    stream = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=fake, clock=clock
    )
    index = {ch.column: i for i, ch in _nvml_channels(stream)}
    _drain(stream, clock)
    assert stream.files()["nvml:0"][1] == 0
    fake.fail.add((0, 3))  # one field answers with an error: that field alone is absent
    clock.t += 3600.0
    values, _ = stream.sample()
    assert math.isnan(values[index[3]]) and values[index[70]] == 2.5
    assert stream.files()["nvml:0"][1] == 0
    for broken in ("rc", OSError("call failed"), ValueError("bad argument")):
        failures = stream.files()["nvml:0"][1]
        if broken == "rc":
            fake.rc = 9  # the whole call is refused: nothing arrived, and it is counted
        else:
            fake.rc, fake.raises["values"] = 0, broken
        clock.t += 3600.0
        values, _ = stream.sample()
        assert all(math.isnan(values[i]) for i in index.values()), broken
        assert stream.files()["nvml:0"][1] == failures + 1, broken
    fake.raises.clear()
    fake.fail.clear()
    clock.t += 3600.0
    values, _ = stream.sample()
    assert values[index[3]] == 7 and values[index[70]] == 2.5
    # a sweep whose calls all fail finds nothing and still leaves a working stream
    dead = FakeNvml(devices=1)
    dead.rc = 9
    quiet = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=dead
    )
    assert not _nvml_channels(quiet)
    quiet.close()
    assert dead.shutdowns == 1
    stream.close()


def test_each_device_is_one_scheduled_object_inside_the_sampler_duty(bs, host):
    sys_root, proc_root = host
    clock = Clock()
    fake = FakeNvml(devices=1, clock=clock, cost=0.01)
    stream = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=fake, clock=clock
    )
    assert "nvml:0" in stream.files()
    before, born = len(fake.calls), clock.t
    for _ in range(4000):
        clock.t += 0.25
        stream.sample()
    reads, failures, cost = stream.files()["nvml:0"]
    lived = stream.stamp - born
    assert reads == len(fake.calls) - before and failures == 0 and cost == pytest.approx(0.01)
    assert reads > 1
    assert reads * 0.01 <= bs.SAMPLER_DUTY / len(stream.files()) * lived + 0.01
    assert stream.duty_used() <= bs.SAMPLER_DUTY + len(stream.files()) * 0.01 / lived
    stream.close()


def test_a_device_shares_the_channel_budget_like_any_other_object(bs, host):
    sys_root, proc_root = host
    fake = FakeNvml(devices=1, supported={i: (1, i) for i in range(1, 60)})
    stream = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=fake, budget=12
    )
    assert stream.n == 12 and 0 < len(_nvml_channels(stream)) < 59
    stream.close()


def test_the_stream_names_no_field_and_audits_its_new_constants(bs):
    tree = ast.parse((PLASTIC / "body_stream.py").read_text())
    assert 64 in bs.CONSTANT_AUDIT and -1 in bs.CONSTANT_AUDIT
    assert "256" in bs.CONSTANT_AUDIT[4] and "NVML_QUIET_BLOCKS" in bs.CONSTANT_AUDIT[4]
    from tests.test_living_tissue_body_stream import _literal_violations

    assert _literal_violations(tree, bs.CONSTANT_AUDIT) == []
    called = {
        n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr.startswith("nvml")
    }
    assert called == {
        "nvmlInit_v2", "nvmlShutdown", "nvmlDeviceGetCount_v2",
        "nvmlDeviceGetHandleByIndex_v2", "nvmlDeviceGetFieldValues",
    }  # fmt: skip


def test_real_library_smoke_reads_anonymous_fields(bs, lb, host):
    try:
        ctypes.CDLL(lb.NVML_SONAME)
    except OSError:
        pytest.skip("no driver library on this host")
    sys_root, proc_root = host
    stream = bs.BodyStream(
        sys_root=sys_root, proc_root=proc_root, include_nvml=True, nvml_library=lb.NVML_SONAME
    )
    found = _nvml_channels(stream)
    if not found:
        stream.close()
        pytest.skip("driver library present but no device answered")
    seen = np.full(stream.n, np.nan)
    for _ in range(len(stream.files()) + 2):
        values, _ = stream.sample()
        seen = np.where(np.isnan(values), seen, values)
    finite = sum(math.isfinite(seen[i]) for i, _ in found)
    print(f"nvml channels={len(found)} finite={finite}")
    assert finite > 0
    stream.close()


# ── activity register ───────────────────────────────────────────────────────


@pytest.fixture
def register(lb, monkeypatch):
    reg = lb.ActivityRegister.create()
    now = Clock(1_000_000_000)
    monkeypatch.setattr(lb, "_mono_ns", lambda: int(now.t))
    monkeypatch.setattr(lb, "_REGISTER", reg)
    yield reg, now
    monkeypatch.setattr(lb, "_REGISTER", None)
    reg.close()


def _second(lb, reg, now, work):
    start = reg.cumulative(int(now.t))
    begun = int(now.t)
    work()
    return lb.exposure(start, reg.cumulative(int(now.t)), int(now.t) - begun)


def test_a_quarter_second_inside_one_second_is_a_quarter(lb, register):
    reg, now = register

    def work():
        now.t += 500_000_000
        with lb.activity_span(lb.SLOT_MODEL):
            now.t += 250_000_000
        now.t += 250_000_000

    u = _second(lb, reg, now, work)
    assert u == pytest.approx([0.25, 0.0, 0.0])

    def still_inside():
        now.t += 1_000_000_000

    with lb.activity_span(lb.SLOT_ACTION):
        assert _second(lb, reg, now, still_inside) == pytest.approx([0.0, 1.0, 0.0])
    assert _second(lb, reg, now, still_inside) == pytest.approx([0.0, 0.0, 0.0])


def test_slots_are_independent_and_overlapping_spans_count_wall_time_once(lb, register):
    reg, now = register

    def work():
        with lb.activity_span(lb.SLOT_MODEL):
            now.t += 200_000_000
            with lb.activity_span(lb.SLOT_MODEL), lb.activity_span(lb.SLOT_ACTION):
                now.t += 300_000_000
            now.t += 100_000_000
        lb.set_slot_active_count(lb.SLOT_WORKSHOP, 2)
        now.t += 200_000_000
        lb.set_slot_active_count(lb.SLOT_WORKSHOP, 1)
        now.t += 100_000_000
        lb.set_slot_active_count(lb.SLOT_WORKSHOP, 0)
        now.t += 100_000_000

    assert _second(lb, reg, now, work) == pytest.approx([0.6, 0.3, 0.3])


def test_slot_order_is_a_seeded_permutation(lb):
    order = lb.slot_order(1234)
    assert sorted(order.tolist()) == list(range(lb.N_SLOTS))
    assert order.tolist() == lb.slot_order(1234).tolist()
    assert len({tuple(lb.slot_order(seed).tolist()) for seed in range(64)}) > 1


def test_no_lock_is_held_across_the_call_and_errors_pass_through(lb, register):
    reg, now = register
    inside = threading.Event()
    release = threading.Event()

    def long_call():
        with lb.activity_span(lb.SLOT_MODEL):
            inside.set()
            release.wait(5)

    thread = threading.Thread(target=long_call)
    thread.start()
    assert inside.wait(5)
    assert not lb._REGISTER_LOCK.locked()
    with lb.activity_span(lb.SLOT_MODEL):  # a second caller is never made to wait
        assert not lb._REGISTER_LOCK.locked()
    release.set()
    thread.join(5)
    with pytest.raises(KeyError):
        with lb.activity_span(lb.SLOT_ACTION):
            raise KeyError("the call's own error")
    now.t += 1_000
    assert reg.inflight() == [0, 0, 0]


def test_stopped_organ_makes_the_hooks_do_nothing(lb, monkeypatch):
    assert lb._REGISTER is None
    monkeypatch.setattr(lb, "_mono_ns", lambda: (_ for _ in ()).throw(AssertionError("clock read")))
    with lb.activity_span(lb.SLOT_MODEL) as nothing:
        assert nothing is None
    lb.set_slot_active_count(lb.SLOT_WORKSHOP, 3)


def test_a_register_closed_mid_span_never_raises_into_the_caller(lb, monkeypatch):
    reg = lb.ActivityRegister.create()
    monkeypatch.setattr(lb, "_REGISTER", reg)
    with lb.activity_span(lb.SLOT_MODEL):
        monkeypatch.setattr(lb, "_REGISTER", None)
        reg.close()
    lb.set_slot_active_count(lb.SLOT_WORKSHOP, 1)


def test_a_writer_frozen_mid_write_is_reported_unreadable_never_waited_for(lb):
    reg = lb.ActivityRegister.create()
    try:
        lb._SEQ.pack_into(reg._map, 0, 7)  # odd: a writer died between its two marks
        asked = []
        assert reg.cumulative(1, abandon=lambda: asked.append(1) or False) is None
        assert 0 < len(asked) <= lb._READ_TRIES
        assert reg.cumulative(1) is None and reg.inflight() is None
        asked.clear()
        assert reg.cumulative(1, abandon=lambda: asked.append(1) or True) is None
        assert asked == [1]  # told to give up, it gives up at once
        lb._SEQ.pack_into(reg._map, 0, 8)
        assert reg.cumulative(1).tolist() == [0, 0, 0] and reg.inflight() == [0, 0, 0]
    finally:
        reg.close()


def test_a_hook_fired_inside_another_hooks_write_is_applied_and_cannot_deadlock(
    lb, register, monkeypatch
):
    """A finaliser can run at any allocation, including inside a hook's own write."""
    reg, now = register
    real, nested = lb.ActivityRegister.mark, []

    def mark(self, slot, step, now_ns):
        if not nested:
            nested.append(True)
            lb.set_slot_active_count(lb.SLOT_WORKSHOP, 1)  # what a collector-run release does
            with lb.activity_span(lb.SLOT_ACTION):
                pass
        return real(self, slot, step, now_ns)

    monkeypatch.setattr(lb.ActivityRegister, "mark", mark)
    done = threading.Event()

    def call():
        with lb.activity_span(lb.SLOT_MODEL):
            done.set()

    thread = threading.Thread(target=call, daemon=True)
    thread.start()
    assert done.wait(5), "a hook waited on its own lock"
    thread.join(5)
    assert not lb._REGISTER_LOCK.locked()
    assert reg.inflight() == [0, 0, 1]
    lb.set_slot_active_count(lb.SLOT_WORKSHOP, 0)
    assert reg.inflight() == [0, 0, 0]


def test_many_threads_of_hooks_never_lose_or_strand_a_mark(lb, register):
    reg, _ = register

    def work():
        for _ in range(300):
            with lb.activity_span(lb.SLOT_MODEL), lb.activity_span(lb.SLOT_ACTION):
                pass

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert reg.inflight() == [0, 0, 0] and not lb._REGISTER_LOCK.locked()


def test_snapshot_board_round_trips_and_is_none_before_the_first_publish(lb, Core):
    board = lb.SnapshotBoard.create()
    assert board.read() is None
    core = Core(4, 3)
    core.observe(np.zeros(3), 0.5, np.array([1.0, np.nan, 2.0, 3.0]))
    board.publish(core.snapshot(), 77, alive=True)
    snap = board.read()
    assert snap["published_mono_ns"] == 77 and snap["ticks"] == 1 and snap["channels"] == 4
    assert snap["arrived"] == 3 and snap["coverage"] == 0.75 and snap["alive"] is True
    assert snap["coupled_supported"] is True and snap["uncoupled_supported"] is False
    assert math.isnan(snap["uncoupled_excess"]) and snap["cal_bias"] == -0.75
    assert snap["coupled_excess"] == 0.25
    assert set(snap) == set(lb.SNAPSHOT_FIELDS)
    board.publish({"ticks": 2, "coupling": [1.0, 2.0], "coverage": "x"}, 78, alive=False)
    odd = board.read()
    assert odd["ticks"] == 2 and math.isnan(odd["coupling"]) and math.isnan(odd["coverage"])
    assert odd["alive"] is False
    board.close()
    assert board.read() is None


# ── durable biography ───────────────────────────────────────────────────────


class FakeStream:
    def __init__(self, n=5, digest="a" * 64, dt=0.5):
        self.n, self._digest, self.dt, self.k, self.closed = n, digest, dt, 0, False

    def sample(self):
        self.k += 1
        values = np.arange(self.n, dtype=np.float64) * self.k + 0.125
        values[self.k % self.n] = np.nan
        return values, self.dt

    def ledger_digest(self):
        return self._digest

    def close(self):
        self.closed = True


def _life(lb, Core, state, *, stream=None, wall=None, **kw):
    kw.setdefault("segment_records", 4)
    kw.setdefault("checkpoint_records", 10)
    return lb.ContinuousLife(
        state, Core, stream or FakeStream(), wall=wall or Clock(1_700_000_000.0), **kw
    )


def _reference(lb, Core, state):
    """A core fed the whole journal from the first record, nothing else."""
    birth = json.loads((state / "birth.json").read_text())
    core = Core(
        n_channels=birth["n_channels"], n_actions=birth["n_actions"], seed=birth["core_seed"]
    )
    regime = 0
    for entry in lb.read_biography(state):
        if isinstance(entry, lb.Transition):
            core.begin_new_regime(n_channels=entry.n_channels)
            regime += 1
            assert entry.regime == regime
        else:
            assert entry.regime == regime
            core.observe(entry.action_u, entry.dt, entry.values)
    return core


def _flip(path, offset):
    path.chmod(0o644)
    data = bytearray(path.read_bytes())
    data[offset] ^= 0x40
    path.write_bytes(bytes(data))


def _files(state):
    return {
        p.name: p.read_bytes() for p in sorted(state.iterdir()) if p.is_file() and p.name != ".lock"
    }


def test_birth_segments_sealing_and_offline_verification(lb, Core, tmp_path):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    birth_bytes = (state / "birth.json").read_bytes()
    birth = json.loads(birth_bytes)
    assert birth["ledger_digest"] == "a" * 64 and birth["n_channels"] == 5
    assert birth["n_actions"] == lb.N_SLOTS and birth["schema"] == lb.SCHEMA
    assert {"birth_utc", "slot_shuffle_seed", "core_seed"} <= set(birth)
    for _ in range(10):
        life.tick()
    life.close()
    names = sorted(p.name for p in state.iterdir() if p.name.startswith("seg_"))
    assert names == ["seg_000000.bin.zlib", "seg_000001.bin.zlib", "seg_000002.bin"]
    for name in names[:2]:
        assert stat.S_IMODE((state / name).stat().st_mode) == 0o444
        assert zlib.decompress((state / name).read_bytes())[:8] == lb.SEGMENT_MAGIC
    report = lb.verify_biography(state)
    assert report["records"] == 10 and report["segments"] == 3 and report["regimes"] == 0
    records = list(lb.read_biography(state))
    assert [r.seq for r in records] == list(range(10))
    assert all(r.action_u.shape == (lb.N_SLOTS,) and r.values.shape == (5,) for r in records)
    assert math.isnan(records[0].values[1]) and records[0].dt == 0.5
    assert records[0].wall_ts == 1_700_000_000.0
    again = _life(lb, Core, state)
    again.close()
    assert (state / "birth.json").read_bytes() == birth_bytes
    assert life.stream.closed


def test_the_journal_is_written_before_the_core_sees_the_tick(lb, Core, tmp_path):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    life.tick()
    order = []
    append, observe = life.bio.append, life.core.observe
    life.bio.append = lambda *a, **k: (order.append("journal"), append(*a, **k))[1]
    life.core.observe = lambda *a, **k: (order.append("core"), observe(*a, **k))[1]
    life.tick()
    assert order == ["journal", "core"]

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")

    life.bio.append = full
    ticks = life.core.ticks
    with pytest.raises(OSError):
        life.tick()
    assert life.core.ticks == ticks
    life.close(checkpoint=False)


def test_restart_replays_bit_exactly_and_charges_the_real_downtime(lb, Core, tmp_path):
    state = tmp_path / "bio"
    wall = Clock(1_700_000_000.0)
    life = _life(lb, Core, state, wall=wall)
    for _ in range(25):
        wall.t += 0.5
        life.tick()
    assert life.core.ticks == 25 and (state / "checkpoint.bin").exists()
    order = life.order.tolist()
    life.close(checkpoint=False)  # a kill: 5 records lie beyond the last checkpoint
    expected = _reference(lb, Core, state)
    wall.t += 900.0
    back = _life(lb, Core, state, wall=wall)
    assert back.core.state_bytes() == expected.state_bytes() and back.core.ticks == 25
    assert back.order.tolist() == order
    back.tick()
    last = list(lb.read_biography(state))[-1]
    assert last.seq == 25 and last.dt == pytest.approx(900.0)
    wall.t += 0.5
    back.tick()
    assert list(lb.read_biography(state))[-1].dt == 0.5
    back.close()
    assert lb.verify_biography(state)["records"] == 27
    clean = _life(lb, Core, state, wall=wall)  # a clean stop left a checkpoint at the head
    assert clean.core.state_bytes() == _reference(lb, Core, state).state_bytes()
    clean.close()


def test_a_missing_checkpoint_is_rebuilt_from_the_first_record(lb, Core, tmp_path):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    for _ in range(13):
        life.tick()
    life.close()
    (state / "checkpoint.bin").rename(tmp_path / "checkpoint.aside")
    back = _life(lb, Core, state)
    assert back.core.ticks == 13
    assert back.core.state_bytes() == _reference(lb, Core, state).state_bytes()
    back.close()


@pytest.mark.parametrize("shape", ["short_of_its_length", "short_of_a_header", "one_byte_short"])
def test_only_an_incomplete_tail_is_set_aside_and_life_continues(lb, Core, tmp_path, shape):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    for _ in range(6):
        life.tick()
    raw = state / "seg_000001.bin"
    whole = raw.read_bytes()
    life.tick()  # a genuine 7th tick written to disk, then cut short before EOF
    seventh = raw.read_bytes()[len(whole) :]
    life.close(checkpoint=False)
    torn = {
        "short_of_its_length": seventh[: lb._FRAME.size + 10],
        "short_of_a_header": seventh[:3],
        "one_byte_short": seventh[:-1],
    }[shape]
    raw.write_bytes(whole + torn)  # a write cut short by a kill
    back = _life(lb, Core, state)
    assert back.core.ticks == 6 and raw.read_bytes() == whole
    asides = [p for p in state.iterdir() if ".torn" in p.name]
    assert len(asides) == 1 and asides[0].read_bytes() == torn
    assert back.tick() is True
    back.close()
    assert lb.verify_biography(state)["records"] == 7


def _nul_life(lb, Core, state, *, checkpoint=False):
    """7 ticks: a checkpoint at 5, 2 replayed, 2695 raw bytes (1401 short of a 4096 boundary)."""
    life = _life(
        lb, Core, state, stream=FakeStream(n=34), segment_records=20, checkpoint_records=5
    )
    for _ in range(7):
        life.tick()
    life.close(checkpoint=checkpoint)
    return state / "seg_000000.bin"


def _nul_refused(lb, Core, state):
    before = _files(state)
    with pytest.raises(lb.BiographyError):
        _life(lb, Core, state, stream=FakeStream(n=34), segment_records=20, checkpoint_records=5)
    assert _files(state) == before and not [name for name in before if ".torn" in name]


@pytest.mark.parametrize("size", [1401, 500, 12, 11])  # 11 is still short of a frame header
def test_a_nul_only_tail_is_set_aside_exactly_once_and_life_continues(lb, Core, tmp_path, size):
    state = tmp_path / "bio"
    raw = _nul_life(lb, Core, state)
    whole, torn = raw.read_bytes(), bytes(size)
    assert lb._CKPT.unpack_from((state / "checkpoint.bin").read_bytes())[1] == 5
    expected = _reference(lb, Core, state).state_bytes()
    raw.write_bytes(whole + torn)
    assert (raw.stat().st_size % 4096 == 0) is (size == 1401)
    assert lb.verify_biography(state)["torn_bytes"] == size
    for extra in range(2):  # the second start finds nothing left to set aside
        umask = os.umask(0o077)  # the host's own: it must not narrow the sidecar's mode
        try:
            back = _life(
                lb, Core, state, stream=FakeStream(n=34), segment_records=20, checkpoint_records=5
            )
        finally:
            os.umask(umask)
        if not extra:
            assert raw.read_bytes() == whole and back.core.state_bytes() == expected
        assert back.core.ticks == 7 + extra and back.tick() is True
        back.close()
        (aside,) = [p for p in state.iterdir() if ".torn" in p.name]
        assert aside.name.startswith("seg_000000.bin.torn.7.") and aside.read_bytes() == torn
        assert stat.S_IMODE(aside.stat().st_mode) == 0o444
    assert raw.read_bytes().startswith(whole)
    report = lb.verify_biography(state)
    assert report["records"] == 9 and report["torn_bytes"] == 0


@pytest.mark.parametrize("at", [0, 1, 4, 8, 11, 12, 700, 1400])
def test_one_nonzero_byte_anywhere_in_a_nul_tail_is_damage(lb, Core, tmp_path, at):
    state = tmp_path / "bio"
    raw = _nul_life(lb, Core, state)
    tail = bytearray(1401)
    tail[at] = 1
    raw.write_bytes(raw.read_bytes() + tail)
    _nul_refused(lb, Core, state)


def test_every_possible_short_header_prefix_is_still_torn(lb, Core, tmp_path):
    state = tmp_path / "bio"
    raw = _nul_life(lb, Core, state)
    whole = raw.read_bytes()
    last = len(whole) - (len(whole) - lb._SEG.size) // 7
    tick = lb._FRAME.unpack_from(whole, last)[0]
    transition = lb._KIND.size + lb._TRANSITION.size
    heads = [whole[last:], lb._FRAME.pack(tick, 0, 0), lb._FRAME.pack(transition, 0, 0)]
    for tail in [head[:cut] for head in heads for cut in range(1, lb._FRAME.size)]:
        raw.write_bytes(whole[:last] + tail)
        segment = lb._load_segment({False: raw}, tail=True, n_channels=34, n_actions=lb.N_SLOTS)
        assert segment.torn == tail and segment.valid == last


@pytest.mark.parametrize(
    "tail", [b"\0\1", b"\1\0", *(bytes(at) + b"\1" + bytes(10 - at) for at in range(11))]
)
def test_a_short_tail_mixing_nul_into_an_impossible_length_is_damage(lb, Core, tmp_path, tail):
    state = tmp_path / "bio"
    raw = _nul_life(lb, Core, state)
    raw.write_bytes(raw.read_bytes() + tail)
    _nul_refused(lb, Core, state)
    with pytest.raises(lb.BiographyError):
        lb.read_biography_window(state)


@pytest.mark.parametrize("tail", [b"\1\0", b"\0", b"cut"])
def test_a_width_no_frame_can_declare_is_a_biography_error(lb, Core, tmp_path, tail):
    state = tmp_path / "bio"
    raw = _nul_life(lb, Core, state)
    raw.write_bytes(raw.read_bytes()[: lb._SEG.size] + tail)
    birth = json.loads((state / "birth.json").read_text())
    birth["n_channels"] = 2**32
    (state / "birth.json").chmod(0o644)
    (state / "birth.json").write_text(json.dumps(birth))
    with pytest.raises(lb.BiographyError):
        lb.verify_biography(state)
    _nul_refused(lb, Core, state)


@pytest.mark.parametrize(
    "damage",
    [
        "segment_header",
        "frame_header",
        "body_crc",
        "payload",
        "chain",
        "middle_frame_zeroed",
        "partial_header_then_nul",
        "partial_frame_then_nul",
        "whole_file_zeroed",
        "behind_the_checkpoint",
    ],
)
def test_a_nul_tail_never_excuses_other_damage(lb, Core, tmp_path, damage):
    state = tmp_path / "bio"
    raw = _nul_life(lb, Core, state, checkpoint=damage == "behind_the_checkpoint")
    data = bytearray(raw.read_bytes())
    frame = (len(data) - lb._SEG.size) // 7
    last = len(data) - frame
    flips = {
        "segment_header": 0, "frame_header": last, "body_crc": last + 5,
        "payload": last + 60, "chain": len(data) - 1,
    }  # fmt: skip
    if damage in flips:
        data[flips[damage]] ^= 0x40
        data += bytes(1401)
    elif damage == "middle_frame_zeroed":
        data[last - frame : last] = bytes(frame)
    elif damage == "whole_file_zeroed":
        data[:] = bytes(len(data))
    else:
        keep = {"partial_header_then_nul": 3, "partial_frame_then_nul": 60}.get(damage, 0)
        data[last + keep :] = bytes(frame - keep)
    raw.write_bytes(bytes(data))
    _nul_refused(lb, Core, state)


@pytest.mark.parametrize("sealed", [0, 1])  # a middle segment and the last one
def test_a_sealed_segment_with_a_nul_tail_is_damage(lb, Core, tmp_path, sealed):
    state = tmp_path / "bio"
    life = _life(lb, Core, state, stream=FakeStream(n=34))
    for _ in range(9):
        life.tick()
    life.close(checkpoint=False)
    (state / "seg_000002.bin").unlink()
    path = state / f"seg_00000{sealed}.bin.zlib"
    path.chmod(0o644)
    path.write_bytes(zlib.compress(zlib.decompress(path.read_bytes()) + bytes(1401)))
    _nul_refused(lb, Core, state)


def test_nonfinal_metadata_and_seal_reads_refuse_a_nul_tail(lb, Core, tmp_path):
    state = tmp_path / "bio"
    raw = _nul_life(lb, Core, state)
    life = _life(lb, Core, state, stream=FakeStream(n=34), segment_records=20)
    whole = raw.read_bytes()
    raw.write_bytes(whole + b"cut")  # an ordinary short header is still read past
    assert lb.read_biography_window(state)["total_records"] == 7
    for size in (11, 1401):
        raw.write_bytes(whole + bytes(size))
        with pytest.raises(lb.BiographyError):
            lb._load_segment({False: raw}, tail=False, n_channels=34, n_actions=lb.N_SLOTS)
        with pytest.raises(lb.BiographyError):
            lb.read_biography_window(state)
        with pytest.raises(lb.BiographyError):
            lb._parse_segment(
                raw.read_bytes(), raw.name, 34, lb.N_SLOTS, metadata_only=True, nul_tail=True
            )
    before = _files(state)
    with pytest.raises(lb.BiographyError):
        life.bio._seal()
    life.close(checkpoint=False)
    assert _files(state) == before


@pytest.mark.parametrize("where", ["payload", "chain", "crc", "payload_with_matching_crc"])
def test_a_complete_final_frame_that_fails_its_checks_is_damage_not_a_torn_tail(
    lb, Core, tmp_path, where
):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    for _ in range(6):
        life.tick()
    life.close(checkpoint=False)  # no checkpoint exists: nothing else can catch this
    raw = state / "seg_000001.bin"
    data = bytearray(raw.read_bytes())
    frame = (len(data) - lb._SEG.size) // 2
    start = len(data) - frame
    if where == "payload_with_matching_crc":
        data[start + 20] ^= 0x40  # a rewritten record whose CRCs were recomputed to match
        body = bytes(data[start + lb._FRAME.size :])
        size, body_crc = len(body) - lb._DIGEST, zlib.crc32(body)
        prior_head = bytes(data[start - lb._DIGEST : start])
        head_crc = zlib.crc32(prior_head + lb._FRAME_HEAD.pack(size, body_crc))
        data[start : start + lb._FRAME.size] = lb._FRAME.pack(size, body_crc, head_crc)
    else:
        data[{"payload": start + 20, "chain": len(data) - 5, "crc": start + 5}[where]] ^= 0x40
    raw.write_bytes(bytes(data))
    before = _files(state)
    assert issubclass(lb.BiographyError, ValueError)
    with pytest.raises(lb.BiographyError):
        _life(lb, Core, state)
    assert _files(state) == before and not [p for p in state.iterdir() if ".torn" in p.name]
    with pytest.raises(lb.BiographyError):
        lb.verify_biography(state)


@pytest.mark.parametrize(
    "damage",
    [
        "checkpoint",
        "checkpoint_short",
        "sealed",
        "raw_middle",
        "no_birth",
        "gap",
        "behind",
        "birth",
        "birth_ck",
        "sealed_behind_a_good_checkpoint",
        "early_record_rewritten_behind_a_good_checkpoint",
        "last_frame",
    ],
)
def test_damage_fails_closed_and_never_starts_fresh(lb, Core, tmp_path, damage):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    for _ in range(11):
        life.tick()
    life.close()

    def flip(path, offset):
        _flip(path, offset)

    if damage == "checkpoint":
        flip(state / "checkpoint.bin", 20)
    elif damage == "checkpoint_short":
        (state / "checkpoint.bin").write_bytes((state / "checkpoint.bin").read_bytes()[:30])
    elif damage == "sealed":
        (state / "checkpoint.bin").unlink()
        flip(state / "seg_000000.bin.zlib", 30)
    elif damage == "raw_middle":
        flip(state / "seg_000002.bin", 80)
    elif damage == "no_birth":
        (state / "birth.json").rename(tmp_path / "birth.aside")
    elif damage == "gap":
        (state / "checkpoint.bin").unlink()
        (state / "seg_000001.bin.zlib").rename(tmp_path / "seg.aside")
    elif damage == "behind":
        (state / "seg_000002.bin").rename(tmp_path / "seg.aside")
    elif damage == "sealed_behind_a_good_checkpoint":
        flip(state / "seg_000000.bin.zlib", 30)  # the checkpoint is whole and at the head
    elif damage == "early_record_rewritten_behind_a_good_checkpoint":
        sealed = state / "seg_000000.bin.zlib"
        old = bytearray(zlib.decompress(sealed.read_bytes()))
        old[lb._SEG.size + lb._FRAME.size + 30] ^= 0x40  # a well-formed file, one changed fact
        sealed.chmod(0o644)
        sealed.write_bytes(zlib.compress(bytes(old)))
    elif damage == "last_frame":
        (state / "checkpoint.bin").unlink()
        flip(state / "seg_000002.bin", (state / "seg_000002.bin").stat().st_size - 40)
    elif damage in ("birth", "birth_ck"):
        if damage == "birth":
            (state / "checkpoint.bin").unlink()
        birth = json.loads((state / "birth.json").read_text())
        birth["core_seed"] += 1
        (state / "birth.json").chmod(0o644)
        (state / "birth.json").write_text(json.dumps(birth))
    before = _files(state)
    with pytest.raises(lb.BiographyError):
        _life(lb, Core, state)
    assert _files(state) == before
    if damage not in ("checkpoint", "checkpoint_short", "behind"):
        with pytest.raises(lb.BiographyError):
            lb.verify_biography(state)


def test_a_changed_ledger_is_an_authenticated_journal_entry_and_resets_nothing(lb, Core, tmp_path):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    for _ in range(6):
        life.tick()
    life.close()
    grown = _life(lb, Core, state, stream=FakeStream(n=7, digest="b" * 64))
    # journal and core change regime together, before any tick is lived
    assert grown.regime == 1 and grown.core.regime == 1
    assert grown.core.ticks == 6 and grown.core.n_channels == 7
    grown.tick()
    grown.close()
    assert not (state / "regimes.jsonl").exists()
    entries = list(lb.read_biography(state))
    assert [type(e).__name__ for e in entries] == ["Record"] * 6 + ["Transition", "Record"]
    assert [e.seq for e in entries] == list(range(8))
    assert [e.regime for e in entries] == [0] * 6 + [1, 1]
    change = entries[6]
    assert (change.ledger_digest, change.n_channels, change.n_actions) == ("b" * 64, 7, lb.N_SLOTS)
    assert change.wall_ts == 1_700_000_000.0 and len(entries[7].values) == 7
    same = _life(lb, Core, state, stream=FakeStream(n=7, digest="b" * 64))
    assert same.regime == 1 and same.core.regime == 1
    same.tick()
    same.close()
    report = lb.verify_biography(state)
    assert report["regimes"] == 1 and report["records"] == 8 and report["entries"] == 9
    (state / "checkpoint.bin").unlink()
    replayed = _life(lb, Core, state, stream=FakeStream(n=7, digest="b" * 64))
    assert replayed.core.ticks == 8 and replayed.core.regime == 1 and replayed.regime == 1
    assert replayed.core.state_bytes() == _reference(lb, Core, state).state_bytes()
    replayed.close()


def test_consecutive_ledger_changes_with_no_tick_between_keep_journal_and_core_in_step(
    lb, Core, tmp_path
):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    for _ in range(3):
        life.tick()
    life.close()
    for number, (digest, n) in enumerate((("b" * 64, 7), ("c" * 64, 6), ("d" * 64, 9)), 1):
        hop = _life(lb, Core, state, stream=FakeStream(n=n, digest=digest))
        assert hop.regime == number == hop.core.regime and hop.core.n_channels == n
        hop.close(checkpoint=number != 2)  # with and without a checkpoint in between
    last = _life(lb, Core, state, stream=FakeStream(n=9, digest="d" * 64))
    assert last.regime == 3 == last.core.regime and last.core.ticks == 3
    assert last.tick() is True
    last.close(checkpoint=False)
    kinds = [type(e).__name__ for e in lb.read_biography(state)]
    assert kinds == ["Record"] * 3 + ["Transition"] * 3 + ["Record"]
    for keep_checkpoint in (True, False):
        if not keep_checkpoint:
            (state / "checkpoint.bin").unlink()
        replayed = _life(lb, Core, state, stream=FakeStream(n=9, digest="d" * 64))
        assert replayed.regime == 3 == replayed.core.regime and replayed.core.ticks == 4
        assert replayed.core.state_bytes() == _reference(lb, Core, state).state_bytes()
        replayed.close(checkpoint=False)
    assert lb.verify_biography(state)["regimes"] == 3


@pytest.mark.parametrize("forgery", ["flipped", "crc_recomputed"])
def test_a_changed_regime_entry_breaks_the_chain_and_fails_closed(lb, Core, tmp_path, forgery):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    for _ in range(2):
        life.tick()
    life.close(checkpoint=False)
    _life(lb, Core, state, stream=FakeStream(n=7, digest="b" * 64)).close(checkpoint=False)
    raw = state / "seg_000000.bin"
    whole = raw.read_bytes()
    assert b"b" * 64 in whole  # the new ledger's digest lies inside the chained journal
    data = bytearray(whole)
    at = whole.index(b"b" * 64)
    data[at] = ord("c")
    if forgery == "crc_recomputed":
        start = at - 1
        while lb._FRAME.unpack_from(whole, start)[0] != len(whole) - start - lb._FRAME.size - 32:
            start -= 1
        body = bytes(data[start + lb._FRAME.size :])
        size, body_crc = len(body) - 32, zlib.crc32(body)
        prior_head = bytes(data[start - lb._DIGEST : start])
        head_crc = zlib.crc32(prior_head + lb._FRAME_HEAD.pack(size, body_crc))
        data[start : start + lb._FRAME.size] = lb._FRAME.pack(size, body_crc, head_crc)
    raw.write_bytes(bytes(data))
    before = _files(state)
    for stream in (FakeStream(n=7, digest="b" * 64), FakeStream(n=7, digest="c" * 64)):
        with pytest.raises(lb.BiographyError):
            _life(lb, Core, state, stream=stream)
    assert _files(state) == before
    with pytest.raises(lb.BiographyError):
        lb.verify_biography(state)


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf")])
def test_a_tick_the_core_would_refuse_is_never_journalled(lb, Core, tmp_path, bad):
    state, stream = tmp_path / "bio", FakeStream()
    life = _life(lb, Core, state, stream=stream)
    assert life.tick() is True
    before, ticks = _files(state), life.core.ticks
    stream.dt = bad
    assert life.tick() is False
    assert _files(state) == before and life.core.ticks == ticks
    stream.dt = 0.5
    assert life.tick() is True
    life.close(checkpoint=False)
    back = _life(lb, Core, state)  # nothing unrepeatable was persisted
    assert back.core.ticks == 2
    back.close()


def test_an_exposure_outside_the_unit_interval_is_never_journalled(lb, Core, tmp_path, monkeypatch):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    assert life.tick() is True
    before = _files(state)
    for bad in ([math.nan, 0, 0], [0, 2.0, 0], [0, -0.1, 0], [0, 0], [math.inf, 0, 0]):
        with monkeypatch.context() as patched:
            patched.setattr(lb, "exposure", lambda *a, bad=bad: np.array(bad, dtype=float))
            assert life.tick() is False, bad
        assert _files(state) == before and life.core.ticks == 1
    assert life.tick() is True
    life.close()


def test_a_journal_the_core_refuses_fails_closed_as_a_biography_error(lb, Core, tmp_path):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    for _ in range(5):
        life.tick()
    life.close(checkpoint=False)

    class Picky(Core):
        def observe(self, action_u, dt, values):
            if self.ticks == 3:
                raise ValueError("this core will not take that record")
            return super().observe(action_u, dt, values)

    before = _files(state)
    with pytest.raises(lb.BiographyError, match="refused"):
        _life(lb, Picky, state)
    assert _files(state) == before


def test_an_unreadable_register_costs_one_tick_and_takes_no_sample(lb, Core, tmp_path):
    state, stream, asked = tmp_path / "bio", FakeStream(), []
    reg = lb.ActivityRegister.create()
    life = _life(
        lb, Core, state, stream=stream, register=reg, abandon=lambda: asked.append(1) or False
    )
    assert life.tick() is True
    taken, before = stream.k, _files(state)
    lb._SEQ.pack_into(reg._map, 0, 7)  # the writer died mid-write
    assert life.tick() is False
    assert stream.k == taken and _files(state) == before and asked
    lb._SEQ.pack_into(reg._map, 0, 8)
    assert life.tick() is True and life.core.ticks == 2
    life.close()
    reg.close()


def _restartable(lb, Core, state, monkeypatch, mono_ns):
    now, wall = Clock(mono_ns), Clock(1_700_000_000.0)
    monkeypatch.setattr(lb, "_mono_ns", lambda: int(now.t))
    reg, board = lb.ActivityRegister.create(), lb.SnapshotBoard.create()
    life = _life(lb, Core, state, wall=wall, register=reg, board=board)
    assert board.read() is None  # newborn: nothing lived, so nothing is said
    for _ in range(3):
        now.t += 500_000_000
        wall.t += 0.5
        life.tick()
    lived = board.read()
    assert lived["ticks"] == 3 and lived["published_mono_ns"] == now.t
    life.close(checkpoint=False)
    reg.close()
    board.close()
    return now, wall


def test_the_first_tick_after_a_restart_spreads_activity_over_the_real_time_away(
    lb, Core, tmp_path, monkeypatch
):
    state = tmp_path / "bio"
    now, wall = _restartable(lb, Core, state, monkeypatch, 2_000_000_000_000)
    now.t += 900 * 1_000_000_000
    wall.t += 900.0
    reg, board = lb.ActivityRegister.create(), lb.SnapshotBoard.create()  # new, as after a restart
    back = _life(lb, Core, state, wall=wall, register=reg, board=board)
    old = board.read()
    # what is shown before a new tick is the old snapshot at its real age, not "just now"
    assert old["ticks"] == 3 and old["alive"] is True
    assert old["published_mono_ns"] == now.t - 900 * 1_000_000_000
    assert "elapsed_since_last_s=900\n" in lb.format_continuous_body_facts(old, now_ns=int(now.t))
    monkeypatch.setattr(lb, "_REGISTER", reg)
    with lb.activity_span(lb.SLOT_MODEL):
        now.t += 40_000_000
    now.t += 60_000_000
    wall.t += 0.1
    assert back.tick() is True
    record = list(lb.read_biography(state))[-1]
    assert record.dt == pytest.approx(900.1)
    plain = np.zeros(lb.N_SLOTS)
    plain[lb.SLOT_MODEL] = 0.04 / 900.1  # 40 ms of work in 900.1 s, never 40 ms in 100 ms
    assert record.action_u == pytest.approx(plain[back.order], rel=1e-9, abs=0)
    assert float(record.action_u @ np.ones(lb.N_SLOTS)) * record.dt == pytest.approx(0.04)
    assert board.read()["published_mono_ns"] == now.t and board.read()["ticks"] == 4
    with lb.activity_span(lb.SLOT_MODEL):  # an ordinary tick is a fraction of its own interval
        now.t += 250_000_000
    now.t += 250_000_000
    wall.t += 0.5
    assert back.tick() is True
    record = list(lb.read_biography(state))[-1]
    plain[lb.SLOT_MODEL] = 0.5
    assert record.dt == 0.5 and record.action_u.tolist() == plain[back.order].tolist()
    monkeypatch.setattr(lb, "_REGISTER", None)
    back.close()
    reg.close()
    board.close()


@pytest.mark.parametrize("away_s", [900.0, -30.0])
def test_a_resumed_life_whose_age_cannot_be_known_says_nothing_until_it_ticks(
    lb, Core, tmp_path, monkeypatch, away_s
):
    """The last tick predates this boot's clock, or the wall clock ran backwards."""
    state = tmp_path / "bio"
    now, wall = _restartable(lb, Core, state, monkeypatch, 5_000_000_000)
    now.t += 1_000_000_000
    wall.t += away_s
    board = lb.SnapshotBoard.create()
    back = _life(lb, Core, state, wall=wall, board=board)
    assert back.core.ticks == 3 and board.read() is None
    assert back.tick() is True
    assert board.read()["ticks"] == 4
    back.close()
    board.close()


def test_one_biography_has_one_writer(lb, Core, tmp_path):
    state = tmp_path / "bio"
    life = _life(lb, Core, state)
    with pytest.raises(lb.BiographyError):
        _life(lb, Core, state)
    life.close()
    _life(lb, Core, state).close()


def test_a_life_publishes_what_the_core_reports_and_feeds_it_shuffled_exposure(
    lb, Core, tmp_path, monkeypatch
):
    reg, board = lb.ActivityRegister.create(), lb.SnapshotBoard.create()
    now = Clock(5_000_000_000)
    monkeypatch.setattr(lb, "_mono_ns", lambda: int(now.t))
    life = _life(lb, Core, tmp_path / "bio", register=reg, board=board)
    assert board.read() is None
    reg.gauge(lb.SLOT_WORKSHOP, 1, int(now.t))
    now.t += 1_000_000_000
    life.tick()
    snap = board.read()
    assert snap["ticks"] == 1 and snap["alive"] is True and snap["published_mono_ns"] == now.t
    record = list(lb.read_biography(tmp_path / "bio"))[-1]
    plain = np.zeros(lb.N_SLOTS)
    plain[lb.SLOT_WORKSHOP] = 1.0
    assert record.action_u.tolist() == plain[life.order].tolist()
    life.close()
    assert board.read()["alive"] is False
    reg.close()
    board.close()


# ── the crash-isolated child ────────────────────────────────────────────────


def _organ(lb, state, host, core_path, **kw):
    sys_root, proc_root = host
    kw.setdefault("tick_s", 0.02)
    kw.setdefault("segment_records", 20)
    kw.setdefault("checkpoint_records", 15)
    return lb.LiveContinuousBodyOrgan(
        state, sys_root=sys_root, proc_root=proc_root, core_path=core_path,
        include_nvml=False, stderr_path=Path(state).parent / "child.err", **kw,
    )  # fmt: skip


def _until(check, patience=20.0):
    deadline = time.monotonic() + patience
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return False


def _gone(pid):
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


def _ticks(organ):
    snap = organ.peek()
    return snap["ticks"] if snap else -1


def test_child_is_pinned_niced_torch_free_and_stops_cleanly(
    lb, tmp_path, host, core_path, monkeypatch
):
    state = tmp_path / "bio"
    organ = _organ(lb, state, host, core_path)
    try:
        organ.start()
        pid = organ.pid
        assert _until(lambda: _ticks(organ) >= 3), (tmp_path / "child.err").read_text()
        cpus = os.sched_getaffinity(pid)
        assert cpus and cpus <= os.sched_getaffinity(0) and not cpus & QUARANTINED
        try:
            efficient = lb._cpu_list(Path("/sys/devices/cpu_atom/cpus").read_text())
        except OSError:
            efficient = set()
        if efficient & os.sched_getaffinity(0):
            assert cpus <= efficient
        assert os.getpriority(os.PRIO_PROCESS, pid) == 19
        maps = Path(f"/proc/{pid}/maps").read_text()
        assert "torch" not in maps and "numpy" in maps
        environ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        for needed in (
            b"OMP_NUM_THREADS=1",
            b"OPENBLAS_NUM_THREADS=1",
            b"MKL_NUM_THREADS=1",
            b"CUDA_VISIBLE_DEVICES=",
        ):
            assert needed in environ
        # the parent's hooks reach the child through shared memory alone
        monkeypatch.setattr(lb, "_REGISTER", organ.register)
        with lb.activity_span(lb.SLOT_MODEL):
            assert _until(lambda: organ.peek()["coupling"] > 0.9)
        monkeypatch.setattr(lb, "_REGISTER", None)
        assert _until(lambda: organ.peek()["coupling"] == 0.0)
        snap = organ.peek()
        assert snap["alive"] is True and snap["channels"] > 0 and snap["regime"] == 0
        with monkeypatch.context() as patched:
            patched.setattr(
                "builtins.open", lambda *a, **k: (_ for _ in ()).throw(AssertionError("disk"))
            )
            patched.setattr(
                os, "open", lambda *a, **k: (_ for _ in ()).throw(AssertionError("disk"))
            )
            started = time.perf_counter()
            for _ in range(1000):
                organ.peek()
            per_call = (time.perf_counter() - started) / 1000
        print(f"peek cost {per_call * 1e6:.2f} us")
        assert per_call < 1e-4
        status = organ.status()
        assert status["running"] is True and status["pid"] == pid
    finally:
        code = organ.stop()
    assert code == 0 and _gone(pid) and organ.peek() is None
    assert organ.status()["running"] is False
    lived = lb.verify_biography(state)["records"]
    assert lived >= 3 and (state / "checkpoint.bin").exists()
    again = _organ(lb, state, host, core_path)
    try:
        again.start()
        assert _until(lambda: _ticks(again) > lived), (tmp_path / "child.err").read_text()
    finally:
        assert again.stop() == 0
    assert lb.verify_biography(state)["records"] > lived
    assert not [p for p in state.iterdir() if p.name.endswith(".tmp")]


def test_killing_the_child_leaves_the_reader_clean_and_the_life_resumable(
    lb, tmp_path, host, core_path
):
    state = tmp_path / "bio"
    organ = _organ(lb, state, host, core_path)
    try:
        organ.start()
        pid = organ.pid
        assert _until(lambda: _ticks(organ) >= 25), (tmp_path / "child.err").read_text()
        os.kill(pid, signal.SIGKILL)
        assert _until(lambda: organ.peek()["alive"] is False)
        assert organ.peek()["ticks"] >= 25
        assert lb.format_continuous_body_facts(organ.peek()) == ""
    finally:
        assert organ.stop() == -signal.SIGKILL
    assert _gone(pid)
    survived = lb.verify_biography(state)["records"]
    assert survived >= 25
    again = _organ(lb, state, host, core_path)
    try:
        again.start()
        assert _until(lambda: _ticks(again) > survived), (tmp_path / "child.err").read_text()
    finally:
        assert again.stop() == 0
    records = list(lb.read_biography(state))
    assert [r.seq for r in records] == list(range(len(records)))


def test_child_fails_closed_on_a_damaged_biography_or_a_missing_core(lb, tmp_path, host, core_path):
    state = tmp_path / "bio"
    organ = _organ(lb, state, host, core_path)
    try:
        organ.start()
        assert _until(lambda: _ticks(organ) >= 20)
    finally:
        assert organ.stop() == 0
    data = bytearray((state / "checkpoint.bin").read_bytes())
    data[20] ^= 0x40
    (state / "checkpoint.bin").write_bytes(bytes(data))
    before = _files(state)
    broken = _organ(lb, state, host, core_path)
    try:
        broken.start()
        assert _until(lambda: not broken.alive())
        assert broken.peek() is None
    finally:
        assert broken.stop() == lb.EXIT_BIOGRAPHY
    assert _files(state) == before
    assert "fail closed" in (tmp_path / "child.err").read_text()

    empty = tmp_path / "never_born"
    coreless = _organ(lb, empty, host, tmp_path / "absent" / "placenta_lifelong_core.py")
    try:
        coreless.start()
        assert _until(lambda: not coreless.alive())
    finally:
        assert coreless.stop() == lb.EXIT_SETUP
    assert not (empty / "birth.json").exists()


def test_a_register_frozen_mid_write_cannot_hold_the_child_past_a_stop(
    lb, tmp_path, host, core_path
):
    state = tmp_path / "bio"
    organ = _organ(lb, state, host, core_path)
    try:
        organ.start()
        assert _until(lambda: _ticks(organ) >= 3), (tmp_path / "child.err").read_text()
        (seq,) = lb._SEQ.unpack_from(organ.register._map, 0)
        lb._SEQ.pack_into(organ.register._map, 0, seq | 1)  # as if the writer died mid-write
        time.sleep(0.2)
        frozen = _ticks(organ)
        time.sleep(0.3)
        assert _ticks(organ) == frozen and organ.alive()  # nothing is lived on what cannot be read
    finally:
        code = organ.stop(timeout=5)
    assert code == 0, (tmp_path / "child.err").read_text()
    assert lb.verify_biography(state)["records"] >= 3


@pytest.mark.parametrize("frozen_register", [False, True])
def test_the_child_dies_with_its_parent(lb, tmp_path, host, core_path, frozen_register):
    sys_root, proc_root = host
    script = (
        "import importlib.util, os, sys, time\n"
        f"spec = importlib.util.spec_from_file_location('placenta_live_body', {str(SOURCE)!r})\n"
        "lb = importlib.util.module_from_spec(spec); sys.modules[spec.name] = lb\n"
        "spec.loader.exec_module(lb)\n"
        f"organ = lb.LiveContinuousBodyOrgan({str(tmp_path / 'bio')!r}, sys_root={str(sys_root)!r},\n"
        f"    proc_root={str(proc_root)!r}, core_path={str(core_path)!r}, include_nvml=False, tick_s=0.02)\n"
        "organ.start()\n"
        "deadline = time.monotonic() + 20\n"
        "while time.monotonic() < deadline and not (organ.peek() or {}).get('ticks'):\n"
        "    time.sleep(0.01)\n"
        f"if {frozen_register!r}:\n"
        "    seq = lb._SEQ.unpack_from(organ.register._map, 0)[0]\n"
        "    lb._SEQ.pack_into(organ.register._map, 0, seq | 1)\n"
        "    time.sleep(0.2)\n"
        "print(organ.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", script], stdout=subprocess.PIPE, text=True
    )
    child = None
    try:
        child = int(parent.stdout.readline())
        assert not _gone(child)
        parent.kill()
        parent.wait(10)
        assert _until(lambda: _gone(child), patience=10.0)
    finally:
        parent.kill()
        parent.wait(10)
        parent.stdout.close()
        if child is not None and not _gone(child):
            os.kill(child, signal.SIGKILL)
            _until(lambda: _gone(child))
    assert lb.verify_biography(tmp_path / "bio")["records"] >= 1


def test_the_child_outlives_the_thread_that_started_it(lb, tmp_path, host, core_path):
    """The kernel's parent-death signal follows the spawning thread, not the process."""
    organ = _organ(lb, tmp_path / "bio", host, core_path)
    try:
        starter = threading.Thread(target=organ.start)
        starter.start()
        starter.join(20)
        assert _until(lambda: _ticks(organ) >= 3), (tmp_path / "child.err").read_text()
        seen = _ticks(organ)
        assert _until(lambda: _ticks(organ) >= seen + 10) and organ.alive()
    finally:
        assert organ.stop() == 0


def _descriptors():
    return {name: os.readlink(f"/proc/self/fd/{name}") for name in os.listdir("/proc/self/fd")
            if os.path.exists(f"/proc/self/fd/{name}")}  # fmt: skip


@pytest.mark.parametrize(
    "stage", ["truncate_1", "truncate_2", "map_1", "map_2", "stderr", "spawn", "spawn_interrupt"]
)
def test_a_start_that_fails_part_way_leaks_no_descriptor(
    lb, tmp_path, host, core_path, monkeypatch, stage
):
    organ = _organ(lb, tmp_path / "bio", host, core_path)
    before = _descriptors()
    error = OSError
    with monkeypatch.context() as patched:
        if stage.startswith(("truncate", "map")):
            target, name = (os, "ftruncate") if stage.startswith("truncate") else (lb.mmap, "mmap")
            real, calls = getattr(target, name), []

            def flaky(*args, **kwargs):
                calls.append(1)
                if len(calls) == int(stage[-1]):
                    raise OSError(errno.ENOMEM, "injected")
                return real(*args, **kwargs)

            patched.setattr(target, name, flaky)
        elif stage == "stderr":
            organ._stderr_path = tmp_path / "no_such_directory" / "child.err"
        else:
            error = KeyboardInterrupt if stage == "spawn_interrupt" else OSError

            def refuse(*args, **kwargs):
                raise error(errno.EAGAIN, "injected")

            patched.setattr(lb.subprocess, "Popen", refuse)
        with pytest.raises(error):
            organ.start()
    assert _descriptors() == before
    assert organ.pid is None and organ.register is None and organ.peek() is None
    assert organ.alive() is False and organ.stop() is None
    assert not (tmp_path / "bio").exists()
    try:  # and the same handle can still be started properly afterwards
        if stage == "stderr":
            organ._stderr_path = tmp_path / "child.err"
        organ.start()
        assert _until(lambda: _ticks(organ) >= 1), (tmp_path / "child.err").read_text()
    finally:
        assert organ.stop() == 0
    assert _descriptors() == before


FLAGS = (
    "MAEZ_CONTINUOUS_BODY_ENABLED",
    "MAEZ_CONTINUOUS_BODY_ENABLED_UNTIL",
    "MAEZ_CONTINUOUS_BODY_CONSENT_STATE",
)
FUTURE, PAST = "2999-01-01T00:00:00+00:00", "2001-01-01T00:00:00+00:00"


def _posture_env(monkeypatch, enabled=None, until=None, consent=None):
    for name, value in zip(FLAGS, (enabled, until, consent), strict=True):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)


@pytest.mark.parametrize(
    "enabled,until,consent,permitted,shown_consent,shown_until",
    [
        (None, None, None, False, "unapproved", None),  # the code default is off
        (None, FUTURE, "persistent_post_review", False, "unapproved", FUTURE),
        ("1", None, None, False, "unapproved", None),  # enabled alone opens nothing
        ("1", FUTURE, None, True, "timeboxed", FUTURE),
        (" On ", "2999-01-01T00:00:00Z", None, True, "timeboxed", FUTURE),
        ("true", FUTURE, "owner_approved_for_a_week", True, "owner_approved_for_a_week", FUTURE),
        ("yes", None, "persistent_post_review", True, "persistent_post_review", None),
        ("1", PAST, "persistent_post_review", True, "persistent_post_review", PAST),
        ("1", PAST, None, False, "unapproved", PAST),  # the timebox has run out
        ("1", PAST, "owner_approved_for_a_week", False, "unapproved", PAST),
        ("1", "2999-01-01T00:00:00", None, False, "unapproved", None),  # no zone: not an instant
        ("1", "2999-01-01T00:00:00+05:30", None, False, "unapproved", None),  # not UTC
        ("1", "soon", "owner_approved_for_a_week", False, "unapproved", None),
        ("1", "", None, False, "unapproved", None),
        ("0", FUTURE, "persistent_post_review", False, "unapproved", FUTURE),
        ("", FUTURE, None, False, "unapproved", FUTURE),
        ("2", FUTURE, None, False, "unapproved", FUTURE),
        ("enabled", FUTURE, None, False, "unapproved", FUTURE),
    ],
)
def test_activation_is_off_by_default_and_needs_a_live_timebox_or_a_recorded_review(
    lb, monkeypatch, enabled, until, consent, permitted, shown_consent, shown_until
):
    _posture_env(monkeypatch, enabled, until, consent)
    plastic = []
    monkeypatch.setattr(lb, "_plastic_active", lambda: plastic.append(1) or True)
    posture = lb.continuous_body_posture()
    assert posture == dict(
        permitted=permitted, consent_state=shown_consent, enabled_until=shown_until
    )
    assert lb.live_continuous_body_active() is permitted
    assert bool(plastic) is permitted  # the plastic body is not even asked while this is off
    monkeypatch.setattr(lb, "_plastic_active", lambda: False)
    assert lb.live_continuous_body_active() is False  # never without the plastic body
    if not permitted:
        assert lb.start_live_continuous_body() is None and lb._ORGAN is None


def test_the_timebox_is_strict_and_read_against_the_real_clock(lb, monkeypatch):
    from datetime import datetime, timedelta, timezone

    edge = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    _posture_env(monkeypatch, "1", edge.isoformat())
    second = timedelta(seconds=1)
    assert lb.continuous_body_posture(now=edge - second)["permitted"] is True
    assert lb.continuous_body_posture(now=edge)["permitted"] is False  # strictly before
    assert lb.continuous_body_posture(now=edge + second)["permitted"] is False
    _posture_env(monkeypatch, "1", (datetime.now(timezone.utc) + 5 * second).isoformat())
    assert lb.continuous_body_posture()["permitted"] is True
    _posture_env(monkeypatch, "1", (datetime.now(timezone.utc) - second).isoformat())
    assert lb.continuous_body_posture()["permitted"] is False


def test_live_singleton_is_gated_idempotent_reaps_and_ends_with_its_timebox(
    lb, tmp_path, host, core_path, monkeypatch
):
    sys_root, proc_root = host
    monkeypatch.setattr(lb, "_plastic_active", lambda: True)
    _posture_env(monkeypatch)
    assert lb.start_live_continuous_body(state_dir=tmp_path / "bio") is None
    assert lb.peek_live_continuous_body() is None
    assert lb.get_live_continuous_body_status() == {"running": False}
    assert not (tmp_path / "bio").exists()
    _posture_env(monkeypatch, "1", FUTURE)
    kw = dict(
        state_dir=tmp_path / "bio", sys_root=sys_root, proc_root=proc_root, core_path=core_path,
        include_nvml=False, tick_s=0.02,
    )  # fmt: skip
    pids = []
    try:
        organ = lb.start_live_continuous_body(**kw)
        assert organ is not None and lb.start_live_continuous_body(**kw) is organ
        assert lb._REGISTER is organ.register
        assert _until(lambda: lb.peek_live_continuous_body() is not None)
        assert lb.get_live_continuous_body_status()["pid"] == organ.pid
        pids.append(organ.pid)
        os.kill(organ.pid, signal.SIGKILL)
        assert _until(lambda: not organ.alive())
        # a dead organ is never silently respawned by the next cycle
        assert lb.start_live_continuous_body(**kw) is organ and organ.pid == pids[0]
        lb.stop_live_continuous_body()
        assert lb._ORGAN is None and lb._REGISTER is None and _gone(pids[0])

        second = lb.start_live_continuous_body(**kw)
        pids.append(second.pid)
        assert _until(lambda: (lb.peek_live_continuous_body() or {}).get("ticks", 0) > 0)
        _posture_env(monkeypatch, "1", PAST)  # the observation timebox runs out while it lives
        assert lb.peek_live_continuous_body() is None  # nothing more is shown from that moment
        assert second.alive()
        assert lb.start_live_continuous_body(**kw) is None  # and the next cycle ends it cleanly
        assert lb._ORGAN is None and lb._REGISTER is None and _gone(pids[1])
        assert second.status()["returncode"] == 0
    finally:
        lb.stop_live_continuous_body()
    assert lb.peek_live_continuous_body() is None
    lb.stop_live_continuous_body()
    assert lb.verify_biography(tmp_path / "bio")["records"] > 0


# ── manifest and the closed-vocabulary fact block ───────────────────────────


def test_manifest_is_a_valid_sensor_class_body_v1_document_in_quarantine(lb, tmp_path, monkeypatch):
    from core.body import contract

    def keys(value):
        if isinstance(value, dict):
            for key, inner in value.items():
                yield key
                yield from keys(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from keys(inner)

    def build(**kw):
        manifest = lb.build_continuous_body_manifest(state_dir=tmp_path / "bio", **kw)
        assert contract.validate_manifest(manifest) == []
        assert not set(keys(manifest)) & contract.FORBIDDEN_FIELDS
        assert set(manifest["quarantine"]) == set(contract._QUARANTINE_FIELDS)
        return manifest, manifest["quarantine"], manifest["capabilities"][0]

    monkeypatch.setattr(lb, "_plastic_active", lambda: True)
    _posture_env(monkeypatch)
    manifest, quarantine, capability = build()  # the code default: off, unapproved
    assert [c["class"] for c in manifest["capabilities"]] == ["sensor"]
    assert manifest["actions"] == [] and manifest["identity"]["adapter_kind"] == "host"
    assert manifest["connection"]["transport"] == "in_process"
    assert quarantine["consent_state"] == "unapproved" and quarantine["enabled_until"] is None
    assert quarantine["dyadic_only"] is True and quarantine["rollback_path"]
    assert all(flag in quarantine["pause_path"] for flag in FLAGS[:1])
    assert manifest["sensors"][0]["state"] == "unavailable"
    assert capability["wired_locally"] is False and capability["live_path"] is False
    assert "cal_bias" in manifest["results"]["fields"]

    _posture_env(monkeypatch, "1", FUTURE, "owner_approved_for_a_week")
    _, quarantine, capability = build(status={"running": True, "pid": 1})
    assert quarantine["consent_state"] == "owner_approved_for_a_week"
    assert quarantine["enabled_until"] == FUTURE
    assert capability["wired_locally"] is True and capability["live_path"] is True

    _posture_env(monkeypatch, "1", None, "persistent_post_review")
    _, quarantine, capability = build()
    assert quarantine["consent_state"] == "persistent_post_review"
    assert quarantine["enabled_until"] is None and capability["live_path"] is True
    assert capability["wired_locally"] is False  # permitted, but no organ is running

    _posture_env(monkeypatch, "1", PAST, "owner_approved_for_a_week")  # consent has run out
    _, quarantine, capability = build(status={"running": True, "pid": 1})
    assert quarantine["consent_state"] == "unapproved" and quarantine["enabled_until"] == PAST
    assert capability["live_path"] is False

    _posture_env(monkeypatch, "1", FUTURE)
    monkeypatch.setattr(lb, "_plastic_active", lambda: (_ for _ in ()).throw(ImportError("x")))
    _, quarantine, capability = build()
    assert capability["live_path"] is False and quarantine["consent_state"] == "timeboxed"
    source = SOURCE.read_text()
    assert "owner_approved" not in source and "CONSENT_STATE =" not in source


SNAP = dict(
    published_mono_ns=9_000_000_000, ticks=86400, regime=2, channels=256, arrived=17,
    coverage=0.06640625, coupling=0.31, self_effect=0.0123456789, coupled_excess=-0.5,
    uncoupled_excess=2.25, innovation=1.5, uncertainty=0.75, cal_bias=-0.9,
    coupled_supported=True, uncoupled_supported=True, alive=True,
)  # fmt: skip


def test_fact_block_is_exactly_the_closed_vocabulary(lb):
    text = lb.format_continuous_body_facts(SNAP, now_ns=10_500_000_000)
    assert text == (
        "CONTINUOUS BODY ticks=86400 regime=2 elapsed_since_last_s=1.5\n"
        " channels=256 arrived=17 coverage=0.066406\n"
        " coupling=0.31 self_effect=0.012346 coupled_excess=-0.5 uncoupled_excess=2.25\n"
        " innovation=1.5 uncertainty=0.75 cal_bias=-0.9"
    )
    live = lb.format_continuous_body_facts(dict(SNAP, published_mono_ns=time.monotonic_ns()))
    assert live.startswith("CONTINUOUS BODY ticks=86400 regime=2 elapsed_since_last_s=")


def test_unknown_stays_unknown_and_nothing_else_is_ever_said(lb):
    nan = float("nan")
    text = lb.format_continuous_body_facts(
        dict(
            SNAP,
            coupling=nan,
            innovation=float("inf"),
            coupled_supported=False,
            uncoupled_supported=False,
        ),
        now_ns=10_500_000_000,
    )
    assert (
        "coupling=unknown self_effect=unknown coupled_excess=unknown uncoupled_excess=unknown"
        in text
    )
    assert "innovation=unknown uncertainty=0.75" in text
    words = {token.split("=")[0] for token in text.split()}
    assert words == {
        "CONTINUOUS", "BODY", "ticks", "regime", "elapsed_since_last_s", "channels", "arrived",
        "coverage", "coupling", "self_effect", "coupled_excess", "uncoupled_excess", "innovation",
        "uncertainty", "cal_bias",
    }  # fmt: skip
    for extreme in (1e-12, 1e12, -1e12, 0.0):
        huge = lb.format_continuous_body_facts(
            dict(
                SNAP,
                **dict.fromkeys(("coupling", "coupled_excess", "cal_bias", "innovation"), extreme),
            ),
            now_ns=10_500_000_000,
        )
        assert {token.split("=")[0] for token in huge.split()} == words


def test_fact_block_is_empty_when_absent_dead_malformed_or_too_long(lb):
    full = lb.format_continuous_body_facts(SNAP, now_ns=10_500_000_000)
    assert lb.format_continuous_body_facts(None) == ""
    assert lb.format_continuous_body_facts(dict(SNAP, alive=False)) == ""
    assert lb.format_continuous_body_facts({"alive": True, "ticks": "many"}) == ""
    assert (
        lb.format_continuous_body_facts(SNAP, max_chars=len(full) - 1, now_ns=10_500_000_000) == ""
    )
    assert lb.format_continuous_body_facts(SNAP, max_chars=len(full), now_ns=10_500_000_000) == full
    assert lb.format_continuous_body_facts(SNAP, max_chars=-5) == ""


# ── source guards ───────────────────────────────────────────────────────────


def test_module_is_a_torch_free_leaf_with_every_literal_audited(lb):
    from tests.test_living_tissue_body_stream import _literal_violations

    tree = ast.parse(SOURCE.read_text())
    assert _literal_violations(tree, lb.CONSTANT_AUDIT) == []
    top = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            top.add((node.module or "").split(".")[0])
    assert "torch" not in top and "core" not in top
    assert top - set(sys.stdlib_module_names) - {"__future__"} == {"numpy"}
    assert "torch" not in SOURCE.read_text().replace("torch-free", "")
    assert (lb.SLOT_MODEL, lb.SLOT_ACTION, lb.SLOT_WORKSHOP) == (0, 1, 2)
    assert lb.DEFAULT_TICK_S == 1.0 and lb.SEGMENT_RECORDS == 3600
    assert lb.CHECKPOINT_RECORDS == 1800 and 300 not in lb.CONSTANT_AUDIT
    assert "CHECKPOINT_RECORDS" in lb.CONSTANT_AUDIT[1800]


# ── Round-3 regression guards (length corruption, child expiry, RLock, boot exposure) ──


@pytest.mark.parametrize(
    "target",
    [
        "final_record",
        "middle_record",
        "final_transition",
        "forged_header_crc_wrong_size",
        "unauthenticated_trailing_garbage",
    ],
)
def test_a_corrupted_frame_length_byte_fails_closed_instead_of_truncating_history(
    lb, Core, tmp_path, target
):
    state = tmp_path / "bio"
    life = _life(lb, Core, state, segment_records=20)
    for _ in range(3):
        life.tick()
    life.close(checkpoint=False)
    if target == "final_transition":
        _life(lb, Core, state, stream=FakeStream(n=7, digest="b" * 64), segment_records=20).close(
            checkpoint=False
        )
    raw = state / "seg_000000.bin"
    data = bytearray(raw.read_bytes())
    offsets = []
    pos = lb._SEG.size
    while pos < len(data):
        offsets.append(pos)
        size, _, _ = lb._FRAME.unpack_from(data, pos)
        pos += lb._FRAME.size + size + lb._DIGEST
    if target == "unauthenticated_trailing_garbage":
        data.extend(struct.pack("<III", 100, 0, 0) + b"x" * 10)
    elif target == "forged_header_crc_wrong_size":
        at = offsets[-1]
        size, body_crc, _ = lb._FRAME.unpack_from(data, at)
        bad_size = size + 1024
        prior_head = bytes(data[at - lb._DIGEST : at])
        forged_head_crc = zlib.crc32(prior_head + lb._FRAME_HEAD.pack(bad_size, body_crc))
        data[at : at + lb._FRAME.size] = lb._FRAME.pack(bad_size, body_crc, forged_head_crc)
    else:
        at = offsets[1] if target == "middle_record" else offsets[-1]
        data[at + 1] ^= 0x04  # inflate the 4-byte declared frame size in-place
    raw.write_bytes(bytes(data))
    before = _files(state)
    stream = FakeStream(n=7, digest="b" * 64) if target == "final_transition" else FakeStream()
    with pytest.raises(lb.BiographyError):
        _life(lb, Core, state, stream=stream, segment_records=20)
    assert _files(state) == before and not [p for p in state.iterdir() if ".torn" in p.name]
    with pytest.raises(lb.BiographyError):
        lb.verify_biography(state)


@pytest.mark.parametrize(
    "bad_iso",
    ["2999-01-01X00:00:00Z", "2999-01-01 00:00:00Z", "2999-01-01T00:00:00+00:01"],
)
def test_malformed_iso_separator_or_offset_is_rejected_by_posture(lb, monkeypatch, bad_iso):
    _posture_env(monkeypatch, "1", bad_iso)
    assert lb.continuous_body_posture() == dict(
        permitted=False, consent_state="unapproved", enabled_until=None
    )


def test_child_stops_recording_on_its_own_when_observation_timebox_expires(
    lb, tmp_path, host, core_path, monkeypatch
):
    from datetime import datetime, timedelta, timezone

    sys_root, proc_root = host
    monkeypatch.setattr(lb, "_plastic_active", lambda: True)
    deadline = datetime.now(timezone.utc) + timedelta(milliseconds=450)
    _posture_env(monkeypatch, "1", deadline.isoformat())
    state = tmp_path / "bio"
    try:
        organ = lb.start_live_continuous_body(
            state_dir=state,
            sys_root=sys_root,
            proc_root=proc_root,
            core_path=core_path,
            include_nvml=False,
            tick_s=0.02,
            stderr_path=tmp_path / "child.err",
        )
        assert organ is not None
        assert _until(lambda: _ticks(organ) >= 1), (tmp_path / "child.err").read_text()
        # Do NOT call start_live_continuous_body() again — the child must stop itself!
        assert _until(lambda: not organ.alive(), patience=5.0), (tmp_path / "child.err").read_text()
        assert organ.status()["returncode"] == 0
        # Wait past expiry and verify no further ticks appear
        before = lb.verify_biography(state)["records"]
        time.sleep(0.25)
        after = lb.verify_biography(state)["records"]
        assert after == before and before >= 1
        records = [e for e in lb.read_biography(state) if isinstance(e, lb.Record)]
        assert all(r.wall_ts <= deadline.timestamp() + 0.05 for r in records)
    finally:
        lb.stop_live_continuous_body()


def test_reentrant_hook_cannot_deadlock_while_lock_is_already_held_on_same_thread(lb, register):
    reg, _ = register
    done = threading.Event()

    def worker():
        with lb._REGISTER_LOCK:  # simulates re-entry before/after drain flag on same thread
            with lb.activity_span(lb.SLOT_MODEL):
                lb.set_slot_active_count(lb.SLOT_WORKSHOP, 1)
        done.set()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert done.wait(5.0), "re-entrant hook deadlocked when same thread already held _REGISTER_LOCK"
    thread.join(5.0)
    assert reg.inflight() == [0, 0, 1] and not lb._REGISTER_LOCK.locked()
    lb.set_slot_active_count(lb.SLOT_WORKSHOP, 0)
    assert reg.inflight() == [0, 0, 0]


def test_early_activity_during_child_startup_is_captured_on_first_tick(
    lb, tmp_path, host, core_path, monkeypatch
):
    state = tmp_path / "bio"
    first = _organ(lb, state, host, core_path, tick_s=0.05)
    try:
        first.start()
        assert _until(lambda: _ticks(first) >= 2), (tmp_path / "child.err").read_text()
    finally:
        assert first.stop() == 0
    prior_records = lb.verify_biography(state)["records"]

    second = _organ(lb, state, host, core_path, tick_s=0.05)
    try:
        second.start()
        # Immediately exercise SLOT_MODEL while the child is still booting/replaying!
        monkeypatch.setattr(lb, "_REGISTER", second.register)
        with lb.activity_span(lb.SLOT_MODEL):
            time.sleep(0.05)
        monkeypatch.setattr(lb, "_REGISTER", None)
        assert _until(lambda: _ticks(second) > prior_records), (tmp_path / "child.err").read_text()
    finally:
        assert second.stop() == 0
    records = [e for e in lb.read_biography(state) if isinstance(e, lb.Record)]
    resumed = records[prior_records]
    recorded_active_s = float(np.sum(resumed.action_u)) * resumed.dt
    assert recorded_active_s >= 0.035, (resumed.action_u, resumed.dt, recorded_active_s)


# ── Round-4 regression guards (deadline override, late transition, stranded drain, newborn exposure)


@pytest.mark.parametrize("override", [None, FUTURE])
def test_start_live_continuous_body_cannot_bypass_authorized_deadline(
    lb, tmp_path, host, core_path, monkeypatch, override
):
    from datetime import datetime, timedelta, timezone

    sys_root, proc_root = host
    monkeypatch.setattr(lb, "_plastic_active", lambda: True)
    deadline = datetime.now(timezone.utc) + timedelta(milliseconds=450)
    _posture_env(monkeypatch, "1", deadline.isoformat())
    state = tmp_path / "bio"
    try:
        organ = lb.start_live_continuous_body(
            state_dir=state,
            sys_root=sys_root,
            proc_root=proc_root,
            core_path=core_path,
            include_nvml=False,
            tick_s=0.02,
            stderr_path=tmp_path / "child.err",
            enabled_until=override,
        )
        assert organ is not None
        assert _until(lambda: _ticks(organ) >= 1), (tmp_path / "child.err").read_text()
        assert _until(lambda: not organ.alive(), patience=5.0), (tmp_path / "child.err").read_text()
        assert organ.status()["returncode"] == 0
        records = [e for e in lb.read_biography(state) if isinstance(e, lb.Record)]
        assert records and all(r.wall_ts < deadline.timestamp() for r in records)
    finally:
        lb.stop_live_continuous_body()


@pytest.mark.parametrize("when", ["before_startup", "right_before_transition"])
def test_expired_deadline_during_startup_blocks_late_transition(lb, Core, tmp_path, when):
    state = tmp_path / "bio"
    wall = Clock(1_700_000_000.0)
    life = _life(lb, Core, state, wall=wall)
    for _ in range(2):
        wall.t += 1.0
        life.tick()
    life.close()
    before = _files(state)
    deadline = 1_700_000_010.0
    calls = [0]

    def advancing_wall():
        calls[0] += 1
        if when == "before_startup":
            return deadline + 0.05
        # First call (pre-recover) is still in window; second call (pre-transition) crosses deadline
        return deadline - 0.01 if calls[0] == 1 else deadline + 0.05

    with pytest.raises(lb._DeadlineExpired):
        lb.ContinuousLife(
            state,
            Core,
            FakeStream(n=7, digest="b" * 64),
            wall=advancing_wall,
            segment_records=4,
            checkpoint_records=20,
            deadline_wall=deadline,
        )
    assert _files(state) == before
    assert lb.verify_biography(state)["regimes"] == 0


def test_reentrant_release_after_drain_loop_is_not_stranded(lb, register, monkeypatch):
    from collections import deque

    reg, _ = register
    injected = [False]

    class InjectOnEmpty:
        def __init__(self):
            self._q = deque()

        def append(self, item):
            self._q.append(item)

        def popleft(self):
            return self._q.popleft()

        def __len__(self):
            return len(self._q)

        def __bool__(self):
            nonempty = bool(self._q)
            if not nonempty and not injected[0] and lb._DRAINING:
                injected[0] = True
                lb._touch(reg, lb.ActivityRegister.mark, lb.SLOT_MODEL, 0)
            return nonempty

    queue = InjectOnEmpty()
    monkeypatch.setattr(lb, "_PENDING", queue)
    lb._touch(reg, lb.ActivityRegister.mark, lb.SLOT_MODEL, 1)
    assert injected[0] is True
    assert len(queue) == 0
    assert reg.inflight() == [0, 0, 0] and not lb._REGISTER_LOCK.locked()


def test_newborn_early_activity_during_child_startup_is_not_undercounted(
    lb, Core, tmp_path, host, core_path, monkeypatch
):
    # Deterministic check: 40 ms active inside 150 ms startup span with 50 ms stream dt
    det_state = tmp_path / "det"
    now = Clock(1_000_000_000)
    wall = Clock(1_700_000_000.0)
    monkeypatch.setattr(lb, "_mono_ns", lambda: int(now.t))
    reg = lb.ActivityRegister.create()
    try:
        born_ns = int(now.t)
        monkeypatch.setattr(lb, "_REGISTER", reg)
        now.t += 10_000_000
        with lb.activity_span(lb.SLOT_MODEL):
            now.t += 40_000_000
        monkeypatch.setattr(lb, "_REGISTER", None)
        now.t += 50_000_000  # child boots at +100 ms
        life = lb.ContinuousLife(
            det_state,
            Core,
            FakeStream(dt=0.05),
            register=reg,
            wall=wall,
            segment_records=10,
            checkpoint_records=20,
            started_ns=born_ns,
        )
        now.t += 50_000_000  # first tick at +150 ms
        wall.t += 0.15
        assert life.tick() is True
        life.close()
    finally:
        reg.close()
    rec = list(lb.read_biography(det_state))[0]
    assert rec.dt == pytest.approx(0.15)
    assert float(np.sum(rec.action_u)) * rec.dt == pytest.approx(0.04, rel=1e-6)

    # Real newborn child process check
    monkeypatch.undo()
    live_state = tmp_path / "live"
    organ = _organ(lb, live_state, host, core_path, tick_s=0.05)
    try:
        organ.start()
        monkeypatch.setattr(lb, "_REGISTER", organ.register)
        with lb.activity_span(lb.SLOT_MODEL):
            time.sleep(0.045)
        monkeypatch.setattr(lb, "_REGISTER", None)
        assert _until(lambda: _ticks(organ) >= 1), (tmp_path / "child.err").read_text()
    finally:
        assert organ.stop() == 0
    first_rec = [e for e in lb.read_biography(live_state) if isinstance(e, lb.Record)][0]
    recorded_active_s = float(np.sum(first_rec.action_u)) * first_rec.dt
    assert recorded_active_s >= 0.038, (first_rec.action_u, first_rec.dt, recorded_active_s)


def test_expired_child_exits_cleanly_before_sensor_discovery(lb, tmp_path, core_path):
    touched = tmp_path / "sensor_touched"
    fake_stream = tmp_path / "poison_stream.py"
    fake_stream.write_text(
        f"from pathlib import Path\n"
        f"class BodyStream:\n"
        f"    def __init__(self, **kw):\n"
        f"        Path({str(touched)!r}).write_text('read')\n"
        f"        raise RuntimeError('sensor discovery ran after expiry')\n"
    )
    state = tmp_path / "bio"
    organ = lb.LiveContinuousBodyOrgan(
        state,
        tick_s=0.05,
        sys_root=tmp_path / "missing_sys",
        proc_root=tmp_path / "missing_proc",
        include_nvml=False,
        core_path=core_path,
        stream_path=fake_stream,
        stderr_path=tmp_path / "child.err",
        enabled_until=PAST,
    )
    try:
        organ.start()
        assert _until(lambda: not organ.alive(), patience=5.0), (tmp_path / "child.err").read_text()
        assert organ.status()["returncode"] == 0, (tmp_path / "child.err").read_text()
    finally:
        organ.stop()
    assert not touched.exists()
    assert not state.exists()


# Step 5A. No live paths or driver calls.
@pytest.mark.parametrize(
    "damage", ["index", "key", "anchor", "schema", "n_channels", "row", "name"]
)
def test_saved_ledger_rejects_tampering_before_recovery(bs, lb, Core, tmp_path, host, damage):
    state = tmp_path / "state"
    stream = bs.BodyStream(sys_root=host[0], proc_root=host[1])
    digest = stream.ledger_digest()
    assert lb.read_ledger(state, digest) is None
    life = _life(lb, Core, state, stream=stream)
    life.tick()
    life.close()
    p = state / "ledgers" / f"{digest}.json"
    assert stat.S_IMODE(p.stat().st_mode) == 0o444
    doc = lb.read_ledger(state, digest)
    assert doc["channels"] == stream.ledger_entries()
    if damage in ("schema", "n_channels"):
        doc[damage] = 0
    elif damage == "name":
        doc["channels"][-1]["hwmon_name"] = "pretender"
    else:
        doc["channels"][0][damage] = 999 if damage == "index" else "damaged"
    p.chmod(0o600)
    p.write_text(json.dumps(doc))
    before = p.read_bytes(), _files(state)
    with pytest.raises(lb.BiographyError):
        lb.read_ledger(state, digest)
    with pytest.raises(lb.BiographyError):
        _life(lb, Core, state, stream=stream)
    assert (p.read_bytes(), _files(state)) == before


def test_driver_indices_are_pinned_without_name_matching(bs, host):
    def start(fake, **kw):
        return bs.BodyStream(
            sys_root=host[0],
            proc_root=host[1],
            include_nvml=True,
            nvml_library=fake,
            clock=Clock(),
            **kw,
        )

    stream = start(FakeNvml())
    pinned = start(
        FakeNvml(devices=1, supported={3: (1, 13), 99: (1, 5)}),
        pinned_ledger=stream.ledger_entries(),
    )
    try:
        assert pinned.unfelt_channels == 1
        for _ in range(len(pinned.files()) + 1):
            values, _ = pinned.sample()
        for i, ch in _nvml_channels(pinned):
            if ch.key == "nvml/0\0" + "3":
                assert values[i] == 13
            else:
                assert np.isnan(values[i])
    finally:
        stream.close()
        pinned.close()


def test_trajectory_wrap_as_of_and_leaf_byte_identity(lb, tmp_path):
    cls = _load("pinned_core", PLASTIC / "placenta_lifelong_core.py").LifelongBodyCore
    xp = _load("capture_leaf", PLASTIC / "placenta_experience.py")
    state = tmp_path / "state"
    ring = lb.TrajectoryRing.create(capacity=9)
    life = _life(lb, cls, state, trajectory=ring, segment_records=120)
    try:
        reference = cls.from_state_bytes(life.core.state_bytes())
        wanted = {}
        for i in range(249):
            y = np.arange(5, dtype=float) * (i + 1) + 0.125
            y[(i + 1) % 5] = np.nan
            u = np.zeros(lb.N_SLOTS)
            capture = xp.capture_pre_observation(reference, u, 0.5, y)
            reference.observe(u, 0.5, y)
            wanted[i] = (capture, reference.action_weights.copy())
            assert life.tick()
        assert life.core.state_bytes() == reference.state_bytes()
        v = ring.read(as_of_seq=244, max_rows=3)
        np.testing.assert_array_equal(v["seqs"], [242, 243, 244])
        assert v["as_of_seq"] == 244 and v["ledger_digest"] == life.digest
        for j, key in enumerate(("r", "g", "mask", "pre_coupling")):
            np.testing.assert_equal(v[key], [wanted[i][0][j] for i in v["seqs"]])
        np.testing.assert_equal(v["action_weights"], wanted[244][1])
        assert v["action_weights"].dtype == np.float64
        assert v["rows"][-1]["ticks"] == 245 and v["rows"][-1]["dt"] == 0.5
        assert ring.read(as_of_seq=239) is None
        v["r"][:] = 42
        assert not np.any(ring.read()["r"] == 42)
        lb._SEQ.pack_into(ring._map, 0, 1)
        assert ring.read() is None
    finally:
        life.close()
        ring.close()


def test_live_ring_parent_readonly_and_reopen_original_device(lb, host, tmp_path, monkeypatch):
    state = tmp_path / "state"
    sysroot, proc = host
    obj = sysroot / "class/hwmon/hwmon0"
    phys = sysroot / "devices/x/hwmon0"
    phys.parent.mkdir(parents=True)
    obj.rename(phys)
    obj.symlink_to(phys)
    (proc / "diskstats").write_text("loop11 21\n")

    def start():
        organ = _organ(lb, state, host, PLASTIC / "placenta_lifelong_core.py", tick_s=0.005)
        monkeypatch.setattr(lb, "_ORGAN", organ)
        return organ.start()

    _posture_env(monkeypatch, "1", FUTURE)

    def read_cut(**kwargs):
        # The writer can hold an odd sequence even after publishing the board.
        # A busy lock-free peek must fail fast. Retry only an unavailable cut.
        result = None

        def available():
            nonlocal result
            result = lb.peek_live_trajectory(**kwargs)
            return result is not None

        assert _until(available)
        return result

    organ = start()
    try:
        assert _until(lambda: _ticks(organ) >= 10)
        first = read_cut(max_rows=2)
        assert first["alive"] and len(first["rows"]) == 2
        assert set(first) == set(
            "alive as_of_seq n_channels n_actions unfelt_channels ledger_digest state_dir action_weights rows r g mask pre_coupling seqs wall_ts".split()
        )
        assert set(first["rows"][0]) == set(lb.SNAPSHOT_FIELDS) | {
            "seq",
            "wall_ts",
            "dt",
            "action_exposure",
            "action_u",
        }
        with pytest.raises(TypeError):
            organ._trajectory._map[0] = 0
    finally:
        assert organ.stop() == 0
    saved = state / "ledgers" / (first["ledger_digest"] + ".json")
    image = saved.read_bytes()
    entries = json.loads(image)["channels"]
    obj.unlink()
    phys = phys.rename(phys.with_name("hwmon4"))
    (obj.parent / phys.name).symlink_to(phys)
    (phys / "temp1_input").write_text("1234")
    (proc / "diskstats").write_text("loop999 99\n")
    before = lb.verify_biography(state)["records"]
    organ = start()
    try:
        assert _until(lambda: _ticks(organ) >= before + 9)
        view = read_cut(as_of_seq=before + 6)
        assert view["unfelt_channels"] == 1 and view["as_of_seq"] == before + 6
        assert view["ledger_digest"] == first["ledger_digest"]
        _posture_env(monkeypatch)
        assert lb.peek_live_trajectory() is None
    finally:
        assert organ.stop() == 0
    assert lb.verify_biography(state)["regimes"] == 0
    resumed = list(lb.read_biography(state))[before:]
    physical = next(e["index"] for e in entries if "temp1_input" in e["key"])
    vanished = next(e["index"] for e in entries if e["row"] == "loop11")
    # Duty scheduling can skip files. Require real arrivals and check every one.
    readings = [r.values[physical] for r in resumed if np.isfinite(r.values[physical])]
    assert readings and set(readings) == {1234}
    assert all(np.isnan(r.values[vanished]) for r in resumed)
    assert saved.read_bytes() == image
    _flip(saved, 1)
    before = _files(state)
    organ = start()
    try:
        assert _until(lambda: not organ.alive())
    finally:
        assert organ.stop() == lb.EXIT_BIOGRAPHY
    assert _files(state) == before


def test_window_selects_only_overlapping_sealed_segments(lb, Core, tmp_path, monkeypatch):
    clock = Clock(100)
    life = _life(lb, Core, tmp_path, wall=clock)
    for _ in range(14):
        clock.t += 1
        assert life.tick()
    life.close()
    loaded = []
    real = lb._load_segment

    def track(entry, **kw):
        loaded.append(next(iter(entry.values())).name)
        return real(entry, **kw)

    monkeypatch.setattr(lb, "_load_segment", track)
    out = lb.read_biography_window(
        tmp_path, start_seq=4, end_seq=7, start_wall=106, end_wall=108, max_records=2
    )
    assert loaded == ["seg_000001.bin.zlib"]
    assert out["total_records"] == 14 and out["truncated"] and out["regimes"] == 0
    assert [x.seq for x in out["records"]] == [6, 7]
    assert set(out["longest_gaps"][0]) == {"seq", "wall_ts", "dt_s", "regime"}
    assert out["transitions"] == []
    _flip(tmp_path / "seg_000001.bin.zlib", 80)
    with pytest.raises(lb.BiographyError):
        lb.read_biography_window(tmp_path, start_seq=5, end_seq=6)


def test_window_counts_ticks_and_transitions_across_shape_change(lb, Core, tmp_path):
    life = _life(lb, Core, tmp_path, segment_records=2)
    life.tick()
    life.close()
    life = _life(lb, Core, tmp_path, stream=FakeStream(n=8, digest="e" * 64), segment_records=2)
    for _ in range(4):
        life.tick()
    life.close()
    result = lb.read_biography_window(tmp_path, start_seq=1, end_seq=3)
    assert result["total_records"] == 5 and result["regimes"] == 1
    assert [t.seq for t in result["transitions"]] == [1]
    assert [r.seq for r in result["records"]] == [2, 3]
    assert len(result["records"][0].values) == 8


@pytest.mark.parametrize("n", [1, 7, 256])
def test_dense_ring_keeps_exact_vectors_and_refuses_unknown_future(lb, n):
    rng = np.random.default_rng(1)
    ring = lb.TrajectoryRing.create(capacity=4)
    pre = rng.random(n)
    try:
        for j in range(9):
            mask = rng.random(n) > 0.1
            r, g = rng.normal(size=(2, n)).astype("f4")
            r[~mask] = g[~mask] = np.nan
            r[0] = np.nan
            g[-1] = 0 if mask[-1] else np.nan
            after = rng.random(n)
            snap = {k: 0 for k in lb.SNAPSHOT_FIELDS}
            snap.update(ticks=j + 1, channels=n)
            ring.append(
                j,
                1.0,
                1.0,
                np.zeros(3),
                j,
                snap,
                (r, g, mask, pre.astype("f4")),
                pre,
                after,
                "b" * 64,
                1,
            )
            view = ring.read(max_rows=1)
            for k, expected in (
                ("r", r),
                ("g", g),
                ("mask", mask),
                ("pre_coupling", pre.astype("f4")),
            ):
                np.testing.assert_equal(view[k][0], expected)
            np.testing.assert_equal(view["action_weights"], after)
            pre = after
        assert ring.read(as_of_seq=9) is None
    finally:
        ring.close()


def test_deliberate_transition_is_the_next_pin_and_replay_matches(lb, bs, host, tmp_path):
    cls = _load("step5_core", PLASTIC / "placenta_lifelong_core.py").LifelongBodyCore
    root = tmp_path / "state"

    def stream():
        return bs.BodyStream(sys_root=host[0], proc_root=host[1])

    a = _life(lb, cls, root, stream=stream())
    a.tick()
    a.close()
    (host[1] / "diskstats").write_text("loop7 88\n")
    b = _life(lb, cls, root, stream=stream(), deliberate_transition=True)
    assert b.regime == 1
    b.tick()
    b.close()
    doc = lb.read_ledger(root, b.digest)
    assert doc and doc["n_channels"] == b.stream.n
    assert lb._startup_ledger(root) == doc["channels"]
    (host[1] / "diskstats").unlink()
    c = _life(lb, cls, root, stream=stream())
    try:
        assert c.regime == 1 and c.digest == b.digest
        assert c.core.state_bytes() == b.core.state_bytes()
    finally:
        c.close()


def test_repin_the_one_remaining_hwmon_sibling_by_name(bs, host):
    sysroot, procroot = host
    group = sysroot / "class/hwmon"
    for j in range(2):
        path = group / f"hwmon{j}"
        path.mkdir(exist_ok=True)
        (path / "name").write_text(f"id{j}")
        (path / "x_input").write_text(str(j + 1))
    original = bs.BodyStream(sys_root=sysroot, proc_root=procroot)
    entries = original.ledger_entries()
    (group / "hwmon0" / "x_input").unlink()
    reopened = bs.BodyStream(
        sys_root=sysroot, proc_root=procroot, pinned_ledger=entries, clock=Clock()
    )
    for _ in reopened.files():
        y, _ = reopened.sample()
    np.testing.assert_equal(
        [y[e["index"]] for e in entries if e["path"].endswith("x_input")], [np.nan, 2]
    )


def test_life_look_max_records_one_still_knows_the_longest_earlier_gaps(lb, Core, tmp_path):
    life = _life(lb, Core, tmp_path, segment_records=3)
    for dt in [1.0, 50.0, 1.0, 1.0, 20.0, 2.0, 1.0, 3.0, 4.0, 1.0, 90.0]:
        life.stream.dt = dt
        assert life.tick()
    life.close()
    result = lb.read_biography_window(tmp_path, end_seq=9, max_records=1)
    assert [e.seq for e in result["records"]] == [9]
    assert [x["seq"] for x in result["longest_gaps"]][:2] == [1, 4]
    assert all(x["seq"] <= 9 for x in result["longest_gaps"])


def test_actual_refit_and_pin_do_not_reassign_coupling(lb, bs, host, tmp_path, monkeypatch):
    cls = _load("step5_trained", PLASTIC / "placenta_lifelong_core.py").LifelongBodyCore
    clock = Clock()
    sysroot, procroot = host
    d = sysroot / "class/hwmon/hwmon0"
    physical = sysroot / "devices/x/hwmon/hwmon0"
    physical.parent.mkdir(parents=True)
    d.rename(physical)
    d.symlink_to(physical)
    disk = procroot / "diskstats"
    disk.write_text("loop3 1\n")
    state = tmp_path / "state"

    def reopen():
        return _life(
            lb,
            cls,
            state,
            stream=bs.BodyStream(sys_root=sysroot, proc_root=procroot, clock=clock),
            segment_records=120,
        )

    life = reopen()
    u = np.zeros(lb.N_SLOTS)
    monkeypatch.setattr(lb, "exposure", lambda *args: u)
    for j in range(260):
        clock.t += 1
        u[0] = float(j % 2)
        (physical / "temp1_input").write_text(str(j % 2 + 1))
        assert life.tick()
    before = life.core.action_weights
    assert before.max() > 0.5
    original = life.core.state_bytes()
    life.close(checkpoint=False)
    d.unlink()
    physical = physical.rename(physical.with_name("hwmon9"))
    (d.parent / physical.name).symlink_to(physical)
    disk.unlink()
    again = reopen()
    try:
        assert life.digest == again.digest and again.regime == 0
        np.testing.assert_array_equal(before, again.core.action_weights)
        assert again.core.state_bytes() == original
    finally:
        again.close()


def test_window_refuses_trailing_sealed_garbage_and_wrong_seek_metadata(lb, Core, tmp_path):
    life = _life(lb, Core, tmp_path)
    for _ in range(6):
        life.tick()
    life.close()
    p = tmp_path / "seg_000000.bin.zlib"
    raw = p.read_bytes()
    p.chmod(0o600)
    p.write_bytes(raw + b"corrupt")
    with pytest.raises(lb.BiographyError):
        lb.read_biography_window(tmp_path, end_seq=0)
    p.write_bytes(raw)
    _flip(tmp_path / "windows/000000.json", 3)
    with pytest.raises(lb.BiographyError):
        lb.read_biography_window(tmp_path, end_seq=3)


def test_verified_startup_backfills_legacy_indexes_and_missing_matching_ledger(
    lb, bs, Core, tmp_path, host
):
    root = tmp_path / "state"

    def stream():
        return bs.BodyStream(sys_root=host[0], proc_root=host[1])

    life = _life(lb, Core, root, stream=stream())
    for _ in range(6):
        life.tick()
    life.close()
    path = root / "ledgers" / f"{life.digest}.json"
    path.unlink()
    index = root / "windows/000000.json"
    index.unlink()
    original = _files(root)
    again = _life(lb, Core, root, stream=stream())
    again.close(checkpoint=False)
    assert _files(root) == original
    assert lb.read_ledger(root, life.digest)["channels"] == life.stream.ledger_entries()
    assert lb.read_biography_window(root, end_seq=0)["records"][0].seq == 0
    assert index.is_file()


# Step 5A review. The learner and the journal remain authoritative even if the
# optional reader, a delayed writer, or a derived index misbehaves.
def test_summary_only_trajectory_uses_same_frozen_cut_without_decoding(lb, tmp_path, monkeypatch):
    from types import SimpleNamespace

    ring = lb.TrajectoryRing.create(capacity=5)
    reader = lb.TrajectoryRing.attach(os.dup(ring.fd))
    _posture_env(monkeypatch, "1", FUTURE)
    organ = SimpleNamespace(state_dir=tmp_path, alive=lambda: True, _trajectory=reader)
    monkeypatch.setattr(lb, "_ORGAN", organ)
    try:
        n = 256
        v = np.ones(n, np.float32)
        before = np.zeros(n)
        for j in range(10):
            snap = {k: 0 for k in lb.SNAPSHOT_FIELDS}
            snap.update(ticks=j + 1, channels=n, arrived=n, coupled_excess=0.75)
            after = np.full(n, j / 10)
            ring.append(
                j,
                1000.0 + j,
                0.5,
                np.arange(3) / 3,
                j,
                snap,
                (v, -v, v.astype(bool), before.astype("f4")),
                before,
                after,
                "b" * 64,
                6,
            )
            before = after
        want = lb.peek_live_trajectory(as_of_seq=8, max_rows=3)
        monkeypatch.setattr(
            np, "unpackbits", lambda *a, **k: pytest.fail("decoded structural arrays")
        )
        got = lb.peek_live_trajectory(as_of_seq=8, max_rows=3, include_structural=False)
        assert got.keys() == want.keys()
        for key, value in got.items():
            if key in ("r", "g", "mask", "pre_coupling"):
                assert value is None
            elif isinstance(value, np.ndarray):
                np.testing.assert_array_equal(value, want[key])
            else:
                assert value == want[key]
        assert [r["seq"] for r in got["rows"]] == [6, 7, 8]
        assert reader.read(as_of_seq=4, include_structural=False) is None
        assert reader.read(as_of_seq=10, include_structural=False) is None
        lb._SEQ.pack_into(ring._map, 0, 1)
        assert reader.read(include_structural=False) is None
    finally:
        reader.close()
        ring.close()


@pytest.mark.parametrize("failure", ["capture", "publish"])
def test_failed_projection_keeps_learning_and_invalidates_stale_cut(
    lb, tmp_path, monkeypatch, failure
):
    cls = _load("core_without_projection", PLASTIC / "placenta_lifelong_core.py").LifelongBodyCore
    ring = lb.TrajectoryRing.create(capacity=4)
    reader = lb.TrajectoryRing.attach(os.dup(ring.fd))
    board = lb.SnapshotBoard.create()
    life = _life(lb, cls, tmp_path, trajectory=ring, board=board)
    initial = life.core.state_bytes()

    def broken(*a, **k):
        raise RuntimeError("optional projection failed")

    try:
        assert life.tick() and reader.read()["as_of_seq"] == 0
        if failure == "capture":
            monkeypatch.setattr(life, "_capture", broken)
        else:
            monkeypatch.setattr(ring, "append", broken)
        assert life.tick() and life.tick()
        assert life.trajectory is None and reader.read() is None
        assert board.read()["ticks"] == 3
        reference = cls.from_state_bytes(initial)
        for e in lb.read_biography(tmp_path):
            reference.observe(e.action_u, e.dt, e.values)
        assert reference.state_bytes() == life.core.state_bytes()
    finally:
        life.close()
        board.close()
        reader.close()
        ring.close()
    assert (tmp_path / "checkpoint.bin").exists()
    restored = _life(lb, cls, tmp_path)
    try:
        assert restored.core.state_bytes() == reference.state_bytes()
    finally:
        restored.close()


def test_atomic_ledger_failed_sync_leaves_no_partial_target(lb, bs, tmp_path, host, monkeypatch):
    stream = bs.BodyStream(sys_root=host[0], proc_root=host[1])
    digest = stream.ledger_digest()
    folder = tmp_path / "ledgers"
    sync = os.fsync

    def interrupted(fd):
        if stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.ENOSPC, "injected")
        sync(fd)

    with monkeypatch.context() as m:
        m.setattr(os, "fsync", interrupted)
        with pytest.raises(OSError):
            lb._save_ledger(tmp_path, stream, digest)
    assert not list(folder.iterdir())
    lb._save_ledger(tmp_path, stream, digest)
    assert lb.read_ledger(tmp_path, digest)["channels"] == stream.ledger_entries()


@pytest.mark.parametrize("valid", [True, False])
def test_atomic_ledger_publication_race_never_overwrites(
    lb, bs, tmp_path, host, monkeypatch, valid
):
    stream = bs.BodyStream(sys_root=host[0], proc_root=host[1])
    digest = stream.ledger_digest()
    target = tmp_path / "ledgers" / f"{digest}.json"
    link = os.link
    winner = []

    def race(src, dst):
        src = Path(src)
        assert not target.exists() and src.parent == target.parent
        assert stat.S_IMODE(src.stat().st_mode) == 0o444
        payload = src.read_bytes() if valid else b"tampered"
        target.write_bytes(payload)
        winner.append((target.stat().st_ino, payload))
        link(src, dst)

    monkeypatch.setattr(os, "link", race)
    if valid:
        lb._save_ledger(tmp_path, stream, digest)
    else:
        with pytest.raises(lb.BiographyError):
            lb._save_ledger(tmp_path, stream, digest)
    assert winner == [(target.stat().st_ino, target.read_bytes())]
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize("operation", ["index", "torn"])
def test_recovery_expiring_after_verification_does_not_write(
    lb, Core, tmp_path, monkeypatch, operation
):
    clock = Clock(100.0)
    life = _life(lb, Core, tmp_path, wall=clock)
    for _ in range(5):
        life.tick()
    life.close()
    if operation == "index":
        (tmp_path / "windows/000000.json").unlink()
    else:
        with (tmp_path / "seg_000001.bin").open("ab") as f:
            f.write(b"cut")
    read = lb.read_ledger

    def expire(*a):
        result = read(*a)
        clock.t = 101.0
        return result

    monkeypatch.setattr(lb, "read_ledger", expire)

    def tree():
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    before = tree()
    with pytest.raises(lb._DeadlineExpired):
        unexpected = _life(lb, Core, tmp_path, wall=clock, deadline_wall=101.0)
        unexpected.close(checkpoint=False)
    assert tree() == before


def test_startup_deadline_prevents_reading_the_next_segment(lb, Core, tmp_path, monkeypatch):
    life = _life(lb, Core, tmp_path)
    for _ in range(9):
        life.tick()
    life.close()
    calls = []
    load = lb._load_segment
    wall = Clock(5.0)

    def expire(*a, **kw):
        calls.append(1)
        wall.t = 6.0
        return load(*a, **kw)

    monkeypatch.setattr(lb, "_load_segment", expire)
    with pytest.raises(lb._DeadlineExpired):
        lb._startup_ledger(tmp_path, deadline_wall=6.0, wall=wall)
    assert len(calls) == 1
    with pytest.raises(lb._DeadlineExpired):
        lb._startup_ledger(tmp_path, deadline_wall=6.0, wall=wall)
    assert len(calls) == 1


@pytest.mark.parametrize("damage", ["schema", "type", "hide", "gap", "end"])
def test_forged_index_cannot_hide_a_window_or_invent_a_gap(lb, Core, tmp_path, damage):
    wall = Clock(10)
    life = _life(lb, Core, tmp_path, wall=wall)
    for _ in range(11):
        life.tick()
        wall.t += 1
    life.close()
    path = tmp_path / "windows/000000.json"
    _, row = json.loads(path.read_bytes())
    if damage == "schema":
        del row["index"]
    elif damage == "type":
        row["high"] = []
    elif damage == "hide":
        row.update(low=1.0, high=2.0)
    elif damage == "gap":
        row["gaps"][0]["dt_s"] = 1e6
    else:
        row["end"] = [0]
    path.chmod(0o600)
    path.write_text(json.dumps([lb._seal_json(row), row]))
    with pytest.raises(lb.BiographyError):
        lb.read_biography_window(tmp_path, start_wall=10.0, max_records=1)


@pytest.mark.parametrize("persistent", [False, True])
def test_window_reader_relists_once_on_roll(lb, Core, tmp_path, monkeypatch, persistent):
    life = _life(lb, Core, tmp_path)
    for _ in range(4):
        life.tick()
    span = lb._tail_span
    attempts = []

    def race(path, shape, **kwargs):
        attempts.append(path.name)
        if len(attempts) == 1:
            life.tick()  # seals/unlinks the observed raw file
        if persistent:
            raise FileNotFoundError(path)
        return span(path, shape, **kwargs)

    monkeypatch.setattr(lb, "_tail_span", race)
    try:
        if persistent:
            with pytest.raises(lb.BiographyError):
                lb.read_biography_window(tmp_path, end_seq=3)
        else:
            out = lb.read_biography_window(tmp_path, end_seq=3)
            assert [r.seq for r in out["records"]] == [0, 1, 2, 3]
        assert attempts == ["seg_000000.bin", "seg_000001.bin"]
    finally:
        life.close()


def test_projection_failure_in_child_reading_weights_keeps_checkpoint(
    lb, host, tmp_path, core_path
):
    real = PLASTIC / "placenta_lifelong_core.py"
    core_path.write_text(
        "import runpy\n"
        f"Base = runpy.run_path({str(real)!r})['LifelongBodyCore']\n"
        "class LifelongBodyCore(Base):\n"
        "    @property\n"
        "    def action_weights(self):\n"
        "        raise RuntimeError('private diagnostic details')\n"
    )
    state = tmp_path / "bio"
    organ = _organ(lb, state, host, core_path)
    try:
        organ.start()
        assert _until(lambda: not organ.alive() or _ticks(organ) >= 4)
        assert organ.alive(), (tmp_path / "child.err").read_text()
        assert organ._trajectory.read() is None
    finally:
        code = organ.stop()
    assert code == 0
    log = (tmp_path / "child.err").read_text()
    assert log.count("trajectory disabled") == 1 and "private diagnostic details" not in log
    assert lb.verify_biography(state)["records"] >= 4
    base = _load("projection_child_replay", real).LifelongBodyCore
    assert lb.Biography(state)._checkpoint().state == _reference(lb, base, state).state_bytes()


def test_new_segment_is_readable_from_the_instant_it_is_listed(lb, Core, tmp_path, monkeypatch):
    life = _life(lb, Core, tmp_path)
    for _ in range(4):
        life.tick()
    raw = tmp_path / "seg_000001.bin"
    open_fd, link = os.open, os.link
    observed = []

    def inspect(path):
        if Path(path) == raw and not observed:
            try:
                observed.append(lb.read_biography_window(tmp_path)["total_records"])
            except lb.BiographyError as exc:
                observed.append(str(exc))

    def on_open(path, flags, *a, **kw):
        fd = open_fd(path, flags, *a, **kw)
        if flags & os.O_CREAT:
            inspect(path)
        return fd

    def on_link(src, dest):
        link(src, dest)
        inspect(dest)

    monkeypatch.setattr(os, "open", on_open)
    monkeypatch.setattr(os, "link", on_link)
    try:
        assert life.tick()
        assert observed == [4]
        assert lb.read_biography_window(tmp_path)["total_records"] == 5
    finally:
        life.close()


@pytest.mark.parametrize("reader", ["ledger", "window"])
def test_consent_before_each_access(lb, bs, host, Core, tmp_path, monkeypatch, reader):
    """Expire after each possible I/O boundary, including between index and seal."""
    state = tmp_path / "state"
    stream = bs.BodyStream(sys_root=host[0], proc_root=host[1])
    life = _life(lb, Core, state, stream=stream)
    try:
        for _ in range(5):
            life.tick()
    finally:
        life.close()
    # Simulate a seal published just before unlinking the original raw segment.
    raw = state / "seg_000000.bin"
    raw.write_bytes(zlib.decompress(raw.with_suffix(".bin.zlib").read_bytes()))
    query, args = (
        (lb.read_ledger, (state, life.digest))
        if reader == "ledger"
        else (lb.read_biography_window, (state,))
    )
    accesses = []

    def watch(obj, name):
        original = getattr(obj, name)

        def record(*a, **kw):
            accesses.append(name)
            return original(*a, **kw)

        monkeypatch.setattr(obj, name, record)

    for method in ("is_dir", "is_symlink", "iterdir", "open"):
        watch(Path, method)
    watch(os, "fstat")
    watch(lb.mmap, "mmap")
    assert query(*args) is not None
    normal = accesses.copy()
    assert "open" in normal
    for limit in range(len(normal)):
        accesses.clear()
        with pytest.raises(PermissionError, match="^continuous_body_unapproved$"):
            query(*args, permitted=lambda limit=limit: len(accesses) < limit)
        assert accesses == normal[:limit]
    accesses.clear()
    assert query(*args, permitted=lambda: True) is not None
    assert accesses == normal


def test_atomic_birth_failure_leaves_no_published_file(lb, tmp_path, monkeypatch):
    bio = lb.Biography(tmp_path)
    bio.lock()
    try:
        sync = os.fsync

        def fail_file_sync(fd):
            if stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(errno.ENOSPC, "injected")
            return sync(fd)

        with monkeypatch.context() as patch:
            patch.setattr(os, "fsync", fail_file_sync)
            with pytest.raises(OSError, match="injected"):
                bio.give_birth("a" * 64, 2, lb.N_SLOTS)
        assert {p.name for p in tmp_path.iterdir()} == {".lock"}
        birth = bio.give_birth("a" * 64, 2, lb.N_SLOTS)
        assert stat.S_IMODE((tmp_path / "birth.json").stat().st_mode) == 0o444
        with pytest.raises(FileExistsError):
            bio.give_birth("b" * 64, 2, lb.N_SLOTS)
        assert bio.born() == birth
    finally:
        bio.close()


def test_expired_before_lock_creates_nothing(lb, Core, tmp_path):
    state = tmp_path / "unborn"
    with pytest.raises(lb._DeadlineExpired):
        _life(lb, Core, state, wall=Clock(100.0), deadline_wall=100.0)
    assert not state.exists()


def test_window_value_error_in_committed_shape_is_biography_error(lb, Core, tmp_path):
    life = _life(lb, Core, tmp_path)
    for _ in range(5):
        life.tick()
    life.close()
    index = tmp_path / "windows/000000.json"
    seal = index.with_suffix(".seal")
    _, span = json.loads(index.read_bytes())
    span["end"][1] = "invalid dimension"
    digest = lb._seal_json(span)
    index.chmod(0o600)
    seal.chmod(0o600)
    index.write_text(json.dumps([digest, span]))
    seal.write_bytes(bytes.fromhex(digest))
    with pytest.raises(lb.BiographyError, match="invalid window metadata"):
        lb.read_biography_window(tmp_path)
