"""Image plugin: the real model can't run here (no GPU, no Hugging Face access), so the diffusers pipeline
is replaced by a stand-in that draws a plain image. Everything around it is real."""
import sys
import types

from PIL import Image


def _fake_diffusers(monkeypatch, calls):
    class Pipe:
        def __call__(self, **kw):
            calls.append(kw)
            return types.SimpleNamespace(images=[Image.new("RGB", (kw["width"], kw["height"]), "orange")])

        def enable_model_cpu_offload(self):
            calls.append("offload")

        def to(self, dev):
            return self

    class Auto:
        @staticmethod
        def from_pretrained(model, **kw):
            calls.append(("load", model, kw.get("local_files_only")))
            return Pipe()

    torch = types.ModuleType("torch")
    torch.float16, torch.float32 = "fp16", "fp32"
    torch.cuda = types.SimpleNamespace(is_available=lambda: False)
    torch.Generator = lambda dev: types.SimpleNamespace(manual_seed=lambda s: s)
    diffusers = types.ModuleType("diffusers")
    diffusers.AutoPipelineForText2Image = Auto
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "diffusers", diffusers)


def test_generator_process_logic(monkeypatch, tmp_path, capsys):
    from agent import imagegen
    calls = []
    _fake_diffusers(monkeypatch, calls)
    out = tmp_path / "fox.png"
    assert imagegen.main(["--prompt", "a red fox", "--out", str(out), "--size", "landscape"]) == 0
    assert out.exists() and Image.open(out).size == (640, 448)
    printed = capsys.readouterr().out
    assert "STATUS: loading" in printed and f"SAVED: {out}" in printed
    assert ("load", "stabilityai/sdxl-turbo", True) in calls            # never downloads during use
    kw = [c for c in calls if isinstance(c, dict)][0]
    assert kw["prompt"] == "a red fox" and kw["guidance_scale"] == 0.0 and kw["num_inference_steps"] == 4
    assert imagegen.dimensions("square", 512) == (512, 512)
    assert imagegen.dimensions("portrait", 512) == (448, 640)


def test_generator_reports_missing_model(monkeypatch, tmp_path, capsys):
    from agent import imagegen
    _fake_diffusers(monkeypatch, [])

    def missing(*a, **k):
        raise OSError("Cannot find the requested files in the local cache (local_files_only=True)")
    monkeypatch.setattr(sys.modules["diffusers"].AutoPipelineForText2Image, "from_pretrained", staticmethod(missing))
    assert imagegen.main(["--prompt", "x", "--out", str(tmp_path / "x.png")]) == 1
    assert "isn't downloaded yet. Run: local-agent setup images" in capsys.readouterr().out


def test_generate_image_tool(make_agent, fake_ollama, monkeypatch, tmp_path):
    from agent.plugins import images
    monkeypatch.setattr(images, "_installed", lambda: True)
    agent, hooks = make_agent(images__folder=str(tmp_path / "pics"))
    seen = {}

    def fake_run(ctx, args, timeout):
        a = dict(zip(args[::2], args[1::2]))
        seen.update(a)
        Image.new("RGB", (8, 8)).save(a["--out"])
        return "SAVED", a["--out"]
    monkeypatch.setattr(images, "_run_generator", fake_run)
    fake_ollama.replies += [
        {"tool_calls": [("generate_image", {"description": "Please make me an image of a lighthouse at dusk, oil painting",
                                            "shape": "Landscape"})]},
        {"content": "Here's your lighthouse."},
    ]
    agent.run("draw a lighthouse")
    assert seen["--prompt"] == "a lighthouse at dusk, oil painting"     # "please make me an image of" removed
    assert seen["--size"] == "landscape"                                 # fuzzy enum repaired
    pics = list((tmp_path / "pics").glob("*lighthouse*.png"))
    assert len(pics) == 1
    assert ("image", str(pics[0])) in [(k, d) for k, d in hooks.events]  # shown in the chat
    assert any(p == "/api/ps" for p in fake_ollama.gets)                 # GPU freed first
    assert "generate_image" in fake_ollama.requests[0]["messages"][0]["content"]


def test_generate_image_unavailable_tells_owner_how(make_agent, monkeypatch, fake_ollama):
    from agent.plugins import images
    monkeypatch.setattr(images, "_installed", lambda: False)
    agent, _ = make_agent()
    fake_ollama.replies += [{"content": "ok"}]
    agent.run("hi")
    system = fake_ollama.requests[0]["messages"][0]["content"]
    assert "local-agent setup images" in system
    assert "generate_image" not in [t["function"]["name"] for t in fake_ollama.requests[0].get("tools", [])]


def test_look_at_image(make_agent, fake_ollama, tmp_path):
    agent, _ = make_agent()
    pic = tmp_path / "cat.png"
    Image.new("RGB", (50, 40), "black").save(pic)
    fake_ollama.replies += [
        {"tool_calls": [("look_at_image", {"path": str(pic)})]},
        {"content": "A black square."},          # the vision model's answer
        {"content": "It's a black square."},
    ]
    assert "black square" in agent.run("what's in cat.png?")
    vision = fake_ollama.requests[1]
    assert vision["model"] == "qwen3-vl:8b" and vision["messages"][0]["images"]
    assert "cat.png?" in agent.registry.tools["look_at_image"].func(agent.ctx, str(tmp_path / "nope.png"))
