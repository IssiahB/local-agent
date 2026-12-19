"""Glue between the (blocking) Agent and the Qt event loop."""
from __future__ import annotations

import json
import re
import threading

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QMessageBox, QWidget

from ..core import Agent

THINK_TAGS = re.compile(r"<think>.*?(</think>|$)", re.S)


def clean(text: str) -> str:
    return THINK_TAGS.sub("", text).strip()


class Bridge(QObject):
    """Agent Hooks implementation that forwards events to the GUI thread via signals."""
    event = Signal(str, object)
    approval_needed = Signal(str, object, str)

    def __init__(self, parent_widget: QWidget):
        super().__init__()
        self._parent = parent_widget
        self._answer = "no"
        self._done = threading.Event()
        self.approval_needed.connect(self._ask)

    # --- called from the worker thread ---
    def on_event(self, kind, data):
        self.event.emit(kind, data)

    def approve(self, tool, args, reason):
        self._done.clear()
        self.approval_needed.emit(tool, args, reason)
        self._done.wait()
        return self._answer

    # --- runs on the GUI thread ---
    @Slot(str, object, str)
    def _ask(self, tool, args, reason):
        box = QMessageBox(self._parent)
        box.setIcon(QMessageBox.Warning if reason.startswith("⚠") else QMessageBox.Question)
        box.setWindowTitle("Permission needed")
        box.setText(f"<b>The agent wants to use <code>{tool}</code></b>" + (f"<br>{reason}" if reason else ""))
        details = json.dumps(args, indent=2, ensure_ascii=False)
        box.setInformativeText(details if len(details) < 600 else details[:600] + "…")
        box.setDetailedText(details)
        yes = box.addButton("Allow", QMessageBox.AcceptRole)
        always = None if reason.startswith("⚠") or tool == "ask_claude" else box.addButton("Allow for this session", QMessageBox.AcceptRole)
        no = box.addButton("Deny", QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        clicked = box.clickedButton()
        self._answer = "yes" if clicked is yes else ("always" if always is not None and clicked is always else "no")
        self._done.set()


class Worker(QThread):
    finished_text = Signal(str)

    def __init__(self, agent: Agent, text: str):
        super().__init__()
        self.agent, self.text = agent, text

    def run(self):
        try:
            self.finished_text.emit(self.agent.run(self.text))
        except Exception as e:  # never kill the GUI
            self.agent.hooks.on_event("error", f"{type(e).__name__}: {e}")
            self.finished_text.emit("")


class AutoWorker(QThread):
    """Runs the agent in autonomous mode (it picks its own tasks); emits round_started before each round."""
    finished_text = Signal(str)
    round_started = Signal(int, int, str)

    def __init__(self, agent: Agent, rounds: int | None = None):
        super().__init__()
        self.agent, self.rounds = agent, rounds

    def run(self):
        try:
            answers = self.agent.autonomous(self.rounds, on_round=lambda i, n, label: self.round_started.emit(i, n, label))
            self.finished_text.emit(answers[-1] if answers else "")
        except Exception as e:  # never kill the GUI
            self.agent.hooks.on_event("error", f"{type(e).__name__}: {e}")
            self.finished_text.emit("")
