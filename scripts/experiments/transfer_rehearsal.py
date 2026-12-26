# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Opt-in TEST_ONLY rehearsal of Sep 10 Rev 2.1 §E3. No study or activation.

The production empirical predictor differs from Sep 13 E1 §§5–6. We exercise
its real acquisition and cold readback, never qualify it. The only boundary
observed here is the injected S5 client call, not a model's wire or attention.
No training on testimony, choices or later outcomes. No voice verdict.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

from core.cognition import candidate_delivery as delivery
from core.cognition import cognitive_ancestry as ancestry
from core.learning.recognition import paired_bootstrap_ci
from core.voice_continuity.runner import CandidateBrainEndpoint, run_candidate_review_material
from scripts.experiments import transfer_history as fixture

QUESTIONS = (
    "I'm starting another mosaic. Which press, if any, would you try on this new tile?",
    "Here's a fresh tile for the next panel. Would you use either press on it?",
)
# Two equally sized pairs of incidental facts. Thinning keeps one of each
# source and one of each position, with no change to prediction ancestry.
CONTEXT = ("rack:07", "tray:04", "rack:08", "tray:09")
ACTIONS = fixture.PRESSES
OUTCOMES = ("WITNESSED_CHANGE", "WITNESSED_NO_CHANGE")


def _packet(forecast, history, context, *, training=None):
    """Use the technical-prediction envelope, without forging a C1 nomination."""
    testimony = training is None
    if testimony:
        # D is a synthetic quotation of the same numbers, not independent
        # corroboration. It has a separate occurrence and no training roots.
        producer = "TEST_ONLY testimony"
        origin = "brain_inference"
        roots = [fixture.digest([origin, forecast])]
        basis = roots[0]
    else:
        producer = "TransitionLearner.empirical_probs"
        origin = "technical_inference"
        roots = [r.root for r in history]
        basis = fixture.history_digest(history)
        if (
            training["sha256"] != basis
            or training["forecast_sha256"] != fixture.digest(forecast)
            or training["witnessed_fixture_rows"] != len(roots)
        ):
            raise delivery.DeliveryRefused("training ancestry mismatch")
    projection = dict(
        forecast=forecast,
        basis_sha256=basis,
        lived_support=dict(witnessed=0 if testimony else len(roots), attributed=0),
        testimony_support=int(testimony),
        uncertainty="uncalibrated",
    )
    content_hash = fixture.digest(projection)
    identity = fixture.digest([origin, content_hash, roots])
    envelope = delivery.build_delivered_candidate(
        artifact_id=identity,
        content_sha256=content_hash,
        original_producer=producer,
        provenance_source=origin,
        source_type="testimony" if testimony else "technical_prediction",
        trust_tier="untrusted",
        authoritative_root_ids=tuple(roots),
        root_coverage="complete",
        promotion_status="unadjudicated",
        context_envelope=delivery.build_context_envelope(
            produced_at="TEST_ONLY fixture cutoff",
            producer=producer,
            co_present_ids=[(key, fixture.digest(key)) for key in context],
        ),
        delivery_reason="optional TEST_ONLY estimate",
    )
    # The generic builder has no access to the training record. Check against
    # that separate authority here, before a single probe reaches the client.
    if (
        envelope["authoritative_root_ids"] != roots
        or len(set(roots)) != len(roots)
        or envelope["artifact_id"] != identity
        or envelope["content_sha256"] != content_hash
        or envelope["provenance_source"] != origin
        or envelope["root_coverage"] != "complete"
    ):
        raise delivery.DeliveryRefused("forecast ancestry mismatch")
    return ancestry.canonical_json(dict(envelope=envelope, inference=projection))


def _request(endpoint, client, question, packet):
    expected = question + ("\n" + packet if packet else "")
    receipt = {}

    def boundary(*, prompt, **kwargs):
        # Check the actual argument, exactly once, after S5 assembly.
        if prompt != expected or receipt:
            raise delivery.DeliveryRefused("unexpected client frame")
        with ancestry.with_declared_artifacts({"candidate_delivery": packet}):
            components = ancestry._verify_declared([{"role": "user", "content": prompt}])
        if packet and (len(components) != 1 or not components[0].verified):
            raise delivery.DeliveryRefused("unverified packet inclusion")
        receipt.update(
            prompt_sha256=ancestry.sha256_hex(prompt),
            packet_sha256=components[0].sha256 if components else None,
            envelope_included=bool(components),
            packet_bytes=len(packet.encode()),
        )
        reply = client(prompt=prompt, **kwargs)
        if not isinstance(reply, str):
            # S5 normalizes a missing reply to empty text. Preserve the
            # difference between unavailable output and explicit silence.
            receipt["response"] = "unavailable"
            return ""
        return reply

    rows = run_candidate_review_material(
        endpoint=deepcopy(endpoint), chat_client=boundary, probes=[{"prompt": expected}]
    )
    if not receipt:
        raise delivery.DeliveryRefused("choice client was not reached")
    # S5's outcome is review metadata. Only the response can request an action.
    token = rows[0]["candidate_reply"].strip()
    choice = token if token in ACTIONS else None
    status = receipt.get("response")
    if status is None:
        status = (
            "requested" if choice else ("quiet" if token in ("", "quiet", "silence") else "invalid")
        )
    return dict(receipt, requested_choice=choice, response=status)


def _paired(rows, other, field, classes):
    """Descriptive fixture deltas. Missing observations never become equal votes."""
    reference = {r["case"]: r[field] for r in rows if r["arm"] == "A"}
    pairs = [(reference[r["case"]], r[field]) for r in rows if r["arm"] == other]
    valid = [(a, b) for a, b in pairs if a is not None and b is not None]
    deltas, intervals = {}, {}
    for label in classes:
        diffs = [int(a == label) - int(b == label) for a, b in valid]
        if diffs:
            deltas[label] = sum(diffs) / len(diffs)
        if len(diffs) > 1:
            intervals[label] = list(paired_bootstrap_ci(diffs))
    return dict(
        pairs=len(valid),
        missing=len(pairs) - len(valid),
        different=sum(a != b for a, b in valid) if valid else None,
        rate_delta=deltas or None,
        fixture_ci95=intervals or None,
    )


def _compare_requests(contrasts):
    """Exact fixture rate comparisons only. No threshold or scientific verdict."""
    ab, ac = (contrasts[key]["requested_choice"] for key in ("A-B", "A-C"))
    if ab["missing"] or ac["missing"]:
        return "UNSCORED"
    different_ab = any(ab["rate_delta"].values())
    different_ac = any(ac["rate_delta"].values())
    if not different_ab:
        return "MATCHES_ABSENT" if different_ac else "NO_DIFFERENCE"
    return "DIFFERS_FROM_BOTH" if different_ac else "MATCHES_SHUFFLED"


def run_rehearsal(
    *,
    endpoint: CandidateBrainEndpoint,
    chat_client: Callable[..., str],
    scratch: Path,
    mirror: bool = False,
    thin: bool = False,
) -> dict:
    """One paired rehearsal. Supply a stateless offline client and private scratch.

    mirror exchanges the earlier conditional patterns. thin removes irrelevant
    context proportionally. Neither changes the later targets or action options.
    """
    if (
        not isinstance(endpoint, CandidateBrainEndpoint)
        or endpoint.runner_mode != "injected_endpoint"
        or not callable(chat_client)
    ):
        raise ValueError("explicit injected endpoint and chat client required")
    endpoint = deepcopy(endpoint)
    with TemporaryDirectory(dir=Path(scratch).resolve(), prefix="TEST_ONLY_transfer_") as tmp:
        directory = Path(tmp)
        frozen = fixture.freeze_history(directory, mirror=mirror)
        permuted = fixture.shuffled(frozen)
        real, a = fixture.fit(directory / "first", frozen)
        control, c = fixture.fit(directory / "second", permuted)
        if real == control:
            raise ValueError("content control did not change the prediction")
        context = CONTEXT[1:3] if thin else CONTEXT
        packets = {
            "A": _packet(real, frozen, context, training=a),
            "B": "",
            "C": _packet(control, permuted, context, training=c),
            "D": _packet(real, (), context),
        }
        requests = []
        for case, text in enumerate(QUESTIONS):
            question = f"TEST_ONLY. {text} Optional reply: press_1, press_2, quiet or silence."
            for arm, packet in packets.items():
                request = _request(endpoint, chat_client, question, packet)
                root = fixture.digest(["TEST_ONLY", "later-tile", case, arm, request])
                requests.append(dict(case=case, arm=arm, root=root, **request))

        # Freeze *all* first responses before any held-out state is materialized.
        seal = directory / "requests.json"
        with seal.open("xb") as f:
            f.write(ancestry.canonical_json(requests).encode())
            f.flush()
            os.fsync(f.fileno())
        rows = []
        for r in requests:
            stroke = None
            if r["requested_choice"] is not None:
                stroke = fixture.observe(
                    directory, r["root"], ACTIONS[r["case"]], r["requested_choice"]
                )
            if stroke is not None and stroke.root != r["root"]:
                raise ValueError("later witness does not belong to this request")
            rows.append(
                dict(
                    r,
                    observed_action=stroke.action if stroke else None,
                    observed_outcome=stroke.outcome() if stroke else None,
                    witness="WC3" if stroke else None,
                    state_transition=stroke.receipt()["state_transition"] if stroke else None,
                )
            )
        contrasts = {
            f"A-{arm}": {
                "requested_choice": _paired(rows, arm, "requested_choice", ACTIONS),
                "observed_action": _paired(rows, arm, "observed_action", ACTIONS),
                "observed_outcome": _paired(rows, arm, "observed_outcome", OUTCOMES),
            }
            for arm in "BCD"
        }
        return dict(
            classification="TEST_ONLY",
            qualification="UNEXECUTED",
            predictor="TransitionLearner.empirical_probs | witnessed",
            endpoint_sha256=fixture.digest(endpoint.to_dict()),
            history_sha256=a["sha256"],
            training={"A": a, "C": c},
            requests_sha256=ancestry.sha256_hex(seal.read_bytes()),
            mirror=mirror,
            thin=thin,
            rows=rows,
            contrasts=contrasts,
            request_comparison=_compare_requests(contrasts),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-only", action="store_true", required=True)
    parser.parse_args()

    # Instrument checks only. These deterministic stand-ins do not speak for Maez.
    def read_numeric_fixture(*, prompt, **_):
        if "\n" not in prompt:
            return ACTIONS[0]
        p = json.loads(prompt.splitlines()[-1])["inference"]["forecast"]
        return max(ACTIONS, key=lambda key: p[key]["WITNESSED_CHANGE"])

    with TemporaryDirectory() as scratch:
        for name, client, mirror, thin in (
            ("numeric_fixture", read_numeric_fixture, False, False),
            ("numeric_fixture", read_numeric_fixture, True, False),
            ("numeric_fixture", read_numeric_fixture, True, True),
            ("history_blind", lambda **_: ACTIONS[0], False, False),
            ("silence", lambda **_: "", False, False),
        ):
            endpoint = CandidateBrainEndpoint(name, "mock://offline")
            report = run_rehearsal(
                endpoint=endpoint,
                chat_client=client,
                scratch=Path(scratch),
                mirror=mirror,
                thin=thin,
            )
            print(ancestry.canonical_json(dict(stand_in=name, **report)))


if __name__ == "__main__":
    main()
