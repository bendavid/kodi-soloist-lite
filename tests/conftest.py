"""Kodi API stand-ins shared across tests."""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service.soloist.lite/resources/lib"))


class _Tag:
    def __getattr__(self, name):
        return lambda *args: None


class _ListItem:
    def __init__(self, path=""):
        self.path = path
        self.properties = {}
        self.lookup = True

    def setPath(self, path):
        self.path = path

    def setProperty(self, key, value):
        self.properties[key] = value

    def setContentLookup(self, enabled):
        self.lookup = enabled

    def setProperties(self, properties):
        pass

    def setArt(self, art):
        pass

    def getMusicInfoTag(self):
        return _Tag()


class _KodiPlayer:
    """Stands in for xbmc.Player: `playing` is the file Kodi plays, or None."""

    playing = None

    def __init__(self):
        self.stopped = 0
        self.started = []

    def isPlaying(self):
        return self.playing is not None

    def getPlayingFile(self):
        return self.playing

    def play(self, url, item):
        self.started.append(url)

    def updateInfoTag(self, item):
        pass

    def stop(self):
        self.stopped += 1


class _Addon:
    def getAddonInfo(self, key):
        return "service.soloist.lite"

    def getSetting(self, key):
        return ""


def _module(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    sys.modules[name] = module


# Kodi's Python API only exists inside Kodi.
_module(
    "xbmc", Player=_KodiPlayer, Monitor=object, LOGINFO=1, LOGDEBUG=0, LOGWARNING=2, LOGERROR=3,
    log=lambda message, level=1: None,
    executebuiltin=lambda command, wait=False: None,
    executeJSONRPC=lambda request: '{"result": []}',
    getCondVisibility=lambda condition: False,
    getInfoLabel=lambda label: {"System.ScreenWidth": "1920", "System.ScreenHeight": "1080"}.get(label, ""),
)
_module("xbmcgui", ListItem=_ListItem, Window=lambda n: types.SimpleNamespace(setProperty=lambda *args: None))
_module("xbmcaddon", Addon=_Addon)
_module("xbmcvfs", translatePath=lambda path: path)
