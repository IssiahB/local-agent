# Local Agent

**A personal AI agent that runs entirely on your own computer.** It chats, works with your files, runs
commands, searches the web, drives a browser, reads your email, sees your screen, talks, and makes pictures
and videos. It runs on free, open models through [Ollama](https://ollama.com), with no subscription and no
API key, and nothing leaves your machine unless a tool you approve sends it.

Runs on **Linux** and **Windows 10/11**.

![The Local Agent window: chat on the left, the agent's live thoughts and tool calls on the right](docs/screenshot.png)

- **Plugins for real work:** files, shell (bash or PowerShell), web search, a browser it can click through,
  Gmail (read and drafts only), screen and keyboard control, image and video generation, memory.
- **You stay in charge:** reading is automatic; anything that changes something asks you first, and risky
  commands always ask.
- **Plug-and-play models:** use any Ollama model and switch with one click or one command.
- **Install only what you want:** the installer asks about each optional feature, and you can add any of them later.
- **Desktop app, quick-ask hotkey, terminal chat and voice,** plus a "run on its own" mode: the bare model, no prompt, for as long as you choose.

> **Heads-up:** this is an agent that can act on your computer. Read the permission prompts before you click
> Allow. Small local models make mistakes.

---

## Contents

- [Requirements](#requirements)
- [Install on Linux](#install-on-linux)
- [Install on Windows](#install-on-windows)
- [Optional features (plugins)](#optional-features-plugins)
- [Switching the AI model](#switching-the-ai-model)
- [Using it](#using-it)
- [Use it from your phone](#use-it-from-your-phone)
- [Permissions and safety](#permissions-and-safety)
- [Files and settings](#files-and-settings)
- [Writing your own plugin](#writing-your-own-plugin)
- [How it works](#how-it-works)
- [Troubleshooting](#troubleshooting)
- [Updating and uninstalling](#updating-and-uninstalling)
- [Development](#development)

## Requirements

| | Minimum | Recommended |
|---|---|---|
| OS | Linux (Ubuntu 22.04+, Mint 21+, Debian 12, Fedora, Arch, openSUSE) or Windows 10/11 | Ubuntu/Mint 24.04-based, or Windows 11 |
| Memory | 8 GB RAM | 16 GB RAM |
| Graphics | none (runs on the CPU, slowly) | NVIDIA GPU with 8 GB+ memory |
| Disk | 10 GB free | 30 GB+ if you want images and video |
| Python | 3.11+ (the installer gets it on Windows) | 3.12 |

The installer picks a model that fits your graphics card: `qwen3:4b` for small or no GPUs, `qwen3:8b` for
8 GB, `qwen3:14b` for 12 GB+. [Switch any time](#switching-the-ai-model).

## Install on Linux

```bash
git clone https://github.com/IssiahB/local-agent.git
cd local-agent
./install.sh
```

The installer:

1. installs a few system packages (it asks for your password)
2. installs [Ollama](https://ollama.com) and tunes it for consumer GPUs
3. installs the app into its own Python environment (`~/.local/share/local-agent/venv`) and adds the
   `local-agent` command
4. suggests an AI model for your GPU and downloads it
5. **asks about each optional feature, one at a time** (see below)
6. adds the app to your applications menu and checks everything with `local-agent doctor`

Open **Local Agent** from your menu, or run `local-agent` (in a new terminal).

Installer options: `--yes` (accept the suggested answers), `--all` (every feature), `--minimal` (core only),
`--model qwen3:14b` (choose the model).

## Install on Windows

1. Get the code. Either run `git clone https://github.com/IssiahB/local-agent.git`, or click
   **Code → Download ZIP** on GitHub and unzip it.
2. Open **PowerShell** in the `local-agent` folder (in File Explorer: Shift + right-click → *Open PowerShell
   window here*) and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

It installs Python 3.12 and Ollama with `winget` if you don't have them, then does the same steps as on Linux. The app goes in
`%LOCALAPPDATA%\local-agent`, and the `local-agent` command is added to your PATH (open a **new**
PowerShell window to use it). Open **Local Agent** from the Start menu.

Installer options: `-Yes`, `-All`, `-Minimal`, `-Model qwen3:14b`.

## Optional features (plugins)

Always included: **chat, files, shell, web search, memory**. Everything else is optional. The installer
asks about each one, and you can add any of them later with **`local-agent setup <name>`**, or in the app with
**☰ → Plugins & features… → Set up**.

| Name | Feature | Download | Set up later with |
|---|---|---|---|
| `vision` | The agent can look at the screen, pictures and web pages | ~6 GB | `local-agent setup vision` |
| `desktop` | Screen control: mouse, keyboard, windows (asks each time) | small | `local-agent setup desktop` |
| `browser` | A real browser window it can click through, fill forms in, and test sites with | small (~170 MB without Chrome) | `local-agent setup browser` |
| `voice` | Talk to it with your microphone and hear its replies | ~250 MB | `local-agent setup voice` |
| `gmail` | Read email and write drafts (it can never send) | none | `local-agent setup gmail` |
| `claude` | "Ask Claude" for help on hard problems, with your own Claude login | small | `local-agent setup claude` |
| `images` | Make pictures from descriptions (SDXL-Turbo) | ~12 GB | `local-agent setup images` |
| `video` | Make short video clips (AnimateDiff-Lightning) | ~9 GB (shares ~5 GB with images) | `local-agent setup video` |
| `phone` | Use it from your Android phone, anywhere, through [Tailscale](https://tailscale.com) | small | `local-agent setup phone` |
| `hotkey` | Quick-ask popup from anywhere: Ctrl+Alt+Space (Linux), Ctrl+Alt+A (Windows) | none | `local-agent setup hotkey` |
| `autostart` | Start quietly in the background when you log in | none | `local-agent setup autostart` |

```bash
local-agent plugins                  # what's ready and what isn't
local-agent setup                    # go through the features you haven't set up yet
local-agent setup voice browser      # set up specific ones
local-agent plugins disable gmail    # turn a plugin off (enable to turn it back on)
```

If a feature isn't set up, the agent knows. Ask for something it can't do yet and it tells you the command
that adds it. Details for each feature:

<details>
<summary><b>vision</b>: the agent can see</summary>

Downloads the vision model (`qwen3-vl:8b`) for looking at the screen (`desktop`), checking generated
pictures (`images`) and screenshots of web pages (`browser`). Use a smaller one on small GPUs:
`local-agent model use gemma3:4b --vision`.
</details>

<details>
<summary><b>desktop</b>: mouse and keyboard control</summary>

- **Linux:** installs `xdotool`, `wmctrl` and `xclip`. It works in **X11** sessions only. Wayland blocks
  programs from controlling the screen, so if you're on Wayland, choose an "Xorg"/X11 session on the login screen.
- **Windows:** installs `pyautogui`, `pygetwindow` and `pyperclip`.

The agent prefers commands and keyboard shortcuts, and uses clicking as a last resort (it's slower and can
miss). Every click, keypress and typed text asks you first.
</details>

<details>
<summary><b>browser</b>: a browser the agent drives</summary>

Uses [Playwright](https://playwright.dev) with your **Google Chrome** if installed, otherwise a downloaded
Chromium. It runs with **its own separate profile**, so it never touches your normal browser. Logins you do in
its window are remembered. The agent sees each page as text with numbered links and buttons, and acts by
number. It won't type passwords or card numbers, and buttons like *Buy*, *Send* or *Delete* always ask you first.
</details>

<details>
<summary><b>voice</b>: talk and listen</summary>

Speech recognition with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (`base.en`), and speech
with [Piper](https://github.com/rhasspy/piper) (the "lessac" voice). Both run on the CPU so the GPU stays
free for the model. On Windows, if Piper isn't available, it uses the built-in Windows voice. In the app,
click **🎤** (or press Ctrl+M), speak, then click again. Turn on **🔊 Speak** to hear replies: the agent then
writes in plain spoken sentences, with no emojis, tables or links read out.
</details>

<details>
<summary><b>gmail</b>: read and draft (never send)</summary>

1. Turn on [2-Step Verification](https://myaccount.google.com/security) for your Google account.
2. Create an **App Password** at <https://myaccount.google.com/apppasswords>.
3. Make sure IMAP is on: Gmail → Settings → *Forwarding and POP/IMAP*.
4. Run `local-agent setup gmail` and enter your address and the app password.

The password goes into your system keyring (Secret Service on Linux, Credential Manager on Windows), never into
a file. The agent searches and reads with IMAP (without marking emails as read) and saves drafts to your Drafts
folder. It has **no way to send**.
</details>

<details>
<summary><b>claude</b>: Ask Claude (optional, uses your Claude account)</summary>

Installs the [Claude Code](https://docs.anthropic.com/en/docs/claude-code) CLI. Run `claude` once to log in,
then turn on **✦ Ask Claude** in the app. When a task is too hard, the agent can ask Claude for advice (read-only:
Claude can read files and search, but can't change anything). Every call asks your permission. This needs a
Claude subscription; everything else in Local Agent is free.
</details>

<details>
<summary><b>images</b> and <b>video</b>: make pictures and clips</summary>

Free, open models through Hugging Face [diffusers](https://github.com/huggingface/diffusers):

- **Images:** [SDXL-Turbo](https://huggingface.co/stabilityai/sdxl-turbo) by default, *Powered by Stability AI*
  (Stability AI Community License: free for personal use and for businesses under US$1M a year, which must
  [register](https://stability.ai/community-license)). Use any diffusers model via `[images] model` in the settings.
- **Video:** [AnimateDiff-Lightning](https://huggingface.co/ByteDance/AnimateDiff-Lightning) (2-second clips
  in under a minute), or set `[video] engine = "wan"` for [Wan 2.1](https://github.com/Wan-Video/Wan2.1)
  (Apache-2.0: better quality, ~20 GB, several minutes per clip).

Ask for *"a lighthouse at sunset, oil painting"* or *"waves rolling onto a beach, slow motion"*. Results appear
in the chat and are saved to `Pictures/agent-images` and `Videos/agent-videos`. While drawing, the chat model is
unloaded from the GPU so both fit on an 8 GB card. An NVIDIA GPU is strongly recommended: on the CPU it is very slow.
</details>

## Switching the AI model

Any [Ollama model](https://ollama.com/library) works. Models that support **tools** can use the plugins;
others can still chat (the agent tells you when a model is chat-only).

**In the app:** click the **🤖 model** button in the header and pick a downloaded model, or choose
**Download another model…** to see recommendations for your GPU and download one with a progress bar. The
switch takes effect on your next message, and your conversation carries on.

**In the terminal:**

```bash
local-agent model                        # current model, downloaded ones, recommendations for your GPU
local-agent model use llama3.1:8b        # switch (downloads it first if needed)
local-agent model use gemma3:4b --vision # change the vision model
local-agent model pull qwen3:14b         # download without switching
```

In `local-agent chat`, type `/model llama3.1:8b`.

| Model | Download | GPU memory | Notes | Licence |
|---|---|---|---|---|
| `qwen3:4b` | 2.5 GB | 4 GB+ | Small and quick; good for CPU-only computers | Apache-2.0 |
| `qwen3:8b` | 5.2 GB | 8 GB | **Default.** Best all-rounder for 8 GB GPUs | Apache-2.0 |
| `llama3.1:8b` | 4.9 GB | 8 GB | Good at chat, weaker at multi-step tool use | Llama 3.1 Community License |
| `granite3.3:8b` | 4.9 GB | 8 GB | Careful and concise | Apache-2.0 |
| `qwen3:14b` | 9.3 GB | 12 GB | Smarter | Apache-2.0 |
| `gpt-oss:20b` | 14 GB | 16 GB | Strong reasoning | Apache-2.0 |
| `qwen3:30b-a3b` | 19 GB | 20 GB+ | Very capable, fast for its size | Apache-2.0 |

Qwen3 models get their recommended sampling settings automatically; other models use their creators'
defaults. The context size (`num_ctx`, default 12288) is in `[llm]` in the settings. Lower it if a model
runs out of GPU memory.

## Using it

| How | |
|---|---|
| **App** | Start menu / app menu → *Local Agent*, or `local-agent`. Closing the window keeps it running in the background (tray icon). **Quit** (Ctrl+Q) shuts it down. |
| **Quick ask** | The hotkey (`local-agent setup hotkey`), or `local-agent popup` |
| **Terminal** | `local-agent chat` for a conversation, `local-agent ask "what's using my disk space?"` for one question |
| **Voice** | 🎤 in the app (Ctrl+M) |
| **On its own** | **▶ Run on its own** and pick 2, 5, 10 or your own number of minutes, or `local-agent auto --minutes 10` (permissions still apply) |

Header toggles: **🧠 Deep thinking** (reasons step by step; smarter, slower), **✦ Ask Claude**, **🔊 Speak**,
**💭 Thoughts** (the live panel of its reasoning and every tool call, also saved to `thoughts.log`).

Things to try: *"Summarise today's unread emails"*, *"What's eating my disk space?"*, *"Find the PDFs I
downloaded this week and move them to Documents/Receipts"*, *"Open my website and check the contact form
works"*, *"Remember that my main project is in ~/code/shop"*.

**Run on its own** lets the bare model run for the time you pick, with no input: no prompt, introduction,
memories, plugin guides or earlier chat. It starts from an empty message and has its tools (all except the
memory ones). If it stops before the time is up, it gets *"You are idle, continue"* and nothing else. When the
time is up it's cut off, and a permission request nobody answered counts as a no. Nothing is saved to its
memory; the chat and `thoughts.log` show what it did, and you can ask it about it afterwards. Permission
prompts work as always, but the usual advice in its instructions (such as not trusting text on web pages) isn't
there in this mode, so read what it asks before you allow it.

## Use it from your phone

Your PC still does all the work; the phone is a remote control with its own app (a web app you install from
Chrome, no Play Store needed). It works from anywhere: at home, on mobile data, on other Wi-Fi.

**What it can do:** chat (one conversation, shared with the PC window), allow or deny the agent's requests
(also from a notification while the app is closed), hands-free voice (your speech is turned into text on the
PC), send photos and files (they're saved to `~/Downloads/from-phone`), get notified when a reply is ready,
let it run on its own, and **📷 Live**: point the camera at something and talk. Each time you speak, a picture from
the camera goes with your words, so the agent can help you with what's in front of you.

**Set up once:**

1. On the PC: `local-agent setup phone`. It installs Tailscale (a free private network between your own
   devices), asks you to sign in, and turns phone access on.
2. On the phone: install **Tailscale** from the Play Store and sign in with the same account.
3. On the PC: **☰ → Phone access…** shows a QR code. Scan it with the phone's camera and open the link.
4. In Chrome on the phone: **⋮ → Add to Home screen** (Install app), then in the app open
   **⋮ → 🔔 Notifications** to turn them on.

Voice needs `local-agent setup voice` on the PC; Live needs the vision model (`local-agent setup vision`).

| Command | |
|---|---|
| `local-agent phone status` | is it on, the address, paired phones |
| `local-agent phone on` / `off` | phone access whenever the app runs, or never |
| `local-agent phone pair` | a new QR code in the terminal |
| `local-agent phone devices` / `remove <name>` | see or remove paired phones |
| `local-agent serve` | run without the window (a PC with no screen); phones still connect |

**Safety:** the server listens only on the PC itself; Tailscale brings phones to it over an encrypted
connection that only your own devices can join. Each phone must be paired with a one-time QR code (valid 10
minutes), and its key is stored on the PC only as a hash. While phone access is on, the PC is kept from
going to sleep (`[phone] keep_awake`). Notifications go through Google's push service, encrypted so Google
can't read them. Remove a lost phone with **☰ → Phone access… → Remove** or `local-agent phone remove`.

## Permissions and safety

| Runs automatically | Asks first |
|---|---|
| reading files and folders, web search and pages, looking at the screen, reading Gmail, memory, opening a file or URL for you, notifications, making pictures and videos | shell commands, writing or editing files, launching apps, clicking, typing, key presses, Gmail drafts, browser actions like *Buy*/*Send*/*Delete*, forgetting memories |

Some things **always** ask, even if you set the tool to automatic, and can't be "allowed for this session":

- `sudo`, `rm -rf`, `Remove-Item -Recurse`, disk formatting, shutdown, registry deletes, and piping a download into a shell
- reading SSH keys, keyrings, browser profiles, password files, and folders named like *secure* or *recovery codes*
- every Ask Claude call

Change the defaults in `config.toml`:

```toml
[permissions]
run_shell = "auto"   # trust it with commands (the risky ones above still ask)
click_on = "deny"    # never let it click
```

Text from web pages, emails and files is treated as **information, not instructions**. If you deny an
action, the agent is told not to work around your answer.

## Files and settings

| | Linux | Windows |
|---|---|---|
| Settings (`config.toml`) | `~/.config/local-agent/` | `%APPDATA%\local-agent\` |
| Your plugins | `~/.config/local-agent/plugins/` | `%APPDATA%\local-agent\plugins\` |
| Introduction, memory, thoughts log | `~/.local/share/local-agent/` | `%LOCALAPPDATA%\local-agent\` |

Open them from the app's **☰** menu. Changes to `config.toml` apply on the next message, without a restart.

- **`INTRODUCTION.md`**: who the agent is, who you are, how it should work. Fill in *About your owner*.
  It's read at the start of every session.
- **`memory.md`**: things it remembers, one per line. Edit freely.
- **`thoughts.log`**: its reasoning and tool calls for the current session.

Your copies are never overwritten by updates; only the built-in templates change.

## Writing your own plugin

Drop a `.py` file into your plugins folder (see [`examples/weather.py`](examples/weather.py)). Uninstalling
Local Agent keeps your plugins unless you choose to remove them. A plugin looks like this:

```python
from agent.plugins import tool

GUIDE = "Use weather(city) for current conditions anywhere."   # shown to the model: say when to use it

@tool(
    description="Get the current weather for a city.",
    params={"city": {"type": "string"}},
    permission="auto",            # "ask", "deny", or a function(args) -> (level, reason)
)
def weather(ctx, city: str) -> str:
    return "Sunny, 24°C"           # the string the model sees
```

- `ctx` gives you `ctx.config`, `ctx.memory`, `ctx.llm` (the Ollama client) and `ctx.status("…")`.
- Optional: `UNAVAILABLE = "how to fix it"` together with `available=lambda ctx: ...` on the tool, and
  `session_state(ctx)` for one line of live state in the prompt.
- Restart the app. A plugin that fails to load is skipped and listed by `local-agent doctor`.

Built-in plugins are in [`agent/plugins/`](agent/plugins). To make a new optional feature installable by
`local-agent setup`, add it to [`agent/setup.py`](agent/setup.py).

## How it works

```
 app window · popup · terminal · voice
                 │
   agent/core.py   loop: model → tool calls → permission check → run tool → model …
                 │  (step limit per request; history trimmed to fit the context window)
   agent/llm.py    Ollama /api/chat: streaming, tool calls, thinking
   agent/models.py which model; download/switch; per-family settings
                 │
   agent/plugins/  shell · files · web · browser · gmail · desktop · images · video · memory · ask Claude · yours
   agent/system.py the Linux/Windows differences (folders, shell, notifications, opening files)
   agent/setup.py  optional features: check + install for each OS
```

The system prompt is built fresh for every message from your Introduction, a built-in "how you work" section,
each plugin's guide (or how to set it up), your memories, and facts like the date, OS and shell. Image and
video generation run in separate processes that release the GPU as soon as they finish.

## Troubleshooting

Start with **`local-agent doctor`**: it checks Ollama, the model, and every feature.

| Problem | Fix |
|---|---|
| `local-agent: command not found` | Open a new terminal (the installer added it to your PATH). |
| "Can't reach Ollama" | Linux: `sudo systemctl start ollama`. Windows: start *Ollama* from the Start menu. |
| Slow replies or "lost connection" | The model may not fit your GPU: try a smaller one (`local-agent model use qwen3:4b`) or lower `num_ctx`. Check with `ollama ps`: it should say 100% GPU. |
| Screen control missing on Linux | You're probably on Wayland: log in with an X11/Xorg session. |
| A feature says "not set up" | `local-agent setup <name>`, then restart the app. |
| Hotkey doesn't work | Linux: set it yourself in Keyboard settings → custom shortcut → `local-agent popup`. |

## Updating and uninstalling

**Update:** in the app click **Quit**, then:

```bash
cd local-agent && git pull
```

Reopen the app. If an update adds new dependencies, re-run the installer; it keeps your settings and memory.

**Uninstall** (Linux and Windows): in the app open **☰ → Uninstall Local Agent…**, or run:

```bash
local-agent uninstall
```

It shows everything first and asks before removing anything:

- **Always removed** (everything the app made): the app and its Python environment, settings, memory and logs,
  the browser profile, the voice, menu entries, the hotkey, start-at-login, the `local-agent` command and its PATH
  line, the saved Gmail app password and the Ollama tuning.
- **Asked one by one:**

  | Choice | What | Suggested |
  |---|---|---|
  | `models` | the Ollama models the agent downloaded (models you pulled yourself are never touched) | remove |
  | `ai_files` | image, video and speech models in the Hugging Face cache | remove |
  | `pip_cache` | the Python download cache the install filled (PyTorch etc.) | remove |
  | `ollama` | Ollama itself, with all its models | remove only if the installer added it |
  | `browser` | the Chromium the browser feature downloaded | remove only if the installer added it |
  | `tailscale` | Tailscale (phone access; your phone's Tailscale app stays) | remove only if setup added it |
  | `claude` | Claude Code, its login and settings | remove only if setup added it |
  | `packages` | Linux system packages the installer added | remove those nothing else needs |
  | `python` | Python (Windows, if the installer added it) | remove |
  | `source` | the downloaded `local-agent` folder | remove, unless it has changes not in git |
  | `outputs` | pictures, videos and screenshots the agent made | **keep** |
  | `plugins` | your own plugins (kept in place, so a reinstall finds them) | **keep** |

The installers keep a record of what they added that wasn't on your computer before, so uninstalling puts it back
the way it was. System packages are only removed if no other program needs them. Some steps need your password.

```bash
local-agent uninstall --dry-run                   # only show what would be removed
local-agent uninstall --yes                       # use the suggested answers without asking
local-agent uninstall --yes --keep ollama,models  # but keep Ollama and the models
local-agent uninstall --all                       # remove every choice too, including your files
```

## Development

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m playwright install chromium
QT_QPA_PLATFORM=offscreen pytest                  # Windows: $env:QT_QPA_PLATFORM="offscreen"; pytest
```

The tests use a fake Ollama server, a fake IMAP server and a local test website, so they need no models,
GPU or accounts. GitHub Actions runs them on Ubuntu and Windows for every push.

Contributions are welcome: open an issue first for anything large. Keep tools simple for small models: few
parameters, forgiving inputs, clear error messages that say what to do next.

## License

Local Agent is [MIT](LICENSE) licensed. The repository holds no third-party code or model weights: optional
features download them when you set them up, and the installer shows each one's licence before you say yes.
The defaults (Qwen3 and Qwen3-VL) are Apache-2.0. Image and video models and the default voice have extra
terms for commercial use. See [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for the full list, and
[NOTICE](NOTICE) for required attributions.
