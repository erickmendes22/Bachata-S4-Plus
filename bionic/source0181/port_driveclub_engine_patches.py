"""Apply the Port's mandatory timing and red-zone repairs in the Bachata XML engine."""
from pathlib import Path
import xml.etree.ElementTree as ET


def apply(root: Path) -> None:
    recipe = Path(__file__).resolve().parents[1] / "apk/driveclub-daedalus-0128.xml"
    modules = []
    for patch in ET.parse(recipe).getroot().findall("Metadata"):
        if patch.get("Always") != "true":
            continue
        name = patch.get("Name")
        if patch.get("AppVer") != "01.28" or patch.get("AppElf") != "eboot.bin":
            raise ValueError("DRIVECLUB engine patch identity changed")
        rows = []
        for line in patch.findall("PatchList/Line"):
            address = line.get("Address")
            value = line.get("Value")
            size = len(bytes.fromhex(value))
            if line.get("Type") != "bytes" or size == 0:
                raise ValueError("DRIVECLUB engine patch needs fixed bytes")
            expected_fnv = line.get("OriginalHash")
            if expected_fnv:
                validation = (f'.expected_fnv = "{expected_fnv}", .expected_address = "{address}", '
                              f'.expected_size = "{size:#x}"')
            else:
                # The Port places these routines in unoccupied, zero-filled offsets.
                validation = f'.expected = "{"00" * size}"'
            rows.append(f'            {{.type = PatchLineType::Bytes, .address = "{address}", '
                        f'.value = "{value}", {validation}}}')
        lines = ",\n".join(rows)
        modules.append(f'''    {{
        PatchDefinition patch{{}};
        patch.name = "{name}";
        patch.app_version = "01.28";
        patch.lines = {{
{lines}
        }};
        ApplyGuardedGroup(patch, choices, true, error);
    }}''')
    if len(modules) != 2:
        raise ValueError("Expected two DRIVECLUB native repairs")
    groups = "\n".join(modules)
    definition = f'''static void ApplyDriveclubEnginePatches() {{
    if (!BachataCompat::IsDriveclub(g_game_serial) || CurrentAppVersion() != "01.28") return;
    static bool applied = false;
    if (applied) return;
    applied = true;
    const GuardedPatchChoices choices{{}};
    std::string error;
{groups}
}}

'''
    target = root / "src/common/memory_patcher.cpp"
    data = target.read_text()
    marker = "void OnGameLoaded() {"
    if data.count(marker) != 1:
        raise ValueError("Missing native patch session entry")
    data = data.replace(marker, definition + marker + "\n    ApplyDriveclubEnginePatches();")
    # The process may start a fresh session against a new executable.
    anchor = "void ResetSession() {"
    if data.count(anchor) != 1:
        raise ValueError("Missing native patch session reset")
    data = data.replace(anchor, "static bool driveclub_engine_patches_applied = false;\n\n" +
                        anchor + "\n    driveclub_engine_patches_applied = false;")
    data = data.replace("    static bool applied = false;\n    if (applied) return;\n    applied = true;",
                        "    if (driveclub_engine_patches_applied) return;\n"
                        "    driveclub_engine_patches_applied = true;")
    target.write_text(data)
