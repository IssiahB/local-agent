"""Local voice: speech-to-text with faster-whisper (CPU) and text-to-speech with Piper (or espeak-ng).

Runs on the CPU on purpose, so the GPU's 8 GB stays free for the language model.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

SAMPLE_RATE = 16000


class Recorder:
    """Push-to-talk microphone recorder."""

    def __init__(self):
        self._frames: list = []
        self._stream = None

    def start(self) -> None:
        import sounddevice as sd
        self._frames = []
        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                      callback=lambda data, *_: self._frames.append(data.copy()))
        self._stream.start()

    def stop(self):
        import numpy as np
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        return np.concatenate(self._frames)[:, 0] if self._frames else np.zeros(0, dtype="float32")


class Transcriber:
    _model = None
    _lock = threading.Lock()

    def __init__(self, model_name: str = "base.en"):
        self.model_name = model_name

    def transcribe(self, audio) -> str:
        if len(audio) < SAMPLE_RATE * 0.3:
            return ""
        with self._lock:
            if Transcriber._model is None:
                from faster_whisper import WhisperModel
                Transcriber._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
            segments, _ = Transcriber._model.transcribe(audio, beam_size=1, vad_filter=True)
            return " ".join(s.text.strip() for s in segments).strip()


def _speakable(text: str) -> str:
    text = re.sub(r"```.*?```", " (code omitted) ", text, flags=re.S)
    text = re.sub(r"[*_#`>|]", "", text)
    text = re.sub(r"https?://\S+", "a link", text)
    return " ".join(text.split())[:1500]


class Speaker:
    def __init__(self, engine: str = "piper", piper_voice: str = ""):
        self.engine = engine
        self.voice = Path(piper_voice).expanduser() if piper_voice else None
        self._proc: subprocess.Popen | None = None

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    def say(self, text: str) -> None:
        text = _speakable(text)
        if not text or self.engine == "off":
            return
        self.stop()
        venv_piper = Path(sys.executable).parent / "piper"
        piper = str(venv_piper) if venv_piper.exists() else shutil.which("piper")
        if self.engine == "piper" and piper and self.voice and self.voice.exists() and shutil.which("aplay"):
            rate = 22050
            meta = Path(str(self.voice) + ".json")
            if meta.exists():
                rate = json.loads(meta.read_text()).get("audio", {}).get("sample_rate", rate)
            cmd = (f"'{piper}' --model '{self.voice}' --output-raw 2>/dev/null | "
                   f"aplay -q -r {rate} -f S16_LE -t raw -c 1 -")
            self._proc = subprocess.Popen(["bash", "-c", cmd], stdin=subprocess.PIPE, text=True, start_new_session=True)
            self._proc.stdin.write(text)
            self._proc.stdin.close()
        elif shutil.which("espeak-ng"):
            self._proc = subprocess.Popen(["espeak-ng", "-s", "170", text], start_new_session=True)
