"""Use Local Agent from your phone.

Your PC keeps doing the work (the model, the plugins); the phone is a remote: chat, hands-free voice, a live
camera view, photos and files, approving the agent's requests, notifications and running on its own.

- hub.py      one shared conversation for the PC window and phones; whoever answers an approval first wins
- server.py   the web app and its API (only on 127.0.0.1; Tailscale makes it reachable, over HTTPS, from your phones)
- devices.py  pairing by QR code: each phone gets its own secret key, and can be removed
- push.py     notifications through Chrome's push service (end-to-end encrypted)
- tailscale.py, awake.py   the private network, and keeping the PC awake while phone access is on
- service.py  starts/stops all of the above (used by the app, and by `local-agent serve` without the window)
"""
