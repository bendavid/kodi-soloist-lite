"""Route Soloist through PulseAudio or pipewire-pulse to Kodi."""

import json
import os
import re
import shutil
import subprocess
import threading
import time

import capture
import pcm
import utils
import xbmc

SINK = "soloist_lite"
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
    for line in _pactl("list", "short", "modules").splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        index, module, args = parts[:3]
        if module == "module-null-sink" and any(
            re.fullmatch(rf"sink_name={SINK}(_[0-9]+)?", arg) for arg in args.split()
        ):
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


class AudioSink:
    """Keep the named input alive across changes so audio never escapes to HDMI."""

    def __init__(self, fixed_rate=0):
        self.url = ""
        self.fixed_rate = fixed_rate
        self.preferred = fixed_rate or 44100
        self.rate = None
        self.pid = None
        self._sinks = {}
        self._sender = None
        self.timeline = pcm.Timeline()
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

    def _ensure_monitor(self, name):
        sources = {s["index"]: s["name"] for s in _pactl_list("sources")}
        for output in _pactl_list("source-outputs"):
            pid = output.get("properties", {}).get("application.process.id")
            if str(pid) != str(self._sender.process.pid):
                continue
            source = sources.get(output["source"], output["source"])
            if source != name + ".monitor":
                _pactl("move-source-output", str(output["index"]), name + ".monitor")

    def refresh(self, force=False, wait_for_input=False):
        """Return True only when a new InputStream session is ready to open."""
        if self._sender and not self._sender.thread.is_alive():
            raise RuntimeError("Soloist monitor capture stopped unexpectedly")
        if not (force or self._watch.dirty.is_set() or self.rate is None):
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
        if self.rate == rate:
            self._ensure_monitor(name)
            return False
        monitor = f"{name}.monitor"
        starting = self._sender is None
        if starting:
            self._sender = pcm.Sender(monitor, rate, self.timeline, force_rate=self.pipewire)
            self.url = self._sender.url
        else:
            self._sender.switch(monitor, rate)
        self.rate = rate
        utils.log(f"Kodi input: float32, stereo, {rate} Hz, inputstream.soloist")
        return starting

    def poll(self, send):
        if self._sender:
            self._sender.poll(xbmc.getCondVisibility("Player.Caching"), send)

    def stop(self):
        if self._sender:
            self._sender.close()
            self._sender = None
        self.rate = None
        self.url = ""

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
