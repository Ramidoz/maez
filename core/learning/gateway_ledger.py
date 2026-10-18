"""Prospective transport-completion ledger. No runtime history discovery.

Adapted from reviewed M6 gateway_process_writer_001. Hashes/clock claims are
source-owned, not authentication of hardware or model identity. Torn/invalid
journals refuse whole replay; bytes are never silently repaired.
"""

import copy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
import re
import stat
import threading
import time
from core.routing.brain_gateway import (
    current_purpose as current_purpose,
    current_producer as current_producer,
)
from core.routing.cancellable_brain_call import BrainPreempted as BrainPreempted
from core.cognition.candidate_delivery import build_delivered_candidate
from core.memory.revision_ancestry import build as build_revision

STAGES = {
    "first": ("daemon_cycle_generation", "daemon.cycle_reasoning"),
    "retry": ("daemon_cycle_retry", "daemon.cycle_reasoning_retry"),
}
BYTE_CAP, ROW_CAP, CALL_CAP = 61440, 256, 32
SOURCE = "core.routing.brain_gateway.submit.terminal.v1"
SCHEMA = "gateway_capability.v1"
TARGET = "normal_completion_given_uncensored_matching_call"
ROW_BYTES = {"PREPARED_FORECAST": 512, "PRE_SEAL": 512, "SOURCE_RECEIPT": 1024, "REVISION": 4096}


def canonical(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(v):
    return hashlib.sha256(canonical(v)).hexdigest()


def valid_context(stage, generation):
    if (
        stage not in STAGES
        or not isinstance(generation, str)
        or re.fullmatch("[0-9a-f]{64}", generation) is None
    ):
        raise ValueError("unqualified technical context")
    return stage + "@" + generation


def context_valid(context):
    try:
        return valid_context(*context.split("@")) == context
    except (ValueError, TypeError, AttributeError):
        return False


def decode_rows(raw):
    if not raw or len(raw) > BYTE_CAP or not raw.endswith(b"\n"):
        raise ValueError("empty/torn/over-cap journal; tail UNKNOWN")
    head = "0" * 64
    rows = []
    for n, line in enumerate(raw.splitlines()):
        row = json.loads(line)
        if (
            set(row) != {"seq", "previous", "kind", "payload"}
            or row["seq"] != n
            or row["previous"] != head
            or canonical(row) != line
            or n >= ROW_CAP
        ):
            raise ValueError("journal chain/order/canonical")
        head = digest(row)
        rows.append((row, head))
    return rows


class Journal:
    def __init__(self, path, fsync):
        parent = path.parent.stat()
        if (
            path.name != "journal.jsonl"
            or path.is_symlink()
            or parent.st_uid != os.getuid()
            or stat.S_IMODE(parent.st_mode) != 0o700
        ):
            raise ValueError("technical owner journal")
        fd = os.open(
            path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600
        )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.f = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        self.fsync = fsync
        self.n = self.size = 0
        self.head = "0" * 64
        self.rows = []

    def append(self, kind, payload):
        row = dict(seq=self.n, previous=self.head, kind=kind, payload=payload)
        raw = canonical(row) + b"\n"
        if self.n >= ROW_CAP or self.size + len(raw) > BYTE_CAP:
            raise ValueError("journal capacity")
        if self.f.write(raw) != len(raw):
            raise OSError("partial append retained")
        self.f.flush()
        self.fsync(self.f.fileno())
        self.head = digest(row)
        self.n += 1
        self.size += len(raw)
        self.rows.append(row)
        return self.head, time.monotonic_ns()

    def close(self):
        self.f.close()


class Organ:
    def __init__(self):
        self.lock = threading.RLock()
        self.cells = {}
        self.roots = {}
        self.revisions = {}
        self.enabled = False
        self.failed = False
        self.deadline = self.not_after = 0.0

    def _active(self):
        return (
            self.enabled
            and not self.failed
            and time.monotonic() < self.deadline
            and time.time() < self.not_after
        )

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(dict(cells=self.cells, roots=self.roots, revisions=self.revisions))

    def probability(self, context):
        with self.lock:
            a, b = self.cells.get(context, [0, 0])
            return (b + 0.5) / (a + b + 1)

    def packet(self, stage, generation):
        with self.lock:
            return self._packet(stage, generation)

    def _packet(self, stage, generation):
        context = valid_context(stage, generation)
        if not self._active() or sum(self.cells.get(context, [])) < 2:
            return ""
        roots = self.roots[context]
        inference = dict(
            kind="INFERENCE",
            target="gateway_normal_completion",
            conditioning="uncensored_terminal_calls_only",
            context=context,
            q=self.probability(context),
            n=sum(self.cells[context]),
            applicability="UNKNOWN",
            uncertainty="UNCALIBRATED",
            classification="SOURCE_DERIVED_TECHNICAL_ESTIMATE",
        )
        identity = digest([inference, roots, self.revisions[context]])
        envelope = build_delivered_candidate(
            artifact_id=identity,
            content_sha256=digest(inference),
            original_producer=SOURCE,
            provenance_source="technical_inference",
            source_type="technical_prediction",
            trust_tier="untrusted",
            authoritative_root_ids=roots,
            root_coverage="partial",
            has_revision_ancestry=True,
            revision_envelope=[self.revisions[context]],
            promotion_status="unadjudicated",
        )
        raw = (
            "OPTIONAL TECHNICAL INFERENCE\n"
            + canonical(dict(inference=inference, envelope=envelope)).decode()
        )
        return raw if len(raw.encode()) <= 4096 else ""


class Ledger:
    def __init__(
        self,
        path,
        fsync,
        issued_ns,
        deadline_ns,
        issued_at,
        not_after,
        active,
        authority_sha256,
        max_opportunities=32,
    ):
        self.model = Organ()  # existing estimator only; no old data/store
        self.pending, self.receipts, self.preseals = {}, {}, {}
        self.forecasts = 0
        self.active = active
        self.journal = Journal(path, fsync)
        try:
            self.append(
                "GENESIS",
                dict(
                    schema=SCHEMA,
                    provenance="native_gateway",
                    target=TARGET,
                    issued_ns=issued_ns,
                    deadline_ns=deadline_ns,
                    issued_at=issued_at,
                    not_after=not_after,
                    authority_sha256=authority_sha256,
                    max_opportunities=max_opportunities,
                ),
            )
        except BaseException:
            self.journal.close()
            raise

    def append(self, kind, p):
        if not self.active():
            raise ValueError("inactive worker")
        # Validate a bounded detached transition BEFORE disk sees any payload.
        # This copy is never retained/published; real state advances after fsync.
        candidate = Ledger.__new__(Ledger)
        candidate.model = Organ()
        for name in ("cells", "roots", "revisions", "enabled", "deadline", "not_after"):
            setattr(candidate.model, name, copy.deepcopy(getattr(self.model, name)))
        for name in ("pending", "receipts", "preseals", "forecasts"):
            setattr(candidate, name, copy.deepcopy(getattr(self, name)))
        if hasattr(self, "scope"):
            candidate.scope = dict(self.scope)
        row = dict(seq=self.journal.n, previous=self.journal.head, kind=kind, payload=p)
        candidate.apply(kind, p, digest(row))
        if kind in ROW_BYTES:
            raw = (
                canonical(
                    dict(seq=self.journal.n, previous=self.journal.head, kind=kind, payload=p)
                )
                + b"\n"
            )
            if len(raw) > ROW_BYTES[kind]:
                raise ValueError("opportunity row ceiling")
        identity, stamp = self.journal.append(kind, p)
        if not self.active():
            raise ValueError("inactive after fsync")
        self.apply(kind, p, identity)
        return identity, stamp

    def prepare(self, context):
        if context in self.pending:
            return None
        # Reserve *all* outstanding completions, not just the new opportunity.
        # Censored outcomes need less, but releasing that allowance early would
        # assume an outcome before it exists. IO failures still leave honest tails.
        remaining = []
        for c in self.pending:
            if c not in self.preseals:
                remaining.append("PRE_SEAL")
            if c not in self.receipts:
                remaining.append("SOURCE_RECEIPT")
            remaining.append("REVISION")
        required_bytes = sum(ROW_BYTES[k] for k in remaining) + sum(ROW_BYTES.values())
        required_rows = len(remaining) + len(ROW_BYTES)
        if (
            self.forecasts >= self.scope["max_opportunities"]
            or self.journal.size + required_bytes > BYTE_CAP
            or self.journal.n + required_rows > ROW_CAP
        ):
            return None
        created = time.monotonic_ns()
        forecast, fsync_ns = self.append(
            "PREPARED_FORECAST",
            dict(
                context=context,
                q=self.model.probability(context),
                ordinal=self.forecasts + 1,
                created_ns=created,
            ),
        )
        preseal, sealed = self.append(
            "PRE_SEAL",
            dict(forecast=forecast, forecast_fsync_ns=fsync_ns, created_ns=time.monotonic_ns()),
        )
        return dict(
            context=context,
            forecast=forecast,
            preseal=preseal,
            sealed_ns=sealed,
            q=self.pending[context]["q"],
        )

    def update(self, context):
        f, r = self.pending[context], self.receipts[context]
        cells = copy.deepcopy(self.model.cells)
        cells.setdefault(context, [0, 0])[int(r["status"] == "COMPLETE")] += 1
        revision = build_revision(
            target_artifact_id=f["id"],
            target_content_hash=digest(f),
            relation_to_target="qualifies",
            revision_origin="sensor_evidence",
            basis_artifact_ids=(r["call_root"],),
            basis_content_hashes=(digest(r),),
            actor=SOURCE,
            created_at=datetime.fromtimestamp(r["ended_at"], timezone.utc).isoformat(),
            resolver=lambda aid: f if aid == f["id"] else r if aid == r["call_root"] else None,
        ).to_dict()
        return dict(
            context=context,
            forecast=f["id"],
            receipt_sha256=digest(r),
            cells=cells,
            revision=revision,
        )

    def outcome(self, p):
        self.append("SOURCE_RECEIPT", p)
        if p["status"] != "CENSORED":
            self.append("REVISION", self.update(p["context"]))

    def apply(self, kind, p, identity):
        if kind == "GENESIS":
            if (
                set(p)
                != {
                    "schema",
                    "provenance",
                    "target",
                    "issued_ns",
                    "deadline_ns",
                    "issued_at",
                    "not_after",
                    "authority_sha256",
                    "max_opportunities",
                }
                or type(p["max_opportunities"]) is not int
                or not 1 <= p["max_opportunities"] <= CALL_CAP
                or not isinstance(p["authority_sha256"], str)
                or re.fullmatch("[0-9a-f]{64}", p["authority_sha256"]) is None
                or p["schema"] != SCHEMA
                or p["provenance"] != "native_gateway"
                or p["target"] != TARGET
                or not 0 < p["deadline_ns"] - p["issued_ns"] <= 900e9
                or not 0 < p["not_after"] - p["issued_at"] <= 900
            ):
                raise ValueError("scope")
            self.scope = dict(p)
            self.model.enabled = True
            self.model.deadline = p["deadline_ns"] / 1e9
            self.model.not_after = p["not_after"]
        elif kind == "SESSION":
            if p != {"unresolved": sorted(f["id"] for f in self.pending.values())}:
                raise ValueError("old opportunity binding")
            self.pending, self.preseals, self.receipts = {}, {}, {}
        elif kind == "PREPARED_FORECAST":
            if (
                set(p) != {"context", "q", "ordinal", "created_ns"}
                or not context_valid(p["context"])
                or p["context"] in self.pending
                or len(set(self.model.cells) | set(self.pending) | {p["context"]}) > 4
                or p["ordinal"] != self.forecasts + 1
                or self.forecasts >= self.scope["max_opportunities"]
                or p["q"] != self.model.probability(p["context"])
                or type(p["created_ns"]) is not int
                or not self.scope["issued_ns"] <= p["created_ns"] < self.scope["deadline_ns"]
            ):
                raise ValueError("prospective opportunity")
            self.forecasts += 1
            self.pending[p["context"]] = dict(p, id=identity)
        elif kind == "PRE_SEAL":
            matches = [c for c, f in self.pending.items() if f["id"] == p.get("forecast")]
            if len(matches) != 1:
                raise ValueError("seal target")
            c = matches[0]
            if (
                set(p) != {"forecast", "forecast_fsync_ns", "created_ns"}
                or c in self.preseals
                or not self.pending[c]["created_ns"]
                <= p["forecast_fsync_ns"]
                <= p["created_ns"]
                < self.scope["deadline_ns"]
            ):
                raise ValueError("seal chronology")
            self.preseals[c] = dict(p, id=identity)
        elif kind == "SOURCE_RECEIPT":
            c = p.get("context")
            f, s = self.pending.get(c), self.preseals.get(c)
            if (
                set(p)
                != {
                    "context",
                    "forecast",
                    "preseal",
                    "sealed_ns",
                    "began_ns",
                    "ended_ns",
                    "ended_at",
                    "call_root",
                    "status",
                }
                or f is None
                or s is None
                or c in self.receipts
                or p["forecast"] != f["id"]
                or p["preseal"] != s["id"]
                or p["status"] not in {"COMPLETE", "ERROR", "CENSORED"}
                or any(type(p[k]) is not int for k in ("sealed_ns", "began_ns", "ended_ns"))
                or not s["created_ns"]
                <= p["sealed_ns"]
                < p["began_ns"]
                <= p["ended_ns"]
                < self.scope["deadline_ns"]
                or not self.scope["issued_at"] <= p["ended_at"] < self.scope["not_after"]
                or p["call_root"] != digest(["native_gateway_call", p["forecast"], p["began_ns"]])
            ):
                raise ValueError("source receipt binding")
            if p["status"] == "CENSORED":
                del self.pending[c], self.preseals[c]
            else:
                self.receipts[c] = dict(p)
        elif kind == "REVISION":
            c = p.get("context")
            if c not in self.receipts or p != self.update(c):
                raise ValueError("retained transition")
            self.model.cells = copy.deepcopy(p["cells"])
            self.model.roots[c] = (self.model.roots.get(c, []) + [self.receipts[c]["call_root"]])[
                -8:
            ]
            self.model.revisions[c] = copy.deepcopy(p["revision"])
            del self.pending[c], self.preseals[c], self.receipts[c]
        else:
            raise ValueError("foreign row")


def restore_bytes(raw):
    rows = decode_rows(raw)
    ledger = Ledger.__new__(Ledger)
    ledger.model = Organ()
    ledger.pending, ledger.receipts, ledger.preseals = {}, {}, {}
    ledger.forecasts = 0
    for i, (row, identity) in enumerate(rows):
        if (i == 0 and row["kind"] != "GENESIS") or (i > 0 and row["kind"] == "GENESIS"):
            raise ValueError("genesis binding")
        if row["kind"] in ROW_BYTES and len(canonical(row)) + 1 > ROW_BYTES[row["kind"]]:
            raise ValueError("row ceiling")
        ledger.apply(row["kind"], row["payload"], identity)
    return dict(
        state=ledger.model.snapshot(),
        unresolved={c: f["id"] for c, f in ledger.pending.items()},
        publication="UNKNOWN_FROM_JOURNAL",
        journal_sha256=hashlib.sha256(raw).hexdigest(),
    )
