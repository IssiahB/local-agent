"""See the screen (local vision model) and control the mouse and keyboard.

Backends: Linux X11 uses xdotool/wmctrl/xclip; Windows uses pyautogui/pygetwindow/pyperclip.
(Linux Wayland sessions block this kind of control: log in with an X11/"Xorg" session to use it.)
"""
import base64
import io
import re
import shutil
import subprocess

from . import tool
from ..system import IS_WINDOWS, has_display, is_wayland


GUIDE = (
    "Screen control is a LAST resort: slow and can miss. Use it only for things with no command-line/file "
    "route (operating a GUI app). Pattern: look_at_screen → focus_window/press_keys (keyboard shortcuts "
    "first) → click_on only if needed → look_at_screen again to check it worked."
)
UNAVAILABLE = ("Screen control isn't set up. The owner can turn it on with: `local-agent setup desktop`"
               + ("" if IS_WINDOWS else " (on Linux it needs an X11 session; Wayland blocks it)") + ".")


def _has_display(ctx=None) -> bool:
    if IS_WINDOWS:
        try:
            import pyautogui  # noqa: F401
            return True
        except Exception:
            return False
    return has_display() and not is_wayland() and shutil.which("xdotool") is not None


def _xdo(*args) -> str:
    p = subprocess.run(["xdotool", *map(str, args)], capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or f"xdotool {args[0]} failed")
    return p.stdout.strip()


# xdotool key names (what normalize_keys produces) -> pyautogui names
_PYAUTOGUI_KEYS = {
    "Return": "enter", "Escape": "esc", "BackSpace": "backspace", "Delete": "delete", "Insert": "insert",
    "Home": "home", "End": "end", "Page_Up": "pageup", "Page_Down": "pagedown", "Up": "up", "Down": "down",
    "Left": "left", "Right": "right", "Caps_Lock": "capslock", "Print": "printscreen", "Menu": "apps",
    "super": "win", "plus": "+", "minus": "-", "comma": ",", "period": ".", "slash": "/", "Tab": "tab",
    "space": "space", "ctrl": "ctrl", "alt": "alt", "shift": "shift",
}


def _virtual_screen():
    """(left, top, width, height) of all monitors together."""
    import mss
    with mss.mss() as s:
        m = s.monitors[0]
    return m["left"], m["top"], m["width"], m["height"]


class _X11:
    def click(self, x, y, double, button):
        _xdo("mousemove", "--sync", int(x), int(y))
        _xdo("click", *(["--repeat", 2] if double else []), {"left": 1, "middle": 2, "right": 3}.get(button, 1))

    def type(self, text):
        _xdo("type", "--delay", 8, "--clearmodifiers", "--", text)

    def keys(self, seq):
        _xdo("key", "--clearmodifiers", *seq)

    def scroll(self, direction, amount, x, y):
        if x is not None and y is not None:
            _xdo("mousemove", "--sync", x, y)
        _xdo("click", "--repeat", max(1, int(amount)), 4 if direction == "up" else 5)

    def windows(self):
        wins = []
        if shutil.which("wmctrl"):
            for line in subprocess.run(["wmctrl", "-lx"], capture_output=True, text=True).stdout.splitlines():
                parts = line.split(None, 4)
                if len(parts) >= 4:
                    wins.append({"id": parts[0], "cls": parts[2], "title": parts[4] if len(parts) > 4 else ""})
        else:
            for wid in _xdo("search", "--onlyvisible", "--name", ".").split()[:60]:
                try:
                    wins.append({"id": wid, "cls": "", "title": _xdo("getwindowname", wid)})
                except RuntimeError:
                    pass
        return [w for w in wins if w["title"] and w["cls"] not in ("desktop_window.Nemo-desktop",)]

    def active(self):
        return _xdo("getactivewindow", "getwindowname")

    def activate(self, win):
        if shutil.which("wmctrl"):
            subprocess.run(["wmctrl", "-ia", win["id"]], check=False)
        else:
            _xdo("windowactivate", "--sync", win["id"])

    def clip_get(self):
        return subprocess.run(["xclip", "-o", "-selection", "clipboard"], capture_output=True, text=True).stdout

    def clip_set(self, text):
        subprocess.run(["xclip", "-selection", "clipboard"], input=text, text=True, check=True)


class _Windows:
    def __init__(self):
        import pyautogui
        pyautogui.FAILSAFE = False   # the agent may legitimately use screen corners
        pyautogui.PAUSE = 0.05
        self.g = pyautogui

    def click(self, x, y, double, button):
        self.g.click(int(x), int(y), clicks=2 if double else 1, interval=0.08, button=button)

    def type(self, text):
        if text.isascii():
            self.g.write(text, interval=0.008)
        else:  # pyautogui can't type accents/emoji: paste them instead
            old = self.clip_get()
            self.clip_set(text)
            self.g.hotkey("ctrl", "v")
            self.clip_set(old)

    def keys(self, seq):
        for combo in seq:
            names = [_PYAUTOGUI_KEYS.get(k, k.lower()) for k in combo.split("+") if k]
            self.g.hotkey(*names)

    def scroll(self, direction, amount, x, y):
        clicks = max(1, int(amount)) * 120 * (1 if direction == "up" else -1)  # 120 = one wheel notch
        if x is not None and y is not None:
            self.g.scroll(clicks, x=int(x), y=int(y))
        else:
            self.g.scroll(clicks)

    def windows(self):
        import pygetwindow
        return [{"id": w, "cls": "", "title": w.title} for w in pygetwindow.getAllWindows()
                if w.title and w.title not in ("Program Manager",) and w.visible]

    def active(self):
        import pygetwindow
        w = pygetwindow.getActiveWindow()
        return w.title if w else "?"

    def activate(self, win):
        w = win["id"]
        try:
            if w.isMinimized:
                w.restore()
            w.activate()
        except Exception:  # Windows sometimes refuses focus changes; minimizing/restoring forces it
            w.minimize()
            w.restore()

    def clip_get(self):
        import pyperclip
        return pyperclip.paste()

    def clip_set(self, text):
        import pyperclip
        pyperclip.copy(text)


_BACKEND = None


def backend():
    global _BACKEND
    if _BACKEND is None:
        _BACKEND = _Windows() if IS_WINDOWS else _X11()
    return _BACKEND


def screenshot(max_width: int = 1280):
    """Return (jpeg_base64, (offset_x, offset_y, real_w, real_h), (sent_w, sent_h))."""
    import mss
    from PIL import Image
    with mss.mss() as s:
        mon = s.monitors[0]  # whole virtual screen (all monitors)
        raw = s.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode(), (mon["left"], mon["top"], mon["width"], mon["height"]), img.size


def _vision(ctx, prompt: str, image_b64: str) -> str:
    ctx.status("looking at the screen…")
    reply = ctx.llm.chat(ctx.config.get("llm.vision_model"),
                         [{"role": "user", "content": prompt, "images": [image_b64]}],
                         options={"num_ctx": 8192, "temperature": 0.1})
    return reply.content.strip()


def _locate(ctx, target: str):
    img, (ox, oy, rw, rh), (sw, sh) = screenshot(int(ctx.config.get("desktop.screenshot_max_width", 1280)))
    mode = ctx.config.get("llm.vision_coords", "norm1000")
    unit = "normalized to 0-1000 on both axes" if mode == "norm1000" else f"in pixels of this {sw}x{sh} image"
    answer = _vision(ctx, f'Locate this on the screen: "{target}". Reply ONLY with JSON '
                          f'{{"point_2d": [x, y]}} giving the center of it, coordinates {unit}. '
                          f'If it is not visible reply {{"point_2d": null}}.', img)
    nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", re.sub(r"[A-Za-z_]+_[23]d", "", answer))]
    if "null" in answer.lower() or len(nums) < 2:
        return None, answer
    if len(nums) >= 4:  # model gave a bounding box: use its center
        x, y = (nums[0] + nums[2]) / 2, (nums[1] + nums[3]) / 2
    else:
        x, y = nums[0], nums[1]
    if mode == "norm1000":
        px, py = x / 1000 * rw, y / 1000 * rh
    else:
        px, py = x * rw / sw, y * rh / sh
    return (round(ox + px), round(oy + py)), answer


@tool(
    description="Take a screenshot and ask the local vision model a question about it "
                "(e.g. 'What app is open and what does it show?', 'Is there an error dialog?').",
    params={"question": {"type": "string"}},
    permission="auto", available=_has_display,
)
def look_at_screen(ctx, question: str = "Describe what is on the screen, including open windows and any dialogs.") -> str:
    img, *_ = screenshot(int(ctx.config.get("desktop.screenshot_max_width", 1280)))
    return _vision(ctx, question, img)


@tool(
    description="Find a visible UI element by description and return its screen coordinates (x, y).",
    params={"target": {"type": "string", "description": "e.g. 'the blue Save button', 'search box in Firefox'"}},
    permission="auto", available=_has_display,
)
def find_on_screen(ctx, target: str) -> str:
    pos, raw = _locate(ctx, target)
    return f"Found at x={pos[0]}, y={pos[1]}" if pos else f"Not found. Vision model said: {raw[:300]}"


@tool(
    description="Find a UI element by description and click it. Check the result with look_at_screen afterwards.",
    params={"target": {"type": "string"}, "double": {"type": "boolean"},
            "button": {"type": "string", "enum": ["left", "right", "middle"]}},
    permission="ask", available=_has_display,
)
def click_on(ctx, target: str, double: bool = False, button: str = "left") -> str:
    pos, raw = _locate(ctx, target)
    if not pos:
        return f"Could not find '{target}'. Vision model said: {raw[:300]}"
    return click(ctx, pos[0], pos[1], double, button)


@tool(
    description="Click at exact screen coordinates (only ones you got from find_on_screen; never guess). "
                "Prefer click_on, which finds the element for you.",
    params={"x": {"type": "integer"}, "y": {"type": "integer"}, "double": {"type": "boolean"},
            "button": {"type": "string", "enum": ["left", "right", "middle"]}},
    permission="ask", available=_has_display,
)
def click(ctx, x: int, y: int, double: bool = False, button: str = "left") -> str:
    left, top, w, h = _virtual_screen()
    if not (left <= int(x) < left + w and top <= int(y) < top + h):
        return f"({x}, {y}) is off-screen (screen is {w}x{h}). Use click_on with a description instead of guessing coordinates."
    backend().click(x, y, double, button if button in ("left", "middle", "right") else "left")
    return f"{'Double-c' if double else 'C'}licked {button} at ({x}, {y})."


@tool(
    description="Type text into the focused window, as if from the keyboard.",
    params={"text": {"type": "string"}},
    permission="ask", available=_has_display,
)
def type_text(ctx, text: str) -> str:
    backend().type(text)
    return f"Typed {len(text)} characters."


_KEY_NAMES = {
    "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape", "tab": "Tab", "space": "space",
    "spacebar": "space", "backspace": "BackSpace", "back": "BackSpace", "delete": "Delete", "del": "Delete",
    "insert": "Insert", "home": "Home", "end": "End", "pageup": "Page_Up", "pgup": "Page_Up",
    "pagedown": "Page_Down", "pgdn": "Page_Down", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "arrowup": "Up", "arrowdown": "Down", "arrowleft": "Left", "arrowright": "Right", "uparrow": "Up",
    "downarrow": "Down", "leftarrow": "Left", "rightarrow": "Right", "capslock": "Caps_Lock",
    "printscreen": "Print", "prtsc": "Print", "menu": "Menu",
    "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "option": "alt", "shift": "shift",
    "super": "super", "win": "super", "windows": "super", "meta": "super", "cmd": "super", "command": "super",
    "plus": "plus", "minus": "minus", "comma": "comma", "period": "period", "dot": "period", "slash": "slash",
}


def normalize_keys(keys: str) -> list[str]:
    """'Ctrl+L', 'ctrl + shift + t', 'Enter', 'Ctrl-C then Enter', 'alt+F4' -> key names (xdotool style;
    the Windows backend maps them to pyautogui names)."""
    keys = re.sub(r"(?i)\b(page|arrow|caps|print|back)\s+(up|down|left|right|lock|screen|space)\b", r"\1\2", keys.strip())
    keys = re.sub(r"\s*(\+)\s*", "+", keys)
    keys = re.sub(r"(?i)\b(ctrl|control|alt|shift|super|win|cmd|meta)-(?=\S)", r"\1+", keys)
    combos = [c for c in re.split(r"[\s,;]+|\bthen\b", keys) if c and c.lower() not in ("and", "then")]
    out = []
    for combo in combos:
        parts = []
        for k in combo.split("+"):
            if not k:
                continue
            low = k.lower()
            if low in _KEY_NAMES:
                parts.append(_KEY_NAMES[low])
            elif re.fullmatch(r"f\d{1,2}", low):
                parts.append(low.upper())
            elif len(k) == 1:
                parts.append(k.lower() if len(parts) else k)  # ctrl+L -> ctrl+l (shift+l would type 'L')
            else:
                parts.append(k)
        out.append("+".join(parts))
    return out


@tool(
    description="Press a key or shortcut in the focused window, e.g. 'Enter', 'Escape', 'Tab', 'ctrl+l', "
                "'ctrl+shift+t', 'alt+F4', 'Down'. Several separated by spaces are pressed in order.",
    params={"keys": {"type": "string"}},
    permission="ask", available=_has_display,
)
def press_keys(ctx, keys: str) -> str:
    seq = normalize_keys(keys)
    if not seq:
        return "No keys given."
    backend().keys(seq)
    return f"Pressed {' '.join(seq)}."


@tool(
    description="Scroll the mouse wheel at the current pointer position (or at x,y).",
    params={"direction": {"type": "string", "enum": ["up", "down"]}, "amount": {"type": "integer"},
            "x": {"type": "integer"}, "y": {"type": "integer"}},
    permission="ask", available=_has_display,
)
def scroll(ctx, direction: str = "down", amount: int = 5, x: int | None = None, y: int | None = None) -> str:
    backend().scroll(direction, amount, x, y)
    return f"Scrolled {direction} {amount}."


def _windows() -> list[dict]:
    """[{id, cls, title}] of open windows."""
    return backend().windows()


@tool(
    description="List open windows (app and title) and which one is focused.",
    permission="auto", available=_has_display,
)
def list_windows(ctx) -> str:
    try:
        active = backend().active()
    except Exception:
        active = "?"
    rows = [f"- {w['title']}" + (f"  [{w['cls'].split('.')[-1]}]" if w["cls"] else "") for w in _windows()]
    return f"Focused: {active}\nOpen windows:\n" + ("\n".join(rows) or "(none)")


@tool(
    description="Bring a window to the front by app name or part of its title (e.g. 'firefox', 'Terminal', 'Inbox').",
    params={"title": {"type": "string", "description": "app name or words from the window title"}},
    permission="auto", available=_has_display,
)
def focus_window(ctx, title: str) -> str:
    import difflib
    q = title.lower().strip()
    wins = _windows()
    match = next((w for w in wins if q in w["title"].lower()), None) or \
        next((w for w in wins if q in w["cls"].lower()), None)
    if not match:
        close = difflib.get_close_matches(title, [w["title"] for w in wins], n=1, cutoff=0.4)
        match = next((w for w in wins if close and w["title"] == close[0]), None)
    if not match:
        return f"No window matching '{title}'. Open windows: " + "; ".join(w["title"][:50] for w in wins[:15])
    backend().activate(match)
    return f"Focused '{match['title']}'."


@tool(
    description="Read or set the clipboard text.",
    params={"set_text": {"type": "string", "description": "omit to read the clipboard"}},
    permission=lambda a: ("ask", "") if a.get("set_text") else ("auto", ""),
    available=lambda ctx: _has_display() if IS_WINDOWS else shutil.which("xclip") is not None,
)
def clipboard(ctx, set_text: str | None = None) -> str:
    if set_text is None:
        return backend().clip_get() or "(the clipboard is empty)"
    backend().clip_set(set_text)
    return "Clipboard set."
