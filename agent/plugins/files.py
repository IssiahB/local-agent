"""Read, list, search and write files."""
import fnmatch
import os
import re
from pathlib import Path

from . import tool

GUIDE = (
    "Local files. find_files to locate things by name/content, list_dir to browse, read_file to read "
    "(in slices for big files). Prefer edit_file over write_file for changing existing files. "
    "'~' means the owner's home folder."
)

_SENSITIVE = (".ssh", ".gnupg", ".password-store", "keyrings", ".mozilla", ".config/google-chrome",
              ".aws", ".kube", ".netrc", ".env", "id_rsa", "id_ed25519", "secrets")


def _p(path: str) -> Path:
    return Path(os.path.expanduser(path)).resolve()


def _read_risk(args):
    p = str(_p(args.get("path", "~")))
    if any(s in p for s in _SENSITIVE):
        return "ask!", "⚠ This path may contain passwords or keys."
    return "auto", ""


@tool(
    description="Read a text file. For big files, read a slice with start_line/max_lines.",
    params={"path": {"type": "string"}, "start_line": {"type": "integer", "description": "1-based, default 1"},
            "max_lines": {"type": "integer", "description": "default 300"}},
    permission=_read_risk,
)
def read_file(ctx, path: str, start_line: int = 1, max_lines: int = 300) -> str:
    p = _p(path)
    if p.stat().st_size > 50_000_000:
        return "File is too large to read directly; use run_shell with head/grep."
    with p.open("r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    start = max(1, int(start_line))
    chunk = lines[start - 1:start - 1 + int(max_lines)]
    body = "".join(f"{i}\t{l}" for i, l in enumerate(chunk, start))
    more = len(lines) - (start - 1 + len(chunk))
    return body + (f"\n… {more} more lines (total {len(lines)})" if more > 0 else "")


@tool(
    description="List a directory (names, sizes, types).",
    params={"path": {"type": "string", "description": "default: home"}, "show_hidden": {"type": "boolean"}},
    permission=_read_risk,
)
def list_dir(ctx, path: str = "~", show_hidden: bool = False) -> str:
    p = _p(path)
    rows = []
    for e in sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
        if e.name.startswith(".") and not show_hidden:
            continue
        try:
            size = "" if e.is_dir() else f"{e.stat().st_size:,} B"
        except OSError:
            size = "?"
        rows.append(f"{'📁' if e.is_dir() else '  '} {e.name}{'/' if e.is_dir() else ''}  {size}")
        if len(rows) >= 300:
            rows.append("… (truncated)")
            break
    return f"{p}\n" + ("\n".join(rows) or "(empty)")


@tool(
    description="Find files by name pattern and/or containing text, under a folder. Skips hidden folders.",
    params={"folder": {"type": "string", "description": "default: home"},
            "name_pattern": {"type": "string", "description": "glob, e.g. '*.pdf' (default '*')"},
            "contains": {"type": "string", "description": "optional text/regex the file must contain"},
            "max_results": {"type": "integer"}},
    permission="auto",
)
def find_files(ctx, folder: str = "~", name_pattern: str = "*", contains: str = "", max_results: int = 50) -> str:
    root = _p(folder)
    rx = re.compile(contains, re.I) if contains else None
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "__pycache__", ".venv")]
        for fn in filenames:
            if not fnmatch.fnmatch(fn.lower(), name_pattern.lower()):
                continue
            fp = Path(dirpath) / fn
            if rx:
                try:
                    if fp.stat().st_size > 5_000_000:
                        continue
                    text = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                m = rx.search(text)
                if not m:
                    continue
                line = text[: m.start()].count("\n") + 1
                hits.append(f"{fp}:{line}: {text.splitlines()[line - 1].strip()[:160]}")
            else:
                hits.append(str(fp))
            if len(hits) >= max_results:
                return "\n".join(hits) + "\n… (more results not shown)"
    return "\n".join(hits) or "No matches."


@tool(
    description="Create or overwrite a text file (or append to it). Creates parent folders.",
    params={"path": {"type": "string"}, "content": {"type": "string"},
            "append": {"type": "boolean", "description": "append instead of overwrite"}},
    permission="ask",
)
def write_file(ctx, path: str, content: str, append: bool = False) -> str:
    p = _p(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    existed = p.exists()
    with p.open("a" if append else "w", encoding="utf-8") as f:
        f.write(content)
    return f"{'Appended to' if append else ('Overwrote' if existed else 'Created')} {p} ({len(content)} chars)."


@tool(
    description="Replace an exact piece of text in a file (must match exactly once). Safer than rewriting a whole file.",
    params={"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
    permission="ask",
)
def edit_file(ctx, path: str, old_text: str, new_text: str) -> str:
    p = _p(path)
    text = p.read_text(encoding="utf-8")
    n = text.count(old_text)
    if n != 1:
        return f"old_text found {n} times; it must match exactly once. Read the file and include more context."
    p.write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
    return f"Edited {p}."
