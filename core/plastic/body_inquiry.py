"""Maez's own look at its continuous body. Read-only: one ambient line, one question.

The line says what the body measured since the last look that really reached Maez,
and nothing at all when no tick was lived since. A look counts only when its exact
text was in everything that was sent and the turn was completed; preparing one, or
losing it to a budget, moves nothing. The cursor lives in RAM alone, so a restart
begins with an honest "unknown" and never a guess. A line that only a snapshot could
fill covers no interval: it is not repeated unchanged, and it uses up no history.

The question is answered only when Maez asks it. The newest tick is fixed before
anything else is read, and by the host before it shows as busy, so an answer cannot
contain the activity of asking. No number is judged: ranks are the body's own past,
order is only order, and what has no support is ``unknown``. Hardware names come from
the saved ledger, and only for the one channel a question names.

ADR 0029: when the organ is off or its timebox is over, nothing here opens a file.
That is asked again before every file, by Half A's readers between their own files, and
last of all when the finished text or line is handed over: the timebox can end between
any two steps.
Step 5A, Half B. The readers in ``CONTRACT`` belong to Half A.

MAEZ_BODY_INTERVAL_COVERAGE=1 adds coverage to an already permitted read.
Elapsed time uses publication boundaries. The learner's dt sum can include
downtime. Readings are instants only, never a count of incidents between them.
"""

from __future__ import annotations

from bisect import bisect_right
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import import_module
import inspect
from itertools import pairwise
import json
import logging
import math
import os
import re
import sys
import threading
import time
import weakref

import numpy as np

from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

logger = logging.getLogger("maez.plastic.body_inquiry")

_NS = 1_000_000_000
# Presentation budgets. ``render`` keeps the whole answer within the planner's.
_DEFAULT_ROWS, _MOVED_ROWS, _COMPARE_ROWS, _LIFE_ROWS = 8, 16, 8, 6
_TRACE_POINTS, _SHORTEST_NAME = 16, 24
UNKNOWN = "unknown"

_ORGAN = "core.plastic.placenta_live_body"
_EXPERIENCE = "core.plastic.placenta_experience"
CONTRACT = {
    "active": (_ORGAN, "live_continuous_body_active"),
    "snapshot": (_ORGAN, "peek_live_continuous_body"),
    "peek": (_ORGAN, "peek_live_trajectory"),
    "read_ledger": (_ORGAN, "read_ledger"),
    "read_biography_window": (_ORGAN, "read_biography_window"),
    "BiographyError": (_ORGAN, "BiographyError"),
    "summarize_interval": (_EXPERIENCE, "summarize_interval"),
    "compare_intervals": (_EXPERIENCE, "compare_intervals"),
    "moved_channels": (_EXPERIENCE, "moved_channels"),
}


def _coverage_enabled():
    """Additional readout only. Never authorizes a sensor or starts a reader."""
    return os.environ.get("MAEZ_BODY_INTERVAL_COVERAGE") == "1"


def _live_ring():
    # One volatile trajectory per publisher start. The journal path, ledger
    # and sequence all survive restarts and cannot identify that boundary.
    return getattr(import_module(_ORGAN)._ORGAN, "_trajectory", None)


class LiveBody:
    """The live readers, each looked up when it is used and never before."""

    def __getattr__(self, name):
        if name not in CONTRACT:
            raise AttributeError(name)
        module, attribute = CONTRACT[name]
        return getattr(import_module(module), attribute)

    def peek(self, **cut):
        ring = _live_ring()
        module, reader = CONTRACT["peek"]
        view = getattr(import_module(module), reader)(**cut)
        if not view or ring is None or ring is not _live_ring():
            return None
        # A prepared line must not keep the ring or its shared pages alive.
        return dict(view, trajectory=weakref.ref(ring))

    def dialogue_arrivals(self):
        """When dialogue reached this process, from RAM, or None without an event bus.

        ``mono_s`` are the arrivals' own times. After ``whole_since`` none that was reported
        is missing. Times only: arrivals are recorded without being authenticated, so this
        is not evidence of who wrote.
        """
        from core.plastic import event_bus

        # A message is reported to the bus once its turn is answered. Any turn still being
        # prepared anywhere in this process keeps its arrival ID and time in daemon.dialogue
        # until after submission, so reading pending first and the bus second never loses one
        # and deduplicating by arrival ID preserves distinct arrivals sharing a timestamp.
        turn = sys.modules.get("daemon.dialogue")
        pending = (
            turn.pending_arrivals()
            if turn is not None and hasattr(turn, "pending_arrivals")
            else ()
        )
        bus = event_bus.peek_live_event_bus()
        if bus is None:
            return None
        if hasattr(bus, "dialogue_arrivals_snapshot"):
            times, whole_since, settled = bus.dialogue_arrivals_snapshot()
            extra = [ts for aid, ts in pending if aid not in settled]
        else:
            times, whole_since = bus.dialogue_arrivals()
            extra = [ts for _aid, ts in pending if ts not in times]
        return dict(mono_s=sorted((*times, *extra)), whole_since=whole_since)


LIVE = LiveBody()


# ── the ambient line ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class Look:
    """One prepared line. Delivered, it becomes the cursor the next one starts from."""

    line: str
    life: str = ""
    seq: int | None = None  # the newest tick it covers; None if it covers no interval
    mono_ns: int = 0
    shown: dict = field(default_factory=dict)
    ledger_digest: str = ""  # the hardware body it was a look at
    hardware_epoch: int | None = None
    trajectory: weakref.ReferenceType | None = field(default=None, repr=False)


_CURSOR: Look | None = None
_SNAPSHOT_SAID = 0  # mono_ns of the newest tick that a delivered snapshot-only line told of
_CURSOR_LOCK = threading.Lock()


def _num(value):
    if isinstance(value, (int, float)) and math.isfinite(value):
        return f"{value:.3g}"
    return UNKNOWN


def _with_rank(name, value, rank):
    value = _num(value)
    return f"{name}={value}" + (f" (rank {_num(rank)})" if value != UNKNOWN else "")


def _offered(reader, **choice):
    """The part of ``choice`` that this reader takes."""
    kinds = inspect.signature(reader).parameters
    if any(p.kind is p.VAR_KEYWORD for p in kinds.values()):
        return choice
    return {name: value for name, value in choice.items() if name in kinds}


def _rows_only(body, **cut):
    """The live trajectory without its channel arrays, from a reader that offers that.

    The arrays are nearly all of the cost, and no line needs them.
    """
    view = body.peek(**cut, **_offered(body.peek, include_structural=False))
    return view if view and view["alive"] is True and view["rows"] else None


def _view(body):
    try:
        return _rows_only(body)
    except Exception:
        return None


def _same_hardware(rows):
    """The newest rows that share one hardware ledger. Channels mean nothing across two."""
    first = len(rows) - 1
    while first and rows[first - 1]["regime"] == rows[-1]["regime"]:
        first -= 1
    return rows[first:]


def _ordered(rows):
    return all(
        b["published_mono_ns"] > a["published_mono_ns"]
        and b["seq"] > a["seq"]
        and (a["regime"] != b["regime"] or b["seq"] == a["seq"] + 1)
        for a, b in pairwise(rows)
    )


def _same_trajectory(look, view):
    if (
        look.life != view["state_dir"]
        or look.trajectory != view.get("trajectory")
        or look.ledger_digest != view["ledger_digest"]
    ):
        return False
    rows = view["rows"]
    if look.seq < rows[0]["seq"]:
        return look.mono_ns < rows[0]["published_mono_ns"]
    index = bisect_right(rows, look.seq, key=lambda row: row["seq"]) - 1
    at = rows[index]
    return (
        at["seq"] == look.seq
        and at["published_mono_ns"] == look.mono_ns
        and at["regime"] == look.hardware_epoch
    )


def prepare_look(*, max_chars=None, now_ns=None, body=None):
    """The line for the time since the last delivered look, or None. Moves nothing."""
    body = LIVE if body is None else body
    try:
        look = _prepare(body, now_ns)
        _permitted(body)
    except Exception as exc:
        logger.debug("continuous body look unavailable: %s", type(exc).__name__)
        return None
    if look is None or (max_chars is not None and len(look.line) > max_chars):
        return None
    return look


def _prepare(body, now_ns):
    view, cursor = _view(body), _CURSOR
    coverage = _coverage_enabled()
    if view is None:
        snap = body.snapshot()
        if not snap or snap["alive"] is not True:
            return None
        lived = snap["published_mono_ns"]
        if coverage and lived > (time.monotonic_ns() if now_ns is None else now_ns):
            return None
        if lived <= max(_SNAPSHOT_SAID, 0 if cursor is None else cursor.mono_ns):
            return None
        # Alive, but with no interval to report: say only what a snapshot can.
        return Look(_line(UNKNOWN, None, {}, snap), mono_ns=lived)
    rows, last = _same_hardware(view["rows"]), view["rows"][-1]
    # Take the clock after the copy so a concurrent tick cannot appear future.
    now_ns = time.monotonic_ns() if now_ns is None else now_ns
    if not _ordered(rows) or (coverage and last["published_mono_ns"] > now_ns):
        return None
    since, elapsed = None, UNKNOWN
    if isinstance(cursor, Look) and _same_trajectory(cursor, view):
        if cursor.seq == last["seq"]:
            return None  # Not one tick was lived since the last look: there is nothing to say.
        since = cursor.seq
        elapsed = f"{(last['published_mono_ns'] - cursor.mono_ns) / _NS:.0f}"
    found = body.summarize_interval(
        rows, since_seq=since, as_of_seq=last["seq"], include_coverage=coverage
    )
    whole = (
        since is not None
        and since + 1 >= rows[0]["seq"]
        and cursor.hardware_epoch == last["regime"]
    )
    window = None if whole else found["elapsed_s"]
    detail = []
    if "coverage" in found:
        c = found["coverage"]
        age = now_ns - last["published_mono_ns"]
        detail = [
            f"sampled_ticks={c['ticks_with_readings']}/{found['n_ticks']}",
            f"readings={c['readings']}/{c['possible_readings']}",
            f"observed_span_s={_num(c['observed_span_s'])}",
            "between_samples=unknown",
            f"age_s={_num(age / _NS)}",
        ]
        if not whole and window is None:
            window = UNKNOWN
    shown = {
        name: found[name]
        for name in (
            "with_own_activity",
            "with_own_activity_rank",
            "without_own_activity",
            "without_own_activity_rank",
        )
    }
    return Look(
        _line(elapsed, window, shown, last, detail),
        life=view["state_dir"],
        seq=last["seq"],
        mono_ns=last["published_mono_ns"],
        shown=shown,
        ledger_digest=view["ledger_digest"],
        hardware_epoch=last["regime"],
        trajectory=view.get("trajectory"),
    )


def _line(elapsed, window_s, shown, row, detail=()):
    window = ()
    if window_s is not None:
        value = UNKNOWN if window_s == UNKNOWN else f"{window_s:.0f}"
        window = (f"window_s={value}",)
    return " ".join(
        (
            f"CONTINUOUS BODY since_last_s={elapsed}",
            *window,
            *detail,
            _with_rank(
                "with_own_activity",
                shown.get("with_own_activity"),
                shown.get("with_own_activity_rank"),
            ),
            _with_rank(
                "without", shown.get("without_own_activity"), shown.get("without_own_activity_rank")
            ),
            f"lived_ticks={int(row['ticks'])}",
            f"hardware_epoch={int(row['regime'])}",
        )
    )


def mark_look_delivered(looks, *sent):
    """Move the cursor to each look whose exact line is in every text that was sent.

    Call it once the turn is complete, with what the model was given. A turn that was
    cut, broke or failed its audit is not a look. An older look that arrives late never
    moves the cursor back, and one that covered no interval never moves it at all.
    """
    global _CURSOR, _SNAPSHOT_SAID
    moved = False
    for look in looks:
        if look is None or not sent:
            continue
        exact = re.compile(r"(?<!\S)" + re.escape(look.line) + r"(?!\S)")
        if not all(isinstance(text, str) and exact.search(text) for text in sent):
            continue
        with _CURSOR_LOCK:
            if look.trajectory is not None:
                ring = look.trajectory()
                if ring is None or ring is not _live_ring():
                    continue
            if look.seq is None:
                _SNAPSHOT_SAID = max(_SNAPSHOT_SAID, look.mono_ns)
            elif _CURSOR is None or look.mono_ns > _CURSOR.mono_ns:
                if (
                    _CURSOR is not None
                    and _CURSOR.life == look.life
                    and _CURSOR.trajectory == look.trajectory
                    and look.seq <= _CURSOR.seq
                ):
                    continue
                _CURSOR, moved = look, True
    return moved


def presence_summary(*, now_ns=None, body=None):
    """Bounded numbers for the presence file: this tick, and the last delivered look."""
    body = LIVE if body is None else body
    try:
        snap = body.snapshot()
        if not snap or snap["alive"] is not True:
            return {}
        out = dict(
            lived_ticks=snap["ticks"],
            hardware_epoch=snap["regime"],
            channels=snap["channels"],
            arrived=snap["arrived"],
        )
        look = _CURSOR
        # Numbers of an earlier life or other hardware are not this body's.
        if look is not None and look.hardware_epoch == snap["regime"]:
            view = _rows_only(body, max_rows=1)
            if (
                view is not None
                and _same_trajectory(look, view)
                and snap["published_mono_ns"] >= look.mono_ns
            ):
                now_ns = time.monotonic_ns() if now_ns is None else now_ns
                if now_ns >= look.mono_ns:
                    out.update(look.shown, last_look_age_s=(now_ns - look.mono_ns) / _NS)
        _permitted(body)
        return out
    except Exception as exc:
        logger.debug("continuous body summary unavailable: %s", type(exc).__name__)
        return {}


# ── the question ───────────────────────────────────────────────────────────


class _NoAnswer(Exception):
    def __init__(self, status, reason, **facts):
        super().__init__(reason)
        self.packet = dict(status=status, reason=reason, **facts)


def _refuse(reason, **facts):
    return _NoAnswer("refused", reason, **facts)


def _permitted(body):
    """ADR 0029. Asked before every file and before every answer, never once for all."""
    if body.active() is not True:
        raise _NoAnswer("unavailable", _OFF)


def _read(body, reader, *args, **cut):
    """Open the record through one of Half A's readers, for as long as that is permitted."""
    _permitted(body)
    try:
        return reader(*args, **cut, **_offered(reader, permitted=body.active))
    except PermissionError:
        _permitted(body)  # it ended while reading; or else this file is closed to Maez
        raise
    except body.BiographyError as exc:
        cause = exc.__cause__
        while cause is not None:
            if isinstance(cause, PermissionError):
                _permitted(body)
                raise cause from exc
            cause = cause.__cause__
        raise


_OFF = "continuous_body_off"
_HOST = threading.local()  # the tick one thread's host fixed, for the question it is running


def _freeze(body):
    newest = _rows_only(body, max_rows=1)
    if newest and _coverage_enabled():
        return dict(newest, asked_ns=time.monotonic_ns())
    return newest


@contextmanager
def asking(*, body=None):
    """For the host that runs a question: fix the newest tick before it shows as busy.

    A tick that ends in between would otherwise report the asking as activity. This is
    held per thread for one ``with`` block. It is no argument of any question, so nothing
    a model writes can choose the tick.
    """
    outer = getattr(_HOST, "newest", _UNFIXED)
    _HOST.newest = None
    try:
        body = LIVE if body is None else body
        if body.active() is True:
            _HOST.newest = _freeze(body)
    except Exception as exc:
        logger.debug("continuous body tick unavailable: %s", type(exc).__name__)
    try:
        yield
    finally:
        _HOST.newest = outer


_UNFIXED = object()


def _clean(value, absent=UNKNOWN):
    """Plain JSON. A missing or non-finite number is ``absent``, never zero."""
    if isinstance(value, dict):
        return {key: _clean(item, absent) for key, item in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [_clean(item, absent) for item in value]
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return absent
    if isinstance(value, float):
        # Four significant digits, and never fewer than the whole seconds.
        return round(value, 1) if abs(value) >= 1000 else float(f"{value:.4g}")
    return value


def _table(rows):
    """Column names once, not once per row."""
    rows = [dict(row) for row in rows]
    return dict(
        columns=list(rows[0]) if rows else [], rows=[_clean(list(r.values())) for r in rows]
    )


def _utc(wall_ts):
    stamp = datetime.fromtimestamp(float(wall_ts), timezone.utc)
    return stamp.isoformat(timespec="seconds").replace("+00:00", "Z")


def _number(value):
    """A model may write 60 as 60.0 or "60". Anything else is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _whole(value):
    """Exactly a whole number, or its plain decimal text. A rounded one would be another."""
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]{1,18}", value):
        return int(value)
    return value if type(value) is int else None


def _seq(value):
    if value is None:
        return None
    if (value := _whole(value)) is None:
        raise _refuse("seq_must_be_a_whole_number")
    return value


def _rows_wanted(value, limit):
    if value is None:
        return min(_DEFAULT_ROWS, limit)
    if (value := _whole(value)) is None:
        raise _refuse("top_k_must_be_a_whole_number")
    return min(max(1, value), limit)


@dataclass(frozen=True)
class _Window:
    part: slice
    rows: list
    clipped: bool
    current: bool  # recorded by the hardware that is connected now
    requested_s: float | None = None
    since_ns: int | None = None  # open boundary when known
    partial_first: bool = False
    missing_tail: bool = False


def _available(view):
    return [int(view["seqs"][0]), int(view["seqs"][-1])]


def _cut(view, start, end, *, short=False, requested_s=None, until_ns=None):
    """Retain sample instants. An activity integral needs its whole tick."""
    seqs, rows = view["seqs"], view["rows"]
    first, last = _available(view)
    stop = int(np.searchsorted(seqs, end, side="right"))
    clipped = short or start < first or end > last
    missing_tail = False
    if requested_s is not None:
        if not stop or rows[stop - 1]["seq"] != end:
            raise _NoAnswer("unavailable", "outside_available_window", available=[first, last])
        stamp = rows[stop - 1]["published_mono_ns"]
        if until_ns is None:
            until_ns = stamp
        missing_tail = until_ns > stamp
        # Nearest nanosecond. Rounding upwards would admit the open edge
        # for decimal requests such as 0.1 seconds.
        num, den = requested_s.as_integer_ratio()
        lower = until_ns - max(1, (num * _NS + den // 2) // den)
        begin = bisect_right(rows, lower, hi=stop, key=lambda row: row["published_mono_ns"])
    else:
        begin = int(np.searchsorted(seqs, start))
    part = slice(begin, stop)
    chosen = rows[part]
    if not chosen:
        raise _NoAnswer("unavailable", "outside_available_window", available=[first, last])
    if len({row["regime"] for row in chosen}) > 1:
        raise _refuse("crosses_hardware_epochs", available=[first, last])
    since = None
    if begin and rows[begin - 1]["regime"] == chosen[0]["regime"]:
        since = rows[begin - 1]["published_mono_ns"]
    partial = since is None
    if requested_s is not None:
        partial = since is None or since < lower
        if since is not None:
            since = max(since, lower)
        clipped = clipped or partial or missing_tail
    return _Window(
        part=part,
        rows=chosen,
        clipped=clipped,
        current=chosen[0]["regime"] == rows[-1]["regime"],
        requested_s=requested_s,
        since_ns=since,
        partial_first=partial,
        missing_tail=missing_tail,
    )


def _window(view, ask):
    start, end, span = _seq(ask["start_seq"]), _seq(ask["end_seq"]), ask["window_s"]
    until_ns = view.get("asked_ns") if end is None else None
    end = _available(view)[1] if end is None else end
    if start is not None and start > end:
        raise _refuse("start_seq_after_end_seq")
    if start is None and span is not None:
        if (span := _number(span)) is None or span <= 0:
            raise _refuse("window_s_must_be_positive")
        if "asked_ns" in view:
            return _cut(view, end, end, requested_s=span, until_ns=until_ns)
        # Legacy readout counts whole charged ticks. Never count a tick
        # towards the requested duration if the answer excludes it.
        start, lived = end, 0.0
        for row in reversed(view["rows"]):
            if row["seq"] > end:
                continue
            if lived + row["dt"] > span and row["seq"] != end:
                break
            start, lived = row["seq"], lived + row["dt"]
        return _cut(view, start, end, short=lived != span)
    if start is None:
        start = _same_hardware([r for r in view["rows"] if r["seq"] <= end] or view["rows"])[0][
            "seq"
        ]
    return _cut(view, start, end)


def _dialogue(body, view, window=None):
    """How often and when dialogue arrived up to the frozen tick. Never by whom, or what."""
    heard = body.dialogue_arrivals()
    if heard is None:
        return UNKNOWN
    ticks = view["rows"]
    stamps = [row["published_mono_ns"] / _NS for row in ticks]
    # Adjacent dialogue windows share the very same (open, closed] edge.
    # The first retained stamp is a point, never evidence of what preceded it.
    since, until, covers = -math.inf, stamps[-1], False
    if window is not None:
        i = window.part.start
        until = stamps[window.part.stop - 1]
        if window.since_ns is None:
            since = math.nextafter(stamps[i], -math.inf)
        else:
            since = window.since_ns / _NS
            # The bus can cover part of a tick even when activity cannot.
            complete = not window.clipped if window.requested_s is None else not window.missing_tail
            covers = complete and heard["whole_since"] <= since
    found = sorted(t for t in heard["mono_s"] if since < t <= until)
    recent = []
    for at in found[-_LIFE_ROWS:]:
        index = int(np.searchsorted(stamps, at))
        seq = UNKNOWN if at < stamps[0] else ticks[index]["seq"]
        wall = ticks[index]["wall_ts"]
        utc = _utc(wall - (stamps[index] - at))
        if at < stamps[index]:
            if not index:
                if "asked_ns" in view:
                    utc = UNKNOWN
            elif wall - ticks[index - 1]["wall_ts"] != stamps[index] - stamps[index - 1]:
                utc = UNKNOWN  # no interpolation across a wall-clock adjustment
        recent.append([utc, seq])
    return dict(count=len(found), covers_window=covers, recent=recent)


def _interval(body, view, ask):
    window = _window(view, ask)
    first, last = window.rows[0]["seq"], window.rows[-1]["seq"]
    found = body.summarize_interval(
        view["rows"],
        since_seq=first - 1,
        as_of_seq=last,
        include_coverage="asked_ns" in view,
        since_mono_ns=window.since_ns,
    )
    if window.requested_s is not None and "coverage" in found:
        found["requested_s"] = window.requested_s
    return dict(
        available=_available(view),
        clipped=window.clipped,
        interval=_clean(found),
        dialogue_arrivals=_dialogue(body, view, window),
    )


def _compare(body, view, ask):
    windows = []
    for name in ("interval_a", "interval_b"):
        pair = ask[name]
        ends = [_whole(x) for x in pair] if isinstance(pair, (list, tuple)) else []
        if len(ends) != 2 or None in ends or ends[0] > ends[1]:
            raise _refuse("interval_a_and_interval_b_must_be_start_seq_end_seq")
        windows.append(_cut(view, *ends))
    a, b = windows
    if a.rows[0]["regime"] != b.rows[0]["regime"]:
        raise _refuse("crosses_hardware_epochs", available=_available(view))
    found = body.compare_intervals(
        *(view[name][a.part] for name in ("r", "g", "mask")),
        *(view[name][b.part] for name in ("r", "g", "mask")),
        top_k=_rows_wanted(ask["top_k"], _COMPARE_ROWS),
        pre_coupling_a=view["pre_coupling"][a.part],
        pre_coupling_b=view["pre_coupling"][b.part],
    )
    return dict(
        **{
            name: dict(start_seq=w.rows[0]["seq"], end_seq=w.rows[-1]["seq"])
            for name, w in (("a", a), ("b", b))
        },
        clipped=a.clipped or b.clipped,
        **_clean({k: v for k, v in found.items() if not k.startswith("top_")}),
        channel_shifts=_table(found["top_channel_shifts"]),
        comovement_shifts=_table(found["top_comovement_shifts"]),
    )


def _moved(body, view, ask):
    window = _window(view, ask)
    found = body.moved_channels(
        *(view[name][window.part] for name in ("r", "g", "mask")),
        # What had been learned by the window's end, never what was learned after it.
        action_weights=view["pre_coupling"][window.part][-1],
        top_k=_rows_wanted(ask["top_k"], _MOVED_ROWS),
    )
    return dict(
        start_seq=window.rows[0]["seq"],
        end_seq=window.rows[-1]["seq"],
        clipped=window.clipped,
        moved=_table(found),
    )


def _address(body, view, index):
    """What this one channel physically is, from the ledger saved when it was first felt."""
    try:
        ledger = _read(body, body.read_ledger, view["state_dir"], view["ledger_digest"])
    except body.BiographyError:
        return "refused_ledger_failed_verification"
    entry = next((c for c in (ledger or {}).get("channels", ()) if c["index"] == index), None)
    if entry is None:
        return UNKNOWN
    return {name: _clean(entry.get(name)) for name in ("key", "path", "anchor", "hwmon_name")}


def _trace(values, rows, *, partial_first=False):
    """At most ``_TRACE_POINTS`` equal stretches. ``null`` is one without any innovation:
    nothing arrived, or what arrived has never yet changed. ``arrived`` tells the two apart.
    """
    size = math.ceil(len(rows) / _TRACE_POINTS)
    out = dict(ticks_per_point=size, innovation_mean=[], innovation_peak=[], own_activity=[])
    for at in range(0, len(rows), size):
        felt = values[at : at + size]
        felt = felt[np.isfinite(felt)]
        busy = [row["action_exposure"] for row in rows[at : at + size]]
        for name, value in (
            ("innovation_mean", felt.mean() if felt.size else None),
            ("innovation_peak", felt[np.argmax(np.abs(felt))] if felt.size else None),
            ("own_activity", None if not at and partial_first else math.fsum(busy) / len(busy)),
        ):
            out[name].append(None if value is None else float(f"{float(value):.3g}"))
    return out


def _channel(body, view, ask):
    index, count = _whole(ask["channel"]), int(view["n_channels"])
    if index is None or not 0 <= index < count:
        raise _refuse(f"channel_must_be_0_to_{count - 1}")
    window = _window(view, ask)
    r, g, mask = (view[name][window.part][:, [index]] for name in ("r", "g", "mask"))
    found = body.moved_channels(r, g, mask, top_k=1)
    stats = dict(found[0] if found else dict(support=0), arrived=int(mask.sum()))
    shown = ("arrived", "support", "rms_innovation", "max_abs_innovation", "mean_action_gain")
    before = view["pre_coupling"][window.part][:, index]
    return dict(
        channel=index,
        start_seq=window.rows[0]["seq"],
        end_seq=window.rows[-1]["seq"],
        clipped=window.clipped,
        # An earlier hardware body had its own ledger; this one must not name it.
        address=_address(body, view, index) if window.current else UNKNOWN,
        stats=_clean({name: stats.get(name) for name in shown}),
        coupling=_clean(dict(window_start=before[0], window_end=before[-1])),
        trace=_trace(
            np.where(mask[:, 0], r[:, 0], np.nan),
            window.rows,
            partial_first=window.partial_first and "asked_ns" in view,
        ),
    )


def _life(body, view, ask):
    last, reader = view["rows"][-1], body.read_biography_window
    try:
        # Transitions and gaps are of the whole life; no single record is part of the answer.
        found = _read(body, reader, view["state_dir"], end_seq=last["seq"], max_records=1)
    except body.BiographyError:
        raise _refuse("biography_failed_verification") from None
    born = datetime.fromisoformat(found["birth"]["birth_utc"])
    changes, gaps = found["transitions"], found["longest_gaps"]
    return dict(
        available=_available(view),
        birth_utc=_utc(born.timestamp()),
        lived_ticks=int(last["ticks"]),
        hardware_epoch=int(last["regime"]),
        channels=int(view["n_channels"]),
        unfelt_channels=_clean(view["unfelt_channels"]),
        hardware_transitions=_table(
            dict(seq=t.seq, utc=_utc(t.wall_ts), hardware_epoch=t.regime)
            for t in changes[-_LIFE_ROWS:]
        ),
        longest_gaps=dict(
            scope="whole_life",
            **_table(
                dict(
                    seq=x["seq"],
                    utc=_utc(x["wall_ts"]),
                    gap_s=x["dt_s"],
                    hardware_epoch=x["regime"],
                )
                for x in gaps[:_LIFE_ROWS]
            ),
        ),
        dialogue_arrivals=_dialogue(body, view),
    )


_OPERATIONS = {
    "interval": _interval,
    "compare": _compare,
    "moved": _moved,
    "channel": _channel,
    "life": _life,
}


def inquire(
    operation="interval",
    *,
    window_s=None,
    start_seq=None,
    end_seq=None,
    interval_a=None,
    interval_b=None,
    channel=None,
    top_k=None,
    body=None,
):
    """Answer one question about the continuous body as a bounded, JSON-ready dict."""
    body = LIVE if body is None else body
    known = operation in _OPERATIONS if isinstance(operation, str) else False
    packet = dict(operation=operation if known else UNKNOWN)
    try:
        _permitted(body)
        if not known:
            raise _refuse("unknown_operation", operations=list(_OPERATIONS))
        # The newest tick comes first. Everything after it is Maez asking.
        newest = getattr(_HOST, "newest", _UNFIXED)
        if newest is _UNFIXED:
            newest = _freeze(body)
        if not newest:
            raise _NoAnswer("unavailable", "no_live_trajectory")
        packet["as_of_seq"] = as_of = int(newest["as_of_seq"])
        view = body.peek(as_of_seq=as_of)
        if not view or not view["rows"] or view["alive"] is not True:
            raise _NoAnswer("unavailable", "no_live_trajectory")
        source = ("state_dir", "ledger_digest", "trajectory", "as_of_seq")
        tick = ("seq", "ticks", "regime", "published_mono_ns", "wall_ts")
        if (
            any(view.get(k) != newest.get(k) for k in source)
            or any(view["rows"][-1][k] != newest["rows"][-1][k] for k in tick)
            or not _ordered(view["rows"])
        ):
            raise _NoAnswer("unavailable", "trajectory_changed")
        if "asked_ns" in newest:
            view = dict(view, asked_ns=newest["asked_ns"])
            age = view["asked_ns"] - view["rows"][-1]["published_mono_ns"]
            if age < 0:
                raise _NoAnswer("unavailable", "incomparable_clock")
            packet["age_s"] = _clean(age / _NS)
        ask = dict(
            window_s=window_s, start_seq=start_seq, end_seq=end_seq, interval_a=interval_a,
            interval_b=interval_b, channel=channel, top_k=top_k,
        )  # fmt: skip
        answer = dict(packet, status="ok", **_OPERATIONS[operation](body, view, ask))
    except _NoAnswer as refusal:
        answer = dict(packet, **refusal.packet)
    except Exception as exc:
        logger.warning("body inquiry reader unavailable: %s", type(exc).__name__)
        answer = dict(packet, status="unavailable", reason="reader_unavailable")
    if answer.get("reason") != _OFF and _still(body):
        return answer
    return _off(packet)


def _still(body):
    try:
        _permitted(body)
        return True
    except Exception:
        logger.debug("the timebox ended while a question was being answered")
        return False


def _off(packet):
    return dict(operation=packet["operation"], status="unavailable", reason=_OFF)


def answer_text(operation="interval", *, body=None, **ask):
    """``inquire`` and ``render`` in one, if the text may still be given once it is written."""
    body = LIVE if body is None else body
    packet = inquire(operation, body=body, **ask)
    text = render(packet)
    return text if _still(body) else _json(_off(packet))


def _json(packet):
    text = json.dumps(packet, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return text.encode("utf-8", "replace").decode()  # a hardware name may be no valid text


def _shorter_name(address):
    """The longest name with its middle left out: its two ends say the most."""
    if not isinstance(address, dict):
        return None
    name = max(address, key=lambda key: len(_json(address[key])))
    text = address[name]
    if not isinstance(text, str) or len(text) <= _SHORTEST_NAME:
        return None
    keep = len(text) // 4
    return dict(address, **{name: f"{text[:keep]}…{text[-keep:]}"})


def _fewer_series(trace):
    names = [name for name, values in trace.items() if isinstance(values, list)]
    return {k: v for k, v in trace.items() if k != names[-1]} if names else None


def _fewer(name, end):
    """Drop one row: ``-1`` where the last matters least, ``0`` where the oldest is first."""

    def fewer(detail):
        if not isinstance(detail, dict) or not detail[name]:
            return None
        rows = list(detail[name])
        del rows[end]
        return dict(detail, **{name: rows})

    return fewer


# What an answer can lose, least needed first. The numbers it is about are not here.
_DETAIL = (
    ("address", _shorter_name),
    ("trace", _fewer_series),
    ("comovement_shifts", _fewer("rows", -1)),
    ("channel_shifts", _fewer("rows", -1)),
    ("moved", _fewer("rows", -1)),
    ("longest_gaps", _fewer("rows", -1)),
    ("hardware_transitions", _fewer("rows", 0)),
    ("dialogue_arrivals", _fewer("recent", 0)),
)


def render(packet):
    """The answer as JSON short enough to reach the planner whole.

    A cut result would be no JSON at all. Detail goes first, one step at a time, and
    ``trimmed`` names what was shortened. The rest is whole, or the answer says it is not.
    """
    text, trimmed = _json(packet), []
    for name, less in _DETAIL:
        while len(text) > PLANNER_EVIDENCE_BUDGET and name in packet:
            if (detail := less(packet[name])) is None:
                break
            trimmed = trimmed if name in trimmed else [*trimmed, name]
            packet = dict(packet, **{name: detail}, trimmed=trimmed)
            text = _json(packet)
    if len(text) > PLANNER_EVIDENCE_BUDGET:
        known = {k: packet[k] for k in ("operation", "as_of_seq") if k in packet}
        text = _json(dict(known, status="unavailable", reason="answer_too_long"))
    return text


__all__ = [
    "CONTRACT",
    "LIVE",
    "LiveBody",
    "Look",
    "answer_text",
    "asking",
    "inquire",
    "mark_look_delivered",
    "prepare_look",
    "presence_summary",
    "render",
]
