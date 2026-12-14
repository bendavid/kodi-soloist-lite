"""Prepare the current and next Spotify covers without blocking playback."""

import http.client
import io
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path

# Only download static images from known Spotify hosts. Never follow redirects
# or change signed URLs, artist photos or playlist artwork into album covers.
_IMAGE = re.compile(r"https://(i\.scdn\.co|image-cdn-(?:ak|fa)\.spotifycdn\.com)/image/([0-9a-f]{40})")
_ALBUM = re.compile(r"ab67616d0000(?:4851|1e02|b273)([0-9a-f]{24})")
_MAX_BYTES = 12 * 1024 * 1024


def _preferred(url):
    """A queue entry and the playing track may advertise different sizes."""
    match = _IMAGE.fullmatch(url)
    if match:
        return _ALBUM.sub(r"ab67616d000082c1\g<1>", match[2])


def _download(host, image_id):
    with closing(http.client.HTTPSConnection(host, timeout=3)) as connection:
        connection.request("GET", "/image/" + image_id)
        with connection.getresponse() as response:
            if response.status != 200 or response.headers.get_content_type() not in (
                "image/jpeg", "image/png", "image/webp",
            ):
                return None
            data = response.read(_MAX_BYTES + 1)
            return data if len(data) <= _MAX_BYTES else None


def _frame(data, screen, target):
    """Estuary scales fanart to fill the screen. Fit the entire cover inside it."""
    from PIL import Image

    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
        if image.width * image.height > 4096 * 4096:
            raise ValueError("Oversized cover")
        width, height = screen
        # Avoid upscaling small covers or allocating a canvas larger than 4K.
        scale = min(1, 3840 / max(screen), max(image.width / width, image.height / height))
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        image.thumbnail(size, Image.LANCZOS)
        canvas = Image.new("RGB", size)
        canvas.paste(image, ((size[0] - image.width) // 2, (size[1] - image.height) // 2))
        canvas.save(target, compress_level=1)
        return image.format.lower()


@dataclass
class _Cover:
    thumb: str
    fanart: str = ""
    files: ExitStack | None = None

    def close(self):
        if self.files:
            self.files.close()


def _prepare(source, preferred, screen, temp_root):
    host, original = _IMAGE.fullmatch(source).groups()
    for image_id in dict.fromkeys((preferred, original)):
        try:
            data = _download(host, image_id)
            if not data:
                continue
            with ExitStack() as stack:
                files = tempfile.TemporaryDirectory(
                    dir=temp_root, prefix="soloist-art-", ignore_cleanup_errors=True,
                )
                folder = Path(stack.enter_context(files))
                extension = _frame(data, screen, folder / "background.png")
                (folder / f"cover.{extension}").write_bytes(data)
                # Kodi treats special://temp as cached. This avoids downloading
                # the image twice and bypasses Kodi's thumbnail size limit.
                base = f"special://temp/{folder.name}/"
                return _Cover(base + "cover." + extension, base + "background.png", stack.pop_all())
        except ImportError:
            # Some minimal Kodi installations omit Pillow.
            return _Cover(f"https://{host}/image/{image_id}")
        except (OSError, ValueError, http.client.HTTPException):
            continue
    return _Cover(source)


class Artwork:
    """One worker, with priority for the current track over queue lookahead."""

    def __init__(self, temp_root):
        self._temp_root = temp_root
        self.screen = (1920, 1080)
        self._pool = ThreadPoolExecutor(max_workers=1)
        self._pending = None
        self._ready = {}
        self.current = self.upcoming = ""
        self._shown = ("", "")

    def poll(self, active=True):
        """Return only changes, never displaying a speculative or stale cover."""
        current = (_preferred(self.current), self.screen)
        upcoming = (_preferred(self.upcoming), self.screen)
        if self._pending and self._pending[2].done():
            key, url, job = self._pending
            self._pending = None
            # An unexpected decoder error must never interrupt the audio.
            self._ready[key] = _Cover(url) if job.exception() else job.result()
            # Keep one previous cover around for the skin's fade transition.
            if len(self._ready) > 3:
                old = next(k for k in self._ready if k not in (current, upcoming))
                self._ready.pop(old).close()

        if active and not self._pending:
            for key, url in ((current, self.current), (upcoming, self.upcoming)):
                if key[0] and key not in self._ready:
                    job = self._pool.submit(_prepare, url, key[0], self.screen, self._temp_root)
                    self._pending = key, url, job
                    break

        cover = self._ready.get(current)
        if cover:
            art = (cover.thumb, cover.fanart)
        elif current[0]:
            # Clear the last album during a cold lookup. Never flash the
            # low-resolution original while the large one is downloading.
            art = ("", "")
        else:
            art = (self.current, "")
        if art != self._shown:
            self._shown = art
            return {"thumb": art[0], "fanart": art[1]}

    def close(self):
        self._pool.shutdown(wait=False)
        if self._pending:
            self._pending[2].add_done_callback(_discard)
        for cover in self._ready.values():
            cover.close()


def _discard(job):
    if not job.exception():
        job.result().close()
