#!/usr/bin/env python3
"""Assemble a Bachata 0.2.7-based Bionic test APK on GitHub Actions only.

The APK is used solely as the Android frontend reference until the frontend
source migration is complete. New native core, adapter and ELF dependencies
must be compiled from the pinned GitHub source workflow.
"""
from __future__ import annotations

import argparse
import copy
import io
import hashlib
import json
import re
import zipfile
from pathlib import Path

from compact_runtime import (
    compact_runtime, runtime_identity, GLIBC_CORES, RUNTIME_ZIP, RUNTIME_MANIFEST,
)
from order102_patch_catalog import catalogue_identity
from unified_catalogs import update_catalogs
from port_driver_assets import packaged_drivers
from patch_fex_backend import RESOLVER

EXPECTED_BASE_SHA256 = "35c6fad39430e54aba561877953323e03b322a589a44442931317450e0b952d8"
BASE_RELEASE = "0.2.7"
HELPER_DEX = "classes16.dex"
BASE_DEX_NAMES = frozenset({"classes.dex", *(f"classes{n}.dex" for n in range(2, 16))})
NATIVE_DIR = "lib/arm64-v8a/"
NATIVE_MANIFEST = "assets/runtime/native-runtime.json"
OLD_CORES = {"libbachata_sotc_core.so", "libgow3cpu.so", "libgow3gpu.so",
             "libgow3present.so", "libbachata_tlou_probe.so", "libbachata_release_legacy.so"}

REQUIRED_LIBRARIES = {"libbachata_native_runtime.so", "libbachata_bionic_core.so"}
CRITICAL_PRESERVED = {
    "AndroidManifest.xml",
    "classes.dex",
    "resources.arsc",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def die(message: str) -> None:
    raise SystemExit(f"BIONIC APK ASSEMBLY FAILED: {message}")


def validate_base_dex_layout(original: zipfile.ZipFile) -> None:
    names = original.namelist()
    if HELPER_DEX in names:
        die(f"Unexpected base DEX layout; helper would overwrite {HELPER_DEX}")
    dex_names = [name for name in names if re.fullmatch(r"classes[0-9]*\.dex", name)]
    if set(dex_names) != BASE_DEX_NAMES or len(dex_names) != len(BASE_DEX_NAMES):
        die("Unexpected base DEX layout; pinned 0.2.7 requires exactly classes.dex through classes15.dex")


def write_apk_entries(original: zipfile.ZipFile, output: zipfile.ZipFile,
                      changed: dict[str, bytes]) -> None:
    for info in original.infolist():
        if info.filename in {NATIVE_DIR + name for name in OLD_CORES}:
            continue
        if info.filename in changed:
            data = changed.pop(info.filename)
        else:
            data = original.read(info.filename)
        output.writestr(copy.copy(info), data)
    for name, data in sorted(changed.items()):
        output.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED,
                        compresslevel=6)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--package-revision",
                        help="Git revision of the Android packaging workflow")
    parser.add_argument("--fex-launch-dex", type=Path,
                        help="classes2.dex with the FEX launch policy applied")
    parser.add_argument("--patched-classes8", type=Path, required=True,
                        help="Native bridge loading and current patch catalogue preparation")
    parser.add_argument("--patched-classes4", type=Path, required=True,
                        help="Patch selector installing the current verified runtime")
    parser.add_argument("--catalogue-helper-dex", type=Path, required=True,
                        help="Selection migration helper, including all inner classes")
    parser.add_argument("--tlou-source", type=Path, required=True)
    parser.add_argument("--iss-catalog", type=Path, required=True)
    parser.add_argument("--port-driver-assets", type=Path, required=True)
    args = parser.parse_args()
    if args.package_revision != args.revision or not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        die("The unified APK requires a core compiled from this same build revision")
    base_bytes_sha256 = hashlib.file_digest(args.base.open("rb"), "sha256").hexdigest()
    if base_bytes_sha256 != EXPECTED_BASE_SHA256:
        die(f"Base 0.2.7 SHA256 mismatch: {base_bytes_sha256}")

    libdir = args.stage / NATIVE_DIR
    if not libdir.is_dir():
        die(f"Missing compiled ARM64 stage: {libdir}")
    staged = {file.name: file for file in libdir.iterdir() if file.is_file()}
    missing = REQUIRED_LIBRARIES - staged.keys()
    if missing:
        die(f"Missing Bionic core or JNI bridge: {sorted(missing)}")
    for name in staged:
        if not re.fullmatch(r"lib[A-Za-z0-9_+.-]+\.so", name):
            die(f"Android PackageManager will not extract this ELF name: {name}")
    if OLD_CORES & staged.keys():
        die("The native stage contains an additional emulation core")

    # Reject the old pinned native artifact even when the JNI adapter or DEX is
    # new. That artifact does NOT include the Android managed-path bootstrap
    # or the source-controlled custom Vulkan loader integration.
    source_revision_file = args.stage / "BIONIC_SOURCE_REVISION.txt"
    if not source_revision_file.is_file():
        die("Native core artifact predates full pre-boot integration; rebuild core first")
    core_source_revision = source_revision_file.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", core_source_revision):
        die("Native core source revision metadata is invalid")
    core_binary = staged["libbachata_bionic_core.so"].read_bytes()
    core_sha = sha256(core_binary)
    if args.revision != core_source_revision:
        die(f"Native source revision mismatch: stage={core_source_revision}, "
            f"request={args.revision}")
    # This is the version the Android runtime installer checks before
    # reusing its extracted directory. The previous packaging script did
    # not update runtimeVersion, so every new APK reused the old 9ceb...
    # extracted root and old GUEST_RUNTIME_BUILD name.
    with zipfile.ZipFile(args.base) as original:
        validate_base_dex_layout(original)
        catalogue_updates, removed = update_catalogs(original, args.tlou_source, args.iss_catalog)
    runtime_version = runtime_identity(core_sha, catalogue_updates)
    parity_marker = "BACHATA_CORE_PARITY=20261123-SRT4-GPUPAGE1-CTYPE3-CE1-OWNEDCB-FIBER1-RUNTIME1-RELEASEFIOS2-SAFDIRECT2-GPUCLAMP1-BUDGET1-RCSNAP1-IFILE1-FIOSERR1"
    revision_marker = f"BACHATA_CORE_REVISION={core_source_revision}"
    for marker in (b"BIONIC_MANAGED_USER_PATH_READY", b"SDL_VULKAN_LIBRARY",
                   b"BACHATA_PATCH_GROUP_APPLIED",
                   b"Java_com_bachatas4_android_runtime_process_NativeRuntimeBridge_run",
                   parity_marker.encode("ascii"), revision_marker.encode("ascii")):
        if marker not in core_binary:
            die(f"Compiled native core is missing required current-build integration: {marker!r}")

    # Preserve the 0.2.7 frontend; replace the two reviewed integration DEX,
    # add the isolated selection helper, and install the verified catalogue.
    changed = {NATIVE_DIR + name: file.read_bytes() for name, file in staged.items()}
    port_drivers = dict(packaged_drivers(args.port_driver_assets))
    changed.update(port_drivers)
    patched_dex_files = {
        "classes4.dex": args.patched_classes4,
        "classes8.dex": args.patched_classes8,
        HELPER_DEX: args.catalogue_helper_dex,
    }
    if args.fex_launch_dex:
        patched_dex_files["classes2.dex"] = args.fex_launch_dex
    helper_descriptor = b"Lcom/bachatas4/android/patches/OrderPatchCatalog;"
    for dex_name, dex_file in patched_dex_files.items():
        patched_dex = dex_file.read_bytes()
        if not patched_dex.startswith(b"dex\n") or len(patched_dex) < 1024:
            die(f"Patched {dex_name} is invalid")
        expected_descriptor = RESOLVER.encode("ascii") if dex_name == "classes2.dex" else helper_descriptor
        if expected_descriptor not in patched_dex:
            die(f"Required frontend class missing from {dex_name}: {expected_descriptor!r}")
        if dex_name == "classes8.dex" and (
                b"bachata_bionic_core" not in patched_dex or b"bachata_sotc_core" in patched_dex):
            die("Rebuilt classes8.dex does not register the real Bionic core JNI library")
        changed[dex_name] = patched_dex
    with zipfile.ZipFile(args.base) as original:
        names = set(original.namelist())
        if not (CRITICAL_PRESERVED | {RUNTIME_ZIP, RUNTIME_MANIFEST}).issubset(names) or NATIVE_MANIFEST not in names:
            die("APK 0.2.7 missing the expected Android frontend files")
        compact_zip, compact_manifest = compact_runtime(
            original, runtime_version=runtime_version,
            core_revision=core_source_revision, core_sha256=core_sha,
            extra_updates=catalogue_updates, removed_patches=frozenset(removed), native_only=True)
        changed[RUNTIME_ZIP] = compact_zip
        changed[RUNTIME_MANIFEST] = compact_manifest
        original_manifest = json.loads(original.read(NATIVE_MANIFEST))
        if original_manifest.get("abi") != "android-bionic-arm64":
            die("Unexpected native runtime manifest ABI")
        files = original_manifest.get("files")
        if not isinstance(files, list):
            die("Invalid native runtime manifest file list")
        files = [item for item in files if item.get("name") not in OLD_CORES]
        original_manifest["files"] = files
        listed = {item["name"] for item in files}
        files.extend({"name": name, "kind": "shared"} for name in sorted(staged.keys() - listed))
        for item in files:
            filename = item.get("name")
            if filename in staged:
                item["size"] = len(changed[NATIVE_DIR + filename])
                item["sha256"] = sha256(changed[NATIVE_DIR + filename])
        if not any(entry.get("name") == "libbachata_native_runtime.so" for entry in files):
            die("Native runtime manifest lacks JNI adapter entry")
        changed[NATIVE_MANIFEST] = (
            json.dumps(original_manifest, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        changed["assets/bachata-bionic-build.json"] = (
            json.dumps({
                "baseRelease": BASE_RELEASE,
                "baseSha256": EXPECTED_BASE_SHA256,
                "revision": args.revision,
                "packageRevision": args.package_revision or args.revision,
                "backend": "generic-shadps4-fex-android-bionic",
                "guestBackendPolicy": "fex" if args.fex_launch_dex else "profile",
                "nativeCoreSha256": core_sha,
                "runtimeVersion": runtime_version,
                "runtimeExtractionIdentity": "native-core-sha256+bundled-patch-catalog-sha256",
                "nativeCoreMarker": parity_marker,
                "nativeCoreRevisionMarker": revision_marker,
                "nativeCoreSourceRevision": core_source_revision,
                "legacyFallback": False,
                "coreCount": 1,
                "titleProfiles": ["The Order: 1886", "Shadow of the Colossus",
                                  "inFAMOUS Second Son", "The Last of Us Remastered",
                                  "DRIVECLUB", "Marvel's Spider-Man", "Elden Ring"],
                "portSources": {
                    "DRIVECLUB": "4999d2611e9c12c94fc45161e8dcb0d80197026b",
                    "Elden Ring": "fdf7ffe27868fe213a95d2e1e525cc19979589dc",
                    "Marvel's Spider-Man": "b9da0f8d70de62676f33d3a26863c26f9b75e374",
                },
                "portDrivers": {name: sha256(data) for name, data in port_drivers.items()
                                if name.endswith(".zip")},
                "bundledPatchCatalog": {
                    "version": "unified-port-catalogues-v1",
                    "files": {name: catalogue_identity(data)
                              for name, data in catalogue_updates.items()},
                },
                "frontendIntegration": {
                    "catalogueHelperMinApi": 31,
                    "catalogueHelperDex": HELPER_DEX,
                    "dexSha256": {name: sha256(path.read_bytes())
                                  for name, path in patched_dex_files.items()},
                },
                "glibcFallback": None,
                "deviceTested": False,
            }, indent=2) + "\n"
        ).encode("utf-8")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(args.output, "w", allowZip64=True) as output:
            write_apk_entries(original, output, changed)

    # Re-open generated archive: detect corruption and verify complete
    # replacement without silently building a partial or stale APK.
    with zipfile.ZipFile(args.base) as original, zipfile.ZipFile(args.output) as result:
        if result.testzip() is not None:
            die("Corrupted APK zip entry")
        for name, data in port_drivers.items():
            if result.read(name) != data:
                die(f"Port driver did not survive assembly: {name}")
        names = result.namelist()
        if len(names) != len(set(names)):
            die("Duplicate ZIP entries")
        with zipfile.ZipFile(io.BytesIO(result.read(RUNTIME_ZIP))) as runtime:
            names_in_runtime = set(runtime.namelist())
            if GLIBC_CORES & names_in_runtime:
                die("An additional glibc core remained in the unified APK")
        new_runtime_manifest = json.loads(result.read(RUNTIME_MANIFEST))
        if new_runtime_manifest.get("runtimeVersion") != runtime_version:
            die("Installer runtimeVersion did not change with native core hash")
        original_runtime_version = json.loads(original.read(RUNTIME_MANIFEST)).get("runtimeVersion")
        if original_runtime_version == runtime_version:
            die("Installer may silently reuse old extracted runtime")
        with zipfile.ZipFile(io.BytesIO(result.read(RUNTIME_ZIP))) as packaged_runtime:
            guest_meta = json.loads(packaged_runtime.read("usr/share/bachata/guest-runtime.json"))
            if (guest_meta.get("revision") != "bionic-" + core_source_revision[:12] or
                    guest_meta.get("sha256") != core_sha):
                die("Guest runtime revision metadata was not refreshed")
            if f"revision=bionic-{core_source_revision[:12]}" not in (
                    packaged_runtime.read("usr/share/bachata/guest-runtime.txt").decode()):
                die("Text guest runtime marker still describes the old core")
            recorded = {x["path"]: x for x in new_runtime_manifest["files"]}
            for path in ("usr/share/bachata/guest-runtime.json",
                         "usr/share/bachata/guest-runtime.txt", *catalogue_updates):
                entry = recorded.get(path)
                data = packaged_runtime.read(path)
                if not entry or entry.get("sha256") != sha256(data) or entry.get("size") != len(data):
                    die(f"Runtime re-extraction file integrity mismatch: {path}")
                if path in catalogue_updates and data != catalogue_updates[path]:
                    die(f"Bundled performance catalogue mismatch: {path}")
        build_identity = json.loads(result.read("assets/bachata-bionic-build.json"))
        if (build_identity.get("runtimeVersion") != runtime_version or
                build_identity.get("nativeCoreSha256") != core_sha or
                build_identity.get("packageRevision") != (args.package_revision or args.revision) or
                build_identity.get("nativeCoreRevisionMarker") != revision_marker):
            die("APK build provenance and runtime installation identity disagree")
        if set(names) & {NATIVE_DIR + name for name in OLD_CORES}:
            die("An additional Android core remained in the unified APK")
        all_runtime_paths = {entry.get("path") for entry in new_runtime_manifest.get("files", [])}
        if GLIBC_CORES & all_runtime_paths or removed & all_runtime_paths:
            die("The manifest references a removed core or patch catalogue")
        for filename in CRITICAL_PRESERVED:
            if sha256(original.read(filename)) != sha256(result.read(filename)):
                die(f"Unexpected frontend change: {filename}")
        for name, file in patched_dex_files.items():
            if name in original.namelist() and result.read(name) == original.read(name):
                die(f"Required frontend integration was NOT updated: {name}")
            if result.read(name) != file.read_bytes():
                die(f"Patched {name} did not match assembled DEX")
        for name in original.namelist():
            if re.fullmatch(r"classes[0-9]*\.dex", name) and name not in patched_dex_files:
                if result.read(name) != original.read(name):
                    die(f"Unrelated frontend DEX changed: {name}")
        for filename, staged_file in staged.items():
            if sha256(result.read(NATIVE_DIR + filename)) != sha256(staged_file.read_bytes()):
                die(f"Native .so not injected correctly: {filename}")
        manifest = json.loads(result.read(NATIVE_MANIFEST))
        for item in manifest["files"]:
            n = item["name"]
            if n in staged:
                if item["sha256"] != sha256(result.read(NATIVE_DIR + n)):
                    die(f"Native runtime integrity metadata mismatch: {n}")
        if result.read(NATIVE_DIR + "libbachata_native_runtime.so") == \
           original.read(NATIVE_DIR + "libbachata_native_runtime.so"):
            die("Old native runtime was not replaced")

    print(f"BIONIC_RUNTIME_IDENTITY_VERIFIED: {runtime_version} / {revision_marker}")
    print(f"BIONIC_APK_PRE_SIGN_VALIDATED: {args.output} ({args.output.stat().st_size} bytes)")
    print("Only GitHub Actions may perform apk zipalign, signing and publication.")


if __name__ == "__main__":
    main()
