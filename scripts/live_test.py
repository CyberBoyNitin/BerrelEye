#!/usr/bin/env python3
"""Live end-to-end verification of the combined BerrelEye + ContextDrop stack.

Requires the stack to be running (scripts/berreleye.py up --with-web) and the
harness installer to have run at least once.
"""

from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # pragma: no cover
            pass

REPO = Path(__file__).resolve().parent.parent
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'ok  ' if ok else 'FAIL'}] {name:<32} {detail}", flush=True)


def fetch(url: str, method: str = "GET", data=None, headers=None, opener=None, timeout: int = 60):
    body = json.dumps(data).encode() if data is not None else None
    hdrs = dict(headers or {})
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    fn = opener.open if opener else urllib.request.urlopen
    with fn(req, timeout=timeout) as resp:
        raw = resp.read()
        lower = {k.lower(): v for k, v in resp.headers.items()}
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace")) if raw else None
        except ValueError:
            parsed = None
        return resp.status, lower, parsed, raw


def mcp(exe: Path, messages: list[dict]) -> list[dict]:
    payload = "".join(json.dumps(m) + "\n" for m in messages).encode()
    proc = subprocess.run([str(exe)], input=payload, capture_output=True, timeout=60)
    out = []
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        if line.startswith("{"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://127.0.0.1:8080")
    ap.add_argument("--engine", default="http://127.0.0.1:8787")
    ap.add_argument("--web", default="http://localhost:3000")
    ap.add_argument("--key", default="sk-berreleye-local-dev")
    args = ap.parse_args()
    gw, eng = args.gateway.rstrip("/"), args.engine.rstrip("/")
    auth = {"Authorization": "Bearer " + args.key}

    # --- 1. Health and models -------------------------------------------------
    for name, url in [("gateway /health", gw + "/health"), ("gateway /ready", gw + "/ready"), ("engine health", eng + "/api/health")]:
        try:
            status, _, body, _ = fetch(url)
            check(name, status == 200 and bool(body), str(body)[:90])
        except Exception as exc:
            check(name, False, str(exc))

    try:
        _, _, models, _ = fetch(gw + "/v1/models")
        check("models registry", len(models.get("data", [])) >= 5, f"{len(models.get('data', []))} models")
    except Exception as exc:
        check("models registry", False, str(exc))

    # --- 2. Dashboard session and API ---------------------------------------
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    try:
        _, _, me, _ = fetch(gw + "/api/auth/login", "POST", {"email": "demo@berreleye.dev", "password": "demo1234!"}, opener=opener)
        check("dashboard login", bool(me.get("user", {}).get("email")), str(me.get("user", {}).get("email")))
    except Exception as exc:
        check("dashboard login", False, str(exc))

    endpoints = [
        "/api/auth/me", "/api/dashboard/overview", "/api/analytics/models",
        "/api/analytics/providers", "/api/analytics/cache", "/api/context",
        "/api/requests?limit=5", "/api/keys", "/api/providers", "/api/routing",
        "/api/budgets", "/api/audit", "/api/security/events", "/api/dashboard/settings",
    ]
    for ep in endpoints:
        try:
            status, _, body, _ = fetch(gw + ep, opener=opener)
            check("dashboard " + ep, status == 200 and body is not None, f"status={status}")
        except Exception as exc:
            check("dashboard " + ep, False, str(exc))

    # --- 3. Web pages --------------------------------------------------------
    for path in ("/", "/login", "/docs", "/dashboard/context"):
        try:
            status, _, _, raw = fetch(args.web + path, timeout=120)
            check("web " + path, status == 200 and len(raw) > 100, f"status={status}, {len(raw)} bytes")
        except Exception as exc:
            check("web " + path, False, str(exc))

    # --- 4. Compression, streaming, cache, PII --------------------------------
    tool_text = "Compiling module 0\n" + "\n".join(f"Compiling module {i}" for i in range(500))
    tool_text += "\nerror[E0425]: cannot find value `answer` in this scope\n  --> src/main.rs:12:5\n"
    tool_text += "noise\n" * 300
    compressed_payload = {
        "model": "auto",
        "messages": [
            {"role": "system", "content": "You are a coding assistant."},
            {"role": "user", "content": "Explain the failure."},
            {"role": "tool", "content": tool_text},
        ],
    }
    try:
        status, hdrs, body, _ = fetch(gw + "/v1/chat/completions", "POST", compressed_payload, auth)
        check("chat non-stream", status == 200 and bool(body.get("choices")), f"status={status}")
        check("compression header", hdrs.get("x-contextdrop-applied") == "true",
              f"saved={hdrs.get('x-contextdrop-saved-bytes')}B reduction={hdrs.get('x-contextdrop-reduction')}%")
    except Exception as exc:
        check("chat non-stream", False, str(exc))

    try:
        stream_payload = dict(compressed_payload, stream=True)
        req = urllib.request.Request(gw + "/v1/chat/completions", data=json.dumps(stream_payload).encode(),
                                     headers={**auth, "Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            sheaders = {k.lower(): v for k, v in resp.headers.items()}
            sse = resp.read().decode("utf-8", errors="replace")
        check("chat streaming", sse.count("data:") >= 2 and "[DONE]" in sse, f"{sse.count('data:')} chunks")
        check("stream compression", sheaders.get("x-contextdrop-applied") == "true",
              f"saved={sheaders.get('x-contextdrop-saved-bytes')}B")
    except Exception as exc:
        check("chat streaming", False, str(exc))

    cache_payload = {"model": "mock-cheap", "messages": [{"role": "user", "content": "cache live test 42"}]}
    try:
        before, _, c0, _ = fetch(gw + "/api/analytics/cache", opener=opener)
        for _ in range(2):
            fetch(gw + "/v1/chat/completions", "POST", cache_payload, auth)
        _, _, c1, _ = fetch(gw + "/api/analytics/cache", opener=opener)
        check("exact cache hit", c1.get("hits", 0) > c0.get("hits", 0),
              f"hits {c0.get('hits')} -> {c1.get('hits')}")
    except Exception as exc:
        check("exact cache hit", False, str(exc))

    try:
        pii_payload = {"model": "mock-cheap", "messages": [
            {"role": "user", "content": "Contact alice@example.com; password: hunter2secret"}]}
        fetch(gw + "/v1/chat/completions", "POST", pii_payload, {**auth, "X-AI-Cache": "no-store"})
        _, _, sec, _ = fetch(gw + "/api/security/events", opener=opener)
        counts = sec.get("counts_24h", {})
        check("PII detection", counts.get("PII_DETECTED", 0) > 0, str(counts))
    except Exception as exc:
        check("PII detection", False, str(exc))

    try:
        _, _, ctx, _ = fetch(gw + "/api/context", opener=opener)
        s = ctx.get("summary", {})
        check("context telemetry", s.get("requests", 0) >= 1,
              f"{s.get('requests')} requests, {s.get('bytes_saved')}B saved, {s.get('reduction_percent', 0):.1f}%")
        check("engine reachable", ctx.get("engine", {}).get("reachable") is True)
        check("recent passes", len(ctx.get("recent", [])) > 0, f"{len(ctx.get('recent', []))} rows")
    except Exception as exc:
        check("context telemetry", False, str(exc))

    # --- 5. ContextDrop API ---------------------------------------------------
    try:
        _, _, rules, _ = fetch(eng + "/api/rules")
        check("engine rules", len(rules.get("rules", [])) >= 5, f"{len(rules.get('rules', []))} rules")
    except Exception as exc:
        check("engine rules", False, str(exc))

    try:
        _, _, fixtures, _ = fetch(eng + "/api/fixtures")
        check("engine fixtures", len(fixtures) > 0, f"{len(fixtures)} fixtures")
        _, _, detail, _ = fetch(eng + "/api/fixtures/" + fixtures[0]["id"])
        text = detail["content"]
        _, _, compressed, _ = fetch(eng + "/api/compress", "POST", {"text": text, "strategy": "balanced", "input_format": "auto"})
        check("engine compress", compressed.get("metrics", {}).get("original_bytes", 0) > 0,
              f"{compressed.get('metrics', {}).get('original_bytes')} -> {compressed.get('metrics', {}).get('output_bytes')} bytes")
        check("engine preservation", compressed.get("preservation", {}).get("passed") is True)
        _, _, benchmark, _ = fetch(eng + "/api/benchmark", "POST", {"text": text, "name": "live-test"})
        check("engine benchmark", bool(benchmark), str(benchmark.get("strategy", ""))[:40])
        _, _, inspected, _ = fetch(eng + "/api/inspect", "POST", {"text": text})
        check("engine inspect", "counts" in inspected or "matches" in inspected, str(list(inspected)[:5]))
    except Exception as exc:
        check("engine API", False, str(exc))

    # --- 6. MCP stdio tools ---------------------------------------------------
    exe = REPO / "apps" / "contextdrop" / "target" / "release" / ("contextdrop-mcp.exe" if os.name == "nt" else "contextdrop-mcp")
    logfile = REPO / ".run" / "live-test-tool.log"
    logfile.parent.mkdir(exist_ok=True)
    logfile.write_text("Starting build\n" + "Compiling\n" * 800 + "error[E0425]: undefined name\n", encoding="utf-8")
    base = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "live-test", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
    ]
    try:
        listing = mcp(exe, base + [{"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}])
        tools = next((m["result"]["tools"] for m in listing if m.get("id") == 2), [])
        check("MCP tools/list", len(tools) == 4, ", ".join(t["name"] for t in tools))
    except Exception as exc:
        check("MCP tools/list", False, str(exc))

    tool_calls = [
        ("compress_context", {"text": "Compiling\n" * 500 + "error: boom", "strategy": "balanced"}),
        ("compress_context_file", {"path": str(logfile)}),
        ("inspect_protection", {"text": "error: boom", "preserve_patterns": ["boom"]}),
        ("list_protection_rules", {}),
    ]
    for i, (name, arguments) in enumerate(tool_calls, start=10):
        try:
            responses = mcp(exe, base + [{"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                          "params": {"name": name, "arguments": arguments}}])
            result = next((m.get("result", {}) for m in responses if m.get("id") == i), {})
            text = " ".join(b.get("text", "") for b in result.get("content", []))
            check("MCP " + name, not result.get("isError") and len(text) > 0, f"{len(text)} chars")
        except Exception as exc:
            check("MCP " + name, False, str(exc))

    # --- 7. Harness wiring + idempotency -------------------------------------
    home = Path.home()
    config_paths = {
        "opencode": home / ".config" / "opencode" / "opencode.jsonc",
        "codex": home / ".codex" / "config.toml",
        "claude-code": home / ".claude.json",
        "gemini": home / ".gemini" / "settings.json",
    }
    before = {}
    for name, path in config_paths.items():
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            before[name] = hashlib.sha256(text.encode()).hexdigest()
            needs_provider = name in ("opencode", "codex")
            ok = "contextdrop" in text and (not needs_provider or "berreleye" in text)
            check("harness " + name, ok, str(path))
        except Exception as exc:
            check("harness " + name, False, str(exc))
    check("MCP path exists", exe.exists(), str(exe))

    try:
        rerun = subprocess.run([sys.executable, str(REPO / "scripts" / "integrate.py"),
                                "--harness", "auto", "--api-key", args.key],
                               capture_output=True, text=True, timeout=120)
        same = all(
            hashlib.sha256(p.read_text(encoding="utf-8-sig", errors="replace").encode()).hexdigest() == h
            for name, p in config_paths.items() if (h := before.get(name))
        )
        check("installer idempotent", rerun.returncode == 0 and same, f"exit={rerun.returncode}, unchanged={same}")
    except Exception as exc:
        check("installer idempotent", False, str(exc))

    # --- 8. Compose config ----------------------------------------------------
    try:
        result = subprocess.run(["docker", "compose", "config", "-q"], cwd=str(REPO), capture_output=True, text=True, timeout=120)
        check("docker compose config", result.returncode == 0, (result.stderr or "valid").strip()[:120])
    except Exception as exc:
        check("docker compose config", False, str(exc))

    # --- 9. Fail-open with engine stopped -------------------------------------
    pid_file = REPO / ".run" / "contextdrop.pid"
    try:
        pid = int(pid_file.read_text(encoding="ascii").strip())
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        payload = {"model": "mock-cheap", "messages": [{"role": "tool", "content": "noise\n" * 1200 + "error: boom"}]}
        status, hdrs, body, _ = fetch(gw + "/v1/chat/completions", "POST", payload, {**auth, "X-AI-Cache": "no-store"})
        check("fail-open response", status == 200 and bool(body.get("choices")), f"status={status}")
        check("fail-open no header", hdrs.get("x-contextdrop-applied") is None, str(hdrs.get("x-contextdrop-applied")))
    except Exception as exc:
        check("fail-open response", False, str(exc))
    finally:
        try:
            subprocess.run([sys.executable, str(REPO / "scripts" / "berreleye.py"), "up"], capture_output=True, timeout=120)
            restarted = fetch(gw + "/api/context", opener=opener)[2]
            check("engine restarted", restarted["engine"]["reachable"] is True, str(restarted["engine"].get("status")))
        except Exception as exc:
            check("engine restarted", False, str(exc))

    # --- Summary --------------------------------------------------------------
    failed = [name for name, ok, _ in CHECKS if not ok]
    print("\n" + "=" * 64)
    print(f"live checks: {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("failed: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
