"""One monitor owns native playback, the audio graph and Kodi's player."""

import json
import queue
import socket
import threading
import time
from pathlib import Path

import device
import download
import player
import pulseaudio
import runtime
import soloist
import utils
import wsclient
import xbmc
import xbmcaddon
import xbmcvfs

_MAX_FAILURES = 5
_ROUTING_CHECK_SECONDS = 5


def _atomic_path():
    if not xbmc.getCondVisibility("System.HasAddon(tools.libatomic)"):
        # Kodi's modal installer asks for confirmation. The repository may not
        # be installed for users who installed the standalone ZIP.
        xbmc.executebuiltin("InstallAddon(tools.libatomic)", True)
    try:
        return xbmcvfs.translatePath(xbmcaddon.Addon("tools.libatomic").getAddonInfo("path"))
    except RuntimeError:
        return None


def _port(name):
    port = int(utils.get_setting(name))
    if not 1024 <= port <= 65535:
        raise ValueError(f"Invalid {name}: {port}")
    return port


class Session:
    """One native process, audio sink, WebSocket and Kodi player."""

    def __init__(self, host, key):
        self._closed = threading.Event()
        self._ws = None
        self._events = queue.SimpleQueue()
        self._device = device.Device()
        self._status = "idle"
        self._start_time = 0
        self._next_check = 0
        self._ws_port = _port("ws_port")
        # Soloist continues without its WebSocket if the port is occupied.
        # Never take control of another instance already listening there.
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", self._ws_port))
        rate = int(utils.get_setting("sample_rate"))
        if rate not in (0, 44100, 48000):
            raise ValueError(f"Invalid rate override: {rate}")
        self._sink = pulseaudio.AudioSink(rate)
        try:
            self._player = player.Player(self._sink.url, self.send)
            self._client = soloist.Soloist(
                host, key, pulseaudio.SINK, self._ws_port,
                pipewire_rate=rate if self._sink.pipewire else None,
            )
        except Exception:
            self._sink.close()
            raise
        self._sink.pid = self._client.process.pid
        self._ws_thread = threading.Thread(target=self._ws_loop, daemon=True)
        self._ws_thread.start()

    def send(self, command, **fields):
        ws = self._ws
        if ws is None:
            return
        utils.debug(f"-> {command} {fields or ''}")
        try:
            ws.send_text(json.dumps({"type": "command", "command": command, **fields}))
        except OSError as e:
            utils.log(f"sending {command} failed: {e}")

    def _ws_loop(self):
        while not self._closed.is_set():
            try:
                ws = wsclient.WebSocket("127.0.0.1", self._ws_port)
            except (OSError, wsclient.ConnectionClosed):
                self._closed.wait(1)
                continue
            utils.log("connected to Soloist")
            self._ws = ws
            self.send("get_auth_state")
            try:
                while not self._closed.is_set():
                    self._events.put(json.loads(ws.recv_text()))
            except (wsclient.ConnectionClosed, OSError, ValueError) as e:
                utils.log(f"WebSocket ended: {e}")
            finally:
                self._ws = None
                ws.close()
                self._events.put(None)
            self._closed.wait(1)

    def _pin_volume(self, volume):
        """Undo volume changes from the app if the volume is pinned.

        Soloist scales the audio itself; Kodi's own volume stays untouched.
        With the setting on, the receiver is the only volume control.
        """
        if volume is None or volume == 100 or not utils.get_bool("pin_volume"):
            return
        utils.log(f"app set volume {volume}, pinning it to 100")
        self.send("set_volume", volume=100)

    def _on_status(self, status):
        if status in ("playing", "buffering"):
            if self._status not in ("playing", "buffering"):
                self._start_time = time.monotonic()
                self._next_check = 0
                self.send("get_queue", limit=1)
        else:
            if status == "idle":
                self._player.on_queue([])
            keep_stream = self._player.on_status(status)
            if status == "idle" or (status == "paused" and not keep_stream):
                self._sink.stop()
        self._status = status

    @property
    def poll_interval(self):
        """Respond quickly to transport controls while connected to the player."""
        return 0.1 if self._status == "idle" else 0.025

    def tick(self):
        """Serialize stream changes and WebSocket events on the service thread."""
        while not self._events.empty():
            event = self._events.get()
            if event is None:
                self._device = device.Device()
                self._on_status("idle")
            else:
                self._dispatch(event)
        if self._status in ("playing", "buffering"):
            now = time.monotonic()
            force = now >= self._next_check
            if force:
                self._next_check = now + _ROUTING_CHECK_SECONDS
            try:
                if self._player.inputstream_failed():
                    raise RuntimeError("Kodi could not open or lost inputstream.soloist")
                started = self._sink.refresh(
                    force=force, wait_for_input=now - self._start_time < 0.5,
                )
                if started:
                    self._player.set_source(self._sink.url)
                if self._sink.rate and self._start_time:
                    self._player.on_status(self._status)
                    self._start_time = 0
            except (OSError, RuntimeError) as error:
                # Keep the Connect device available for a fresh playback attempt.
                utils.log(f"Audio failed: {error}", xbmc.LOGERROR)
                self.send("pause")
                self._on_status("idle")
                utils.notification(utils.string(30206), time=10000)
                return self._client.process.poll()
            self._player.refresh_artwork()
        if self._status in ("playing", "buffering", "paused"):
            self._sink.poll(self.send)
        return self._client.process.poll()

    def _dispatch(self, message):
        kind = message.get("type")
        if kind not in ("position_sync", "queue_changed", "track_changed"):
            utils.debug(f"<- {kind} {message.get('status') or message.get('is_active') or ''}")
        # Another device playing on the account is no playback of ours.
        status = self._device.update(message)
        self._sink.timeline.update(message, status)
        if kind == "auth_state":
            if message.get("logged_in"):
                self.send("get_state")
            else:
                self._on_status("idle")
        elif kind in ("playback_state", "track_changed"):
            self._player.on_track(message.get("item"), active=status in ("playing", "buffering"))
            if kind == "playback_state":
                self._on_status(status)
                self._pin_volume(message.get("volume"))
        elif kind == "queue_changed":
            self._player.on_queue(message.get("upcoming"))
        elif kind == "playback_changed":
            self._on_status(status)
        elif kind == "volume_changed":
            self._pin_volume(message.get("volume"))
        elif kind == "device_changed":
            self._on_status(status)
        elif kind == "error":
            utils.log(f"Soloist error: {message.get('message')}", xbmc.LOGWARNING)

    def release(self):
        """Give up the Spotify Connect device; the app moves back to the phone."""
        utils.log("release requested")
        self._player.on_release()
        self.send("deactivate")

    def close(self):
        self._closed.set()
        self._player.shutdown()
        self._client.stop()
        ws = self._ws
        if ws:
            ws.close()
        # Kodi waits for every add-on thread before it unloads the add-on.
        self._ws_thread.join(timeout=2)
        self._sink.close()


class Monitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self._settings_changed = threading.Event()
        self._session = None

    def onSettingsChanged(self):
        self._settings_changed.set()

    def onNotification(self, sender, method, data):
        if method == "Other.soloist_release" and self._session:
            self._session.release()
        elif method == "Other.soloist_lite_restart" and sender == utils.ADDON_ID:
            self._settings_changed.set()

    def _cancelled(self):
        return self.abortRequested() or self._settings_changed.is_set()

    def _wait(self, seconds):
        end = time.monotonic() + seconds
        while not self._cancelled() and time.monotonic() < end:
            self.waitForAbort(0.25)

    def _run_config(self):
        profile = Path(xbmcvfs.translatePath(utils.ADDON_PROFILE))
        profile.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = runtime.read_key(profile)
        if not key:
            utils.notification(utils.string(30201), time=10000)
            return
        host = runtime.Runtime(profile, _atomic_path, utils.log)
        failures = 0
        expired = False
        while not self._cancelled():
            if not (host.directory / "soloist").exists():
                utils.notification(utils.string(30200))
            download.install(host.directory, host.arch, host.validate, utils.log,
                             force=expired, cancelled=self._cancelled)
            if self._cancelled():
                return
            setup = soloist.setup_key(host, key)
            if setup == soloist.EXIT_EXPIRED and not expired:
                expired = True
                utils.notification(utils.string(30202))
                continue
            if setup:
                raise RuntimeError(f"Soloist key setup failed (exit {setup})")
            started = time.monotonic()
            self._session = Session(host, key)
            try:
                while not self._cancelled():
                    code = self._session.tick()
                    if code is not None:
                        break
                    self.waitForAbort(self._session.poll_interval)
                else:
                    return
            finally:
                session, self._session = self._session, None
                session.close()
            utils.log(f"Soloist exited with {code}")
            expired = code == soloist.EXIT_EXPIRED
            if expired:
                utils.notification(utils.string(30202))
            if time.monotonic() - started > 60:
                failures = 0
            failures += 1
            if failures > _MAX_FAILURES:
                utils.notification(utils.string(30203), time=10000)
                return
            self._wait(1 if expired else failures * 5)

    def run(self):
        while not self.abortRequested():
            self._settings_changed.clear()
            try:
                self._run_config()
            except runtime.MissingAtomic as e:
                utils.log(str(e), xbmc.LOGERROR)
                utils.notification(utils.string(30205), time=10000)
            except Exception as e:  # noqa: BLE001 - keep the menu available to retry.
                if not self._cancelled():
                    utils.log(f"Startup or playback failed: {e}", xbmc.LOGERROR)
                    utils.notification(utils.string(30204), time=10000)
            while not self._cancelled():
                self.waitForAbort(0.5)


def run():
    # Save the updated default before subscribing to settings changes.
    utils.migrate_initial_volume(Path(xbmcvfs.translatePath(utils.ADDON_PROFILE)))
    Monitor().run()
