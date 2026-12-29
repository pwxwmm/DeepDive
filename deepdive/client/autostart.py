"""macOS login auto-start via ~/Library/LaunchAgents (best-effort, no deps)."""
from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path
from typing import Any, Callable

from ..config import ROOT

LABEL = "com.deepdive.client.autostart"


def launch_agent_path(home: Path | None = None) -> Path:
    base = Path(home) if home is not None else Path.home()
    return base / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def launcher_command(app_path: Path | None = None) -> list[str]:
    """Prefer the built .app bundle; fall back to the checkout's start.sh."""
    app = Path(app_path) if app_path is not None else (ROOT / "dist" / "DeepDive.app")
    if app.is_dir():
        return ["/usr/bin/open", "-a", str(app)]
    return ["/bin/bash", str(ROOT / "scripts" / "start.sh")]


def build_plist(app_path: Path | None = None) -> dict[str, Any]:
    return {
        "Label": LABEL,
        "ProgramArguments": launcher_command(app_path),
        "RunAtLoad": True,
        "KeepAlive": False,
        "LimitLoadToSessionType": "Aqua",
    }


def is_enabled(path: Path | None = None) -> bool:
    p = Path(path) if path is not None else launch_agent_path()
    try:
        return p.is_file()
    except Exception:
        return False


def _launchctl(args: list[str], runner: Callable[[list[str]], Any]) -> None:
    try:
        runner(args)
    except Exception:
        pass  # plist on disk still takes effect at next login


def set_enabled(
    enabled: bool,
    *,
    path: Path | None = None,
    app_path: Path | None = None,
    runner: Callable[[list[str]], Any] | None = None,
) -> bool:
    """Install/remove the LaunchAgent plist. Returns the resulting enabled state."""
    p = Path(path) if path is not None else launch_agent_path()
    run = runner if runner is not None else (
        lambda args: subprocess.run(args, capture_output=True, text=True, timeout=5)
    )
    if enabled:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            with open(tmp, "wb") as f:
                plistlib.dump(build_plist(app_path), f)
            tmp.replace(p)
        except Exception:
            return is_enabled(p)
        _launchctl(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(p)], run)
    else:
        if p.is_file():
            _launchctl(["launchctl", "bootout", f"gui/{os.getuid()}", str(p)], run)
            try:
                p.unlink()
            except OSError:
                pass
    return is_enabled(p)
