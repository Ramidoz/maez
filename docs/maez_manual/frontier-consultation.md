---
capability_id: frontier-consultation
title: Ask for a second opinion using a standing subscription grant
status: experimental
gap_signals:
  - "need an outside explanation of a public concept"
  - "stuck diagnosing an error in a public code example"
  - "want an independent critique of a sandboxed fix"
prerequisites: []
external_prerequisites:
  - subscription-proxy
  - frontier-allowance
acquisition: external-service
covenant:
  consent-card-required: true
  exact-phrase-ratification: false
  covenant-touch: medium
conflicts_with: []
reference_papers: []
implementation_files:
  - core/self_dev/frontier_advisor.py
  - core/self_dev/frontier_allowance.py
  - core/subscription_proxy/server.py
  - core/subscription_proxy/adapters/codex_cli.py
  - core/subscription_proxy/adapters/claude_cli.py
---

# Frontier consultation

## When this matters

Maez can choose to ask one question, keep thinking locally, or stop.
Qwen3.8-27B remains the local voice. A consultant can suggest a diagnosis
or critique a sandboxed fix. Its reply carries untrusted external provenance.
It grants no permission to run code, change Maez, or deliver a wake to the owner.
Keep the provider, model and receipt ID with any advice. Never treat advice as lived memory.

## How to ask

```json
{"action":"consult_frontier","params":{"question":"Why might SQLite return busy after a read?","subject_kind":"code_self_dev","context":"Two transactions attempt to upgrade a read lock."}}
```

Use a question of 1–2,000 characters. Explicitly declare `public_topic` or
`code_self_dev`. Optional `context` holds up to 6,000 characters of public
material. The default provider is `codex` through the ChatGPT subscription.
Choose `provider` equal to `claude` explicitly to ask Claude Sonnet instead.

Only public material may leave the host. Omit people, conversations, private
paths, identifying details, credentials, secrets and private source. Prefer a
minimal public reproduction. Both fields pass through the public search and
cloud egress checks before reservation. These checks can miss unfamiliar
names or unusual secrets. Ask the bonded user about personal connections.

## Reading another window

A long answer carries `receipt_id`, `total_chars`, `offset`, `returned_chars`,
`truncated` and `next_offset`. Offsets count characters in the marker-sanitized
answer, excluding labels and the containment envelope. A truncated answer
can be read further with just the same receipt and its integer next offset.

```json
{"action":"consult_frontier","params":{"receipt_id":"0123456789abcdef0123456789abcdef","offset":740}}
```

This reads untrusted evidence locally. It makes no proxy call and spends
no allowance. Usage counts belong to the original consultation. The buffer
holds up to 16 paged replies in this process. Eviction, process restart or
a different provenance class yields `content_failure` with
`continuation_unavailable`. No question is sent again.

## What it costs

Each provider requires a separate active grant. Provisioning defaults to
unlimited calls on that subscription. The owner can set a daily cap, a
monthly cap or both. Ordinary proxy caps do not apply to this action.

Read `today_calls` and `month_calls` on the receipt to pace consultations.
They count local reservations for the chosen provider over the UTC day
and calendar month. The receipt shows `daily_cap` and `monthly_cap` as
numbers or `unlimited` (JSON null). Each accepted reservation counts once.
A proven connection refusal before sending releases the reservation.
Ambiguous timeouts and requests already sent still count.

The provider tracks its own subscription window, which can include other
clients. A provider HTTP 429 can still return `rate_limited` or
`quota_exhausted`. Local counts cannot predict when that window resets.

## What can go wrong

- `authority_refused` covers invalid input, privacy, disabled access, missing
  or revoked authority and exhausted allowance.
- `route_unavailable` covers connection failure, quota, throttling, adapter
  failure, authentication or timeout.
- `content_failure` covers empty or malformed answers, unavailable continuations and offsets past the end.

There is no automatic retry or silent fallback. Maez decides whether to
choose another provider or stop. A failed consultation earns −0.30 wake
credit. A real answer can earn tool observation credit without establishing
truth. Use `self_diagnostic` with component `frontier_consult` to inspect the
recent receipt, local usage and optional limits without contacting either provider.

## How it's acquired

Decisions 19, 20, 23 and 34 apply. A manual match or acquisition card grants
no spending authority. This separate standing allowance requires owner
ratification and provisioning. D1 `frontier_investigate` still requires its
own exact one-shot card. Local `self_dev.propose_tests` stays local.

The owner signs in to Codex once with
`CODEX_HOME="${MAEZ_CODEX_HOME:?set dedicated path}" codex login`.
Set `MAEZ_CODEX_HOME` to a clean, writable directory first. The proxy
defaults to `memory/plastic/codex_home` under the data root. This directory
keeps the installation ID and refreshed credentials. Each call gets a
fresh empty `HOME`. Never reuse the owner's `~/.codex` or its credentials.
A missing login, `AGENTS.md`, `AGENTS.override.md` or a user skill blocks
launch. Bundled skills are disabled. Codex may leave an empty `skills/`
directory or its own `skills/.system/` directory. Both paths must be real
directories if present. Check the local proxy's `/health` for setup status.
Claude uses its own file-backed subscription login.

Both the daemon and local proxy must use the same ledger and explicitly set
`MAEZ_FRONTIER_CONSULT_ENABLED=1`. The default ledger is
`memory/plastic/frontier_allowance.sqlite3`. Override it with
`MAEZ_FRONTIER_ALLOWANCE_DB` in both processes if needed.

```sh
python -m core.self_dev.frontier_allowance provision --provider codex
python -m core.self_dev.frontier_allowance provision --provider claude
python -m core.self_dev.frontier_allowance status
python -m core.self_dev.frontier_allowance revoke --provider claude
python -m core.self_dev.frontier_allowance revoke
```

Omit the provider to operate on both. To set optional limits, add
`--daily-cap 5` or `--monthly-cap 50` or both to the provision command.
Each provision replaces the selected provider's limits. An omitted cap
becomes unlimited. Existing grants keep their limits until reprovisioned.

Revocation blocks new dispatches immediately. It cannot recall an in-flight
request. Reprovisioning preserves recorded usage. Restore a lost ledger
from backup before resuming.
