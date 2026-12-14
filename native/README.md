# Soloist Lite InputStream

## Downloads

The [Soloist Lite Repository](../README.md#installation) installs this dependency
automatically. For a manual install or upgrade, choose the Linux ZIP matching the running
Kodi version and **Kodi's userspace architecture**. Install or update this add-on
before the
[service ZIP](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/service.soloist.lite/service.soloist.lite-1.7.0.zip).

| Kodi | InputStream API | Intel / AMD | 64-bit ARM | 32-bit ARM |
| --- | --- | --- | --- | --- |
| 21 Omega | 3.3.0 | [x86-64](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.1.0.21.1.zip) | [ARM64](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.1.0.21.2.zip) | [ARMv7 hard-float](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.1.0.21.3.zip) |
| 22 Piers | 3.4.1 | [x86-64](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.1.0.22.1.zip) | [ARM64](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.1.0.22.2.zip) | [ARMv7 hard-float](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/inputstream.soloist/inputstream.soloist-1.1.0.22.3.zip) |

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

The reader waits for 20 packets at startup and then waits at most 15 ms
per read, so Kodi can keep handling controls during a pause. The sender
allows up to 20 additional packets per session, shared between pauses
(audio in flight) and sample-rate changes (silence). At a change of rate
it compares frames already sent with elapsed time and pads up to 10 more
packets at the old rate to cover the recorder restart. A sustained underrun
enables Kodi's larger live buffer until playback ends.

## Playback checks for 1.7.0

The x86-64 packages ran in Kodi 21.3 on an isolated PipeWire server.
A stereo tone generator stood in for Soloist. The table shows delays from
simulated Spotify events to the change in Kodi's recorded output. Each
version ran once at 44.1 kHz and once at 48 kHz, with two pauses per run.
The measurements exclude Spotify network delays and receiver latency.

| Action | 1.6.0 | 1.7.0 |
| --- | ---: | ---: |
| Same-rate skip or Spotify seek before the first pause | 666–754 ms | 625–670 ms |
| Pause | 303–363 ms | 261–347 ms |
| Resume | 903–2073 ms | 903–969 ms |
| Same-rate skip or Spotify seek after the first resume | 713–1596 ms | 889–920 ms |

Both 1.6.0 runs switched to live buffering on one of the resumes. Both 1.7.0
runs kept the shorter buffer. The extra audio held for resume can add a
little delay to later skips when the previous version avoided a stall.

- Two further runs with four pauses each kept a single playback session
  and the shorter buffer. Same-rate transitions had no measured gap.
- In a 55-second run, Kodi kept one session across eleven changes between
  44.1 and 48 kHz. Gaps measured 523–640 ms.
- A forced 1.25-second capture stall still triggered live buffering. Audio
  recovered and subsequent skips took about 1.8 seconds.
- A separate test verified that Kodi seeks reached the simulated Soloist
  client. These tests used no Spotify account.
- All six packaged libraries passed the interface test with matching Kodi
  headers, using QEMU for ARM. Full playback on ARM and Kodi 22 still needs
  testing.
