# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Trace quarantine — mechanical exclusion of rows whose provenance is
known to be test-connected, without touching the rows themselves.

Owner ruling 2026-09-11. Four synthetic s4_intercept fixture traces reached
the canonical store before the writer was routed through provenance
isolation. They stay where they are; their standing is recorded in
``docs/provenance/trace_quarantine_2026-09-11.json`` as
"fixture-shaped / test-source-connected; invocation actor UNKNOWN". A
reader used for developmental research excludes them by trace id through
this module. Nothing here infers provenance from a row's text.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Iterator

MANIFESTS = (
    Path(__file__).resolve().parents[2] / "docs" / "provenance" / "trace_quarantine_2026-09-11.json",
)


def load_manifest(path: "Path | None" = None) -> dict:
    with (path or MANIFESTS[0]).open(encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache(maxsize=1)
def quarantined_trace_ids() -> frozenset:
    ids = set()
    for path in MANIFESTS:
        if path.is_file():
            ids.update(str(r["trace_id"]) for r in load_manifest(path).get("rows", []))
    return frozenset(ids)


def is_quarantined(trace_id: str) -> bool:
    return str(trace_id or "") in quarantined_trace_ids()


def exclude_quarantined(rows: Iterable[dict]) -> Iterator[dict]:
    """Yield rows whose trace id is not quarantined. The input is not
    mutated; nothing is deleted anywhere."""
    ids = quarantined_trace_ids()
    for row in rows:
        if str((row or {}).get("trace_id") or "") not in ids:
            yield row
