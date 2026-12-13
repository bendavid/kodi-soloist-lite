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
   Soloist add-on, disable it first. Both use the same ports by default.
2. Create a private key in the [Soloist dashboard](https://developer.spotify.com/dashboard/soloist)
   using a Spotify Premium account. See [Spotify's setup guide](https://developer.spotify.com/personal/documentation/soloist/tutorials/getting-started).
3. Download the [Soloist Lite Repository ZIP](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/repository.soloist.lite/repository.soloist.lite-1.0.0.zip).
   In Kodi, enable **Settings → System → Add-ons → Unknown sources** and select
   **Add-ons → Install from zip file**. Choose the downloaded ZIP.
4. Open **Install from repository → Soloist Lite Repository → Services → Soloist Lite**
   and install it. This enables updates through Kodi.
5. Open **Program add-ons → Soloist Lite → Enter Soloist API key**. Enter the key
   once. The service starts automatically. Select **Kodi** from Spotify's device
   list on the same network.

For a manual installation, use the [service ZIP](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/service.soloist.lite/service.soloist.lite-1.0.1.zip).
If the host is missing libatomic, also install the [optional libatomic ZIP](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/tools.libatomic/tools.libatomic-1.0.0.zip).
Choose **Retry startup** in the program add-on after fixing a dependency.

## Requirements

- Linux with Kodi 21 Omega and Python 3.11 is the tested baseline. The Kodi
  profile must allow execution of downloaded programs.
- x86-64, ARM64 or ARMv7 hard-float userspace with glibc. The Linux Soloist
  builds checked for this release require glibc 2.38 or newer. Library
  requirements can change with upstream builds.
- A running PulseAudio server or PipeWire with `pipewire-pulse`, accessible
  from Kodi. The add-on uses `pactl` with JSON output and `module-null-sink`.
  Install `parec` or `pacat` for 24-bit audio. The 16-bit path requires
  `module-rtp-send`. On many distributions the CLI tools come in `pulseaudio-utils`.
- A working `libatomic.so.1` if required by Soloist. The Linux loader checks
  the host first. If necessary Kodi offers to install [tools.libatomic](tools.libatomic/README.md).
  Only Soloist receives the extra library directory. The helper leaves system
  files and Kodi's environment alone and cannot supply a newer glibc.

## Audio and playback

**Automatic** follows the PCM rate that Soloist sends to the sound server.
The add-on watches audio stream events and reads the client's sample format via
`pactl`. It never infers the rate from Soloist's diagnostic messages. If Soloist
already resampled a track, the original rate is unavailable here. When a rate
changes, Kodi reopens the local RTP stream with a new SDP description. This
can cause a brief gap.

The private stereo sinks use **32-bit floating point**. By default, the add-on
captures the monitor as 24-bit integer PCM and sends standard **RTP L24** to
Kodi on loopback. If the recorder is unavailable or exits, it falls back to
16-bit RTP. To select this path manually, turn off **Use 24-bit audio when
available** under Advanced.

The sound server, Kodi and the output device can still resample. Try **Best
match** in Kodi's audio settings if the receiver supports rate changes. Fixed
**44.1 kHz** and **48 kHz** overrides are available for equipment that has
trouble switching. There is no guarantee of bit-perfect output.

- Stop in Kodi pauses Spotify. Kodi's pause and resume controls also work
  when available for live streams. If Kodi cannot pause live RTP, pausing
  in Spotify closes the stream and resuming in Spotify reopens it.
- Starting another item in Kodi pauses Spotify. Enable **Don't interrupt other
  Kodi playback** to keep Spotify from taking over a busy player.
- The default device name is **Kodi** and the initial volume is **80%**.
  **Always keep volume at 100%** fixes Soloist's volume for use with a receiver.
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

The control WebSocket (24879) and audio RTP (23433) use localhost. For
[PartyQueue](https://github.com/willheisenberg/KodiMediaBot) integrations,
keep the RTP port and update any sender filter to `service.soloist.lite`.
The add-on sends `Other.soloist_takeover` before starting Kodi playback and
accepts a `soloist_release` message via `JSONRPC.NotifyAll`. The client then
stops or replaces Kodi's stream. The current Spotify username remains available
as `Window(Home).Property(soloist.user)`.

## Development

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
