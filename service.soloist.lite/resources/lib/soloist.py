"""Supervise one native Soloist process for the lifetime of a Kodi session."""
import subprocess
import threading

import account
import preferences
import utils
import xbmc

EXIT_EXPIRED = 10
# The labelled minimum in settings.xml is one step below the 0% mute option.
_AUTOMATIC_VOLUME = "-5"


def setup_key(runtime, key):
    """Current Linux builds accept the API key over stdin and store it in state."""
    return subprocess.run(
        ["./soloist", "setup-api-key", "--data-dir", "./state"],
        input=(key + "\n").encode("utf-8"), cwd=runtime.directory, env=runtime.env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, umask=0o077, timeout=15,
        check=False,
    ).returncode


def _audio_env(env, sink, pipewire_rate):
    child = {**env, "PULSE_SINK": sink}
    if pipewire_rate is not None:
        # Request the rate as soon as Soloist connects, before capture starts.
        # Zero follows the playback stream's own rate. Soloist can use either
        # native PipeWire or libpulse, so supply the property to both clients.
        prop = f"node.force-rate={pipewire_rate}"
        props = child.get("PIPEWIRE_PROPS", "").strip()
        if props.startswith("{") and props.endswith("}"):
            props = props[1:-1].strip()
        child["PIPEWIRE_PROPS"] = "{ " + (props + " " + prop).strip() + " }"
        child["PULSE_PROP"] = (child.get("PULSE_PROP", "") + " " + prop).strip()
    return child


class Soloist:
    def __init__(self, runtime, key, sink, ws_port, *, pipewire_rate=None):
        self._key = key
        if not preferences.apply(
            runtime.directory / "state", utils.get_setting("streaming_quality"),
            utils.get_bool("normalize_volume"),
            allow_downgrade=utils.get_bool("allow_downgrade"),
        ):
            utils.log("Could not apply all Soloist audio preferences", xbmc.LOGWARNING)
        volume = "100" if utils.get_bool("pin_volume") else utils.get_setting("initial_volume")
        args = [
            "./soloist", "--device-name", utils.get_setting("device_name"),
            "--data-dir", "./state", "--cache-dir", "./cache",
            "--cache-size", utils.get_setting("cache_mb"),
            "--ws", f"127.0.0.1:{ws_port}",
            # Active only on native PipeWire. libpulse uses PULSE_SINK below.
            "--audio-device", sink,
        ]
        if volume != _AUTOMATIC_VOLUME:
            args.extend(["--initial-volume", volume])
        self.process = subprocess.Popen(
            args, cwd=runtime.directory, env=_audio_env(runtime.env, sink, pipewire_rate),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", umask=0o077,
        )
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()

    def _pump(self):
        try:
            with self.process.stdout as lines:
                for line in lines:
                    line = line.rstrip().replace(self._key, "[redacted]")
                    (utils.debug if ": playing spotify:" in line else utils.log)(f"soloist: {line}")
                    user = account.parse(line)
                    if user is not None:
                        utils.set_user(user)
        finally:
            utils.set_user("")

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self._reader.join(timeout=2)
