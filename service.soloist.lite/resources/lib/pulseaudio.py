"""Route Soloist through PulseAudio or pipewire-pulse to Kodi."""

import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import capture
import pcm
import rtp
import utils
import xbmc

SINK = "soloist_lite"
_SAP_PORT = 9875
_SINK_NAME = re.compile(rf"{SINK}(?:_[0-9]+)?")


def _pactl(*args, quiet=False):
    result = subprocess.run(
        ["pactl", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, "LC_ALL": "C"},
        encoding="utf-8", errors="replace", check=False, timeout=5,
    )
    output = result.stdout.strip()
    if not quiet:
        utils.debug(f"pactl {' '.join(args)}: {output}")
    return output if result.returncode == 0 else ""


def _pactl_list(kind):
    try:
        return json.loads(_pactl("-f", "json", "list", kind, quiet=True) or "[]")
    except ValueError:
        return []


def _pw_cli(*args):
    try:
        result = subprocess.run(
            ["pw-cli", *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, errors="replace", timeout=3, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        utils.log(f"pw-cli {args[0]} failed: {exc}", xbmc.LOGWARNING)
        return False
    if result.returncode:
        utils.log(f"pw-cli {args[0]} failed: {result.stderr.strip()}", xbmc.LOGWARNING)
        return False
    return True


def _private_nodes():
    """Find only nodes created by this add-on, including after an unclean exit."""
    return {
        sink["name"] for sink in _pactl_list("sinks")
        if _SINK_NAME.fullmatch(sink.get("name", ""))
        and sink.get("properties", {}).get("soloist.lite.managed") == "true"
    }


def _create_node(name, rate):
    # Kodi 21's native PipeWire backend can deadlock rescanning devices as
    # pactl disconnects. Leave node.description unset so Kodi ignores this
    # internal sink. Its name and monitor are still available to audio clients.
    # Leaving the format's rate open lets the same node follow its graph clock.
    rate_property = f"audio.rate={rate} " if rate else ""
    properties = (
        f"{{ factory.name=support.null-audio-sink node.name={name} media.class=Audio/Sink "
        f"audio.position=[ FL FR ] audio.format=F32LE {rate_property}"
        "node.virtual=true device.class=abstract priority.session=0 "
        "object.linger=true soloist.lite.managed=true }"
    )
    if not _pw_cli("create-node", "adapter", properties):
        return False
    # The Pulse bridge may see the new node a little later. Check its name
    # and marker since pw-cli can return success for a rejected request.
    if name in _private_nodes():
        return True
    time.sleep(0.05)
    return name in _private_nodes()


def _unload_stale(native=False):
    """Only clean up modules in this add-on's private namespace."""
    stale = []
    for line in _pactl("list", "short", "modules").splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        index, module, args = parts[:3]
        if module == "module-null-sink" and any(
            re.fullmatch(rf"sink_name={SINK}(_[0-9]+)?", arg) for arg in args.split()
        ):
            stale.append(index)
        elif module == "module-rtp-send" and any(
            re.fullmatch(rf"source={SINK}(_[0-9]+)?\.monitor", arg) for arg in args.split()
        ):
            _pactl("unload-module", index)
    for index in stale:
        _pactl("unload-module", index)
    if native:
        for name in _private_nodes():
            _pw_cli("destroy", name)


def input_rate(stream):
    """pactl reports the client's PCM format, before conversion to the sink format."""
    match = re.search(r"\b(\d+)Hz\b", stream.get("sample_specification", ""), re.IGNORECASE)
    if match and 8000 <= int(match[1]) <= 192000:
        return int(match[1])
    return None


def _ours(stream, pid):
    props = stream.get("properties", {})
    # Native PipeWire nodes can lack the PulseAudio process properties.
    if props.get("application.process.id"):
        return str(props["application.process.id"]) == str(pid)
    return (
        props.get("application.process.binary") == "soloist"
        or props.get("target.object") == SINK
        or str(props.get("application.name", "")).lower() in ("soloist", "spotify soloist")
    )


class _Subscription:
    """Coalesce Pulse events. The service periodically checks routing even if this exits."""

    def __init__(self):
        self.dirty = threading.Event()
        self.process = subprocess.Popen(
            ["pactl", "subscribe"], env={**os.environ, "LC_ALL": "C"},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        with self.process.stdout as lines:
            for line in lines:
                if b"sink-input" in line or b"source-output" in line:
                    self.dirty.set()

    def close(self):
        capture.stop_process(self.process, self.thread)


class _SapSink:
    """Swallow module-rtp-send's SAP announcements.

    They go to 127.0.0.1:9875 as well; without a listener every packet earns
    an ICMP port-unreachable. The Librespot add-on runs `nc -lu` for this.
    """

    def __init__(self, address):
        self._stop = threading.Event()
        self._thread = None
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._sock.bind((address, _SAP_PORT))
        except OSError as e:
            utils.log(f"SAP port {_SAP_PORT} busy, not listening: {e}")
            self._sock.close()
            self._sock = None
            return
        # Kodi waits for every add-on thread on shutdown, and close() does not
        # wake a blocked recv(); poll so the thread notices _stop.
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()

    def _drain(self):
        while not self._stop.is_set():
            try:
                self._sock.recv(4096)
            except TimeoutError:
                continue
            except OSError:
                return

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if self._sock:
            self._sock.close()


def sdp(address, port, rate, bits, payload):
    return (
        "v=0\r\n"
        f"o=- 0 0 IN IP4 {address}\r\n"
        "s=Soloist Lite\r\n"
        f"c=IN IP4 {address}\r\n"
        "t=0 0\r\n"
        f"m=audio {port} RTP/AVP {payload}\r\n"
        f"a=rtpmap:{payload} L{bits}/{rate}/2\r\n"
    )


class AudioSink:
    """Keep the named input alive across changes so audio never escapes to HDMI."""

    def __init__(self, port, sdp_path, fixed_rate=0, high_precision=True, prefer_inputstream=True):
        self._sdp_path = Path(sdp_path)
        self.url = str(self._sdp_path)
        self.endpoint = ("127.0.0.1", port)
        self.fixed_rate = fixed_rate
        self.preferred = fixed_rate or 44100
        self.rate = None
        self.pid = None
        self._sinks = {}
        self._sender = self._module = self._sap = None
        self._high_precision = high_precision
        self.timeline = pcm.Timeline()
        self._use_inputstream = high_precision and prefer_inputstream
        self._retired = None
        self._reported = None
        info = json.loads(_pactl("-f", "json", "info", quiet=True) or "{}")
        if not info.get("server_name"):
            raise RuntimeError("Cannot reach the audio server with pactl -f json info")
        self.pipewire = "pipewire" in info["server_name"].lower()
        self._native = self.pipewire and bool(shutil.which("pw-cli"))
        utils.log(f"Audio server: {info['server_name']}")
        _unload_stale(self._native)
        self._watch = _Subscription()
        try:
            self._sink_for(self.preferred)
        except Exception:
            self.close()
            raise

    def _sink_for(self, rate):
        # PipeWire uses one sink for the session. Zero means an unconstrained
        # format. PulseAudio still needs a separate null sink for each rate.
        if self.pipewire:
            rate = self.fixed_rate
        if rate not in self._sinks:
            name = SINK if not rate or rate == self.preferred else f"{SINK}_{rate}"
            if self._native:
                if _create_node(name, rate):
                    self._sinks[rate] = name, None
                    mode = f"{rate} Hz" if rate else "adaptive rate"
                    utils.log(f"Created private PipeWire sink {name} ({mode})")
                    return name
                utils.log("Cannot create private PipeWire sink, trying module-null-sink", xbmc.LOGWARNING)
                self._native = False
            args = [
                "load-module", "module-null-sink", f"sink_name={name}",
                "format=float32le", "channels=2",
                "sink_properties=device.class=abstract",
            ]
            if rate:
                args.append(f"rate={rate}")
            # Native PulseAudio otherwise buffers up to two seconds before
            # the first packet. Older versions don't understand norewinds.
            module = "" if self.pipewire else _pactl(*args, "norewinds=yes")
            if not module:
                module = _pactl(*args)
            if not module:
                raise RuntimeError(f"Cannot load module-null-sink at {rate} Hz")
            self._sinks[rate] = name, module
        return self._sinks[rate][0]

    def _start(self, name, rate):
        monitor = f"{name}.monitor"
        if self._use_inputstream:
            try:
                self._sender = pcm.Sender(monitor, rate, self.timeline, force_rate=self.pipewire)
            except OSError as e:
                utils.log(f"Cannot start InputStream ({e}), trying RTP", xbmc.LOGWARNING)
                self._use_inputstream = False
            else:
                self.url = self._sender.url
                self.rate = rate
                utils.log(f"Kodi input: float32, stereo, {rate} Hz, inputstream.soloist")
                return

        self.url = str(self._sdp_path)
        address, port = self.endpoint
        bits, payload = 24, 127
        if self._high_precision:
            try:
                self._sender = rtp.Sender(monitor, rate, self.endpoint, force_rate=self.pipewire)
            except OSError as e:
                utils.log(f"Cannot start L24 ({e}), trying 16-bit RTP", xbmc.LOGWARNING)
                self._high_precision = False
        if not self._high_precision:
            bits = 16
            # PipeWire's RTP module binds the SAP port itself.
            if not self.pipewire:
                if rate == 44100:
                    payload = 10
                self._sap = _SapSink(address)
            self._module = _pactl(
                "load-module", "module-rtp-send", f"source={monitor}",
                f"destination_ip={address}", f"port={port}", "format=s16be",
                f"rate={rate}", "channels=2", "inhibit_auto_suspend=always",
            )
            if not self._module:
                raise RuntimeError("Cannot start RTP sender. Install parec or module-rtp-send")
        tmp = self._sdp_path.with_suffix(".tmp")
        tmp.write_bytes(sdp(address, port, rate, bits, payload).encode("ascii"))
        tmp.replace(self._sdp_path)
        self.rate = rate
        utils.log(f"Kodi input: L{bits}, stereo, {rate} Hz, RTP payload {payload}")

    def _ensure_monitor(self, name):
        sources = {s["index"]: s["name"] for s in _pactl_list("sources")}
        for output in _pactl_list("source-outputs"):
            if self._sender:
                pid = output.get("properties", {}).get("application.process.id")
                ours = str(pid) == str(self._sender.process.pid)
            else:
                ours = str(output.get("owner_module")) == self._module
            source = sources.get(output["source"], output["source"])
            if ours and source != name + ".monitor":
                _pactl("move-source-output", str(output["index"]), name + ".monitor")

    def refresh(self, force=False, wait_for_input=False, inputstream_failed=False):
        """Return True when Kodi must open a new description, including the first one."""
        failed = (inputstream_failed and self._use_inputstream) or (
            self._sender is not None and not self._sender.thread.is_alive()
        )
        if not (failed or force or self._watch.dirty.is_set() or self.rate is None):
            return False
        self._watch.dirty.clear()
        streams = [s for s in _pactl_list("sink-inputs") if _ours(s, self.pid)]
        # On a gapless transition, prefer the newest uncorked input.
        active = max(streams, key=lambda s: (not s.get("corked"), s["index"]), default={})
        observed = input_rate(active)
        if not (observed or self.rate or self.fixed_rate) and wait_for_input:
            return False
        if observed and observed != self._reported:
            self._reported = observed
            utils.log(f"Soloist input: {active['sample_specification']}")
        rate = self.fixed_rate or observed or self.rate or self.preferred
        name = self._sink_for(rate)
        if streams:
            sinks = {s["index"]: s["name"] for s in _pactl_list("sinks")}
            for stream in streams:
                if sinks.get(stream["sink"], stream["sink"]) != name:
                    _pactl("move-sink-input", str(stream["index"]), name)
        if self.rate == rate and not failed:
            self._ensure_monitor(name)
            return False
        if self._use_inputstream:
            if self._sender and not failed:
                try:
                    self._sender.switch(f"{name}.monitor", rate)
                except OSError as e:
                    utils.log(f"Cannot switch capture rate ({e})", xbmc.LOGWARNING)
                    failed = True
                else:
                    self.rate = rate
                    utils.log(f"InputStream rate changed to {rate} Hz")
                    return False
            # A closed socket signals EOF. Keep the old stream alive until Kodi
            # has been asked to stop it, or its end callback can pause Soloist.
            self._retired, self._sender = self._sender, None
            if failed:
                utils.log("InputStream playback failed, trying RTP", xbmc.LOGWARNING)
                self._use_inputstream = False
        else:
            self.stop()
            if failed:
                utils.log("L24 capture stopped, trying 16-bit RTP", xbmc.LOGWARNING)
                self._high_precision = False
        self._start(name, rate)
        return True

    def poll(self, send):
        if self._use_inputstream and self._sender:
            self._sender.poll(xbmc.getCondVisibility("Player.Caching"), send)

    def finish_switch(self):
        if self._retired:
            self._retired.close()
            self._retired = None

    def stop(self):
        self.finish_switch()
        if self._sender:
            self._sender.close()
            self._sender = None
        if self._module:
            _pactl("unload-module", self._module)
            self._module = None
        if self._sap:
            self._sap.close()
            self._sap = None
        self.rate = None

    def close(self):
        self._watch.close()
        self.stop()
        native = _private_nodes() if any(mod is None for _, mod in self._sinks.values()) else set()
        for name, module in reversed(self._sinks.values()):
            if module is not None:
                _pactl("unload-module", module)
            elif name in native:
                _pw_cli("destroy", name)
        self._sinks.clear()
