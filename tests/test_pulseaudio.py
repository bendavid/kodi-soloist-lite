import io
import json
import struct
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import capture
import pcm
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
    # Unit tests must never change devices on the host running pytest.
    monkeypatch.setattr(pa.shutil, "which", lambda name: None)
    monkeypatch.setattr(pa, "_pactl", controller)
    monkeypatch.setattr(pa, "_SapSink", lambda addr: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(pa, "_Subscription", lambda: SimpleNamespace(dirty=threading.Event(), close=lambda: None))
    return controller


def make_sink(tmp_path, fixed_rate=0, high_precision=False, prefer_inputstream=True):
    sink = pa.AudioSink(23433, tmp_path / "soloist.sdp", fixed_rate, high_precision, prefer_inputstream)
    sink.pid = 1337
    return sink


def test_correct_routing_moves_nothing(pactl, tmp_path):
    sink = make_sink(tmp_path)
    assert sink.refresh()
    assert not sink.refresh(force=True)
    assert pactl.moves == []


def test_pipewire_reuses_one_adaptive_node_without_kodi_rescans(pactl, tmp_path, monkeypatch):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    monkeypatch.setattr(pa.shutil, "which", lambda name: "/usr/bin/" + name)
    tag = {"soloist.lite.managed": "true"}
    pactl.lists["sinks"] = [
        {"index": 1, "name": "other", "properties": tag},
        {"index": 2, "name": "soloist_lite_32000", "properties": tag},
        {"index": 3, "name": "soloist_lite_96000", "properties": {}},
        {"index": 4, "name": "soloist_lite_extra", "properties": tag},
    ]
    destroyed = []
    created = []

    def pw_cli(command, *args):
        if command == "destroy":
            destroyed.append(args[0])
        else:
            assert command == "create-node" and args[0] == "adapter"
            props = args[1]
            assert "node.description" not in props
            assert "audio.rate" not in props and "node.force-rate" not in props
            assert {
                "factory.name=support.null-audio-sink", f"node.name={pa.SINK}",
                "audio.format=F32LE", "media.class=Audio/Sink", "soloist.lite.managed=true",
                "object.linger=true", "priority.session=0",
            } <= set(props.split())
            assert "audio.position=[ FL FR ]" in props
            pactl.lists["sinks"].append({"index": 23, "name": pa.SINK, "properties": tag})
            created.append(pa.SINK)
        return True

    monkeypatch.setattr(pa, "_pw_cli", pw_cli)
    sender = Mock(url="soloist://private/audio")
    launch = Mock(return_value=sender)
    monkeypatch.setattr(pcm, "Sender", launch)
    sink = make_sink(tmp_path, high_precision=True)
    assert destroyed == ["soloist_lite_32000"]
    assert sink.refresh()
    for rate in (48000, 44100):
        pactl.lists["sink-inputs"] = [spotify(rate)]
        sink._watch.dirty.set()
        assert not sink.refresh()
        assert sink.rate == rate and sink.url == sender.url
        sender.switch.assert_called_with("soloist_lite.monitor", rate)
        sender.close.assert_not_called()
        assert not sink.refresh(force=True)
    launch.assert_called_once_with("soloist_lite.monitor", 44100, sink.timeline, force_rate=True)
    assert sender.switch.call_count == 2
    assert not pactl.moves
    assert created == [pa.SINK]
    sink.close()
    sender.close.assert_called_once()
    assert destroyed == ["soloist_lite_32000", pa.SINK]
    assert not pactl.loaded and not pactl.unloaded


@pytest.mark.parametrize("rate", [44100, 48000])
def test_pipewire_fixed_rate_ignores_input_changes(pactl, tmp_path, monkeypatch, rate):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    monkeypatch.setattr(pa.shutil, "which", lambda _: "/usr/bin/pw-cli")
    command = Mock(return_value=True)
    monkeypatch.setattr(pa, "_pw_cli", command)
    monkeypatch.setattr(pa, "_private_nodes", Mock(side_effect=[set(), {pa.SINK}, {pa.SINK}]))
    launch = Mock(return_value=Mock(url="soloist://tmp/audio"))
    monkeypatch.setattr(pcm, "Sender", launch)
    sink = make_sink(tmp_path, fixed_rate=rate, high_precision=True)
    assert f"audio.rate={rate}" in command.call_args.args[2].split()
    assert sink.refresh()
    pactl.lists["sink-inputs"] = [spotify(48000)]
    assert not sink.refresh(force=True)
    launch.assert_called_once_with(pa.SINK + ".monitor", rate, sink.timeline, force_rate=True)
    assert not pactl.moves
    sink.close()
    command.assert_called_with("destroy", pa.SINK)


@pytest.mark.parametrize("created", [True, False])
def test_pipewire_command_failure_or_missing_node_uses_pulse_module(
    pactl, tmp_path, monkeypatch, created,
):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    monkeypatch.setattr(pa.shutil, "which", lambda _: "/usr/bin/pw-cli")
    command = Mock(return_value=created)
    monkeypatch.setattr(pa, "_pw_cli", command)
    sink = make_sink(tmp_path)
    assert pactl.loaded[0][1] == "module-null-sink"
    assert "norewinds=yes" not in pactl.loaded[0]
    assert not any(arg.startswith("rate=") for arg in pactl.loaded[0])
    sink.close()
    command.assert_called_once()
    assert pactl.unloaded == ["47"]


def test_native_pulse_does_not_use_pw_cli_even_if_installed(pactl, tmp_path, monkeypatch):
    monkeypatch.setattr(pa.shutil, "which", lambda _: "/usr/bin/pw-cli")
    command = Mock()
    monkeypatch.setattr(pa, "_pw_cli", command)
    sink = make_sink(tmp_path)
    assert "norewinds=yes" in pactl.loaded[0]
    sink.close()
    command.assert_not_called()


def test_wait_for_pipewire_pulse_and_preserve_a_replacement_sink(pactl, tmp_path, monkeypatch):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    monkeypatch.setattr(pa.shutil, "which", lambda _: "/usr/bin/pw-cli")
    monkeypatch.setattr(pa.time, "sleep", Mock())
    command = Mock(return_value=True)
    monkeypatch.setattr(pa, "_pw_cli", command)
    # The new sink appears on the second query. A different client has taken
    # the same name by shutdown, so we must not destroy it.
    lookups = Mock(side_effect=[set(), set(), {pa.SINK}, set()])
    monkeypatch.setattr(pa, "_private_nodes", lookups)
    sink = make_sink(tmp_path)
    assert not pactl.loaded
    sink.close()
    command.assert_called_once()
    assert command.call_args.args[0] == "create-node"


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
    if sink.pipewire:
        assert not pactl.moves
    else:
        assert pactl.moves == [("move-sink-input", "21", pa.SINK + "_48000")]
    assert pactl.unloaded == ["48"]
    pactl.lists["sink-inputs"] = [spotify(44100, **{"application.process.id": "1337"})]
    assert sink.refresh(force=True)
    assert sink.rate == 44100
    assert sum("module-null-sink" in args for args in pactl.loaded) == (1 if sink.pipewire else 2)
    sink.close()
    assert sorted(pactl.unloaded) == [str(i) for i in range(47, 47 + len(pactl.loaded))]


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


def test_pipewire_module_and_l24_follow_active_stream(pactl, tmp_path, monkeypatch):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    launch = Mock()
    monkeypatch.setattr(rtp, "Sender", launch)
    sink = make_sink(tmp_path, high_precision=True, prefer_inputstream=False)
    pactl.lists["sink-inputs"] = [
        spotify(44100), spotify(48000, index=22), dict(spotify(96000, index=23), corked=True)
    ]
    assert sink.refresh()
    launch.assert_called_once_with(pa.SINK + ".monitor", 48000, sink.endpoint, force_rate=True)
    # A policy manager may still move our playback and capture streams.
    pactl.lists["sink-inputs"] = [spotify(48000, sink=24)]
    pactl.lists["source-outputs"] = [
        {"index": 11, "source": 25, "properties": {"application.process.id": "999"}}
    ]
    launch.return_value.process.pid = 999
    assert not sink.refresh(force=True)
    assert pactl.moves == [
        ("move-sink-input", "21", pa.SINK),
        ("move-source-output", "11", pa.SINK + ".monitor"),
    ]
    assert len(pactl.loaded) == 1
    sink.close()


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
    monkeypatch.setattr(rtp, "Sender", Mock(return_value=sender))
    sink = make_sink(tmp_path, high_precision=True, prefer_inputstream=False)
    assert sink.refresh()
    path = tmp_path / "soloist.sdp"
    assert b"127 L24/44100/2" in path.read_bytes()
    assert sink.refresh()
    assert b"10 L16/44100/2" in path.read_bytes()


def test_default_inputstream_changes_pulse_monitor_in_place(pactl, tmp_path, monkeypatch):
    sender = Mock(url="soloist://first/audio")
    launch = Mock(return_value=sender)
    monkeypatch.setattr(pcm, "Sender", launch)
    sink = pa.AudioSink(23433, tmp_path / "soloist.sdp")
    assert sink.refresh()
    launch.assert_called_once_with(pa.SINK + ".monitor", 44100, sink.timeline, force_rate=False)
    assert not sink.refresh(force=True)
    pactl.lists["sink-inputs"] = [spotify(96000)]
    assert not sink.refresh(force=True)
    sender.switch.assert_called_once_with(pa.SINK + "_96000.monitor", 96000)
    assert sink.url == sender.url
    sender.close.assert_not_called()
    assert not (tmp_path / "soloist.sdp").exists()
    assert all(args[1] == "module-null-sink" for args in pactl.loaded)
    sink.close()
    sender.close.assert_called_once()


@pytest.mark.parametrize("failure", ["bind", "kodi", "capture", "switch"])
def test_inputstream_failure_switches_to_l24_and_stays_there(pactl, tmp_path, monkeypatch, failure):
    sender = Mock(url="soloist://test/audio")
    sender.thread.is_alive.return_value = failure != "capture"
    launch = Mock(return_value=sender, side_effect=OSError if failure == "bind" else None)
    fallback = Mock()
    monkeypatch.setattr(pcm, "Sender", launch)
    monkeypatch.setattr(rtp, "Sender", fallback)
    sink = make_sink(tmp_path, high_precision=True)
    assert sink.refresh()
    if failure == "switch":
        sender.switch.side_effect = OSError
        pactl.lists["sink-inputs"] = [spotify(48000)]
        sink._watch.dirty.set()
    if failure != "bind":
        assert sink.refresh(inputstream_failed=failure == "kodi")
        sender.close.assert_not_called()
        sink.finish_switch()
        sender.close.assert_called_once()
    assert sink.url == str(tmp_path / "soloist.sdp")
    expected = 48000 if failure == "switch" else 44100
    assert f"127 L24/{expected}/2" in (tmp_path / "soloist.sdp").read_text()
    assert not sink.refresh(inputstream_failed=True)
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
