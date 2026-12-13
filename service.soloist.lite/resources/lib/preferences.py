"""Apply Soloist's local audio preferences while the client is stopped."""

import stat

import runtime

# Soloist uses Spotify's desktop preferences. These undocumented values select
# the requested stream quality, independent of the PCM format sent to Kodi.
_QUALITY = {"normal": b"2", "high": b"3", "very_high": b"4", "lossless": b"5"}


def _update(path, values):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        original = b""
    else:
        if not stat.S_ISREG(mode):
            raise OSError("Expected a regular Soloist preferences file")
        original = path.read_bytes()

    # Preserve unrelated lines byte for byte, including unknown encodings.
    # Remove every old occurrence so no duplicate can override the new value.
    kept = b"".join(
        line for line in original.splitlines(keepends=True)
        if line.partition(b"=")[0].strip() not in values
    )
    if kept and not kept.endswith(b"\n"):
        kept += b"\n"
    updated = kept + b"".join(key + b"=" + value + b"\n" for key, value in values.items())
    if updated != original:
        runtime.write_private(path, updated)


def apply(state, quality, normalize, *, allow_downgrade=False):
    """Update global and existing account stores. Return False on partial failure."""
    tier = _QUALITY.get(quality, _QUALITY["lossless"])
    values = {
        b"audio.play_bitrate_enumeration": tier,
        b"audio.play_bitrate_non_metered_enumeration": tier,
        # Otherwise the engine can replace the non-metered tier on startup.
        b"audio.play_bitrate_non_metered_migrated": b"true",
        b"audio.allow_downgrade": b"true" if allow_downgrade else b"false",
        b"audio.normalize_v2": b"true" if normalize else b"false",
    }
    settings = state / "settings"
    users = settings / "Users"
    try:
        if state.is_symlink() or settings.is_symlink():
            return False
        settings.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        return False

    # New accounts inherit the global settings. Existing per-account settings
    # take precedence and Soloist may rewrite either file while running.
    stores = [settings]
    success = True
    try:
        if users.is_symlink():
            success = False
        elif users.is_dir():
            stores.extend(p for p in users.iterdir() if not p.is_symlink() and p.is_dir())
    except OSError:
        success = False
    for directory in stores:
        try:
            _update(directory / "prefs", values)
        except OSError:
            success = False
    return success
