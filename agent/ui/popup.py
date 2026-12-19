"""Quick-ask popup for a global hotkey (Ctrl+Alt+Space on Linux, Ctrl+Alt+A on Windows; set up by `local-agent setup hotkey`).

A small always-on-top box: type (or hold the mic) → answer streams in below. Esc closes.
It's its own short-lived session but shares memory and introduction with the main app.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QTextBrowser, QVBoxLayout, QWidget

from ..core import Agent
from .common import Bridge, Worker
from .main_window import app_icon
from .theme import md_to_html, palette, stylesheet


class Popup(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.bridge = Bridge(self)
        self.agent = Agent(hooks=self.bridge, reset_thoughts=False)
        self.setWindowIcon(app_icon())
        self.p = palette(self.agent.config.get("ui.theme", "dark"))
        QApplication.instance().setStyleSheet(stylesheet(self.p) + f"""
            #popup {{ background: {self.p['panel']}; border: 1px solid {self.p['accent']}; border-radius: 14px; }}
            #popup QTextBrowser {{ background: {self.p['panel']}; border: none; font-size: 11pt; }}
            #popup QLabel {{ background: transparent; color: {self.p['muted']}; font-size: 9pt; }}""")
        self.setObjectName("popup")
        self.setAttribute(Qt.WA_StyledBackground, True)
        name = self.agent.config.get("agent.name", "Atlas")
        self.input = QLineEdit(placeholderText=f"Ask {name}…  (Enter to send · Esc to close)")
        self.input.returnPressed.connect(self.send)
        self.status = QLabel("")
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
        self.out.setHtml(md_to_html(self.text, self.p) or f'<i style="color:{self.p["muted"]}">Thinking…</i>')
        self.out.verticalScrollBar().setValue(self.out.verticalScrollBar().maximum())


def run_popup() -> int:
    app = QApplication(sys.argv)
    p = Popup()
    p.show()
    p.activateWindow()
    p.input.setFocus()
    return app.exec()
