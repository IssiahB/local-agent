import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")


def test_markdown_rendering():
    from agent.ui.theme import md_to_html, palette, render_transcript
    p = palette("dark")
    h = md_to_html("<think>hidden</think>**bold** `x`\n\n```bash\nls\n```\n\n| a |\n|---|\n| 1 |", p)
    assert "hidden" not in h and "<strong>bold</strong>" in h and 'bgcolor="#0c0f15"' in h and "border=\"1\"" in h
    page = render_transcript([["user", "hi"], ["tool", "gmail_search"], ["assistant", "ok"], ["error", "<boom>"]],
                             p, "Atlas", busy=False)
    assert "Searched Gmail" in page and "&lt;boom&gt;" in page and page.count(">Atlas<") == 1


def test_save_setting(isolated_dirs):
    from agent import config as cfg
    from agent.ui.main_window import save_setting
    cfg.ensure_user_files()
    save_setting("ui", "theme", "light")
    assert cfg.Config.load().get("ui.theme") == "light"
    cfg.CONFIG_FILE.write_text("[llm]\nmodel = \"x\"\n")
    save_setting("ui", "theme", "dark")
    c = cfg.Config.load()
    assert c.get("ui.theme") == "dark" and c.get("llm.model") == "x"


def test_close_hides_and_quit_button(make_agent, monkeypatch, fake_ollama):
    from agent import config as cfg
    from PySide6.QtWidgets import QApplication, QPushButton
    cfg.ensure_user_files()
    cfg.CONFIG_FILE.write_text(f'[llm]\nhost = "{fake_ollama.url}"\n')
    app = QApplication.instance() or QApplication([])
    from agent.ui.main_window import MainWindow
    w = MainWindow()
    w.show()
    quits = []
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: quits.append(1)))
    w.close()
    assert not w.isVisible() and not quits          # X keeps it running
    assert "Quit" in [b.text() for b in w.findChildren(QPushButton)]
    w.quit_app()
    assert quits == [1]


def test_panels_keep_scroll_position_while_streaming(make_agent, fake_ollama):
    from agent import config as cfg
    from PySide6.QtWidgets import QApplication
    cfg.ensure_user_files()
    cfg.CONFIG_FILE.write_text(f'[llm]\nhost = "{fake_ollama.url}"\n')
    app = QApplication.instance() or QApplication([])
    from agent.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(900, 500)
    w.show()
    w._thought_header("first")
    for i in range(300):
        w.on_event("thinking", f"line {i} of reasoning\n")
    w.transcript = [["user", "q"], ["assistant", "\n\n".join(f"paragraph {i}" for i in range(200))]]
    w._dirty = True
    w._render()
    app.processEvents()
    tb, cb = w.thoughts.verticalScrollBar(), w.chat.verticalScrollBar()
    assert tb.maximum() > 100 and cb.maximum() > 100
    tb.setValue(50)                      # user scrolls up in both panels
    cb.setValue(60)
    for i in range(50):                  # agent keeps streaming
        w.on_event("thinking", f"more {i}\n")
        w.on_event("token", " more")
    w._render()
    app.processEvents()
    assert tb.value() == 50 and cb.value() == 60
    tb.setValue(tb.maximum())            # back at the bottom: follows again
    w.on_event("thinking", "x\n" * 20)
    assert tb.value() == tb.maximum()


def test_run_on_its_own_button(make_agent, fake_ollama):
    import time
    from agent import config as cfg
    from PySide6.QtWidgets import QApplication
    cfg.ensure_user_files()
    cfg.CONFIG_FILE.write_text(f'[llm]\nhost = "{fake_ollama.url}"\n[autonomous]\nmax_rounds = 2\n')
    app = QApplication.instance() or QApplication([])
    from agent.ui.main_window import MainWindow
    from agent.ui.theme import render_transcript, PALETTES
    w = MainWindow()
    fake_ollama.replies += [{"content": "**Disk check** fine"}, {"content": "**Updates** none"},
                            {"content": "- Disk fine\n- No updates"}]
    w.auto_btn.click()
    assert not w.auto_btn.isEnabled() and w.stop_btn.isEnabled()
    t = time.monotonic()
    while w.worker.isRunning() and time.monotonic() - t < 20:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    notes = [x[1] for x in w.transcript if x[0] == "note"]
    assert notes == ["Running on its own · Turn 1 of 2", "Turn 2 of 2"]
    assert w.auto_btn.isEnabled() and not w.stop_btn.isEnabled()
    assert "[Free time] Turn 2 of 2" in w.thoughts.toPlainText()
    assert "▶ Turn 2 of 2" in render_transcript(w.transcript, PALETTES["dark"], "Atlas", False)
    assert "Autonomous mode" not in render_transcript(w.transcript, PALETTES["dark"], "Atlas", False)


def test_generated_image_shows_in_chat(tmp_path):
    from PIL import Image
    from agent.ui.theme import render_transcript, PALETTES
    pic = tmp_path / "my fox.png"
    Image.new("RGB", (8, 8)).save(pic)
    html = render_transcript([["user", "draw a fox"], ["tool", "generate_image"], ["image", str(pic)],
                              ["assistant", "Here it is."]], PALETTES["dark"], "Atlas", False)
    assert '<img src="file://' in html and "my%20fox.png" in html and "Made a picture" in html
