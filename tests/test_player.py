import json
from unittest.mock import Mock

import player
import pytest

URL = "soloist://soloist-example/audio"


def _player(playing):
    p = player.Player(URL, lambda command, **fields: None)
    p.playing = playing
    return p


def test_idle_stops_our_stream():
    p = _player(URL)

    p.on_status("idle")

    assert p.stopped == 1


def test_unidentified_playback_does_not_belong_to_an_unopened_stream():
    p = player.Player("", Mock())
    p.playing = ""
    p.on_status("idle")
    assert p.stopped == 0


def test_idle_after_a_release_leaves_kodi_to_the_client():
    p = _player(URL)

    p.on_release()
    p.on_status("paused")
    p.on_status("idle")

    assert p.stopped == 0


def test_playback_after_a_release_is_mirrored_again():
    p = _player(None)
    p.on_release()
    p.on_status("idle")

    p.on_status("playing")
    p.playing = URL
    p.on_status("idle")

    assert p.started == [URL]
    assert p.stopped == 1


def test_resume_uses_the_open_player(monkeypatch):
    p = _player(URL)
    pause = Mock(return_value=True)
    monkeypatch.setattr(p, "_set_kodi_paused", pause)
    p.on_status("playing")
    p.onAVStarted()
    assert p.on_status("paused")
    pause.assert_called_once_with(True)
    monkeypatch.setattr(p, "_kodi_paused", lambda: True)
    p.on_status("playing")
    pause.assert_called_with(False)
    assert not p.stopped and not p.started


def test_rejected_pause_closes_stream_and_resume_starts_fresh(monkeypatch):
    def rpc(request):
        cmd = json.loads(request)
        if cmd["method"] == "Player.GetActivePlayers":
            return '{"result":[{"type":"audio","playerid":0}]}'
        assert cmd["method"] == "Player.PlayPause"
        assert cmd["params"] == {"playerid": 0, "play": False}
        return '{"error":{"code":-32100,"message":"Failed to execute method."}}'

    monkeypatch.setattr(player.xbmc, "executeJSONRPC", rpc)
    commands = []
    p = player.Player(URL, commands.append)
    p.playing = URL
    p.on_status("playing")
    p.onAVStarted()
    assert not p.on_status("paused")
    assert p.stopped == 1
    p.playing = None
    p.onPlayBackStopped()
    p.on_status("playing")
    assert p.started == [URL]
    assert not commands


def test_inputstream_opens_untagged_with_native_demuxer_then_updates_metadata():
    commands = []
    p = player.Player(URL, commands.append)
    p.play = Mock()
    p.updateInfoTag = Mock()
    p.on_status("playing")
    url, opening = p.play.call_args.args
    assert url == opening.path == URL
    assert opening.properties == {"inputstream": "inputstream.soloist"}
    assert not opening.lookup
    assert opening is not p._item
    p.playing = URL
    p.onAVStarted()
    p.updateInfoTag.assert_called_once_with(p._item)
    assert p._item.path == URL
    p.playing = None
    p.onPlayBackStopped()
    assert not p.inputstream_failed()
    assert commands == ["pause"]


@pytest.mark.parametrize("callback", ["onPlayBackStopped", "onPlayBackError", "onPlayBackEnded"])
def test_failed_inputstream_open_reported_once(callback, monkeypatch):
    notices = Mock()
    monkeypatch.setattr(player.xbmc, "executebuiltin", notices)
    commands = []
    p = player.Player(URL, commands.append)
    p.play = Mock()
    p.on_status("playing")
    getattr(p, callback)()
    assert p.inputstream_failed()
    assert not p.inputstream_failed()
    assert p.play.call_count == 1
    notices.assert_called_once()
    assert not commands


@pytest.mark.parametrize("cancel", [None, "idle", "paused", "release", "other", "started"])
def test_inputstream_open_timeout_only_when_still_wanted(cancel, monkeypatch):
    now = 10
    monkeypatch.setattr(player.time, "monotonic", lambda: now)
    p = player.Player(URL, lambda command: None)
    p.on_status("playing")
    assert not p.inputstream_failed()
    if cancel == "release":
        p.on_release()
    elif cancel == "other":
        p.playing = "movie.mkv"
    elif cancel == "started":
        p.playing = URL
        p.onAVStarted()
    elif cancel:
        p.on_status(cancel)
        p.onPlayBackStopped()
    now += 6
    assert p.inputstream_failed() == (cancel is None)
    assert not p.inputstream_failed()
