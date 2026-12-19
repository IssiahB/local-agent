"""Phone access as one switch: the web server, the HTTPS address through Tailscale, notifications, and keeping
the PC awake. Used by the app window, and by `local-agent serve` (no window)."""
from __future__ import annotations

import logging

from . import push, tailscale
from .awake import KeepAwake
from .hub import Hub
from .server import PhoneServer

log = logging.getLogger(__name__)


class PhoneService:
    def __init__(self, hub: Hub):
        self.hub = hub
        self.server: PhoneServer | None = None
        self.awake = KeepAwake()
        self.error = ""

    @property
    def port(self) -> int:
        return int(self.hub.agent.config.get("phone.port", 8765))

    @property
    def running(self) -> bool:
        return self.server is not None

    def start(self) -> bool:
        if self.server:
            return True
        try:
            self.server = PhoneServer(self.hub, self.port)
            self.server.start()
        except OSError as e:
            self.server = None
            self.error = f"Couldn't start phone access on port {self.port}: {e}"
            log.warning(self.error)
            return False
        self.hub.push = push.send if push.available() else None
        if self.hub.agent.config.get("phone.keep_awake", True):
            self.awake.start()
        self.error = ""
        if tailscale.running() and not tailscale.serving(self.port):
            ok, msg = tailscale.serve_on(self.port)
            if not ok:
                self.error = msg
        return True

    def stop(self) -> None:
        if self.server:
            self.server.stop()
        self.server = None
        self.hub.push = None
        self.awake.stop()

    def url(self) -> str:
        return tailscale.url()

    def problem(self) -> str:
        return self.error or tailscale.problem()

    def pair_link(self) -> str:
        from . import devices
        base = self.url() or f"http://127.0.0.1:{self.port}"
        return f"{base}/pair?code={devices.new_code()}"


def qr_png(text: str) -> bytes:
    """A QR code picture (PNG bytes) for the pairing link."""
    import io

    import qrcode
    img = qrcode.make(text, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


def qr_text(text: str) -> str:
    """The QR code as text, for the terminal."""
    import io

    import qrcode
    qr = qrcode.QRCode(border=1)
    qr.add_data(text)
    out = io.StringIO()
    qr.print_ascii(out=out, invert=True)
    return out.getvalue()
