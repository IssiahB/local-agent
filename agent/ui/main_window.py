"""Main chat window."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import threading
import time
from importlib import resources

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QKeySequence, QShortcut, QTextCharFormat,
                           QTextCursor)
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMenu,
                               QPlainTextEdit, QPushButton, QSplitter, QSystemTrayIcon, QTextBrowser, QVBoxLayout, QWidget)

from .. import config as cfg
from ..config import save_setting  # noqa: F401 (re-exported for older code)
from ..core import MAX_AUTO_MINUTES, Agent
from ..system import notify, open_path
from ..llm import LLMError
from ..remote.hub import Hub, HubHooks
from .common import AutoWorker, Bridge, Worker, clean
from .dialogs import ModelDialog, PhoneDialog, PluginsDialog, UninstallDialog
from .theme import palette, render_transcript, stylesheet, welcome_html

AUTO_LABEL = "▶ Run on its own"
AUTO_MINUTES = (2, 5, 10)

SUGGESTIONS = [
    "Summarize my unread emails from today",
    "What's using the most space on my disk?",
    "Find the PDFs I downloaded this week",
    "Search the web for today's top tech news",
]


def app_icon() -> QIcon:
    return QIcon(str(resources.files("agent.ui").joinpath("icon.svg")))


class InputBox(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & Qt.ShiftModifier:
            self.submitted.emit()
            return
        super().keyPressEvent(e)


def toggle(text: str, checked: bool, tip: str) -> QPushButton:
    b = QPushButton(text, checkable=True, checked=checked, objectName="chip")
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


class MainWindow(QMainWindow):
    voice_text = Signal(str)
    status_text = Signal(str)
    remote_job = Signal(object)

    def __init__(self):
        super().__init__()
        self.bridge = Bridge(self)
        self.agent = Agent(hooks=self.bridge)
        # One conversation shared with paired phones (see agent/remote): the hub sees every event, and a
        # permission request is answered here or on a phone, whichever comes first.
        self.hub = Hub(self.agent)
        self.agent.hooks = HubHooks(self.hub, self.bridge)
        self.bridge.hub = self.hub
        self.hub.local_ask = self.bridge.request_shown.emit
        self.hub.local_close = self.bridge.request_closed.emit
        self.hub.runner = self._queue_remote_job
        self._active = False
        self.hub.gui_active = lambda: self._active and self.isVisible()
        self.remote_job.connect(self._remote_job)
        self._job_from_phone = False
        from ..remote.service import PhoneService
        self.phone = PhoneService(self.hub)
        self.name = self.agent.config.get("agent.name", "Atlas")
        self.theme = self.agent.config.get("ui.theme", "dark")
        self.p = palette(self.theme)
        self.setWindowTitle(f"{self.name} — local agent")
        self.setWindowIcon(app_icon())
        self.resize(1180, 800)
        self.transcript: list[list[str]] = []  # [role, text]
        self.worker: Worker | None = None
        self.recorder = None
        self.speaker = None
        self._dirty = True
        self._told_background = False
        self._in_thinking = False
        self._build()
        self.apply_theme(self.theme)
        self.bridge.event.connect(self.on_event)
        self.voice_text.connect(self._voice_result)
        self.status_text.connect(self.set_status)
        self._timer = QTimer(self, interval=120, timeout=self._render)
        self._timer.start()
        self._tray()
        threading.Thread(target=self._check_ollama, daemon=True).start()
        if self.agent.config.get("phone.enabled"):
            threading.Thread(target=self.phone.start, daemon=True).start()

    # ---------- layout ----------
    def _build(self):
        conf = self.agent.config
        # header
        header = QFrame(objectName="header")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 10, 12, 10)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(QSize(30, 30)))
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(QLabel(self.name, objectName="agentName"))
        self.status = QLabel("Starting…", objectName="status")
        titles.addWidget(self.status)
        hl.addWidget(logo)
        hl.addSpacing(6)
        hl.addLayout(titles)
        hl.addStretch()
        self.think_cb = toggle("🧠 Deep thinking", bool(conf.get("agent.think")),
                               "Reason step by step before answering: smarter, a bit slower")
        self.think_cb.toggled.connect(lambda v: conf.set("agent.think", v))
        self.claude_cb = toggle("✦ Ask Claude", bool(conf.get("escalation.enabled")),
                                "Let the agent ask Claude (your account) for help with hard tasks. Asks you each time.")
        self.claude_cb.toggled.connect(self._toggle_claude)
        self.speak_cb = toggle("🔊 Speak", bool(conf.get("voice.speak_replies")),
                               "Read replies aloud. The agent then writes in plain spoken sentences (no emojis or tables).")
        self.speak_cb.toggled.connect(lambda v: conf.set("voice.speak_replies", v))
        self.thoughts_btn = toggle("💭 Thoughts", bool(conf.get("ui.show_thoughts", True)), "Show the live thoughts panel")
        self.model_btn = QPushButton(f"🤖 {conf.get('llm.model')} ▾", objectName="chip")
        self.model_btn.setToolTip("The AI model the agent thinks with. Click to switch or download another.")
        self.model_menu = QMenu(self.model_btn)
        self.model_menu.aboutToShow.connect(self._fill_model_menu)
        self.model_btn.setMenu(self.model_menu)
        for b in (self.model_btn, self.think_cb, self.claude_cb, self.speak_cb, self.thoughts_btn):
            hl.addWidget(b)
        hl.addSpacing(10)
        self.auto_btn = QPushButton(AUTO_LABEL)
        self.auto_btn.setToolTip("Let the model run for a set time with no prompt, memories or instructions.\n"
                                 "It still asks permission for anything risky. Stop ends it.")
        auto_menu = QMenu(self.auto_btn)
        for m in AUTO_MINUTES:
            auto_menu.addAction(f"{m} minutes", lambda m=m: self.run_autonomous(m))
        auto_menu.addAction("Custom…", self._custom_minutes)
        self.auto_btn.setMenu(auto_menu)
        self._auto_until = 0.0
        self._auto_timer = QTimer(self, interval=500, timeout=self._show_time_left)
        hl.addWidget(self.auto_btn)
        new_btn = QPushButton("New chat", clicked=self.new_chat)
        new_btn.setToolTip("Start a fresh conversation (memory is kept)")
        menu_btn = QPushButton("☰")
        menu_btn.setToolTip("Files and settings")
        menu = QMenu(menu_btn)
        for label, path in (("Introduction (who the agent is)", cfg.INTRO_FILE), ("Memory", cfg.MEMORY_FILE),
                            ("Thoughts log", cfg.THOUGHTS_FILE), ("Settings (config.toml)", cfg.CONFIG_FILE),
                            ("Plugins folder", None)):
            menu.addAction(label, lambda p=path: self._open(p))
        menu.addSeparator()
        menu.addAction("Plugins & features…", lambda: PluginsDialog(self).exec())
        menu.addAction("Choose the AI model…", self._model_dialog)
        menu.addAction("📱 Phone access…", lambda: PhoneDialog(self).exec())
        menu.addAction("Switch light / dark theme", self.switch_theme)
        menu.addSeparator()
        menu.addAction("Uninstall Local Agent…", lambda: UninstallDialog(self).exec())
        menu_btn.setMenu(menu)
        quit_btn = QPushButton("Quit", clicked=self.quit_app, objectName="danger")
        quit_btn.setToolTip("Shut the agent down completely (Ctrl+Q). Closing the window keeps it running in the background.")
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.quit_app)
        for b in (new_btn, menu_btn, quit_btn):
            hl.addWidget(b)

        # chat + thoughts
        self.chat = QTextBrowser(objectName="chat", openLinks=False)
        self.chat.anchorClicked.connect(self._link)
        self.thoughts_panel = QFrame(objectName="thoughtsPanel")
        tl = QVBoxLayout(self.thoughts_panel)
        tl.setContentsMargins(12, 10, 8, 8)
        tl.addWidget(QLabel("THOUGHTS & TOOL CALLS", objectName="thoughtsTitle"))
        self.thoughts = QPlainTextEdit(readOnly=True, objectName="thoughts")
        self.thoughts.setCenterOnScroll(False)
        self.thoughts.setPlaceholderText("The agent's reasoning and every tool it uses appear here.\n"
                                         "Also saved to thoughts.log.")
        tl.addWidget(self.thoughts)
        self.split = QSplitter()
        self.split.addWidget(self.chat)
        self.split.addWidget(self.thoughts_panel)
        self.split.setSizes([800, 360])
        self.split.setChildrenCollapsible(False)
        self.thoughts_panel.setVisible(self.thoughts_btn.isChecked())
        self.thoughts_btn.toggled.connect(self.thoughts_panel.setVisible)

        # composer
        composer = QFrame(objectName="composer")
        cl = QHBoxLayout(composer)
        cl.setContentsMargins(10, 6, 8, 6)
        self.input = InputBox(placeholderText=f"Message {self.name}…   (Enter to send · Shift+Enter for a new line)")
        self.input.setFixedHeight(70)
        self.input.submitted.connect(self.send)
        self.mic_btn = QPushButton("🎤", clicked=self.toggle_mic, checkable=True)
        self.mic_btn.setToolTip("Talk: click, speak, click again to send (Ctrl+M)")
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self.mic_btn.click)
        self.stop_btn = QPushButton("■ Stop", clicked=lambda: self.hub.stop(), enabled=False)
        self.send_btn = QPushButton("Send ➤", clicked=self.send, objectName="primary")
        cl.addWidget(self.input, 1)
        for b in (self.mic_btn, self.stop_btn, self.send_btn):
            b.setCursor(Qt.PointingHandCursor)
            cl.addWidget(b, 0, Qt.AlignBottom)

        root = QVBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(header)
        root.addWidget(self.split, 1)
        wrap = QVBoxLayout()
        wrap.setContentsMargins(16, 10, 16, 6)
        wrap.addWidget(composer)
        root.addLayout(wrap)
        w = QWidget()
        w.setLayout(root)
        self.setCentralWidget(w)

    def apply_theme(self, name: str):
        self.theme, self.p = name, palette(name)
        QApplication.instance().setStyleSheet(stylesheet(self.p))
        self._dirty = True

    def switch_theme(self):
        new = "light" if self.theme == "dark" else "dark"
        self.apply_theme(new)
        self.agent.config.set("ui.theme", new)
        try:
            save_setting("ui", "theme", new)
        except OSError:
            pass

    def set_status(self, text: str, color: str | None = None):
        dot = {"ready": self.p["good"], "busy": self.p["accent"], "warn": self.p["warn"]}.get(color or "", None)
        if dot is None:
            dot = self.p["warn"] if text.startswith("⚠") else self.p["muted"]
        self.status.setText(f'<span style="color:{dot}">●</span> {text}')

    def _tray(self):
        self.tray = None
        # No tray without a real screen (headless/offscreen Qt); on Windows the native tray crashes there.
        if QApplication.platformName() in ("offscreen", "minimal") or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        m = QMenu()
        m.addAction(f"Open {self.name}", self.show_window)
        m.addSeparator()
        m.addAction("Quit", self.quit_app)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.show_window() if r == QSystemTrayIcon.Trigger else None)
        self.tray.setToolTip(f"{self.name} — running in the background")
        self.tray.show()

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        # The window's X keeps the agent running in the background; Quit shuts it down.
        if self.agent.config.get("agent.close_to_tray", True):
            e.ignore()
            self.hide()
            if not self._told_background:
                self._told_background = True
                msg = (f"{self.name} is still running in the background. Open it again from the menu "
                       f"or the panel icon; use Quit to shut it down.")
                if self.tray:
                    self.tray.showMessage(self.name, msg, app_icon(), 6000)
                else:
                    notify(self.name, msg, self.name)
        else:
            e.accept()
            self.quit_app()

    def quit_app(self):
        """Stop any running request and exit the whole app."""
        self.agent.stop()
        self.hub.stop()
        self.phone.stop()
        if self.speaker:
            self.speaker.stop()
        if self.worker and self.worker.isRunning():
            self.worker.wait(3000)
        if self.tray:
            self.tray.hide()
        QApplication.quit()

    def _check_ollama(self):
        try:
            models = self.agent.llm.ping()
            want = self.agent.config.get("llm.model")
            if not any(m == want or m.split(":")[0] == want for m in models):
                self.status_text.emit(f"⚠ Model '{want}' isn't downloaded. Pick one with the 🤖 button, or run: "
                                      f"local-agent model use {want}")
            else:
                self.status_text.emit(f"Ready · {want} · {len(self.agent.registry.plugins)} plugins")
        except LLMError as e:
            self.status_text.emit(f"⚠ {e}")

    # ---------- models ----------
    def _fill_model_menu(self):
        from .. import models
        self.model_menu.clear()
        conf = self.agent.config
        current = conf.get("llm.model")
        try:
            have = sorted(m["name"] for m in models.installed(conf.get("llm.host")))
        except models.ModelError as e:
            self.model_menu.addAction(f"⚠ {e}"[:90]).setEnabled(False)
            have = []
        vision = conf.get("llm.vision_model")
        for name in have:
            if name == vision and name != current:
                continue  # the vision model is set separately
            act = self.model_menu.addAction(name, lambda n=name: self.switch_model(n))
            act.setCheckable(True)
            act.setChecked(name in (current, f"{current}:latest"))
        self.model_menu.addSeparator()
        self.model_menu.addAction("Download another model…", self._model_dialog)

    def _model_dialog(self):
        conf = self.agent.config
        d = ModelDialog(self, conf.get("llm.host"), conf.get("llm.model"), conf.get("llm.vision_model", ""))
        d.chosen.connect(self.switch_model)
        d.exec()

    def switch_model(self, name: str):
        """Plug-and-play: the next message uses the new model. Saved, so it sticks after a restart."""
        from .. import models
        if self.worker and self.worker.isRunning():
            self.set_status("Finish or stop the current task before switching models.")
            return
        self.agent.config.set("llm.model", name)
        models.use(name)
        self.model_btn.setText(f"🤖 {name} ▾")
        self.set_status(f"Switched to {name} · it loads on your next message", "ready")
        self.agent.thoughts.write("session", f"model switched to {name}")

    # ---------- actions ----------
    def _toggle_claude(self, on: bool):
        self.agent.config.set("escalation.enabled", on)
        if on and not shutil.which(self.agent.config.get("escalation.command", "claude")):
            self.set_status("⚠ claude CLI not found: install Claude Code and log in (see README)")

    def _open(self, path):
        target = str(path) if path else str(cfg.PLUGINS_DIR)
        if not path:
            cfg.PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
        open_path(target)

    def _link(self, url: QUrl):
        if url.scheme() == "ask":
            self.send(url.toString()[4:])
        else:
            QDesktopServices.openUrl(url)

    def new_chat(self):
        if self.worker and self.worker.isRunning():
            return
        self.agent.reset()
        self.transcript.clear()
        self.thoughts.clear()
        self._dirty = True

    # ---------- requests from phones ----------
    def _queue_remote_job(self, job: dict) -> bool:
        self.remote_job.emit(job)    # runs on the GUI thread
        return True

    def _remote_job(self, job: dict):
        started = False
        if job["kind"] == "run":
            started = self.send(job.get("display") or job["text"], job=job)
        elif job["kind"] == "auto":
            started = self.run_autonomous(job.get("minutes"))
        elif job["kind"] == "new":
            self.new_chat()
            return
        if not started:
            self.hub.set_busy(False)

    def changeEvent(self, e):
        from PySide6.QtCore import QEvent
        if e.type() == QEvent.ActivationChange:
            self._active = self.isActiveWindow()
        super().changeEvent(e)

    def send(self, text: str | None = None, job: dict | None = None) -> bool:
        text = (text if isinstance(text, str) else self.input.toPlainText()).strip()
        if not text or (self.worker and self.worker.isRunning()):
            return False
        if job is None:
            self.input.clear()
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())
        tb = self.thoughts.verticalScrollBar()
        tb.setValue(tb.maximum())
        self._thought_header(text)
        shown = text + ("  📷 (live camera, from the phone)" if job and job.get("images") else
                        "  📱" if job else "")
        self.transcript += [["user", shown], ["assistant", ""]]
        self._dirty = True
        self._job_from_phone = job is not None
        self._busy(True)
        self.worker = Worker(self.agent, text, job)
        self.worker.finished_text.connect(self._finished)
        self.worker.start()
        return True

    def run_autonomous(self, minutes: float | None = None) -> bool:
        if self.worker and self.worker.isRunning():
            return False
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())
        self._busy(True)
        self.worker = AutoWorker(self.agent, minutes)
        self.worker.finished_text.connect(self._finished)
        self.worker.start()
        return True

    def _custom_minutes(self):
        minutes, ok = QInputDialog.getInt(self, "Run on its own", "How many minutes?", 15, 1, MAX_AUTO_MINUTES)
        if ok:
            self.run_autonomous(minutes)

    def _auto_note(self, text: str):
        """A line in the chat while it runs on its own: the start, each nudge, the end."""
        if self.transcript and self.transcript[-1][0] == "assistant" and not self.transcript[-1][1].strip():
            self.transcript.pop()
        self.transcript.append(["note", text])
        self._dirty = True

    def _show_time_left(self):
        left = max(0, round(self._auto_until - time.monotonic()))
        self.auto_btn.setText(f"⏳ {left // 60}:{left % 60:02d} left")

    def _busy(self, on: bool):
        self.hub.set_busy(on)
        self.auto_btn.setEnabled(not on)
        self.send_btn.setEnabled(not on)
        self.stop_btn.setEnabled(on)
        self.input.setReadOnly(on)
        if on:
            self.set_status("Thinking…", "busy")

    def _thought_done(self):
        secs = time.monotonic() - getattr(self, "_t0", time.monotonic())
        n = getattr(self, "_tool_count", 0)
        self._thought("\n✓ Done in " + f"{secs:.1f} s" + (f" · {n} tool call{'s' if n != 1 else ''}" if n else "")
                      + "\n", "done")

    def _finished(self, text: str):
        self._auto_timer.stop()
        self.auto_btn.setText(AUTO_LABEL)
        self._busy(False)
        self._thought_done()
        if self.transcript and self.transcript[-1][0] == "assistant" and not self.transcript[-1][1].strip() and text:
            self.transcript[-1][1] = text
        self._dirty = True
        self.set_status(f"Ready · {self.agent.config.get('llm.model')}", "ready")
        final = clean(self.transcript[-1][1]) if self.transcript and self.transcript[-1][0] == "assistant" else ""
        if self.speak_cb.isChecked() and final and not self._job_from_phone:   # phones read their own replies
            self._speaker().say(final)
        self._job_from_phone = False
        if not self.isVisible() and self.tray:
            self.tray.showMessage(self.name, final[:200] or "Done.", app_icon(), 5000)

    def on_event(self, kind, data):
        if kind == "token":
            if not self.transcript or self.transcript[-1][0] != "assistant":
                self.transcript.append(["assistant", ""])
            self.transcript[-1][1] += data
            self._dirty = True
        elif kind == "thinking":
            if not self._in_thinking:
                self._in_thinking = True
                self._thought("\n💭 ", "label")
            self._thought(data, "thinking")
        elif kind == "tool_start":
            self._in_thinking = False
            self._tool_count = getattr(self, "_tool_count", 0) + 1
            args = ", ".join(f"{k}={str(v)[:80]!r}" for k, v in data["args"].items())
            self._thought(f"\n\n→ {data['name']}", "tool")
            self._thought(f"({args})\n", "args")
            self.set_status(f"Using {data['name']}…", "busy")
            if self.transcript and self.transcript[-1][0] == "assistant" and not self.transcript[-1][1].strip():
                self.transcript.pop()
            self.transcript.append(["tool", data["name"]])
            self._dirty = True
        elif kind == "tool_end":
            r = " ".join(data["result"].split())
            self._thought(f"   ← {r[:300]}{'…' if len(r) > 300 else ''}\n", "result")
            self.transcript.append(["assistant", ""])
            self._dirty = True
        elif kind == "image":
            if self.transcript and self.transcript[-1][0] == "assistant" and not self.transcript[-1][1].strip():
                self.transcript.pop()
            self.transcript.append(["image", str(data)])
            self._thought(f"   🖼 {data}\n", "result")
            self._dirty = True
        elif kind == "video":
            if self.transcript and self.transcript[-1][0] == "assistant" and not self.transcript[-1][1].strip():
                self.transcript.pop()
            self.transcript.append(["video", f"{data['video']}\n{data.get('preview', '')}"])
            self._thought(f"   🎞 {data['video']}\n", "result")
            self._dirty = True
        elif kind == "auto_start":
            self._auto_until = time.monotonic() + data["minutes"] * 60
            self._show_time_left()
            self._auto_timer.start()
            self._thought_header(f"Running on its own · {data['label']}")
            self._auto_note(f"Running on its own · {data['label']}")
        elif kind == "auto_idle":
            self._thought_done()
            self._thought_header(data["text"])
            self._auto_note(data["text"])
        elif kind == "auto_done":
            self._auto_note(data["text"])
        elif kind == "status":
            self.set_status(str(data), "busy")
        elif kind == "error":
            self._thought(f"\n⚠ {data}\n", "error")
            self.transcript.append(["error", str(data)])
            self._dirty = True

    def _fmt(self, style: str) -> QTextCharFormat:
        p = self.p
        color, bold, italic = {
            "header": (p["accent"], True, False), "prompt": (p["text"], True, False), "label": (p["muted"], False, False),
            "thinking": (p["muted"], False, True), "tool": (p["accent"], True, False), "args": (p["text"], False, False),
            "result": (p["muted"], False, False), "done": (p["good"], True, False), "error": (p["bad"], True, False),
        }.get(style, (p["text"], False, False))
        f = QTextCharFormat()
        f.setForeground(QColor(color))
        f.setFontWeight(QFont.Bold if bold else QFont.Normal)
        f.setFontItalic(italic)
        return f

    def _thought(self, text: str, style: str = "") -> None:
        """Append to the thoughts panel. Follows new text only while you're at the bottom; if you've
        scrolled up to read, your position is kept."""
        bar = self.thoughts.verticalScrollBar()
        old = bar.value()
        follow = old >= bar.maximum() - 4
        cur = QTextCursor(self.thoughts.document())
        cur.movePosition(QTextCursor.End)
        cur.insertText(text, self._fmt(style))
        bar.setValue(bar.maximum() if follow else old)

    def _thought_header(self, prompt: str) -> None:
        """Start a clearly separated section in the thoughts panel for each request."""
        self._t0, self._tool_count, self._in_thinking = time.monotonic(), 0, False
        if not self.thoughts.document().isEmpty():
            self._thought("\n" + "─" * 44 + "\n", "label")
        short = " ".join(prompt.split())
        self._thought(f"▶ {time.strftime('%H:%M')}  ", "header")
        self._thought((short[:90] + ("…" if len(short) > 90 else "")) + "\n", "prompt")

    def _render(self):
        if not self._dirty:
            return
        self._dirty = False
        if not self.transcript:
            self.chat.setHtml(welcome_html(self.p, self.name, SUGGESTIONS))
            return
        bar = self.chat.verticalScrollBar()
        old = bar.value()
        follow = old >= bar.maximum() - 30
        busy = bool(self.worker and self.worker.isRunning())
        self.chat.setHtml(render_transcript(self.transcript, self.p, self.name, busy))
        bar.setValue(bar.maximum() if follow else old)  # setHtml jumps to the top; put the view back

    # ---------- voice ----------
    def _speaker(self):
        if self.speaker is None:
            from ..voice import Speaker
            c = self.agent.config
            self.speaker = Speaker(c.get("voice.tts", "piper"), c.get("voice.piper_voice", ""))
        return self.speaker

    def toggle_mic(self):
        try:
            from ..voice import Recorder, Transcriber
        except ImportError:
            self.mic_btn.setChecked(False)
            self.set_status("⚠ Voice extras not installed: pip install 'local-agent[voice]'")
            return
        if self.mic_btn.isChecked():
            if self.speaker:
                self.speaker.stop()
            self.recorder = Recorder()
            try:
                self.recorder.start()
            except Exception as e:
                self.mic_btn.setChecked(False)
                self.set_status(f"⚠ Microphone error: {e}")
                return
            self.mic_btn.setText("⏺ Listening — click to send")
            self.set_status("Listening…", "busy")
        else:
            self.mic_btn.setText("🎤")
            audio = self.recorder.stop() if self.recorder else None
            self.set_status("Transcribing…", "busy")
            model = self.agent.config.get("voice.stt_model", "base.en")

            def work():
                try:
                    self.voice_text.emit(Transcriber(model).transcribe(audio))
                except Exception as e:
                    self.status_text.emit(f"⚠ Transcription failed: {e}")
            threading.Thread(target=work, daemon=True).start()

    def _voice_result(self, text: str):
        if text:
            self.send(text)
        else:
            self.set_status("Didn't catch that.", "warn")


def run_gui(start_hidden: bool = False) -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("local-agent")
    app.setQuitOnLastWindowClosed(False)  # closing the window keeps running; Quit exits
    # Single instance: if the GUI is already running, just bring it to the front.
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer("local-agent-gui")
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer("local-agent-gui")
    server = QLocalServer()
    server.listen("local-agent-gui")
    w = MainWindow()

    def on_message():
        c = server.nextPendingConnection()
        msg = b""
        if c:
            if c.waitForReadyRead(300):
                msg = bytes(c.readAll())
            c.close()
        if msg.strip() == b"quit":   # sent by `local-agent uninstall`
            w.quit_app()
        else:
            w.show_window()
    server.newConnection.connect(on_message)
    if not start_hidden:
        w.show()
    return app.exec()
