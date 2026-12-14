"""Build the same ZIPs for local testing and Kodi's update feed, using only Python."""
import hashlib
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ADDONS = ("repository.soloist.lite", "service.soloist.lite", "tools.libatomic")
INPUTSTREAM = "inputstream.soloist"
SDK = {21: ("2.0.2", "3.3.0"), 22: ("2.0.4", "3.4.1")}
# The final version component is a stable per-architecture ZIP suffix.
CPUS = {"x86_64": (1, "linux-x86_64", 62), "aarch64": (2, "linux-aarch64", 183),
        "arm": (3, "linux-armv7", 40)}


def write_member(archive, name, data):
    info = ZipInfo(name)  # constant timestamp for reproducible builds
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data, compress_type=ZIP_DEFLATED)


def native_packages(output, repository):
    native = Path("native")
    built = Path("dist/native")
    dest = output / INPUTSTREAM if repository else output
    dest.mkdir(parents=True, exist_ok=True)
    template = (native / "addon.xml.in").read_text()
    sources = [native / "soloist.cpp", Path("scripts/build-native.sh")]
    licenses = [Path("LICENSE"), *sorted((native / "licenses").glob("*.txt"))]
    library = f"{INPUTSTREAM}/{INPUTSTREAM}.so"
    for kodi, (main, api) in SDK.items():
        for cpu, (suffix, platform, machine) in CPUS.items():
            version = f"1.0.0.{kodi}.{suffix}"
            xml = template.format(version=version, main=main, api=api, platform=platform).encode()
            target = dest / f"{INPUTSTREAM}-{version}.zip"
            binary = built / f"soloist-{kodi}-{cpu}.so"
            published = Path("repo") / INPUTSTREAM / target.name
            if binary.exists():
                matches = all((built / p.name).read_bytes() == p.read_bytes() for p in sources)
                data = binary.read_bytes()
            elif published.exists():
                # Python-only builds can reuse the published library for unchanged sources.
                with ZipFile(published) as archive:
                    matches = all(archive.read(f"{INPUTSTREAM}/{p}") == p.read_bytes() for p in sources)
                    data = archive.read(library)
            else:
                matches = False
            if not matches:
                raise RuntimeError("Build the InputStream libraries with scripts/build-native.sh")
            if data[:4] != b"\x7fELF" or int.from_bytes(data[18:20], "little") != machine:
                raise ValueError(f"Wrong architecture for {target}")
            with ZipFile(target, "w") as archive:
                write_member(archive, f"{INPUTSTREAM}/addon.xml", xml)
                write_member(archive, library, data)
                for path in sources + licenses:
                    write_member(archive, f"{INPUTSTREAM}/{path}", path.read_bytes())
            print(target)
            yield ET.fromstring(xml)


def package(folder, output, repository):
    addon = ET.parse(folder / "addon.xml").getroot()
    if addon.attrib["id"] != folder.name:
        raise ValueError(f"Wrong Kodi ID in {folder}")
    dest = output / folder.name if repository else output
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / f"{folder.name}-{addon.attrib['version']}.zip"
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            # Never include a local Soloist download or credentials in a package.
            if path.name in ("api_key", "soloist", "cookie") or path.is_symlink():
                raise ValueError(f"Unexpected file in add-on: {path}")
            write_member(archive, path.as_posix(), path.read_bytes())
    print(target)
    if repository:
        for asset in addon.findall("./extension/assets/*"):
            (dest / asset.text).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / asset.text, dest / asset.text)
    return addon


def main(mode):
    output = Path(mode)
    index = ET.Element("addons")
    for name in ADDONS:
        index.append(package(Path(name), output, mode == "repo"))
    index.extend(native_packages(output, mode == "repo"))
    if mode == "repo":
        ET.indent(index)
        data = ET.tostring(index, encoding="utf-8", xml_declaration=True) + b"\n"
        (output / "addons.xml").write_bytes(data)
        checksum = hashlib.md5(data, usedforsecurity=False).hexdigest()
        (output / "addons.xml.md5").write_text(checksum + "\n", encoding="ascii")


if __name__ == "__main__":
    main(sys.argv[1])
