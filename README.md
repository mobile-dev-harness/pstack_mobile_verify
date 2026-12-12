# pstack_mobile_verify

**Agent-oriented real-emulator mobile bug reproduction & RED → GREEN verification harness** built for defects discovered by [`pstack`](https://mobile-dev-harness.github.io/pstack_mobile_landing/) and integrated with [`MadeAgents/mobile-use`](https://github.com/MadeAgents/mobile-use).

> Companion case-study site: [mobile-dev-harness/pstack_mobile_landing](https://mobile-dev-harness.github.io/pstack_mobile_landing/)
>
> **Companion Skill on top of [`pstack`](https://github.com/backnotprop/pstack)** — install into Claude Code, Cursor, Codex, Antigravity, or OpenCode in one command:
> ```bash
> npx skills add mobile-dev-harness/pstack_mobile_verify
> # Or in Antigravity:
> agy plugin install https://github.com/mobile-dev-harness/pstack_mobile_verify
> ```

---

## Why This Harness Exists

Static code analysis and TLA+/TLC statecharts (`pstack`) find subtle mobile concurrency, lifecycle, and protocol defects fast — but maintainers and engineers still need **real emulator/device proof** showing:
1. **RED**: The unmodified base APK genuinely triggers the defect on a real Android/iOS runtime.
2. **GREEN**: The exact same reproduction script eliminates the defect on the fixed APK.

Purely screenshot-driven GUI agents miss invisible hardware leaks (e.g., an accelerometer `ShakeListener` polling at 15 Hz after playback stopped) or wire-level URL truncation. **`pstack_mobile_verify` (`pmv`)** pairs `MadeAgents/mobile-use` GUI automation with **device-level system mocks**, **offline local mock servers**, **isolated worktree seeding guards**, and **deterministic system probes** (`dumpsys sensorservice`, `dumpsys audio`, `uiautomator2`, `logcat`, HTTP/WebDAV wire logs).

---

## Architecture

```mermaid
flowchart LR
    P["pstack Finding<br/>(TLA+ trace / code audit)"] --> S["Repro Spec YAML<br/>(repros/*.yaml)"]
    S --> D["Device Provisioner<br/>(create-avd / simctl / wm size)"]
    S --> T["Safe Data Seeder<br/>(Tier 1: Mock Server / Intent / Push<br/>Tier 2: git worktree + harness.diff guard)"]
    S --> M["Device Controller<br/>(offline / throttle / clock / shake / keys)"]
    S --> U["GUI Driver<br/>(MadeAgents/mobile-use Environment<br/>& MultiAgent VLM)"]
    D & T & M & U --> PR["Deterministic Probes<br/>(sensorservice / audio / uiautomator2 /<br/>logcat / wire request ledger)"]
    PR --> E["Immutable Evidence Bundle<br/>(evidence/<case>/<red|green>/verdict.json + PNGs)"]
```

---

## Core Capabilities

| # | Capability | Implementation |
|---|---|---|
| **1** | **pstack → Real Emulator RED/GREEN Loop** | Declarative YAML specs (`repros/*.yaml`) executed via `pmv run --phase red|green` emitting structured `verdict.json` + screenshots + raw system probes. |
| **2** | **Safe Account & Data Seeding (2-Tier Policy)** | **Tier 1 (Zero-Code, Preferred)**: Built-in `LocalPodcastRssServer` & `LocalWebDavServer` (Range `206` + `PROPFIND` + wire request ledger), `adb reverse`, `ffmpeg` media fixtures, deep links. **Tier 2 (Isolated Worktree Hook)**: `pmv.worktree` creates detached `git worktree`s and mechanically blocks edits to `protected_bug_files` (`InstrumentationPolicyViolation`), archiving `harness.diff` + SHA-256. See [`skills/pstack-mobile-verify/references/instrumentation-policy.md`](skills/pstack-mobile-verify/references/instrumentation-policy.md). |
| **3** | **Device Controller System Mocks** | Network offline/online/throttle (`svc wifi/data` + `adb emu network`), wall-clock override on rootable `google_apis` AVDs (`adb root` + `auto_time 0` + `date`), hardware accelerometer shake (`adb emu sensor set acceleration`), hardware keys, rotation, background/resume. Honest `UNSUPPORTED_PLATFORM_CAPABILITY` guards on iOS Simulator (`simctl`) instead of faking unsupported mocks. See [`skills/pstack-mobile-verify/references/device-mock-matrix.md`](skills/pstack-mobile-verify/references/device-mock-matrix.md). |
| **4** | **Custom Virtual Device & Display Provisioning** | Instant display override (`pmv device resize` / `reset-size` via `wm size`/`wm density`) + full local virtual device creation (`pmv device create-avd` via `avdmanager` + `config.ini`; `pmv device create-ios` via `xcrun simctl create`). |
| **5** | **`MadeAgents/mobile-use` + Deterministic Probes** | Wraps real `mobile_use.environment.mobile_environ.Environment` (`--driver mobile-use-env`, registering `pmv_mock_*` / `pmv_probe_sensors` directly into `mobile-use`'s action space) and `mobile_use.Agent.from_params({"type": "MultiAgent", ...})` (`--driver mobile-use-agent` when VLM keys are set), backed by `uiautomator2` for fast hierarchy dumps during active media playback. |

---

## Verified Live Android 15 RED → GREEN Results

All 5 cases below were executed end-to-end on a freshly provisioned rootable Android 15 emulator (`pmv_api35_phone`, `system-images;android-35;google_apis;arm64-v8a`, `1080×2400 @ 420dpi`) using `pmv run --driver mobile-use-env` (`madeagents-mobile-use-env`) with **Tier 1 zero-code seeding** (zero edits to target app code):

| Case ID | Target App / Ref | RED (`unmodified base`) | GREEN (`fix branch`) | Spec & Evidence |
|---|---|---|---|---|
| **AP-01** | AntennaPod ([Issue #9000](https://github.com/AntennaPod/AntennaPod/issues/9000) / [PR #9002](https://github.com/AntennaPod/AntennaPod/pull/9002)) | After 1-episode timer seek-to-end & playback stop: `dumpsys sensorservice` still holds **`active_count = 1`** (`ShakeListener`, 15 Hz accelerometer leaked) | Same flow: **`active_count = 0`** (`active_connections = []`) | [Spec](repros/antennapod-ap01-zombie-sleeptimer.yaml) · [RED](evidence/antennapod-ap01-zombie-sleeptimer/red/verdict.json) · [GREEN](evidence/antennapod-ap01-zombie-sleeptimer/green/verdict.json) |
| **AP-03** | AntennaPod ([Issue #9001](https://github.com/AntennaPod/AntennaPod/issues/9001) / [PR #9003](https://github.com/AntennaPod/AntennaPod/pull/9003)) | At `00:00:07`, `pmv mock shake` (3.56g) resets timer → `00:00:58` (logged **11×**); `ShakeListener` stays leaked (**`active_count = 1`**) | At `00:00:07`, `pmv mock shake` resets timer → `00:00:57` (logged **1×**); immediate `- ShakeListener` unregister (**`active_count = 0`**) | [Spec](repros/antennapod-ap03-shake-leak.yaml) · [RED](evidence/antennapod-ap03-shake-leak/red/verdict.json) · [GREEN](evidence/antennapod-ap03-shake-leak/green/verdict.json) |
| **NP-01** | Next Player ([Issue #2180](https://github.com/anilbeesetti/nextplayer/issues/2180)) | Resuming already-playing background video: after 6.5 s wait, controls overlay still stuck (`Play/Pause found = true`, 76 nodes) | Same flow: controls auto-hide cleanly (`Play/Pause found = false`, 9 nodes, immersive full-screen video) | [Spec](repros/nextplayer-np01-controls-autohide.yaml) · [RED](evidence/nextplayer-np01-controls-autohide/red/verdict.json) · [GREEN](evidence/nextplayer-np01-controls-autohide/green/verdict.json) |
| **NP-03** | Next Player (`fix/volume-state-receiver-lifecycle`) | System `STREAM_MUSIC` jumped `3 → 14` (93%) via `VOLUME_CHANGED_ACTION`; player volume overlay frozen at **`20`** (`found_93 = false`) | Same broadcast updates rebound live `VolumeState`; player volume overlay immediately jumps to **`93`** (`found_93 = true`) | [Spec](repros/nextplayer-np03-volume-broadcast.yaml) · [RED](evidence/nextplayer-np03-volume-broadcast/red/verdict.json) · [GREEN](evidence/nextplayer-np03-volume-broadcast/green/verdict.json) |
| **NP-06** | Next Player (`fix/webdav-url-path-encoding`) | Opening `Season #1 [100%]`: wire request truncated at `#` (`PROPFIND /Season%20 → 404`); UI shows `404 Not Found` | Wire request percent-encoded (`PROPFIND /Season%20%231%20%5B100%25%5D/ → 207`, `GET .../Episode%20%2301%3F.mp4 → 200/206`); live video streams | [Spec](repros/nextplayer-np06-webdav-encoding.yaml) · [RED](evidence/nextplayer-np06-webdav-encoding/red/verdict.json) · [GREEN](evidence/nextplayer-np06-webdav-encoding/green/verdict.json) |

### Visual RED → GREEN Proof Gallery (Captured on Live Android 15 Emulator)

#### Next Player NP-01 — Controls Auto-Hide After Background Resume (6.5s Wait)

| RED (`origin/main` — Controls Stuck Forever) | GREEN (`fix/controls-auto-hide-on-resume` — Clean Full-Screen) |
| :---: | :---: |
| ![NP-01 RED](evidence/nextplayer-np01-controls-autohide/red/02-after-autohide-window.png) | ![NP-01 GREEN](evidence/nextplayer-np01-controls-autohide/green/02-after-autohide-window.png) |

#### Next Player NP-03 — Volume Overlay Sync on External `VOLUME_CHANGED_ACTION` (`3/15 → 14/15`)

| RED (`origin/main` — Frozen at `20`) | GREEN (`fix/volume-state-receiver-lifecycle` — Updated to `93`) |
| :---: | :---: |
| ![NP-03 RED](evidence/nextplayer-np03-volume-broadcast/red/01-volume-overlay-after-broadcast.png) | ![NP-03 GREEN](evidence/nextplayer-np03-volume-broadcast/green/01-volume-overlay-after-broadcast.png) |

#### Next Player NP-06 — WebDAV Reserved Characters (`Season #1 [100%]/Episode #01?.mp4`)

| RED (`origin/main` — Truncated `#` → `404 Not Found`) | GREEN (`fix/webdav-url-path-encoding` — Lists & Streams `Episode #01?.mp4`) |
| :---: | :---: |
| ![NP-06 RED](evidence/nextplayer-np06-webdav-encoding/red/02-browse-reserved-dir.png) | ![NP-06 GREEN](evidence/nextplayer-np06-webdav-encoding/green/03-after-open-reserved-file.png) |

#### AntennaPod AP-03 — ClockSleepTimer Shake Reset (`pmv mock shake` + `dumpsys sensorservice`)

| Expiring (`00:00:07`, `ShakeListener` Armed) | After `pmv mock shake` (`00:00:57`, GREEN Unregisters `active_count=0` vs RED Leak `active_count=1`) |
| :---: | :---: |
| ![AP-03 Expiring](evidence/antennapod-ap03-shake-leak/green/01-expiring-sensor-active.png) | ![AP-03 After Shake](evidence/antennapod-ap03-shake-leak/green/02-after-shake-reset.png) |

---

## Quickstart

### 1. Install (Python 3.12+ recommended with `uv`)

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev,mobile-use]"
pmv doctor
```

### 2. Provision a Rootable Android 15 Emulator

```bash
pmv device create-avd --name pmv_api35_phone \
  --image "system-images;android-35;google_apis;arm64-v8a" \
  --profile pixel_6 --width 1080 --height 2400 --density 420
pmv device boot --avd pmv_api35_phone --port 5554
```

### 3. Device Mocks & Custom Display Sizing

```bash
# Network offline / throttle / online
pmv mock --serial emulator-5554 net offline
pmv mock --serial emulator-5554 net throttle --speed gprs --delay gprs
pmv mock --serial emulator-5554 net online

# System wall-clock override (requires rootable google_apis image)
pmv mock --serial emulator-5554 time 122512002026.00

# Hardware accelerometer shake injection
pmv mock --serial emulator-5554 shake --cycles 5 --peak-g 30

# Instant tablet / foldable viewport resize + reset
pmv device resize --serial emulator-5554 --width 1600 --height 2560 --density 320
pmv device reset-size --serial emulator-5554
```

### 4. Execute a Repro Spec (RED → GREEN)

```bash
# Generate tiny synthetic fixtures
ffmpeg -y -f lavfi -i testsrc=duration=90:size=640x360:rate=24 \
  -f lavfi -i sine=frequency=440:duration=90 -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest fixtures/pmv_sample.mp4
ffmpeg -y -f lavfi -i sine=frequency=440:duration=120 -c:a libmp3lame -b:a 64k fixtures/ep_long.mp3
ffmpeg -y -f lavfi -i sine=frequency=520:duration=60  -c:a libmp3lame -b:a 64k fixtures/ep1.mp3

# Deterministic MadeAgents/mobile-use Environment execution
pmv run repros/nextplayer-np06-webdav-encoding.yaml \
  --serial emulator-5554 --phase red   --driver mobile-use-env \
  --apk /path/to/nextplayer-red.apk    --var FIXTURE_DIR=$PWD/fixtures

pmv run repros/nextplayer-np06-webdav-encoding.yaml \
  --serial emulator-5554 --phase green --driver mobile-use-env \
  --apk /path/to/nextplayer-green.apk  --var FIXTURE_DIR=$PWD/fixtures

# Autonomous VLM GUI Agent execution (MadeAgents/mobile-use MultiAgent)
export PMV_VLM_API_KEY=... PMV_VLM_BASE_URL=... PMV_VLM_MODEL=qwen2.5-vl-72b-instruct
pmv run repros/<spec>.yaml --serial emulator-5554 --phase red --driver mobile-use-agent
```

### 5. Use as an Agent Skill

Point your coding agent at [`skills/pstack-mobile-verify/SKILL.md`](skills/pstack-mobile-verify/SKILL.md) to guide autonomous reproduction, Tier 1/Tier 2 data seeding, worktree diff auditing, system mocking, and evidence collection.

---

## Scope, Boundaries & Honest Verification Notes

- **Verified live on Android 15 (`pmv_api35_phone`)**: AntennaPod `AP-01`, `AP-03` and Next Player `NP-01`, `NP-03`, `NP-06`, plus all Android Device Controller mocks (`net`, `time`, `shake`, `resize`/`reset-size`) and `MadeAgents/mobile-use` `Environment` + custom registered actions.
- **Not yet run on live emulator**:
  - **Jellyfin Android TV** (`JB-01..JB-09`): Requires an Android TV AVD (`android-tv` system image) + local Jellyfin API mock; upstream contribution is currently paused per Jellyfin's AI policy.
  - **Next Player `NP-02` / `NP-04` / `NP-05`** (M3U / SMB / FTP): Verified via JUnit/Robolectric unit tests on the fix branches; emulator mock servers for SMB/FTP can be added to `pmv.mock_servers` as next extensions.
  - **iOS Simulator**: Device listing (`pmv device list-ios`) and creation (`pmv device create-ios`) are wired via `xcrun simctl`; native offline/clock mocks are honestly blocked with `UNSUPPORTED_PLATFORM_CAPABILITY` because iOS Simulator shares the macOS host network stack and system clock.
  - **`MadeAgents/mobile-use` `MultiAgent` VLM mode (`--driver mobile-use-agent`)**: Implemented and integrated, requires `PMV_VLM_API_KEY` + `PMV_VLM_BASE_URL` at runtime; all 5 archived evidence bundles were executed deterministically via `--driver mobile-use-env` (`mobile_use.environment.mobile_environ.Environment`).

---

## Running Unit Tests

```bash
pytest -v
```
