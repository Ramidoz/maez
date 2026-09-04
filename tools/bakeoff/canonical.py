# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The frozen canonical prompts: what the production renderer produced.

Lane A sends the RAW message through /v1/chat/completions, so the
production server applies its own template — that is how the canonical
bytes were obtained in the first place. The in-process lanes receive those
rendered bytes directly. Both therefore present the model with the same
token sequence, arrived at through the path each stack actually uses.

Sending the rendered text to Lane A would template it twice.
"""
from __future__ import annotations

import json
from pathlib import Path

_FROZEN = (Path(__file__).resolve().parents[2]
           / "docs/superpowers/witness/evidence/2026-09-04-canonical-prompts"
           / "canonical_prompts.json")


def load():
    return json.loads(_FROZEN.read_text())


def raw_prompts() -> tuple:
    """For the HTTP lane, which templates server-side."""
    return tuple(c["prompt"] for c in load())


def rendered_prompts() -> tuple:
    """For the in-process lanes, which receive production's bytes verbatim."""
    return tuple(c["rendered"] for c in load())


def expected_ids_by_prompt() -> dict:
    """Rendered text -> production token ids, for the parity gate."""
    return {c["rendered"]: c["prod_token_ids"] for c in load()}
