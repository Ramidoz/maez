"""Experimental ENCODED situations (DNS rev 2.1 §2c, Decisions 2, 4, 29, 36).

Inputs are owner-scoped sensor projections. The caller supplies cyclic time,
gap percentiles and cadence ratios from the temporal spine. It must label
people and their aliases before projection. Opaque non-person IDs and
already flow-cleared tokens are not a general-purpose name detector.
Nothing here reads a store, assigns salience, or interprets felt duration.
"""

from functools import lru_cache
from hashlib import blake2b, sha256, shake_128
import json
import math
import re

import numpy as np

from core.memory.lived_recall import _stem

D = 8192
FULL = "vsa_full.v1"
CONTRACTS = (FULL, "vsa_structural_only.v1", "vsa_lexical_only.v1")
_HISTORY = 8
_TRIGRAM_WEIGHT = 0.25
_TOKEN = re.compile(r"\w+")


@lru_cache(maxsize=3)
def contract_digest(contract=FULL):
    if contract not in CONTRACTS:
        raise ValueError("unknown situation contract")
    spec = dict(
        version=contract,
        dimensions=D,
        basis="blake2b128-shake128-xor-msb-bipolar.v1",
        history=_HISTORY,
        position="newest-first:roll(j)",
        bins="round(8*asinh(x))",
        roles=["entity", "owner_relation", "event", "prior", "rhythm", "felt", "body"],
        lexical=["casefold", "lived_recall._stem", "boundary_trigram", _TRIGRAM_WEIGHT],
        consent="owner_relational.v1",
        flow="memory_experiment",
    )
    return sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _seed(value):
    return blake2b(value.encode(), digest_size=16, person=b"maez.vsa.v1").digest()


@lru_cache(maxsize=2048)
def _basis(seed):
    return np.frombuffer(shake_128(seed).digest(D // 8), dtype=np.uint8)


@lru_cache(maxsize=2048)
def _bind(role, filler):
    # XOR of packed bits is elementwise multiplication of bipolar bases.
    bits = np.unpackbits(_basis(role) ^ _basis(filler))
    return 1 - 2 * bits.astype(np.int8)


_WORDS = {}


def _word_vector(word):
    """Cache only post-consent digests and vectors. No persistent text."""
    key = _seed("v:" + word)
    if key not in _WORDS:
        padded = "^" + word + "$"
        role = _seed("r:trigram")
        grams = np.zeros(D, dtype=np.float32)
        for i in range(len(word)):
            grams += _bind(role, _seed("v:" + padded[i : i + 3]))
        vector = _bind(_seed("r:stem"), key) + _TRIGRAM_WEIGHT * grams
        if len(_WORDS) >= 512:
            _WORDS.pop(next(iter(_WORDS)))
        _WORDS[key] = vector
    return _WORDS[key]


def _denied(data):
    if data.get("consent", True) is not True or data.get("unconsented"):
        return True
    for key in ("consent_tier", "decision2_consent_tier", "tier"):
        if key in data and str(data[key]).lower().replace("_", "").replace("-", "") not in (
            "1",
            "2",
            "tier1",
            "tier2",
        ):
            return True
    return (
        any(
            data.get(k, "owner") != "owner"
            for k in ("bond_scope", "bond_id", "tenant_id", "speaker_id")
        )
        or data.get("privacy_access", "public") != "public"
        or (_person(data) and data.get("consent") is not True)
    )


def _person(data):
    return (
        data.get("third_party")
        or data.get("name")
        or data.get("authorship") == "third_party"
        or data.get("kind") in ("person", "third_party")
        or data.get("type") in ("person", "third_party")
        or str(data.get("id", "")).startswith(("person:", "third_party:"))
        or "consent_tier" in data
        or "decision2_consent_tier" in data
    )


def _text_allowed(data):
    return data.get("text_allowed", True) is True and all(
        isinstance(data[key], (tuple, list)) and "memory_experiment" in data[key]
        for key in ("granted_flows", "granted_flow_ids")
        if key in data
    )


def _entities(entities):
    """Remove forbidden IDs and lexical aliases before any basis or cache lookup."""
    active, blocked, aliases = set(), set(), set()
    for item in entities:
        e = {"id": item} if isinstance(item, str) else item
        key = e.get("id") or e.get("entity_id") or e.get("canonical_id")
        meta = e.get("metadata", {})
        # A bare string is a host-cleared non-person ID. For a structured
        # object, require an explicit kind or third-party classification.
        unknown = isinstance(item, dict) and not {"third_party", "kind", "type"} & e.keys()
        person = (
            unknown
            or _person(e)
            or _person(meta)
            or str(key).startswith(("person:", "third_party:"))
        )
        denied = _denied(e) or _denied(meta) or (person and e.get("consent") is not True)
        if denied or person:
            for data in (e, meta):
                for value in (key, data.get("name"), *data.get("aliases", ())):
                    if isinstance(value, str):
                        aliases.update(_TOKEN.findall(value.casefold()))
                        if denied:
                            blocked.add(value.casefold())
        if key and not denied:
            active.add(("owner_relation" if person else "entity", key))
    visible = sorted(
        (r, v)
        for r, v in active
        if v.casefold() not in blocked
        and (r == "owner_relation" or aliases.isdisjoint(_TOKEN.findall(v.casefold())))
    )
    return visible, aliases


def encode_situation(situation=None, *, contract=FULL, **fields):
    """Unit float32 bundle, or an all-zero vector when no cue is visible.

    Numeric mappings are named sensed scalars. Prior kinds are chronological.
    cue_tokens is optional pre-cleared text or a sequence of tokens. Explicit
    flow restrictions always win. Entities may be structured consent records.
    """
    contract_digest(contract)
    row = dict(situation or {}, **fields)
    result = np.zeros(D, dtype=np.float32)
    meta = row.get("metadata", {})
    if _denied(row) or _denied(meta) or _person(row) or _person(meta):
        return result
    entities, aliases = _entities(row.get("entities", ()))

    def add(role, value, shift=0):
        vector = _bind(_seed("r:" + role), _seed("v:" + value))
        result[:] += np.roll(vector, shift) if shift else vector

    if contract != "vsa_lexical_only.v1":
        for role, key in entities:
            add(role, key)
        if row.get("event_kind") and aliases.isdisjoint(
            _TOKEN.findall(row["event_kind"].casefold())
        ):
            add("event", row["event_kind"])
        history = row.get("prior_event_kinds", ())
        if aliases:
            history = [k for k in history if aliases.isdisjoint(_TOKEN.findall(k.casefold()))]
        for j, kind in enumerate(reversed(history[-_HISTORY:])):
            add("prior", kind, j)
        for field, role in (
            ("rhythm_features", "rhythm"),
            ("body_state", "body"),
            ("felt_duration", "felt"),
        ):
            values = row.get(field, {})
            if field == "felt_duration" and not isinstance(values, dict):
                values = {"felt_value": values}
            for name, value in sorted(values.items()):
                if not math.isfinite(value):
                    raise ValueError("nonfinite sensed feature")
                add(role + ":" + name, str(round(8 * math.asinh(value))))

    if contract != "vsa_structural_only.v1" and _text_allowed(row) and _text_allowed(meta):
        text = row.get("cue_tokens") or ()
        if not isinstance(text, str):
            text = " ".join(text)
        words = sorted({_stem(w) for w in _TOKEN.findall(text.casefold()) if w not in aliases})
        for word in words:
            result += _word_vector(word)
    length = np.sqrt(result @ result)
    if length:
        result /= length
    return result


def batch_cosine(query, vectors):
    """One query against a row matrix. A missing signal contributes zero."""
    x, rows = np.asarray(query, dtype=np.float32), np.asarray(vectors, dtype=np.float32)
    if rows.size == 0:
        return np.empty(0, dtype=np.float32)
    scores = np.einsum("ij,j->i", rows, x)
    norms = np.sqrt(np.einsum("ij,ij->i", rows, rows) * np.sum(x * x))
    return np.divide(scores, norms, out=np.zeros_like(scores), where=norms > 0)
