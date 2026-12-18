"""See the screen (local vision model) and control mouse/keyboard (xdotool, X11)."""
import base64
import io
import re
import shutil
import subprocess

from . import tool


GUIDE = (
    "Screen control is a LAST resort: slow and can miss. Use it only for things with no command-line/file "
    "route (operating a GUI app). Pattern: look_at_screen → focus_window/press_keys (keyboard shortcuts "
    "first) → click_on only if needed → look_at_screen again to check it worked."
)
UNAVAILABLE = "Screen control needs an X11 desktop session and xdotool (run install.sh)."

def _has_display(ctx) -> bool:
    import os
    return bool(os.environ.get("DISPLAY")) and shutil.which("xdotool") is not None


def _xdo(*args) -> str:
    p = subprocess.run(["xdotool", *map(str, args)], capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or f"xdotool {args[0]} failed")
    return p.stdout.strip()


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
    description="Click at absolute screen coordinates.",
    params={"x": {"type": "integer"}, "y": {"type": "integer"}, "double": {"type": "boolean"},
            "button": {"type": "string", "enum": ["left", "right", "middle"]}},
    permission="ask", available=_has_display,
)
def click(ctx, x: int, y: int, double: bool = False, button: str = "left") -> str:
    b = {"left": 1, "middle": 2, "right": 3}.get(button, 1)
    _xdo("mousemove", "--sync", int(x), int(y))
    _xdo("click", *(["--repeat", 2] if double else []), b)
    return f"{'Double-c' if double else 'C'}licked {button} at ({x}, {y})."


@tool(
    description="Type text into the focused window, as if from the keyboard.",
    params={"text": {"type": "string"}},
    permission="ask", available=_has_display,
)
def type_text(ctx, text: str) -> str:
    _xdo("type", "--delay", 8, "--clearmodifiers", "--", text)
    return f"Typed {len(text)} characters."


@tool(
    description="Press a key or shortcut in the focused window. xdotool names: 'Return', 'Escape', 'Tab', "
                "'ctrl+l', 'ctrl+shift+t', 'alt+F4', 'super', 'Down'. Several separated by spaces are pressed in order.",
    params={"keys": {"type": "string"}},
    permission="ask", available=_has_display,
)
def press_keys(ctx, keys: str) -> str:
    _xdo("key", "--clearmodifiers", *keys.split())
    return f"Pressed {keys}."


@tool(
    description="Scroll the mouse wheel at the current pointer position (or at x,y).",
    params={"direction": {"type": "string", "enum": ["up", "down"]}, "amount": {"type": "integer"},
            "x": {"type": "integer"}, "y": {"type": "integer"}},
    permission="ask", available=_has_display,
)
def scroll(ctx, direction: str = "down", amount: int = 5, x: int | None = None, y: int | None = None) -> str:
    if x is not None and y is not None:
        _xdo("mousemove", "--sync", x, y)
    _xdo("click", "--repeat", max(1, int(amount)), 4 if direction == "up" else 5)
    return f"Scrolled {direction} {amount}."


@tool(
    description="List open windows (id, desktop, title) and which one is focused.",
    permission="auto", available=_has_display,
)
def list_windows(ctx) -> str:
    active = ""
    try:
        active = _xdo("getactivewindow", "getwindowname")
    except RuntimeError:
        pass
    if shutil.which("wmctrl"):
        out = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True).stdout.strip()
    else:
        ids = _xdo("search", "--onlyvisible", "--name", ".").split()
        out = "\n".join(f"{i}  {_xdo('getwindowname', i)}" for i in ids[:40])
    return f"Focused: {active}\n{out}"


@tool(
    description="Bring a window to the front by (part of) its title.",
    params={"title": {"type": "string"}},
    permission="auto", available=_has_display,
)
def focus_window(ctx, title: str) -> str:
    ids = _xdo("search", "--onlyvisible", "--name", re.escape(title)).split()
    if not ids:
        return f"No window matching '{title}'."
    _xdo("windowactivate", "--sync", ids[-1])
    return f"Focused '{_xdo('getwindowname', ids[-1])}'."


@tool(
    description="Read or set the clipboard text.",
    params={"set_text": {"type": "string", "description": "omit to read the clipboard"}},
    permission=lambda a: ("ask", "") if a.get("set_text") else ("auto", ""),
    available=lambda ctx: shutil.which("xclip") is not None,
)
def clipboard(ctx, set_text: str | None = None) -> str:
    if set_text is None:
        return subprocess.run(["xclip", "-o", "-selection", "clipboard"], capture_output=True, text=True).stdout
    subprocess.run(["xclip", "-selection", "clipboard"], input=set_text, text=True, check=True)
    return "Clipboard set."
