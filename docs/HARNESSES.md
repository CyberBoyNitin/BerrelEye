# Harness integration

One installer configures everything it can, and prints manual steps for the
rest. It is idempotent: named entries are replaced, managed Markdown blocks are
rewritten, and every changed file gets a timestamped `.bak-*` copy.

```powershell
# Detect installed harnesses and configure them
python scripts/integrate.py --harness auto --api-key sk-berreleye-local-dev

# Configure every supported harness (creates missing config dirs)
python scripts/integrate.py --harness all --dry-run

# Machine-readable result
python scripts/integrate.py --harness auto --json
```

Options:

| Flag | Default | Purpose |
| --- | --- | --- |
| `--harness` | `auto` | `auto`, `all`, or comma-separated names |
| `--gateway-url` | `http://127.0.0.1:8080` | OpenAI-compatible base URL |
| `--api-key` | `$BERRELEYE_API_KEY` | Gateway key for provider entries |
| `--model` | `kc/openrouter/free` | Default gateway model id |
| `--set-default` | off | Make BerrelEye the default model (every prompt) |
| `--mcp-command` | auto-detected | Explicit path to `contextdrop-mcp` |
| `--contextdrop-url` | `http://127.0.0.1:8787` | Recorded in installer state |
| `--no-instructions` | off | Skip agent policy files |
| `--dry-run` | off | Print actions without writing |
| `--json` | off | JSON report on stdout |

State is written to `~/.config/berreleye/integration.json`. It records URLs,
the MCP command, which harnesses were configured, and whether an API key was
provided. It never stores the key itself.

## Supported harnesses

| Name | Provider entry | MCP entry | Policy file |
| --- | --- | --- | --- |
| `opencode` | `provider.berreleye` in `opencode.jsonc` | `mcp.servers.contextdrop` | `~/.config/opencode/AGENTS.md` |
| `codex` | `[model_providers.berreleye]` | `[mcp_servers.contextdrop]` | `~/.codex/AGENTS.md` |
| `claude-code` | — | `~/.claude.json` → `mcpServers` | `~/.claude/CLAUDE.md` |
| `claude-desktop` | — | `claude_desktop_config.json` | server instructions |
| `cursor` | manual | `~/.cursor/mcp.json` | `~/.cursor/rules/berreleye-contextdrop.mdc` |
| `gemini` | — | `~/.gemini/settings.json` | `~/.gemini/GEMINI.md` |
| `windsurf` | manual | `~/.codeium/windsurf/mcp_config.json` | see note |

### OpenCode

The provider uses `@ai-sdk/openai-compatible` with
`baseURL = <gateway>/v1` and models `auto`, `auto/best-free`, `auto/coding`,
`auto/cheap`. Existing providers and MCP servers are preserved. To make it the
default, add `"model": "omniroute/auto/coding:free"`-style selection pointing at
the new provider, or choose it in the model picker.

Add `--set-default` to set `"model": "berreleye/kc/openrouter/free"` (and the
same `small_model`), so every prompt and token passes through BerrelEye. Use
`--model <id>` to choose another registered gateway model. The chosen model is
forwarded to the OpenAI-compatible upstream in `OPENAI_COMPAT_BASE_URL`; if
that points at OmniRoute, OmniRoute must be running.

With Code Mode enabled, tool names are `tools.contextdrop.*`; otherwise
`contextdrop_*`. `opencode mcp list` should report `contextdrop connected`.

### Codex

The installer appends two TOML tables:

```toml
[model_providers.berreleye]
name = "BerrelEye + ContextDrop"
base_url = "http://127.0.0.1:8080/v1"
env_key = "BERRELEYE_API_KEY"
requires_openai_auth = false
wire_api = "chat"

[mcp_servers.contextdrop]
command = "C:\\...\\contextdrop-mcp.exe"
args = []
```

Set `model_provider = "berreleye"` in `~/.codex/config.toml` and export
`BERRELEYE_API_KEY`. Use `wire_api = "chat"` because the gateway implements
`/v1/chat/completions`, not the Responses API.

### Cursor

MCP is written to `~/.cursor/mcp.json`. For model traffic, open
**Settings → Models**, add an OpenAI-compatible provider with base URL
`http://127.0.0.1:8080/v1`, the gateway key, and model `auto`. Cursor keeps
provider credentials in its own store, so the installer cannot set them
reliably from a script.

### Claude Code / Claude Desktop / Gemini CLI

These clients use Anthropic Messages or Gemini APIs, not OpenAI
`/v1/chat/completions`. The installer gives them ContextDrop MCP and the usage
policy, but does not redirect their model traffic. Keep their native provider
until BerrelEye gains a matching ingress. The policy file explains that
automatic compression only applies when traffic goes through `/v1`.

### Windsurf

MCP is written to `~/.codeium/windsurf/mcp_config.json`. Configure Windsurf's
OpenAI-compatible base URL to `http://127.0.0.1:8080/v1` in its model settings.

## Verifying

```powershell
python scripts/berreleye.py doctor
python scripts/integrate.py --harness auto --json
```

A healthy setup shows:

- `gateway health` and `contextdrop health` = ok
- `contextdrop-server`, `contextdrop-mcp`, `berreleye-gateway` binaries present
- `harness install` lists the configured harnesses

Then restart the harness and check its MCP status view. In OpenCode, run
`opencode mcp list`; in Codex, `codex mcp list` or `/mcp`.

## Troubleshooting

- **MCP binary not found** — build it with `make contextdrop`, install the
  official ContextDrop release, or pass `--mcp-command /absolute/path`.
- **OpenCode config comments disappeared** — the installer normalizes JSONC to
  JSON to merge entries safely. A timestamped backup sits next to the file.
- **Provider ignored** — set the harness's default provider/model explicitly;
  adding a provider does not change the current selection.
- **Tools not visible** — restart the harness. Code Mode changes tool names.
- **Need to undo** — restore the matching `.bak-*` file and delete the managed
  block from the Markdown policy file (or leave it; it is harmless).
