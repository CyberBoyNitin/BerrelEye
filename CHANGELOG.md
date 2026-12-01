# Changelog

## Combined stack (unreleased)

- Embedded ContextDrop at `apps/contextdrop`: deterministic core, CLI, stdio
  MCP server, loopback API, and local dashboard. The standalone project keeps
  its own history and license (Apache-2.0).
- Gateway automatically compresses eligible `tool` messages through the
  ContextDrop API before PII detection, caching, routing, and provider calls.
  Fail-open with a circuit breaker; preservation checks are mandatory.
- Added `request_compression` telemetry (`infra/migrations/003_contextdrop.sql`),
  `GET /api/context`, and a Dashboard **Context** page.
- Added `X-ContextDrop-*` response headers exposing measured savings.
- Added a universal harness installer (`scripts/integrate.py`) for OpenCode,
  Codex, Claude Code, Claude Desktop, Cursor, Gemini CLI, and Windsurf, with
  backups, managed instruction blocks, and idempotent updates.
- Added a combined launcher (`scripts/berreleye.py`) with `up`, `down`,
  `status`, `doctor`, and `install`, plus `scripts/smoke_test.py`.
- Bind the gateway to `127.0.0.1` by default (`BIND_ADDR`); Docker Compose sets
  `0.0.0.0` explicitly. ContextDrop supports a container-only non-loopback
  bind flag while remaining loopback-only by default.
- Compose now includes a ContextDrop service with a loopback-only host port.
- `--set-default` in the installer makes BerrelEye the default model for a
  harness (OpenCode `model`/`small_model`, Codex `model_provider`/`model`).
  Gateway passes `stream_options`, `store`, `top_p`, and penalty parameters
  through to OpenAI-compatible providers, and streaming responses now end with
  a `finish_reason` chunk before `[DONE]`.
- Launcher can start the configured OmniRoute upstream (`--with-upstream`) and
  checks upstream health in `doctor`.
