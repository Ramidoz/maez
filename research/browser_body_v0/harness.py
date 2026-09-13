# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The Browser Body harness. Playwright is the transport; identity is ours.

Playwright is used for: browser lifecycle, native page/frame events, DOM and
ARIA observation, network evidence, and the CDP session through which a
bounded action is delivered. Actuation is addressed to the browser's own node
identity (`backendNodeId`) that the pre-execution verification just confirmed,
so a locator can never re-resolve onto a different node between verification
and action. Chromium (headless shell) only in Slice 1: Firefox has no CDP.
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from urllib.parse import urlparse

from research.browser_body_v0 import body_node as bn
from research.browser_body_v0 import isolation as iso
from research.browser_body_v0 import observation as ob
from research.browser_body_v0 import receipt as rc
from research.browser_body_v0 import target_ref as tr

PRIMITIVES = ("goto", "click", "fill")
PAGE_CLOSED = "PAGE_CLOSED"
EGRESS_REFUSED = "EGRESS_REFUSED"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class _PageState:
    __slots__ = ("page", "page_id", "context_id", "cdp", "navigation_epoch", "network",
                 "closed", "main_frame_id")

    def __init__(self, page, page_id, context_id, cdp):
        self.page, self.page_id, self.context_id, self.cdp = page, page_id, context_id, cdp
        self.navigation_epoch = 0
        self.network = []
        self.closed = False
        self.main_frame_id = None


class BrowserBody:
    def __init__(self, *, run_dir: Path, allowed_origin: str, node: dict):
        iso.require_research()
        self.run_dir = iso.sink(Path(run_dir) / "receipts.jsonl").parent
        self.allowed_origin = allowed_origin
        self.node = node
        self.pages: dict = {}
        self._n_ctx = 0
        self._n_page = 0
        self.blocked_egress: list = []
        self.launch_facts: dict = {}
        self._pw = None
        self.browser = None

    # -- lifecycle ----------------------------------------------------------
    def launch(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        facts = {"env_display": os.environ.get("DISPLAY"),
                 "env_wayland_display": os.environ.get("WAYLAND_DISPLAY"),
                 "headless": True}
        try:
            self.browser = self._pw.chromium.launch(headless=True, chromium_sandbox=True)
            facts["chromium_sandbox"] = True
        except Exception as exc:
            facts["chromium_sandbox"] = False
            facts["chromium_sandbox_fallback_reason"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            self.browser = self._pw.chromium.launch(headless=True, chromium_sandbox=False)
        facts["browser_version"] = self.browser.version
        facts["browser_name"] = self.browser.browser_type.name
        facts["playwright_version"] = _playwright_version()
        self.launch_facts = facts
        return facts

    def close(self):
        try:
            if self.browser:
                self.browser.close()
        finally:
            if self._pw:
                self._pw.stop()

    def new_context(self):
        self._n_ctx += 1
        context_id = f"ctx-{self._n_ctx}"
        ctx = self.browser.new_context(accept_downloads=False)   # disposable, no storage
        ctx.route("**/*", self._route)
        ctx._maez_context_id = context_id
        return ctx

    def _route(self, route, request):
        u = urlparse(request.url)
        origin = f"{u.scheme}://{u.netloc}"
        if origin != self.allowed_origin:
            self.blocked_egress.append({"url": request.url, "method": request.method,
                                        "at": bn.mono_stamp(self.node)})
            route.abort("blockedbyclient")
            return
        route.continue_()

    def new_page(self, ctx):
        self._n_page += 1
        page = ctx.new_page()
        page_id = f"pg-{self._n_page}"
        cdp = ctx.new_cdp_session(page)
        st = _PageState(page, page_id, ctx._maez_context_id, cdp)
        self.pages[page_id] = st

        def _nav(frame):
            if frame == page.main_frame:
                st.navigation_epoch += 1

        page.on("framenavigated", _nav)
        page.on("request", lambda r: st.network.append(
            {"kind": "request", "url": r.url, "method": r.method,
             "resource_type": r.resource_type, "at": bn.mono_stamp(self.node)}))
        page.on("response", lambda r: st.network.append(
            {"kind": "response", "url": r.url, "status": r.status,
             "at": bn.mono_stamp(self.node)}))
        page.on("requestfailed", lambda r: st.network.append(
            {"kind": "requestfailed", "url": r.url, "failure": r.failure,
             "at": bn.mono_stamp(self.node)}))
        page.on("close", lambda _p: setattr(st, "closed", True))
        return page_id

    def close_page(self, page_id):
        st = self._state(page_id)
        st.page.close()
        st.closed = True

    def _state(self, page_id) -> _PageState:
        st = self.pages.get(page_id)
        if st is None:
            raise KeyError(f"unknown page id {page_id}")
        return st

    # -- observation --------------------------------------------------------
    def _frame_tree(self, st):
        tree = st.cdp.send("Page.getFrameTree")["frameTree"]["frame"]
        return {"frame_id": tree["id"], "loader_id": tree.get("loaderId"), "url": tree.get("url")}

    def observe(self, page_id, *, take_aria=True, drain_network=True) -> dict:
        st = self._state(page_id)
        if st.closed:
            raise RuntimeError(f"{PAGE_CLOSED}:{page_id}")
        mono = bn.mono_stamp(self.node)
        wall = bn.wall_stamp()
        ft = self._frame_tree(st)
        doc = st.cdp.send("DOM.getDocument", {"depth": 0})["root"]
        html = st.page.content().encode("utf-8")
        aria = st.page.locator("body").aria_snapshot() if take_aria else None
        net = list(st.network)
        if drain_network:
            st.network.clear()
        rec = ob.browser_observation(
            body_node_id=self.node["body_node_id"], context_id=st.context_id,
            page_id=page_id, frame_id=ft["frame_id"], navigation_epoch=st.navigation_epoch,
            url=st.page.url, title=st.page.title(),
            native_document_identity={"loader_id": ft["loader_id"],
                                      "document_backend_node_id": doc["backendNodeId"]},
            document_sha256=_sha(html), document_size=len(html),
            aria_sha256=_sha(aria.encode("utf-8")) if aria is not None else None,
            network_evidence=net, observed_mono=mono, observed_wall=wall)
        iso.write_jsonl(rec, self.run_dir / "observations.jsonl")
        return rec

    def resolve_target(self, page_id, css: str) -> dict:
        """What the browser says the descriptor names right now."""
        st = self._state(page_id)
        root = st.cdp.send("DOM.getDocument", {"depth": 0})["root"]
        ids = st.cdp.send("DOM.querySelectorAll",
                          {"nodeId": root["nodeId"], "selector": css})["nodeIds"]
        out = {"match_count": len(ids), "backend_node_id": None, "subtree_sha256": None}
        if len(ids) == 1:
            desc = st.cdp.send("DOM.describeNode", {"nodeId": ids[0]})["node"]
            outer = st.cdp.send("DOM.getOuterHTML", {"nodeId": ids[0]})["outerHTML"]
            out["backend_node_id"] = desc["backendNodeId"]
            out["subtree_sha256"] = _sha(outer.encode("utf-8"))
        return out

    def dom_property(self, page_id, backend_node_id: int, expression: str):
        """Read a property of one browser-identified node (e.g. `this.value`)."""
        st = self._state(page_id)
        obj = st.cdp.send("DOM.resolveNode", {"backendNodeId": backend_node_id})["object"]
        r = st.cdp.send("Runtime.callFunctionOn", {
            "objectId": obj["objectId"], "functionDeclaration": f"function(){{ return {expression}; }}",
            "returnByValue": True})
        return r["result"].get("value")

    def propose(self, page_id, *, css, role=None, name=None, primitive, params=None) -> dict:
        obs = self.observe(page_id)
        res = self.resolve_target(page_id, css)
        ref = tr.make_target_ref(
            observation=obs,
            descriptor={"css": css, "role": role, "name": name},
            target_subtree_sha256=res["subtree_sha256"],
            source_node_identity=({"backend_node_id": res["backend_node_id"]}
                                  if res["backend_node_id"] is not None else None),
            proposed_action={"primitive": primitive, "params": dict(params or {})})
        iso.write_jsonl(ref, self.run_dir / "target_refs.jsonl")
        return ref

    # -- action -------------------------------------------------------------
    def act(self, ref: dict, *, episode_id=None) -> dict:
        page_id = ref["page_id"]
        root_id = rc.new_root_id()
        st = self.pages.get(page_id)
        if st is None or st.closed:
            receipt = rc.research_receipt(
                execution_root_id=root_id, action=ref["proposed_action"]["primitive"],
                target_ref_id=ref["target_ref_id"], pre_observation_id=ref["observation_id"],
                verification={"ok": False, "reason": f"{PAGE_CLOSED}:{page_id}"},
                transport=None, post_observation_id=None, state_transition=None,
                episode_id=episode_id)
            iso.write_jsonl(receipt, self.run_dir / "receipts.jsonl")
            return receipt
        fresh = self.observe(page_id, drain_network=False)
        res = self.resolve_target(page_id, ref["descriptor"]["css"])
        ok, why = tr.verify_binding(
            ref, observation=fresh, match_count=res["match_count"],
            target_subtree_sha256=res["subtree_sha256"],
            source_node_identity=({"backend_node_id": res["backend_node_id"]}
                                  if res["backend_node_id"] is not None else None))
        if not ok:
            receipt = rc.research_receipt(
                execution_root_id=root_id, action=ref["proposed_action"]["primitive"],
                target_ref_id=ref["target_ref_id"], pre_observation_id=ref["observation_id"],
                verification={"ok": False, "reason": why, "fresh_observation_id": fresh["observation_id"]},
                transport=None, post_observation_id=None, state_transition=None,
                episode_id=episode_id)
            iso.write_jsonl(receipt, self.run_dir / "receipts.jsonl")
            return receipt

        primitive = ref["proposed_action"]["primitive"]
        params = ref["proposed_action"]["params"]
        node_id = res["backend_node_id"]
        transport = self._execute(st, primitive, node_id, params)
        st.page.wait_for_load_state("load")
        post = self.observe(page_id)
        changed = [f for f in ob.IDENTITY_FIELDS
                   if f not in ("body_node_id", "context_id", "page_id")
                   and fresh.get(f) != post.get(f)]
        extra = {}
        if primitive == "fill":
            # a property change does not serialize into page.content(); read the
            # node's own value, mechanically, as the post-state
            try:
                extra["dom_property"] = {"css": ref["descriptor"]["css"],
                                         "backend_node_id": node_id,
                                         "value_post": self.dom_property(page_id, node_id, "this.value")}
                if extra["dom_property"]["value_post"] == params.get("text"):
                    changed.append("dom_property:value")
            except Exception as exc:
                extra["dom_property"] = {"error": type(exc).__name__}
        receipt = rc.research_receipt(
            execution_root_id=root_id, action=primitive, target_ref_id=ref["target_ref_id"],
            pre_observation_id=fresh["observation_id"], verification={"ok": True, "reason": None},
            transport=transport, post_observation_id=post["observation_id"],
            state_transition={"pre": {f: fresh.get(f) for f in ob.IDENTITY_FIELDS},
                              "post": {f: post.get(f) for f in ob.IDENTITY_FIELDS},
                              "changed_fields": changed, **extra},
            episode_id=episode_id)
        iso.write_jsonl(receipt, self.run_dir / "receipts.jsonl")
        return receipt

    def goto(self, page_id, url, *, episode_id=None) -> dict:
        st = self._state(page_id)
        root_id = rc.new_root_id()
        pre = self.observe(page_id, take_aria=False)
        t0 = time.monotonic_ns()
        try:
            resp = st.page.goto(url, wait_until="load")
            transport = {"primitive": "page.goto", "ok": True, "error": None,
                         "status": resp.status if resp else None,
                         "elapsed_ns": time.monotonic_ns() - t0}
        except Exception as exc:
            transport = {"primitive": "page.goto", "ok": False,
                         "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        post = self.observe(page_id)
        changed = [f for f in ob.IDENTITY_FIELDS if pre.get(f) != post.get(f)]
        receipt = rc.research_receipt(
            execution_root_id=root_id, action="goto", target_ref_id=None,
            pre_observation_id=pre["observation_id"], verification={"ok": True, "reason": None},
            transport=transport, post_observation_id=post["observation_id"],
            state_transition={"pre": {f: pre.get(f) for f in ob.IDENTITY_FIELDS},
                              "post": {f: post.get(f) for f in ob.IDENTITY_FIELDS},
                              "changed_fields": changed}, episode_id=episode_id)
        iso.write_jsonl(receipt, self.run_dir / "receipts.jsonl")
        return receipt, post

    def _execute(self, st, primitive, backend_node_id, params) -> dict:
        t0 = time.monotonic_ns()
        try:
            if primitive == "click":
                box = st.cdp.send("DOM.getBoxModel", {"backendNodeId": backend_node_id})["model"]
                q = box["content"]
                x = (q[0] + q[2] + q[4] + q[6]) / 4
                y = (q[1] + q[3] + q[5] + q[7]) / 4
                for t in ("mousePressed", "mouseReleased"):
                    st.cdp.send("Input.dispatchMouseEvent",
                                {"type": t, "x": x, "y": y, "button": "left", "clickCount": 1})
                prim = "cdp.Input.dispatchMouseEvent@verified_backendNodeId"
            elif primitive == "fill":
                obj = st.cdp.send("DOM.resolveNode", {"backendNodeId": backend_node_id})["object"]
                st.cdp.send("Runtime.callFunctionOn", {
                    "objectId": obj["objectId"],
                    "functionDeclaration": "function(){ this.focus(); this.select(); }"})
                st.cdp.send("Input.insertText", {"text": str(params.get("text", ""))})
                prim = "cdp.Input.insertText@verified_backendNodeId"
            else:
                return {"primitive": primitive, "ok": False, "error": "unsupported_primitive"}
            return {"primitive": prim, "ok": True, "error": None,
                    "elapsed_ns": time.monotonic_ns() - t0}
        except Exception as exc:
            return {"primitive": primitive, "ok": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _playwright_version() -> str:
    try:
        from importlib.metadata import version
        return version("playwright")
    except Exception:
        return "unknown"
