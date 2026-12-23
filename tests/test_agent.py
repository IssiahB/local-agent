import sys

import pytest
from agent import config as cfg


def test_plugins_load(make_agent):
    agent, _ = make_agent()
    assert not agent.registry.errors, agent.registry.errors
    for name in ("run_shell", "read_file", "write_file", "web_search", "fetch_page", "remember", "recall",
                 "gmail_search", "gmail_draft", "ask_claude", "click_on", "type_text"):
        assert name in agent.registry.tools


def test_plain_answer_and_system_prompt(make_agent, fake_ollama):
    agent, hooks = make_agent(agent__name="Nova")
    fake_ollama.replies = [{"content": "Hello there", "thinking": "user greeted me"}]
    assert agent.run("hi").strip() == "Hello there"
    system = fake_ollama.requests[0]["messages"][0]["content"]
    assert "You are **Nova**" in system and "remember, recall, forget" in system
    assert "### claude_collab — NOT AVAILABLE" in system and "Which tool for which job" in system
    assert fake_ollama.requests[0]["think"] is True
    log = cfg.THOUGHTS_FILE.read_text()
    assert "THINKING: user greeted me" in log and "ANSWER: Hello there" in log


def test_auto_tool_runs_without_asking(make_agent, fake_ollama):
    agent, hooks = make_agent()
    fake_ollama.replies = [{"tool_calls": [("remember", {"fact": "Owner likes short answers"})]},
                           {"content": "Noted."}]
    agent.run("remember I like short answers")
    assert not hooks.asked
    assert "Owner likes short answers" in cfg.MEMORY_FILE.read_text()
    # memory shows up in the next session's system prompt
    fake_ollama.replies = [{"content": "hi"}]
    agent.run("hello")
    assert "Owner likes short answers" in fake_ollama.requests[-1]["messages"][0]["content"]


def test_ask_permission_approved_and_denied(make_agent, fake_ollama, tmp_path):
    target = tmp_path / "out.txt"
    agent, hooks = make_agent(answer="yes")
    fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(target), "content": "hi"})]}, {"content": "done"}]
    agent.run("write it")
    assert hooks.asked and target.read_text() == "hi"

    agent2, hooks2 = make_agent(answer="no")
    target2 = tmp_path / "nope.txt"
    fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(target2), "content": "x"})]}, {"content": "ok"}]
    agent2.run("write it")
    assert not target2.exists()
    tool_msg = [m for m in fake_ollama.requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert "DENIED" in tool_msg["content"]


def test_session_always_allow(make_agent, fake_ollama, tmp_path):
    agent, hooks = make_agent(answer="always")
    for i in range(2):
        fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(tmp_path / f"{i}.txt"), "content": "x"})]},
                               {"content": "ok"}]
        agent.run("go")
    assert len(hooks.asked) == 1


def test_shell_sudo_always_asks_even_if_auto(make_agent, fake_ollama):
    agent, hooks = make_agent(answer="no", permissions__run_shell="auto")
    fake_ollama.replies = [{"tool_calls": [("run_shell", {"command": "echo hi"})]},
                           {"tool_calls": [("run_shell", {"command": "sudo rm -rf /tmp/x"})]},
                           {"content": "ok"}]
    agent.run("go")
    assert len(hooks.asked) == 1 and "sudo" in hooks.asked[0][1]["command"]
    assert hooks.asked[0][2].startswith("⚠")
    tool_msgs = [m["content"] for m in fake_ollama.requests[-1]["messages"] if m["role"] == "tool"]
    assert tool_msgs[0].startswith("exit code 0") and "DENIED" in tool_msgs[1]


def test_deny_in_config_hides_tool(make_agent, fake_ollama):
    agent, _ = make_agent(permissions__write_file="deny")
    fake_ollama.replies = [{"content": "ok"}]
    agent.run("hi")
    names = [t["function"]["name"] for t in fake_ollama.requests[0]["tools"]]
    assert "write_file" not in names and "read_file" in names


@pytest.mark.skipif(sys.platform == "win32", reason="uses a shell-script stand-in for the claude CLI")
def test_claude_tool_only_when_enabled(make_agent, fake_ollama, monkeypatch, tmp_path):
    import shutil
    fake = tmp_path / "claude"
    fake.write_text('#!/bin/sh\necho \'{"result":"Use ripgrep.","session_id":"s1","is_error":false}\'\n')
    fake.chmod(0o755)
    agent, hooks = make_agent()
    agent.config.set("escalation.command", str(fake))
    fake_ollama.replies = [{"content": "ok"}]
    agent.run("hi")
    assert "ask_claude" not in [t["function"]["name"] for t in fake_ollama.requests[-1]["tools"]]
    agent.config.set("escalation.enabled", True)
    fake_ollama.replies = [{"tool_calls": [("ask_claude", {"request": "how to search fast?"})]}, {"content": "done"}]
    agent.run("hard thing")
    assert hooks.asked[-1][0] == "ask_claude"
    tool_msg = [m for m in fake_ollama.requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert "Claude says:\nUse ripgrep." == tool_msg["content"]
    assert agent._claude_session == "s1"


def test_step_limit(make_agent, fake_ollama):
    agent, _ = make_agent(agent__max_steps=2)
    fake_ollama.replies = [{"tool_calls": [("recall", {"query": "x"})]}] * 2 + [{"content": "summary"}]
    assert agent.run("loop").strip() == "summary"
    assert "tools" not in fake_ollama.requests[-1]


def test_unknown_tool_and_bad_args(make_agent, fake_ollama):
    agent, _ = make_agent()
    fake_ollama.replies = [{"tool_calls": [("nope", {}), ("recall", {})]}, {"content": "ok"}]
    agent.run("x")
    msgs = [m["content"] for m in fake_ollama.requests[-1]["messages"] if m["role"] == "tool"]
    assert "unknown" in msgs[0] and "needs 'query'" in msgs[1]


def test_user_plugin(make_agent, fake_ollama, tmp_path):
    d = tmp_path / "plugs"
    d.mkdir()
    (d / "hello.py").write_text(
        "from agent.plugins import tool\n"
        "@tool(description='greet', params={'name': {'type': 'string'}}, permission='auto')\n"
        "def greet(ctx, name):\n    return f'hi {name}'\n")
    (d / "broken.py").write_text("raise ValueError('boom')\n")
    agent, _ = make_agent(plugins__user_dir=str(d))
    assert "greet" in agent.registry.tools and "broken" in agent.registry.errors
    fake_ollama.replies = [{"tool_calls": [("greet", {"name": "Sam"})]}, {"content": "ok"}]
    agent.run("x")
    assert [m for m in fake_ollama.requests[-1]["messages"] if m["role"] == "tool"][-1]["content"] == "hi Sam"


def test_history_trimming(make_agent, fake_ollama):
    agent, _ = make_agent(llm__num_ctx=10240)
    for i in range(30):
        agent.history += [{"role": "user", "content": f"q{i} " + "x" * 400}, {"role": "assistant", "content": "a"}]
    msgs = agent._messages()
    assert 4 < len(msgs) < 50 and msgs[0]["role"] == "system" and "q29" in msgs[-2]["content"]


def test_shell_and_files_tools(make_agent, tmp_path):
    agent, _ = make_agent()
    f = tmp_path / "a.txt"
    f.write_text("one\ntwo\nthree\n")
    t = agent.registry.tools
    assert "2\ttwo" in t["read_file"].func(agent.ctx, str(f))
    assert str(f) in t["find_files"].func(agent.ctx, str(tmp_path), "*.txt", "thr")
    assert "Edited" in t["edit_file"].func(agent.ctx, str(f), "two", "TWO")
    assert t["run_shell"].func(agent.ctx, "echo hi").startswith("exit code 0\nhi")
    assert agent.ctx.permission_level(t["read_file"], {"path": "~/.ssh/id_rsa"})[0] == "ask!"


def test_screen_locate_coordinate_mapping(make_agent, monkeypatch):
    from agent.plugins import desktop
    agent, _ = make_agent()
    # 2 monitors side by side: virtual screen 3840x1080, image downscaled to 1280x360
    monkeypatch.setattr(desktop, "screenshot", lambda w: ("img", (0, 0, 3840, 1080), (1280, 360)))
    monkeypatch.setattr(desktop, "_vision", lambda ctx, prompt, img: '{"point_2d": [500, 250]}')
    assert desktop._locate(agent.ctx, "button")[0] == (1920, 270)
    monkeypatch.setattr(desktop, "_vision", lambda ctx, prompt, img: '{"bbox_2d": [100, 100, 300, 200]}')
    assert desktop._locate(agent.ctx, "button")[0] == (768, 162)
    agent.config.set("llm.vision_coords", "absolute")
    monkeypatch.setattr(desktop, "_vision", lambda ctx, prompt, img: "[640, 180]")
    assert desktop._locate(agent.ctx, "button")[0] == (1920, 540)
    monkeypatch.setattr(desktop, "_vision", lambda ctx, prompt, img: '{"point_2d": null}')
    assert desktop._locate(agent.ctx, "button")[0] is None


def test_speakable_text():
    from agent.voice import _speakable
    assert _speakable("**Hi** see https://x.y/z\n```py\ncode\n```") == "Hi see a link. The code is in the chat."


def test_gmail_appears_after_setup_while_running(make_agent, fake_ollama, monkeypatch):
    """Regression: setup-gmail run while the app is open must make Gmail tools appear without a restart."""
    from agent.plugins import gmail
    monkeypatch.setattr(gmail, "_password", lambda addr: "pw" if addr else None)
    agent, _ = make_agent()
    agent.config.set("escalation.enabled", True)  # a GUI toggle must survive the reload
    fake_ollama.replies = [{"content": "ok"}]
    agent.run("hi")
    system = fake_ollama.requests[-1]["messages"][0]["content"]
    assert "### gmail — NOT AVAILABLE" in system and "local-agent setup gmail" in system
    assert "gmail_search" not in [t["function"]["name"] for t in fake_ollama.requests[-1]["tools"]]

    import os, time
    text = cfg.CONFIG_FILE.read_text().replace('address = ""', 'address = "me@gmail.com"')
    cfg.CONFIG_FILE.write_text(text)
    os.utime(cfg.CONFIG_FILE, (time.time() + 5, time.time() + 5))
    fake_ollama.replies = [{"content": "ok"}]
    agent.run("summarise my unread email")
    req = fake_ollama.requests[-1]
    names = [t["function"]["name"] for t in req["tools"]]
    assert "gmail_search" in names
    assert agent.config.get("escalation.enabled") is True
    system = req["messages"][0]["content"]
    assert "### gmail (gmail_search, gmail_read, gmail_draft)\nThe owner's email is Gmail" in system and "period='today'" in system


def test_string_arguments_are_coerced(make_agent, fake_ollama, tmp_path):
    (tmp_path / ".hidden").write_text("x")
    (tmp_path / "shown").write_text("x")
    agent, _ = make_agent()
    fake_ollama.replies = [{"tool_calls": [("list_dir", {"path": str(tmp_path), "show_hidden": "False"}),
                                           ("read_file", {"path": str(tmp_path / "shown"), "max_lines": "5"})]},
                           {"content": "ok"}]
    agent.run("x")
    results = [m["content"] for m in fake_ollama.requests[-1]["messages"] if m["role"] == "tool"]
    assert ".hidden" not in results[0] and "shown" in results[0]
    assert results[1].startswith("1\tx")


def test_broken_config_edit_keeps_old_settings(make_agent, fake_ollama):
    import os, time
    agent, _ = make_agent(agent__name="Nova")
    cfg.CONFIG_FILE.write_text("[agent\nname = ")
    os.utime(cfg.CONFIG_FILE, (time.time() + 5, time.time() + 5))
    fake_ollama.replies = [{"content": "ok"}]
    agent.run("hi")
    assert agent.config.get("agent.name") == "Nova"


def test_gmail_search_with_fake_imap(make_agent, monkeypatch):
    from contextlib import contextmanager
    from email.message import EmailMessage
    from agent.plugins import gmail

    def msg(subject, body):
        m = EmailMessage()
        m["From"], m["Subject"], m["Date"] = "Sam <sam@x.com>", subject, "Fri, 18 Dec 2026 09:00:00 +0000"
        m.set_content(body)
        return m.as_bytes()
    store = {b"7": (msg("Invoice due", "Please pay invoice 42 by Monday. " * 20), r"()"),
             b"9": (msg("Lunch?", "Want to get lunch tomorrow?"), r"(\Seen)")}

    class FakeIMAP:
        searched = None
        fetches = []

        def list(self):
            return "OK", [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"']

        def select(self, folder, readonly=False):
            assert readonly

        def uid(self, cmd, *args):
            if cmd == "SEARCH":
                FakeIMAP.searched = args[1]
                return "OK", [b"7 9"]
            FakeIMAP.fetches.append(args[1])
            out = []
            for u in args[0].split(b","):
                raw, flags = store[u]
                if "BODY.PEEK[]" in args[1]:
                    out.append((f"{u.decode()} (UID {u.decode()} BODY[] {{{len(raw)}}}".encode(), raw))
                else:
                    hdr = raw.split(b"\n\n")[0]
                    out.append((f"{u.decode()} (UID {u.decode()} FLAGS {flags} RFC822.SIZE {len(raw)} BODY[HEADER] {{1}}".encode(), hdr))
                out.append(b")")
            return "OK", out

    @contextmanager
    def fake_imap(ctx):
        yield FakeIMAP()
    monkeypatch.setattr(gmail, "_imap", fake_imap)
    agent, _ = make_agent()
    out = gmail.gmail_search(agent.ctx, query="is:unread date:today", max_results="10")
    assert "date:today" not in FakeIMAP.searched and "is:unread" in FakeIMAP.searched and "after:" in FakeIMAP.searched
    assert "2 match(es)" in out
    assert out.index("[9]") < out.index("[7]")             # newest first
    assert "[7] (unread)" in out and "[9] (unread)" not in out
    assert "Please pay invoice 42" in out and "Want to get lunch" in out
    assert all("PEEK" in f for f in FakeIMAP.fetches)       # never marks mail as read


def test_repair_args():
    from agent.core import repair_args
    from agent.plugins import Tool
    t = Tool("read_file", "", {"path": {"type": "string"}, "max_lines": {"type": "integer"}}, ["path"], None)
    assert repair_args(t, {"file_path": "~/a", "max_lines": "5"}) == ({"path": "~/a", "max_lines": 5}, "")
    assert repair_args(t, {"weird": "~/a"})[0] == {"path": "~/a"}
    assert "needs 'path'" in repair_args(t, {})[1]
    g = Tool("s", "", {"period": {"type": "string", "enum": ["today", "last_7_days", "any"]}}, [], None)
    assert repair_args(g, {"period": "Today"})[0] == {"period": "today"}
    assert repair_args(g, {"period": "last 7 days"})[0] == {"period": "last_7_days"}
    assert "Choose one of" in repair_args(g, {"period": "fortnight"})[1]


def test_ollama_drop_is_retried(make_agent, fake_ollama, monkeypatch):
    """Ollama restarting mid-request: retry once instead of showing 'Lost connection'."""
    import time as _t
    monkeypatch.setattr(_t, "sleep", lambda s: None)
    agent, hooks = make_agent()
    real = agent.llm._chat_once
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            import httpx
            from agent.llm import LLMError
            e = LLMError("Lost connection to Ollama")
            e.retryable = True
            raise e
        return real(*a, **k)
    monkeypatch.setattr(agent.llm, "_chat_once", flaky)
    fake_ollama.replies = [{"content": "recovered"}]
    assert agent.run("hi").strip() == "recovered" and len(calls) == 2
    assert not [e for e in hooks.events if e[0] == "error"]


def test_runs_on_its_own_with_no_input(make_agent, fake_ollama, monkeypatch):
    from agent import core
    monkeypatch.setattr(core, "IDLE_PAUSE", 0.01)
    agent, hooks = make_agent(agent__name="Nova", agent__max_steps=1)
    agent.memory.add("Owner's GitHub username is octocat")
    memory_before = cfg.MEMORY_FILE.read_text()
    agent.run("an earlier question")
    fake_ollama.requests.clear()
    fake_ollama.replies = [
        {"tool_calls": [("list_dir", {"path": "~"})]},
        {"tool_calls": [("recall", {"query": "octocat"})]},        # not offered here, so it's refused
        {"content": "Nothing to do."},
    ]
    real = agent.hooks.on_event

    def stop_at_second_nudge(kind, data):
        real(kind, data)
        if [k for k, _ in hooks.events].count("auto_idle") == 2:
            agent.stop()
    monkeypatch.setattr(agent.hooks, "on_event", stop_at_second_nudge)
    agent.autonomous(5)

    reqs = fake_ollama.requests
    # it starts from nothing: an empty message, no system prompt, no earlier chat
    assert reqs[0]["messages"] == [{"role": "system", "content": ""}, {"role": "user", "content": ""}]
    names = {t["function"]["name"] for t in reqs[0]["tools"]}
    assert "list_dir" in names and not names & {"remember", "recall", "forget"}
    # working through tools it hears nothing from us (no step limit either); only when it stops, the nudge
    assert [m["role"] for m in reqs[2]["messages"]] == ["system", "user", "assistant", "tool", "assistant", "tool"]
    said = [m["content"] for m in reqs[3]["messages"] if m["role"] in ("system", "user")]
    assert said == ["", "", "You are idle, continue"] and reqs[3]["messages"][-1]["content"] == said[-1]
    for r in reqs:
        assert "octocat" not in str(r["messages"]).replace("'query': 'octocat'", "") and "Nova" not in str(r["messages"])
    assert cfg.MEMORY_FILE.read_text() == memory_before
    assert hooks.events[-1] == ("auto_done", {"text": "Stopped"})
    # afterwards the normal agent is back, and can be asked about it
    agent.run("what did you do?")
    last = fake_ollama.requests[-1]["messages"]
    assert "You are **Nova**" in last[0]["content"] and "Nothing to do." in str(last)


def test_running_on_its_own_ends_when_time_is_up(make_agent, fake_ollama, monkeypatch, tmp_path):
    import time
    from agent import core
    monkeypatch.setattr(core, "IDLE_PAUSE", 0.05)
    agent, hooks = make_agent()
    start = time.monotonic()
    agent.autonomous(0.01)                                          # 0.6 seconds
    assert 0.5 < time.monotonic() - start < 5
    assert hooks.events[-1][1]["text"].startswith("Time's up")
    assert [k for k, _ in hooks.events].count("auto_idle") >= 2     # nudged every time it stopped

    # a permission answered after the time ran out doesn't run
    target = tmp_path / "late.txt"
    fake_ollama.replies = [{"tool_calls": [("write_file", {"path": str(target), "content": "x"})]}]
    monkeypatch.setattr(agent.hooks, "approve", lambda *a: time.sleep(1) or "yes")
    agent.autonomous(0.005)
    assert not target.exists()

    with pytest.raises(ValueError):
        agent.autonomous(-1)


def test_running_on_its_own_stays_within_the_context(make_agent):
    agent, _ = make_agent(llm__num_ctx=12288)
    agent._in_auto = True
    agent.history = [{"role": "user", "content": ""}]
    for i in range(60):
        agent.history += [{"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "list_dir", "arguments": {"path": f"/{i}"}}}]},
            {"role": "tool", "tool_name": "list_dir", "content": f"r{i} " + "x" * 5000}]
    msgs = agent._messages()
    assert len(str(msgs)) < 12288 * 3 and len(msgs) > 6
    assert msgs[1] == {"role": "user", "content": ""} and msgs[2]["role"] == "assistant"
    assert msgs[-1] == agent.history[-1]                            # the newest result is whole


def test_private_paths_always_ask():
    from agent.plugins.files import _read_risk
    assert _read_risk({"path": "~/Documents/Secure/bank.txt"})[0] == "ask!"
    assert _read_risk({"path": "~/Documents/GitHub Recovery Codes.txt"})[0] == "ask!"
    assert _read_risk({"path": "~/Documents/notes.txt"})[0] == "auto"
