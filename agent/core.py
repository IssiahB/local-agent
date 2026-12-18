"""The agent loop: model <-> tools, with permissions, memory and a thoughts log."""
from __future__ import annotations

import json
import logging
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from .config import Config, ensure_user_files
from .llm import LLMError, Ollama, Reply
from .memory import Memory, ThoughtLog, build_system_prompt
from .plugins import Registry, Tool

log = logging.getLogger(__name__)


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

    # ---- public API -------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()

    def reset(self) -> None:
        self.history.clear()
        self.session_allowed.clear()
        self.thoughts.write("session", "conversation cleared")

    def run(self, user_text: str, images: list[str] | None = None) -> str:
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
                offer_tools = step < max_steps
                if not offer_tools:
                    self.history.append({"role": "user", "content":
                        "[system] Step limit reached. Stop using tools. Summarise what you did, what's left, "
                        "and suggest how to continue (e.g. asking Claude, or the owner doing a step)."})
                reply = self._call_model(tools if offer_tools else [])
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
        msgs = list(self.history[last_user:])
        used = sum(map(size, msgs))
        for m in reversed(self.history[:last_user]):
            if used + size(m) > budget:
                break
            msgs.insert(0, m)
            used += size(m)
        while msgs and msgs[0]["role"] == "tool":  # don't start with an orphaned tool result
            msgs.pop(0)
        return [{"role": "system", "content": system}] + msgs

    def _call_model(self, tools: list[Tool]) -> Reply:
        self.hooks.on_event("status", "thinking…")
        think_buf: list[str] = []
        reply = self.llm.chat(
            self.config.get("llm.model"), self._messages(), [t.schema() for t in tools] or None,
            think=bool(self.config.get("agent.think")),
            options={"num_ctx": int(self.config.get("llm.num_ctx", 12288)),
                     "temperature": float(self.config.get("llm.temperature", 0.6))},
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
            result = f"Error: unknown or unavailable tool '{name}'."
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
        args = {k: _coerce(v, tool.params[k].get("type")) for k, v in args.items() if k in tool.params}
        missing = [r for r in tool.required if r not in args]
        if missing:
            return f"Error: missing required argument(s) {missing} for {tool.name}."
        try:
            out = tool.func(self.ctx, **args)
        except Exception as e:
            log.debug(traceback.format_exc())
            return f"Error running {tool.name}: {type(e).__name__}: {e}"
        if out is None:
            return "Done."
        return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
