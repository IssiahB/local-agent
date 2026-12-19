# Local Agent

A personal AI agent that runs **on your own Linux computer**. It needs no API key and no subscription,
and nothing leaves your machine unless a tool you allow sends it.

- 🧠 **Local brain:** an open-weight model (default **Qwen3 8B**) running on your GPU through [Ollama](https://ollama.com)
- 🛠 **Acts on your computer** through plugins: shell, files, web search and reading, Gmail (read and drafts),
  screen vision plus mouse and keyboard control, desktop notifications, and clipboard
- 🔐 **Asks before risky actions**, with per-tool permissions you control
- 💬 **Three ways to talk to it:** a desktop chat window, a **Ctrl+Alt+Space** quick-ask popup, and **voice**
  (Whisper speech-to-text and Piper text-to-speech, both local)
- 📝 **Self-knowledge and memory:** an `INTRODUCTION.md` it reads every session, a `memory.md` it keeps
  between sessions, and a live `thoughts.log`
- 🤝 **Optional "Ask Claude" switch:** when a task is too hard, it can ask Claude for help through *your own*
  Claude Code login, with your permission each time

Built for Linux Mint and Ubuntu on **X11**. Tuned for a laptop with an **RTX 4060 (8 GB)** and **16 GB RAM**.

---

## Install

```bash
git clone https://github.com/<you>/local-agent.git
cd local-agent
./install.sh
```

The installer does the following:
1. Installs system tools: `xdotool`, `wmctrl`, `xclip`, `espeak-ng` and the audio libraries
2. Installs **Ollama** and tunes it for 8 GB of VRAM (flash attention, 8-bit KV cache, one model loaded at a time)
3. Downloads `qwen3:8b` (~5 GB) and `qwen3-vl:8b` (~6 GB, for seeing the screen)
4. Creates a Python virtualenv in `~/.local/share/local-agent/venv` and puts `local-agent` in `~/.local/bin`
5. Downloads the voice models (Whisper `base.en` and the Piper "lessac" voice)
6. Adds **Local Agent** to your menu and binds **Ctrl+Alt+Space** to the quick-ask popup
7. Offers to install Claude Code (optional, only needed for "Ask Claude")

Options: `--no-vision`, `--no-voice`, `--no-hotkey`, `--autostart`, `--model <ollama-model>`.

Check everything with `local-agent doctor`.

**Disk space:** you need about 15 GB free. If your disk is nearly full, clear `~/.cache`, old Timeshift snapshots,
or run `sudo apt clean` first.

## Use it

| How | Command |
|---|---|
| Chat window | Menu → **Local Agent**, or `local-agent`. The window's ✕ only hides it, so the agent keeps running in the background (reopen it from the menu or the panel icon). **Quit** (top-right) or Ctrl+Q shuts it down. |
| Quick ask from anywhere | **Ctrl+Alt+Space**, or `local-agent popup` |
| Terminal chat | `local-agent chat` |
| One-shot question | `local-agent ask "what's using my disk space?"` |
| Let it run on its own | **▶ Run on its own** in the window, or `local-agent auto --rounds 3` |
| Make pictures | Ask for one: "draw a lighthouse at sunset as an oil painting" (after `local-agent setup-images`) |
| Make short videos | "make a video of waves rolling onto a beach at sunset" (after `local-agent setup-video`) |
| Voice | Click **🎤 Talk** (or press Ctrl+M) in the window, speak, then click again to send. Tick **Speak replies** to hear the answers. |

Example requests:
- "Find the PDFs I downloaded this week and move them to ~/Documents/Receipts"
- "What's eating my disk space? Suggest what to delete."
- "Search the web for the latest NVIDIA driver for Mint 22 and tell me if I should update"
- "Summarise my unread emails from today and draft a reply to the one from Sarah"
- "Open Firefox, go to my bank's website and tell me what's on the page" (screen control)
- "Remember that my main project is in ~/code/shop and uses Django"

The header has four toggles:
- **🧠 Deep thinking:** Qwen3's reasoning mode. Smarter on multi-step tasks, but a few seconds slower. Turn it off for quick chat.
- **✦ Ask Claude:** see below.
- **🔊 Speak:** reads answers aloud. While it's on, the agent writes for the ear: plain spoken sentences, with no
  emojis, tables, code or links read out. If you need an exact command or link, it puts it on a last line
  starting "In the chat:", which is shown but not spoken.
- **💭 Thoughts:** shows or hides the live reasoning and tool-call panel.

### Run on its own (free time)

**▶ Run on its own** starts the agent with **no request and no task**. It's told only that nobody has asked it
anything, that the time is its own, and that it has its memory, its tools and this computer: "Do whatever you
want." It isn't given ideas, goals or rules about what to pick. It can act, not just suggest. You get to see
what it does by itself.

- It runs for up to `[autonomous] max_rounds` turns (5 by default). Between turns it's told only "carry on
  however you like". It stops early if it says "I'm done", or when you press **■ Stop**.
- It keeps its full **memory** and Introduction, and can save new memories. After each session a factual note
  of what happened (tools it used, its last words) is saved to memory, tagged `free-time`, with the last 3
  kept. So it can remember its earlier free time.
- **Permission prompts still apply** exactly as usual: shell commands, file writes, mouse and keyboard, and so
  on ask you first. As a backstop, reading any path containing words like `password`, `recovery code`,
  `secure`, `.ssh` or `secrets` always asks.

Replies are rendered as Markdown: headings, lists, tables and highlighted code. The agent is told this, so it
formats its answers to be easy to scan. Switch between the **dark and light themes** from the ☰ menu, or set
`[ui] theme` in `config.toml`. Use `./install.sh --autostart` (or `local-agent gui --hidden`) to start the
agent in the background when you log in.

## The agent's files

| File | What it is |
|---|---|
| `~/.local/share/local-agent/INTRODUCTION.md` | **Read at the start of every session.** Who the agent is, who you are, how to work, its limits, and when to ask for help. **Fill in "About your owner".** The list of loaded plugins is added automatically. |
| `~/.local/share/local-agent/memory.md` | Long-term memory. The agent adds lines with `remember` and searches them with `recall`. You can edit it by hand. |
| `~/.local/share/local-agent/thoughts.log` | Scratch log of the current session: its reasoning, every tool call and result, and your approvals. It is reset when a new session starts, and also shown live in the right-hand panel. |
| `~/.config/local-agent/config.toml` | Settings: models, permissions, plugins, Gmail, voice, Claude. Changes apply on your next message; no restart needed. |
| `~/.config/local-agent/plugins/` | Your own plugins. |

All of these open from the window's **Files ▾** menu.

## Permissions

Every tool has a default level:
- **auto** runs without asking
- **ask** shows an Allow / Allow for this session / Deny dialog
- **deny** hides the tool completely

| Runs automatically | Asks first |
|---|---|
| reading files and listing folders, finding files, web search and fetching pages, looking at the screen, listing windows, memory, reading Gmail, notifications, opening a URL or file in its default app | shell commands, writing or editing files, launching apps, clicking, typing, key presses, scrolling, setting the clipboard, creating Gmail drafts, forgetting memories |

Some actions always ask, even if you set the tool to `auto`, and can't be "allowed for the session":
- `sudo` and other root commands, `rm -rf`, disk tools, shutdown, and `curl … | sh`
- reading `~/.ssh`, keyrings, browser profiles and similar secret locations
- every **Ask Claude** call

Change the defaults in `config.toml`:

```toml
[permissions]
run_shell = "auto"      # trust it with shell commands (sudo etc. will still ask)
click_on = "deny"       # never let it click
```

If you deny something, the agent is told not to work around your answer and to ask you what you want instead.

## Gmail (read and drafts only)

```bash
local-agent setup-gmail
```

1. Turn on 2-Step Verification for your Google account.
2. Create an **App Password** at <https://myaccount.google.com/apppasswords>.
3. Make sure IMAP is on: Gmail → Settings → Forwarding and POP/IMAP.

The password is stored in your system keyring, not in a file. The plugin connects over IMAP only. It can search
with Gmail syntax (`is:unread newer_than:2d`), read messages without marking them read, and save **drafts** to
your Drafts folder. It has no way to send mail, so you always press Send yourself.

## Browser (Chrome, driven by the agent)

The **browser** plugin opens a real Chrome window that you can watch. It uses its own separate profile in
`~/.local/share/local-agent/browser-profile`, so it can't see your normal Chrome's passwords, bookmarks or
history. Use it for sites that need JavaScript, logins, clicking or forms, and for testing your own website.

- The agent sees each page as text plus a **numbered list** of buttons, links and fields, and acts by number:
  `browser_click(5)`, `browser_type(1, "laptops", submit=true)`. It never has to guess page code.
- **Logins:** when a site needs one, the agent asks you to log in yourself in its browser window. It stays
  logged in after that. It refuses to type into password fields or enter card numbers.
- **Permissions:** opening and reading pages runs automatically. Clicking and typing ask first. Buttons like
  *Buy*, *Pay*, *Send*, *Delete* or *Submit* always ask.
- **Website testing:** "Open localhost:3000, click through the pages and report any errors". Page JavaScript
  errors are reported automatically, and `browser_screenshot(device="phone")` checks the mobile layout and saves
  screenshots to `~/Pictures/agent-screenshots/`.
- **Downloads** are saved to `~/Downloads`.

It uses your installed Google Chrome. If Chrome isn't found, the installer downloads Playwright's Chromium,
which is the same engine. Change this with `[browser] channel` in `config.toml`.

## Image generation (free, local)

The agent can draw pictures with **free, open-source software**: [PyTorch](https://pytorch.org) and Hugging
Face [diffusers](https://github.com/huggingface/diffusers), with the free **SDXL-Turbo** model by default. Turn
it on once (about 5 GB of libraries + 7 GB of model):

```bash
local-agent setup-images
```

Then just ask: *"draw a cosy cabin in a snowy forest at night, watercolour"* or *"make me a wallpaper of…"*. The
picture is saved to `~/Pictures/agent-images` and shown in the chat. Click it to open it full size. The agent
can check its own work with `look_at_image`, which also works on any picture you point it at.

How it fits on an 8 GB graphics card: before drawing, the agent unloads the chat model from the GPU. The image
model then runs in a separate process that exits when done, which frees all of its memory, and Ollama reloads
the chat model on the next message. The first picture after a restart takes longest (loading the model);
after that it's about 20-40 s including the swap.

Settings are in `[images]` in `config.toml`. You can use any diffusers text-to-image model from Hugging Face,
e.g. a fine-tuned SDXL model. Set `size`, `steps` and `guidance` to what its page recommends (normal SDXL models
want about 25 steps and guidance 5-7), then run `local-agent setup-images` again to download it. SDXL-Turbo is
free to use under the Stability AI Community License (personal and small-business use).

## Video generation (free, local)

Short, silent clips from a description, with free open models through Hugging Face diffusers:

| `[video] engine` | Model | Download | Speed on an 8 GB laptop GPU |
|---|---|---|---|
| `animatediff` (default) | [AnimateDiff-Lightning](https://huggingface.co/ByteDance/AnimateDiff-Lightning) on a Stable Diffusion 1.5 model | about 4 GB | a 2-second clip in under a minute |
| `wan` | [Wan 2.1 text-to-video 1.3B](https://github.com/Wan-Video/Wan2.1) (Apache-2.0) | about 20 GB | better motion, several minutes per clip |

```bash
local-agent setup-video
```

Then ask: *"make a video of a candle flickering in the dark, close-up"*. The clip is saved to
`~/Videos/agent-videos` and shown in the chat as a preview frame. Click **▶ Play video** to watch it in your video
player. Short single scenes with one simple motion work best. Like images, the chat model is unloaded from the
GPU while the video model runs. To switch to Wan, set `engine = "wan"` and `frames = 33` (2 s) or `81` (5 s) in
`[video]`, then run `local-agent setup-video` again. With AnimateDiff you can change the look by setting
`base_model` to any Stable Diffusion 1.5 model on Hugging Face.

## Ask Claude (optional collaboration)

The local model is good, but it's an 8B model. When the **Ask Claude** switch is on, the agent gets an
`ask_claude` tool. It uses that tool when it's stuck or when a task needs deep reasoning, such as complex code,
tricky debugging or careful writing.

- It runs the **Claude Code CLI** (`claude -p`) under **your own Claude login**. There's no API key; usage
  counts against your Claude subscription (Claude Code needs a Pro or Max plan).
- Claude gets **read-only** tools (read files, search the web). It answers with advice or a step-by-step plan,
  and your local agent carries it out with its own permission-checked tools.
- **Every call asks you first.**
- With the switch off, the agent tells you when a task is beyond it and suggests turning the switch on.

Setup: let `install.sh` install Claude Code, or run `curl -fsSL https://claude.ai/install.sh | bash`. Then
run `claude` once to log in. Turn it on by default with `[escalation] enabled = true`.

## Models: choosing for your hardware

On an RTX 4060 with 8 GB of VRAM, the defaults are:

| Role | Model | Size | Notes |
|---|---|---|---|
| Main | `qwen3:8b` | 5.2 GB | Reliable tool calling and a thinking mode. About 35–45 tokens/s on a 4060. |
| Vision | `qwen3-vl:8b` | ~6 GB | Loaded only to look at the screen. Ollama swaps it in and out, which takes a few seconds. |

Alternatives (change `model` in `config.toml`, then run `ollama pull <name>`):
- **Faster and lighter:** `qwen3:4b`. Roughly twice as fast, somewhat less capable.
- **Smarter but slow:** `qwen3:14b` (~9 GB). It spills into system RAM, so expect about 8–12 tokens/s and a busy fan.
- **One model for everything:** set both `model` and `vision_model` to `qwen3-vl:8b`. This avoids swapping models but is slightly weaker at text.
- Any Ollama model that supports **tools** will work. Check `ollama show <model>` for "tools" under Capabilities.

`num_ctx` (12k by default) sets how much conversation the model sees at once. Higher values use more VRAM.

## Writing a plugin

Drop a `.py` file into `~/.config/local-agent/plugins/` (see [`examples/weather.py`](examples/weather.py)):

```python
from agent.plugins import tool

@tool(
    description="Get the current weather for a city.",
    params={"city": {"type": "string"}},
    permission="auto",            # or "ask", "deny", or a function(args) -> (level, reason)
)
def weather(ctx, city: str) -> str:
    ...
    return "Sunny, 24°C"
```

- Optional: set `GUIDE = "when/how to use these tools"` and `UNAVAILABLE = "how the owner can fix it"` at the
  top of the file. Both are shown to the model, and they make a big difference to whether it picks your tool.
- `ctx` gives you `ctx.config`, `ctx.memory`, `ctx.llm` (Ollama client), `ctx.status("…")` and `ctx.think("…")`.
- Return a string. It's what the model sees.
- Restart the agent. The new tool appears in its capability list automatically.
- A plugin that crashes on load is skipped, and the error shows up in `local-agent doctor`.

Built-in plugins are in [`agent/plugins/`](agent/plugins). Ideas for more: calendar (CalDAV or Google), Spotify or media keys, Home Assistant, and local document search (RAG).

## How it works

```
GUI / popup / CLI / voice
        │
   agent/core.py  ── loop: model → tool calls → permission check → run tool → model …
        │                 (max_steps per request, history trimmed to fit the context window)
   agent/llm.py   ── Ollama /api/chat (streaming, tools, thinking)
        │
   agent/plugins/ ── shell · files · web · browser · gmail · desktop (xdotool + vision) · memory · claude_collab · yours
```

The system prompt is built fresh for every request from:
- your `INTRODUCTION.md`
- a built-in "how you are built / which tool for which job" section, which ships with the code and updates with `git pull`
- each plugin's guide, or why it's unavailable and how to fix that
- `memory.md`
- the current date and machine info

## Limitations

- An 8B model will sometimes pick the wrong tool or give up early. Turn on Deep thinking, break big jobs into
  steps, or switch on Ask Claude.
- Screen control is "screenshot → vision model → click". It's slow (a few seconds per look) and can miss small
  targets. The agent is told to use keyboard shortcuts and shell commands first.
- X11 only for mouse and keyboard control. Wayland blocks xdotool.
- Web content and emails are marked as untrusted, and the agent is told not to follow instructions in them.
  This lowers the risk but doesn't eliminate it, which is one more reason risky tools ask first.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[gui,voice,dev]'
.venv/bin/pytest -q          # uses a fake Ollama server; no GPU needed
```

## Uninstall

```bash
rm -rf ~/.local/share/local-agent ~/.config/local-agent ~/.local/bin/local-agent \
       ~/.local/share/applications/local-agent.desktop ~/.config/autostart/local-agent.desktop
# optional: remove the models and Ollama
ollama rm qwen3:8b qwen3-vl:8b
# optional: remove the image model
rm -rf ~/.cache/huggingface/hub/models--stabilityai--sdxl-turbo
# optional: remove the video models
rm -rf ~/.cache/huggingface/hub/models--ByteDance--AnimateDiff-Lightning ~/.cache/huggingface/hub/models--emilianJR--epiCRealism
```
