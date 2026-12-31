# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Shadow weave tests. All episodes, embeddings and ancestry here are synthetic."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from hashlib import blake2b, sha256
from importlib import import_module
from itertools import combinations, product
import json
from pathlib import Path
import random
import sys
from time import perf_counter
from zoneinfo import ZoneInfo

import pytest


MODULE = "core.memory.scalable_narrative_weave"
INDEX_KEY = b"synthetic-index-test-key"
FIXTURE = dict(distance_threshold=0.18, index_key=INDEX_KEY)


@pytest.fixture
def weaver_cls():
    return import_module(MODULE).ScalableNarrativeWeaver


def episode(key, text, vector, when="2024-01-01T00:00:00Z", **extra):
    return dict(id=key, summary=text, embedding=vector, occurred_at=when, **extra)


def test_isolated_import_and_use(monkeypatch):
    """Also run this node alone in a fresh, plugin-disabled pytest process."""
    forbidden = (
        "torch",
        "cuda",
        "cupy",
        "llm",
        "openai",
        "anthropic",
        "ollama",
        "transformers",
        "memory.embedder",
        "onnxruntime",
    )
    attempts = []

    class Guard:
        def find_spec(self, fullname, *args):
            if any(word in fullname.lower() for word in forbidden):
                attempts.append(fullname)
                raise AssertionError(fullname)

    monkeypatch.setattr(sys, "meta_path", [Guard(), *sys.meta_path])
    before = set(sys.modules)
    cls = import_module(MODULE).ScalableNarrativeWeaver
    from core.memory import narrative_weave

    root = Path(__file__).resolve().parents[1]
    for name in (MODULE, narrative_weave.__name__, "core.memory.narrative"):
        assert Path(sys.modules[name].__file__).resolve() == root / (name.replace(".", "/") + ".py")
    narrative_weave.assert_no_llm_in_weave_source(Path(sys.modules[MODULE].__file__).read_text())
    index = cls(**FIXTURE)
    index.add_episode(episode("a", "missed the train", [1, 0]))
    restored = cls.load_index(index.save_index(), index_key=INDEX_KEY)
    assert restored.add_episode(episode("b", "caught the train", [1, 0]))
    assert not attempts
    assert not [m for m in set(sys.modules) - before if any(w in m.lower() for w in forbidden)]


def test_proposal_receipts_and_exclusions_match_real_reference(weaver_cls):
    from core.memory import narrative_weave as exact

    vectors = {"dawn": [1, 0], "noon": [0.9, 0.1], "late": [0, 1], "empty": [0, 0]}

    class Encoder:
        model, dimension = "fixture", 2

        def encode(self, text):
            return vectors[text]

    links = [
        dict(from_episode_id="b", to_episode_id="a", link_type="same_thread"),
        dict(from_episode_id="a", to_episode_id="c", link_type="strings"),
    ]
    pending = [dict(ep_a="c", ep_b="b")]
    receipts = []

    class Snapshot:
        def links_for(self, key):
            return [row for row in links if key in row.values()]

        def pending_proposals(self):
            return pending

        def add_proposal(self, **row):
            receipts.append(row)

    rows = [
        dict(id="c", title=" noon "),
        dict(id=" b ", summary="dawn"),
        dict(id="a", summary="dawn", title="late"),
        dict(id="d", summary="dawn"),
        dict(id="e", summary="late"),
        dict(id="f", summary="empty"),
        dict(id=" ", title="invalid"),
        dict(id="x", summary="  "),
    ]
    original = deepcopy((rows, links, pending))
    assert exact.propose_same_story_candidates(rows, Snapshot(), encoder=Encoder()) == 4
    fast = weaver_cls(encoder=Encoder(), links=links, pending_proposals=pending, **FIXTURE)
    edges = fast.weave(rows)
    assert [
        dict(kind=e.kind, ep_a=e.ep_a, ep_b=e.ep_b, embedder_id=e.embedder_id, distance=e.distance)
        for e in edges
    ] == receipts
    assert (rows, links, pending) == original
    snapshot = fast.save_index()
    assert weaver_cls.load_index(snapshot, encoder=Encoder(), index_key=INDEX_KEY).edges == edges
    with pytest.raises(ValueError, match="encoder"):
        weaver_cls.load_index(snapshot, index_key=INDEX_KEY)
    assert (
        weaver_cls(encoder=Encoder(), distance_threshold=receipts[0]["distance"]).weave(
            [rows[0], rows[2]]
        )
        == ()
    )


def test_layer_zero_is_immutable_and_only_explicit_roots_carry_forward(weaver_cls):
    from core.memory.root_ancestry import RootAncestry

    first = episode(
        "a",
        "the roof",
        [1, 2],
        root_ancestry=RootAncestry(
            "a", "reasoning", authoritative_root_ids=("r1", "r2", "r1"), root_coverage="known"
        ),
    )
    second = episode(
        "b", "roof repair", [1, 2], authoritative_root_ids=["r2", "r3"], root_coverage="known"
    )
    missing = episode("c", "roof repair", [1, 2], source_memory_ids=["unverified"])
    rows = [first, second, missing, missing | {"id": "d"}]
    original = deepcopy(rows)
    index = weaver_cls(**FIXTURE)
    edges = index.weave(rows)
    assert rows == original
    assert len(edges) == 6
    assert (edges[0].authoritative_root_ids, edges[0].root_coverage) == (
        ("r1", "r2", "r3"),
        "known",
    )
    assert (edges[1].authoritative_root_ids, edges[1].root_coverage) == (("r1", "r2"), "partial")
    assert (edges[-1].authoritative_root_ids, edges[-1].root_coverage) == ((), "unknown")
    frozen = index.save_index()
    second["embedding"][0] = -1
    second["authoritative_root_ids"].append("new")
    assert index.add_episode(first) == ()
    with pytest.raises(ValueError, match="conflict"):
        index.add_episode(second)
    assert index.save_index() == frozen


@pytest.mark.parametrize("other_coverage", ["known", "partial", "unknown", None])
def test_coverage_requires_resolved_parents(weaver_cls, other_coverage):
    from core.memory.root_ancestry import resolve_roots

    a = dict(root_coverage="partial", authoritative_root_ids=["r1"])
    b = (
        dict(root_coverage=other_coverage, authoritative_root_ids=["r2"])
        if other_coverage
        else None
    )
    rows = [
        episode("a", "a", [1], root_ancestry=a),
        episode("b", "b", [1], root_ancestry=b, source_memory_ids=["no-inference"]),
    ]
    expected = resolve_roots(("a", "b"), {"a": ({}, a), "b": ({}, b)}.get)
    (edge,) = weaver_cls(**FIXTURE).weave(rows)
    assert (edge.authoritative_root_ids, edge.root_coverage) == expected


def test_rejects_mismatched_ancestry_and_instrument_before_append(weaver_cls):
    index = weaver_cls(**FIXTURE)
    row = episode("a", "dawn", [1, 2], embedder_id="first:2")
    index.add_episode(row)
    saved = index.save_index()
    other = row | {"id": "b"}
    with pytest.raises(ValueError, match="ancestry"):
        index.add_episode(other | {"root_ancestry": dict(artifact_id="a")})
    with pytest.raises(ValueError, match="instrument"):
        index.add_episode(other | {"embedder_id": "second:2"})
    assert index.save_index() == saved
    (edge,) = weaver_cls.load_index(saved, index_key=INDEX_KEY).add_episode(other)
    assert edge.embedder_id == "first:2"


@pytest.mark.parametrize("vector", [[], [1, float("nan")], [float("inf"), 0], [1, 0, 0]])
def test_invalid_vector_refused_before_mutation(weaver_cls, vector):
    index = weaver_cls(**FIXTURE)
    index.add_episode(episode("a", "first", [0, 1]))
    state = index.save_index()
    with pytest.raises(ValueError):
        index.add_episode(episode("b", "second", vector))
    with pytest.raises(ValueError, match="embedding|encoder"):
        index.add_episode(dict(id="c", summary="no implicit model"))
    assert state == index.save_index()


def test_independent_candidate_channels_across_years_and_utc_midnight(weaver_cls):
    # Near by cosine but different dominant coordinates. No shared words or time.
    a = episode("a", "hiking", [1, 0.9, 0, 0], "2020-06-02T00:00:00Z")
    b = episode("b", "summit", [0.9, 1, 0, 0])

    def cls(**kwargs):
        return weaver_cls(**FIXTURE, **kwargs)

    assert not cls().weave([a, b])
    assert cls().weave([a, b | {"summary": "HIKING!"}])
    person = dict(id="person:42", kind="person", consent=True, consent_tier=2)
    assert cls().weave([a | {"participants": [person]}, b | {"entities": [person]}])
    assert cls().weave([a, b | {"embedding": a["embedding"]}])
    assert cls().weave([a, b | {"occurred_at": None, "created_at": "2020-05-31T19:01:00-05:00"}])
    # A full singleton posting is stopped. Only a shared lexical band remains.
    assert cls(posting_cap=1).weave([a, b | {"summary": "hiking"}])


def test_unparseable_historical_time_does_not_prevent_a_lexical_match(weaver_cls):
    rows = [
        episode("a", "long trip", [1, 0.9, 0, 0], "last summer"),
        episode("b", "trip home", [0.9, 1, 0, 0], datetime(2023, 4, 1, tzinfo=UTC)),
    ]
    assert weaver_cls(**FIXTURE).weave(rows)


def test_posting_cap_has_a_fixed_upper_bound(weaver_cls):
    with pytest.raises(ValueError, match="posting cap"):
        weaver_cls(posting_cap=100_000)


def test_boilerplate_stops_postings_and_bounds_even_identical_bands_and_dates(
    weaver_cls, monkeypatch
):
    from core.memory import narrative_weave as exact

    calls = 0
    cosine = exact._cosine_distance

    def count(left, right):
        nonlocal calls
        calls += 1
        return cosine(left, right)

    monkeypatch.setattr(exact, "_cosine_distance", count)
    index = weaver_cls(posting_cap=8, **FIXTURE)
    # All true pairs would themselves require quadratic output. Check the actual
    # scorer workload and per-insert cost even when every bucket collides.
    for i in range(1500):
        before = calls
        delta = index.add_episode(
            episode(
                str(i),
                "same update every single day",
                [1, 1],
                entities=[dict(id="park", kind="place")],
            )
        )
        assert len(delta) == calls - before <= 32
    assert index.pairs_evaluated == calls < 1500 * 1499 / 2 * 0.05
    assert index.stopped_postings == 6
    print(f"boilerplate N=1500 pairs={calls} stopped_postings={index.stopped_postings}")


def test_rare_token_beats_broad_postings_when_the_shortlist_is_full(weaver_cls):
    index = weaver_cls(**FIXTURE)
    for word in ("saturday", "garden", "club"):
        for i in range(24):
            index.add_episode(episode(f"{word}-{i}", word, [-1, 0, 0, 0]))
    # The only relevant match sorts last by ID. It has a different dominant
    # coordinate and occurs years earlier, so discovery depends on the words.
    index.add_episode(episode("z", "replanting tulips", [1, 0.9, 0, 0], "2018-01-01T00:00:00Z"))
    before = index.pairs_evaluated
    matches = index.add_episode(
        episode(
            "next", "saturday garden club brought tulips", [0.9, 1, 0, 0], "2025-01-01T00:00:00Z"
        )
    )
    assert index.pairs_evaluated - before <= 64
    assert [(e.ep_a, e.ep_b) for e in matches] == [("next", "z")]


def corpus(n, seed=431):
    """Interleaved recurring activities, shared venues, paraphrases and distractors.

    A noisy continuous embedding per observation around a latent activity/venue
    prototype. Neither the prototype nor a cluster identifier reaches the index.
    """
    rng = random.Random(seed)
    activities = (
        ("morning run", "jog before breakfast"),
        ("bike ride", "cycling practice"),
        ("piano class", "keyboard lesson"),
        ("painting workshop", "art class"),
        ("book club", "reading group"),
        ("choir practice", "rehearsal"),
        ("coffee break", "tea with friends"),
        ("skating lesson", "rink practice"),
        ("picnic", "outdoor lunch"),
        ("poetry reading", "open mic"),
        ("garden shift", "watering the seedlings"),
        ("football match", "soccer game"),
    )
    venues = (
        "Ash Bay Bridge Cedar Elm Foxtail Green Hazel Ivy Juniper Kings Lake Maple "
        "North Oak Pine Quarry River South Willow"
    ).split()
    contexts = list(product(activities, venues))
    rng.shuffle(contexts)
    contexts = contexts[: n // 16]
    centers = [[rng.gauss(0, 1) for _ in range(32)] for _ in contexts]
    start = datetime(2019, 1, 1, tzinfo=UTC)
    rows = []
    for i in range(n):
        j = rng.randrange(len(contexts))
        activity, venue = contexts[j]
        phrase = rng.choice(("Made it to", "Missed", "Thinking about", "Back from", "Loved"))
        text = f"{phrase} {rng.choice(activity)}"
        if rng.random() < 0.8:
            text += f" at {venue} Park"
        entities = [dict(id=venue, kind="place")] if rng.random() < 0.6 else []
        # A minority of less typical visits straddle the exact cutoff.
        sigma = 0.48 if rng.random() < 0.12 else 0.20
        vector = [x + rng.gauss(0, sigma) for x in centers[j]]
        when = start + timedelta(hours=i * 24 * 365 * 5 / n)
        rows.append(episode(f"ep-{i}", text, vector, when.isoformat(), entities=entities))
    return rows


def test_append_and_checkpoint_resume_are_identical_without_rescoring(weaver_cls, monkeypatch):
    from core.memory import narrative_weave as exact

    rows = corpus(240)
    for row in rows:
        row.update(authoritative_root_ids=["r1"], root_coverage="known")
    options = dict(
        seed=913,
        index_key=INDEX_KEY,
        posting_cap=7,
        distance_threshold=0.125,
        pending_proposals=[dict(ep_a="ep-239", ep_b="ep-0")],
    )
    batch = weaver_cls(**options)
    expected = batch.weave(rows)
    incremental = weaver_cls(**options)
    for row in rows[:177]:
        incremental.add_episode(row)
    saved = incremental.save_index()
    assert rows[0]["summary"].encode() not in saved
    assert sha256(saved.split(b"\n", 1)[1]).hexdigest().encode() == saved[:64]
    with monkeypatch.context() as guard:
        guard.setattr(exact, "_cosine_distance", lambda *_: pytest.fail("rescored old pair"))
        restored = weaver_cls.load_index(saved, index_key=INDEX_KEY)
    assert restored.save_index() == saved
    assert restored.edges == incremental.edges
    for row in rows[177:]:
        assert restored.add_episode(row) == incremental.add_episode(row)
    assert expected and restored.edges == incremental.edges == expected
    assert batch.save_index() == restored.save_index() == incremental.save_index()
    print("resumed index SHA-256", sha256(restored.save_index()).hexdigest())
    for damaged in (saved[:-1], saved + b" ", saved[:80] + b"!" + saved[81:]):
        with pytest.raises(ValueError, match="SHA-256"):
            weaver_cls.load_index(damaged, index_key=INDEX_KEY)


def test_checkpoint_refuses_runtime_directories_and_yaml(weaver_cls, tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    for relative in ("logs/example", "memory/example", "config/example.yaml"):
        path = tmp_path / relative
        with pytest.raises(ValueError, match="isolated"):
            weaver_cls(**FIXTURE).save_index(path)
        with pytest.raises(ValueError, match="isolated"):
            weaver_cls.load_index(path, index_key=INDEX_KEY)


@pytest.mark.parametrize("directory", ["memory", "logs"])
def test_isolated_exports_can_contain_runtime_directory_names(weaver_cls, tmp_path, directory):
    export = tmp_path / "exports" / directory / "weave.idx"
    export.parent.mkdir(parents=True)
    index = weaver_cls(distance_threshold=0.1)
    index.add_episode(episode("a", "the new train", [1, 0]))
    snapshot = index.save_index(export)
    assert weaver_cls.load_index(export, index_key=index.index_key).save_index() == snapshot
    link = tmp_path / "link"
    link.symlink_to(export.parent)
    with pytest.raises(ValueError, match="isolated"):
        index.save_index(link / "new.idx")
    with pytest.raises(ValueError, match="isolated"):
        weaver_cls.load_index(link / export.name, index_key=index.index_key)


def test_snapshot_boundary_rejects_home_and_data_aliases(tmp_path, monkeypatch):
    path_for = import_module(MODULE)._snapshot_path
    for variable in ("MAEZ_HOME", "MAEZ_DATA"):
        base = tmp_path / variable
        base.mkdir()
        link = tmp_path / (variable + "-link")
        link.symlink_to(base)
        for configured in (base, "/" + str(base), base / ".." / variable, link):
            monkeypatch.setenv(variable, str(configured))
            for name in ("memory", "logs"):
                path = base / name / "weave.idx"
                for alias in (path, "/" + str(path)):
                    with pytest.raises(ValueError, match="isolated"):
                        path_for(alias)


def test_keyed_terms_and_checkpoint_binding(weaver_cls):
    row = episode("a", "orchard", [1, 0], entities=[dict(id="park", kind="place")])

    def snapshot(**options):
        index = weaver_cls(distance_threshold=0.18, **options)
        index.add_episode(row)
        return index.save_index()

    def terms(raw):
        return {k for k in json.loads(raw.split(b"\n", 1)[1])["postings"] if ":" not in k}

    # Independent defaults must not reuse a public seed as a secret.
    assert terms(snapshot()) != terms(snapshot())
    raw = snapshot(index_key=INDEX_KEY)
    assert len(terms(raw)) == 2
    assert INDEX_KEY not in raw and INDEX_KEY.hex().encode() not in raw
    assert all(
        blake2b(t, digest_size=16).hexdigest() not in terms(raw) for t in (b"w:orchard", b"e:park")
    )
    assert terms(raw).isdisjoint(terms(snapshot(index_key=INDEX_KEY[::-1])))
    assert terms(raw).isdisjoint(terms(snapshot(index_key=INDEX_KEY, seed=1)))
    assert weaver_cls.load_index(raw, index_key=INDEX_KEY).save_index() == raw
    for key in (None, INDEX_KEY[::-1]):
        with pytest.raises(ValueError, match="index_key"):
            weaver_cls.load_index(raw, index_key=key)
    with pytest.raises(ValueError, match="index_key"):
        snapshot(index_key=b"")


@pytest.mark.parametrize("field", ["participants", "entities"])
def test_uncleared_names_do_not_join_across_years_or_via_lexical_aliases(weaver_cls, field):
    first = episode("a", "hiking", [1, 0.9, 0, 0], "2016-01-01T12:00:00Z")
    second = episode("b", "summit", [0.9, 1, 0, 0])
    index = weaver_cls(distance_threshold=0.18)
    assert not index.weave([first | {field: ["Marigold"]}, second | {field: ["marigold"]}])
    assert index.pairs_evaluated == 0
    person = dict(id="person:42", name="Marigold", third_party=True, aliases=["Goldie"])
    approved = person | dict(consent=True, consent_tier=2)
    for denial in (
        {},
        dict(consent=1),
        dict(consent=False),
        dict(consent=True, tier=3),
        dict(consent=True, metadata={"decision2_consent_tier": "tier_3"}),
    ):
        polluted = first | dict(summary="hiking MARIGOLD Goldie", entities=["Goldie", approved])
        polluted[field] = [*polluted.get(field, ()), person | denial]
        clean = weaver_cls(**FIXTURE)
        clean.add_episode(first)
        guarded = weaver_cls(**FIXTURE)
        guarded.add_episode(polluted)
        assert guarded.save_index() == clean.save_index()
    assert weaver_cls(**FIXTURE).weave([first | {field: [approved]}, second | {field: [approved]}])


def test_consent_precedes_encoder_and_postings(weaver_cls):
    seen = []

    class Encoder:
        def encode(self, text):
            seen.append(text)
            return [1, 0]

    index = weaver_cls(encoder=Encoder(), distance_threshold=0.1)
    row = dict(id="a", summary="walk with Marigold", participants=["Marigold"])
    index.add_episode(row | {"metadata": {"consent_tier": 3}})
    person = dict(name="Marigold", consent=True, consent_tier=2)
    index.add_episode(dict(id="b", summary="walk with Marigold", metadata=person))
    index.add_episode(dict(id="c", summary="walk with Marigold", **person))
    index.add_episode(row)
    assert seen == ["walk with"]


@pytest.mark.parametrize(
    "name,denied",
    [
        ("İpek", dict(name="İpek")),
        ("Goldie", dict(aliases="Goldie")),
        ("Goldie", dict(metadata={"aliases": "Goldie"})),
    ],
)
def test_structured_denials_also_clear_lexical_aliases(weaver_cls, name, denied):
    clean = episode("a", "hiking", [1, 0])
    expected = weaver_cls(**FIXTURE)
    expected.add_episode(clean)
    index = weaver_cls(**FIXTURE)
    person = dict(denied, id="person:42", consent_tier=3)
    index.add_episode(dict(clean, summary="hiking " + name, participants=[person]))
    assert index.save_index() == expected.save_index()


def test_whitespace_cannot_revive_a_denied_identity(weaver_cls):
    clean = episode("a", "hiking", [1, 0])
    expected = weaver_cls(**FIXTURE)
    expected.add_episode(clean)
    index = weaver_cls(**FIXTURE)
    index.add_episode(
        dict(
            clean,
            participants=[dict(id="person:42", consent_tier=3)],
            entities=[dict(id=" person:42 ", third_party=True, consent=True)],
        )
    )
    assert index.save_index() == expected.save_index()


def test_only_the_default_minilm_instrument_inherits_v0_threshold(weaver_cls):
    from core.memory import narrative_weave as exact

    class Offline:
        model, dimension = "custom", 384

        def encode(self, text):
            return [1.0] + [0.0] * 383

    with pytest.raises(ValueError, match="distance_threshold"):
        weaver_cls(encoder=Offline())
    with pytest.raises(ValueError, match="distance_threshold"):
        weaver_cls()
    assert weaver_cls(encoder=Offline(), distance_threshold=exact.WEAVE_DISTANCE_THRESHOLD)
    Offline.model = "all-MiniLM-L6-v2"
    index = weaver_cls(encoder=Offline())
    assert index.weave([dict(id="a", summary="garden"), dict(id="b", summary="gardening")])
    Offline.dimension = 2
    with pytest.raises(ValueError, match="distance_threshold"):
        weaver_cls(encoder=Offline())


def test_temporal_spine_rejects_bare_dates_and_nonexistent_local_instants():
    day = import_module(MODULE)._day
    assert day(dict(occurred_at="2024-01-01")) is None
    zone = ZoneInfo("America/Chicago")
    assert day(dict(occurred_at=datetime(2024, 3, 10, 2, 30, tzinfo=zone))) is None
    assert day(dict(occurred_at="2024-01-02T00:01:00+01:00")) == datetime(2024, 1, 1).toordinal()


def test_owner_day_survives_resume_across_utc_midnight(weaver_cls):
    a = episode("a", "hiking", [1, 0.9, 0, 0], "2024-01-01T23:45:00Z")
    b = episode("b", "summit", [0.9, 1, 0, 0], "2024-01-03T01:00:00Z")
    assert not weaver_cls(distance_threshold=0.18).weave([a, b])
    index = weaver_cls(owner_tz=ZoneInfo("America/Chicago"), **FIXTURE)
    index.add_episode(a)
    restored = weaver_cls.load_index(index.save_index(), index_key=INDEX_KEY)
    assert restored.add_episode(b) == index.add_episode(b) != ()


def brute_force(rows):
    """v0 scoring loop without DB, encoder or pending-table overhead on either side."""
    from core.memory.narrative_weave import WEAVE_DISTANCE_THRESHOLD, _cosine_distance

    vectors = {row["id"]: row["embedding"] for row in rows}
    edges = {}
    for a, b in combinations(sorted(vectors), 2):
        distance = _cosine_distance(vectors[a], vectors[b])
        if distance is not None and distance < WEAVE_DISTANCE_THRESHOLD:
            edges[a, b] = distance
    return edges


def top_three(edges):
    by_endpoint = defaultdict(list)
    for (a, b), distance in edges.items():
        by_endpoint[a].append((distance, b))
        by_endpoint[b].append((distance, a))
    return {(a, b) for a, choices in by_endpoint.items() for _, b in sorted(choices)[:3]}


@pytest.mark.parametrize(("n", "seed"), [(400, 431), (2500, 7001), (3000, 431)])
def test_scaling_and_recall_against_every_pair(weaver_cls, n, seed):
    rows = corpus(n, seed)
    start = perf_counter()
    exact = brute_force(rows)
    reference_seconds = perf_counter() - start
    start = perf_counter()
    index = weaver_cls(**FIXTURE)
    proposals = index.weave(rows)
    fast_seconds = perf_counter() - start
    found = {(e.ep_a, e.ep_b): e.distance for e in proposals}
    assert len(proposals) == len(found) and len(exact) > n
    true_top = top_three(exact)
    top_recall = len(top_three(found) & true_top) / len(true_top)
    hits = len(found.keys() & exact.keys())
    recall, precision = hits / len(exact), hits / len(found)
    total = n * (n - 1) // 2
    evaluated = index.pairs_evaluated
    start = perf_counter()
    delta = index.add_episode(rows[0] | {"id": "added"})
    append_seconds = perf_counter() - start
    print(
        f"N={n} exact={reference_seconds:.6f}s shadow={fast_seconds:.6f}s "
        f"speedup={reference_seconds / fast_seconds:.2f}x append={append_seconds:.9f}s "
        f"pairs={evaluated}/{total} reduction={1 - evaluated / total:.6%} "
        f"links={hits}/{len(exact)} precision={precision:.6%} recall={recall:.6%} "
        f"top3_recall={top_recall:.6%}"
    )
    assert found.items() <= exact.items()  # bit-for-bit distances, too
    assert precision == 1 and recall >= 0.95 and top_recall >= 0.95
    assert delta and append_seconds < 1
    if n >= 2500:
        assert evaluated < total * 0.05
        assert reference_seconds >= 10 * fast_seconds
