# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Disposable TEST_ONLY file presses and cold production forecasts for lane 10.

Each press overwrites a tile with its own mark. The observer reads back the
mark and the pre/post bytes. A completed press can leave a tile unchanged.
Historical fixture replay is never an ordinary-life or prospective E1 row.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import InitVar, dataclass
import os
from pathlib import Path
import sqlite3

import torch

from core.actions.os_witness import FileTransitionWitness, file_witness_scope, unwrap_state_transition
from core.actions.witness import witness_class
from core.cognition.cognitive_ancestry import canonical_json, sha256_hex
from core.plastic.transition_learner import (
    TransitionLearner,
    WITNESSED_CLASSES,
    classify_receipt_outcome,
)

PRESSES = ("press_1", "press_2")


def digest(value) -> str:
    return sha256_hex(canonical_json(value))


@dataclass(frozen=True)
class Stroke:
    root: str
    action: str
    witness: FileTransitionWitness
    issued: InitVar[dict | None] = None

    def __post_init__(self, issued):
        # Consume the one-use proof here. Each cold fold can then read the
        # same frozen occurrence without claiming another file operation.
        transition = unwrap_state_transition(self.witness, issued=issued)
        if (
            not transition
            or transition["target_path"] != self.root
            or transition["post_sha256"] != sha256_hex(self.action)
        ):
            raise ValueError("missing or mismatched file witness")

    def receipt(self) -> dict:
        return dict(
            execution_root_id=self.root,
            action=self.action,
            tier=1,
            provenance_class="test",
            authority_decision="permitted",
            execution_started=True,
            execution_completed=True,
            result_status="success",
            state_transition=self.witness.to_receipt_dict(),
        )

    def outcome(self) -> str:
        receipt = self.receipt()
        actual, standing, reason = classify_receipt_outcome(receipt)
        if (
            witness_class(acted=receipt, sensed=receipt) != "WC3"
            or standing != "lived_witnessed"
            or reason
            or actual not in WITNESSED_CLASSES
        ):
            raise ValueError("incomplete TEST_ONLY file witness")
        return actual


def _strike(tile: Path, choice: str) -> int:
    # Only replace the just-created disposable tile. A new file identity is
    # independently visible even if the stroke leaves the mark unchanged.
    stage = tile.with_suffix(".stroke")
    with stage.open("xb") as f:
        written = f.write(choice.encode())
    stage.replace(tile)
    return written


def observe(directory: Path, root: str, initial: str, choice: str) -> Stroke | None:
    """The choice is an input to the actuator only. Read back the actual mark."""
    if Path(root).name != root or not root or root in (".", ".."):
        raise ValueError("expected a fixture tile id")
    tile = directory / root
    with tile.open("xb") as f:
        f.write(initial.encode())
    with tile.open("rb") as prior:
        before = sha256_hex(prior.read())
        count = _strike(tile, choice)
        if tile.stat().st_ino == os.fstat(prior.fileno()).st_ino:
            return None
    mark = tile.read_bytes()
    if not count or count != len(mark) or mark not in (b"press_1", b"press_2"):
        return None
    with file_witness_scope() as issued:
        witness = FileTransitionWitness.mint(
            target_path=tile.name,
            pre_sha256=before,
            post_sha256=sha256_hex(mark),
            substrate="TEST_ONLY_tile_press",
        )
    return Stroke(root, mark.decode(), witness, issued)


def freeze_history(directory: Path, *, mirror: bool) -> tuple[Stroke, ...]:
    """Same marginals and final outcome per family, different conditional histories."""
    patterns = ((1, 0, 1, 0, 1, 0), (1, 1, 1, 0, 0, 0))
    rows = []
    for i in range(6):
        for j, action in enumerate(PRESSES):
            initial = PRESSES[j ^ patterns[j ^ mirror][i]]
            root = digest(["TEST_ONLY", "prior-tile", i, action, initial])
            stroke = observe(directory, root, initial, action)
            if stroke is None or stroke.action != action:
                raise ValueError("prior stroke missing or mismatched")
            rows.append(stroke)
    return tuple(rows)


def shuffled(history: tuple[Stroke, ...]) -> tuple[Stroke, ...]:
    # Fixed permutation of whole occurrences within each family. Swap slots
    # 1 and 4 without changing the final situation. Never rotate predictions.
    return tuple(history[2 * i + j] for i in (0, 4, 2, 3, 1, 5) for j in (0, 1))


def history_digest(history: tuple[Stroke, ...]) -> str:
    return digest([r.receipt() for r in history])


def _forecast(learner: TransitionLearner, phase: str, basis: str) -> dict:
    result = {}
    for action in PRESSES:
        root = digest(["TEST_ONLY", basis, phase, action])
        prediction = learner.predict_before_action(execution_root_id=root, action=action, tier=1)
        if (prediction.execution_root_id, prediction.action, prediction.tier) != (root, action, 1):
            raise ValueError("forecast ancestry differs from the requested prediction")
        # The production output has seven classes. As in production scoring,
        # condition on the witnessed partition, never mixing in attempt priors.
        p = prediction.empirical_probs
        mass = sum(p[c] for c in WITNESSED_CLASSES)
        result[action] = {c: p[c] / mass for c in WITNESSED_CLASSES}
    return result


def fit(directory: Path, history: tuple[Stroke, ...]) -> tuple[dict, dict]:
    """Fresh, separate folds. Verify the actual stored basis before cold prediction."""
    basis = history_digest(history)
    directory.mkdir()
    db = directory / "learner.db"

    def learner(phase):
        # Fresh checkpoint name on reopen forces the production DB refold.
        return TransitionLearner(db_path=db, neural_ckpt_path=directory / f"{phase}.pt")

    with torch.random.fork_rng(devices=[]), torch.device("cpu"):
        with closing(learner("fit")) as warm:
            for event in history:
                warm.predict_before_action(
                    execution_root_id=event.root, action=event.action, tier=1
                )
                score = warm.record_outcome_and_learn(event.receipt(), allow_non_ordinary=True)
                if score is None or score.actual_class != event.outcome():
                    raise ValueError("fixture score missing or changed")
            prior = _forecast(warm, "warm", basis)

        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
            stored = con.execute(
                "SELECT execution_root_id, action, actual_class, standing FROM scores ORDER BY seq"
            ).fetchall()
        if stored != [(r.root, r.action, r.outcome(), "lived_witnessed") for r in history]:
            raise ValueError("cold training ancestry differs from the frozen record")
        with closing(learner("cold")) as cold:
            forecast = _forecast(cold, "cold", basis)
        if prior != forecast:
            raise ValueError("cold forecast changed")

    return forecast, dict(
        sha256=basis,
        cold_reload=True,
        forecast_sha256=digest(forecast),
        witnessed_fixture_rows=len(stored),
    )
