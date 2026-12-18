"""Quick-ask popup for a global hotkey (Ctrl+Alt+Space by default, set up by install.sh).

A small always-on-top box: type (or hold the mic) → answer streams in below. Esc closes.
It's its own short-lived session but shares memory and introduction with the main app.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QTextBrowser, QVBoxLayout, QWidget

from ..core import Agent
from .common import Bridge, Worker, clean
from .main_window import app_icon


class Popup(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.bridge = Bridge(self)
        self.agent = Agent(hooks=self.bridge, reset_thoughts=False)
        self.setWindowIcon(app_icon())
        self.setStyleSheet("QWidget{background:#1f2430;color:#e6e6e6;font-size:15px}"
                           "QLineEdit{border:1px solid #3b4252;border-radius:8px;padding:10px;font-size:17px}"
                           "QTextBrowser{border:none}")
        name = self.agent.config.get("agent.name", "Atlas")
        self.input = QLineEdit(placeholderText=f"Ask {name}…  (Enter to send · Esc to close)")
        self.input.returnPressed.connect(self.send)
        self.status = QLabel("")
        self.status.setStyleSheet("color:#8a93a6;font-size:12px")
        self.out = QTextBrowser(openExternalLinks=True)
        self.out.hide()
        lay = QVBoxLayout(self)
        lay.addWidget(self.input)
        lay.addWidget(self.status)
        lay.addWidget(self.out)
        self.text = ""
        self.worker = None
        self.bridge.event.connect(self.on_event)
        self._timer = QTimer(self, interval=100, timeout=self._render)
        self._timer.start()
        scr = QApplication.primaryScreen().availableGeometry()
        self.setFixedWidth(min(760, scr.width() - 80))
        self.move(scr.center().x() - self.width() // 2, scr.top() + scr.height() // 5)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.agent.stop()
            QApplication.quit()
        super().keyPressEvent(e)

    def send(self):
        q = self.input.text().strip()
        if not q or (self.worker and self.worker.isRunning()):
            return
        self.text = ""
        self.out.show()
        self.setFixedHeight(460)
        self.worker = Worker(self.agent, q)
        self.worker.finished_text.connect(lambda t: self.status.setText("Done · Esc to close"))
        self.worker.start()

    def on_event(self, kind, data):
        if kind == "token":
            self.text += data
        elif kind == "tool_start":
            self.status.setText(f"Using {data['name']}…")
        elif kind == "status":
            self.status.setText(str(data))
        elif kind == "error":
            self.text += f"\n\n⚠ {data}"

    def _render(self):
        if getattr(self, "_shown", None) == self.text:
            return
        self._shown = self.text
        self.out.setMarkdown(clean(self.text) or "…")
        self.out.verticalScrollBar().setValue(self.out.verticalScrollBar().maximum())


def run_popup() -> int:
    app = QApplication(sys.argv)
    p = Popup()
    p.show()
    p.activateWindow()
    p.input.setFocus()
    return app.exec()
