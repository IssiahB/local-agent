"""Dialogs: choose/download the AI model, see/set up optional features (plugins), and uninstall."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .. import models
from ..system import IS_WINDOWS, venv_bin


class PullWorker(QThread):
    progress = Signal(str, float)   # status, fraction (-1 = unknown)
    done = Signal(bool, str)        # ok, message

    def __init__(self, host: str, name: str):
        super().__init__()
        self.host, self.name = host, name

    def run(self):
        try:
            models.pull(self.host, self.name, lambda s, f: self.progress.emit(s, -1.0 if f is None else f))
            self.done.emit(True, "")
        except models.ModelError as e:
            self.done.emit(False, str(e))


class ModelDialog(QDialog):
    """Pick a recommended model or type any Ollama model name; it's downloaded (with progress) and switched to."""
    chosen = Signal(str)

    def __init__(self, parent, host: str, current: str, vision: str = ""):
        super().__init__(parent)
        self.host, self.worker = host, None
        self.setWindowTitle("Choose the AI model")
        self.resize(640, 460)
        lay = QVBoxLayout(self)
        vram = models.gpu_memory_gb()
        lay.addWidget(QLabel(
            f"<b>Current model:</b> {current}<br>"
            + (f"Your graphics card has <b>{vram} GB</b> of memory. " if vram else
               "No NVIDIA graphics card found, so models run on the processor (slower): smaller is better. ")
            + "Models marked ✔ should run well. Any model from "
              "<a href='https://ollama.com/library'>ollama.com/library</a> works; ones that support "
              "<i>tools</i> can use the agent's plugins.", wordWrap=True, openExternalLinks=True))
        try:
            have = {m["name"] for m in models.installed(host)}
        except models.ModelError:
            have = set()
        self.list = QListWidget(wordWrap=True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for m in models.RECOMMENDED:
            fit = "" if not vram else ("✔ " if m.vram_gb <= vram + 0.5 else "✘ too big · ")
            got = "downloaded · " if m.name in have else f"{m.size_gb} GB · "
            item = QListWidgetItem(f"{fit}{m.name}   ({got}{m.note} Licence: {m.license}.)")
            item.setData(Qt.UserRole, m.name)
            self.list.addItem(item)
        for name in sorted(have - {m.name for m in models.RECOMMENDED} - {vision}):
            item = QListWidgetItem(f"{name}   (downloaded)")
            item.setData(Qt.UserRole, name)
            self.list.addItem(item)
        self.list.currentItemChanged.connect(lambda it, _: it and self.name_box.setText(it.data(Qt.UserRole)))
        self.list.itemDoubleClicked.connect(lambda _: self._go())
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Model name:"))
        self.name_box = QLineEdit(placeholderText="e.g. qwen3:8b, llama3.1:8b, mistral-nemo")
        self.name_box.returnPressed.connect(self._go)
        row.addWidget(self.name_box, 1)
        lay.addLayout(row)
        self.bar = QProgressBar(maximum=1000)
        self.info = QLabel("", wordWrap=True)
        lay.addWidget(self.bar)
        lay.addWidget(self.info)
        self.bar.hide()
        for i in range(self.list.count()):  # start on the current model
            if self.list.item(i).data(Qt.UserRole) in (current, f"{current}:latest"):
                self.list.setCurrentRow(i)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.go_btn = QPushButton("Use this model", objectName="primary", clicked=self._go)
        buttons.addWidget(QPushButton("Close", clicked=self.reject))
        buttons.addWidget(self.go_btn)
        lay.addLayout(buttons)

    def _go(self):
        name = self.name_box.text().strip()
        if not name or (self.worker and self.worker.isRunning()):
            return
        try:
            have = {m["name"] for m in models.installed(self.host)}
        except models.ModelError as e:
            self.info.setText(f"⚠ {e}")
            return
        if name in have or f"{name}:latest" in have:
            self._finish(True, "", name)
            return
        self.go_btn.setEnabled(False)
        self.bar.setVisible(True)
        self.info.setText(f"Downloading {name}… you can keep using the app.")
        self.worker = PullWorker(self.host, name)
        self.worker.progress.connect(self._progress)
        self.worker.done.connect(lambda ok, msg: self._finish(ok, msg, name))
        self.worker.start()

    def _progress(self, status: str, frac: float):
        if frac < 0:
            self.bar.setMaximum(0)  # busy indicator
        else:
            self.bar.setMaximum(1000)
            self.bar.setValue(int(frac * 1000))
        self.info.setText(status)

    def _finish(self, ok: bool, msg: str, name: str):
        self.go_btn.setEnabled(True)
        self.bar.setVisible(False)
        if not ok:
            self.info.setText(f"⚠ {msg}")
            return
        if models.can_use_tools(self.host, name) is False:
            QMessageBox.information(self, "Chat only", f"{name} can't call tools, so the agent's plugins won't work "
                                    "with it. It can still chat. Switch back any time.")
        self.chosen.emit(name)
        self.accept()


def open_terminal(args: list[str]) -> bool:
    """Run `local-agent <args>` in a new terminal window, so the owner can answer its questions."""
    exe = venv_bin("local-agent") or "local-agent"
    if IS_WINDOWS:
        cmd = f"& '{exe}' {' '.join(args)}; Write-Host ''; Read-Host 'Done. Press Enter to close'"
        subprocess.Popen(["powershell", "-NoExit", "-Command", cmd], cwd=str(Path.home()),
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
        return True
    line = f"'{exe}' {' '.join(args)}; echo; read -p 'Done. Press Enter to close.' _"
    for term, pre in (("x-terminal-emulator", ["-e"]), ("gnome-terminal", ["--"]), ("konsole", ["-e"]),
                      ("xfce4-terminal", ["-x"]), ("mate-terminal", ["-x"]), ("tilix", ["-e"]), ("xterm", ["-e"])):
        if shutil.which(term):
            subprocess.Popen([term, *pre, "bash", "-c", line], start_new_session=True, cwd=str(Path.home()))
            return True
    return False


class PluginsDialog(QDialog):
    """Every optional feature with its status, and a button that runs its setup in a terminal."""

    def __init__(self, parent):
        super().__init__(parent)
        from .. import setup
        self.setup = setup
        self.setWindowTitle("Plugins & features")
        self.resize(820, 470)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Always on: chat, files, shell, web search and memory. The features below are optional. "
                             "<b>Set up</b> opens a terminal that installs it and asks any questions. Restart the "
                             "app afterwards (Quit, then reopen).", wordWrap=True))
        self.table = QTableWidget(len(setup.FEATURES), 4)
        self.table.setHorizontalHeaderLabels(["Feature", "What it does", "Status", ""])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setWordWrap(True)
        self.refresh()
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setColumnWidth(0, 140)
        self.table.setColumnWidth(1, 410)
        self.table.setColumnWidth(2, 120)
        self.table.setColumnWidth(3, 110)
        self.table.resizeRowsToContents()
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Terminal: <code>local-agent plugins</code> · <code>local-agent setup &lt;name&gt;</code>"))
        row.addStretch()
        row.addWidget(QPushButton("Refresh", clicked=self.refresh))
        row.addWidget(QPushButton("Close", clicked=self.accept))
        lay.addLayout(row)

    def refresh(self):
        for r, f in enumerate(self.setup.FEATURES):
            ready = self.setup.status(f)
            self.table.setItem(r, 0, QTableWidgetItem(f.title))
            self.table.setItem(r, 1, QTableWidgetItem(f"{f.what} Download: {f.size}." + (f" {f.note}" if f.note else "")
                                                   + (f" Licence: {f.license}" if f.license else "")))
            self.table.setItem(r, 2, QTableWidgetItem("✔ ready" if ready else "not set up"))
            btn = QPushButton("Set up again" if ready else "Set up…")
            btn.clicked.connect(lambda _=False, n=f.name: self._run(n))
            self.table.setCellWidget(r, 3, btn)
        self.table.resizeRowsToContents()

    def _run(self, name: str):
        if not open_terminal(["setup", name]):
            QApplication.clipboard().setText(f"local-agent setup {name}")
            QMessageBox.information(self, "Run in a terminal", "Couldn't open a terminal automatically. The command "
                                    f"was copied: paste it into a terminal.\n\nlocal-agent setup {name}")


class UninstallDialog(QDialog):
    """Remove Local Agent from this computer: shows what goes, lets the owner choose the shared/personal parts,
    then runs `local-agent uninstall` in a terminal (it may need the password, and it closes this app)."""

    def __init__(self, parent):
        super().__init__(parent)
        from .. import uninstall
        self.u = uninstall
        self.setWindowTitle("Uninstall Local Agent")
        self.resize(720, 560)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.steps = uninstall.plan()
        finally:
            QApplication.restoreOverrideCursor()
        lay = QVBoxLayout(self)
        always = [s for s in self.steps if not s.key]
        lay.addWidget(QLabel("<b>Always removed</b> (everything the app made):<br>" + "<br>".join(
            f"✘ {s.title}" + (f" ({uninstall.human(s.size)})" if s.size else "") for s in always), wordWrap=True))
        lay.addWidget(QLabel("<b>Also remove?</b> Ticked items are removed too. Things other programs may use, "
                             "and things you made, start unticked unless Local Agent's installer added them.",
                             wordWrap=True))
        box = QWidget()
        col = QVBoxLayout(box)
        self.checks: dict[str, QCheckBox] = {}
        for s in (s for s in self.steps if s.key):
            cb = QCheckBox(s.title + (f"  ({uninstall.human(s.size)})" if s.size else ""))
            cb.setChecked(s.default)
            cb.setToolTip(s.detail)
            col.addWidget(cb)
            if s.note or s.detail:
                note = QLabel((s.note + " " if s.note else "") + f"<span style='color:gray'>{s.detail[:300]}</span>",
                              wordWrap=True)
                note.setContentsMargins(24, 0, 0, 6)
                col.addWidget(note)
            self.checks[s.key] = cb
        col.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(box)
        lay.addWidget(scroll, 1)
        lay.addWidget(QLabel("A terminal window opens to finish (it may ask for your password) and this app closes. "
                             "Terminal: <code>local-agent uninstall</code>", wordWrap=True))
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(QPushButton("Cancel", clicked=self.reject))
        go = QPushButton("Uninstall…", clicked=self.start)
        go.setStyleSheet("QPushButton { background: #c62828; color: white; padding: 4px 14px; }")
        row.addWidget(go)
        lay.addLayout(row)

    def args(self) -> list[str]:
        remove = [k for k, cb in self.checks.items() if cb.isChecked()]
        keep = [k for k, cb in self.checks.items() if not cb.isChecked()]
        out = ["uninstall", "--yes"]
        if remove:
            out += ["--remove", ",".join(remove)]
        if keep:
            out += ["--keep", ",".join(keep)]
        return out

    def start(self):
        if QMessageBox.warning(self, "Uninstall Local Agent", "Remove Local Agent from this computer? This can't be "
                               "undone.", QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        args = self.args()
        if not open_terminal(args):
            QApplication.clipboard().setText("local-agent " + " ".join(args))
            QMessageBox.information(self, "Uninstall Local Agent", "Couldn't open a terminal. The command was "
                                    "copied: paste it into a terminal and press Enter.")
        self.accept()


class PhoneDialog(QDialog):
    """Phone access: switch it on/off, pair a phone with a QR code, see and remove paired phones."""

    def __init__(self, parent):
        super().__init__(parent)
        from PySide6.QtWidgets import QCheckBox as _QCheckBox
        self.win = parent
        self.service = parent.phone
        self.setWindowTitle("Phone access")
        self.resize(640, 640)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Use the agent from your Android phone, from anywhere: chat, hands-free voice, a live "
                             "camera view, photos and files, approvals and notifications. Your PC keeps doing the "
                             "work, so it has to be on.", wordWrap=True))
        self.toggle = _QCheckBox("Phone access on (the PC stays awake while it's on; the screen can still lock)")
        self.toggle.setChecked(self.service.running)
        self.toggle.toggled.connect(self._toggle)
        lay.addWidget(self.toggle)
        self.state = QLabel(wordWrap=True)
        self.state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.state)
        self.setup_btn = QPushButton("Set up phone access…", clicked=lambda: self._terminal(["setup", "phone"]))
        lay.addWidget(self.setup_btn)
        self.qr = QLabel(alignment=Qt.AlignCenter)
        lay.addWidget(self.qr)
        self.link = QLabel(wordWrap=True, alignment=Qt.AlignCenter)
        self.link.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.link)
        row = QHBoxLayout()
        row.addStretch()
        self.new_btn = QPushButton("New QR code", clicked=self.refresh)
        row.addWidget(self.new_btn)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(QLabel("<b>On the phone</b>: 1. Install <b>Tailscale</b> from the Play Store and sign in with "
                             "the same account as this PC. 2. Scan the code above with the camera. 3. In Chrome: "
                             "⋮ → <b>Add to Home screen</b>, then ⋮ → Notifications in the app.", wordWrap=True))
        lay.addWidget(QLabel("<b>Paired phones</b>"))
        self.devices = QListWidget()
        self.devices.setMaximumHeight(110)
        lay.addWidget(self.devices)
        row = QHBoxLayout()
        row.addWidget(QPushButton("Remove selected phone", clicked=self._remove))
        row.addStretch()
        row.addWidget(QPushButton("Close", clicked=self.accept))
        lay.addLayout(row)
        self.refresh()

    def _terminal(self, args):
        if not open_terminal(args):
            QApplication.clipboard().setText("local-agent " + " ".join(args))
            QMessageBox.information(self, "Phone access", "Couldn't open a terminal. The command was copied: "
                                    "paste it into a terminal.")

    def _toggle(self, on: bool):
        from ..config import save_setting
        save_setting("phone", "enabled", on)
        self.win.agent.config.set("phone.enabled", on)
        if on:
            self.service.start()
        else:
            self.service.stop()
        self.refresh()

    def refresh(self):
        from .. import setup
        from ..remote import devices
        ready = setup._phone_ok()
        self.setup_btn.setVisible(not ready)
        problem = self.service.problem() if self.service.running else ""
        url = self.service.url() if ready else ""
        if not ready:
            self.state.setText("Not set up yet: <b>Set up phone access…</b> installs Tailscale (a free private network "
                               "between your devices) and what the phone app needs. Terminal: "
                               "<code>local-agent setup phone</code>")
        elif not self.service.running:
            self.state.setText("Phone access is off. Tick the box above to let your phones in.")
        else:
            self.state.setText(f"⚠ {problem}" if problem else f"✔ Your phones can reach the agent at <b>{url}</b>")
        show_qr = ready and self.service.running and not problem
        self.qr.setVisible(show_qr)
        self.link.setVisible(show_qr)
        self.new_btn.setVisible(show_qr)
        if show_qr:
            from PySide6.QtGui import QPixmap
            from ..remote.service import qr_png
            link = self.service.pair_link()
            pix = QPixmap()
            pix.loadFromData(qr_png(link))
            self.qr.setPixmap(pix.scaled(260, 260, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.link.setText(f"<small>Pairing code, works once within 10 minutes:<br>{link}</small>")
        self.devices.clear()
        import time as _time
        for d in devices.listing():
            item = QListWidgetItem(f"{d['name']}  ·  last seen {_time.strftime('%d %b %H:%M', _time.localtime(d['last_seen']))}"
                                   + ("  ·  🔔 notifications" if d["push"] else ""))
            item.setData(Qt.UserRole, d["id"])
            self.devices.addItem(item)

    def _remove(self):
        from ..remote import devices
        item = self.devices.currentItem()
        if item and QMessageBox.question(self, "Phone access", f"Remove {item.text().split('  ·')[0]}? It will need a "
                                         "new QR code to connect again.") == QMessageBox.Yes:
            devices.remove(item.data(Qt.UserRole))
            self.refresh()
