# libatomic for Linux

This optional Kodi module contains unmodified `libatomic.so.1.2.0` files
from Debian 12's [libatomic1](https://packages.debian.org/bookworm/libatomic1)
12.2.0-14+deb12u1 packages, stored under their SONAME, `libatomic.so.1`.
It runs no code on installation. A consumer can locate its add-on directory
through `xbmcaddon.Addon("tools.libatomic").getAddonInfo("path")` and include
just `lib/<arch>` in the environment of a child process.

| Directory | Debian build | SHA-256 of the original .deb |
|---|---|---|
| x86_64 | [amd64](https://packages.debian.org/bookworm/amd64/libatomic1/download) | `fbd4e154a6b444229ea002cc209df099209c0adc09102e5fd21239a3d2b55e2d` |
| arm64 | [arm64](https://packages.debian.org/bookworm/arm64/libatomic1/download) | `1693aa13ce2b30d061a519fc28b77b9bab8c8e45804ced5969d99821e1bc2159` |
| arm32 | [armhf](https://packages.debian.org/bookworm/armhf/libatomic1/download) | `9fefdd86958961a384bbb07de3105e6502d581831ba8f69bb8e1a84ab0e63baa` |

To reproduce, verify each package against its checksum and extract
`usr/lib/*/libatomic.so.1.2.0` from its `data.tar.xz` archive.

## Corresponding source

The library is part of GCC, copyright Free Software Foundation, Inc. and
contributors. See [copyright](copyright), [GPLv3](COPYING3) and the
[GCC Runtime Library Exception](COPYING.RUNTIME).
The complete corresponding source, including build scripts and Debian changes,
is available from Debian at no charge. Download the following three files to
the same directory and run `dpkg-source -x gcc-12_12.2.0-14+deb12u1.dsc`.

- [Source package and checksums](https://deb.debian.org/debian/pool/main/g/gcc-12/gcc-12_12.2.0-14+deb12u1.dsc)
- [Upstream source archive](https://deb.debian.org/debian/pool/main/g/gcc-12/gcc-12_12.2.0.orig.tar.gz)
- [Debian build scripts and changes](https://deb.debian.org/debian/pool/main/g/gcc-12/gcc-12_12.2.0-14+deb12u1.debian.tar.xz)

[Archived copy of the same source release](https://snapshot.debian.org/package/gcc-12/12.2.0-14%2Bdeb12u1/).
