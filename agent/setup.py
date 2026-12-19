"""Optional features ("plugins you set up"): what each one needs, how to check it, and how to install it.

One list drives everything: the installers' questions, `local-agent setup [name]`, `local-agent plugins`,
and the hints the agent gives when a plugin isn't set up. Works on Linux and Windows.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config as cfg
from .system import IS_LINUX, IS_WINDOWS, chrome_path, is_wayland, venv_bin

# --------------------------------------------------------------------------- small helpers


def say(msg: str) -> None:
    print(f"\n==> {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"  ! {msg}", flush=True)


def ask(question: str, default: bool = True) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    try:
        a = input(f"{question} {hint} ").strip().lower()
    except EOFError:
        return default
    return default if not a else a.startswith("y")


def _gentle(cmd: list[str]) -> list[str]:
    """Big installs/downloads at low CPU and disk priority, so the desktop stays responsive (Linux)."""
    if not IS_LINUX:
        return cmd
    pre = ["nice", "-n", "15"] if shutil.which("nice") else []
    if shutil.which("ionice"):
        pre += ["ionice", "-c", "2", "-n", "7"]
    return pre + cmd


def run(cmd: list[str], gentle: bool = False) -> bool:
    print("  $ " + " ".join(cmd), flush=True)
    try:
        return subprocess.call(_gentle(cmd) if gentle else cmd) == 0
    except OSError as e:
        warn(f"couldn't run {cmd[0]}: {e}")
        return False


def pip(*packages: str, extra: list[str] | None = None) -> bool:
    return run([sys.executable, "-m", "pip", "install", "--upgrade", *(extra or []), *packages], gentle=True)


def has_module(*names: str) -> bool:
    import importlib.util
    return all(importlib.util.find_spec(n) is not None for n in names)


# Linux package names per package manager (Windows doesn't need any of these).
_PKG_NAMES = {
    "apt": {"portaudio": "libportaudio2", "notify": "libnotify-bin", "poppler": "poppler-utils"},
    "dnf": {"portaudio": "portaudio", "notify": "libnotify", "poppler": "poppler-utils"},
    "pacman": {"portaudio": "portaudio", "notify": "libnotify", "poppler": "poppler"},
    "zypper": {"portaudio": "portaudio", "notify": "libnotify-tools", "poppler": "poppler-tools"},
}


def system_packages(*names: str) -> bool:
    """Install Linux packages with the distro's package manager (asks for the sudo password)."""
    if not IS_LINUX:
        return True
    for mgr, install in (("apt-get", ["apt-get", "install", "-y"]), ("dnf", ["dnf", "install", "-y"]),
                         ("pacman", ["pacman", "-S", "--needed", "--noconfirm"]), ("zypper", ["zypper", "install", "-y"])):
        if shutil.which(mgr):
            table = _PKG_NAMES["apt" if mgr == "apt-get" else mgr]
            pkgs = [table.get(n, n) for n in names]
            print(f"  (needs your password for: {' '.join(pkgs)})")
            return _recording_packages(lambda: run(["sudo", *install, *pkgs]))
    warn(f"No known package manager found. Install these yourself: {' '.join(names)}")
    return False


def _recording_packages(install: Callable[[], bool]) -> bool:
    """Run an install and remember which system packages it added, so `local-agent uninstall` can remove them."""
    from .uninstall import installed_packages, record
    before = installed_packages()
    ok = install()
    if before:
        record("system_packages", sorted(installed_packages() - before))
    return ok


def ollama_host() -> str:
    return str(cfg.Config.load().get("llm.host", "http://127.0.0.1:11434"))


def pull_model(name: str) -> bool:
    from .models import ModelError, pull
    last = [""]

    def progress(status: str, frac: float | None):
        line = f"  {status}" + (f" {frac * 100:5.1f}%" if frac is not None else "")
        if line != last[0]:
            print("\r" + line.ljust(60), end="", flush=True)
            last[0] = line
    try:
        pull(ollama_host(), name, progress)
        print()
        return True
    except ModelError as e:
        print()
        warn(str(e))
        return False


def model_installed(name: str) -> bool:
    from .models import ModelError, is_installed
    try:
        return bool(name) and is_installed(ollama_host(), name)
    except ModelError:
        return False


def download(url: str, dest: Path) -> bool:
    import httpx
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            done = 0
            with tmp.open("wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        print(f"\r  {dest.name}: {done * 100 // total}%", end="", flush=True)
        print()
        tmp.replace(dest)
        return True
    except Exception as e:  # noqa: BLE001 - report any network/disk problem the same way
        print()
        warn(f"couldn't download {url}: {e}")
        tmp.unlink(missing_ok=True)
        return False


def torch_for_this_pc() -> bool:
    """PyTorch with GPU support. On Linux, PyPI's build already includes CUDA; on Windows it doesn't."""
    if has_module("torch"):
        return True
    if IS_WINDOWS and shutil.which("nvidia-smi"):
        return pip("torch", extra=["--index-url", "https://download.pytorch.org/whl/cu126"])
    return pip("torch")


# --------------------------------------------------------------------------- features


@dataclass
class Feature:
    name: str                      # `local-agent setup <name>`
    title: str
    what: str
    size: str
    plugins: list[str]
    check: Callable[[], bool]
    install: Callable[[bool], bool]  # install(assume_yes) -> success
    default: bool = True             # suggested answer in the installer
    note: str = ""                   # shown with the status (e.g. Wayland limitation)
    extra: list[str] = field(default_factory=list)  # pip extras with the same packages (see pyproject.toml)
    license: str = ""              # licence of what it downloads, shown before you say yes (THIRD_PARTY_LICENSES.md)


# ---- vision model
def _vision_ok() -> bool:
    return model_installed(cfg.Config.load().get("llm.vision_model", ""))


def _vision_install(yes: bool) -> bool:
    name = cfg.Config.load().get("llm.vision_model") or "qwen3-vl:8b"
    say(f"Downloading the vision model {name}…")
    return pull_model(name)


# ---- desktop control
def _desktop_ok() -> bool:
    from .plugins.desktop import _has_display
    return _has_display()


def _desktop_install(yes: bool) -> bool:
    if IS_WINDOWS:
        say("Installing mouse/keyboard control (pyautogui)…")
        return pip("pyautogui>=0.9.54", "pygetwindow>=0.0.9", "pyperclip>=1.8")
    say("Installing xdotool, wmctrl and xclip…")
    ok = system_packages("xdotool", "wmctrl", "xclip")
    if is_wayland():
        warn("You're in a Wayland session, which blocks other programs from controlling the screen. To use this "
             "feature, log out and choose an X11 / 'Xorg' session on the login screen.")
    return ok


# ---- browser
def _playwright_chromium() -> bool:
    base = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")) if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") else (
        Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright" if IS_WINDOWS else Path.home() / ".cache/ms-playwright")
    return any(base.glob("chromium-*")) if base.is_dir() else False


def _browser_ok() -> bool:
    return has_module("playwright") and bool(chrome_path() or _playwright_chromium())


def _browser_install(yes: bool) -> bool:
    say("Installing Playwright (lets the agent drive a browser window)…")
    if not pip("playwright>=1.44"):
        return False
    if chrome_path():
        print("  Google Chrome found: the agent will use it, with its own separate profile.")
        return True
    say("Google Chrome not found: downloading Chromium for the agent (~170 MB)…")
    had = _playwright_chromium()
    ok = run([sys.executable, "-m", "playwright", "install", "chromium"], gentle=True)
    if ok and not had:
        from .uninstall import record
        record("playwright_chromium", True)
    if ok and IS_LINUX and shutil.which("apt-get"):
        _recording_packages(lambda: run(["sudo", sys.executable, "-m", "playwright", "install-deps", "chromium"]))
    return ok


# ---- voice
def _voice_file() -> Path:
    from .voice import default_voice
    v = cfg.Config.load().get("voice.piper_voice", "")
    return Path(v).expanduser() if v else default_voice()


def _voice_ok() -> bool:
    return has_module("faster_whisper", "sounddevice") and (IS_WINDOWS or _voice_file().is_file())


PIPER_VOICE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/"


def _voice_install(yes: bool) -> bool:
    if IS_LINUX:
        say("Installing audio libraries…")
        system_packages("portaudio", "espeak-ng")
    say("Installing speech recognition (faster-whisper) and the Piper voice…")
    if not pip("faster-whisper>=1.0", "sounddevice>=0.4", "numpy>=1.26", "piper-tts>=1.2"):
        return False
    say("Downloading the Whisper 'base.en' speech model (~150 MB)…")
    run([sys.executable, "-c", "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', "
                               "compute_type='int8')"], gentle=True)
    say("Downloading the Piper 'lessac' voice (~60 MB)…")
    voice = _voice_file()
    ok = True
    for suffix in ("", ".json"):
        target = Path(str(voice) + suffix)
        if not target.exists():
            ok &= download(PIPER_VOICE_URL + "en_US-lessac-medium.onnx" + suffix, target)
    if not ok:
        warn("Voice output will use " + ("Windows' built-in voice" if IS_WINDOWS else "espeak") + " until this works.")
    return True


# ---- phone
PHONE_PACKAGES = ["qrcode>=7.4", "pywebpush>=2.0"]


def _phone_ok() -> bool:
    from .remote import tailscale
    return has_module("qrcode", "pywebpush") and tailscale.running()


def _phone_install(yes: bool) -> bool:
    import getpass

    from .remote import tailscale
    from .uninstall import record
    say("Installing the phone app's parts (QR codes for pairing, notifications)…")
    if not pip(*PHONE_PACKAGES):
        return False
    if not tailscale.exe():
        say("Installing Tailscale: a free, private network between your own devices (no router changes)…")
        if IS_WINDOWS:
            run(["winget", "install", "-e", "--id", "Tailscale.Tailscale", "--accept-package-agreements",
                 "--accept-source-agreements"])
        else:
            run(["bash", "-c", "curl -fsSL https://tailscale.com/install.sh | sh"])
        if not tailscale.exe():
            warn("Install Tailscale from https://tailscale.com/download, then run: local-agent setup phone")
            return False
        record("tailscale", True)
    me = getpass.getuser()
    if not tailscale.running():
        say("Sign in to Tailscale (a free account). Use the same account on your phone. Open the link it shows:")
        run((["sudo", tailscale.exe(), "up", f"--operator={me}"]) if IS_LINUX else [tailscale.exe(), "up"])
    elif IS_LINUX:   # lets the app turn its HTTPS address on and off without sudo
        run(["sudo", tailscale.exe(), "set", f"--operator={me}"])
    if not tailscale.running():
        warn("Tailscale isn't connected yet. Sign in, then run: local-agent setup phone")
        return False
    port = int(cfg.Config.load().get("phone.port", 8765))
    say("Giving this PC a private HTTPS address for your phone (only your own devices can open it)…")
    print("  If it asks you to enable HTTPS for your tailnet, open the link, click Enable, and it carries on.")
    if not run([tailscale.exe(), "serve", "--bg", "--https=443", f"http://127.0.0.1:{port}"]):
        warn("Couldn't set up the HTTPS address. Run `local-agent setup phone` again after enabling HTTPS.")
        return False
    cfg.save_setting("phone", "enabled", True)
    print(f"\n  ✔ Your PC's address for the phone: {tailscale.url()}\n"
          "  On your phone:\n"
          "    1. Install Tailscale from the Play Store and sign in with the same account.\n"
          "    2. On the PC, open Local Agent → ☰ → Phone access… and scan the QR code with the phone's camera\n"
          "       (or run: local-agent phone pair).\n"
          "    3. In Chrome on the phone: ⋮ → Add to Home screen (Install app), then turn on notifications.\n"
          "  Restart Local Agent on the PC if it's open (Quit, then reopen).")
    return True


# ---- gmail
def _gmail_ok() -> bool:
    from .plugins.gmail import _password
    addr = cfg.Config.load().get("gmail.address")
    return bool(addr and _password(addr))


def _gmail_install(yes: bool) -> bool:
    from .__main__ import cmd_setup_gmail
    if yes and not sys.stdin.isatty():
        warn("Gmail needs your address and an app password: run `local-agent setup gmail` in a terminal.")
        return False
    return cmd_setup_gmail(None) == 0


# ---- Claude Code
def claude_cli() -> str:
    found = shutil.which(cfg.Config.load().get("escalation.command", "claude"))
    if found:
        return found
    for p in (Path.home() / ".local/bin/claude", Path.home() / ".local/bin/claude.exe",
              Path.home() / ".claude/local/claude"):
        if p.exists():
            return str(p)
    return ""


def _claude_ok() -> bool:
    return bool(claude_cli())


def _claude_install(yes: bool) -> bool:
    say("Installing the Claude Code CLI (uses YOUR Claude account; needs a Claude subscription)…")
    had = bool(claude_cli())
    if IS_WINDOWS:
        ok = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                  "irm https://claude.ai/install.ps1 | iex"])
    else:
        ok = run(["bash", "-c", "curl -fsSL https://claude.ai/install.sh | bash"])
    if ok and not had:
        from .uninstall import record
        record("claude", True)
    if ok:
        print("  Next: run `claude` once in a terminal and log in. Then switch on '✦ Ask Claude' in the app.")
    return ok


# ---- images / video
IMAGE_PACKAGES = ["diffusers>=0.27", "transformers>=4.40", "accelerate>=0.30", "safetensors>=0.4"]
VIDEO_PACKAGES = ["diffusers>=0.33", "transformers>=4.40", "accelerate>=0.30", "safetensors>=0.4",
                  "imageio>=2.34", "imageio-ffmpeg>=0.5", "ftfy>=6.1"]


def _images_ok() -> bool:
    from .plugins.images import _installed
    return _installed()


def _images_install(yes: bool) -> bool:
    model = cfg.Config.load().get("images.model", "stabilityai/sdxl-turbo")
    say(f"Installing image generation (PyTorch + diffusers) and downloading {model}…")
    if not (torch_for_this_pc() and pip(*IMAGE_PACKAGES)):
        return False
    return run([sys.executable, "-m", "agent.imagegen", "--download", "--model", model], gentle=True)


def _video_ok() -> bool:
    from .plugins.video import _installed
    return _installed()


def _video_install(yes: bool) -> bool:
    conf = cfg.Config.load()
    engine = conf.get("video.engine", "animatediff")
    say(f"Installing video generation (PyTorch + diffusers) and downloading the '{engine}' model…")
    if not (torch_for_this_pc() and pip(*VIDEO_PACKAGES)):
        return False
    cmd = [sys.executable, "-m", "agent.videogen", "--download", "--engine", engine]
    if conf.get("video.base_model"):
        cmd += ["--base-model", conf.get("video.base_model")]
    return run(cmd, gentle=True)


# ---- app menu entry, hotkey, autostart
_keep_app: list = []  # the Qt app made for painting the icon, kept alive for the rest of the process


def _icon_file() -> Path:
    """The app icon as a file the desktop can use (.svg on Linux, .ico on Windows)."""
    from importlib import resources
    svg = resources.files("agent.ui").joinpath("icon.svg").read_bytes()
    cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        p = cfg.DATA_DIR / "icon.svg"
        p.write_bytes(svg)
        return p
    p = cfg.DATA_DIR / "icon.ico"
    try:
        import io

        from PIL import Image
        from PySide6.QtCore import QBuffer, QByteArray
        from PySide6.QtGui import QGuiApplication, QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        if QGuiApplication.instance() is None:
            # A full QApplication, so windows opened later in the same process still work.
            from PySide6.QtWidgets import QApplication
            _keep_app.append(QApplication([]))
        img = QImage(256, 256, QImage.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        QSvgRenderer(QByteArray(svg)).render(painter)
        painter.end()
        buf = QBuffer()
        buf.open(QBuffer.WriteOnly)
        img.save(buf, "PNG")
        Image.open(io.BytesIO(bytes(buf.data()))).save(p, sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
    except Exception as e:  # noqa: BLE001 - an icon is nice to have, not essential
        warn(f"couldn't make the icon ({e}); shortcuts will use the default icon.")
    return p


def _app_command(*args: str) -> tuple[str, list[str]]:
    """(program, arguments) that start the app without a console window."""
    if IS_WINDOWS:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        return str(pyw if pyw.exists() else sys.executable), ["-m", "agent", *args]
    return venv_bin("local-agent") or "local-agent", list(args)


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def windows_shortcut(path: Path, target: str, args: list[str], icon: Path | None = None, hotkey: str = "") -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    arguments = " ".join(f'"{a}"' if " " in a else a for a in args)
    script = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(path)}); "
              f"$s.TargetPath = {_ps_quote(target)}; $s.Arguments = {_ps_quote(arguments)}; "
              f"$s.WorkingDirectory = {_ps_quote(Path.home())}; $s.Description = 'Local Agent'; "
              + (f"$s.IconLocation = {_ps_quote(icon)}; " if icon and icon.exists() else "")
              + (f"$s.Hotkey = {_ps_quote(hotkey)}; " if hotkey else "") + "$s.Save()")
    return run(["powershell", "-NoProfile", "-Command", script])


def _start_menu() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"


def _linux_desktop_file() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "applications/local-agent.desktop"


def _desktop_entry(args: list[str], name: str = "Local Agent") -> str:
    prog, a = _app_command(*args)
    return ("[Desktop Entry]\nType=Application\nName=" + name + "\nComment=Your personal local AI agent\n"
            f"Exec={prog} {' '.join(a)}\nIcon={_icon_file()}\nTerminal=false\nCategories=Utility;\n")


def _menu_ok() -> bool:
    return (_start_menu() / "Local Agent.lnk").exists() if IS_WINDOWS else _linux_desktop_file().exists()


def _menu_install(yes: bool) -> bool:
    say("Adding Local Agent to your " + ("Start menu" if IS_WINDOWS else "app menu") + "…")
    if IS_WINDOWS:
        prog, args = _app_command("gui")
        return windows_shortcut(_start_menu() / "Local Agent.lnk", prog, args, _icon_file())
    f = _linux_desktop_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(_desktop_entry(["gui"]), encoding="utf-8")
    return True


def _autostart_file() -> Path:
    if IS_WINDOWS:
        return _start_menu() / "Startup/Local Agent.lnk"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart/local-agent.desktop"


def _autostart_install(yes: bool) -> bool:
    say("Starting Local Agent in the background when you log in…")
    if IS_WINDOWS:
        prog, args = _app_command("gui", "--hidden")
        return windows_shortcut(_autostart_file(), prog, args, _icon_file())
    f = _autostart_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(_desktop_entry(["gui", "--hidden"]), encoding="utf-8")
    return True


WINDOWS_HOTKEY = "CTRL+ALT+A"
LINUX_HOTKEY = "<Primary><Alt>space"


def _hotkey_ok() -> bool:
    if IS_WINDOWS:
        return (_start_menu() / "Local Agent Quick Ask.lnk").exists()
    return "local-agent" in _gsettings_custom_commands()


def _gsettings_custom_commands() -> str:
    """All custom-shortcut commands (Cinnamon or GNOME), as one string."""
    if not shutil.which("dconf"):
        return ""
    out = []
    for base in ("/org/cinnamon/desktop/keybindings/custom-keybindings/",
                 "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"):
        r = subprocess.run(["dconf", "dump", base], capture_output=True, text=True)
        out.append(r.stdout)
    return "\n".join(out)


def _hotkey_install(yes: bool) -> bool:
    if IS_WINDOWS:
        say("Adding the Ctrl+Alt+A shortcut for the quick-ask popup…")
        prog, args = _app_command("popup")
        return windows_shortcut(_start_menu() / "Local Agent Quick Ask.lnk", prog, args, _icon_file(), WINDOWS_HOTKEY)
    prog, args = _app_command("popup")
    command = f"{prog} {' '.join(args)}"
    say("Binding Ctrl+Alt+Space to the quick-ask popup…")
    if shutil.which("gsettings"):
        schemas = subprocess.run(["gsettings", "list-schemas"], capture_output=True, text=True).stdout
        if "org.cinnamon.desktop.keybindings" in schemas:
            return _bind_cinnamon(command)
        if "org.gnome.settings-daemon.plugins.media-keys" in schemas:
            return _bind_gnome(command)
    warn("Couldn't set the shortcut automatically on this desktop. Add one yourself in your keyboard settings: "
         f"Ctrl+Alt+Space → {command}")
    return False


def _bind_cinnamon(command: str) -> bool:
    import ast
    base = "/org/cinnamon/desktop/keybindings/custom-keybindings"
    raw = subprocess.run(["gsettings", "get", "org.cinnamon.desktop.keybindings", "custom-list"],
                         capture_output=True, text=True).stdout.strip().removeprefix("@as ")
    items = ast.literal_eval(raw) if raw else []

    def read(k, key):
        return subprocess.run(["dconf", "read", f"{base}/{k}/{key}"], capture_output=True, text=True).stdout.strip()
    slot = next((k for k in items if "local-agent" in read(k, "command")), None)
    if slot is None:
        n = 0
        while f"custom{n}" in items or read(f"custom{n}", "command"):
            n += 1
        slot = f"custom{n}"
        items.append(slot)
    for key, val in (("name", "'Local Agent quick ask'"), ("command", repr(command)), ("binding", f"['{LINUX_HOTKEY}']")):
        subprocess.run(["dconf", "write", f"{base}/{slot}/{key}", val], check=True)
    subprocess.run(["gsettings", "set", "org.cinnamon.desktop.keybindings", "custom-list", str(items)], check=True)
    return True


def _bind_gnome(command: str) -> bool:
    import ast
    schema = "org.gnome.settings-daemon.plugins.media-keys"
    base = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"
    raw = subprocess.run(["gsettings", "get", schema, "custom-keybindings"], capture_output=True,
                         text=True).stdout.strip().removeprefix("@as ")
    items = ast.literal_eval(raw) if raw else []
    path = next((p for p in items if "local-agent" in p), f"{base}/local-agent/")
    if path not in items:
        items.append(path)
    subprocess.run(["gsettings", "set", schema, "custom-keybindings", str(items)], check=True)
    rel = f"{schema}.custom-keybinding:{path}"
    for key, val in (("name", "Local Agent quick ask"), ("command", command), ("binding", LINUX_HOTKEY)):
        subprocess.run(["gsettings", "set", rel, key, val], check=True)
    return True


FEATURES: list[Feature] = [
    Feature("menu", "App menu entry", "Puts Local Agent in your " + ("Start menu" if IS_WINDOWS else "applications menu")
            + ".", "none", [], _menu_ok, _menu_install),
    Feature("vision", "Vision model", "Lets the agent see: look at the screen, check pictures and web pages.",
            "about 6 GB", ["desktop", "images"], _vision_ok, _vision_install,
            license="Qwen3-VL: Apache-2.0 (free, including commercial use)."),
    Feature("desktop", "Screen control", "Lets the agent move the mouse, type and press keys in other apps "
            "(it asks you first each time). Needs the vision model.",
            "small" if IS_WINDOWS else "small (xdotool, wmctrl, xclip)", ["desktop"], _desktop_ok, _desktop_install,
            license="Open source (xdotool/wmctrl/xclip, or pyautogui on Windows): free to use.",
            note="" if IS_WINDOWS else "Linux: works in X11 sessions only (Wayland blocks it)."),
    Feature("browser", "Browser", "A real browser window the agent can drive: click, fill forms, read pages, test "
            "websites. Uses Google Chrome if you have it.", "small (or ~170 MB if Chrome isn't installed)",
            ["browser"], _browser_ok, _browser_install, extra=["browser"],
            license="Playwright: Apache-2.0; Chromium: BSD-style. Free to use."),
    Feature("voice", "Voice", "Talk to the agent with your microphone and hear its replies (all on this computer).",
            "about 250 MB", [], _voice_ok, _voice_install, extra=["voice"],
            license="faster-whisper and Whisper model: MIT; Piper: GPL-3.0 (run as a separate program); "
            "the Lessac voice: Blizzard 2013 Lessac licence, check it before commercial use."),
    Feature("phone", "Phone app", "Use the agent from your Android phone, from anywhere: chat, hands-free voice, a "
            "live camera view, photos and files, approvals and notifications. Your PC still does the work.",
            "small (plus Tailscale, about 30 MB)", [], _phone_ok, _phone_install, default=False, extra=["phone"],
            note="Needs the free Tailscale app on your phone too, signed in to the same account.",
            license="Tailscale client: BSD-3-Clause (free personal plan, needs a Tailscale account); "
            "qrcode: BSD; pywebpush: MPL-2.0."),
    Feature("gmail", "Gmail", "Lets the agent read your email and write drafts (it can never send).",
            "none (needs a Google app password)", ["gmail"], _gmail_ok, _gmail_install, default=False,
            license="Nothing to download; your use of Gmail follows Google's terms."),
    Feature("claude", "Ask Claude", "Lets the agent ask Claude for help on hard problems, using your own Claude "
            "Code login. Off until you switch it on in the app.", "small (needs a Claude subscription)",
            ["claude_collab"], _claude_ok, _claude_install, default=False,
            license="Claude Code is Anthropic's software, under Anthropic's terms (not open source)."),
    Feature("images", "Image generation", "Makes pictures from descriptions with a free local model (SDXL-Turbo).",
            "about 12 GB (needs an NVIDIA GPU to be quick)", ["images"], _images_ok, _images_install,
            default=False, extra=["images"],
            license="SDXL-Turbo: Stability AI Community License. Free for personal use and for businesses under "
            "US$1M a year in revenue (commercial users register with Stability AI). Powered by Stability AI."),
    Feature("video", "Video generation", "Makes short video clips with a free local model (AnimateDiff-Lightning).",
            "about 9 GB, shared with images (needs an NVIDIA GPU)", ["video"], _video_ok, _video_install,
            default=False, extra=["video"],
            license="AnimateDiff-Lightning and epiCRealism: CreativeML OpenRAIL-M (free, with rules on harmful "
            "uses); Wan 2.1 (optional): Apache-2.0."),
    Feature("hotkey", "Quick-ask hotkey", "A keyboard shortcut that opens a small ask box from anywhere ("
            + ("Ctrl+Alt+A" if IS_WINDOWS else "Ctrl+Alt+Space") + ").", "none", [], _hotkey_ok, _hotkey_install),
    Feature("autostart", "Start at login", "Starts the agent quietly in the background when you log in.",
            "none", [], lambda: _autostart_file().exists(), _autostart_install, default=False),
]
BY_NAME = {f.name: f for f in FEATURES}
ALIASES = {"screen": "desktop", "mouse": "desktop", "image": "images", "pictures": "images", "videos": "video",
           "email": "gmail", "mail": "gmail", "ask_claude": "claude", "claude_collab": "claude", "shortcut": "hotkey",
           "popup": "hotkey", "start": "autostart", "startup": "autostart", "menus": "menu", "shortcuts": "menu",
           "tts": "voice", "speech": "voice", "mic": "voice", "android": "phone", "mobile": "phone",
           "remote": "phone", "tailscale": "phone", "web": "browser", "chrome": "browser", "see": "vision"}


def find(name: str) -> Feature | None:
    key = name.strip().lower().replace("-", "_")
    return BY_NAME.get(key) or BY_NAME.get(ALIASES.get(key, ""))


def status(f: Feature) -> bool:
    try:
        return bool(f.check())
    except Exception:  # noqa: BLE001 - a status check must never crash the listing
        return False


def setup_one(f: Feature, yes: bool = False) -> bool:
    try:
        ok = f.install(yes)
    except KeyboardInterrupt:
        print()
        warn("Cancelled.")
        return False
    if ok and status(f):
        print(f"  ✔ {f.title} is ready." + (" Restart the app (Quit, then reopen) to use it." if f.plugins else ""))
        return True
    if ok:
        print(f"  ✔ {f.title}: done.")
        return True
    warn(f"{f.title} didn't finish. Fix the problem above, then run: local-agent setup {f.name}")
    return False


def wizard(assume: str | None = None, only: list[str] | None = None) -> int:
    """Ask about each optional feature. assume: None (ask), "defaults", "all" or "none"."""
    features = [find(n) for n in only] if only else FEATURES
    missing = [n for n, f in zip(only or [], features) if f is None]
    if missing:
        print(f"Unknown feature(s): {', '.join(missing)}. Run `local-agent plugins` to see the names.")
        return 1
    print("Optional features. Each one is installed only if you say yes; you can add any of them later "
          "with `local-agent setup <name>`.\n")
    skipped, failed = [], []
    for f in features:
        if status(f):
            print(f"  ✔ {f.title}: already set up")
            continue
        print(f"\n● {f.title} ({f.name}): {f.what}\n  Download: {f.size}." + (f" {f.note}" if f.note else ""))
        if f.license:
            print(f"  Licence: {f.license}")
        want = {"all": True, "none": False, "defaults": f.default}.get(assume or "", None)
        if want is None:
            want = ask(f"  Set up {f.title}?", f.default)
        if not want:
            skipped.append(f)
            continue
        if not setup_one(f, yes=assume is not None):
            failed.append(f)
    if skipped or failed:
        print("\nTo add these later, run:")
        for f in skipped + failed:
            print(f"  local-agent setup {f.name:<10} # {f.title}")
    print("\nSee everything with: local-agent plugins")
    return 1 if failed else 0


def print_status(registry_plugins: list[str] | None = None, disabled: list[str] | None = None) -> None:
    disabled = set(disabled or [])
    print("Built in (always on): chat, files, shell, web search, memory\n")
    print(f"  {'':2}{'name':<10} {'feature':<20} status")
    for f in FEATURES:
        off = [p for p in f.plugins if p in disabled]
        state = "turned off in settings" if off else ("ready" if status(f) else f"not set up → local-agent setup {f.name}")
        print(f"  {'✔' if state == 'ready' else '·'} {f.name:<10} {f.title:<20} {state}")
    print("\nTurn a plugin off/on: local-agent plugins disable <name> / enable <name>")
