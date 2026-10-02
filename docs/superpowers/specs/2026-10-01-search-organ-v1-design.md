# Search Organ V1 — reliability and truthful outcome (design note)

Status: owner-requested slice (2026-10-01). Organ reliability and truthful, structured outcomes only. No
agentic fallback, no tool preference, no learned tool model. Stage 1, Witness Inventory V1, B0, transition
semantics, memory, wants and other tools are untouched.

## Boundary

```
Maez (brain, ActionEngine web_search / sense callers)
  │  query
  ▼
Search Organ  ── core/search/searxng_client.py  SearxngBackend.search_detailed()
  │              skills/web_search.py           search()  (sense path)  + format_for_context()
  │  one HTTP GET per search (+ a cached GET /config), loopback only
  ▼
SearXNG (external machinery, 127.0.0.1:8888)
  │  fans out, applies its own suspension timers
  ▼
External providers (duckduckgo, google, brave, startpage, wikipedia, … — external machinery)
```

Maez owns the organ: how a query is sent, paced and reported. SearXNG and the providers are machinery the
organ uses. Anything Maez comes to believe about that machinery (which provider helps, when search tends to
fail) must come from its own history, never from this code.

## What crosses back into Maez after a search

The `skills.web_search.search()` result dict keeps every existing key with its existing meaning
(`query, success, results, result_count, timestamp, source`), so other consumers are unchanged. A result row
gains `engines` (which providers returned it) only when that provenance is known. The dict gains one key,
`organ`, a `search-organ-outcome-v1` record:

| field | meaning |
|---|---|
| `outcome` | `results` · `partial_results` · `zero_results` (≥1 provider responded empty, none failed or skipped) · `zero_results_incomplete` · `zero_results_unconfirmed` (no timing evidence, so "zero" cannot be confirmed) · `unavailable` |
| `reason` | for `unavailable`: `backend_unreachable` · `backend_invalid_response` (incl. a SearXNG HTTP error page) · `backend_redirect_refused` (SearXNG answered with a redirect the organ will not follow, e.g. an external `!!` bang) · `all_providers_failed` (no provider responded, ≥1 failed) · `no_provider_ran` · `all_providers_cooling_down` · `no_providers_enabled` · `organ_error` |
| `providers[]` | `name`, `status`, `results` (rows delivered to Maez), `results_backend` (rows SearXNG returned), `other_content` (infoboxes/answers, which are counted and rendered but whose text is not delivered in V1), `latency_ms` (SearXNG's own per-engine timing), `backend_suspended`, `backend_text` (SearXNG's words, verbatim), `organ_cooldown_remaining_s` |
| provider `status` | `returned_results` / `responded_empty` (SearXNG's `Server-Timing` lists it: it completed) · `throttled` / `challenged` / `access_denied` / `timed_out` / `error` (SearXNG's `unresponsive_engines`) · `not_run` (timing evidence present, neither list names it) · `not_reported` (no timing evidence; claims nothing) · `cooling_down` (the organ held it back) |
| record flags | `attempted_set_known` (enabled set read from SearXNG `/config`), `timing_known`, `engines_selected_by_query` (a `!` token SearXNG may read as a bang; the organ cannot tell, so it does not claim to have chosen the engines), `malformed_backend_entries` |
| `latency_ms`, `paced_ms` | the backend request's wall time; time spent waiting for organ pacing |
| `result_count`, `backend_result_count` | rows delivered to Maez; rows SearXNG returned |
| `backend_reason` | the rail's or HTTP reason when the backend could not answer (e.g. `URLError`, `http_500`) |
| `cache` | `{"hit": bool, "age_s": int}`: a cached answer is labelled, never presented as fresh |

Where the evidence comes from: SearXNG records a per-engine `Server-Timing` entry only when an engine completes
a request (`searx/search/processors/abstract.py` `_extend_container_basic`), and lists failures in
`unresponsive_engines` with an English text (the organ pins SearXNG's UI text with the `locale=en` preference).

`format_for_context()` renders the same facts into the text Maez reads. A zero-result search still begins with
the existing marker `No results found.` (routing uses its presence to mean "no usable web evidence", so routing
behaviour is unchanged), immediately followed by the organ outcome, so "nothing matched" and "could not search"
are no longer the same sentence. `strip_quality_lines()` removes the organ line from raw user-facing fallbacks.

## Mechanics (organ-level, not strategy)

- **One seam, never raises:** every SearXNG request goes through the egress rail; a connection failure or
  timeout becomes `backend_unreachable`, an HTTP error page `backend_invalid_response`.
- **SearXNG only:** the organ resolves only SearXNG's own host and its opener refuses any URL whose host:port is
  not SearXNG's own (IP-literal targets included), so a redirect elsewhere (an external `!!` bang, which SearXNG
  answers with a 302 to the provider) is reported as `backend_redirect_refused` and no connection leaves.
- **Pacing:** consecutive backend requests are spaced at least 2 s (a bounded wait, measured after the `/config`
  read). No retries anywhere in the organ. One lock serialises the organ's callers, so a call can also wait for
  other callers; each request's timeout applies per socket operation, and the rail may follow up to 5 same-host
  redirects, so the per-call bound is a sum of those, not a single number.
- **The organ's own back-off:** when SearXNG reports a provider challenged / throttled / access-denied, the organ
  stops sending it for 3600 / 180 / 180 s (SearXNG's default `suspended_times`), by passing an explicit
  `engines=` list, and reports `organ_cooldown_remaining_s`. SearXNG may suspend differently or not at all
  (duckduckgo's CAPTCHA carries `suspended_time=0`); this is the organ's choice, never a claim about the
  provider. Timeouts and generic errors get no back-off. Back-off applies only when the organ chose the engine
  set (not for an unknown `/config`, and not when a `!bang` selects engines).
- **One provider failing never fails the organ:** the remaining providers are queried and reported.
- **Provider diversity:** SearXNG configuration (`~/.config/maez/searxng-settings.yml`) gains independent
  indexes that SearXNG ships disabled (`mojeek`, `bing`). Owner-local configuration, applied on approval.

## Known limits (V1)

- `health()` / `_probe` (used by other callers) still sends its own `healthcheck` search outside the organ's
  pacing and back-off; unchanged in this slice.
- `core/dispatcher/external_sources.py` still maps every unsuccessful search to one empty status; changing it
  would change routing statuses, outside this slice.
- An engine configured with `display_error_messages: false` would fail silently and appear as `not_run`
  (not the case in the live configuration).
- The flag-off commitment path (`SearxngBackend.search()`, reached via `resolve_search_affirmation` when the
  sense flag is off) keeps its old behaviour, without the organ's confinement or outcome record.
- Infobox/answer text is counted (`other_content`) but not delivered to Maez in V1.

## Declared capability vs experience

The capability manifest's `web_search` declaration already states only what the organ can do and its
constraints ("network may be unreachable … results may be stale, wrong, or absent"). It stays unchanged. The
organ never states that search is reliable, never ranks providers, never names another tool to try.

## Explicitly not built

No browser/GitHub/other-tool fallback, no retry-until-success, no curiosity score, no tool preference, no
learned tool model. Stage 1 keeps observing the `web_search` receipt exactly as before (its output text now
carries the outcome, so the receipt's `output_sha256` covers it).
