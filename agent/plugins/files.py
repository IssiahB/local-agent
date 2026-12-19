"""Read, list, search and write files."""
import difflib
import fnmatch
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import tool

GUIDE = (
    "Local files. Paths can be absolute, start with '~', or be relative to the home folder (e.g. 'Downloads'). "
    "Don't guess exact file names: use find_files (name_pattern can be a plain word like 'invoice') or list_dir "
    "first. read_file reads text files and PDFs. Prefer edit_file over write_file for changing existing files."
)

_SENSITIVE = (".ssh", ".gnupg", ".password-store", "keyrings", ".mozilla", ".config/google-chrome",
              ".aws", ".kube", ".netrc", ".env", "id_rsa", "id_ed25519", "secrets", "recovery code", "/secure",
              "password", "private key", "local-agent/browser-profile", "/google/chrome/user data",
              "/microsoft/edge/user data", "/mozilla/firefox", "/microsoft/credentials", "/microsoft/protect")
_SKIP_DIRS = {"node_modules", "__pycache__", ".venv", "venv", ".git", "site-packages", ".cache", "snap"}


def _pdf_text(p: Path) -> str | None:
    """Text of a PDF: pdftotext if installed (best layout), else the pure-Python pypdf."""
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout
    try:
        from pypdf import PdfReader
        text = "\n".join((page.extract_text() or "") for page in PdfReader(str(p)).pages)
        return text if text.strip() else None
    except Exception:
        return None


def resolve(path: str | None) -> Path:
    """'~/x', '/abs/x' or 'x' (relative to home, not to wherever the app was started)."""
    p = Path(os.path.expanduser((path or "~").strip().strip("'\"")))
    if not p.is_absolute():
        p = Path.home() / p
    return p.resolve()


def not_found(p: Path) -> str:
    """Explain which part of a path is wrong and suggest real names nearby."""
    parts = p.parts
    cur = Path(parts[0])
    for part in parts[1:]:
        nxt = cur / part
        if not nxt.exists():
            try:
                names = [e.name for e in cur.iterdir()]
            except OSError:
                names = []
            lower = {n.lower(): n for n in names}
            close = ([lower[part.lower()]] if part.lower() in lower else []) or \
                difflib.get_close_matches(part, names, n=4, cutoff=0.45) or \
                [n for n in names if part.lower().split(".")[0] in n.lower()][:4]
            hint = f" Did you mean: {', '.join(str(cur / c) for c in close)}?" if close else ""
            return (f"Not found: {p} ('{part}' doesn't exist in {cur}).{hint} "
                    f"Use list_dir('{cur}') or find_files to see what's there.")
        cur = nxt
    return f"Not found: {p}"


def _read_risk(args):
    p = str(resolve(args.get("path"))).lower().replace("\\", "/")  # Windows paths too
    if any(s in p for s in _SENSITIVE):
        return "ask!", "⚠ This path may contain passwords or keys."
    return "auto", ""


def _is_binary(p: Path) -> bool:
    with p.open("rb") as f:
        return b"\0" in f.read(4096)


@tool(
    description="Read a file: text files and PDFs. For big files, read a slice with start_line/max_lines. "
                "Given a folder, it lists the folder instead.",
    params={"path": {"type": "string"}, "start_line": {"type": "integer", "description": "1-based, default 1"},
            "max_lines": {"type": "integer", "description": "default 300"}},
    permission=_read_risk,
)
def read_file(ctx, path: str, start_line: int = 1, max_lines: int = 300) -> str:
    p = resolve(path)
    if not p.exists():
        return not_found(p)
    if p.is_dir():
        return "(That's a folder, so here is its listing.)\n" + list_dir(ctx, str(p))
    if p.suffix.lower() == ".pdf":
        text = _pdf_text(p)
        if text is None:
            return "Can't read this PDF: it may be scanned (images only) or damaged. Use open_with_default to show it."
        lines = text.splitlines(keepends=True)
    else:
        if p.stat().st_size > 50_000_000:
            return "File is too large to read directly; use run_shell with head/grep."
        if _is_binary(p):
            kind = (subprocess.run(["file", "-b", str(p)], capture_output=True, text=True).stdout.strip()
                    if shutil.which("file") else p.suffix.lstrip(".").upper() + " file" if p.suffix else "")
            return f"{p} is a binary file ({kind or 'unknown type'}), not text. Use open_with_default to open it."
        with p.open("r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    start = max(1, int(start_line))
    chunk = lines[start - 1:start - 1 + max(1, int(max_lines))]
    body = "".join(f"{i}\t{l}" for i, l in enumerate(chunk, start))
    more = len(lines) - (start - 1 + len(chunk))
    return (body or "(empty file)") + (f"\n… {more} more lines (total {len(lines)}); "
                                        f"read more with start_line={start + len(chunk)}" if more > 0 else "")


def _size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


@tool(
    description="List a folder's contents (names, sizes, modified dates). Default: the home folder.",
    params={"path": {"type": "string", "description": "folder, default home"},
            "show_hidden": {"type": "boolean", "description": "include dot-files"}},
    permission=_read_risk,
)
def list_dir(ctx, path: str = "~", show_hidden: bool = False) -> str:
    p = resolve(path)
    if not p.exists():
        return not_found(p)
    if p.is_file():
        st = p.stat()
        return f"{p} is a file ({_size(st.st_size)}, modified {time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}). Use read_file to read it."
    rows = []
    for e in sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
        if e.name.startswith(".") and not show_hidden:
            continue
        try:
            st = e.stat()
            info = ("" if e.is_dir() else _size(st.st_size) + "  ") + time.strftime("%Y-%m-%d", time.localtime(st.st_mtime))
        except OSError:
            info = "?"
        rows.append(f"{'📁 ' if e.is_dir() else '   '}{e.name}{'/' if e.is_dir() else ''}  {info}")
        if len(rows) >= 300:
            rows.append("… (truncated)")
            break
    return f"{p}\n" + ("\n".join(rows) or "(empty)")


@tool(
    description="Find files under a folder by name and/or text inside them. name_pattern can be a plain word "
                "('invoice' matches any name containing it) or a glob ('*.pdf'). Newest files first.",
    params={"folder": {"type": "string", "description": "where to look, default home"},
            "name_pattern": {"type": "string", "description": "word or glob, default all files"},
            "contains": {"type": "string", "description": "optional text the file must contain"},
            "modified_within_days": {"type": "integer", "description": "only files changed in the last N days"},
            "max_results": {"type": "integer", "description": "default 40"}},
    permission="auto",
)
def find_files(ctx, folder: str = "~", name_pattern: str = "*", contains: str = "", modified_within_days: int = 0,
               max_results: int = 40) -> str:
    root = resolve(folder)
    if not root.is_dir():
        return not_found(root) if not root.exists() else f"{root} is a file, not a folder."
    pat = (name_pattern or "*").strip().lower()
    if not any(c in pat for c in "*?["):
        pat = f"*{pat}*"
    rx = re.compile(re.escape(contains), re.I) if contains else None
    since = time.time() - int(modified_within_days) * 86400 if modified_within_days else 0
    hits, scanned, deadline = [], 0, time.time() + 20
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in _SKIP_DIRS]
        for fn in filenames:
            scanned += 1
            if not fnmatch.fnmatch(fn.lower(), pat):
                continue
            fp = Path(dirpath) / fn
            try:
                st = fp.stat()
            except OSError:
                continue
            if st.st_mtime < since:
                continue
            line = ""
            if rx:
                if st.st_size > 5_000_000:
                    continue
                try:
                    text = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                m = rx.search(text)
                if not m:
                    continue
                n = text[: m.start()].count("\n") + 1
                line = f"  (line {n}: {text.splitlines()[n - 1].strip()[:140]})"
            hits.append((st.st_mtime, f"{fp}  {_size(st.st_size)}  {time.strftime('%Y-%m-%d', time.localtime(st.st_mtime))}{line}"))
        if time.time() > deadline:
            hits.append((0, "… search stopped after 20 s; narrow the folder"))
            break
    if not hits:
        return f"No files matching '{pat}'{' containing ' + repr(contains) if contains else ''} under {root} ({scanned} files checked)."
    hits.sort(key=lambda h: -h[0])
    out = [h[1] for h in hits[: int(max_results)]]
    return "\n".join(out) + (f"\n… {len(hits) - len(out)} more" if len(hits) > len(out) else "")


@tool(
    description="Create or overwrite a text file (or append to it). Creates parent folders.",
    params={"path": {"type": "string"}, "content": {"type": "string"},
            "append": {"type": "boolean", "description": "append instead of overwrite"}},
    permission="ask",
)
def write_file(ctx, path: str, content: str, append: bool = False) -> str:
    p = resolve(path)
    if p.is_dir():
        return f"{p} is a folder; give a file path inside it."
    p.parent.mkdir(parents=True, exist_ok=True)
    existed = p.exists()
    with p.open("a" if append else "w", encoding="utf-8") as f:
        f.write(content)
    return f"{'Appended to' if append else ('Overwrote' if existed else 'Created')} {p} ({len(content)} chars)."


@tool(
    description="Replace an exact piece of text in a file (must match exactly once). Read the file first.",
    params={"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
    permission="ask",
)
def edit_file(ctx, path: str, old_text: str, new_text: str) -> str:
    p = resolve(path)
    if not p.is_file():
        return not_found(p)
    text = p.read_text(encoding="utf-8")
    n = text.count(old_text)
    if n == 0:
        # common cause: whitespace differences; show the closest line to help the next try
        first = old_text.strip().splitlines()[0] if old_text.strip() else ""
        close = difflib.get_close_matches(first, text.splitlines(), n=1, cutoff=0.5)
        return ("old_text was not found in the file (it must match exactly, including spaces)."
                + (f" Closest line: {close[0]!r}" if close else " Use read_file to copy the exact text."))
    if n > 1:
        return f"old_text appears {n} times; include more surrounding lines so it matches exactly once."
    p.write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
    return f"Edited {p}."
