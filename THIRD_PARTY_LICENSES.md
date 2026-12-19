# Third-party licences

Local Agent's own code is under the [MIT License](LICENSE). This repository contains **no third-party code or
model weights**: everything below is downloaded at install time, from its official source, only for the features
you choose. Each piece keeps its own licence. This page lists them so you can check before you use Local Agent
for anything commercial or ship it to others.

This is a summary, not legal advice. The linked licence texts are what count.

## Things to know first

| If you… | Then… |
|---|---|
| use Local Agent for yourself | Everything below allows it. |
| use **image generation** for a business | SDXL-Turbo is free for businesses under US$1M a year in revenue, but you must [register with Stability AI](https://stability.ai/community-license). Above that you need an enterprise licence, or switch `[images] model` to an Apache/MIT-licensed model. |
| use **video generation** | AnimateDiff-Lightning and epiCRealism are under CreativeML OpenRAIL-M: free, including commercial use, but with a list of forbidden uses (harming people, misinformation, and others) that also applies to what you make with them. Wan 2.1 is Apache-2.0. |
| use the **voice** for a business | The default Piper voice (Lessac) is trained on data under the [Blizzard 2013 Lessac licence](https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013/license.html). Read it, or switch to a public-domain voice such as `en_US-ljspeech-medium` (set `[voice] piper_voice`). |
| choose **Llama 3.1** or **Gemma 3** | Those models have their own terms ([Llama 3.1 Community License](https://www.llama.com/llama3_1/license/), [Gemma Terms of Use](https://ai.google.dev/gemma/terms)). The default models (Qwen3, Qwen3-VL) are Apache-2.0. |
| redistribute Local Agent bundled with its dependencies (an installer with everything inside) | Keep this file and `NOTICE` with it; PySide6/Qt is LGPL-3.0 (users must be able to swap the Qt libraries) and Piper is GPL-3.0. Local Agent itself never bundles them: pip installs them on the user's computer. |

## Language models (via Ollama)

| Model | Used for | Licence |
|---|---|---|
| Qwen3 (`qwen3:4b`, `8b`, `14b`, `30b-a3b`) | default chat model | [Apache-2.0](https://huggingface.co/Qwen/Qwen3-8B/blob/main/LICENSE) |
| Qwen3-VL (`qwen3-vl:8b`) | default vision model | Apache-2.0 |
| Qwen2.5-VL (`qwen2.5vl:7b`) | optional vision model | Apache-2.0 |
| Granite 3.3 (`granite3.3:8b`) | optional | Apache-2.0 |
| gpt-oss (`gpt-oss:20b`) | optional | Apache-2.0 |
| Llama 3.1 (`llama3.1:8b`) | optional | Llama 3.1 Community License |
| Gemma 3 (`gemma3:4b`) | optional vision model | Gemma Terms of Use |
| any other model you choose | | check its page on [ollama.com/library](https://ollama.com/library) |

## Image, video and speech models (optional features)

| Model | Feature | Licence |
|---|---|---|
| [stabilityai/sdxl-turbo](https://huggingface.co/stabilityai/sdxl-turbo) | images | [Stability AI Community License](https://huggingface.co/stabilityai/sdxl-turbo/blob/main/LICENSE.md). Powered by Stability AI. |
| [ByteDance/AnimateDiff-Lightning](https://huggingface.co/ByteDance/AnimateDiff-Lightning) | video | CreativeML OpenRAIL-M |
| [emilianJR/epiCRealism](https://huggingface.co/emilianJR/epiCRealism) (Stable Diffusion 1.5 model) | video | CreativeML OpenRAIL-M |
| [Wan-AI/Wan2.1-T2V-1.3B-Diffusers](https://huggingface.co/Wan-AI/Wan2.1-T2V-1.3B-Diffusers) | video (optional engine) | Apache-2.0 |
| Whisper `small` via [Systran/faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small) | voice (speech to text) | MIT |
| [Piper voice en_US-lessac-medium](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium) | voice (text to speech) | Blizzard 2013 Lessac licence (training data) |

## Programs

| Program | Feature | Licence | How Local Agent uses it |
|---|---|---|---|
| [Ollama](https://github.com/ollama/ollama) | core | MIT | separate program, over HTTP |
| [Piper](https://github.com/OHF-Voice/piper1-gpl) (`piper-tts`) | voice | GPL-3.0 | separate program (never imported) |
| espeak-ng | voice (Linux fallback) | GPL-3.0 | separate program |
| xdotool, wmctrl, xclip | desktop (Linux) | BSD-3 / GPL-2 / GPL-2 | separate programs |
| Chromium (via Playwright) | browser | BSD-3 and others | separate program |
| [Claude Code](https://claude.ai/code) | claude | Anthropic's commercial terms | separate program, your own account |
| [Tailscale](https://github.com/tailscale/tailscale) | phone | BSD-3-Clause (client); service under Tailscale's terms | separate program, your own account |
| poppler `pdftotext` | files (if installed) | GPL-2 | separate program; `pypdf` is used otherwise |

## Python packages

| Package | Licence | Installed for |
|---|---|---|
| httpx, beautifulsoup4, ddgs, mss, Pillow, keyring, Markdown, Pygments, pypdf | BSD / MIT / MIT-CMU | core |
| PySide6 (Qt for Python) | LGPL-3.0 | app window |
| playwright | Apache-2.0 | browser |
| faster-whisper, sounddevice, numpy | MIT / MIT / BSD-3 | voice |
| pyautogui, pygetwindow, pyperclip | BSD-3 | desktop (Windows) |
| torch, diffusers, transformers, accelerate, safetensors | BSD-3 / Apache-2.0 | images, video |
| imageio, imageio-ffmpeg, ftfy | BSD-2 / BSD-2 (ffmpeg binary: LGPL/GPL) / Apache-2.0 | video |
| qrcode, pywebpush (with py-vapid, http-ece, cryptography) | BSD / MPL-2.0 (MPL-2.0 / MIT / Apache-2.0 or BSD) | phone |
| pytest | MIT | development only |

Everything Local Agent imports is under a permissive or LGPL licence, so Local Agent can stay MIT. GPL
programs (Piper, espeak-ng, poppler) are only ever started as separate programs.

## What you make

Text, pictures and videos you create are yours as far as the law and each model's licence allow (the Stability
AI and OpenRAIL-M licences both leave ownership of outputs with you, subject to their use rules).
