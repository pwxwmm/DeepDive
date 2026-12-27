#!/usr/bin/env python3
"""Smoke-test the on-device audio stack (Silero VAD + SenseVoice + CAM++) without a mic.

Uses macOS `say` + ffmpeg to synthesize a 16kHz mono utterance, then runs the
exact same models the client uses.

Usage:
  .venv/bin/python scripts/smoke_audio.py --text "打开计算器"
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepdive.client.audio import (  # noqa: E402
    FRAME_SIZE,
    SAMPLE_RATE,
    LocalSenseVoice,
    LocalSileroVAD,
)


def synth(text: str, voice: str) -> np.ndarray:
    with tempfile.TemporaryDirectory(prefix="deepdive_audio_") as td:
        aiff = Path(td) / "utt.aiff"
        raw = Path(td) / "utt.f32"
        r = subprocess.run(["/usr/bin/say", "-v", voice, "-o", str(aiff), text], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"say failed: {r.stderr[:200]}")
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(aiff), "-ar", str(SAMPLE_RATE), "-ac", "1", "-f", "f32le", str(raw)],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {r.stderr[:200]}")
        return np.frombuffer(raw.read_bytes(), dtype=np.float32).copy()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default="打开计算器")
    ap.add_argument("--voice", default="Eddy (中文（中国大陆）)")
    args = ap.parse_args()

    audio = synth(args.text, args.voice)
    print(f"synth: {len(audio) / SAMPLE_RATE:.2f}s @ {SAMPLE_RATE}Hz")

    engine = LocalSenseVoice()
    vad = LocalSileroVAD()
    print(f"sherpa models: asr_ready={engine.ready} vad_ready={vad.ready} voiceprint_ready={engine.voiceprint.ready}")

    if vad.ready:
        speech_frames = 0
        total_frames = 0
        for i in range(0, len(audio) - FRAME_SIZE + 1, FRAME_SIZE):
            total_frames += 1
            if vad.is_speech_frame(audio[i : i + FRAME_SIZE]):
                speech_frames += 1
        print(f"VAD: {speech_frames}/{total_frames} frames speech")

    tr = engine.transcribe(audio, is_partial=False, voiceprint=True)
    print(f"ASR: text={tr.text!r} lang={tr.lang} emotion={tr.emotion} aed={tr.aed_tags} asr_ms={tr.asr_ms:.0f}")
    print(
        f"Voiceprint: zone={tr.voiceprint_zone} score={tr.voiceprint_score} "
        f"pass={tr.voiceprint_pass} ms={tr.voiceprint_ms:.0f}"
    )
    if tr.embedding is not None:
        ok = engine.voiceprint.confirm_owner(tr.embedding)
        ok2 = engine.voiceprint.confirm_owner(tr.embedding)
        print(f"Voiceprint self-calibration: first={ok} second={ok2} calibrated={engine.voiceprint.is_calibrated}")

    return 0 if tr.text else 1


if __name__ == "__main__":
    raise SystemExit(main())
