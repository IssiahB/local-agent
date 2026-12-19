"""The agent loop: model <-> tools, with permissions, memory and a thoughts log."""
from __future__ import annotations

import json
import logging
import re
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from .config import Config, ensure_user_files
from .llm import LLMError, Ollama, Reply
from .memory import Memory, ThoughtLog, build_system_prompt
from .plugins import Registry, Tool

log = logging.getLogger(__name__)


AUTONOMOUS_KICKOFF = """[Autonomous mode: the owner started you WITHOUT a request, to see what you do on your own.]

Choose something genuinely useful for the owner, based on "About your owner", your memories, and what you can
observe on this computer and in their connected accounts. Ideas: summarise new email and flag anything urgent;
check disk space, memory or pending updates; check their GitHub repositories or website for problems; spot
clutter in Downloads; learn useful facts about their setup and save them with `remember`.

Rules for autonomous mode:
- Do ONE task per round, start to finish, then report it: a **bold title**, what you did, what you found, and
  at most one suggestion.
- Look and report; don't change things. Never send, buy, delete, install, or change settings: suggest it
  instead. Permission prompts still apply; if the owner denies something, move on to another task.
- Stay out of private areas (passwords, recovery codes, keys, finances, folders like "Secure") and don't read
  personal documents unless clearly relevant to a task.
- Your memories are yours to use: build on what you know about the owner. Memories tagged [... autonomous]
  list what you did in earlier autonomous sessions: pick something new, or re-check only if it's worth it.
- Save useful new facts with `remember` as you go. Don't repeat a task you already did in this session.

This is round 1 of {rounds}. Pick your first task now."""

AUTONOMOUS_NEXT = """[Autonomous mode] Round {i} of {rounds}. Pick the next most useful task: a different one from the
earlier rounds. If nothing worthwhile is left, reply starting with "Nothing more to do" and stop."""

AUTONOMOUS_SUMMARY = """[Autonomous mode] Session over. Without using tools, give the owner a short wrap-up: a bullet per task
you did with the key finding, then your single most useful suggestion."""

AUTONOMOUS_DONE = "nothing more to do"


class Hooks(Protocol):
    def on_event(self, kind: str, data: Any) -> None:
        """kind: token | thinking | tool_start | tool_end | status | error | done"""

    def approve(self, tool: str, args: dict, reason: str) -> str:
        """Return "yes", "always" (for the rest of this session) or "no"."""


class ConsoleHooks:
    """Simple terminal implementation used by the CLI."""

    def on_event(self, kind, data):
        if kind == "token":
            print(data, end="", flush=True)
        elif kind == "tool_start":
            print(f"\n  → {data['name']}({_short(data['args'])})", flush=True)
        elif kind == "tool_end":
            print(f"    {_short(data['result'], 200)}", flush=True)
        elif kind == "error":
            print(f"\n[error] {data}", flush=True)

    def approve(self, tool, args, reason):
        print(f"\n⚠  Permission needed: {tool}({json.dumps(args, ensure_ascii=False)[:500]})")
        if reason:
            print(f"   {reason}")
        ans = input("   Allow? [y]es / [a]lways this session / [N]o: ").strip().lower()
        return {"y": "yes", "yes": "yes", "a": "always", "always": "always"}.get(ans, "no")


# Argument names small models often use instead of the declared ones.
_ALIASES = {
    "path": ("file", "file_path", "filepath", "filename", "file_name", "dir", "directory", "folder_path", "location"),
    "folder": ("dir", "directory", "path", "folder_path", "location", "root"),
    "command": ("cmd", "shell_command", "bash", "script"),
    "query": ("q", "search", "search_query", "keywords", "term", "question"),
    "url": ("link", "website", "page", "href", "address"),
    "target": ("url", "path", "file", "link", "location"),
    "text": ("content", "string", "value", "message", "input"),
    "content": ("text", "data", "body", "contents"),
    "app": ("application", "program", "name", "app_name", "command"),
    "email_id": ("id", "uid", "message_id", "mail_id"),
    "fact": ("memory", "text", "content", "info", "note"),
    "keys": ("key", "shortcut", "combo", "hotkey"),
    "title": ("window", "name", "window_title", "app"),
}


def repair_args(tool: Tool, raw: dict) -> tuple[dict, str]:
    """Fix the argument mistakes small models make. Returns (args, error message or "")."""
    import difflib
    params = tool.params
    args, unknown = {}, {}
    for k, v in (raw or {}).items():
        if k in params:
            args[k] = v
        else:
            unknown[k] = v
    for k, v in list(unknown.items()):  # wrong name for a real parameter
        free = [p for p in params if p not in args]
        target = next((p for p in free if k.lower() in _ALIASES.get(p, ())), None)
        target = target or next(iter(difflib.get_close_matches(k.lower(), free, n=1, cutoff=0.75)), None)
        if target:
            args[target] = unknown.pop(k)
    missing = [r for r in tool.required if r not in args]
    if len(missing) == 1 and len(unknown) == 1:  # one unknown value for the one thing we need
        args[missing[0]] = unknown.popitem()[1]
        missing = []
    if missing:
        return args, (f"Error: {tool.name} needs {', '.join(repr(m) for m in missing)}. "
                      f"Its parameters are: {', '.join(params)}.")
    for k, v in list(args.items()):
        spec = params[k]
        v = _coerce(v, spec.get("type"))
        if "enum" in spec and v not in spec["enum"]:
            choices = [str(c) for c in spec["enum"]]
            norm = str(v).strip().lower().replace(" ", "_").replace("-", "_")
            match = next((c for c in choices if c.lower() == norm), None) or \
                next(iter(difflib.get_close_matches(norm, choices, n=1, cutoff=0.6)), None)
            if match is None:
                return args, f"Error: {k}={v!r} is not allowed for {tool.name}. Choose one of: {', '.join(choices)}."
            v = match
        args[k] = v
    return args, ""


def _coerce(value, typ):
    """Small models often send "True" or "5" as strings; convert to the declared JSON type."""
    if not isinstance(value, str):
        return value
    v = value.strip()
    if typ == "boolean":
        if v.lower() in ("true", "yes", "1"):
            return True
        if v.lower() in ("false", "no", "0", "", "none", "null"):
            return False
    elif typ == "integer":
        try:
            return int(float(v))
        except ValueError:
            pass
    elif typ == "number":
        try:
            return float(v)
        except ValueError:
            pass
    return value


def _short(x, n=120) -> str:
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


@dataclass
class Context:
    """What plugins get as their first argument."""
    agent: "Agent"

    @property
    def config(self) -> Config:
        return self.agent.config

    @property
    def memory(self) -> Memory:
        return self.agent.memory

    @property
    def llm(self) -> Ollama:
        return self.agent.llm

    @property
    def escalation_on(self) -> bool:
        return bool(self.agent.config.get("escalation.enabled"))

    def think(self, text: str) -> None:
        self.agent.thoughts.write("note", text)

    def status(self, text: str) -> None:
        self.agent.hooks.on_event("status", text)

    def permission_level(self, tool: Tool, args: dict) -> tuple[str, str]:
        override = self.config.get(f"permissions.{tool.name}")
        if callable(tool.permission):
            level, reason = tool.permission(args)
        else:
            level, reason = tool.permission, ""
        if level == "ask!":  # plugin insists (e.g. sudo): config can't downgrade to auto
            return ("deny" if override == "deny" else "ask!"), reason
        return (override or level), reason


class Agent:
    def __init__(self, config: Config | None = None, hooks: Hooks | None = None, *, reset_thoughts: bool = True):
        ensure_user_files()
        self.config = config or Config.load()
        self.hooks = hooks or ConsoleHooks()
        self.llm = Ollama(self.config.get("llm.host"), self.config.get("llm.keep_alive", "15m"))
        self.memory = Memory()
        self.thoughts = ThoughtLog(reset=reset_thoughts)
        self.registry = Registry().load(self.config.get("plugins.disabled", []), self.config.get("plugins.user_dir"))
        for name, err in self.registry.errors.items():
            self.thoughts.write("warning", f"plugin {name} failed to load: {err}")
        self.ctx = Context(self)
        self.history: list[dict] = []
        self.session_allowed: set[str] = set()
        self._stop = threading.Event()
        self._auto_cancel = threading.Event()  # Stop also ends autonomous mode (run() clears _stop each round)

    # ---- public API -------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()
        self._auto_cancel.set()

    def reset(self) -> None:
        self.history.clear()
        self.session_allowed.clear()
        self.thoughts.write("session", "conversation cleared")

    def autonomous(self, rounds: int | None = None, on_round=None) -> list[str]:
        """Let the agent choose its own tasks for up to `rounds` rounds, then summarise.
        on_round(i, total, label) is called before each round (for the UI). Permissions still apply."""
        rounds = max(1, int(rounds or self.config.get("autonomous.max_rounds", 5)))
        answers = []
        self._auto_cancel.clear()
        self.thoughts.write("session", f"autonomous mode started ({rounds} rounds max)")
        for i in range(1, rounds + 1):
            if self._auto_cancel.is_set():
                break
            on_round and on_round(i, rounds, f"Round {i} of {rounds}")
            if self._auto_cancel.is_set():
                break
            prompt = AUTONOMOUS_KICKOFF.format(rounds=rounds) if i == 1 else AUTONOMOUS_NEXT.format(i=i, rounds=rounds)
            answer = self.run(prompt)
            answers.append(answer)
            if self._auto_cancel.is_set() or answer.startswith("Error:"):
                self._journal(answers)
                return answers
            if AUTONOMOUS_DONE in answer.lower()[:200]:
                break
        if len(answers) > 1 and not self._auto_cancel.is_set():
            on_round and on_round(0, rounds, "Wrap-up")
            answers.append(self.run(AUTONOMOUS_SUMMARY, offer_tools=False))
        self._journal(answers)
        self.thoughts.write("session", "autonomous mode finished")
        return answers

    def _journal(self, answers: list[str], keep: int = 3) -> None:
        """Remember what this autonomous session did, so the next one builds on it (keeps the last `keep`)."""
        titles = []
        for a in answers:
            m = re.search(r"\*\*(.+?)\*\*", a or "")
            if m and AUTONOMOUS_DONE not in a.lower()[:200] and m.group(1).strip(" :") not in titles:
                titles.append(m.group(1).strip(" :"))
        if not titles:
            return
        old = [e for e in self.memory.entries() if " autonomous] " in e]
        for e in old[: max(0, len(old) - keep + 1)]:
            self.memory.remove(e.split("] ", 1)[-1])
        self.memory.add("Autonomous session did: " + "; ".join(titles[:6]), category="autonomous")

    def run(self, user_text: str, images: list[str] | None = None, offer_tools: bool = True) -> str:
        """Handle one user request. Returns the final answer text."""
        self._stop.clear()
        if self.config.reload_if_changed():
            self.thoughts.write("session", "config.toml changed; settings reloaded")
        self.thoughts.write("user", user_text)
        msg = {"role": "user", "content": user_text}
        if images:
            msg["images"] = images
        self.history.append(msg)
        max_steps = int(self.config.get("agent.max_steps", 15))
        try:
            for step in range(max_steps + 1):
                tools = self.registry.visible(self.ctx)
                use_tools = offer_tools and step < max_steps
                if offer_tools and not use_tools:
                    self.history.append({"role": "user", "content":
                        "[system] Step limit reached. Stop using tools. Summarise what you did, what's left, "
                        "and suggest how to continue (e.g. asking Claude, or the owner doing a step)."})
                reply = self._call_model(tools if use_tools else [])
                if self._stop.is_set():
                    self.history.append(reply.as_message())
                    self.hooks.on_event("done", reply.content + "\n[stopped]")
                    return reply.content + "\n[stopped]"
                self.history.append(reply.as_message())
                if not reply.tool_calls:
                    self.thoughts.write("answer", reply.content)
                    self.hooks.on_event("done", reply.content)
                    return reply.content
                for call in reply.tool_calls:
                    result = self._execute(call)
                    self.history.append({"role": "tool", "tool_name": call["name"], "content": result})
                    if self._stop.is_set():
                        break
            return ""
        except LLMError as e:
            self.thoughts.write("error", str(e))
            self.hooks.on_event("error", str(e))
            return f"Error: {e}"

    # ---- internals --------------------------------------------------------
    def _messages(self) -> list[dict]:
        tools = self.registry.visible(self.ctx)
        system = build_system_prompt(self.config, self.memory, self.registry, self.ctx)
        reserve = 1500 * 3  # room for the reply
        budget = (int(self.config.get("llm.num_ctx", 12288)) * 3  # ~3 chars/token, conservative
                  - len(system) - len(json.dumps([t.schema() for t in tools])) - reserve)

        def size(m):
            return len(m.get("content") or "") + len(json.dumps(m.get("tool_calls", ""))) + 2000 * len(m.get("images", []))
        # Always keep the current turn (from the latest user message on); add older turns while they fit.
        last_user = max((i for i, m in enumerate(self.history) if m["role"] == "user"), default=0)
        old_limit = 600  # tool results from earlier requests are shortened: the answer already used them

        def shrink(m):
            c = m.get("content") or ""
            if m["role"] == "tool" and len(c) > old_limit:
                return {**m, "content": c[:old_limit] + f"\n…[earlier result shortened; run the tool again if you need it]"}
            return m
        msgs = list(self.history[last_user:])
        used = sum(map(size, msgs))
        for m in reversed([shrink(m) for m in self.history[:last_user]]):
            if used + size(m) > budget:
                break
            msgs.insert(0, m)
            used += size(m)
        while msgs and msgs[0]["role"] == "tool":  # don't start with an orphaned tool result
            msgs.pop(0)
        return [{"role": "system", "content": system}] + msgs

    def _sampling(self) -> dict:
        """Qwen3's recommended settings: thinking T=0.6/top_p=0.95, non-thinking T=0.7/top_p=0.8, top_k=20.
        Greedy or high-temperature sampling makes its reasoning loop ("Wait, …") and repeat itself."""
        think = bool(self.config.get("agent.think"))
        opts = {"num_ctx": int(self.config.get("llm.num_ctx", 12288)), "top_k": 20, "min_p": 0,
                "temperature": 0.6 if think else 0.7, "top_p": 0.95 if think else 0.8}
        t = self.config.get("llm.temperature", "auto")
        if t not in (None, "", "auto"):
            opts["temperature"] = float(t)
        return opts

    def _call_model(self, tools: list[Tool]) -> Reply:
        self.hooks.on_event("status", "thinking…")
        think_buf: list[str] = []
        reply = self.llm.chat(
            self.config.get("llm.model"), self._messages(), [t.schema() for t in tools] or None,
            think=bool(self.config.get("agent.think")),
            options=self._sampling(),
            on_token=lambda t: self.hooks.on_event("token", t),
            on_thinking=lambda t: (think_buf.append(t), self.hooks.on_event("thinking", t)),
            should_stop=self._stop.is_set,
        )
        if reply.thinking:
            self.thoughts.write("thinking", reply.thinking)
        return reply

    def _execute(self, call: dict) -> str:
        name, args = call["name"], call.get("arguments") or {}
        tool = self.registry.tools.get(name)
        self.thoughts.write("tool call", {"tool": name, "args": args})
        self.hooks.on_event("tool_start", {"name": name, "args": args})
        if tool is None or (tool.available and not tool.available(self.ctx)):
            import difflib
            names = [t.name for t in self.registry.visible(self.ctx)]
            close = difflib.get_close_matches(name, names, n=2, cutoff=0.5)
            result = (f"Error: unknown or unavailable tool '{name}'."
                      + (f" Did you mean {' or '.join(close)}?" if close else f" Available tools: {', '.join(names)}."))
        else:
            level, reason = self.ctx.permission_level(tool, args)
            if level == "deny":
                result = f"Denied: '{name}' is disabled in the owner's settings."
            elif level in ("ask", "ask!") and not (level == "ask" and name in self.session_allowed):
                answer = self.hooks.approve(name, args, reason)
                self.thoughts.write("permission", f"{name}: {answer}")
                if answer == "always" and level == "ask":
                    self.session_allowed.add(name)
                result = self._invoke(tool, args) if answer in ("yes", "always") else (
                    "The owner DENIED this action. Do not try to achieve it another way; "
                    "ask the owner how they'd like to proceed.")
            else:
                result = self._invoke(tool, args)
        limit = int(self.config.get("llm.max_tool_output_chars", 6000))
        if len(result) > limit:
            result = result[:limit] + f"\n…[truncated {len(result) - limit} chars]"
        self.thoughts.write("tool result", _short(result, 600))
        self.hooks.on_event("tool_end", {"name": name, "result": result})
        return result

    def _invoke(self, tool: Tool, args: dict) -> str:
        args, problem = repair_args(tool, args)
        if problem:
            return problem
        try:
            out = tool.func(self.ctx, **args)
        except Exception as e:
            log.debug(traceback.format_exc())
            return f"Error running {tool.name}: {type(e).__name__}: {e}"
        if out is None:
            return "Done."
        return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
