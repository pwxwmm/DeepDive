#!/usr/bin/env python3
"""Smoke-test the DeepDive planner against a real DeepSeek endpoint.

Usage:
  .venv/bin/python scripts/smoke_planner.py --direct --text "讲解一下这个界面"
  .venv/bin/python scripts/smoke_planner.py --gateway http://127.0.0.1:8151 --text "打开计算器"
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from deepdive.config import CONFIG  # noqa: E402


def _load_font(size: int):
    try:
        from PIL import ImageFont

        for path in (
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        ):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    except Exception:
        pass
    return None


def make_mock_screen(text: str = "DeepDive 测试窗口") -> str:
    img = Image.new("RGB", (1440, 900), (245, 247, 251))
    d = ImageDraw.Draw(img)
    font_big = _load_font(28)
    font_mid = _load_font(20)
    font_small = _load_font(16)

    def draw(xy, s, fill, font=None):
        if font is not None:
            d.text(xy, s, fill=fill, font=font)
        else:
            d.text(xy, s, fill=fill)

    d.rectangle([0, 0, 1440, 74], fill=(32, 36, 48))
    draw((24, 22), "MockApp — DeepDive Smoke Test", (255, 255, 255), font_big)
    d.rectangle([120, 160, 1320, 780], fill=(255, 255, 255), outline=(210, 216, 228), width=2)
    draw((160, 196), text, (20, 24, 36), font_big)
    draw((160, 244), "这是一块演示面板：左侧清单、右侧详情、顶部搜索框。", (70, 76, 90), font_mid)
    d.rectangle([160, 320, 420, 372], fill=(58, 124, 255))
    draw((238, 334), "Primary Action", (255, 255, 255), font_small)
    d.rectangle([460, 320, 700, 372], fill=(235, 238, 245), outline=(180, 190, 205))
    draw((548, 334), "Cancel", (40, 44, 56), font_small)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=72)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default="讲解一下这个界面")
    ap.add_argument("--gateway", default="")
    ap.add_argument("--direct", action="store_true")
    ap.add_argument("--mode", default="auto", choices=["auto", "control", "annotate"])
    ap.add_argument("--ink", action="store_true", help="claim user drew red ink")
    args = ap.parse_args()

    frame_b64 = make_mock_screen()
    from deepdive.prompts import is_annotate_only

    mode = args.mode
    if mode == "auto":
        mode = "annotate" if is_annotate_only(args.text) else "control"

    payload = {
        "frame_b64": frame_b64,
        "user_text": args.text,
        "context": {
            "screen_w": 1440,
            "screen_h": 900,
            "foreground_app": "MockApp",
            "foreground_title": "DeepDive 测试窗口",
            "open_windows": ["MockApp | DeepDive 测试窗口", "Finder | "],
            "ax_controls": [
                {"id": 1, "role": "AXButton", "title": "Primary Action", "x": 201, "y": 384},
                {"id": 2, "role": "AXButton", "title": "Cancel", "x": 403, "y": 384},
                {"id": 3, "role": "AXTextField", "title": "Search", "x": 500, "y": 120},
            ],
            "mode": mode,
            "platform": "macos",
        },
        "history": [],
        "step": 1,
        "goal": args.text,
        "goal_plan": [],
        "goal_completed": [],
        "live_steering": [],
        "addressee_hint": "force",
        "user_drew_ink": bool(args.ink),
        "stuck_hint": "",
    }

    t0 = time.perf_counter()
    if args.direct:
        from deepdive.planner import plan_step
        from deepdive.protocol import PlanRequest

        step = plan_step(PlanRequest(**payload))
        result = step.model_dump()
        result["_latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    else:
        import httpx

        url = (args.gateway or CONFIG.gateway_url).rstrip("/") + "/api/plan"
        headers = {"Content-Type": "application/json"}
        if CONFIG.gateway_token:
            headers["X-DeepDive-Token"] = CONFIG.gateway_token
        r = httpx.post(url, json=payload, headers=headers, timeout=90.0)
        if r.status_code != 200:
            print(f"HTTP {r.status_code}: {r.text[:500]}", file=sys.stderr)
            return 1
        result = r.json()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
