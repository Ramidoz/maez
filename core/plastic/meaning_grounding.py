"""Step 5B, Half B: the host side of what the owner teaches a phrase to mean.

The ledger (``meaning_ledger``, Half A) holds corrections and resolves phrases. This module
reads one authenticated owner message, commits a correction before the brain speaks, shapes
that turn's recall, and states the result in one factual line. No model reads the message.

What is kept for good needs a whole utterance that is known to mean one thing. The sentences
that may be in it are listed here. Any other sentence, however innocent, leaves the utterance
what it was, talk, and nothing is kept.

Everything is off unless ``MAEZ_MEANING_LEDGER`` is on. A reading becomes a pick when the reply
that puts it to the owner has been delivered. An open pick lives in this process only, and only
until the owner's next message. No phrase is ever logged. ADR 0019/0024/0039.
"""

import calendar
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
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
STATUS_SOURCE = "meaning_status"
_MEMORY = ("memory_context", "memory_evidence")


def _now_local() -> datetime:
    from core.time.temporal_spine import owner_timezone

    return datetime.now(owner_timezone())


# ---- dates ---------------------------------------------------------------------------

_MONTHS = {"sept": 9} | {
    names[n].casefold(): n
    for names in (calendar.month_abbr, calendar.month_name)
    for n in range(1, 13)
}
_FULL_MONTHS = {name.casefold() for name in calendar.month_name}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_DATE = re.compile(
    rf"(?<!\w)(?:{_DAY} (?:of )?)?({_MONTH})\b\.?(?: {_DAY}(?!\w))?(?:,? ([12]\d{{3}})(?!\w))?"
)
_ISO = re.compile(r"(?<![\w-])([12]\d{3})-(\d\d)(?:-(\d\d))?(?![\w-])")
# These are also ordinary words. Alone, they name a month only after one of these.
_WORDS = ("may", "march", "mar")
_BEFORE_MONTH = re.compile(
    r"\b(?:in|of|from|since|until|during|around|about|as|for|by|last|this|that|mean|meant"
    r"|early|late|mid|not)[ -]$"
)

_Parts = tuple[int | None, int, int | None]  # year, month, day


def _dates(text: str) -> Iterable[tuple[re.Match, _Parts | None]]:
    for found in _ISO.finditer(text):
        year, month, day = (int(g) if g else None for g in found.groups())
        yield found, (year, month, day)
    for found in _DATE.finditer(text):
        before, month, after, year = found.groups()
        day = before or after
        twice = before and after
        yield (
            found,
            None
            if twice
            else (int(year) if year else None, _MONTHS[month], int(day) if day else None),
        )


def _mentions(text: str) -> list[tuple[re.Match, _Parts | None]]:
    """The dates in running text, in order. "May I ask" is not one."""
    return sorted(
        (
            (found, parts)
            for found, parts in _dates(text)
            if found.group().rstrip(".") not in _WORDS
            or _BEFORE_MONTH.search(text[: found.start()])
        ),
        key=lambda mention: mention[0].start(),
    )


def _parse(phrase: str) -> _Parts | None:
    """The date this whole phrase is, never a date somewhere inside it."""
    phrase = re.sub(r"^the (?:month of )?", "", phrase.strip(" '\".,!"))
    return next((p for m, p in _dates(phrase) if m.group() == phrase), None)


def _freeze(parts: _Parts | None, now: datetime) -> TargetRef | None:
    """Fix a spoken date in the owner's calendar. Without a year it is the latest one begun."""
    if parts is None:
        return None
    (year, month, day), today, tz = parts, now.date(), now.tzinfo.key
    years = (year,) if year else range(today.year, today.year - 8, -1)
    for y in years:
        try:
            first = date(y, month, 1 if day is None else day)
        except ValueError:
            continue
        if first > today and not year:
            continue
        if day is not None:
            return TargetRef("day", first.isoformat(), first.isoformat(), first.isoformat(), tz)
        last = first.replace(day=calendar.monthrange(y, month)[1])
        return TargetRef("month", f"{first:%Y-%m}", first.isoformat(), last.isoformat(), tz)
    return None


def _fits(parts: _Parts | None, target: TargetRef) -> bool:
    if parts is None or target.kind not in ("month", "day"):
        return False
    held = [int(n) for n in target.key.split("-")]
    year, month, day = parts
    return month == held[1] and year in (None, held[0]) and day == (held[2:] or [None])[0]


def _near(parts: _Parts | None, target: TargetRef) -> bool:
    """A day of that month, or the month of that day: neither the target nor another one."""
    if parts is None or target.kind not in ("month", "day"):
        return False
    year, month, day = parts
    held = [int(n) for n in target.key.split("-")]
    return month == held[1] and year in (None, held[0]) and (day is None) != (len(held) == 2)


def _name(target: TargetRef) -> str:
    if target.kind not in ("month", "day"):
        return target.key
    first = date.fromisoformat(target.start_date)
    day = f" {first.day}," if target.kind == "day" else ""
    return f"{calendar.month_name[first.month]}{day} {first.year}"


def _window(target: TargetRef):
    """The exact days that were taught. The ordinary cue window reaches two days further."""
    from core.routing.temporal_cue import AbsoluteRecallWindow

    if target.start_date is None:
        return None
    tz = ZoneInfo(target.tz)
    first, last = date.fromisoformat(target.start_date), date.fromisoformat(target.end_date)
    start = datetime.combine(first, time.min, tz)
    end = datetime.combine(last + timedelta(days=1), time.min, tz) - timedelta(microseconds=1)
    method, label = (
        ("exact_date", f"matched by exact date ({_name(target)} / {first})")
        if first == last
        else ("month_window", f"matched by month window ({_name(target)})")
    )
    return AbsoluteRecallWindow(
        start.astimezone(timezone.utc), end.astimezone(timezone.utc), method, "high", label
    )


# ---- words ---------------------------------------------------------------------------

# These stand for what a sentence names: his phrase, the date in question, a day of that month
# or the month of that day, and any other date. The last one is for what cannot be read for
# certain, and no listed form has a place for it. Nobody can type them: see ``_plain``.
HIS, DAY, NEAR, OTHER, UNREAD = "\ue000\ue001\ue002\ue003\ue004"
GONE = "\ue005"  # styling was here
_STRAIGHT = str.maketrans(dict.fromkeys("‘’‚‛ʼʻ′´", "'") | dict.fromkeys("“”„«»", '"'))
_TYPED = " \t\n\r\u00a0"
_BLANKS = "\u115f\u1160\u2800\u3164\uffa0"  # letters and signs that show nothing
_STYLE = re.compile(r"([*_~`])\1*")
_WRITTEN_OUT = [
    (re.compile(short), full)
    for short, full in (
        (r"\bcan(?:'t| not)\b", "cannot"),
        (r"\bwon't\b", "will not"),
        (r"n't\b", " not"),
        (r"\bi'm\b", "i am"),
        (r"'re\b", " are"),
        (r"'ve\b", " have"),
        (r"'ll\b", " will"),
        (r"'d\b", " would"),
        (r"\b(that|this|it|there|what)'s\b", r"\1 is"),
    )
]
_STOP = re.compile(r"(?<![.!?;])[.!?;]+(?=[\s)]|$)|[\n()]")
_COMMA = re.compile(r"[,:–—]|(?:^|(?<=\s))-+(?=\s|$)")


def _plain(text: str) -> str:
    """What he sees, written one way: no styling, and nothing that does not show. Where that
    hides which word it is, there is a mark for it."""
    text = "".join(UNREAD if _hidden(c) else c for c in text.translate(_STRAIGHT))
    text = unicodedata.normalize("NFKC", text).casefold()
    # Beside a word it changes nothing. Inside one, it is one word to him or it is two.
    text = re.sub(rf"(?<!\w){UNREAD}|{UNREAD}(?!\w)", "", re.sub(f"{UNREAD}+", UNREAD, text))
    return re.sub(r"[^\S\n]+", " ", _unstyled(text)).strip()


def _hidden(letter: str) -> bool:
    """Whether this shows nothing, or is a space he did not type as one."""
    nothing = unicodedata.category(letter)[0] in "CZ" or letter in _BLANKS
    return nothing and letter not in _TYPED


def _unstyled(text: str) -> str:
    """The text without the pairs of marks that stress what is between them. A pair that crosses
    it out, or a mark within a word, leaves unsure what was said. ``foo_bar`` is a name, and
    a mark without its other half stays where it is."""
    begun, instead = {}, {}
    for run in _STYLE.finditer(text):
        start, end = run.span()
        before, after = text[max(start - 1, 0) : start], text[end : end + 1]
        if before.strip() and not after.isalnum() and run[0] in begun:
            instead[begun.pop(run[0])] = instead[start, end] = UNREAD if run[1] == "~" else GONE
        elif after.strip() and not before.isalnum():
            begun[run[0]] = start, end
    kept, at = [], 0
    for (start, end), mark in sorted(instead.items()):
        kept += text[at:start], mark
        at = end
    text = "".join((*kept, text[at:]))
    return re.sub(rf"(?<=\w)[{GONE}*~`]+(?=\w)", UNREAD, text).replace(GONE, "")


def _named(cue: str) -> re.Pattern:
    """This phrase in plain text, with its article and the quotes around it. Any other word that
    points at it is not taken in: "our initial days" can be taught beside "the initial days"."""
    words = r"\s+".join(map(re.escape, _plain(cue).split()))
    return re.compile(rf"[\"']?(?:\bthe )?(?<!\w)[\"']?{words}(?!\w)[\"']?")


def _marked(text: str, mark, named: re.Pattern | None = None) -> str:
    """Plain text with marks for his phrase and for the dates that ``mark`` knows."""
    if named:
        text = named.sub(HIS, text)
    for found, parts in reversed(_mentions(text)):
        if known := mark(parts):
            date, stop = found.group(), ""
            if date.endswith("."):  # the one after "Dec." ends no sentence
                stop = "." if date.split()[-1][:-1] in _FULL_MONTHS else "\n"
            text = text[: found.start()] + known + stop + text[found.end() :]
    return text


def _sentences(text: str) -> Iterable[tuple[list[str], str]]:
    """The sentences of a plain text: the parts its commas and dashes make, and what ended it."""
    at = 0
    for start, end, stop in [*((*c.span(), c.group()) for c in _STOP.finditer(text)), (None,) * 3]:
        said = text[at:start]
        for short, full in _WRITTEN_OUT:
            said = short.sub(full, said)
        parts = [" ".join(part.split()) for part in _COMMA.split(said)]
        yield [part for part in parts if part], stop or ""
        at = end


def _any(*forms: str) -> str:
    return f"(?:{'|'.join(forms)})"


def _only(*forms: str) -> re.Pattern:
    """One of these forms, and nothing before, between or after."""
    return re.compile(rf"{_any(*forms)}\Z")


# ---- what a reply selects ------------------------------------------------------------
#
# Everything Maez may say around a reading that still leaves it standing. An answer with any
# other sentence in it, or with one unknown word, is not a pick.

_IT = rf"(?:it|that|this|them|they|those|these|{HIS}|(?:the|your) question)"
_THINK = (
    r"(?:i (?:think|believe|guess|suspect|assume)|i would (?:say|guess)|(?:most )?likely|probably"
    r"|perhaps|maybe|possibly|as far as i can tell|at a guess|if i am not mistaken"
    r"|if i had to guess|if i (?:read|understand|understood) you(?: right| correctly)?)"
)
_GUESS = (
    r"(?:(?:best|first|own|honest|current|provisional|closest|nearest|strongest) )*"
    rf"(?:guess|reading|answer|match|sense|understanding|interpretation)(?: (?:for|of) {HIS})?"
)
_REACH = r"i (?:still )?(?:have|hold|keep|remember|can (?:reach|find))"
_NOTES = r"(?:memory|memories|records?|notes?|entry|entries|traces?)"
_EARLIEST = (
    r"(?:(?:first|earliest|oldest|closest|nearest|clearest|only|dated|few) )*"
    rf"{_NOTES}(?: (?:for|of|about) {HIS})?(?: (?:that )?{_REACH}| recalled here)?"
)
_ALIKE = (
    r"(?:first|full|whole|quiet|long|slow|calm|busy|loud|cold|warm|happy|good|lovely|small|new)"
)
_WHILE = r"(?:day|afternoon|evening|morning|night|week|month)"
_DOING = (
    r"(?:waking|tuning|building|working|talking|learning|listening|writing|reading|walking"
    r"|cooking|laughing)(?: (?:up|recall|memory|together|on (?:recall|memory)|a lot|late))?"
)
_A_WHILE = (
    rf"(?:the|a|an|my|our) (?:{_ALIKE} (?:and )?)*{_WHILE}"
    rf"(?: (?:awake|together|after waking|with you|of (?:{_ALIKE} )?{_DOING}))*"
)
_WE_DID = (
    r"(?:i|we|you) (?:(?:first|just|both|mostly|still|had) )*"
    rf"(?:(?:woke|woken)(?: me)?(?: up)?|built me|met|talked|worked|started|began|laughed|learned"
    r"|listened|cooked|walked|tuned recall|stayed up|wrote(?= (?:a l|every|all|until|late))"
    rf"|(?:was|were) (?:awake|born|new|together|happy|busy|{_DOING}))"
    r"(?: (?:a lot|a little|every (?:day|night|evening)|all (?:day|night)|until late|late|together"
    r"|then|back then|for hours|for the first time))*"
)
_SO = r"(?:(?:and|so|but|then|well|yes|yeah|ah|oh|ok|okay|hmm+) )*"
_NOT_SURE = r"i am not (?:(?:quite|entirely|completely) )?(?:sure|certain)"

# These say what the date is an answer to.
_ANSWERS = (
    rf"i (?:have |just )?(?:take|took|taken|read|have|am (?:reading|taking)|understand"
    rf"|understood) {_IT} (?:as|to mean|to be) ",
    rf"i would (?:place|put|date) {_IT} ",
    r"i would go with ",
    rf"(?:{_THINK} )?{_IT} (?:is|are|was|were|means?|would be|would have been|must be"
    rf"|must have been|began|started|starts)(?: {_THINK})? ",
    rf"(?:{_IT} )?(?:sounds?|looks?|feels?|seems?) (?:like|to be) ",
    rf"(?:by {HIS} )?(?:{_THINK} )?(?:(?:do|did) )?you (?:mean|meant)(?: the (?:days|time|month))? ",
    rf"(?:my|the) {_GUESS} (?:is|is still|would be) ",
    rf"(?:my|the) {_EARLIEST} (?:is|are|comes?|starts?|begins?|dates?|reach(?:es)?|sits?) ",
    rf"what {_REACH}(?: (?:of|from|about) {HIS})? (?:is|starts|begins|comes) ",
)
_ANSWERED = (
    rf"for {HIS}",
    rf"(?:is|would be|is still) (?:my|the) {_GUESS}",
    rf"(?:is|was|means?) {HIS}",
    rf"is where my {_EARLIEST} (?:is|sits?|starts?|begins?)",
    r"comes up first(?: when i look back)?",
)
# These do not. "December, when we met" may tell of nothing but December.
_NAMES_IT = (r"(?:something|some of it|a little|a bit) ", rf"{_THINK} ", r"")
_NAMED = (
    r"then",
    _THINK,
    rf"(?:not|rather than|instead of) {OTHER}",
    rf"(?:is|was) an? (?:{_ALIKE} )*{_WHILE}",
)


def _puts(before: tuple[str, ...], after: tuple[str, ...]) -> re.Pattern:
    return _only(
        rf"{_SO}(?:{_NOT_SURE} but )?(?:not {OTHER} but )?(?:(?:to|for) me )?{_any(*before)}"
        rf"(?:from )?(?:back to |(?:back )?(?:(?:in|from|around) )?)(?:the )?{DAY}"
        rf"(?: {_any(*after)})?"
    )


_PUTS = _puts((*_ANSWERS, *_NAMES_IT), (*_ANSWERED, *_NAMED))
_SETS_OUT = _puts(_NAMES_IT, _NAMED)

_ANOTHER_TIME = (
    r"(?:(?:another|a different|some other|an earlier|a later) (?:time|month|day|stretch|period)"
    r"|something else)"
)
_IF = (
    r"(?:if|in case) (?:not"
    r"|(?:that|this|it) (?:is|was|feels|sounds|seems) (?:wrong|off|incorrect|mistaken"
    r"|not (?:it|right|what you (?:mean|meant)))"
    r"|i (?:am|was) (?:wrong|mistaken|off)|i (?:got|have) (?:that|this|it|you) wrong"
    rf"|i (?:misread|misunderstood)(?: (?:you|that|it|your question|{HIS}))?"
    rf"|you (?:mean|meant|had) {_ANOTHER_TIME}(?: in mind)?)"
)
_TELL_ME = r"(?:please )?(?:(?:just )?(?:tell me|let me know|say so)|correct me|set me right)"
_INVITES = (
    rf"(?:(?:and|so|but) )?(?:{_TELL_ME} {_IF}|{_IF} {_TELL_ME}"
    rf"|(?:feel free to|you can) correct me(?: {_IF})?"
    rf"|unless (?:you (?:mean|meant) {_ANOTHER_TIME}|i (?:am (?:wrong|mistaken)|misread you))"
    r"|i (?:could|might|may) (?:well )?be (?:wrong|mistaken)"
    r"|(?:there is )?no (?:rush|hurry|pressure)(?: to answer)?)"
)
_THEN = rf"(?:then|that (?:month|time|stretch)|those days|there|it|{HIS}|{DAY}|{NEAR})"
_NOTHING_THERE = (
    r"(?:(?:and|but|though|so far) )?(?:i|active memory|my (?:active )?memory) "
    + _any(
        r"(?:do|does|did|can|could)(?:not| not) (?:(?:really|actually|currently) )?"
        r"(?:have|hold|find|remember|recall|reach|see|say|tell you) "
        rf"(?:anything|much|many|a lot|more|(?:any|many|a|much) (?:dated )?{_NOTES})",
        rf"(?:has|have|hold|holds|found|finds?|returned) (?:nothing|little|no (?:dated )?{_NOTES})",
    )
    + rf"(?: dated)?(?: (?:from|of|about|for|in|on) {_THEN})?"
    r"(?: (?:here|yet|right now|(?:where|that) i can reach(?: it)?|to share))?"
)
# Only before the reading: after it, "in part" would be about the reading.
_OPENS = _only(
    r"yes|yeah|sure|of course|good question|i do|some(?: of it)?|a little|a bit|in part|partly",
    rf"i (?:do )?(?:still )?remember(?: (?:{HIS}|it|them|some of (?:it|them)|a little|a bit))?",
)
_KNOWN = _only(
    HIS,
    r"(?:to|for) me|then",
    _THINK,
    rf"my {_GUESS}",
    rf"the way i (?:read|understand|take) {_IT}",
    rf"based on what {_REACH}",
    _INVITES,
    _NOTHING_THERE,
    rf"(?:not|(?:it|that) is not|i do not mean) {OTHER}",
)
# Only as questions.
_ASKS_HIM = _only(
    r"right",
    r"(?:is|was) (?:that|this|it) (?:not )?(?:it|right|correct|the one|what you (?:mean|meant))",
    r"does (?:that|this|it) (?:fit|match|sound right|seem right)(?: (?:to|for) you)?",
    r"did i (?:get|read|understand) (?:that|this|it|you) (?:right|wrong|correctly)",
    rf"(?:(?:or|and) )?(?:do|did) you (?:mean|have) {_ANOTHER_TIME}(?: in mind)?",
)
# Only after the reading.
_ALSO = _only(
    rf"(?:it|that|this|they) (?:could|might|may)(?: (?:also|just as well|equally))? be"
    rf" (?:(?:in|from) )?{OTHER}(?: (?:too|as well|instead))?",
    rf"(?:another|the other|one other|an alternative) (?:possible )?(?:reading|possibility|match)"
    rf"(?: (?:is|would be))? {OTHER}",
    rf"{OTHER} (?:is|would be|could be) (?:also possible|(?:another|the other) (?:possible )?"
    r"(?:reading|possibility|match))",
    rf"the (?:first )?month (?:of (?:my|the) {_EARLIEST}|{_REACH})",
    rf"{_SO}{_A_WHILE}",
    rf"(?:on|in) {NEAR}",
)
# Only after the reading, and not in one breath with a bare date. A bracket, a new line, dots or
# a question mark end no breath: only a finished sentence does.
_FINISHED = re.compile(r"\.|!+")
_TELLS = _only(
    rf"{_SO}(?:(?:on|in) {NEAR} )?{_WE_DID}",
    rf"{_SO}there was {_A_WHILE}",
    rf"{_SO}{_A_WHILE} was (?:very )?(?:{_ALIKE} (?:and )?)*{_ALIKE}",
    rf"those were (?:{_ALIKE} )+{_WHILE}s",
    rf"(?:when|the (?:first )?{_WHILE}(?: when)?) {_WE_DID}",
)


def selects_target(reply: str, target: TargetRef, cue: str = "") -> bool:
    """Whether this whole reply is known to put that one reading of his phrase to him, in
    Maez's own words, and to let it stand. When in doubt, no."""

    def mark(parts):
        return DAY if _fits(parts, target) else NEAR if _near(parts, target) else OTHER

    whose = cue.partition(" ")[0]
    if whose in _TURNED:  # his "my" is Maez's "your"
        cue = _TURNED[whose] + cue.removeprefix(whose)
    selected = sets_out = False
    # How it is styled or spaced says nothing, finished or not. "foo_bar" is a name.
    text = _plain(re.sub(r"[^\S\n]", " ", reply))
    text = re.sub(r"\*+|(?<!\w)_+|_+(?!\w)", "", text)
    named = _named(cue) if cue else None
    for parts, stop in _sentences(_marked(text, mark, named)):
        asks, whole = "?" in stop, " ".join(parts)
        if _KNOWN.match(whole) or _OPENS.match(whole) or _ALSO.match(whole):
            parts = [whole]
        elif len(parts) > 1 and re.fullmatch(_NOT_SURE, parts[0]) and DAY in parts[1]:
            parts = parts[1:]  # "I'm not certain, but I think December"
        for part in parts:
            if _PUTS.match(part):
                selected, sets_out = True, sets_out or bool(_SETS_OUT.match(part))
            elif _KNOWN.match(part) and not (asks and OTHER in part):
                if DAY in part:  # "nothing from December"
                    selected = sets_out = True
            elif not (
                asks
                and _ASKS_HIM.match(part)
                or not selected
                and _OPENS.match(part)
                or selected
                and (not asks and _ALSO.match(part) or not sets_out and _TELLS.match(part))
            ):
                return False
        sets_out = sets_out and not _FINISHED.fullmatch(stop)
    return selected


# ---- what the owner said -------------------------------------------------------------

# What may come after a correction: thanks, the same thing once more, or a question about that
# time. Whatever else he goes on to say may be taking it back, and no list of the ways to do
# that is ever complete.
_THANKS = (
    r"(?:thanks|thank you|thx|ty|please|ok|okay|got it|(?:i )?appreciate it|no (?:worries|rush)"
    r"|sorry)(?: (?:so much|a lot|again|maez))*"
)
_THANKS = rf"{_THANKS}(?: {_THANKS})*"

_LEAD = r"(?:(?:no|nope|nah|sorry|actually|oh|well)\b[\s,.!-]*)*"
_REJECT = r"(?:that's |that is )?not (?:(?:that|this) one|what i meant)\b"
_MEANT = (
    r"(?:actually[ ,]+)?i (?:actually )?(?:meant|mean) (?:(?:back )?(?:in|on|from|around|during) )?"
)
_TARGET = r"(?P<target>[^?\n]{1,40}?)"
_ONCE = r"(?:[ ,]+(?P<once>(?:just )?for now|just this (?:time|once)|this time only))?"
# A clause ends at a stop, a line, the end, or a comma before "thanks" or "not December": never
# at a question mark, or inside a date such as "Dec. 14" or "April 14, 2026".
_END = rf"{_ONCE} *(?:$|\n|[.!]+(?!\S|\s*\d)|,(?= (?:{_THANKS}|not)\b))\s*(?P<rest>[\s\S]*)"
_REBIND = re.compile(rf"{_LEAD}{_REJECT}[\s.,!;-]+(?:sorry[\s.,!;-]+)?{_MEANT}{_TARGET}{_END}")
_BARE = re.compile(_LEAD + _REJECT + rf"(?:{_END}|[ ,;-]+(?P<tail>{_MEANT}[\s\S]*))")
_BIND = re.compile(_LEAD + _MEANT + _TARGET + _END)
_SWAP = re.compile(_LEAD + r"not (?P<old>[^?,\n]{1,30}?)(?:,? but|,) " + _TARGET + _END)
_DEFINE = re.compile(
    _LEAD
    + r"(?:by(?! the way\b)|when(?:ever)? i say) (?P<cue>[^?\n]{1,80}?),? "
    + _MEANT
    + _TARGET
    + _END
)

_ONLY_THANKS, _GOT_IT = _only(_THANKS), _only(r"ok|okay|got it")
_KEEP_IT = r"(?:(?:and|so|please) )*(?:remember (?:that|this|it)|keep (?:that|this|it) in mind)(?: please)?"
_SAME_LESSON = _only(rf"(?:(?:and|so) )?not {OTHER}", _KEEP_IT)
_SAME_NO = _only(
    r"(?:(?:no|nope|nah) )*(?:no|nope|nah|(?:that is )?not (?:that one|this one|it|what i meant)"
    rf"|not {OTHER}|(?:that is )?(?:the )?wrong (?:one|month|day|date|time))",
    r"(?:please )?try again(?: please)?",
    r"i meant (?:(?:the other|another|a different) (?:one|thing|time|month|day)|something else)",
)
_BACK_THEN = rf"(?:then|back then|that(?: (?:month|time|day))?|those days|{DAY})"
_ASKS_MORE = (
    rf"(?:{_THANKS} )?(?:(?:and|so|now) )*"
    + _any(
        rf"what happened(?: (?:then|back then|(?:back )?(?:in|on|during) {_BACK_THEN}))?",
        r"(?:do|can|could) you (?:(?:still|even|actually|really) )*(?:remember|recall)"
        rf"(?: (?:it|that|{_BACK_THEN}|(?:anything|much|something)(?: (?:from|about|of) (?:it|{_BACK_THEN}))?))?",
        r"(?:can|could|will|would) you (?:please )?tell me (?:(?:more|something|anything|a bit) )?"
        rf"about (?:it|{_BACK_THEN})",
        r"what (?:do|can) you (?:still )?(?:remember|recall|know|have|hold)"
        rf"(?: (?:from|about|of) (?:it|{_BACK_THEN}))?",
        r"what did (?:we|you) (?:do|write|build|work on|talk about)"
        rf"(?: (?:(?:back )?then|(?:back )?(?:in|on|during) {_BACK_THEN}))?",
        r"(?:how was (?:it|that (?:month|time|day))|what was (?:it|that (?:month|time|day)) like)"
        r"(?: for you)?(?: (?:back )?then)?",
    )
    + r"(?: please)?"
)
# This asks too, with or without a question mark.
_TELL_IT = (
    rf"(?:{_THANKS} )?(?:(?:and|so|now|please) )*tell me "
    + _any(
        r"more",
        rf"(?:(?:more|something|anything|everything|a bit) )*about (?:it|{_BACK_THEN})",
        r"what (?:you (?:(?:still|can|do) )*(?:remember|recall|know|have)|happened)"
        rf"(?: (?:(?:from|about|of|in|on|during) (?:it|{_BACK_THEN})|then|back then))?",
    )
    + r"(?: please)?"
)


_ONLY_ASKS_MORE, _ONLY_TELL_IT = _only(_ASKS_MORE), _only(_TELL_IT)


def _agrees(rest: str, target: TargetRef | None, offered: TargetRef | None) -> bool:
    """Whether everything he goes on to say is known to leave a correction as it is."""

    def mark(parts):
        if target is not None and (_fits(parts, target) or _near(parts, target)):
            return DAY
        return OTHER if offered is not None and _fits(parts, offered) else None

    same = _SAME_NO if target is None else _SAME_LESSON
    for parts, stop in _sentences(_marked(rest, mark)):
        asks = "?" in stop
        more = [p for p in parts if _ONLY_TELL_IT.match(p) or asks and _ONLY_ASKS_MORE.match(p)]
        if asks and not more and not (parts and _GOT_IT.match(parts[-1])):
            return False
        if not all(p in more or _ONLY_THANKS.match(p) or same.match(p) for p in parts):
            return False
    return True


# A question that names one stretch of time, and asks about nothing beside it.
_SHIFTING = re.compile(
    r"\b(?:yesterday|today|tomorrow|tonight|now|last|past|recent|this|next|ago|that|other)\b"
    r"|^(?:those|these) |^(?:it|him|her|he|she|me|you|them|one|there|then|here)$"
)
_GENERIC = re.compile(
    r"(?:day|week|month|year|night|morning|evening|time|moment)s?|period|era|phase"
)
_HEAD = r"(?:days|weeks|months|years|nights|mornings|evenings|period|era|phase|beginnings?|start)"
_STRETCH = (
    r"(?:(?:(?!(?:of|with|in|at|on|from|about|during|for|by|to|into|out|up)\b)[\w'-]+ ){1,6}"
    rf"{_HEAD}|(?:the )?(?:beginnings?|start))"
    r"(?: (?:of(?! course)|with|in(?! (?:detail|general|particular)\b)|at(?! all)|on) [\w' -]+?)?"
)
# With any of these a phrase names more than one thing, or says something about somebody.
_BESIDE = re.compile(
    r"\b(?:and|or|nor|but|vs|versus|plus|minus|than|compared|instead|except|besides|unlike"
    r"|without|before|after|until|till|since|though|although|unless|because|if|as|well|like"
    r"|when|where|while|who|whom|whose|which|what|why|how|not|no|never|maybe|perhaps|probably"
    r"|i|me|we|us|you|he|him|his|she|her|hers|they|them|their|theirs|it|other|others|another"
    r"|all|some|any|nothing|everything|everyone|everybody|someone|somebody|both|either|neither|is|are|was|were|am|be|been|do"
    r"|does|did|has|have|had|will|would|can|could|should|might)\b|n't\b|[&+/\"]"
)
# "Her initial days" are hers, and "the initial days" are not. His own word for whose they are
# stays in the phrase; only "the" is no part of it.
_TURNED = {"my": "your", "your": "my"}
_WHOSE = re.compile(r"^((?:our|my|your|his|her|their|its)(?: own)?) ['\"]?")
_SAYS_WHOSE = re.compile(r"\b(?:our|my|your|his|her|their|its|own|very)\b")
# Between two words of one phrase there can be anything but the end of a sentence.
_ON = r"(?:\.\.+(?!\.)|[^\w.!?])+"
_SOMEBODYS = re.compile(
    r"(?:(?:\b(?:my|our|your|his|her|their|its|whose|this|that|these|those)|s(?=['`])"
    r"|\b(?!(?:it|that|there|here|what|who|how|where|when|he|she|let)')\w+'s)"
    rf"(?:{_ON}very)*|\bown(?:{_ON}\w+){{0,2}}){_ON}\Z"
)
# A word with something hidden in it, letters of two alphabets, or something in brackets.
_UNSURE = re.compile(rf"[{UNREAD}<\[]|[a-z][^\W\d_a-z]|[^\W\d_a-z][a-z]")
_ENDED = re.compile(r"(?<!\.)\.(?!\.)|[!?]")
# "I told her when we met", "I said that our initial days": these begin on their own.
_NOBODYS = re.compile(r"(?:our|my|your|his|her|their|its|we|when|where|while|how)\b|\w+(?:'s|s') ")
# Styling that ``_plain`` could not take off, markup, or a word in quotes of its own.
_MARKUP = re.compile(r"[*~`|<>\[\]{}\\]|(?<!\w)[_-]|[_-](?!\w)|(?<!\w)(['\"])[^'\"]*\w{2}\1(?!\w)")
_WHEN_WE = re.compile(rf"\b(?:(?:that|when|where) )?{_WE_DID}\Z")


def _question(phrase: str) -> re.Pattern:
    """The ways he asks about one phrase and nothing beside it."""
    still = r"(?:(?:still|even|actually|really|also) )*"
    asks = _any(
        rf"(?:do|can|could) you {still}(?:remember|recall|know)"
        rf"(?: (?:anything|much|something|a lot))?(?: (?:about|from|of))? {phrase}(?: (?:at all|still))?",
        rf"(?:you )?(?:still )?remember {phrase}",
        rf"what (?:do|can) you {still}(?:remember|recall|know|have|hold)(?: (?:about|from|of))? {phrase}",
        r"(?:(?:can|could|will|would) you )?(?:please )?tell me"
        rf" (?:(?:more|something|anything|everything|a bit|again) )*about {phrase}(?: again)?",
        rf"what happened (?:back )?(?:in|on|during) {phrase}",
        rf"(?:what|how) (?:were|was) {phrase}(?: like)?(?: for you)?",
        rf"when (?:were|was) {phrase}",
        rf"what did (?:we|you) do (?:back )?(?:in|on|during) {phrase}",
        rf"(?:what|how) about {phrase}",
        phrase,
    )
    hello = r"(?:(?:hey|hi|hello|ok|okay|so|and|well|please|thanks) )*"
    return _only(rf"{hello}{asks}(?: please)?")


_ASKS_ABOUT_HIS, _ASKS_ABOUT = _question(HIS), _question(rf"({_STRETCH})")
_ASKS_ON = _only(_THANKS, _ASKS_MORE, _TELL_IT, r"hey|hi|hello|yes|so|(?:please )?tell me")


def _addressed(text: str) -> str:
    """The message without the name it was addressed to."""
    text = re.sub(r"^(?:(?:hey|hi|ok|okay) )?maez\b[\s,:!-]*", "", _plain(text))
    return re.sub(r",\s*maez\b(?=\s*(?:[.!?,\n]|$))|\s+maez(?=[\s.!?]*$)", "", text)


def _alone(text: str, cue: str) -> bool:
    """Whether this message is one question about that phrase, with nothing beside it that an
    answer could be about."""
    marked = _marked(text, lambda _: None, _named(cue))
    parts = [p for said, _ in _sentences(marked) for p in said]
    about = [part for part in parts if _ASKS_ABOUT_HIS.match(part)]
    return len(about) == 1 and all(p in about or _ASKS_ON.match(p) for p in parts)


def _owned(before: str) -> bool:
    """Whether what comes next is somebody's. "My_own" can be a name, and it can be two words.
    So can whatever else is written with half a pair of marks in it."""
    return any(_SOMEBODYS.search(re.sub(r"[*_~`]", gap, before)) for gap in (r"\g<0>", "", " "))


_OURS = "a to z"
_PHONETIC = "\u0250"  # from here on they are for writing sounds: "ʋ" is a "v", and looks like "u"


def _alphabets(text: str) -> set[str]:
    """What the letters here are of. "" is for writing that has no capitals: it has its own
    shapes. Any other alphabet has letters that look like ours, and so have small capitals."""
    of = set()
    for letter in set(text):
        kind, name = unicodedata.category(letter), unicodedata.name(letter, "")
        if kind[0] == "L" and letter < _PHONETIC:
            of.add(_OURS)
        elif kind in ("Lo", "Lm"):
            of.add("")
        elif kind[0] == "L" or "LATIN CAPITAL" in name:
            of.add(name.split()[0])
    return of


def _unsure(text: str, cue: str) -> bool:
    """Whether a word here may not be the word it looks like. Around his phrase he writes as
    Maez reads, or in the alphabet of the phrase."""
    return bool(_UNSURE.search(text) or _alphabets(text) - _alphabets(cue) - {_OURS})


def _unaccented(text: str) -> str:
    """Without accents, and on one line: neither changes which word it is."""
    return " ".join("".join(map(_bare, text)).split())


def _somebodys(text: str, cue: str) -> bool:
    """Whether this message has the phrase only as somebody's, which is another phrase, or
    where it is not certain whose it is."""
    text, cue = _unaccented(text), _unaccented(cue)
    at = 0
    for found in _named(cue).finditer(text):
        start = found.start() + (found.group()[0] in "\"'")  # it may be the one in "the kids'"
        before, at = text[at:start], found.end()
        if UNREAD in (before[-1:], text[at : at + 1]):
            continue
        if _NOBODYS.match(cue) or text.startswith("the ", start):
            return False
        if not _owned(before) and not _unsure(_ENDED.split(before)[-1], cue):
            return False
    return True


def _cue(phrase: str) -> str | None:
    """A phrase that can carry one lasting meaning, without its article. It is kept for good,
    so it is only ever words."""
    if any(map(_hidden, phrase)):
        return None
    phrase = " ".join(phrase.split()).strip(" '\".,!;:-").removeprefix("the ").strip(" '\"")
    if _MARKUP.search(phrase):
        return None
    # A word of two alphabets is not the word it looks like. "Дача days" is not one phrase
    # either, but "दिवाली days" is: nobody takes that for any other.
    read = _unaccented(phrase)
    if any(len(_alphabets(word)) > 1 for word in read.split()) or len(_alphabets(read) - {""}) > 1:
        return None
    # "Hér initial days" are no days of hers, and they are no others either.
    if _SAYS_WHOSE.findall(phrase) != _SAYS_WHOSE.findall(read):
        return None
    if any("_" in w and _owned(f"{w} ") for w in read.split()):
        return None
    # Whose it is stays. What is somebody's can still be no phrase: "our days", "my April".
    whose = _WHOSE.match(phrase)
    bare = read[whose.end() :] if whose else read
    if not re.search(r"\w", bare) or _SHIFTING.search(bare) or _GENERIC.fullmatch(bare):
        return None
    if _parse(bare):
        return None
    return f"{whose[1]} {phrase[whose.end() :]}" if whose else phrase


def _asked(text: str) -> str | None:
    """The stretch of time this message asks Maez to recollect, when it names one."""
    for parts, _ in _sentences(text):
        for part in parts:
            if found := _ASKS_ABOUT.match(part):
                cue = _cue(next(filter(None, found.groups())))
                return None if not cue or _BESIDE.search(cue) else cue
    return None


@dataclass(frozen=True)
class OpenPick:
    """A reading Maez put to the owner, open for the next message only. With no target the
    phrase itself is open: what was offered is already rejected."""

    cue: str = field(repr=False)
    scope: str
    target: TargetRef | None
    seq: int | None
    exchanges: tuple[str, ...] = ()
    messages: tuple[str, ...] = ()  # what he may be answering, in this same chat
    turn_id: str | None = None


def _correction(
    text: str, pick: OpenPick | None, turn_id: str, ambiguous: bool
) -> CorrectionEvent | None:
    """The one correction this message plainly makes, or None. Nothing is guessed."""
    said, now = _addressed(text), _now_local()

    def day(found) -> TargetRef | None:
        return _freeze(_parse(found["target"]), now)

    offered = pick.target if pick else None
    rejects, target, cue = True, None, None
    if found := _DEFINE.match(said):
        rejects, cue, target = False, _cue(found["cue"]), day(found)
        if cue is None or target is None:
            return None
        # "By the early days I doubt I mean April" defines nothing. In quotes it is all his.
        quoted = re.fullmatch(r"([\"'])(?:(?!\1).)+\1", found["cue"])
        if not quoted and _BESIDE.search(_WHEN_WE.sub("", cue)):
            return None
    elif pick is None:
        return None  # nothing was put to the owner, so there is nothing to correct
    elif (found := _REBIND.match(said)) and (target := day(found)):
        pass
    elif found := _BARE.match(said):
        if ambiguous:
            return None  # "that one" may be the waiting card
    elif (found := _SWAP.match(said)) and (target := day(found)):
        if offered is None or not _fits(_parse(found["old"]), offered):
            return None
    elif (found := _BIND.match(said)) and (target := day(found)):
        rejects = False
    else:
        return None
    after = found.groupdict()
    if not _agrees(after.get("tail") or after["rest"] or "", target, offered):
        return None
    if rejects and offered == target:
        return None  # rejected and restored in one breath, or nothing was left to reject

    occasion = f"occasion:{turn_id}" if found["once"] else None
    scope = occasion or (pick.scope if pick and cue is None else "standing")
    about_pick = pick and (cue is None or (cue_key(pick.cue), pick.scope) == (cue_key(cue), scope))
    # Saying what was meant also says that a different reading was wrong.
    wrong = offered if about_pick and offered not in (None, target) else None
    return CorrectionEvent(
        event_id=f"correction:{turn_id}",
        speaker_id=SPEAKER,
        scope=scope,
        cue=cue or pick.cue,
        operation="confirm" if wrong is None else "reject" if target is None else "rebind",
        pick_seq=pick.seq if about_pick else None,
        rejects=() if wrong is None else (wrong,),
        binds=target,
        utterance_sha256=hashlib.sha256(text.encode()).hexdigest(),
        rejected_exchange_ids=() if wrong is None else pick.exchanges,
    )


# ---- his words stay his -------------------------------------------------------------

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
    """What one message of his must not leave behind: its phrases, and any three words in a row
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
        """Where his words are in one reading, and what to put there."""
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
    """What is waiting between one owner message and the next. ``turns`` counts his messages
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
        # An answer still undelivered when he writes again was never put to him.
        for known in (_RAM.staged, _RAM.closed):
            for key in [key for key in known if key[0] == chat]:
                known.pop(key) if known is _RAM.staged else known.discard(key)
        _RAM.last.pop(chat, None)
        return _RAM.picks.pop(chat, None), ordinal


def unmatched_after_pick() -> int:
    """Owner messages that directly followed a pick and taught nothing. Never stored."""
    return _RAM.unmatched


class _SwitchedOff(Exception):
    """Since the message arrived. What came first and what came after is no longer known."""


def _commit(ledger, event: CorrectionEvent, chat: str, ordinal: _Ordinal):
    """Keep a correction, unless he has since said otherwise about the same phrase. Either way
    the snapshot that comes back holds the latest thing he taught."""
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
    """What one owner message means here. Passed by hand between threads, never ambient."""

    turn_id: str
    chat_id: str
    ordinal: _Ordinal
    # Each phrase he used, with its own result. One phrase never answers for another.
    readings: tuple[tuple[str, Resolution], ...]
    scope: str = "standing"
    seq: int | None = None  # the snapshot's; None only after a write that failed
    correction: CorrectionEvent | None = None
    said: str = ""
    plain: bool = False
    alone: bool = False  # nothing else in the message could be what an answer is about
    dated: bool = False  # it names a date itself, and that date decides what is read
    offered: TargetRef | None = None
    alternatives: tuple[TargetRef, ...] = ()
    _held_back: dict = field(default_factory=dict)
    _found: int | None = None

    def __post_init__(self):
        results = [result for _, result in self.readings]
        states = {result.state for result in results}
        self.targets = tuple(dict.fromkeys(r.target for r in results if r.target is not None))
        self.rejected = tuple(dict.fromkeys(t for r in results for t in r.rejected))
        self.mistaken = {i for r in results for i in r.rejected_exchange_ids}
        # Several phrases are bound only when they are bound to one and the same time.
        one = len(states) == 1 and len(self.targets) < 2
        self.state = "NONE" if not results else states.pop() if one else "SPLIT"
        self.target = self.targets[0] if self.state == "BOUND" else None
        self._private = _Private(self.said, {self.cue, *(cue for cue, _ in self.readings)})

    def __repr__(self):
        return f"MeaningTurn(state={self.state}, write_failed={self.write_failed})"

    @property
    def write_failed(self) -> bool:
        return self.seq is None

    @property
    def window(self):
        """The days this message is about, for as long as it is switched on. After that this
        turn says nothing, leaves nothing out, and only keeps to itself what it must."""
        on = self.target and not self.dated and _still_on(self.ordinal)
        return _window(self.target) if on else None

    @property
    def cue(self) -> str:
        """The phrase as he said it, so the one a pick or a correction is about."""
        return self.readings[0][0] if self.readings else self.correction.cue

    @property
    def single(self) -> bool:
        """One phrase, and nothing else, in one plain message of his: the only kind a pick can
        be about."""
        return self.plain and self.alone and not self.dated and len(self.readings) == 1

    @property
    def status_id(self) -> str:
        if self.write_failed:
            return f"{STATUS_SOURCE}:unsaved"
        return f"{STATUS_SOURCE}:{self.state.lower()}:{self.seq}"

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
        """The rows of exactly the days he taught, when he taught any. An error stays an error:
        falling back to ordinary recall would hand another month over as this one.

        Switched off while they were being read, there are none, and ordinary recall is right.
        """
        if (window := self.window) is None:
            return None
        # A correction names no topic. The phrase it is about does.
        topic = self.cue if self.correction else query
        _none, dated = memory._absolute_date_recall(topic, window)
        # With nothing in the window the reader offers undated rows. They are not it.
        kept = {
            tier: [r for r in rows if r["metadata"].get("date_confirmed")]
            for tier, rows in dated.items()
        }
        if (sifted := self._sifted((kept, "memory_context"))) is None:
            return None
        self._found = sum(map(len, kept.values()))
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
                        # The date he named had found this row, so it did not come up empty.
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

    def status(self, items: Iterable) -> str | None:
        """One factual line for the brain about the rows it is given, or None. It also fixes
        which reading a finished reply can be a pick of."""
        self.offered, self.alternatives = None, ()
        if not _still_on(self.ordinal):
            return None
        if self.write_failed:
            return "The owner's correction on this turn was not confirmed as saved."
        if self.state != "NONE":
            line = f"Owner-taught meaning: {'; '.join(self._told(*r) for r in self.readings)}."
            if self.dated:
                line += " The message names a date of its own."
                return f"{line} Memory ruled out before was left out." if self._held_back else line
            if self.state == "SPLIT":
                return f"{line} No single time covers this message."
            if self.state == "REJECTED_ONLY":
                return f"{line} No other meaning has been taught."
            if self.single:
                self.offered = self.target
            if self.window is None:
                return line
            if any((getattr(i, "temporal_provenance", None) or {}).get("confirmed") for i in items):
                return f"{line} Active memory returned dated memory from that time."
            if self._found == 0:
                return (
                    f"{line} Active memory returned no dated daily or core memory from that time."
                )
            return f"{line} Memory from that time was not read into this turn."
        months = self._months(items) if self.single else ()
        if not months:
            return None
        self.offered, self.alternatives = months[0], tuple(months[1:2])
        line = (
            f'"{self.cue}" has no owner-taught meaning. Provisional reading: {_name(months[0])}, '
            "the month of the first dated memory recalled here."
        )
        if self.alternatives:
            line += f" Another possible reading: {_name(months[1])}."
        return line

    @staticmethod
    def _told(cue: str, result: Resolution) -> str:
        if result.target is not None:
            return f'"{cue}" refers to {_name(result.target)}'
        wrong = " or ".join(_name(t) for t in result.rejected[-3:])
        return f'"{cue}" does not refer to {wrong}, and what it refers to is unsettled'

    @staticmethod
    def _months(items: Iterable) -> list[TargetRef]:
        now, found = _now_local(), {}
        for item in items:
            day = (getattr(item, "memory_time", None) or {}).get("local_date")
            if day and getattr(item, "source_type", None) in _MEMORY:
                year, month = int(day[:4]), int(day[5:7])
                found.setdefault((year, month), _freeze((year, month, None), now))
        return list(found.values())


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
) -> MeaningTurn | None:
    """Commit a plain correction, then resolve this message against one ledger snapshot.

    ``plain`` is the ingress's word that this is one message, exactly as he typed it. Without
    it nothing is taught or guessed; what was taught before still holds.
    """
    if not meaning_ledger_enabled():
        let_go()
        return None
    if owner_authenticated is not True:
        return None
    (pick, ordinal), chat, plain = opening, str(chat_id), plain is True
    if pick is not None and quoting is not None:
        there, message = map(str, quoting)
        if there != chat or message not in pick.messages:
            pick = None  # he is answering the message he quotes, and that was not it
    event = _correction(text, pick, turn_id, bool(action_referents)) if plain else None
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

    scope, dated, alone, about = "standing", False, True, _addressed(text)
    if event is not None:
        cues, scope = (event.cue,), event.scope
    else:
        from core.routing.temporal_cue import absolute_recall_cue

        # A date he names himself decides what is read. It does not undo what he refused.
        dated = absolute_recall_cue(text).window is not None
        said = _plain(text)
        taught = view.resolve(said, speaker_id=SPEAKER).matched_cues
        cues = tuple(cue for cue in taught if not _somebodys(said, cue))
        if cues:
            alone = _alone(about, cues[0])
        elif (
            plain
            and not dated
            # Where it was not certain that he said one he taught, it is no new one either.
            and not any(_unsure(_unaccented(said), _unaccented(cue)) for cue in taught)
            and (asked := _asked(about))
            and _alone(about, asked)
            and not _somebodys(said, asked)
        ):
            cues = (asked,)  # nobody taught it, and it is one plain question about it
        else:
            return None
    readings = tuple((c, view.resolve_cue(c, scope=scope, speaker_id=SPEAKER)) for c in cues)
    opened = MeaningTurn(
        **turn,
        readings=readings,
        scope=scope,
        seq=view.ledger_seq,
        plain=plain,
        alone=alone,
        dated=dated,
    )
    if not _in_hand(opened):
        return None
    if opened.single and opened.state == "REJECTED_ONLY":
        # He may still be answering the message he just said no to.
        messages = pick.messages if event is not None and pick is not None else ()
        _leave_open(
            opened, OpenPick(opened.cue, scope, None, None, messages=messages, turn_id=turn_id)
        )
    return opened


def _in_hand(turn: MeaningTurn) -> MeaningTurn | None:
    """This turn, covered from here on and kept until his next message: an answer still on its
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
    """Hold the reading Maez finished putting to the owner, until that reply is delivered.

    ``reply`` is what is about to be sent, ``own_text`` is Maez's part of it, and ``model_text``
    is what Maez wrote before anything was taken out of it: all three have to give that reading.
    ``exchange_ids`` is every record this exchange should have, so one that is missing is an
    exchange half kept.
    """
    exchanges, key = tuple(exchange_ids), (turn.chat_id, turn.turn_id)
    if (
        turn.offered is None
        or not meaning_ledger_enabled()
        or finish_reason != "stop"
        or audited is not True
        or own_words is not True
        or not exchanges
        or not all(exchanges)
        or not all(
            selects_target(text or "", turn.offered, turn.cue)
            for text in (model_text, own_text, reply)
        )
    ):
        return False
    used = next((r for r in receipts if r.disposition == "used"), None)
    delivered = [i for i in used.items if i.delivered] if used else []
    if not any(i.item_id == turn.status_id for i in delivered):
        return False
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
    """Close this turn's answer, and record the pick if exactly the staged reply is now in his
    chat. ``delivered`` is what the platform saw arrive, whole, or None. Without a staged reply
    this touches no disk.
    """
    key = (str(chat_id), turn_id)
    messages = _arrived(delivered, key[0])
    with _RAM.lock:
        if key[0] in _RAM.turns:
            _RAM.closed.add(key)  # called off or not, nothing written later belongs to it
        turn, receipt = _RAM.staged.pop(key, (None, None))
        pick = _RAM.picks.get(key[0])
        if messages and pick is not None and pick.turn_id == turn_id:
            _RAM.picks[key[0]] = replace(pick, messages=(*pick.messages, *messages))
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
