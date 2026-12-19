"""Paired phones. A QR code from the PC carries a one-time pairing code (valid 10 minutes); the phone trades it for
its own secret key, kept in a secure cookie. Only a hash of each key is stored here, and any phone can be removed.

Kept in a file so the app, `local-agent serve` and `local-agent phone pair` (a separate process) all agree.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

from .. import config as cfg

CODE_TTL = 600            # seconds a pairing code works
COOKIE = "la_key"
_lock = threading.Lock()


def phone_dir() -> Path:
    return cfg.DATA_DIR / "phone"


def _file() -> Path:
    return phone_dir() / "devices.json"


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _load() -> dict:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("devices", {})
    d.setdefault("codes", {})
    return d


def _save(d: dict) -> None:
    phone_dir().mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    tmp.replace(_file())


def new_code() -> str:
    """A one-time pairing code for the QR link."""
    code = secrets.token_urlsafe(24)
    with _lock:
        d = _load()
        now = time.time()
        d["codes"] = {h: exp for h, exp in d["codes"].items() if exp > now}
        d["codes"][_hash(code)] = now + CODE_TTL
        _save(d)
    return code


def pair(code: str, name: str) -> str | None:
    """Trade a pairing code for a device key ("id.secret"), or None if the code is wrong or expired."""
    with _lock:
        d = _load()
        h = _hash(code or "")
        if d["codes"].get(h, 0) < time.time():
            return None
        del d["codes"][h]
        dev_id, secret = secrets.token_hex(4), secrets.token_urlsafe(32)
        d["devices"][dev_id] = {"name": (name or "Phone")[:60], "key": _hash(secret), "created": time.time(),
                                "last_seen": time.time(), "push": None}
        _save(d)
    return f"{dev_id}.{secret}"


def check(key: str | None) -> str | None:
    """The device id for a cookie value, or None."""
    if not key or "." not in key:
        return None
    dev_id, secret = key.split(".", 1)
    dev = _load()["devices"].get(dev_id)
    if dev and hmac.compare_digest(dev["key"], _hash(secret)):
        return dev_id
    return None


def touch(dev_id: str) -> None:
    with _lock:
        d = _load()
        if dev_id in d["devices"] and time.time() - d["devices"][dev_id].get("last_seen", 0) > 300:
            d["devices"][dev_id]["last_seen"] = time.time()
            _save(d)


def set_push(dev_id: str, subscription: dict | None) -> None:
    with _lock:
        d = _load()
        if dev_id in d["devices"]:
            d["devices"][dev_id]["push"] = subscription
            _save(d)


def listing() -> list[dict]:
    return [{"id": k, "name": v["name"], "created": v["created"], "last_seen": v.get("last_seen", 0),
             "push": bool(v.get("push"))} for k, v in _load()["devices"].items()]


def subscriptions() -> dict[str, dict]:
    return {k: v["push"] for k, v in _load()["devices"].items() if v.get("push")}


def remove(dev_id_or_name: str) -> bool:
    with _lock:
        d = _load()
        hit = [k for k, v in d["devices"].items() if dev_id_or_name in (k, v["name"])]
        for k in hit:
            del d["devices"][k]
        if hit:
            _save(d)
    return bool(hit)
