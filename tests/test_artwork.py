import http.client
from concurrent.futures import Future
from email.message import Message
from unittest.mock import MagicMock, Mock, call

import artwork
import player
import pytest

BASE = "https://i.scdn.co/image/ab67616d0000"
ALBUM = "1e81bff9807a9e629fce5ade"
ORIGINAL = BASE + "b273" + ALBUM
LARGE = BASE + "82c1" + ALBUM


@pytest.mark.parametrize(("status", "content_type", "length", "expected"), [
    (200, "image/jpeg", "12345", True),
    (200, "image/jpeg", None, True),
    (200, "image/jpeg", "0", False),
    (200, "text/html", "12345", False),
    (302, "image/jpeg", "12345", False),
    (404, "image/jpeg", "12345", False),
])
def test_probe_checks_only_image_headers(monkeypatch, status, content_type, length, expected):
    connect = MagicMock()
    monkeypatch.setattr(http.client, "HTTPSConnection", connect)
    connection = connect.return_value
    response = connection.getresponse.return_value.__enter__.return_value
    response.status = status
    response.headers = Message()
    response.headers["Content-Type"] = content_type
    response.getheader.return_value = length
    assert artwork._available(LARGE) is expected
    connect.assert_called_once_with("i.scdn.co", timeout=2)
    connection.request.assert_called_once_with("HEAD", "/image/ab67616d000082c1" + ALBUM)
    response.read.assert_not_called()
    connection.close.assert_called_once()


@pytest.mark.parametrize("error", [TimeoutError(), http.client.BadStatusLine("invalid")])
def test_probe_failure_is_harmless(monkeypatch, error):
    connection = Mock()
    monkeypatch.setattr(http.client, "HTTPSConnection", Mock(return_value=connection))
    connection.getresponse.side_effect = error
    assert not artwork._available(LARGE)
    connection.close.assert_called_once()


@pytest.fixture
def pool(monkeypatch):
    worker = Mock()
    worker.submit.side_effect = lambda *args: Future()
    monkeypatch.setattr(artwork, "ThreadPoolExecutor", lambda max_workers: worker)
    return worker


@pytest.mark.parametrize("source", [
    "", LARGE, BASE + "ffff" + ALBUM, ORIGINAL + "?token=x", ORIGINAL[:-1],
    ORIGINAL.replace("ab67616d", "ab676161"), ORIGINAL.replace("https:", "http:"),
    ORIGINAL.replace("i.scdn.co", "i.scdn.co.example.org"),
])
def test_only_known_spotify_album_sizes_are_probed(pool, source):
    art = artwork.Artwork()
    art.select(source)
    assert art.poll() is None
    pool.submit.assert_not_called()


def _track(cover):
    return {"decorations": {"visual_identity": {"cover": [{"size": "large", "url": cover}]}}}


@pytest.mark.parametrize("size", ["4851", "1e02", "b273"])
@pytest.mark.parametrize("available", [True, False])
def test_player_uses_original_immediately_and_upgrades_both_images_once(pool, size, available):
    lookup = Future()
    pool.submit.side_effect = [lookup]
    p = player.Player("soloist.sdp", Mock())
    p.playing = "soloist.sdp"
    p.onAVStarted()
    p.updateInfoTag = Mock()
    p._item.setArt = Mock()
    url = BASE + size + ALBUM
    p.on_track(_track(url))
    p._item.setArt.assert_called_once_with({"thumb": url, "fanart": url})
    pool.submit.assert_not_called()
    p.refresh_artwork()
    p.refresh_artwork()
    p.updateInfoTag.reset_mock()
    lookup.set_result(available)
    p.refresh_artwork()
    assert p.updateInfoTag.call_count == int(available)
    p.on_track(_track(url))
    p.refresh_artwork()
    expected = [call({"thumb": url, "fanart": url})]
    if available:
        expected.append(call({"thumb": LARGE, "fanart": LARGE}))
    assert p._item.setArt.call_args_list == expected
    pool.submit.assert_called_once_with(artwork._available, LARGE)
    assert not p.started and not p.stopped
    p.shutdown()
    pool.shutdown.assert_called_once()


def test_skip_discards_stale_probe_and_coalesces_intermediate_covers(pool):
    first, last = Future(), Future()
    pool.submit.side_effect = [first, last]
    art = artwork.Artwork()
    art.select(ORIGINAL)
    assert art.poll() is None
    for tail in ("2", "3"):
        art.select(ORIGINAL[:-1] + tail)
        assert art.poll() is None
    pool.submit.assert_called_once()
    first.set_result(True)
    assert art.poll() is None
    last.set_result(True)
    assert art.poll() == LARGE[:-1] + "3"
    assert art.poll() is None
    assert pool.submit.call_count == 2


def test_removed_cover_and_unrelated_playback_never_receive_stale_art(pool):
    lookup = Future()
    pool.submit.side_effect = [lookup]
    p = player.Player("soloist.sdp", Mock())
    p.playing = "soloist.sdp"
    p.onAVStarted()
    p._item.setArt = Mock()
    p.on_track(_track(ORIGINAL))
    p.refresh_artwork()
    p.on_track(None)
    p._item.setArt.assert_called_with({"thumb": "", "fanart": ""})
    p._item.setArt.reset_mock()
    lookup.set_result(True)
    p.refresh_artwork()
    p._item.setArt.assert_not_called()
    p.playing = "movie.mkv"
    p.updateInfoTag = Mock()
    p.on_track(_track(ORIGINAL))
    p.refresh_artwork()
    p.updateInfoTag.assert_not_called()


def test_defer_upgrades_and_metadata_updates_until_kodi_has_opened_audio(pool):
    p = player.Player("unix:///private/audio.caf", Mock())
    p.updateInfoTag = Mock()
    p.on_status("playing")
    p.playing = p.started[0]
    p.on_track(_track(ORIGINAL))
    p.refresh_artwork()
    p.updateInfoTag.assert_not_called()
    pool.submit.assert_not_called()
    p.onAVStarted()
    p.updateInfoTag.assert_called_once_with(p._item)
    p.refresh_artwork()
    pool.submit.assert_called_once_with(artwork._available, LARGE)
