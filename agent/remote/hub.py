"""One conversation, shared by the PC window and any paired phones.

The agent's events go to every screen; a request from any screen runs on the same agent; a permission request is
shown everywhere and the first answer wins. Phones get a simple transcript (items) that they keep up to date
from the same events, so a phone that connects later sees the whole conversation.
"""
from __future__ import annotations

import hashlib
import json
import queue
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

LIVE_NOTE = ("[Live camera: the picture is what my phone's camera sees right now. I'm talking to you hands-free "
             "while I do something, so answer briefly and practically, about what you can see.]\n")


def _short(v: Any, n: int = 160) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    s = " ".join(s.split())
    return s[:n] + ("…" if len(s) > n else "")


class Hub:
    def __init__(self, agent):
        self.agent = agent
        self.lock = threading.RLock()
        self.clients: list[queue.Queue] = []
        self.items: list[dict] = []
        self.busy = False
        self.status = ""
        self.pending: dict | None = None
        self._answer = "no"
        self._answered = threading.Event()
        self.files: dict[str, Path] = {}
        self.presence: dict[str, float] = {}      # device id -> last time its screen showed the app
        self.runner: Callable[[dict], bool] | None = None   # starts a job on the app's worker; False if it couldn't
        self.local_ask: Callable[[dict], None] | None = None    # PC window: show the permission box (non-blocking)
        self.local_close: Callable[[str], None] | None = None   # PC window: close it (answered elsewhere)
        self.gui_active: Callable[[], bool] = lambda: False
        self.push: Callable[[dict], None] | None = None
        self._next_files: list[dict] = []
        self._origin = "pc"

    # ------------------------------------------------------------------ clients
    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=5000)
        with self.lock:
            self.clients.append(q)
            q.put(self.snapshot())
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)

    def snapshot(self) -> dict:
        conf = self.agent.config
        return {"t": "snapshot", "items": list(self.items), "busy": self.busy, "status": self.status,
                "pending": self.pending, "name": conf.get("agent.name", "Atlas"), "model": conf.get("llm.model"),
                "vision_model": conf.get("llm.vision_model", ""), "speak": bool(conf.get("voice.speak_replies"))}

    def _send(self, ev: dict) -> None:
        with self.lock:
            for q in list(self.clients):
                try:
                    q.put_nowait(ev)
                except queue.Full:   # a client that stopped reading: drop it, it reconnects with a snapshot
                    self.clients.remove(q)

    def someone_looking(self) -> bool:
        now = time.time()
        try:
            gui = bool(self.gui_active())
        except Exception:  # noqa: BLE001
            gui = False
        return gui or any(now - t < 45 for t in self.presence.values())

    def _notify(self, msg: dict) -> None:
        if self.push and not self.someone_looking():
            threading.Thread(target=self.push, args=(msg,), daemon=True).start()

    # ------------------------------------------------------------------ files phones may open
    def register_file(self, path: str | Path) -> str:
        p = Path(path).expanduser()
        fid = hashlib.sha256(str(p).encode()).hexdigest()[:20]
        with self.lock:
            self.files[fid] = p
        return f"/api/file/{fid}/{quote(p.name)}"

    def file(self, fid: str) -> Path | None:
        p = self.files.get(fid)
        return p if p and p.is_file() else None

    # ------------------------------------------------------------------ agent events (worker thread)
    def on_event(self, kind: str, data: Any) -> None:
        with self.lock:
            ev: dict | None = None
            if kind == "user":
                item = {"k": "user", "text": data.get("text", ""), "from": self._origin,
                        "files": self._next_files, "live": data.get("images", 0) > 0 and self._origin == "live"}
                self._next_files = []
                self.items.append(item)
                ev = {"t": "item", "item": item}
            elif kind == "token":
                if not self.items or self.items[-1]["k"] != "assistant":
                    self.items.append({"k": "assistant", "text": ""})
                self.items[-1]["text"] += data
                ev = {"t": "token", "text": data}
            elif kind == "thinking":
                ev = {"t": "thinking", "text": data}
            elif kind == "tool_start":
                item = {"k": "tool", "name": data["name"], "args": _short(data.get("args", {})), "result": ""}
                self.items.append(item)
                ev = {"t": "item", "item": item}
            elif kind == "tool_end":
                for it in reversed(self.items):
                    if it["k"] == "tool":
                        it["result"] = _short(data.get("result", ""), 300)
                        break
                ev = {"t": "tool_end", "result": _short(data.get("result", ""), 300)}
            elif kind == "image":
                item = {"k": "image", "url": self.register_file(data), "name": Path(str(data)).name}
                self.items.append(item)
                ev = {"t": "item", "item": item}
            elif kind == "video":
                item = {"k": "video", "url": self.register_file(data["video"]), "name": Path(data["video"]).name,
                        "poster": self.register_file(data["preview"]) if data.get("preview") else ""}
                self.items.append(item)
                ev = {"t": "item", "item": item}
            elif kind == "status":
                self.status = str(data)
                ev = {"t": "status", "text": self.status}
            elif kind == "error":
                item = {"k": "error", "text": str(data)}
                self.items.append(item)
                ev = {"t": "item", "item": item}
            elif kind == "done":
                text = str(data or "")
                if text and not any(it["k"] == "assistant" and it["text"].strip() for it in self._current_turn()):
                    self.items.append({"k": "assistant", "text": text})
                ev = {"t": "done", "text": text}
                if not self.agent._in_auto:
                    self._notify({"title": f"{self.agent.config.get('agent.name', 'Atlas')} finished",
                                  "body": _short(text, 180) or "Done.", "tag": "done", "type": "done"})
            elif kind in ("auto_start", "auto_idle", "auto_done"):
                text = f"Running on its own · {data['label']}" if kind == "auto_start" else data["text"]
                item = {"k": "note", "text": text}
                self.items.append(item)
                ev = {"t": "item", "item": item}
                if kind == "auto_done":
                    self._notify({"title": f"{self.agent.config.get('agent.name', 'Atlas')} finished running on its own",
                                  "body": "See what it did.", "tag": "done", "type": "done"})
            elif kind == "reset":
                self.items.clear()
                ev = {"t": "reset"}
            if ev:
                self._send(ev)

    def _current_turn(self) -> list[dict]:
        for i in range(len(self.items) - 1, -1, -1):
            if self.items[i]["k"] == "user":
                return self.items[i + 1:]
        return self.items

    def set_busy(self, on: bool) -> None:
        with self.lock:
            self.busy = on
            if not on:
                self.status = ""
                self._origin = "pc"
            self._send({"t": "busy", "on": on})

    # ------------------------------------------------------------------ permission requests
    def approve(self, tool: str, args: dict, reason: str) -> str:
        """Called on the agent's thread: ask every screen, wait for the first answer."""
        req = {"id": secrets.token_hex(6), "tool": tool, "args": json.dumps(args, indent=1, ensure_ascii=False)[:1500],
               "reason": reason, "always": not reason.startswith("⚠") and tool != "ask_claude"}
        with self.lock:
            self.pending = req
            self._answer = "no"
            self._answered.clear()
            self._send({"t": "approval", "req": req})
            if self.agent._stop.is_set():   # stopped, or out of time, just as it asked
                self._answered.set()
        if self.local_ask:
            self.local_ask(req)
        self._notify({"title": f"Allow {tool}?", "body": _short(reason or args, 180), "tag": "approval",
                      "type": "approval", "id": req["id"], "always": req["always"]})
        self._answered.wait()
        with self.lock:
            answer, self.pending = self._answer, None
            self._send({"t": "approval_done", "id": req["id"], "answer": answer})
        if self.local_close:
            self.local_close(req["id"])
        return answer

    def answer(self, req_id: str, answer: str) -> bool:
        with self.lock:
            if not self.pending or self.pending["id"] != req_id or self._answered.is_set():
                return False
            if answer == "always" and not self.pending["always"]:
                answer = "yes"
            self._answer = answer if answer in ("yes", "always") else "no"
            self._answered.set()
            return True

    # ------------------------------------------------------------------ requests from phones
    def submit(self, text: str, images: list[str] | None = None, *, live: bool = False, spoken: bool = False,
               files: list[dict] | None = None, display: str | None = None) -> str:
        """Start a request. Returns "" if it started, else why not."""
        with self.lock:
            if self.busy:
                return "The agent is busy with something else. Wait, or press Stop."
            if not self.runner:
                return "The agent isn't running."
            job = {"kind": "run", "text": text, "images": images or None, "spoken": spoken,
                   "display": display if display is not None else text}
            if live:
                vision = self.agent.config.get("llm.vision_model", "")
                if not vision:
                    return "No vision model is set up on the PC (local-agent setup vision)."
                job.update(text=LIVE_NOTE + text, model=vision, think=False)
            self.busy = True
            self._origin = "live" if live else "phone"
            self._next_files = files or []
        if not self.runner(job):
            self.set_busy(False)
            return "The agent couldn't start that request."
        return ""

    def start_auto(self, minutes: float | None = None) -> str:
        with self.lock:
            if self.busy:
                return "The agent is busy."
            self.set_busy(True)   # tells the phones too, so they show Stop
        if not (self.runner and self.runner({"kind": "auto", "minutes": minutes})):
            self.set_busy(False)
            return "The agent couldn't start running on its own."
        return ""

    def new_chat(self) -> str:
        if self.busy:
            return "Stop the current task first."
        return "" if self.runner and self.runner({"kind": "new"}) else "Couldn't start a new chat."

    def stop(self) -> None:
        self.agent.stop()
        self.cancel_approval()

    def cancel_approval(self) -> None:
        """Answer a waiting permission request with no (stopped, or out of time)."""
        pending = self.pending
        if pending:
            self.answer(pending["id"], "no")


class HubHooks:
    """Agent hooks that feed the hub (and, in the app, the window's own hooks)."""

    def __init__(self, hub: Hub, inner=None):
        self.hub, self.inner = hub, inner

    def on_event(self, kind, data):
        self.hub.on_event(kind, data)
        if self.inner is not None:
            self.inner.on_event(kind, data)

    def approve(self, tool, args, reason):
        return self.hub.approve(tool, args, reason)

    def cancel_approval(self):
        self.hub.cancel_approval()


class ThreadRunner:
    """Runs jobs on a background thread: used by `local-agent serve` (no window)."""

    def __init__(self, hub: Hub):
        self.hub = hub

    def __call__(self, job: dict) -> bool:
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return True

    def _run(self, job: dict) -> None:
        agent = self.hub.agent
        try:
            if job["kind"] == "run":
                agent.run(job["text"], job.get("images"), display=job.get("display"), model=job.get("model"),
                          spoken=job.get("spoken", False), think=job.get("think"))
            elif job["kind"] == "auto":
                agent.autonomous(job.get("minutes"))
            elif job["kind"] == "new":
                agent.reset()
                return
        except Exception as e:  # noqa: BLE001 - never kill the server
            agent.hooks.on_event("error", f"{type(e).__name__}: {e}")
        finally:
            if job["kind"] != "new":
                self.hub.set_busy(False)
