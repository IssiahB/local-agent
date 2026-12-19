"""`local-agent uninstall`: removes everything the app made, asks about shared things, keeps your own plugins."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def _args(**kw):
    base = dict(yes=True, all=False, keep="", remove="", dry_run=False)
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def installed_app(tmp_path, monkeypatch, fake_ollama):
    """A fake home with everything the installer and setup would have made."""
    from agent import config as cfg
    from agent import uninstall as u
    home = tmp_path / "home"
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local/share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    hub = home / ".cache/huggingface/hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(hub))
    monkeypatch.delenv("HF_HOME", raising=False)
    cfg.ensure_user_files()
    cfg.CONFIG_FILE.write_text(f'[llm]\nhost = "{fake_ollama.url}"\nmodel = "qwen3:8b"\nvision_model = "qwen3-vl:8b"\n'
                               f'[images]\nfolder = "{(home / "Pictures/agent-images").as_posix()}"\n')
    (cfg.DATA_DIR / "venv/bin").mkdir(parents=True)
    (cfg.DATA_DIR / "memory.md").write_text("remember me")
    cfg.PLUGINS_DIR.mkdir(parents=True)
    (cfg.PLUGINS_DIR / "my_weather.py").write_text("# mine\n")
    (cfg.PLUGINS_DIR / "__pycache__").mkdir()
    desktop = home / ".local/share/applications/local-agent.desktop"
    autostart = home / ".config/autostart/local-agent.desktop"
    for f in (desktop, autostart):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("[Desktop Entry]\n")
    link = home / ".local/bin/local-agent"
    link.parent.mkdir(parents=True)
    link.symlink_to(cfg.DATA_DIR / "venv/bin/local-agent")
    (home / ".bashrc").write_text("alias ll='ls -l'\n\n" + u.BASHRC_MARK + "\ncase \":$PATH:\" in *\":$HOME/.local/bin:\"*)"
                                  " ;; *) export PATH=\"$HOME/.local/bin:$PATH\" ;; esac\nexport EDITOR=nano\n")
    (home / "Pictures/agent-images").mkdir(parents=True)
    (home / "Pictures/agent-images/cat.png").write_bytes(b"png")
    sdxl = hub / "models--stabilityai--sdxl-turbo/blobs"
    sdxl.mkdir(parents=True)
    (sdxl / "x").write_bytes(b"0" * 1000)
    other = hub / "models--someone--else"
    other.mkdir(parents=True)
    fake_ollama.models.append("llama3:8b")       # the owner's own model: not ours, never touched
    # nothing outside the fake home may be touched in tests
    monkeypatch.setattr(u, "source_dir", lambda: None)
    monkeypatch.setattr(u, "app_env", lambda: None)
    monkeypatch.setattr(u, "_pip_cache", lambda: None)
    monkeypatch.setattr(u, "_hotkey_slots", lambda: [])
    monkeypatch.setattr(u, "_ollama_installed", lambda: False)
    monkeypatch.setattr(u, "installed_packages", lambda: set())
    monkeypatch.setattr(u, "_gmail_saved", lambda: False)
    monkeypatch.setattr(u, "_claude_paths", lambda: [])
    monkeypatch.setattr(u, "_tailscale_exe", lambda: "")
    monkeypatch.setattr(u, "IS_WINDOWS", False)
    monkeypatch.setattr(u, "IS_LINUX", True)
    return SimpleNamespace(home=home, desktop=desktop, autostart=autostart, link=link, hub=hub, other=other, u=u,
                           cfg=cfg)


@pytest.mark.skipif(sys.platform == "win32", reason="Linux layout (symlinks, .bashrc)")
def test_uninstall_removes_everything_but_keeps_your_plugins_and_pictures(installed_app, fake_ollama, capsys):
    a = installed_app
    a.u.record("models", ["qwen3:8b"])
    assert a.u.main(_args()) == 0
    out = capsys.readouterr().out
    assert not a.cfg.DATA_DIR.exists()
    assert not a.desktop.exists() and not a.autostart.exists() and not a.link.is_symlink()
    rc = (a.home / ".bashrc").read_text()
    assert a.u.BASHRC_MARK not in rc and ".local/bin" not in rc and "alias ll" in rc and "EDITOR=nano" in rc
    # your own plugins stay, ready for a reinstall; everything else in the settings folder is gone
    assert sorted(p.name for p in a.cfg.CONFIG_DIR.iterdir()) == ["plugins"]
    assert sorted(p.name for p in a.cfg.PLUGINS_DIR.iterdir()) == ["my_weather.py"]
    assert "Your own plugins were kept" in out
    # pictures you made are kept by default; downloaded image models are removed, other people's models aren't
    assert (a.home / "Pictures/agent-images/cat.png").exists()
    assert not (a.hub / "models--stabilityai--sdxl-turbo").exists() and a.other.exists()
    # the agent's Ollama models are deleted, the owner's own one isn't
    assert ("DELETE /api/delete", {"model": "qwen3:8b"}) in fake_ollama.other_posts
    assert fake_ollama.models == ["llama3:8b"]


@pytest.mark.skipif(sys.platform == "win32", reason="Linux layout (symlinks, .bashrc)")
def test_uninstall_all_choices(installed_app, capsys):
    a = installed_app
    a.other.rmdir()     # nothing else in the Hugging Face cache -> the whole cache goes
    assert a.u.main(_args(remove="plugins,outputs")) == 0
    assert not a.cfg.CONFIG_DIR.exists()
    assert not (a.home / "Pictures/agent-images").exists()
    assert not (a.home / ".cache/huggingface").exists()


def test_dry_run_and_keep(installed_app, capsys):
    a = installed_app
    assert a.u.main(_args(dry_run=True)) == 0
    out = capsys.readouterr().out
    assert "Always removed" in out and "plugins" in out and "outputs" in out
    assert a.cfg.DATA_DIR.exists()          # dry run removes nothing
    steps = {s.key: s for s in a.u.plan() if s.key}
    assert steps["plugins"].default is False and steps["outputs"].default is False
    assert steps["models"].default and steps["ai_files"].default
    chosen = a.u.choose(a.u.plan(), keep={"ai_files"}, remove=set(), everything=False, yes=True)
    assert "ai_files" not in {s.key for s in chosen}


def test_asks_before_removing(installed_app, monkeypatch, capsys):
    a = installed_app
    answers = iter(["n"] * 20)
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    assert a.u.main(_args(yes=False)) == 1
    assert "Nothing was removed" in capsys.readouterr().out
    assert a.cfg.DATA_DIR.exists() and a.desktop.exists()


def test_record_and_installer_hook(tmp_path):
    import subprocess
    from agent import config as cfg
    from agent import uninstall as u
    u.record("system_packages", ["xdotool", "wmctrl"])
    u.record("system_packages", ["xdotool", "xclip"])
    u.record("ollama", True)
    assert u.load_record() == {"system_packages": ["xdotool", "wmctrl", "xclip"], "ollama": True}
    env = {**os.environ, "LOCAL_AGENT_DATA_DIR": str(tmp_path / "d"), "LOCAL_AGENT_CONFIG_DIR": str(tmp_path / "c")}
    subprocess.run([sys.executable, "-m", "agent.uninstall", "--record", "python", "Python.Python.3.12"], env=env,
                   check=True, cwd=Path(__file__).parent.parent)
    assert '"python": "Python.Python.3.12"' in (tmp_path / "d" / u.RECORD_NAME).read_text()


def test_ollama_removal_skips_separate_model_deletes():
    from agent import uninstall as u
    steps = [u.Step("models", "m"), u.Step("ollama", "o", default=False), u.Step("", "app")]
    keys = [s.key for s in u.choose(steps, keep=set(), remove={"ollama"}, everything=False, yes=True)]
    assert keys == ["ollama", ""]


def test_apt_removes_only_what_nothing_else_needs(monkeypatch):
    from agent import uninstall as u
    sims = iter([{"old-orphan"}, {"old-orphan", "xdotool", "libxdo3"}])   # before / after marking ours as auto
    monkeypatch.setattr(u, "_apt_simulate", lambda args: next(sims))
    monkeypatch.setattr(u, "package_manager", lambda: "apt-get")
    ran = []
    monkeypatch.setattr(u, "_run", lambda cmd: ran.append(cmd) or True)
    u._remove_packages(["xdotool", "xclip"])      # xclip is now needed by something else
    assert ran[0] == ["sudo", "apt-mark", "auto", "xdotool", "xclip"]
    assert ran[1] == ["sudo", "apt-get", "remove", "--purge", "-y", "libxdo3", "xdotool"]   # never "old-orphan"


def test_finds_only_other_app_processes(monkeypatch, tmp_path):
    from agent import uninstall as u
    env = tmp_path / "venv"
    me = os.getpid()
    procs = [(1, 0, "init"), (500, 1, f"{env}/bin/python {env}/bin/local-agent gui"), (me, 600, "python -m pytest"),
             (600, 1, f"{env}/bin/local-agent uninstall"), (700, 1, "firefox")]
    monkeypatch.setattr(u, "_processes", lambda: procs)
    monkeypatch.setattr(u, "app_env", lambda: env)
    assert u._app_processes() == [500]      # not this process or the one that started it


def test_uninstall_command_line(installed_app):
    from agent.__main__ import main
    assert main(["uninstall", "--dry-run"]) == 0


def test_uninstall_dialog(installed_app, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from agent.ui import dialogs
    d = dialogs.UninstallDialog(None)
    assert d.checks["plugins"].isChecked() is False and d.checks["models"].isChecked()
    d.checks["outputs"].setChecked(True)
    args = d.args()
    assert args[:2] == ["uninstall", "--yes"]
    remove = args[args.index("--remove") + 1].split(",")
    keep = args[args.index("--keep") + 1].split(",")
    assert "outputs" in remove and "plugins" in keep
    opened = []
    monkeypatch.setattr(dialogs, "open_terminal", lambda a: opened.append(a) or True)
    monkeypatch.setattr(dialogs.QMessageBox, "warning", staticmethod(lambda *a, **k: dialogs.QMessageBox.Yes))
    d.start()
    assert opened == [args]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_finish_script_parses(monkeypatch, tmp_path):
    import subprocess
    from agent import uninstall as u
    started = []
    monkeypatch.setattr(u.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    u._windows_finish([tmp_path / "it's here"], "Python.Python.3.12")
    monkeypatch.undo()   # real subprocess again for the check below
    script = started[0][started[0].index("-File") + 1]
    check = ("$e = $null; [System.Management.Automation.Language.Parser]::ParseFile('" + script.replace("'", "''")
             + "', [ref]$null, [ref]$e) | Out-Null; if ($e) { exit 1 }")
    assert subprocess.call(["powershell", "-NoProfile", "-Command", check]) == 0
    os.remove(script)
