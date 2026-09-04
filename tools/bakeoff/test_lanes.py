# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The frozen lane table must match fcff466 exactly."""
from __future__ import annotations

import pytest

from tools.bakeoff.bench import LaneSpec
from tools.bakeoff.lanes import (
    CONCURRENCY, CONTEXT_SIZES, CONTRASTS, KV_COMMON, LANE_ORDER, LANES,
    MEASURED, OUTPUT_LIMITS, SEED, WARMUPS, lane_spec_fields,
)


def test_the_four_comparison_lanes_share_one_pinned_kv_cache():
    for lane in ("B1", "B2", "C1"):
        assert LANES[lane]["cache"] == KV_COMMON, lane
        assert LANES[lane]["draft_cache"] == KV_COMMON, lane
    assert LANES["D7a"]["cache"] == KV_COMMON, "target KV matches the MTP lanes"
    assert KV_COMMON == {"mode": "quant", "k_bits": 4, "v_bits": 4}


def test_no_comparison_lane_leaves_a_cache_to_a_default():
    for lane in ("B1", "B2", "C1", "D7a", "C3"):
        assert LANES[lane].get("cache") is not None, lane
        assert LANES[lane].get("draft_cache") is not None, lane


def test_the_six_frozen_lanes_are_present():
    assert LANE_ORDER == ("A", "B1", "B2", "C1", "D7a", "C3")
    assert set(LANES) == {"A", "B1", "B2", "C1", "C2", "C3", "D7a"}
    assert "C2" not in LANE_ORDER, "retired, definition preserved as evidence"


def test_the_frozen_constants_match_the_protocol():
    assert (SEED, WARMUPS, MEASURED, CONCURRENCY) == (20260904, 3, 20, 1)
    assert OUTPUT_LIMITS == (128, 512)
    assert CONTEXT_SIZES == (40960, 81920, 131072)


def test_only_lane_a_reports_end_to_end_ttft():
    assert LANES["A"]["ttft_is_end_to_end"] is True
    assert all(LANES[l]["ttft_is_end_to_end"] is False for l in ("B1", "B2", "C1", "C2", "C3"))


def test_each_contrast_holds_what_its_name_claims():
    assert LANES["B1"]["engine"] != LANES["C1"]["engine"]                 # fork
    assert LANES["B1"]["source_commit"] != LANES["B2"]["source_commit"]   # version
    # C1 <-> D7a: target weights and TARGET KV held constant; the draft
    # subsystems differ in both drafter and cache, and the name says so.
    assert LANES["C1"]["venv"] == LANES["D7a"]["venv"]
    assert LANES["C1"]["cache"] == LANES["D7a"]["cache"]
    assert LANES["C1"]["draft"] != LANES["D7a"]["draft"]
    assert LANES["C1"]["draft_cache"] != LANES["D7a"]["draft_cache"]
    # D7a <-> C3: ONLY the target KV changes.
    a, b = LANES["D7a"], LANES["C3"]
    assert (a["draft"], a["draft_cache"], a["venv"], a["source_commit"]) == \
           (b["draft"], b["draft_cache"], b["venv"], b["source_commit"])
    assert a["cache"]["mode"] == "quant" and b["cache"]["mode"] == "nvfp4"
    assert set(CONTRASTS) == {("B1", "C1"), ("B1", "B2"), ("C1", "D7a"), ("D7a", "C3")}


def test_a_disqualified_lane_cannot_be_planned():
    from tools.bakeoff.lanes import DISQUALIFIED
    assert "C2" in DISQUALIFIED and "nondeterministic" in DISQUALIFIED["C2"]
    with pytest.raises(ValueError, match="disqualified"):
        lane_spec_fields("C2", context_size=40960, max_tokens=128,
                         env_sha256="e", model_sha256="m")


def test_the_dflash2_lanes_share_one_build():
    a, b = LANES["D7a"], LANES["C3"]
    assert (a["engine"], a["source_commit"], a["venv"]) == (b["engine"], b["source_commit"], b["venv"])


def test_spec_fields_build_a_valid_lane_spec():
    f = lane_spec_fields("D7a", context_size=40960, max_tokens=128,
                         env_sha256="e" * 64, model_sha256="m" * 64)
    spec = LaneSpec(**f)
    assert spec.lane == "D7a" and spec.seed == 20260904
    assert spec.warmups == 3 and spec.measured == 20


def test_an_unfrozen_context_or_output_limit_is_refused():
    for bad in (dict(context_size=50000, max_tokens=128), dict(context_size=40960, max_tokens=999)):
        with pytest.raises(ValueError):
            lane_spec_fields("B1", env_sha256="e", model_sha256="m", **bad)


def test_an_unknown_lane_is_refused():
    with pytest.raises(KeyError):
        lane_spec_fields("D9", context_size=40960, max_tokens=128,
                         env_sha256="e", model_sha256="m")
