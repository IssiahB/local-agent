"""Plugins should turn the model's likely mistakes into helpful messages, not crashes."""
import sys
from pathlib import Path


def test_files_forgiving(make_agent, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows reads this one
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents" / "Invoice-March.txt").write_text("total 42\n")
    agent, _ = make_agent()
    t = agent.registry.tools
    # relative to home, not the current directory
    assert "total 42" in t["read_file"].func(agent.ctx, "Documents/Invoice-March.txt")
    # wrong folder name -> suggestion
    out = t["read_file"].func(agent.ctx, "~/Documnets/Invoice-March.txt")
    assert "Not found" in out and "Documents" in out
    # wrong case -> suggestion (Windows file names ignore case, so there it just opens the file)
    wrong_case = t["read_file"].func(agent.ctx, "~/Documents/invoice-march.txt")
    assert ("total 42" if sys.platform == "win32" else "Invoice-March.txt") in wrong_case
    # folder given to read_file -> listing
    assert "That's a folder" in t["read_file"].func(agent.ctx, "~/Documents")
    # plain word pattern
    assert "Invoice-March.txt" in t["find_files"].func(agent.ctx, "~", "invoice")
    assert "No files matching" in t["find_files"].func(agent.ctx, "~", "*.pdf")
    # binary file
    (tmp_path / "x.bin").write_bytes(b"\0\1\2")
    assert "binary" in t["read_file"].func(agent.ctx, "x.bin")
    # edit_file miss shows closest line
    assert "Closest line" in t["edit_file"].func(agent.ctx, "Documents/Invoice-March.txt", "total  42", "x")


def test_shell_forgiving(make_agent, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows reads this one
    agent, _ = make_agent()
    t = agent.registry.tools
    assert "doesn't exist" in t["run_shell"].func(agent.ctx, "pwd", cwd="/no/such/dir")
    assert "No installed app called" in t["launch_app"].func(agent.ctx, "Definitely Not An App 123")
    assert "Not found" in t["open_with_default"].func(agent.ctx, "~/missing.pdf")


def test_gmail_input_checks(make_agent, monkeypatch):
    from agent.plugins import gmail
    monkeypatch.setattr(gmail, "_imap", lambda ctx: (_ for _ in ()).throw(AssertionError("should not connect")))
    agent, _ = make_agent()
    assert gmail._uid("[4821]") == "4821" and gmail._uid(" 77 ") == "77" and gmail._uid("Invoice due") is None
    assert "not an email id" in gmail.gmail_read(agent.ctx, "the latest one")
    assert "not an email address" in gmail.gmail_draft(agent.ctx, "hi", to="Sam")
    assert "not an email id" in gmail.gmail_draft(agent.ctx, "hi", reply_to_id="latest")


def test_forget_guard(make_agent):
    agent, _ = make_agent()
    for f in ("likes tea", "likes coffee", "likes jazz", "likes chess"):
        agent.memory.add(f)
    forget = agent.registry.tools["forget"].func
    assert "matches 4 memories" in forget(agent.ctx, "likes")
    assert "No memory contains" in forget(agent.ctx, "football")
    assert "Forgot" in forget(agent.ctx, "likes jazz") and len(agent.memory.entries()) == 3


def test_fetch_page_rejects_non_urls(make_agent):
    agent, _ = make_agent()
    assert "not a web address" in agent.registry.tools["fetch_page"].func(agent.ctx, "latest news about mint")


def test_every_tool_is_bound_to_its_own_function(make_agent):
    """Regression: a helper placed under @tool once replaced gmail_read with a tool called '_uid'."""
    agent, _ = make_agent()
    for name, t in agent.registry.tools.items():
        assert not name.startswith("_"), f"private function registered as tool: {name}"
        assert t.func.__name__ == name or t.name == name
        params = list(__import__("inspect").signature(t.func).parameters)
        assert params[0] == "ctx", f"{name}: first parameter must be ctx"
        for p in t.params:
            assert p in params, f"{name}: declared parameter {p!r} is not an argument of the function"
    for expected in ("gmail_search", "gmail_read", "gmail_draft", "browser_open", "launch_app", "list_apps"):
        assert expected in agent.registry.tools
