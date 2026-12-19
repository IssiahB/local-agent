"""Configuration and well-known paths."""
from __future__ import annotations

import os
import shutil
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from .system import config_dir, data_dir

CONFIG_DIR = config_dir()
DATA_DIR = data_dir()
PLUGINS_DIR = CONFIG_DIR / "plugins"
CONFIG_FILE = CONFIG_DIR / "config.toml"
INTRO_FILE = DATA_DIR / "INTRODUCTION.md"
MEMORY_FILE = DATA_DIR / "memory.md"
THOUGHTS_FILE = DATA_DIR / "thoughts.log"


def _template(name: str) -> str:
    return resources.files("agent.templates").joinpath(name).read_text(encoding="utf-8")


def ensure_user_files() -> None:
    """Create config/data dirs and copy templates on first run (never overwrites)."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for target, name in ((CONFIG_FILE, "config.toml"), (INTRO_FILE, "INTRODUCTION.md"), (MEMORY_FILE, "memory.md")):
        if not target.exists():
            target.write_text(_template(name), encoding="utf-8")


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


@dataclass
class Config:
    data: dict = field(default_factory=dict)
    path: Path | None = None
    mtime: float = 0.0
    overrides: dict = field(default_factory=dict)  # runtime changes (GUI toggles), survive reloads

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or CONFIG_FILE
        c = cls(path=path)
        c._read()
        return c

    def _read(self) -> None:
        defaults = tomllib.loads(_template("config.toml"))
        exists = self.path is not None and self.path.exists()
        user = tomllib.loads(self.path.read_text(encoding="utf-8")) if exists else {}
        self.mtime = self.path.stat().st_mtime if exists else 0.0
        self.data = _deep_merge(defaults, user)
        for k, v in self.overrides.items():
            self._put(k, v)

    def reload_if_changed(self) -> bool:
        """Re-read config.toml if it was edited since last load (e.g. by setup-gmail)."""
        if self.path is None or not self.path.exists() or self.path.stat().st_mtime == self.mtime:
            return False
        try:
            self._read()
        except tomllib.TOMLDecodeError:
            return False  # half-saved or broken file: keep the old settings
        return True

    def get(self, dotted: str, default=None):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value) -> None:
        """Runtime-only change (e.g. GUI toggles). Not written back to disk."""
        self.overrides[dotted] = value
        self._put(dotted, value)

    def _put(self, dotted: str, value) -> None:
        node = self.data
        *parents, last = dotted.split(".")
        for part in parents:
            node = node.setdefault(part, {})
        node[last] = value


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_setting(section: str, key: str, value, path: Path | None = None) -> None:
    """Write `key = value` under [section] in config.toml (keeping comments), adding the section if needed."""
    import re
    path = path or CONFIG_FILE
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = f"{key} = {_toml_value(value)}"
    m = re.search(rf"(?ms)^\[{re.escape(section)}\]\s*\n(.*?)(?=^\[|\Z)", text)
    pat = rf"(?m)^#?[ \t]*{re.escape(key)}[ \t]*=.*$"
    if m and re.search(pat, m.group(1)):
        body = re.sub(pat, lambda _: line, m.group(1), count=1)
        text = text[:m.start(1)] + body + text[m.end(1):]
    elif m:
        text = text[:m.start(1)] + line + "\n" + text[m.start(1):]
    else:
        text = text.rstrip() + f"\n\n[{section}]\n{line}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def which(cmd: str) -> str | None:
    return shutil.which(cmd)
