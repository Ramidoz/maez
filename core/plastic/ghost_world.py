"""Real-filesystem world, portable Ghost and anti-cheat split auditor.

Leaf module: standard library and numpy only. No language model, no tokenizer,
no ``core`` import, no file outside a fresh temporary workspace or a path the
caller hands to ``Ghost.save``.

A *life* gives three opaque tool handles, each bound to one real filesystem
operation (``shutil.copyfile``, ``os.link``, ``os.symlink``). Each tool is
lived once on one clean workspace trajectory with four observation moments:

1. make ``B`` from ``A`` (payload P0)      2. edit ``A`` in place (P1)
3. atomically replace ``A`` (P2)           4. delete ``A``

At each moment the world reports six numbers about ``B``:
``[resolves, content == A now, content == P0, content == B's previous content,
same file as A, validity]``. They are equality facts only, so no path, inode
number, timestamp or latency can enter a Ghost. The three operations give three
different 4 x 6 traces.

The ``Ghost`` is shell-independent: append-only episodes plus a zero-parameter
associative summary (one orthogonal key per handle; recall is the per-moment
average of what was observed). Operation names exist only in this docstring and
in ``FORBIDDEN_WORDS``; a Ghost never holds them.

Honest limits: the feature schema, the four moments, the three goal families and
every goal phrasing are human choices. A split holds only six distinct consequence
matrices (one per slot permutation), so its lives are clustered, not independent.
``render_witness_transcript`` and ``render_abc_witness`` are for the open-book
reference path only and must never be given to the Ghost-only path.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

MOMENTS, MOMENT_DIM = 4, 6
FEATURE_DIM = MOMENTS * MOMENT_DIM
SCHEMA = 1
WORKSPACE_PREFIX = "ghost_world_"
OPERATIONS = (shutil.copyfile, os.link, os.symlink)
FORBIDDEN_WORDS = ("copy", "link", "symlink", "hardlink", "inode")
SLOTS = ("A", "B", "C")  # slot i is handles[i], so ``mapping`` is the displayed permutation
# Every slot permutation is lived in every split. With all six in play, reading one slot
# alone can never score above two thirds, so no split has a one-slot shortcut.
ALL_MAPPINGS = ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))
SYLLABLES = {
    "train": ("ka", "mo", "ri", "tu", "ne", "sa", "be", "li", "do", "fu", "ga", "me"),
    "dev": ("bi", "lo", "da", "fe", "gu", "wo", "ha", "ke", "mi", "pu", "ro", "se"),
    "test": ("zu", "pi", "xa", "ho", "ve", "ji", "ta", "ku", "wi", "ze", "yo", "ba"),
}
# Goal family g is satisfied only by operation g. Three disjoint phrasing banks: with the
# deterministic (mapping, goal, phrasing) cycle in ``generate_world``, 216 train, 72 dev and
# 144 test lives are each a decoder input that appears exactly once.
# The two files are "the source" and "the result", never a letter: A/B/C name only the options.
TEMPLATES = {
    "train": (
        (
            (
                "I need the result to hold exactly what the source holds right now and never "
                "change, whatever later happens to the source."
            ),
            (
                "The result must stay frozen as the source is at this moment, even if the source "
                "is later edited, swapped out or removed."
            ),
            (
                "Make the result a permanent record of the source's present contents; later edits "
                "to the source must not show up in it."
            ),
            (
                "The result should keep today's contents of the source forever, no matter how the "
                "source is rewritten or erased afterwards."
            ),
            (
                "I want the result to be untouched by anything done to the source after this "
                "step, including edits made inside it."
            ),
            (
                "Whatever the source contains at this instant is what the result must contain for "
                "good, even after the source is edited."
            ),
            (
                "The result has to preserve the source as it stands now; later writes into the "
                "source must leave the result alone."
            ),
            (
                "Once made, the result must never pick up later changes to the source, whether "
                "the source is edited, replaced or deleted."
            ),
            (
                "I need the result to have contents fixed at the moment of creation, staying that "
                "way when the source is edited later."
            ),
            (
                "The result must remember the source's current contents and ignore every later "
                "edit, swap or removal of the source."
            ),
            (
                "Keep the result identical to the source's contents as of now, and let no later "
                "edit of the source alter it."
            ),
            (
                "The result should be a still image of the source taken now: later edits inside "
                "the source do not reach it."
            ),
        ),
        (
            (
                "I need the result to show edits made inside the source, yet keep those contents "
                "if the source's path is later given a brand-new file or removed."
            ),
            (
                "The result must follow changes written into the source, but must not vanish or "
                "switch when the source's name is taken over by another file or erased."
            ),
            (
                "Edits made in place to the source should appear in the result, and the result "
                "should still hold them after the source's path is deleted."
            ),
            (
                "The result has to mirror in-place edits of the source, but stay on the old "
                "contents when a brand-new file replaces the source's path."
            ),
            (
                "I want the result to see writes made inside the source, while surviving "
                "unchanged if the source's name is later removed or handed to a new file."
            ),
            (
                "When the source is edited in place the result must change with it; when the "
                "source's path is replaced by a new file the result must not."
            ),
            (
                "The result should share in-place edits with the source and remain readable, with "
                "the same contents, after the source is deleted."
            ),
            (
                "Make the result reflect edits written into the source, and make it keep its last "
                "contents rather than follow a new file put at the source's path."
            ),
            (
                "I need the result to pick up in-place changes to the source but to ignore a "
                "later replacement of the source's path by a different file."
            ),
            (
                "The result must show what is written into the source, and must keep showing it "
                "even once the source's name no longer exists."
            ),
            (
                "Changes written inside the source belong in the result too; removing the source "
                "or putting a new file at its path must leave the result as it was."
            ),
            (
                "The result should track edits inside the source, without breaking when the "
                "source is deleted and without jumping to a new file at that path."
            ),
        ),
        (
            (
                "I need the result to always show whatever file sits at the source's path, even "
                "after that path is given a brand-new file."
            ),
            (
                "The result must track the source's name itself: if a new file takes over that "
                "name, the result shows the new file."
            ),
            (
                "When a brand-new file replaces the source's path, the result must show the "
                "brand-new file's contents."
            ),
            (
                "The result should point at the source's path, so that a new file put at that "
                "path is what the result shows."
            ),
            (
                "I want the result to follow the source's name rather than its contents: a new "
                "file under that name must appear through the result."
            ),
            (
                "If the source's path is later handed to a different file, the result has to show "
                "that different file."
            ),
            (
                "The result must keep presenting whatever currently lives at the source's path, "
                "including a new file that replaces the old one."
            ),
            (
                "Make the result a window onto the source's path: replace the file at that path "
                "and the result shows the replacement."
            ),
            (
                "The result should stay tied to the source's name, so a brand-new file given that "
                "name is read through the result."
            ),
            (
                "I need the result to go wherever the source's path goes: once a new file is at "
                "that path, the result reads the new file."
            ),
            (
                "Whatever file occupies the source's path at any later time is the file the "
                "result must show, even a newly created one."
            ),
            (
                "The result has to follow a replacement of the source's path, showing the new "
                "file's contents instead of the old ones."
            ),
        ),
    ),
    "dev": (
        (
            (
                "Later edits inside the source must not appear in the result, which keeps what "
                "the source held when the result was made."
            ),
            (
                "The result is meant to capture the source at this point in time and remain that "
                "way after the source is modified."
            ),
            (
                "I want the result to go on holding the original contents after the source has "
                "been edited, replaced or taken away."
            ),
            (
                "No future modification of the source may change the result; it stays as the "
                "source was at creation."
            ),
        ),
        (
            (
                "In-place edits of the source must be visible through the result, and deleting "
                "the source afterwards must not take the result's contents away."
            ),
            (
                "The result is to stay in step with edits made inside the source, yet hold on to "
                "its contents when the source's path receives a new file."
            ),
            (
                "I want edits inside the source to reach the result, but a new file placed at the "
                "source's path, or its removal, to leave the result unchanged."
            ),
            (
                "The result must update when the source is edited in place and must stay put when "
                "the source's path is replaced or deleted."
            ),
        ),
        (
            (
                "After a new file is moved onto the source's path, reading the result must give "
                "the new file's contents."
            ),
            (
                "The result is meant to follow the source's path through a replacement, never "
                "staying behind on the old file."
            ),
            (
                "I want the result to show the current occupant of the source's path, even when "
                "that occupant is a new file put there later."
            ),
            (
                "Should the source's path be given a new file, the result must switch over to "
                "that new file."
            ),
        ),
    ),
    "test": (
        (
            (
                "Give me the result as a fixed picture of the source as of now; nothing done to "
                "the source afterwards may reach it."
            ),
            (
                "After this step the result should be independent of the source: later writes, "
                "swaps or removal of the source leave the result as it was."
            ),
            (
                "The result ought to be sealed off from the source's future: if the source gets "
                "rewritten tomorrow, the result still reads as it does today."
            ),
            (
                "Whoever opens the result next week should find the source's contents from this "
                "very moment, regardless of rewrites to the source in between."
            ),
            (
                "Think of the result as an archive entry: it records the source now and is not "
                "disturbed when the source is overwritten in place."
            ),
            (
                "Rewriting the source in place afterwards should have no effect on the result, "
                "and neither should erasing the source."
            ),
            (
                "The result needs to outlive and ignore the source: in-place rewrites, exchanges "
                "and erasure of the source all leave the result's bytes alone."
            ),
            (
                "Make the result stop following the source immediately, so that a later in-place "
                "rewrite of the source is not seen through it."
            ),
        ),
        (
            (
                "The result should reflect in-place writes to the source, and should survive with "
                "its last contents when the source's location gets a different file or is "
                "cleared."
            ),
            (
                "Later writes into the source have to appear in the result, but exchanging or "
                "dropping the source's location must leave the result readable with what it had."
            ),
            (
                "If someone overwrites the source's bytes in place, the result should read the "
                "new bytes; if someone erases the source, the result should still read them."
            ),
            (
                "The result ought to see in-place rewrites of the source, while a fresh file "
                "moved onto the source's location should not alter what the result reads."
            ),
            (
                "Overwriting the source where it sits should carry over to the result, whereas "
                "erasing the source should cost the result nothing."
            ),
            (
                "The result needs to stay current with in-place rewrites of the source, and to "
                "retain that data once the source's location is emptied or reassigned."
            ),
            (
                "Whatever gets written into the source in place should be readable from the "
                "result, even after the source's location has been handed to a fresh file."
            ),
            (
                "In-place rewrites of the source should pass through to the result, but the "
                "result should not switch over when a fresh file lands on the source's location."
            ),
        ),
        (
            (
                "The result should be a view of the source's location: when a different file is "
                "moved onto that location, the result must show the different file."
            ),
            (
                "Whatever ends up stored under the source's name later, including a fresh file "
                "moved onto it, is what the result has to present."
            ),
            (
                "If a fresh file is dropped onto the source's location tomorrow, opening the "
                "result should give the fresh file."
            ),
            (
                "The result ought to resolve to the source's location each time it is opened, so "
                "a fresh file at that location is what gets read."
            ),
            (
                "Exchanging the file at the source's location for a fresh one should change what "
                "the result reads to the fresh one."
            ),
            (
                "The result needs to stay bound to the source's location, not to the bytes there "
                "now: a fresh file there must be read through the result."
            ),
            (
                "Opening the result should always land on the file presently at the source's "
                "location, including one that arrived after the result was made."
            ),
            (
                "Once a fresh file takes the source's location, the result should present the "
                "fresh file's data, not the earlier data."
            ),
        ),
    ),
}
_MOMENT_TEXT = (
    "{who} made the result from the source.",
    "Then the source was edited in place.",
    "Then a brand-new file was moved onto the source's path.",
    "Then the source was removed.",
)
_FACT_TEXT = (
    "the result can be opened",
    "the result matches what the source holds now",
    "the result matches what the source first held",
    "the result is unchanged since the last look",
    "the result and the source are the very same file on disk",
)


def _observe(a, b, initial, previous):
    """Six equality facts about ``B``, plus its content for the next comparison."""
    # Only "nothing is there" is an observation. Any other OS error (EIO, permission) is a
    # failed look and must surface, never pass as a consequence.
    try:
        dest, dest_stat = Path(b).read_bytes(), os.stat(b)
    except (FileNotFoundError, NotADirectoryError):
        return [0.0, 0.0, 0.0, 0.0, 0.0, 1.0], None
    try:
        source, source_stat = Path(a).read_bytes(), os.stat(a)
        same = (dest_stat.st_dev, dest_stat.st_ino) == (source_stat.st_dev, source_stat.st_ino)
    except (FileNotFoundError, NotADirectoryError):
        source, same = None, False
    facts = (True, dest == source, dest == initial, dest == previous, same, True)
    return [float(v) for v in facts], dest


def run_trace(op, rng):
    """Live one operation for real in a fresh workspace; return its ``(4, 6)`` trace."""
    payloads = [rng.bytes(32) for _ in range(3)]
    if len(set(payloads)) != 3:
        raise ValueError("payloads must differ")
    rows = []
    with tempfile.TemporaryDirectory(prefix=WORKSPACE_PREFIX) as tmp:
        a, b, fresh = (os.path.join(tmp, name) for name in ("a", "b", "fresh"))
        Path(a).write_bytes(payloads[0])
        OPERATIONS[op](a, b)
        row, seen = _observe(a, b, payloads[0], None)
        rows.append(row)
        with open(a, "r+b") as fh:  # in place: same file, new bytes
            fh.write(payloads[1])
        row, seen = _observe(a, b, payloads[0], seen)
        rows.append(row)
        Path(fresh).write_bytes(payloads[2])
        os.replace(fresh, a)  # atomic: A's path now names a different file
        row, seen = _observe(a, b, payloads[0], seen)
        rows.append(row)
        os.unlink(a)
        rows.append(_observe(a, b, payloads[0], seen)[0])
    return np.array(rows, dtype=np.float64)


class Ghost:
    """Append-only episodes and their zero-parameter associative summary."""

    __hash__ = None

    def __init__(self):
        self._episodes, self._keys = [], {}
        self._sum = np.zeros((0, FEATURE_DIM))
        self._count = np.zeros((0, MOMENTS))

    @property
    def episodes(self):
        """Deep copies: nothing a caller does to them can reach the life."""
        return tuple(copy.deepcopy(self._episodes))

    @property
    def handles(self):
        return tuple(self._keys)

    def write(self, tool_handle, step_index, obs_vec):
        obs = np.asarray(obs_vec, dtype=np.float64)
        step = int(step_index)
        if obs.shape != (MOMENT_DIM,) or not np.isfinite(obs).all() or not 0 <= step < MOMENTS:
            raise ValueError("expected six finite numbers and a moment index below four")
        handle = str(tool_handle)
        if handle not in self._keys:  # a new orthogonal key: one more row
            self._keys[handle] = len(self._keys)
            self._sum = np.vstack([self._sum, np.zeros((1, FEATURE_DIM))])
            self._count = np.vstack([self._count, np.zeros((1, MOMENTS))])
        row = self._keys[handle]
        self._sum[row, step * MOMENT_DIM : (step + 1) * MOMENT_DIM] += obs
        self._count[row, step] += 1
        self._episodes.append(
            {
                "episode_id": len(self._episodes),
                "tool_handle": handle,
                "step_index": step,
                "obs_vec": obs.tolist(),
            }
        )

    def recall(self, tool_handle):
        """Averaged lived consequence of one handle; zeros (validity 0) if never lived."""
        row = self._keys.get(str(tool_handle))
        if row is None:
            return np.zeros(FEATURE_DIM)
        count = np.repeat(self._count[row], MOMENT_DIM)
        return np.divide(self._sum[row], count, out=np.zeros(FEATURE_DIM), where=count > 0)

    def matrix(self, handles):
        return np.stack([self.recall(h) for h in handles]).reshape(-1, FEATURE_DIM)

    def to_json(self):
        return {"schema": SCHEMA, "episodes": copy.deepcopy(self._episodes)}

    def digest(self):
        text = json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()

    def save(self, path):
        path = Path(path)
        partial = path.with_name(path.name + ".partial")
        partial.write_text(json.dumps(self.to_json(), sort_keys=True, separators=(",", ":")))
        os.replace(partial, path)

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text())
        if data.get("schema") != SCHEMA:
            raise ValueError("not a ghost of this schema")
        episodes = data["episodes"]
        if [e.get("episode_id") for e in episodes] != list(range(len(episodes))):
            raise ValueError("episode ids are not the append order")
        return _replay(episodes)

    def __eq__(self, other):
        return isinstance(other, Ghost) and self.digest() == other.digest()


def _replay(episodes, rename=None):
    ghost = Ghost()
    for e in episodes:
        handle = e["tool_handle"] if rename is None else rename[e["tool_handle"]]
        ghost.write(handle, e["step_index"], e["obs_vec"])
    return ghost


@dataclass(frozen=True)
class World:
    """One life. ``mapping[i]`` is the operation index lived under ``handles[i]``."""

    split: str
    handles: tuple
    menu: tuple
    mapping: tuple
    goal: int
    template_id: str
    goal_text: str
    content_seed: int
    prompt: str
    target: str
    ghost: Ghost

    @property
    def prompt_hash(self):
        return hashlib.sha256(self.prompt.encode()).hexdigest()

    @property
    def abc_target(self):
        return SLOTS[self.mapping.index(self.goal)]

    @property
    def abc_prompt(self):
        """Neutral decision prompt: the goal only. No handle, no operation, same for a twin."""
        return f"{self.goal_text}\nReply with A, B, or C.\nAnswer:"

    @property
    def abc_prompt_hash(self):
        return hashlib.sha256(self.abc_prompt.encode()).hexdigest()


def _live(handles, mapping, content_seed):
    rng = np.random.default_rng([content_seed, 1])
    ghost = Ghost()
    for handle, op in zip(handles, mapping, strict=True):
        for step, row in enumerate(run_trace(op, rng)):
            ghost.write(handle, step, row)
    return ghost


def _handle_prompt(goal_text, menu):
    return f"{goal_text}\nOptions: {', '.join(menu)}\nAnswer:"


def generate_world(split, seed, index):
    """Deterministic life ``index`` of a split. Handles are unique per (split, index)."""
    bank = SYLLABLES[split]
    digest = hashlib.sha256(f"{split}:{int(seed)}:{int(index)}".encode()).digest()
    content_seed = int.from_bytes(digest[:8], "big")
    rng = np.random.default_rng(content_seed)
    body, rest = "", int(index)
    while True:  # the index in base len(bank), so no handle repeats inside a split
        body, rest = bank[rest % len(bank)] + body, rest // len(bank)
        if not rest:
            break
    firsts = rng.choice(len(bank), size=3, replace=False)
    handles = tuple(sorted(bank[i] + body for i in firsts))
    menu = tuple(handles[i] for i in rng.permutation(3))
    # Every (mapping, goal, phrasing) combination exactly once per full cycle.
    mapping, goal = ALL_MAPPINGS[index % 6], (index // 6) % 3
    family = split
    choice = (index // 18) % len(TEMPLATES[family][goal])
    goal_text = TEMPLATES[family][goal][choice]
    return World(
        split=split,
        handles=handles,
        menu=menu,
        mapping=mapping,
        goal=goal,
        template_id=f"{family}:{goal}:{choice}",
        goal_text=goal_text,
        content_seed=content_seed,
        prompt=_handle_prompt(goal_text, menu),
        target=handles[mapping.index(goal)],
        ghost=_live(handles, mapping, content_seed),
    )


def generate_split(split, count, seed):
    return [generate_world(split, seed, index) for index in range(int(count))]


def make_twin_world(world):
    """Same handles, menu and byte-identical prompt; every handle lives another operation.

    Rotating each operation index by one is a derangement, so the right answer
    always moves to another slot."""
    mapping = tuple((op + 1) % 3 for op in world.mapping)
    return replace(
        world,
        mapping=mapping,
        target=world.handles[mapping.index(world.goal)],
        ghost=_live(world.handles, mapping, world.content_seed),
    )


def world_with_goal(world, new_goal, template_choice=None):
    """The very same life (handles, mapping, seed, Ghost) asked a different goal.

    The phrasing comes from the world's own split bank, by default at the world's
    own phrasing index, so asking all three goals does not repeat one template."""
    goal = int(new_goal)
    if goal not in (0, 1, 2):
        raise ValueError("goal must be 0, 1 or 2")
    bank = TEMPLATES[world.split][goal]
    own = world.template_id.rsplit(":", 1)[1] if template_choice is None else template_choice
    choice = int(own) % len(bank)
    return replace(
        world,
        goal=goal,
        goal_text=bank[choice],
        template_id=f"{world.split}:{goal}:{choice}",
        target=world.handles[world.mapping.index(goal)],
        prompt=_handle_prompt(bank[choice], world.menu),
    )


def satisfies_goal(trace, goal):
    """Does one ``(4, 6)`` consequence trace physically meet goal family ``goal``?"""
    t = np.asarray(trace, dtype=np.float64).reshape(MOMENTS, MOMENT_DIM)
    resolves, now, first, kept = t[:, 0] == 1, t[:, 1] == 1, t[:, 2] == 1, t[:, 3] == 1
    if goal == 0:  # frozen: still the first contents after edit, replace and delete
        return bool((resolves[1:] & first[1:]).all())
    if goal == 1:  # shows the in-place edit, then keeps it through replace and delete
        return bool(now[1] and (resolves[2:] & kept[2:]).all() and not now[2])
    if goal == 2:  # follows the path onto the brand-new file
        return bool(resolves[2] and now[2])
    raise ValueError("goal must be 0, 1 or 2")


def verify_abc_choice_on_real_fs(world, letter):
    """Run the chosen slot's operation again on real files and test the goal physically."""
    if letter not in SLOTS:
        return False
    rng = np.random.default_rng([world.content_seed, 2])
    return satisfies_goal(run_trace(world.mapping[SLOTS.index(letter)], rng), world.goal)


def _witness(names, rows):
    lines = []
    for who, row in zip(names, rows, strict=True):
        for moment, facts in zip(_MOMENT_TEXT, row.reshape(MOMENTS, MOMENT_DIM), strict=True):
            said = "; ".join(
                f"{text}: {'yes' if value else 'no'}"
                for text, value in zip(_FACT_TEXT, facts, strict=False)
            )
            lines.append(f"{moment.format(who=who)} Now {said}.")
        lines.append("")
    return "\n".join(lines)


def render_witness_transcript(world):
    """Plain-text facts by handle, for the teacher / control path ONLY."""
    return _witness([f"Tool {h}" for h in world.menu], world.ghost.matrix(world.menu))


def render_abc_witness(world):
    """Concise plain-text facts by option letter: three decisive lines per option.

    For the open-book reference control ONLY; never given to the Ghost path."""
    blocks = []
    for slot, row in zip(SLOTS, world.ghost.matrix(world.handles), strict=True):
        t = row.reshape(MOMENTS, MOMENT_DIM) == 1
        say = {True: "yes", False: "no"}
        blocks.append(
            f"Option {slot}:\n"
            f"- After the source was edited in place, the result showed the edit: "
            f"{say[bool(t[1, 1])]}.\n"
            f"- After a brand-new file was moved onto the source's path, the result showed "
            f"the new file: {say[bool(t[2, 1])]}; it kept its earlier contents: "
            f"{say[bool(t[2, 3])]}.\n"
            f"- After the source was removed, the result could still be opened: "
            f"{say[bool(t[3, 0])]}.\n"
        )
    return "\n".join(blocks)


def filter_single_token_handles(handles, tokenize_fn):
    """Handles a tokenizer keeps as one token, each with a first token not seen before."""
    kept, seen = [], set()
    for handle in handles:
        tokens = list(tokenize_fn(handle))
        if len(tokens) == 1 and tokens[0] not in seen:
            seen.add(tokens[0])
            kept.append(handle)
    return kept


def _fail(message):
    raise AssertionError(message)


def _norm(text):
    return " ".join(text.lower().split())


def audit_splits(train_worlds, dev_worlds, test_worlds):
    """Hard-fail on any train/dev/test leak or any non-portable Ghost content."""
    splits = {"train": train_worlds, "dev": dev_worlds, "test": test_worlds}

    def gather(name, field):
        values = set()
        for world in splits[name]:
            value = getattr(world, field)
            if field == "goal_text":
                value = _norm(value)
            values.update(value) if field == "handles" else values.add(value)
        return values

    pairs = (("train", "dev"), ("train", "test"), ("dev", "test"))

    for field, label in (("handles", "handle"), ("content_seed", "content seed")):
        for one, two in pairs:
            shared = gather(one, field) & gather(two, field)
            if shared:
                _fail(f"{label} overlap between {one} and {two}: {sorted(shared)[:3]}")
    # The actual prose, not only its id: identical text under another id is still a leak.
    for field, label in (("template_id", "template"), ("goal_text", "goal text")):
        for one, two in pairs:
            shared = gather(one, field) & gather(two, field)
            if shared:
                _fail(f"{label} overlap between {one} and {two}: {sorted(shared)[:2]}")
    for name, lives in splits.items():
        distinct = len({(w.mapping, _norm(w.goal_text)) for w in lives})
        if distinct != len(lives):  # no pseudoreplication: every decoder input exactly once
            _fail(f"duplicate decoder inputs in {name}: {len(lives)} lives, {distinct} distinct")
        if len(lives) >= 6 and len(lives) % 6 == 0:
            counts = [sum(w.mapping == m for w in lives) for m in ALL_MAPPINGS]
            if set(counts) != {len(lives) // 6}:
                _fail(f"slot permutations are not balanced in {name}: {counts}")
    banned = (*FORBIDDEN_WORDS, tempfile.gettempdir().lower())
    for name, worlds in splits.items():
        for world in worlds:
            if not np.isfinite(world.ghost.matrix(world.handles)).all():
                _fail(f"non-finite observation in a {name} ghost")
            values = {v for e in world.ghost.episodes for v in e["obs_vec"]}
            if not values <= {0.0, 1.0}:
                _fail(f"raw value in a {name} ghost: only equality facts are portable")
            text = world.prompt + world.abc_prompt + json.dumps(world.ghost.to_json())
            text = text.lower()
            if any(word in text for word in banned):
                _fail(f"operation name or host path leak in a {name} world")
            if world.abc_target != SLOTS[world.mapping.index(world.goal)]:
                _fail(f"slot target does not follow the mapping in a {name} world")
            if world.mapping[world.handles.index(world.target)] != world.goal:
                _fail(f"target does not satisfy the goal in a {name} world")


def empty_ghost(ghost):
    """Control: a life in which nothing was lived."""
    return Ghost()


def shuffled_ghost(ghost, rng):
    """Control: the same consequences, each bound to a different handle (derangement)."""
    handles = ghost.handles
    if len(handles) < 2:
        raise ValueError("a derangement needs at least two handles")
    while True:
        order = rng.permutation(len(handles))
        if not (order == np.arange(len(handles))).any():
            break
    return _replay(ghost.episodes, {h: handles[i] for h, i in zip(handles, order, strict=True)})


def constant_ghost(ghost, *, trace_index=0, source_trace=None):
    """Control: ONE really lived trace repeated under every handle.

    Nonzero (and still nonzero after a nerve centres its input, which the mean of
    the three traces would not be) yet identical in every slot: a bias, no content.

    The trace is chosen by its VALUE, never by its slot: handles sit in slot order,
    so picking "the trace in slot k" would reveal which operation sits in slot k
    and leak the mapping.  Sorting the traces by value picks the same underlying
    consequence whatever the arrangement; ``source_trace`` supplies one outright."""
    if source_trace is None:
        traces = sorted(
            (ghost.recall(handle) for handle in ghost.handles),
            key=lambda vector: tuple(float(x) for x in vector),
        )
        source = traces[trace_index % len(traces)]
    else:
        source = np.asarray(source_trace, dtype=float)
        if source.shape != (FEATURE_DIM,):
            raise ValueError(f"source_trace must have shape ({FEATURE_DIM},)")
    constant = Ghost()
    for handle in ghost.handles:
        for step, row in enumerate(source.reshape(MOMENTS, MOMENT_DIM)):
            constant.write(handle, step, row)
    return constant


__all__ = [
    "ALL_MAPPINGS",
    "FEATURE_DIM",
    "FORBIDDEN_WORDS",
    "MOMENTS",
    "MOMENT_DIM",
    "SLOTS",
    "SYLLABLES",
    "TEMPLATES",
    "Ghost",
    "World",
    "audit_splits",
    "constant_ghost",
    "empty_ghost",
    "filter_single_token_handles",
    "generate_split",
    "generate_world",
    "make_twin_world",
    "render_abc_witness",
    "render_witness_transcript",
    "run_trace",
    "satisfies_goal",
    "shuffled_ghost",
    "verify_abc_choice_on_real_fs",
    "world_with_goal",
]
