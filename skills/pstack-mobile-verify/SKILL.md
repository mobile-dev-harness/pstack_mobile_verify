---
name: pstack-mobile-verify
description: "End-to-end real device and emulator verification harness translating pstack findings into RED (unmodified repro) -> GREEN (fixed proof) verdicts on Android emulators and iOS Simulators using MadeAgents/mobile-use and deterministic system probes."
---

# pstack-mobile-verify

Use this skill after `pstack` (TLA+/TLC `/statechart` or white-box code audit) identifies a mobile defect and you need **real Android emulator / iOS Simulator proof** rather than unit tests alone.

This harness enforces a strict **RED → GREEN** contract:
- **RED**: Reproduce the defect on the **unmodified base build** with observable evidence (system probes + screenshots + mock server logs).
- **GREEN**: Re-run the exact same flow on the **fixed build** and prove the defect disappears without regressions.

---

## Step 1: Environment Doctor (Run First)

```bash
pmv doctor
```

Verify:
- Android SDK (`adb`, `emulator`, `avdmanager`), rootable `google_apis` system image (if clock/FD mocks are required), and available AVDs.
- iOS Simulator (`xcrun simctl`) when targeting iOS.
- `mobile_use_installed: true` (`MadeAgents/mobile-use`) for GUI automation.

---

## Step 2: Provision the Target Device (Capability #4)

Pick the lightest provisioning option that satisfies the defect's trigger:

1. **Standard phone / tablet resolution or DPI bug** → reuse a running emulator and apply instant display override:
   ```bash
   pmv device resize --serial emulator-5554 --width 1600 --height 2560 --density 320
   # Restore afterwards:
   pmv device reset-size --serial emulator-5554
   ```
2. **Requires a distinct API level, rootable `google_apis` image, Android TV, foldable, or custom hardware profile** → create a dedicated local AVD / iOS Simulator:
   ```bash
   pmv device create-avd --name pmv_api35_phone \
     --image "system-images;android-35;google_apis;arm64-v8a" \
     --profile pixel_6 --width 1080 --height 2400 --density 420
   pmv device boot --avd pmv_api35_phone --port 5554
   ```
   For iOS form factors:
   ```bash
   pmv device create-ios --name "PMV-iPad-11" \
     --device-type com.apple.CoreSimulator.SimDeviceType.iPad-Pro-11-inch-M4 \
     --runtime com.apple.CoreSimulator.SimRuntime.iOS-18-6
   ```

---

## Step 3: Account & Test Data Seeding (Capability #2)

Follow the strict **3-tier seeding hierarchy** detailed in [`references/instrumentation-policy.md`](references/instrumentation-policy.md):

1. **Tier 1 (Preferred — Zero Code Edits)**:
   - Launch built-in offline local mock servers (`pmv mock-server rss` / `pmv mock-server webdav`) + `adb reverse tcp:<port> tcp:<port>`.
   - Push synthetic local media fixtures (`ffmpeg` generated MP3/MP4) via `adb push` and trigger media scan.
   - Launch deep links (`am start -a android.intent.action.VIEW -d ...`) or seed SharedPreferences/SQLite directly on rootable AVDs.
2. **Tier 2 (Isolated Worktree Debug Hook — When Auth/Data Cannot Be Seeded Externally)**:
   - Never edit the user's working branch directly.
   - Create an isolated detached `git worktree` (`pmv.worktree.create_isolated_worktree`).
   - Apply a narrow temporary seeding patch (e.g., debug-only `MockAuthRepository` or seed fixture) and run `apply_and_audit_harness_patch(..., protected_files=[...])`.
   - **Hard Rule**: The temporary seeding patch MUST NOT modify any file belonging to the buggy production module under test. Archive `harness.diff` + SHA-256 alongside the evidence bundle.
3. **Cleanup Rule**: Always remove the detached worktree after extracting the APK and evidence.

---

## Step 4: Device System Mocks (Capability #3)

Use `pmv mock` instead of ad-hoc shell commands (see [`references/device-mock-matrix.md`](references/device-mock-matrix.md) for Android vs iOS boundaries):

- **Network offline / online / throttle (Android)**:
  ```bash
  pmv mock --serial emulator-5554 net offline
  pmv mock --serial emulator-5554 net throttle --speed gsm --delay gprs
  pmv mock --serial emulator-5554 net online
  ```
- **System clock override (Android `google_apis` rootable AVD)**:
  ```bash
  pmv mock --serial emulator-5554 time 121123592026.00
  ```
- **Accelerometer shake injection (Android emulator, e.g. AntennaPod ShakeListener)**:
  ```bash
  pmv mock --serial emulator-5554 shake --cycles 5 --peak-g 30
  ```
- **Physical hardware keys & orientation**:
  ```bash
  pmv mock --serial emulator-5554 key KEYCODE_VOLUME_UP
  pmv mock --serial emulator-5554 rotate landscape
  ```
- **iOS Simulator honesty rule**: `simctl` cannot natively toggle offline mode or override wall-clock time independently of macOS. `pmv mock --platform ios net|time` raises `UNSUPPORTED_PLATFORM_CAPABILITY` instead of faking success.

---

## Step 5: Drive with `MadeAgents/mobile-use` + Deterministic Probes (Capability #5)

Never judge a bug solely by eyeballing a screenshot. Pair `MadeAgents/mobile-use` UI driving with deterministic system probes:

- **Autonomous VLM GUI exploration** (when `PMV_VLM_API_KEY`, `PMV_VLM_BASE_URL`, `PMV_VLM_MODEL` are configured):
  ```bash
  pmv run repros/<case>.yaml --serial emulator-5554 --phase red --driver mobile-use-agent --apk /path/to/buggy.apk
  ```
- **Deterministic scripted execution via `MadeAgents/mobile-use` `Environment` + UIAutomator selectors** (zero external VLM tokens, CI-repeatable):
  ```bash
  pmv run repros/<case>.yaml --serial emulator-5554 --phase red --driver mobile-use-env --apk /path/to/buggy.apk
  pmv run repros/<case>.yaml --serial emulator-5554 --phase green --driver mobile-use-env --apk /path/to/fixed.apk
  ```
- **Deterministic Probes**:
  - `pmv probe sensors --package <pkg>` → proves sensor leaks (e.g., `ShakeListener` accelerometer still registered)
  - `pmv probe audio` → proves music stream volume changes / ghost fades
  - `pmv probe ui` → proves UI control visibility / volume slider sync via UIAutomator hierarchy
  - `pmv probe logcat --pattern ...` → captures crashes, ANRs, exceptions
  - Mock Server request logs → proves exact wire-level URL truncation / HTTP 404 vs HTTP 200

---

## Step 6: Evidence & Teardown

Every verification run outputs an immutable bundle under `evidence/<case_id>/<red|green>/`:
- `verdict.json` (step trace, probe outputs, assertion pass/fail)
- `*.png` screenshots at key transitions
- `probe-*.txt` / `probe-*.xml` raw dumpsys & UI hierarchy dumps
- `harness.diff` (only if Tier 2 temporary seeding hook was used)

Always reset display overrides, restore online network state, and stop emulators started exclusively for the run — while **preserving `evidence/`**.
