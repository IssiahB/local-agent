"""App theme: colour palettes, Qt style sheet, and the HTML used to render chat messages."""
from __future__ import annotations

import html
from pathlib import Path
import re

import markdown

PALETTES = {
    "dark": {
        "bg": "#11141b", "panel": "#171b24", "surface": "#1e2330", "surface2": "#262c3b", "border": "#2c3344",
        "text": "#e6e9f0", "muted": "#8a93a8", "accent": "#7c9cff", "accent_text": "#0d1020",
        "user_bubble": "#26324f", "code_bg": "#0c0f15", "inline_code": "#232a3a", "inline_code_text": "#f0b37e",
        "good": "#5fd38d", "warn": "#f2c45a", "bad": "#ff6b6b", "pygments": "github-dark",
    },
    "light": {
        "bg": "#f5f6fa", "panel": "#ffffff", "surface": "#ffffff", "surface2": "#eef0f6", "border": "#dde1ea",
        "text": "#1c2130", "muted": "#6b7385", "accent": "#4361ee", "accent_text": "#ffffff",
        "user_bubble": "#e3e9ff", "code_bg": "#f6f8fa", "inline_code": "#eef0f6", "inline_code_text": "#b5452a",
        "good": "#1f9d55", "warn": "#b7791f", "bad": "#d64545", "pygments": "friendly",
    },
}


def palette(name: str) -> dict:
    return PALETTES.get(name, PALETTES["dark"])


def stylesheet(p: dict) -> str:
    return f"""
    QWidget {{ background: {p['bg']}; color: {p['text']}; font-size: 10.5pt; }}
    QToolTip {{ background: {p['surface2']}; color: {p['text']}; border: 1px solid {p['border']}; padding: 4px; }}
    #header {{ background: {p['panel']}; border-bottom: 1px solid {p['border']}; }}
    #header QLabel {{ background: transparent; }}
    #agentName {{ font-size: 13pt; font-weight: 600; }}
    #status {{ color: {p['muted']}; font-size: 9.5pt; }}
    #chat {{ background: {p['bg']}; border: none; padding: 6px 18px; font-size: 11pt; }}
    #thoughtsPanel {{ background: {p['panel']}; border-left: 1px solid {p['border']}; }}
    #thoughtsTitle {{ color: {p['muted']}; font-size: 9pt; font-weight: 600; letter-spacing: 1px; background: transparent; }}
    #thoughts {{ background: {p['panel']}; color: {p['muted']}; border: none;
                 font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; font-size: 9pt; }}
    #composer {{ background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 14px; }}
    #composer QPlainTextEdit {{ background: transparent; border: none; font-size: 11pt; padding: 6px; }}
    QPushButton {{ background: {p['surface2']}; border: 1px solid {p['border']}; border-radius: 9px;
                   padding: 6px 14px; }}
    QPushButton:hover {{ border-color: {p['accent']}; }}
    QPushButton:disabled {{ color: {p['muted']}; background: {p['surface']}; }}
    QPushButton:checked {{ background: {p['accent']}; color: {p['accent_text']}; border-color: {p['accent']}; }}
    QPushButton#primary {{ background: {p['accent']}; color: {p['accent_text']}; border: none; font-weight: 600; }}
    QPushButton#primary:disabled {{ background: {p['surface2']}; color: {p['muted']}; }}
    QPushButton#danger:hover {{ border-color: {p['bad']}; color: {p['bad']}; }}
    QPushButton#chip {{ border-radius: 13px; padding: 4px 12px; font-size: 9.5pt; }}
    QPushButton::menu-indicator {{ width: 0; }}
    QMenu {{ background: {p['surface']}; border: 1px solid {p['border']}; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {p['surface2']}; }}
    QSplitter::handle {{ background: {p['border']}; width: 1px; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {p['surface2']}; border-radius: 4px; min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: {p['border']}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
    QStatusBar {{ background: {p['bg']}; color: {p['muted']}; font-size: 9pt; }}
    QMessageBox {{ background: {p['panel']}; }}
    QLineEdit {{ background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 12px; padding: 10px 14px;
                 font-size: 13pt; }}
    QLineEdit:focus {{ border-color: {p['accent']}; }}
    """


_THINK = re.compile(r"<think>.*?(</think>|$)", re.S)


def md_to_html(text: str, p: dict) -> str:
    """Markdown -> HTML tuned for QTextBrowser's rich-text engine (tables instead of CSS boxes)."""
    text = _THINK.sub("", text).strip()
    body = markdown.markdown(text, extensions=["fenced_code", "tables", "sane_lists", "codehilite", "nl2br"],
                             extension_configs={"codehilite": {"noclasses": True, "pygments_style": p["pygments"],
                                                               "guess_lang": False}})

    def code_block(m):
        inner = re.sub(r"</?code[^>]*>", "", m.group(1))
        inner = re.sub(r"^<span></span>", "", inner)
        return (f'<table width="100%" cellspacing="0" cellpadding="10" bgcolor="{p["code_bg"]}" '
                f'style="margin-top:6px; margin-bottom:6px; border: 1px solid {p["border"]};"><tr><td>'
                f'<pre style="font-family: \'JetBrains Mono\', \'DejaVu Sans Mono\', monospace; font-size: 9.5pt; '
                f'margin:0;">{inner}</pre></td></tr></table>')
    body = re.sub(r'<div class="codehilite"[^>]*><pre[^>]*>(.*?)</pre></div>', code_block, body, flags=re.S)
    body = re.sub(r"<pre><code[^>]*>(.*?)</code></pre>", lambda m: code_block(m), body, flags=re.S)  # no-lang blocks
    body = body.replace("<code>", f'<code style="background-color:{p["inline_code"]}; color:{p["inline_code_text"]}; '
                                  f'font-family: \'DejaVu Sans Mono\', monospace;">&nbsp;').replace("</code>", "&nbsp;</code>")
    body = body.replace("<table>", f'<table cellspacing="0" cellpadding="7" border="1" '
                                   f'style="border-collapse: collapse; border-color:{p["border"]}; margin-top:6px; margin-bottom:6px;">')
    body = body.replace("<th>", f'<th bgcolor="{p["surface2"]}" align="left">')
    for h, size in (("h1", "15pt"), ("h2", "13.5pt"), ("h3", "12pt"), ("h4", "11pt")):
        body = body.replace(f"<{h}>", f'<{h} style="font-size:{size}; color:{p["text"]}; margin-top:10px; margin-bottom:4px;">')
    body = body.replace("<a ", f'<a style="color:{p["accent"]}; text-decoration:none;" ')
    body = body.replace("<blockquote>", f'<blockquote style="color:{p["muted"]}; margin-left:12px;">')
    body = body.replace("<hr />", f'<hr style="background-color:{p["border"]}; height:1px; border:none;" />')
    return body


TOOL_LABELS = {
    "gmail_search": "Searched Gmail", "gmail_read": "Read an email", "gmail_draft": "Drafted an email",
    "web_search": "Searched the web", "fetch_page": "Read a web page", "run_shell": "Ran a command",
    "read_file": "Read a file", "list_dir": "Looked in a folder", "find_files": "Searched files",
    "write_file": "Wrote a file", "edit_file": "Edited a file", "remember": "Saved to memory",
    "recall": "Checked memory", "forget": "Removed a memory", "launch_app": "Opened an app",
    "list_apps": "Listed apps", "open_with_default": "Opened for you", "notify": "Sent a notification",
    "look_at_screen": "Looked at the screen", "find_on_screen": "Looked at the screen", "click_on": "Clicked",
    "click": "Clicked", "type_text": "Typed", "press_keys": "Pressed keys", "scroll": "Scrolled",
    "list_windows": "Checked open windows", "focus_window": "Switched window", "clipboard": "Used the clipboard",
    "ask_claude": "Asked Claude", "generate_image": "Made a picture", "generate_video": "Made a video", "look_at_image": "Looked at a picture",
    "browser_open": "Opened a page", "browser_read": "Read the page", "browser_click": "Clicked on the page",
    "browser_type": "Typed on the page", "browser_back": "Went back", "browser_screenshot": "Looked at the page",
    "browser_close": "Closed the browser",
}


IMAGE_WIDTH = 380


def file_url(path: str) -> str:
    """file:///home/x/a.png or file:///C:/Users/x/a.png (spaces etc. escaped)."""
    return Path(path).expanduser().absolute().as_uri()


def render_transcript(items: list, p: dict, name: str, busy: bool) -> str:
    """items: [role, text] where role is user | assistant | tool | error | note | image | video."""
    out = [f'<html><body style="color:{p["text"]};">']
    prev = None
    for i, (role, text) in enumerate(items):
        last = i == len(items) - 1
        if role == "user":
            out.append(
                f'<table width="100%" cellspacing="0" cellpadding="0" style="margin-top:18px;"><tr>'
                f'<td width="18%"></td><td align="right"><table cellspacing="0" cellpadding="11" bgcolor="{p["user_bubble"]}">'
                f'<tr><td>{md_to_html(text, p)}</td></tr></table></td></tr></table>')
        elif role == "assistant":
            if not text.strip() and not (last and busy):
                continue
            if prev not in ("assistant", "tool"):
                out.append(f'<p style="margin-top:16px; margin-bottom:2px; color:{p["accent"]}; font-weight:600;">{html.escape(name)}</p>')
            body = md_to_html(text, p) if text.strip() else f'<p style="color:{p["muted"]};"><i>Thinking…</i></p>'
            out.append(f'<div style="margin-top:2px;">{body}</div>')
        elif role == "tool":
            if prev not in ("assistant", "tool"):
                out.append(f'<p style="margin-top:16px; margin-bottom:2px; color:{p["accent"]}; font-weight:600;">{html.escape(name)}</p>')
            out.append(f'<p style="margin-top:2px; margin-bottom:2px; color:{p["muted"]}; font-size:9.5pt;">'
                       f'<span style="background-color:{p["surface2"]};">&nbsp;⚙ {html.escape(TOOL_LABELS.get(text, text))}&nbsp;</span></p>')
        elif role == "image":
            url = file_url(text)
            out.append(f'<p style="margin-top:8px; margin-bottom:4px;"><a href="{url}">'
                       f'<img src="{url}" width="{IMAGE_WIDTH}"></a><br>'
                       f'<span style="color:{p["muted"]}; font-size:9pt;">{html.escape(Path(text).name)} · click to open</span></p>')
        elif role == "video":
            vid, _, preview = text.partition("\n")
            url = file_url(vid)
            thumb = (f'<img src="{file_url(preview)}" width="{IMAGE_WIDTH}"><br>' if preview and Path(preview).exists()
                     else "")
            out.append(f'<p style="margin-top:8px; margin-bottom:4px;"><a href="{url}">{thumb}'
                       f'<span style="font-size:10pt;">▶ Play video</span></a>'
                       f'<span style="color:{p["muted"]}; font-size:9pt;"> · {html.escape(Path(vid).name)}</span></p>')
        elif role == "note":
            out.append(f'<p align="center" style="margin-top:20px; margin-bottom:4px; color:{p["muted"]}; font-size:9.5pt;">'
                       f'<span style="background-color:{p["surface2"]};">&nbsp;▶ {html.escape(text)}&nbsp;</span></p>')
        elif role == "error":
            out.append(f'<table width="100%" cellpadding="10" cellspacing="0" style="margin-top:12px;" bgcolor="{p["surface"]}">'
                       f'<tr><td style="color:{p["bad"]};">⚠ {html.escape(text)}</td></tr></table>')
        prev = role
    out.append("</body></html>")
    return "".join(out)


def welcome_html(p: dict, name: str, suggestions: list[str]) -> str:
    chips = "".join(
        f'<table align="center" cellspacing="0" cellpadding="10" bgcolor="{p["surface"]}" '
        f'style="margin-top:8px; border: 1px solid {p["border"]};"><tr><td>'
        f'<a href="ask:{html.escape(s)}" style="color:{p["text"]}; text-decoration:none;">{html.escape(s)}</a>'
        f'</td></tr></table>' for s in suggestions)
    return (f'<html><body><br><br><br><p align="center" style="font-size:22pt; font-weight:600; color:{p["text"]};">'
            f'Hi, I\'m {html.escape(name)}</p>'
            f'<p align="center" style="color:{p["muted"]};">Your local assistant. I can work with your files, the web, '
            f'Gmail, apps and the screen, and I ask before doing anything risky.</p><br>'
            f'<p align="center" style="color:{p["muted"]}; font-size:9.5pt;">TRY ASKING</p>{chips}</body></html>')
