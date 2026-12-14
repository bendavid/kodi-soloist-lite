import io
import queue
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import device
import pytest
import service
import soloist
import utils


@pytest.mark.parametrize("rate", [0, 44100, 48000])
@pytest.mark.parametrize("props", ["node.latency=256/48000", "{ node.latency=256/48000 }"])
def test_pipewire_clock_request_is_local_to_soloist(rate, props):
    env = {"PIPEWIRE_PROPS": props, "PULSE_PROP": "media.role=Music", "OTHER": "abc"}
    child = soloist._audio_env(env, "private", rate)
    assert child == {
        "PULSE_SINK": "private", "OTHER": "abc",
        "PIPEWIRE_PROPS": f"{{ node.latency=256/48000 node.force-rate={rate} }}",
        "PULSE_PROP": f"media.role=Music node.force-rate={rate}",
    }
    assert env == {"PIPEWIRE_PROPS": props, "PULSE_PROP": "media.role=Music", "OTHER": "abc"}
    assert soloist._audio_env(env, "private", None) == {**env, "PULSE_SINK": "private"}


@pytest.mark.parametrize("rate", [None, 0, 48000])
def test_key_only_on_stdin_and_audio_target_in_both_backends(monkeypatch, tmp_path, rate):
    host = SimpleNamespace(directory=tmp_path, env={"PULSE_SERVER": "unix:/tmp/pulse"})
    secret = "example-secret"
    setup = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(subprocess, "run", setup)
    assert soloist.setup_key(host, secret) == 0
    assert setup.call_args.kwargs["input"] == b"example-secret\n"
    assert secret not in str(setup.call_args.args)
    assert "setup-api-key" in setup.call_args.args[0]
    logs = []
    monkeypatch.setattr(utils, "log", logs.append)
    child = Mock(stdout=io.StringIO("error " + secret))
    child.poll.return_value = None
    child.wait.side_effect = [subprocess.TimeoutExpired("soloist", 3), 0]
    launch = Mock(return_value=child)
    monkeypatch.setattr(subprocess, "Popen", launch)
    daemon = soloist.Soloist(host, secret, "private_audio", 54321, pipewire_rate=rate)
    daemon.stop()
    child.terminate.assert_called_once()
    child.kill.assert_called_once()
    args = launch.call_args.args[0]
    assert args[0] == "./soloist"
    assert args[args.index("--initial-volume")+1] == "100"
    prefs = (tmp_path / "state/settings/prefs").read_text().splitlines()
    assert "audio.play_bitrate_enumeration=5" in prefs
    assert "audio.allow_downgrade=false" in prefs
    assert "audio.normalize_v2=true" in prefs
    assert args[args.index("--audio-device")+1] == "private_audio"
    assert args[args.index("--ws")+1] == "127.0.0.1:54321"
    env = {"PULSE_SERVER": "unix:/tmp/pulse", "PULSE_SINK": "private_audio"}
    if rate is not None:
        env["PIPEWIRE_PROPS"] = f"{{ node.force-rate={rate} }}"
        env["PULSE_PROP"] = f"node.force-rate={rate}"
    assert launch.call_args.kwargs["env"] == env
    assert host.env == {"PULSE_SERVER": "unix:/tmp/pulse"}
    assert "user" not in launch.call_args.kwargs
    assert secret not in str(launch.call_args)
    assert logs == ["soloist: error [redacted]"]


@pytest.mark.parametrize(("pin", "initial", "volume"), [
    ("false", "-5", None),
    ("false", "0", "0"),
    ("false", "65", "65"),
    ("true", "-5", "100"),
    ("true", "65", "100"),
])
def test_audio_preferences_applied_before_launch_independently_of_volume(
    tmp_path, monkeypatch, pin, initial, volume,
):
    settings = {
        "pin_volume": pin, "initial_volume": initial,
        "streaming_quality": "very_high", "normalize_volume": "false",
        "allow_downgrade": "true",
    }
    monkeypatch.setattr(utils.xbmcaddon.Addon, "getSetting", lambda self, k: settings.get(k, ""))

    def launch(args, **kwargs):
        assert "-5" not in args
        if volume is None:
            assert "--initial-volume" not in args
        else:
            assert args[args.index("--initial-volume") + 1] == volume
        prefs = (kwargs["cwd"] / "state/settings/prefs").read_text().splitlines()
        assert "audio.play_bitrate_enumeration=4" in prefs
        assert "audio.allow_downgrade=true" in prefs
        assert "audio.normalize_v2=false" in prefs
        return Mock(stdout=io.StringIO(), poll=Mock(return_value=0))

    monkeypatch.setattr(subprocess, "Popen", launch)
    host = SimpleNamespace(directory=tmp_path, env={})
    soloist.Soloist(host, "dummy", "private_audio", 54321).stop()


@pytest.mark.parametrize(("saved", "migrate"), [
    ('<setting id="initial_volume" default="true">80</setting>', True),
    ('<setting id="initial_volume">80</setting>', False),
    ('<setting id="initial_volume" default="false">80</setting>', False),
    ('<setting id="initial_volume">65</setting>', False),
    ('<setting id="different" default="true">80</setting>', False),
    ("<invalid>", False),
    (None, False),
])
def test_only_migrate_kodi_marked_old_volume_default(tmp_path, monkeypatch, saved, migrate):
    addon = Mock()
    monkeypatch.setattr(utils, "_ADDON", addon)
    monkeypatch.setattr(utils, "get_setting", lambda key: "80")
    if saved:
        (tmp_path / "settings.xml").write_text(f'<settings version="2">{saved}</settings>')
    utils.migrate_initial_volume(tmp_path)
    if migrate:
        addon.setSetting.assert_called_once_with("initial_volume", "100")
    else:
        addon.setSetting.assert_not_called()


def test_offer_optional_helper_only_when_absent(monkeypatch):
    commands = []
    monkeypatch.setattr(service.xbmc, "executebuiltin", lambda *args: commands.append(args))
    monkeypatch.setattr(service.xbmcaddon, "Addon", lambda addon: SimpleNamespace(
        getAddonInfo=lambda k: "/addons/" + addon))
    assert service._atomic_path() == "/addons/tools.libatomic"
    assert commands == [("InstallAddon(tools.libatomic)", True)]
    monkeypatch.setattr(service.xbmc, "getCondVisibility", lambda condition: True)
    assert service._atomic_path() == "/addons/tools.libatomic"
    assert len(commands) == 1


def test_only_local_playback_opens_audio_and_rate_changes_keep_the_same_session():
    s = service.Session.__new__(service.Session)
    s.send = Mock()
    s._events = queue.SimpleQueue()
    s._device = device.Device()
    s._player = Mock()
    s._player.inputstream_failed.return_value = False
    s._sink = Mock()
    s._sink.rate = None
    s._status = "idle"
    s._start_time = s._next_check = 0
    s._client = Mock()
    s._client.process.poll.return_value = None

    def rate(value):
        def refresh(**kwargs):
            changed = s._sink.rate is None
            s._sink.rate = value
            return changed
        s._sink.refresh.side_effect = refresh

    rate(44100)
    assert s.poll_interval == 0.1
    s._events.put({"type": "playback_state", "is_active": False, "status": "playing"})
    s.tick()
    s._sink.refresh.assert_not_called()
    s.send.assert_not_called()
    s._player.on_track.assert_called_once_with(None, active=False)
    s._events.put({"type": "device_changed", "is_active": True})
    s.tick()
    assert s.poll_interval == 0.025
    s.send.assert_called_once_with("get_queue", limit=1)
    s._sink.poll.assert_called_once_with(s.send)
    sync = {"type": "position_sync", "position": {"position_ms": 1234, "speed": 1}}
    s._events.put(sync)
    s.tick()
    s._sink.timeline.update.assert_called_with(sync, "playing")
    s.send.assert_called_once_with("get_queue", limit=1)
    upcoming = [{"item": {"uri": "spotify:track:next"}}]
    s._events.put({"type": "queue_changed", "upcoming": upcoming})
    s.tick()
    s._player.on_queue.assert_called_with(upcoming)
    s._player.on_status.assert_called_with("playing")
    s._player.on_status.reset_mock()
    s._events.put({"type": "track_changed", "item": upcoming[0]["item"]})
    s.tick()
    s._player.on_track.assert_called_with(upcoming[0]["item"], active=True)
    s._player.on_status.assert_not_called()
    rate(48000)
    s.tick()
    s.tick()
    s._player.set_source.assert_called_once_with(s._sink.url)
    s._events.put({"type": "playback_changed", "status": "paused"})
    s.tick()
    rate(44100)
    s._events.put({"type": "playback_changed", "status": "playing"})
    s.tick()
    s._player.on_status.assert_called_with("playing")
    s._player.set_source.assert_called_once_with(s._sink.url)
    s._events.put(None)
    s.tick()
    s._player.on_status.assert_called_with("idle")
    assert s._sink.stop.call_count == 2


@pytest.mark.parametrize("error", ["open", "callback", FileNotFoundError("parec"), RuntimeError("capture stopped")])
def test_audio_failure_pauses_once_and_allows_fresh_playback(monkeypatch, error):
    notice = Mock()
    monkeypatch.setattr(utils, "string", str)
    monkeypatch.setattr(utils, "notification", notice)
    s = service.Session.__new__(service.Session)
    s.send = Mock()
    s._events = queue.SimpleQueue()
    s._status = "playing"
    s._start_time = s._next_check = 0
    s._client = Mock()
    s._sink = Mock(rate=48000, url="soloist://second/audio")
    s._player = service.player.Player("soloist://first/audio", s.send)
    if error == "open":
        s._start_time = 1
        monkeypatch.setattr(s._player, "play", Mock(side_effect=RuntimeError("open failed")))
    else:
        s._player.on_status("playing")
        if error == "callback":
            s._player.onPlayBackError()
        else:
            s._sink.refresh.side_effect = error
    s.tick()
    s.tick()
    assert s._status == "idle"
    s._sink.stop.assert_called_once()
    s.send.assert_called_once_with("pause")
    notice.assert_called_once()
    if error == "open":
        assert not s._player.started
        monkeypatch.delattr(s._player, "play")
    else:
        assert s._player.started == ["soloist://first/audio"]

    s._sink.refresh.side_effect = None
    s._sink.refresh.return_value = True
    s._on_status("playing")
    s.tick()
    assert s._player.started[-1] == "soloist://second/audio"


@pytest.mark.parametrize("expiration", ["process", "setup"])
def test_expired_build_forces_download_and_retries(monkeypatch, tmp_path, expiration):
    monkeypatch.setattr(service.utils, "ADDON_PROFILE", str(tmp_path))
    monkeypatch.setattr(service.utils, "string", str)
    monkeypatch.setattr(service.utils, "notification", lambda *a, **kw: None)
    monkeypatch.setattr(service.runtime, "read_key", lambda _: "dummy")
    host = Mock(directory=tmp_path)
    monkeypatch.setattr(service.runtime, "Runtime", lambda *_: host)
    install = Mock()
    monkeypatch.setattr(service.download, "install", install)
    setup = Mock(side_effect=[10, 0] if expiration == "setup" else [0, 0])
    monkeypatch.setattr(service.soloist, "setup_key", setup)
    session = Mock()
    monkeypatch.setattr(service, "Session", lambda *_: session)
    monitor = service.Monitor()
    monitor.abortRequested = lambda: False
    monitor.waitForAbort = lambda t: monitor.onSettingsChanged()
    monitor._wait = lambda t: None
    session.tick.side_effect = [10, None] if expiration == "process" else [None]
    monitor._run_config()
    assert [c.kwargs["force"] for c in install.call_args_list] == [False, True]
    assert session.close.call_count == (2 if expiration == "process" else 1)
    assert monitor._session is None
