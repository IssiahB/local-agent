"""Video plugin (model replaced by a stand-in: no GPU or Hugging Face here) and voice-mode replies."""
import sys
import types

import numpy as np
from PIL import Image


def _fake_libs(monkeypatch, calls, tmp_path):
    class Pipe:
        scheduler = types.SimpleNamespace(config={})

        def __call__(self, **kw):
            calls.append(kw)
            return types.SimpleNamespace(frames=[[np.full((kw["height"], kw["width"], 3), 0.5)] * kw["num_frames"]])

        def to(self, *a, **k):
            return self

        # like diffusers 0.43: no pipe.enable_vae_slicing(); slicing lives on the VAE
        vae = types.SimpleNamespace(enable_slicing=lambda: calls.append("vae slicing"))

    class Adapter:
        def load_state_dict(self, sd):
            calls.append("adapter")

        def to(self, **k):
            return self

    torch = types.ModuleType("torch")
    torch.float16, torch.float32 = "fp16", "fp32"
    torch.cuda = types.SimpleNamespace(is_available=lambda: True)
    torch.Generator = lambda dev: types.SimpleNamespace(manual_seed=lambda s: s)
    diffusers = types.ModuleType("diffusers")
    diffusers.AnimateDiffPipeline = types.SimpleNamespace(
        from_pretrained=lambda base, **kw: calls.append(("base", base, kw["local_files_only"])) or Pipe())
    diffusers.MotionAdapter = Adapter
    diffusers.DiffusionPipeline = types.SimpleNamespace(download=lambda base, **kw: calls.append(("download", base)))
    diffusers.EulerDiscreteScheduler = types.SimpleNamespace(from_config=lambda c, **kw: calls.append(("sched", kw)))
    utils = types.ModuleType("diffusers.utils")
    utils.export_to_video = lambda frames, out, fps: (calls.append(("export", len(frames), fps)),
                                                       open(out, "wb").write(b"mp4"))
    hub = types.ModuleType("huggingface_hub")
    hub.hf_hub_download = lambda repo, name, local_files_only=False: calls.append(("ckpt", repo, name)) or "x"
    st = types.ModuleType("safetensors.torch")
    st.load_file = lambda path, device: {}
    for name, mod in (("torch", torch), ("diffusers", diffusers), ("diffusers.utils", utils),
                      ("huggingface_hub", hub), ("safetensors.torch", st)):
        monkeypatch.setitem(sys.modules, name, mod)


def test_videogen_animatediff(monkeypatch, tmp_path, capsys):
    from agent import videogen
    calls = []
    _fake_libs(monkeypatch, calls, tmp_path)
    out = tmp_path / "waves.mp4"
    assert videogen.main(["--prompt", "waves at sunset", "--out", str(out), "--size", "landscape"]) == 0
    assert out.exists() and (tmp_path / "waves.jpg").exists()                     # preview frame
    assert ("ckpt", "ByteDance/AnimateDiff-Lightning", "animatediff_lightning_4step_diffusers.safetensors") in calls
    assert ("base", "emilianJR/epiCRealism", True) in calls                        # never downloads during use
    kw = [c for c in calls if isinstance(c, dict)][0]
    assert kw["num_frames"] == 16 and kw["num_inference_steps"] == 4 and kw["guidance_scale"] == 1.0
    assert ("export", 16, 8) in calls
    assert "vae slicing" in calls                                                  # works on new diffusers
    assert f"SAVED: {out}" in capsys.readouterr().out


def test_video_setup_only_downloads(monkeypatch, tmp_path):
    """Setup must not load the model into memory or onto the GPU (that froze the owner's desktop)."""
    from agent import videogen
    calls = []
    _fake_libs(monkeypatch, calls, tmp_path)
    assert videogen.main(["--download"]) == 0
    assert ("download", "emilianJR/epiCRealism") in calls
    assert any(c[0] == "ckpt" for c in calls if isinstance(c, tuple))
    assert not any(c[0] == "base" for c in calls if isinstance(c, tuple)) and "adapter" not in calls


def test_video_internal_error_tells_agent_not_to_retry(monkeypatch, tmp_path, capsys):
    from agent import videogen
    _fake_libs(monkeypatch, [], tmp_path)

    def broken(*a, **k):
        raise AttributeError("'AnimateDiffPipeline' object has no attribute 'something'")
    monkeypatch.setattr(sys.modules["diffusers"].AnimateDiffPipeline, "from_pretrained", broken)
    assert videogen.main(["--prompt", "x", "--out", str(tmp_path / "x.mp4")]) == 1
    out = capsys.readouterr().out
    assert "INTERNAL ERROR" in out and "won't help" in out and "AttributeError" in out


def test_generate_video_tool(make_agent, fake_ollama, monkeypatch, tmp_path):
    from agent.plugins import video
    monkeypatch.setattr(video, "_installed", lambda: True)
    agent, hooks = make_agent(video__folder=str(tmp_path / "vids"))
    seen = {}

    def fake_run(ctx, args, timeout, module, label):
        a = dict(zip(args[::2], args[1::2]))
        seen.update(a, module=module)
        open(a["--out"], "wb").write(b"mp4")
        Image.new("RGB", (8, 8)).save(a["--out"][:-4] + ".jpg")
        return "SAVED", a["--out"]
    monkeypatch.setattr(video, "_run_generator", fake_run)
    fake_ollama.replies += [
        {"tool_calls": [("generate_video", {"description": "Make me a video of a candle flickering in the dark"})]},
        {"content": "Here's your candle."},
    ]
    agent.run("make a candle video")
    assert seen["--prompt"] == "a candle flickering in the dark" and seen["module"] == "agent.videogen"
    assert seen["--engine"] == "animatediff" and seen["--frames"] == "16"
    ev = [d for k, d in hooks.events if k == "video"]
    assert len(ev) == 1 and ev[0]["video"].endswith(".mp4") and ev[0]["preview"].endswith(".jpg")
    result = fake_ollama.requests[1]["messages"][-1]["content"]
    assert "look_at_image" in result


def test_video_shows_in_chat(tmp_path):
    from agent.ui.theme import render_transcript, PALETTES
    vid, prev = tmp_path / "c.mp4", tmp_path / "c.jpg"
    vid.write_bytes(b"x")
    Image.new("RGB", (8, 8)).save(prev)
    html = render_transcript([["video", f"{vid}\n{prev}"]], PALETTES["dark"], "Atlas", False)
    from agent.ui.theme import file_url
    assert "▶ Play video" in html and f'href="{file_url(vid)}"' in html and "c.jpg" in html


def test_voice_mode_changes_how_it_writes(make_agent, fake_ollama):
    agent, _ = make_agent()
    fake_ollama.replies += [{"content": "ok"}, {"content": "ok"}]
    agent.run("hi")
    normal = fake_ollama.requests[-1]["messages"][0]["content"]
    assert "rendered as Markdown" in normal and "VOICE MODE" not in normal
    agent.config.set("voice.speak_replies", True)     # what the Speak toggle does
    agent.run("hi")
    voice = fake_ollama.requests[-1]["messages"][0]["content"]
    assert "VOICE MODE IS ON" in voice and "NO emojis" in voice and "rendered as Markdown" not in voice
    assert "Which tool for which job" in voice


def test_speakable_strips_what_a_voice_cant_read():
    from agent.voice import _speakable
    said = _speakable("### 📬 Inbox\n- **Sarah**: invoice ✅\n- 80% & rising → check\n\n| A | B |\n|---|---|\n"
                      "| x | y |\n\nSee https://example.com or ~/Pictures/a.png 🎉\n```bash\nls\n```\n"
                      "In the chat: local-agent setup video")
    for bad in ("📬", "✅", "🎉", "*", "#", "|", "http", "~/", "ls", "setup video", "%", "&", "→"):
        assert bad not in said, bad
    assert said.startswith("Inbox. Sarah: invoice. 80 percent and rising to check.")
    assert "x, y." in said and "a link" in said and "a file path" in said


def test_speak_toggle_tells_the_agent(make_agent, fake_ollama):
    from agent import config as cfg
    from PySide6.QtWidgets import QApplication
    cfg.ensure_user_files()
    cfg.CONFIG_FILE.write_text(f'[llm]\nhost = "{fake_ollama.url}"\n')
    app = QApplication.instance() or QApplication([])
    from agent.ui.main_window import MainWindow
    w = MainWindow()
    w.speak_cb.setChecked(True)
    assert w.agent.config.get("voice.speak_replies") is True
    w.speak_cb.setChecked(False)
    assert w.agent.config.get("voice.speak_replies") is False
