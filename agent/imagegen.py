"""Text-to-image generator, run as a separate process by the images plugin.

Running it in its own process means all of its GPU memory is released the moment it finishes, so the chat
model gets the graphics card back. Uses Hugging Face `diffusers` with a free, open model (default:
SDXL-Turbo, which needs only a few steps).

    python -m agent.imagegen --prompt "a red fox in snow" --out fox.png
    python -m agent.imagegen --download            # fetch the model once (needs internet)

Prints progress lines "STATUS: …" and finishes with "SAVED: <path>" or "ERROR: <message>".
"""
from __future__ import annotations

import argparse
import sys

DEFAULT_MODEL = "stabilityai/sdxl-turbo"
SIZES = {"square": (1, 1), "portrait": (2, 3), "landscape": (3, 2), "wide": (16, 9)}


def dimensions(size: str, base: int) -> tuple[int, int]:
    """Width/height for a shape, keeping about base×base pixels, rounded to multiples of 64."""
    w, h = SIZES.get(size, SIZES["square"])
    scale = (base * base / (w * h)) ** 0.5
    return max(256, round(w * scale / 64) * 64), max(256, round(h * scale / 64) * 64)


def say(kind: str, text: str) -> None:
    print(f"{kind}: {text}", flush=True)


def load(model: str, download: bool = False):
    import torch
    from diffusers import AutoPipelineForText2Image

    cuda = torch.cuda.is_available()
    dtype = torch.float16 if cuda else torch.float32
    kw = dict(torch_dtype=dtype, local_files_only=not download)
    try:
        pipe = AutoPipelineForText2Image.from_pretrained(model, variant="fp16", **kw)
    except Exception as e:  # model has no fp16 variant, or isn't downloaded
        if "variant" not in str(e).lower() and not download:
            raise
        pipe = AutoPipelineForText2Image.from_pretrained(model, **kw)
    if cuda:
        vram = torch.cuda.get_device_properties(0).total_memory / 2**30
        if vram < 12:
            pipe.enable_model_cpu_offload()  # fits 8 GB cards; moves parts to the GPU only while used
        else:
            pipe.to("cuda")
    return pipe, cuda


def download(model: str) -> None:
    """Fetch the model files only: nothing is loaded into memory or onto the graphics card."""
    from diffusers import DiffusionPipeline
    try:
        DiffusionPipeline.download(model, variant="fp16")
    except Exception:  # no fp16 variant
        DiffusionPipeline.download(model)


BUG_NOTE = ("INTERNAL ERROR in the image plugin (a bug or install problem, not your description; retrying or "
            "rewording won't help). Tell the owner in one or two sentences, quoting the error, and stop.")


def generate(prompt: str, out: str, model: str = DEFAULT_MODEL, size: str = "square", base: int = 512,
             steps: int = 4, guidance: float = 0.0, seed: int | None = None, avoid: str = "") -> str:
    import torch

    say("STATUS", "loading the image model…")
    pipe, cuda = load(model)
    w, h = dimensions(size, base)
    say("STATUS", f"drawing ({w}×{h}, {steps} steps{'' if cuda else ', on the CPU: slow'})…")
    gen = torch.Generator("cpu").manual_seed(seed) if seed is not None else None
    kw = dict(prompt=prompt, width=w, height=h, num_inference_steps=steps, guidance_scale=guidance, generator=gen)
    if avoid and guidance > 1:
        kw["negative_prompt"] = avoid  # only used by models that run with guidance
    image = pipe(**kw).images[0]
    image.save(out)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--size", default="square", choices=sorted(SIZES))
    ap.add_argument("--base", type=int, default=512)
    ap.add_argument("--steps", type=int, default=4)
    ap.add_argument("--guidance", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--avoid", default="")
    ap.add_argument("--download", action="store_true", help="download the model and exit")
    a = ap.parse_args(argv)
    try:
        if a.download:
            say("STATUS", f"downloading {a.model} (several GB, once)…")
            download(a.model)
            say("SAVED", "model ready")
            return 0
        say("SAVED", generate(a.prompt, a.out, a.model, a.size, a.base, a.steps, a.guidance, a.seed, a.avoid))
        return 0
    except ImportError as e:
        say("ERROR", f"image generation isn't installed ({e.name}). Run: local-agent setup images")
    except (OSError, EnvironmentError) as e:
        msg = str(e)
        if "local_files_only" in msg or "cannot find" in msg.lower() or "does not appear to have" in msg or "offline" in msg.lower():
            say("ERROR", "the image model isn't downloaded yet. Run: local-agent setup images")
        else:
            say("ERROR", msg.splitlines()[0][:300] if msg else type(e).__name__)
    except Exception as e:
        msg = str(e)
        if "out of memory" in msg.lower():
            msg = "the graphics card ran out of memory. Try a smaller size, or close other GPU programs."
        say("ERROR", f"{BUG_NOTE} {type(e).__name__}: {msg.splitlines()[0][:300] if msg else ''}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
