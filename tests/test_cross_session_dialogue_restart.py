"""TEST_ONLY owner dialogue across fresh isolated interpreters."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest


WORKER = Path(__file__).resolve().parents[1] / "scripts/dev/cross_session_dialogue.py"


def run(directory, phase, arm):
    # No site startup, inherited PYTHONPATH, other checkout, credentials or endpoint.
    directory.mkdir(mode=0o700, exist_ok=True)
    env = {
        name: "1"
        for name in (
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "NUMEXPR_NUM_THREADS",
            "RAYON_NUM_THREADS",
            "BLIS_NUM_THREADS",
        )
    }
    env.update(
        {
            name: str(directory)
            for name in (
                "HOME",
                "TMPDIR",
                "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME",
                "XDG_STATE_HOME",
                "XDG_DATA_HOME",
                "XDG_RUNTIME_DIR",
                "MAEZ_HOME",
                "MAEZ_DATA",
                "MAEZ_CONFIG",
                "MAEZ_CACHE",
            )
        }
    )
    env.update(
        PATH="/usr/bin:/bin",
        LANG="C.UTF-8",
        TZ="America/Chicago",
        CUDA_VISIBLE_DEVICES="",
        MAEZ_PROVENANCE_CLASS="test",
        MAEZ_SECRETS_DISABLE_NEW_LOADER="1",
        MAEZ_PLASTIC_BODY_ENABLED="0",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(WORKER), str(Path(pytest.__file__).parents[1]), phase, arm],
        cwd=directory,
        env=env,
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )
    if result.returncode:
        # The worker reports exception location, never conversation or model bytes.
        pytest.fail(f"{phase} {arm} exited {result.returncode} {result.stderr.splitlines()[-1:]}")
    receipt = json.loads(result.stdout)
    assert receipt["codec"] == "ordinary_experience"
    assert receipt["fixture_owner"] is True
    return receipt


@pytest.mark.parametrize(
    "arm", ["borrowed", "conflict", "none", "withheld", "unconfirmed", "irrelevant", "unrelated", "corrected"]
)
def test_14_restart_separates_stored_preview_selection_delivery_and_correction(tmp_path, arm):
    seed = run(tmp_path, "seed", arm)
    # No seed arm, record ID, prior dialog or text is passed to the reader.
    later = run(tmp_path, "later", "other" if arm == "unrelated" else "same")
    assert later["boot"] != seed["boot"]
    assert later["raw_prefix"] == seed["raw_digest"]
    assert later["history_pairs"] == 3 and later["prior_verbatim"] is False
    assert later["confirmed"] and later["platform_delivered"] and not later["quiet"]
    assert later["renderer"] == "focused"
    assert later["ages"] == [(120 - h) * 3600 for h in (3, 2, 1)]
    saved = arm not in {"none", "withheld", "unconfirmed"}
    assert bool(seed["saved"]) == saved
    assert later["indexed"] == int(saved)
    assert later["notebook"] and later["owner"]
    assert later["previews"] == ([seed["note_hash"]] if saved else [])
    selected = saved and arm not in {"irrelevant", "unrelated"}
    assert later["selected"] == ([seed["saved"]] if selected else [])
    # The corrected exchange is outside this frame, so its bookmark stays silent.
    assert later["correction_verified"] is False
    if arm != "none":
        assert seed["confirmed"] == (arm != "unconfirmed")
        assert seed["platform_delivered"]
        assert later["answer_sha256"] == seed["answer_sha256"]  # fixed endpoint, no influence claim


def test_14_nonowner_cannot_get_owner_notebook_or_span_even_with_owner_labels(tmp_path):
    run(tmp_path, "seed", "corrected")
    later = run(tmp_path, "later", "forged")
    assert not later["owner"] and not later["notebook"] and not later["correction_verified"]
    assert later["previews"] == [] and later["selected"] == []
    assert later["span_settlements"] == 0
    # Adverse boundary. The directly injected event bypasses transport
    # admission, and the ordinary recent-dialogue path still sees three pairs.
    assert later["history_pairs"] == 3 and len(later["ages"]) == 3


@pytest.mark.parametrize("arm", ["fresh", "ongoing", "lean", "yesterday", "baseline"])
def test_14_natural_morning_at_the_adapter_and_dispatch_boundary(tmp_path, arm):
    result = run(tmp_path, "morning", arm)
    assert result["confirmed"] and result["platform_delivered"]
    assert not result["quiet"]
    assert result["pairs"] == (0 if arm == "fresh" else 2)
    if arm in {"lean", "yesterday", "baseline"}:
        assert result["renderer"] == "lean" and result["has_packet"]
        assert result["roles"] == ["system", "user"]
        assert result["capacity_overflow"]
        assert result["ages"] == {"lean": [300, 120], "yesterday": [86700, 86520], "baseline": [120, 300]}[arm]
        # Bound metadata is separate from the quotations visible to synthesis.
        assert result["bound_roles"] == ([None, None] if arm == "baseline" else ["self_authored"] * 2)
    else:
        assert result["renderer"] == "legacy"
        assert not result["capacity_overflow"]
        # This synthetic legacy composition has no dedicated clock packet.
        assert not result["has_packet"]
        assert result["roles"] == ["system"] + ["user", "assistant"] * result["pairs"] + ["user"]


def test_14_mismatched_platform_confirmation_is_neither_delivery_nor_quiet(tmp_path):
    result = run(tmp_path, "morning", "bad_ack")
    assert result["confirmed"] and not result["platform_delivered"] and not result["quiet"]


def test_14_closed_fixture_rejects_extra_fields_and_ambiguous_identities():
    from types import SimpleNamespace as NS
    from scripts.dev.cross_session_dialogue import CHAT, fixture_direct_message

    uid = int(CHAT)
    raw = NS(text="Morning!", chat=NS(type="private", id=uid), from_user=NS(id=uid, is_bot=False))
    update = NS(message=raw)
    assert fixture_direct_message(update, uid) is raw
    assert fixture_direct_message(NS(message=raw, edited_message=raw), uid) is None
    assert fixture_direct_message(NS(message=NS(**vars(raw), forward_origin=object())), uid) is None
    raw.from_user.id = float(uid)
    assert fixture_direct_message(update, uid) is None
