#!/usr/bin/env python3
"""Route global and per-game runtime profiles through the bundled FEX backend."""

import argparse
from pathlib import Path
import re
import sys


SETTINGS_PACKAGE = "com/bachatas4/android/runtime/settings/"
RESOLVER = "L" + SETTINGS_PACKAGE + "RuntimeProfileResolver$Companion;"
PROFILE = "L" + SETTINGS_PACKAGE + "RuntimeProfile;"
BACKEND = "L" + SETTINGS_PACKAGE + "RuntimeGuestBackend;"
RESOLVER_FILE = Path("smali_classes2", RESOLVER[1:-1] + ".smali")
METHOD = f".method public final resolveGuestBackend({PROFILE}{PROFILE}){BACKEND}"
GET_BACKEND = f"{PROFILE}->getGuestBackend(){BACKEND}"
FEX = f"{BACKEND}->FEX:{BACKEND}"
GLIBC_LAUNCHER = Path("smali_classes2/com/bachatas4/android/runtime/process/RuntimeProcessLauncher.smali")
GLIBC_LAUNCH = (".method public final launch(Lcom/bachatas4/android/runtime/process/RuntimeProcessRequest;)"
                "Lcom/bachatas4/android/runtime/process/RuntimeProcessHandle;")


def patch_resolver(smali: str) -> str:
    methods = list(re.finditer(r"^" + re.escape(METHOD) + r"\n(.*?)^\.end method$",
                              smali, flags=re.MULTILINE | re.DOTALL))
    if len(methods) != 1:
        raise ValueError("Expected one Bachata 0.2.7 guest backend resolver")
    method = methods[0]
    original = method.group(1)
    if (original.count(GET_BACKEND) != 2 or original.count(FEX) != 1 or
            f"invoke-virtual {{p2}}, {GET_BACKEND}" not in original or
            f"invoke-virtual {{p1}}, {GET_BACKEND}" not in original):
        raise ValueError("Bachata guest backend resolver no longer matches global/per-game overrides")
    body = f"    .locals 1\n\n    sget-object v0, {FEX}\n\n    return-object v0\n"
    return smali[:method.start(1)] + body + smali[method.end(1):]


def disable_glibc(smali: str) -> str:
    expression = re.compile(r"^" + re.escape(GLIBC_LAUNCH) + r"\n(.*?)^\.end method$",
                            re.MULTILINE | re.DOTALL)
    matches = list(expression.finditer(smali))
    if len(matches) != 1 or "->command(" not in matches[0][1]:
        raise ValueError("Existing glibc launcher changed")
    return expression.sub(
        lambda match: GLIBC_LAUNCH + """
    .locals 2

    new-instance v0, Ljava/lang/IllegalStateException;
    const-string v1, "Selecione um driver Vulkan Android direto para iniciar o Bachata."
    invoke-direct {v0, v1}, Ljava/lang/IllegalStateException;-><init>(Ljava/lang/String;)V
    throw v0
.end method""", smali)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    parser.add_argument("--native-only", action="store_true")
    args = parser.parse_args()
    path = args.decoded / RESOLVER_FILE
    try:
        patched = patch_resolver(path.read_text(encoding="utf-8"))
        if args.native_only:
            # Reuse the modern service request ABI already exercised by the
            # verified TLOU APK, including its SAF mount and patch session.
            sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ports/apk-fex"))
            from patch_runtime_entry import RUNTIME_REQUEST, SESSION, patch_request
            request = args.decoded / RUNTIME_REQUEST
            request_body = patch_request(request.read_text(encoding="utf-8"),
                                         (args.decoded / SESSION).read_text(encoding="utf-8"))
            glibc = args.decoded / GLIBC_LAUNCHER
            glibc.write_text(disable_glibc(glibc.read_text(encoding="utf-8")), encoding="utf-8")
            request.write_text(request_body, encoding="utf-8")
        path.write_text(patched, encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"FEX backend integration: {exc}\n")
    print("BACHATA_FEX_GUEST_BACKEND: global and per-game profiles resolve to FEX")
