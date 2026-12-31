# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Offline, proposal-only challenger to narrative_weave (Decisions 2, 12, 23, 29).

Supply frozen episodes with an embedding or inject an offline encoder. No
implicit encoder, store, promotion or Layer 0 writes. Candidate discovery is
approximate. Every returned same_story proposal passes the v0 cosine test.
Dense cliques necessarily lose links under a bounded output budget.

Batch and streaming use the same arrival order. With fixed episode size,
dimension and caps, append is amortized O(1) in archive length. Materializing
all E proposals in endpoint order costs O(E log E) and is separate from append.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import blake2b, sha256, shake_128
import json
from math import isfinite, log2
import os
from pathlib import Path
import re
from secrets import token_bytes
from struct import Struct
from typing import NamedTuple
from zoneinfo import ZoneInfo

from core.infra import paths
from core.plastic import situation_coder
from core.plastic.memory_experiment_reader import _isolated_path
from core.time.temporal_spine import try_canonical_utc

from . import narrative_weave as v0
from .root_ancestry import COVERAGE_KNOWN, COVERAGE_PARTIAL, COVERAGE_UNKNOWN, RootAncestry


_FORMAT = "shadow-weave.v2"
# Instrument identified by memory/embedding_contract.json. No encoder load.
_MINILM = "all-MiniLM-L6-v2:384"
_MAX_CANDIDATES = 64
_BAND_CAP = 16
_DAY_CAP = 4
# Budget more bands for the scored instrument. Too many lexical bands let
# shared boilerplate crowd out vector matches before exact verification.
_LEXICAL = Struct("<18H")  # six bands of three 16-bit ranks
_SEMANTIC = Struct("<72H")  # 24 bands
_WORDS = re.compile(r"\w+")


@dataclass(frozen=True, slots=True)
class ShadowProposal:
    ep_a: str
    ep_b: str
    distance: float
    embedder_id: str
    authoritative_root_ids: tuple[str, ...]
    root_coverage: str
    kind: str = "same_story"


class _Point(NamedTuple):
    vector: tuple[float, ...]
    roots: tuple[str, ...]
    coverage: str
    fingerprint: str


def _ancestry(episode: dict, key: str) -> tuple[tuple[str, ...], str]:
    # Source citations and similarity are neither roots nor independent support.
    ref = episode.get("root_ancestry", episode)
    if ref is None:
        return (), COVERAGE_UNKNOWN
    if isinstance(ref, RootAncestry):
        ref = ref.to_dict()
    if not isinstance(ref, dict):
        raise ValueError("invalid root ancestry")
    if ref.get("artifact_id", key) != key:
        raise ValueError("ancestry belongs to another episode")
    roots = ref.get("authoritative_root_ids", ())
    coverage = ref.get("root_coverage", COVERAGE_UNKNOWN)
    if (
        coverage not in (COVERAGE_KNOWN, COVERAGE_PARTIAL, COVERAGE_UNKNOWN)
        or not isinstance(roots, (tuple, list))
        or any(not isinstance(r, str) or not r or r != r.strip() for r in roots)
        or (coverage == COVERAGE_KNOWN and not roots)
    ):
        raise ValueError("invalid root ancestry")
    return tuple(sorted(set(roots))), coverage


def _day(episode: dict, owner_tz: ZoneInfo | None = None) -> int | None:
    instant = episode.get("occurred_at") or episode.get("created_at")
    try:
        stamp = try_canonical_utc(instant, field_name="event_at")
        if stamp is None:
            return None
        return (stamp.astimezone(owner_tz) if owner_tz else stamp).toordinal()
    except OverflowError:
        return None


def _labels(data: dict) -> dict:
    """Normalize before comparing denials and before projecting the same IDs."""
    if not isinstance(data, dict):
        raise ValueError("invalid episode entity")
    labels = data.copy()
    for field in ("id", "entity_id", "canonical_id", "name"):
        if isinstance(labels.get(field), str):
            labels[field] = labels[field].strip()
    aliases = labels.get("aliases") or ()
    if isinstance(aliases, str):
        aliases = (aliases,)
    labels["aliases"] = tuple(alias.strip() for alias in aliases if isinstance(alias, str))
    return labels


def _terms(episode: dict, text: str, key: bytes) -> tuple[str, list[str]]:
    """Apply Decision 2 before encoding, hashing or indexing either channel."""
    entities = []
    for data in (episode, episode.get("metadata", {})):
        if (
            not isinstance(data, dict)
            or situation_coder._denied(data)
            or situation_coder._person(data)
            or not situation_coder._text_allowed(data)
        ):
            return "", []
        for field in ("entities", "participants"):
            items = data.get(field) or ()
            if isinstance(items, (str, dict)):
                items = (items,)
            for item in items:
                # Bare episode labels can be names. Treat these as unclassified.
                entity = _labels({"id": item} if isinstance(item, str) else item)
                if "metadata" in entity:
                    entity["metadata"] = _labels(entity["metadata"])
                if field == "participants":
                    entity["third_party"] = True
                entities.append(entity)
    visible, aliases = situation_coder._entities(entities)
    if aliases:

        def clear(match):
            # Match the coder's casefold-before-tokenization order (e.g. İ).
            words = _WORDS.findall(match[0].casefold())
            return match[0] if aliases.isdisjoint(words) else ""

        text = _WORDS.sub(clear, text).strip()
    features = {"w:" + t for t in _WORDS.findall(text.casefold())}
    features.update("e:" + name.casefold() for _, name in visible)
    return text, sorted(blake2b(t.encode(), key=key, digest_size=16).hexdigest() for t in features)


def _bands(seed: bytes, features: Iterable[str], layout: Struct) -> Iterable[str]:
    # Broder-style minima, then banded LSH. A seeded XOF supplies a stable
    # family of ranks per feature, independent of Python's process hash salt.
    ranks = [layout.unpack(shake_128(seed + f.encode()).digest(layout.size)) for f in features]
    minima = [min(column) for column in zip(*ranks, strict=True)]
    for i in range(0, len(minima), 3):
        a, b, c = minima[i : i + 3]
        yield f"{i}:{a:x}:{b:x}:{c:x}"


def _coordinates(vector: tuple[float, ...]) -> Iterable[str]:
    # A second set lets paraphrases meet without any shared surface tokens.
    # Signed high-magnitude coordinates only nominate, never score a link.
    order = sorted(range(len(vector)), key=lambda i: -abs(vector[i]))
    for i in order[: max(1, len(vector) // 3)]:
        if vector[i]:
            yield str(i + 1 if vector[i] > 0 else -i - 1)


def _pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def _canonical(data) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _snapshot_path(path: str | Path) -> Path:
    # Normalize the double leading slash preserved by POSIX abspath.
    path = Path("/" + os.path.abspath(path).lstrip("/"))
    # Phase 0 compares configured roots literally. Also cover aliased roots.
    if path.suffix.lower() in {".yaml", ".yml"} or any(
        path.is_relative_to(base / name)
        for base in {paths.home().resolve(), paths.data_dir().resolve()}
        for name in ("memory", "logs")
    ):
        raise ValueError("use an isolated index file")
    path = _isolated_path(path)
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("use an isolated regular index file")
    return path


class ScalableNarrativeWeaver:
    """An append-only shadow index over one fixed instrument and exclusion snapshot.

    Pass active links and pending proposal rows from an already isolated snapshot.
    A term posting stops at posting_cap (1–64). At most 64 old episodes per
    arrival reach the exact scorer, even if every feature bucket collides.
    Missing or malformed timestamps use a bounded undated arrival window.
    Only the default MiniLM encoder inherits the v0 distance threshold. For
    precomputed embeddings the host must supply consent-cleared vectors and
    an explicit threshold. Label people and aliases before indexing. Use
    structured non-person entities such as {"kind": "place", "id": "..."}.
    Pass an owner timezone for local days, otherwise day buckets use UTC.
    Retain index_key separately to resume. For a deterministic rebuild,
    provide the same secret key, public seed, timezone and instrument.
    """

    def __init__(
        self,
        *,
        encoder=None,
        distance_threshold: float | None = None,
        seed: int = 0,
        index_key: bytes | None = None,
        owner_tz: ZoneInfo | None = None,
        posting_cap: int = 32,
        links: Iterable[dict] = (),
        pending_proposals: Iterable[dict] = (),
    ):
        if type(posting_cap) is not int or not 1 <= posting_cap <= _MAX_CANDIDATES:
            raise ValueError(f"posting cap must be an integer in [1, {_MAX_CANDIDATES}]")
        if type(seed) is not int:
            raise ValueError("expected integer seed")
        self._encoder = encoder
        self._instrument = v0._embedder_id(encoder) if encoder is not None else None
        if distance_threshold is None:
            if self._instrument != _MINILM:
                raise ValueError("explicit distance_threshold required for this instrument")
            distance_threshold = v0.WEAVE_DISTANCE_THRESHOLD
        if type(distance_threshold) not in (float, int) or not isfinite(distance_threshold):
            raise ValueError("expected a finite distance_threshold")
        self._threshold = float(distance_threshold)
        if owner_tz is not None and (not isinstance(owner_tz, ZoneInfo) or not owner_tz.key):
            raise ValueError("expected a named owner timezone")
        self._owner_tz = owner_tz
        self._seed = seed
        if index_key is None:
            index_key = token_bytes(32)
        if type(index_key) is not bytes or not 16 <= len(index_key) <= 64:
            raise ValueError("index_key must contain 16 to 64 secret bytes")
        self._index_key = index_key
        # The public LSH seed is in the snapshot. It cannot be the secret.
        self._term_key = blake2b(
            str(seed).encode(), key=index_key, person=b"maez.weave.v2", digest_size=32
        ).digest()
        self._cap = posting_cap
        self._excluded = {
            _pair(str(row["from_episode_id"]), str(row["to_episode_id"]))
            for row in links
            if row["link_type"] == "same_thread" and row.get("status", "active") == "active"
        }
        self._excluded.update(
            _pair(str(row["ep_a"]), str(row["ep_b"]))
            for row in pending_proposals
            if row.get("status", "pending") == "pending"
        )
        self._points: dict[str, _Point] = {}
        self._postings: dict[str, list[str] | None] = {}
        self._edges: list[ShadowProposal] = []
        self._evaluated = 0

    @property
    def index_key(self) -> bytes:
        """Secret for resuming this index. Never included in save_index()."""
        return self._index_key

    @property
    def pairs_evaluated(self) -> int:
        return self._evaluated

    @property
    def stopped_postings(self) -> int:
        return sum(ids is None for ids in self._postings.values())

    @property
    def edges(self) -> tuple[ShadowProposal, ...]:
        return tuple(sorted(self._edges, key=lambda e: (e.ep_a, e.ep_b)))

    def weave(self, episodes: Iterable[dict]) -> tuple[ShadowProposal, ...]:
        """Append in caller order and return all proposals in v0 endpoint order."""
        for episode in episodes:
            self.add_episode(episode)
        return self.edges

    def _proposal(self, a: str, b: str, distance: float) -> ShadowProposal:
        left, right = self._points[a], self._points[b]
        roots = tuple(sorted(set(left.roots).union(right.roots)))
        # root_ancestry.resolve_roots counts only fully resolved parents.
        resolved = (left.coverage, right.coverage).count(COVERAGE_KNOWN)
        coverage = (COVERAGE_UNKNOWN, COVERAGE_PARTIAL, COVERAGE_KNOWN)[resolved]
        return ShadowProposal(a, b, distance, self._instrument, roots, coverage)

    def _candidates(
        self, key: str, terms: list[str], bands: list[str], day: int | None
    ) -> list[str]:
        # Prefer specific hits over broad ones when the shortlist overflows.
        # For rolling buckets the frequency is local to the retained window.
        votes = defaultdict(float)
        days = (day - 1, day, day + 1) if day is not None else (None,)
        for bucket in (*terms, *bands, *(f"d:{d}" for d in days)):
            ids = self._postings.get(bucket)
            if not ids:
                continue
            weight = log2(1 + self._cap / len(ids))
            for other in ids:
                votes[other] += weight
        eligible = (other for other in votes if _pair(key, other) not in self._excluded)
        ranked = sorted(eligible, key=lambda other: (-votes[other], other))
        return sorted(ranked[:_MAX_CANDIDATES])

    def _insert(self, key: str, terms: list[str], bands: list[str], day: int | None) -> None:
        # Above the frequency cutoff a term contributes no more pairs, ever.
        # Bands and time buckets instead retain bounded recent neighborhoods.
        for term in terms:
            ids = self._postings.setdefault(term, [])
            if ids is not None:
                ids.append(key)
                if len(ids) == self._cap:
                    self._postings[term] = None
        for bucket in (*bands, f"d:{day}"):
            limit = _DAY_CAP if bucket.startswith("d:") else _BAND_CAP
            ids = self._postings.setdefault(bucket, [])
            ids.append(key)
            if len(ids) > limit:
                ids.pop(0)

    def add_episode(self, episode: dict) -> tuple[ShadowProposal, ...]:
        """Score only bounded old-to-new candidates and return just new proposals."""
        key, text = v0._episode_id(episode), v0._episode_text(episode)
        if not key or not text:
            return ()
        text, terms = _terms(episode, text, self._term_key)
        if not text:
            return ()
        raw = self._encoder.encode(text) if self._encoder is not None else episode.get("embedding")
        if raw is None:
            raise ValueError("supply an embedding or an offline encoder")
        vector = tuple(map(float, raw))
        if not vector or not isfinite(sum(x * x for x in vector)):
            raise ValueError("expected a finite nonempty vector")
        if len(vector) != getattr(self._encoder, "dimension", len(vector)) or (
            self._points and len(vector) != len(next(iter(self._points.values())).vector)
        ):
            raise ValueError("embedding dimension changed")
        instrument = (
            v0._embedder_id(self._encoder)
            if self._encoder is not None
            else episode.get("embedder_id", f"precomputed:{len(vector)}")
        )
        if (
            not isinstance(instrument, str)
            or not instrument.strip()
            or (self._instrument is not None and instrument != self._instrument)
        ):
            raise ValueError("invalid or changed embedding instrument")
        roots, coverage = _ancestry(episode, key)
        day = _day(episode, self._owner_tz)
        fingerprint = blake2b(
            _canonical([text, terms, day]), key=self._term_key, digest_size=32
        ).hexdigest()
        point = _Point(vector, roots, coverage, fingerprint)
        if key in self._points:
            if self._points[key] != point:
                raise ValueError("conflicting episode ID")
            return ()

        seed = f"{self._seed}:".encode()
        bands = ["w:" + b for b in _bands(seed, terms, _LEXICAL)]
        bands.extend("v:" + b for b in _bands(seed, _coordinates(vector), _SEMANTIC))
        candidates = self._candidates(key, terms, bands, day)
        accepted = []
        for other in candidates:
            distance = v0._cosine_distance(vector, self._points[other].vector)
            if distance is not None and distance < self._threshold:
                accepted.append((*_pair(key, other), distance))

        self._evaluated += len(candidates)
        self._instrument = instrument
        self._points[key] = point
        self._insert(key, terms, bands, day)
        delta = tuple(self._proposal(*args) for args in accepted)
        self._edges.extend(delta)
        return delta

    def save_index(self, path: str | Path | None = None) -> bytes:
        """Return deterministic checksummed bytes, optionally creating a new file.

        Contains IDs and vectors. Treat as sensitive. SHA-256 detects corruption,
        it does not authenticate the checkpoint's author.
        """
        payload = _canonical(
            {
                "format": _FORMAT,
                "seed": self._seed,
                "key_id": sha256(self._term_key).hexdigest(),
                "owner_tz": self._owner_tz.key if self._owner_tz else None,
                "posting_cap": self._cap,
                "distance_threshold": self._threshold,
                "instrument": self._instrument,
                "precomputed": self._encoder is None,
                "excluded": sorted(self._excluded),
                "points": self._points,
                "postings": self._postings,
                "evaluated": self._evaluated,
                "edges": [(e.ep_a, e.ep_b, e.distance) for e in self._edges],
            }
        )
        snapshot = sha256(payload).hexdigest().encode() + b"\n" + payload
        if path is not None:
            with _snapshot_path(path).open("xb") as out:
                out.write(snapshot)
        return snapshot

    @classmethod
    def load_index(
        cls, source: bytes | str | Path, *, encoder=None, index_key: bytes | None = None
    ) -> ScalableNarrativeWeaver:
        """Restore an offline snapshot without encoding or rescoring history."""
        raw = source if isinstance(source, bytes) else _snapshot_path(source).read_bytes()
        digest, sep, payload = raw.partition(b"\n")
        if not sep or sha256(payload).hexdigest().encode() != digest:
            raise ValueError("index SHA-256 mismatch")
        data = json.loads(payload)
        if data["format"] != _FORMAT:
            raise ValueError("unknown shadow index format")
        if index_key is None:
            raise ValueError("supply the original index_key")
        index = cls(
            encoder=encoder,
            seed=data["seed"],
            index_key=index_key,
            owner_tz=ZoneInfo(data["owner_tz"]) if data["owner_tz"] else None,
            posting_cap=data["posting_cap"],
            distance_threshold=data["distance_threshold"],
        )
        if sha256(index._term_key).hexdigest() != data["key_id"]:
            raise ValueError("wrong index_key")
        if data["precomputed"] != (encoder is None) or (
            encoder is not None and index._instrument != data["instrument"]
        ):
            raise ValueError("supply the same offline encoder")
        index._instrument = data["instrument"]
        index._excluded = {tuple(pair) for pair in data["excluded"]}
        index._points = {
            key: _Point(tuple(vector), tuple(roots), coverage, fingerprint)
            for key, (vector, roots, coverage, fingerprint) in data["points"].items()
        }
        index._postings = data["postings"]
        index._evaluated = data["evaluated"]
        index._edges = [index._proposal(*edge) for edge in data["edges"]]
        return index
