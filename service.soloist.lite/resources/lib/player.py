"""Mirror Soloist's playback in Kodi and hand Kodi's controls back to it.

Soloist is the source of truth. Its WebSocket events drive the Kodi player
(play/pause/stop of the live stream, now-playing info); Kodi's pause, resume
and stop are sent back as Soloist commands. Commands are only sent when they
change Soloist's state, so the echo of our own Kodi actions is harmless.
"""

import json
import threading
import time

import artwork
import metadata
import utils
import xbmc
import xbmcgui
import xbmcvfs

_ACTIVE = ("playing", "buffering")


class Player(xbmc.Player):
    def __init__(self, url, send_command):
        super().__init__()
        self._url = url
        self._next_url = url
        self._caf_deadline = None
        self._send = send_command
        self._lock = threading.RLock()
        self._status = "idle"
        self._ours = False
        self._starting = False
        self._reopen = False
        # A client asked for the device to be released and handles Kodi itself.
        self._released = False
        # Kodi's pause/resume callbacks within this window echo our own call.
        self._own_action_until = 0.0
        # Set on shutdown. Player calls block on Kodi's main thread, which is
        # itself waiting for the add-on to stop then: no more calls after it.
        self._closing = threading.Event()
        self._item = xbmcgui.ListItem(path=url)
        self._tag = self._item.getMusicInfoTag()
        self._artwork = artwork.Artwork(xbmcvfs.translatePath("special://temp/"))

    # --- state helpers --------------------------------------------------

    def _playing_ours(self):
        try:
            return self.isPlaying() and self.getPlayingFile() == self._url
        except RuntimeError:
            return False

    def _playing_other(self):
        return self.isPlaying() and not self._playing_ours()

    @staticmethod
    def _kodi_paused():
        return xbmc.getCondVisibility("Player.Paused")

    def _set_kodi_paused(self, paused):
        """Pause or resume Kodi explicitly.

        xbmc.Player.pause() toggles, and Player.Paused lags behind it: Soloist
        reports one pause twice (playback_changed + playback_state), so two
        toggles undid each other and the resume echoed back as "play".
        """
        self._own_action_until = time.monotonic() + 1.0
        players = json.loads(xbmc.executeJSONRPC(json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "Player.GetActivePlayers"}
        ))).get("result") or []
        for active in players:
            if active.get("type") == "audio":
                reply = xbmc.executeJSONRPC(json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "Player.PlayPause",
                    "params": {"playerid": active["playerid"], "play": not paused},
                }))
                return "result" in json.loads(reply)
        return False

    # --- Soloist -> Kodi ------------------------------------------------

    def set_source(self, url):
        # Keep matching the old URL until the outgoing player has stopped.
        with self._lock:
            self._next_url = url

    def _play(self):
        self._url = self._next_url
        self._item.setPath(self._url)
        self._starting = True
        self._caf_deadline = None
        item = self._item
        if self._url.startswith("unix://"):
            # Hand the socket directly to FFmpeg. A music tag at open time
            # selects PAPlayer, so apply metadata only once VideoPlayer starts.
            # For SDP leave Kodi in charge of opening the RTP protocol.
            item = xbmcgui.ListItem(path=self._url)
            item.setProperty("inputstream", "inputstream.ffmpeg")
            # Kodi doesn't detect live audio on unix://. After an underrun it
            # can otherwise refill the entire eight-second audio queue.
            item.setProperty("isrealtimestream", "true")
            item.setContentLookup(False)
            self._caf_deadline = time.monotonic() + 5
        self.play(self._url, item)

    def caf_failed(self):
        """Let the service thread retry when Kodi cannot open Unix sockets."""
        with self._lock:
            if self._caf_deadline is None or time.monotonic() < self._caf_deadline:
                return False
            self._caf_deadline = None
            self._starting = self._reopen = False
            return self._status in _ACTIVE and not self._released and not self._playing_other()

    def on_status(self, status, format_changed=False):
        """Mirror Soloist. Return True when a paused player still needs the stream."""
        if self._closing.is_set():
            return
        with self._lock:
            self._status = status
            if status not in _ACTIVE:
                self._caf_deadline = None
            if status in _ACTIVE:
                self._released = False
                if self._playing_ours():
                    # A new track may have changed rates while Kodi was paused.
                    if format_changed:
                        self.reopen()
                    elif self._kodi_paused():
                        self._set_kodi_paused(False)
                elif self._starting and format_changed:
                    self._reopen = True
                elif self._playing_other() and utils.get_bool("dnd_kodi"):
                    utils.log("Kodi is busy, pausing Soloist")
                    self._send("pause")
                elif not self._starting:
                    # play() returns before onAVStarted; don't start twice.
                    # Tell JSON-RPC clients (the PartyQueue bot) before Kodi
                    # reports the outgoing item stopped, so they park their
                    # queue instead of restarting it.
                    if not format_changed:
                        xbmc.executebuiltin(f"NotifyAll({utils.ADDON_ID},soloist_takeover)", True)
                    self._play()
            elif self._released:
                # The client stops or replaces the stream itself. Checking
                # for our stream and stopping it is not atomic: the stop could
                # hit what the client has started in the meantime.
                pass
            elif status == "paused":
                if self._playing_ours():
                    if self._set_kodi_paused(True):
                        return True
                    # Kodi can reject PlayPause for a live stream. Close
                    # it now and open a fresh stream when Spotify resumes.
                    if self._playing_ours():
                        utils.debug("Kodi cannot pause live audio, closing the stream")
                        self._ours = False
                        self.stop()
            elif status == "idle" and self._playing_ours():
                self.stop()

    def on_queue(self, upcoming):
        item = upcoming[0].get("item") if upcoming else None
        with self._lock:
            self._artwork.upcoming = metadata.cover_url(item)

    def _apply_artwork(self, active):
        art = self._artwork.poll(active)
        if art is not None:
            self._item.setArt(art)
            return True
        return False

    def on_track(self, item, active=True):
        if self._closing.is_set():
            return
        info = metadata.track_info(item)
        with self._lock:
            self._tag.setTitle(info["title"])
            self._tag.setArtist(info["artist"])
            self._tag.setAlbum(info["album"])
            self._tag.setDuration(info["duration"])
            # Window.getWidth() reports the skin's design size, even on 4K TVs.
            width = xbmc.getInfoLabel("System.ScreenWidth")
            height = xbmc.getInfoLabel("System.ScreenHeight")
            if width.isdecimal() and height.isdecimal() and int(width) and int(height):
                self._artwork.screen = (int(width), int(height))
            self._artwork.current = info["cover"]
            self._apply_artwork(active)
            if self._starting:
                # Kodi can already report the URL while it is still opening
                # the audio device. onAVStarted publishes the latest tag.
                return
            if self._playing_ours():
                self.updateInfoTag(self._item)
            elif info["title"] and not self.isPlaying():
                utils.notification(info["artist"] or info["album"], info["title"])

    def refresh_artwork(self):
        with self._lock:
            if self._closing.is_set() or self._released:
                return
            changed = self._apply_artwork(True)
            if changed and self._ours and not self._starting and self._playing_ours():
                self.updateInfoTag(self._item)

    def reopen(self):
        """Ask Kodi to read a fresh CAF header or SDP on a format change."""
        with self._lock:
            if self._closing.is_set() or self._released or self._status not in _ACTIVE:
                return
            if self._playing_ours():
                # A second play() of the same URL can reuse the old demuxer.
                # Let Kodi finish closing the socket before reopening it.
                self._reopen = True
                self.stop()
            elif self._starting:
                self._reopen = True

    def on_inactive(self):
        self.on_status("idle")

    def on_release(self):
        """A client gives the device back and takes care of Kodi's player."""
        with self._lock:
            self._released = True
            self._caf_deadline = None

    # --- Kodi -> Soloist ------------------------------------------------

    def onAVStarted(self):
        utils.debug("kodi: onAVStarted")
        with self._lock:
            if self._closing.is_set():
                return
            self._starting = False
            self._caf_deadline = None
            if self._playing_ours():
                self._ours = True
                if self._reopen:
                    self.stop()
                    return
                self._apply_artwork(False)
                self.updateInfoTag(self._item)
            else:
                self._reopen = False
                # Something else took over Kodi (e.g. a video).
                if self._ours or self._status in _ACTIVE:
                    self._send("pause")
                self._ours = False

    def _own_echo(self):
        return time.monotonic() < self._own_action_until

    def onPlayBackPaused(self):
        utils.debug("kodi: onPlayBackPaused")
        with self._lock:
            if self._own_echo():
                return
            if self._ours and self._status in _ACTIVE:
                self._send("pause")

    def onPlayBackResumed(self):
        utils.debug("kodi: onPlayBackResumed")
        with self._lock:
            if self._own_echo():
                return
            if self._ours and self._status == "paused":
                self._send("play")

    def _on_ended(self, unexpected=False):
        with self._lock:
            if self._closing.is_set():
                return
            if self._reopen:
                self._reopen = self._ours = self._starting = False
                if self._status in _ACTIVE and not self._released and not self._playing_other():
                    self._play()
                return
            # Kodi can report a failed open as a stop before onAVStarted.
            # A stop after that callback is the user's normal stop control.
            failed_open = self._caf_deadline is not None and not self.isPlaying()
            lost_stream = unexpected and self._ours and self._url.startswith("unix://")
            if (failed_open or lost_stream) and self._status in _ACTIVE and not self._released:
                self._caf_deadline = 0
            elif self._ours and self._status in _ACTIVE:
                self._send("pause")
            self._starting = self._ours = False

    def onPlayBackStopped(self):
        utils.debug("kodi: onPlayBackStopped")
        self._on_ended()

    def onPlayBackEnded(self):
        utils.debug("kodi: onPlayBackEnded")
        self._on_ended(unexpected=True)

    def onPlayBackError(self):
        self._on_ended(unexpected=True)

    def shutdown(self):
        # No lock and no blocking Player call: another thread may hold the
        # lock inside a Kodi call that waits for this shutdown to finish.
        self._closing.set()
        self._artwork.close()
        if self._playing_ours():
            xbmc.executebuiltin("PlayerControl(Stop)")
