"""Build the same ZIPs for local testing and Kodi's update feed, using only Python."""
import hashlib
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ADDONS = ("repository.soloist.lite", "service.soloist.lite", "tools.libatomic")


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
            info = ZipInfo(path.as_posix())  # constant timestamp for reproducible builds
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes(), compress_type=ZIP_DEFLATED)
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
    if mode == "repo":
        ET.indent(index)
        data = ET.tostring(index, encoding="utf-8", xml_declaration=True) + b"\n"
        (output / "addons.xml").write_bytes(data)
        checksum = hashlib.md5(data, usedforsecurity=False).hexdigest()
        (output / "addons.xml.md5").write_text(checksum + "\n", encoding="ascii")


if __name__ == "__main__":
    main(sys.argv[1])
