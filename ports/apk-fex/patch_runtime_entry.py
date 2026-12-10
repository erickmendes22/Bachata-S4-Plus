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
VIEW_MODEL = Path("smali_classes2/com/bachatas4/android/feature/session/SessionViewModel.smali")
NATIVE_CLASS = "Lcom/bachatas4/android/runtime/process/NativeRuntimeProcessLauncher;"
REQUEST = "Lcom/bachatas4/android/runtime/process/RuntimeProcessRequest;"
HANDLE = "Lcom/bachatas4/android/runtime/process/RuntimeProcessHandle;"
NATIVE_METHOD = ".method public final start(" + REQUEST + (
    "Landroid/view/Surface;Lkotlin/coroutines/Continuation;)Ljava/lang/Object;\n"
)
GLIBC_METHOD = f".method public final launch({REQUEST}){HANDLE}\n"
FRONTEND = "Lro/cobrabm/fexdroid/TlouFrontend;"
VIEW_MODEL_CLASS = "Lcom/bachatas4/android/feature/session/SessionViewModel;"
LAUNCH = ".method public final launch(Ljava/lang/String;)V\n"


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
    view_model = root / VIEW_MODEL
    launch = replace_once(view_model.read_text(encoding="utf-8"), LAUNCH,
                          LAUNCH + "    .locals 1\n\n"
                          "    invoke-static {p0, p1}, Lro/cobrabm/fexdroid/TlouLaunchOptions;->confirm"
                          f"({VIEW_MODEL_CLASS}Ljava/lang/String;)Z\n"
                          "    move-result v0\n"
                          "    if-nez v0, :done\n"
                          f"    invoke-virtual {{p0, p1}}, {VIEW_MODEL_CLASS}->launchWithPortOptions(Ljava/lang/String;)V\n"
                          "    :done\n"
                          "    return-void\n"
                          ".end method\n\n.method public final launchWithPortOptions(Ljava/lang/String;)V\n")
    native.write_text(native_code, encoding="utf-8")
    glibc.write_text(glibc_code, encoding="utf-8")
    main.write_text(activity, encoding="utf-8")
    service.write_text(dispatch, encoding="utf-8")
    view_model.write_text(launch, encoding="utf-8")
    session.write_text(
        check.replace("libbachata_native_runtime.so", "libbachata_tlou_probe.so"),
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    patch(parser.parse_args().decoded)
