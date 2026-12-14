"""Capture a PulseAudio or PipeWire monitor at the selected stream rate."""

import shutil
import subprocess


def record(monitor, rate, sample_format, *, force_rate=False):
    # pacat also supports --record, including on hosts without the parec symlink.
    program = shutil.which("parec") or shutil.which("pacat")
    if not program:
        raise FileNotFoundError("Neither parec nor pacat is installed")
    args = [
        program, "--record", "--raw", f"--format={sample_format}", "--channels=2",
        f"--rate={rate}", f"--device={monitor}", "--latency-msec=40",
        "--process-time-msec=10", "--client-name=Soloist Lite",
    ]
    if force_rate:
        # --rate sets the recorder format. Also drive the private PipeWire
        # graph at this rate if the playback client didn't request it.
        args.append(f"--property=node.force-rate={rate}")
    return subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )


def stop_process(process, reader):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    reader.join(timeout=2)
