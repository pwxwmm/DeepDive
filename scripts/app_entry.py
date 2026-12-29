#!/usr/bin/env python3
"""Entry point for DeepDive.app: ensure the local gateway, then run the client in-process.

Runs directly as the bundle executable's Python process (via `exec`), so macOS
LaunchServices talks to a real NSApplication instead of a bash parent script.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env_value(key: str, default: str = "") -> str:
    """Read a non-secret gateway setting from process env or .env (no full load)."""
    val = os.environ.get(key)
    if val:
        return val
    try:
        for raw in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                return v
    except Exception:
        pass
    return default


def _healthy(url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=timeout) as r:
            return int(getattr(r, "status", 0)) == 200
    except Exception:
        return False


def main() -> int:
    host = _env_value("DEEPDIVE_GATEWAY_HOST", "127.0.0.1") or "127.0.0.1"
    port = _env_value("DEEPDIVE_GATEWAY_PORT", "8151") or "8151"
    url = (_env_value("DEEPDIVE_GATEWAY_URL", f"http://{host}:{port}") or f"http://{host}:{port}").rstrip("/")
    os.environ["DEEPDIVE_GATEWAY_URL"] = url
    os.environ["DEEPDIVE_GATEWAY_HOST"] = host
    os.environ["DEEPDIVE_GATEWAY_PORT"] = str(port)

    gw_proc: subprocess.Popen[bytes] | None = None
    if not _healthy(url):
        log_path = os.environ.get("DEEPDIVE_GATEWAY_LOG") or str(
            Path(os.environ.get("TMPDIR", "/tmp")) / "deepdive-gateway.log"
        )
        try:
            log = open(log_path, "ab")
        except Exception:
            log = subprocess.DEVNULL  # type: ignore[assignment]
        gw_proc = subprocess.Popen(
            [str(ROOT / "scripts" / "run_gateway.sh")],
            cwd=str(ROOT),
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        if log is not subprocess.DEVNULL:
            try:
                log.close()
            except Exception:
                pass
        for _ in range(60):
            if gw_proc.poll() is not None:
                break
            if _healthy(url, 0.5):
                break
            time.sleep(0.25)

    # Client process never receives the model API key; only the gateway does.
    os.environ["DEEPDIVE_CLIENT_ONLY"] = "1"
    if gw_proc is not None:
        os.environ["DEEPDIVE_GATEWAY_PID"] = str(gw_proc.pid)
    root_str = str(ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    from deepdive.client.app import main as client_main

    rc = client_main()
    if gw_proc is not None and gw_proc.poll() is None:
        try:
            gw_proc.terminate()
            gw_proc.wait(timeout=2)
        except Exception:
            try:
                gw_proc.kill()
            except Exception:
                pass
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
