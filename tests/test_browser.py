import functools
import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("playwright")


def _chromium() -> str:
    """A Chromium to test with: this machine's preinstalled one, else the one `playwright install` downloaded."""
    if os.path.exists("/opt/pw-browsers/chromium"):
        return "/opt/pw-browsers/chromium"
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        exe = p.chromium.executable_path
    return exe if os.path.exists(exe) else ""


CHROMIUM = _chromium()
if not CHROMIUM:
    pytest.skip("no Chromium for browser tests (run: python -m playwright install chromium)", allow_module_level=True)


@pytest.fixture(scope="module")
def site():
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(Path(__file__).parent / "site"))
    handler.log_message = lambda *a: None
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_browser_flow(make_agent, site, tmp_path, monkeypatch):
    from agent.plugins import browser as b
    monkeypatch.setattr(b, "PROFILE_DIR", tmp_path / "profile")
    agent, _ = make_agent(browser__headless=True, browser__executable_path=CHROMIUM)
    ctx = agent.ctx
    try:
        v = b.browser_open(ctx, site + "/index.html")
        assert "PAGE: Test Shop" in v and "Rendered by JavaScript: 3 laptops" in v   # JS content visible
        assert "logged" in v and "test console error" not in v                          # errors summarised…
        assert "test console error" in b.browser_read(ctx, show_errors=True)            # …and listed on request
        assert "browser is open on 'Test Shop'" in b.session_state(ctx)
        num = {e["label"]: e["n"] for e in b._svc.elements.values()}
        assert "PASSWORD field" in v and "dropdown: Size" in v and "options: Small | Medium | Large" in v

        # permissions: Buy now is risky, About is normal
        assert b._click_risk({"element": str(num["Buy now"])})[0] == "ask!"
        assert b._click_risk({"element": str(num["About us"])})[0] == "ask"

        # password field refused
        assert "password field" in b.browser_type(ctx, str(num["Password"]), "hunter2")
        # dropdown by fuzzy option
        assert "Selected 'Large'" in b.browser_type(ctx, str(num["Size"]), "large")
        # stale / wrong numbers explain themselves
        assert "no item [999]" in b.browser_click(ctx, "999")
        # search form
        v = b.browser_type(ctx, str(num["Search products"]), "laptop", submit=True)
        assert "You searched for: laptop" in v
        assert "PAGE: Test Shop" in b.browser_back(ctx)
        # click by name, case-insensitive, prefers exact match over "About (new tab)"
        assert "PAGE: About" in b.browser_click(ctx, "about us")
        b.browser_back(ctx)
        assert "Nothing called 'Abuot us'" in b.browser_click(ctx, "Abuot us")
        # click by visible text, and new tab is followed
        v = b.browser_click(ctx, "About (new tab)")
        assert "Family run since 1999" in v and "tabs open" in v
        # long text paging + scroll don't crash
        assert "PAGE:" in b.browser_read(ctx, part=2, scroll="bottom")
        # screenshot (phone size)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows reads this one
        out = b.browser_screenshot(ctx, device="phone")
        assert out.startswith("Saved screenshot:") and Path(out.split(": ", 1)[1]).exists()
        # bad address
        assert "Couldn't open" in b.browser_open(ctx, "https://no-such-site.invalid")
        assert "nothing is running" in b.browser_open(ctx, "localhost:59999")
        assert b.browser_close(ctx) == "Browser closed."
        # reopening after close works
        assert "PAGE: About" in b.browser_open(ctx, site + "/about.html")
    finally:
        b.browser_close(ctx)


def test_url_detection():
    from agent.plugins.browser import _looks_like_url as u
    assert u("github.com") and u("localhost:3000") and u("https://x.y/z") and u("127.0.0.1:8000/admin")
    assert not u("weather in Lusaka") and not u("best laptops 2026")


def test_recovers_when_owner_closes_window(make_agent, site, tmp_path, monkeypatch):
    from agent.plugins import browser as b
    monkeypatch.setattr(b, "PROFILE_DIR", tmp_path / "profile2")
    agent, _ = make_agent(browser__headless=True, browser__executable_path=CHROMIUM)
    ctx = agent.ctx
    try:
        assert "PAGE: About" in b.browser_open(ctx, site + "/about.html")
        # owner closes the window: the close event clears state…
        b._svc.call(lambda s: s.context.close())
        assert b.session_state(ctx) == "" and not b._open(ctx)
        assert "PAGE: Test Shop" in b.browser_open(ctx, site + "/index.html")
        # …and even if the event was missed (stale handle), the next call starts a fresh browser
        def stale(s):
            old = s.context
            old.close()
            s.context = old
        b._svc.call(stale)
        assert "PAGE: About" in b.browser_open(ctx, site + "/about.html")
    finally:
        b.browser_close(ctx)


def test_network_error_wording():
    from agent.plugins.browser import net_error_text
    assert "temporary" in net_error_text("ERR_NETWORK_CHANGED") and "says nothing" in net_error_text("ERR_NETWORK_CHANGED")
    assert "doesn't exist" in net_error_text("ERR_NAME_NOT_RESOLVED")
