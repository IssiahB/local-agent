"""Run shell commands."""
import os
import re
import subprocess

from . import tool

GUIDE = (
    "run_shell is the most powerful and reliable tool: system info (df, free, ps, ip), installed programs, "
    "git, scripts, file moves/renames in bulk. Commands must be non-interactive. launch_app starts GUI "
    "programs; open_with_default opens a file/URL/folder in its default app; notify pops up a notification."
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
    try:
        p = subprocess.run(["bash", "-lc", command], cwd=cwd, capture_output=True, text=True,
                           timeout=max(1, min(int(timeout), 1800)), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") + (e.stderr or "") if isinstance(e.stdout, str) else ""
        return f"Timed out after {timeout}s.\n{out}"
    out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
    return f"exit code {p.returncode}\n{out.strip() or '(no output)'}"


@tool(
    description="Start a GUI application or long-running program in the background (doesn't wait for it). "
                "Example: 'firefox', 'code ~/project', 'nemo ~/Downloads'.",
    params={"command": {"type": "string", "description": "Program and arguments to launch."}},
    permission="ask",
)
def launch_app(ctx, command: str) -> str:
    subprocess.Popen(["bash", "-lc", command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, cwd=os.path.expanduser("~"))
    return f"Launched: {command}"


@tool(
    description="Open a URL, file or folder with the owner's default application (browser, viewer, file manager).",
    params={"target": {"type": "string", "description": "URL or path to open."}},
    permission="auto",
)
def open_with_default(ctx, target: str) -> str:
    target = target if "://" in target else os.path.expanduser(target)
    subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return f"Opened {target}"


@tool(
    description="Show a desktop notification to the owner.",
    params={"title": {"type": "string"}, "message": {"type": "string"}},
    permission="auto",
)
def notify(ctx, title: str, message: str = "") -> str:
    subprocess.run(["notify-send", "-a", ctx.config.get("agent.name", "Agent"), title, message], check=False)
    return "Notification shown."
