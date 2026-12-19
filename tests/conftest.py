import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeOllama:
    """Scripted stand-in for Ollama's /api/chat. Each queued reply is a dict(content=..., tool_calls=[...])."""

    def __init__(self):
        self.replies, self.requests, self.gets, self.other_posts = [], [], [], []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.gets.append(self.path)
                body = json.dumps({"models": [{"name": "qwen3:8b"}, {"name": "qwen3-vl:8b"}]}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path != "/api/chat":  # e.g. unloading a model: not a chat turn
                    fake.other_posts.append((self.path, req))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                    return
                fake.requests.append(req)
                r = fake.replies.pop(0) if fake.replies else {"content": "ok"}
                self.send_response(200)
                self.end_headers()
                chunks = []
                if r.get("thinking"):
                    chunks.append({"message": {"role": "assistant", "content": "", "thinking": r["thinking"]}})
                for word in (r.get("content") or "").split(" "):
                    chunks.append({"message": {"role": "assistant", "content": word + " "}})
                if r.get("tool_calls"):
                    chunks.append({"message": {"role": "assistant", "content": "", "tool_calls": [
                        {"function": {"name": n, "arguments": a}} for n, a in r["tool_calls"]]}})
                chunks.append({"done": True, "message": {"role": "assistant", "content": ""}})
                for c in chunks:
                    self.wfile.write((json.dumps(c) + "\n").encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake_ollama():
    f = FakeOllama()
    yield f
    f.server.shutdown()


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    from agent import config as cfg
    monkeypatch.setattr(cfg, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(cfg, "CONFIG_FILE", tmp_path / "cfg" / "config.toml")
    monkeypatch.setattr(cfg, "INTRO_FILE", tmp_path / "data" / "INTRODUCTION.md")
    monkeypatch.setattr(cfg, "MEMORY_FILE", tmp_path / "data" / "memory.md")
    monkeypatch.setattr(cfg, "THOUGHTS_FILE", tmp_path / "data" / "thoughts.log")
    return tmp_path


class RecordingHooks:
    def __init__(self, answer="yes"):
        self.events, self.asked, self.answer = [], [], answer

    def on_event(self, kind, data):
        self.events.append((kind, data))

    def approve(self, tool, args, reason):
        self.asked.append((tool, args, reason))
        return self.answer


@pytest.fixture
def make_agent(fake_ollama):
    from agent.config import Config, ensure_user_files
    from agent.core import Agent

    def make(answer="yes", **overrides):
        ensure_user_files()
        conf = Config.load()
        conf.set("llm.host", fake_ollama.url)
        conf.set("plugins.user_dir", "")
        for k, v in overrides.items():
            conf.set(k.replace("__", "."), v)
        hooks = RecordingHooks(answer)
        return Agent(conf, hooks), hooks
    return make
