"""Keep the PC from going to sleep while phone access is on (the screen can still turn off and lock)."""
from __future__ import annotations

import shutil
import subprocess
import threading

from ..system import IS_LINUX, IS_WINDOWS


class KeepAwake:
    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return bool((self._proc and self._proc.poll() is None) or (self._thread and self._thread.is_alive()))

    def start(self) -> bool:
        if self.active:
            return True
        if IS_LINUX and shutil.which("systemd-inhibit"):
            # Blocks suspend through logind, which desktop power settings (Cinnamon, GNOME, KDE…) go through.
            self._proc = subprocess.Popen(
                ["systemd-inhibit", "--what=sleep", "--who=Local Agent", "--why=Phone access is on",
                 "--mode=block", "sleep", "infinity"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if IS_WINDOWS:
            self._stop.clear()
            self._thread = threading.Thread(target=self._windows, daemon=True)
            self._thread.start()
            return True
        return False

    def _windows(self) -> None:
        import ctypes
        es_continuous, es_system_required = 0x80000000, 0x00000001
        set_state = ctypes.windll.kernel32.SetThreadExecutionState
        while not self._stop.is_set():          # the request belongs to this thread; renew it now and then
            set_state(es_continuous | es_system_required)
            self._stop.wait(60)
        set_state(es_continuous)

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = None
        self._stop.set()
