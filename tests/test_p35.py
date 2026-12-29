"""P35 regression tests: app bundle entry helper functions."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]


def _load_entry():
    spec = importlib.util.spec_from_file_location("dd_app_entry", ROOT / "scripts" / "app_entry.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_app_entry_env_and_health_helpers(monkeypatch):
    mod = _load_entry()
    monkeypatch.setenv("DEEPDIVE_GATEWAY_PORT", "12345")
    assert mod._env_value("DEEPDIVE_GATEWAY_PORT", "8151") == "12345"
    assert mod._env_value("DEEPDIVE_DOES_NOT_EXIST_XYZ", "fallback") == "fallback"
    assert mod._healthy("http://127.0.0.1:1", timeout=0.2) is False
    assert str(ROOT) == str(mod.ROOT)


def test_input_listeners_start_once_and_stop_guard(monkeypatch):
    import runpy

    make = runpy.run_path(str(ROOT / "tests" / "test_core.py"))["_make_controller"]
    controller, _bridge, _ink = make(monkeypatch, None)
    started: list[str] = []
    controller.hotkeys.start = lambda: started.append("hotkeys")
    controller.mouse_monitor.start = lambda: started.append("mouse")
    controller._start_input_listeners()
    assert started == ["hotkeys", "mouse"]
    controller._worker_stop.set()
    controller._start_input_listeners()
    assert started == ["hotkeys", "mouse"]  # no restart after stop
