#!/usr/bin/env python3
"""Summarize DeepDive local telemetry (~/.deepdive/metrics.jsonl).

Contains only timing/size/outcome fields — never user text or screenshots.

Usage:
  .venv/bin/python scripts/metrics_report.py
  .venv/bin/python scripts/metrics_report.py --last 500 --json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepdive.config import CONFIG  # noqa: E402
from deepdive.metrics import Telemetry  # noqa: E402


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    xs = sorted(values)
    idx = min(len(xs) - 1, max(0, int(round((len(xs) - 1) * p))))
    return round(xs[idx], 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=str(CONFIG.data_dir / "metrics.jsonl"))
    ap.add_argument("--last", type=int, default=2000)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    events = Telemetry(Path(args.path), enabled=True).recent(limit=args.last)
    steps = [e for e in events if e.get("event") == "step"]
    tasks = [e for e in events if e.get("event") == "task"]
    confirms = [e for e in events if e.get("event") == "confirm"]
    early = [e for e in events if e.get("event") == "early_action"]
    early_accepted = [float(e.get("lead_ms") or 0) for e in early if e.get("outcome") == "accepted"]
    task_req = [float(e["requests"]) for e in tasks if e.get("requests") is not None]
    task_up = [float(e["upload_bytes"]) for e in tasks if e.get("upload_bytes") is not None]

    stages = {
        "capture_ms": [float(e.get("capture_ms") or 0) for e in steps],
        "context_ms": [float(e.get("context_ms") or 0) for e in steps],
        "plan_ms": [float(e.get("plan_ms") or 0) for e in steps],
        "gateway_ms": [float(e["gateway_ms"]) for e in steps if e.get("gateway_ms") is not None],
        "execute_ms": [float(e.get("execute_ms") or 0) for e in steps],
        "settle_ms": [float(e.get("settle_ms") or 0) for e in steps],
        "step_total_ms": [float(e.get("step_total_ms") or 0) for e in steps],
    }
    summary = {
        "path": args.path,
        "events": len(events),
        "steps": len(steps),
        "tasks": len(tasks),
        "step_outcomes": dict(Counter(str(e.get("outcome")) for e in steps)),
        "task_outcomes": dict(Counter(str(e.get("outcome")) for e in tasks)),
        "confirm_outcomes": dict(Counter(str(e.get("outcome")) for e in confirms)),
        "early_actions": {
            "events": len(early),
            "outcomes": dict(Counter(str(e.get("outcome")) for e in early)),
            "lead_ms_p50": pct(early_accepted, 0.50),
            "lead_ms_p95": pct(early_accepted, 0.95),
        },
        "frame_bytes": {
            "p50": pct([float(e.get("frame_bytes") or 0) for e in steps], 0.50),
            "p95": pct([float(e.get("frame_bytes") or 0) for e in steps], 0.95),
        },
        "upload_bytes_est": {
            "p50": pct([float(e.get("frame_bytes") or 0) * 1.34 for e in steps], 0.50),
            "p95": pct([float(e.get("frame_bytes") or 0) * 1.34 for e in steps], 0.95),
        },
        "stages_ms": {name: {"p50": pct(vals, 0.50), "p95": pct(vals, 0.95), "n": len(vals)} for name, vals in stages.items()},
        "per_task": {
            "requests_p50": pct(task_req, 0.50),
            "requests_p95": pct(task_req, 0.95),
            "upload_bytes_p50": pct(task_up, 0.50),
            "upload_bytes_p95": pct(task_up, 0.95),
            "n": len(task_req),
        },
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"Telemetry: {summary['path']}  events={summary['events']} steps={summary['steps']} tasks={summary['tasks']}")
        print("Step outcomes :", summary["step_outcomes"])
        print("Task outcomes :", summary["task_outcomes"])
        print("Confirm       :", summary["confirm_outcomes"])
        print("Early actions :", summary["early_actions"])
        print("Per task      :", summary["per_task"])
        print("Stage latency (ms)        p50      p95      n")
        for name, stat in summary["stages_ms"].items():
            p50 = "-" if stat["p50"] is None else f"{stat['p50']:.1f}"
            p95 = "-" if stat["p95"] is None else f"{stat['p95']:.1f}"
            print(f"  {name:<22} {p50:>8} {p95:>8} {stat['n']:>6}")
        print("Frame JPEG bytes p50/p95:", summary["frame_bytes"]["p50"], "/", summary["frame_bytes"]["p95"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
