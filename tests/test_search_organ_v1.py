# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Search Organ V1: mechanical reliability and truthful, structured outcomes.

Design: docs/superpowers/specs/2026-10-01-search-organ-v1-design.md. Every provider response here
is synthetic (scripted SearXNG JSON at the organ's single HTTP seam); nothing provokes a live
CAPTCHA or throttle, and no live SearXNG or provider is contacted.
"""

from __future__ import annotations

import ast
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core.search import searxng_client as sx  # noqa: E402

WEB = ["brave", "duckduckgo", "google", "startpage", "wikidata", "wikipedia"]
UTILITY = ["currency", "dictzone", "lingva", "mymemory translated"]      # answer only specific query shapes
GENERAL = sorted(WEB + UTILITY)                                         # the live enabled general set (10)
CONFIG = {"engines": [{"name": n, "enabled": True, "categories": ["general", "web"]} for n in GENERAL]
          + [{"name": "bing", "enabled": False, "categories": ["general"]},
             {"name": "arxiv", "enabled": True, "categories": ["science"]}]}


def payload(results=(), unresponsive=(), infoboxes=()):
    return json.dumps({"query": "q", "results": list(results), "answers": [], "corrections": [],
                       "infoboxes": list(infoboxes), "suggestions": [],
                       "unresponsive_engines": [list(u) for u in unresponsive]})


def timing(*responded):
    """SearXNG's Server-Timing: total_<i>_<engine> only for engines that completed a request."""
    parts = ["total;dur=812.0", "render;dur=1.2"] + [f"total_{i}_{e};dur={100 + i}.5" for i, e in enumerate(responded)]
    return ", ".join(parts)


def hit(title, engines):
    return {"title": title, "url": f"https://example.org/{title}", "content": f"about {title}",
            "engine": engines[0], "engines": list(engines)}


class _Organ(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.slept = []
        self.requests = []
        self.search_payloads = []
        self.config = json.dumps(CONFIG)
        self.config_ok = True
        self.backend = sx.SearxngBackend(clock=lambda: self.now, sleep=self._sleep)
        p = mock.patch.object(self.backend, "_fetch", side_effect=self._fetch)
        p.start()
        self.addCleanup(p.stop)

    def _sleep(self, s):
        self.slept.append(s)
        self.now += s

    def _fetch(self, url, **kw):
        self.requests.append(url)
        if "/config" in url:
            if not self.config_ok:
                return sx.FetchOutcome(ok=False, text="", status_code=None, reason="connection_refused")
            return sx.FetchOutcome(ok=True, text=self.config, status_code=200, reason=None)
        nxt = self.search_payloads.pop(0)
        if isinstance(nxt, sx.FetchOutcome):
            return nxt
        text, st = nxt if isinstance(nxt, tuple) else (nxt, "")
        return sx.FetchOutcome(ok=True, text=text, status_code=200, reason=None, server_timing=st)

    def search(self, *payloads, query="q", advance=10.0):
        self.search_payloads.extend(payloads)
        out = self.backend.search_detailed(query, max_results=5)
        self.now += advance
        return out

    def status(self, out):
        return {p["name"]: p["status"] for p in out["providers"]}

    def search_urls(self):
        return [u for u in self.requests if "/search" in u]


class Outcomes(_Organ):
    def test_results_returned_with_provenance_and_per_provider_latency(self):
        out = self.search((payload([hit("a", ["brave", "google"]), hit("b", ["wikipedia"])]),
                           timing("brave", "google", "wikipedia", "duckduckgo", "startpage", "wikidata")))
        self.assertEqual((out["outcome"], out["reason"]), ("results", None))
        self.assertEqual(out["result_count"], 2)
        self.assertEqual(out["results"][0]["engines"], ["brave", "google"])
        st = self.status(out)
        self.assertEqual((st["brave"], st["wikipedia"], st["duckduckgo"]), ("returned_results", "returned_results", "responded_empty"))
        self.assertEqual(st["currency"], "not_run", "a utility engine SearXNG skipped never claims to have searched")
        lat = {p["name"]: p["latency_ms"] for p in out["providers"]}
        self.assertIsInstance(lat["brave"], int)
        self.assertIsNone(lat["currency"])
        self.assertTrue(out["timing_known"] and out["attempted_set_known"])
        self.assertEqual(out["schema"], "search-organ-outcome-v1")

    def test_genuine_zero_results_needs_providers_that_actually_responded(self):
        out = self.search((payload(), timing(*WEB)))
        self.assertEqual(out["outcome"], "zero_results")
        st = self.status(out)
        self.assertTrue(all(st[w] == "responded_empty" for w in WEB))
        self.assertTrue(all(st[u] == "not_run" for u in UTILITY))

    def test_zero_without_timing_evidence_is_unconfirmed(self):
        out = self.search(payload())
        self.assertEqual(out["outcome"], "zero_results_unconfirmed")
        self.assertFalse(out["timing_known"])
        self.assertTrue(all(s == "not_reported" for s in self.status(out).values()))

    def test_partial_provider_success(self):
        out = self.search((payload([hit("a", ["google"])], [("brave", "too many requests"), ("duckduckgo", "CAPTCHA")]),
                           timing("google", "wikipedia", "startpage", "wikidata")))
        self.assertEqual(out["outcome"], "partial_results")
        st = self.status(out)
        self.assertEqual((st["brave"], st["duckduckgo"], st["google"]), ("throttled", "challenged", "returned_results"))

    def test_zero_results_with_some_failures_is_incomplete(self):
        out = self.search((payload([], [("duckduckgo", "CAPTCHA")]), timing("google", "brave")))
        self.assertEqual(out["outcome"], "zero_results_incomplete")

    def test_every_web_provider_failing_is_unavailable_even_with_utility_engines_enabled(self):
        """Review F1: the live 10-engine set; utilities skipped by SearXNG are not 'responses'."""
        out = self.search((payload([], [("brave", "Suspended: too many requests"), ("duckduckgo", "CAPTCHA"),
                                         ("google", "timeout"), ("startpage", "Suspended: CAPTCHA"),
                                         ("wikipedia", "HTTP error"), ("wikidata", "network error")]), timing()))
        self.assertEqual((out["outcome"], out["reason"]), ("unavailable", "all_providers_failed"))
        st = self.status(out)
        self.assertEqual({k: st[k] for k in WEB}, {"brave": "throttled", "duckduckgo": "challenged", "google": "timed_out",
                                                   "startpage": "challenged", "wikidata": "error", "wikipedia": "error"})
        self.assertTrue(all(st[u] == "not_run" for u in UTILITY))
        sus = {p["name"]: p["backend_suspended"] for p in out["providers"]}
        self.assertTrue(sus["brave"] and sus["startpage"] and not sus["duckduckgo"])

    def test_nothing_ran_is_unavailable_not_zero(self):
        out = self.search((payload(), timing()))
        self.assertEqual((out["outcome"], out["reason"]), ("unavailable", "no_provider_ran"))

    def test_infobox_only_content_is_credited_not_called_nothing(self):
        out = self.search((payload([], [], infoboxes=[{"infobox": "X", "engine": "wikipedia", "engines": ["wikipedia"]}]),
                           timing("wikipedia", "google")))
        p = {x["name"]: x for x in out["providers"]}
        self.assertEqual((p["wikipedia"]["status"], p["wikipedia"]["other_content"]), ("responded_empty", 1))

    def test_provider_counts_distinguish_delivered_from_backend_rows(self):
        rows = [hit(f"g{i}", ["google"]) for i in range(5)] + [hit("w", ["wikipedia"])]
        out = self.search((payload(rows), timing("google", "wikipedia")))
        p = {x["name"]: x for x in out["providers"]}
        self.assertEqual((p["wikipedia"]["results"], p["wikipedia"]["results_backend"]), (0, 1))
        self.assertEqual((out["result_count"], out["backend_result_count"]), (5, 6))

    def test_access_denied_and_unknown_failure_text_are_kept_distinct(self):
        out = self.search((payload([hit("a", ["google"])], [("brave", "access denied"), ("wikipedia", "something new")]),
                           timing("google")))
        st = self.status(out)
        self.assertEqual((st["brave"], st["wikipedia"]), ("access_denied", "error"))
        raw = {p["name"]: p.get("backend_text") for p in out["providers"]}
        self.assertEqual(raw["wikipedia"], "something new", "the backend's own words are preserved")

    def test_a_malformed_failure_entry_never_discards_real_results(self):
        out = self.search((payload([hit("a", ["google"])], [("brave",)]), timing("google")))
        self.assertEqual((out["outcome"], out["result_count"], out["malformed_backend_entries"]), ("results", 1, 1))

    def test_backend_unreachable(self):
        out = self.search(sx.FetchOutcome(ok=False, text="", status_code=None, reason="connection_refused"))
        self.assertEqual((out["outcome"], out["reason"]), ("unavailable", "backend_unreachable"))
        self.assertEqual(out["backend_reason"], "connection_refused")

    def test_backend_invalid_response(self):
        out = self.search("<html>not json</html>")
        self.assertEqual((out["outcome"], out["reason"]), ("unavailable", "backend_invalid_response"))

    def test_latency_is_reported(self):
        out = self.search((payload([hit("a", ["google"])]), timing("google")))
        self.assertIsInstance(out["latency_ms"], int)
        self.assertGreaterEqual(out["latency_ms"], 0)

    def test_a_dict_where_a_list_belongs_is_invalid_not_zero(self):
        out = self.search((json.dumps({"results": {"a": 1}, "unresponsive_engines": []}), timing("google")))
        self.assertEqual((out["outcome"], out["reason"]), ("unavailable", "backend_invalid_response"))

    def test_a_string_engines_field_and_plugin_names_are_handled(self):
        row = dict(hit("a", ["google"]), engines="google")
        out = self.search((json.dumps({"results": [row], "answers": [{"answer": "4", "engine": "plugin: calculator"}],
                                       "unresponsive_engines": []}), timing("google")))
        names = {p["name"] for p in out["providers"]}
        self.assertIn("google", names)
        self.assertFalse({"g", "o", "plugin: calculator"} & names)

    def test_a_bang_anywhere_in_the_query_is_detected(self):
        out = self.search((payload([hit("a", ["youtube"])]), timing("youtube")), query="rust !yt")
        self.assertTrue(out["engines_selected_by_query"])
        self.assertFalse(out["attempted_set_known"])


class CooldownsAndPacing(_Organ):
    def test_a_refusing_provider_is_backed_off_by_the_organ(self):
        self.search((payload([hit("a", ["google"])], [("duckduckgo", "CAPTCHA"), ("brave", "too many requests")]),
                     timing("google")), advance=10)
        out = self.search((payload([hit("b", ["google"])]), timing("google")), advance=10)
        sent = self.search_urls()[-1].split("engines=")[1]
        self.assertNotIn("duckduckgo", sent)
        self.assertNotIn("brave", sent)
        st = self.status(out)
        self.assertEqual((st["duckduckgo"], st["brave"]), ("cooling_down", "cooling_down"))
        cd = {p["name"]: p["organ_cooldown_remaining_s"] for p in out["providers"]}
        self.assertTrue(3500 < cd["duckduckgo"] <= 3600 and 150 < cd["brave"] <= 180)
        self.assertEqual(out["outcome"], "partial_results", "skipped providers make a result partial, not complete")

    def test_cooldown_expires_and_the_provider_is_tried_again(self):
        self.search((payload([], [("brave", "too many requests")]), timing("google")), advance=181)
        self.search((payload([hit("a", ["brave"])]), timing("brave")))
        self.assertIn("brave", self.search_urls()[-1].split("engines=")[1])

    def test_a_timeout_gets_no_organ_cooldown(self):
        self.search((payload([hit("a", ["google"])], [("startpage", "timeout")]), timing("google")))
        self.search((payload([hit("b", ["google"])]), timing("google")))
        self.assertIn("startpage", self.search_urls()[-1].split("engines=")[1])

    def test_all_providers_cooling_down_contacts_nothing(self):
        self.search((payload([], [(n, "CAPTCHA") for n in GENERAL]), timing()), advance=5)
        before = len(self.search_urls())
        out = self.search()
        self.assertEqual(len(self.search_urls()), before, "no backend request while everything cools down")
        self.assertEqual((out["outcome"], out["reason"]), ("unavailable", "all_providers_cooling_down"))

    def test_all_web_providers_cooling_leaves_only_utilities_and_reports_no_provider_ran(self):
        """Review F1 (adv2): utilities may still be sent; if none runs, nothing is called a response."""
        self.search((payload([], [(n, "CAPTCHA") for n in WEB]), timing()), advance=5)
        out = self.search((payload(), timing()))
        self.assertEqual((out["outcome"], out["reason"]), ("unavailable", "no_provider_ran"))
        self.assertTrue(all(self.status(out)[w] == "cooling_down" for w in WEB))

    def test_back_to_back_searches_are_paced_and_bounded(self):
        self.search((payload([hit("a", ["google"])]), timing("google")), advance=0.5)
        self.search((payload([hit("b", ["google"])]), timing("google")), advance=0)
        self.assertEqual(len(self.slept), 1)
        self.assertAlmostEqual(self.slept[0], sx.MIN_SPACING_S - 0.5, places=3)
        self.assertLessEqual(max(self.slept), sx.MIN_SPACING_S)

    def test_pacing_credits_time_spent_reading_config(self):
        """Review F6: the gap is measured after the /config read, not before it."""
        self.search((payload([hit("a", ["google"])]), timing("google")), advance=1.0)
        self.backend._config_ts = None            # force a /config read that takes 1.5 s
        orig = self._fetch

        def slow(url, **kw):
            if "/config" in url:
                self.now += 1.5
            return orig(url, **kw)
        self.backend._fetch.side_effect = slow
        self.search((payload([hit("b", ["google"])]), timing("google")))
        self.assertEqual(self.slept, [], "2.5 s had already passed; no extra wait")

    def test_exactly_one_backend_request_per_search_no_retry(self):
        self.search((payload([], [(n, "CAPTCHA") for n in ("brave", "duckduckgo")]), timing("google")))
        self.assertEqual(len(self.search_urls()), 1)
        self.search(sx.FetchOutcome(ok=False, text="", status_code=None, reason="connection_refused"))
        self.assertEqual(len(self.search_urls()), 2)

    def test_the_enabled_provider_set_comes_from_searxng_config_and_is_cached(self):
        self.search((payload([hit("a", ["google"])]), timing("google")))
        self.search((payload([hit("b", ["google"])]), timing("google")))
        self.assertEqual(len([u for u in self.requests if "/config" in u]), 1)
        names = {p["name"] for p in self.search((payload(), timing("google")))["providers"]}
        self.assertEqual(names, set(GENERAL), "disabled and non-general engines are not reported as attempted")

    def test_an_unreadable_config_degrades_honestly(self):
        self.config = "not json"
        out = self.search((payload([hit("a", ["google"])], [("brave", "CAPTCHA")]), timing("google")))
        self.assertFalse(out["attempted_set_known"])
        self.assertEqual(self.status(out), {"google": "returned_results", "brave": "challenged"})
        self.assertNotIn("engines=", self.search_urls()[-1])

    def test_a_failed_config_read_is_not_cached_and_never_invents_cooling(self):
        """Review F2."""
        self.search((payload([hit("a", ["google"])], [("duckduckgo", "CAPTCHA")]), timing("google")), advance=5)
        self.config_ok = False
        self.backend._config_ts = None
        out = self.search((payload([hit("d", ["duckduckgo"])]), timing("duckduckgo")), advance=5)
        self.assertFalse(out["attempted_set_known"])
        self.assertEqual(self.status(out)["duckduckgo"], "returned_results",
                         "it was queried (no engines= sent), so it is never reported as cooling down")
        self.assertEqual(out["outcome"], "results")
        self.config_ok = True
        self.search((payload([hit("e", ["google"])]), timing("google")))
        self.assertEqual(len([u for u in self.requests if "/config" in u]), 3, "the failed read is retried next search")

    def test_no_back_off_is_recorded_where_it_cannot_be_honoured(self):
        """Review 3 L1: with /config unknown no engines= list is sent, so no cooldown is claimed."""
        self.config_ok = False
        out = self.search((payload([hit("a", ["google"])], [("duckduckgo", "CAPTCHA")]), timing("google")))
        p = {x["name"]: x for x in out["providers"]}
        self.assertEqual((p["duckduckgo"]["status"], p["duckduckgo"]["organ_cooldown_remaining_s"]), ("challenged", 0))
        self.assertEqual(self.backend._cooldown_until, {})

    def test_a_query_that_selects_its_own_engines_is_reported_as_such(self):
        """Review F10: a bang chooses engines itself; the organ claims no cooldown it cannot enforce."""
        self.search((payload([], [("google", "CAPTCHA")]), timing()), advance=5)
        out = self.search((payload([hit("a", ["google"])]), timing("google")), query="!g weather")
        self.assertTrue(out["engines_selected_by_query"])
        self.assertNotIn("engines=", self.search_urls()[-1])
        self.assertEqual(self.status(out)["google"], "returned_results")

    def test_concurrent_searches_are_serialised(self):
        """Review F5: one organ, many callers; state is never mutated concurrently."""
        import threading
        backend = sx.SearxngBackend(sleep=lambda s: None)
        inside, overlap = [0], [False]

        def fetch(url, **kw):
            if "/config" in url:
                return sx.FetchOutcome(ok=True, text=json.dumps(CONFIG), status_code=200, reason=None)
            inside[0] += 1
            overlap[0] |= inside[0] > 1
            import time as _t
            _t.sleep(0.01)
            inside[0] -= 1
            return sx.FetchOutcome(ok=True, text=payload([], [("duckduckgo", "CAPTCHA")]), status_code=200,
                                   reason=None, server_timing=timing("google"))
        errors = []
        with mock.patch.object(backend, "_fetch", side_effect=fetch):
            def worker():
                try:
                    for _ in range(5):
                        backend.search_detailed("q")
                except Exception as e:  # noqa: BLE001
                    errors.append(e)
            ts = [threading.Thread(target=worker) for _ in range(4)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        self.assertEqual(errors, [])
        self.assertFalse(overlap[0], "backend requests never overlap")


class _Resp:
    """A urllib-like response for the REAL egress rail (no network)."""

    def __init__(self, body, status=200, headers=None):
        self._body = body.encode() if isinstance(body, str) else body
        self.status = status
        self._headers = headers or {}

    def read(self, *_a):
        return self._body

    def getcode(self):
        return self.status

    def getheader(self, name, default=None):
        return self._headers.get(name, default)

    def __enter__(self):
        return self

    def __exit__(self, *_e):
        return False


class ThroughTheRealEgressRail(unittest.TestCase):
    """Review 2 (B1, B2, H1, H2): the organ through core.egress.external_fetch.fetch_text itself."""

    def setUp(self):
        import tempfile
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = mock.patch.dict(os.environ, {"MAEZ_EXTERNAL_FETCH_LOG": str(Path(td.name) / "diag.jsonl")})
        p.start()
        self.addCleanup(p.stop)
        self.opened = []

    def backend(self, respond):
        def opener(req, timeout=None):
            self.opened.append(req.full_url)
            return respond(req.full_url)
        # resolve like real DNS: SearXNG's own host is loopback, everyone else a public address
        return sx.SearxngBackend(opener=opener, sleep=lambda s: None,
                                 resolver=lambda h: ["127.0.0.1"] if h == "127.0.0.1" else ["142.250.80.4"])

    def test_searxng_down_is_backend_unreachable_not_a_crash(self):
        import urllib.error

        def down(url):
            raise urllib.error.URLError("Connection refused")
        out = self.backend(down).search_detailed("q")
        self.assertEqual((out["outcome"], out["reason"], out["backend_reason"]),
                         ("unavailable", "backend_unreachable", "URLError"))

    def test_a_searxng_error_page_is_invalid_not_nothing_ran(self):
        def respond(url):
            if "/config" in url:
                return _Resp(json.dumps(CONFIG))
            return _Resp(json.dumps({"error": "search error"}), status=500,
                         headers={"Server-Timing": "total;dur=3.1, render;dur=0.1"})
        out = self.backend(respond).search_detailed("q")
        self.assertEqual((out["outcome"], out["reason"], out["backend_reason"]),
                         ("unavailable", "backend_invalid_response", "http_500"))

    def test_an_external_bang_redirect_never_leaves_this_machine(self):
        def respond(url):
            if "/config" in url:
                return _Resp(json.dumps(CONFIG))
            return _Resp(b"", status=302, headers={"Location": "https://www.google.com/search?q=rust"})
        for q in ("!!g rust", "rust !!g"):
            out = self.backend(respond).search_detailed(q)
            self.assertTrue(all(u.startswith("http://127.0.0.1:8888/") for u in self.opened), self.opened)
            self.assertEqual((out["outcome"], out["reason"]), ("unavailable", "backend_redirect_refused"),
                             "SearXNG answered (with a redirect); it was not unreachable")

    def test_each_confinement_layer_holds_on_its_own(self):
        b = sx.SearxngBackend(resolver=lambda h: ["142.250.80.4"])
        self.assertEqual(b._confined_resolver("www.google.com"), [], "the resolver answers only for SearXNG")
        self.assertEqual(b._confined_resolver("127.0.0.1"), ["142.250.80.4"])
        import urllib.request
        with self.assertRaises(sx.OffHostRefused):
            b._confined_opener(urllib.request.Request("https://www.google.com/search?q=x"), timeout=1)

    def test_an_ip_literal_redirect_never_opens_a_connection(self):
        """Review 3 M2: the rail does not resolve IP literals, so the organ's opener confines them."""
        for target in ("http://93.184.216.34/x", "http://[2606:2800:220:1:248:1893:25c8:1946]/x",
                       "http://127.0.0.1:9999/x"):
            self.opened.clear()

            def respond(url, target=target):
                if "/config" in url:
                    return _Resp(json.dumps(CONFIG))
                return _Resp(b"", status=302, headers={"Location": target})
            out = self.backend(respond).search_detailed("q")
            with self.subTest(target=target):
                self.assertTrue(all(u.startswith("http://127.0.0.1:8888/") for u in self.opened), self.opened)
                self.assertEqual(out["reason"], "backend_redirect_refused")

    def test_locale_is_pinned_and_server_timing_arrives_through_the_rail(self):
        def respond(url):
            if "/config" in url:
                return _Resp(json.dumps(CONFIG))
            return _Resp(payload([hit("a", ["google"])], [("duckduckgo", "CAPTCHA")]),
                         headers={"Server-Timing": timing("google", "brave")})
        out = self.backend(respond).search_detailed("q")
        sent = [u for u in self.opened if "/search?" in u][0]
        self.assertIn("locale=en", sent)
        self.assertTrue(all("locale=en" in u for u in self.opened))
        self.assertTrue(out["timing_known"])
        st = {p["name"]: p["status"] for p in out["providers"]}
        self.assertEqual((st["google"], st["brave"], st["duckduckgo"], st["currency"]),
                         ("returned_results", "responded_empty", "challenged", "not_run"))
        self.assertEqual(out["outcome"], "partial_results")


class UnknownIsNotNone(_Organ):
    def test_a_config_without_an_engine_list_is_unknown_not_empty(self):
        self.config = json.dumps({"results": []})
        out = self.search((payload([hit("a", ["google"])]), timing("google")))
        self.assertFalse(out["attempted_set_known"])
        self.assertNotEqual(out["reason"], "no_providers_enabled")
        self.assertEqual(out["outcome"], "results")

    def test_the_fake_backend_honours_the_organ_contract(self):
        fake = sx.FakeSearchBackend(results=[{"title": "t", "url": "u", "content": "c"}])
        rec = fake.search_detailed("q")
        self.assertEqual((rec["schema"], rec["outcome"], rec["attempted_set_known"], fake.searched),
                         ("search-organ-outcome-v1", "results", False, ["q"]))
        self.assertEqual(sx.FakeSearchBackend(results=[]).search_detailed("q")["outcome"], "zero_results_unconfirmed")
        with self.assertRaises(RuntimeError):
            sx.FakeSearchBackend(raises=RuntimeError("down")).search_detailed("q")


class SkillAndRendering(unittest.TestCase):
    def setUp(self):
        from skills import web_search as ws
        self.ws = ws
        for p in (mock.patch.object(ws, "sense_enabled", lambda: True),
                  mock.patch.object(ws, "enforce_subject_boundary", lambda q: None),
                  mock.patch.dict(ws._cache, {}, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def run_with(self, organ):
        backend = mock.Mock()
        backend.search_detailed.return_value = organ
        with mock.patch.object(self.ws, "_sense_backend", lambda: backend):
            return self.ws.search("q", max_results=5)

    def organ(self, outcome, results=(), reason=None, providers=None):
        return {"schema": "search-organ-outcome-v1", "query": "q", "outcome": outcome, "reason": reason,
                "results": [dict(r) for r in results], "result_count": len(results),
                "providers": providers or [], "latency_ms": 12, "paced_ms": 0, "attempted_set_known": True,
                "backend": "searxng", "backend_reason": None}

    def test_existing_keys_keep_their_meaning_and_the_organ_record_is_attached(self):
        r = self.run_with(self.organ("results", [hit("a", ["google"])],
                                     providers=[{"name": "google", "status": "returned_results", "results": 1,
                                                 "backend_suspended": False, "organ_cooldown_remaining_s": 0}]))
        self.assertEqual((r["success"], r["result_count"], r["source"]), (True, 1, "searxng"))
        self.assertEqual(r["results"][0], {"title": "a", "url": "https://example.org/a", "snippet": "about a",
                                           "engines": ["google"]})
        self.assertEqual(r["organ"]["outcome"], "results")

    def test_unavailable_is_rendered_distinctly_from_genuine_zero(self):
        from core.routing.search_context import WEB_NO_RESULTS
        prov = [{"name": "duckduckgo", "status": "challenged", "results": 0, "backend_suspended": False,
                 "organ_cooldown_remaining_s": 3600},
                {"name": "brave", "status": "throttled", "results": 0, "backend_suspended": True, "organ_cooldown_remaining_s": 180}]
        unavailable = self.ws.format_for_context(self.run_with(self.organ("unavailable", reason="all_providers_failed",
                                                                          providers=prov)))
        self.ws._cache.clear()
        zero = self.ws.format_for_context(self.run_with(self.organ("zero_results")))
        for text in (unavailable, zero):
            self.assertIn(WEB_NO_RESULTS, text, "routing's no-evidence marker is preserved")
        self.assertNotEqual(unavailable, zero)
        self.assertIn("outcome=unavailable", unavailable)
        self.assertIn("reason=all_providers_failed", unavailable)
        self.assertIn("duckduckgo=challenged", unavailable)
        self.assertIn("brave=throttled", unavailable)
        self.assertIn("outcome=zero_results", zero)

    def test_partial_results_are_rendered_with_provider_facts(self):
        prov = [{"name": "google", "status": "returned_results", "results": 1, "backend_suspended": False,
                 "organ_cooldown_remaining_s": 0},
                {"name": "duckduckgo", "status": "challenged", "results": 0, "backend_suspended": False,
                 "organ_cooldown_remaining_s": 3600}]
        text = self.ws.format_for_context(self.run_with(self.organ("partial_results", [hit("a", ["google"])],
                                                                   providers=prov)))
        self.assertIn("1 results", text)
        self.assertIn("outcome=partial_results", text)
        self.assertIn("google=returned_results(1)", text)
        self.assertIn("duckduckgo=challenged", text)

    def test_the_organ_line_never_reaches_a_raw_user_facing_fallback(self):
        """Review F11: maez_adapter's raw fallback uses strip_quality_lines."""
        text = self.ws.format_for_context(self.run_with(self.organ("partial_results", [hit("a", ["google"])])))
        self.assertIn("[search organ]", text)
        stripped = self.ws.strip_quality_lines(text)
        self.assertNotIn("[search organ]", stripped)
        self.assertIn("1. a", stripped)
        zero = self.ws.strip_quality_lines("[WEB SEARCH: 'q'] No results found. [search organ] outcome=unavailable x")
        self.assertEqual(zero, "[WEB SEARCH: 'q'] No results found.", "byte-identical to the pre-organ fallback")

    def test_result_text_that_merely_mentions_the_organ_is_never_stripped(self):
        text = "  1. a [search organ] fan page\n     Source: https://x\n  [search organ] outcome=results latency_ms=1"
        self.assertEqual(self.ws.strip_quality_lines(text), "  1. a [search organ] fan page\n     Source: https://x\n")

    def test_provider_names_with_spaces_stay_one_token(self):
        org = self.organ("zero_results", providers=[{"name": "mymemory translated", "status": "not_run", "results": 0,
                                                     "backend_suspended": False, "organ_cooldown_remaining_s": 0}])
        self.assertIn('"mymemory translated"=not_run', self.ws.format_for_context(self.run_with(org)))

    def test_infobox_content_is_rendered_not_hidden(self):
        org = self.organ("zero_results", providers=[{"name": "wikipedia", "status": "responded_empty", "results": 0,
                                                     "other_content": 1, "backend_suspended": False,
                                                     "organ_cooldown_remaining_s": 0}])
        self.assertIn("wikipedia=responded_empty(other_content 1)", self.ws.format_for_context(self.run_with(org)))

    def test_missing_timing_evidence_is_shown_not_hidden(self):
        org = self.organ("zero_results_unconfirmed")
        org["timing_known"] = False
        self.assertIn("timing=unknown", self.ws.format_for_context(self.run_with(org)))

    def test_a_cached_answer_is_labelled_as_cached(self):
        org = self.organ("results", [hit("a", ["google"])])
        self.run_with(org)
        r = self.run_with(org)
        self.assertTrue(r["organ"]["cache"]["hit"])
        self.assertIn("cache=hit", self.ws.format_for_context(r))

    def test_the_legacy_flag_off_path_is_untouched(self):
        with mock.patch.object(self.ws, "sense_enabled", lambda: False), \
                mock.patch.object(self.ws, "_ddg_search", return_value={"query": "q", "results": [], "result_count": 0,
                                                                         "success": False}) as ddg:
            r = self.ws.search("q")
        ddg.assert_called_once()
        self.assertNotIn("organ", r)
        self.assertEqual(self.ws.format_for_context(r), "[WEB SEARCH: 'q'] No results found.")


class ThroughTheEngine(unittest.TestCase):
    def test_the_web_search_action_returns_the_organ_outcome(self):
        import logging
        import tempfile
        from core import consequence_memory as cm
        from core.actions import action_engine as ae
        from skills import web_search as ws
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        t = Path(td.name)
        organ = {"schema": "search-organ-outcome-v1", "query": "q", "outcome": "unavailable",
                 "reason": "all_providers_failed", "results": [], "result_count": 0,
                 "providers": [{"name": "duckduckgo", "status": "challenged", "results": 0,
                                "backend_suspended": False, "organ_cooldown_remaining_s": 3600}],
                 "latency_ms": 5, "paced_ms": 0, "attempted_set_known": True, "backend": "searxng",
                 "backend_reason": None}
        backend = mock.Mock()
        backend.search_detailed.return_value = organ
        with mock.patch.dict(os.environ, {"MAEZ_EXECUTION_RECEIPTS_LOG": str(t / "r.jsonl"),
                                          "MAEZ_PROVENANCE_CLASS": "test"}), \
                mock.patch.object(cm, "DB_PATH", t / "cm.db"), \
                mock.patch.object(ae, "_quality_tracker", mock.MagicMock()), \
                mock.patch.object(ae, "_trust_tracker", mock.MagicMock()), \
                mock.patch.object(ae.action_logger, "handlers", [logging.FileHandler(t / "a.log")]), \
                mock.patch.object(ae._covenant_logger, "handlers", [logging.FileHandler(t / "c.log")]), \
                mock.patch.object(ae.ActionEngine, "_s7_invocation_gate", lambda self, *a, **k: None), \
                mock.patch.object(ws, "sense_enabled", lambda: True), \
                mock.patch.object(ws, "enforce_subject_boundary", lambda q: None), \
                mock.patch.dict(ws._cache, {}, clear=True), \
                mock.patch.object(ws, "_sense_backend", lambda: backend):
            r = ae.ActionEngine()._execute_action("web_search", {"query": "q"}, "r", tier=0)
            for h in ae.action_logger.handlers + ae._covenant_logger.handlers:
                h.close()
        self.assertIn("outcome=unavailable", r.output)
        self.assertIn("duckduckgo=challenged", r.output)


class NoStrategyOrExperientialClaims(unittest.TestCase):
    """The organ declares and reports; it never decides what Maez does next."""

    FILES = ("core/search/searxng_client.py", "skills/web_search.py")

    def test_no_other_capability_is_named_or_chosen(self):
        for f in self.FILES:
            tree = ast.parse((REPO / f).read_text())
            strings = " ".join(n.value.lower() for n in ast.walk(tree)
                               if isinstance(n, ast.Constant) and isinstance(n.value, str))
            names = " ".join((getattr(n, "id", "") or getattr(n, "attr", "") or "").lower() for n in ast.walk(tree))
            for banned in ("fetch_url", "browser", "github", "curiosity", "frontier"):
                with self.subTest(file=f, banned=banned):
                    self.assertNotIn(banned, names)
                    self.assertNotIn(banned, strings)

    def test_no_experiential_claims_in_the_declaration(self):
        from core.cognition import capability_manifest as cmf
        ws = next(e for e in cmf.V0_DECLARED if e.capability == "web_search")
        text = " ".join(str(v).lower() for v in vars(ws).values())
        for claim in ("reliable", "always", "better", "prefer", "best"):
            self.assertNotIn(claim, text)

    def test_the_organ_has_no_retry_loop(self):
        src = (REPO / "core/search/searxng_client.py").read_text()
        tree = ast.parse(src)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "search_detailed")
        self.assertFalse([n for n in ast.walk(fn) if isinstance(n, (ast.While, ast.For))
                          and any(isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "_fetch"
                                  for c in ast.walk(n))], "no loop may re-issue a backend request")


if __name__ == "__main__":
    unittest.main()
