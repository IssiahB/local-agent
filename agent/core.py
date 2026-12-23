"""The agent loop: model <-> tools, with permissions, memory and a thoughts log."""
from __future__ import annotations

import json
import logging
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from . import config as cfg
from .config import Config, ensure_user_files
from .llm import LLMError, Ollama, Reply
from .memory import Memory, ThoughtLog, build_system_prompt
from .models import sampling_for
from .plugins import Registry, Tool

log = logging.getLogger(__name__)


# "Run on its own": the bare model for a set time. It gets no prompt, introduction, memories or instructions,
# only its tools. Whenever it stops before the time is up, it gets this one line and nothing else.
IDLE_NUDGE = "You are idle, continue"
IDLE_PAUSE = 1.0             # seconds before the nudge, so a model that keeps answering nothing can't spin
MAX_AUTO_MINUTES = 24 * 60
MEMORY_PLUGIN = "memory_tools"   # not offered in this mode: it starts and stays blank


def minutes_label(minutes: float) -> str:
    return f"{minutes:g} minute{'' if minutes == 1 else 's'}"


class Hooks(Protocol):
    def on_event(self, kind: str, data: Any) -> None:
        """kind: token | thinking | tool_start | tool_end | status | error | image | video | done
        | user (a request starts) | auto_start, auto_idle, auto_done (running on its own) | reset (new conversation)"""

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
        elif kind == "image":
            print(f"    🖼  picture saved: {data}", flush=True)
        elif kind == "video":
            print(f"    🎞  video saved: {data['video']}", flush=True)
        elif kind == "auto_idle":
            print(f"\n\n━━ {data['text']} ━━", flush=True)
        elif kind == "auto_done":
            print(f"\n\n━━ {data['text']} ━━", flush=True)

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
        self.registry = Registry().load(self.config.get("plugins.disabled", []),
                                        self.config.get("plugins.user_dir") or cfg.PLUGINS_DIR)
        for name, err in self.registry.errors.items():
            self.thoughts.write("warning", f"plugin {name} failed to load: {err}")
        self.ctx = Context(self)
        self.history: list[dict] = []
        self.session_allowed: set[str] = set()
        self._stop = threading.Event()
        self._auto_cancel = threading.Event()  # set by Stop, not when the time is up
        self._in_auto = False
        self._turn: dict = {}   # per-request options: model (e.g. the vision model in live mode), spoken, think

    # ---- public API -------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()
        self._auto_cancel.set()

    def reset(self) -> None:
        self.history.clear()
        self.session_allowed.clear()
        self.thoughts.write("session", "conversation cleared")
        self.hooks.on_event("reset", None)

    def autonomous(self, minutes: float | None = None) -> None:
        """Run on its own for `minutes`, with no input at all: no prompt, introduction, memories, earlier chat or
        instructions. When the model stops before the time is up it gets IDLE_NUDGE. Permissions still apply."""
        self._auto_cancel.clear()
        self._stop.clear()
        self.config.reload_if_changed()
        minutes = float(minutes or self.config.get("autonomous.minutes", 5))
        if not 0 < minutes <= MAX_AUTO_MINUTES:
            raise ValueError(f"Choose between 1 and {MAX_AUTO_MINUTES} minutes.")
        label = minutes_label(minutes)
        self.thoughts.write("session", f"running on its own for {label} (no prompt, memories or instructions)")
        earlier, self.history = self.history, []
        self._in_auto = True
        timer = threading.Timer(minutes * 60, self._time_up)
        timer.daemon = True
        timer.start()
        try:
            self.hooks.on_event("auto_start", {"minutes": minutes, "label": label})
            self._run_bare()
        except LLMError as e:
            self.thoughts.write("error", str(e))
            self.hooks.on_event("error", str(e))
        finally:
            timer.cancel()
            self._in_auto = False
            self.history = earlier + self.history   # so you can ask about it afterwards
            ended = "Stopped" if self._auto_cancel.is_set() else "Time's up" if self._stop.is_set() else "Ended early"
            self.thoughts.write("session", f"running on its own finished: {ended}")
            self.hooks.on_event("auto_done", {"text": f"{ended} · {label}" if ended == "Time's up" else ended})

    def _time_up(self) -> None:
        self._stop.set()
        cancel = getattr(self.hooks, "cancel_approval", None)   # nobody answered in time: that's a no
        if cancel:
            cancel()

    def _run_bare(self) -> None:
        # Ollama only answers if there is a message, so the model starts from an empty one.
        self.history.append({"role": "user", "content": ""})
        while not self._stop.is_set():
            reply = self._call_model(self._tools())
            if self._stop.is_set():                 # cut off mid-reply: keep the text, not half-made tool calls
                self.history.append({"role": "assistant", "content": reply.content})
                self.hooks.on_event("done", reply.content)
                return
            self.history.append(reply.as_message())
            for call in reply.tool_calls:
                result = self._execute(call)
                self.history.append({"role": "tool", "tool_name": call["name"], "content": result})
                if self._stop.is_set():
                    return
            if reply.tool_calls:
                continue
            self.thoughts.write("answer", reply.content)
            self.hooks.on_event("done", reply.content)
            if self._stop.wait(IDLE_PAUSE):
                return
            self.thoughts.write("user", IDLE_NUDGE)
            self.history.append({"role": "user", "content": IDLE_NUDGE})
            self.hooks.on_event("auto_idle", {"text": IDLE_NUDGE})

    def run(self, user_text: str, images: list[str] | None = None, offer_tools: bool = True, *,
            display: str | None = None, model: str | None = None, spoken: bool = False,
            think: bool | None = None) -> str:
        """Handle one user request. Returns the final answer text.
        images: base64 pictures sent with the request (seen directly by a vision model). display: the text to show
        for it (default user_text). model: use another model for this request (live camera mode uses the vision
        model). spoken: the reply will be read aloud, so write it for speaking. think: override deep thinking."""
        self._turn = {"model": model, "spoken": spoken, "think": think}
        try:
            return self._run(user_text, images, offer_tools, display)
        finally:
            self._turn = {}

    def model_name(self) -> str:
        return self._turn.get("model") or self.config.get("llm.model")

    def _think(self) -> bool:
        t = self._turn.get("think")
        return bool(self.config.get("agent.think")) if t is None else bool(t)

    def _run(self, user_text: str, images: list[str] | None, offer_tools: bool, display: str | None) -> str:
        self._stop.clear()
        self.hooks.on_event("user", {"text": display if display is not None else user_text,
                                     "images": len(images or [])})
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
                tools = self._tools()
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
    def _chat_only(self) -> bool:
        return self.model_name() in self.llm.no_tools

    def _tools(self) -> list[Tool]:
        """The tools the model can use right now."""
        if self._chat_only():
            return []
        tools = self.registry.visible(self.ctx)
        return [t for t in tools if t.plugin != MEMORY_PLUGIN] if self._in_auto else tools

    def _bare_messages(self) -> list[dict]:
        """What the model sees when it runs on its own: what it did itself (the newest that fits), nothing else.
        The empty system message keeps Ollama from adding a system prompt stored with the model."""
        budget = (int(self.config.get("llm.num_ctx", 12288)) * 3
                  - len(json.dumps([t.schema() for t in self._tools()])) - 1500 * 3)
        hist = self.history[1:]
        # always keep the newest step whole: the last message, or the last tool calls with their results
        last = max((i for i, m in enumerate(hist) if m["role"] != "tool"), default=0)
        msgs = hist[last:]

        def size(m):
            return len(m.get("content") or "") + len(json.dumps(m.get("tool_calls", "")))
        used = sum(map(size, msgs))
        for m in reversed(hist[:last]):
            if m["role"] == "tool" and len(m["content"]) > 600:
                m = {**m, "content": m["content"][:600] + "\n…[shortened]"}
            if used + size(m) > budget:
                break
            msgs.insert(0, m)
            used += size(m)
        while msgs and msgs[0]["role"] == "tool":
            msgs.pop(0)
        return [{"role": "system", "content": ""}, self.history[0]] + msgs

    def _messages(self) -> list[dict]:
        if self._in_auto:
            return self._bare_messages()
        tools = self._tools()
        system = build_system_prompt(self.config, self.memory, self.registry, self.ctx)
        if self._chat_only():
            system += (f"\n## IMPORTANT: chat only\nThe current model ({self.model_name()}) can't call tools, "
                       "so none of your plugins work right now. Answer from your own knowledge. If the owner needs "
                       "an action, tell them to switch to a model that supports tools (the model menu in the app, or "
                       "`local-agent model use qwen3:8b`).\n")
        reserve = 1500 * 3  # room for the reply
        budget = (int(self.config.get("llm.num_ctx", 12288)) * 3  # ~3 chars/token, conservative
                  - len(system) - len(json.dumps([t.schema() for t in tools])) - reserve)

        def size(m):
            return len(m.get("content") or "") + len(json.dumps(m.get("tool_calls", ""))) + 2000 * len(m.get("images", []))
        # Always keep the current turn (from the latest user message on); add older turns while they fit.
        last_user = max((i for i, m in enumerate(self.history) if m["role"] == "user"), default=0)
        old_limit = 600  # tool results from earlier requests are shortened: the answer already used them

        def shrink(m):
            if m.get("images"):   # pictures from earlier requests: too big to keep sending
                m = {k: v for k, v in m.items() if k != "images"}
                m["content"] = (m.get("content") or "") + "\n[an earlier picture, no longer shown]"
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
        """Per-model-family sampling (see models.sampling_for), plus the context size and any temperature
        set in config.toml."""
        think = self._think()
        opts = {"num_ctx": int(self.config.get("llm.num_ctx", 12288)),
                **sampling_for(str(self.model_name()), think)}
        t = self.config.get("llm.temperature", "auto")
        if t not in (None, "", "auto"):
            opts["temperature"] = float(t)
        return opts

    def _call_model(self, tools: list[Tool]) -> Reply:
        self.hooks.on_event("status", "thinking…")
        think_buf: list[str] = []
        reply = self.llm.chat(
            self.model_name(), self._messages(), [t.schema() for t in tools] or None,
            think=self._think(),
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
        if tool and self._in_auto and tool.plugin == MEMORY_PLUGIN:
            tool = None
        self.thoughts.write("tool call", {"tool": name, "args": args})
        self.hooks.on_event("tool_start", {"name": name, "args": args})
        if tool is None or (tool.available and not tool.available(self.ctx)):
            import difflib
            names = [t.name for t in self._tools()]
            close = difflib.get_close_matches(name, names, n=2, cutoff=0.5)
            result = (f"Error: unknown or unavailable tool '{name}'."
                      + (f" Did you mean {' or '.join(close)}?" if close else f" Available tools: {', '.join(names)}."))
        else:
            level, reason = self.ctx.permission_level(tool, args)
            if level == "deny":
                result = f"Denied: '{name}' is disabled in the owner's settings."
            elif level in ("ask", "ask!") and not (level == "ask" and name in self.session_allowed):
                answer = self.hooks.approve(name, args, reason)
                if self._stop.is_set():   # answered after Stop, or after the time ran out
                    answer = "no"
                self.thoughts.write("permission", f"{name}: {answer}")
                if answer == "always" and level == "ask":
                    self.session_allowed.add(name)
                result = self._invoke(tool, args) if answer in ("yes", "always") else (
                    "Denied." if self._in_auto else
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
