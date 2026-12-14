import json
from unittest.mock import Mock

import player
import pytest

URL = "soloist.sdp"
INPUTSTREAM = "soloist://soloist-example/audio"


def _player(playing):
    p = player.Player(URL, lambda command, **fields: None)
    p.playing = playing
    return p


def test_idle_stops_our_stream():
    p = _player(URL)

    p.on_status("idle")

    assert p.stopped == 1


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


def test_rate_switch_waits_for_close_without_echoing_pause_or_takeover(monkeypatch):
    commands = []
    notices = []
    monkeypatch.setattr(player.xbmc, "executebuiltin", lambda cmd, wait: notices.append(cmd))
    p = player.Player(URL, commands.append)
    p.on_status("playing")
    p.playing = URL
    p.onAVStarted()
    p.reopen()
    assert p.stopped == 1
    assert p.started == [URL]
    p.playing = None
    p.onPlayBackStopped()
    assert p.started == [URL, URL]
    assert not commands
    assert len(notices) == 1
    p.playing = URL
    p.onAVStarted()
    p.onPlayBackStopped()
    assert commands == ["pause"]


def test_reopen_cancelled_when_another_player_takes_over():
    p = _player(URL)
    p.on_status("playing")
    p.onAVStarted()
    p.reopen()
    p.playing = "movie.mkv"
    p.onPlayBackStopped()
    assert p.started == []


def test_resume_after_a_rate_change_reopens_instead_of_resuming_old_stream(monkeypatch):
    p = _player(URL)
    monkeypatch.setattr(p, "_set_kodi_paused", lambda paused: True)
    p.on_status("playing")
    p.onAVStarted()
    assert p.on_status("paused")
    p.on_status("playing", format_changed=True)
    assert p.stopped == 1
    p.playing = None
    p.onPlayBackStopped()
    assert p.started == [URL]


def test_live_rtp_pause_rejected_closes_stream_and_resume_starts_fresh(monkeypatch):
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


def test_inputstream_opens_untagged_with_native_demuxer_then_updates_metadata_and_switches_socket():
    commands = []
    p = player.Player(URL, commands.append)
    p.play = Mock()
    p.updateInfoTag = Mock()
    p.set_source(INPUTSTREAM)
    p.on_status("playing")
    url, opening = p.play.call_args.args
    assert url == opening.path == INPUTSTREAM
    assert opening.properties == {"inputstream": "inputstream.soloist"}
    assert not opening.lookup
    assert opening is not p._item
    p.playing = INPUTSTREAM
    p.onAVStarted()
    p.updateInfoTag.assert_called_once_with(p._item)
    assert p._item.path == INPUTSTREAM
    second = INPUTSTREAM.replace("example", "second")
    p.set_source(second)
    p.reopen()
    assert p.stopped == 1
    p.playing = None
    p.onPlayBackStopped()
    url, reopened = p.play.call_args.args
    assert url == reopened.path == second
    assert reopened is not opening
    assert reopened.properties == opening.properties
    assert p._item.path == second
    p.playing = second
    p.onAVStarted()
    p.playing = None
    p.onPlayBackStopped()
    assert not p.inputstream_failed()
    assert commands == ["pause"]


@pytest.mark.parametrize("callback", ["onPlayBackStopped", "onPlayBackError", "onPlayBackEnded"])
def test_failed_inputstream_open_retries_once_without_forcing_inputstream_on_sdp(callback, monkeypatch):
    notices = Mock()
    monkeypatch.setattr(player.xbmc, "executebuiltin", notices)
    commands = []
    p = player.Player(INPUTSTREAM, commands.append)
    p.play = Mock()
    p.on_status("playing")
    getattr(p, callback)()
    assert p.inputstream_failed()
    assert not p.inputstream_failed()
    p.set_source(URL)
    p.on_status("playing", format_changed=True)
    assert p.play.call_args.args == (URL, p._item)
    assert "inputstream" not in p._item.properties
    assert "isrealtimestream" not in p._item.properties
    p.onPlayBackError()
    assert not p.inputstream_failed()
    notices.assert_called_once()
    assert not commands


@pytest.mark.parametrize("cancel", [None, "idle", "paused", "release", "other", "started"])
def test_inputstream_open_timeout_only_when_still_wanted(cancel, monkeypatch):
    now = 10
    monkeypatch.setattr(player.time, "monotonic", lambda: now)
    p = player.Player(INPUTSTREAM, lambda command: None)
    p.on_status("playing")
    assert not p.inputstream_failed()
    if cancel == "release":
        p.on_release()
    elif cancel == "other":
        p.playing = "movie.mkv"
    elif cancel == "started":
        p.playing = INPUTSTREAM
        p.onAVStarted()
    elif cancel:
        p.on_status(cancel)
        p.onPlayBackStopped()
    now += 6
    assert p.inputstream_failed() == (cancel is None)
    assert not p.inputstream_failed()
