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


_SYMBOLS = {"&": " and ", "%": " percent", "→": " to ", "->": " to ", "=>": " to ", "≈": " about ",
            "+": " plus ", "°C": " degrees Celsius", "°F": " degrees Fahrenheit", "°": " degrees", "€": " euros ",
            "£": " pounds ", "e.g.": "for example", "i.e.": "that is", "etc.": "and so on", "approx.": "about",
            "vs.": "versus", " / ": " or "}


def _speakable(text: str) -> str:
    """Turn a chat reply into something a voice can read: no emojis, Markdown, code, links or symbol noise."""
    text = re.sub(r"(?im)^\s*in the chat:.*$", "", text)                 # shown, not spoken
    text = re.sub(r"```.*?```", "\nThe code is in the chat.\n", text, flags=re.S)  # code blocks
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)                 # [text](url) -> text
    text = re.sub(r"https?://\S+|www\.\S+", "a link", text)
    text = re.sub(r"(?<![\w/])~?/[\w.\-/]*[\w/]", " a file path ", text)    # /home/x/y.png, ~/Pictures
    lines = []
    for line in text.splitlines():
        if re.fullmatch(r"\s*\|?[\s:\-|]+\|?\s*", line) and "-" in line:   # table separator row
            continue
        line = re.sub(r"^\s*(#{1,6}|>|[-*+•]|\d+[.)])\s+", "", line)        # headings, quotes, list markers
        line = ", ".join(c.strip() for c in line.strip().strip("|").split("|"))   # table cells
        line = re.sub(r"[*_`#]", "", line)
        line = "".join(ch for ch in line if not _is_emoji(ch))
        for sym, word in sorted(_SYMBOLS.items(), key=lambda kv: -len(kv[0])):
            line = line.replace(sym, word)
        line = re.sub(r"[\[\]{}<>^~\\]", " ", line)
        line = " ".join(line.split()).strip(" ,—-")
        if line:
            lines.append(line if line[-1] in ".!?:;," else line + ".")
    s = " ".join(lines)
    s = re.sub(r"\s+([,.!?])", r"\1", s)
    s = re.sub(r"([,.!?:;])[,.]+", r"\1", s)
    return s[:1500]


def _is_emoji(ch: str) -> bool:
    cp = ord(ch)
    if cp in (0x200D, 0xFE0F, 0xFE0E, 0x20E3):  # joiners and variation selectors
        return True
    if 0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or 0x2B00 <= cp <= 0x2BFF or 0x1F1E6 <= cp <= 0x1F1FF:
        return True
    import unicodedata
    return unicodedata.category(ch) == "So"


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
