import os
import socket
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import capture
import pcm
import pytest


def item(uri="spotify:track:first", duration=120000):
    return {"uri": uri, "decorations": {"playback": {"duration_ms": duration}}}


def test_timeline_tracks_position_speed_pause_and_track_changes(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(pcm, "time", SimpleNamespace(monotonic=lambda: now[0], time=lambda: 100))
    timeline = pcm.Timeline()
    timeline.update({
        "type": "playback_state", "item": item(),
        "position": {"position_ms": 4000, "timestamp_ms": 99500, "speed": 1.5},
    }, "playing")
    first = timeline.anchor
    assert first.duration == 120000 and first.at(11) == 6250
    now[0] = 11
    timeline.update({"type": "playback_changed"}, "paused")
    assert timeline.anchor.at(60) == 6250
    now[0] = 60
    timeline.update({"type": "position_sync", "position": {
        "position_ms": 70000, "timestamp_ms": 99900, "speed": 0,
    }}, "paused")
    assert timeline.anchor.at(65) == 70000
    now[0] = 65
    timeline.update({"type": "playback_changed"}, "playing")
    assert timeline.anchor.at(66) == 71000
    assert timeline.anchor.at(200) == 120000
    timeline.update({"type": "playback_state", "item": item()}, "playing")
    assert timeline.anchor.track == first.track
    timeline.update({"type": "track_changed", "item": item()}, "playing")
    assert timeline.anchor.track != first.track
    assert timeline.anchor.at(66) == 1000


class Monitor:
    """Feed a real pipe on demand. Capture stops by closing its write end."""

    def __init__(self, monitor, rate, sample_format, *, force_rate):
        assert sample_format == "float32le" and force_rate
        self.rate = rate
        read_fd, self.fd = os.pipe()
        self.stdout = os.fdopen(read_fd, "rb")
        self.exited = False

    def emit(self, volume):
        block = struct.pack("<ff", volume, -volume) * (self.rate // 100)
        assert os.write(self.fd, block) == len(block)
        return block

    def poll(self):
        return 0 if self.exited else None

    def terminate(self):
        os.close(self.fd)
        self.exited = True

    def wait(self, timeout):
        pass


@pytest.fixture
def connection(monkeypatch):
    monkeypatch.setattr(capture, "record", Monitor)
    timeline = pcm.Timeline()
    timeline.update({"type": "track_changed", "item": item()}, "playing")
    sender = pcm.Sender("private.monitor", 44100, timeline, force_rate=True)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
            client.settimeout(1)
            scheme, _, token, path = sender.url.split("/")
            assert (scheme, len(token), path) == ("soloist:", 32, "audio")
            client.connect("\0soloist.lite." + token)
            yield timeline, sender, client
    finally:
        sender.close()
        assert not sender.thread.is_alive()


def test_float_samples_and_rate_switch_on_one_connection(connection):
    timeline, sender, client = connection
    original = sender.process
    for rate in (44100, 48000, 96000):
        if rate != 44100:
            sender.switch("new.monitor", rate)
            assert original.exited
        data = sender.process.emit(0.7654321)
        packet = client.recv(16384)
        header = struct.unpack_from("<5I", packet)
        assert header == (rate, header[1], 120000, timeline.anchor.track, 0)
        assert packet[20:] == data


def test_monitor_rejects_a_client_from_a_different_process(connection, monkeypatch):
    _, sender, client = connection
    monkeypatch.setattr(pcm, "os", SimpleNamespace(getpid=lambda: -1, geteuid=os.geteuid))
    sender.process.emit(1)
    assert client.recv(8192) == b""
    assert sender.thread.is_alive()


def test_normal_buffering_during_rate_change_does_not_force_live(connection, monkeypatch):
    _, sender, client = connection
    send = Mock()
    start = sender._check_after + 1
    now = [start]
    monkeypatch.setattr(pcm, "time", SimpleNamespace(monotonic=lambda: now[0]))
    sender.poll(True, send)
    sender.switch("new.monitor", 48000)
    now[0] += 0.4
    sender.poll(True, send)
    sender.process.emit(1)
    assert struct.unpack_from("<5I", client.recv(8192))[-1] == 0


def test_pause_drains_monitor_and_resume_does_not_replay_silence(connection):
    timeline, sender, client = connection
    sender.process.emit(1)
    client.recv(8192)
    timeline.update({"type": "playback_changed"}, "paused")
    sender.process.emit(0)
    # Joining the old recorder ensures the pause packet has been consumed.
    sender.switch("new.monitor", 48000)
    timeline.update({"type": "playback_changed"}, "playing")
    data = sender.process.emit(0.5)
    assert client.recv(8192)[20:] == data


def test_kodi_seek_sent_once_only_for_current_track(connection):
    timeline, sender, client = connection
    send = Mock()
    sender.process.emit(1)
    client.recv(8192)
    track = timeline.anchor.track
    for position in (12000, 30000, 120001):
        client.sendall(struct.pack("<2I", track, position))
    sender.poll(False, send)
    sender.poll(False, send)
    send.assert_called_once_with("seek", position_ms=30000)
    client.sendall(struct.pack("<2I", track, 4000))
    timeline.update({"type": "track_changed", "item": item("spotify:track:next")}, "playing")
    sender.poll(False, send)
    send.assert_called_once()


def test_persistent_caching_promotes_playback_to_live_once(connection, monkeypatch):
    _, sender, client = connection
    send = Mock()
    start = sender._check_after - 2
    now = [start]
    monkeypatch.setattr(pcm, "time", SimpleNamespace(monotonic=lambda: now[0]))
    for offset, caching, expected in [
        (0, True, 0), (2.1, True, 0), (2.2, False, 0), (3.0, True, 0),
        (3.25, True, 1), (4, False, 1),
    ]:
        now[0] = start + offset
        sender.poll(caching, send)
        sender.process.emit(1)
        assert struct.unpack_from("<5I", client.recv(8192))[-1] == expected
    send.assert_not_called()


@pytest.mark.parametrize("pipewire", [True, False])
def test_pacat_records_float32_from_selected_monitor(monkeypatch, pipewire):
    launch = Mock()
    monkeypatch.setattr(capture.shutil, "which", lambda name: "/bin/pacat" if name == "pacat" else None)
    monkeypatch.setattr(capture.subprocess, "Popen", launch)
    capture.record("private.monitor", 96000, "float32le", force_rate=pipewire)
    args = launch.call_args.args[0]
    assert args[0] == "/bin/pacat"
    assert ("--property=node.force-rate=96000" in args) == pipewire
    assert {"--record", "--raw", "--format=float32le", "--rate=96000",
            "--channels=2", "--device=private.monitor"} <= set(args)
