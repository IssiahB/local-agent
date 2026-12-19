"""Text-to-video generator, run as a separate process by the video plugin (same protocol as imagegen:
"STATUS: …" lines, then "SAVED: <video path>" or "ERROR: <message>").

Free, open models through Hugging Face diffusers:
- "animatediff" (default): AnimateDiff-Lightning (ByteDance, open) on a Stable Diffusion 1.5 model.
  About 4 GB, fits 8 GB GPUs easily, a 2-second clip in well under a minute.
- "wan": Wan 2.1 text-to-video 1.3B (Apache-2.0). Better motion and quality, but a much bigger download
  (about 20 GB, mostly its text encoder) and several minutes per clip on a laptop GPU.

    python -m agent.videogen --prompt "waves on a beach at sunset" --out clip.mp4
    python -m agent.videogen --download
"""
from __future__ import annotations

import argparse
import sys

from .imagegen import SIZES, dimensions, say

ENGINES = {
    "animatediff": {"base": "emilianJR/epiCRealism", "motion": "ByteDance/AnimateDiff-Lightning",
                    "steps": 4, "size": 512, "frames": 16, "fps": 8},
    "wan": {"base": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers", "steps": 25, "size": 480, "frames": 33, "fps": 16},
}
BUG_NOTE = ("INTERNAL ERROR in the video plugin (a bug or install problem, not your description; retrying or "
            "rewording won't help). Tell the owner in one or two sentences, quoting the error, and stop.")
WAN_NEGATIVE = "blurry, low quality, distorted, static, still image, watermark, text, worst quality, deformed"


def _animatediff(base: str, motion: str, steps: int, download: bool):
    import torch
    from diffusers import AnimateDiffPipeline, EulerDiscreteScheduler, MotionAdapter
    from huggingface_hub import hf_hub_download
    from safetensors.torch import load_file

    cuda = torch.cuda.is_available()
    dtype = torch.float16 if cuda else torch.float32
    steps = min((1, 2, 4, 8), key=lambda s: abs(s - steps))  # Lightning ships 1/2/4/8-step versions
    ckpt = hf_hub_download(motion, f"animatediff_lightning_{steps}step_diffusers.safetensors",
                           local_files_only=not download)
    adapter = MotionAdapter()
    adapter.load_state_dict(load_file(ckpt, device="cpu"))
    adapter = adapter.to(dtype=dtype)
    pipe = AnimateDiffPipeline.from_pretrained(base, motion_adapter=adapter, torch_dtype=dtype,
                                               local_files_only=not download)
    pipe.scheduler = EulerDiscreteScheduler.from_config(pipe.scheduler.config, timestep_spacing="trailing",
                                                        beta_schedule="linear")
    if cuda:
        pipe.to("cuda")
    save_memory(pipe)
    return pipe, cuda, steps


def save_memory(pipe) -> None:
    """Decode frames one at a time. The method moved from the pipeline to its VAE in newer diffusers."""
    for target, name in ((getattr(pipe, "vae", None), "enable_slicing"), (pipe, "enable_vae_slicing")):
        fn = getattr(target, name, None)
        if callable(fn):
            try:
                fn()
                return
            except Exception:
                pass


def download(engine: str, base_model: str = "", steps: int = 0) -> str:
    """Fetch the model files only: nothing is loaded into memory or onto the graphics card."""
    from diffusers import DiffusionPipeline
    from huggingface_hub import hf_hub_download

    e = ENGINES.get(engine, ENGINES["animatediff"])
    base_model = base_model or e["base"]
    if engine != "wan":
        steps = min((1, 2, 4, 8), key=lambda s: abs(s - (steps or e["steps"])))
        say("STATUS", "downloading the motion model…")
        hf_hub_download(e["motion"], f"animatediff_lightning_{steps}step_diffusers.safetensors")
    say("STATUS", f"downloading {base_model} (several GB, once)…")
    DiffusionPipeline.download(base_model)
    return "model ready"


def _wan(base: str, download: bool):
    import torch
    from diffusers import AutoencoderKLWan, WanPipeline

    cuda = torch.cuda.is_available()
    vae = AutoencoderKLWan.from_pretrained(base, subfolder="vae", torch_dtype=torch.float32,
                                           local_files_only=not download)
    pipe = WanPipeline.from_pretrained(base, vae=vae, torch_dtype=torch.bfloat16 if cuda else torch.float32,
                                       local_files_only=not download)
    if cuda:
        pipe.enable_model_cpu_offload()
    return pipe, cuda


def generate(prompt: str, out: str, engine: str = "animatediff", shape: str = "square", base_model: str = "",
             steps: int = 0, size: int = 0, frames: int = 0, fps: int = 0, seed: int | None = None,
             download_only: bool = False) -> str:
    import torch
    from diffusers.utils import export_to_video

    e = ENGINES.get(engine, ENGINES["animatediff"])
    base_model, steps, size = base_model or e["base"], steps or e["steps"], size or e["size"]
    frames, fps = frames or e["frames"], fps or e["fps"]
    say("STATUS", "downloading the video model (several GB, once)…" if download_only else "loading the video model…")
    gen = torch.Generator("cpu").manual_seed(seed) if seed is not None else None
    w, h = dimensions(shape, size)
    if engine == "wan":
        pipe, cuda = _wan(base_model, download_only)
        if download_only:
            return "model ready"
        w, h = (832, 480) if shape in ("landscape", "wide") else (480, 832) if shape == "portrait" else (512, 512)
        frames = (max(5, frames) - 1) // 4 * 4 + 1  # Wan wants 4k+1 frames
        say("STATUS", f"animating ({w}×{h}, {frames} frames, {steps} steps; this takes several minutes)…")
        video = pipe(prompt=prompt, negative_prompt=WAN_NEGATIVE, width=w, height=h, num_frames=frames,
                     num_inference_steps=steps, guidance_scale=5.0, generator=gen).frames[0]
    else:
        pipe, cuda, steps = _animatediff(base_model, e["motion"], steps, download_only)
        if download_only:
            return "model ready"
        say("STATUS", f"animating ({w}×{h}, {frames} frames{'' if cuda else ', on the CPU: very slow'})…")
        video = pipe(prompt=prompt, negative_prompt="low quality, blurry, deformed, watermark",
                     width=w, height=h, num_frames=frames, num_inference_steps=steps, guidance_scale=1.0,
                     generator=gen).frames[0]
    say("STATUS", "saving the video…")
    export_to_video(video, out, fps=fps)
    try:  # a preview frame for the chat window and for the vision model
        from PIL import Image
        first = video[len(video) // 2]
        img = first if isinstance(first, Image.Image) else Image.fromarray((first * 255).clip(0, 255).astype("uint8"))
        img.convert("RGB").save(out.rsplit(".", 1)[0] + ".jpg", quality=88)
    except Exception:
        pass
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--engine", default="animatediff", choices=sorted(ENGINES))
    ap.add_argument("--size", default="square", choices=sorted(SIZES))
    ap.add_argument("--base-model", default="")
    ap.add_argument("--steps", type=int, default=0)
    ap.add_argument("--resolution", type=int, default=0)
    ap.add_argument("--frames", type=int, default=0)
    ap.add_argument("--fps", type=int, default=0)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--download", action="store_true", help="download the model and exit")
    a = ap.parse_args(argv)
    try:
        if a.download:
            say("SAVED", download(a.engine, a.base_model, a.steps))
            return 0
        say("SAVED", generate(a.prompt, a.out, a.engine, a.size, a.base_model, a.steps, a.resolution, a.frames,
                              a.fps, a.seed))
        return 0
    except ImportError as e:
        say("ERROR", f"video generation isn't installed ({e.name}). Run: local-agent setup-video")
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "local_files_only" in low or "cannot find" in low or "offline" in low or "does not appear to have" in low \
                or type(e).__name__ in ("LocalEntryNotFoundError", "EntryNotFoundError"):
            msg = "the video model isn't downloaded yet. Run: local-agent setup-video"
        elif "out of memory" in low:
            msg = "the graphics card ran out of memory. Try a shorter or smaller video, or close other GPU programs."
        else:
            msg = f"{BUG_NOTE} {type(e).__name__}: {msg.splitlines()[0][:300] if msg else ''}"
        say("ERROR", msg)
    return 1


if __name__ == "__main__":
    sys.exit(main())
