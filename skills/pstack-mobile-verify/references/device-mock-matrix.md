# Device Controller Mock Capability Matrix (Android vs iOS Simulator)

`pmv` refuses to silently fake unsupported mocks. Every capability below reflects real host behavior verified on macOS + Android SDK + Xcode `simctl`.

| Capability | Android Emulator (`google_apis`) | Android Emulator (`google_apis_playstore`) | iOS Simulator (`xcrun simctl`) |
| :--- | :--- | :--- | :--- |
| **Offline / Online network toggle** | Supported (`svc wifi/data` + `emu network speed none`) | Supported (`svc wifi/data` + `emu network speed none`) | **Unsupported natively** (shares macOS host network; use local proxy drop or Network Link Conditioner) |
| **Network speed / latency throttle** | Supported (`adb emu network speed / delay`) | Supported (`adb emu network speed / delay`) | **Unsupported natively** via `simctl` |
| **System wall-clock override** | **Supported** (`adb root` + `auto_time 0` + `date`) | **Blocked** (production build forbids `adb root`) | **Unsupported natively** (shares macOS host clock; use Tier 2 Clock DI hook) |
| **Accelerometer / Shake injection** | **Supported** (`adb emu sensor set acceleration`) | **Supported** (`adb emu sensor set acceleration`) | Not natively scriptable via `simctl` (use XCTest / UI menu Shake) |
| **Hardware volume / home / back keys** | **Supported** (`adb shell input keyevent`) | **Supported** (`adb shell input keyevent`) | Partial (`simctl` lacks arbitrary hardware volume key injection) |
| **Dynamic screen size & DPI override** | **Supported** (`adb shell wm size` / `wm density`) | **Supported** (`adb shell wm size` / `wm density`) | Create specific form factor via `simctl create` |
| **Create custom local virtual device** | **Supported** (`avdmanager create avd` + `config.ini`) | **Supported** (`avdmanager create avd` + `config.ini`) | **Supported** (`xcrun simctl create`) |
| **Deterministic sensor/audio probes** | **Supported** (`dumpsys sensorservice` / `dumpsys audio` / `uiautomator`) | **Supported** | Logs via `simctl spawn log stream` + screenshots |
