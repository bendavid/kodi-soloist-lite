"""Stream stereo float32 Core Audio Format to Kodi over a private Unix socket."""

import socket
import struct
import tempfile
import threading
from collections import deque
from contextlib import ExitStack

import capture

_FRAME_BYTES = 2 * 4
_MAX_CLIENTS = 4
_HISTORY_BLOCKS = 10  # 100 ms at 10 ms per block


def header(rate):
    # CAF chunk fields are big-endian. LPCM flags 1 | 2 mean float, little-endian.
    # The final data chunk has unknown length (-1) and a zero edit count.
    return struct.pack(
        ">4sHH4sQd4s5I4sqI", b"caff", 1, 0, b"desc", 32, rate, b"lpcm",
        3, _FRAME_BYTES, 1, 2, 32, b"data", -1, 0,
    )


def _flush(client, pending):
    try:
        sent = client.send(pending)
    except BlockingIOError:
        return True
    except OSError:
        # The probe normally disconnects after a few kilobytes.
        return False
    del pending[:sent]
    return sent > 0


def stream(source, listener, rate):
    """Broadcast one capture to Kodi's probe and playback connections."""
    prefix = header(rate)
    block = (rate // 100) * _FRAME_BYTES  # 10 ms of whole stereo frames
    clients = {}
    history = deque(maxlen=_HISTORY_BLOCKS)
    try:
        while pcm := source.read(block):
            if len(pcm) % _FRAME_BYTES:
                break
            # Kodi probes the socket, then connects again for playback. Retain
            # a short lead so the player can fill its queue during startup
            # without losing the audio captured while it was probing.
            if len(history) < _HISTORY_BLOCKS:
                history.append(pcm)
                continue
            # A new reader always starts with its own header at a frame boundary.
            try:
                client, _ = listener.accept()
            except BlockingIOError:
                pass
            else:
                if len(clients) < _MAX_CLIENTS:
                    client.setblocking(False)
                    clients[client] = bytearray(prefix + b"".join(history))
                else:
                    client.close()
            history.append(pcm)
            for client, pending in list(clients.items()):
                pending.extend(pcm)
                # Never block capture or drop bytes mid-frame for a slow reader.
                if not _flush(client, pending) or len(pending) > 25 * block:
                    client.close()
                    del clients[client]
    finally:
        for client in clients:
            client.close()


class Sender:
    def __init__(self, monitor, rate, *, force_rate=False):
        # A short path fits sockaddr_un even when the Kodi profile path is long.
        # TemporaryDirectory creates a fresh 0700 directory for each stream.
        with ExitStack() as stack:
            directory = stack.enter_context(
                tempfile.TemporaryDirectory(prefix="soloist-", dir="/tmp")
            )
            path = directory + "/audio.caf"
            self.url = "unix://" + path
            self._listener = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
            self._listener.bind(path)
            self._listener.listen(_MAX_CLIENTS)
            self._listener.setblocking(False)
            self.process = capture.record(monitor, rate, "float32le", force_rate=force_rate)
            self.thread = threading.Thread(target=self._run, args=(rate,), daemon=True)
            self.thread.start()
            stack.callback(capture.stop_process, self.process, self.thread)
            self._resources = stack.pop_all()

    def _run(self, rate):
        with self.process.stdout as source:
            stream(source, self._listener, rate)

    def close(self):
        self._resources.close()
