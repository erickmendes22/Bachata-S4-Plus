"""Register the installed Bachata drivers and the two Daedalus Adreno 8xx drivers."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import zipfile


BASE_DRIVERS = (
    ("Turnip_v26.3.0-R5.zip", "Turnip 26.3.0 R5", "26.3.0-R5"),
    ("Turnip_v25.3.0_R11.zip", "Turnip 25.3.0 R11", "25.3.0-R11"),
    ("Turnip_Gen8_V36.zip", "Turnip Gen8 V36", "Gen8-V36"),
)
PORT_DRIVERS = (
    ("Turnip_Gen8_V37.zip", "Turnip Gen8 V37 (Spider-Man Port)", "Gen8-V37",
     "d0335542ec996fe33e83dfbec0d86aed301da95d22b671a88b40a4722d115b48",
     "https://github.com/ducvd89/Bloodborne-Android/releases/download/"
     "turnip-android-gen8-26.3.0-9c7e022/Turnip_Gen8_V37.zip"),
    ("Turnip_Gen8_V39_Patched.zip", "Turnip Gen8 V39 (DRIVECLUB / Elden Ring)", "Gen8-V39",
     "bd457b30f195cf93a334b5302c221b1b5cb59c79c485935decf95d560a38c8a2",
     "https://github.com/StevenMXZ/Adreno-Tools-Drivers/releases/download/v39/"
     "Turnip_Gen8_V39_Patched.zip"),
)


def verify(path: Path, digest: str) -> bytes:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected Turnip SHA-256 for {path.name}")
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if "meta.json" not in names or not any(name.endswith(".so") for name in names):
            raise ValueError(f"Invalid Android driver ZIP {path.name}")
    return data


def patch_specs(decoded: Path) -> None:
    assets = decoded / "assets/drivers"
    base = []
    for name, label, version in BASE_DRIVERS:
        digest = (assets / (name + ".sha256")).read_text().split()[0]
        verify(assets / name, digest)
        base.append((name, label, version, digest))
    for name, _, _, digest, url in PORT_DRIVERS:
        path = assets / name
        if not path.is_file():
            staged = path.with_suffix(".download")
            subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error",
                            "--retry", "3", "--output", str(staged), url], check=True)
            verify(staged, digest)
            staged.replace(path)
        else:
            verify(path, digest)
        (assets / (name + ".sha256")).write_text(f"{digest}  {name}\n")

    spec = decoded / "smali_classes2/com/bachatas4/android/runtime/driver/BundledTurnipSpec.smali"
    data = spec.read_text()
    a = data.index(".method static constructor <clinit>()V")
    b = data.index(".end method", a)
    block = data[a:b]
    driver_class = "Lcom/bachatas4/android/runtime/driver/BundledTurnipPackage;"
    constructor = driver_class + "-><init>(" + "Ljava/lang/String;" * 7 +         "ILkotlin/jvm/internal/DefaultConstructorMarker;)V"
    for i, (name, label, version, digest) in enumerate(base, 1):
        start = block.index(f"    new-instance v{i}, {driver_class}")
        end = block.index("    sput-object ", start)
        fields = iter((f"drivers/{name}", name, label, version, version, digest))
        updated, count = re.subn(r'(?m)^(\s*const-string v\d+, )"[^"]*"',
                                 lambda m: m[1] + f'"{next(fields)}"', block[start:end])
        if count != 6:
            raise ValueError("Unexpected bundled driver installer layout")
        block = block[:start] + updated + block[end:]
    block = block.replace("    const/4 v0, 0x3\n\n    .line 60",
                          "    const/4 v0, 0x5\n\n    .line 60")
    anchor = "    invoke-static {v0}, Lkotlin/collections/CollectionsKt;->listOf"
    if block.count(anchor) != 1 or "const/4 v0, 0x5" not in block:
        raise ValueError("Bundled Turnip installer list changed")
    append = []
    for index, (name, label, version, digest, _) in enumerate(PORT_DRIVERS, 3):
        args = [f"drivers/{name}", name, label, version, version, digest]
        values = "\n".join(f'    const-string v{reg}, "{value}"'
                           for reg, value in enumerate(args, 4))
        append.append(f"""    new-instance v3, {driver_class}
{values}
    const/4 v10, 0x0
    const/16 v11, 0x40
    const/4 v12, 0x0
    invoke-direct/range {{v3 .. v12}}, {constructor}
    const/4 v4, {index:#x}
    aput-object v3, v0, v4

""")
    block = block.replace(anchor, "".join(append) + anchor)
    spec.write_text(data[:a] + block + data[b:])
    patch_auto_selection(decoded)


def patch_auto_selection(decoded: Path) -> None:
    provider_name = "Lcom/bachatas4/android/RuntimeLaunchProfileProvider;"
    profile = "Lcom/bachatas4/android/runtime/settings/RuntimeProfile;"
    resolved = "Lcom/bachatas4/android/runtime/settings/ResolvedRuntimeProfile;"
    provider = decoded / "smali_classes2/com/bachatas4/android/RuntimeLaunchProfileProvider.smali"
    text = provider.read_text()
    signature = ".method public final resolve(Ljava/lang/String;Lkotlin/coroutines/Continuation;)Ljava/lang/Object;"
    begin = text.index(signature)
    end = text.index(".end method", begin)
    block = text[begin:end]

    def replace(old: str, new: str) -> None:
        nonlocal block
        if block.count(old) != 1:
            raise ValueError(f"Runtime launch resolver anchor changed: {old[:90]!r}")
        block = block.replace(old, new)

    spill = provider_name[:-1] + "$resolve$1;->L$0:Ljava/lang/Object;"
    replace(f"    iget-object v0, v0, {spill}\n\n    check-cast v0, Ljava/lang/String;",
            f"    iget-object v5, v0, {spill}\n\n    check-cast v5, Ljava/lang/String;")
    replace("""    invoke-static {p1}, Lkotlin/coroutines/jvm/internal/SpillingKt;->nullOutSpilledVariable(Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p1

""", "")
    replace("    move-object p1, v5\n", f"    move-object p1, v5\n\n    iget-object v5, v0, {spill}\n\n    check-cast v5, Ljava/lang/String;\n")
    replace("    move-result-object p0\n\n    return-object p0\n",
            f"""    move-result-object p0

    invoke-static {{v5, p1, p2, p0}}, {provider_name}->bachataPortDriver(Ljava/lang/String;{profile}{profile}{resolved}){resolved}

    move-result-object p0

    return-object p0
""")
    by_serial = {
        "0": ("CUSA02299", "CUSA02999", "CUSA11993", "CUSA11994", "CUSA11995"),
        "1": ("CUSA00003", "CUSA00064", "CUSA00066", "CUSA00093", "CUSA00879",
              "CUSA18581", "CUSA18723", "CUSA28527", "CUSA28863"),
    }
    choices = "".join(f'''    const-string v0, "{serial}"
    invoke-virtual {{v0, p0}}, Ljava/lang/String;->equalsIgnoreCase(Ljava/lang/String;)Z
    move-result v0
    if-nez v0, :package_{index}
''' for index, titles in by_serial.items() for serial in titles)
    codes = ["turnip-" + spec[3][:16] for spec in PORT_DRIVERS]
    method = f'''

.method private static bachataPortDriver(Ljava/lang/String;{profile}{profile}{resolved}){resolved}
    .locals 13
    if-eqz p2, :global
    invoke-virtual {{p2}}, {profile}->getDriverId()Ljava/lang/String;
    move-result-object v0
    if-nez v0, :done
:global
    invoke-virtual {{p1}}, {profile}->getDriverId()Ljava/lang/String;
    move-result-object v0
    if-nez v0, :done

    sget v0, Landroid/os/Build$VERSION;->SDK_INT:I
    const/16 v1, 0x1f
    if-lt v0, v1, :done
    sget-object v1, Landroid/os/Build;->SOC_MODEL:Ljava/lang/String;
    const-string v0, "SM8750"
    invoke-virtual {{v0, v1}}, Ljava/lang/String;->equalsIgnoreCase(Ljava/lang/String;)Z
    move-result v0
    if-nez v0, :select
    const-string v0, "SM8850"
    invoke-virtual {{v0, v1}}, Ljava/lang/String;->equalsIgnoreCase(Ljava/lang/String;)Z
    move-result v0
    if-eqz v0, :done
:select
{choices}    goto :done
:package_0
    const-string v7, "{codes[0]}"
    goto :copy
:package_1
    const-string v7, "{codes[1]}"
:copy
    move-object/from16 v0, p3
    const/4 v1, 0x0
    const/4 v2, 0x0
    const/4 v3, 0x0
    const/4 v4, 0x0
    const/4 v5, 0x0
    const/4 v6, 0x0
    const/4 v8, 0x0
    const/4 v9, 0x0
    const/4 v10, 0x0
    const/16 v11, 0x3bf
    const/4 v12, 0x0
    invoke-static/range {{v0 .. v12}}, {resolved}->copy$default({resolved}ILjava/util/Map;Ljava/util/Map;Ljava/util/Map;Lcom/bachatas4/android/runtime/settings/RuntimeGuestBackend;Lcom/bachatas4/android/runtime/settings/Box64Preset;Ljava/lang/String;Ljava/util/List;Ljava/lang/String;ZILjava/lang/Object;){resolved}
    move-result-object v0
    return-object v0
:done
    move-object/from16 v0, p3
    return-object v0
.end method
'''
    provider.write_text(text[:begin] + block + text[end:] + method)


def packaged_drivers(assets: Path):
    for name, _, _, digest, _ in PORT_DRIVERS:
        yield f"assets/drivers/{name}", verify(assets / name, digest)
        yield f"assets/drivers/{name}.sha256", f"{digest}  {name}\n".encode("ascii")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("decoded", type=Path)
    patch_specs(cli.parse_args().decoded)
