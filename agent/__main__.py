"""Command line entry point. Run `local-agent --help` for the commands."""
from __future__ import annotations

import argparse
import getpass
import shutil
import sys
import time
from pathlib import Path

from . import config as cfg


def cmd_chat(args) -> int:
    from .core import Agent
    agent = Agent()
    name = agent.config.get("agent.name")
    print(f"{name} (local, {agent.config.get('llm.model')}). Type /quit to exit, /new for a new chat, "
          f"/claude on|off, /think on|off, /model <name> to switch models.\n")
    while True:
        try:
            text = input("you › ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not text:
            continue
        if text in ("/quit", "/exit"):
            return 0
        if text == "/new":
            agent.reset()
            continue
        if text.startswith("/model"):
            from . import models
            new = text[6:].strip()
            if not new:
                print(f"  model = {agent.config.get('llm.model')}  (switch: /model <name>; list: local-agent model)")
                continue
            if not models.is_installed(agent.config.get("llm.host"), new):
                print(f"  {new} isn't downloaded. Run: local-agent model use {new}")
                continue
            agent.config.set("llm.model", new)
            models.use(new)
            print(f"  now using {new}")
            continue
        if text.startswith(("/claude", "/think")):
            key = "escalation.enabled" if text.startswith("/claude") else "agent.think"
            agent.config.set(key, text.endswith("on"))
            print(f"  {key} = {agent.config.get(key)}")
            continue
        print(f"{name} › ", end="", flush=True)
        try:
            agent.run(text)
        except KeyboardInterrupt:
            agent.stop()
        print("\n")


def cmd_ask(args) -> int:
    from .core import Agent
    Agent(reset_thoughts=False).run(" ".join(args.text))
    print()
    return 0


def _minutes(text: str) -> float:
    from .core import MAX_AUTO_MINUTES
    try:
        value = float(text)
    except ValueError:
        value = 0
    if not 0 < value <= MAX_AUTO_MINUTES:
        raise argparse.ArgumentTypeError(f"choose between 1 and {MAX_AUTO_MINUTES} minutes")
    return value


def cmd_auto(args) -> int:
    """Run on its own in the terminal: no prompt or instructions, for a set time. Ctrl+C stops it."""
    from .core import Agent, minutes_label
    agent = Agent()
    minutes = args.minutes or agent.config.get("autonomous.minutes", 5)
    print(f"Running on its own for {minutes_label(minutes)}. It still asks before risky actions. Ctrl+C to stop.\n")
    try:
        agent.autonomous(minutes)
    except KeyboardInterrupt:
        agent.stop()
    print()
    return 0


def cmd_doctor(args) -> int:
    from . import setup
    from .core import Agent
    from .llm import LLMError, Ollama
    from .system import describe
    cfg.ensure_user_files()
    conf = cfg.Config.load()
    ok = True

    def check(label, good, hint=""):
        nonlocal ok
        ok &= bool(good)
        print(f"  {'✔' if good else '✘'} {label}" + ("" if good else f"  → {hint}"))

    print(f"Local Agent doctor · {describe()} · Python {sys.version.split()[0]}\n")
    try:
        models = Ollama(conf.get("llm.host")).ping()
        check("Ollama is running", True)
        m = conf.get("llm.model")
        check(f"model {m} installed", any(x == m or x == f"{m}:latest" for x in models),
              f"local-agent model use {m}")
    except LLMError as e:
        check("Ollama is running", False, str(e))
    for mod, why in (("PySide6", "app window"), ("keyring", "password storage")):
        check(f"python: {mod} ({why})", setup.has_module(mod), "re-run the installer")
    print("\nOptional features:")
    for f in setup.FEATURES:
        good = setup.status(f)
        print(f"  {'✔' if good else '·'} {f.title:<20} " + ("ready" if good else f"not set up → local-agent setup {f.name}"))
    agent = Agent(conf, reset_thoughts=False)
    print(f"\n  Plugins loaded: {', '.join(agent.registry.plugins)}")
    for n, e in agent.registry.errors.items():
        ok = False
        print(f"  ✘ plugin {n}: {e}")
    print(f"  Files: {cfg.CONFIG_FILE}\n         {cfg.INTRO_FILE}\n         {cfg.MEMORY_FILE}\n         {cfg.THOUGHTS_FILE}")
    return 0 if ok else 1


def cmd_setup(args) -> int:
    """`local-agent setup` asks about every optional feature; `local-agent setup voice browser` sets up those."""
    from . import setup
    cfg.ensure_user_files()
    if args.names:
        features = [setup.find(n) for n in args.names]
        bad = [n for n, f in zip(args.names, features) if f is None]
        if bad:
            print(f"Unknown: {', '.join(bad)}. Choose from: {', '.join(f.name for f in setup.FEATURES)}")
            return 1
        ok = True
        for f in features:
            print(f"{f.title}: {f.what}\nDownload: {f.size}." + (f" {f.note}" if f.note else ""))
            if f.license:
                print(f"Licence: {f.license}")
            if not args.yes and not setup.ask("Continue?", True):
                continue
            ok &= setup.setup_one(f, yes=args.yes)
        return 0 if ok else 1
    assume = "all" if args.all else "none" if args.none else "defaults" if args.yes else None
    return setup.wizard(assume)


def cmd_plugins(args) -> int:
    from . import setup
    cfg.ensure_user_files()
    conf = cfg.Config.load()
    disabled = list(conf.get("plugins.disabled", []) or [])
    if args.action in ("enable", "disable"):
        if not args.name:
            print("Which plugin? e.g. local-agent plugins disable gmail")
            return 1
        f = setup.find(args.name)
        names = f.plugins if f and f.plugins else [args.name]
        if args.action == "disable":
            disabled = sorted(set(disabled) | set(names))
        else:
            disabled = [d for d in disabled if d not in names]
        cfg.save_setting("plugins", "disabled", disabled)
        print(f"{'Turned off' if args.action == 'disable' else 'Turned on'}: {', '.join(names)}. "
              "The app picks this up after a restart (Quit, then reopen).")
        return 0
    setup.print_status(disabled=disabled)
    return 0


def cmd_model(args) -> int:
    from . import models
    cfg.ensure_user_files()
    conf = cfg.Config.load()
    host = conf.get("llm.host", "http://127.0.0.1:11434")
    try:
        have = models.installed(host)
    except models.ModelError as e:
        print(f"✘ {e}")
        return 1
    names = {m["name"] for m in have}
    if args.action in (None, "list"):
        main, vision = models.current(conf)
        vram = models.gpu_memory_gb()
        print(f"Current model:  {main}\nVision model:   {vision or '(none)'}\n"
              + (f"GPU memory:     {vram} GB\n" if vram else "GPU:            no NVIDIA GPU found (models run on the CPU: slower)\n"))
        print("Installed:")
        for m in sorted(have, key=lambda m: m["name"]):
            tools = models.can_use_tools(host, m["name"])
            tag = "" if tools is None else "  (can use plugins)" if tools else "  (chat only: no tool support)"
            mark = "→" if m["name"] in (main, f"{main}:latest") else " "
            print(f"  {mark} {m['name']:<28} {m['size_gb']:>5} GB{tag}")
        print("\nRecommended (any Ollama model works too: https://ollama.com/library):")
        for r in models.RECOMMENDED:
            fit = "" if not vram else ("  ✔ fits your GPU" if r.vram_gb <= vram + 0.5 else "  ✘ too big for your GPU")
            print(f"    {r.name:<28} {r.size_gb:>5} GB  {r.note} [{r.license}]{fit}")
        print("\nSwitch:  local-agent model use <name>      (downloads it first if needed)")
        return 0
    if not args.name:
        print(f"Which model? e.g. local-agent model {args.action} qwen3:8b")
        return 1
    name = args.name
    if args.action == "pull" or (args.action == "use" and name not in names and f"{name}:latest" not in names):
        if args.action == "use":
            size = next((f" (~{r.size_gb} GB)" for r in models.RECOMMENDED + models.VISION_MODELS if r.name == name), "")
            if not args.yes and input(f"{name} isn't downloaded yet{size}. Download it now? [Y/n] ").strip().lower()[:1] == "n":
                return 1
        from .setup import pull_model
        print(f"Downloading {name}…")
        if not pull_model(name):
            return 1
        if args.action == "pull":
            print(f"✔ Downloaded {name}. Use it with: local-agent model use {name}")
            return 0
    tools = models.can_use_tools(host, name)
    if tools is False and not args.vision:
        print(f"⚠ {name} can't call tools, so the agent's plugins won't work with it (chat only).")
    if args.vision and "vision" not in models.capabilities(host, name) and models.capabilities(host, name):
        print(f"⚠ {name} doesn't seem to understand images; screen control may not work with it.")
    models.use(name, vision=args.vision)
    print(f"✔ The agent now uses {name}" + (" for vision" if args.vision else "")
          + ". Open windows switch on their next message.")
    return 0


def cmd_phone(args) -> int:
    """Phone access: status, on/off, pair a phone (QR code in the terminal), list or remove paired phones."""
    from .config import Config, save_setting
    from .remote import devices, tailscale
    conf = Config.load()
    port = int(conf.get("phone.port", 8765))
    act = args.action
    if act in ("on", "off"):
        save_setting("phone", "enabled", act == "on")
        if act == "off":
            tailscale.serve_off()
        elif tailscale.running():
            tailscale.serve_on(port)
        print(f"Phone access {act}. Restart Local Agent if it's open (Quit, then reopen).")
        return 0
    if act == "pair":
        problem = tailscale.problem()
        if problem:
            print(problem)
            return 1
        link = f"{tailscale.url()}/pair?code={devices.new_code()}"
        try:
            from .remote.service import qr_text
            print(qr_text(link))
        except ImportError:
            print("(Install the phone parts for a QR code: local-agent setup phone)")
        print(f"Scan this with your phone's camera within 10 minutes, or open:\n  {link}\n"
              "Local Agent must be running on this PC (the app, or: local-agent serve).")
        return 0
    if act == "remove":
        if not args.name:
            print("Which phone? See: local-agent phone devices")
            return 1
        ok = devices.remove(args.name)
        print("Removed." if ok else f"No paired phone called {args.name}.")
        return 0 if ok else 1
    if act == "devices":
        rows = devices.listing()
        if not rows:
            print("No phones paired yet: local-agent phone pair")
        for d in rows:
            print(f"  {d['id']}  {d['name']:<24} paired {time.strftime('%Y-%m-%d', time.localtime(d['created']))}"
                  f"  last seen {time.strftime('%Y-%m-%d %H:%M', time.localtime(d['last_seen']))}"
                  + ("  🔔" if d["push"] else ""))
        return 0
    # status
    print(f"Phone access: {'on' if conf.get('phone.enabled') else 'off'} (local-agent phone on/off)")
    print(f"Tailscale: {tailscale.problem() or 'connected'}")
    if tailscale.url():
        print(f"Address for your phone: {tailscale.url()}"
              + ("" if tailscale.serving(port) else "  (not set up: local-agent setup phone)"))
    print(f"Paired phones: {len(devices.listing())} (local-agent phone devices)")
    return 0


def cmd_serve(args) -> int:
    """Run the agent for your phones without the app window."""
    from .core import Agent
    from .remote.hub import Hub, HubHooks, ThreadRunner
    from .remote.service import PhoneService
    agent = Agent()
    hub = Hub(agent)
    agent.hooks = HubHooks(hub)
    hub.runner = ThreadRunner(hub)
    service = PhoneService(hub)
    if not service.start():
        print(service.error)
        return 1
    print(f"Serving {agent.config.get('agent.name', 'Atlas')} for your phones at "
          f"{service.url() or f'http://127.0.0.1:{service.port}'}")
    if service.problem():
        print("⚠ " + service.problem())
    print("Pair a phone with: local-agent phone pair · Ctrl+C to stop.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        service.stop()
    return 0


def cmd_setup_gmail(args) -> int:
    import keyring

    from .plugins.gmail import KEYRING_SERVICE
    cfg.ensure_user_files()
    print("Gmail setup (read + drafts only; the agent can never send).\n"
          "1. Turn on 2-Step Verification for your Google account.\n"
          "2. Create an App Password at https://myaccount.google.com/apppasswords\n"
          "3. Make sure IMAP is enabled: Gmail → Settings → Forwarding and POP/IMAP.\n")
    addr = input("Gmail address: ").strip()
    pw = getpass.getpass("App password (16 letters, input hidden): ").replace(" ", "")
    import imaplib
    try:
        m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
        m.login(addr, pw)
        m.logout()
    except Exception as e:
        print(f"Login failed: {e}")
        return 1
    keyring.set_password(KEYRING_SERVICE, addr, pw)
    cfg.save_setting("gmail", "address", addr)
    print("✔ Logged in. Password saved in your system keyring; address saved in config.toml.")
    return 0


def _fix_path() -> None:
    """Apps started from the menu don't get ~/.local/bin on PATH; add it (and our venv) so
    tools like `claude` and `piper` are found however the agent was launched."""
    import os
    from pathlib import Path
    extra = [str(Path(sys.executable).parent), str(Path.home() / ".local/bin")]
    parts = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join([d for d in extra if d not in parts] + parts)


def main(argv=None) -> int:
    import logging
    _fix_path()
    for stream in (sys.stdout, sys.stderr):  # Windows consoles/pipes may not be UTF-8: never crash on ✔
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="local-agent", description="Your personal local AI agent.",
                                epilog="Start here: `local-agent` opens the app. `local-agent setup` adds optional "
                                       "features. `local-agent model` switches the AI model.")
    sub = p.add_subparsers(dest="cmd", metavar="command")
    g = sub.add_parser("gui", help="open the chat window (default)")
    g.add_argument("--hidden", action="store_true", help="start in the background (e.g. at login)")
    sub.add_parser("popup", help="quick-ask popup (bind to a hotkey)")
    sub.add_parser("chat", help="chat in the terminal")
    a = sub.add_parser("ask", help="one-shot question from the terminal")
    a.add_argument("text", nargs="+")
    au = sub.add_parser("auto", help="let the agent run on its own for a set time, with no prompt or instructions")
    au.add_argument("-m", "--minutes", type=_minutes, default=None, help="how long it runs (default: config, 5)")
    st = sub.add_parser("setup", help="set up optional features (voice, browser, Gmail, images…)",
                        description="With no names, asks about each optional feature. With names, sets those up.")
    st.add_argument("names", nargs="*", help="e.g. voice browser gmail claude images video vision desktop hotkey")
    st.add_argument("--yes", "-y", action="store_true", help="accept the suggested answers / don't ask")
    st.add_argument("--all", action="store_true", help="set up every feature")
    st.add_argument("--none", action="store_true", help="just list what's available")
    pl = sub.add_parser("plugins", help="show which plugins are ready; turn them on or off")
    pl.add_argument("action", nargs="?", choices=["list", "enable", "disable"], default="list")
    pl.add_argument("name", nargs="?")
    md = sub.add_parser("model", help="list, download or switch the AI model",
                        description="Plug-and-play models: any Ollama model works (https://ollama.com/library).")
    md.add_argument("action", nargs="?", choices=["list", "use", "pull"], default="list")
    md.add_argument("name", nargs="?", help="e.g. qwen3:8b, llama3.1:8b, qwen3:14b")
    md.add_argument("--vision", action="store_true", help="set the vision model instead of the main one")
    md.add_argument("--yes", "-y", action="store_true", help="download without asking")
    sub.add_parser("doctor", help="check that everything is installed")
    ph = sub.add_parser("phone", help="use the agent from your phone: status, on/off, pair, devices, remove",
                        description="Set it up first with: local-agent setup phone")
    ph.add_argument("action", nargs="?", choices=["status", "on", "off", "pair", "devices", "remove"],
                    default="status")
    ph.add_argument("name", nargs="?", help="for remove: the phone's name or id")
    sub.add_parser("serve", help="run the agent for your phones without the app window")
    un = sub.add_parser("uninstall", help="remove Local Agent from this computer, leaving nothing behind",
                        description="Removes the app, its settings, memory, shortcuts and everything it installed. "
                        "Things other programs may use (Ollama, Claude Code, system packages) and things you made "
                        "(pictures, videos, your own plugins) are asked about one by one. Choices: models, ollama, "
                        "ai_files, browser, claude, packages, pip_cache, outputs, plugins, source, python.")
    un.add_argument("--yes", "-y", action="store_true", help="don't ask: use the suggested answers")
    un.add_argument("--all", action="store_true", help="remove everything, including Ollama and your own files")
    un.add_argument("--keep", default="", metavar="LIST", help="comma-separated choices to keep, e.g. ollama,outputs")
    un.add_argument("--remove", default="", metavar="LIST", help="comma-separated choices to remove as well")
    un.add_argument("--dry-run", action="store_true", help="only show what would be removed")
    for old, feature in (("setup-gmail", "gmail"), ("setup-images", "images"), ("setup-video", "video")):
        o = sub.add_parser(old, help=f"same as: local-agent setup {feature}")
        o.add_argument("--yes", "-y", action="store_true")
        o.set_defaults(names=[feature], all=False, none=False)
    args = p.parse_args(argv)
    if args.cmd in (None, "gui"):
        from .ui.main_window import run_gui
        return run_gui(start_hidden=getattr(args, "hidden", False))
    if args.cmd == "popup":
        from .ui.popup import run_popup
        return run_popup()
    if args.cmd == "uninstall":
        from .uninstall import main as uninstall_main
        return uninstall_main(args)
    if args.cmd in ("setup-gmail", "setup-images", "setup-video"):
        return cmd_setup(args)
    return {"chat": cmd_chat, "ask": cmd_ask, "auto": cmd_auto, "doctor": cmd_doctor, "setup": cmd_setup,
            "plugins": cmd_plugins, "model": cmd_model, "phone": cmd_phone,
            "serve": cmd_serve}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
