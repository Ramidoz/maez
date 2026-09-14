# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/afferent_bus_v0/coverage.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""Coverage, first-class. No boolean, ever."""
from __future__ import annotations

KINDS = ("event_driven", "sampled", "snapshot", "request_bound", "unavailable", "gap")


def _mono(x):
    return None if not x else x.get("mono_ns")


def channel_coverage(*, channel_id, kind, segments, gaps, losses, interval, clock_domain) -> dict:
    if kind not in KINDS:
        raise ValueError(kind)
    t0, t1 = interval
    segs = [s for s in segments if s.get("channel_id") == channel_id]
    gaps_i = [g for g in gaps if g.get("channel_id") == channel_id
              and (_mono(g.get("closed_mono")) or 0) <= t1 and (_mono(g.get("opened_mono")) or 0) >= t0]
    losses_i = [l for l in losses if l.get("organ_id", "").endswith(channel_id) or l.get("channel_id") == channel_id]
    out = {"channel_id": channel_id, "kind": kind, "interval": [t0, t1], "clock_domain": clock_domain,
           "segments": [s["segment_id"] for s in segs], "gaps_intersecting": gaps_i, "losses": losses_i}
    for s in segs:
        if s.get("opened_mono") and s["opened_mono"].get("clock_domain") not in (None, clock_domain):
            out["standing"] = "not_comparable_clock_domain"
            return out
    if kind == "unavailable":
        out["standing"] = "unavailable"
    elif kind in ("snapshot", "sampled"):
        out["standing"] = "instants_only" if not (gaps_i or losses_i) else "instants_only_gapped"
    elif kind == "request_bound":
        out["standing"] = "on_request_only"
    elif gaps_i or losses_i:
        out["standing"] = "gapped"
    elif kind == "event_driven":
        covering = any((_mono(s.get("opened_mono")) or 0) <= t0 and (s.get("closed_mono") is None or _mono(s["closed_mono"]) >= t1)
                       for s in segs)
        out["standing"] = "covering" if covering else "not_covering"
    else:
        out["standing"] = "gap"
    return out
