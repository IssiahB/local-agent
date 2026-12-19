"""Short video clips from text, with free open models (AnimateDiff-Lightning by default; Wan 2.1 optional).

Like the image plugin: the chat model is unloaded from the GPU first, then agent/videogen.py runs in its
own process and frees all its memory when done.
"""
from __future__ import annotations

import importlib.util
import os
import re
import time
from pathlib import Path

from . import tool
from .images import SHAPES, _filename, _run_generator, free_gpu

GUIDE = (
    "generate_video(description, shape) makes a short silent clip (about 2 seconds by default) with a local "
    "model; it takes from under a minute to several minutes. Describe ONE scene and its MOTION in English, like a "
    "caption: subject, the movement, setting, style, lighting. E.g. \"ocean waves rolling onto a sandy beach at "
    "sunset, gentle camera pan, cinematic\". Keep it to one simple action: no stories, scene changes or text. "
    "It's saved in the owner's Videos folder and shown in the chat. To check it, look_at_image the preview frame it "
    "gives you."
)
UNAVAILABLE = ("Video generation isn't installed. The owner can install it (free) by running "
               "`local-agent setup-video` in a terminal.")


def _installed() -> bool:
    return all(importlib.util.find_spec(m) for m in ("torch", "diffusers", "transformers", "imageio"))


def _folder(ctx) -> Path:
    d = Path(os.path.expanduser(ctx.config.get("video.folder", "~/Videos/agent-videos")))
    d.mkdir(parents=True, exist_ok=True)
    return d


@tool(
    description="Make a short video clip from a text description using the local video model. The clip is "
                "saved and shown to the owner in the chat.",
    params={
        "description": {"type": "string", "description": "English caption of ONE scene and its motion: subject, "
                        "movement, setting, style, lighting"},
        "shape": {"type": "string", "enum": SHAPES, "description": "Video shape (default square)"},
    },
    required=["description"],
    permission="auto",  # only creates new files in its own videos folder
    available=lambda ctx: _installed(),
)
def generate_video(ctx, description: str, shape: str = "square") -> str:
    description = " ".join(str(description or "").split())
    if len(description) < 3:
        return "Error: describe the scene and its motion, e.g. \"a candle flame flickering in the dark, close-up\"."
    description = re.sub(r"^(please\s+)?(generate|create|make|render|film)\s+(me\s+)?(an?\s+)?(video|clip|animation)\s+(of\s+)?",
                         "", description, flags=re.I) or description
    shape = shape if shape in SHAPES else "square"
    out = _folder(ctx) / _filename(description).replace(".png", ".mp4")
    conf = ctx.config
    ctx.status("Video: freeing the graphics card…")
    free_gpu(ctx)
    t0 = time.monotonic()
    args = ["--prompt", description, "--out", str(out), "--size", shape,
            "--engine", str(conf.get("video.engine", "animatediff"))]
    for key, flag in (("base_model", "--base-model"), ("steps", "--steps"), ("resolution", "--resolution"),
                      ("frames", "--frames"), ("fps", "--fps")):
        v = conf.get(f"video.{key}")
        if v not in (None, "", 0):
            args += [flag, str(v)]
    kind, value = _run_generator(ctx, args, float(conf.get("video.timeout", 1800)), "agent.videogen", "Video")
    if kind != "SAVED" or not out.exists():
        return f"Error: couldn't make the video: {value}"
    preview = out.with_suffix(".jpg")
    ctx.agent.hooks.on_event("video", {"video": str(out), "preview": str(preview) if preview.exists() else ""})
    home = str(Path.home())
    shown = str(out).replace(home, "~", 1)
    msg = (f"Done in {time.monotonic() - t0:.0f} s. Saved to {shown} and already shown to the owner in the chat "
           f"(don't repeat the path unless asked).")
    if preview.exists():
        msg += f' A frame from the middle is at {str(preview).replace(home, "~", 1)}: look_at_image it to check.'
    return msg
