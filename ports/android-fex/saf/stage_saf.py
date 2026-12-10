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
RENDERER_LIBRARY = "lib/libgow3gpu.so"
BASE_RUNTIME_REVISION = "cf3da741c990dd2acad847b36d2fd6999ac8383c"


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
    body = replace_once(body, "    // A valid socket is not sufficient: reject an unrelated SAF tree.",
                        """    if (!GetStat(s,"sce_sys/param.sfo") && !GetStat(s,"eboot.bin")) {
        auto original=s.prefix;
        for (const char* child : {"app0", "Image0"}) {
            s.prefix=original.empty() ? child : original+"/"+child;
            if (GetStat(s,"sce_sys/param.sfo")) break;
            s.prefix=original;
        }
    }
    // A valid socket is not sufficient: reject an unrelated SAF tree.""")
    (path / cpp.name).write_text(body)
    (path / "android_saf_companion.h").write_text(
        (path / header.name).read_text().replace("namespace BachataSaf", "namespace BachataCompanionSaf")
    )
    (path / "android_saf_companion.cpp").write_text(
        body.replace('#include "android_saf_bridge.h"', '#include "android_saf_companion.h"')
        .replace("namespace BachataSaf {", "namespace BachataCompanionSaf {\nnamespace Protocol = BachataSaf::Protocol;")
        .replace(".bachata-saf-fex-", ".bachata-saf-companion-")
    )


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def seed_stage(apk, stage, revision):
    with zipfile.ZipFile(apk) as archive:
        package = json.loads(archive.read("assets/port-fex/package.json"))
        if package["packageRevision"] != revision or package["cpu"] != "FEX":
            raise ValueError("Unexpected base APK revision")
        for name, expected in package["libraries"].items():
            if Path(name).name != name:
                raise ValueError("Invalid native library name")
            relative = "lib/arm64-v8a/" + name
            data = archive.read(relative)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"Base APK native payload changed: {name}")
            dest = stage / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        for name in ("tlou-source.json", "tlou-tools.zip"):
            relative = "assets/port-fex/" + name
            dest = stage / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.read(relative))


def update_stage(action, port, stage):
    native = port / "out/android-bionic"
    libs = stage / "lib/arm64-v8a"
    manifest = stage / "assets/port-fex/tlou-source.json"
    source = json.loads(manifest.read_text())
    pins = json.loads((ROOT / "bionic/port-fex/source-pins.json").read_text())["tlou"]
    revision = subprocess.check_output(["git", "-C", port, "rev-parse", "HEAD"], text=True).strip()
    if revision != (HERE.parent / "source-revision.txt").read_text().strip():
        raise ValueError("The TLOU checkout differs from the selected port revision")
    if (source["source"] != dict(pins, revision=BASE_RUNTIME_REVISION) or
            source["cpuSourceRevision"] != pins["revision"] or
            source["cpu"] != "FEX" or source["title"] != "tlou"):
        raise ValueError("Expected the pinned TLOU Android FEX port")
    for name, apk_file in PORT_FILES.items():
        file = libs / apk_file
        if digest(file) != source["files"][name]:
            raise ValueError(f"Unexpected source-built port binary {name}")

    if action == "prepare":
        (native / "lib").mkdir(parents=True, exist_ok=True)
        for name in ("libgow3cpu.so", "libc++_shared.so"):
            shutil.copyfile(libs / name, native / "lib" / name)
        adapt_broker(native / "saf-build")
        subprocess.run(["git", "-C", port, "apply", HERE / "tlou-android-saf.patch"], check=True)
        shutil.copyfile(HERE / "tlou_saf.h", port / "gow3_pc/src/tlou_saf.h")
    else:
        if digest(native / RENDERER_LIBRARY) == source["files"][RENDERER_LIBRARY]:
            raise ValueError("The TLOU renderer was not rebuilt from the selected port revision")
        for name in ("bin/gow3-probe", RENDERER_LIBRARY, "lib/libgow3present.so", SAF_LIBRARY):
            apk_file = PORT_FILES.get(name, Path(name).name)
            shutil.copyfile(native / name, libs / apk_file)
            source["files"][name] = digest(libs / apk_file)
        source["storage"] = "Bachata BSF1 SAF"
        source["source"]["revision"] = revision
        source["rendererSourceRevision"] = revision
        manifest.write_text(json.dumps(source, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "finish", "seed"))
    parser.add_argument("source", type=Path)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--revision")
    args = parser.parse_args()
    if args.action == "seed":
        seed_stage(args.source, args.stage, args.revision)
    else:
        update_stage(args.action, args.source, args.stage)
