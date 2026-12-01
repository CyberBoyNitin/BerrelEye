# BerrelEye + ContextDrop

**One stack for cheaper model traffic and smaller agent context.**

> "Cloudflare for LLM cost optimization" was the internal mental model for
> BerrelEye. ContextDrop adds evidence-preserving context compression. Together
> they are one local-first product: point a harness at the gateway and it gets
> both automatically.

- **BerrelEye** (Go) is an OpenAI-compatible gateway: it records real cost,
  routes to cheaper models, caches, enforces budgets, and redacts PII.
- **ContextDrop** (Rust) deterministically compresses build logs, test output,
  and structured logs while protecting errors, stack frames, and assertions.

The gateway calls ContextDrop's local API **before** PII detection, caching,
routing, and provider execution. Large `tool` messages arrive at the model
smaller; no agent has to remember to call a tool. ContextDrop's stdio MCP server
is also installed, so the same harness can compress a log file explicitly.

Both projects remain free and open source: BerrelEye is MIT, the embedded
ContextDrop component is Apache-2.0. Self-host it — no subscription or
per-request fee.

---

## Quickstart

### Local launcher (recommended)

Requires Python 3.9+, Go 1.22+, Rust 1.85+, and Node 18+.

```powershell
python scripts/berreleye.py up --with-web
python scripts/integrate.py --harness auto --api-key sk-berreleye-local-dev
```

`up` builds missing binaries, starts ContextDrop on `127.0.0.1:8787`, starts the
gateway on `127.0.0.1:8080`, and prints the local key. The bundled dev key only
exists because `SEED_DEMO` defaults to true — never use it outside a trusted
machine. Stop everything with `python scripts/berreleye.py down`.

### Docker

```bash
cp .env.example .env
# set ENCRYPTION_KEY (openssl rand -base64 32) and provider keys
docker compose up --build
```

- Gateway: http://localhost:8080 (`/health`, `/ready`, `/v1/*`)
- ContextDrop API + dashboard: http://localhost:8787
- BerrelEye dashboard: http://localhost:3000

The Compose stack publishes ContextDrop on loopback only. The API is
unauthenticated, so never expose it to an untrusted network.

### First request

```bash
curl http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer sk-berreleye-local-dev" \
  -H "Content-Type: application/json" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "Hello"}]}'
```

When a request contains a tool message above the threshold, the response also
carries `X-ContextDrop-Applied`, `X-ContextDrop-Saved-Bytes`,
`X-ContextDrop-Messages`, `X-ContextDrop-Tokens-Saved`, and
`X-ContextDrop-Reduction`. The dashboard's **Context** page shows the same
numbers, aggregated per organization.

---

## How it works

```
HARNESS (OpenCode, Codex, Cursor, Claude Code, Gemini, Windsurf, ...)
   |  OpenAI-compatible /v1  +  ContextDrop MCP tools
   v
BERRELEYE GATEWAY :8080
   |  auth -> VALIDATE -> CONTEXTDROP COMPRESS -> policy -> budget
   |        -> PII -> cache -> routing -> provider (retry/fallback)
   |        -> cost -> telemetry -> OpenAI-compatible response
   +--> ContextDrop API :8787 (local, deterministic, no model call)
   +--> Postgres/Redis + ML service (optional)
   +--> Next.js dashboard :3000 (/dashboard/context)
```

Automatic compression is deliberately narrow and fail-open:

- Only configured roles are touched (`tool` by default), and only messages
  above `CONTEXTDROP_MIN_BYTES` (4 KiB) and below the engine's 1 MB limit.
- A compressed message is used only when it is smaller by at least
  `CONTEXTDROP_MIN_SAVINGS_PCT` (5%) **and** ContextDrop reports that all
  preservation checks passed.
- If the engine is unreachable or slow, the original message is forwarded.
  After three consecutive failures a 30-second circuit breaker skips calls.
- Sizes and counts are persisted; message content never enters the compression
  telemetry table.

See [docs/CONTEXTDROP.md](docs/CONTEXTDROP.md) for the full contract.

---

## Harness integration

Run one installer; it detects local harnesses and writes provider, MCP, and
instruction entries. Every file it changes is backed up first, and rerunning is
idempotent.

```powershell
python scripts/integrate.py --harness auto --api-key sk-berreleye-local-dev
# Make BerrelEye the default provider for every prompt:
python scripts/integrate.py --harness opencode --set-default --api-key sk-berreleye-local-dev
python scripts/integrate.py --harness all --dry-run
```

`--set-default` sets OpenCode's `model` and `small_model` to
`berreleye/<model>` (`--model`, default `kc/openrouter/free`). The gateway then
receives every prompt and every token. That model is forwarded to the
OpenAI-compatible upstream configured by `OPENAI_COMPAT_BASE_URL` — for this
machine, OmniRoute. Keep that upstream running (`python scripts/berreleye.py up
--with-upstream` starts it if needed) and verify with `berreleye.py doctor`.

| Harness | BerrelEye provider | ContextDrop MCP | Agent policy |
| --- | --- | --- | --- |
| OpenCode | automatic | automatic | `AGENTS.md` |
| Codex | automatic | automatic | `AGENTS.md` |
| Cursor | base URL in Settings | automatic | always-on rule |
| Claude Code | see note | automatic | `CLAUDE.md` |
| Claude Desktop | see note | automatic | server instructions |
| Gemini CLI | see note | automatic | `GEMINI.md` |
| Windsurf | base URL in Settings | automatic | see docs |

Claude Code, Claude Desktop, and Gemini CLI speak Anthropic or Gemini APIs, not
OpenAI `/v1/chat/completions`. The installer still gives them ContextDrop and
the usage policy; BerrelEye becomes their provider only once an Anthropic- or
Gemini-compatible ingress is added. See [docs/HARNESSES.md](docs/HARNESSES.md)
for manual steps and exact config paths.

After installation, restart the harness. With OpenCode Code Mode the tools are
`tools.contextdrop.*`; otherwise they are `contextdrop_*`.

---

## Configuration

All settings are environment variables; see [.env.example](.env.example).

| Variable | Default | Purpose |
| --- | --- | --- |
| `CONTEXTDROP_ENABLED` | `true` | Enable automatic compression |
| `CONTEXTDROP_URL` | `http://127.0.0.1:8787` | Engine API base URL |
| `CONTEXTDROP_MIN_BYTES` | `4096` | Minimum eligible message size |
| `CONTEXTDROP_MAX_BYTES` | `1000000` | Engine hard limit |
| `CONTEXTDROP_STRATEGY` | `balanced` | `conservative` / `balanced` / `aggressive` |
| `CONTEXTDROP_INPUT_FORMAT` | `auto` | Engine input classification |
| `CONTEXTDROP_ROLES` | `tool` | Comma-separated roles to compress |
| `CONTEXTDROP_TIMEOUT_MS` | `1500` | Per-call timeout |
| `CONTEXTDROP_MIN_SAVINGS_PCT` | `5` | Ignore tiny reductions |
| `CONTEXTDROP_PRESERVE_PATTERNS` | empty | Literal identifiers to protect |
| `BIND_ADDR` | `127.0.0.1` | Gateway bind address (Docker uses `0.0.0.0`) |

---

## Repo layout

```
apps/gateway            Go gateway, auth, routing, providers, cost, compression client
apps/ml-service         FastAPI: PII detection, embeddings, classifier experiments
apps/web                Next.js dashboard + landing + docs (Context page)
apps/contextdrop        Embedded Rust engine: core, CLI, stdio MCP, local API, dashboard
infra/migrations        Postgres migrations (003 = compression telemetry)
scripts/berreleye.py    Combined launcher / doctor
scripts/integrate.py    Universal harness installer
docs/                   Architecture, ContextDrop integration, harness matrix
```

---

## Testing

```bash
cd apps/gateway && go test ./...
cd apps/contextdrop && cargo test -p contextdrop-core -p contextdrop-mcp
cd apps/ml-service && python -m pytest -q
cd apps/web && npx tsc --noEmit
```

Critical coverage: tenant isolation, revoked keys, secret redaction, streaming,
retry/fallback, 429 retry, semantic-cache tenancy, PII scope, cost math,
shadow-no-reroute, auto-routing, budgets, and ContextDrop fail-open behavior.

---

## Security and privacy

- The engine is local-only by default. It opens no sockets, sends no telemetry,
  and makes no model calls. Docker binds it on a private network only.
- Compression is deterministic and auditable: the gateway records sizes and
  counts, never message content. Protected evidence must pass before output is
  used.
- Gateway API keys are sha256 at rest; provider secrets AES-256-GCM; raw PII is
  scrubbed from logs and never written to analytics.
- `ENCRYPTION_KEY` unset means provider secrets use a dev-only key and are
  flagged `dev_only: true`. Set a real key in production.
- The installer backs up every file it edits and stores only whether an API key
  was configured — never the key itself — in `~/.config/berreleye/integration.json`.

See [SECURITY.md](SECURITY.md) and
[apps/contextdrop/docs/THREAT_MODEL.md](apps/contextdrop/docs/THREAT_MODEL.md).
