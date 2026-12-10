#!/usr/bin/env python3
"""Package the port's game preparer and its Android Python as signed APK inputs."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile


def stage(port: Path, native: Path, out: Path) -> None:
    manifest_file = native / "port-fex-source.json"
    provenance = json.loads(manifest_file.read_text(encoding="utf-8"))
    source_rev = subprocess.check_output(
        ["git", "-C", str(port), "rev-parse", "HEAD"], text=True
    ).strip()
    if provenance["source"]["revision"] != source_rev or provenance["cpu"] != "FEX":
        raise ValueError("The Android frontend and linked FEX payload must use the same port revision")
    expected = {"bin/gow3-probe", "lib/libgow3cpu.so", "lib/libgow3gpu.so",
                "lib/libgow3present.so", "lib/libc++_shared.so"}
    if set(provenance["files"]) != expected:
        raise ValueError("The compiled port payload is incomplete")
    for relative, digest in provenance["files"].items():
        with (native / relative).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Compiled port payload changed: {relative}")
    python = native / "python"
    lib = out / "lib/arm64-v8a"
    assets = out / "assets/port-fex"
    lib.mkdir(parents=True, exist_ok=True)
    assets.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(native / "bin/gow3-probe", lib / "libbachata_tlou_probe.so")
    shutil.copyfile(python / "bin/python3.13", lib / "libbachata_tlou_python.so")
    shutil.copyfile(python / "lib/libpython3.13.so", lib / "libpython3.13.so")
    for name in ("libgow3cpu.so", "libgow3gpu.so", "libgow3present.so", "libc++_shared.so"):
        shutil.copyfile(native / "lib" / name, lib / name)
    shutil.copyfile(manifest_file, assets / "tlou-source.json")
    with zipfile.ZipFile(assets / "tlou-tools.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.write(python / "LICENSE-Python.txt", "licenses/LICENSE-Python.txt")
        archive.write(port / "LICENSE", "licenses/TLOU-PORT-LICENSE.txt")
        stdlib = python / "lib/python3.13"
        excluded = {"__pycache__", "site-packages", "test", "tests", "tkinter", "idlelib", "ensurepip"}
        for file in sorted(stdlib.rglob("*")):
            path = file.relative_to(stdlib)
            if file.is_file() and not file.is_symlink() and not excluded.intersection(path.parts):
                archive.write(file, str(Path("python/lib/python3.13") / path))
        for name in ("android/tlou_bionic.py", "android/device_prepare.py", "android/tlou_patches.py",
                     "tools/probe_tlou.py"):
            archive.write(port / name, "source/" + name)
        for file in sorted((port / "gow3_pc/scripts").glob("*.py")):
            archive.write(file, "source/" + str(file.relative_to(port)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    stage(args.port, args.native, args.out)
