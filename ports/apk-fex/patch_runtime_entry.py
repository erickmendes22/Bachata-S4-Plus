#!/usr/bin/env python3
"""Connect both Bachata native launch paths to the source-built port process."""

import argparse
from pathlib import Path

PROCESS = Path("com/bachatas4/android/runtime/process")
NATIVE = Path("smali_classes8") / PROCESS / "NativeRuntimeProcessLauncher.smali"
GLIBC = Path("smali_classes2") / PROCESS / "RuntimeProcessLauncher.smali"
SESSION = Path("smali_classes8/com/bachatas4/android/service/"
               "EmulationService$runSession$executeSession$1.smali")
MAIN = Path("smali_classes2/com/bachatas4/android/MainActivity.smali")
SERVICE = Path("smali_classes2/com/bachatas4/android/service/EmulationService.smali")
RUNTIME_REQUEST = Path("smali_classes2") / PROCESS / "RuntimeProcessRequest.smali"
NATIVE_CLASS = "Lcom/bachatas4/android/runtime/process/NativeRuntimeProcessLauncher;"
REQUEST = "Lcom/bachatas4/android/runtime/process/RuntimeProcessRequest;"
HANDLE = "Lcom/bachatas4/android/runtime/process/RuntimeProcessHandle;"
NATIVE_METHOD = ".method public final start(" + REQUEST + (
    "Landroid/view/Surface;Lkotlin/coroutines/Continuation;)Ljava/lang/Object;\n"
)
GLIBC_METHOD = f".method public final launch({REQUEST}){HANDLE}\n"
FRONTEND = "Lro/cobrabm/fexdroid/TlouFrontend;"
SAF_MOUNT = "Lcom/bachatas4/android/runtime/process/SafRuntimeMount;"
MODERN_REQUEST = ("(" + "Ljava/nio/file/Path;" * 6 + "Ljava/lang/String;" * 2
                  + "Ljava/util/Map;Ljava/util/List;Ljava/nio/file/Path;" + SAF_MOUNT + ")V")


def replace_once(text: str, marker: str, replacement: str) -> str:
    if text.count(marker) != 1:
        raise ValueError(f"Unexpected Bachata frontend anchor {marker!r}")
    return text.replace(marker, replacement, 1)


def replace_method(text: str, declaration: str, marker: str, replacement: str) -> str:
    if text.count(declaration) != 1:
        raise ValueError(f"Missing pinned Bachata method: {declaration.strip()}")
    start = text.index(declaration) + len(declaration)
    end = text.index(".end method", start)
    if text[start:end].count(marker) != 1:
        raise ValueError(f"Unexpected body for {declaration.strip()}")
    return text[:start] + replacement + text[end:]


def patch_request(text: str, service_body: str) -> str:
    signature = f"{REQUEST}-><init>{MODERN_REQUEST}"
    if service_body.count(signature) != 1:
        raise ValueError("Bachata service is not passing its original patch session and SAF mount")
    if f"<init>{MODERN_REQUEST}" in text:
        return text
    fields = [(name, "Ljava/nio/file/Path;") for name in (
        "nativeLibraryDir", "runtimeRoot", "overrideRoot", "storageRoot", "portOverrideBoundary", "shadPs4Executable")]
    fields += [("socketPath", "Ljava/lang/String;"), ("patchSessionPath", "Ljava/lang/String;"),
               ("environment", "Ljava/util/Map;"), ("arguments", "Ljava/util/List;"),
               ("outputPath", "Ljava/nio/file/Path;"), ("safMount", SAF_MOUNT)]
    extra_fields = (fields[4], fields[7], fields[11])
    new_fields = "".join(f".field private final {name}:{descriptor}\n" for name, descriptor in extra_fields)
    text = replace_once(text, "# direct methods\n", new_fields + "\n# direct methods\n")
    constructor = (f"\n.method public constructor <init>{MODERN_REQUEST}\n"
                   "    .locals 1\n"
                   "    invoke-direct {p0}, Ljava/lang/Object;-><init>()V\n")
    for i, (name, descriptor) in enumerate(fields, start=1):
        constructor += f"    iput-object p{i}, p0, {REQUEST}->{name}:{descriptor}\n"
    for name, descriptor, value in (
        ("box64Mode", "Lcom/bachatas4/android/runtime/process/Box64Mode;", "APK_NATIVE"),
        ("guestBackend", "Lcom/bachatas4/android/runtime/settings/RuntimeGuestBackend;", "FEX"),
    ):
        constructor += (f"    sget-object v0, {descriptor}->{value}:{descriptor}\n"
                        f"    iput-object v0, p0, {REQUEST}->{name}:{descriptor}\n")
    text += constructor + "    return-void\n.end method\n"
    synthetic = MODERN_REQUEST[:-2] + "ILkotlin/jvm/internal/DefaultConstructorMarker;)V"
    text += f"\n.method public synthetic constructor <init>{synthetic}\n    .locals 1\n"
    for index, mask in ((7, 0x40), (8, 0x80), (12, 0x800)):
        text += (f"    and-int/lit16 v0, p13, {mask:#x}\n"
                 f"    if-eqz v0, :present_{index}\n    const/4 p{index}, 0x0\n    :present_{index}\n")
    text += f"    invoke-direct/range {{p0 .. p12}}, {signature}\n    return-void\n.end method\n"
    for name, descriptor in extra_fields[1:]:
        getter = "get" + name[0].upper() + name[1:]
        text += (f"\n.method public final {getter}(){descriptor}\n"
                 "    .locals 1\n"
                 f"    iget-object v0, p0, {REQUEST}->{name}:{descriptor}\n"
                 "    return-object v0\n.end method\n")
    return text


def patch(root: Path) -> None:
    native, glibc, session = (root / path for path in (NATIVE, GLIBC, SESSION))
    native_code = replace_method(
        native.read_text(encoding="utf-8"), NATIVE_METHOD,
        "const-class v3, Lcom/bachatas4/android/runtime/process/NativeRuntimeService;",
        "    .locals 1\n"
        f"    iget-object v0, p0, {NATIVE_CLASS}->context:Landroid/content/Context;\n"
        f"    invoke-static {{v0, p1, p2}}, Lro/cobrabm/fexdroid/TlouPortSession;->launch"
        f"(Landroid/content/Context;{REQUEST}Landroid/view/Surface;){HANDLE}\n"
        "    move-result-object v0\n"
        "    return-object v0\n",
    )
    glibc_code = replace_method(
        glibc.read_text(encoding="utf-8"), GLIBC_METHOD, "->command(",
        "    .locals 2\n"
        "    new-instance v0, Ljava/lang/IllegalStateException;\n"
        '    const-string v1, "Use um driver Android direto para iniciar o port FEX."\n'
        "    invoke-direct {v0, v1}, Ljava/lang/IllegalStateException;-><init>(Ljava/lang/String;)V\n"
        "    throw v0\n",
    )
    check = session.read_text(encoding="utf-8")
    if check.count("libbachata_native_runtime.so") != 3:
        raise ValueError("Bachata Bionic runtime path checks changed")
    main = root / MAIN
    activity = main.read_text(encoding="utf-8")
    for name, signature, callback, registers in (
        ("onCreate", "(Landroid/os/Bundle;)V", "attach(Landroid/app/Activity;)V", "p0"),
        ("onActivityResult", "(IILandroid/content/Intent;)V",
         "folderResult(Landroid/app/Activity;IILandroid/content/Intent;)V", "p0, p1, p2, p3"),
    ):
        parameters = "p0, p1" if name == "onCreate" else registers
        marker = (f"    invoke-super {{{parameters}}}, Lcom/bachatas4/android/Hilt_MainActivity;->"
                  f"{name}{signature}\n")
        activity = replace_once(activity, marker, marker + f"\n    invoke-static {{{registers}}}, {FRONTEND}->{callback}\n")
    service = root / SERVICE
    entry = ".method public onStartCommand(Landroid/content/Intent;II)I\n    .locals 12\n"
    dispatch = replace_once(service.read_text(encoding="utf-8"), entry,
                            entry + f"\n    invoke-static {{p1}}, {FRONTEND}->rememberLaunch(Landroid/content/Intent;)V\n")
    request = root / RUNTIME_REQUEST
    request_code = patch_request(request.read_text(encoding="utf-8"), check)
    native.write_text(native_code, encoding="utf-8")
    glibc.write_text(glibc_code, encoding="utf-8")
    main.write_text(activity, encoding="utf-8")
    service.write_text(dispatch, encoding="utf-8")
    request.write_text(request_code, encoding="utf-8")
    session.write_text(
        check.replace("libbachata_native_runtime.so", "libbachata_tlou_probe.so"),
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    patch(parser.parse_args().decoded)
