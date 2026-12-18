"""Main chat window."""
from __future__ import annotations

import subprocess
import sys
import threading
from importlib import resources

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QHBoxLayout, QLabel, QMainWindow, QMenu, QPlainTextEdit,
                               QPushButton, QSplitter, QSystemTrayIcon, QTextBrowser, QToolButton, QVBoxLayout,
                               QWidget)

from .. import config as cfg
from ..core import Agent
from ..llm import LLMError
from .common import Bridge, Worker, clean


def app_icon() -> QIcon:
    path = resources.files("agent.ui").joinpath("icon.svg")
    return QIcon(str(path))


class InputBox(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & Qt.ShiftModifier:
            self.submitted.emit()
            return
        super().keyPressEvent(e)


class MainWindow(QMainWindow):
    voice_text = Signal(str)
    status_text = Signal(str)

    def __init__(self):
        super().__init__()
        self.bridge = Bridge(self)
        self.agent = Agent(hooks=self.bridge)
        self.name = self.agent.config.get("agent.name", "Atlas")
        self.setWindowTitle(f"{self.name} — local agent")
        self.setWindowIcon(app_icon())
        self.resize(1100, 760)
        self.transcript: list[list[str]] = []  # [role, text]
        self.worker: Worker | None = None
        self.recorder = None
        self._dirty = False
        self._build()
        self.bridge.event.connect(self.on_event)
        self.voice_text.connect(self._voice_result)
        self.status_text.connect(self.statusBar().showMessage)
        self._timer = QTimer(self, interval=120, timeout=self._render)
        self._timer.start()
        self._tray()
        threading.Thread(target=self._check_ollama, daemon=True).start()

    # ---------- layout ----------
    def _build(self):
        conf = self.agent.config
        self.chat = QTextBrowser(openExternalLinks=True)
        self.chat.setStyleSheet("QTextBrowser{font-size:14px;padding:8px}")
        self.thoughts = QPlainTextEdit(readOnly=True)
        self.thoughts.setStyleSheet("QPlainTextEdit{font-family:monospace;font-size:11px;color:#666}")
        self.thoughts.setPlaceholderText("Live thoughts & tool calls appear here (also saved to thoughts.log)")
        split = QSplitter()
        split.addWidget(self.chat)
        split.addWidget(self.thoughts)
        split.setSizes([720, 380])

        self.input = InputBox(placeholderText=f"Ask {self.name} anything…  (Enter to send, Shift+Enter for new line)")
        self.input.setFixedHeight(80)
        self.input.submitted.connect(self.send)
        self.send_btn = QPushButton("Send", clicked=self.send)
        self.stop_btn = QPushButton("Stop", clicked=self.agent.stop, enabled=False)
        self.mic_btn = QPushButton("🎤 Talk", clicked=self.toggle_mic, checkable=True)
        self.mic_btn.setToolTip("Click to start recording, click again to send (Ctrl+M)")
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self.mic_btn.click)
        btns = QVBoxLayout()
        for b in (self.send_btn, self.stop_btn, self.mic_btn):
            btns.addWidget(b)
        row = QHBoxLayout()
        row.addWidget(self.input, 1)
        row.addLayout(btns)

        self.think_cb = QCheckBox("Deep thinking", checked=bool(conf.get("agent.think")))
        self.think_cb.toggled.connect(lambda v: conf.set("agent.think", v))
        self.claude_cb = QCheckBox("Ask Claude when needed", checked=bool(conf.get("escalation.enabled")))
        self.claude_cb.toggled.connect(self._toggle_claude)
        self.speak_cb = QCheckBox("Speak replies", checked=bool(conf.get("voice.speak_replies")))
        new_btn = QPushButton("New chat", clicked=self.new_chat)
        quit_btn = QPushButton("Quit", clicked=self.quit_app)
        quit_btn.setToolTip("Fully close the agent (Ctrl+Q). Reopen it from the menu.")
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.quit_app)
        files = QToolButton(text="Files ▾", popupMode=QToolButton.InstantPopup)
        menu = QMenu(files)
        for label, path in (("Introduction (who the agent is)", cfg.INTRO_FILE), ("Memory", cfg.MEMORY_FILE),
                            ("Thoughts log", cfg.THOUGHTS_FILE), ("Settings (config.toml)", cfg.CONFIG_FILE),
                            ("Plugins folder", None)):
            menu.addAction(label, lambda p=path: self._open(p))
        files.setMenu(menu)
        top = QHBoxLayout()
        for w in (self.think_cb, self.claude_cb, self.speak_cb):
            top.addWidget(w)
        top.addStretch()
        top.addWidget(new_btn)
        top.addWidget(files)
        top.addWidget(quit_btn)

        root = QVBoxLayout()
        root.addLayout(top)
        root.addWidget(split, 1)
        root.addLayout(row)
        w = QWidget()
        w.setLayout(root)
        self.setCentralWidget(w)
        self.speaker = None

    def _tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        m = QMenu()
        m.addAction("Show", self.showNormal)
        m.addAction("Quit", self.quit_app)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.showNormal() if r == QSystemTrayIcon.Trigger else None)
        self.tray.setToolTip(self.name)
        self.tray.show()

    def closeEvent(self, e):
        # By default the window's X fully quits. Set [agent] close_to_tray = true to keep it running in the tray.
        if self.agent.config.get("agent.close_to_tray") and getattr(self, "tray", None) and self.tray.isVisible():
            self.hide()
            e.ignore()
        else:
            e.accept()
            self.quit_app()

    def quit_app(self):
        """Stop any running request and exit the whole app."""
        self.agent.stop()
        if self.speaker:
            self.speaker.stop()
        if self.worker and self.worker.isRunning():
            self.worker.wait(3000)
        if getattr(self, "tray", None):
            self.tray.hide()
        QApplication.quit()

    def _check_ollama(self):
        try:
            models = self.agent.llm.ping()
            want = self.agent.config.get("llm.model")
            if not any(m == want or m.split(":")[0] == want for m in models):
                self.status_text.emit(f"⚠ Model '{want}' not installed. Run: ollama pull {want}")
            else:
                self.status_text.emit(f"Ready — {want} via Ollama. Plugins: {', '.join(self.agent.registry.plugins)}")
        except LLMError as e:
            self.status_text.emit(f"⚠ {e}")

    # ---------- actions ----------
    def _toggle_claude(self, on: bool):
        import shutil
        self.agent.config.set("escalation.enabled", on)
        if on and not shutil.which(self.agent.config.get("escalation.command", "claude")):
            self.statusBar().showMessage("⚠ `claude` CLI not found — install Claude Code and log in (see README).")

    def _open(self, path):
        target = str(path) if path else str(cfg.CONFIG_DIR / "plugins")
        if not path:
            (cfg.CONFIG_DIR / "plugins").mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def new_chat(self):
        if self.worker and self.worker.isRunning():
            return
        self.agent.reset()
        self.transcript.clear()
        self.thoughts.clear()
        self._dirty = True

    def send(self, text: str | None = None):
        text = (text if isinstance(text, str) else self.input.toPlainText()).strip()
        if not text or (self.worker and self.worker.isRunning()):
            return
        self.input.clear()
        self.transcript += [["user", text], ["assistant", ""]]
        self._dirty = True
        self._busy(True)
        self.worker = Worker(self.agent, text)
        self.worker.finished_text.connect(self._finished)
        self.worker.start()

    def _busy(self, on: bool):
        self.send_btn.setEnabled(not on)
        self.stop_btn.setEnabled(on)
        self.input.setReadOnly(on)

    def _finished(self, text: str):
        self._busy(False)
        if self.transcript and self.transcript[-1][0] == "assistant" and not self.transcript[-1][1].strip() and text:
            self.transcript[-1][1] = text
        self._dirty = True
        self.statusBar().showMessage("Ready", 3000)
        final = clean(self.transcript[-1][1]) if self.transcript else ""
        if self.speak_cb.isChecked() and final:
            self._speaker().say(final)
        if not self.isActiveWindow() and getattr(self, "tray", None):
            self.tray.showMessage(self.name, final[:200] or "Done.", app_icon(), 5000)

    def on_event(self, kind, data):
        if kind == "token":
            if not self.transcript or self.transcript[-1][0] != "assistant":
                self.transcript.append(["assistant", ""])
            self.transcript[-1][1] += data
            self._dirty = True
        elif kind == "thinking":
            self._append_thought(data, newline=False)
        elif kind == "tool_start":
            args = ", ".join(f"{k}={str(v)[:80]!r}" for k, v in data["args"].items())
            self._append_thought(f"\n→ {data['name']}({args})\n")
            self.statusBar().showMessage(f"Using {data['name']}…")
            # start a fresh assistant bubble for text after the tool call
            if self.transcript and self.transcript[-1][0] == "assistant" and self.transcript[-1][1].strip():
                self.transcript[-1][1] += "\n"
        elif kind == "tool_end":
            r = " ".join(data["result"].split())
            self._append_thought(f"  ← {r[:300]}{'…' if len(r) > 300 else ''}\n")
        elif kind == "status":
            self.statusBar().showMessage(str(data))
        elif kind == "error":
            self.transcript.append(["error", str(data)])
            self._dirty = True

    def _append_thought(self, text, newline=True):
        self.thoughts.moveCursor(QTextCursor.End)
        self.thoughts.insertPlainText(text)
        self.thoughts.moveCursor(QTextCursor.End)

    def _render(self):
        if not self._dirty:
            return
        self._dirty = False
        parts = []
        for role, text in self.transcript:
            if role == "user":
                parts.append(f"**You:** {text}")
            elif role == "error":
                parts.append(f"> ⚠ **Error:** {text}")
            else:
                body = clean(text)
                parts.append(f"**{self.name}:** {body or '…'}")
        bar = self.chat.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 20
        self.chat.setMarkdown("\n\n---\n\n".join(parts))
        if at_bottom:
            bar.setValue(bar.maximum())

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
            self.statusBar().showMessage("Voice extras not installed: pip install 'local-agent[voice]'")
            return
        if self.mic_btn.isChecked():
            if self.speaker:
                self.speaker.stop()
            self.recorder = Recorder()
            try:
                self.recorder.start()
            except Exception as e:
                self.mic_btn.setChecked(False)
                self.statusBar().showMessage(f"Microphone error: {e}")
                return
            self.mic_btn.setText("⏹ Stop & send")
            self.statusBar().showMessage("Listening…")
        else:
            self.mic_btn.setText("🎤 Talk")
            audio = self.recorder.stop() if self.recorder else None
            self.statusBar().showMessage("Transcribing…")
            model = self.agent.config.get("voice.stt_model", "base.en")

            def work():
                try:
                    self.voice_text.emit(Transcriber(model).transcribe(audio))
                except Exception as e:
                    self.status_text.emit(f"Transcription failed: {e}")
            threading.Thread(target=work, daemon=True).start()

    def _voice_result(self, text: str):
        if text:
            self.send(text)
        else:
            self.statusBar().showMessage("Didn't catch that.", 3000)


def run_gui() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("local-agent")
    app.setQuitOnLastWindowClosed(not QSystemTrayIcon.isSystemTrayAvailable())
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

    def raise_window():
        c = server.nextPendingConnection()
        if c:
            c.close()
        w.showNormal()
        w.raise_()
        w.activateWindow()
    server.newConnection.connect(raise_window)
    w.show()
    return app.exec()
