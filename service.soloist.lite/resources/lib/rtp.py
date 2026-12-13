"""Stream packed stereo PCM from the null sink's monitor as RFC 3190 L24."""

import os
import shutil
import socket
import struct
import subprocess
import threading

# 200 stereo frames per packet leaves room for the RTP/UDP/IP headers.
FRAMES = 200
PACKET_BYTES = FRAMES * 2 * 3
HEADER = struct.Struct("!BBHII")


def recorder():
    return shutil.which("parec") or shutil.which("pacat")


def stream(source, send):
    """Read on the sound server's clock. RTP timestamps count stereo frames."""
    seq, timestamp, ssrc = struct.unpack("!HII", os.urandom(10))
    while pcm := source.read(PACKET_BYTES):
        if len(pcm) % 6:
            break
        send(HEADER.pack(0x80, 127, seq, timestamp, ssrc) + pcm)
        seq = (seq + 1) & 0xFFFF
        timestamp = (timestamp + len(pcm) // 6) & 0xFFFFFFFF


class Sender:
    def __init__(self, monitor, rate, endpoint):
        self.endpoint = endpoint
        self.process = subprocess.Popen(
            [recorder(), "--record", "--raw", "--format=s24be", "--channels=2",
             f"--rate={rate}", f"--device={monitor}", "--latency-msec=40",
             "--process-time-msec=10", "--client-name=Soloist Lite"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        with self.process.stdout as source, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            stream(source, lambda packet: sock.sendto(packet, self.endpoint))

    def close(self):
        stop_process(self.process, self.thread)


def stop_process(process, reader):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    reader.join(timeout=2)
