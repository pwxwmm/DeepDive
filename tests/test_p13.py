"""P13 regression tests: tolerant numeric config parsing and single-instance lock."""
from __future__ import annotations

from deepdive.client.app import acquire_instance_lock, release_instance_lock
from deepdive.config import Config


def test_config_invalid_numeric_values_fall_back_and_clamp(monkeypatch):
    monkeypatch.setenv("DEEPDIVE_CURSOR_SPEED", "fast")
    monkeypatch.setenv("DEEPDIVE_GATEWAY_PORT", "99999")
    monkeypatch.setenv("DEEPDIVE_MAX_STEPS", "0")
    monkeypatch.setenv("DEEPDIVE_CONFIRM_TTL", "nope")
    monkeypatch.setenv("DEEPDIVE_JPEG_QUALITY", "abc")
    monkeypatch.setenv("DEEPDIVE_MEMORY_DAYS", "-5")
    c = Config()
    assert c.cursor_speed == 1.0      # invalid -> default
    assert c.gateway_port == 65535    # clamped high
    assert c.max_steps == 1           # clamped low
    assert c.confirm_ttl == 30.0      # invalid -> default
    assert c.jpeg_quality == 72       # invalid -> default
    assert c.memory_days == 0.1       # clamped low

    monkeypatch.setenv("DEEPDIVE_CURSOR_SPEED", "99")
    monkeypatch.setenv("DEEPDIVE_JPEG_QUALITY", "5")
    monkeypatch.setenv("DEEPDIVE_CLICK_HOVER_MS", "-10")
    c2 = Config()
    assert c2.cursor_speed == 4.0
    assert c2.jpeg_quality == 20
    assert c2.click_hover_ms == 0


def test_single_instance_lock_blocks_second_and_recovers_after_release(tmp_path):
    lock_path = tmp_path / "client.lock"
    h1 = acquire_instance_lock(lock_path)
    assert h1 is not None
    h2 = acquire_instance_lock(lock_path)
    assert h2 is None
    release_instance_lock(h1)
    h3 = acquire_instance_lock(lock_path)
    assert h3 is not None
    release_instance_lock(h3)
    # lock file content written with a numeric pid (no secrets)
    assert lock_path.read_text(encoding="utf-8").strip().isdigit()
