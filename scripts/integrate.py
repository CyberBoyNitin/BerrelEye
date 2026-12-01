#!/usr/bin/env python3
"""Install the BerrelEye + ContextDrop integration into local agent harnesses.

The installer is idempotent. It backs up every file it changes and only
touches its own named entries or managed Markdown blocks.

Examples:
  python scripts/integrate.py --harness auto
  python scripts/integrate.py --harness opencode,codex --api-key sk-...
  python scripts/integrate.py --harness all --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # pragma: no cover - old consoles
            pass

HOME = Path.home()
IS_WINDOWS = os.name == "nt"
REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_NAME = "contextdrop"
PROVIDER_NAME = "berreleye"
STATE_DIR = HOME / ".config" / "berreleye"
STATE_FILE = STATE_DIR / "integration.json"

MARKER_START = "<!-- berreleye-contextdrop:start -->"
MARKER_END = "<!-- berreleye-contextdrop:end -->"

INSTRUCTIONS = """## Context and cost policy (BerrelEye + ContextDrop)

This machine has two complementary tools:

- **BerrelEye** is an OpenAI-compatible cost gateway. When this harness routes
  model traffic through its `/v1` endpoint, large tool output is compressed
  automatically by ContextDrop before forwarding.
- **ContextDrop** is also installed as an MCP server, so you can compress a log
  file explicitly before reading it into context.

Use ContextDrop explicitly when:

- a build, test, CI, or runtime log file is large: call
  `compress_context_file` with its path before reading the raw file;
- output is already in the conversation: call `compress_context`;
- you need to know which lines are protected: call `inspect_protection`.

Rules:

- Never claim a compression happened unless a tool reported it or the response
  carried `X-ContextDrop-Applied: true`.
- If `fallback_used` is true, the original text was kept. Do not assume a
  reduction.
- Do not compress source code, configuration, documentation, or diffs.
- Report the real numbers returned by the tool. Never estimate savings.
"""


# ---------------------------------------------------------------------------
# File helpers
# ---------------------------------------------------------------------------


def backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = path.with_name(f"{path.name}.bak-{stamp}")
    shutil.copy2(path, dest)
    return dest


def atomic_write(path: Path, text: str, dry_run: bool) -> None:
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escape = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_string:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    cleaned = "".join(out)
    # Trailing commas before a closing brace/bracket.
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def read_jsonc(path: Path) -> tuple[dict[str, Any], bool]:
    raw = path.read_text(encoding="utf-8-sig")
    had_comments = "//" in raw or "/*" in raw
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError:
        doc = json.loads(strip_jsonc(raw))
    if not isinstance(doc, dict):
        raise ValueError(f"{path} does not contain a JSON object")
    return doc, had_comments


def write_jsonc(path: Path, doc: dict[str, Any], had_comments: bool, dry_run: bool) -> Path | None:
    saved = backup(path) if not dry_run else None
    body = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    if had_comments:
        body = (
            "// Normalized by the BerrelEye integration installer. "
            "A timestamped backup was saved next to this file.\n" + body
        )
    atomic_write(path, body, dry_run)
    return saved


def upsert_block(path: Path, body: str, dry_run: bool) -> Path | None:
    existing = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    block = f"{MARKER_START}\n{body.strip()}\n{MARKER_END}"
    pattern = re.compile(re.escape(MARKER_START) + r".*?" + re.escape(MARKER_END), re.S)
    if pattern.search(existing):
        text = pattern.sub(lambda _: block, existing)
    elif existing.strip():
        text = existing.rstrip() + "\n\n" + block + "\n"
    else:
        text = block + "\n"
    saved = backup(path) if not dry_run else None
    atomic_write(path, text, dry_run)
    return saved


def toml_string(value: str) -> str:
    return json.dumps(value)


def set_toml_value(text: str, key: str, value: str) -> str:
    line = f"{key} = {toml_string(value)}"
    pattern = re.compile(rf"(?m)^{re.escape(key)}\s*=.*$")
    if pattern.search(text):
        return pattern.sub(lambda _: line, text)
    return text.rstrip() + "\n" + line + "\n"


def upsert_toml_table(text: str, header: str, body: str) -> str:
    """Replace an existing [header] table, preserving every other table."""
    pattern = re.compile(
        r"(?ms)^\[" + re.escape(header) + r"\]\s*\n(?:^(?!\[).*(?:\n|$))*"
    )
    block = f"[{header}]\n{body.strip()}\n"
    if pattern.search(text):
        return pattern.sub(lambda _: block, text)
    return text.rstrip() + "\n\n" + block


# ---------------------------------------------------------------------------
# Paths and detection
# ---------------------------------------------------------------------------


def opencode_config() -> Path:
    for name in ("opencode.jsonc", "opencode.json"):
        p = HOME / ".config" / "opencode" / name
        if p.exists():
            return p
    return HOME / ".config" / "opencode" / "opencode.jsonc"


def claude_desktop_config() -> Path:
    if IS_WINDOWS:
        base = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))
        return base / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return HOME / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return HOME / ".config" / "Claude" / "claude_desktop_config.json"


HARNESS_PATHS: dict[str, dict[str, Path]] = {
    "opencode": {
        "config": opencode_config(),
        "instructions": HOME / ".config" / "opencode" / "AGENTS.md",
    },
    "codex": {
        "config": HOME / ".codex" / "config.toml",
        "instructions": HOME / ".codex" / "AGENTS.md",
    },
    "claude-code": {
        "config": HOME / ".claude.json",
        "instructions": HOME / ".claude" / "CLAUDE.md",
    },
    "claude-desktop": {"config": claude_desktop_config()},
    "cursor": {
        "config": HOME / ".cursor" / "mcp.json",
        "rules": HOME / ".cursor" / "rules" / "berreleye-contextdrop.mdc",
    },
    "gemini": {
        "config": HOME / ".gemini" / "settings.json",
        "instructions": HOME / ".gemini" / "GEMINI.md",
    },
    "windsurf": {"config": HOME / ".codeium" / "windsurf" / "mcp_config.json"},
}


def detect(harness: str) -> bool:
    if harness == "opencode":
        return (HOME / ".config" / "opencode").exists()
    if harness == "codex":
        return (HOME / ".codex").exists()
    if harness == "claude-code":
        return (HOME / ".claude.json").exists() or (HOME / ".claude").exists()
    if harness == "claude-desktop":
        return HARNESS_PATHS[harness]["config"].exists() or HARNESS_PATHS[harness]["config"].parent.exists()
    if harness == "cursor":
        return (HOME / ".cursor").exists()
    if harness == "gemini":
        return (HOME / ".gemini").exists()
    if harness == "windsurf":
        return (HOME / ".codeium").exists()
    return False


def resolve_mcp_command(explicit: str | None) -> tuple[str, bool]:
    if explicit:
        return explicit, Path(explicit).exists()
    candidates = [
        REPO_ROOT / "apps" / "contextdrop" / "target" / "release" / ("contextdrop-mcp.exe" if IS_WINDOWS else "contextdrop-mcp"),
        REPO_ROOT / "apps" / "contextdrop" / "target" / "debug" / ("contextdrop-mcp.exe" if IS_WINDOWS else "contextdrop-mcp"),
    ]
    if IS_WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local")) / "ContextDrop" / "bin" / "contextdrop-mcp.exe"
        candidates.append(local)
    else:
        candidates.append(HOME / ".local" / "bin" / "contextdrop-mcp")
    for p in candidates:
        if p.exists():
            return str(p), True
    found = shutil.which("contextdrop-mcp")
    if found:
        return found, True
    return "contextdrop-mcp", False


# ---------------------------------------------------------------------------
# Harness adapters
# ---------------------------------------------------------------------------


def install_opencode(args: argparse.Namespace, mcp: str) -> list[str]:
    path = HARNESS_PATHS["opencode"]["config"]
    actions: list[str] = []
    doc, had_comments = read_jsonc(path) if path.exists() else ({}, False)

    provider = doc.setdefault("provider", {}).setdefault(PROVIDER_NAME, {})
    provider["npm"] = provider.get("npm") or "@ai-sdk/openai-compatible"
    provider["name"] = "BerrelEye + ContextDrop"
    base_url = args.gateway_url.rstrip("/") + "/v1"
    # OpenCode accepts baseURL at the provider level (as in its own configs)
    # and AI SDK accepts it in options; set both so either schema works.
    provider["baseURL"] = base_url
    options = provider.setdefault("options", {})
    options["baseURL"] = base_url
    options["apiKey"] = args.api_key or "YOUR_BERRELEYE_KEY"
    models = provider.setdefault("models", {})
    for model, label in {
        "kc/openrouter/free": "Free OpenRouter model (all prompts)",
        "openrouter/openrouter/free": "Free OpenRouter model (alternate)",
        "auto/coding:free": "Coding, free models (all prompts)",
        "auto": "Auto (cost-optimized)",
        "auto/best-free": "Auto / best free",
        "auto/coding": "Auto / coding",
        "auto/cheap": "Auto / cheapest",
    }.items():
        models.setdefault(model, {"name": label})
    if args.set_default:
        doc["model"] = f"{PROVIDER_NAME}/{args.model}"
        doc["small_model"] = f"{PROVIDER_NAME}/{args.model}"

    servers = doc.setdefault("mcp", {}).setdefault("servers", {})
    entry = servers.setdefault(MCP_NAME, {})
    entry["type"] = "local"
    entry["command"] = [mcp]

    saved = write_jsonc(path, doc, had_comments, args.dry_run)
    actions.append(f"provider {PROVIDER_NAME} -> {options['baseURL']}")
    actions.append(f"mcp {MCP_NAME} -> {mcp}")
    actions.append(f"config {path}")
    if saved:
        actions.append(f"backup {saved}")
    if not args.no_instructions:
        inst = HARNESS_PATHS["opencode"]["instructions"]
        saved = upsert_block(inst, INSTRUCTIONS, args.dry_run)
        actions.append(f"instructions {inst}")
        if saved:
            actions.append(f"backup {saved}")
    return actions


def install_codex(args: argparse.Namespace, mcp: str) -> list[str]:
    path = HARNESS_PATHS["codex"]["config"]
    actions: list[str] = []
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    text = upsert_toml_table(
        text,
        f"model_providers.{PROVIDER_NAME}",
        "\n".join(
            [
                f"name = {toml_string('BerrelEye + ContextDrop')}",
                f"base_url = {toml_string(args.gateway_url.rstrip('/') + '/v1')}",
                f"env_key = {toml_string('BERRELEYE_API_KEY')}",
                "requires_openai_auth = false",
                f"wire_api = {toml_string('chat')}",
            ]
        ),
    )
    text = upsert_toml_table(
        text,
        f"mcp_servers.{MCP_NAME}",
        "\n".join([f"command = {toml_string(mcp)}", "args = []"]),
    )
    if args.set_default:
        text = set_toml_value(text, "model_provider", PROVIDER_NAME)
        text = set_toml_value(text, "model", args.model)
    saved = backup(path) if not args.dry_run else None
    atomic_write(path, text, args.dry_run)
    actions.append(f"provider {PROVIDER_NAME} -> {args.gateway_url.rstrip('/')}/v1")
    actions.append(f"mcp {MCP_NAME} -> {mcp}")
    actions.append(f"config {path}")
    if saved:
        actions.append(f"backup {saved}")
    if not args.no_instructions:
        inst = HARNESS_PATHS["codex"]["instructions"]
        saved = upsert_block(inst, INSTRUCTIONS, args.dry_run)
        actions.append(f"instructions {inst}")
        if saved:
            actions.append(f"backup {saved}")
    if args.set_default:
        actions.append(f"default: model_provider=berreleye, model={args.model}")
    else:
        actions.append("set model_provider = \"berreleye\" in config.toml to make it the default")
    actions.append("export BERRELEYE_API_KEY to your gateway key")
    return actions


def install_json_mcp(harness: str, args: argparse.Namespace, mcp: str) -> list[str]:
    path = HARNESS_PATHS[harness]["config"]
    actions: list[str] = []
    doc, had_comments = read_jsonc(path) if path.exists() else ({}, False)
    servers = doc.setdefault("mcpServers", {})
    servers[MCP_NAME] = {"command": mcp, "args": []}
    saved = write_jsonc(path, doc, had_comments, args.dry_run)
    actions.append(f"mcp {MCP_NAME} -> {mcp}")
    actions.append(f"config {path}")
    if saved:
        actions.append(f"backup {saved}")

    if harness == "cursor" and not args.no_instructions:
        rules = HARNESS_PATHS["cursor"]["rules"]
        body = (
            "---\n"
            "description: BerrelEye + ContextDrop context policy\n"
            "alwaysApply: true\n"
            "---\n\n" + INSTRUCTIONS.strip() + "\n"
        )
        saved = backup(rules) if not args.dry_run else None
        atomic_write(rules, body, args.dry_run)
        actions.append(f"rules {rules}")
        if saved:
            actions.append(f"backup {saved}")
    elif harness in ("claude-code", "gemini") and not args.no_instructions:
        inst = HARNESS_PATHS[harness]["instructions"]
        saved = upsert_block(inst, INSTRUCTIONS, args.dry_run)
        actions.append(f"instructions {inst}")
        if saved:
            actions.append(f"backup {saved}")
    return actions


PROVIDER_NOTES = {
    "claude-code": "Claude Code speaks the Anthropic Messages API; BerrelEye currently exposes OpenAI-compatible /v1/chat/completions. ContextDrop MCP is installed, but keep Claude's native provider until an Anthropic-compatible ingress lands.",
    "claude-desktop": "Claude Desktop uses Anthropic models. ContextDrop MCP is installed; BerrelEye cannot replace its provider.",
    "cursor": "Set Cursor -> Settings -> Models -> OpenAI API Key and Override Base URL to the BerrelEye gateway, then use model 'auto'. MCP is installed automatically.",
    "gemini": "Gemini CLI uses the Gemini API. ContextDrop MCP is installed; BerrelEye cannot replace its provider.",
    "windsurf": "Set Windsurf's OpenAI-compatible base URL to the BerrelEye gateway in its model settings. MCP is installed automatically.",
}


INSTALLERS: dict[str, Callable[[argparse.Namespace, str], list[str]]] = {
    "opencode": install_opencode,
    "codex": install_codex,
    "claude-code": lambda a, m: install_json_mcp("claude-code", a, m),
    "claude-desktop": lambda a, m: install_json_mcp("claude-desktop", a, m),
    "cursor": lambda a, m: install_json_mcp("cursor", a, m),
    "gemini": lambda a, m: install_json_mcp("gemini", a, m),
    "windsurf": lambda a, m: install_json_mcp("windsurf", a, m),
}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Install BerrelEye + ContextDrop into local agent harnesses.")
    parser.add_argument(
        "--harness",
        default="auto",
        help="auto, all, or a comma-separated list: opencode,codex,claude-code,claude-desktop,cursor,gemini,windsurf",
    )
    parser.add_argument("--gateway-url", default="http://127.0.0.1:8080")
    parser.add_argument("--contextdrop-url", default="http://127.0.0.1:8787")
    parser.add_argument("--api-key", default=os.environ.get("BERRELEYE_API_KEY", ""))
    parser.add_argument("--model", default="kc/openrouter/free", help="default gateway model id")
    parser.add_argument("--mcp-command", default=None)
    parser.add_argument("--no-instructions", action="store_true")
    parser.add_argument(
        "--set-default",
        action="store_true",
        help="make BerrelEye the default model for this harness (all prompts/tokens)",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    selected = [h.strip() for h in args.harness.split(",") if h.strip()]
    if selected == ["auto"]:
        selected = [h for h in HARNESS_PATHS if detect(h)]
    elif selected == ["all"]:
        selected = list(HARNESS_PATHS)

    unknown = [h for h in selected if h not in HARNESS_PATHS]
    if unknown:
        print(f"Unknown harness(es): {', '.join(unknown)}", file=sys.stderr)
        print(f"Supported: {', '.join(HARNESS_PATHS)}", file=sys.stderr)
        return 2
    if not selected:
        print("No supported harness detected. Use --harness all or name one explicitly.", file=sys.stderr)
        return 1

    mcp, mcp_found = resolve_mcp_command(args.mcp_command)
    if not mcp_found:
        print(f"warning: ContextDrop MCP binary not found; writing '{mcp}'. Install it or pass --mcp-command.", file=sys.stderr)

    report: dict[str, Any] = {
        "gateway_url": args.gateway_url.rstrip("/"),
        "contextdrop_url": args.contextdrop_url.rstrip("/"),
        "mcp_command": mcp,
        "mcp_found": mcp_found,
        "dry_run": args.dry_run,
        "harnesses": {},
    }
    failures = 0
    for harness in selected:
        try:
            actions = INSTALLERS[harness](args, mcp)
            note = PROVIDER_NOTES.get(harness)
            report["harnesses"][harness] = {"ok": True, "actions": actions, "note": note}
        except Exception as exc:  # noqa: BLE001 - report per-harness and continue
            failures += 1
            report["harnesses"][harness] = {"ok": False, "error": str(exc)}

    if not args.dry_run:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        state = {
            "gateway_url": report["gateway_url"],
            "contextdrop_url": report["contextdrop_url"],
            "mcp_command": mcp,
            "api_key_configured": bool(args.api_key),
            "harnesses": {h: v["ok"] for h, v in report["harnesses"].items()},
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        mode = "DRY RUN" if args.dry_run else "INSTALLED"
        print(f"{mode}: {', '.join(selected)}")
        print(f"  gateway:     {report['gateway_url']}")
        print(f"  contextdrop: {report['contextdrop_url']}")
        print(f"  mcp:         {mcp}{'' if mcp_found else ' (not found)'}")
        for harness, result in report["harnesses"].items():
            print(f"\n{harness}: {'ok' if result['ok'] else 'FAILED'}")
            for action in result.get("actions", []):
                print(f"  - {action}")
            if result.get("error"):
                print(f"  ! {result['error']}")
            if result.get("note"):
                print(f"  note: {result['note']}")
        if not args.api_key and any(h in selected for h in ("opencode", "codex")):
            print("\nSet a real gateway key: rerun with --api-key or export BERRELEYE_API_KEY.")
        print("\nRestart the harness(es) after installation.")

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
