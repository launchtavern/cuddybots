#!/usr/bin/env python3
"""Cuddybots v2.1.4 - Local-first Speech-to-Text (faster-whisper, CPU float32, zero cloud)."""

import functools
import json
import re
import importlib.util
import io
import os
import struct
import tempfile
import threading
import wave
from pathlib import Path

import db

DEFAULT_MODEL = (os.environ.get("CUDDYBOTS_WHISPER_MODEL") or "base.en").strip() or "base.en"
MAX_AUDIO_BYTES = 25 * 1024 * 1024  # 25 MB

_lock = threading.Lock()
_load_lock = threading.RLock()
_transcribe_lock = threading.RLock()


def _serialized(lock):
    def decorate(fn):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            with lock:
                return fn(*args, **kwargs)
        return wrapped
    return decorate

_model = None
_model_name = DEFAULT_MODEL
_state = "idle"  # idle | downloading | loading | ready | error | unavailable
_detail = ""
_last_error = ""
_bg_thread = None


def _cache_dir() -> Path:
    d = db.DATA_DIR / "models" / "whisper"
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_engine_installed() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _model_is_cached(model_name: str) -> bool:
    try:
        cdir = _cache_dir()
        for p in cdir.rglob("model.bin"):
            if model_name.replace(".", "") in str(p).lower().replace(".", "") or model_name in str(p).lower():
                return True
        # Also check default huggingface hub cache if present
        hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
        if hf_cache.exists():
            for p in hf_cache.glob(f"*whisper*{model_name}*"):
                if any(p.rglob("model.bin")):
                    return True
    except Exception:
        pass
    return False


def get_status() -> dict:
    installed = is_engine_installed()
    if not installed:
        return {
            "ok": True,
            "available": False,
            "engine": "none",
            "model": DEFAULT_MODEL,
            "state": "unavailable",
            "cached": False,
            "detail": "Local speech engine (faster-whisper) is not installed. Run install.bat / install.sh or use browser speech fallback.",
            "error": "",
        }
    with _lock:
        st = _state
        det = _detail
        err = _last_error
        loaded = _model is not None
    cached = loaded or _model_is_cached(DEFAULT_MODEL)
    if loaded and st != "ready":
        st = "ready"
        det = f"Local speech ready ({DEFAULT_MODEL}, CPU)"
    elif st == "idle":
        det = (
            f"Local speech ready ({DEFAULT_MODEL}, cached)"
            if cached
            else f"Local speech ({DEFAULT_MODEL}) will download on first use (~145 MB)."
        )
    return {
        "ok": True,
        "available": True,
        "engine": "faster-whisper",
        "model": DEFAULT_MODEL,
        "state": st,
        "cached": cached,
        "detail": det,
        "error": err,
    }


@_serialized(_load_lock)
def _load_model_sync():
    global _model, _state, _detail, _last_error
    if not is_engine_installed():
        raise RuntimeError(
            "Local speech engine (faster-whisper) is not installed. Run install.bat or pip install faster-whisper."
        )
    with _lock:
        if _model is not None:
            _state = "ready"
            _detail = f"Local speech ready ({DEFAULT_MODEL}, CPU)"
            _last_error = ""
            return _model
        cached = _model_is_cached(DEFAULT_MODEL)
        _state = "loading" if cached else "downloading"
        _detail = (
            f"Loading local speech model ({DEFAULT_MODEL})..."
            if cached
            else f"Downloading local speech model ({DEFAULT_MODEL}, ~145 MB, first use only)..."
        )
        _last_error = ""

    try:
        from faster_whisper import WhisperModel

        cdir = _cache_dir()
        # Full precision avoids the garbled or truncated text that quantized
        # decoding can intermittently produce on CPU.
        compute_type = "float32"
        m = WhisperModel(
            DEFAULT_MODEL,
            device="cpu",
            compute_type=compute_type,
            download_root=str(cdir),
        )
        with _lock:
            _model = m
            _state = "ready"
            _detail = f"Local speech ready ({DEFAULT_MODEL}, CPU)"
            _last_error = ""
        return m
    except Exception as e:
        msg = str(e)
        with _lock:
            _state = "error"
            _last_error = msg
            _detail = f"Could not load local speech model: {msg}"
        raise RuntimeError(f"Could not load local speech model ({DEFAULT_MODEL}): {msg}")


def ensure_model_async() -> dict:
    """Start downloading/loading the Whisper model in a background thread."""
    global _bg_thread
    if not is_engine_installed():
        return get_status()
    with _lock:
        if _model is not None or _state in ("downloading", "loading"):
            return get_status()
    t = threading.Thread(target=_bg_load_worker, daemon=True)
    _bg_thread = t
    t.start()
    return get_status()


def _bg_load_worker():
    try:
        _load_model_sync()
    except Exception:
        pass


def _decode_wav_to_float32_16k(wav_bytes: bytes):
    """Parse PCM WAV bytes with stdlib wave (zero ffmpeg dependency) -> (np.float32 16kHz mono, duration_sec, rms)."""
    import numpy as np

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if n_frames == 0 or not raw:
        return np.zeros(0, dtype=np.float32), 0.0, 0.0

    if sampwidth == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 1:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sampwidth == 3:
        # 24-bit PCM
        n_samples = len(raw) // 3
        samples = []
        for i in range(0, n_samples * 3, 3):
            b0, b1, b2 = raw[i], raw[i + 1], raw[i + 2]
            val = b0 | (b1 << 8) | (b2 << 16)
            if val & 0x800000:
                val -= 0x1000000
            samples.append(val / 8388608.0)
        arr = np.array(samples, dtype=np.float32)
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")

    if n_channels > 1:
        arr = arr.reshape(-1, n_channels).mean(axis=1).astype(np.float32)

    duration = float(len(arr)) / float(framerate or 16000)
    rms = float(np.sqrt(np.mean(arr * arr))) if len(arr) else 0.0

    if framerate and framerate != 16000 and len(arr) > 1:
        new_len = max(1, int(round(len(arr) * 16000.0 / float(framerate))))
        x_old = np.linspace(0.0, 1.0, len(arr), dtype=np.float32)
        x_new = np.linspace(0.0, 1.0, new_len, dtype=np.float32)
        arr = np.interp(x_new, x_old, arr).astype(np.float32)

    return arr, duration, rms



def _decode_non_wav_to_float32_16k(temp_path: str):
    """Decode webm/ogg/mp3/m4a to 16kHz mono float32 using PyAV (version-safe) or ffmpeg fallback."""
    import numpy as np
    try:
        import av
        chunks = []
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        with av.open(temp_path) as container:
            stream = next((st for st in container.streams if st.type == "audio"), None)
            if stream is None:
                return np.zeros(0, dtype=np.float32), 0.0, 0.0
            for frame in container.decode(stream):
                for rf in resampler.resample(frame):
                    arr = rf.to_ndarray()
                    if arr.ndim > 1:
                        arr = arr.reshape(-1)
                    chunks.append(arr.astype(np.float32, copy=False))
            for rf in resampler.resample(None):
                arr = rf.to_ndarray()
                if arr.ndim > 1:
                    arr = arr.reshape(-1)
                chunks.append(arr.astype(np.float32, copy=False))
        if not chunks:
            return np.zeros(0, dtype=np.float32), 0.0, 0.0
        audio = np.concatenate(chunks).astype(np.float32, copy=False)
        duration = float(len(audio)) / 16000.0
        rms = float(np.sqrt(np.mean(audio * audio))) if len(audio) else 0.0
        return audio, duration, rms
    except Exception:
        import subprocess
        cmd = ["ffmpeg", "-nostdin", "-threads", "0", "-i", temp_path, "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le", "-ar", "16000", "-"]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
        if proc.returncode != 0 or not proc.stdout:
            raise RuntimeError("Could not decode non-WAV audio file.")
        audio = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        duration = float(len(audio)) / 16000.0
        rms = float(np.sqrt(np.mean(audio * audio))) if len(audio) else 0.0
        return audio, duration, rms


def _guess_ext(content_type: str, filename: str) -> str:
    fn = (filename or "").lower()
    for ext in (".wav", ".webm", ".ogg", ".oga", ".mp3", ".m4a", ".mp4", ".flac"):
        if fn.endswith(ext):
            return ext
    ct = (content_type or "").lower()
    if "wav" in ct:
        return ".wav"
    if "webm" in ct:
        return ".webm"
    if "ogg" in ct:
        return ".ogg"
    if "mp3" in ct or "mpeg" in ct:
        return ".mp3"
    if "mp4" in ct or "m4a" in ct:
        return ".m4a"
    return ".webm"



def clean_transcript(value):
    if isinstance(value, dict):
        value = value.get("text") or value.get("transcript") or ""
    if not isinstance(value, str):
        return ""
    t = value.strip()
    if not t:
        return ""
    if t.startswith(("{", "[")):
        try:
            obj = json.loads(t)
        except Exception:
            m = re.search(r'"(?:text|transcript)"\s*:\s*"((?:\\.|[^"\\])*)"', t)
            if not m:
                return ""
            try:
                t = json.loads('"' + m.group(1) + '"')
            except Exception:
                return ""
        else:
            if not isinstance(obj, dict):
                return ""
            t = obj.get("text") or obj.get("transcript") or ""
            if not isinstance(t, str):
                return ""
    t = re.sub(r"<\|[^>]*\|>", "", t)
    # English dictation can occasionally contain isolated characters from another script.
    if len(re.findall(r"[A-Za-z]", t)) >= 6:
        foreign = re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", t)
        if len(foreign) <= 2:
            t = re.sub(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", "", t)
    t = re.sub(r"\b(?:cutty|cuddie|cuddle|cuddy|cuty|kutty|kuddy)[ -]?bots\b", "Cuddybots", t, flags=re.I) if re.search(r"bots", t, re.I) else t
    # Discard malformed partial JSON rather than putting a garbled fragment in chat.
    if re.search(r'["\\]*\s*[}\]]\s*[,}\]"]', t) or re.search(r'^\s*["\']?\s*(?:text|transcript|segments)"\s*:', t):
        return ""
    t = re.sub(r'[{}\[\]\\]', " ", t)
    t = t.strip(" \t\r\n\",:")
    t = "".join(c for c in t if c != chr(65533) and c not in "\u2605\u2606")
    t = re.sub(r"\s+", " ", t).strip()
    return t if any(c.isalnum() for c in t) else ""

@_serialized(_transcribe_lock)
def transcribe_audio_bytes(audio_bytes: bytes, content_type: str = "", filename: str = "") -> dict:
    """Transcribe recorded audio bytes locally using faster-whisper."""
    if not audio_bytes or len(audio_bytes) < 64:
        return {
            "ok": False,
            "error": "No speech detected. Make sure your microphone is not muted and speak before stopping.",
        }
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        return {
            "ok": False,
            "error": "Recording is too large (25 MB limit). Keep each dictation under a few minutes.",
        }

    model = _load_model_sync()
    is_wav = audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE"
    duration = 0.0
    rms = None
    temp_path = None

    try:
        if is_wav:
            audio_arr, duration, rms = _decode_wav_to_float32_16k(audio_bytes)
            if len(audio_arr) == 0:
                return {
                    "ok": True,
                    "text": "",
                    "silent": True,
                    "duration": 0.0,
                    "rms": 0.0,
                    "engine": "faster-whisper",
                    "model": DEFAULT_MODEL,
                    "detail": "No speech detected. The recording was empty. Check that the right microphone is selected.",
                }
            if rms < 0.0015:
                return {
                    "ok": True,
                    "text": "",
                    "silent": True,
                    "duration": round(duration, 2),
                    "rms": round(rms, 5),
                    "engine": "faster-whisper",
                    "model": DEFAULT_MODEL,
                    "detail": "No speech detected. Check your mic picker, mute switch, or Windows Sound input.",
                }
            audio_input = audio_arr
        else:
            ext = _guess_ext(content_type, filename)
            fd, temp_path = tempfile.mkstemp(prefix="cuddy_stt_", suffix=ext)
            try:
                os.write(fd, audio_bytes)
            finally:
                os.close(fd)
            audio_input, duration, rms = _decode_non_wav_to_float32_16k(temp_path)
            if len(audio_input) == 0 or rms < 0.0015:
                return {
                    "ok": True,
                    "text": "",
                    "silent": True,
                    "duration": round(float(duration), 2),
                    "rms": round(float(rms), 5),
                    "engine": "faster-whisper",
                    "model": DEFAULT_MODEL,
                    "detail": "No speech detected. Check your mic picker, mute switch, or Windows Sound input.",
                }

        import numpy as np
        # Keep quiet speech audible without clipping already loud recordings.
        if len(audio_input):
            peak = float(np.max(np.abs(audio_input)))
            if 0.005 <= peak < 0.35:
                audio_input = (audio_input * min(0.8 / peak, 8.0)).astype(np.float32)

        # Reject non-speech before transcription. Whisper can hallucinate words
        # such as "You" when given background noise, especially on the retry
        # that runs without voice detection.
        from faster_whisper.vad import get_speech_timestamps, VadOptions
        speech = get_speech_timestamps(
            np.asarray(audio_input, dtype=np.float32),
            VadOptions(threshold=0.5, min_speech_duration_ms=100,
                       min_silence_duration_ms=400, speech_pad_ms=100),
        ) if len(audio_input) else []
        if not speech:
            return {
                "ok": True,
                "text": "",
                "silent": True,
                "duration": round(float(duration), 2),
                "rms": round(float(rms), 5) if rms is not None else None,
                "engine": "faster-whisper",
                "model": DEFAULT_MODEL,
                "detail": "No speech detected. Check your mic picker, mute switch, or Windows Sound input.",
            }

        def decode(vad=True):
            kw = dict(language="en", beam_size=5, vad_filter=vad,
                      condition_on_previous_text=False)
            if vad:
                kw["vad_parameters"] = {"min_silence_duration_ms": 400, "speech_pad_ms": 400}
            else:
                kw["temperature"] = 0.0
            decode_audio = audio_input
            if not vad:
                # Give the full-audio retry a clear end after an abruptly stopped recording.
                decode_audio = np.concatenate((np.asarray(audio_input, dtype=np.float32),
                                               np.zeros(4800, dtype=np.float32)))
            segs, inf = model.transcribe(decode_audio, **kw)
            segments_list = list(segs)
            kept = []
            for seg in segments_list:
                no_speech = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
                avg = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
                if no_speech >= 0.6 and (no_speech >= 0.85 or avg < -0.5):
                    continue
                kept.append(seg)
            segments_list = kept
            text = clean_transcript(" ".join((getattr(seg, "text", "") or "").strip()
                                            for seg in segments_list).strip())
            scores = [float(getattr(seg, "avg_logprob", 0.0) or 0.0) for seg in segments_list]
            score = sum(scores) / len(scores) if scores else -10.0
            repeated = bool(re.search(r"\b(\w+)(?:[\s,]+\1){2,}\b", text, flags=re.I))
            tokens = re.findall(r"\w+", text.lower())
            if len(tokens) >= 8:
                counts = {}
                for token in tokens:
                    counts[token] = counts.get(token, 0) + 1
                if max(counts.values()) >= max(6, len(tokens) * 0.5):
                    repeated = True
            if repeated:
                score -= 1.0
            return text, inf, score, repeated

        transcript, info, score, repeated = decode(True)
        # Voice detection can discard most of a quiet or uneven recording while
        # returning a confident fragment. Compare against the full audio when
        # the recognized text is unusually short for the amount of sound.
        active_seconds = 0.0
        if len(audio_input):
            frame = 320
            count = len(audio_input) // frame
            if count:
                frames = np.asarray(audio_input[:count * frame], dtype=np.float32).reshape(count, frame)
                energy = np.sqrt(np.mean(frames * frames, axis=1))
                threshold = max(0.008, float(np.percentile(energy, 90)) * 0.18)
                active_seconds = float(np.count_nonzero(energy >= threshold)) * frame / 16000.0
        words = re.findall(r"\w+", transcript)
        detected_seconds = sum(max(0, int(seg["end"]) - int(seg["start"])) for seg in speech) / 16000.0
        rhythm_seconds = max(active_seconds, detected_seconds)
        possibly_short = (
            (active_seconds >= 1.8 and len(words) < max(3, int(active_seconds * 1.1)))
            or (rhythm_seconds >= 2.0 and len(words) < int(rhythm_seconds * 1.9))
        )
        if len(audio_input) and (not transcript or score < -0.65 or repeated or possibly_short):
            alternate, alternate_info, alternate_score, alternate_repeated = decode(False)
            alternate_words = re.findall(r"\w+", alternate)
            more_complete = (possibly_short and len(alternate_words) > len(words) + 1
                             and alternate_score >= -0.9 and not alternate_repeated)
            if alternate and (not transcript or more_complete or
                              (alternate_score > score and (score < -0.65 or repeated))):
                transcript = alternate
                info = alternate_info

        if not duration and info is not None:
            duration = float(getattr(info, "duration", 0.0) or 0.0)
        return {
            "ok": True,
            "text": transcript,
            "silent": not bool(transcript),
            "duration": round(duration, 2),
            "rms": round(rms, 5) if rms is not None else None,
            "engine": "faster-whisper",
            "model": DEFAULT_MODEL,
            "detail": "" if transcript else "No speech detected. Try speaking closer to the mic or picking another input.",
        }
    except Exception as e:
        return {
            "ok": False,
            "error": f"Local speech transcription failed: {e}",
        }
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
