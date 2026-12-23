"""The phone app: pairing, the shared conversation (hub), the web server and API, and the app itself in a browser."""
import base64
import io
import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "agent" / "remote" / "web"


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


# ------------------------------------------------------------------ pairing
def test_pairing_codes_and_device_keys():
    from agent.remote import devices
    code = devices.new_code()
    key = devices.pair(code, "Pixel 8")
    assert key and devices.check(key)
    assert devices.pair(code, "again") is None              # a code works once
    assert devices.check(key.split(".")[0] + ".wrong") is None
    assert devices.check("") is None and devices.check("junk") is None
    stored = (devices.phone_dir() / "devices.json").read_text()
    assert key.split(".")[1] not in stored                   # only a hash of the key is kept
    assert [d["name"] for d in devices.listing()] == ["Pixel 8"]
    assert devices.remove("Pixel 8") and devices.check(key) is None


def test_pairing_code_expires(monkeypatch):
    from agent.remote import devices
    code = devices.new_code()
    real = time.time
    monkeypatch.setattr(devices.time, "time", lambda: real() + devices.CODE_TTL + 1)
    assert devices.pair(code, "late") is None


# ------------------------------------------------------------------ the hub
@pytest.fixture
def hub_agent(make_agent):
    from agent.remote.hub import Hub, HubHooks, ThreadRunner
    agent, _ = make_agent(llm__vision_model="qwen3-vl:8b")
    hub = Hub(agent)
    agent.hooks = HubHooks(hub)
    hub.runner = ThreadRunner(hub)
    return hub, agent


def test_hub_builds_the_transcript_and_runs_phone_requests(hub_agent, fake_ollama, tmp_path):
    hub, agent = hub_agent
    pic = tmp_path / "cat.png"
    pic.write_bytes(b"png")
    q = hub.subscribe()
    assert q.get_nowait()["t"] == "snapshot"
    fake_ollama.replies = [{"content": "Hello from the PC"}]
    assert hub.submit("hi there") == ""
    assert hub.busy and hub.submit("again") != ""            # one request at a time
    assert wait_for(lambda: not hub.busy)
    kinds = [i["k"] for i in hub.items]
    assert kinds == ["user", "assistant"] and hub.items[0]["from"] == "phone"
    assert hub.items[1]["text"].strip() == "Hello from the PC"
    events = []
    while not q.empty():
        events.append(q.get_nowait()["t"])
    assert {"item", "token", "done", "busy"} <= set(events)
    hub.on_event("image", str(pic))
    url = hub.items[-1]["url"]
    assert hub.file(url.split("/")[3]) == pic and hub.file("nope") is None
    hub.on_event("reset", None)
    assert hub.items == []


def test_live_mode_uses_the_vision_model_with_the_picture(hub_agent, fake_ollama):
    hub, agent = hub_agent
    assert hub.submit("what is this screw for?", ["aW1n"], live=True, spoken=True) == ""
    assert wait_for(lambda: not hub.busy)
    req = fake_ollama.requests[-1]
    assert req["model"] == "qwen3-vl:8b"
    user = [m for m in req["messages"] if m["role"] == "user"][-1]
    assert user["images"] == ["aW1n"] and "Live camera" in user["content"]
    assert "spoken" in req["messages"][0]["content"].lower() or "aloud" in req["messages"][0]["content"].lower()
    assert hub.items[0]["text"] == "what is this screw for?" and hub.items[0]["live"]
    # the next request uses the normal model again, and the old picture isn't sent any more
    fake_ollama.replies = [{"content": "ok"}]
    hub.submit("thanks")
    assert wait_for(lambda: not hub.busy)
    req = fake_ollama.requests[-1]
    assert req["model"] == agent.config.get("llm.model")
    assert not any(m.get("images") for m in req["messages"])


def test_approval_first_answer_wins(hub_agent, fake_ollama, tmp_path):
    hub, agent = hub_agent
    shown, closed = [], []
    hub.local_ask = shown.append
    hub.local_close = closed.append
    target = tmp_path / "out.txt"
    fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(target), "content": "hi"})]}, {"content": "ok"}]
    hub.submit("write it")
    assert wait_for(lambda: hub.pending is not None)
    req = hub.pending
    assert shown == [req] and req["tool"] == "write_file"
    assert not hub.answer("wrong-id", "yes")
    assert hub.answer(req["id"], "yes")                      # e.g. from the phone
    assert not hub.answer(req["id"], "no")                    # the PC's answer comes too late
    assert wait_for(lambda: not hub.busy)
    assert target.read_text() == "hi" and closed == [req["id"]]


def test_stop_denies_a_waiting_request(hub_agent, fake_ollama, tmp_path):
    hub, agent = hub_agent
    fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(tmp_path / "x"), "content": "x"})]},
                           {"content": "ok"}]
    hub.submit("write it")
    assert wait_for(lambda: hub.pending is not None)
    hub.stop()
    assert wait_for(lambda: not hub.busy)
    assert not (tmp_path / "x").exists()


def test_time_running_out_closes_a_waiting_request(hub_agent, fake_ollama, tmp_path):
    hub, agent = hub_agent
    fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(tmp_path / "x"), "content": "x"})]}]
    assert hub.start_auto(0.02) == ""                        # 1.2 seconds, and nobody answers
    assert wait_for(lambda: hub.pending is not None)
    assert wait_for(lambda: not hub.busy)
    assert hub.pending is None and not (tmp_path / "x").exists()
    notes = [i["text"] for i in hub.items if i["k"] == "note"]
    assert notes[0].startswith("Running on its own") and notes[-1].startswith("Time's up")


def test_push_only_when_nobody_is_looking(hub_agent):
    hub, agent = hub_agent
    sent = []
    hub.push = sent.append
    hub.presence["phone1"] = time.time()
    hub.on_event("done", "finished")
    time.sleep(0.1)
    assert sent == []
    hub.presence.clear()
    hub.on_event("done", "finished")
    assert wait_for(lambda: sent) and sent[0]["type"] == "done"


# ------------------------------------------------------------------ the server
@pytest.fixture
def server(hub_agent):
    from agent.remote.server import PhoneServer
    hub, agent = hub_agent
    srv = PhoneServer(hub, port=0)
    srv.start()
    yield srv
    srv.stop()


def call(srv, path, body=None, cookie="", origin=None):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}",
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {}),
                                          **({"Origin": origin} if origin else {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


def paired_cookie(srv) -> str:
    from agent.remote import devices
    status, _, headers = call(srv, "/api/pair", {"code": devices.new_code(), "name": "Test phone"})
    assert status == 200
    c = headers["Set-Cookie"]
    assert "HttpOnly" in c and "Secure" in c and "SameSite=Lax" in c
    return c.split(";")[0]


def wav_bytes(seconds=1.0, rate=48000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x10" * int(seconds * rate))
    return buf.getvalue()


def test_server_needs_a_paired_phone(server):
    with urllib.request.urlopen(f"http://127.0.0.1:{server.port}/", timeout=5) as r:
        page = r.read().decode()
        assert "Local Agent" in page and "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert call(server, "/api/state")[0] == 401
    assert call(server, "/api/send", {"text": "rm -rf"})[0] == 401
    assert call(server, "/api/pair", {"code": "guess"})[0] == 403
    cookie = paired_cookie(server)
    status, state, _ = call(server, "/api/state", cookie=cookie)
    assert status == 200 and state["t"] == "snapshot" and state["model"]
    # another website can't make a paired phone's browser send requests
    assert call(server, "/api/send", {"text": "hi"}, cookie, origin="https://evil.example")[0] == 403
    assert call(server, "/api/file/0123456789abcdef0123/passwd", cookie=cookie)[0] == 404


def test_server_chat_approval_files_and_voice(server, fake_ollama, tmp_path, monkeypatch):
    from agent.remote import server as srvmod
    monkeypatch.setattr(srvmod, "UPLOAD_DIR", tmp_path / "from-phone")
    hub = server.hub
    cookie = paired_cookie(server)
    # a message with a photo: saved on the PC, and the agent is told where
    fake_ollama.replies = [{"content": "Nice photo"}]
    status, r, _ = call(server, "/api/send", {"text": "look", "files": [
        {"name": "../../evil name.jpg", "data": base64.b64encode(b"jpegdata").decode()}]}, cookie)
    assert status == 200, r
    assert wait_for(lambda: not hub.busy)
    saved = list((tmp_path / "from-phone").iterdir())
    assert len(saved) == 1 and saved[0].read_bytes() == b"jpegdata" and ".." not in saved[0].name
    prompt = [m for m in fake_ollama.requests[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert str(saved[0]) in prompt and "look_at_image" in prompt
    file_url = hub.items[0]["files"][0]["url"]
    req = urllib.request.Request(f"http://127.0.0.1:{server.port}{file_url}", headers={"Cookie": cookie})
    assert urllib.request.urlopen(req, timeout=5).read() == b"jpegdata"
    # a permission request answered from the phone
    target = tmp_path / "out.txt"
    fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(target), "content": "hi"})]}, {"content": "ok"}]
    call(server, "/api/send", {"text": "write it"}, cookie)
    assert wait_for(lambda: hub.pending is not None)
    assert call(server, "/api/approve", {"id": hub.pending["id"], "answer": "yes"}, cookie)[1]["ok"]
    assert wait_for(lambda: not hub.busy) and target.read_text() == "hi"
    # hands-free voice: the PC turns the recording into text, then answers
    heard = []
    server.transcribe = lambda audio: heard.append(len(audio)) or "what time is it"
    fake_ollama.replies = [{"content": "Noon"}]
    audio = base64.b64encode(wav_bytes()).decode()
    status, r, _ = call(server, "/api/voice", {"audio": audio}, cookie)
    assert status == 200 and r["text"] == "what time is it"
    assert heard and abs(heard[0] - 16000) < 10              # resampled to 16 kHz
    assert wait_for(lambda: not hub.busy)
    assert "aloud" in fake_ollama.requests[-1]["messages"][0]["content"].lower() or \
           "spoken" in fake_ollama.requests[-1]["messages"][0]["content"].lower()
    n = len(fake_ollama.requests)
    assert call(server, "/api/voice", {"audio": audio, "only_text": True}, cookie)[1] == {"text": "what time is it"}
    time.sleep(0.2)
    assert len(fake_ollama.requests) == n                     # only_text doesn't start a request
    # new chat, presence, push subscription, unpair
    assert call(server, "/api/new", {}, cookie)[0] == 200 and wait_for(lambda: hub.items == [])
    assert call(server, "/api/presence", {"visible": True}, cookie)[0] == 200 and hub.presence
    assert call(server, "/api/push/subscribe", {"subscription": {"endpoint": "https://push.example/x"}}, cookie)[0] == 200
    from agent.remote import devices
    assert devices.subscriptions()
    assert call(server, "/api/unpair", {}, cookie)[0] == 200
    assert call(server, "/api/state", cookie=cookie)[0] == 401


def test_event_stream_starts_with_the_conversation(server, fake_ollama):
    cookie = paired_cookie(server)
    req = urllib.request.Request(f"http://127.0.0.1:{server.port}/api/events", headers={"Cookie": cookie})
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.headers["Content-Type"] == "text/event-stream"
        first = json.loads(r.readline().decode()[len("data: "):])
        assert first["t"] == "snapshot"
        fake_ollama.replies = [{"content": "streamed"}]
        server.hub.submit("hello")
        got = []
        while not any(e.get("t") == "done" for e in got):
            line = r.readline().decode().strip()
            if line.startswith("data: "):
                got.append(json.loads(line[6:]))
    assert any(e["t"] == "token" for e in got)


def test_push_keys_and_sending(monkeypatch):
    pytest.importorskip("pywebpush")
    from agent.remote import devices, push
    key = push.public_key()
    assert len(base64.urlsafe_b64decode(key + "==")) == 65   # uncompressed P-256 point
    assert push.public_key() == key                           # kept between runs
    code = devices.new_code()
    dev = devices.check(devices.pair(code, "p"))
    devices.set_push(dev, {"endpoint": "https://push.example/abc", "keys": {"p256dh": "x", "auth": "y"}})
    sent = []
    import pywebpush
    monkeypatch.setattr(pywebpush, "webpush", lambda sub, data, **kw: sent.append((sub["endpoint"], json.loads(data))))
    assert push.send({"title": "Allow write_file?", "type": "approval", "id": "1"}) == 1
    assert sent == [("https://push.example/abc", {"title": "Allow write_file?", "type": "approval", "id": "1"})]


def test_phone_command_line(capsys, monkeypatch):
    from agent.__main__ import main
    from agent.remote import tailscale
    monkeypatch.setattr(tailscale, "exe", lambda: "")
    assert main(["phone"]) == 0
    out = capsys.readouterr().out
    assert "Phone access: off" in out and "local-agent setup phone" in out
    assert main(["phone", "pair"]) == 1                       # no Tailscale yet: says how to fix it
    assert main(["phone", "on"]) == 0
    from agent.config import Config
    assert Config.load().get("phone.enabled") is True
    assert main(["phone", "devices"]) == 0


# ------------------------------------------------------------------ the web app
def test_web_app_files():
    manifest = json.loads((WEB / "manifest.webmanifest").read_text())
    assert manifest["display"] == "standalone" and {i["sizes"] for i in manifest["icons"]} == {"192x192", "512x512"}
    for icon in manifest["icons"]:
        assert (WEB / icon["src"].lstrip("/")).stat().st_size > 1000
    from agent.remote.server import STATIC
    for name in set(STATIC.values()):
        assert (WEB / name).exists(), name
    if shutil.which("node"):
        for js in ("app.js", "sw.js", "worklet.js"):
            subprocess.run(["node", "--check", str(WEB / js)], check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_markdown_is_safe(tmp_path):
    script = tmp_path / "md.js"
    src = (WEB / "app.js").read_text()
    start, end = src.index("const esc ="), src.index("function speakable")
    script.write_text(src[start:end] + """
const out = md("**bold** <img src=x onerror=alert(1)> [x](javascript:alert(1)) `<b>`\\n\\n- a\\n- b\\n\\n```\\n<script>\\n```");
console.log(JSON.stringify(out));""")
    out = json.loads(subprocess.run(["node", str(script)], capture_output=True, text=True, check=True).stdout)
    assert "<b>bold</b>" in out and "<ul><li>a</li><li>b</li></ul>" in out
    assert "<img" not in out and "<script>" not in out and "javascript:" not in out.replace("[x](javascript:", "")
    assert 'href="javascript' not in out


def _chromium_path() -> str | None:
    """This machine's preinstalled Chromium if there is one, else Playwright's own."""
    return "/opt/pw-browsers/chromium" if Path("/opt/pw-browsers/chromium").exists() else None


def test_phone_app_in_a_browser(server, fake_ollama, tmp_path):
    """The real app in Chromium (phone-sized): pair with the QR link, chat, approve a request."""
    pw = pytest.importorskip("playwright.sync_api")
    from agent.remote import devices
    hub = server.hub
    base = f"http://127.0.0.1:{server.port}"
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch(executable_path=_chromium_path())
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"no browser: {e}")
        ctx = browser.new_context(viewport={"width": 400, "height": 820}, is_mobile=True, has_touch=True,
                                  bypass_csp=True)   # the page forbids eval; the test helpers need it
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{base}/")
        page.wait_for_selector("#pairing:not([hidden])")      # not paired yet
        page.goto(f"{base}/pair?code={devices.new_code()}")
        page.wait_for_selector("#app:not([hidden])")
        page.wait_for_function("document.getElementById('status').textContent.startsWith('Ready')")
        assert page.evaluate("location.pathname") == "/"
        fake_ollama.replies = [{"content": "Here is **your** answer"}]
        page.fill("#input", "hello from the phone")
        page.click("#send-btn")
        page.wait_for_selector(".msg.assistant b")
        assert "hello from the phone" in page.inner_text(".msg.user")
        # a permission request shows on the phone; Allow runs it
        target = tmp_path / "phone.txt"
        fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(target), "content": "ok"})]},
                               {"content": "Written."}]
        page.fill("#input", "write the file")
        page.click("#send-btn")
        page.wait_for_selector("#approval:not([hidden])")
        assert "write_file" in page.inner_text("#approval")
        page.click("#ap-yes")
        page.wait_for_selector("#approval", state="hidden")
        assert wait_for(lambda: target.exists() and not hub.busy)
        # something said at the PC shows up on the phone too (one shared conversation)
        fake_ollama.replies = [{"content": "Typed at the desk"}]
        hub.submit("from the pc")
        page.wait_for_function("document.body.innerText.includes('Typed at the desk')")
        # run on its own for a custom time, then stop it; nonsense times are refused
        assert wait_for(lambda: not hub.busy)
        started = []
        real = hub.start_auto
        hub.start_auto = lambda minutes=None: started.append(minutes) or real(minutes)
        for bad in ("0", "-3", "99999", "nan", "soon"):
            assert "error" in page.evaluate(
                "m => fetch('/api/auto', {method: 'POST', headers: {'Content-Type': 'application/json'}, "
                "body: JSON.stringify({minutes: m})}).then((r) => r.json())", bad)
        assert not started
        page.once("dialog", lambda d: d.accept("7"))
        page.click("#menu-btn")
        page.click("[data-act=auto][data-min='']")
        page.wait_for_function("document.body.innerText.includes('Running on its own · 7 minutes')")
        page.click("#stop-btn")
        assert wait_for(lambda: not hub.busy) and started == [7]
        page.screenshot(path=str(tmp_path / "phone.png"))
        browser.close()
    assert not errors, errors
