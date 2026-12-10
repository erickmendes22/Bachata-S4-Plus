#!/usr/bin/env python3
"""Bind the native TLOU payload to the port checkout and the compiled FEX bridge."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def git_revision(path):
    return subprocess.check_output(
        ["git", "-C", str(path), "rev-parse", "HEAD"], text=True
    ).strip()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_manifest(source, stage, llvm, pins):
    if git_revision(source) != pins["revision"]:
        raise ValueError("TLOU port checkout revision mismatch")
    if git_revision(source / ".local-deps/FEX") != pins["fexRevision"]:
        raise ValueError("FEX source revision mismatch")
    for key in ("loader", "hle", "renderer", "prepare"):
        if not (source / pins[key]).exists():
            raise ValueError(f"TLOU port source is missing: {pins[key]}")
    files = [
        "bin/gow3-probe",
        "lib/libgow3cpu.so",
        "lib/libgow3gpu.so",
        "lib/libgow3present.so",
        "lib/libc++_shared.so",
    ]
    hashes = {name: digest(stage / name) for name in files}
    symbols = subprocess.check_output(
        [str(llvm / "llvm-nm"), "-C", "--defined-only", str(stage / "lib/libgow3cpu.so")], text=True
    )
    if "FEXCore::" not in symbols or "guest_cpu_init" not in symbols:
        raise ValueError("The linked CPU library does not contain the port's FEX adapter")
    deps = subprocess.check_output(
        [str(llvm / "llvm-readelf"), "-d", str(stage / "bin/gow3-probe")], text=True
    )
    for library in ("libgow3cpu.so", "libgow3gpu.so"):
        if f"[{library}]" not in deps:
            raise ValueError(f"The actual loader does not link {library}")
    return {
        "title": "tlou",
        "cpu": "FEX",
        "source": pins,
        "files": hashes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--ndk", type=Path, required=True)
    args = parser.parse_args()
    lock = Path(__file__).with_name("source-pins.json")
    pins = json.loads(lock.read_text(encoding="utf-8"))["tlou"]
    llvm = args.ndk / "toolchains/llvm/prebuilt/linux-x86_64/bin"
    manifest = write_manifest(args.source.resolve(), args.stage.resolve(), llvm, pins)
    (args.stage / "port-fex-source.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
