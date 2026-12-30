"""Read-only projections from owner-local host journals (Decisions 4, 27, 36, 41).

No ledger constructors, result mirrors, planner summaries or checkpoint loads.
Single-clock journals stamp acquisition at the host's recorded event time.
Keep rejected predictions and failed witnessed executions. A forecast, a
cancelled attempt without a process witness, and subjective time are not exits.
"""

from dataclasses import fields
import json
import sqlite3

from core.learning.technical_experience import project_execution
from core.plastic import belief_ledger as beliefs, meaning_ledger as meanings
from core.plastic.belief_ledger import digest
from core.plastic.memory_experiment_reader import (
    UnavailableSource,
    WitnessedOutcomeRecord,
    objects,
    utc,
)
from core.self_dev import myelinated_skills as skills
from core.self_dev.skill_guest import canonical


def _require(value):
    if not value:
        raise ValueError("inconsistent native receipt")


def _roots(*values):
    _require(values and all(isinstance(v, str) and v.strip() for v in values))
    return tuple(dict.fromkeys(values))


def _owner_scope(*entries):
    for record in entries:
        row = dict(record)
        if any(
            row.get(k, "owner") != "owner"
            for k in ("bond_scope", "bond_id", "speaker_id", "tenant_id")
        ):
            return False
        if row.get("consent", True) is not True or row.get("unconsented"):
            return False
    return True


def _prior(key, kind, at, roots, row, author, taint, **links):
    # Only link keys and hashes. The native journals grant no text flow.
    return dict(
        source_id=key,
        source_kind=kind,
        occurred_at_utc=at,
        acquired_at_utc=at,
        occurrence_hash=digest(canonical(dict(row))),
        authorship=author,
        trust_and_taint=taint,
        granted_flows=(),
        root_ancestry=roots,
        promoted_biography=False,
        content_sha256=digest(row["payload"] if "payload" in row.keys() else row["candidate"]),
        bond_scope="owner",
        **links,
    )


def _corrections(db, priors, missing):
    for row in db.execute(
        "SELECT * FROM meaning_events WHERE kind='owner_correction' ORDER BY seq"
    ):
        data = meanings._decode(row["payload"])
        if not _owner_scope(row, data):
            continue
        attrs = {f.name: data[f.name] for f in fields(meanings.CorrectionEvent) if f.name in data}
        attrs["rejects"] = tuple(map(meanings.TargetRef._from_record, data["rejects"]))
        attrs["rejected_exchange_ids"] = tuple(data.get("rejected_exchange_ids", ()))
        if data["binds"]:
            attrs["binds"] = meanings.TargetRef._from_record(data["binds"])
        event = meanings.CorrectionEvent(**attrs)
        meanings._validate_correction(event)
        meanings._scope(event.scope)
        _require(
            event.event_id == row["event_id"] and data["cue_key"] == meanings.cue_key(event.cue)
        )
        for parent in (event.pick_seq, event.retracts_seq):
            if parent is not None:
                earlier = db.execute(
                    "SELECT * FROM meaning_events WHERE seq=?", (parent,)
                ).fetchone()
                _require(
                    earlier
                    and parent < row["seq"]
                    and earlier["recorded_at"] <= row["recorded_at"]
                    and _owner_scope(earlier, meanings._decode(earlier["payload"]))
                )
        meanings._link(db, event, data)
        target = event.binds or (event.rejects[0] if len(event.rejects) == 1 else None)
        at = utc(row["recorded_at"])
        yield WitnessedOutcomeRecord(
            event.event_id,
            "meaning_ledger_correction",
            at,
            at,
            _roots(event.event_id),
            target_ref=target.key if target else "",
            cue=event.cue,
            entity=target.key if target and target.kind == "entity" else "",
            content_sha256=digest(canonical(dict(row))),
            trust_and_taint="owner_correction",
        )


def _beliefs(db, priors, missing):
    state = beliefs._Projection()
    claim_times = {}
    for row in db.execute("SELECT * FROM belief_events ORDER BY seq"):
        event = json.loads(row["payload"])
        if not _owner_scope(row, event):
            continue
        seq, at = row["seq"], utc(row["recorded_at"])
        kind = event["kind"]
        if kind in {"claim", "read_forecast"}:
            state.apply(seq, event)
            if kind == "claim":
                claim_times[seq] = at
            if kind == "read_forecast" or event["source_kind"] == beliefs._READ:
                continue
            origins = [event.get(k) for k in ("source_ref", "source_memory_id") if event.get(k)]
            if not origins:
                missing.append(UnavailableSource("belief_claim", "missing_ancestry"))
                continue
            source = event["source_kind"]
            # The topic may itself be private prose. Reuse the ledger's
            # subject hash except for a native, already-hashed path key.
            target = (
                event["topic_key"]
                if event["predicate"] == "workshop_read.mention"
                else state.claims[seq].topic
            )
            priors.append(
                _prior(
                    f"belief_claim:{seq}",
                    "belief_claim",
                    at,
                    _roots(*origins),
                    row,
                    source,
                    "external_untrusted" if source == "external_web" else "unverified_claim",
                    claim_id=str(seq),
                    target_ref=target,
                )
            )
            continue

        _require(kind == "verification" and event["verifier_kind"] in beliefs._VERIFIERS)
        cid, ref, verdict = event["claim_id"], event["evidence_ref"], event["verdict"]
        claim = state.claims[cid]
        previous = state.receipts.get(ref)
        measurement = beliefs._receipt(
            claim.topic,
            event["verifier_kind"],
            event["observed_truth"],
            event.get("self_selected", False),
        )
        _require(
            type(cid) is int
            and claim_times[cid] <= at
            and claim.source_kind not in beliefs._NONFACT
            and claim.source_kind != event["verifier_kind"]
            and (previous is None or previous[1] == measurement)
            and verdict in beliefs._VERDICTS
            and (cid, ref) not in state.checked
            and ref not in state.origins
            and ref not in state.memories
        )
        outcome_kind = "belief_ledger_verification"
        occurred = at
        target = claim.topic
        superseding = event["superseding_claim_id"]
        if superseding is not None:
            replacement = state.claims[superseding]
            _require(
                type(superseding) is int
                and verdict == "refuted"
                and replacement.status == "confirmed"
                and replacement.topic == claim.topic
                and replacement.source_kind != "external_web"
                and replacement.content_hash != claim.content_hash
            )
        if "consequence" in event:
            consequence = event["consequence"]
            ticket, forecast = state.pending_reads[ref]
            target = forecast["topics"][forecast["selected"]]
            _require(
                claim.source_kind == beliefs._READ
                and forecast["claim_id"] == cid
                and consequence["forecast_id"] == ticket
                and consequence["topic"] == target
                and consequence["execution_root_id"] == ref
                and event["verifier_kind"] == "tool_execution"
                and consequence["outcome"]
                == {"confirmed": "completed", "refuted": "missing"}[verdict]
                and forecast["sealed_at"] <= consequence["ended_at"] <= row["recorded_at"]
            )
            occurred = utc(consequence["ended_at"])
            _require(claim_times[cid] <= occurred)
            outcome_kind = "read_experience_receipt"
            if forecast["provenance"] != "ordinary_life":
                continue
        else:
            _require(claim.source_kind != beliefs._READ and ref not in state.read_roots)
        state.apply(seq, event)
        if verdict == "inconclusive" or claim.domain not in {
            "verifiable_world",
            "self_observation",
        }:
            continue
        yield WitnessedOutcomeRecord(
            f"belief:{seq}",
            outcome_kind,
            occurred,
            at,
            _roots(ref),
            claim_id=str(cid),
            verdict=verdict,
            superseding_claim_id=str(superseding) if superseding is not None else "",
            target_ref=target,
            content_sha256=digest(canonical(dict(row))),
            trust_and_taint="external_untrusted"
            if claim.source_kind == "external_web"
            else "host_verification",
        )


def _workshop(db, priors, missing, *, apprentice=False):
    kind = "workshop_apprentice_attempt" if apprentice else "workshop_skill_attempt"
    for row in db.execute("SELECT * FROM attempts ORDER BY id"):
        report = json.loads(row["summary"])
        evidence = json.loads(row["witnesses"])
        if not _owner_scope(row, report, json.loads(row["candidate"])):
            continue
        name, version = row["name"], row["version"]
        skills._name(name)
        _require(type(report["web_tainted"]) is bool and report["version"] == version)
        if apprentice:
            # Same receipt as workshop_apprentice._checked, without importing torch.
            payload = [row[k] for k in ("candidate", "summary", "witnesses")]
            _require(
                row["receipt"] == digest(canonical(payload))
                and report["web_tainted"] == evidence["web_tainted"]
            )
            if version is None:
                # Failed training may never have reached a guest.
                missing.append(UnavailableSource(kind, "unverified_training"))
                continue
            _require(
                report["name"] == name
                and evidence["state_digest"]
                and evidence["stages"]
                and all(
                    s.get("substrate") == "workshop_bwrap" and s["ok"] is True
                    for s in evidence["stages"]
                )
            )
        elif version is not None:
            skills._checked(row)
        else:
            # _checked verifies successful versions only. A failed case also
            # has a measured exit, but an unstarted one has no such evidence.
            spec = json.loads(row["candidate"])
            _require(
                spec["name"] == report["name"] == name
                and digest(canonical(spec)) == report["candidate_sha256"]
            )
            observed = [w for w in evidence if w.get("substrate") == "workshop_bwrap"]
            if not observed:
                missing.append(UnavailableSource(kind, "missing_process_witness"))
                continue
            _require(
                all(type(w["returncode"]) is int for w in observed)
                and sum(w["ok"] is False for w in observed) == report["failed"]
            )
        key = f"{kind}:{row['id']}"
        at, roots = utc(row["at"]), _roots(row["root"])
        taint = "web_tainted" if report["web_tainted"] else "workshop"
        priors.append(_prior(key, kind, at, roots, row, "workshop", taint, skill_name=name))
        yield WitnessedOutcomeRecord(
            key,
            kind,
            at,
            at,
            roots,
            skill_name=name,
            content_sha256=digest(canonical(dict(row))),
            trust_and_taint=taint,
        )


def _exits(path):
    seen = set()
    for row in objects(path):
        if (
            not _owner_scope(row)
            or row.get("provenance_class") != "ordinary_life"
            or row.get("returncode") is None
        ):
            continue
        _require(type(row["returncode"]) is int and row["action"])
        project_execution(row, provenance="ordinary_life", actions=(row["action"],))
        root = row["execution_root_id"]
        _require(root not in seen)
        seen.add(root)
        roots = _roots(root, row["turn_root_id"]) if row.get("turn_root_id") else _roots(root)
        at = utc(row["ended_at"])
        yield WitnessedOutcomeRecord(
            root,
            "tool_execution_receipt",
            at,
            at,
            roots,
            cue=row["action"],
            target_ref=row.get("execution_fingerprint", ""),
            content_sha256=digest(canonical(row)),
            trust_and_taint="process_exit_only",
        )


def read_outcomes(reader):
    """Single pass over native stores. Only the owner partition is identifiable."""
    priors, outcomes, missing, attributed = [], [], [], []
    if reader.bond_scope != "owner":
        return [], [], [UnavailableSource("native_journals", "unbound_bond_scope")], []
    for name, load in (
        ("plastic/meaning_ledger.db", _corrections),
        ("plastic/belief_ledger.db", _beliefs),
        (".workshop_skills/ordinary_life.sqlite3", _workshop),
        (".workshop_apprentices/ordinary_life.sqlite3", _workshop),
        ("subjective_duration.db", None),
        ("execution_receipts.jsonl", None),
    ):
        try:
            path = reader.log(name) if name == "execution_receipts.jsonl" else reader.path(name)
            if not path.is_file():
                missing.append(UnavailableSource(name, "absent"))
                continue
            if name == "execution_receipts.jsonl":
                outcomes.extend(list(_exits(path)))
                continue
            # Stage each file. A torn suffix must invalidate its own prefix.
            staged, problems = [], []
            with reader.connect(name) as db:
                if name == "subjective_duration.db":
                    # Legacy owner contacts carry a pre-bond sentinel.
                    attributed = [
                        utc(row["ts_utc"])
                        for row in db.execute("SELECT * FROM subjective_duration_salience_events")
                        if dict(row).get("bond_id") == "_LEGACY" or _owner_scope(row)
                    ]
                    continue
                elif load is _workshop:
                    rows = list(_workshop(db, staged, problems, apprentice="apprentices" in name))
                else:
                    rows = list(load(db, staged, problems))
            priors.extend(staged)
            outcomes.extend(rows)
            missing.extend(problems)
        except (
            sqlite3.Error,
            OSError,
            ValueError,
            TypeError,
            LookupError,
            AttributeError,
            RecursionError,
            OverflowError,
        ):
            missing.append(UnavailableSource(name, "verification_failed"))
    return priors, outcomes, missing, attributed
