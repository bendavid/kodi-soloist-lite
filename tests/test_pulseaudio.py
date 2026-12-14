import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pcm
import pulseaudio as pa
import pytest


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
            "source-outputs": [{"index": 11, "properties": {"application.process.id": "999"}, "source": 23}],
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
    sender = Mock(url="soloist://test/audio")
    sender.process.pid = 999
    monkeypatch.setattr(pcm, "Sender", Mock(return_value=sender))
    monkeypatch.setattr(pa, "_Subscription", lambda: SimpleNamespace(dirty=threading.Event(), close=lambda: None))
    return controller


def make_sink(fixed_rate=0):
    sink = pa.AudioSink(fixed_rate)
    sink.pid = 1337
    return sink


def test_correct_routing_moves_nothing(pactl):
    sink = make_sink()
    assert sink.refresh()
    assert not sink.refresh(force=True)
    assert pactl.moves == []


def test_pipewire_reuses_one_adaptive_node_without_kodi_rescans(pactl, monkeypatch):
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
    sink = make_sink()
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
def test_pipewire_fixed_rate_ignores_input_changes(pactl, monkeypatch, rate):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    monkeypatch.setattr(pa.shutil, "which", lambda _: "/usr/bin/pw-cli")
    command = Mock(return_value=True)
    monkeypatch.setattr(pa, "_pw_cli", command)
    monkeypatch.setattr(pa, "_private_nodes", Mock(side_effect=[set(), {pa.SINK}, {pa.SINK}]))
    launch = Mock(return_value=Mock(url="soloist://tmp/audio"))
    monkeypatch.setattr(pcm, "Sender", launch)
    sink = make_sink(fixed_rate=rate)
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
    pactl, monkeypatch, created,
):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    monkeypatch.setattr(pa.shutil, "which", lambda _: "/usr/bin/pw-cli")
    command = Mock(return_value=created)
    monkeypatch.setattr(pa, "_pw_cli", command)
    sink = make_sink()
    assert pactl.loaded[0][1] == "module-null-sink"
    assert "norewinds=yes" not in pactl.loaded[0]
    assert not any(arg.startswith("rate=") for arg in pactl.loaded[0])
    sink.close()
    command.assert_called_once()
    assert pactl.unloaded == ["47"]


def test_native_pulse_does_not_use_pw_cli_even_if_installed(pactl, monkeypatch):
    monkeypatch.setattr(pa.shutil, "which", lambda _: "/usr/bin/pw-cli")
    command = Mock()
    monkeypatch.setattr(pa, "_pw_cli", command)
    sink = make_sink()
    assert "norewinds=yes" in pactl.loaded[0]
    sink.close()
    command.assert_not_called()


def test_wait_for_pipewire_pulse_and_preserve_a_replacement_sink(pactl, monkeypatch):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    monkeypatch.setattr(pa.shutil, "which", lambda _: "/usr/bin/pw-cli")
    monkeypatch.setattr(pa.time, "sleep", Mock())
    command = Mock(return_value=True)
    monkeypatch.setattr(pa, "_pw_cli", command)
    # The new sink appears on the second query. A different client has taken
    # the same name by shutdown, so we must not destroy it.
    lookups = Mock(side_effect=[set(), set(), {pa.SINK}, set()])
    monkeypatch.setattr(pa, "_private_nodes", lookups)
    sink = make_sink()
    assert not pactl.loaded
    sink.close()
    command.assert_called_once()
    assert command.call_args.args[0] == "create-node"


def test_moved_streams_are_moved_back_and_foreign_streams_are_untouched(pactl):
    sink = make_sink()
    sink.refresh()
    pactl.lists["source-outputs"] = [
        {"index": 11, "properties": {"application.process.id": "999"}, "source": 25},
        {"index": 12, "properties": {"application.process.id": "100"}, "source": 25},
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


@pytest.mark.parametrize("server", ["pulseaudio", "PulseAudio (on PipeWire 1.6)"])
def test_auto_switch_reuses_sinks_and_inputstream(pactl, server):
    pactl.name = server
    sink = make_sink()
    assert sink.refresh()
    url = sink.url
    for rate in [48000, 44100]:
        pactl.lists["sink-inputs"] = [spotify(rate)]
        sink._watch.dirty.set()
        assert not sink.refresh()
        assert sink.rate == rate and sink.url == url
    assert not pactl.unloaded
    assert len(pactl.loaded) == (1 if sink.pipewire else 2)
    sink.close()
    assert len(pactl.unloaded) == len(pactl.loaded)


def test_fixed_48khz_with_44100_input(pactl):
    sink = make_sink(48000)
    sink.refresh()
    assert {"rate=48000", "format=float32le", "channels=2"} <= set(pactl.loaded[0])
    pcm.Sender.assert_called_once_with(pa.SINK + ".monitor", 48000, sink.timeline, force_rate=False)


def test_pipewire_module_and_capture_follow_active_stream(pactl, monkeypatch):
    pactl.name = "PulseAudio (on PipeWire 1.6.12)"
    launch = Mock()
    monkeypatch.setattr(pcm, "Sender", launch)
    sink = make_sink()
    pactl.lists["sink-inputs"] = [
        spotify(44100), spotify(48000, index=22), dict(spotify(96000, index=23), corked=True)
    ]
    assert sink.refresh()
    launch.assert_called_once_with(pa.SINK + ".monitor", 48000, sink.timeline, force_rate=True)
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


def test_wait_for_first_input_no_churn_on_missing_or_broken_query(pactl, monkeypatch):
    sink = make_sink()
    pactl.lists["sink-inputs"] = []
    assert not sink.refresh(wait_for_input=True)
    assert sink.rate is None
    pactl.lists["sink-inputs"] = [spotify(32000)]
    assert sink.refresh()
    assert sink.rate == 32000
    monkeypatch.setattr(pa, "_pactl", lambda *args, quiet=False: "bad json")
    assert not sink.refresh(force=True)
    assert sink.rate == 32000


def test_default_inputstream_changes_pulse_monitor_in_place(pactl, monkeypatch):
    sender = Mock(url="soloist://first/audio")
    launch = Mock(return_value=sender)
    monkeypatch.setattr(pcm, "Sender", launch)
    sink = pa.AudioSink()
    assert sink.refresh()
    launch.assert_called_once_with(pa.SINK + ".monitor", 44100, sink.timeline, force_rate=False)
    assert not sink.refresh(force=True)
    pactl.lists["sink-inputs"] = [spotify(96000)]
    assert not sink.refresh(force=True)
    sender.switch.assert_called_once_with(pa.SINK + "_96000.monitor", 96000)
    assert sink.url == sender.url
    sender.close.assert_not_called()
    assert all(args[1] == "module-null-sink" for args in pactl.loaded)
    sink.close()
    sender.close.assert_called_once()


def test_recorder_exit_is_reported_and_releases_the_monitor(pactl):
    sink = make_sink()
    assert sink.refresh()
    sender = pcm.Sender.return_value
    sender.thread.is_alive.return_value = False
    with pytest.raises(RuntimeError, match="capture stopped"):
        sink.refresh()
    sink.stop()
    sender.close.assert_called_once()
    assert not sink.url and sink.rate is None
    sink.close()
    assert pactl.unloaded == ["47"]


def test_rate_switch_failure_can_be_cleaned_up(pactl):
    sink = make_sink()
    assert sink.refresh()
    sender = pcm.Sender.return_value
    sender.switch.side_effect = OSError
    pactl.lists["sink-inputs"] = [spotify(48000)]
    with pytest.raises(OSError):
        sink.refresh(force=True)
    sink.close()
    sender.close.assert_called_once()
    assert len(pactl.unloaded) == len(pactl.loaded)
