"""A tiny in-process stand-in for WebDriverAgent, used by the tests."""

from __future__ import annotations

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

SOURCE = """<?xml version="1.0" encoding="UTF-8"?>
<XCUIElementTypeApplication type="XCUIElementTypeApplication" name="Settings" label="Settings" enabled="true" visible="true" x="0" y="0" width="390" height="844">
  <XCUIElementTypeWindow type="XCUIElementTypeWindow" enabled="true" visible="true" x="0" y="0" width="390" height="844">
    <XCUIElementTypeOther type="XCUIElementTypeOther" enabled="true" visible="true" x="0" y="0" width="390" height="844"/>
    <XCUIElementTypeButton type="XCUIElementTypeButton" name="Wi-Fi" label="Wi-Fi" value="Home" enabled="true" visible="true" x="16" y="200" width="358" height="44"/>
    <XCUIElementTypeSwitch type="XCUIElementTypeSwitch" name="Airplane Mode" label="Airplane Mode" value="0" enabled="true" visible="true" x="16" y="150" width="358" height="44"/>
    <XCUIElementTypeStaticText type="XCUIElementTypeStaticText" name="Hidden" label="Hidden" enabled="true" visible="false" x="0" y="900" width="10" height="10"/>
  </XCUIElementTypeWindow>
</XCUIElementTypeApplication>"""


def _png(w: int = 1170, h: int = 2532) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (30, 120, 200)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


class FakeWDA:
    def __init__(self):
        self.calls: list[tuple[str, str, object]] = []
        self.session = "S1"
        self.expire_next = False
        self.png = _png()
        self.pasteboard = ""
        handler = self._make_handler()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()

    def respond(self, method, path, body):
        self.calls.append((method, path, body))
        s = f"/session/{self.session}"
        if path.startswith("/session/") and not path.startswith(s) and path != "/session":
            return 404, {"value": {"error": "invalid session id", "message": "Session does not exist"}}
        if self.expire_next and path.startswith(s):
            self.expire_next = False
            self.session = "S2"
            return 404, {"value": {"error": "invalid session id", "message": "gone"}}
        routes = {
            ("GET", "/status"): {"ready": True, "os": {"version": "18.2"}},
            ("POST", "/session"): {"sessionId": self.session, "capabilities": {}},
            ("GET", "/screenshot"): self.png,
            ("GET", "/source"): SOURCE,
            ("GET", "/wda/device/info"): {"model": "iPhone", "name": "Test iPhone"},
            ("GET", "/wda/activeAppInfo"): {"bundleId": "com.apple.Preferences"},
            ("GET", "/wda/locked"): False,
            ("POST", "/wda/homescreen"): None,
            ("GET", s + "/window/size"): {"width": 390, "height": 844},
            ("GET", s + "/wda/batteryInfo"): {"level": 0.8, "state": 2},
            ("POST", s + "/actions"): None,
            ("POST", s + "/wda/keys"): None,
            ("POST", s + "/wda/pressButton"): None,
            ("POST", s + "/wda/apps/launch"): None,
            ("POST", s + "/wda/apps/activate"): None,
            ("POST", s + "/wda/apps/terminate"): True,
            ("POST", s + "/wda/apps/state"): 4,
            ("POST", s + "/url"): None,
            ("POST", s + "/element/E1/click"): None,
            ("GET", s + "/alert/text"): "Allow Notifications?",
            ("GET", s + "/wda/alert/buttons"): ["Don't Allow", "Allow"],
            ("POST", s + "/alert/accept"): None,
            ("POST", s + "/wda/getPasteboard"): base64.b64encode(self.pasteboard.encode()).decode(),
        }
        if (method, path) == ("POST", s + "/elements"):
            if "wi-fi" in body.get("value", "").lower():
                return 200, {"value": [{"ELEMENT": "E1", "element-6066-11e4-a52e-4f735466cecf": "E1"}]}
            return 200, {"value": []}
        if (method, path) == ("POST", s + "/wda/setPasteboard"):
            self.pasteboard = base64.b64decode(body["content"]).decode()
            return 200, {"value": None}
        if (method, path) in routes:
            return 200, {"value": routes[(method, path)], "sessionId": self.session}
        return 404, {"value": {"error": "unknown command", "message": f"{method} {path}"}}

    def _make_handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                code, payload = fake.respond(method, self.path, body)
                data = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._do("GET")

            def do_POST(self):
                self._do("POST")

        return H
