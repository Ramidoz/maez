"""Offline Phase 0 snapshots. No migrations, writers, daemon or default store opens.

Supply a frozen memory copy or a backup root with memory/ and logs/. Optional
layer0.jsonl exports have one object per occurrence with the EligibleMemoryRecord
fields plus bond_scope. Only native, source-resolved episodes confer M1 standing.
No snapshot is evidence that its own producer told the truth.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from functools import cached_property
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat

from core.infra import paths
from core.memory import revision_ancestry, root_ancestry
from core.memory.episodes import EpisodeStore
from core.memory.speaker_atomic_turn import build_turn_segments
from core.memory.recall_provenance import external_untrusted
from core.time.temporal_spine import canonical_utc_iso


def utc(value) -> str:
    if type(value) in (int, float):
        value = datetime.fromtimestamp(value, timezone.utc)
    return canonical_utc_iso(value, field_name="event_at")


def digest(value) -> str:
    data = json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False
    )
    return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class UnavailableSource:
    source_name: str
    reason: str


@dataclass(frozen=True)
class EligibleMemoryRecord:
    source_id: str
    source_kind: str
    occurred_at_utc: str
    acquired_at_utc: str
    occurrence_hash: str
    authorship: str
    trust_and_taint: str
    granted_flows: tuple[str, ...]
    root_ancestry: tuple[str, ...]
    revision_standing_at_cutoff: str
    promoted_biography: bool
    content_sha256: str
    text: str | None = field(default=None, repr=False)
    target_ref: str = ""
    claim_id: str = ""
    skill_name: str = ""
    entity: str = ""
    metadata_sha256: str = ""


@dataclass(frozen=True)
class WitnessedOutcomeRecord:
    outcome_id: str
    source_kind: str
    occurred_at_utc: str
    acquired_at_utc: str
    root_ancestry: tuple[str, ...]
    target_ref: str = ""
    claim_id: str = ""
    skill_name: str = ""
    entity: str = ""
    cue: str = field(default="", repr=False)
    content_sha256: str = ""
    trust_and_taint: str = ""
    trace_id: str = ""
    verdict: str = ""
    superseding_claim_id: str = ""


@dataclass(frozen=True)
class ExperimentManifest:
    experiment_id: str
    bond_scope: str
    lifecycle_stage: str
    committed_high_water: int | None
    knowledge_cutoff_utc: str
    eligible_records: tuple[EligibleMemoryRecord, ...]
    witnessed_outcomes: tuple[WitnessedOutcomeRecord, ...]
    unavailable_sources: tuple[UnavailableSource, ...]
    attributed_excluded: int
    m1_only: bool
    schema_version: str = field(default="memory_experiment_manifest.v1", init=False)
    input_manifest_digest: str = field(init=False, default="")

    def __post_init__(self):
        body = asdict(self)
        del body["input_manifest_digest"]
        object.__setattr__(self, "input_manifest_digest", digest(body))


def _isolated_path(path, live_memory_dir=None):
    # Reject aliases before following them, including a link in an intermediate directory.
    path = Path(os.path.abspath(path))
    roots = {
        Path(paths._LEGACY_DEFAULT_HOME),
        Path(__file__).resolve().parents[2],
        paths.data_dir(),
        paths.home(),
    }
    denied = {base.absolute() / name for base in roots for name in ("memory", "logs")}
    if live_memory_dir is not None:
        denied.add(Path(live_memory_dir).absolute())
    for part in (*reversed(path.parents), path):
        if part in denied or part.is_symlink():
            raise ValueError(
                "use an isolated snapshot outside live memory/ and logs/ without links"
            )
    return path


def assert_isolated_snapshot_dir(snapshot_dir, live_memory_dir=None) -> Path:
    root = _isolated_path(snapshot_dir, live_memory_dir)
    if not root.is_dir():
        raise ValueError("snapshot directory does not exist")
    return root


def _strings(values):
    if not isinstance(values, (list, tuple)) or any(
        not isinstance(v, str) or not v.strip() or v != v.strip() for v in values
    ):
        raise ValueError("expected explicit identities")
    return tuple(dict.fromkeys(values))


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field")
    return result


def objects(path):
    with path.open(encoding="utf8") as stream:
        for line in stream:
            if line.strip():
                obj = json.loads(line, object_pairs_hook=_unique)
                if not isinstance(obj, dict):
                    raise ValueError("expected an object")
                yield obj


def _record(row, *, promoted=False):
    roots = _strings(row["root_ancestry"])
    if not roots:
        raise ValueError("missing ancestry")
    flows = _strings(row["granted_flows"])
    text = row.get("text")
    sha = row.get("content_sha256")
    if text is not None:
        computed = hashlib.sha256(text.encode()).hexdigest()
        if sha is not None and sha != computed:
            raise ValueError("content mismatch")
        sha = computed
    if not isinstance(sha, str) or len(sha) != 64 or len(bytes.fromhex(sha)) != 32:
        raise ValueError("missing content hash")
    taint = row["trust_and_taint"]
    _strings([row["source_id"], row["source_kind"], row["authorship"], taint])
    if (
        external_untrusted(row)
        or external_untrusted(row.get("metadata"))
        or row["authorship"] == "external"
        or "external" in taint.lower()
        or "tainted" in taint.lower()
    ):
        taint = "untrusted_external:" + taint
    meta = digest(row)
    links = {
        k: str(row[k]) for k in ("target_ref", "claim_id", "skill_name", "entity") if row.get(k)
    }
    return EligibleMemoryRecord(
        row["source_id"],
        row["source_kind"],
        utc(row["occurred_at_utc"]),
        utc(row["acquired_at_utc"]),
        row.get("occurrence_hash") or meta,
        row["authorship"],
        taint,
        flows,
        roots,
        "active",
        promoted,
        sha,
        text if "memory_experiment" in flows else None,
        metadata_sha256=meta,
        **links,
    )


def _time(row):
    return max(row.occurred_at_utc, row.acquired_at_utc)


def _speaker_containers(path):
    """Validate both voices and the joined hash without granting a prose view."""
    for turn in objects(path):
        owner, reply = turn["segments"]
        expected = build_turn_segments(
            turn_id=turn["turn_id"],
            parent_container_id=turn["parent_container_id"],
            owner_segment_text=owner["content"],
            reply_segment_text=reply["content"],
            reply_delivered_origin=reply["provenance_source"],
            recorded_at=turn["recorded_at"],
            external_basis=reply["external_basis"],
        )
        if turn != expected or not turn["parent_container_id"] or not turn["turn_id"]:
            raise ValueError("invalid speaker projection")
        mid = turn["parent_container_id"]
        yield dict(
            source_id=mid,
            source_kind="telegram_exchange",
            authorship="mixed",
            bond_scope="owner",
            trust_and_taint="external_basis"
            if reply["external_basis"].get("basis_ids")
            else "basis_unknown",
            root_ancestry=(
                mid,
                turn["turn_id"],
                owner["occurrence_identity"],
                reply["occurrence_identity"],
            ),
            content_sha256=turn["parent_projection_sha256"],
            occurrence_hash=digest(turn),
            occurred_at_utc=turn["recorded_at"],
            acquired_at_utc=turn["recorded_at"],
            granted_flows=(),
        )


class MemoryExperimentReader:
    """One reader pins a single set of input bytes across causal prefixes."""

    def __init__(
        self,
        snapshot_dir,
        *,
        experiment_id="memory-phase0",
        bond_scope="owner",
        lifecycle_stage="gestation",
        live_memory_dir=None,
    ):
        self.root = assert_isolated_snapshot_dir(snapshot_dir, live_memory_dir)
        self.live_memory_dir = live_memory_dir
        self.base = self._safe("memory") if self._safe("memory").is_dir() else self.root
        self.logs = self._safe("logs") if self._safe("logs").is_dir() else self.root
        self.experiment_id = experiment_id
        self.bond_scope = bond_scope
        self.lifecycle_stage = lifecycle_stage
        _strings([experiment_id, bond_scope, lifecycle_stage])

    def _safe(self, name):
        path = _isolated_path(self.root / name, self.live_memory_dir)
        if not path.is_relative_to(self.root):
            raise ValueError("outside snapshot")
        if path.exists():
            info = path.stat()
            if not stat.S_ISDIR(info.st_mode) and (
                not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            ):
                raise ValueError("snapshot requires isolated regular files")
        return path

    def path(self, name):
        return self._safe(self.base / name)

    def log(self, name):
        return self._safe(self.logs / name)

    @contextmanager
    def connect(self, name):
        path = self.path(name)
        # immutable prevents SQLite creating -shm. Never silently ignore a pending WAL.
        for suffix in ("-wal", "-journal"):
            journal = self._safe(str(path) + suffix)
            if journal.exists() and journal.stat().st_size:
                raise sqlite3.DatabaseError("checkpoint the isolated copy before reading")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only = ON")
            db.execute("PRAGMA trusted_schema = OFF")
            yield db

    @cached_property
    def _inputs(self):
        from core.plastic.memory_experiment_ledger import read_ledger
        from core.plastic.memory_experiment_outcomes import read_outcomes

        rows, issues, water = read_ledger(self)
        prior, outcomes, problems, excluded = read_outcomes(self)
        rows = list(rows) + list(prior)
        issues = list(issues) + list(problems)
        layers = self.path("layer0.jsonl")
        try:
            rows += list(objects(layers))
        except FileNotFoundError:
            issues.append(UnavailableSource(layers.name, "absent"))
        except (ValueError, OSError):
            issues.append(UnavailableSource(layers.name, "invalid_export"))
        speaker = self.log("speaker_atomic_turns.jsonl")
        try:
            rows += list(_speaker_containers(speaker))
        except FileNotFoundError:
            issues.append(UnavailableSource(speaker.name, "absent"))
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            issues.append(UnavailableSource(speaker.name, "verification_failed"))
        episodes = []
        name = "lived_episodes.db"
        if not self.path(name).is_file():
            issues.append(UnavailableSource(name, "absent"))
        else:
            try:
                with self.connect(name) as db:
                    episodes = [
                        EpisodeStore._row_to_dict(r) for r in db.execute("SELECT * FROM episodes")
                    ]
            except (sqlite3.Error, KeyError, TypeError, ValueError):
                issues.append(UnavailableSource(name, "invalid_episodes"))
        revisions = None
        path = self.log("revision_ancestry.jsonl")
        try:
            revisions = list(objects(path))
        except (ValueError, OSError):
            issues.append(
                UnavailableSource(path.name, "verification_failed" if path.exists() else "absent")
            )
        return self._normalize(rows), episodes, revisions, outcomes, excluded, issues, water

    def _normalize(self, rows):
        """Hash immutable occurrences once, even across thousands of F1 prefixes."""
        prepared = []
        for row in rows:
            if not self._allowed(row):
                continue
            at = ""
            try:
                at = max(utc(row["occurred_at_utc"]), utc(row["acquired_at_utc"]))
                if not row.get("root_ancestry") or row.get("root_coverage", "known") != "known":
                    prepared.append((at, None, "missing_ancestry"))
                    continue
                correction = row.get("correction_of") or ""
                if correction:
                    _strings([correction])
                prepared.append((at, _record(row), correction))
            except (ValueError, KeyError, AttributeError, TypeError, OverflowError, OSError):
                prepared.append((at, None, "invalid_record"))
        return sorted(prepared, key=lambda row: row[0])

    def _allowed(self, row):
        if row.get("bond_scope") != self.bond_scope:
            return False
        for data in (row, row.get("metadata", {})):
            if not isinstance(data, dict) or any(
                data.get(key, self.bond_scope) != self.bond_scope
                for key in ("bond_scope", "bond_id", "tenant_id", "speaker_id")
            ):
                return False
            if (
                data.get("consent", True) is not True
                or data.get("unconsented")
                or data.get("privacy_access", "public") != "public"
                or data.get("lifecycle_stage", self.lifecycle_stage) != self.lifecycle_stage
                or (data.get("authorship") == "third_party" and data.get("consent") is not True)
            ):
                return False
        return True

    def _episode(self, ep, records, cutoff):
        # Native episode IDs cite parents, not necessarily independent roots.
        parents = _strings(ep["source_memory_ids"])

        def lookup(mid):
            if mid in records:
                return {}, dict(
                    root_coverage=root_ancestry.COVERAGE_KNOWN,
                    authoritative_root_ids=records[mid].root_ancestry,
                )

        roots, coverage = root_ancestry.resolve_roots(parents, lookup)
        if coverage != root_ancestry.COVERAGE_KNOWN:
            raise ValueError("missing ancestry")
        sources = [records[mid] for mid in parents]
        flows = sorted(set.intersection(*(set(s.granted_flows) for s in sources)))
        if (
            any("untrusted" in s.trust_and_taint for s in sources)
            or external_untrusted(ep)
            or ep.get("authorship") == "external"
        ):
            raise ValueError("untrusted ancestry")
        effective = ep.get("superseded_at")
        if ep["status"] != "active" and not effective:
            raise ValueError("undated supersession")
        original = {k: v for k, v in ep.items() if k != "status" and not k.startswith("superseded")}
        # M1PromotionStore.rebuild_source_index_from_episodes uses this same
        # discriminator. The shared episode store also contains reflections.
        promoted = ep["source_kind"] == "telegram_exchange"
        item = _record(
            dict(
                source_id=ep["id"],
                source_kind="lived_episode",
                root_ancestry=roots,
                authorship=ep.get("authorship") or "unknown",
                trust_and_taint="promoted_biography" if promoted else "derived_episode",
                granted_flows=flows,
                text=ep["title"] + "\n" + ep["summary"],
                occurred_at_utc=ep["occurred_at"],
                acquired_at_utc=ep["created_at"],
                original=original,
            ),
            promoted=promoted,
        )
        if effective and utc(effective) <= cutoff:
            item = replace(
                item, revision_standing_at_cutoff="superseded", metadata_sha256=digest(ep)
            )
        return item

    def prefix(self, *, knowledge_cutoff_utc, m1_only=False):
        """Project only candidates and coverage, without repeatedly serializing all history."""
        cutoff = utc(knowledge_cutoff_utc)
        rows, episodes, revisions, outcomes, excluded, issues, water = self._inputs
        errors = list(issues)
        records = {}
        changes = []
        candidates = []
        for at, item, target in rows:
            if at > cutoff:
                break
            if item is None:
                errors.append(UnavailableSource("layer0", target))
                continue
            candidates.append((item, target))
        counts = Counter(i.source_id for i, _ in candidates)
        for item, target in candidates:
            if counts[item.source_id] == 1:
                records[item.source_id] = item
                if target:
                    changes.append((_time(item), target, "corrected", item.metadata_sha256, ""))
            else:
                errors.append(UnavailableSource("layer0", "ambiguous_identity"))
        for ep in episodes:
            try:
                if max(utc(ep["created_at"]), utc(ep["occurred_at"])) > cutoff:
                    continue
                if not self._allowed({"bond_scope": "owner", **ep}):
                    continue
                item = self._episode(ep, records, cutoff)
                if item.source_id in records:
                    raise ValueError("ambiguous identity")
                records[item.source_id] = item
            except (ValueError, TypeError, KeyError, OverflowError, OSError):
                errors.append(
                    UnavailableSource("lived_episodes.db", "missing_or_ambiguous_ancestry")
                )
        epochs = []
        for rev in revisions or ():
            try:
                if rev.get("record") == revision_ancestry.GENESIS_KIND:
                    armed = utc(rev["armed_at"])
                    if armed <= cutoff:
                        if rev.keys() - {"record", "armed_at", "runtime_instance_id"}:
                            raise ValueError("invalid genesis")
                        epochs.append(armed)
                    continue
                at = utc(rev.get("created_at") or rev.get("recorded_at"))
                if at > cutoff:
                    continue
                # Use the native strict reader's identity check on the causal prefix.
                # An inconsistent later event cannot invalidate an earlier challenge.
                revision_ancestry._check_revision(rev)
                changes.append(
                    (
                        at,
                        rev["target_artifact_id"],
                        rev.get("relation_to_target", "challenged"),
                        digest(rev),
                        rev.get("target_content_hash", ""),
                    )
                )
            except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
                errors.append(UnavailableSource("revision_ancestry.jsonl", "verification_failed"))
        if revisions is not None and len(epochs) != 1:
            errors.append(UnavailableSource("revision_ancestry.jsonl", "unknown_coverage_epoch"))
        for outcome in outcomes:
            if _time(outcome) > cutoff:
                continue
            if outcome.source_kind == "belief_ledger_verification":
                key = "belief_claim:" + outcome.claim_id
                standing = "superseded" if outcome.superseding_claim_id else outcome.verdict
                changes.append((_time(outcome), key, standing, outcome.content_sha256, ""))
            # MeaningLedger corrects cue bindings, never the contents of the bound artifact.
        for at, key, standing, mark, expected in sorted(changes):
            item = records.get(key)
            if not item:
                continue
            if expected and expected != item.content_sha256:
                errors.append(UnavailableSource("revision_ancestry.jsonl", "target_hash_mismatch"))
                continue
            records[key] = replace(
                item,
                revision_standing_at_cutoff=standing,
                metadata_sha256=digest([item.metadata_sha256, mark]),
            )
        eligible = tuple(
            sorted(
                (i for i in records.values() if not m1_only or i.promoted_biography),
                key=lambda i: (_time(i), i.source_id),
            )
        )
        return eligible, tuple(dict.fromkeys(errors)), water

    def read(self, *, knowledge_cutoff_utc, m1_only=False) -> ExperimentManifest:
        cutoff = utc(knowledge_cutoff_utc)
        eligible, errors, water = self.prefix(knowledge_cutoff_utc=cutoff, m1_only=m1_only)
        _, _, _, outcomes, excluded, _, _ = self._inputs
        witnessed = tuple(
            sorted(
                (o for o in outcomes if _time(o) <= cutoff),
                key=lambda o: (o.occurred_at_utc, o.outcome_id),
            )
        )
        return ExperimentManifest(
            self.experiment_id,
            self.bond_scope,
            self.lifecycle_stage,
            water,
            cutoff,
            eligible,
            witnessed,
            errors,
            sum(utc(t) <= cutoff for t in excluded),
            m1_only,
        )


def split_root_disjoint_chronological(records, *, train_fraction=0.8):
    """Nearest safe time boundary. An indivisible cohort stays entirely in eval."""
    if not 0 < train_fraction < 1:
        raise ValueError("train_fraction must be between zero and one")
    rows = tuple(sorted(records, key=_time))
    last = {}
    for n, row in enumerate(rows):
        if not _strings(row.root_ancestry):
            raise ValueError("unknown root")
        for root in row.root_ancestry:
            last[root] = n
    end = 0
    cuts = []
    for n, row in enumerate(rows[:-1]):
        end = max(end, *(last[root] for root in row.root_ancestry))
        if n == end and _time(row) < _time(rows[n + 1]):
            cuts.append(n + 1)
    cut = min(cuts, key=lambda n: abs(n - train_fraction * len(rows)), default=0)
    return rows[:cut], rows[cut:]
