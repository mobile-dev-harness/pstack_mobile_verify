"""Unit tests for pstack_mobile_verify core modules (mock servers, UI parser, worktree audit, iOS guards)."""

from __future__ import annotations

import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from pmv.mock import IOSSimulatorController, UnsupportedPlatformCapabilityError
from pmv.mock_servers import LocalPodcastRssServer, LocalWebDavServer
from pmv.probes import find_ui_node, parse_sensorservice_active_connections, parse_uiautomator_xml
from pmv.worktree import InstrumentationPolicyViolation, apply_and_audit_harness_patch, create_isolated_worktree


def test_parse_uiautomator_xml_and_find_node():
    xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node text="Play" content-desc="Play Episode" resource-id="de.danoeh.antennapod:id/butPlay"
            class="android.widget.ImageButton" clickable="true" enabled="true" bounds="[100,200][200,300]" />
      <node text="Sleep timer" content-desc="Sleep timer" resource-id="de.danoeh.antennapod:id/set_sleeptimer_item"
            class="android.widget.TextView" clickable="true" enabled="true" bounds="[800,100][920,180]" />
    </hierarchy>"""
    nodes = parse_uiautomator_xml(xml)
    assert len(nodes) == 2
    hit = find_ui_node(nodes, resource_id_suffix="butPlay")
    assert hit is not None
    assert hit.center == (150, 250)


def test_local_webdav_server_distinguishes_encoded_vs_unencoded_paths(tmp_path: Path):
    media = tmp_path / "sample.mp4"
    media.write_bytes(b"FAKE_MP4_BYTES_12345")
    srv = LocalWebDavServer(media, port=0)
    port = srv.start()
    try:
        # Encoded path succeeds with 200
        encoded_url = f"http://127.0.0.1:{port}/Season%20%231%20%5B100%25%5D/Episode%20%2301%3F.mp4"
        with urllib.request.urlopen(encoded_url, timeout=5) as r:
            assert r.status == 200
            assert r.read() == b"FAKE_MP4_BYTES_12345"

        # Unencoded path truncated at '#' or '?' fails with 404 (matching real Next Player NP-06 bug)
        unencoded_url = f"http://127.0.0.1:{port}/Season%20%231%20%5B100%25%5D/Episode%20%2301?.mp4"
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(unencoded_url, timeout=5)
        assert exc.value.code == 404
        assert any(req.status == 200 for req in srv.requests)
        assert any(req.status == 404 for req in srv.requests)
    finally:
        srv.stop()


def test_local_podcast_rss_server_serves_feed_and_audio(tmp_path: Path):
    ep = tmp_path / "ep1.mp3"
    ep.write_bytes(b"ID3_FAKE_AUDIO")
    srv = LocalPodcastRssServer([ep], port=0)
    port = srv.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/feed.xml", timeout=5) as r:
            body = r.read().decode("utf-8")
            assert "<rss" in body
            assert "ep1.mp3" in body
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/media/ep1.mp3", timeout=5) as r:
            assert r.read() == b"ID3_FAKE_AUDIO"
    finally:
        srv.stop()


def test_worktree_instrumentation_policy_blocks_protected_buggy_files(tmp_path: Path):
    repo = tmp_path / "app"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    (repo / "BuggyTimer.java").write_text("class BuggyTimer {}\n")
    (repo / "DebugSeed.java").write_text("class DebugSeed {}\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    # Good patch touches only DebugSeed.java
    good_patch = tmp_path / "good.patch"
    good_patch.write_text(
        "diff --git a/DebugSeed.java b/DebugSeed.java\n"
        "--- a/DebugSeed.java\n"
        "+++ b/DebugSeed.java\n"
        "@@ -1 +1,2 @@\n"
        " class DebugSeed {}\n"
        "+// seeded\n"
    )
    # Bad patch touches protected BuggyTimer.java
    bad_patch = tmp_path / "bad.patch"
    bad_patch.write_text(
        "diff --git a/BuggyTimer.java b/BuggyTimer.java\n"
        "--- a/BuggyTimer.java\n"
        "+++ b/BuggyTimer.java\n"
        "@@ -1 +1,2 @@\n"
        " class BuggyTimer {}\n"
        "+// illegal touch\n"
    )

    wt = create_isolated_worktree(repo, "HEAD", tmp_path / "wt1")
    try:
        audit = apply_and_audit_harness_patch(wt.worktree_dir, good_patch, ["BuggyTimer.java"], tmp_path / "harness.diff")
        assert audit["changed_files"] == ["DebugSeed.java"]
        assert (tmp_path / "harness.diff").is_file()
    finally:
        wt.cleanup()

    wt2 = create_isolated_worktree(repo, "HEAD", tmp_path / "wt2")
    try:
        with pytest.raises(InstrumentationPolicyViolation):
            apply_and_audit_harness_patch(wt2.worktree_dir, bad_patch, ["BuggyTimer.java"])
    finally:
        wt2.cleanup()


def test_ios_simulator_controller_reports_honest_unsupported_capabilities():
    ios = IOSSimulatorController("booted")
    with pytest.raises(UnsupportedPlatformCapabilityError):
        ios.set_network("offline")
    with pytest.raises(UnsupportedPlatformCapabilityError):
        ios.set_system_time("121108002026.00")


def test_parse_sensorservice_matches_debug_suffix_and_uid():
    sample = """
Active sensors:
Goldfish 3-axis Accelerometer (handle=0x00000000, connections=2)
2 active connections
Connection Number: 0
\tOperating Mode: NORMAL
\t com.android.server.power.FaceDownDetector | WakeLockRefCount 0 | uid 1000 | cache size 0
Connection Number: 1
\tOperating Mode: NORMAL
\t de.danoeh.antennapod.playback.service.internal.ShakeListener | WakeLockRefCount 0 | uid 10207 | cache size 0
0 direct connections
Previous Registrations:
08:37:45 + 0x00000000 pid= 7042 uid=10207 package=de.danoeh.antennapod.playback.service.internal.ShakeListener
"""
    hits = parse_sensorservice_active_connections(sample, package_filter="de.danoeh.antennapod.debug", uid_filter="10207")
    assert len(hits) == 1
    assert "ShakeListener" in hits[0]


def test_local_webdav_server_supports_range_requests(tmp_path: Path):
    media = tmp_path / "sample.mp4"
    media.write_bytes(b"0123456789ABCDEF")
    srv = LocalWebDavServer(media, port=0)
    port = srv.start()
    try:
        encoded_url = f"http://127.0.0.1:{port}/Season%20%231%20%5B100%25%5D/Episode%20%2301%3F.mp4"
        req = urllib.request.Request(encoded_url, headers={"Range": "bytes=4-9"})
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 206
            assert r.read() == b"456789"
            assert r.headers["Content-Range"] == "bytes 4-9/16"
    finally:
        srv.stop()
