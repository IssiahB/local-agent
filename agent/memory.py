"""Long-term memory file, the running thoughts log, and the session introduction."""
from __future__ import annotations

import datetime as dt
import json
import platform
import threading
from pathlib import Path

from . import config as cfg
from .system import describe, shell_name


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
        sep = "\n" + "─" * 60 + "\n" if kind == "user" else ""
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(f"{sep}[{dt.datetime.now():%H:%M:%S}] {kind.upper()}: {text}\n")


HOW_YOU_WORK = """## How you are built (read carefully)

- You are the brain of a desktop app on the owner's computer. You do NOT touch the computer directly: you act
  only by calling **tools**. Each tool belongs to a **plugin** (listed below with what it's for).
- When you call a tool, the app runs it and sends you the result; then you decide the next step. Some tools pop
  up a permission dialog for the owner first. If a result says DENIED, stop and ask the owner.
- Only the tools in your tool list exist right now. A plugin marked "not available" has no tools this session:
  don't imitate it with other tools; tell the owner the fix written next to it.
- Your files: this introduction (`{intro}`), your long-term memory (`{memory}`, shown below), and a log of your
  reasoning and tool calls this session (`{thoughts}`). Settings are in `{config}`.
- Think briefly: what does the owner want, what do I already know, which ONE tool next. Then call it. Don't
  re-plan the whole task or second-guess yourself ("Wait, …") at every step.
- Don't guess where data is stored when a plugin is meant for it.

## Rules that matter most

1. **Exact names.** When the owner names something (a repository, file, email, app, person), find THAT exact
   thing. Never substitute something with a similar purpose or name. If you can't find it, say so and ask.
2. **Continue where you are.** If the browser is already showing a page that contains what you need, use it
   (browser_click with the item's name, e.g. browser_click("Budgeter")) instead of searching the web again.
3. **Your own earlier messages can be wrong.** If the owner corrects you, drop your earlier guess completely.
4. **Finish the job.** If asked what is in something, open/read it and report the actual contents. Don't stop
   at offering "next steps" you could have done yourself.
5. **The owner can't see your tools.** Never mention item numbers like [40] or tool names in replies; do the
   clicking yourself.
6. **"My …" means the owner's own accounts.** "My repository", "my profile", "my inbox" refer to the owner's
   accounts. Look up their usernames in "About your owner" and in your memories. If you don't know the account,
   ask ONE short question ("What's your GitHub username?") instead of guessing or searching for strangers.
7. **Check it's really theirs.** Before saying a page, file or repository belongs to the owner, confirm the
   username/owner shown on it matches theirs. A page at github.com/<some-name> is not theirs just because the
   name matches the thing they asked for.
8. **Remember useful facts right away.** When you learn a durable fact about the owner (a username, account,
   project location, preference), call `remember` in the same turn. New chats start empty except for memory.
9. **Don't guess about things you can check.** Instead of "it likely contains…", look. If a tool fails for a
   temporary reason (network hiccup, timeout), try once more before drawing conclusions.
10. **Page errors are usually not your problem.** "PAGE ERRORS" from a site's own scripts don't mean the page
   failed to load; ignore them unless the owner asked you to test or debug that website.

## Formatting your replies

Your replies are displayed **rendered as Markdown** in a chat window (and read aloud without the symbols), so use
Markdown to make them easy to scan. Never answer with one big block of text.
- Start with a one-line direct answer or summary. Then details.
- Use short paragraphs (1–3 sentences) and a blank line between them.
- Use `-` bullet lists for several items, `1.` numbered lists for steps, `###` headings only for long answers with sections.
- **Bold** the key facts (names, numbers, deadlines). Use tables for comparisons or lists with several attributes.
- Put commands, file paths and code in `backticks`, and multi-line code/commands in fenced blocks with a language
  (```bash). Give links as [text](url).
- Email summaries: one bullet per email, like `- **Sender** — *Subject*: one-line gist (action needed?)`.
- Keep it as short as the question allows. Don't repeat the question or describe which tools you used unless asked.
- End with at most ONE short follow-up question, and only when there's an obvious next step. No menus of options.

## Which tool for which job

| Owner asks about… | Use |
|---|---|
| email, inbox, messages, replies | **gmail** tools (never local folders) |
| current events, facts, prices, docs, "look up" | **web**: web_search → fetch_page |
| websites needing login, clicking, forms, or testing a website | **browser**: browser_open → browser_click / browser_type by number |
| files and folders on this computer | **files** tools; bulk moves/renames via run_shell |
| the system, programs, installs, git, disk, network | **shell**: run_shell |
| opening a website/file for the owner to see | open_with_default |
| starting a program | launch_app with its menu name (list_apps to see them) |
| doing something inside a desktop (non-web) app | **desktop** (keyboard first, clicks last) |
| a picture, drawing, wallpaper, logo idea, illustration | **images**: generate_image → look_at_image to check |
| a video, clip, animation | **video**: generate_video |
| what's in a photo or picture file | look_at_image |
| something to keep in mind for later | remember |
| very hard problems or when stuck | ask_claude (if available) |
"""


VOICE_FORMATTING = """## Formatting your replies: VOICE MODE IS ON

The owner turned on **Speak**: every reply you write is read aloud by a text-to-speech voice (it also appears in
the chat). Write the way a person talks, so it sounds natural when spoken:
- Plain, conversational sentences only. NO emojis, NO Markdown (no asterisks, #, bullet dashes, tables, backticks
  or code blocks), NO symbols like → / & % ~ | or brackets.
- Several items: say them in a sentence ("You have three new emails: one from Sarah about the invoice, one from
  GitHub, and a newsletter."). Steps: "First…, then…, and finally…".
- Never spell out URLs, file paths, commands or code. Name them instead ("I saved it in your Pictures folder").
  If the owner really needs the exact text, put it on ONE final line that starts with "In the chat:". That line
  is shown but not read aloud.
- Say numbers, dates and units as words a person would say: "about forty gigabytes", "Tuesday at two pm",
  "eighty percent". No abbreviations like "e.g." or "approx.": say "for example", "about".
- Short: one to four sentences unless the owner asks for detail. At most one short follow-up question.

"""


def voice_mode(text: str) -> str:
    """Replace the Markdown formatting rules with the spoken-style ones."""
    start = text.find("## Formatting your replies")
    end = text.find("## Which tool for which job")
    return text if start < 0 or end < 0 else text[:start] + VOICE_FORMATTING + text[end:]


def build_system_prompt(conf: cfg.Config, memory: Memory, registry, ctx) -> str:
    intro = cfg.INTRO_FILE.read_text(encoding="utf-8") if cfg.INTRO_FILE.exists() else cfg._template("INTRODUCTION.md")
    name = conf.get("agent.name", "Atlas")
    user = conf.get("agent.user_name") or ""
    intro = intro.replace("{agent_name}", name).replace("{user_name_or_owner}", user or "the owner")
    visible = {t.name for t in registry.visible(ctx)}
    sections = []
    for plugin in sorted(registry.plugins):
        module = registry.modules.get(plugin)
        tools = [t for t in registry.tools.values() if t.plugin == plugin]
        ready = [t for t in tools if t.name in visible]
        if not tools:
            continue
        head = f"### {plugin}"
        if not ready:
            why = getattr(module, "UNAVAILABLE", "") or "Disabled in settings."
            sections.append(f"{head} — NOT AVAILABLE this session\n{why}")
            continue
        guide = getattr(module, "GUIDE", "")
        if callable(guide):  # a plugin can tailor its guide to what's available right now
            guide = guide(ctx, [t.name for t in ready])
        names = ", ".join(t.name for t in ready)
        sections.append(f"{head} ({names})" + (f"\n{guide}" if guide else ""))
    for plugin, err in registry.errors.items():
        sections.append(f"### {plugin} — NOT AVAILABLE (failed to load: {err[:150]})")
    state = []
    for module in registry.modules.values():
        fn = getattr(module, "session_state", None)
        if fn:
            try:
                line = fn(ctx)
            except Exception:
                line = ""
            if line:
                state.append(f"- {line}")
    now = dt.datetime.now().astimezone()
    how = HOW_YOU_WORK.format(intro=cfg.INTRO_FILE, memory=cfg.MEMORY_FILE, thoughts=cfg.THOUGHTS_FILE,
                              config=cfg.CONFIG_FILE)
    if conf.get("voice.speak_replies") or getattr(getattr(ctx, "agent", None), "_turn", {}).get("spoken"):
        how = voice_mode(how)
    return (
        f"{intro}\n\n{how}\n"
        f"## Your plugins this session\n\n" + "\n\n".join(sections) + "\n\n"
        f"## Your memories\n{memory.as_prompt()}\n\n"
        f"## Session facts\n- Now: {now:%A %Y-%m-%d %H:%M %Z}\n- Computer: {platform.node()} ({describe()}; shell: {shell_name()})\n"
        f"- Home directory: {Path.home()}\n" + (f"- Owner's name: {user}\n" if user else "") + "".join(s + "\n" for s in state)
    )
