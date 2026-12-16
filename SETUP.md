# Setting up WebDriverAgent

iOS Pilot needs [WebDriverAgent](https://github.com/appium/WebDriverAgent) (WDA) running on the device. WDA is a test runner that Xcode installs on the iPhone; it exposes an HTTP API on port 8100.

## Option A: iOS Simulator (easiest, good for trying it out)

```bash
# Boot a simulator
xcrun simctl list devices available | grep iPhone
xcrun simctl boot "iPhone 16"
open -a Simulator

# Build and run WDA on it
git clone https://github.com/appium/WebDriverAgent.git
cd WebDriverAgent
xcodebuild -project WebDriverAgent.xcodeproj -scheme WebDriverAgentRunner \
  -destination "platform=iOS Simulator,name=iPhone 16" test
```

When the log shows `ServerURLHere->http://...:8100<-ServerURLHere`, WDA is ready. The Simulator shares your Mac's network, so `WDA_URL=http://localhost:8100` works without port forwarding.

## Option B: real iPhone or iPad

### 1. Prepare the device
1. Connect it to the Mac with a cable and tap **Trust This Computer**.
2. iOS 16+: Settings > Privacy & Security > **Developer Mode** > On, then restart.
3. Find its UDID: `xcrun xctrace list devices` (or Finder > device > click the serial number).

### 2. Sign WebDriverAgent
1. `git clone https://github.com/appium/WebDriverAgent.git` and open `WebDriverAgent.xcodeproj`.
2. Select the **WebDriverAgentRunner** target > **Signing & Capabilities**.
3. Tick **Automatically manage signing** and choose your **Team** (add your Apple ID under Xcode > Settings > Accounts if needed; a free account works).
4. Change the **Bundle Identifier** to something unique, e.g. `com.yourname.WebDriverAgentRunner`.
5. Do the same for the **WebDriverAgentLib** target if Xcode complains.

### 3. Run it

```bash
cd WebDriverAgent
xcodebuild -project WebDriverAgent.xcodeproj -scheme WebDriverAgentRunner \
  -destination "id=<YOUR_DEVICE_UDID>" test
```

The first time, the phone will refuse to open the app. Go to Settings > General > **VPN & Device Management**, trust your developer certificate, and run the command again.

Keep this terminal open: WDA runs as long as the `xcodebuild test` command does.

### 4. Forward the port (USB)

```bash
brew install libimobiledevice
iproxy 8100 8100
```

Keep this running too. Now `curl http://localhost:8100/status` should return `"ready": true`.

**Over Wi-Fi instead:** skip `iproxy` and set `WDA_URL=http://<iphone-ip>:8100` (the IP is in Settings > Wi-Fi > (i)). The Mac and phone must be on the same network.

## Tips

- A free Apple ID signature expires after **7 days**; rebuild WDA when it stops launching.
- Disable Auto-Lock (Settings > Display & Brightness > Auto-Lock > Never) while automating, since `unlock_device` can't type a passcode.
- If an `xcodebuild` run fails with a signing error, open the project in Xcode once and fix the red items under Signing & Capabilities.
- Appium users: if you already run Appium's XCUITest driver, WDA is already on port 8100 and iOS Pilot can share it.
