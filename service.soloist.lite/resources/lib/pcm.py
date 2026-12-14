"""Float32 audio and track time for Kodi's inputstream.soloist (native/soloist.cpp)."""

import os
import secrets
import socket
import struct
import threading
import time
from collections import deque
from typing import NamedTuple

import capture
import utils

_HEADER = struct.Struct("<5I")  # sample rate, position and duration (ms), track serial, live
_SEEK = struct.Struct("<2I")  # track serial, absolute position (ms)
_INT_MAX = 2**31 - 1
_RESERVE_PACKETS = 20  # at most 200 ms once per session, only if needed
_MAX_HANDOFF_PACKETS = 10  # don't try to bridge a prolonged capture outage


class _Anchor(NamedTuple):
    track: int = 0
    duration: int = 0
    position: float = 0
    instant: float = 0
    speed: float = 0
    paused: bool = False

    def at(self, now):
        elapsed = 0 if self.paused else max(0, now - self.instant) * 1000 * self.speed
        return int(min(self.duration or _INT_MAX, max(0, self.position + elapsed)))


class Timeline:
    """Single writer on the service thread. Capture reads one immutable snapshot."""

    def __init__(self):
        self.anchor = _Anchor()
        self._uri = None

    def update(self, message, status):
        kind = message.get("type")
        if kind not in ("playback_state", "track_changed", "position_sync",
                        "playback_changed", "device_changed"):
            return
        now = time.monotonic()
        old = self.anchor
        track, duration, position = old.track, old.duration, old.at(now)
        paused = status == "paused"
        speed = old.speed
        if kind in ("playback_state", "track_changed") and "item" in message:
            item = message["item"] or {}
            uri = item.get("uri")
            if kind == "track_changed" or uri != self._uri:
                track = (track + 1) & 0xFFFFFFFF
                self._uri = uri
                position = 0
            playback = (item.get("decorations") or {}).get("playback") or {}
            duration = min(_INT_MAX, max(0, int(playback.get("duration_ms") or 0)))
        if kind != "position_sync" and status == "playing" and not speed:
            speed = 1
        sync = message.get("position") or {}
        if sync.get("position_ms") is not None:
            speed = float(sync.get("speed", 0 if paused else 1))
            position = float(sync["position_ms"])
            if sync.get("timestamp_ms") and not paused:
                position += max(0, time.time() * 1000 - sync["timestamp_ms"]) * speed
        self.anchor = _Anchor(track, duration, position, now, speed, paused)


class Sender:
    """One private connection per Kodi session, even when the recorder changes."""

    def __init__(self, monitor, rate, timeline, *, force_rate):
        self._timeline = timeline
        self._force_rate = force_rate
        self._client = None
        self._reserve = _RESERVE_PACKETS
        self._last = None
        self._live = False
        self._caching_since = None
        self._check_after = time.monotonic() + 2
        token = secrets.token_hex(16)
        self.url = f"soloist://{token}/audio"
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            self._listener.bind("\0soloist.lite." + token)
            self._listener.listen(1)
            self._listener.setblocking(False)
            self._record(monitor, rate)
        except Exception:
            self._listener.close()
            raise

    def _record(self, monitor, rate):
        self.process = capture.record(monitor, rate, force_rate=self._force_rate)
        self.thread = threading.Thread(target=self._run, args=(rate,), daemon=True)
        self.thread.start()

    def switch(self, monitor, rate):
        capture.stop_process(self.process, self.thread)
        self._record(monitor, rate)
        # Reopening the decoder normally sets Player.Caching for a few
        # hundred milliseconds. Do not mistake that for a stalled stream.
        self._check_after = max(self._check_after, time.monotonic() + 0.65)
        self._caching_since = None

    def _accept(self):
        try:
            client, _ = self._listener.accept()
        except BlockingIOError:
            return
        peer = client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        pid, uid, _ = struct.unpack("iII", peer)
        if pid != os.getpid() or uid != os.geteuid():
            client.close()
            return
        client.setblocking(False)
        self._client = client

    def _handoff(self, rate, now):
        """Keep the old decoder fed until Kodi can switch to the new rate."""
        if self._last is None or self._live or self._client is None:
            return now
        old_rate, expected, header = self._last
        if old_rate == rate:
            return now
        # Each recorder replacement costs a few blocks. Leaving them out
        # eventually drains Kodi's queue, triggering a much longer rebuffer.
        # Compare elapsed time to frames sent, so capture bursts and rounding
        # errors don't add extra latency on every switch.
        period = (old_rate // 100) / old_rate
        missing = max(0, round((now - expected) / period))
        count = min(missing, _MAX_HANDOFF_PACKETS) + self._reserve
        self._reserve = 0
        silence = header + bytes((old_rate // 100) * 8)
        for _ in range(count):
            try:
                self._client.send(silence)
            except OSError:
                # Optional padding must never displace a captured sample.
                return now
        return now if missing > _MAX_HANDOFF_PACKETS else expected + missing * period

    def _run(self, rate):
        block = (rate // 100) * 8  # approx. 10 ms of whole stereo float frames
        history = deque(maxlen=25)
        expected = None
        period = (rate // 100) / rate
        with self.process.stdout as source:
            while len(pcm := source.read(block)) == block:
                anchor = self._timeline.anchor
                now = time.monotonic()
                # The sound server still has audio in flight when Spotify pauses.
                # Give Kodi a small reserve for resume. Never replenish it on
                # each pause, or the delay grows with every play/pause cycle.
                if anchor.paused:
                    if not self._reserve or self._live:
                        self._last = None
                        expected = None
                        history.clear()
                        continue
                    self._reserve -= 1
                if expected is None:
                    expected = now if anchor.paused else self._handoff(rate, now)
                expected += period
                header = _HEADER.pack(rate, anchor.at(now), anchor.duration,
                                      anchor.track, self._live)
                self._last = rate, expected, header
                history.append(header + pcm)
                if self._client is None:
                    self._accept()
                    if self._client is None:
                        continue
                try:
                    while history:
                        self._client.send(history[0])
                        history.popleft()
                except BlockingIOError:
                    # Backpressure must never stall the sound server.
                    self._live = True
                except OSError:
                    self._client.close()
                    self._client = None

    def poll(self, caching, send):
        """Use Kodi's buffering state, and relay only the latest seek for this track."""
        now = time.monotonic()
        if caching and not self._live and now >= self._check_after:
            if self._caching_since is None:
                self._caching_since = now
            elif now - self._caching_since >= 0.2:
                self._live = True
                utils.log("InputStream underrun, using live buffering for this playback")
        else:
            self._caching_since = None
        client = self._client
        if client is None:
            return
        target = None
        anchor = self._timeline.anchor
        while True:
            try:
                request = client.recv(_SEEK.size + 1)
            except OSError:
                break
            if len(request) != _SEEK.size:
                break
            track, position = _SEEK.unpack(request)
            if track == anchor.track and position < anchor.duration:
                target = position
        if target is not None:
            send("seek", position_ms=target)

    def close(self):
        capture.stop_process(self.process, self.thread)
        if self._client is not None:
            self._client.close()
        self._listener.close()
