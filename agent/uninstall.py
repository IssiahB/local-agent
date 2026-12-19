"""Remove Local Agent from this computer, leaving nothing behind.

Used by `local-agent uninstall` and by "Uninstall Local Agent…" in the app's ☰ menu (which runs the same
command in a terminal, so it can ask for your password where needed).

What the app made is always removed: the app and its Python environment, settings, memory, logs, the browser
profile, voices, menu entries, shortcuts, the hotkey, start-at-login, the `local-agent` command, the PATH line,
the saved Gmail app password and the Ollama tuning. Things that other programs might also use (Ollama, system
packages, Claude Code, shared download caches) and things you made (pictures, videos) are listed one by one.

The installers keep a record of what they added that wasn't already on the computer
(DATA_DIR/installed-by-local-agent.json). Uninstall suggests removing exactly those, and never removes a system
package that something else still needs.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config as cfg
from .system import IS_LINUX, IS_WINDOWS, no_window

RECORD_NAME = "installed-by-local-agent.json"

# --------------------------------------------------------------------------- the install record


def _record_file() -> Path:
    return cfg.DATA_DIR / RECORD_NAME


def load_record() -> dict:
    try:
        return json.loads(_record_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record(key: str, value) -> None:
    """Remember something the installer added that wasn't on the computer before, so uninstall can remove it."""
    d = load_record()
    if isinstance(value, (list, tuple, set)):
        cur = list(d.get(key) or [])
        d[key] = cur + [v for v in value if v and v not in cur]
    else:
        d[key] = value
    try:
        cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
        _record_file().write_text(json.dumps(d, indent=2), encoding="utf-8")
    except OSError:
        pass


# --------------------------------------------------------------------------- Linux packages


def package_manager() -> str:
    for mgr in ("apt-get", "dnf", "pacman", "zypper"):
        if shutil.which(mgr):
            return mgr
    return ""


def installed_packages() -> set[str]:
    """Names of the installed system packages (Linux), to see what an install added."""
    mgr = package_manager()
    cmd = {"apt-get": ["dpkg-query", "-W", "-f=${Package}\n"], "dnf": ["rpm", "-qa", "--qf", "%{NAME}\n"],
           "zypper": ["rpm", "-qa", "--qf", "%{NAME}\n"], "pacman": ["pacman", "-Qq"]}.get(mgr)
    if not cmd or not shutil.which(cmd[0]):
        return set()
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line.split(":")[0].strip() for line in out.splitlines() if line.strip()}


# Never removed, even if an install added them: too much else relies on them.
PROTECTED_PACKAGES = {"python3", "python", "python3-minimal", "python3-pip", "python-pip", "curl", "git", "sudo",
                      "gnome-keyring", "bash", "coreutils", "systemd"}


def _apt_simulate(args: list[str]) -> set[str]:
    out = subprocess.run(["apt-get", "-s", *args], capture_output=True, text=True,
                         env={**os.environ, "LC_ALL": "C"}).stdout
    return {line.split()[1] for line in out.splitlines() if line.startswith("Remv ")}


# --------------------------------------------------------------------------- where things are


def app_env() -> Path | None:
    """The Python environment the app runs in (the installer's venv), if it's a venv."""
    return Path(sys.prefix) if sys.prefix != sys.base_prefix else None


def source_dir() -> Path | None:
    """The downloaded Local Agent folder (the git clone the installer ran from)."""
    root = Path(__file__).resolve().parent.parent
    if (root / "pyproject.toml").is_file() and (root / "install.sh").is_file() and (root / "agent").is_dir():
        return root
    return None


def hf_cache() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    home = Path(os.environ.get("HF_HOME") or Path.home() / ".cache/huggingface")
    return home / "hub"


def playwright_dir() -> Path:
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])
    return (Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright") if IS_WINDOWS else Path.home() / ".cache/ms-playwright"


def windows_bin_dir() -> Path:
    return cfg.DATA_DIR / "bin"


BASHRC_MARK = "# local-agent: add ~/.local/bin to PATH"
OLLAMA_ENV = ("OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE", "OLLAMA_MAX_LOADED_MODELS")
OLLAMA_DROPIN = Path("/etc/systemd/system/ollama.service.d/local-agent.conf")


def size_of(*paths: Path) -> int:
    total = 0
    for p in paths:
        try:
            if p.is_symlink() or p.is_file():
                total += p.lstat().st_size
            elif p.is_dir():
                for root, _dirs, files in os.walk(p):
                    for f in files:
                        try:
                            total += os.lstat(os.path.join(root, f)).st_size
                        except OSError:
                            pass
        except OSError:
            pass
    return total


def human(n: int) -> str:
    if n <= 0:
        return ""
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("bytes", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def _rm(p: Path) -> None:
    try:
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
    except OSError as e:
        print(f"  ! couldn't remove {p}: {e}")


def _say(msg: str) -> None:
    print(f"  · {msg}", flush=True)


def _run(cmd: list[str]) -> bool:
    from .setup import run
    return run(cmd)


def _ps(script: str) -> bool:
    return subprocess.call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                           **no_window()) == 0


# --------------------------------------------------------------------------- the plan


@dataclass
class Step:
    key: str                         # "" = always part of uninstalling; otherwise a choice (--keep/--remove)
    title: str
    detail: str = ""
    size: int = 0
    default: bool = True
    note: str = ""
    sudo: bool = False
    action: Callable[[], None] = field(default=lambda: None, repr=False)
    late: bool = False               # runs after the app has finished (files the running app still uses)


def _conf():
    return cfg.Config.load()


def _models_used() -> list[str]:
    """Ollama models the agent downloaded (or uses), that are on this computer."""
    from .models import ModelError, installed
    conf = _conf()
    wanted = list(load_record().get("models") or [])
    for key in ("llm.model", "llm.vision_model"):
        if conf.get(key) and conf.get(key) not in wanted:
            wanted.append(conf.get(key))
    try:
        have = {m["name"]: m["size_gb"] for m in installed(str(conf.get("llm.host", "http://127.0.0.1:11434")))}
    except ModelError:
        return []
    out = []
    for w in wanted:
        name = w if w in have else (w + ":latest" if w + ":latest" in have else "")
        if name and name not in out:
            out.append(name)
    return out


def _hf_repos() -> list[str]:
    from .videogen import ENGINES
    conf = _conf()
    repos = [conf.get("images.model", "stabilityai/sdxl-turbo"), conf.get("video.base_model", ""),
             "Systran/faster-whisper-" + conf.get("voice.stt_model", "base.en")]
    for e in ENGINES.values():
        repos += [e.get("base", ""), e.get("motion", "")]
    return [r for r in dict.fromkeys(repos) if r and "/" in r]


def _hf_paths() -> list[Path]:
    hub = hf_cache()
    out = []
    for r in _hf_repos():
        name = "models--" + r.replace("/", "--")
        out += [p for p in (hub / name, hub / ".locks" / name) if p.exists()]
    return out


def _output_dirs() -> list[Path]:
    conf = _conf()
    dirs = [Path(os.path.expanduser(conf.get("images.folder", "~/Pictures/agent-images"))),
            Path(os.path.expanduser(conf.get("video.folder", "~/Videos/agent-videos"))),
            Path.home() / "Pictures" / "agent-screenshots"]
    return [d for d in dirs if d.exists()]


def _claude_paths() -> list[Path]:
    h = Path.home()
    exe = h / ".local/bin" / ("claude.exe" if IS_WINDOWS else "claude")
    if not exe.exists():
        return []   # not the native install (e.g. installed with npm): not ours to remove
    return [p for p in (exe, h / ".local/share/claude", h / ".claude", h / ".claude.json", h / ".cache/claude")
            if p.exists() or p.is_symlink()]


def _pip_cache() -> Path | None:
    try:
        out = subprocess.run([sys.executable, "-m", "pip", "cache", "dir"], capture_output=True, text=True,
                             timeout=30, **no_window()).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    p = Path(out) if out else None
    return p if p and p.is_dir() else None


def _ollama_installed() -> bool:
    if IS_WINDOWS:
        return (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama").exists() or bool(shutil.which("ollama"))
    return bool(shutil.which("ollama"))


def plan() -> list[Step]:
    """Everything uninstall would do on this computer, in order."""
    rec = load_record()
    steps: list[Step] = []

    # -- optional: Ollama models, Ollama itself
    models = _models_used()
    ollama = _ollama_installed()
    if models:
        from .models import installed
        try:
            sizes = {m["name"]: m["size_gb"] for m in installed(str(_conf().get("llm.host", "http://127.0.0.1:11434")))}
        except Exception:  # noqa: BLE001
            sizes = {}
        steps.append(Step("models", "AI models the agent downloaded", ", ".join(models),
                          int(sum(sizes.get(m, 0) for m in models) * 1e9), True,
                          "Skipped automatically if you also remove Ollama (that removes every model).",
                          action=lambda: _remove_models(models)))
    if ollama:
        ours = bool(rec.get("ollama"))
        steps.append(Step("ollama", "Ollama (the program that runs AI models), with all its models",
                          "installed by Local Agent's installer" if ours else
                          "it was already on this computer, or was installed before uninstall kept track",
                          size_of(*_ollama_data_dirs()), ours,
                          "Keep it if you use Ollama for anything else.", sudo=IS_LINUX, action=_remove_ollama))
    # -- optional: downloaded image/video/voice models, browser, Claude Code, packages, caches
    hf = _hf_paths()
    if hf:
        steps.append(Step("ai_files", "Image, video and speech models", ", ".join(p.name.removeprefix("models--")
                          .replace("--", "/") for p in hf if ".locks" not in p.parts), size_of(*hf), True,
                          f"From the shared Hugging Face download folder ({hf_cache()}).",
                          action=lambda: _remove_hf(hf)))
    pw = [p for pat in ("chromium-*", "chromium_headless_shell-*", "ffmpeg-*") for p in playwright_dir().glob(pat)]
    if pw:
        ours = bool(rec.get("playwright_chromium"))
        steps.append(Step("browser", "Chromium downloaded for the browser feature", str(playwright_dir()), size_of(*pw),
                          ours, "" if ours else "Other programs that use Playwright share it.",
                          action=lambda: _remove_paths(pw, prune=playwright_dir())))
    claude = _claude_paths()
    if claude:
        ours = bool(rec.get("claude"))
        steps.append(Step("claude", "Claude Code (for '✦ Ask Claude') and its login and settings",
                          ", ".join(str(p) for p in claude), size_of(*claude), ours,
                          "Keep it if you use Claude Code yourself.", action=lambda: _remove_paths(claude)))
    if IS_LINUX:
        pkgs = sorted(set(rec.get("system_packages") or []) & installed_packages() - PROTECTED_PACKAGES)
        if pkgs:
            steps.append(Step("packages", "System packages the installer added",
                              " ".join(pkgs), 0, True, "Only those nothing else on the computer needs.",
                              sudo=True, action=lambda: _remove_packages(pkgs)))
    ts = _tailscale_exe()
    if ts:
        ours = bool(rec.get("tailscale"))
        steps.append(Step("tailscale", "Tailscale (the private network the phone app uses)",
                          "installed by `local-agent setup phone`" if ours else "it was already on this computer",
                          0, ours, "Keep it if you use Tailscale for anything else.", sudo=IS_LINUX,
                          action=_remove_tailscale))
    cache = _pip_cache()
    if cache:
        steps.append(Step("pip_cache", "Python download cache (PyTorch and other packages the install downloaded)",
                          str(cache), size_of(cache), True,
                          "Shared with other Python projects; they just download again if they need something.",
                          action=lambda: _remove_paths([cache])))
    mine = user_plugins()
    if mine:
        steps.append(Step("plugins", "Your own plugins", f"{cfg.PLUGINS_DIR}: " + ", ".join(p.name for p in mine),
                          size_of(*mine), False, "Kept where they are unless you say so, so a reinstall finds them "
                          "again."))
    outs = _output_dirs()
    if outs:
        steps.append(Step("outputs", "Pictures, videos and screenshots the agent made",
                          ", ".join(str(d) for d in outs), size_of(*outs), False, "These are yours: kept unless you say so.",
                          action=lambda: _remove_paths(outs)))

    # -- always: everything the app itself made
    steps.append(Step("", "The running app", "closes Local Agent's window, popup and background tasks",
                      action=stop_running_app))
    shortcuts = _shortcut_files()
    if shortcuts or _hotkey_slots():
        steps.append(Step("", "Menu entry, hotkey and start-at-login", ", ".join(str(p) for p in shortcuts) or "hotkey",
                          action=lambda: (_remove_paths(shortcuts), _remove_hotkey())))
    if ts:
        steps.append(Step("", "Phone access", "the PC's HTTPS address for phones (tailscale serve)",
                          action=_stop_phone_access))
    if _gmail_saved():
        steps.append(Step("", "Saved Gmail app password", "from the system keyring", action=_remove_gmail_password))
    if IS_LINUX and OLLAMA_DROPIN.exists():
        steps.append(Step("", "Ollama tuning", str(OLLAMA_DROPIN), sudo=True, action=_remove_ollama_tuning))
    if IS_WINDOWS and _windows_user_env("OLLAMA_FLASH_ATTENTION"):
        steps.append(Step("", "Ollama tuning", "user environment variables " + ", ".join(OLLAMA_ENV),
                          action=_remove_ollama_tuning))
    cmd = _command_files()
    steps.append(Step("", "The local-agent command", ", ".join(str(p) for p in cmd) or "PATH entry",
                      action=_remove_command, late=IS_WINDOWS))
    env = app_env()
    data = [p for p in (cfg.CONFIG_DIR, cfg.DATA_DIR) if p.exists()]
    steps.append(Step("", "The app, its settings, memory and logs", ", ".join(str(p) for p in data),
                      size_of(*data), late=True, action=lambda: _remove_paths(app_files())))
    src = source_dir()
    if env and not _inside(env, cfg.DATA_DIR) and not (src and _inside(env, src)):
        steps.append(Step("", "Local Agent's Python packages", f"from {env}",
                          late=True, action=lambda: _run([sys.executable, "-m", "pip", "uninstall", "-y", "local-agent"])))
    if src:
        dirty = _git_dirty(src)
        steps.append(Step("source", "The downloaded Local Agent folder", str(src), size_of(src), not dirty,
                          "It has changes that aren't in git!" if dirty else "", late=True,
                          action=lambda: _remove_paths([src])))
    if IS_WINDOWS and rec.get("python"):
        steps.append(Step("python", "Python (installed by Local Agent's installer)", str(rec["python"]), 0, True,
                          "Keep it if you use Python for anything else.", late=True))
    return steps


def user_plugins() -> list[Path]:
    """Plugins the owner wrote, in the app's own plugins folder."""
    d = cfg.PLUGINS_DIR
    return sorted(p for p in d.iterdir() if p.name != "__pycache__") if d.is_dir() else []


_state = {"keep_plugins": False}


def app_files() -> list[Path]:
    """The settings and data folders, minus the owner's own plugins if they're being kept."""
    out = [p for p in [cfg.DATA_DIR] if p.exists()]
    if cfg.CONFIG_DIR.exists():
        if _state["keep_plugins"] and cfg.PLUGINS_DIR.is_dir():
            out += [p for p in cfg.CONFIG_DIR.iterdir() if p.resolve() != cfg.PLUGINS_DIR.resolve()]
            out += [p for p in [cfg.PLUGINS_DIR / "__pycache__"] if p.exists()]
        else:
            out.append(cfg.CONFIG_DIR)
    return out


def _inside(p: Path, parent: Path) -> bool:
    try:
        p.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def _git_dirty(src: Path) -> bool:
    if not (src / ".git").exists() or not shutil.which("git"):
        return False
    try:
        out = subprocess.run(["git", "-C", str(src), "status", "--porcelain"], capture_output=True, text=True,
                             timeout=20, **no_window()).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(out.strip())


# --------------------------------------------------------------------------- the actions


def _remove_paths(paths: list[Path], prune: Path | None = None) -> None:
    for p in paths:
        _say(f"removing {p}")
        _rm(p)
    if prune and prune.is_dir() and not any(prune.iterdir()):
        _rm(prune)


def _remove_models(names: list[str]) -> None:
    import httpx
    host = str(_conf().get("llm.host", "http://127.0.0.1:11434")).rstrip("/")
    for n in names:
        _say(f"deleting the Ollama model {n}")
        try:
            httpx.request("DELETE", f"{host}/api/delete", json={"model": n}, timeout=60).raise_for_status()
        except httpx.HTTPError as e:
            print(f"  ! couldn't delete {n}: {e}. Later: ollama rm {n}")


def _remove_hf(paths: list[Path]) -> None:
    _remove_paths(paths)
    hub = hf_cache()
    # If nothing else is in the Hugging Face cache any more, remove the whole (now useless) cache.
    if hub.is_dir() and not any(hub.glob("*--*")):
        _rm(hub)
        home = hub.parent
        for extra in ("xet", "token", "stored_tokens"):
            if extra == "xet":
                _rm(home / extra)
        if home.is_dir() and not any(home.iterdir()):
            _rm(home)


def _ollama_data_dirs() -> list[Path]:
    dirs = [Path.home() / ".ollama"]
    if IS_LINUX:
        dirs.append(Path("/usr/share/ollama"))
    if IS_WINDOWS:
        dirs += [Path(os.environ.get("LOCALAPPDATA", "")) / "Ollama"]
    return [d for d in dirs if d.exists()]


def _remove_ollama() -> None:
    if IS_WINDOWS:
        subprocess.call(["taskkill", "/F", "/IM", "ollama app.exe", "/T"], **no_window())
        subprocess.call(["taskkill", "/F", "/IM", "ollama.exe", "/T"], **no_window())
        unins = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/unins000.exe"
        if shutil.which("winget") and _run(["winget", "uninstall", "-e", "--id", "Ollama.Ollama", "--silent",
                                            "--accept-source-agreements"]):
            pass
        elif unins.exists():
            _run([str(unins), "/VERYSILENT", "/NORESTART"])
        else:
            print("  ! Uninstall Ollama in Settings → Apps.")
        _remove_paths(_ollama_data_dirs())
        return
    # Linux, as installed by ollama.com/install.sh (see https://github.com/ollama/ollama/blob/main/docs/linux.md)
    exe = shutil.which("ollama")
    if exe and not exe.startswith("/usr/local/") and not exe.startswith("/usr/bin/"):
        print(f"  ! Ollama at {exe} wasn't installed the usual way: remove it the way you installed it.")
        return
    if exe and exe.startswith("/usr/bin/") and not Path("/usr/lib/ollama").exists():
        print(f"  ! {exe} looks like it came from your package manager: remove it with that (e.g. sudo apt remove ollama).")
        return
    if shutil.which("systemctl"):
        _run(["sudo", "systemctl", "disable", "--now", "ollama"])
        _run(["sudo", "rm", "-rf", "/etc/systemd/system/ollama.service", "/etc/systemd/system/ollama.service.d"])
        _run(["sudo", "systemctl", "daemon-reload"])
    if exe:
        lib = str(Path(exe).parent.parent / "lib" / "ollama")
        _run(["sudo", "rm", "-rf", exe, lib])
    if subprocess.call(["id", "ollama"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
        _run(["sudo", "userdel", "ollama"])
        subprocess.call(["sudo", "groupdel", "ollama"], stderr=subprocess.DEVNULL)
    _run(["sudo", "rm", "-rf", "/usr/share/ollama"])
    _remove_paths([p for p in [Path.home() / ".ollama"] if p.exists()])


def _tailscale_exe() -> str:
    try:
        from .remote.tailscale import exe
        return exe()
    except Exception:  # noqa: BLE001
        return ""


def _stop_phone_access() -> None:
    from .remote import tailscale
    _say("turning off the phone address (tailscale serve)")
    tailscale.serve_off()


def _remove_tailscale() -> None:
    if IS_WINDOWS:
        _run(["winget", "uninstall", "-e", "--id", "Tailscale.Tailscale", "--silent", "--accept-source-agreements"])
        return
    mgr = package_manager()
    cmd = {"apt-get": ["sudo", "apt-get", "remove", "--purge", "-y", "tailscale"],
           "dnf": ["sudo", "dnf", "remove", "-y", "tailscale"], "zypper": ["sudo", "zypper", "remove", "-y", "tailscale"],
           "pacman": ["sudo", "pacman", "-Rns", "--noconfirm", "tailscale"]}.get(mgr)
    if not cmd:
        print("  ! Remove Tailscale the way you installed it.")
        return
    _run(["sudo", "tailscale", "logout"])
    _run(cmd)
    # the package source its installer added, and its state
    _run(["sudo", "rm", "-rf", "/etc/apt/sources.list.d/tailscale.list", "/usr/share/keyrings/tailscale-archive-keyring.gpg",
          "/etc/yum.repos.d/tailscale.repo", "/var/lib/tailscale"])


def _remove_ollama_tuning() -> None:
    if IS_WINDOWS:
        _ps("; ".join(f"[Environment]::SetEnvironmentVariable('{k}', $null, 'User')" for k in OLLAMA_ENV))
        return
    if not OLLAMA_DROPIN.exists():
        return  # already gone with Ollama itself
    _run(["sudo", "rm", "-f", str(OLLAMA_DROPIN)])
    subprocess.call(["sudo", "rmdir", str(OLLAMA_DROPIN.parent)], stderr=subprocess.DEVNULL)
    _run(["sudo", "systemctl", "daemon-reload"])
    subprocess.call(["sudo", "systemctl", "try-restart", "ollama"])


def _remove_packages(pkgs: list[str]) -> None:
    mgr = package_manager()
    if mgr == "apt-get":
        # Mark them as "installed automatically": then apt itself works out which of them nothing else needs.
        before = _apt_simulate(["autoremove"])
        if not _run(["sudo", "apt-mark", "auto", *pkgs]):
            return
        removable = sorted(_apt_simulate(["autoremove"]) - before)
        kept = sorted(set(pkgs) - set(removable))
        if kept:
            _say("kept (other programs need them): " + " ".join(kept))
        if removable:
            _run(["sudo", "apt-get", "remove", "--purge", "-y", *removable])
        return
    # Other package managers show what they'd remove and ask before doing it.
    cmd = {"dnf": ["sudo", "dnf", "remove"], "zypper": ["sudo", "zypper", "remove"],
           "pacman": ["sudo", "pacman", "-Rsu"]}.get(mgr)
    if not cmd:
        return
    if not sys.stdin.isatty():
        print("  ! Remove these yourself (check nothing else needs them): " + " ".join(pkgs))
        return
    _run([*cmd, *pkgs])


def _shortcut_files() -> list[Path]:
    from .setup import _autostart_file, _linux_desktop_file, _start_menu
    if IS_WINDOWS:
        cands = [_start_menu() / "Local Agent.lnk", _start_menu() / "Local Agent Quick Ask.lnk", _autostart_file()]
    else:
        cands = [_linux_desktop_file(), _autostart_file()]
    return [p for p in cands if p.exists()]


_CINNAMON = "/org/cinnamon/desktop/keybindings/custom-keybindings"
_GNOME_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"


def _gs_list(schema: str, key: str) -> list[str]:
    import ast
    try:
        raw = subprocess.run(["gsettings", "get", schema, key], capture_output=True, text=True,
                             timeout=10).stdout.strip().removeprefix("@as ")
        return list(ast.literal_eval(raw)) if raw else []
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError):
        return []


def _hotkey_slots() -> list[tuple[str, str]]:
    """[(desktop, slot)] of the custom shortcuts that start local-agent (Linux)."""
    if not IS_LINUX or not (shutil.which("gsettings") and shutil.which("dconf")):
        return []
    out = []
    for slot in _gs_list("org.cinnamon.desktop.keybindings", "custom-list"):
        cmd = subprocess.run(["dconf", "read", f"{_CINNAMON}/{slot}/command"], capture_output=True, text=True).stdout
        if "local-agent" in cmd:
            out.append(("cinnamon", slot))
    for path in _gs_list(_GNOME_SCHEMA, "custom-keybindings"):
        cmd = subprocess.run(["dconf", "read", f"{path.rstrip('/')}/command"], capture_output=True, text=True).stdout
        if "local-agent" in cmd or "local-agent" in path:
            out.append(("gnome", path))
    return out


def _remove_hotkey() -> None:
    for desktop, slot in _hotkey_slots():
        _say("removing the Ctrl+Alt+Space shortcut")
        if desktop == "cinnamon":
            items = [s for s in _gs_list("org.cinnamon.desktop.keybindings", "custom-list") if s != slot]
            subprocess.call(["gsettings", "set", "org.cinnamon.desktop.keybindings", "custom-list", str(items)])
            subprocess.call(["dconf", "reset", "-f", f"{_CINNAMON}/{slot}/"])
        else:
            items = [s for s in _gs_list(_GNOME_SCHEMA, "custom-keybindings") if s != slot]
            subprocess.call(["gsettings", "set", _GNOME_SCHEMA, "custom-keybindings", str(items)])
            subprocess.call(["dconf", "reset", "-f", slot if slot.endswith("/") else slot + "/"])


def _gmail_saved() -> bool:
    addr = _conf().get("gmail.address")
    if not addr:
        return False
    try:
        from .plugins.gmail import _password
        return bool(_password(addr))
    except Exception:  # noqa: BLE001 - no keyring available
        return False


def _remove_gmail_password() -> None:
    import keyring
    from .plugins.gmail import KEYRING_SERVICE
    try:
        keyring.delete_password(KEYRING_SERVICE, _conf().get("gmail.address"))
    except Exception as e:  # noqa: BLE001
        print(f"  ! couldn't remove the Gmail password from the keyring: {e}")


def _command_files() -> list[Path]:
    if IS_WINDOWS:
        return [p for p in [windows_bin_dir()] if p.exists()]
    link = Path.home() / ".local/bin/local-agent"
    return [link] if link.is_symlink() or link.exists() else []


def _windows_user_env(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0])
    except (ImportError, OSError):
        return ""


def _remove_command() -> None:
    if IS_WINDOWS:
        b = str(windows_bin_dir()).replace("'", "''")
        _ps("$p = [Environment]::GetEnvironmentVariable('Path', 'User'); if ($p) { "
            f"$n = ($p -split ';' | Where-Object {{ $_ -and $_ -ne '{b}' }}) -join ';'; "
            "[Environment]::SetEnvironmentVariable('Path', $n, 'User') }")
        return    # the folder itself goes with the data folder, once the app has exited
    for p in _command_files():
        _say(f"removing {p}")
        _rm(p)
    remove_bashrc_line(Path.home() / ".bashrc")


def remove_bashrc_line(rc: Path) -> None:
    """Take out the two lines (and the blank line before them) the installer added to ~/.bashrc."""
    try:
        lines = rc.read_text(encoding="utf-8").split("\n")
    except OSError:
        return
    out, i, changed = [], 0, False
    while i < len(lines):
        if lines[i].strip() == BASHRC_MARK:
            changed = True
            if out and not out[-1].strip():
                out.pop()
            i += 2 if i + 1 < len(lines) and "local/bin" in lines[i + 1] else 1
            continue
        out.append(lines[i])
        i += 1
    if changed:
        _say(f"removing the PATH line from {rc}")
        rc.write_text("\n".join(out), encoding="utf-8")


# --------------------------------------------------------------------------- stopping the app


def _processes() -> list[tuple[int, int, str]]:
    """[(pid, parent pid, command line)] of all processes."""
    procs = []
    if IS_WINDOWS:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,ExecutablePath,"
                              "CommandLine | ConvertTo-Json -Compress"], capture_output=True, text=True,
                             **no_window()).stdout
        try:
            data = json.loads(out or "[]")
        except ValueError:
            data = []
        for d in data if isinstance(data, list) else [data]:
            procs.append((int(d.get("ProcessId") or 0), int(d.get("ParentProcessId") or 0),
                          f"{d.get('ExecutablePath') or ''} {d.get('CommandLine') or ''}"))
        return procs
    for p in Path("/proc").glob("[0-9]*"):
        try:
            cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            ppid = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
            procs.append((int(p.name), ppid, cmd))
        except (OSError, ValueError, IndexError):
            pass
    return procs


def _app_processes() -> list[int]:
    """Other running Local Agent processes (window, popup, image/video makers), not this one or its parents."""
    env = app_env()
    marks = [str(m) for m in (env, cfg.DATA_DIR / "venv") if m]
    if not marks:
        return []
    procs = _processes()
    parent = {pid: ppid for pid, ppid, _ in procs}
    mine, p = set(), os.getpid()
    while p and p not in mine:
        mine.add(p)
        p = parent.get(p, 0)
    low = [m.lower() for m in marks]
    return [pid for pid, _pp, cmd in procs
            if pid not in mine and any(m in cmd.lower() for m in low)]


def stop_running_app() -> None:
    # Ask the window to quit properly first.
    try:
        from PySide6.QtNetwork import QLocalSocket
        s = QLocalSocket()
        s.connectToServer("local-agent-gui")
        if s.waitForConnected(500):
            _say("closing the Local Agent window")
            s.write(b"quit")
            s.flush()
            s.waitForBytesWritten(500)
            s.disconnectFromServer()
            time.sleep(2)
    except ImportError:
        pass
    pids = _app_processes()
    for pid in pids:
        _say(f"stopping Local Agent process {pid}")
        if IS_WINDOWS:
            subprocess.call(["taskkill", "/F", "/T", "/PID", str(pid)], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, **no_window())
        else:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    if pids and not IS_WINDOWS:
        time.sleep(2)
        for pid in _app_processes():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


# --------------------------------------------------------------------------- doing it


def _windows_finish(paths: list[Path], python_id: str = "") -> None:
    """Windows can't delete the program that's running, so a small script does the last part once we exit."""
    script = Path(tempfile.gettempdir()) / f"local-agent-uninstall-{os.getpid()}.ps1"
    quoted = ", ".join("'" + str(p).replace("'", "''") + "'" for p in paths)
    script.write_text(
        f"$ErrorActionPreference = 'SilentlyContinue'\n"
        f"Wait-Process -Id {os.getpid()} -Timeout 120\nStart-Sleep -Seconds 2\n"
        f"foreach ($p in @({quoted})) {{\n"
        "  for ($i = 0; $i -lt 30 -and (Test-Path -LiteralPath $p); $i++) {\n"
        "    Remove-Item -LiteralPath $p -Recurse -Force; if (Test-Path -LiteralPath $p) { Start-Sleep 2 } } }\n"
        + (f"winget uninstall -e --id {python_id} --silent --accept-source-agreements\n" if python_id else "")
        + "Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force\n", encoding="utf-8")
    subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File",
                      str(script)], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0x8)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200) | getattr(subprocess, "CREATE_NO_WINDOW", 0))


def choose(steps: list[Step], keep: set[str], remove: set[str], everything: bool, yes: bool) -> list[Step]:
    """Which steps to do: the always-steps plus the choices (asked one by one unless decided by flags)."""
    from .setup import ask
    chosen = []
    for s in steps:
        if not s.key:
            chosen.append(s)
            continue
        if s.key in keep:
            want = False
        elif s.key in remove or everything:
            want = True
        elif yes:
            want = s.default
        else:
            print(f"\n● {s.title}" + (f" ({human(s.size)})" if s.size else "") + f"\n  {s.detail}"
                  + (f"\n  {s.note}" if s.note else ""))
            want = ask("  Remove it?", s.default)
        if want:
            chosen.append(s)
    if any(s.key == "ollama" for s in chosen):
        chosen = [s for s in chosen if s.key != "models"]
    return chosen


def run(chosen: list[Step]) -> int:
    _state["keep_plugins"] = bool(user_plugins()) and not any(s.key == "plugins" for s in chosen)
    other = _conf_plugins_dir()   # read the settings before they're deleted
    now = [s for s in chosen if not s.late]
    late = [s for s in chosen if s.late]
    for s in now:
        print(f"\n==> {s.title}", flush=True)
        try:
            s.action()
        except Exception as e:  # noqa: BLE001 - keep going: remove as much as possible
            print(f"  ! {e}")
    if IS_WINDOWS:
        paths = app_files() + ([source_dir()] if any(s.key == "source" for s in late) else [])
        _remove_command()
        rec = load_record()
        py = str(rec.get("python") or "") if any(s.key == "python" for s in late) else ""
        print("\n==> The app, its settings, memory and logs"
              + (", and the Local Agent folder" if any(s.key == "source" for s in late) else ""))
        _say("these are removed a few seconds after this window's command finishes")
        _windows_finish([p for p in paths if p], py)
    else:
        for s in late:
            print(f"\n==> {s.title}", flush=True)
            try:
                s.action()
            except Exception as e:  # noqa: BLE001
                print(f"  ! {e}")
    print("\n✔ Local Agent has been removed from this computer.")
    if _state["keep_plugins"]:
        print(f"  Your own plugins were kept in {cfg.PLUGINS_DIR} (a reinstall picks them up again).")
    if other:
        print(f"  Your plugins folder {other} is your own folder and was left alone.")
    if any(s.key == "source" for s in late):
        print("  (If your terminal was inside the Local Agent folder, `cd ~` now.)")
    if not IS_WINDOWS:
        print("  Open a new terminal so the `local-agent` command is gone from it too.")
    return 0


def _conf_plugins_dir() -> str:
    try:
        d = _conf().get("plugins.user_dir") or ""
    except Exception:  # noqa: BLE001
        return ""
    return d if d and Path(os.path.expanduser(d)).resolve() != cfg.PLUGINS_DIR.resolve() else ""


def describe(steps: list[Step]) -> None:
    print("Always removed:")
    for s in steps:
        if not s.key:
            print(f"  ✘ {s.title}" + (f" ({human(s.size)})" if s.size else ""))
    print("\nYou choose:")
    for s in steps:
        if s.key:
            print(f"  {'✘' if s.default else '·'} {s.key:<10} {s.title}" + (f" ({human(s.size)})" if s.size else "")
                  + ("" if s.default else "   [kept unless --remove " + s.key + "]")
                  + (f"\n               {s.note}" if s.note else ""))


def main(args) -> int:
    print("Uninstall Local Agent\n")
    keep = {k.strip() for k in (args.keep or "").split(",") if k.strip()}
    remove = {k.strip() for k in (args.remove or "").split(",") if k.strip()}
    steps = plan()
    if args.dry_run:
        describe(steps)
        return 0
    chosen = choose(steps, keep, remove, args.all, args.yes)
    print("\nThis will remove:")
    for s in chosen:
        print(f"  ✘ {s.title}" + (f" ({human(s.size)})" if s.size else ""))
    kept = [s for s in steps if s.key and s not in chosen]
    if kept:
        print("Kept:")
        for s in kept:
            print(f"  · {s.title}")
    if any(s.sudo for s in chosen):
        print("\nSome of this needs your password (sudo).")
    if not args.yes:
        from .setup import ask
        if not ask("\nUninstall now? This can't be undone.", False):
            print("Nothing was removed.")
            return 1
    return run(chosen)


if __name__ == "__main__":
    # Used by the installers: python -m agent.uninstall --record KEY [VALUE ...]
    if len(sys.argv) >= 3 and sys.argv[1] == "--record":
        key, vals = sys.argv[2], sys.argv[3:]
        if len(vals) == 1 and vals[0].lower() in ("true", "1", "yes"):
            record(key, True)
        elif key in ("system_packages", "models"):
            record(key, vals)
        else:
            record(key, " ".join(vals) or True)
