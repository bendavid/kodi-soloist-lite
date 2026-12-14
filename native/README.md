# Soloist Lite InputStream

## Downloads

The [Soloist Lite Repository](../README.md#installation) installs this dependency
automatically. For a manual install, choose the Linux ZIP matching the running
Kodi version and **Kodi's userspace architecture**. Install it before the
[service ZIP](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/service.soloist.lite/service.soloist.lite-1.6.0.zip).

| Kodi | InputStream API | Intel / AMD | 64-bit ARM | 32-bit ARM |
| --- | --- | --- | --- | --- |
| 21 Omega | 3.3.0 | [x86-64](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.0.0.21.1.zip) | [ARM64](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.0.0.21.2.zip) | [ARMv7 hard-float](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.0.0.21.3.zip) |
| 22 Piers | 3.4.1 | [x86-64](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.0.0.22.1.zip) | [ARM64](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.0.0.22.2.zip) | [ARMv7 hard-float](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.0.0.22.3.zip) |

The packages share the ID `inputstream.soloist`. The version suffix gives
the Kodi major and a CPU number. Kodi filters the repository using the
platform and binary API declarations in each package. On a manual upgrade
to a new Kodi major, install the matching InputStream again.

## Building

The published packages include the matching source, build script and
licenses. The release was cross-compiled for little-endian glibc Linux
with the following inputs.

| Input | SHA-256 of download |
| --- | --- |
| [Zig 0.13.0 for Linux x86-64](https://ziglang.org/download/0.13.0/zig-linux-x86_64-0.13.0.tar.xz) | `d45312e61ebcc48032b77bc4cf7fd6915c11fa16e4aad116b66c9468211230ea` |
| [Kodi 21.3 SDK from Arch Linux](https://archive.archlinux.org/repos/2026/12/12/extra/os/x86_64/kodi-dev-21.3-14-x86_64.pkg.tar.zst) | `53f238d6f96a9d402ea717ddb1a9ec01f3eb19b3f2d31b23cd14c62d691384b4` |
| [Kodi 22.0rc2 source](https://codeload.github.com/xbmc/xbmc/tar.gz/refs/tags/22.0rc2-Piers) | `e704ca70bcccd41baf409f6d54119add52a03f34e6eea3f11c6304f1553b4397` |

Extract the downloads and set the paths below to the compiler and the two
directories containing `kodi/versions.h`. Run from the repository root.

```sh
export ZIG=/path/to/zig-linux-x86_64-0.13.0/zig
export KODI21_INCLUDE=/path/to/kodi-dev/usr/include
export KODI22_INCLUDE=/path/to/xbmc-22.0rc2-Piers/xbmc/addons/kodi-dev-kit/include
./scripts/build-native.sh
./scripts/build-zip.sh
./scripts/build-repo.sh
python3 -m pytest -q
```

The [interface test](../tests/inputstream.cpp) loads the actual library
and exercises the Kodi callbacks with a local test sender. For example,
on x86-64 with the Kodi 21 headers, run

```sh
c++ -std=c++17 -fPIC -pie -I"$KODI21_INCLUDE" tests/inputstream.cpp -pthread -ldl -o dist/check
dist/check dist/native/soloist-21-x86_64.so
```

The compiler links the C++ runtime statically. The add-on uses the Kodi C
ABI and requires glibc. Soloist itself may require a newer glibc version.
Bump the native package version in `scripts/package_addons.py` when releasing
a new binary. For incompatible protocol changes, also update the required
version in the service manifest.

## Audio transport

[The Python service](../service.soloist.lite/resources/lib/pcm.py) gives Kodi
a random `soloist://<32 hex digits>/audio` URL for each session. The reader
connects to that session's abstract Unix socket. Both ends check the peer's
process and user IDs. The socket has no filesystem path or network port.

Each `SOCK_SEQPACKET` record contains five little-endian unsigned 32-bit
fields followed by interleaved left and right float32 samples. The fields
are sample rate in Hz, position in ms, duration in ms, track serial and a
live buffering flag. A packet holds `floor(rate / 100)` stereo frames.
In the opposite direction Kodi sends the track serial and requested position
in ms. The service ignores seeks for a previous track.

Packet timestamps advance with the audio. The track clock follows Soloist's
position updates independently, so changing tracks does not flush Kodi's
queues. On a rate change the reader signals `DEMUX_SPECIALID_STREAMCHANGE`
and supplies a new stream ID. The first packet at the new rate is held until
Kodi has requested the new format.

## Playback checks for 1.6.0

The x86-64 package was exercised in Kodi 21.3 with an isolated PipeWire
server. A stereo tone generator stood in for Soloist. Recording Kodi's
output let us measure delays from simulated Spotify events to audible
changes. This excludes network and receiver latency.

- In a 60-second run, Kodi kept one playback session across six changes
  between 44.1 and 48 kHz. Five gaps measured 0.55–0.57 seconds and one
  measured 1.68 seconds. Same-rate transitions had no measured gap.
- The shorter buffer gave about 0.7–0.8 seconds of delay on same-rate
  skips. A 1.25-second capture stall triggered live buffering. Playback
  recovered and subsequent skips took about 1.8 seconds. A stall during
  resume or a rate change can also trigger this mode.
- The seek test checked the positions sent back to the simulated Soloist
  client. The test did not use a Spotify account.
- All six packaged libraries passed the interface test with matching Kodi
  headers, using QEMU for ARM. Full playback on ARM and Kodi 22 still needs
  testing.
