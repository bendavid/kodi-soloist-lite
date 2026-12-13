"""Check for larger Spotify album covers without delaying playback."""

import http.client
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

# Only Spotify's square album covers use these size codes. Leave artist
# photos, playlists, signed URLs and already full-size artwork untouched.
_COVER = re.compile(r"https://i\.scdn\.co/image/ab67616d0000(?:4851|1e02|b273)([0-9a-f]{24})")


def _available(url):
    # Kodi downloads and caches the image itself. Probe only the headers on
    # the known host and decline redirects to other paths or hosts.
    try:
        with closing(http.client.HTTPSConnection("i.scdn.co", timeout=2)) as connection:
            connection.request("HEAD", url.removeprefix("https://i.scdn.co"))
            with connection.getresponse() as response:
                return (
                    response.status == 200
                    and response.headers.get_content_type() == "image/jpeg"
                    and response.getheader("Content-Length") != "0"
                )
    except (OSError, http.client.HTTPException):
        return False


class Artwork:
    """Keep one probe in flight, even when skipping rapidly through albums."""

    def __init__(self):
        self._pool = ThreadPoolExecutor(max_workers=1)
        self._pending = None
        self._source = ""
        self._candidate = None

    def select(self, url):
        """Apply the supplied cover immediately, once per change of artwork."""
        if self._source == url:
            return False
        self._source = url
        match = _COVER.fullmatch(url)
        self._candidate = "https://i.scdn.co/image/ab67616d000082c1" + match[1] if match else None
        return True

    def poll(self):
        """Return an upgrade once, only if it still matches the current cover."""
        if not self._candidate:
            return None
        if self._pending:
            url, check = self._pending
            if not check.done():
                return None
            self._pending = None
            if url == self._candidate:
                self._candidate = None
                return url if check.result() else None
        self._pending = self._candidate, self._pool.submit(_available, self._candidate)
        return None

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
