#!/usr/bin/env python3
"""Relink the pinned port with the Bachata SAF client and update its APK stage."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PORT_FILES = {
    "bin/gow3-probe": "libbachata_tlou_probe.so",
    "lib/libgow3cpu.so": "libgow3cpu.so",
    "lib/libgow3gpu.so": "libgow3gpu.so",
    "lib/libgow3present.so": "libgow3present.so",
    "lib/libc++_shared.so": "libc++_shared.so",
}
SAF_LIBRARY = "lib/libbachata_port_saf.so"


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Bachata broker client changed near {old!r}")
    return source.replace(old, new, 1)


def adapt_broker(path):
    path.mkdir(parents=True, exist_ok=True)
    broker = ROOT / "bionic/generic"
    for name in ("android_saf_transport.h", "android_saf_transport.cpp"):
        shutil.copyfile(broker / name, path / name)
    header = broker / "android_saf_bridge.h"
    cpp = broker / "android_saf_bridge.cpp"
    body = replace_once(header.read_text(), "bool* is_directory = nullptr);",
                        "bool* is_directory = nullptr, unsigned long long* size = nullptr, "
                        "long long* modified = nullptr);")
    (path / header.name).write_text(body)
    body = replace_once(cpp.read_text(), "struct Stat {bool directory{};std::uint64_t size{};};",
                        "struct Stat {bool directory{};std::uint64_t size{};long long modified{};};")
    body = replace_once(body, "Protocol::Read64(r.bytes.data()+1)};",
                        "Protocol::Read64(r.bytes.data()+1),static_cast<long long>(Protocol::Read64(r.bytes.data()+9))};")
    body = replace_once(body, "StatPath(std::string_view guest, bool* is_directory)",
                        "StatPath(std::string_view guest, bool* is_directory, "
                        "unsigned long long* size, long long* modified)")
    body = replace_once(body, "if (is_directory) *is_directory = meta->directory;",
                        "if (is_directory) *is_directory = meta->directory;\n"
                        "    if (size) *size = meta->size;\n"
                        "    if (modified) *modified = meta->modified;")
    (path / cpp.name).write_text(body)


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def refresh_tools(port, archive_path):
    updated = archive_path.with_suffix(".new")
    with zipfile.ZipFile(archive_path) as original, zipfile.ZipFile(
            updated, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for entry in original.infolist():
            if entry.filename.startswith("source/"):
                source = port / entry.filename.removeprefix("source/")
                archive.write(source, entry.filename)
            else:
                archive.writestr(entry, original.read(entry))
    updated.replace(archive_path)


def update_stage(action, port, stage):
    native = port / "out/android-bionic"
    libs = stage / "lib/arm64-v8a"
    manifest = stage / "assets/port-fex/tlou-source.json"
    source = json.loads(manifest.read_text())
    pins = json.loads((ROOT / "bionic/port-fex/source-pins.json").read_text())["tlou"]
    if source["source"] != pins or source["cpu"] != "FEX" or source["title"] != "tlou":
        raise ValueError("Expected the pinned TLOU Android FEX port")
    revision = subprocess.check_output(["git", "-C", port, "rev-parse", "HEAD"], text=True).strip()
    if revision != (HERE.parent / "source-revision.txt").read_text().strip():
        raise ValueError("The TLOU checkout differs from the selected port revision")
    for name, apk_file in PORT_FILES.items():
        file = libs / apk_file
        if digest(file) != source["files"][name]:
            raise ValueError(f"Unexpected source-built port binary {name}")

    if action == "prepare":
        (native / "lib").mkdir(parents=True, exist_ok=True)
        # The FEX frontend and its pinned FEXCore sources did not change.
        # Rebuild the loader and renderer against the selected port revision.
        for name in ("libgow3cpu.so", "libc++_shared.so"):
            shutil.copyfile(libs / name, native / "lib" / name)
        adapt_broker(native / "saf-build")
        subprocess.run(["git", "-C", port, "apply", HERE / "tlou-android-saf.patch"], check=True)
        shutil.copyfile(HERE / "tlou_saf.h", port / "gow3_pc/src/tlou_saf.h")
    else:
        for name in ("bin/gow3-probe", "lib/libgow3gpu.so", "lib/libgow3present.so", SAF_LIBRARY):
            apk_file = PORT_FILES.get(name, Path(name).name)
            shutil.copyfile(native / name, libs / apk_file)
            source["files"][name] = digest(libs / apk_file)
        source["source"]["revision"] = revision
        source["cpuSourceRevision"] = pins["revision"]
        source["storage"] = "Bachata BSF1 SAF"
        refresh_tools(port, manifest.with_name("tlou-tools.zip"))
        manifest.write_text(json.dumps(source, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "finish"))
    parser.add_argument("port", type=Path)
    parser.add_argument("stage", type=Path)
    args = parser.parse_args()
    update_stage(args.action, args.port, args.stage)
