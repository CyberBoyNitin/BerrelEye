#!/usr/bin/env python3
"""Combined BerrelEye + ContextDrop launcher.

Commands:
  up       build if needed, start ContextDrop and the gateway
  down     stop processes started by this launcher
  status   show process and health state
  doctor   check toolchain, binaries, ports, and harness wiring
  install  run the harness installer with the remaining arguments
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # pragma: no cover
            pass

IS_WINDOWS = os.name == "nt"
REPO_ROOT = Path(__file__).resolve().parent.parent
RUN_DIR = REPO_ROOT / ".run"
BIN_DIR = REPO_ROOT / "bin"
STATE_FILE = Path.home() / ".config" / "berreleye" / "integration.json"
DEV_KEY = "sk-berreleye-local-dev"
EXE = ".exe" if IS_WINDOWS else ""


def exe(name: str) -> str:
    return name + EXE


def log(message: str) -> None:
    print(message, flush=True)


def load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def http_json(url: str, timeout: float = 1.2) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def http_json_auth(url: str, token: str, timeout: float = 2.0) -> dict | None:
    headers = {"Authorization": "Bearer " + token} if token else {}
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def wait_health(url: str, seconds: float) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if http_json(url) is not None:
            return True
        time.sleep(0.35)
    return False


def pid_path(name: str) -> Path:
    return RUN_DIR / f"{name}.pid"


def read_pid(name: str) -> int | None:
    path = pid_path(name)
    try:
        return int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if IS_WINDOWS:
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return str(pid) in result.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop_pid(name: str) -> bool:
    pid = read_pid(name)
    if pid is None:
        return False
    if not pid_alive(pid):
        pid_path(name).unlink(missing_ok=True)
        return False
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.time() + 5
        while time.time() < deadline and pid_alive(pid):
            time.sleep(0.15)
        if pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    pid_path(name).unlink(missing_ok=True)
    return True


def run_checked(cmd: list[str], cwd: Path) -> None:
    log(f"$ {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=str(cwd))
    if result.returncode != 0:
        raise SystemExit(f"command failed with exit code {result.returncode}")


def build_contextdrop(force: bool = False) -> Path:
    target = REPO_ROOT / "apps" / "contextdrop" / "target" / "release" / exe("contextdrop-server")
    mcp = REPO_ROOT / "apps" / "contextdrop" / "target" / "release" / exe("contextdrop-mcp")
    if target.exists() and mcp.exists() and not force:
        return target
    if not shutil.which("cargo"):
        raise SystemExit("cargo not found; install Rust or use Docker Compose")
    run_checked(
        ["cargo", "build", "--release", "-p", "contextdrop-server", "-p", "contextdrop-mcp"],
        REPO_ROOT / "apps" / "contextdrop",
    )
    if not target.exists():
        raise SystemExit(f"expected binary not found after build: {target}")
    return target


def build_gateway(force: bool = False) -> Path:
    target = BIN_DIR / exe("berreleye-gateway")
    if target.exists() and not force:
        return target
    if not shutil.which("go"):
        raise SystemExit("go not found; install Go 1.22+ or use Docker Compose")
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    run_checked(["go", "build", "-o", str(target), "./cmd/server"], REPO_ROOT / "apps" / "gateway")
    return target


def start(name: str, cmd: list[str], cwd: Path, env: dict[str, str]) -> int:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    log_path = RUN_DIR / f"{name}.log"
    log_file = open(log_path, "ab")
    log_file.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n".encode())
    log_file.flush()
    kwargs: dict = {
        "cwd": str(cwd),
        "env": env,
        "stdout": log_file,
        "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
    }
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    log_file.close()
    pid_path(name).write_text(str(proc.pid), encoding="ascii")
    log(f"started {name} (pid {proc.pid}) -> {log_path}")
    return proc.pid


def env_for_gateway(port: int, cd_port: int) -> dict[str, str]:
    env = os.environ.copy()
    env.update(load_dotenv(REPO_ROOT / ".env"))
    env.update(
        {
            "BIND_ADDR": "127.0.0.1",
            "PORT": str(port),
            "CONTEXTDROP_ENABLED": env.get("CONTEXTDROP_ENABLED", "true"),
            "CONTEXTDROP_URL": f"http://127.0.0.1:{cd_port}",
            "STORE": env.get("STORE", "memory"),
            "SEED_DEMO": env.get("SEED_DEMO", "true"),
        }
    )
    if env.get("SEED_DEMO", "").lower() in ("1", "true", "yes", "on") and not env.get("BERRELEYE_DEV_KEY"):
        env["BERRELEYE_DEV_KEY"] = DEV_KEY
    # Keep the OmniRoute secret in the process environment instead of .env.
    compat_url = env.get("OPENAI_COMPAT_BASE_URL", "")
    if compat_url and not env.get("OPENAI_COMPAT_API_KEY"):
        if ":20128" in compat_url and os.environ.get("OMNIROUTE_API_KEY"):
            env["OPENAI_COMPAT_API_KEY"] = os.environ["OMNIROUTE_API_KEY"]
    return env


def cmd_up(args: argparse.Namespace) -> int:
    cd_bin = build_contextdrop(force=args.build) if args.build else (
        REPO_ROOT / "apps" / "contextdrop" / "target" / "release" / exe("contextdrop-server")
    )
    if not cd_bin.exists():
        cd_bin = build_contextdrop()
    gw_bin = build_gateway(force=args.build) if args.build else (BIN_DIR / exe("berreleye-gateway"))
    if not gw_bin.exists():
        gw_bin = build_gateway()

    if args.with_upstream:
        dotenv = load_dotenv(REPO_ROOT / ".env")
        compat = dotenv.get("OPENAI_COMPAT_BASE_URL", "")
        if "omniroute" in compat.lower() and not port_open(20128):
            omni = shutil.which("omniroute")
            if omni:
                log("starting OmniRoute upstream...")
                if IS_WINDOWS:
                    subprocess.run(["cmd", "/c", f'"{omni}" serve --daemon --no-open'], capture_output=True, timeout=120)
                else:
                    subprocess.run([omni, "serve", "--daemon", "--no-open"], capture_output=True, timeout=120)
            else:
                log("warning: omniroute CLI not found; start your upstream manually")

    if port_open(args.gateway_port) and http_json(f"http://127.0.0.1:{args.gateway_port}/health") is None:
        return _fail(f"port {args.gateway_port} is already in use by another process")
    if port_open(args.contextdrop_port) and http_json(f"http://127.0.0.1:{args.contextdrop_port}/api/health") is None:
        return _fail(f"port {args.contextdrop_port} is already in use by another process")

    if http_json(f"http://127.0.0.1:{args.contextdrop_port}/api/health") is None:
        cd_env = os.environ.copy()
        cd_env.update(load_dotenv(REPO_ROOT / ".env"))
        web_dist = REPO_ROOT / "apps" / "contextdrop" / "web" / "dist"
        cd_cmd = [str(cd_bin), "--bind", f"127.0.0.1:{args.contextdrop_port}"]
        if web_dist.exists():
            cd_cmd += ["--web-dir", str(web_dist)]
        start("contextdrop", cd_cmd, REPO_ROOT / "apps" / "contextdrop", cd_env)
        if not wait_health(f"http://127.0.0.1:{args.contextdrop_port}/api/health", 25):
            return _fail("ContextDrop did not become healthy; see .run/contextdrop.log")
    else:
        log(f"contextdrop already healthy on {args.contextdrop_port}")

    gateway_url = f"http://127.0.0.1:{args.gateway_port}"
    if http_json(gateway_url + "/health") is None:
        start("gateway", [str(gw_bin)], REPO_ROOT / "apps" / "gateway", env_for_gateway(args.gateway_port, args.contextdrop_port))
        if not wait_health(gateway_url + "/health", 20):
            return _fail("gateway did not become healthy; see .run/gateway.log")
    else:
        log(f"gateway already healthy on {args.gateway_port}")

    if args.with_web:
        if not (REPO_ROOT / "apps" / "web" / "node_modules").exists():
            return _fail("apps/web/node_modules missing; run `npm install` in apps/web first")
        npm = shutil.which("npm")
        if not npm:
            return _fail("npm not found")
        if http_json("http://127.0.0.1:3000") is None:
            web_env = os.environ.copy()
            web_env.update(load_dotenv(REPO_ROOT / ".env"))
            # The gateway's .env sets PORT=8080; Next.js must not inherit it.
            web_env["PORT"] = "3000"
            web_env["NEXT_PUBLIC_API_URL"] = gateway_url
            web_env["NEXT_PUBLIC_CONTEXTDROP_URL"] = f"http://127.0.0.1:{args.contextdrop_port}"
            start("web", [npm, "run", "dev"], REPO_ROOT / "apps" / "web", web_env)

    api_key = os.environ.get("BERRELEYE_DEV_KEY") or DEV_KEY
    log("")
    log("BerrelEye + ContextDrop is up")
    log(f"  gateway     {gateway_url}")
    log(f"  contextdrop http://127.0.0.1:{args.contextdrop_port}")
    log(f"  local key   {api_key}")
    if args.with_web:
        log("  dashboard   http://localhost:3000")
    log("")
    log("Install into your harnesses:")
    log(f"  python scripts/integrate.py --harness auto --api-key {api_key}")
    return 0


def _fail(message: str) -> int:
    log(f"error: {message}")
    return 1


def cmd_down(_args: argparse.Namespace) -> int:
    stopped = []
    for name in ("web", "gateway", "contextdrop"):
        if stop_pid(name):
            stopped.append(name)
    if stopped:
        log(f"stopped: {', '.join(stopped)}")
    else:
        log("nothing to stop")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    gateway = http_json("http://127.0.0.1:8080/health")
    engine = http_json("http://127.0.0.1:8787/api/health")
    web = http_json("http://127.0.0.1:3000")
    log(f"gateway      {'up' if gateway else 'down'}  (pid {read_pid('gateway') or '-'})")
    log(f"contextdrop  {'up' if engine else 'down'}  (pid {read_pid('contextdrop') or '-'})")
    log(f"dashboard    {'up' if web else 'down'}  (pid {read_pid('web') or '-'})")
    if engine:
        log(f"engine       v{engine.get('engine_version', '?')} api v{engine.get('api_version', '?')}")
    return 0 if gateway else 1


def cmd_doctor(_args: argparse.Namespace) -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        checks.append((label, ok, detail))

    for tool in ("python", "go", "cargo", "node", "npm"):
        path = shutil.which(tool)
        check(tool, bool(path), path or "not found")

    cd = REPO_ROOT / "apps" / "contextdrop" / "target" / "release" / exe("contextdrop-server")
    mcp = REPO_ROOT / "apps" / "contextdrop" / "target" / "release" / exe("contextdrop-mcp")
    gw = BIN_DIR / exe("berreleye-gateway")
    check("contextdrop-server", cd.exists(), str(cd))
    check("contextdrop-mcp", mcp.exists(), str(mcp))
    check("berreleye-gateway", gw.exists(), str(gw))

    engine = http_json("http://127.0.0.1:8787/api/health")
    gateway = http_json("http://127.0.0.1:8080/health")
    check("contextdrop health", engine is not None, "http://127.0.0.1:8787/api/health")
    check("gateway health", gateway is not None, "http://127.0.0.1:8080/health")

    dotenv = load_dotenv(REPO_ROOT / ".env")
    compat = dotenv.get("OPENAI_COMPAT_BASE_URL", "")
    if compat:
        token = dotenv.get("OPENAI_COMPAT_API_KEY", "") or (
            os.environ.get("OMNIROUTE_API_KEY", "") if ":20128" in compat else ""
        )
        upstream = http_json_auth(compat.rstrip("/") + "/models", token, 20)
        check("model upstream", upstream is not None, compat)

    if STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            installed = [h for h, ok in state.get("harnesses", {}).items() if ok]
            check("harness install", bool(installed), ", ".join(installed) or "none")
        except ValueError:
            check("harness install", False, f"unreadable {STATE_FILE}")
    else:
        check("harness install", False, "run scripts/integrate.py")

    width = max(len(c[0]) for c in checks) + 2
    failed = 0
    for label, ok, detail in checks:
        mark = "ok  " if ok else "FAIL"
        if not ok:
            failed += 1
        log(f"[{mark}] {label:<{width}} {detail}")
    log("")
    log("ready" if failed == 0 else f"{failed} check(s) need attention")
    return 0 if failed == 0 else 1


def cmd_install(args: argparse.Namespace) -> int:
    cmd = [sys.executable, str(REPO_ROOT / "scripts" / "integrate.py"), *args.rest]
    log(f"$ {' '.join(cmd)}")
    return subprocess.run(cmd, cwd=str(REPO_ROOT)).returncode


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="BerrelEye + ContextDrop launcher")
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser("up", help="build if needed and start both services")
    up.add_argument("--with-web", action="store_true", help="also start the Next.js dashboard")
    up.add_argument("--with-upstream", action="store_true", help="start OmniRoute if it is the configured upstream")
    up.add_argument("--build", action="store_true", help="force a rebuild of both binaries")
    up.add_argument("--gateway-port", type=int, default=8080)
    up.add_argument("--contextdrop-port", type=int, default=8787)
    up.set_defaults(func=cmd_up)

    down = sub.add_parser("down", help="stop services started by this launcher")
    down.set_defaults(func=cmd_down)

    status = sub.add_parser("status", help="show process and health state")
    status.set_defaults(func=cmd_status)

    doctor = sub.add_parser("doctor", help="check toolchain and integration state")
    doctor.set_defaults(func=cmd_doctor)

    install = sub.add_parser("install", help="install into harnesses (passes through to integrate.py)")
    install.add_argument("rest", nargs=argparse.REMAINDER)
    install.set_defaults(func=cmd_install)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
