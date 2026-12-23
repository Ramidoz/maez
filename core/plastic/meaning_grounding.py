"""Host custody, privacy covering, and read-only recall shaping for ``meaning_ledger``.

The append-only ledger (``core.plastic.meaning_ledger``) holds speaker-scoped
bindings and rejections. This module manages turn custody, delivery settlement,
log/trace redaction of private owner phrases, and read-only recall shaping for
cues already recorded in the ledger.

Step 1 (2026-12-23): All hardcoded English phrasebooks, regex correction/reply
parsers, and scripted ``meaning_status`` prompt lines were removed. Natural
English text never auto-writes bindings or rejections here (Sept 10 Ruling 3).

Everything is off unless ``MAEZ_MEANING_LEDGER`` is enabled. An open pick lives
in this process only, and only until the owner's next message. No phrase is
ever logged. ADR 0019/0024/0039.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, time, datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import html
import logging
import re
import threading
import traceback
import unicodedata
import weakref
from zoneinfo import ZoneInfo

from core.plastic.meaning_ledger import (
    CorrectionEvent,
    PickReceipt,
    Resolution,
    TargetRef,
    cue_key,
    get_live_meaning_ledger,
    meaning_ledger_enabled,
)

logger = logging.getLogger("maez.meaning")

SPEAKER = "owner"
_MEMORY = ("memory_context", "memory_evidence")
_PHONETIC = "\u0250"  # phonetic extensions start here; keep struck-letter folding ASCII-scoped


def _window(target: TargetRef):
    """The exact calendar span recorded for ``target`` in the ledger."""
    from core.routing.temporal_cue import AbsoluteRecallWindow

    if target.start_date is None or target.end_date is None:
        return None
    tz = ZoneInfo(target.tz)
    first, last = date.fromisoformat(target.start_date), date.fromisoformat(target.end_date)
    start = datetime.combine(first, time.min, tz)
    end = datetime.combine(last + timedelta(days=1), time.min, tz) - timedelta(microseconds=1)
    method, label = (
        ("exact_date", f"matched by exact date ({first.isoformat()})")
        if first == last
        else ("month_window", f"matched by month window ({target.key})")
    )
    return AbsoluteRecallWindow(
        start.astimezone(timezone.utc), end.astimezone(timezone.utc), method, "high", label
    )


@dataclass(frozen=True)
class OpenPick:
    """A reading Maez put to the owner, open for the next message only. With no target the
    phrase itself is open: what was offered is already rejected."""

    cue: str = field(repr=False)
    scope: str
    target: TargetRef | None
    seq: int | None
    exchanges: tuple[str, ...] = ()
    messages: tuple[str, ...] = ()  # what the owner may be answering, in this same chat


# ---- private owner phrases never leave into logs or traces ---------------------------

# "Mum's" is one word, and the first letter of b'weeks' is another.
_WORD = re.compile(r"(?:(?:i|[^\W_]{2,})['‘’](?:s|t|d|m|ll|re|ve)|[^\W_]+)(?![^\W_])")
_CUT = re.compile(r"[\s+]*(?:$|\.\.\.|\\*['\"‘’“”](?!\w))|\\*['\"‘’“”]")
_PHRASE = "\0"
# What addresses, records and tracebacks turn letters into. Bytes are UTF-8 where they can be,
# and Latin-1 where they cannot. Latin-1 is also what a wrongly decoded page is made of.
# Every pattern here meets one backslash at a time: ``_uncoded`` has made one of each row of them.
_AT_CUT = r"(?=\s*$|…|\.\.\.|\\?['\"])"
_HALF = r"(?:%[0-9a-f]?|\\(?:x[0-9a-f]?|u[0-9a-f]{0,3})?)"
_CODED = re.compile(
    r"(?P<bytes>(?:%[0-9a-f]{2})+|(?:\\x[0-9a-f]{2})+|(?-i:[\x80-\xff]{2,}))"
    r"|\\u(?P<letter>00(?:0[0-9a-f]|10)[0-9a-f]{4}|[0-9a-f]{4})"
    r"|(?P<pair>[\ud800-\udbff][\udc00-\udfff])|(?P<name>&#?\w{1,31};)"
    rf"|\\(?:(?P<quote>['\"])|[nrt])|(?P<half>{_HALF}{_AT_CUT})",
    re.I,
)
_BROKEN_OFF = re.compile(rf"(?:{_HALF})?{_AT_CUT}", re.I)
_BYTE = re.compile(r"(?:%|\\x)(..)|[\x80-\xff]", re.I)

_Span = tuple[int, int]
_Read = tuple[str, list[_Span]]  # a reading of some text, and where each letter of it was
_Piece = tuple[int, int, str]  # where a word is in a reading, and the word


def _letter(raw: bytes, cut: bool) -> tuple[int, str]:
    """The first letter of some bytes, and how many it takes. Where the text was cut, the last
    ones may be only the beginning of a letter."""
    begun = False
    for size in range(1, 5):
        try:
            return size, raw[:size].decode()
        except UnicodeDecodeError as exc:
            begun = exc.reason == "unexpected end of data"
    return (len(raw), "") if cut and begun else (1, chr(raw[0]))


def _in_ones(read: _Read) -> _Read:
    """However many backslashes stand in a row, they say what one of them says."""
    text, spans = read
    said, where, at = [], [], 0
    for row in re.finditer(r"\\{2,}", text):
        start, end = row.span()
        said.append(text[at : start + 1])
        where += [*spans[at:start], (spans[start][0], spans[end - 1][1])]
        at = end
    return ("".join((*said, text[at:])), where + spans[at:]) if at else read


def _uncoded(read: _Read, cut: bool) -> _Read:
    """The reading with one layer of coding taken off."""
    text, spans = _in_ones(read)
    said, where, at = [], [], 0

    def put(letters: str, first: int, last: int) -> None:
        if letters:
            said.append(letters)
            where.extend([(spans[first][0], spans[last - 1][1])] * len(letters))
        elif where:
            where[-1] = (where[-1][0], spans[last - 1][1])

    for found in _CODED.finditer(text):
        start, end = found.span()
        said.append(text[at:start])
        where += spans[at:start]
        at, kind = end, found.lastgroup
        if kind == "bytes":
            parts = [*_BYTE.finditer(text, start, end)]
            raw = bytes(int(part[1], 16) if part[1] else ord(part[0]) for part in parts)
            broken_off, n = cut and _BROKEN_OFF.match(text, end) is not None, 0
            while n < len(raw):
                size, letter = _letter(raw[n : n + 4], broken_off)
                put(letter, parts[n].start(), parts[n + size - 1].end())
                n += size
        elif kind == "letter":
            put(chr(int(found[kind], 16)), start, end)
        elif kind == "pair":
            put(found[kind].encode("utf-16", "surrogatepass").decode("utf-16"), start, end)
        elif kind == "name":
            put(html.unescape(found[kind]), start, end)
        else:
            put(found["quote"] or " " if kind != "half" else "", start, end)
    return "".join((*said, text[at:])), where + spans[at:]


_WITH = re.compile(r"LATIN (?:SMALL|CAPITAL) LETTER ([A-Z]) WITH .+")


@lru_cache(maxsize=4096)
def _bare(letter: str) -> str:
    """One letter without its case and its marks, so that every spelling of it is the same."""
    if letter < _PHONETIC and (struck := _WITH.fullmatch(unicodedata.name(letter, ""))):
        letter = struck[1]  # "ø" and "ħ" do not come apart by themselves
    apart = unicodedata.normalize("NFKD", letter).upper().casefold()
    return "".join(c for c in apart if not unicodedata.category(c).startswith("M"))


def _readings(text: str) -> Iterable[_Read]:
    """The text as it stands, and as it was before anything coded its letters."""
    plain = text, [(n, n + 1) for n in range(len(text))]
    reads = [plain]
    if re.search(r"[%&\\\x80-\xff]", text):
        for cut in (False, True):
            read = plain
            for _ in range(4):  # an address in a record in a traceback, and one to spare
                before, read = read[0], _uncoded(read, cut)
                if read[0] == before:
                    break
            if all(read[0] != other for other, _ in reads):
                reads.append(read)
    for said, spans in reads:
        letters, where = [], []
        for letter, span in zip(said, spans, strict=True):
            if bare := _bare(letter):
                letters.append(bare)
                where += [span] * len(bare)
            elif where:
                where[-1] = (where[-1][0], span[1])  # a mark goes with its letter
        yield "".join(letters), where


def _pieces(text: str) -> list[_Piece]:
    return [(*w.span(), re.sub(r"['‘’]s$", "", w.group())) for w in _WORD.finditer(text)]


def _begins(text: str, found: list[_Piece], at: int, cue: list[str]) -> int:
    """How many words from here on are this phrase, whole or cut short where the text is cut."""
    n = 0
    while n < min(len(found) - at, len(cue)) and found[at + n][2] == cue[n]:
        n += 1
    if n == len(cue):
        return n
    n += at + n < len(found) and cue[n].startswith(found[at + n][2])
    # A first word alone has to say enough. A letter of another alphabet says more than one of ours.
    enough = n > 1 or n and len(found[at][2].encode()) > 3
    return n if enough and _CUT.match(text, found[at + n - 1][1]) else 0


def _folded(text: str, cues: list[list[str]]) -> list[_Piece]:
    """The words of a reading, with each of these phrases as one word."""
    found, line, at = _pieces(text), [], 0
    while at < len(found):
        n = next(filter(None, (_begins(text, found, at, cue) for cue in cues)), 0)
        line.append((found[at][0], found[at + n - 1][1], _PHRASE) if n else found[at])
        at += n or 1
    return line


class _Private:
    """What one owner message must not leave behind: its phrases, and any three words in a row
    of it."""

    def __init__(self, said: str, cues: Iterable[str]):
        words = {
            tuple(word for *_, word in _pieces(text)) for cue in cues for text, _ in _readings(cue)
        }
        self.cues = sorted(map(list, filter(None, words)), key=len, reverse=True)
        lines = [[word for *_, word in _folded(text, self.cues)] for text, _ in _readings(said)]
        self.size = min(3, len(lines[0]))
        self.runs = {
            tuple(his[n : n + self.size]) for his in lines for n in range(len(his) - self.size + 1)
        }

    def _quotes(self, text: str, run: list[_Piece]) -> bool:
        words = tuple(word for *_, word in run)
        if not self.size or len(run) < self.size or words in self.runs:
            return bool(self.size and len(run) == self.size)
        return bool(_CUT.match(text, run[-1][1])) and any(
            words[:-1] == his[:-1] and his[-1].startswith(words[-1]) for his in self.runs
        )

    def _found(self, text: str) -> Iterable[tuple[int, int, str]]:
        """Where the private words are in one reading, and what to put there."""
        line = _folded(text, self.cues)
        his = set()
        for n in range(len(line)):
            if self._quotes(text, line[n : n + self.size]):
                his.update(range(n, n + self.size))
        n = 0
        while n < len(line):
            last = n
            while n in his and last + 1 in his:
                last += 1
            if n in his or line[n][2] == _PHRASE:
                yield line[n][0], line[last][1], "[withheld]" if n in his else "[phrase]"
            n = last + 1

    def without(self, text: str) -> str:
        found = sorted(
            (where[start][0], where[end - 1][1], label)
            for read, where in _readings(text)
            for start, end, label in self._found(read)
        )
        spans = []
        for start, end, label in found:
            if spans and start < spans[-1][1]:  # the same words, in another reading
                start, before, other = spans.pop()
                end, label = max(end, before), max(label, other)
            spans.append((start, end, label))
        kept, at = [], 0
        for start, end, label in spans:
            kept += text[at:start], label
            at = end
        return "".join((*kept, text[at:]))


# Every turn still in someone's hands, on whatever thread. Replaced whole, never changed, so a
# reader needs no lock and one turn's end can never uncover another.
_IN_HAND: tuple[weakref.ref, ...] = ()
_HAND = threading.Lock()


def _cover(record: logging.LogRecord) -> None:
    turns = [turn for ref in _IN_HAND if (turn := ref()) is not None]
    if not turns:
        return
    try:
        if not meaning_ledger_enabled():
            return  # switched off since
        said = record.getMessage()
        error = record.exc_text or ""
        if record.exc_info:
            error = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
        cleaned, cleared = said, error
        for turn in turns:
            cleaned, cleared = turn.withhold(cleaned), turn.withhold(cleared)
    except Exception as exc:  # a line that cannot be read cannot be cleared
        record.msg, record.args = f"[withheld: {type(exc).__name__}]", ()
        record.exc_info = record.exc_text = None
        return
    if cleaned != said:
        record.msg, record.args = cleaned, ()
    if cleared != error:
        record.exc_info, record.exc_text = None, cleared


class _Covering:
    """A log record factory around the one that was there before. Put aside, it only passes
    records through, because somebody else may have built on it."""

    def __init__(self, base):
        self.base, self.active = base, True

    def __call__(self, *args, **kwargs):
        record = self.base(*args, **kwargs)
        if self.active and _IN_HAND:
            _cover(record)
        return record


_HOOK: _Covering | None = None  # the one that is ours now


def _hold(turn: "MeaningTurn") -> None:
    """From here until nothing holds this turn any more, no log line on any thread quotes it.

    Memory and the web search write their query out, and so does many an error. Whatever
    factory is there now is the one to go around: somebody may have put in their own since.
    With the ledger off there is never one of ours: ``let_go``.
    """
    global _IN_HAND, _HOOK
    with _HAND:
        _IN_HAND = (*(ref for ref in _IN_HAND if ref() is not None), weakref.ref(turn))
        before, current = _HOOK, logging.getLogRecordFactory()
        if current is before:
            return
        _HOOK = _Covering(current)
        logging.setLogRecordFactory(_HOOK)
        if before is not None:
            before.active = False


# ---- one owner turn ------------------------------------------------------------------


_Ordinal = tuple[int, int]


@dataclass
class _Ram:
    """What is waiting between one owner message and the next. ``turns`` counts messages
    in a chat, so it is also the order they arrived in. An answer is known by its chat and its
    turn; ``closed`` are those whose delivery is over, whatever is still being written.

    ``generation`` counts how often it was switched off. It is the first half of every ordinal,
    so nothing begun before can be taken for something begun after. It changes only with both
    locks held, ``commits`` first: whoever holds one of them can rely on it."""

    generation: int = 0
    picks: dict[str, OpenPick] = field(default_factory=dict)
    turns: dict[str, _Ordinal] = field(default_factory=dict)
    staged: dict[tuple[str, str], tuple["MeaningTurn", PickReceipt]] = field(default_factory=dict)
    closed: set[tuple[str, str]] = field(default_factory=set)
    last: dict[str, "MeaningTurn"] = field(default_factory=dict)
    kept: dict[tuple[str, str, str], _Ordinal] = field(default_factory=dict)
    unmatched: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    commits: threading.Lock = field(default_factory=threading.Lock)


_RAM = _Ram()


def let_go() -> None:
    """Switched off while running: nothing of it stays, not even the name of a phrase. What was
    open or under way does not come back when it is switched on again. What is being written to
    the ledger at this moment was begun before, and is waited for. Somebody else's record
    factory stays where it is."""
    global _IN_HAND, _HOOK
    with _RAM.commits, _RAM.lock:
        _RAM.generation += 1
        for held in (_RAM.picks, _RAM.turns, _RAM.staged, _RAM.closed, _RAM.last, _RAM.kept):
            held.clear()
        with _HAND:  # in the same step, or a message right after this would lose its cover
            _IN_HAND = ()
            if _HOOK is not None:
                if logging.getLogRecordFactory() is _HOOK:
                    logging.setLogRecordFactory(_HOOK.base)
                _HOOK.active = False
                _HOOK = None


def _still_on(ordinal: _Ordinal) -> bool:
    """Whether it is on, and was not switched off since that message. ``let_go`` waits for
    whoever holds ``commits`` or ``lock``, so ask there before leaving anything behind."""
    return meaning_ledger_enabled() and ordinal[0] == _RAM.generation


def take_open_pick(chat_id) -> tuple[OpenPick | None, _Ordinal]:
    """Call once per owner message, first. Whatever the message is, it uses the pick up."""
    chat = str(chat_id)
    with _RAM.lock:
        _, before = _RAM.turns.get(chat, (0, 0))
        _RAM.turns[chat] = ordinal = (_RAM.generation, before + 1)
        # An answer still undelivered when the owner writes again was never put to them.
        for known in (_RAM.staged, _RAM.closed):
            for key in [key for key in known if key[0] == chat]:
                known.pop(key) if known is _RAM.staged else known.discard(key)
        _RAM.last.pop(chat, None)
        return _RAM.picks.pop(chat, None), ordinal


def unmatched_after_pick() -> int:
    """Owner messages that directly followed a pick and carried no correction. Never stored."""
    return _RAM.unmatched


class _SwitchedOff(Exception):
    """Since the message arrived. What came first and what came after is no longer known."""


def _commit(ledger, event: CorrectionEvent, chat: str, ordinal: _Ordinal):
    """Keep a structured correction, unless a newer one arrived first for the same cue."""
    key = (chat, cue_key(event.cue), event.scope)
    with _RAM.commits:
        if not _still_on(ordinal):
            raise _SwitchedOff
        if _RAM.kept.get(key, ordinal) > ordinal:
            logger.info("meaning correction not kept: a newer one came first")
        else:
            seq = ledger.record_correction(event, owner_authenticated=True)
            _RAM.kept[key] = ordinal
            logger.info("meaning correction kept operation=%s seq=%d", event.operation, seq)
        return ledger.snapshot()


def _leave_open(turn: "MeaningTurn", pick: OpenPick) -> None:
    with _RAM.lock:
        if _RAM.turns.get(turn.chat_id) == turn.ordinal:
            _RAM.picks[turn.chat_id] = pick


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def withheld(text: str) -> str:
    """What a log or a trace keeps of an owner message about a phrase."""
    return f"[withheld utterance_sha256={_digest(text)}]"


@dataclass(eq=False, repr=False)
class MeaningTurn:
    """What one owner message resolves to under the ledger. Passed by hand, never ambient."""

    turn_id: str
    chat_id: str
    ordinal: _Ordinal
    # Each cue matched in the ledger, with its own resolution. One cue never answers for another.
    readings: tuple[tuple[str, Resolution], ...]
    scope: str = "standing"
    seq: int | None = None  # the snapshot's; None only after a write that failed
    correction: CorrectionEvent | None = None
    said: str = ""
    dated: bool = False  # message names an explicit date itself, which decides what is read
    offered: TargetRef | None = None
    alternatives: tuple[TargetRef, ...] = ()
    _held_back: dict = field(default_factory=dict)

    def __post_init__(self):
        results = [result for _, result in self.readings]
        states = {result.state for result in results}
        self.targets = tuple(dict.fromkeys(r.target for r in results if r.target is not None))
        self.rejected = tuple(dict.fromkeys(t for r in results for t in r.rejected))
        self.mistaken = {i for r in results for i in r.rejected_exchange_ids}
        # Several cues are bound only when they are bound to one and the same target.
        one = len(states) == 1 and len(self.targets) < 2
        self.state = "NONE" if not results else states.pop() if one else "SPLIT"
        self.target = self.targets[0] if self.state == "BOUND" else None
        cues = {c for c in (self.cue, *(cue for cue, _ in self.readings)) if c}
        self._private = _Private(self.said, cues)

    def __repr__(self):
        return f"MeaningTurn(state={self.state}, write_failed={self.write_failed})"

    @property
    def write_failed(self) -> bool:
        return self.seq is None

    @property
    def window(self):
        """The calendar window this turn resolves to, while still switched on."""
        on = self.target and not self.dated and _still_on(self.ordinal)
        return _window(self.target) if on else None

    @property
    def cue(self) -> str:
        """The primary cue for this turn, if any."""
        if self.readings:
            return self.readings[0][0]
        return self.correction.cue if self.correction is not None else ""

    @property
    def suppressed(self) -> tuple[dict, ...]:
        return tuple(self._held_back.values())

    def withhold(self, value):
        """The same text without this message's phrases or its words. In a record, every text."""
        if isinstance(value, str):
            return self._private.without(value)
        if isinstance(value, dict):
            return {key: self.withhold(one) for key, one in value.items()}
        return [*map(self.withhold, value)] if isinstance(value, (list, tuple)) else value

    def recall(self, memory, query: str) -> tuple[dict, dict]:
        """(evidence, context) under this meaning. The store itself is never touched."""
        if (rows := self._taught_days(memory, query)) is not None:
            return {tier: [] for tier in rows}, rows
        evidence, context = memory.recall_for_telegram_living(query, record_recalls=False)
        sifted = self._sifted((evidence, "memory_evidence"), (context, "memory_context"))
        return tuple(sifted or (evidence, context))

    def recall_plain(self, memory, query: str) -> dict:
        """``recall`` for a caller that wants the older recall's one set of rows."""
        if (rows := self._taught_days(memory, query)) is not None:
            return rows
        return self.shape(memory.recall_for_telegram(query))

    def _taught_days(self, memory, query: str) -> dict | None:
        """The rows of exactly the taught calendar span, when bound.

        Switched off while they were being read, there are none, and ordinary recall is right.
        """
        if (window := self.window) is None:
            return None
        topic = self.cue if self.correction else query
        _none, dated = memory._absolute_date_recall(topic, window)
        # With nothing in the window the reader offers undated rows. They are not it.
        kept = {
            tier: [r for r in rows if r["metadata"].get("date_confirmed")]
            for tier, rows in dated.items()
        }
        if (sifted := self._sifted((kept, "memory_context"))) is None:
            return None
        return sifted[0]

    def shape(self, rows_by_tier: dict, source_type: str = "memory_context") -> dict:
        """The same rows without those this meaning rules out. Core anchors always stay."""
        return (self._sifted((rows_by_tier, source_type)) or [rows_by_tier])[0]

    def _sifted(self, *sets: tuple[dict, str]) -> list[dict] | None:
        """Each set of rows without what this meaning rules out, and a receipt for every row
        held back. None when it was switched off before all of that was done."""
        window, sifted, held = self.window, [], {}
        tiers = ("daily", "raw") if window or self.rejected or self.mistaken else ()
        for rows_by_tier, source_type in sets:
            kept = {**rows_by_tier, **{tier: [] for tier in tiers}} if tiers else rows_by_tier
            for tier in tiers:
                for row in rows_by_tier.get(tier) or ():
                    reason = self._ruled_out(row, tier, window)
                    if reason is None:
                        kept[tier].append(row)
                        continue
                    text = str(row.get("content") or "").strip()
                    held[str(row.get("id"))] = {
                        "item_id": str(row.get("id")),
                        "reason": reason,
                        "source_type": source_type,
                        # The date the owner named had found this row, so it did not come up empty.
                        "dated": (row.get("metadata") or {}).get("date_confirmed") is True,
                        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
                    }
            sifted.append(kept)
        if not _still_on(self.ordinal):
            return None
        self._held_back.update(held)
        return sifted

    def _ruled_out(self, row: dict, tier: str, window) -> str | None:
        from memory.memory_manager import memory_time_for_row

        def within(target):
            return bool(day and target.start_date) and target.start_date <= day <= target.end_date

        day = memory_time_for_row(row, tier=tier)["local_date"]
        if str(row.get("id")) in self.mistaken:
            return "meaning_rejected_exchange"
        if any(map(within, self.targets)):
            return None  # what one phrase does not mean, another one may
        if window is not None:
            return "meaning_outside_span"
        return "meaning_rejected_span" if any(map(within, self.rejected)) else None


def open_meaning_turn(
    *,
    text: str,
    chat_id,
    turn_id: str,
    opening,
    owner_authenticated: bool,
    plain: bool = False,
    quoting=None,
    action_referents=(),
    correction: CorrectionEvent | None = None,
) -> MeaningTurn | None:
    """Resolve one authenticated owner message against a single ledger snapshot.

    No English phrasebook or regex parser runs on ``text``. Only cues already
    present in the ledger are resolved, unless a caller explicitly supplies a
    structured ``correction`` event.
    """
    del plain, action_referents  # retained in signature for ingress callers
    if not meaning_ledger_enabled():
        let_go()
        return None
    if owner_authenticated is not True:
        return None
    (pick, ordinal), chat = opening, str(chat_id)
    if pick is not None and quoting is not None:
        there, message = map(str, quoting)
        if there != chat or message not in pick.messages:
            pick = None  # answering a quoted message that was not the open pick
    event = correction
    if event is None and pick is not None:
        with _RAM.lock:
            _RAM.unmatched += 1
    turn = dict(turn_id=turn_id, chat_id=chat, ordinal=ordinal, said=text, correction=event)
    try:
        ledger = get_live_meaning_ledger()
        if ledger is None:
            return None
        view = ledger.snapshot() if event is None else _commit(ledger, event, chat, ordinal)
    except Exception as exc:
        # The class only. An error may quote what was said.
        logger.warning("meaning ledger unavailable: %s", type(exc).__name__)
        return _in_hand(MeaningTurn(**turn, readings=())) if event is not None else None

    scope, dated = "standing", False
    if event is not None:
        cues, scope = (event.cue,), event.scope
    else:
        from core.routing.temporal_cue import absolute_recall_cue

        # An explicit date named by the owner decides what is read; rejected spans still apply.
        dated = absolute_recall_cue(text).window is not None
        try:
            cues = view.resolve(text, speaker_id=SPEAKER).matched_cues
        except ValueError:
            return None
        if not cues:
            return None
    readings = tuple((c, view.resolve_cue(c, scope=scope, speaker_id=SPEAKER)) for c in cues)
    opened = MeaningTurn(
        **turn,
        readings=readings,
        scope=scope,
        seq=view.ledger_seq,
        dated=dated,
    )
    if not _in_hand(opened):
        return None
    return opened


def _in_hand(turn: MeaningTurn) -> MeaningTurn | None:
    """This turn, covered from here on and kept until the next message: an answer still on its
    way out can be logged too. Switched off since that message, there is none, and nothing is
    left of it."""
    with _RAM.lock:
        if not _still_on(turn.ordinal):
            return None
        _hold(turn)
        if _RAM.turns.get(turn.chat_id) == turn.ordinal:
            _RAM.last[turn.chat_id] = turn
    return turn


def stage_pick(
    turn: MeaningTurn,
    *,
    reply: str,
    own_text: str,
    model_text: str,
    finish_reason,
    audited,
    own_words,
    exchange_ids: Iterable,
    receipts: Iterable,
) -> bool:
    """Hold an explicitly offered reading until the audited reply is delivered.

    Checks custody and delivery invariants only (finished, audited, own words,
    non-empty exchanges, used frame receipt). No English reply-grammar matching.
    """
    exchanges, key = tuple(exchange_ids), (turn.chat_id, turn.turn_id)
    if (
        turn.offered is None
        or not turn.cue
        or not meaning_ledger_enabled()
        or finish_reason != "stop"
        or audited is not True
        or own_words is not True
        or not exchanges
        or not all(exchanges)
        or not all(isinstance(t, str) and t.strip() for t in (model_text, own_text, reply))
    ):
        return False
    used = next((r for r in receipts if r.disposition == "used"), None)
    if used is None:
        return False
    delivered = [i for i in used.items if i.delivered]
    receipt = PickReceipt(
        event_id=f"pick:{turn.turn_id}",
        speaker_id=SPEAKER,
        scope=turn.scope,
        cue=turn.cue,
        selected=turn.offered,
        alternatives=turn.alternatives,
        delivered_ids=tuple(i.item_id for i in delivered if i.source_type in _MEMORY),
        exchange_ids=tuple(map(str, exchanges)),
        reply_digest=_digest(reply.strip()),
    )
    with _RAM.lock:
        if _RAM.turns.get(turn.chat_id) != turn.ordinal or key in _RAM.closed:
            return False
        _RAM.staged[key] = (turn, receipt)
        return True


def awaiting_delivery(chat_id, turn_id: str) -> bool:
    with _RAM.lock:
        return (str(chat_id), turn_id) in _RAM.staged


def settle_delivery(chat_id, turn_id: str, delivered) -> int | None:
    """Close this turn's answer, and record the pick if exactly the staged reply is now in the
    chat. ``delivered`` is what the platform saw arrive, whole, or None. Without a staged reply
    this touches no disk.
    """
    key = (str(chat_id), turn_id)
    messages = _arrived(delivered, key[0])
    with _RAM.lock:
        if key[0] in _RAM.turns:
            _RAM.closed.add(key)  # called off or not, nothing written later belongs to it
        turn, receipt = _RAM.staged.pop(key, (None, None))
    if turn is None or not messages or _digest(delivered.text.strip()) != receipt.reply_digest:
        return None
    ledger, seq = get_live_meaning_ledger(), None
    with _RAM.commits:
        if ledger is not None and _still_on(turn.ordinal):
            seq = ledger.record_pick(receipt)
    if seq is not None:
        pick = (receipt.cue, receipt.scope, receipt.selected, seq, receipt.exchange_ids)
        _leave_open(turn, OpenPick(*pick, messages=messages))
    elif not meaning_ledger_enabled():
        let_go()
    return seq


def _arrived(delivered, chat: str) -> tuple[str, ...]:
    """The numbers the platform gave this message in that chat, each written the one way there
    is, or none when this is not such a message."""
    if delivered is None or delivered.chat_id != chat or not isinstance(delivered.text, str):
        return ()
    given = delivered.message_ids or ()
    numbers = [i.lstrip("0") for i in given if isinstance(i, str)]
    real = all(re.fullmatch(r"[0-9]{1,19}", number) for number in numbers)
    return tuple(numbers) if real and len(set(numbers)) == len(given) else ()


def presence_counts() -> dict[str, int] | None:
    """Three numbers for the presence file. Never a phrase, and never an error."""
    if not meaning_ledger_enabled():
        return None
    try:
        ledger = get_live_meaning_ledger()
        counts = ledger.counts() if ledger is not None else None
    except Exception as exc:
        logger.debug("meaning counts unavailable: %s", type(exc).__name__)
        return None
    return counts and {key: counts[key] for key in ("bindings", "corrections", "picks")}
