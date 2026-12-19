"""Command line entry point:  local-agent [gui|popup|chat|ask|doctor|setup-gmail]"""
from __future__ import annotations

import argparse
import getpass
import shutil
import sys
from pathlib import Path

from . import config as cfg


def cmd_chat(args) -> int:
    from .core import Agent
    agent = Agent()
    name = agent.config.get("agent.name")
    print(f"{name} (local, {agent.config.get('llm.model')}). Type /quit to exit, /new for a new chat, "
          f"/claude on|off, /think on|off.\n")
    while True:
        try:
            text = input("you › ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not text:
            continue
        if text in ("/quit", "/exit"):
            return 0
        if text == "/new":
            agent.reset()
            continue
        if text.startswith(("/claude", "/think")):
            key = "escalation.enabled" if text.startswith("/claude") else "agent.think"
            agent.config.set(key, text.endswith("on"))
            print(f"  {key} = {agent.config.get(key)}")
            continue
        print(f"{name} › ", end="", flush=True)
        try:
            agent.run(text)
        except KeyboardInterrupt:
            agent.stop()
        print("\n")


def cmd_ask(args) -> int:
    from .core import Agent
    Agent(reset_thoughts=False).run(" ".join(args.text))
    print()
    return 0


def cmd_auto(args) -> int:
    """Autonomous mode in the terminal: the agent picks its own tasks. Ctrl+C stops it."""
    from .core import Agent
    agent = Agent()
    print("Running on its own. It still asks before risky actions. Ctrl+C to stop.")
    try:
        agent.autonomous(args.rounds, on_round=lambda i, n, label: print(f"\n\n━━ {label} ━━"))
    except KeyboardInterrupt:
        agent.stop()
    print()
    return 0


def _gentle(cmd: list[str]) -> list[str]:
    """Run big installs/downloads at low CPU and disk priority so the desktop stays responsive."""
    pre = ["nice", "-n", "15"] if shutil.which("nice") else []
    if shutil.which("ionice"):
        pre += ["ionice", "-c", "2", "-n", "7"]
    return pre + cmd


IMAGE_PACKAGES = ["torch>=2.2", "diffusers>=0.27", "transformers>=4.40", "accelerate>=0.30", "safetensors>=0.4"]


def cmd_setup_images(args) -> int:
    """Install the image-generation libraries into the app's venv and download the model once."""
    import subprocess
    from .config import Config
    model = Config().get("images.model", "stabilityai/sdxl-turbo")
    print("Image generation uses free, open-source software (PyTorch + Hugging Face diffusers)")
    print(f"and the free model {model}. Download: about 5 GB of libraries + about 7 GB of model.\n")
    if not args.yes and input("Continue? [y/N] ").strip().lower()[:1] != "y":
        return 1
    if subprocess.call(_gentle([sys.executable, "-m", "pip", "install", "--upgrade", *IMAGE_PACKAGES])) != 0:
        print("\n✘ Installing the libraries failed (see above). Check your internet and disk space.")
        return 1
    print(f"\nDownloading {model}… (progress bars below; this can take a while, the desktop stays usable)")
    code = subprocess.call(_gentle([sys.executable, "-m", "agent.imagegen", "--download", "--model", model]))
    print("\n✔ Image generation is ready. Restart the app (Quit, then reopen) to use it." if code == 0 else
          "\n✘ The model download failed (see above). Run this command again to retry.")
    return code


VIDEO_PACKAGES = IMAGE_PACKAGES + ["diffusers>=0.33", "imageio>=2.34", "imageio-ffmpeg>=0.5", "ftfy>=6.1"]


def cmd_setup_video(args) -> int:
    """Install the video libraries into the app's venv and download the video model once."""
    import subprocess
    from .config import Config
    conf = Config()
    engine = conf.get("video.engine", "animatediff")
    size = "about 20 GB (Wan 2.1)" if engine == "wan" else "about 4 GB (AnimateDiff-Lightning + a Stable Diffusion 1.5 model)"
    print("Video generation uses free, open-source software (PyTorch + Hugging Face diffusers).")
    print(f"Download: about 5 GB of libraries (shared with image generation) + {size}.\n")
    if not args.yes and input("Continue? [y/N] ").strip().lower()[:1] != "y":
        return 1
    if subprocess.call(_gentle([sys.executable, "-m", "pip", "install", "--upgrade", *VIDEO_PACKAGES])) != 0:
        print("\n✘ Installing the libraries failed (see above). Check your internet and disk space.")
        return 1
    cmd = [sys.executable, "-m", "agent.videogen", "--download", "--engine", engine]
    if conf.get("video.base_model"):
        cmd += ["--base-model", conf.get("video.base_model")]
    code = subprocess.call(_gentle(cmd))
    print("\n✔ Video generation is ready. Restart the app (Quit, then reopen) to use it." if code == 0 else
          "\n✘ The model download failed (see above). Run this command again to retry.")
    return code


def cmd_doctor(args) -> int:
    from .core import Agent
    from .llm import LLMError
    cfg.ensure_user_files()
    conf = cfg.Config.load()
    ok = True

    def check(label, good, hint=""):
        nonlocal ok
        ok &= bool(good)
        print(f"  {'✔' if good else '✘'} {label}" + ("" if good else f"  → {hint}"))

    print("Local Agent doctor\n")
    try:
        from .llm import Ollama
        models = Ollama(conf.get("llm.host")).ping()
        check("Ollama is running", True)
        for key in ("llm.model", "llm.vision_model"):
            m = conf.get(key)
            check(f"model {m} installed", any(x == m or x == f"{m}:latest" for x in models), f"ollama pull {m}")
    except LLMError as e:
        check("Ollama is running", False, str(e))
    for tool_, why in (("xdotool", "desktop control"), ("wmctrl", "window list"), ("xclip", "clipboard"),
                       ("notify-send", "notifications"), ("aplay", "audio playback"), ("piper", "voice output")):
        check(f"{tool_} ({why})", shutil.which(tool_), "run install.sh, or see README")
    from pathlib import Path
    voice = Path(conf.get("voice.piper_voice", "")).expanduser()
    check("Piper voice file", voice.is_file(), f"missing {voice}: re-run install.sh")
    check("claude CLI (Ask-Claude collaboration)", shutil.which(conf.get("escalation.command", "claude")),
          "install: curl -fsSL https://claude.ai/install.sh | bash")
    claude_dir = Path.home() / ".claude"
    if shutil.which("claude"):
        check("claude logged in", (claude_dir / ".credentials.json").exists() or (Path.home() / ".claude.json").exists(),
              "run `claude` once in a terminal and log in")
    for mod, why in (("PySide6", "GUI"), ("faster_whisper", "voice input"), ("sounddevice", "microphone"),
                     ("playwright", "browser plugin")):
        try:
            __import__(mod)
            check(f"python: {mod} ({why})", True)
        except ImportError:
            check(f"python: {mod} ({why})", False, "pip install -e '.[gui,voice]'")
    chrome = shutil.which("google-chrome") or shutil.which("google-chrome-stable")
    pw_chromium = list((Path.home() / ".cache/ms-playwright").glob("chromium-*"))
    check("browser for the browser plugin" + (" (Google Chrome)" if chrome else " (Playwright Chromium)" if pw_chromium else ""),
          chrome or pw_chromium, "install Google Chrome, or: ~/.local/share/local-agent/venv/bin/playwright install chromium")
    from .plugins.images import _installed
    check("image generation (optional)", _installed(), "local-agent setup-images")
    from .plugins.video import _installed as _video_installed
    check("video generation (optional)", _video_installed(), "local-agent setup-video")
    from .plugins.gmail import _password
    addr = conf.get("gmail.address")
    check("Gmail configured", addr and _password(addr), "local-agent setup-gmail")
    agent = Agent(conf, reset_thoughts=False)
    print(f"\n  Plugins loaded: {', '.join(agent.registry.plugins)}")
    for n, e in agent.registry.errors.items():
        print(f"  ✘ plugin {n}: {e}")
    print(f"  Files: {cfg.CONFIG_FILE}\n         {cfg.INTRO_FILE}\n         {cfg.MEMORY_FILE}\n         {cfg.THOUGHTS_FILE}")
    return 0 if ok else 1


def cmd_setup_gmail(args) -> int:
    import keyring

    from .plugins.gmail import KEYRING_SERVICE
    cfg.ensure_user_files()
    print("Gmail setup (read + drafts only; the agent can never send).\n"
          "1. Turn on 2-Step Verification for your Google account.\n"
          "2. Create an App Password at https://myaccount.google.com/apppasswords\n"
          "3. Make sure IMAP is enabled: Gmail → Settings → Forwarding and POP/IMAP.\n")
    addr = input("Gmail address: ").strip()
    pw = getpass.getpass("App password (16 letters, input hidden): ").replace(" ", "")
    import imaplib
    try:
        m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
        m.login(addr, pw)
        m.logout()
    except Exception as e:
        print(f"Login failed: {e}")
        return 1
    keyring.set_password(KEYRING_SERVICE, addr, pw)
    text = cfg.CONFIG_FILE.read_text(encoding="utf-8")
    import re
    text = re.sub(r'(?m)^address\s*=\s*".*?"', f'address = "{addr}"', text, count=1)
    cfg.CONFIG_FILE.write_text(text, encoding="utf-8")
    print("✔ Logged in. Password saved in your system keyring; address saved in config.toml.")
    return 0


def _fix_path() -> None:
    """Apps started from the menu don't get ~/.local/bin on PATH; add it (and our venv) so
    tools like `claude` and `piper` are found however the agent was launched."""
    import os
    from pathlib import Path
    extra = [str(Path(sys.executable).parent), str(Path.home() / ".local/bin")]
    parts = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join([d for d in extra if d not in parts] + parts)


def main(argv=None) -> int:
    import logging
    _fix_path()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="local-agent", description="Your personal local AI agent.")
    sub = p.add_subparsers(dest="cmd")
    g = sub.add_parser("gui", help="open the chat window (default)")
    g.add_argument("--hidden", action="store_true", help="start in the background (e.g. at login)")
    sub.add_parser("popup", help="quick-ask popup (bind to a hotkey)")
    sub.add_parser("chat", help="chat in the terminal")
    a = sub.add_parser("ask", help="one-shot question from the terminal")
    a.add_argument("text", nargs="+")
    au = sub.add_parser("auto", help="let the agent run on its own (it picks its own tasks)")
    au.add_argument("--rounds", type=int, default=None, help="tasks before it wraps up (default: config, 5)")
    sub.add_parser("doctor", help="check that everything is installed")
    sub.add_parser("setup-gmail", help="connect your Gmail (read + drafts)")
    si = sub.add_parser("setup-images", help="install free image generation (about 12 GB)")
    si.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    sv = sub.add_parser("setup-video", help="install free video generation")
    sv.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    args = p.parse_args(argv)
    if args.cmd in (None, "gui"):
        from .ui.main_window import run_gui
        return run_gui(start_hidden=getattr(args, "hidden", False))
    if args.cmd == "popup":
        from .ui.popup import run_popup
        return run_popup()
    return {"chat": cmd_chat, "ask": cmd_ask, "auto": cmd_auto, "doctor": cmd_doctor, "setup-gmail": cmd_setup_gmail,
            "setup-images": cmd_setup_images, "setup-video": cmd_setup_video}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
