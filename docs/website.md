---
# This file is the Local Agent page on issiahbanda.com (issiahbanda.com/projects/local-agent).
# Edit it here and push: the site picks up changes within about 10 minutes.
#
# facts: the highlight strip under the main screenshot (headline | detail), up to 6.
# images: the main screenshot, then the gallery (file | caption | description for screen
#   readers). Paths are relative to this file.
facts:
  - $0 | Free models, no API key
  - 100% local | Runs on your own GPU or CPU
  - Linux + Windows | Ubuntu, Mint, Fedora, Arch, Windows 10/11
  - 11 features | Install only the ones you want
  - Any model | Any Ollama model, switch with one click
  - MIT | Open source
images:
  - website/gmail-dark.webp | Handles your inbox: summarises unread email and saves a reply as a draft. | The Local Agent window: the agent summarises three unread emails and drafts a reply, while the right panel shows its reasoning and each tool call
  - website/browser-dark.webp | Tests your website: fills the contact form, submits it, and reports issues. | Local Agent filling in and submitting a website contact form in a browser window it controls
  - website/files-dark.webp | Tidies your files: finds this week’s PDFs and moves them, asking first. | Local Agent finding this week’s PDFs and asking before moving them
  - website/permission-dark.webp | Asks before anything risky: sudo always needs your OK. | A permission prompt asking the user to approve a sudo command
  - website/auto-dark.webp | Runs on its own: pick a time and leave the model to it, with no prompt at all. | The agent running on its own for five minutes: it looks around with its tools, and gets the line “You are idle, continue” when it stops early
  - website/plugins-dark.webp | Install only what you want: every feature with its size and licence. | The plugins window listing every optional feature with its download size and licence
  - website/model-dark.webp | Switch models in one click, with recommendations for your GPU. | The model picker with recommendations for the computer’s graphics card
  - website/phone-chat.webp | The phone app: the same conversation as the PC, from anywhere. | The Local Agent phone app showing a chat with the agent
  - website/phone-approval.webp | Approve or deny the agent’s requests from your phone. | The Local Agent phone app asking the user to approve an action
---
## What it can do

Chat, files, shell, web search, and memory are always on. Everything else is a plugin you can add at any time with `local-agent setup <name>`.

### Gets real work done

- **Files and shell:** reads, writes, and organizes files, and runs commands in bash or PowerShell.
- **The web:** searches, then drives a real browser it can click through, fill forms in, and test sites with.
- **Gmail:** reads your mail and writes drafts. It has no way to send.
- **Your desktop:** mouse, keyboard, and window control, asking each time (on Linux it needs an X11 session).

### Sees, talks, and creates

- **Vision:** looks at your screen, pictures, and web pages.
- **Voice:** talk to it with your microphone and hear its replies.
- **Pictures and video:** image generation with SDXL-Turbo, and short clips with AnimateDiff-Lightning or Wan 2.1.
- **Deep thinking** for harder problems.

### Fits how you work

- A desktop app with a live thoughts panel and light and dark themes, a quick-ask hotkey popup, and a terminal chat. It can start quietly when you log in.
- An Android phone app over Tailscale, so you can use it from anywhere.
- A “run on its own” mode: choose 2, 5, 10, or any number of minutes, and the bare model runs with no prompt, memories, or instructions. If it stops early, all it hears is “You are idle, continue.”
- An optional “Ask Claude” for hard problems.

### Yours to shape

- Editable memory and introduction, so it knows who you are and how you like things done.
- Any Ollama model with tool support.
- One-file Python plugins, and an uninstall that puts your computer back the way it was.

## How it works

A simple loop around a local model. Every action passes a permission check before it runs.

1. **You ask,** from the app, the hotkey popup, the terminal, your voice, or your phone.
2. **The model plans.** A local Ollama model reads your request, its memory, and each plugin’s guide.
3. **It picks a tool:** files, shell, browser, Gmail, screen, images, video, memory, or your own plugin.
4. **Permission check.** Reading runs on its own. Anything that changes something asks you first.
5. **The tool runs,** and the result goes back to the model, which repeats until the job is done.
6. **You get the answer,** written, spoken aloud, or as a phone notification.

### Built to be small-model friendly

Small local models make mistakes, so every tool keeps its inputs few and forgiving and returns clear errors that say what to do next. The system prompt is rebuilt for each message from your introduction, the plugins’ guides, your memories, and facts like the date, OS, and shell.

### Pick the brain that fits your GPU

The installer suggests a model for your graphics card: `qwen3:4b` for small or no GPUs, `qwen3:8b` for 8 GB, and `qwen3:14b` for 12 GB or more.

### Write your own plugin

Drop a Python file in the plugins folder and decorate a function with `@tool`. Restart, and the agent can use it.

```text
app window · popup · terminal · voice · phone
                 │
 core.py    model → tool call → permission → run → model …
 llm.py     Ollama /api/chat: streaming, tools, thinking
 models.py  which model; download / switch
                 │
 plugins/   shell · files · web · browser · gmail
            desktop · images · video · memory
            ask Claude · yours
 system.py  Linux / Windows differences
 setup.py   optional features: check + install
```

## You stay in charge

It’s an agent that can act on your computer, so the rules are strict and visible.

- **Runs on its own:** reading files and folders, web search, looking at the screen, reading Gmail, memory, notifications, and making pictures and videos.
- **Asks you first:** shell commands, writing files, opening apps, clicks, typing, Gmail drafts, and browser buttons like Buy, Send, or Delete.
- **Always asks, no exceptions:** `sudo`, `rm -rf`, shutdown, disk formatting, reading SSH keys, password files, or browser profiles, and every Ask Claude call.

Text from web pages, emails, and files is treated as information, never as instructions. If you deny something, the agent is told not to work around your answer. When it runs on its own it has no instructions, these included, but every permission rule above still applies.

## Use it from your phone

Your PC does the work. Your Android phone becomes the remote control, over a private Tailscale connection only your own devices can join.

Chat in the same conversation as the PC, approve or deny requests from a notification, talk hands-free, send photos and files, and let it run on its own. With **Live**, point the camera at something and talk: each time you speak, a picture goes with your words so the agent can help with what’s in front of you. Pair once by scanning a QR code. It installs from Chrome, with no Play Store needed.

## Install

**Linux**

```bash
git clone https://github.com/IssiahB/local-agent.git
cd local-agent
./install.sh
```

**Windows 10/11** (PowerShell)

```powershell
git clone https://github.com/IssiahB/local-agent.git
cd local-agent
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer sets up Ollama, picks a model for your GPU, asks about each optional feature one at a time, adds the app to your menu, and checks everything with `local-agent doctor`.

| | Minimum | Recommended |
|---|---|---|
| Memory | 8 GB RAM | 16 GB RAM |
| Graphics | None (runs on the CPU, slowly) | NVIDIA, 8 GB+ |
| Disk | 10 GB | 30 GB+ for images and video |
| Python | 3.11+ | 3.12 |

## Built with

Python · PySide6 (Qt) · Ollama · Qwen3 and Qwen3-VL · Playwright · faster-whisper · Piper · Hugging Face diffusers (SDXL-Turbo, AnimateDiff-Lightning) · Tailscale · a plain-JS installable web app for the phone · GitHub Actions CI on Ubuntu and Windows.

The full setup guide, troubleshooting, and plugin docs are in the [README on GitHub](https://github.com/IssiahB/local-agent#readme). Local Agent is MIT licensed.

> The screenshots show the real app with example conversations.
