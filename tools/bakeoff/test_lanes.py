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
    for lane in ("B1", "B2", "C1", "C2"):
        assert LANES[lane]["cache"] == KV_COMMON, lane
        assert LANES[lane]["draft_cache"] == KV_COMMON, lane
    assert KV_COMMON == {"mode": "quant", "k_bits": 4, "v_bits": 4}


def test_no_comparison_lane_leaves_a_cache_to_a_default():
    for lane in ("B1", "B2", "C1", "C2", "C3"):
        assert LANES[lane].get("cache") is not None, lane
        assert LANES[lane].get("draft_cache") is not None, lane


def test_the_six_frozen_lanes_are_present():
    assert set(LANES) == {"A", "B1", "B2", "C1", "C2", "C3"}
    assert LANE_ORDER == ("A", "B1", "B2", "C1", "C2", "C3")


def test_the_frozen_constants_match_the_protocol():
    assert (SEED, WARMUPS, MEASURED, CONCURRENCY) == (20260904, 3, 20, 1)
    assert OUTPUT_LIMITS == (128, 512)
    assert CONTEXT_SIZES == (40960, 81920, 131072)


def test_only_lane_a_reports_end_to_end_ttft():
    assert LANES["A"]["ttft_is_end_to_end"] is True
    assert all(LANES[l]["ttft_is_end_to_end"] is False for l in ("B1", "B2", "C1", "C2", "C3"))


def test_each_contrast_changes_exactly_one_thing():
    assert LANES["B1"]["engine"] != LANES["C1"]["engine"]          # fork
    assert LANES["B1"]["source_commit"] != LANES["B2"]["source_commit"]  # version
    assert LANES["C1"]["venv"] == LANES["C2"]["venv"]              # same build
    assert LANES["C1"]["draft"] != LANES["C2"]["draft"]            # only the drafter
    assert LANES["C2"]["draft"] == LANES["C3"]["draft"]            # same drafter
    assert LANES["C2"]["cache"] == LANES["C1"]["cache"]        # KV held constant
    assert LANES["C3"]["cache"]["mode"] == "nvfp4"
    assert set(CONTRASTS) == {("B1", "C1"), ("B1", "B2"), ("C1", "C2"), ("C2", "C3")}


def test_c1_and_c2_share_one_build_so_the_drafter_is_the_only_variable():
    a, b = LANES["C1"], LANES["C2"]
    assert (a["engine"], a["source_commit"], a["venv"]) == (b["engine"], b["source_commit"], b["venv"])


def test_spec_fields_build_a_valid_lane_spec():
    f = lane_spec_fields("C2", context_size=40960, max_tokens=128,
                         env_sha256="e" * 64, model_sha256="m" * 64)
    spec = LaneSpec(**f)
    assert spec.lane == "C2" and spec.seed == 20260904
    assert spec.warmups == 3 and spec.measured == 20


def test_an_unfrozen_context_or_output_limit_is_refused():
    for bad in (dict(context_size=50000, max_tokens=128), dict(context_size=40960, max_tokens=999)):
        with pytest.raises(ValueError):
            lane_spec_fields("B1", env_sha256="e", model_sha256="m", **bad)


def test_an_unknown_lane_is_refused():
    with pytest.raises(KeyError):
        lane_spec_fields("D9", context_size=40960, max_tokens=128,
                         env_sha256="e", model_sha256="m")
