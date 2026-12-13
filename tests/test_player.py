import player

URL = "soloist.sdp"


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


def test_resume_after_a_rate_change_reopens_instead_of_resuming_old_stream():
    p = _player(URL)
    p.on_status("playing")
    p.onAVStarted()
    p.on_status("paused")
    p.on_status("playing", format_changed=True)
    assert p.stopped == 1
    p.playing = None
    p.onPlayBackStopped()
    assert p.started == [URL]
