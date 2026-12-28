# Maez Subscription Proxy

Localhost OpenAI-compatible HTTP endpoint that routes `/v1/chat/completions`
requests to pluggable backend adapters — subscription CLIs (ChatGPT,
Claude, Google One AI Premium) and API-key services (OpenRouter, OpenAI, xAI,
Ollama Cloud).

**Listens on `127.0.0.1:11438` only.** Any tool speaking OpenAI-compat
(Maez self-dev, Qwen Code, Cline, Aider, Continue, curl) can point at
it and get routed to the right backend automatically.

## Why this exists

The proxy wraps authenticated Codex and Claude CLIs so local tools
can request advice through existing subscriptions. Direct provider API
calls are billed separately.

The same proxy also wraps plain HTTP-API providers — OpenRouter is the
big one (one key, 100+ models including Grok and the OpenAI catalog).
Adding more is a single file.

## Architecture

```
                   ┌────────────────────────────────────┐
Tool (Maez,        │ core/subscription_proxy/server.py  │
Qwen Code, ...) ──▶│  ┌────────────┐  ┌──────────────┐ │
                   │  │  routing   │  │ budget + log │ │
                   │  └─────┬──────┘  └──────────────┘ │
                   └────────┼────────────────────────────┘
                            │
              ┌─────────────┼─────────────────────┐
              │             │                     │
              ▼             ▼                     ▼
       ClaudeCliAdapter  OpenRouterAdapter  (future adapters)
       (subprocess)      (HTTP forward)
```

Two adapter families:

| Family | Base class | Auth | Examples |
|---|---|---|---|
| CLI subprocess | `Adapter` | OAuth via CLI | `CodexCliAdapter`, `ClaudeCliAdapter`, `GeminiCliAdapter` |
| HTTP forward | `HttpForwardAdapter` | Bearer API key | `OpenRouterAdapter`, `OpenAiApiAdapter`, `XaiApiAdapter`, `OllamaCloudAdapter` |

## Model routing

The server picks an adapter based on the `model` string in the request.
No overlap — each string claims exactly one adapter:

| Pattern | Adapter | Example |
|---|---|---|
| `<provider>/<model>` | OpenRouter | `openai/gpt-4o` |
| `codex`, `codex:<model>`, `codex-*`, `o3`, `o4` | Codex CLI (subscription) | `codex:gpt-5.4` |
| other `<name>:<size>` | Ollama Cloud | `qwen3:32b` |
| `grok-*` | xAI direct | `grok-4` |
| `gemini-*` | Gemini CLI (subscription) | `gemini-2.5-pro` |
| `gpt-*`, `o1-*`, `o3-*`, `o4-*`, `chatgpt-*` | OpenAI direct | `gpt-4o-mini` |
| `sonnet`, `opus`, `haiku`, `claude-*` | Claude CLI (subscription) | `sonnet` |
| empty / unknown | Claude CLI (fallback) | — |

## Configuration

All via environment variables after Decision 26 credential loading. Put
identity-bearing values in `/home/rohit/maez/config/secrets.local.env` or
systemd credentials; keep ordinary non-secret config in
`/home/rohit/maez/config/.env`.

| Variable | Purpose | Default |
|---|---|---|
| `MAEZ_SUBSCRIPTION_PROXY_PORT` | bind port | `11438` |
| `MAEZ_SUBSCRIPTION_PROXY_DB` | budget + trajectory log | `memory/subscription_proxy.db` |
| `MAEZ_CODEX_HOME` | dedicated persistent Codex login directory | `$MAEZ_DATA/memory/plastic/codex_home` |
| `MAEZ_CODEX_BIN` | path to `codex` | `/home/rohit/.local/bin/codex` |
| `MAEZ_CODEX_DEFAULT_MODEL` | model used for `codex` | `gpt-5.4` |
| `MAEZ_CODEX_TIMEOUT_S` | CLI timeout in seconds | `180` |
| `MAEZ_CLAUDE_BIN` | path to `claude` | `/home/rohit/.local/bin/claude` |
| `MAEZ_GEMINI_BIN` | path to `gemini` | `gemini` (from PATH) |
| `OPENROUTER_API_KEY` | OpenRouter key | — (required to use) |
| `OPENAI_API_KEY` | OpenAI direct key | — (required to use) |
| `XAI_API_KEY` | xAI direct key | — (required to use) |
| `OLLAMA_API_KEY` | Ollama Cloud key | — (required to use) |
| `MAEZ_<ADAPTER>_HOURLY_CAP` | per-adapter hourly cap | see `DEFAULT_CAPS` |
| `MAEZ_<ADAPTER>_DAILY_CAP` | per-adapter daily cap | see `DEFAULT_CAPS` |

Ordinary Codex requests default to 30 successful calls per hour and
120 per day. The dedicated consultation endpoint uses its own standing
grant and does not consume ordinary proxy budgets. Each provider must
be explicitly provisioned. Grants default to unlimited with optional
`--daily-cap` and `--monthly-cap` limits. Provider throttles still apply.

## One-time Codex setup

Use a fresh, private directory for Maez's ChatGPT subscription login.
From the installation root, as the proxy user, run the following once.
Use the same `MAEZ_DATA` or `MAEZ_CODEX_HOME` setting as the service.

```sh
export MAEZ_CODEX_HOME="${MAEZ_CODEX_HOME:-${MAEZ_DATA:-${MAEZ_HOME:-$PWD}}/memory/plastic/codex_home}"
mkdir -p -m 700 "$MAEZ_CODEX_HOME"
CODEX_HOME="${MAEZ_CODEX_HOME:?set dedicated path}" codex login
```

Never point this directory at the owner's `~/.codex`, copy or link the
owner's `auth.json`, or add `AGENTS.md` or `AGENTS.override.md`. The proxy
ignores inherited `CODEX_HOME`. Each launch uses an empty temporary `HOME`
to prevent discovery of the owner's `~/.agents/skills`.

The proxy passes `-c skills.bundled.enabled=false`. Codex may already have
created `skills/.system/`. An absent or empty `skills/` directory, or one
containing only that directory, passes preflight. A symlink at either
level, a file in place of a directory or any other entry in `skills/`
returns `unsafe_home` and prevents launch.

The service permits writes under `memory/` with `ProtectHome=read-only`.
Keep the dedicated directory writable so `installation_id` and OAuth
refreshes survive between sessions. Git and the default Python backup
manifest exclude `memory/plastic/codex_home/`. Protect overrides and
full-machine backups separately. After restoring a snapshot, sign in again.

## Endpoints

### `POST /v1/chat/completions`
OpenAI-compatible. `stream` not yet supported — set `stream: false`
or omit.

Optional header `X-Maez-Caller: <name>` labels the trajectory log so
you can see which tool spent which calls.

### `POST /v1/frontier/consult`
The [autonomous consultation action](../../docs/maez_manual/frontier-consultation.md)
uses this dedicated route after local screening and allowance reservation.
It only admits one user message and an explicit `codex` or `sonnet` selector.
Both the client and proxy need `MAEZ_FRONTIER_CONSULT_ENABLED=1` and access
to the same standing allowance ledger. The proxy checks the public excerpt
again and omits text previews. Immediately before dispatch it claims the
reservation named by `X-Maez-Consult-Id` for the exact provider and prompt.
Replays and reservations revoked while queued are refused.

Both CLIs use fresh working and scratch directories. Claude uses its
existing file-backed login under `CLAUDE_CONFIG_DIR`. Codex uses the
dedicated login described above. Neither login is staged for disposal.

### `GET /health`
The Codex entry reports `bin_available`, `auth_configured` and `auth_status`.
This is a local preflight check. It never starts a CLI or checks token
validity online. For `unconfigured`, `unsafe_home`, `unwritable` or
`invalid_login`, inspect the directory and follow the setup instructions.
An attempted call fails with `auth_error` before spawning Codex.

### `GET /budget`
Returns ordinary per-adapter hourly/daily usage and remaining capacity. Call
this before an expensive batch so you can back off early.

## Adding a new backend

For a **new subscription CLI**:
1. Create `adapters/<name>_cli.py` subclassing `Adapter`.
2. Implement `call`, `handles_model`, `health`. Copy `claude_cli.py`
   as a template.
3. Register it in `server.py`'s `ADAPTERS` list.
4. Add a default caps entry and (optionally) a test case.

For a **new HTTP-API service**:
1. Create `adapters/<name>_api.py` subclassing `HttpForwardAdapter`.
2. Set `BASE_URL`, `API_KEY_ENV`, and override `handles_model`.
   See `openrouter.py` as a 30-line template.
3. Register and add caps.

Routing is first-match-wins by adapter order in `server.ADAPTERS`.
Keep the most specific claimers at the top, most general at the
bottom; run `tests/test_subscription_proxy.py` to verify no overlap.

## Safety

- **127.0.0.1 only.** Never expose on an external interface. This is
  single-user, single-machine infrastructure.
- **Personal use only.** Wrapping your own subscription for your own
  tools on your own machine is intended use. Proxying to other users,
  exposing on a network, or reselling is not.
- **No auth layer.** Anyone with shell access can already run the
  wrapped CLIs directly — adding auth would be security theater.
- **Fail-loud budget gates.** When a cap is reached the proxy returns
  HTTP 429 with the exact cap and usage. No silent degradation.
- **Consultation isolation.** Claude uses `--tools ""` and an empty MCP
  configuration. Codex uses ephemeral read-only mode with shell, apps,
  and web search disabled.
