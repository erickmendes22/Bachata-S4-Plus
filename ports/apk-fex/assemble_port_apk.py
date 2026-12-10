#!/usr/bin/env python3
"""Assemble a Bachata frontend APK with the source-built TLOU FEX runtime."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "android-fex/patches"))
from catalog import merge_runtime_catalog

BASE_HASH = "35c6fad39430e54aba561877953323e03b322a589a44442931317450e0b952d8"
NATIVE_ROOT = "lib/arm64-v8a/"
GUEST_ROOT = "usr/share/bachata/guest-runtime."
EXPECTED_DEX = {"classes.dex", *(f"classes{i}.dex" for i in range(2, 16))}
PORTED_RUNTIME = "host/shadps4-arm64-fex"
OLD_NATIVE = {"libbachata_native_runtime.so", "libbachata_bionic_core.so", "libbachata_sotc_core.so"}
PORT_FILES = {
    "libbachata_tlou_probe.so": "bin/gow3-probe",
    "libgow3cpu.so": "lib/libgow3cpu.so",
    "libgow3gpu.so": "lib/libgow3gpu.so",
    "libgow3present.so": "lib/libgow3present.so",
    "libbachata_port_saf.so": "lib/libbachata_port_saf.so",
    "libc++_shared.so": "lib/libc++_shared.so",
}
EXTRA_LIBRARIES = {"libbachata_tlou_python.so", "libpython3.13.so", "libbachata_port_control.so",
                   "libbachata_patch_domain.so"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value) -> bytes:
    return (json.dumps(value, indent=2) + "\n").encode()


def runtime_assets(base, source, probe, port_catalog):
    metadata = json.loads(base.read("assets/runtime/manifest.json"))
    payload = io.BytesIO()
    identity = {
        "variant": "built",
        "revision": "tlou-port-fex-" + source["source"]["revision"][:12],
        "sha256": sha(probe),
        "label": "The Last of Us Android port + FEX",
    }
    patched = {
        PORTED_RUNTIME: probe,
        GUEST_ROOT + "json": json_bytes(identity),
        GUEST_ROOT + "txt": ("\n".join(f"{key}={value}" for key, value in identity.items()) + "\n").encode(),
    }
    # Remove emulator executables from the historical Linux runtime. Keep the
    # helpers needed by the existing Android frontend, installer and Vulkan UI.
    def outdated(name):
        return (name.startswith("host/shadps4-arm64-") and name != PORTED_RUNTIME
                or name == "host/lib020-saf.so"
                or name == "usr/share/bachata/shadps4-arm64-fex-needed.txt"
                or name in obsolete_catalog)
    with zipfile.ZipFile(io.BytesIO(base.read("assets/runtime/runtime.zip"))) as previous:
        catalog, obsolete_catalog = merge_runtime_catalog(previous, port_catalog)
        patched.update(catalog)
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as runtime:
            original_names = set(previous.namelist())
            for info in previous.infolist():
                if outdated(info.filename):
                    continue
                data = patched.get(info.filename)
                if data is not None:
                    runtime.writestr(info, data)
                else:
                    runtime.writestr(info, previous.read(info))
            for name in sorted(patched.keys() - original_names):
                runtime.writestr(name, patched[name])
    package_content = probe + b"".join(catalog[name] for name in sorted(catalog))
    metadata["runtimeVersion"] = "bachata-tlou-port-fex-" + sha(package_content)[:16]
    metadata["files"] = [entry for entry in metadata["files"] if not outdated(entry["path"])]
    entries = {entry["path"]: entry for entry in metadata["files"]}
    for name, data in patched.items():
        if name not in entries:
            entries[name] = {"path": name}
            metadata["files"].append(entries[name])
        entries[name].update(size=len(data), sha256=sha(data))
    for component in metadata["components"]:
        if component["name"] == "fex":
            component["revision"] = source["source"]["fexRevision"]
    metadata["components"].append({"name": "tlou-android-port", "revision": source["source"]["revision"]})
    return payload.getvalue(), json_bytes(metadata)


def assemble(base_path, stage, rebuilt_path, output, revision):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Expected the complete Bachata integration revision")
    with base_path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != BASE_HASH:
            raise ValueError("Expected the exact Bachata 0.2.7 Android frontend")
    source = json.loads((stage / "assets/port-fex/tlou-source.json").read_bytes())
    if source["cpu"] != "FEX" or source["title"] != "tlou" or source.get("storage") != "Bachata BSF1 SAF":
        raise ValueError("The Android stage does not contain the TLOU FEX port with Bachata folder access")
    if source.get("rendererSourceRevision") != source["source"]["revision"]:
        raise ValueError("The packaged renderer must come from the selected port revision")
    libraries = {name: (stage / NATIVE_ROOT / name).read_bytes()
                 for name in set(PORT_FILES) | EXTRA_LIBRARIES}
    for name, provenance_path in PORT_FILES.items():
        if sha(libraries[name]) != source["files"][provenance_path]:
            raise ValueError(f"Compiled source payload hash differs: {name}")
    dex = {}
    with zipfile.ZipFile(rebuilt_path) as rebuilt:
        for name in ("classes2.dex", "classes8.dex"):
            dex[name] = rebuilt.read(name)
    dex["classes16.dex"] = (stage / "dex/classes.dex").read_bytes()
    for name, markers in {
        "classes2.dex": (b"Use um driver Android direto para iniciar o port FEX.",
                         b"rememberLaunch", b"folderResult", b"getPatchSessionPath", b"getSafMount"),
        "classes8.dex": (b"Lro/cobrabm/fexdroid/TlouPortSession;",),
        "classes16.dex": (b"Lro/cobrabm/fexdroid/TlouApp0Assets;",
                          b"Lro/cobrabm/fexdroid/GameChoiceBridge;", b"BACHATA_MANAGED_PATCH_SESSION",
                          b"Lro/cobrabm/fexdroid/PortProcess;"),
    }.items():
        if not dex[name].startswith(b"dex\n") or any(marker not in dex[name] for marker in markers):
            raise ValueError(f"Port launch wiring is missing in {name}")
    replacements = {NATIVE_ROOT + name: data for name, data in libraries.items()}
    replacements.update(dex)
    for name in ("tlou-source.json", "tlou-tools.zip", "ui-translations.tsv"):
        replacements["assets/port-fex/" + name] = (stage / "assets/port-fex" / name).read_bytes()
    replacements["assets/port-fex/package.json"] = json_bytes({
        "packageRevision": revision,
        "nativePortRevision": source["source"]["revision"],
        "rendererSourceRevision": source["rendererSourceRevision"],
        "cpuSourceRevision": source["cpuSourceRevision"],
        "cpu": "FEX",
        "storage": source["storage"],
        "scope": "The Last of Us Remastered Android port",
        "libraries": {name: sha(data) for name, data in libraries.items()},
        "dex": {name: sha(data) for name, data in dex.items()},
    })
    with zipfile.ZipFile(base_path) as base:
        base_dex = {n for n in base.namelist() if re.fullmatch(r"classes[0-9]*\.dex", n)}
        if base_dex != EXPECTED_DEX:
            raise ValueError("Unexpected original multi-dex layout")
        runtime, manifest = runtime_assets(base, source, libraries["libbachata_tlou_probe.so"],
                                           (stage / "tlou-01.11.xml").read_bytes())
        replacements["assets/runtime/runtime.zip"] = runtime
        replacements["assets/runtime/manifest.json"] = manifest
        native_manifest = json.loads(base.read("assets/runtime/native-runtime.json"))
        native_manifest["fexRevision"] = source["source"]["fexRevision"]
        native_manifest["files"] = [
            {"name": name, "kind": "shared", "size": len(data), "sha256": sha(data)}
            for name, data in sorted(libraries.items())
        ]
        replacements["assets/runtime/native-runtime.json"] = json_bytes(native_manifest)
        output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as result:
            for info in base.infolist():
                name = info.filename
                if name in replacements or name in {NATIVE_ROOT + x for x in OLD_NATIVE}:
                    continue
                if name.startswith("META-INF/") and name.upper().endswith((".SF", ".RSA", ".DSA", ".EC")):
                    continue
                result.writestr(info, base.read(info))
            for name, data in sorted(replacements.items()):
                method = zipfile.ZIP_STORED if name.startswith(NATIVE_ROOT) else zipfile.ZIP_DEFLATED
                result.writestr(name, data, compress_type=method)
    with zipfile.ZipFile(output) as finished:
        if finished.testzip() is not None or len(finished.namelist()) != len(set(finished.namelist())):
            raise ValueError("Generated APK has corrupt or duplicated entries")
        if set(finished.namelist()) & {NATIVE_ROOT + x for x in OLD_NATIVE}:
            raise ValueError("A legacy emulator library remained in the APK")
        for name, data in replacements.items():
            if finished.read(name) != data:
                raise ValueError(f"Packaged port or Android metadata changed: {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("stage", type=Path)
    parser.add_argument("rebuilt", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    assemble(args.base, args.stage, args.rebuilt, args.output, args.revision)
