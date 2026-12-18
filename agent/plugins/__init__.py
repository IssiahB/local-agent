"""Plugin system.

A plugin is a Python module that defines tools with the @tool decorator:

    from agent.plugins import tool

    @tool(
        description="Say hello to someone.",
        params={"name": {"type": "string", "description": "Who to greet"}},
        permission="auto",
    )
    def say_hello(ctx, name: str) -> str:
        return f"Hello {name}!"

Built-in plugins live in this package; your own go in ~/.config/local-agent/plugins/*.py.
`permission` is "auto", "ask" or "deny", or a function(args) -> (level, reason) for per-call decisions.

Optional module-level variables, shown to the model in its system prompt:
    GUIDE = "When and how to use this plugin's tools."
    UNAVAILABLE = "Why the tools may be missing and how the owner can fix it."
    def session_state(ctx) -> str: ...   # one line of live state for the prompt, e.g. "Browser is on <url>"
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import logging
import pkgutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

PermissionSpec = str | Callable[[dict], tuple[str, str]]


@dataclass
class Tool:
    name: str
    description: str
    params: dict[str, dict]
    required: list[str]
    func: Callable[..., Any]
    permission: PermissionSpec = "ask"
    plugin: str = ""
    available: Callable[[Any], bool] | None = None  # ctx -> bool; hide tool when False

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {"type": "object", "properties": self.params, "required": self.required},
            },
        }


def tool(*, description: str, params: dict | None = None, required: list[str] | None = None,
         permission: PermissionSpec = "ask", name: str | None = None,
         available: Callable[[Any], bool] | None = None):
    """Register a function as a tool. The function receives (ctx, **arguments)."""
    def deco(func):
        params_ = params or {}
        if required is None:
            sig = inspect.signature(func)
            req = [p for p in params_ if p in sig.parameters and sig.parameters[p].default is inspect._empty]
        else:
            req = list(required)
        t = Tool(name or func.__name__, description.strip(), params_, req, func, permission,
                 func.__module__.rsplit(".", 1)[-1], available)
        module = sys.modules[func.__module__]
        module.__dict__.setdefault("__tools__", []).append(t)
        return func
    return deco


@dataclass
class Registry:
    tools: dict[str, Tool] = field(default_factory=dict)
    plugins: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    modules: dict[str, object] = field(default_factory=dict)

    def _add_module(self, plugin_name: str, module) -> None:
        for t in getattr(module, "__tools__", []):
            t.plugin = plugin_name
            if t.name in self.tools:
                log.warning("tool %s from %s overrides an earlier one", t.name, plugin_name)
            self.tools[t.name] = t
        self.plugins.append(plugin_name)
        self.modules[plugin_name] = module

    def load(self, disabled: list[str] | None = None, user_dir: str | Path | None = None) -> "Registry":
        disabled = set(disabled or [])
        for mod in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
            if mod.name.startswith("_") or mod.name in disabled:
                continue
            try:
                self._add_module(mod.name, importlib.import_module(f"{__name__}.{mod.name}"))
            except Exception as e:  # a broken plugin must not take the agent down
                self.errors[mod.name] = f"{type(e).__name__}: {e}"
                log.exception("plugin %s failed to load", mod.name)
        udir = Path(user_dir).expanduser() if user_dir else None
        if udir and udir.is_dir():
            for path in sorted(udir.glob("*.py")):
                if path.stem.startswith("_") or path.stem in disabled:
                    continue
                name = f"local_agent_user_plugins.{path.stem}"
                try:
                    spec = importlib.util.spec_from_file_location(name, path)
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[name] = module
                    spec.loader.exec_module(module)
                    self._add_module(path.stem, module)
                except Exception as e:
                    sys.modules.pop(name, None)
                    self.errors[path.stem] = f"{type(e).__name__}: {e}"
                    log.exception("user plugin %s failed to load", path)
        return self

    def visible(self, ctx) -> list[Tool]:
        """Tools to offer the model right now (drops denied and unavailable ones)."""
        out = []
        for t in self.tools.values():
            if isinstance(t.permission, str) and ctx.permission_level(t, {})[0] == "deny":
                continue
            if t.available and not t.available(ctx):
                continue
            out.append(t)
        return out
