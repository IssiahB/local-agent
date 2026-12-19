"""Small operating-system layer, so the rest of the app works the same on Linux and Windows."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")
IS_MAC = sys.platform == "darwin"


def config_dir() -> Path:
    if os.environ.get("LOCAL_AGENT_CONFIG_DIR"):
        return Path(os.environ["LOCAL_AGENT_CONFIG_DIR"]).expanduser()
    if IS_WINDOWS:
        return Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "local-agent"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "local-agent"


def data_dir() -> Path:
    if os.environ.get("LOCAL_AGENT_DATA_DIR"):
        return Path(os.environ["LOCAL_AGENT_DATA_DIR"]).expanduser()
    if IS_WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "local-agent"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "local-agent"


def describe() -> str:
    """One line for the system prompt, e.g. 'Linux Mint 22.1 (X11)' or 'Windows 11'."""
    if IS_WINDOWS:
        rel = platform.release()
        try:
            if int(platform.version().split(".")[-1]) >= 22000:
                rel = "11"
        except ValueError:
            pass
        return f"Windows {rel}"
    if IS_LINUX:
        name = "Linux"
        try:
            info = platform.freedesktop_os_release()
            name = info.get("PRETTY_NAME") or info.get("NAME") or name
        except OSError:
            pass
        session = os.environ.get("XDG_SESSION_TYPE", "")
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
        extra = ", ".join(x for x in (session.upper() if session else "", desktop) if x)
        return f"{name}" + (f" ({extra})" if extra else "")
    return f"{platform.system()} {platform.release()}"


def shell_name() -> str:
    return "PowerShell" if IS_WINDOWS else "bash"


def shell_argv(command: str) -> list[str]:
    """How to run one shell command line."""
    if IS_WINDOWS:
        exe = shutil.which("pwsh") or "powershell"
        return [exe, "-NoProfile", "-NonInteractive", "-Command", command]
    return ["bash", "-lc", command]


def detached() -> dict:
    """Popen kwargs that start a program independent of the agent."""
    if IS_WINDOWS:
        return {"creationflags": getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)}
    return {"start_new_session": True}


def no_window() -> dict:
    """Popen kwargs that hide the console window of helper programs on Windows."""
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if IS_WINDOWS else {}


def open_path(target: str) -> None:
    """Open a file, folder or URL with the default app."""
    if IS_WINDOWS:
        os.startfile(target)  # noqa: S606 - opening with the default app is the point
    elif IS_MAC:
        subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def notify(title: str, message: str, app: str = "Local Agent") -> bool:
    """Desktop notification. Returns False if none could be shown."""
    if IS_WINDOWS:
        script = (
            "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
            f"$n.BalloonTipTitle = {_ps_quote(title)}; $n.BalloonTipText = {_ps_quote(message or ' ')}; "
            "$n.Visible = $true; $n.ShowBalloonTip(8000); Start-Sleep -Seconds 8; $n.Dispose()")
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script], **no_window())
        return True
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", app, title, message], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return True
    return False


def has_display() -> bool:
    """Is there a graphical desktop we can see and control?"""
    if IS_WINDOWS or IS_MAC:
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def is_wayland() -> bool:
    return IS_LINUX and (os.environ.get("XDG_SESSION_TYPE") == "wayland" or
                         (bool(os.environ.get("WAYLAND_DISPLAY")) and not os.environ.get("DISPLAY")))


def venv_bin(name: str) -> str:
    """Path of a program installed in the app's own Python environment (e.g. piper, playwright)."""
    d = Path(sys.executable).parent
    for candidate in (d / name, d / f"{name}.exe"):
        if candidate.exists():
            return str(candidate)
    return shutil.which(name) or ""


def chrome_path() -> str:
    """Google Chrome, if installed."""
    for name in ("google-chrome", "google-chrome-stable", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    if IS_WINDOWS:
        for base in (os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                     os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), os.environ.get("LOCALAPPDATA", "")):
            p = Path(base) / "Google/Chrome/Application/chrome.exe"
            if base and p.exists():
                return str(p)
    return ""


def ollama_help() -> str:
    if IS_WINDOWS:
        return "Start Ollama from the Start menu (it runs in the system tray), or install it from https://ollama.com."
    return "Try: systemctl status ollama (start it with: sudo systemctl start ollama)."
