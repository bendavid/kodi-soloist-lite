import xml.etree.ElementTree as ET

import xbmc
import xbmcaddon
import xbmcgui

_ADDON = xbmcaddon.Addon()
ADDON_ID = _ADDON.getAddonInfo("id")
ADDON_NAME = _ADDON.getAddonInfo("name")
ADDON_PATH = _ADDON.getAddonInfo("path")
ADDON_VERSION = _ADDON.getAddonInfo("version")
ADDON_PROFILE = _ADDON.getAddonInfo("profile")
_ADDON_ICON = _ADDON.getAddonInfo("icon")
_HOME_WINDOW = 10000
USER_PROPERTY = "soloist.user"

_DEFAULTS = {
    "device_name": "Kodi",
    "initial_volume": "100",
    "streaming_quality": "lossless",
    "allow_downgrade": "false",
    "normalize_volume": "true",
    "cache_mb": "500",
    "dnd_kodi": "false",
    "pin_volume": "false",
    "ws_port": "24879",
    "rtp_port": "23433",
    "sample_rate": "0",
    "high_precision": "true",
    "prefer_inputstream": "true",
}


def get_setting(key):
    value = xbmcaddon.Addon().getSetting(key)
    return value if value else _DEFAULTS[key]


def get_bool(key):
    return get_setting(key) == "true"


def migrate_initial_volume(profile):
    # Kodi 21 reloads the saved 80 even when it marked that value as the
    # previous default. Leave any explicitly selected volume alone.
    if get_setting("initial_volume") != "80":
        return
    try:
        saved = ET.parse(profile / "settings.xml").find("./setting[@id='initial_volume']")
    except (OSError, ET.ParseError):
        return
    if saved is not None and saved.get("default") == "true" and saved.text == "80":
        _ADDON.setSetting("initial_volume", _DEFAULTS["initial_volume"])


def string(string_id):
    return xbmcaddon.Addon().getLocalizedString(string_id)


def log(message, level=xbmc.LOGINFO):
    xbmc.log(f"{ADDON_ID}: {message}", level)


def debug(message):
    """Chatty per-event output; visible with Kodi's debug logging enabled."""
    log(message, xbmc.LOGDEBUG)


def set_user(user):
    """Publish the logged-in Spotify account to JSON-RPC clients (the bot).

    They read it as the info label Window(Home).Property(soloist.user).
    """
    xbmcgui.Window(_HOME_WINDOW).setProperty(USER_PROPERTY, user)


def notification(message, heading=ADDON_NAME, icon=_ADDON_ICON, time=5000):
    xbmcgui.Dialog().notification(heading, message, icon, time, False)
