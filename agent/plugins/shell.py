"""Run shell commands."""
import configparser
import difflib
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from . import tool

GUIDE = (
    "run_shell is the most powerful and reliable tool: system info (df, free, ps, ip), installed programs, "
    "git, scripts, file moves/renames in bulk. Commands must be non-interactive. To start a program use "
    "launch_app with its menu name (e.g. 'Firefox', 'Files', 'Text Editor'); list_apps shows what's installed. "
    "open_with_default opens a website, file or folder for the owner to see; notify pops up a notification."
)

_DANGEROUS = [
    (r"(^|[\s;&|(])(sudo|su|pkexec|doas)\b", "Runs with administrator (root) rights."),
    (r"\brm\s+(-\w*[rf]\w*\s+)+", "Recursively/forcibly deletes files."),
    (r"\b(mkfs|dd|fdisk|parted|wipefs|shred)\b", "Can destroy disk data."),
    (r"\b(shutdown|reboot|poweroff|systemctl\s+(stop|disable|mask))\b", "Stops the system or services."),
    (r"curl[^|]*\|\s*(ba|z)?sh|wget[^|]*\|\s*(ba|z)?sh", "Downloads and runs a script from the internet."),
    (r">\s*/(etc|boot|usr)/", "Writes into system directories."),
]


def _risk(args):
    cmd = args.get("command", "")
    for pat, why in _DANGEROUS:
        if re.search(pat, cmd):
            return "ask!", f"⚠ {why}"
    return "ask", ""


@tool(
    description="Run a bash command on the owner's computer and return its output (stdout+stderr, exit code). "
                "Use for anything a terminal can do: inspecting the system, "
                "running programs, git, etc. Ask the owner before installing software. Non-interactive only (no prompts, no editors).",
    params={
        "command": {"type": "string", "description": "The bash command to run."},
        "cwd": {"type": "string", "description": "Working directory (default: home)."},
        "timeout": {"type": "integer", "description": "Seconds before the command is killed (default 120)."},
    },
    permission=_risk,
)
def run_shell(ctx, command: str, cwd: str = "~", timeout: int = 120) -> str:
    cwd = os.path.expanduser(cwd or "~")
    if not os.path.isabs(cwd):
        cwd = os.path.join(os.path.expanduser("~"), cwd)
    note = ""
    if not os.path.isdir(cwd):
        note, cwd = f"(Folder {cwd} doesn't exist, so the command ran in the home folder.)\n", os.path.expanduser("~")
    try:
        p = subprocess.run(["bash", "-lc", command], cwd=cwd, capture_output=True, text=True,
                           timeout=max(1, min(int(timeout), 1800)), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") + (e.stderr or "") if isinstance(e.stdout, str) else ""
        return f"Timed out after {timeout}s.\n{out}"
    out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
    return f"{note}exit code {p.returncode}\n{out.strip() or '(no output)'}"


_APP_DIRS = ["/usr/share/applications", "/usr/local/share/applications", "~/.local/share/applications",
             "/var/lib/flatpak/exports/share/applications", "~/.local/share/flatpak/exports/share/applications",
             "/var/lib/snapd/desktop/applications"]


def installed_apps() -> dict[str, dict]:
    """Menu apps from .desktop files: {name: {"exec": ..., "id": ..., "generic": ...}}."""
    apps = {}
    for d in _APP_DIRS:
        for f in sorted(Path(os.path.expanduser(d)).glob("*.desktop")):
            cp = configparser.RawConfigParser(strict=False, interpolation=None)
            try:
                cp.read(f, encoding="utf-8")
                e = cp["Desktop Entry"]
            except Exception:
                continue
            if e.get("Type") != "Application" or e.get("NoDisplay", "").lower() == "true" or not e.get("Exec"):
                continue
            apps.setdefault(e.get("Name", f.stem), {"exec": e["Exec"], "id": f.stem,
                                                     "generic": e.get("GenericName", ""), "keywords": e.get("Keywords", "")})
    return apps


def _match_app(name: str, apps: dict) -> tuple[str | None, list[str]]:
    q = name.strip().lower()
    for n in apps:
        if n.lower() == q or apps[n]["id"].lower() == q:
            return n, []
    for n, a in apps.items():  # "browser" -> Firefox (GenericName "Web Browser"), "files" -> Nemo
        if q and (q in n.lower() or q in a["generic"].lower() or q in a["id"].lower()):
            return n, []
    for n, a in apps.items():
        if q and q in a["keywords"].lower():
            return n, []
    close = difflib.get_close_matches(name, list(apps), n=5, cutoff=0.4)
    return None, close


def _exec_line(desktop_exec: str) -> str:
    return re.sub(r"\s*%[fFuUdDnNickvm]", "", desktop_exec).replace("%%", "%").strip()


@tool(
    description="Start a program. Give its menu name ('Firefox', 'Files', 'Text Editor', 'Visual Studio Code') "
                "or a command line ('code ~/project'). Optionally pass a file/URL to open with it.",
    params={"app": {"type": "string", "description": "app name or command"},
            "open_target": {"type": "string", "description": "optional file, folder or URL to open in it"}},
    permission="ask",
)
def launch_app(ctx, app: str, open_target: str = "") -> str:
    target = os.path.expanduser(open_target) if open_target else ""
    first = shlex.split(app)[0] if app.strip() else ""
    if first and shutil.which(first):
        cmd = app + (f" {shlex.quote(target)}" if target else "")
        label = app
    else:
        apps = installed_apps()
        name, close = _match_app(app, apps)
        if not name:
            return (f"No installed app called '{app}'." + (f" Closest: {', '.join(close)}." if close else "")
                    + " Use list_apps to see installed apps.")
        cmd = _exec_line(apps[name]["exec"]) + (f" {shlex.quote(target)}" if target else "")
        label = name
    subprocess.Popen(["bash", "-lc", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, cwd=os.path.expanduser("~"))
    return f"Started {label}" + (f" with {target}" if target else "") + "."


@tool(
    description="List installed apps (as shown in the menu), optionally filtered by a word.",
    params={"search": {"type": "string", "description": "optional filter, e.g. 'editor', 'browser'"}},
    permission="auto",
)
def list_apps(ctx, search: str = "") -> str:
    apps = installed_apps()
    q = search.lower().strip()
    rows = [f"- {n}" + (f" ({a['generic']})" if a["generic"] else "") for n, a in sorted(apps.items(), key=lambda x: x[0].lower())
            if not q or q in n.lower() or q in a["generic"].lower() or q in a["keywords"].lower()]
    return "\n".join(rows[:150]) or f"No installed apps match '{search}'."


_TLDS = set("com org net io dev app ai co uk us edu gov me tv info biz ly gg xyz ca de fr au in zm za ng ke jp cn "
             "ru br es it nl se no ch eu tech site online store blog news".split())


def _as_url(t: str) -> str | None:
    t = t.strip()
    if re.match(r"^[a-z][a-z0-9+.-]*://", t, re.I) or t.startswith("mailto:"):
        return t
    m = re.match(r"^(www\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.([a-z]{2,})(/\S*)?$", t, re.I)
    if m and (m.group(1) or m.group(4) or m.group(3).lower() in _TLDS) and not os.path.exists(os.path.expanduser(t)):
        return "https://" + t
    return None


@tool(
    description="Open a website, file or folder in the owner's default app (browser, viewer, file manager) "
                "so they can see it. Example targets: 'youtube.com', '~/Downloads', '~/Documents/cv.pdf'.",
    params={"target": {"type": "string", "description": "URL, domain, or path"}},
    permission="auto",
)
def open_with_default(ctx, target: str) -> str:
    url = _as_url(target)
    if url is None:
        from .files import not_found, resolve
        p = resolve(target)
        if not p.exists():
            return not_found(p)
        url = str(p)
    subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return f"Opened {url}"


@tool(
    description="Show a desktop notification to the owner.",
    params={"title": {"type": "string"}, "message": {"type": "string"}},
    permission="auto",
)
def notify(ctx, title: str, message: str = "") -> str:
    subprocess.run(["notify-send", "-a", ctx.config.get("agent.name", "Agent"), title, message], check=False)
    return "Notification shown."
