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

from .system import IS_WINDOWS, no_window, venv_bin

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
    text = re.sub(r"\b[A-Za-z]:\\[^\s,;]*[\w\\]", " a file path ", text)       # C:\Users\x\y.png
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


def default_voice() -> Path:
    from .config import DATA_DIR
    return DATA_DIR / "voices" / "en_US-lessac-medium.onnx"


class Speaker:
    """Text-to-speech. Engines: "piper" (natural, local), "sapi" (Windows' built-in voice), "espeak" (Linux), "off".
    Falls back to whatever is available if the chosen one isn't."""

    def __init__(self, engine: str = "piper", piper_voice: str = ""):
        self.engine = engine
        self.voice = Path(piper_voice).expanduser() if piper_voice else default_voice()
        self._proc: subprocess.Popen | None = None
        self._cancel = threading.Event()

    def stop(self) -> None:
        self._cancel.set()
        if self._proc and self._proc.poll() is None:
            self._proc.kill()
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass

    def say(self, text: str) -> None:
        text = _speakable(text)
        if not text or self.engine == "off":
            return
        self.stop()
        self._cancel = threading.Event()
        piper = venv_bin("piper")
        if self.engine == "piper" and piper and self.voice.exists():
            threading.Thread(target=self._piper, args=(piper, text, self._cancel), daemon=True).start()
        elif IS_WINDOWS:
            script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                      "$s.Rate = 1; $s.Speak([Console]::In.ReadToEnd())")
            self._proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", script], stdin=subprocess.PIPE,
                                          text=True, encoding="utf-8", **no_window())
            self._proc.stdin.write(text)
            self._proc.stdin.close()
        elif shutil.which("espeak-ng"):
            self._proc = subprocess.Popen(["espeak-ng", "-s", "170", text], start_new_session=True)

    def _piper(self, piper: str, text: str, cancel: threading.Event) -> None:
        rate = 22050
        meta = Path(str(self.voice) + ".json")
        if meta.exists():
            rate = json.loads(meta.read_text(encoding="utf-8")).get("audio", {}).get("sample_rate", rate)
        p = subprocess.Popen([piper, "--model", str(self.voice), "--output-raw"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **no_window())
        self._proc = p
        audio, _ = p.communicate(text.encode("utf-8"))
        if cancel.is_set() or not audio:
            return
        try:
            import numpy as np
            import sounddevice as sd
            sd.play(np.frombuffer(audio, dtype=np.int16), rate)
            sd.wait()
        except Exception:  # no sound library: Linux can still use aplay
            if shutil.which("aplay") and not cancel.is_set():
                self._proc = subprocess.Popen(["aplay", "-q", "-r", str(rate), "-f", "S16_LE", "-t", "raw", "-c", "1", "-"],
                                              stdin=subprocess.PIPE)
                self._proc.communicate(audio)
