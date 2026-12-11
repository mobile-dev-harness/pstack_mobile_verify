# Instrumentation & Test-Data Seeding Policy

When a mobile bug requires an authenticated session, subscribed feed, or pre-populated library to reach the faulty screen, agents must follow this strict hierarchy to avoid **false reproductions** and **branch contamination**.

## Tier 1: Zero-Code External Seeding (Always Try First)

1. **Local Mock Servers** (`pmv mock-server` + `adb reverse`):
   - Podcasts / RSS feeds (AntennaPod)
   - WebDAV / M3U / HTTP media servers (Next Player)
   - Minimal HTTP API stubs (e.g., Jellyfin Server JSON responses)
2. **Media & Storage Injection**:
   - Synthesize tiny copyright-free MP3/MP4 fixtures via `ffmpeg` and push via `adb push` + `MEDIA_SCANNER_SCAN_FILE`.
   - Launch target screens directly via Android `Intent` / DeepLink (`am start -a android.intent.action.VIEW`).
   - Seed `SharedPreferences` or SQLite DB directly on rootable `google_apis` AVDs.

## Tier 2: Isolated Worktree Temporary Hook (Only When Tier 1 Is Impossible)

When an app hard-requires a login token or cannot accept a local endpoint without code edits:

1. Create a detached `git worktree` via `pmv.worktree.create_isolated_worktree(source_repo, ref, worktree_dir)`.
2. Keep the seeding patch strictly limited to DI / auth / seed entry points (e.g., a debug-only `MockAccountProvider` or `SeedDatabaseCallback`).
3. **Hard Prohibition**: The temporary seeding patch **MUST NOT touch any production file implicated in the pstack finding**. Enforce this mechanically via:
   ```python
   apply_and_audit_harness_patch(
       worktree_dir=wt.worktree_dir,
       patch_file=seed_patch,
       protected_files=["playback/service/.../EpisodeSleepTimer.java"],
       evidence_diff_out=evidence_dir / "harness.diff",
   )
   ```
4. Apply the **exact same** seeding patch on both the **RED** (unmodified base commit) and **GREEN** (fix commit) builds so the only delta between RED and GREEN is the fix itself.
5. Archive `harness.diff` and its SHA-256 in `evidence/<case>/` and delete the detached worktree immediately after building the APK.
