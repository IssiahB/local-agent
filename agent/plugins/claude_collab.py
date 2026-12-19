"""Collaborate with Claude via the owner's own Claude Code login (`claude -p`).

Only offered when escalation is switched ON (config or GUI toggle), and every call asks the owner.
Claude runs with read-only tools by default: it advises and plans; the local agent does the work.
"""
import json
import os
import shutil
import subprocess

from . import tool
from ..system import describe

GUIDE = (
    "Ask Claude for hard problems (complex code, debugging, deep reasoning, careful writing) or after two "
    "failed attempts. Send a complete, self-contained request. Then carry out Claude's advice with your own tools."
)
UNAVAILABLE = ("Ask-Claude is switched OFF. If a task is clearly beyond you, tell the owner and suggest "
               "turning on 'Ask Claude' in the app (it needs the Claude Code CLI: `local-agent setup claude`).")

ROLE = (
    "You are advising a small local AI agent that runs on its owner's computer ({system}). "
    "The agent has tools for shell, files, web, Gmail drafts, and mouse/keyboard control, and will carry out "
    "your advice itself. You may read files and search the web, but do not modify anything. "
    "Reply with a clear, concrete answer or a numbered step-by-step plan, including exact commands or code "
    "where useful. Be concise: the agent has a small context window."
)


def _available(ctx) -> bool:
    return ctx.escalation_on and shutil.which(ctx.config.get("escalation.command", "claude")) is not None


@tool(
    description="Ask Claude (a much stronger AI, using the owner's Claude account) for help with a hard problem: "
                "complex code/debugging, deep reasoning, careful writing, or when you're stuck. Include the goal, "
                "what you tried, exact errors and relevant file paths. Claude replies with advice/plans you then carry out.",
    params={"request": {"type": "string", "description": "Full, self-contained description of what you need."},
            "working_dir": {"type": "string", "description": "Folder Claude may read files in (default: home)."},
            "continue_conversation": {"type": "boolean",
                                      "description": "Continue the previous Claude conversation from this session."}},
    permission=lambda a: ("ask!", "Uses your Claude account (subscription usage)."),
    available=_available,
)
def ask_claude(ctx, request: str, working_dir: str = "~", continue_conversation: bool = False) -> str:
    conf = ctx.config
    cmd = [conf.get("escalation.command", "claude"), "-p", request, "--output-format", "json",
           "--append-system-prompt", ROLE.replace("{system}", describe()),
           "--allowedTools", ",".join(conf.get("escalation.allowed_tools", [])),
           "--disallowedTools", "Bash,Edit,Write,NotebookEdit"]
    prev = getattr(ctx.agent, "_claude_session", None)
    if continue_conversation and prev:
        cmd += ["--resume", prev]
    ctx.status("asking Claude…")
    ctx.think(f"Escalating to Claude: {request[:300]}")
    try:
        wd = os.path.expanduser(working_dir or "~")
        p = subprocess.run(cmd, cwd=wd if os.path.isdir(wd) else os.path.expanduser("~"), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=int(conf.get("escalation.timeout", 300)), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "Claude did not answer in time."
    if p.returncode != 0 and not p.stdout.strip():
        err = (p.stderr or "").strip()[:800]
        hint = " Run `claude` once in a terminal to log in." if "login" in err.lower() or "auth" in err.lower() else ""
        return f"Claude call failed (exit {p.returncode}): {err}{hint}"
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError:
        return p.stdout.strip()[:8000]
    ctx.agent._claude_session = data.get("session_id")
    if data.get("is_error"):
        return f"Claude reported an error: {data.get('result', '')}"
    return "Claude says:\n" + (data.get("result") or "").strip()
