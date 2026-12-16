import pytest

from fake_wda import SOURCE, FakeWDA
from ios_pilot.wda import WDAClient, WDAError, parse_source


def test_parse_source_keeps_visible_useful_elements():
    els = parse_source(SOURCE)
    labels = [e.label for e in els]
    assert "Wi-Fi" in labels and "Airplane Mode" in labels
    assert "Hidden" not in labels
    wifi = next(e for e in els if e.label == "Wi-Fi")
    assert wifi.center == (195, 222)
    assert 'Button "Wi-Fi" value="Home" center=(195,222)' in wifi.describe()


def test_tap_sends_w3c_pointer_actions():
    with FakeWDA() as fake:
        c = WDAClient(fake.url)
        c.tap(10, 20)
        method, path, body = fake.calls[-1]
        assert (method, path) == ("POST", "/session/S1/actions")
        acts = body["actions"][0]["actions"]
        assert acts[0] == {"type": "pointerMove", "duration": 0, "x": 10, "y": 20}
        assert [a["type"] for a in acts] == ["pointerMove", "pointerDown", "pause", "pointerUp"]


def test_session_is_recreated_when_it_expires():
    with FakeWDA() as fake:
        c = WDAClient(fake.url)
        assert c.window_size() == (390, 844)
        fake.expire_next = True
        assert c.window_size() == (390, 844)
        assert c.session_id() == "S2"


def test_errors_are_readable():
    with FakeWDA() as fake:
        c = WDAClient(fake.url)
        with pytest.raises(WDAError, match="unknown command"):
            c._request("GET", "/nope")
    with pytest.raises(WDAError, match="Cannot reach WebDriverAgent"):
        WDAClient("http://127.0.0.1:9", timeout=2).status()


def test_clipboard_roundtrip():
    with FakeWDA() as fake:
        c = WDAClient(fake.url)
        c.set_clipboard("héllo")
        assert c.get_clipboard() == "héllo"
