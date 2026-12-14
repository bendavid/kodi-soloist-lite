import http.client
import io
from concurrent.futures import Future
from email.message import Message
from unittest.mock import MagicMock, Mock, call

import artwork
import player
import pytest
from PIL import Image

BASE = "https://i.scdn.co/image/ab67616d0000"
ALBUM = "1e81bff9807a9e629fce5ade"
ORIGINAL = BASE + "b273" + ALBUM
LARGE = BASE + "82c1" + ALBUM
LARGE_ID = LARGE.rsplit("/", 1)[1]
SECOND = ORIGINAL[:-1] + "2"


def _track(cover):
    return {"decorations": {"visual_identity": {"cover": [{"size": "large", "url": cover}]}}}


def _image(size=(120, 120)):
    # Red edges make it possible to distinguish a fit from a centre crop.
    pixels = Image.new("RGB", size, "red")
    pixels.paste("white", (8, 8, size[0] - 8, size[1] - 8))
    data = io.BytesIO()
    pixels.save(data, format="PNG")
    return data.getvalue()


@pytest.mark.parametrize(("status", "content_type", "body", "expected"), [
    (200, "image/jpeg", b"ok", b"ok"),
    (200, "image/png", b"ok", b"ok"),
    (200, "image/jpeg", b"too big", None),
    (200, "text/html", b"bad", None),
    (302, "image/jpeg", b"bad", None),
    (404, "image/jpeg", b"bad", None),
])
def test_one_bounded_download_without_redirects(monkeypatch, status, content_type, body, expected):
    connect = MagicMock()
    monkeypatch.setattr(http.client, "HTTPSConnection", connect)
    monkeypatch.setattr(artwork, "_MAX_BYTES", 3)
    connection = connect.return_value
    response = connection.getresponse.return_value.__enter__.return_value
    response.status = status
    response.headers = Message()
    response.headers["Content-Type"] = content_type
    response.read.return_value = body
    assert artwork._download("i.scdn.co", LARGE_ID) == expected
    connect.assert_called_once_with("i.scdn.co", timeout=3)
    connection.request.assert_called_once_with("GET", "/image/" + LARGE_ID)
    if status == 200 and content_type.startswith("image/"):
        response.read.assert_called_once_with(4)
    else:
        response.read.assert_not_called()
    connection.close.assert_called_once()


@pytest.mark.parametrize("size", ["4851", "1e02", "b273", "82c1"])
@pytest.mark.parametrize("host", ["i.scdn.co", "image-cdn-ak.spotifycdn.com", "image-cdn-fa.spotifycdn.com"])
def test_high_resolution_first_and_original_thumb_preserved(monkeypatch, tmp_path, size, host):
    data = _image()
    download = Mock(return_value=data)
    monkeypatch.setattr(artwork, "_download", download)
    url = BASE.replace("i.scdn.co", host) + size + ALBUM
    cover = artwork._prepare(url, artwork._preferred(url), (160, 90), tmp_path)
    download.assert_called_once_with(host, LARGE_ID)
    assert cover.thumb.startswith("special://temp/soloist-art-")
    assert (tmp_path / cover.thumb.removeprefix("special://temp/")).read_bytes() == data
    assert cover.fanart.endswith("/background.png")
    assert (tmp_path / cover.fanart.removeprefix("special://temp/")).is_file()
    cover.close()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("source", "screen", "box"), [
    ((120, 120), (160, 90), (35, 0, 125, 90)),
    ((120, 120), (120, 90), (15, 0, 105, 90)),
    ((120, 120), (90, 160), (0, 35, 90, 125)),
    ((240, 120), (120, 90), (0, 15, 120, 75)),
    ((120, 240), (120, 90), (37, 0, 82, 90)),
])
def test_background_centres_entire_cover_without_stretch(tmp_path, source, screen, box):
    path = tmp_path / "art.png"
    artwork._frame(_image(source), screen, path)
    with Image.open(path) as frame:
        assert frame.size == screen
        assert frame.getbbox() == box
        left, top, right, bottom = box
        for point in ((left, top), (left, bottom - 1), (right - 1, top), (right - 1, bottom - 1)):
            assert frame.getpixel(point) == (255, 0, 0)


@pytest.mark.parametrize("failure", [
    None, b"invalid", TimeoutError(), http.client.BadStatusLine("invalid"),
])
def test_missing_or_damaged_large_cover_falls_back_and_still_fits(monkeypatch, tmp_path, failure):
    download = Mock(side_effect=[failure, _image()])
    monkeypatch.setattr(artwork, "_download", download)
    cover = artwork._prepare(ORIGINAL, LARGE_ID, (160, 90), tmp_path)
    assert download.call_args_list == [
        call("i.scdn.co", LARGE_ID), call("i.scdn.co", ORIGINAL.rsplit("/", 1)[1]),
    ]
    assert cover.fanart.endswith("/background.png")
    assert len(list(tmp_path.iterdir())) == 1
    cover.close()
    assert not list(tmp_path.iterdir())


def test_no_pillow_still_supplies_large_thumbnail(monkeypatch, tmp_path):
    monkeypatch.setattr(artwork, "_download", Mock(return_value=_image()))
    monkeypatch.setattr(artwork, "_frame", Mock(side_effect=ImportError()))
    assert artwork._prepare(ORIGINAL, LARGE_ID, (160, 90), tmp_path) == artwork._Cover(LARGE)
    assert not list(tmp_path.iterdir())


def test_non_album_image_keeps_its_own_id_and_no_duplicate_requests(monkeypatch, tmp_path):
    source = ORIGINAL.replace("ab67616d", "ab676161")
    download = Mock(return_value=None)
    monkeypatch.setattr(artwork, "_download", download)
    result = artwork._prepare(source, artwork._preferred(source), (160, 90), tmp_path)
    assert result == artwork._Cover(source)
    download.assert_called_once_with("i.scdn.co", source.rsplit("/", 1)[1])


@pytest.fixture
def pool(monkeypatch):
    worker = Mock()
    worker.submit.side_effect = lambda *args: Future()
    monkeypatch.setattr(artwork, "ThreadPoolExecutor", lambda max_workers: worker)
    return worker


@pytest.mark.parametrize("source", [
    "", ORIGINAL + "?token=x", ORIGINAL[:-1], ORIGINAL.replace("https:", "http:"),
    ORIGINAL.replace("i.scdn.co", "i.scdn.co.example.org"), ORIGINAL + "#fragment",
])
def test_unrecognised_urls_never_reach_worker(pool, tmp_path, source):
    art = artwork.Artwork(tmp_path)
    art.current = source
    assert art.poll() == ({"thumb": source, "fanart": ""} if source else None)
    pool.submit.assert_not_called()


def test_first_cover_starts_immediately_and_is_ready_when_audio_opens(pool):
    job = Future()
    pool.submit.side_effect = [job]
    p = player.Player("soloist://private/audio", Mock())
    p.updateInfoTag = Mock()
    p._item.setArt = Mock()
    p.on_track(_track(ORIGINAL))
    pool.submit.assert_called_once_with(artwork._prepare, ORIGINAL, LARGE_ID, (1920, 1080), "special://temp/")
    p._item.setArt.assert_not_called()
    p.on_status("playing")
    p.playing = p.started[0]
    p.refresh_artwork()
    p.updateInfoTag.assert_not_called()
    job.set_result(artwork._Cover("large", "fitted"))
    p.onAVStarted()
    p._item.setArt.assert_called_once_with({"thumb": "large", "fanart": "fitted"})
    p.updateInfoTag.assert_called_once_with(p._item)
    p.on_track(_track(ORIGINAL))
    p.refresh_artwork()
    pool.submit.assert_called_once()
    p._item.setArt.assert_called_once()


def test_queue_prepares_only_next_track_and_never_replaces_current(pool):
    current, upcoming = Future(), Future()
    pool.submit.side_effect = [current, upcoming]
    p = player.Player("soloist://private/audio", Mock())
    p.playing = "soloist://private/audio"
    p.onAVStarted()
    p.updateInfoTag = Mock()
    p._item.setArt = Mock()
    p.on_track(_track(ORIGINAL))
    p.on_queue([{"item": _track(SECOND)}, {"item": _track(ORIGINAL[:-1] + "3")}])
    p.refresh_artwork()
    pool.submit.assert_called_once()
    current.set_result(artwork._Cover("current", "current-full"))
    p.refresh_artwork()
    assert pool.submit.call_args.args[1:3] == (SECOND, LARGE_ID[:-1] + "2")
    upcoming.set_result(artwork._Cover("next", "next-full"))
    p.refresh_artwork()
    p._item.setArt.assert_called_once_with({"thumb": "current", "fanart": "current-full"})
    # Queue and track metadata can advertise different sizes of the same cover.
    p.on_track(_track(SECOND.replace("b273", "1e02")))
    p._item.setArt.assert_called_with({"thumb": "next", "fanart": "next-full"})
    p.on_queue([])
    p.refresh_artwork()
    assert pool.submit.call_count == 2
    assert not p.started and not p.stopped
    p.shutdown()
    pool.shutdown.assert_called_once_with(wait=False)


def test_skip_discards_stale_result_and_coalesces_intermediate_covers(pool, tmp_path):
    first, last = Future(), Future()
    pool.submit.side_effect = [first, last]
    art = artwork.Artwork(tmp_path)
    art.current = ORIGINAL
    assert art.poll() is None
    for tail in ("2", "3"):
        art.current = ORIGINAL[:-1] + tail
        assert art.poll() is None
    pool.submit.assert_called_once()
    first.set_result(artwork._Cover("stale"))
    assert art.poll() is None
    last.set_result(artwork._Cover("new", "new-full"))
    assert art.poll() == {"thumb": "new", "fanart": "new-full"}
    assert art.poll() is None
    assert pool.submit.call_count == 2


def test_removed_cover_and_unrelated_playback_never_receive_stale_art(pool):
    lookup = Future()
    pool.submit.side_effect = [lookup]
    p = player.Player("soloist://private/audio", Mock())
    p.playing = "soloist://private/audio"
    p.onAVStarted()
    p._item.setArt = Mock()
    p.on_track(_track(ORIGINAL), active=False)
    pool.submit.assert_not_called()
    p.on_track(_track(ORIGINAL))
    p.on_track(None)
    lookup.set_result(artwork._Cover("late"))
    p.refresh_artwork()
    p._item.setArt.assert_not_called()
    p.playing = "movie.mkv"
    p.updateInfoTag = Mock()
    p.on_track(_track(ORIGINAL))
    p.on_track(None)
    p._item.setArt.assert_called_with({"thumb": "", "fanart": ""})
    p.refresh_artwork()
    p.updateInfoTag.assert_not_called()


def test_unexpected_decoder_error_falls_back_without_repeated_work(pool, tmp_path):
    job = Future()
    pool.submit.side_effect = [job]
    art = artwork.Artwork(tmp_path)
    art.current = ORIGINAL
    art.poll()
    job.set_exception(RuntimeError("decoder failed"))
    assert art.poll() == {"thumb": ORIGINAL, "fanart": ""}
    assert art.poll() is None
    pool.submit.assert_called_once()


def test_temporary_images_are_bounded_and_late_work_is_cleaned_up(pool, tmp_path):
    jobs = [Future() for _ in range(5)]
    pool.submit.side_effect = jobs
    art = artwork.Artwork(tmp_path)
    files = [Mock() for _ in jobs]
    for i, job in enumerate(jobs):
        art.current = ORIGINAL[:-1] + str(i)
        art.poll()
        if i < 4:
            job.set_result(artwork._Cover(str(i), files=files[i]))
            art.poll()
    files[0].close.assert_called_once()
    files[3].close.assert_not_called()
    art.close()
    jobs[-1].set_result(artwork._Cover("latest", files=files[-1]))
    for directory in files:
        directory.close.assert_called_once()
