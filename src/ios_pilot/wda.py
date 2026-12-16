"""A small, dependency-free client for the WebDriverAgent (WDA) HTTP API.

WebDriverAgent is the open-source XCUITest server maintained by the Appium
project (https://github.com/appium/WebDriverAgent). Once it runs on an iPhone,
iPad or Simulator, it exposes an HTTP API (port 8100 by default) for taps,
swipes, typing, screenshots, the accessibility tree and app control.

All coordinates in this module are in *points*, the same unit WDA uses.
"""

from __future__ import annotations

import base64
import json
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any


try:  # Let MCP show our messages to the model instead of a generic error.
    from mcp.server.mcpserver.exceptions import ToolError as _ErrorBase
except ImportError:  # pragma: no cover - the client also works without the MCP SDK
    _ErrorBase = RuntimeError


class WDAError(_ErrorBase):
    """Raised when WebDriverAgent returns an error or cannot be reached."""


@dataclass
class UIElement:
    type: str
    label: str
    name: str
    value: str
    x: int
    y: int
    width: int
    height: int
    enabled: bool

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    def describe(self) -> str:
        text = self.label or self.name or self.value
        parts = [self.type.removeprefix("XCUIElementType")]
        if text:
            parts.append(json.dumps(text, ensure_ascii=False))
        if self.value and self.value != text:
            parts.append(f"value={json.dumps(self.value, ensure_ascii=False)}")
        cx, cy = self.center
        parts.append(f"center=({cx},{cy}) size={self.width}x{self.height}")
        if not self.enabled:
            parts.append("disabled")
        return " ".join(parts)


# Element types worth showing even when they carry no text.
_INTERACTIVE = {
    "Button", "TextField", "SecureTextField", "SearchField", "Switch", "Slider",
    "Cell", "Link", "Key", "Icon", "Tab", "SegmentedControl", "PickerWheel",
    "TextView", "Toggle", "MenuItem",
}

_SESSION_GONE = ("invalid session id", "session does not exist", "no such session")


class WDAClient:
    def __init__(self, base_url: str = "http://localhost:8100", timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._session_id: str | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ HTTP
    def _request(self, method: str, path: str, body: Any | None = None) -> Any:
        url = f"{self.base_url}{path}"
        data = None
        headers = {"Accept": "application/json"}
        if body is not None or method == "POST":
            data = json.dumps(body if body is not None else {}).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
            payload = _parse_json(raw)
            raise WDAError(_error_message(payload) or f"HTTP {e.code} from WebDriverAgent at {path}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise WDAError(
                f"Cannot reach WebDriverAgent at {self.base_url} ({e}). "
                "Is WDA running on the device, and is port 8100 forwarded? See docs/SETUP.md."
            ) from None
        payload = _parse_json(raw)
        if isinstance(payload, dict):
            err = _error_message(payload)
            if err:
                raise WDAError(err)
            return payload.get("value")
        return payload

    def _session_request(self, method: str, path: str, body: Any | None = None) -> Any:
        """Call a /session/{id}/... endpoint, creating or re-creating the session as needed."""
        for attempt in range(2):
            sid = self.session_id()
            try:
                return self._request(method, f"/session/{sid}{path}", body)
            except WDAError as e:
                if attempt == 0 and any(s in str(e).lower() for s in _SESSION_GONE):
                    with self._lock:
                        self._session_id = None
                    continue
                raise
        raise WDAError("unreachable")  # pragma: no cover

    def session_id(self) -> str:
        with self._lock:
            if self._session_id is None:
                value = self._request("POST", "/session", {"capabilities": {"alwaysMatch": {}}})
                sid = None
                if isinstance(value, dict):
                    sid = value.get("sessionId")
                if not sid:
                    raise WDAError("WebDriverAgent did not return a session id")
                self._session_id = sid
            return self._session_id

    # ---------------------------------------------------------------- status
    def status(self) -> dict:
        return self._request("GET", "/status") or {}

    def device_info(self) -> dict:
        return self._request("GET", "/wda/device/info") or {}

    def battery_info(self) -> dict:
        return self._session_request("GET", "/wda/batteryInfo") or {}

    def window_size(self) -> tuple[int, int]:
        v = self._session_request("GET", "/window/size") or {}
        return int(v.get("width", 0)), int(v.get("height", 0))

    def active_app(self) -> dict:
        return self._request("GET", "/wda/activeAppInfo") or {}

    def is_locked(self) -> bool:
        return bool(self._request("GET", "/wda/locked"))

    # ------------------------------------------------------------ screenshots
    def screenshot_png(self) -> bytes:
        b64 = self._request("GET", "/screenshot")
        if not isinstance(b64, str):
            raise WDAError("WebDriverAgent returned no screenshot data")
        return base64.b64decode(b64)

    def source_xml(self) -> str:
        v = self._request("GET", "/source")
        if not isinstance(v, str):
            raise WDAError("WebDriverAgent returned no UI tree")
        return v

    def ui_elements(self, include_all: bool = False) -> list[UIElement]:
        return parse_source(self.source_xml(), include_all=include_all)

    # ---------------------------------------------------------------- touches
    def _pointer(self, actions: list[dict]) -> None:
        self._session_request("POST", "/actions", {
            "actions": [{
                "type": "pointer",
                "id": "finger1",
                "parameters": {"pointerType": "touch"},
                "actions": actions,
            }]
        })

    def tap(self, x: float, y: float) -> None:
        self._pointer([
            {"type": "pointerMove", "duration": 0, "x": x, "y": y},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 50},
            {"type": "pointerUp", "button": 0},
        ])

    def double_tap(self, x: float, y: float) -> None:
        self._pointer([
            {"type": "pointerMove", "duration": 0, "x": x, "y": y},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 40},
            {"type": "pointerUp", "button": 0},
            {"type": "pause", "duration": 80},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 40},
            {"type": "pointerUp", "button": 0},
        ])

    def long_press(self, x: float, y: float, duration_ms: int = 1000) -> None:
        self._pointer([
            {"type": "pointerMove", "duration": 0, "x": x, "y": y},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": duration_ms},
            {"type": "pointerUp", "button": 0},
        ])

    def swipe(self, x1: float, y1: float, x2: float, y2: float, duration_ms: int = 300) -> None:
        self._pointer([
            {"type": "pointerMove", "duration": 0, "x": x1, "y": y1},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 50},
            {"type": "pointerMove", "duration": duration_ms, "x": x2, "y": y2},
            {"type": "pointerUp", "button": 0},
        ])

    # --------------------------------------------------------------- elements
    def find_elements(self, using: str, value: str) -> list[str]:
        found = self._session_request("POST", "/elements", {"using": using, "value": value}) or []
        ids = []
        for el in found:
            if isinstance(el, dict):
                eid = el.get("ELEMENT") or next((v for k, v in el.items() if k.startswith("element-")), None)
                if eid:
                    ids.append(eid)
        return ids

    def click_element(self, element_id: str) -> None:
        self._session_request("POST", f"/element/{element_id}/click")

    def element_rect(self, element_id: str) -> dict:
        return self._session_request("GET", f"/element/{element_id}/rect") or {}

    # ------------------------------------------------------------------ input
    def type_text(self, text: str) -> None:
        self._session_request("POST", "/wda/keys", {"value": list(text)})

    def press_button(self, name: str) -> None:
        self._session_request("POST", "/wda/pressButton", {"name": name})

    def home(self) -> None:
        self._request("POST", "/wda/homescreen")

    def lock(self) -> None:
        self._session_request("POST", "/wda/lock")

    def unlock(self) -> None:
        self._session_request("POST", "/wda/unlock")

    # ------------------------------------------------------------------- apps
    def launch_app(self, bundle_id: str) -> None:
        self._session_request("POST", "/wda/apps/launch", {"bundleId": bundle_id})

    def activate_app(self, bundle_id: str) -> None:
        self._session_request("POST", "/wda/apps/activate", {"bundleId": bundle_id})

    def terminate_app(self, bundle_id: str) -> bool:
        return bool(self._session_request("POST", "/wda/apps/terminate", {"bundleId": bundle_id}))

    def app_state(self, bundle_id: str) -> int:
        return int(self._session_request("POST", "/wda/apps/state", {"bundleId": bundle_id}) or 0)

    def open_url(self, url: str) -> None:
        self._session_request("POST", "/url", {"url": url})

    def siri(self, text: str) -> None:
        self._session_request("POST", "/wda/siri/activate", {"text": text})

    # ----------------------------------------------------------------- alerts
    def alert_text(self) -> str | None:
        try:
            return self._session_request("GET", "/alert/text")
        except WDAError as e:
            if "no such alert" in str(e).lower() or "alert is not present" in str(e).lower():
                return None
            raise

    def alert_buttons(self) -> list[str]:
        return self._session_request("GET", "/wda/alert/buttons") or []

    def accept_alert(self, button: str | None = None) -> None:
        self._session_request("POST", "/alert/accept", {"name": button} if button else {})

    def dismiss_alert(self, button: str | None = None) -> None:
        self._session_request("POST", "/alert/dismiss", {"name": button} if button else {})

    # -------------------------------------------------------------- clipboard
    def set_clipboard(self, text: str) -> None:
        self._session_request("POST", "/wda/setPasteboard", {
            "content": base64.b64encode(text.encode()).decode(),
            "contentType": "plaintext",
        })

    def get_clipboard(self) -> str:
        v = self._session_request("POST", "/wda/getPasteboard", {"contentType": "plaintext"})
        return base64.b64decode(v).decode(errors="replace") if v else ""


# ---------------------------------------------------------------------- helpers
def _parse_json(raw: bytes) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _error_message(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get("value")
    if isinstance(value, dict) and value.get("error"):
        msg = value.get("message") or ""
        return f"{value['error']}: {msg}".strip(": ")
    status = payload.get("status")
    if isinstance(status, int) and status != 0:
        return f"WebDriverAgent status {status}: {value}"
    return None


def parse_source(xml_text: str, include_all: bool = False) -> list[UIElement]:
    """Flatten WDA's XML accessibility tree into a list of visible, useful elements."""
    root = ET.fromstring(xml_text)
    out: list[UIElement] = []
    for node in root.iter():
        a = node.attrib
        if a.get("visible", "true") != "true":
            continue
        etype = a.get("type", node.tag)
        short = etype.removeprefix("XCUIElementType")
        label, name, value = a.get("label", ""), a.get("name", ""), a.get("value", "")
        try:
            w, h = int(float(a.get("width", 0))), int(float(a.get("height", 0)))
            x, y = int(float(a.get("x", 0))), int(float(a.get("y", 0)))
        except ValueError:
            continue
        if w <= 0 or h <= 0:
            continue
        if not include_all and not (label or name or value or short in _INTERACTIVE):
            continue
        if not include_all and short in {"Application", "Window", "Other"} and not label:
            continue
        out.append(UIElement(
            type=etype, label=label, name=name, value=value,
            x=x, y=y, width=w, height=h, enabled=a.get("enabled", "true") == "true",
        ))
    return out
