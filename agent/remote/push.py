"""Notifications on the phone while the app is closed, through Chrome's push service.

Messages are end-to-end encrypted (Web Push, RFC 8291): the push service passes them on but can't read them.
Needs the `pywebpush` package (`local-agent setup phone` installs it); without it there are no notifications.
"""
from __future__ import annotations

import base64
import json
import logging

from . import devices

log = logging.getLogger(__name__)
CONTACT = "https://github.com/IssiahB/local-agent"   # push services want a contact for the sender


def available() -> bool:
    try:
        import pywebpush  # noqa: F401
        return True
    except ImportError:
        return False


def _key_file():
    return devices.phone_dir() / "vapid.pem"


def _vapid():
    from py_vapid import Vapid
    f = _key_file()
    if f.exists():
        return Vapid.from_file(str(f))
    v = Vapid()
    v.generate_keys()
    devices.phone_dir().mkdir(parents=True, exist_ok=True)
    v.save_key(str(f))
    return v


def public_key() -> str:
    """The key phones subscribe with (base64url, uncompressed EC point)."""
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    raw = _vapid().public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def send(msg: dict) -> int:
    """Send to every phone that allowed notifications. Returns how many got it."""
    if not available():
        return 0
    from pywebpush import WebPushException, webpush
    sent = 0
    key = str(_key_file()) if _key_file().exists() else None
    if key is None:
        _vapid()
        key = str(_key_file())
    for dev_id, sub in devices.subscriptions().items():
        try:
            webpush(sub, json.dumps(msg), vapid_private_key=key, vapid_claims={"sub": CONTACT}, ttl=300,
                    timeout=10)
            sent += 1
        except WebPushException as e:
            status = getattr(e.response, "status_code", 0)
            if status in (404, 410):      # the phone unsubscribed or reinstalled the app
                devices.set_push(dev_id, None)
            log.warning("push to %s failed: %s", dev_id, e)
        except Exception as e:  # noqa: BLE001 - a notification must never break the agent
            log.warning("push to %s failed: %s", dev_id, e)
    return sent
