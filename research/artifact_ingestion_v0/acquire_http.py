# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""HTTP acquisition through the Browser Body: the response artifact, once.

A browser observation is not artifact bytes. What is retained here is the
response body the browser received for one request, bound to that request's
evidence (method, URL, redirect chain, status, headers as received). The
production relation `browser response → artifact` is mechanically witnessed
by the page and observation ids, not inferred. Scripts may later mutate the
DOM; these bytes remain the response artifact that was received.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from research.artifact_ingestion_v0 import artifact as ar
from research.artifact_ingestion_v0 import type_claims as tc


def acquire_via_browser(body, page_id, url, *, node, store) -> dict:
    """Navigate one page to `url`, retain the main document response body once."""
    st = body.pages[page_id]
    captured = {}

    def _resp(r):
        if "body" in captured or r.request.resource_type != "document":
            return
        if 300 <= r.status < 400:
            # a redirect response has no body; its evidence arrives through
            # the final response's redirect chain
            return
        chain = []
        req = r.request.redirected_from
        while req is not None:
            chain.append({"url": req.url, "method": req.method})
            req = req.redirected_from
        captured.update({
            "body": r.body(), "status": r.status, "status_text": r.status_text,
            "headers": r.headers, "final_url": r.url, "request_url": r.request.url,
            "request_method": r.request.method, "redirect_chain": list(reversed(chain)),
            "request_headers": r.request.headers,
        })

    st.page.on("response", _resp)
    mono = {"mono_ns": time.monotonic_ns(), "clock_domain": node["clock_domains"]["mono"]}
    wall = {"wall_utc": datetime.now(timezone.utc).isoformat(), "clock_domain": "wall:utc"}
    receipt, observation = body.goto(page_id, url)
    st.page.remove_listener("response", _resp)
    if "body" not in captured:
        return ar.bytes_record(
            node=node, acquisition_id=ar.new_acquisition_id(), source_kind="http_response",
            source_locator={"kind": "url", "url": url}, acquired_mono=mono, acquired_wall=wall,
            data=None, acquisition_status="no_document_response", retained_ref=None,
            source_native_identity=None, consistency={"stable": False},
            type_claims=tc.claims(locator_name=url.rsplit("/", 1)[-1], content_type=None, data=None),
            production_relation={"kind": "browser_response", "page_id": page_id,
                                 "goto_receipt_root": receipt["execution_root_id"]})
    data = captured["body"]
    retained = ar.retain(data, store=store)
    declared_len = captured["headers"].get("content-length")
    return ar.bytes_record(
        node=node, acquisition_id=ar.new_acquisition_id(), source_kind="http_response",
        source_locator={"kind": "url", "url": url, "final_url": captured["final_url"]},
        acquired_mono=mono, acquired_wall=wall, data=data, acquisition_status="stable",
        retained_ref=retained,
        source_native_identity={"basis": "browser_response", "request_url": captured["request_url"],
                                "final_url": captured["final_url"],
                                "redirect_chain": captured["redirect_chain"],
                                "status": captured["status"], "status_text": captured["status_text"],
                                "response_headers": captured["headers"],
                                "request_method": captured["request_method"]},
        consistency={"stable": True, "basis": "single response body read by the browser",
                     "declared_content_length": declared_len,
                     "declared_matches_received": (declared_len is None or int(declared_len) == len(data)),
                     "note": "the response artifact as received; not the page after scripts ran"},
        type_claims=tc.claims(locator_name=captured["final_url"].rsplit("/", 1)[-1],
                              content_type=captured["headers"].get("content-type"), data=data),
        production_relation={"kind": "browser_response", "page_id": page_id,
                             "observation_id": observation["observation_id"],
                             "goto_receipt_root": receipt["execution_root_id"],
                             "witness": "mechanical: page and observation ids of the navigation that produced the response"})
