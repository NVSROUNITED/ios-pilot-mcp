"""MCP server exposing iPhone / iPad / Simulator control as tools for Claude."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import time
from typing import Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ToolAnnotations

from ios_pilot import __version__
from ios_pilot.wda import WDAClient, WDAError

INSTRUCTIONS = """\
You are controlling a real iOS device (or Simulator) for the user.

How to work:
1. Call `screenshot` (to see the screen) or `describe_screen` (to get a text list of
   on-screen elements with tap coordinates) before acting, and again after acting to check
   the result. Coordinates are in points, matching the screenshot's pixel grid.
2. Prefer `tap_element` with visible text over guessing coordinates.
3. To type, tap a text field first so the keyboard is up, then call `type_text`.
4. Open apps with `launch_app` (bundle id) or `open_url` (deep links like `tel:`, `maps:`,
   `https://`).

Safety: only do what the user asked. Before sending messages, emails or payments, making
calls, deleting data, changing security settings or buying anything, stop and confirm
with the user, even if they asked earlier in general terms. Never enter passwords or
passcodes that the user has not typed for this exact purpose.
"""

COMMON_APPS = (
    "Common bundle ids: Settings com.apple.Preferences, Safari com.apple.mobilesafari, "
    "Messages com.apple.MobileSMS, Phone com.apple.mobilephone, Mail com.apple.mobilemail, "
    "Camera com.apple.camera, Photos com.apple.mobileslideshow, Maps com.apple.Maps, "
    "Calendar com.apple.mobilecal, Notes com.apple.mobilenotes, Reminders com.apple.reminders, "
    "Clock com.apple.mobiletimer, App Store com.apple.AppStore, Music com.apple.Music, "
    "Files com.apple.DocumentsApp, Weather com.apple.weather, Calculator com.apple.calculator."
)

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
ACT = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
RISKY = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)

mcp = MCPServer(
    name="ios-pilot",
    title="iOS Pilot",
    description="See and control an iPhone, iPad or iOS Simulator through WebDriverAgent.",
    instructions=INSTRUCTIONS,
    version=__version__,
)

_client: WDAClient | None = None


def client() -> WDAClient:
    global _client
    if _client is None:
        _client = WDAClient(
            os.environ.get("WDA_URL", "http://localhost:8100"),
            timeout=float(os.environ.get("WDA_TIMEOUT", "30")),
        )
    return _client


def _read_only() -> bool:
    return os.environ.get("IOS_PILOT_READONLY", "").lower() in {"1", "true", "yes"}


def _blocked_apps() -> set[str]:
    raw = os.environ.get("IOS_PILOT_BLOCKED_APPS", "")
    return {b.strip().lower() for b in raw.split(",") if b.strip()}


def _guard_action() -> None:
    if _read_only():
        raise WDAError("iOS Pilot is in read-only mode (IOS_PILOT_READONLY=1); actions are disabled.")


def _guard_app(bundle_id: str) -> None:
    _guard_action()
    if bundle_id.lower() in _blocked_apps():
        raise WDAError(f"{bundle_id} is on the blocked list (IOS_PILOT_BLOCKED_APPS).")


def _settle(seconds: float = 0.4) -> None:
    time.sleep(float(os.environ.get("IOS_PILOT_SETTLE", seconds)))


# ============================================================== looking at the screen
@mcp.tool(annotations=READ)
def device_status() -> str:
    """Check the connection and report device model, iOS version, screen size, lock state,
    battery and the app in the foreground. Call this first to confirm the phone is reachable."""
    c = client()
    status = c.status()
    info: dict = {"wda_url": c.base_url, "wda_ready": bool(status.get("ready", True))}
    os_info = status.get("os") or {}
    info["ios_version"] = os_info.get("version")
    for key, fn in (
        ("device", c.device_info),
        ("screen_points", lambda: dict(zip(("width", "height"), c.window_size()))),
        ("locked", c.is_locked),
        ("battery", c.battery_info),
        ("foreground_app", c.active_app),
    ):
        try:
            info[key] = fn()
        except WDAError as e:
            info[key] = f"unavailable ({e})"
    info["read_only_mode"] = _read_only()
    return json.dumps(info, indent=2, default=str)


@mcp.tool(annotations=READ)
def screenshot(max_side: int = 1000) -> list:
    """Take a screenshot of the device. The image is scaled to the screen size in points,
    so a pixel (x, y) in the image is the point (x, y) to pass to `tap` and `swipe`.
    `max_side` caps the longest edge; if it scales the image further, the reply says
    by how much so coordinates can be converted."""
    from PIL import Image as PILImage

    c = client()
    png = c.screenshot_png()
    img = PILImage.open(io.BytesIO(png)).convert("RGB")
    try:
        pw, ph = c.window_size()
    except WDAError:
        pw, ph = img.size
    if pw <= 0 or ph <= 0:
        pw, ph = img.size
    # Match orientation of the captured image.
    if (img.width > img.height) != (pw > ph):
        pw, ph = ph, pw
    scale = 1.0
    if max(pw, ph) > max_side:
        scale = max_side / max(pw, ph)
    out_w, out_h = max(1, round(pw * scale)), max(1, round(ph * scale))
    img = img.resize((out_w, out_h), PILImage.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75)
    note = f"Screen is {pw}x{ph} points. Image is {out_w}x{out_h}."
    if scale != 1.0:
        note += f" Divide image coordinates by {scale:.4f} to get points."
    else:
        note += " Image pixels equal points."
    return [Image(data=buf.getvalue(), format="jpeg"), note]


@mcp.tool(annotations=READ)
def describe_screen(include_all: bool = False, max_elements: int = 150) -> str:
    """List the visible on-screen elements (buttons, text, fields, cells, switches...) with
    their text and center point, from the accessibility tree. Faster and more precise than a
    screenshot for finding what to tap. Set include_all to also list unlabeled containers."""
    els = client().ui_elements(include_all=include_all)
    if not els:
        return "No visible elements found. Try `screenshot` instead."
    lines = [f"{i}. {el.describe()}" for i, el in enumerate(els[:max_elements], 1)]
    if len(els) > max_elements:
        lines.append(f"... {len(els) - max_elements} more (raise max_elements to see them)")
    return "\n".join(lines)


# ======================================================================== touching
@mcp.tool(annotations=ACT)
def tap(x: float, y: float) -> str:
    """Tap the screen at (x, y) in points."""
    _guard_action()
    client().tap(x, y)
    _settle()
    return f"Tapped ({x}, {y})."


@mcp.tool(annotations=ACT)
def double_tap(x: float, y: float) -> str:
    """Double-tap the screen at (x, y) in points (for example to zoom in Maps or Photos)."""
    _guard_action()
    client().double_tap(x, y)
    _settle()
    return f"Double-tapped ({x}, {y})."


@mcp.tool(annotations=ACT)
def long_press(x: float, y: float, duration_ms: int = 1000) -> str:
    """Touch and hold at (x, y) in points, for context menus or to rearrange icons."""
    _guard_action()
    client().long_press(x, y, duration_ms)
    _settle()
    return f"Long-pressed ({x}, {y}) for {duration_ms} ms."


@mcp.tool(annotations=ACT)
def swipe(x1: float, y1: float, x2: float, y2: float, duration_ms: int = 300) -> str:
    """Drag a finger from (x1, y1) to (x2, y2) in points. Use a short duration (150-300 ms)
    for a flick and a long one (800+ ms) for a slow drag."""
    _guard_action()
    client().swipe(x1, y1, x2, y2, duration_ms)
    _settle()
    return f"Swiped from ({x1}, {y1}) to ({x2}, {y2})."


@mcp.tool(annotations=ACT)
def scroll(direction: Literal["up", "down", "left", "right"], amount: float = 0.5) -> str:
    """Scroll the content in the middle of the screen. "down" reveals content further down
    the page (the finger moves up). `amount` is the fraction of the screen to move (0.1-0.9)."""
    _guard_action()
    c = client()
    w, h = c.window_size()
    amount = min(max(amount, 0.1), 0.9)
    cx, cy = w / 2, h / 2
    dx, dy = w * amount / 2, h * amount / 2
    start, end = {
        "down": ((cx, cy + dy), (cx, cy - dy)),
        "up": ((cx, cy - dy), (cx, cy + dy)),
        "right": ((cx + dx, cy), (cx - dx, cy)),
        "left": ((cx - dx, cy), (cx + dx, cy)),
    }[direction]
    c.swipe(*start, *end, duration_ms=400)
    _settle()
    return f"Scrolled {direction}."


@mcp.tool(annotations=ACT)
def tap_element(text: str, exact: bool = False, index: int = 0) -> str:
    """Find a visible element whose label, name or value matches `text` and tap it.
    Matching ignores case; with exact=False a partial match is accepted. If several match,
    `index` picks which one (0 is the first, top-to-bottom)."""
    _guard_action()
    c = client()
    needle = text.replace("\\", "\\\\").replace("'", "\\'")
    if exact:
        pred = f"(label ==[c] '{needle}' OR name ==[c] '{needle}' OR value ==[c] '{needle}') AND visible == 1"
    else:
        pred = f"(label CONTAINS[c] '{needle}' OR name CONTAINS[c] '{needle}' OR value CONTAINS[c] '{needle}') AND visible == 1"
    ids = c.find_elements("predicate string", pred)
    if not ids:
        raise WDAError(f"No visible element matching {text!r}. Use describe_screen to see what is on screen.")
    if index >= len(ids):
        raise WDAError(f"Only {len(ids)} element(s) match {text!r}; index {index} is out of range.")
    c.click_element(ids[index])
    _settle()
    return f"Tapped element matching {text!r} ({index + 1} of {len(ids)} matches)."


# ========================================================================== typing
@mcp.tool(annotations=ACT)
def type_text(text: str, submit: bool = False) -> str:
    """Type text into the focused field (tap a field first so the keyboard is showing).
    Set submit=True to press Return afterwards (search, send in some apps, go)."""
    _guard_action()
    client().type_text(text + ("\n" if submit else ""))
    _settle()
    return f"Typed {len(text)} characters" + (" and pressed Return." if submit else ".")


@mcp.tool(annotations=ACT)
def press_button(button: Literal["home", "volume_up", "volume_down"]) -> str:
    """Press a hardware button. (The side/power button is not available; use lock_device.)"""
    _guard_action()
    name = {"home": "home", "volume_up": "volumeUp", "volume_down": "volumeDown"}[button]
    client().press_button(name)
    _settle()
    return f"Pressed {button}."


@mcp.tool(annotations=ACT)
def go_home() -> str:
    """Go to the Home Screen."""
    _guard_action()
    client().home()
    _settle()
    return "On the Home Screen."


@mcp.tool(annotations=ACT)
def lock_device() -> str:
    """Lock the screen."""
    _guard_action()
    client().lock()
    return "Device locked."


@mcp.tool(annotations=ACT)
def unlock_device() -> str:
    """Wake and unlock the screen. Works only when no passcode is required (or the device is
    already authenticated); this tool never enters a passcode."""
    _guard_action()
    c = client()
    c.unlock()
    _settle(0.8)
    return "Device unlocked." if not c.is_locked() else "Screen is awake but still locked (passcode required)."


# ============================================================================ apps
@mcp.tool(annotations=ACT, description="Launch an app by bundle id (it restarts if already running). " + COMMON_APPS)
def launch_app(bundle_id: str) -> str:
    _guard_app(bundle_id)
    client().launch_app(bundle_id)
    _settle(1.0)
    return f"Launched {bundle_id}."


@mcp.tool(annotations=ACT)
def switch_to_app(bundle_id: str) -> str:
    """Bring an app to the foreground without restarting it (launches it if not running)."""
    _guard_app(bundle_id)
    client().activate_app(bundle_id)
    _settle(0.8)
    return f"{bundle_id} is in the foreground."


@mcp.tool(annotations=RISKY)
def close_app(bundle_id: str) -> str:
    """Force-quit an app. Unsaved work in that app may be lost."""
    _guard_action()
    closed = client().terminate_app(bundle_id)
    return f"Closed {bundle_id}." if closed else f"{bundle_id} was not running."


@mcp.tool(annotations=READ)
def app_state(bundle_id: str) -> str:
    """Report whether an app is not installed, not running, in the background or in the foreground."""
    state = client().app_state(bundle_id)
    names = {0: "unknown or not installed", 1: "not running", 2: "running in background (suspended)",
             3: "running in background", 4: "running in foreground"}
    return f"{bundle_id}: {names.get(state, state)}"


@mcp.tool(annotations=READ)
def list_apps() -> str:
    """List apps installed on the device with their bundle ids. Needs Xcode command line tools
    on this Mac; uses `xcrun devicectl` for a real device (set IOS_UDID) or `xcrun simctl`
    for the booted Simulator."""
    if not shutil.which("xcrun"):
        return "list_apps needs Xcode on macOS (xcrun not found). " + COMMON_APPS
    udid = os.environ.get("IOS_UDID", "").strip()
    try:
        if udid and os.environ.get("IOS_SIMULATOR", "").lower() not in {"1", "true", "yes"}:
            out = subprocess.run(
                ["xcrun", "devicectl", "device", "info", "apps", "--device", udid, "--json-output", "-"],
                capture_output=True, text=True, timeout=60, check=True,
            ).stdout
            start = out.find("{")
            data = json.loads(out[start:]) if start >= 0 else {}
            apps = [(a.get("name", "?"), a.get("bundleIdentifier", "?"))
                    for a in data.get("result", {}).get("apps", [])]
        else:
            plist = subprocess.run(["xcrun", "simctl", "listapps", udid or "booted"],
                                   capture_output=True, timeout=60, check=True).stdout
            js = subprocess.run(["plutil", "-convert", "json", "-o", "-", "-"], input=plist,
                                capture_output=True, timeout=30, check=True).stdout
            data = json.loads(js)
            apps = [(v.get("CFBundleDisplayName") or v.get("CFBundleName") or k, k) for k, v in data.items()]
    except (subprocess.SubprocessError, ValueError, OSError) as e:
        return f"Could not list apps ({e}). " + COMMON_APPS
    apps.sort(key=lambda a: str(a[0]).lower())
    return "\n".join(f"{name}: {bid}" for name, bid in apps) or "No apps found."


@mcp.tool(annotations=ACT)
def open_url(url: str) -> str:
    """Open a URL or deep link on the device: web pages (https://...), phone calls (tel:),
    texts (sms:), mail (mailto:), maps (maps://?q=...), settings (app-settings:) or any app's
    custom scheme. Calls and messages still need a confirming tap, and you must ask the user
    before making that tap."""
    _guard_action()
    client().open_url(url)
    _settle(1.0)
    return f"Opened {url}."


@mcp.tool(annotations=ACT)
def ask_siri(command: str) -> str:
    """Send a typed command to Siri, for example "set a timer for 10 minutes" or
    "turn on Do Not Disturb". Siri must be enabled on the device."""
    _guard_action()
    client().siri(command)
    _settle(2.0)
    return f"Sent to Siri: {command!r}. Take a screenshot to see the answer."


# ========================================================================== alerts
@mcp.tool(annotations=ACT)
def handle_alert(action: Literal["read", "accept", "dismiss"] = "read", button: str | None = None) -> str:
    """Read or answer a system alert (permission prompts, confirmations). "read" returns the
    text and button names; "accept"/"dismiss" press the default buttons, or the named `button`."""
    c = client()
    text = c.alert_text()
    if text is None:
        return "No alert is showing."
    if action == "read":
        try:
            buttons = c.alert_buttons()
        except WDAError:
            buttons = []
        return json.dumps({"text": text, "buttons": buttons}, ensure_ascii=False)
    _guard_action()
    (c.accept_alert if action == "accept" else c.dismiss_alert)(button)
    _settle()
    return f"Alert {action}ed" + (f" with {button!r}." if button else ".")


# ======================================================================= clipboard
@mcp.tool(annotations=ACT)
def set_clipboard(text: str) -> str:
    """Put text on the device clipboard (then long-press a field and choose Paste)."""
    _guard_action()
    client().set_clipboard(text)
    return "Clipboard set."


@mcp.tool(annotations=READ)
def get_clipboard() -> str:
    """Read text from the device clipboard. iOS may only allow this while WebDriverAgent is
    in the foreground, so it can come back empty."""
    return client().get_clipboard() or "(clipboard is empty or not readable)"


@mcp.tool(annotations=READ)
def wait(seconds: float = 1.0) -> str:
    """Wait for animations, loading or network (max 30 seconds)."""
    seconds = min(max(seconds, 0.0), 30.0)
    time.sleep(seconds)
    return f"Waited {seconds:g} s."


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
