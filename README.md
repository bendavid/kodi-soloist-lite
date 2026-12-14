![Soloist Lite](assets/banner.png)

# Soloist Lite

**English** · [Deutsch](README.de.md)

Soloist Lite turns Kodi on Linux into a Spotify Connect device. Choose **Kodi**
in Spotify and the music plays through Kodi with track information and cover art.
Kodi starts and stops [Spotify Soloist](https://developer.spotify.com/documentation/soloist)
directly. No Docker, systemd unit or LibreELEC-specific service is required.

This is an independent fork of [Soloist for Kodi](https://github.com/willheisenberg/kodi-soloist).
It has no affiliation with Spotify. The add-on downloads the proprietary client
from Spotify on your device. **Soloist runs as Kodi's user, including root if
Kodi runs as root**, with access to the same files and devices.

## Installation

1. Check the [requirements](#requirements) below. If you used the original
   Soloist add-on, disable it first. Both use the same control port by default.
2. Create a private key in the [Soloist dashboard](https://developer.spotify.com/dashboard/soloist)
   using a Spotify Premium account. See [Spotify's setup guide](https://developer.spotify.com/personal/documentation/soloist/tutorials/getting-started).
3. Download the [Soloist Lite Repository ZIP](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/repository.soloist.lite/repository.soloist.lite-1.0.0.zip).
   In Kodi, enable **Settings → System → Add-ons → Unknown sources** and select
   **Add-ons → Install from zip file**. Choose the downloaded ZIP.
4. Open **Install from repository → Soloist Lite Repository → Services → Soloist Lite**
   and install it. Kodi installs **Soloist Lite InputStream** for your CPU and
   Kodi version as a required dependency and keeps both add-ons up to date.
5. Open **Program add-ons → Soloist Lite → Enter Soloist API key**. Enter the key
   once. The service starts automatically. Select **Kodi** from Spotify's device
   list on the same network.

For a manual installation, install the [matching InputStream ZIP](native/README.md#downloads)
first, then the [service ZIP](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/service.soloist.lite/service.soloist.lite-1.6.0.zip).
If the host is missing libatomic, also install the [optional libatomic ZIP](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/tools.libatomic/tools.libatomic-1.0.0.zip).
Choose **Retry startup** in the program add-on after fixing a dependency.

## Requirements

- Linux with Kodi 21 Omega or Kodi 22 Piers. Playback was tested with Kodi
  21.3 on x86-64. The Kodi profile must allow execution of downloaded programs.
- x86-64, ARM64 or ARMv7 hard-float userspace with glibc. The Linux Soloist
  builds checked for this release require glibc 2.38 or newer. Library
  requirements can change with upstream builds.
- A running PulseAudio server or PipeWire with `pipewire-pulse`, accessible
  from Kodi. The add-on uses `pactl` with JSON output. On PipeWire, keep
  `pw-cli` installed so Soloist Lite can create its private sink without
  triggering a device rescan in Kodi 21. On PulseAudio or when native node
  creation is unavailable, the add-on uses `module-null-sink`.
  Install `parec` or `pacat` for 32-bit float or 24-bit audio. Many distributions
  package these tools in `pulseaudio-utils`. The 16-bit fallback requires
  `module-rtp-send`.
- A working `libatomic.so.1` if required by Soloist. The Linux loader checks
  the host first. If necessary Kodi offers to install [tools.libatomic](tools.libatomic/README.md).
  Only Soloist receives the extra library directory. The helper leaves system
  files and Kodi's environment alone and cannot supply a newer glibc.

## Audio and playback

### Spotify settings

Under **General**, **Preferred streaming quality** defaults to **Lossless**.
[Soloist supports up to 24-bit/44.1 kHz music with Premium](https://github.com/spotify/soloist#features).
Spotify may deliver a lower quality depending on your account, the track and
the connection. You can also choose **Very high**, **High** or **Normal**.
The PCM format shown in Kodi cannot confirm the source quality.

**Automatically reduce quality on slow connections** (`audio.allow_downgrade`)
is off by default.
Soloist Lite asks Soloist to keep the preferred quality even when the network
slows down. Turn this on if playback pauses to buffer. The setting cannot
enable lossless audio for an ineligible track or account.

**Volume normalisation** is on by default. Soloist balances loudness between
songs even at 100% volume and during lossless playback. Turn it off to keep
the original loudness differences.

**Initial volume** defaults to **100%**. Choose **Automatic** to let Soloist
pick the starting level. The add-on then omits `--initial-volume`. The previous
volume may not be restored. **0%** requests a muted start.

**Always keep volume at 100%** overrides Initial volume and resets changes
from the Spotify app. Both settings are independent of normalisation and
Kodi's volume. Upgrading from 1.1.0 raises the old default from 80% to 100%
and preserves explicitly selected levels.

Soloist Lite applies the quality and normalisation settings before each client
start, including for existing accounts. These use undocumented Soloist
preferences and may change with future builds.

### Now Playing artwork

Soloist Lite requests the high-resolution album cover as soon as Soloist
identifies it. It also prepares the next track’s cover when the queue includes
artwork. Audio starts independently, so on a first play or an unexpected skip
the cover may take a moment to appear. If the large image is unavailable, the
add-on uses the cover supplied by Soloist.

On the Now Playing screen, the full cover is centred on a black background
that fits the display. The thumbnail keeps the original image. This uses
Kodi’s temporary directory and Pillow (`script.module.pil`) and requires no
changes to your skin or `advancedsettings.xml`. Without Pillow the thumbnail
still works. If the skin zooms or replaces the background, disable its fanart
animation or slideshow to see the entire cover.

### Audio output

**Automatic** follows the PCM rate that Soloist sends to the sound server.
The add-on watches audio stream events and reads the client's sample format via
`pactl`. It never infers the rate from Soloist's diagnostic messages. If Soloist
already resampled a track, the original rate is unavailable here. The native
InputStream tells Kodi to reconfigure its audio decoder when the rate changes.
The playback session stays open, though the rate change can cause a short gap.

On PipeWire, one virtual sink (`soloist_lite`) stays connected across rate
changes. In Automatic mode, Soloist requests its own stream rate for the
PipeWire graph with `node.force-rate=0`. The recorder also requests the
detected rate. This avoids a round trip through 48 kHz for 44.1 kHz audio
when PipeWire honours the request. Fixed mode requests the selected rate.
These requests apply to the connected graph and leave the server-wide clock
settings unchanged. Standalone PulseAudio keeps a separate sink for each rate.

By default, Soloist Lite sends **32-bit floating-point stereo** from the
private sink directly to `inputstream.soloist` over a private Linux Unix
socket. The native add-on buffers about 250 ms at startup. Kodi adds some
buffering of its own, so the track details can change before the sound does.
If Kodi stalls, the add-on switches to live buffering for the rest of playback.

The seek bar follows Soloist's position and track duration. Seeking in Kodi
sends a seek request to Soloist. Skips and seeks in Spotify update the Kodi
clock directly, avoiding a second seek. The service drains the monitor while
paused so a long pause does not queue a matching length of silence.

If native playback fails, the service retries with **24-bit RTP** on
localhost for the rest of the session. RTP reopens the player on rate changes
and has no seek bar. If the recorder is unavailable or both capture attempts
fail, the audio server sends **16-bit RTP**. You can also choose either
compatibility mode under **Advanced**.

- Turn off **Prefer 32-bit float InputStream** to use 24-bit RTP directly.
- Turn off **Use high precision audio** to use 16-bit RTP. An existing
  preference for 16-bit audio is preserved on upgrade.

The sound server, Kodi and the output device can still resample. Try **Best
match** in Kodi's audio settings if the receiver supports rate changes. Fixed
**44.1 kHz** and **48 kHz** overrides are available for equipment that has
trouble switching. There is no guarantee of bit-perfect output.

- Stop in Kodi pauses Spotify. Kodi's pause and resume controls also work
  when available for live streams. If Kodi cannot pause the stream, pausing
  in Spotify closes the stream and resuming in Spotify reopens it.
- Starting another item in Kodi pauses Spotify. Enable **Don't interrupt other
  Kodi playback** to keep Spotify from taking over a busy player.
- The default device name is **Kodi**. You can change it under **General**.
- Open the program add-on to check status, release the device back to Spotify,
  change the key or open settings. Changing settings restarts the client.

## Operation and troubleshooting

The profile directory is `special://profile/addon_data/service.soloist.lite/`.
The masked entry dialog saves `api_key` as an owner-only file. You can also
create this file manually with mode `0600`. On LibreELEC the service also
reads `/storage/.config/soloist/api_key` if the profile key is absent.
The key is passed on standard input to `soloist setup-api-key`. Protect the
profile and backups, including Soloist's own credentials in `runtime/state`.

The service downloads the client on first use, refreshes the cached executable
on startup after seven days and retries with a fresh build on expiry. The cache
limit defaults to 500 MB. If startup fails, look for `service.soloist.lite:` in
`kodi.log`. Check `pactl -f json info` as Kodi's user. During playback compare
`Soloist input` and `Kodi input` in the log to check the rate and sample format.

The control WebSocket (24879) and optional RTP transport (23433) use localhost.
The RTP port is unused during native playback. For
[PartyQueue](https://github.com/willheisenberg/KodiMediaBot) integrations,
update any sender filter to `service.soloist.lite`. If a client identifies
playback by `soloist.sdp` or the RTP port, turn off **Prefer 32-bit float InputStream**.
The add-on sends `Other.soloist_takeover` before starting Kodi playback and
accepts a `soloist_release` message via `JSONRPC.NotifyAll`. The client then
stops or replaces Kodi's stream. The current Spotify username remains available
as `Window(Home).Property(soloist.user)`.

## Development

The tests use pytest and Pillow. For Python-only changes, the package scripts
reuse the native libraries from the published ZIPs. After changing the native
code, [rebuild the libraries](native/README.md#building) before packaging.

```sh
./scripts/build-zip.sh    # standalone ZIPs in dist/
./scripts/build-repo.sh   # Kodi feed, assets and ZIPs in repo/
python3 -m pytest -q
ruff check .
```

To publish an update, bump the relevant `addon.xml` version, rebuild the feed
and commit `repo/` with the source on `main`. Tests check the packages against
the source and the helper binaries against their recorded hashes.

The add-on is [GPL-2.0-only](LICENSE). Its PulseAudio/RTP approach originated
in [LibreELEC's librespot add-on](https://github.com/LibreELEC/LibreELEC.tv/tree/master/packages/addons/service/librespot).
The separate [libatomic helper](tools.libatomic/README.md) includes its own
license, GCC Runtime Library Exception and corresponding source instructions.
