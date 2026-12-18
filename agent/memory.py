"""Long-term memory file, the running thoughts log, and the session introduction."""
from __future__ import annotations

import datetime as dt
import json
import platform
import threading
from pathlib import Path

from . import config as cfg


class Memory:
    """memory.md: one bullet per memory, plain markdown so the owner can edit it by hand."""

    def __init__(self, path: Path | None = None):
        self.path = path or cfg.MEMORY_FILE
        self._lock = threading.Lock()

    def entries(self) -> list[str]:
        if not self.path.exists():
            return []
        return [l[2:].strip() for l in self.path.read_text(encoding="utf-8").splitlines() if l.startswith("- ")]

    def add(self, text: str, category: str = "") -> str:
        text = " ".join(text.split())
        if not text:
            return "Nothing to remember."
        if text.lower() in (e.lower().split("] ", 1)[-1] for e in self.entries()):
            return "Already remembered."
        stamp = dt.date.today().isoformat()
        line = f"- [{stamp}{' ' + category if category else ''}] {text}\n"
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(line)
        return f"Saved to memory: {text}"

    def search(self, query: str, limit: int = 20) -> list[str]:
        words = [w for w in query.lower().split() if len(w) > 2] or [query.lower()]
        scored = [(sum(w in e.lower() for w in words), e) for e in self.entries()]
        return [e for s, e in sorted(scored, key=lambda x: -x[0]) if s > 0][:limit]

    def remove(self, text: str) -> int:
        with self._lock:
            lines = self.path.read_text(encoding="utf-8").splitlines(keepends=True)
            keep = [l for l in lines if not (l.startswith("- ") and text.lower() in l.lower())]
            self.path.write_text("".join(keep), encoding="utf-8")
        return len(lines) - len(keep)

    def as_prompt(self, max_chars: int = 4000) -> str:
        items = self.entries()
        out, total = [], 0
        for e in reversed(items):  # newest first wins when over budget
            total += len(e) + 3
            if total > max_chars:
                out.append(f"... ({len(items) - len(out)} older memories not shown; use `recall` to search them)")
                break
            out.append(f"- {e}")
        return "\n".join(reversed(out)) or "(no memories yet)"


class ThoughtLog:
    """thoughts.log: a scratch log of what the agent is thinking and doing. Reset each session."""

    def __init__(self, path: Path | None = None, reset: bool = True):
        self.path = path or cfg.THOUGHTS_FILE
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if reset:
            self.path.write_text(f"=== session started {dt.datetime.now():%Y-%m-%d %H:%M:%S} ===\n", encoding="utf-8")

    def write(self, kind: str, text: str | dict) -> None:
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False)
        text = text.strip()
        if not text:
            return
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(f"[{dt.datetime.now():%H:%M:%S}] {kind.upper()}: {text}\n")


def build_system_prompt(conf: cfg.Config, memory: Memory, tools: list, escalation_on: bool) -> str:
    intro = cfg.INTRO_FILE.read_text(encoding="utf-8") if cfg.INTRO_FILE.exists() else cfg._template("INTRODUCTION.md")
    name = conf.get("agent.name", "Atlas")
    user = conf.get("agent.user_name") or ""
    intro = intro.replace("{agent_name}", name).replace("{user_name_or_owner}", user or "the owner")
    by_plugin: dict[str, list] = {}
    for t in tools:
        by_plugin.setdefault(t.plugin, []).append(t)
    caps = []
    for plugin, ts in sorted(by_plugin.items()):
        caps.append(f"- **{plugin}**: " + "; ".join(f"`{t.name}` — {t.description.splitlines()[0]}" for t in ts))
    now = dt.datetime.now().astimezone()
    return (
        f"{intro}\n\n"
        f"## Your current capabilities (plugins loaded this session)\n" + "\n".join(caps) + "\n\n"
        f"Ask-Claude collaboration is currently **{'ON' if escalation_on else 'OFF'}**.\n\n"
        f"## Your memories\n{memory.as_prompt()}\n\n"
        f"## Session facts\n- Now: {now:%A %Y-%m-%d %H:%M %Z}\n- Host: {platform.node()} ({platform.system()} {platform.release()})\n"
        f"- Home directory: {Path.home()}\n" + (f"- Owner's name: {user}\n" if user else "")
    )
