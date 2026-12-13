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


def test_key_only_on_stdin_and_audio_target_in_both_backends(monkeypatch, tmp_path):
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
    daemon = soloist.Soloist(host, secret, "private_audio", 54321)
    daemon.stop()
    child.terminate.assert_called_once()
    child.kill.assert_called_once()
    args = launch.call_args.args[0]
    assert args[0] == "./soloist"
    assert args[args.index("--audio-device")+1] == "private_audio"
    assert args[args.index("--ws")+1] == "127.0.0.1:54321"
    assert launch.call_args.kwargs["env"] == {**host.env, "PULSE_SINK": "private_audio"}
    assert "user" not in launch.call_args.kwargs
    assert secret not in str(launch.call_args)
    assert logs == ["soloist: error [redacted]"]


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


def test_only_local_playback_opens_audio_and_rate_changes_reopen_once():
    s = service.Session.__new__(service.Session)
    s._events = queue.SimpleQueue()
    s._device = device.Device()
    s._player = Mock()
    s._player.caf_failed.return_value = False
    s._sink = Mock()
    s._sink.rate = None
    s._status = "idle"
    s._start_time = s._next_check = 0
    s._client = Mock()
    s._client.process.poll.return_value = None

    def rate(value):
        def refresh(**kwargs):
            changed = s._sink.rate != value
            s._sink.rate = value
            return changed
        s._sink.refresh.side_effect = refresh

    rate(44100)
    s._events.put({"type": "playback_state", "is_active": False, "status": "playing"})
    s.tick()
    s._sink.refresh.assert_not_called()
    s._events.put({"type": "device_changed", "is_active": True})
    s.tick()
    s._player.on_status.assert_called_with("playing", format_changed=False)
    s._player.reopen.assert_not_called()
    rate(48000)
    s.tick()
    s.tick()
    s._player.reopen.assert_called_once()
    s._events.put({"type": "playback_changed", "status": "paused"})
    s.tick()
    rate(44100)
    s._events.put({"type": "playback_changed", "status": "playing"})
    s.tick()
    s._player.on_status.assert_called_with("playing", format_changed=True)
    s._player.reopen.assert_called_once()
    s._events.put(None)
    s.tick()
    s._player.on_status.assert_called_with("idle")
    assert s._sink.stop.call_count == 2


def test_caf_failure_restarts_kodi_from_the_new_url_on_the_service_thread():
    s = service.Session.__new__(service.Session)
    s._events = queue.SimpleQueue()
    s._status = "playing"
    s._start_time = s._next_check = 0
    s._client = Mock()
    s._sink = Mock(rate=48000, url="soloist.sdp")
    s._sink.refresh.side_effect = [True, False]
    commands = []
    s._player = service.player.Player("unix:///tmp/soloist-example/audio.caf", commands.append)
    s._player.on_status("playing")
    s._player.onPlayBackStopped()
    assert len(s._player.started) == 1
    s.tick()
    assert s._sink.refresh.call_args.kwargs["caf_failed"]
    s._sink.finish_switch.assert_called_once()
    s.tick()
    assert not s._sink.refresh.call_args.kwargs["caf_failed"]
    assert s._player.started == ["unix:///tmp/soloist-example/audio.caf", "soloist.sdp"]
    assert not commands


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
