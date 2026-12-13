"""Linux userspace selection, private runtime directories and loader checks."""

import os
import struct
import subprocess
import tempfile
from pathlib import Path

LOADERS = {
    "x86_64": "/lib64/ld-linux-x86-64.so.2",
    "arm64": "/lib/ld-linux-aarch64.so.1",
    "arm32": "/lib/ld-linux-armhf.so.3",
}
LEGACY_KEY = Path("/storage/.config/soloist/api_key")


class IncompatibleBuild(RuntimeError):
    pass


class MissingAtomic(RuntimeError):
    pass


def architecture(machine=None, bits=None):
    machine = (machine or os.uname().machine).lower()
    bits = bits or struct.calcsize("P") * 8
    if machine in ("x86_64", "amd64") and bits == 64:
        return "x86_64"
    if machine in ("arm64", "aarch64") and bits == 64:
        return "arm64"
    # A 64-bit Pi kernel can run a 32-bit userspace. The loader check below
    # also rules out ARM soft-float systems.
    if machine in ("armv7l", "armv8l", "aarch64", "arm64") and bits == 32:
        return "arm32"
    raise RuntimeError(f"Unsupported Linux architecture: {machine} ({bits}-bit)")


def read_key(profile):
    for file in (Path(profile) / "api_key", LEGACY_KEY):
        try:
            return file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            continue
    return ""


def write_private(path, data):
    """Publish a complete file without following any existing symlink."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def _directory(path, mode):
    path.mkdir(exist_ok=True, mode=mode)
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError(f"Unsafe runtime directory: {path}")


class Runtime:
    """Use Kodi’s user and audio session. Only change the environment of the child."""

    def __init__(self, profile, helper, log):
        self.arch = architecture()
        self.loader = LOADERS[self.arch]
        if not os.path.isfile(self.loader):
            raise RuntimeError(f"Soloist needs glibc and the {self.arch} loader {self.loader}")
        self.directory = Path(profile) / "runtime"
        self.helper = helper
        self.log = log
        self.env = os.environ.copy()
        _directory(self.directory, 0o700)
        for name in ("state", "cache"):
            _directory(self.directory / name, 0o700)

    def _probe(self, path, env):
        # Resolve the exact ELF dependencies in the child's environment, without
        # ever loading a third-party .so into Kodi or passing the API key.
        result = subprocess.run(
            [self.loader, "--list", "./soloist"], cwd=path.parent, env={**env, "LC_ALL": "C"},
            capture_output=True, text=True, errors="replace", timeout=10,
            check=False,
        )
        # glibc --list can return zero even when a required symbol version
        # (for example GLIBC_2.38) is unavailable on this distribution.
        if result.returncode or "not found" in result.stderr:
            return result.stderr.strip() or f"loader exited with {result.returncode}"
        return ""

    def validate(self, path):
        env = os.environ.copy()
        error = self._probe(path, env)
        if not error:
            self.env = env
            self.log("Using system libraries")
            return
        if "libatomic.so.1" not in error and "LIBATOMIC_" not in error:
            raise IncompatibleBuild(f"Cannot load Soloist: {error}")
        addon = self.helper()
        if not addon:
            raise MissingAtomic("Install libatomic.so.1 or the optional tools.libatomic add-on")
        library = Path(addon) / "lib" / self.arch / "libatomic.so.1"
        if not library.is_file():
            raise MissingAtomic(f"No {self.arch} libatomic in tools.libatomic")
        env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (str(library.parent), env.get("LD_LIBRARY_PATH"))))
        error = self._probe(path, env)
        if error:
            raise IncompatibleBuild(f"Cannot load Soloist with tools.libatomic: {error}")
        self.env = env
        self.log(f"Using tools.libatomic for {self.arch}")
