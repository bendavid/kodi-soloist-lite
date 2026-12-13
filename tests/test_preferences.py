import stat

import preferences
import pytest


def _expected(tier, normalize, downgrade="false"):
    return (
        f"audio.play_bitrate_enumeration={tier}\n"
        f"audio.play_bitrate_non_metered_enumeration={tier}\n"
        "audio.play_bitrate_non_metered_migrated=true\n"
        f"audio.allow_downgrade={downgrade}\n"
        f"audio.normalize_v2={normalize}\n"
    ).encode()


@pytest.mark.parametrize(("quality", "tier"), [
    ("normal", 2), ("high", 3), ("very_high", 4), ("lossless", 5), ("unknown", 5),
])
def test_first_start_creates_private_global_prefs(tmp_path, quality, tier):
    assert preferences.apply(tmp_path, quality, True)
    prefs = tmp_path / "settings/prefs"
    assert prefs.read_bytes() == _expected(tier, "true")
    assert stat.S_IMODE(prefs.stat().st_mode) == 0o600
    assert stat.S_IMODE(prefs.parent.stat().st_mode) == 0o700


def test_updates_all_accounts_preserves_other_lines_and_avoids_duplicates(tmp_path):
    settings = tmp_path / "settings"
    account = settings / "Users/one-user"
    second = settings / "Users/second-user"
    account.mkdir(parents=True)
    second.mkdir()
    global_prefs, user_prefs = settings / "prefs", account / "prefs"
    global_prefs.write_bytes(b"audio.normalize_v2=true\nother.preference=42")
    unrelated = b"# header\r\nname=\xff\r\naudio.normalize_v2.other=true\n"
    user_prefs.write_bytes(
        unrelated + _expected(2, "true", "true") + b" audio.normalize_v2 =true\n"
        + b" audio.allow_downgrade =true\n"
    )
    assert preferences.apply(tmp_path, "lossless", False)
    assert global_prefs.read_bytes() == b"other.preference=42\n" + _expected(5, "false")
    assert user_prefs.read_bytes() == unrelated + _expected(5, "false")
    assert (second / "prefs").read_bytes() == _expected(5, "false")
    before = user_prefs.stat()
    assert preferences.apply(tmp_path, "lossless", False)
    assert user_prefs.stat().st_ino == before.st_ino
    # Soloist can rewrite preferences while it is running.
    global_prefs.write_bytes(b"other.preference=43\n")
    assert preferences.apply(tmp_path, "very_high", True, allow_downgrade=True)
    assert global_prefs.read_bytes() == b"other.preference=43\n" + _expected(4, "true", "true")
    assert user_prefs.read_bytes() == unrelated + _expected(4, "true", "true")
    assert (second / "prefs").read_bytes() == _expected(4, "true", "true")


@pytest.mark.parametrize("link", [
    "state", "state/settings", "state/settings/Users", "state/settings/Users/user",
    "state/settings/Users/user/prefs", "state/settings/prefs",
])
def test_skips_symlinks(tmp_path, link):
    path = tmp_path / link
    path.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    if path.name == "prefs":
        outside.write_bytes(b"untouched")
    else:
        outside.mkdir()
    path.symlink_to(outside)
    preferences.apply(tmp_path / "state", "lossless", True)
    assert path.is_symlink()
    if outside.is_file():
        assert outside.read_bytes() == b"untouched"
    else:
        assert not list(outside.iterdir())


def test_failure_in_one_store_does_not_block_other_updates(tmp_path):
    settings = tmp_path / "settings"
    (settings / "Users/bad/prefs").mkdir(parents=True)
    (settings / "Users/good").mkdir()
    assert not preferences.apply(tmp_path, "high", False)
    assert (settings / "prefs").read_bytes() == _expected(3, "false")
    assert (settings / "Users/good/prefs").read_bytes() == _expected(3, "false")
