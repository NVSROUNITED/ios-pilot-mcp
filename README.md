# iOS Pilot MCP

**Let Claude see and control your iPhone, iPad or iOS Simulator.**

iOS Pilot is a [Model Context Protocol](https://modelcontextprotocol.io) server. Once you connect it to Claude (Claude Desktop, Claude Code, or any MCP client), you can say things like:

> "Open Settings and turn on Dark Mode."
> "Find the cheapest coffee shop near me in Maps."
> "Set a timer for 10 minutes."
> "Open Safari, search for tomorrow's weather in Paris and tell me what it says."

Claude takes screenshots, reads the on-screen elements, then taps, swipes and types on the device until the job is done.

It talks to the phone through [WebDriverAgent](https://github.com/appium/WebDriverAgent) (WDA), Apple's XCUITest framework wrapped in a small HTTP server by the Appium project. That is the same proven approach used by Appium and most iOS test tools, and it needs **no jailbreak**.

```
Claude  ──MCP──▶  ios-pilot-mcp (your Mac)  ──HTTP :8100──▶  WebDriverAgent (on the iPhone)
```

## What Claude can do

| Tool | What it does |
| --- | --- |
| `device_status` | Model, iOS version, screen size, lock state, battery, foreground app |
| `screenshot` | Screenshot scaled to screen points, so image pixels map straight to tap coordinates |
| `describe_screen` | Text list of visible buttons, fields, switches and labels with their center points |
| `tap`, `double_tap`, `long_press` | Touch at a point |
| `swipe`, `scroll` | Drag gestures and page scrolling |
| `tap_element` | Tap an element by its visible text ("Wi-Fi", "Send", "Allow") |
| `type_text` | Type into the focused field, optionally pressing Return |
| `press_button`, `go_home` | Home and volume buttons |
| `lock_device`, `unlock_device` | Lock, or wake and unlock when no passcode is needed |
| `launch_app`, `switch_to_app`, `close_app`, `app_state` | App control by bundle id |
| `list_apps` | Installed apps and bundle ids (via Xcode's `devicectl` / `simctl`) |
| `open_url` | Web pages and deep links (`tel:`, `sms:`, `maps://`, app schemes) |
| `ask_siri` | Send a typed command to Siri |
| `handle_alert` | Read, accept or dismiss permission prompts and alerts |
| `set_clipboard`, `get_clipboard` | Device clipboard |
| `wait` | Pause for loading and animations |

## Requirements

- A **Mac** with **Xcode** (WebDriverAgent has to be built and signed with Xcode; a free Apple ID works).
- **Python 3.10+**.
- An iPhone/iPad connected by USB (or on the same Wi-Fi), **or** an iOS Simulator.

## Quick start

### 1. Run WebDriverAgent on the device

Full walkthrough with screenshots of each step: **[docs/SETUP.md](docs/SETUP.md)**. The short version:

```bash
git clone https://github.com/appium/WebDriverAgent.git
cd WebDriverAgent
# Real device: open WebDriverAgent.xcodeproj once, set your Team under Signing for
# WebDriverAgentRunner, and change its bundle id to something unique.
xcodebuild -project WebDriverAgent.xcodeproj -scheme WebDriverAgentRunner \
  -destination "id=<YOUR_DEVICE_UDID>" test
```

Leave that running. For a USB device, forward the port in another terminal:

```bash
brew install libimobiledevice
iproxy 8100 8100
```

Check it: `curl http://localhost:8100/status` should print JSON with `"ready": true`.

### 2. Install iOS Pilot

```bash
pip install git+https://github.com/<your-username>/ios-pilot-mcp.git
# or, from a clone:  pip install .
```

### 3. Connect it to Claude

**Claude Desktop**: edit `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ios-pilot": {
      "command": "ios-pilot-mcp",
      "env": {
        "WDA_URL": "http://localhost:8100"
      }
    }
  }
}
```

Use the full path from `which ios-pilot-mcp` if Claude can't find the command. Restart Claude Desktop.

**Claude Code**:

```bash
claude mcp add ios-pilot -e WDA_URL=http://localhost:8100 -- ios-pilot-mcp
```

Then ask Claude: *"Check my iPhone status and take a screenshot."*

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `WDA_URL` | `http://localhost:8100` | Where WebDriverAgent is listening. Use `http://<phone-ip>:8100` for Wi-Fi. |
| `WDA_TIMEOUT` | `30` | HTTP timeout in seconds. |
| `IOS_PILOT_READONLY` | off | `1` lets Claude look (screenshots, element list, status) but not touch anything. |
| `IOS_PILOT_BLOCKED_APPS` | empty | Comma-separated bundle ids Claude may not open, e.g. your banking apps. |
| `IOS_PILOT_SETTLE` | per tool | Seconds to wait after each action for the UI to settle. |
| `IOS_UDID` | empty | Device UDID, used by `list_apps`. |
| `IOS_SIMULATOR` | off | `1` makes `list_apps` use `simctl` with `IOS_UDID`. |

## Safety

This tool gives an AI real control of a phone, so:

- The server tells Claude to **confirm with you before** sending messages or email, calling, paying, buying, deleting data or changing security settings.
- It **never enters passcodes**: `unlock_device` only works when no passcode is required.
- Use `IOS_PILOT_READONLY=1` and `IOS_PILOT_BLOCKED_APPS` to limit what it can do.
- Tools are labeled with MCP annotations (read-only vs. acting vs. destructive) so clients can ask for approval on actions.
- WDA listens without authentication. Keep port 8100 on localhost or a network you trust.

You are responsible for how you use it. Don't use it on a device you don't own or aren't allowed to automate.

## Troubleshooting

- **"Cannot reach WebDriverAgent"**: WDA isn't running, or `iproxy 8100 8100` isn't running for a USB device. Try `curl http://localhost:8100/status`.
- **"Untrusted Developer" on the phone**: Settings > General > VPN & Device Management > trust your Apple ID.
- **WDA stops after 7 days**: apps signed with a free Apple ID expire after a week. Rebuild.
- **Typing does nothing**: tap the text field first so the keyboard is showing.
- **Taps land in the wrong place**: use coordinates from `screenshot` (points) or `describe_screen`, not from a full-resolution screenshot you took elsewhere.
- **iOS 17+ real devices**: enable Developer Mode (Settings > Privacy & Security > Developer Mode).

## Development

```bash
pip install -e ".[dev]"
pytest
```

The tests run against a fake WebDriverAgent (`tests/fake_wda.py`), so no device is needed.

## How it works

`src/ios_pilot/wda.py` is a small, dependency-free WebDriverAgent HTTP client (session handling, W3C pointer actions for touches, accessibility-tree parsing). `src/ios_pilot/server.py` exposes it as MCP tools with the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk).

## License

MIT. See [LICENSE](LICENSE). Not affiliated with Apple or Anthropic. iPhone, iPad and iOS are trademarks of Apple Inc.
