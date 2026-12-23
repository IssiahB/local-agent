"""Remake the screenshots on the website page (docs/website.md) from the app's real UI.

    pip install -e ".[dev]"
    python docs/website/screenshots.py            # every shot
    python docs/website/screenshots.py browser    # only some
    (set CHROMIUM_PATH to use a Chromium other than Playwright's own)

No model is needed: a fake Ollama (tests/conftest.py) stands in, and each scene's conversation is
written out below, so the pictures are the real windows with example conversations. When you add a
feature worth showing, add a scene here and a line under `images:` in docs/website.md.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QT_SCALE_FACTOR"] = "2"

STATUS = "Ready · qwen3:8b · 10 plugins"

# Each scene: the request, the thoughts panel (think / tool / result lines), the chat, and the "done" line.
SCENES = {
    "files": dict(
        ask="Find the PDFs I downloaded this week and move them to Documents/Receipts",
        steps=[("think", "The owner wants this week's PDFs from Downloads. find_files first, then one mv command (asks permission)."),
               ("tool", "find_files", {"folder": "~/Downloads", "name_pattern": "*.pdf", "modified_within_days": 7}),
               ("res", "4 files: invoice-dec-14.pdf · flight-confirmation.pdf · …"),
               ("tool", "run_shell", {"command": "mkdir -p ~/Documents/Receipts && mv ~/Downloads/{invoice-dec-14,flight-confirmation,electric-bill,order-55120}.pdf ~/Documents/Receipts/"}),
               ("res", "(allowed by you) exit 0")],
        chat=[["tool", "find_files"], ["tool", "run_shell"],
              ["assistant", "Found **4 PDFs** from this week and moved them to `~/Documents/Receipts`:\n\n"
               "| File | Size |\n|---|---|\n| invoice-dec-14.pdf | 182 KB |\n| flight-confirmation.pdf | 96 KB |\n"
               "| electric-bill.pdf | 241 KB |\n| order-55120.pdf | 74 KB |\n\nNothing else in Downloads was touched."]],
        done="Done in 6.1 s · 2 tool calls"),
    "browser": dict(
        ask="Open my website and check the contact form works",
        steps=[("think", "Open the site in the agent's own browser, find the form, fill it with test data, submit, read the result."),
               ("tool", "browser_open", {"url": "https://example-portfolio.dev/contact"}),
               ("res", "Contact · [1] Name [2] Email [3] Message [4] Send …"),
               ("tool", "browser_type", {"element": "1", "text": "Test User"}), ("res", "typed"),
               ("tool", "browser_type", {"element": "3", "text": "Hello from the agent (test)"}), ("res", "typed"),
               ("tool", "browser_click", {"element": "4"}), ("res", "clicked Send · page changed"),
               ("tool", "browser_read", {}), ("res", "Thanks, we'll be in touch.")],
        chat=[["tool", "browser_open"], ["tool", "browser_type"], ["tool", "browser_type"], ["tool", "browser_click"],
              ["tool", "browser_read"],
              ["assistant", "The contact form **works**. I filled it with a test message and it showed *\"Thanks, we'll be in touch\"*.\n\n"
               "Two small things I noticed:\n\n1. The **email field accepts `test@`** without complaining. A format check would stop typos.\n"
               "2. The **Send button has no loading state**, so a double-click could send twice.\n\n"
               "Want me to open the page source and suggest fixes?"]],
        done="Done in 14.8 s · 5 tool calls"),
    "auto": dict(
        ask="[Free time] Turn 1 of 3",
        steps=[("think", "No task. Memory says the owner's main project is ~/code/shop. Useful: check for updates to its dependencies."),
               ("tool", "recall", {"query": "project"}), ("res", "main project is in ~/code/shop (web shop)"),
               ("tool", "web_search", {"query": "framework security release December 2026"}), ("res", "5 results …")],
        chat=[["note", "Running on its own · Turn 1 of 3"], ["tool", "recall"], ["tool", "web_search"],
              ["assistant", "Free time, so I checked on something you care about. You told me your main project is the **shop site**, "
               "so I looked for news on the framework it uses.\n\n- **Security release** out yesterday: 2 fixes, one affects forms.\n"
               "- Nothing breaking in the changelog.\n\nI saved a note to memory so I can remind you next time you open the project."],
              ["note", "Turn 2 of 3"], ["tool", "run_shell"],
              ["assistant", "Disk is at **70%**. Fine for now; I'll mention it if it passes 85%."]],
        done="Turn done · 2 tool calls"),
    "permission": dict(
        ask="What's eating my disk space? Clear out anything safe to delete.",
        steps=[("think", "Check usage first, then propose only caches that are safe to remove."),
               ("tool", "run_shell", {"command": "du -sh ~/* ~/.cache | sort -h | tail"}),
               ("res", "312 GB · Downloads 38 GB · .cache 21 GB · …"),
               ("tool", "run_shell", {"command": "sudo apt-get clean"})],
        chat=[["tool", "run_shell"],
              ["assistant", "Your home folder uses **312 GB**. The biggest safe win is the **package cache (14.2 GB)**. "
               "Clearing it needs `sudo`, so I'm asking first."], ["tool", "run_shell"]],
        done="", status="Using run_shell…",
        prompt=("run_shell", {"command": "sudo apt-get clean"}, "⚠ sudo always asks, even if you trust shell commands.")),
}

# The phone app's conversation (served from agent/remote/web with the PC's API faked).
PHONE_ITEMS = [
    {"k": "user", "from": "phone", "text": "I'm out. Did the backup on my PC finish?"},
    {"k": "tool", "name": "run_shell", "args": '{"command": "tail -n 3 ~/backup/backup.log"}',
     "result": "Backup finished 17:42 · 48.2 GB · 0 errors"},
    {"k": "assistant", "text": "Yes. The backup **finished at 17:42** with no errors (48.2 GB)."},
    {"k": "user", "from": "phone", "text": "Great. Shut the PC down when the download in Firefox is done."},
    {"k": "tool", "name": "list_windows", "args": "{}", "result": "Firefox · Downloads (2 min left) …"},
    {"k": "assistant", "text": "The download has about **2 minutes** left. I'll wait, then shut down. "
                               "Shutting down always needs your OK:"},
]
PHONE_PENDING = {"id": "r1", "tool": "run_shell", "reason": "⚠ Shutting down always asks.",
                 "args": '{\n  "command": "shutdown -h +1"\n}', "always": False}


def save(pixmap_or_image, name: str, width: int = 1800):
    from PIL import Image
    tmp = Path(tempfile.mkdtemp()) / "shot.png"
    pixmap_or_image.save(str(tmp))
    im = Image.open(tmp).convert("RGB")
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    im.save(OUT / f"{name}.webp", quality=84)
    print("saved", f"docs/website/{name}.webp")


def desktop(wanted: set[str], theme: str = "dark"):
    from conftest import FakeOllama
    from agent import config as cfg
    tmp = Path(tempfile.mkdtemp())
    for k, v in dict(CONFIG_DIR=tmp / "cfg", DATA_DIR=tmp / "data", CONFIG_FILE=tmp / "cfg/config.toml",
                     INTRO_FILE=tmp / "data/INTRODUCTION.md", MEMORY_FILE=tmp / "data/memory.md",
                     THOUGHTS_FILE=tmp / "data/thoughts.log", PLUGINS_DIR=tmp / "cfg/plugins").items():
        setattr(cfg, k, v)
    fake = FakeOllama()
    cfg.ensure_user_files()
    cfg.CONFIG_FILE.write_text(f'[llm]\nhost = "{fake.url}"\nmodel = "qwen3:8b"\n[ui]\ntheme = "{theme}"\n'
                               '[agent]\nthink = true\n')
    from PySide6.QtGui import QColor, QFont, QPainter
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont("Inter", 10))
    from agent import models, setup
    from agent.ui.dialogs import ModelDialog, PluginsDialog
    from agent.ui.main_window import MainWindow

    def pump(n=20):
        for _ in range(n):
            app.processEvents()
            time.sleep(0.03)

    def window():
        w = MainWindow()
        w.resize(1240, 760)
        w.show()
        pump()
        return w

    for name, s in SCENES.items():
        if name not in wanted:
            continue
        w = window()
        w._thought_header(s["ask"])
        for step in s["steps"]:
            if step[0] == "think":
                w.on_event("thinking", step[1])
            elif step[0] == "tool":
                w.on_event("tool_start", {"name": step[1], "args": step[2]})
            else:
                w._thought(f"   ← {step[1]}\n", "result")
        if s["done"]:
            w._thought(f"\n✓ {s['done']}\n", "done")
        w.transcript = ([] if s["ask"].startswith("[") else [["user", s["ask"]]]) + [list(x) for x in s["chat"]]
        w.set_status(s.get("status", STATUS), "busy" if "status" in s else "ready")
        w._dirty = True
        w._render()
        pump()
        pm = w.grab()
        if "prompt" in s:                       # the permission box over a dimmed window
            box = w.bridge._box_for(*s["prompt"], False)
            box.show()
            pump()
            bp = box.grab()
            p = QPainter(pm)
            p.fillRect(pm.rect(), QColor(0, 0, 0, 110))
            r = pm.devicePixelRatio()
            p.drawPixmap(int((pm.width() - bp.width()) / r / 2), int((pm.height() - bp.height()) / r / 2.4), bp)
            p.end()
            box.close()
        save(pm, f"{name}-{theme}")
        w.hide()

    if "plugins" in wanted:
        ready = {"vision", "desktop", "browser", "voice", "gmail", "hotkey", "images"}
        setup.status = lambda f: f.name in ready
        d = PluginsDialog(window())
        d.resize(900, 640)
        d.show()
        pump()
        save(d.grab(), f"plugins-{theme}")
    if "model" in wanted:
        models.gpu_memory_gb = lambda: 8.0
        d = ModelDialog(window(), fake.url, "qwen3:8b", "qwen3-vl:8b")
        d.resize(820, 520)
        d.show()
        pump()
        save(d.grab(), f"model-{theme}")
    fake.server.shutdown()


def phone(wanted: set[str]):
    from playwright.sync_api import sync_playwright
    web = ROOT / "agent" / "remote" / "web"
    types = {"js": "application/javascript", "css": "text/css", "html": "text/html", "png": "image/png"}
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
        for name, state in (("phone-chat", None), ("phone-approval", PHONE_PENDING)):
            if name not in wanted:
                continue
            pending = state
            ctx = b.new_context(**pw.devices["Pixel 7"], color_scheme="dark")
            page = ctx.new_page()

            def route(r):
                path = r.request.url.split("phone.local", 1)[1].split("?")[0]
                if path == "/api/state":
                    return r.fulfill(json={"items": PHONE_ITEMS, "busy": bool(pending), "status": "",
                                           "pending": pending, "name": "Atlas", "model": "qwen3:8b"})
                if path == "/api/events":
                    return r.fulfill(status=200, headers={"Content-Type": "text/event-stream"}, body=": hi\n\n")
                if path.startswith("/api/"):
                    return r.fulfill(json={})
                f = web / ("index.html" if path == "/" else path.lstrip("/"))
                if f.is_file():
                    return r.fulfill(body=f.read_bytes(), content_type=types.get(f.suffix[1:], "text/plain"))
                return r.fulfill(status=404, body="")

            page.route("**/*", route)
            page.goto("http://phone.local/")
            page.wait_for_timeout(800)
            page.evaluate("S.online = true; render();")
            page.wait_for_timeout(300)
            tmp = Path(tempfile.mkdtemp()) / "p.png"
            page.screenshot(path=str(tmp))
            from PIL import Image
            save(Image.open(tmp), name, width=1000)
            ctx.close()
        b.close()


if __name__ == "__main__":
    every = set(SCENES) | {"plugins", "model", "phone-chat", "phone-approval"}
    wanted = set(sys.argv[1:]) or every
    desktop(wanted)
    phone(wanted)
