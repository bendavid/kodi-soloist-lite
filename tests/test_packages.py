import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
SERVICE = "service.soloist.lite"
REPOSITORY = "repository.soloist.lite"
INPUTSTREAM = "inputstream.soloist"


def test_repository_and_packages_match_source():
    repo = ROOT / "repo"
    data = (repo / "addons.xml").read_bytes()
    assert hashlib.md5(data, usedforsecurity=False).hexdigest() == (repo / "addons.xml.md5").read_text().strip()
    index = ET.fromstring(data)
    assert {a.get("id") for a in index} == {SERVICE, REPOSITORY, "tools.libatomic", INPUTSTREAM}
    for addon in index:
        name = addon.get("id")
        if name == INPUTSTREAM:
            continue
        path = ROOT / name
        version = addon.get("version")
        with ZipFile(repo / name / f"{name}-{version}.zip") as package:
            assert package.testzip() is None
            expected = {
                p.relative_to(ROOT).as_posix()
                for p in path.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
            }
            assert set(package.namelist()) == expected
            for member in expected:
                assert package.read(member) == (ROOT / member).read_bytes()
                assert Path(member).name not in ("soloist", "api_key", "cookie")
                if name != "tools.libatomic":
                    assert not package.read(member).startswith(b"\x7fELF")
        for asset in addon.findall("./extension/assets/*"):
            assert (repo / name / asset.text).read_bytes() == (path / asset.text).read_bytes()
    service = index.find(f"./addon[@id='{SERVICE}']")
    deps = {d.get("addon"): d.get("optional") for d in service.findall("requires/import")}
    assert deps == {"xbmc.python": None, INPUTSTREAM: None, "script.module.pil": "true",
                    "tools.libatomic": "true"}
    minimum = service.find(f"requires/import[@addon='{INPUTSTREAM}']").get("version")
    assert minimum == "1.1.0"
    assert all(a.get("version").startswith(minimum + ".")
               for a in index.findall(f"./addon[@id='{INPUTSTREAM}']"))
    settings = ET.parse(ROOT / SERVICE / "resources/settings.xml")
    assert settings.find("./section").get("id") == SERVICE
    base = "https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/"
    repo_dir = index.find(f"./addon[@id='{REPOSITORY}']/extension/dir")
    assert repo_dir.findtext("info") == base + "addons.xml"
    assert repo_dir.findtext("checksum") == base + "addons.xml.md5"
    assert repo_dir.findtext("datadir") == base


def test_native_packages_cover_every_kodi_abi_and_linux_cpu():
    repo = ROOT / "repo"
    addons = ET.parse(repo / "addons.xml").findall(f"./addon[@id='{INPUTSTREAM}']")
    variants = set()
    for addon in addons:
        version = addon.get("version")
        platform = addon.findtext("./extension/platform")
        deps = {d.get("addon"): d.get("version") for d in addon.findall("requires/import")}
        api = deps["kodi.binary.instance.inputstream"]
        assert deps["kodi.binary.global.main"] == {"3.3.0": "2.0.2", "3.4.1": "2.0.4"}[api]
        variants.add((platform, api))
        with ZipFile(repo / INPUTSTREAM / f"{INPUTSTREAM}-{version}.zip") as package:
            assert package.testzip() is None
            manifest = ET.fromstring(package.read(f"{INPUTSTREAM}/addon.xml"))
            ET.indent(manifest, level=1)
            assert ET.tostring(manifest).strip() == ET.tostring(addon).strip()
            ext = manifest.find("./extension[@point='kodi.inputstream']")
            assert ext.findtext("protocols") == "soloist"
            lib = package.read(f"{INPUTSTREAM}/{ext.get('library_linux')}")
            assert lib[:4] == b"\x7fELF"
            assert int.from_bytes(lib[18:20], "little") == {
                "linux-x86_64": 62, "linux-armv7": 40, "linux-aarch64": 183,
            }[platform]
            assert b"ADDON_Create" in lib and api.encode() in lib
            for source in ["native/soloist.cpp", "scripts/build-native.sh", "LICENSE"]:
                assert package.read(f"{INPUTSTREAM}/{source}") == (ROOT / source).read_bytes()
    assert len(variants) == len(addons) == 6


def test_initial_volume_offers_automatic_and_all_existing_percentages():
    settings = ET.parse(ROOT / SERVICE / "resources/settings.xml")
    volume = settings.find(".//setting[@id='initial_volume']")
    assert volume.findtext("default") == "100"
    assert volume.get("parent") == "pin_volume"
    minimum = volume.find("constraints/minimum")
    assert minimum.get("label") == "30008"  # Automatic
    step = int(volume.findtext("constraints/step"))
    maximum = int(volume.findtext("constraints/maximum"))
    assert list(range(int(minimum.text), maximum + 1, step)) == [-5, *range(0, 101, 5)]


def test_optional_libraries_match_verified_debian_binaries():
    for arch, expected in {
        "x86_64": "107ab9f7661a1c47cddfb5cd1def99ec537a50a9a537fbe38cdde1b34b8ba280",
        "arm64": "c90c21008853899dfa102eeaa43b703c2bf41553dd56b13aac6da2803d5884b7",
        "arm32": "3f352dfb14bbbd377ab87e79580a603993a9c0365cb65a2c7fb59b753e369868",
    }.items():
        lib = ROOT / "tools.libatomic" / "lib" / arch / "libatomic.so.1"
        assert hashlib.sha256(lib.read_bytes()).hexdigest() == expected
