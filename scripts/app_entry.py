#!/usr/bin/env python3
"""Entry point for DeepDive.app: ensure the local gateway, then run the client.

Development bundle: native launcher loads repo Python and this script.
Frozen release: PyInstaller executes this module from a self-contained .app and
spawns the same signed executable with ``--deepdive-gateway`` for the gateway
child process, so the client still never receives the model API key.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
ROOT = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parents[1]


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


def _gateway_command() -> list[str]:
    if FROZEN:
        return [sys.executable, "--deepdive-gateway"]
    return [str(ROOT / "scripts" / "run_gateway.sh")]


def _gateway_cwd() -> str:
    if FROZEN:
        return str(Path(sys.executable).resolve().parent)
    return str(ROOT)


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
        # The gateway child starts before CLIENT_ONLY is set, so only it reads
        # the saved model credential; the UI client never holds the API key.
        gw_proc = subprocess.Popen(
            _gateway_command(),
            cwd=_gateway_cwd(),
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
    if not FROZEN:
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
