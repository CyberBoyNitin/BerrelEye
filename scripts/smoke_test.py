#!/usr/bin/env python3
"""End-to-end smoke test for the combined BerrelEye + ContextDrop stack."""

from __future__ import annotations

import argparse
import http.cookiejar
import json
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


def request_json(url: str, data: dict | None = None, headers: dict | None = None, opener=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers or {}, method="POST" if body else "GET")
    fn = opener.open if opener else urllib.request.urlopen
    with fn(req, timeout=30) as resp:
        headers = {key.lower(): value for key, value in resp.headers.items()}
        return resp.status, headers, json.loads(resp.read().decode("utf-8", errors="replace"))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--gateway-url", default="http://127.0.0.1:8080")
    p.add_argument("--contextdrop-url", default="http://127.0.0.1:8787")
    p.add_argument("--api-key", default="sk-berreleye-local-dev")
    args = p.parse_args()

    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))

    try:
        _, _, health = request_json(args.contextdrop_url + "/api/health")
        check("contextdrop health", health.get("status") == "ok", str(health.get("engine_version")))
        _, _, gw = request_json(args.gateway_url + "/health")
        check("gateway health", gw.get("status") == "ok", str(gw))
    except Exception as exc:
        check("health", False, str(exc))
        return report(checks)

    # A tool message with a long repeated run plus protected evidence.
    tool_text = "\n".join([f"Compiling module {i}" for i in range(500)])
    tool_text += "\nerror[E0425]: cannot find value `answer` in this scope\n"
    tool_text += "  --> src/main.rs:12:5\n\n" + "noise\n" * 300
    payload = {
        "model": "auto",
        "messages": [
            {"role": "system", "content": "You are a coding assistant."},
            {"role": "user", "content": "Explain the failure."},
            {"role": "tool", "content": tool_text},
        ],
    }
    try:
        status, headers, body = request_json(
            args.gateway_url + "/v1/chat/completions",
            payload,
            {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + args.api_key,
            },
        )
        check("chat completions", status == 200, f"status={status}")
        check(
            "ContextDrop applied",
            headers.get("x-contextdrop-applied") == "true",
            f"saved={headers.get('x-contextdrop-saved-bytes')} bytes, "
            f"reduction={headers.get('x-contextdrop-reduction')}%",
        )
        check("response shape", bool(body.get("choices")), str(body.get("model")))
    except urllib.error.HTTPError as exc:
        check("chat completions", False, f"{exc.code}: {exc.read()[:300]!r}")
    except Exception as exc:
        check("chat completions", False, str(exc))

    try:
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        _, _, _ = request_json(
            args.gateway_url + "/api/auth/login",
            {"email": "demo@berreleye.dev", "password": "demo1234!"},
            {"Content-Type": "application/json"},
            opener,
        )
        _, _, context = request_json(args.gateway_url + "/api/context", None, None, opener)
        summary = context.get("summary", {})
        check("context endpoint", summary.get("requests", 0) >= 1, str(summary))
        check("engine reachable", context.get("engine", {}).get("reachable") is True)
    except urllib.error.HTTPError as exc:
        check("context endpoint", False, f"{exc.code}: {exc.read()[:300]!r}")
    except Exception as exc:
        check("context endpoint", False, str(exc))

    return report(checks)


def report(checks: list[tuple[str, bool, str]]) -> int:
    width = max(len(name) for name, _, _ in checks) + 2
    failed = 0
    for name, ok, detail in checks:
        if not ok:
            failed += 1
        print(f"[{'ok  ' if ok else 'FAIL'}] {name:<{width}} {detail}")
    print("\nsmoke test passed" if failed == 0 else f"\n{failed} check(s) failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
