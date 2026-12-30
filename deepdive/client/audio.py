"""On-device full-duplex edge audio for DeepDive (macOS CPU only).

Pipeline:
  sounddevice 16kHz mono (512-sample / 32ms frames)
    -> Silero VAD v5 (segmentation + streaming partials every ~320ms)
    -> SenseVoice-Small int8 (zh/en + AED + SER)
    -> 3D-Speaker CAM++ adaptive 3-zone owner voiceprint lock
No audio ever leaves the machine; only transcript text is sent to the planner.
"""
from __future__ import annotations

import math
import queue
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from ..config import CONFIG

SAMPLE_RATE = 16000
FRAME_SIZE = 512  # 32 ms
PRE_ROLL_FRAMES = 8  # ~256 ms
SILENCE_END_S = 0.28

NON_SPEECH_AED = {"BGM", "Laughter", "Cough", "Applause", "Sneeze", "Cry"}
HALLUCINATION_EXACT = {
    "谢谢观看", "感谢观看", "请订阅", "字幕由", "谢谢大家", "thankyouforwatching",
}

TECH_HOMOPHONE_MAP: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"deep\s*dive|迪普\s*代夫|深度代夫|迪普代", re.I), "DeepDive"),
    (re.compile(r"ge\s*他\s*hub|给特哈布|给它哈布|git\s*哈布|给特\s*hub|基特哈布", re.I), "GitHub"),
    (re.compile(r"vs\s*扣的|vs\s*考的|v\s*s\s*code", re.I), "VS Code"),
    (re.compile(r"pyython|派森|拍森", re.I), "Python"),
    (re.compile(r"chorme|克罗姆", re.I), "Chrome"),
    (re.compile(r"萨法里|撒法里", re.I), "Safari"),
    (re.compile(r"被忘录", re.I), "备忘录"),
    (re.compile(r"截平(?!板)", re.I), "截屏"),
    (re.compile(r"威信(?!信)", re.I), "微信"),
    (re.compile(r"deep\s*seek|迪普\s*seek|深度求索", re.I), "DeepSeek"),
)


def normalize_tech_homophones(text: str) -> str:
    s = text
    for pat, repl in TECH_HOMOPHONE_MAP:
        s = pat.sub(repl, s)
    return s


@dataclass
class Transcript:
    text: str
    lang: str = "zh"
    emotion: str = "NEUTRAL"
    aed_tags: list[str] = field(default_factory=list)
    asr_ms: float = 0.0
    voiceprint_score: float | None = None
    voiceprint_zone: str = "uncalibrated"  # uncalibrated | learning | owner | uncertain | stranger | short | disabled
    voiceprint_pass: bool = True
    voiceprint_ms: float = 0.0
    is_non_speech_event: bool = False
    embedding: np.ndarray | None = None
    during_tts: bool = False


def parse_sensevoice_output(raw: str) -> tuple[str, str, str, list[str]]:
    tags = re.findall(r"<\|([^|]+)\|>", raw or "")
    clean = re.sub(r"<\|[^|]+\|>", "", raw or "").strip()
    lang = "zh"
    emotion = "NEUTRAL"
    aed: list[str] = []
    for t in tags:
        tl = t.lower()
        if tl in ("zh", "en", "yue", "ja", "ko", "nospeech"):
            lang = tl
        elif t.upper() in ("NEUTRAL", "HAPPY", "SAD", "ANGRY", "FEARFUL", "DISGUSTED", "SURPRISED", "EMO_UNKNOWN"):
            emotion = t.upper()
        elif t in ("Speech", "BGM", "Laughter", "Cough", "Applause", "Sneeze", "Cry", "Event_UNK"):
            aed.append(t)
    return clean, lang, emotion, aed


def is_junk_text(text: str) -> bool:
    cleaned = re.sub(r"[\W_]+", "", text or "").lower()
    if not cleaned:
        return True
    if re.search(r"(.)\1{4,}", cleaned):
        return True
    if len(cleaned) >= 4 and len(set(cleaned)) <= 1:
        return True
    return cleaned in HALLUCINATION_EXACT


class AdaptiveVoiceprintLock:
    """Zero-friction self-learning 3-zone speaker lock (CAM++, ~50ms CPU)."""

    def __init__(
        self,
        model_path: Path,
        profile_path: Path,
        owner_threshold: float = 0.48,
        stranger_threshold: float = 0.30,
        enabled: bool = True,
    ) -> None:
        self.model_path = model_path
        self.profile_path = profile_path
        self.owner_threshold = owner_threshold
        self.stranger_threshold = stranger_threshold
        self._lock = threading.Lock()
        self._extractor: Any = None
        self._owner_emb: np.ndarray | None = None
        self._seed_embs: list[np.ndarray] = []
        self._samples_seen = 0
        self.enabled = enabled
        self._init_model()
        self.load_profile()

    def _init_model(self) -> None:
        if not self.model_path.exists() or self.model_path.stat().st_size < 1_000_000:
            return
        try:
            import sherpa_onnx

            cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(self.model_path),
                num_threads=2,
                debug=False,
                provider="cpu",
            )
            if cfg.validate():
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        except Exception as e:
            print(f"[voiceprint] init skipped: {e}", flush=True)
            self._extractor = None

    @property
    def ready(self) -> bool:
        return self._extractor is not None

    @property
    def is_calibrated(self) -> bool:
        return self._owner_emb is not None

    def load_profile(self) -> bool:
        if self.profile_path.exists():
            try:
                emb = np.load(str(self.profile_path)).astype(np.float32)
                norm = float(np.linalg.norm(emb))
                if norm > 1e-6:
                    self._owner_emb = emb / norm
                    self._samples_seen = max(self._samples_seen, 2)
                    return True
            except Exception:
                pass
        self._owner_emb = None
        return False

    def _save_profile(self) -> None:
        if self._owner_emb is None:
            return
        try:
            self.profile_path.parent.mkdir(parents=True, exist_ok=True)
            np.save(str(self.profile_path), self._owner_emb)
        except Exception:
            pass

    def compute_embedding(self, audio_f32: np.ndarray, sample_rate: int = SAMPLE_RATE) -> tuple[np.ndarray | None, float]:
        if self._extractor is None or audio_f32.size < int(0.55 * sample_rate):
            return None, 0.0
        t0 = time.perf_counter()
        try:
            with self._lock:
                stream = self._extractor.create_stream()
                stream.accept_waveform(sample_rate, audio_f32.astype(np.float32))
                stream.input_finished()
                if not self._extractor.is_ready(stream):
                    return None, (time.perf_counter() - t0) * 1000.0
                emb = np.asarray(self._extractor.compute(stream), dtype=np.float32)
        except Exception:
            return None, (time.perf_counter() - t0) * 1000.0
        norm = float(np.linalg.norm(emb))
        if norm < 1e-6:
            return None, (time.perf_counter() - t0) * 1000.0
        return emb / norm, (time.perf_counter() - t0) * 1000.0

    def clear_profile(self) -> bool:
        """Delete the learned owner voiceprint (privacy reset / re-enrollment)."""
        with self._lock:
            self._owner_emb = None
            self._seed_embs.clear()
            self._samples_seen = 0
        try:
            if self.profile_path.exists():
                self.profile_path.unlink()
            return True
        except Exception:
            return False

    def confirm_owner(self, emb: np.ndarray | None) -> bool:
        """Self-calibrate from the first 2 verified commands, then gentle EMA."""
        if not self.enabled or emb is None:
            return False
        with self._lock:
            if self._owner_emb is None:
                self._seed_embs.append(emb.astype(np.float32))
                if len(self._seed_embs) >= 2:
                    mean_e = np.mean(np.stack(self._seed_embs, axis=0), axis=0).astype(np.float32)
                    mean_e /= max(1e-6, float(np.linalg.norm(mean_e)))
                    self._owner_emb = mean_e
                    self._samples_seen = len(self._seed_embs)
                    self._save_profile()
                    return True
                return False
            sim = float(np.dot(emb, self._owner_emb))
            if sim >= 0.45:
                updated = (0.90 * self._owner_emb + 0.10 * emb).astype(np.float32)
                updated /= max(1e-6, float(np.linalg.norm(updated)))
                self._owner_emb = updated
                self._samples_seen += 1
                if self._samples_seen % 5 == 0:
                    self._save_profile()
                return True
            return False

    def evaluate(self, audio_f32: np.ndarray, sample_rate: int = SAMPLE_RATE) -> tuple[bool, str, float | None, float, np.ndarray | None]:
        if not self.enabled:
            return True, "disabled", None, 0.0, None
        if self._extractor is None:
            # Listening and ordinary chat may continue, but sensitive voice
            # confirmation must fail closed when the safety model is unavailable.
            return True, "unavailable", None, 0.0, None
        if audio_f32.size < int(0.55 * sample_rate):
            return True, "short", None, 0.0, None
        emb, ms = self.compute_embedding(audio_f32, sample_rate)
        if emb is None:
            return True, "uncalibrated", None, ms, None
        if self._owner_emb is None:
            return True, "learning", None, ms, emb
        score = round(float(np.dot(emb, self._owner_emb)), 3)
        if score >= self.owner_threshold:
            return True, "owner", score, ms, emb
        if score >= self.stranger_threshold:
            return True, "uncertain", score, ms, emb
        return False, "stranger", score, ms, emb


class LocalSenseVoice:
    """SenseVoice-Small int8 ASR + AED + SER + adaptive voiceprint."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._recognizer: Any = None
        self.voiceprint = AdaptiveVoiceprintLock(
            model_path=CONFIG.campplus_path,
            profile_path=CONFIG.data_dir / "owner_voiceprint.npy",
            enabled=CONFIG.voiceprint_enabled,
        )
        self._init_asr()

    def _init_asr(self) -> None:
        mfile = CONFIG.sensevoice_dir / "model.int8.onnx"
        tfile = CONFIG.sensevoice_dir / "tokens.txt"
        if not (mfile.exists() and tfile.exists() and mfile.stat().st_size > 10_000_000):
            return
        try:
            import sherpa_onnx

            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(mfile),
                tokens=str(tfile),
                num_threads=4,
                use_itn=True,
                language="zh",
                provider="cpu",
                debug=False,
            )
        except Exception as e:
            print(f"[sensevoice] init failed: {e}", flush=True)
            self._recognizer = None

    @property
    def ready(self) -> bool:
        return self._recognizer is not None

    def transcribe(self, audio_f32: np.ndarray, is_partial: bool = False, voiceprint: bool = True) -> Transcript:
        if self._recognizer is None or audio_f32.size < 2400:
            return Transcript(text="")

        vp_pass, vp_zone, vp_score, vp_ms, emb = (True, "partial", None, 0.0, None)
        if voiceprint:
            # Evaluating the voiceprint on partials lets the client keep early,
            # low-risk actions restricted to a calibrated owner voice.
            vp_pass, vp_zone, vp_score, vp_ms, emb = self.voiceprint.evaluate(audio_f32, SAMPLE_RATE)

        t0 = time.perf_counter()
        with self._lock:
            try:
                stream = self._recognizer.create_stream()
                stream.accept_waveform(SAMPLE_RATE, audio_f32.astype(np.float32))
                self._recognizer.decode_stream(stream)
                raw_res = stream.result
                raw_txt = getattr(raw_res, "text", "") or ""
                lang_f = (getattr(raw_res, "lang", "") or "").strip("<>|").lower()
                emo_f = (getattr(raw_res, "emotion", "") or "").strip("<>|").upper()
                evt_f = (getattr(raw_res, "event", "") or "").strip("<>|").rstrip(">")
            except Exception:
                raw_txt, lang_f, emo_f, evt_f = "", "", "", ""
        asr_ms = (time.perf_counter() - t0) * 1000.0

        clean, lang, emotion, aed = parse_sensevoice_output(raw_txt)
        if lang_f:
            lang = lang_f
        if emo_f:
            emotion = emo_f
        if evt_f and evt_f.lower() not in ("unknown", "none"):
            if evt_f not in aed:
                aed.append(evt_f)

        # Strictly keep Chinese + English; strip stray Japanese/Korean characters.
        if re.search(r"[\u3040-\u30FF\uAC00-\uD7AF]", clean):
            clean = re.sub(r"[\u3040-\u30FF\uAC00-\uD7AF]+", "", clean).strip()
        if lang in ("ja", "ko") and not re.search(r"[\u4E00-\u9FFF A-Za-z0-9]", clean):
            clean = ""
        if clean:
            clean = normalize_tech_homophones(clean)

        non_speech = (lang == "nospeech") or (
            any(e in NON_SPEECH_AED for e in aed) and len(re.sub(r"[\W_]+", "", clean)) <= 4
        )
        if is_junk_text(clean) or non_speech:
            clean = ""

        return Transcript(
            text=clean,
            lang=lang,
            emotion=emotion,
            aed_tags=aed,
            asr_ms=asr_ms,
            voiceprint_score=vp_score,
            voiceprint_zone=vp_zone,
            voiceprint_pass=vp_pass,
            voiceprint_ms=vp_ms,
            is_non_speech_event=non_speech,
            embedding=emb,
        )


class LocalSileroVAD:
    def __init__(self, sample_rate: int = SAMPLE_RATE, threshold: float = 0.48) -> None:
        self.sample_rate = sample_rate
        self._vad: Any = None
        model_path = CONFIG.silero_path
        if model_path.exists() and model_path.stat().st_size > 100_000:
            try:
                import sherpa_onnx

                cfg = sherpa_onnx.VadModelConfig()
                cfg.silero_vad.model = str(model_path)
                cfg.silero_vad.threshold = threshold
                cfg.silero_vad.min_silence_duration = 0.25
                cfg.silero_vad.min_speech_duration = 0.14
                cfg.silero_vad.window_size = FRAME_SIZE
                cfg.sample_rate = sample_rate
                cfg.num_threads = 1
                cfg.provider = "cpu"
                self._vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=12.0)
            except Exception as e:
                print(f"[vad] init skipped: {e}", flush=True)
                self._vad = None

    @property
    def ready(self) -> bool:
        return self._vad is not None

    def reset(self) -> None:
        if self._vad is not None:
            self._vad.reset()

    def is_speech_frame(self, frame: np.ndarray) -> bool:
        if self._vad is None:
            return float(np.sqrt(np.mean(frame * frame) + 1e-12)) > 0.011
        self._vad.accept_waveform(frame.astype(np.float32))
        while not self._vad.empty():
            self._vad.pop()
        return bool(self._vad.is_speech_detected())


class StreamingResampler:
    """Phase-preserving streaming linear resampler.

    Keeps fractional phase and a small overlap buffer across chunks so chunk
    boundaries don't duplicate or drop samples (cumulative error <= 1 sample).
    """

    def __init__(self, src_rate: int, dst_rate: int = SAMPLE_RATE) -> None:
        self.src_rate = int(src_rate)
        self.dst_rate = int(dst_rate)
        self.step = float(self.src_rate) / float(self.dst_rate)
        self._passthrough = self.src_rate == self.dst_rate
        self._buf = np.zeros(0, dtype=np.float32)
        self._pos = 0.0

    def process(self, chunk: np.ndarray) -> np.ndarray:
        chunk = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if self._passthrough:
            return chunk
        if chunk.size:
            self._buf = np.concatenate([self._buf, chunk])
        n = self._buf.size
        if n == 0:
            return np.zeros(0, dtype=np.float32)
        buf = self._buf
        pos = self._pos
        step = self.step
        half = step / 2.0
        out: list[float] = []
        if step >= 1.0:
            # Downsampling: box-average over one output period (anti-alias + impulse preserving).
            while pos + half <= n - 1:
                lo = max(0, int(math.ceil(pos - half)))
                hi = min(n - 1, int(math.floor(pos + half)))
                if lo <= hi:
                    out.append(float(buf[lo : hi + 1].mean()))
                else:
                    i = min(n - 1, max(0, int(round(pos))))
                    out.append(float(buf[i]))
                pos += step
            drop = int(pos - half) - 1
        else:
            # Upsampling: phase-preserving linear interpolation.
            while pos <= n - 1:
                i = int(pos)
                frac = pos - i
                if frac < 1e-9:
                    out.append(float(buf[i]))
                else:
                    if i + 1 >= n:
                        break
                    out.append(float(buf[i] * (1.0 - frac) + buf[i + 1] * frac))
                pos += step
            drop = int(pos)
        if drop > 0:
            keep_from = min(drop, n)
            self._buf = buf[keep_from:].copy()
            pos -= keep_from
        self._pos = pos
        return np.asarray(out, dtype=np.float32) if out else np.zeros(0, dtype=np.float32)

    def flush(self) -> np.ndarray:
        if self._passthrough:
            return np.zeros(0, dtype=np.float32)
        # Emit any fractional sample still interpolatable, then reset.
        if self._buf.size >= 2 and self._pos <= self._buf.size - 1:
            res = self.process(np.zeros(0, dtype=np.float32))
        else:
            res = np.zeros(0, dtype=np.float32)
        self._buf = np.zeros(0, dtype=np.float32)
        self._pos = 0.0
        return res


def _resample_linear(audio: np.ndarray, src_rate: int, dst_rate: int = SAMPLE_RATE) -> np.ndarray:
    if src_rate == dst_rate or audio.size == 0:
        return audio.astype(np.float32)
    n_out = max(1, int(round(audio.size * dst_rate / float(src_rate))))
    t_out = np.arange(n_out, dtype=np.float64) * (src_rate / float(dst_rate))
    return np.interp(t_out, np.arange(audio.size), audio).astype(np.float32)


class AudioEngine:
    """Full-duplex capture + VAD + ASR engine running in background threads."""

    def __init__(
        self,
        on_partial: Callable[[Any], None],
        on_final: Callable[[Transcript], None],
        on_state: Callable[[str], None],
        start_awake: bool | None = None,
        *,
        on_barge_in: Callable[[], None] | None = None,
    ) -> None:
        self.on_partial = on_partial
        self.on_final = on_final
        self.on_state = on_state
        self.on_barge_in = on_barge_in
        self.engine = LocalSenseVoice()
        self.vad = LocalSileroVAD()
        self._awake = threading.Event()
        if start_awake if start_awake is not None else CONFIG.start_awake:
            self._awake.set()
        self._stop = threading.Event()
        self._muted = threading.Event()
        self._speaking = threading.Event()
        self._barge_allowed = False
        self._frame_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=1024)
        self._threads: list[threading.Thread] = []
        self._last_state = ""

    @property
    def awake(self) -> bool:
        return self._awake.is_set()

    @property
    def ready(self) -> bool:
        return self.engine.ready and self.vad.ready

    def start(self) -> None:
        for target, name in ((self._capture_loop, "dd-capture"), (self._process_loop, "dd-audio")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        self._emit_state("listening" if self.awake else "sleeping")

    def stop(self) -> None:
        self._stop.set()
        self._awake.clear()

    def set_awake(self, awake: bool) -> None:
        if awake:
            self._awake.set()
        else:
            self._awake.clear()
        self._emit_state("listening" if awake else "sleeping")

    def toggle_awake(self) -> bool:
        self.set_awake(not self.awake)
        return self.awake

    def set_muted(self, muted: bool) -> None:
        """Ignore microphone audio while our own TTS/read-aloud is playing."""
        if muted:
            self._speaking.clear()
            self._barge_allowed = False
            self._muted.set()
            try:
                while True:
                    self._frame_q.get_nowait()
            except queue.Empty:
                pass
        else:
            self._speaking.clear()
            self._barge_allowed = False
            self._muted.clear()

    def set_speaking(self, speaking: bool, allow_barge_in: bool = False) -> None:
        """TTS playback state.

        With ``allow_barge_in`` the mic stays live so the user can interrupt a
        reply by speaking; otherwise TTS hard-mutes the mic as before.
        """
        if speaking and allow_barge_in:
            self._muted.clear()
            self._barge_allowed = True
            self._speaking.set()
        elif speaking:
            self.set_muted(True)
        else:
            self._speaking.clear()
            self._barge_allowed = False
            self._muted.clear()

    @property
    def muted(self) -> bool:
        return self._muted.is_set()

    @property
    def speaking(self) -> bool:
        return self._speaking.is_set()

    def confirm_owner(self, emb: np.ndarray | None) -> None:
        try:
            self.engine.voiceprint.confirm_owner(emb)
        except Exception:
            pass

    def clear_owner_profile(self) -> bool:
        try:
            return bool(self.engine.voiceprint.clear_profile())
        except Exception:
            return False

    def _emit_state(self, state: str) -> None:
        if state != self._last_state:
            self._last_state = state
            try:
                self.on_state(state)
            except Exception:
                pass

    # -- capture thread ----------------------------------------------------
    def _capture_loop(self) -> None:
        import sounddevice as sd

        stream = None
        stream_rate = SAMPLE_RATE
        out_carry = np.zeros(0, dtype=np.float32)
        resampler: StreamingResampler | None = None

        def close_stream() -> None:
            nonlocal stream
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
                stream = None

        while not self._stop.is_set():
            if not self._awake.is_set():
                close_stream()
                out_carry = np.zeros(0, dtype=np.float32)
                resampler = None
                time.sleep(0.05)
                continue
            if stream is None:
                try:
                    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=FRAME_SIZE)
                    stream.start()
                    stream_rate = SAMPLE_RATE
                    resampler = None
                except Exception:
                    close_stream()
                    try:
                        dev = sd.query_devices(kind="input")
                        stream_rate = int(dev.get("default_samplerate") or 48000)
                        blocksize = max(256, int(round(stream_rate * 0.032)))
                        stream = sd.InputStream(samplerate=stream_rate, channels=1, dtype="float32", blocksize=blocksize)
                        stream.start()
                        resampler = StreamingResampler(stream_rate, SAMPLE_RATE) if stream_rate != SAMPLE_RATE else None
                        out_carry = np.zeros(0, dtype=np.float32)
                    except Exception as e:
                        self._emit_state(f"audio-error: {e}")
                        time.sleep(0.5)
                        continue
            read_size = FRAME_SIZE if stream_rate == SAMPLE_RATE else max(1, int(round(stream_rate * 0.032)))
            try:
                data, _overflow = stream.read(read_size)
            except Exception:
                close_stream()
                time.sleep(0.15)
                continue
            chunk = data.reshape(-1).astype(np.float32)
            if stream_rate == SAMPLE_RATE:
                resampled = chunk
            else:
                if resampler is None:
                    resampler = StreamingResampler(stream_rate, SAMPLE_RATE)
                resampled = resampler.process(chunk)
            if resampled.size:
                out_carry = np.concatenate([out_carry, resampled])
                while out_carry.size >= FRAME_SIZE:
                    self._put_frame(out_carry[:FRAME_SIZE].copy())
                    out_carry = out_carry[FRAME_SIZE:]

    def _put_frame(self, frame: np.ndarray) -> None:
        if self._muted.is_set():
            return
        try:
            self._frame_q.put_nowait(frame)
        except queue.Full:
            try:
                self._frame_q.get_nowait()
            except Exception:
                pass
            try:
                self._frame_q.put_nowait(frame)
            except Exception:
                pass

    # -- VAD / ASR thread --------------------------------------------------
    def _process_loop(self) -> None:
        pre_roll: deque[np.ndarray] = deque(maxlen=PRE_ROLL_FRAMES)
        speech_buf: list[np.ndarray] = []
        in_speech = False
        silence_frames = 0
        partial_counter = 0
        was_speaking = False
        barge_active = False
        spike_count = 0
        echo_hist: deque[float] = deque(maxlen=25)

        def reset_utt() -> None:
            nonlocal in_speech, silence_frames, partial_counter
            pre_roll.clear()
            speech_buf.clear()
            in_speech = False
            silence_frames = 0
            partial_counter = 0
            try:
                self.vad.reset()
            except Exception:
                pass

        def vp_calibrated() -> bool:
            vp = getattr(getattr(self.engine, "voiceprint", None), "is_calibrated", False)
            enabled = getattr(getattr(self.engine, "voiceprint", None), "enabled", True)
            return bool(enabled and vp)

        while not self._stop.is_set():
            if self._muted.is_set():
                # Ignore our own TTS audio: discard input and reset the utterance.
                if in_speech or speech_buf:
                    reset_utt()
                try:
                    self._frame_q.get(timeout=0.05)
                except queue.Empty:
                    pass
                continue
            if not self._awake.is_set():
                if in_speech or speech_buf:
                    reset_utt()
                try:
                    self._frame_q.get(timeout=0.05)
                except queue.Empty:
                    pass
                continue
            try:
                frame = self._frame_q.get(timeout=0.05)
            except queue.Empty:
                continue

            speaking = self._speaking.is_set()
            if was_speaking and not speaking:
                if not barge_active:
                    # TTS ended normally: discard any echo captured as speech.
                    if in_speech or speech_buf:
                        reset_utt()
                    pre_roll.clear()
                    spike_count = 0
                    echo_hist.clear()
                barge_active = False
            was_speaking = speaking

            if speaking and not barge_active and not vp_calibrated():
                # Energy gate fallback when voiceprint is not calibrated yet:
                # watch for sustained mic energy clearly above the TTS echo level.
                pre_roll.append(frame)
                rms = float(np.sqrt(np.mean(frame * frame) + 1e-12))
                if len(echo_hist) >= 6:
                    med = float(np.median(echo_hist))
                    threshold = max(0.055, med * 2.4)
                else:
                    threshold = 0.055
                if rms >= threshold:
                    spike_count += 1
                else:
                    spike_count = max(0, spike_count - 1)
                echo_hist.append(rms)
                if spike_count >= 4:
                    barge_active = True
                    spike_count = 0
                    in_speech = True
                    speech_buf = list(pre_roll)
                    silence_frames = 0
                    partial_counter = 0
                    self._emit_state("speech")
                    cb = self.on_barge_in
                    if cb is not None:
                        try:
                            cb()
                        except Exception:
                            pass
                continue

            speech = self.vad.is_speech_frame(frame)
            if not in_speech:
                pre_roll.append(frame)
                if speech:
                    in_speech = True
                    speech_buf = list(pre_roll)
                    silence_frames = 0
                    partial_counter = 0
                    self._emit_state("speech")
            else:
                speech_buf.append(frame)
                if speech:
                    silence_frames = 0
                else:
                    silence_frames += 1
                partial_counter += 1
                if partial_counter >= 10:
                    partial_counter = 0
                    if sum(int(f.size) for f in speech_buf) >= int(0.35 * SAMPLE_RATE):
                        audio = np.concatenate(speech_buf)
                        try:
                            tr = self.engine.transcribe(audio, is_partial=True, voiceprint=True)
                            if tr.text and tr.text.strip() and tr.voiceprint_pass:
                                if speaking and tr.voiceprint_zone not in ("owner", "disabled"):
                                    pass  # ignore possible TTS echo / non-owner partial
                                else:
                                    self.on_partial((tr.text, tr.voiceprint_zone))
                        except Exception:
                            pass
                if silence_frames * (FRAME_SIZE / SAMPLE_RATE) >= SILENCE_END_S:
                    audio = np.concatenate(speech_buf)
                    reset_utt()
                    if audio.size >= 2400:
                        try:
                            tr = self.engine.transcribe(audio, is_partial=False, voiceprint=True)
                            if tr.text and tr.text.strip():
                                tr.during_tts = bool(speaking)
                                self.on_final(tr)
                        except Exception as e:
                            print(f"[audio] transcribe error: {e}", flush=True)
                    self._emit_state("listening")
