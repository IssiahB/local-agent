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
    request_shown = Signal(object)      # a permission request from the shared hub (also shown on phones)
    request_closed = Signal(str)        # answered elsewhere (e.g. on a phone): close the box

    def __init__(self, parent_widget: QWidget):
        super().__init__()
        self._parent = parent_widget
        self._answer = "no"
        self._done = threading.Event()
        self.hub = None
        self._box = None
        self._box_id = ""
        self.approval_needed.connect(self._ask)
        self.request_shown.connect(self._show_request)
        self.request_closed.connect(self._close_request)

    # --- called from the worker thread ---
    def on_event(self, kind, data):
        self.event.emit(kind, data)

    def approve(self, tool, args, reason):
        self._done.clear()
        self.approval_needed.emit(tool, args, reason)
        self._done.wait()
        return self._answer

    # --- shared requests (the hub waits for the first answer from here or a phone) ---
    @Slot(object)
    def _show_request(self, req):
        box = self._box_for(req["tool"], json.loads(req["args"]) if req["args"].startswith("{") else req["args"],
                            req["reason"], req["always"])
        self._box, self._box_id = box, req["id"]
        box.exec()
        closed_elsewhere = self._box is None or self._box_id != req["id"]
        self._box = None
        if closed_elsewhere or not self.hub:
            return
        clicked = box.clickedButton()
        answer = "no"
        if clicked is not None and clicked.property("answer"):
            answer = clicked.property("answer")
        self.hub.answer(req["id"], answer)

    @Slot(str)
    def _close_request(self, req_id):
        if self._box is not None and self._box_id == req_id:
            box, self._box = self._box, None
            box.done(0)

    def _box_for(self, tool, args, reason, always_ok):
        box = QMessageBox(self._parent)
        box.setIcon(QMessageBox.Warning if reason.startswith("⚠") else QMessageBox.Question)
        box.setWindowTitle("Permission needed")
        box.setText(f"<b>The agent wants to use <code>{tool}</code></b>" + (f"<br>{reason}" if reason else ""))
        details = args if isinstance(args, str) else json.dumps(args, indent=2, ensure_ascii=False)
        box.setInformativeText(details if len(details) < 600 else details[:600] + "…")
        box.setDetailedText(details)
        box.addButton("Allow", QMessageBox.AcceptRole).setProperty("answer", "yes")
        if always_ok:
            box.addButton("Allow for this session", QMessageBox.AcceptRole).setProperty("answer", "always")
        no = box.addButton("Deny", QMessageBox.RejectRole)
        no.setProperty("answer", "no")
        box.setDefaultButton(no)
        return box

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

    def __init__(self, agent: Agent, text: str, job: dict | None = None):
        super().__init__()
        self.agent, self.text, self.job = agent, text, job

    def run(self):
        try:
            j = self.job
            if j:   # a request from a phone (maybe with a camera picture, a different model, spoken reply)
                self.finished_text.emit(self.agent.run(j["text"], j.get("images"), display=j.get("display"),
                                                       model=j.get("model"), spoken=j.get("spoken", False),
                                                       think=j.get("think")))
            else:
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
