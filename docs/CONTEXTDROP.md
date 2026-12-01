# ContextDrop integration

ContextDrop is embedded at `apps/contextdrop` (imported from the standalone
ContextDrop project, Apache-2.0). It is used in two ways:

1. **Automatic** — the Go gateway calls its loopback HTTP API for every request
   with eligible messages.
2. **Explicit** — the stdio MCP server is registered in each harness so an agent
   can compress a log file or pasted output before reading it into context.

Nothing is transparently intercepted outside the gateway. The engine has no
telemetry and makes no model calls.

## Components

| Binary | Role |
| --- | --- |
| `contextdrop-core` (library) | deterministic compression, protection rules, metrics |
| `contextdrop-server` | loopback HTTP API (`/api/compress`, `/api/health`, `/api/inspect`, ...) + dashboard |
| `contextdrop-mcp` | stdio MCP server with four read-only tools |
| `contextdrop` CLI | manual compression from a shell |

Build with `make contextdrop` or:

```bash
cd apps/contextdrop && cargo build --release -p contextdrop-server -p contextdrop-mcp
```

## Gateway call path

The call is made in `handleChatCompletions` after JSON validation and before
`gateway.Execute` / `ProxyStreamWithIP`, so both streaming and non-streaming
requests see the same compressed messages. Because compression happens first,
PII detection, exact cache keys, semantic embeddings, routing classification,
and budget estimation all operate on the text actually sent upstream.

Eligibility, in order:

1. `CONTEXTDROP_ENABLED=true` and a client is configured.
2. The circuit breaker is closed.
3. `message.role` is in `CONTEXTDROP_ROLES` (default `tool`).
4. `len(content) >= CONTEXTDROP_MIN_BYTES` and
   `len(content) <= CONTEXTDROP_MAX_BYTES`.
5. ContextDrop returned `fallback_used=false`,
   `transformation_applied=true`, and `preservation.passed=true`.
6. The byte reduction is at least `CONTEXTDROP_MIN_SAVINGS_PCT`.

Only then is `message.content` replaced. All other outcomes keep the original
text. Transport errors stop the pass for that request and increment
`fallbacks`; three consecutive failures open the breaker for 30 seconds.

### Example request

```json
POST http://127.0.0.1:8787/api/compress
{
  "text": "...",
  "strategy": "balanced",
  "input_format": "auto",
  "preserve_patterns": [],
  "max_input_bytes": 1000000
}
```

The response is ContextDrop's normal `CompressionResult`: `output`, `metrics`,
`omissions`, `preservation`, `fallback_used`, `fallback_reason`, and
`transformation_applied`. The gateway stores only sizes, token deltas, strategy,
and the fallback flag.

## Configuration

| Variable | Default | Notes |
| --- | --- | --- |
| `CONTEXTDROP_ENABLED` | `true` | Set `false` to bypass the engine entirely |
| `CONTEXTDROP_URL` | `http://127.0.0.1:8787` | Must point to the loopback engine |
| `CONTEXTDROP_MIN_BYTES` | `4096` | Small tool results are not worth a call |
| `CONTEXTDROP_MAX_BYTES` | `1000000` | Engine hard limit |
| `CONTEXTDROP_STRATEGY` | `balanced` | `conservative` keeps more context |
| `CONTEXTDROP_INPUT_FORMAT` | `auto` | `build-log`, `test-output`, `json`, ... |
| `CONTEXTDROP_ROLES` | `tool` | Add `user` only if you know your traffic |
| `CONTEXTDROP_TIMEOUT_MS` | `1500` | Per-call timeout; failures fail open |
| `CONTEXTDROP_MIN_SAVINGS_PCT` | `5` | Reject negligible reductions |
| `CONTEXTDROP_PRESERVE_PATTERNS` | empty | Comma-separated literal substrings |

Compressed content is never cached by the gateway under its own compression
telemetry row; the existing exact/semantic response cache keys on the compressed
messages, which is the intended behavior.

## Response headers

| Header | Meaning |
| --- | --- |
| `X-ContextDrop-Applied` | `true` when at least one message was replaced |
| `X-ContextDrop-Saved-Bytes` | Sum of bytes removed |
| `X-ContextDrop-Messages` | Number of messages replaced |
| `X-ContextDrop-Tokens-Saved` | Engine-estimated token reduction |
| `X-ContextDrop-Reduction` | Percentage, e.g. `32.3` |

These are exposed through CORS for dashboard clients. Token figures are
engine estimates, not provider billing figures.

## Telemetry

`infra/migrations/003_contextdrop.sql` adds `request_compression`:

- `organization_id`, `request_id` — tenant-scoped identifiers
- `messages_compressed`, `original_bytes`, `compressed_bytes`, `bytes_saved`,
  `tokens_saved`, `strategy`, `fallback`, `created_at`

The dashboard endpoint `GET /api/context` (aliases `/api/dashboard/context` and
`/api/analytics/context`) returns 30-day and all-time summaries, the 50 most
recent passes, engine health, and the active policy. The **Context** page reads
only that endpoint.

## MCP tools

`contextdrop-mcp` is read-only and idempotent:

| Tool | Purpose |
| --- | --- |
| `compress_context` | compress text already in the conversation |
| `compress_context_file` | read one explicit UTF-8 file and compress it |
| `inspect_protection` | show which lines matched evidence rules |
| `list_protection_rules` | list stable rule identifiers |

Recommended agent policy is installed by `scripts/integrate.py`. Key rules:
never claim compression without a tool result or response header, treat
`fallback_used` as "original kept", and do not compress source code or diffs.

## Docker note

`contextdrop-server` refuses non-loopback binds by default. The container sets
`CONTEXTDROP_ALLOW_NON_LOOPBACK=true` and binds `0.0.0.0:8787` **inside** the
private Compose network; only `127.0.0.1:8787` is published to the host. The API
has no authentication — do not publish it more widely.

## Limitations

- Compression is heuristic and rule-based; it does not prove semantic
  equivalence. Protection checks are evidence-preserving, not a guarantee.
- Only `tool` messages are compressed by default. If a harness puts command
  output in `user` messages, set `CONTEXTDROP_ROLES=tool,user` deliberately.
- Provider token counts may differ from ContextDrop's tokenizer. The dashboard
  labels these as estimates.
- A large, deeply repetitive tool result can change how a model interprets the
  log. Start with `conservative` and `CONTEXTDROP_MIN_BYTES=16384` if fidelity
  matters more than savings.
