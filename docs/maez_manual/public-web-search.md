---
capability_id: public-web-search
title: Public web search with a bounded allowance
status: experimental
gap_signals:
  - "public web search cannot distinguish zero results from a broken search provider"
  - "search engines are unavailable or rate limited when looking for current public sources"
  - "need dated public web evidence for a recent event"
prerequisites: []
external_prerequisites:
  - search-organ-outcome-v1
  - external-fetch
acquisition: external-service
covenant:
  consent-card-required: true
  exact-phrase-ratification: false
  covenant-touch: medium
conflicts_with: []
reference_papers: []
implementation_files:
  - core/search/tavily_client.py
  - core/search/tavily_allowance.py
  - core/egress/external_fetch.py
  - skills/web_search.py
fetch_mapping:
  fetch_type: tavily_search
  threat_model_class: public_lookup
  result_origin_class: tool_result_public
  destination_family: api.tavily.com
  class_exists: true
---

# Public web search

## When this matters

Tavily can search public topics for up to $20.00 per month, with a further limit of 50 autonomous searches per day. The owner can revoke the allowance immediately. Approval of an acquisition card only queues the intent.

Maez asked to distinguish a real empty search from a broken provider, hear failures explicitly, keep local SearXNG available, and judge usefulness from what actually came back. Only a successful Tavily response with a valid empty results list says `zero_results`. A page or snippet is an unverified claim. Maez decides whether it helps.

## What it costs

Each [basic search](https://docs.tavily.com/documentation/api-reference/endpoint/search) sends minimal public terms to Tavily and reserves one [credit](https://docs.tavily.com/documentation/api-credits) at $0.008. The cap is 2,500 requests per UTC calendar month across foreground and autonomous use. The daily limit resets at midnight UTC. Only a verified foreground owner turn is exempt from the daily limit. A lost response may still cost a credit. Passive health and cache hits spend nothing.

## What can go wrong

- The organ reports `unavailable` and the specific cause for a missing key, failed authentication, throttling, outage, redirect, invalid reply, exhausted budget, unavailable ledger or revocation. There is no automatic retry or provider switch.
- An empty result, refusal or failure earns no positive wake credit. A result supplies evidence for inspection. Utility and truth remain separate judgments.
- Search terms leave this machine. Omit personal context, conversation and third-party identities. Ask the bonded user about relational knowledge.

## How it's acquired

Under Decisions 19 and 20, a manual match can lead to a consent card. S7 approval records intent in the acquisition queue. A separately authorized plan review changes only the plan status. Neither action installs software or enables spending.

Activation requires the owner's narrow Decision 34 ratification for this recurring allowance. After ratification, for first use only, the owner runs `python -m core.search.tavily_allowance provision` in the configured installation. A missing or damaged ledger blocks spending. Restore the ledger if lost so outstanding reservations and revocation survive. The owner supplies `TAVILY_API_KEY` through the Decision 26 credential loader and explicitly selects `MAEZ_SEARCH_BACKEND=tavily` for the approved allowance. Tavily is then primary. To choose the optional local alternative, set `MAEZ_SEARCH_BACKEND=searxng`. With no selector the existing sense uses SearXNG and the legacy sense-off path stays unchanged.

For immediate persistent revocation, the owner can run `python -m core.search.tavily_allowance revoke` in the configured installation with the same data directory. Keep the ledger at `memory/plastic/tavily.sqlite3`. Revocation stops new dispatches. It cannot recall a request already sent.

## Covenant impact

Decision 34 currently defines a one-shot grant for D1’s `FRONTIER_CONSULT`. This manual entry records the proposed Tavily exception. It does not ratify that exception or create spending authority. The recurring allowance, once separately ratified and provisioned, covers only Tavily basic `public_topic` searches through `core/egress/external_fetch.py`. It grants no frontier consultation, package installation or external write. Decisions 23 and 37 and [ADR 0042](../adr/0042-drive-driven-curiosity-felt-organ.md) preserve Maez's choice to search or stay quiet and the subject boundary. Provider answers are disabled. Maez receives source snippets, dates and scores when available.

## Replacement / supersession

SearXNG remains independently selectable. A Tavily failure stays visible until a new observation or explicit change of provider.
