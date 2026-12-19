"""Plug-and-play language models: list, download, check and switch the model the agent thinks with.

Any Ollama model works. Models that support tool calling can use the agent's plugins; others can only chat.
Used by `local-agent model …` in the terminal and by the model menu in the app.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass

import httpx

from .config import Config, save_setting


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size_gb: float      # download size
    vram_gb: int        # graphics memory it needs to run well (with a 12k context)
    note: str
    license: str = "Apache-2.0"  # the model's licence; see THIRD_PARTY_LICENSES.md


# Tested-to-work choices (all support tool calling in Ollama). Any other Ollama model can be used too.
RECOMMENDED = [
    ModelInfo("qwen3:4b", 2.5, 4, "Small and quick. For 4-6 GB GPUs or CPU-only computers."),
    ModelInfo("qwen3:8b", 5.2, 8, "Default. Best all-rounder for 8 GB GPUs."),
    ModelInfo("llama3.1:8b", 4.9, 8, "Meta's Llama. Good at chat, weaker at multi-step tool use than Qwen3.",
              "Llama 3.1 Community License"),
    ModelInfo("granite3.3:8b", 4.9, 8, "IBM Granite. Careful and concise."),
    ModelInfo("qwen3:14b", 9.3, 12, "Smarter. Needs a 12 GB+ GPU."),
    ModelInfo("gpt-oss:20b", 14.0, 16, "OpenAI's open model. Strong reasoning; 16 GB+ GPU."),
    ModelInfo("qwen3:30b-a3b", 19.0, 20, "Very capable and fast for its size; 20 GB+ GPU (or lots of RAM)."),
]
DEFAULT_MODEL = "qwen3:8b"
VISION_MODELS = [ModelInfo("qwen3-vl:8b", 6.1, 8, "Default vision model (screen control, looking at pictures)."),
                 ModelInfo("qwen2.5vl:7b", 6.0, 8, "Older, slightly smaller vision model."),
                 ModelInfo("gemma3:4b", 3.3, 6, "Small vision model for smaller GPUs.",
                           "Gemma Terms of Use")]


class ModelError(Exception):
    pass


def _client(host: str) -> tuple[httpx.Client, str]:
    return httpx.Client(timeout=httpx.Timeout(30, read=None)), host.rstrip("/")


def installed(host: str) -> list[dict]:
    """[{name, size_gb}] of models Ollama has downloaded."""
    c, h = _client(host)
    try:
        r = c.get(f"{h}/api/tags")
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ModelError(f"Can't reach Ollama at {h}: {e}") from e
    return [{"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 1)} for m in r.json().get("models", [])]


def is_installed(host: str, name: str) -> bool:
    names = {m["name"] for m in installed(host)}
    return name in names or f"{name}:latest" in names


def capabilities(host: str, name: str) -> set[str]:
    """{"completion", "tools", "thinking", "vision", "embedding"} as Ollama reports them (empty if unknown)."""
    c, h = _client(host)
    try:
        r = c.post(f"{h}/api/show", json={"model": name})
        if r.status_code != 200:
            return set()
        caps = set(r.json().get("capabilities") or [])
        return caps
    except httpx.HTTPError:
        return set()


def can_use_tools(host: str, name: str) -> bool | None:
    caps = capabilities(host, name)
    return None if not caps else "tools" in caps


def pull(host: str, name: str, progress=None) -> None:
    """Download a model. progress(status: str, fraction: float | None) is called as it goes."""
    try:
        fresh = not is_installed(host, name)
    except ModelError:
        fresh = False
    c, h = _client(host)
    try:
        with c.stream("POST", f"{h}/api/pull", json={"model": name, "stream": True}) as r:
            if r.status_code != 200:
                r.read()
                raise ModelError(_pull_error(name, r.text))
            for line in r.iter_lines():
                if not line:
                    continue
                d = json.loads(line)
                if d.get("error"):
                    raise ModelError(_pull_error(name, d["error"]))
                total, done = d.get("total"), d.get("completed")
                progress and progress(d.get("status", ""), (done / total) if total and done is not None else None)
    except httpx.HTTPError as e:
        raise ModelError(f"Download failed: {e}") from e
    if fresh:   # remembered so `local-agent uninstall` can delete what we downloaded
        from .uninstall import record
        record("models", [name])


def _pull_error(name: str, text: str) -> str:
    if "file does not exist" in text or "not found" in text:
        return f"'{name}' isn't in the Ollama library. Check the name at https://ollama.com/library"
    return f"Ollama couldn't download {name}: {text[:300]}"


def use(name: str, vision: bool = False) -> None:
    """Make `name` the agent's model (saved in config.toml)."""
    save_setting("llm", "vision_model" if vision else "model", name)


def current(conf: Config | None = None) -> tuple[str, str]:
    conf = conf or Config.load()
    return conf.get("llm.model", DEFAULT_MODEL), conf.get("llm.vision_model", "")


def gpu_memory_gb() -> float | None:
    """Total memory of the first NVIDIA GPU, if any."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.split()
        return round(int(out[0]) / 1024, 1) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def recommend(vram: float | None = None) -> str:
    """The best default model for this computer's GPU."""
    vram = gpu_memory_gb() if vram is None else vram
    if not vram:
        return "qwen3:4b"
    fits = [m for m in RECOMMENDED if m.vram_gb <= vram + 0.5 and m.name.startswith("qwen3")]
    return fits[-1].name if fits else "qwen3:4b"


def sampling_for(model: str, think: bool) -> dict:
    """Sampling settings for a model family. Qwen3 needs its recommended values (greedy decoding makes it
    loop); other models use the defaults their creators set in Ollama."""
    m = model.lower()
    if m.startswith("qwen3"):
        return {"top_k": 20, "min_p": 0, "temperature": 0.6 if think else 0.7, "top_p": 0.95 if think else 0.8}
    return {}
