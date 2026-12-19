"""Image generation with free, open models (Hugging Face diffusers; SDXL-Turbo by default), plus a tool to
look at any picture with the vision model.

Generation runs in a separate process (agent/imagegen.py). Before it starts, the chat model is unloaded from
the graphics card so the two fit on an 8 GB GPU. Ollama reloads the chat model by itself afterwards.
"""
from __future__ import annotations

import base64
import importlib.util
import io
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import tool
from ..system import no_window
from .files import _read_risk, not_found, resolve

_GEN_GUIDE = (
    "generate_image(description, shape) draws a new picture with a local image model (20-60 s). Write the "
    "description as a vivid English caption of the finished picture: subject, setting, style (photo, oil painting, "
    "watercolour, pixel art, 3D render…), lighting, colours. E.g. \"a red fox asleep in fresh snow at dawn, soft "
    "pink light, wildlife photo\". It's saved to the owner's Pictures folder and shown in the chat automatically. "
    "Check it with look_at_image(path); if it's off, try again with a clearer description. It can't draw readable text."
)


def GUIDE(ctx, ready: list[str]) -> str:
    if "generate_image" in ready:
        return _GEN_GUIDE
    return ("look_at_image(path, question) shows a picture file to the vision model. Image GENERATION isn't "
            "installed: if the owner wants a picture made, tell them to run `local-agent setup images` (free, ~12 GB).")


UNAVAILABLE = ("Image generation isn't installed. The owner can install it (free, about 12 GB) by running "
               "`local-agent setup images` in a terminal. look_at_image may still work.")

SHAPES = ["square", "portrait", "landscape", "wide"]


def _installed() -> bool:
    return all(importlib.util.find_spec(m) for m in ("torch", "diffusers", "transformers"))


def _folder(ctx) -> Path:
    d = Path(os.path.expanduser(ctx.config.get("images.folder", "~/Pictures/agent-images")))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _filename(description: str) -> str:
    words = re.findall(r"[a-z0-9]+", description.lower())[:6]
    return time.strftime("%Y-%m-%d_%H%M%S_") + ("-".join(words) or "image") + ".png"


def free_gpu(ctx) -> None:
    """Ask Ollama to unload its models now so the image model has the graphics card to itself."""
    llm = ctx.llm
    try:
        loaded = [m.get("name") or m.get("model") for m in llm.client.get(f"{llm.host}/api/ps", timeout=5).json().get("models", [])]
        for name in filter(None, loaded):
            llm.client.post(f"{llm.host}/api/generate", json={"model": name, "keep_alive": 0}, timeout=30)
    except Exception:
        pass  # not fatal: generation may still fit, or fall back to CPU offload


def _run_generator(ctx, args: list[str], timeout: float, module: str = "agent.imagegen",
                   label: str = "Image") -> tuple[str, str]:
    """Run a generator process (agent.imagegen / agent.videogen); returns ("SAVED", path) or ("ERROR", message)."""
    cmd = [sys.executable, "-m", module, *args]
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                            encoding="utf-8", errors="replace", **no_window(),
                            cwd=str(Path(__file__).resolve().parents[2]))
    result, deadline, tail = ("ERROR", "the image generator stopped without saying why"), time.monotonic() + timeout, []
    stop = getattr(getattr(ctx, "agent", None), "_stop", None)
    try:
        for line in proc.stdout:
            line = line.rstrip()
            tail = (tail + [line])[-5:]
            if line.startswith("STATUS: "):
                ctx.status(f"{label}: {line[8:]}")
            elif line.startswith(("SAVED: ", "ERROR: ")):
                result = (line[:5], line[7:])
            if time.monotonic() > deadline or (stop is not None and stop.is_set()):
                proc.kill()
                return "ERROR", "stopped" if stop is not None and stop.is_set() else f"took longer than {int(timeout)} s"
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
    if result[0] == "ERROR" and result[1].startswith("the image generator stopped") and tail:
        result = ("ERROR", f"{result[1]}: {' | '.join(tail)[-300:]}")
    return result


@tool(
    description="Create a new picture from a text description using the local image model. The picture is saved "
                "and shown to the owner in the chat.",
    params={
        "description": {"type": "string", "description": "Vivid English caption of the finished picture: subject, "
                        "setting, style, lighting, colours"},
        "shape": {"type": "string", "enum": SHAPES, "description": "Picture shape (default square)"},
        "avoid": {"type": "string", "description": "Optional: things that must NOT appear"},
    },
    required=["description"],
    permission="auto",  # only creates new files in its own pictures folder
    available=lambda ctx: _installed(),
)
def generate_image(ctx, description: str, shape: str = "square", avoid: str = "") -> str:
    description = " ".join(str(description or "").split())
    if len(description) < 3:
        return "Error: describe the picture in words, e.g. \"a lighthouse on a cliff at sunset, oil painting\"."
    description = re.sub(r"^(please\s+)?(generate|create|make|draw|paint)\s+(me\s+)?(an?\s+)?(image|picture|drawing|painting)\s+(of\s+)?",
                         "", description, flags=re.I) or description
    shape = shape if shape in SHAPES else "square"
    out = _folder(ctx) / _filename(description)
    conf = ctx.config
    ctx.status("Image: freeing the graphics card…")
    free_gpu(ctx)
    t0 = time.monotonic()
    kind, value = _run_generator(ctx, [
        "--prompt", description, "--out", str(out), "--size", shape,
        "--model", str(conf.get("images.model", "stabilityai/sdxl-turbo")),
        "--base", str(int(conf.get("images.size", 512))), "--steps", str(int(conf.get("images.steps", 4))),
        "--guidance", str(float(conf.get("images.guidance", 0.0))), "--avoid", str(avoid or ""),
    ], float(conf.get("images.timeout", 900)))
    if kind != "SAVED" or not out.exists():
        return f"Error: couldn't make the picture: {value}"
    ctx.agent.hooks.on_event("image", str(out))
    home = str(Path.home())
    shown = str(out).replace(home, "~", 1)
    return (f"Done in {time.monotonic() - t0:.0f} s. Saved to {shown} and already shown to the owner in the chat "
            f"(don't repeat the path unless asked). To check it, call look_at_image(\"{shown}\").")


def _risk(args):
    return _read_risk(args)


@tool(
    description="Look at a picture file (photo, screenshot, generated image) with the vision model and describe "
                "it or answer a question about it.",
    params={
        "path": {"type": "string", "description": "The picture's path, e.g. ~/Pictures/agent-images/x.png"},
        "question": {"type": "string", "description": "Optional: what you want to know about it"},
    },
    required=["path"],
    permission=_risk,
)
def look_at_image(ctx, path: str, question: str = "") -> str:
    p = resolve(path)
    if not p.exists():
        return not_found(p)
    if p.is_dir():
        return f"Error: {path} is a folder. Give one picture file."
    try:
        from PIL import Image
        img = Image.open(p)
        img.thumbnail((1280, 1280))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=88)
    except Exception as e:
        return f"Error: {path} isn't a picture I can open ({type(e).__name__})."
    ctx.status("looking at the picture…")
    prompt = (question.strip() or "Describe this picture in detail: subject, style, colours, and anything odd "
              "or broken (extra fingers, garbled text, distorted faces).")
    reply = ctx.llm.chat(ctx.config.get("llm.vision_model"),
                         [{"role": "user", "content": prompt, "images": [base64.b64encode(buf.getvalue()).decode()]}],
                         options={"num_ctx": 8192, "temperature": 0.2})
    return reply.content.strip() or "The vision model gave no answer."
