import io
import os
import socket
import struct
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import caf
import capture
import pytest


@pytest.mark.parametrize("rate", [44100, 48000, 96000, 192000])
def test_indefinite_stereo_float_header(rate):
    header = caf.header(rate)
    assert len(header) == 68
    assert header[:20] == b"caff\x00\x01\x00\x00desc" + (32).to_bytes(8, "big")
    assert struct.unpack(">d4sIIIII", header[20:52]) == (rate, b"lpcm", 3, 8, 1, 2, 32)
    assert header[52:] == b"data" + b"\xff" * 8 + b"\x00" * 4


def test_socket_probe_and_player_get_independent_headers_and_shared_pcm(monkeypatch):
    # A pipe stands in for the recorder. Each block advances the audio clock.
    read, write = os.pipe()
    process = Mock(stdout=os.fdopen(read, "rb"))
    process.poll.return_value = None
    process.terminate.side_effect = lambda: os.close(write)
    record = Mock(return_value=process)
    monkeypatch.setattr(capture, "record", record)
    rate = 44100
    prefix = caf.header(rate)
    block = struct.pack("<ff", 0.125 + 2**-26, -1.25) * (rate // 100)
    silence = bytes(len(block))
    lead = [struct.pack("<ff", i / 10, 0) * (rate // 100) for i in range(10)]
    with socket.socket(socket.AF_UNIX) as probe, socket.socket(socket.AF_UNIX) as player:
        probe.settimeout(2)
        player.settimeout(2)
        with closing(caf.Sender("private.monitor", rate, force_rate=True)) as sender:
            record.assert_called_once_with("private.monitor", rate, "float32le", force_rate=True)
            assert sender.url.startswith("unix:///")
            path = Path(sender.url.removeprefix("unix://"))
            assert path.is_socket()
            assert path.parent.stat().st_mode & 0o777 == 0o700
            probe.connect(str(path))
            for chunk in lead:
                os.write(write, chunk)
            os.write(write, silence)
            expected = prefix + b"".join(lead) + silence
            assert probe.recv(len(expected)) == expected
            player.connect(str(path))
            os.write(write, block)
            # The second connection starts 100 ms back from its own first
            # block. The probe continues without duplicating samples.
            expected = prefix + b"".join(lead[1:]) + silence + block
            assert player.recv(len(expected)) == expected
            assert probe.recv(len(block)) == block
            probe.close()
            os.write(write, silence)
            assert player.recv(len(silence)) == silence
        assert player.recv(1) == b""
        assert not path.parent.exists()
        assert not sender.thread.is_alive()
        process.wait.assert_called_once()


def test_socket_removed_on_recorder_launch_failure(monkeypatch):
    paths = []
    original = caf.tempfile.TemporaryDirectory

    def directory(**kwargs):
        result = original(**kwargs)
        paths.append(Path(result.name))
        return result

    monkeypatch.setattr(caf.tempfile, "TemporaryDirectory", directory)
    monkeypatch.setattr(capture.shutil, "which", lambda name: None)
    with pytest.raises(FileNotFoundError):
        caf.Sender("private.monitor", 48000)
    assert len(paths) == 1 and not paths[0].exists()


def test_partial_writes_and_slow_probe_do_not_corrupt_or_stall_playback():
    rate = 48000
    pcm = bytes(range(256)) * 450  # 30 blocks
    probe = Mock()
    probe.send.side_effect = BlockingIOError
    player = Mock()
    output = bytearray()

    def write(data):
        n = 17 if not output else len(data)
        output.extend(data[:n])
        return n

    player.send.side_effect = write
    listener = Mock()
    listener.accept.side_effect = [(player, None), (probe, None)] + [BlockingIOError] * 28
    caf.stream(io.BytesIO(pcm), listener, rate)
    assert output == caf.header(rate) + pcm
    assert 1 < probe.send.call_count < 29
    probe.close.assert_called_once()
    player.close.assert_called_once()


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
