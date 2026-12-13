import io
import os
import subprocess
import tarfile
from pathlib import Path

import download
import pytest
import runtime


@pytest.mark.parametrize(("cpu", "bits", "expected"), [
    ("x86_64", 64, "x86_64"), ("armv7l", 32, "arm32"), ("aarch64", 64, "arm64"),
    ("aarch64", 32, "arm32"), ("armv8l", 32, "arm32"),
])
def test_select_userspace(cpu, bits, expected):
    assert runtime.architecture(cpu, bits) == expected


def test_unsupported_architecture():
    with pytest.raises(RuntimeError, match="Unsupported"):
        runtime.architecture("armv6l", 32)


def test_key_private_and_preferred_over_legacy(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy"
    legacy.write_text("old\n")
    monkeypatch.setattr(runtime, "LEGACY_KEY", legacy)
    assert runtime.read_key(tmp_path) == "old"
    key = tmp_path / "api_key"
    runtime.write_private(key, b"new")
    assert key.stat().st_mode & 0o777 == 0o600
    assert runtime.read_key(tmp_path) == "new"
    assert legacy.read_text() == "old\n"


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "architecture", lambda: "x86_64")
    monkeypatch.setitem(runtime.LOADERS, "x86_64", "/bin/sh")
    return runtime.Runtime(tmp_path, lambda: pytest.fail("unnecessary helper request"), lambda msg: None)


def test_host_first_and_private_fallback_only_for_soloist(host, monkeypatch):
    helper = Path(__file__).resolve().parents[1] / "tools.libatomic"
    monkeypatch.setenv("LD_LIBRARY_PATH", "/existing")
    calls = []

    def probe(path, env):
        calls.append(env["LD_LIBRARY_PATH"])
        if len(calls) == 2:
            return "libatomic.so.1: cannot open shared object file"
        return ""

    monkeypatch.setattr(host, "_probe", probe)
    host.validate("native")
    host.helper = lambda: helper
    host.validate("fallback")
    lib = str(helper / "lib/x86_64")
    assert host.env["LD_LIBRARY_PATH"] == f"{lib}:/existing"
    assert os.environ["LD_LIBRARY_PATH"] == "/existing"
    host.validate("native again")
    assert calls == ["/existing", "/existing", f"{lib}:/existing", "/existing"]


def test_missing_optional_addon_gives_actionable_error(host, monkeypatch):
    monkeypatch.setattr(host, "_probe", lambda *_: "libatomic.so.1: not found")
    host.helper = lambda: None
    with pytest.raises(runtime.MissingAtomic, match="tools.libatomic"):
        host.validate("missing")


def test_missing_glibc_version_even_when_loader_exits_zero(host, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(
        a, 0, stdout="", stderr="version GLIBC_2.38 not found"))
    with pytest.raises(runtime.IncompatibleBuild, match="GLIBC_2.38"):
        host.validate(host.directory / "soloist")


def _archive(data, member_type=tarfile.REGTYPE):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in ("../../outside", "soloist"):
            info = tarfile.TarInfo(name)
            info.type = member_type
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    buf.seek(0)
    buf.geturl = lambda: "https://soloist-builds.spotifycdn.com/test"
    return buf


def test_install_extracts_single_file_caches_and_forces_refresh(tmp_path, monkeypatch):
    requests = []
    data = b"\x7fELF\x02\x01" + b"\0"*12 + b">\0fake"

    def fetch(url, timeout):
        requests.append(url)
        return _archive(data)

    monkeypatch.setattr(download.urllib.request, "urlopen", fetch)
    dest = tmp_path / "runtime"
    dest.mkdir()

    def validate(binary):
        assert os.access(binary, os.X_OK)
        assert binary.read_bytes() == data

    args = dest, "x86_64", validate, lambda msg: None
    assert download.install(*args) == dest / "soloist"
    download.install(*args)
    assert len(requests) == 1
    download.install(*args, force=True)
    assert requests == ["https://soloist-builds.spotifycdn.com/soloist_release_x86_64.tar.gz"] * 2
    assert not (tmp_path / "outside").exists()
    assert list(dest.iterdir()) == [dest / "soloist"]


def test_unsafe_or_wrong_arch_download_is_not_published(tmp_path, monkeypatch):
    for data in (_archive(b"", tarfile.SYMTYPE), _archive(b"wrong ELF header" * 12)):
        monkeypatch.setattr(download.urllib.request, "urlopen", lambda *a, data=data, **k: data)
        with pytest.raises(download.DownloadError):
            download.install(tmp_path, "arm64", lambda path: None, lambda msg: None)
        assert not (tmp_path / "soloist").exists()


def test_failed_refresh_preserves_good_build_but_does_not_retry_expired(tmp_path, monkeypatch):
    path = tmp_path / "soloist"
    path.write_bytes(b"previous")
    path.chmod(0o700)
    os.utime(path, (1, 1))

    def offline(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(download.urllib.request, "urlopen", offline)
    validated = []
    args = tmp_path, "arm64", validated.append, lambda msg: None
    assert download.install(*args) == path
    with pytest.raises(OSError, match="offline"):
        download.install(*args, force=True)
    assert validated == [path]
    assert path.read_bytes() == b"previous"
