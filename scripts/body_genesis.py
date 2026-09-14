#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Canonical body-node genesis ceremony — PREPARED, NOT EXECUTED (2026-09-13).

Mints `body.node@1` once, under explicit owner authorization, and writes:

    config/body/node_id            the id carrier, mode 0600, outside git
    logs/body/genesis.jsonl        body.node@1, the first body.node.boot@1, and the
                                   genesis receipt (its own execution root)

Refuses when: no --owner-authorized flag; a carrier already exists; an existing
genesis record names a node id (clone protection: a second mint never silently
coexists with a first). Records life_stage separately from provenance and never
reads, writes or names the creation manifest.

Dry run: `--dry-run` prints what would be written and touches nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import secrets
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEFAULT_CARRIER = Path("config/body/node_id")
DEFAULT_EVIDENCE = Path("logs/body/genesis.jsonl")
LIFE_STAGE = "pre_birth"          # a life-stage axis; NOT a provenance class


class GenesisRefused(RuntimeError):
    pass


def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return "unknown"


def _machine_attributes() -> dict:
    u = platform.uname()
    mid = None
    try:
        mid = Path("/etc/machine-id").read_text().strip()
    except OSError:
        pass
    return {"hostname": socket.gethostname(), "machine_id": mid, "sysname": u.system, "release": u.release,
            "machine": u.machine, "note": "observed attributes; never the identity"}


def plan(*, carrier: Path, evidence: Path, owner_authorized: bool, provenance_class: str) -> dict:
    if not owner_authorized:
        raise GenesisRefused("genesis requires explicit owner authorization")
    if carrier.exists():
        raise GenesisRefused(f"a node carrier already exists at {carrier}; genesis never re-mints")
    if evidence.exists():
        for line in evidence.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line).get("kind") == "body.node@1":
                raise GenesisRefused("a genesis record already exists; a second mint would be a clone or a succession, "
                                     "and both are owner rulings, not a ceremony")
    node_id = secrets.token_hex(16)
    root = secrets.token_hex(16)
    boot = _boot_id()
    now = time.time()
    wall = datetime.now(timezone.utc).isoformat()
    node = {"kind": "body.node@1", "body_node_id": node_id,
            "body_node_id_basis": "minted once by the owner-authorized genesis ceremony; never derived",
            "minted_at": {"wall_utc": wall, "unix": now, "mono_ns": time.monotonic_ns(),
                          "clock_domain": f"mono:{node_id}:{boot}"},
            "minting_authority": {"ceremony": "scripts/body_genesis.py", "owner_authorized": True,
                                  "genesis_receipt_root": root},
            "retained_at": {"carrier": str(carrier), "mode": "0600", "outside_git": True},
            "attributes_observed": [dict(_machine_attributes(), observed_at=wall)],
            "status": "active", "life_stage": LIFE_STAGE, "provenance_class": provenance_class}
    boot_rec = {"kind": "body.node.boot@1", "body_node_id": node_id, "boot_id": boot, "first_seen_wall": wall,
                "kernel": platform.uname().release, "clock_domain": f"mono:{node_id}:{boot}",
                "provenance_class": provenance_class}
    receipt = {"kind": "body.genesis_receipt@1", "execution_root_id": root, "body_node_id": node_id,
               "wall_utc": wall, "carrier_sha256": hashlib.sha256((node_id + "\n").encode()).hexdigest(),
               "life_stage": LIFE_STAGE, "provenance_class": provenance_class,
               "conflict_protection": "body.node.identity_conflict@1 (research-qualified, b47d83a) applies to every later witness of this id"}
    return {"carrier": carrier, "evidence": evidence, "node_id": node_id, "records": [node, boot_rec, receipt]}


def execute(p: dict) -> None:
    carrier, evidence = p["carrier"], p["evidence"]
    carrier.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(carrier, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(p["node_id"] + "\n")
    evidence.parent.mkdir(parents=True, exist_ok=True)
    with evidence.open("a", encoding="utf-8") as fh:
        for r in p["records"]:
            fh.write(json.dumps(r, sort_keys=True) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="canonical body-node genesis (owner ceremony)")
    ap.add_argument("--owner-authorized", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--carrier", default=str(DEFAULT_CARRIER))
    ap.add_argument("--evidence", default=str(DEFAULT_EVIDENCE))
    args = ap.parse_args(argv)
    from core.actions.execution_identity import provenance_class
    try:
        p = plan(carrier=Path(args.carrier), evidence=Path(args.evidence),
                 owner_authorized=args.owner_authorized, provenance_class=provenance_class())
    except GenesisRefused as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}))
        return 2
    if args.dry_run:
        print(json.dumps({"status": "dry_run", "would_write": [str(p["carrier"]), str(p["evidence"])],
                          "records": [r["kind"] for r in p["records"]], "life_stage": LIFE_STAGE}))
        return 0
    execute(p)
    print(json.dumps({"status": "minted", "carrier": str(p["carrier"]), "evidence": str(p["evidence"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
