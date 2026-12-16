import json

import anyio
import pytest

from fake_wda import FakeWDA
from ios_pilot import server


@pytest.fixture
def fake(monkeypatch):
    with FakeWDA() as f:
        monkeypatch.setenv("WDA_URL", f.url)
        monkeypatch.setenv("IOS_PILOT_SETTLE", "0")
        monkeypatch.delenv("IOS_PILOT_READONLY", raising=False)
        monkeypatch.delenv("IOS_PILOT_BLOCKED_APPS", raising=False)
        server._client = None
        yield f
        server._client = None


async def _call(name, args=None):
    from mcp import Client

    async with Client(server.mcp) as client:
        return await client.call_tool(name, args or {})


def call(name, args=None):
    return anyio.run(_call, name, args)


def text_of(result):
    return "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")


def test_lists_tools():
    async def go():
        from mcp import Client

        async with Client(server.mcp) as client:
            return await client.list_tools()

    names = {t.name for t in anyio.run(go).tools}
    for expected in ["screenshot", "describe_screen", "tap", "swipe", "type_text", "launch_app",
                     "tap_element", "open_url", "handle_alert", "device_status", "go_home"]:
        assert expected in names


def test_device_status(fake):
    r = call("device_status")
    info = json.loads(text_of(r))
    assert info["ios_version"] == "18.2"
    assert info["screen_points"] == {"width": 390, "height": 844}
    assert info["foreground_app"]["bundleId"] == "com.apple.Preferences"


def test_screenshot_is_scaled_to_points(fake):
    r = call("screenshot")
    images = [c for c in r.content if c.type == "image"]
    assert len(images) == 1 and images[0].mime_type == "image/jpeg"
    assert "390x844 points" in text_of(r)
    assert "Image pixels equal points" in text_of(r)


def test_describe_and_tap_element(fake):
    assert "Wi-Fi" in text_of(call("describe_screen"))
    assert "Tapped element" in text_of(call("tap_element", {"text": "wi-fi"}))
    assert ("POST", "/session/S1/element/E1/click", {}) in fake.calls
    r = call("tap_element", {"text": "Bluetooth"})
    assert r.is_error and "No visible element" in text_of(r)


def test_type_launch_and_scroll(fake):
    call("type_text", {"text": "hi", "submit": True})
    assert ("POST", "/session/S1/wda/keys", {"value": ["h", "i", "\n"]}) in fake.calls
    call("launch_app", {"bundle_id": "com.apple.Maps"})
    assert ("POST", "/session/S1/wda/apps/launch", {"bundleId": "com.apple.Maps"}) in fake.calls
    call("scroll", {"direction": "down"})
    acts = fake.calls[-1][2]["actions"][0]["actions"]
    assert acts[0]["y"] > acts[3]["y"]  # finger moves up to reveal content below


def test_alert(fake):
    data = json.loads(text_of(call("handle_alert")))
    assert data["buttons"] == ["Don't Allow", "Allow"]
    call("handle_alert", {"action": "accept", "button": "Allow"})
    assert ("POST", "/session/S1/alert/accept", {"name": "Allow"}) in fake.calls


def test_read_only_mode_blocks_actions(fake, monkeypatch):
    monkeypatch.setenv("IOS_PILOT_READONLY", "1")
    r = call("tap", {"x": 1, "y": 1})
    assert r.is_error and "read-only" in text_of(r)
    assert not call("describe_screen").is_error


def test_blocked_apps(fake, monkeypatch):
    monkeypatch.setenv("IOS_PILOT_BLOCKED_APPS", "com.bank.app, com.apple.MobileSMS")
    r = call("launch_app", {"bundle_id": "com.apple.mobilesms"})
    assert r.is_error and "blocked" in text_of(r)
