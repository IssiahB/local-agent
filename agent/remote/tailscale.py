"""Tailscale: a free, private network between your own devices, so the phone can reach the PC from anywhere
without opening ports on your router. `tailscale serve` also gives the PC an HTTPS address
(https://your-pc.your-tailnet.ts.net), which phones need for the microphone, camera, notifications and
"Install app". Only devices signed in to your Tailscale account can reach it.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from ..system import IS_WINDOWS, no_window


def exe() -> str:
    found = shutil.which("tailscale")
    if found:
        return found
    if IS_WINDOWS:
        p = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
        if p.exists():
            return str(p)
    return ""


def _run(*args: str, timeout: int = 20) -> subprocess.CompletedProcess | None:
    if not exe():
        return None
    try:
        return subprocess.run([exe(), *args], capture_output=True, text=True, timeout=timeout, **no_window())
    except (OSError, subprocess.SubprocessError):
        return None


def status() -> dict:
    r = _run("status", "--json")
    try:
        return json.loads(r.stdout) if r and r.stdout else {}
    except ValueError:
        return {}


def running() -> bool:
    return status().get("BackendState") == "Running"


def dns_name() -> str:
    return str((status().get("Self") or {}).get("DNSName") or "").rstrip(".")


def url() -> str:
    name = dns_name()
    return f"https://{name}" if name else ""


def serving(port: int) -> bool:
    """Is `tailscale serve` passing HTTPS on to the agent's port?"""
    r = _run("serve", "status", "--json")
    return bool(r and f"127.0.0.1:{port}" in (r.stdout or "")) or bool(r and f"localhost:{port}" in (r.stdout or ""))


def serve_on(port: int) -> tuple[bool, str]:
    """Start passing https://<this pc>/ to the agent. Returns (ok, message)."""
    r = _run("serve", "--bg", "--https=443", f"http://127.0.0.1:{port}", timeout=30)
    if r is None:
        return False, "Tailscale isn't installed (local-agent setup phone)."
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        return False, out or "tailscale serve failed"
    return True, out


def serve_off() -> None:
    _run("serve", "--https=443", "off")


def problem() -> str:
    """Why phones can't reach the PC yet, in plain words ("" if all is well)."""
    if not exe():
        return "Tailscale isn't installed on this PC. Run: local-agent setup phone"
    st = status()
    if st.get("BackendState") != "Running":
        return "Tailscale isn't connected on this PC. Run: local-agent setup phone"
    return ""
