"""Offline developmental history. Decision 35 scars, no live transition.

The local hash chain detects corruption. It is not an externally anchored
signature against an operator replacing an entire database.
"""

from contextlib import closing, contextmanager
from dataclasses import asdict
import json
import sqlite3

from core.plastic.memory_experiment_reader import digest
from core.plastic.memory_lens_forge import isolated_file
from core.self_dev.skill_guest import canonical


class ConsentCardRequired(ValueError):
    """Decisions 19–21 and ADRs 0045–0046 reserve live influence."""


class MemoryLensRegistry:
    def __init__(self, db_path):
        self.path = isolated_file(db_path)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS transitions(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    payload TEXT NOT NULL, receipt_sha256 TEXT NOT NULL UNIQUE);
                CREATE TRIGGER IF NOT EXISTS immutable_update BEFORE UPDATE ON transitions
                    BEGIN SELECT RAISE(ABORT,'immutable'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_delete BEFORE DELETE ON transitions
                    BEGIN SELECT RAISE(ABORT,'immutable'); END;
            """)

    @contextmanager
    def _db(self):
        for suffix in ("", "-wal", "-shm", "-journal"):
            isolated_file(str(self.path) + suffix)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            yield db

    @staticmethod
    def _read(db):
        rows = {}
        previous = ""
        count = 0
        for seq, payload, sha in db.execute("SELECT * FROM transitions ORDER BY seq"):
            obj = json.loads(payload)
            count += 1
            if (
                count != seq
                or obj["previous"] != previous
                or sha != digest(obj)
                or canonical(obj) != payload
                or obj["live_influence"] is not False
            ):
                raise ValueError("registry receipt mismatch")
            previous = sha
            rows.setdefault((obj["lens_id"], obj["version"]), []).append(
                dict(obj, receipt_sha256=sha)
            )
        high = db.execute("SELECT seq FROM sqlite_sequence WHERE name='transitions'").fetchone()
        if high and high[0] != count:
            raise ValueError("truncated registry")
        return rows, previous

    def verify_integrity(self):
        try:
            with self._db() as db:
                self._read(db)
            return True
        except (ValueError, KeyError, TypeError, sqlite3.Error, OSError, RecursionError):
            return False

    def get(self, lens_id, version):
        with self._db() as db:
            rows, _ = self._read(db)
            events = rows[lens_id, version]
            return dict(events[-1], transition_history=events)

    @contextmanager
    def _writer(self):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows, previous = self._read(db)

            def append(**entry):
                nonlocal previous
                entry.pop("receipt_sha256", None)
                entry["previous"] = previous
                previous = digest(entry)
                db.execute(
                    "INSERT INTO transitions(payload,receipt_sha256) VALUES(?,?)",
                    (canonical(entry), previous),
                )

            yield {k: v[-1] for k, v in rows.items()}, append

    def _propose(self, plan, lens):
        with self._writer() as (rows, append):
            if (lens.lens_id, lens.version) in rows:
                raise ValueError("version exists")
            if lens.parent_version is not None and (lens.lens_id, lens.parent_version) not in rows:
                raise ValueError("unknown parent")
            append(
                lens_id=lens.lens_id,
                version=lens.version,
                parent_version=lens.parent_version,
                tier=lens.tier,
                gap_id=plan.gap_id,
                hypothesis=plan.hypothesis,
                spec_sha256=plan.lens_sha256,
                input_manifest_digest=plan.input_manifest_digest,
                pre_registration_digest=plan.pre_registration_digest,
                registration=asdict(plan),
                state="PROPOSED",
                evaluation_receipt=None,
                audit_receipt=None,
                slot_index=None,
                retirement_reason=None,
                live_influence=False,
            )

    def _finish(self, plan, result, roots):
        """Internal host evaluator path only. No guest access or public admission API."""
        with self._writer() as (rows, append):
            row = rows[plan.lens_id, plan.lens_version]
            if (
                row["state"] != "PROPOSED"
                or row["registration"] != asdict(plan)
                or result["pre_registration_digest"] != plan.pre_registration_digest
            ):
                raise ValueError("unbound evaluation")
            if result["verdict"] == "ADMIT_SHADOW" and (
                set(result["gates"])
                != {"sufficient", "invariants", "rent", "incumbent", "controls", "placebo"}
                or not all(result["gates"].values())
                or result["n"] < plan.min_cases
                or result["causal"]["holm_pass"] is False
                or not roots
            ):
                raise ValueError("inconsistent admission")
            row["root_receipts"] = roots
            row["evaluation_receipt"] = result
            rent = result["rent"]
            if rent["authority_invariants_ok"] and rent["deterministic"]:
                append(**dict(row, state="SANDBOX_VERIFIED"))
                append(**dict(row, state="EVALUATED"))
                if result["verdict"] == "ADMIT_SHADOW":
                    used = {r["slot_index"] for r in rows.values()}
                    for slot in range(16):
                        if slot not in used:
                            append(**dict(row, state="SHADOW", slot_index=slot))
                            return
            reason = "slots_full" if result["verdict"] == "ADMIT_SHADOW" else result["verdict"]
            append(**dict(row, state="DORMANT", retirement_reason=reason))

    def transition(self, lens_id, version, state, *, live_influence=False):
        if state == "ACTIVE" or live_influence:
            raise ConsentCardRequired("consent_card_required (ADRs 0045–0046)")
        raise ValueError("use the host evaluator or demote_to_dormant")

    def _audit(self, lens_id, version, reason, audit_receipt, *, expected=None, roots=()):
        with self._writer() as (rows, append):
            row = rows[lens_id, version]
            if row["state"] != "SHADOW" or (expected and expected != row["receipt_sha256"]):
                raise ValueError("shadow changed")
            row["root_receipts"].extend(roots)
            if reason:
                row.update(state="DORMANT", slot_index=None, retirement_reason=reason)
            append(**dict(row, audit_receipt=audit_receipt))

    def demote_to_dormant(self, lens_id, version, reason, audit_receipt):
        if not reason or not audit_receipt:
            raise ValueError("reason and receipt required")
        self._audit(lens_id, version, reason, audit_receipt)
