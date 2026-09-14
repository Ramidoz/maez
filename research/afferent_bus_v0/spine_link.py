# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The Action Spine join, using the canonical reader-side classifier unchanged."""
from __future__ import annotations

from core.actions.witness import root_of, witness_class


def _spine_view(receipt: dict) -> dict:
    """Present a research receipt in the shape `witness_class` reads. Adds nothing
    the receipt does not already establish."""
    st = receipt.get("state_transition") or {}
    pre, post = st.get("pre") or {}, st.get("post") or {}
    view = {"execution_root_id": receipt.get("execution_root_id"),
            "execution_completed": bool(receipt.get("execution_started")) and (receipt.get("transport") or {}).get("ok") is True,
            "completed": bool(receipt.get("execution_started")) and (receipt.get("transport") or {}).get("ok") is True,
            "transport_return": (receipt.get("transport") or {}).get("primitive") if (receipt.get("transport") or {}).get("ok") else None}
    if pre.get("document_sha256") is not None and post.get("document_sha256") is not None and receipt.get("post_observation_id"):
        view["state_transition"] = {"target_path": f"browser_page:{post.get('page_id') or pre.get('page_id')}",
                                    "pre_sha256": pre["document_sha256"], "post_sha256": post["document_sha256"]}
    return view


def join(*, receipt, pre_observations, post_observations, other_records) -> dict:
    root = receipt.get("execution_root_id")
    view = _spine_view(receipt)
    self_class = witness_class(acted=view, sensed=view)
    wc2 = [{"evidence_id": r.get("event_id") or r.get("observation_id") or r.get("acquisition_id"), "root": root_of(r)}
           for r in other_records if root_of(r) == root and view["completed"]]
    links = [{"kind": "execution_root", "target": root, "mechanism": "carried", "evidence_id": e}
             for e in [o["observation_id"] for o in pre_observations] + [o["observation_id"] for o in post_observations]]
    consequence = ([{"class": self_class, "basis": "pre/post observation identities in the receipt"}] if self_class else []) + \
                  [{"class": "WC2", "evidence_id": x["evidence_id"]} for x in wc2]
    return {"execution_root_id": root, "pre_observation_ids": [o["observation_id"] for o in pre_observations],
            "post_observation_ids": [o["observation_id"] for o in post_observations],
            "attempt": {"started": bool(receipt.get("execution_started")), "status": receipt.get("result_status")},
            "witness_classes": {"self": self_class, "wc2_records": wc2}, "links": links,
            "consequence_links": consequence, "note": "no second identity system; tiers untouched"}
