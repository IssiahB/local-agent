"""Configuration and well-known paths."""
from __future__ import annotations

import os
import shutil
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("LOCAL_AGENT_CONFIG_DIR", "~/.config/local-agent")).expanduser()
DATA_DIR = Path(os.environ.get("LOCAL_AGENT_DATA_DIR", "~/.local/share/local-agent")).expanduser()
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

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        defaults = tomllib.loads(_template("config.toml"))
        path = path or CONFIG_FILE
        user = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return cls(_deep_merge(defaults, user))

    def get(self, dotted: str, default=None):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value) -> None:
        """Runtime-only change (e.g. GUI toggles). Not written back to disk."""
        node = self.data
        *parents, last = dotted.split(".")
        for part in parents:
            node = node.setdefault(part, {})
        node[last] = value


def which(cmd: str) -> str | None:
    return shutil.which(cmd)
