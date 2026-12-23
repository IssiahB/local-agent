"""The phone app's web server: the app itself (agent/remote/web) and its API.

It listens on 127.0.0.1 only. Phones reach it through `tailscale serve`, which adds HTTPS and only lets your own
devices in. Every /api/ call except pairing needs a paired phone's key (a secure, HttpOnly cookie).
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import devices, push
from .hub import Hub

log = logging.getLogger(__name__)
MAX_BODY = 40 * 1024 * 1024
UPLOAD_DIR = Path.home() / "Downloads" / "from-phone"
STATIC = {"/": "index.html", "/index.html": "index.html", "/pair": "index.html", "/app.js": "app.js",
          "/style.css": "style.css", "/sw.js": "sw.js", "/worklet.js": "worklet.js",
          "/manifest.webmanifest": "manifest.webmanifest", "/icon-192.png": "icon-192.png",
          "/icon-512.png": "icon-512.png"}
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css",
         ".webmanifest": "application/manifest+json", ".png": "image/png", ".jpg": "image/jpeg",
         ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".mp4": "video/mp4",
         ".webm": "video/webm", ".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8"}
CSP = ("default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
       "connect-src 'self'; worker-src 'self'; frame-ancestors 'none'")


def _web(name: str) -> bytes:
    return resources.files("agent.remote").joinpath("web", name).read_bytes()


def _safe_name(name: str) -> str:
    name = re.sub(r"[^\w.\- ]+", "_", Path(name or "file").name).strip(" .") or "file"
    return name[:80]


def save_upload(name: str, data: bytes) -> Path:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    p = UPLOAD_DIR / f"{datetime.now():%Y-%m-%d_%H%M%S}_{_safe_name(name)}"
    p.write_bytes(data)
    return p


def wav_to_audio(data: bytes):
    """16-bit PCM WAV (what the phone app sends) -> float32 numpy array at 16 kHz."""
    import wave

    import numpy as np
    with wave.open(io.BytesIO(data)) as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("expected 16-bit audio")
    a = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    if rate != 16000:
        n = int(len(a) * 16000 / rate)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype("float32")
    return a


class _Fails:
    """Too many wrong pairing codes in a short time: stop accepting codes for a while."""

    def __init__(self):
        self.times: list[float] = []

    def blocked(self) -> bool:
        now = time.time()
        self.times = [t for t in self.times if now - t < 600]
        return len(self.times) >= 20

    def add(self) -> None:
        self.times.append(time.time())


class PhoneServer:
    def __init__(self, hub: Hub, port: int = 8765, host: str = "127.0.0.1"):
        self.hub, self.port, self.host = hub, port, host
        self.httpd: ThreadingHTTPServer | None = None
        self.fails = _Fails()
        self.transcribe = self._transcribe

    def _transcribe(self, audio) -> str:
        from ..voice import Transcriber
        return Transcriber(self.hub.agent.config.get("voice.stt_model", "base.en")).transcribe(audio)

    def start(self) -> None:
        server = self

        class Handler(_Handler):
            srv = server
        self.httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="phone-server").start()

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


class _Handler(BaseHTTPRequestHandler):
    srv: PhoneServer
    server_version = "LocalAgent"
    sys_version = ""

    def log_message(self, fmt, *args):
        log.debug("phone: " + fmt, *args)

    # ---------------------------------------------------------------- helpers
    def _headers(self, code: int, ctype: str, length: int | None = None, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, obj, code: int = 200, extra: dict | None = None) -> None:
        body = json.dumps(obj).encode()
        self._headers(code, "application/json", len(body), extra)
        self.wfile.write(body)

    def _error(self, msg: str, code: int = 400) -> None:
        self._json({"error": msg}, code)

    def _cookie(self) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == devices.COOKIE:
                return v
        return ""

    def _device(self) -> str | None:
        dev = devices.check(self._cookie())
        if dev:
            devices.touch(dev)
        return dev

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("That's too big (40 MB at most).")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw or b"{}")

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or ""
        return urlparse(origin).netloc == host

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        path = urlparse(self.path).path
        if path in STATIC:
            name = STATIC[path]
            body = _web(name)
            extra = {"Service-Worker-Allowed": "/"} if name == "sw.js" else None
            self._headers(200, TYPES[Path(name).suffix], len(body), extra)
            self.wfile.write(body)
            return
        if not path.startswith("/api/"):
            self._error("Not found", 404)
            return
        dev = self._device()
        if not dev:
            self._error("not paired", 401)
            return
        hub = self.srv.hub
        if path == "/api/state":
            self._json({**hub.snapshot(), "device": dev, "push_ready": push.available()})
        elif path == "/api/events":
            self._events()
        elif path == "/api/push/key":
            self._json({"key": push.public_key()} if push.available() else {"error": "no push on the PC"})
        elif path.startswith("/api/file/"):
            fid = path.split("/")[3] if len(path.split("/")) > 3 else ""
            p = hub.file(fid)
            if not p:
                self._error("That file isn't available any more.", 404)
                return
            data = p.read_bytes()
            self._headers(200, TYPES.get(p.suffix.lower(), "application/octet-stream"), len(data),
                          {"Content-Disposition": f'inline; filename="{_safe_name(p.name)}"'})
            self.wfile.write(data)
        else:
            self._error("Not found", 404)

    def _events(self) -> None:
        hub = self.srv.hub
        q = hub.subscribe()
        self._headers(200, "text/event-stream", extra={"X-Accel-Buffering": "no", "Connection": "keep-alive"})
        try:
            while True:
                try:
                    ev = q.get(timeout=15)
                    self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
                except Exception:  # noqa: BLE001 - queue.Empty: keep the connection alive through proxies
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            hub.unsubscribe(q)

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        path = urlparse(self.path).path
        if not self._same_origin():
            self._error("wrong origin", 403)
            return
        try:
            body = self._body()
        except (ValueError, json.JSONDecodeError) as e:
            self._error(str(e) if isinstance(e, ValueError) else "bad request")
            return
        if path == "/api/pair":
            self._pair(body)
            return
        dev = self._device()
        if not dev:
            self._error("not paired", 401)
            return
        hub = self.srv.hub
        try:
            if path == "/api/send":
                self._send(body)
            elif path == "/api/voice":
                self._voice(body)
            elif path == "/api/approve":
                ok = hub.answer(str(body.get("id", "")), str(body.get("answer", "no")))
                self._json({"ok": ok})
            elif path == "/api/stop":
                hub.stop()
                self._json({"ok": True})
            elif path == "/api/new":
                err = hub.new_chat()
                self._json({"error": err} if err else {"ok": True}, 409 if err else 200)
            elif path == "/api/auto":
                from ..core import MAX_AUTO_MINUTES
                try:
                    minutes = float(body["minutes"]) if "minutes" in body else None
                except (TypeError, ValueError):
                    minutes = 0
                if minutes is not None and not 0 < minutes <= MAX_AUTO_MINUTES:
                    self._error(f"Choose between 1 and {MAX_AUTO_MINUTES} minutes.")
                    return
                err = hub.start_auto(minutes)
                self._json({"error": err} if err else {"ok": True}, 409 if err else 200)
            elif path == "/api/presence":
                if body.get("visible"):
                    hub.presence[dev] = time.time()
                else:
                    hub.presence.pop(dev, None)
                self._json({"ok": True})
            elif path == "/api/push/subscribe":
                devices.set_push(dev, body.get("subscription") or None)
                self._json({"ok": True})
            elif path == "/api/unpair":
                devices.remove(dev)
                self._json({"ok": True}, extra={"Set-Cookie": f"{devices.COOKIE}=; Max-Age=0; Path=/"})
            else:
                self._error("Not found", 404)
        except Exception as e:  # noqa: BLE001 - tell the phone, keep the server up
            log.exception("phone request failed")
            self._error(f"{type(e).__name__}: {e}", 500)

    def _pair(self, body: dict) -> None:
        fails = self.srv.fails
        if fails.blocked():
            self._error("Too many wrong codes. Wait 10 minutes and scan a new QR code.", 429)
            return
        key = devices.pair(str(body.get("code", "")), str(body.get("name", "Phone")))
        if not key:
            fails.add()
            self._error("That pairing code is wrong or expired. Show a new QR code on the PC.", 403)
            return
        cookie = f"{devices.COOKIE}={key}; Max-Age=34560000; Path=/; HttpOnly; Secure; SameSite=Lax"
        self._json({"ok": True}, extra={"Set-Cookie": cookie})

    def _attachments(self, body: dict) -> tuple[list[dict], list[str], list[str]]:
        """Save files sent from the phone. Returns (items for the chat, paths, base64 pictures)."""
        items, paths, pics = [], [], []
        for f in body.get("files") or []:
            data = base64.b64decode(f.get("data", ""))
            p = save_upload(f.get("name", "file"), data)
            is_pic = p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif")
            items.append({"name": p.name, "url": self.srv.hub.register_file(p), "image": is_pic})
            paths.append(str(p))
        return items, paths, pics

    def _send(self, body: dict) -> None:
        text = str(body.get("text", "")).strip()
        items, paths, _ = self._attachments(body)
        if not text and not paths:
            self._error("Nothing to send.")
            return
        prompt = text
        if paths:
            prompt += ("\n\n" if text else "") + "[I sent this from my phone: " + ", ".join(paths) + \
                      ". Pictures: use look_at_image to see them.]"
        err = self.srv.hub.submit(prompt, spoken=bool(body.get("spoken")), files=items,
                                  display=text or "(sent " + ", ".join(i["name"] for i in items) + ")")
        self._json({"error": err} if err else {"ok": True}, 409 if err else 200)

    def _voice(self, body: dict) -> None:
        try:
            audio = wav_to_audio(base64.b64decode(body.get("audio", "")))
        except ImportError:
            self._error("Voice isn't set up on the PC. Run there: local-agent setup voice", 503)
            return
        except Exception as e:  # noqa: BLE001
            self._error(f"Couldn't read the recording: {e}")
            return
        try:
            text = self.srv.transcribe(audio)
        except ImportError:
            self._error("Voice isn't set up on the PC. Run there: local-agent setup voice", 503)
            return
        if not text or body.get("only_text"):   # only_text: answering a permission request by voice
            self._json({"text": text})
            return
        live = bool(body.get("live"))
        image = body.get("image") or ""
        err = self.srv.hub.submit(text, [image] if (live and image) else None, live=live and bool(image),
                                  spoken=True)
        self._json({"text": text, "error": err} if err else {"text": text}, 409 if err else 200)
