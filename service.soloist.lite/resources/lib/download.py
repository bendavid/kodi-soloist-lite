"""Install the single executable from Spotify. Never unpack archive paths."""

import http.client
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

from runtime import IncompatibleBuild

CDN = "https://soloist-builds.spotifycdn.com/soloist_release_{}.tar.gz"
MAX_BYTES = 128 * 1024 * 1024
REFRESH_SECONDS = 7 * 86400


class DownloadError(RuntimeError):
    pass


def extract(archive, target, arch):
    with tarfile.open(fileobj=archive, mode="r|gz") as tar:
        for member in tar:
            if member.name not in ("soloist", "./soloist"):
                continue
            if not member.isfile() or not 20 <= member.size <= MAX_BYTES:
                raise DownloadError("Invalid Soloist archive member")
            with tar.extractfile(member) as source:
                header = source.read(20)
                # ELF class, little endian, and e_machine for the selected userspace.
                bits, machine = {"arm32": (1, 40), "arm64": (2, 183), "x86_64": (2, 62)}[arch]
                if header[:6] != b"\x7fELF" + bytes((bits, 1)) or int.from_bytes(header[18:20], "little") != machine:
                    raise DownloadError(f"Expected a Linux {arch} Soloist executable")
                target.write(header)
                shutil.copyfileobj(source, target)
                if target.tell() != member.size:
                    raise DownloadError("Truncated Soloist executable")
                return
    raise DownloadError("Soloist missing from download")


def install(directory, arch, validate, log, force=False, cancelled=lambda: False):
    """Check weekly, also force a refresh on Soloist exit 10. Preserve a working copy."""
    path = Path(directory) / "soloist"
    cached = path.is_file() and not path.is_symlink() and os.access(path, os.X_OK)
    if cached and not force and 0 <= time.time() - path.stat().st_mtime < REFRESH_SECONDS:
        validate(path)
        return path

    try:
        log(f"Downloading Soloist for {arch} from Spotify")
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            candidate = Path(tmp) / "soloist"
            with tempfile.TemporaryFile(dir=tmp) as archive:
                with urllib.request.urlopen(CDN.format(arch), timeout=15) as response:
                    if not response.geturl().startswith("https://"):
                        raise DownloadError("Insecure redirect")
                    while chunk := response.read(128 * 1024):
                        if cancelled():
                            raise InterruptedError("Download cancelled")
                        if archive.tell() + len(chunk) > MAX_BYTES:
                            raise DownloadError("Soloist download too large")
                        archive.write(chunk)
                archive.seek(0)
                with candidate.open("xb") as out:
                    extract(archive, out, arch)
            candidate.chmod(0o755)
            validate(candidate)
            os.replace(candidate, path)
    except (OSError, EOFError, http.client.HTTPException, tarfile.TarError, DownloadError,
            IncompatibleBuild, subprocess.TimeoutExpired) as exc:
        if force or not cached or cancelled():
            raise
        log(f"Soloist update failed ({exc}), using the cached build")
        validate(path)
    return path
