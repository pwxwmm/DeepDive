#!/usr/bin/env python3
"""PyInstaller entry point for the self-contained DeepDive.app."""
from __future__ import annotations

import os
import sys


def _run_gateway() -> int:
    import uvicorn

    # Static import so PyInstaller collects FastAPI/Starlette and the gateway
    # package (uvicorn string imports are invisible to the dependency graph).
    from deepdive.server.app import app as gateway_app

    host = os.environ.get("DEEPDIVE_GATEWAY_HOST", "127.0.0.1")
    try:
        port = int(os.environ.get("DEEPDIVE_GATEWAY_PORT", "8151"))
    except Exception:
        port = 8151
    uvicorn.run(
        gateway_app,
        host=host,
        port=port,
        log_level="info",
        access_log=False,
    )
    return 0


def _selfcheck() -> int:
    import importlib
    import json
    from pathlib import Path

    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    report: dict[str, object] = {"frozen": bool(getattr(sys, "frozen", False)), "modules": {}, "files": {}}
    ok = True
    for name in (
        "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets",
        "Quartz", "AppKit", "ApplicationServices", "sherpa_onnx",
        "sounddevice", "pynput", "fastapi", "uvicorn", "httpx", "pydantic", "PIL._imaging",
    ):
        try:
            importlib.import_module(name)
            report["modules"][name] = True
        except Exception as exc:
            report["modules"][name] = False
            report.setdefault("errors", []).append(f"{name}: {type(exc).__name__}: {exc}")
            ok = False

    try:
        from deepdive.config import CONFIG
        from deepdive.client import brand

        files = {
            "logo": brand.LOGO_ASSET,
            "template": brand.TEMPLATE_ASSET,
            "icns": brand.ICNS_ASSET,
            "silero_vad": CONFIG.silero_path,
            "campplus": CONFIG.campplus_path,
            "sensevoice_model": CONFIG.sensevoice_dir / "model.int8.onnx",
            "sensevoice_tokens": CONFIG.sensevoice_dir / "tokens.txt",
        }
        for key, path in files.items():
            p = Path(path)
            exists = p.is_file() and p.stat().st_size > 0
            report["files"][key] = {"exists": exists, "bytes": p.stat().st_size if exists else 0}
            if not exists:
                ok = False
        report["models_dir"] = str(CONFIG.models_dir)
        report["assets_dir"] = str(brand.ASSETS_DIR)
    except Exception as exc:
        ok = False
        report.setdefault("errors", []).append(f"bundle: {type(exc).__name__}: {exc}")

    report["ok"] = ok
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def main() -> int:
    if "--deepdive-gateway" in sys.argv:
        return _run_gateway()
    if "--deepdive-selfcheck" in sys.argv:
        return _selfcheck()
    from pathlib import Path

    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    from scripts.app_entry import main as app_main

    return app_main()


if __name__ == "__main__":
    raise SystemExit(main())
