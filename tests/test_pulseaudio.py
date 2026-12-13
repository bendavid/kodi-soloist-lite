import io
import json
import struct
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import caf
import capture
import pulseaudio as pa
import pytest
import rtp


def spotify(rate, sink=23, index=21, **props):
    return {
        "index": index, "sink": sink, "sample_specification": f"float32le 2ch {rate}Hz",
        "properties": props or {"application.process.binary": "soloist"},
    }


class Pactl:
    """Serve PulseAudio JSON, recording all routing and module changes."""

    def __init__(self):
        self.name = "pulseaudio"
        self.lists = {
            "sinks": [{"index": 23, "name": pa.SINK}, {"index": 24, "name": "tv_hdmi"}],
            "sources": [{"index": 23, "name": pa.SINK + ".monitor"}, {"index": 25, "name": "tv.monitor"}],
            "source-outputs": [{"index": 11, "owner_module": "48", "source": 23}],
            "sink-inputs": [spotify(44100)],
        }
        self.moves = []
        self.loaded = []
        self.unloaded = []

    def __call__(self, *args, quiet=False):
        if args == ("-f", "json", "info"):
            return json.dumps({"server_name": self.name})
        if args[:3] == ("-f", "json", "list"):
            return json.dumps(self.lists[args[3]])
        if args[0] == "load-module":
            self.loaded.append(args)
            return str(46 + len(self.loaded))
        if args[0] == "unload-module":
            self.unloaded.append(args[1])
        if args[0] in ("move-source-output", "move-sink-input"):
            self.moves.append(args)
        return ""


@pytest.fixture
def pactl(monkeypatch):
    controller = Pactl()
    monkeypatch.setattr(pa, "_pactl", controller)
    monkeypatch.setattr(pa, "_SapSink", lambda addr: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(pa, "_Subscription", lambda: SimpleNamespace(dirty=threading.Event(), close=lambda: None))
    return controller


def make_sink(tmp_path, fixed_rate=0, high_precision=False, prefer_caf=True):
    sink = pa.AudioSink(23433, tmp_path / "soloist.sdp", fixed_rate, high_precision, prefer_caf)
    sink.pid = 1337
    return sink


def test_correct_routing_moves_nothing(pactl, tmp_path):
    sink = make_sink(tmp_path)
    assert sink.refresh()
    assert not sink.refresh(force=True)
    assert pactl.moves == []


def test_moved_streams_are_moved_back_and_foreign_streams_are_untouched(pactl, tmp_path):
    sink = make_sink(tmp_path)
    sink.refresh()
    pactl.lists["source-outputs"] = [
        {"index": 11, "owner_module": "48", "source": 25},
        {"index": 12, "owner_module": 100, "source": 25},
    ]
    pactl.lists["sink-inputs"] = [
        spotify(44100, 24),
        spotify(48000, 24, 22, **{"application.process.id": "10", "application.process.binary": "soloist"}),
    ]
    sink.refresh(force=True)
    assert pactl.moves == [
        ("move-sink-input", "21", pa.SINK),
        ("move-source-output", "11", pa.SINK + ".monitor"),
    ]


@pytest.mark.parametrize(("server", "pt"), [("pulseaudio", 10), ("PulseAudio (on PipeWire 1.6)", 127)])
def test_auto_switch_reuses_sinks_and_describes_actual_payload(pactl, tmp_path, server, pt):
    pactl.name = server
    sink = make_sink(tmp_path)
    path = tmp_path / "soloist.sdp"
    assert sink.refresh()
    assert (sink._sap is None) == sink.pipewire
    assert f"a=rtpmap:{pt} L16/44100/2\r\n".encode() in path.read_bytes()
    pactl.lists["sink-inputs"] = [spotify(48000, **{"target.object": pa.SINK})]
    sink._watch.dirty.set()
    assert sink.refresh()
    assert sink.rate == 48000
    assert b"a=rtpmap:127 L16/48000/2\r\n" in path.read_bytes()
    assert pactl.moves == [("move-sink-input", "21", pa.SINK + "_48000")]
    assert pactl.unloaded == ["48"]
    pactl.lists["sink-inputs"] = [spotify(44100, **{"application.process.id": "1337"})]
    assert sink.refresh(force=True)
    assert sink.rate == 44100
    assert sum("module-null-sink" in args for args in pactl.loaded) == 2
    sink.close()
    assert sorted(pactl.unloaded) == ["47", "48", "49", "50", "51"]


def test_fixed_48khz_with_44100_input(pactl, tmp_path):
    sink = make_sink(tmp_path, 48000)
    sink.refresh()
    null_sink, sender = pactl.loaded
    assert {"rate=48000", "format=float32le", "channels=2"} <= set(null_sink)
    assert {"format=s16be", "rate=48000", "channels=2", "port=23433"} <= set(sender)
    sdp = (tmp_path / "soloist.sdp").read_bytes()
    assert b"m=audio 23433 RTP/AVP 127\r\n" in sdp
    assert b"a=rtpmap:127 L16/48000/2\r\n" in sdp
    assert b"c=IN IP4 127.0.0.1\r\n" in sdp


def test_wait_for_first_input_no_churn_on_missing_or_broken_query(pactl, tmp_path, monkeypatch):
    sink = make_sink(tmp_path)
    pactl.lists["sink-inputs"] = []
    assert not sink.refresh(wait_for_input=True)
    assert sink.rate is None
    pactl.lists["sink-inputs"] = [spotify(32000)]
    assert sink.refresh()
    assert sink.rate == 32000
    monkeypatch.setattr(pa, "_pactl", lambda *args, quiet=False: "bad json")
    assert not sink.refresh(force=True)
    assert sink.rate == 32000


def test_l24_and_fallback_on_failed_recorder(pactl, tmp_path, monkeypatch):
    sender = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: False), close=lambda: None)
    monkeypatch.setattr(rtp, "Sender", lambda *args: sender)
    sink = make_sink(tmp_path, high_precision=True, prefer_caf=False)
    assert sink.refresh()
    path = tmp_path / "soloist.sdp"
    assert b"127 L24/44100/2" in path.read_bytes()
    assert sink.refresh()
    assert b"10 L16/44100/2" in path.read_bytes()


def test_default_caf_rate_switch_keeps_old_socket_until_kodi_stops(pactl, tmp_path, monkeypatch):
    first = Mock(url="unix:///tmp/first/audio.caf")
    second = Mock(url="unix:///tmp/second/audio.caf")
    launch = Mock(side_effect=[first, second])
    monkeypatch.setattr(caf, "Sender", launch)
    sink = pa.AudioSink(23433, tmp_path / "soloist.sdp")
    assert sink.refresh()
    launch.assert_called_once_with(pa.SINK + ".monitor", 44100)
    assert sink.url == first.url
    assert not sink.refresh(force=True)
    pactl.lists["sink-inputs"] = [spotify(96000)]
    assert sink.refresh(force=True)
    assert launch.call_args.args == (pa.SINK + "_96000.monitor", 96000)
    assert sink.url == second.url
    first.close.assert_not_called()
    sink.finish_switch()
    first.close.assert_called_once()
    second.close.assert_not_called()
    assert not (tmp_path / "soloist.sdp").exists()
    assert all(args[1] == "module-null-sink" for args in pactl.loaded)
    sink.close()
    second.close.assert_called_once()


@pytest.mark.parametrize("failure", ["bind", "kodi", "capture"])
def test_caf_failure_switches_to_l24_and_stays_there(pactl, tmp_path, monkeypatch, failure):
    sender = Mock(url="unix:///tmp/test/audio.caf")
    sender.thread.is_alive.return_value = failure != "capture"
    launch = Mock(return_value=sender, side_effect=OSError if failure == "bind" else None)
    fallback = Mock()
    monkeypatch.setattr(caf, "Sender", launch)
    monkeypatch.setattr(rtp, "Sender", fallback)
    sink = make_sink(tmp_path, high_precision=True)
    assert sink.refresh()
    if failure != "bind":
        assert sink.refresh(caf_failed=failure == "kodi")
        sink.finish_switch()
        sender.close.assert_called_once()
    assert sink.url == str(tmp_path / "soloist.sdp")
    assert b"127 L24/44100/2" in (tmp_path / "soloist.sdp").read_bytes()
    assert not sink.refresh(caf_failed=True)
    sink.stop()
    assert sink.refresh()
    launch.assert_called_once()
    assert fallback.call_count == 2
    sink.close()


def test_no_recorder_uses_module_directly(pactl, tmp_path, monkeypatch):
    monkeypatch.setattr(capture.shutil, "which", lambda name: None)
    sink = make_sink(tmp_path, high_precision=True)
    assert sink.refresh()
    assert b"10 L16/44100/2" in (tmp_path / "soloist.sdp").read_bytes()
    assert pactl.loaded[-1][1] == "module-rtp-send"
    sink.close()


def test_l24_packet_bytes_sequence_and_timestamps_across_wrap(monkeypatch):
    monkeypatch.setattr(rtp.os, "urandom", lambda n: struct.pack("!HII", 65535, 2**32-100, 42))
    pcm = bytes.fromhex("100003 fffffe") * (rtp.FRAMES + 1)
    packets = []
    rtp.stream(io.BytesIO(pcm), packets.append)
    assert len(packets) == 2
    assert rtp.HEADER.unpack_from(packets[0]) == (128, 127, 65535, 2**32-100, 42)
    assert rtp.HEADER.unpack_from(packets[1]) == (128, 127, 0, rtp.FRAMES-100, 42)
    assert b"".join(p[12:] for p in packets) == pcm
