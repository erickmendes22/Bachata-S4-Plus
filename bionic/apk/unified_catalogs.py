"""Compile the selected ports' patch recipes into the native Bachata catalogue."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys
import xml.etree.ElementTree as ET
import zipfile

from order102_patch_catalog import runtime_updates as order_updates

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ports/android-fex/patches"))
from catalog import merge_runtime_catalog, port_catalog

ISS_IDS = ("CUSA00004", "CUSA00223", "CUSA00263")
SPIDER_MAN_FILE = "MarvelsSpiderMan_CUSA02999_0100.xml"
ELDEN_RING_FILE = "EldenRing.xml"
DRIVECLUB_FILE = "Driveclub_025_a04ac4.xml"
ELDEN_RING_SHA256 = "1c47e284f20b449ecccf46f00f2dbf8501f922d802a72aa2768a92fa036a94ae"


def selector(patch):
    return tuple(patch.get(key) for key in ("Title", "Name", "Author", "AppVer", "AppElf"))


def guard_spider_man_patches(xml):
    """Apply the existing R26 byte recipes atomically through the core patcher."""
    root = ET.fromstring(xml)
    if {node.text for node in root.findall("TitleID/ID")} != {"CUSA02299", "CUSA02999"}:
        raise ValueError("Spider-Man R26 patch identities changed")
    patches = root.findall("Metadata")
    if len(patches) != 7:
        raise ValueError("Expected the seven verified Spider-Man R26 patches")
    source = Path(__file__).with_name("spider-man-daedalus-0100.json")
    recipes = json.loads(source.read_text())
    port_names = {
        "720": "Resolution 1280x720",
        "900": "Resolution 1600x900",
        "shadows": "Disable Sun Shadows",
        "ssao": "Disable SSAO",
        "traffic": "Vehicle Density 50%",
        "pedestrians": "Pedestrian Generation 50%",
        "fps60": "60 FPS",
    }
    by_name = {patch.get("Name"): patch for patch in patches}
    if set(by_name) != set(port_names.values()) or len(recipes["patches"]) != len(port_names):
        raise ValueError("Spider-Man Daedalus profile does not match Bachata patch identities")
    for recipe in recipes["patches"]:
        patch = by_name[port_names[recipe["id"]]]
        if patch.get("AppElf") != "eboot.bin" or patch.get("AppVer") != "01.00":
            raise ValueError("Spider-Man patch executable changed")
        patch.set("RequireAllExpected", "true")
        patch.set("StrictAppVersion", "true")
        if recipe.get("note"):
            patch.set("Note", recipe["note"])
        if recipe["id"] in {"720", "900"}:
            patch.set("GuestResolution", "1280x720" if recipe["id"] == "720" else "1600x900")
            patch.set("isEnabled", "true" if recipe["id"] == "720" else "false")
        lines = patch.find("PatchList")
        lines.clear()
        for window in recipe["writes"]:
            start = int(window["address"], 16)
            size = window["length"]
            digest = window["sha256"]
            if size <= 0 or size > 4096 or len(bytes.fromhex(digest)) != 32:
                raise ValueError("Invalid Spider-Man expected region")
            for edit in window["edits"] or [{"offset": 0, "bytes": ""}]:
                offset = edit["offset"]
                value = edit["bytes"]
                if offset < 0 or offset + len(bytes.fromhex(value)) > size:
                    raise ValueError("Spider-Man edit exceeds the verified original region")
                ET.SubElement(lines, "Line", Type="bytes", Address=hex(start + offset), Value=value,
                              ExpectedRegionAddress=hex(start), ExpectedRegionSize=hex(size),
                              ExpectedRegionSha256=digest)
    ET.indent(root, space="    ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def elden_ring_patches(xml):
    """Use the Port's 576p, 648p, 720p and 60 FPS recipes through Bachata XML."""
    root = ET.fromstring(xml)
    base = root.find("TitleID")
    if {node.text for node in base.findall("ID")} != {"CUSA18723", "CUSA28863", "CUSA28527"}:
        raise ValueError("Elden Ring patch identities changed")
    ET.SubElement(base, "ID").text = "CUSA18581"
    by_name = {patch.get("Name"): patch for patch in root.findall("Metadata")}
    original = by_name["Resolution Patch (1280x720)"]
    for width, height in [(1280, 720), (1152, 648), (1024, 576)]:
        patch = original if width == 1280 else deepcopy(original)
        patch.set("Name", f"Resolution Patch ({width}x{height})")
        patch.set("Note", f"Sets the internal resolution to {width}×{height}.")
        patch.set("GuestResolution", f"{width}x{height}")
        patch.set("isEnabled", "true" if width == 1280 else "false")
        lines = patch.find("PatchList")
        lines.clear()
        for address, value in [("0x04258d4c", width.to_bytes(4, "little").hex()),
                               ("0x04258d50", height.to_bytes(4, "little").hex()),
                               ("0x02014667", "eb14")]:
            ET.SubElement(lines, "Line", Type="bytes", Address=address, Value=value)
        if patch is not original:
            root.append(patch)
    # Daedalus 01.00 recipes. The first four match the recorded performance profile.
    effects = [
        ("Disable depth of field", "Desativar profundidade de campo", True, [
            ("0x01d05635", "410f95443758", "41c644375800"),
        ]),
        ("Disable ToneMap bloom", "Desativar bloom", True, [
            ("0x02e84fb6", "0f848c180000", "e98d18000090"),
        ]),
        ("Disable screen-space ambient occlusion", "Desativar oclusão de ambiente (SSAO)", True, [
            ("0x01d05483", "803a000f9547fa", "c647fa000f1f00"),
        ]),
        ("Disable decals", "Desativar decalques", True, [
            ("0x01d05f39", "803c08000f9507", "c607000f1f4000"),
        ]),
        ("Directional shadows: one cascade", "Usar uma cascata de sombras", False, [
            ("0x02d9038b", "c783247c000004000000", "c783247c000001000000"),
        ]),
        ("Disable dynamic mesh shadows", "Desativar sombras de malhas dinâmicas", False, [
            ("0x02e04eb8", "7425", "6690"),
        ]),
        ("Use coarsest available mesh LOD", "Usar o nível mínimo de detalhe das malhas", False, [
            ("0x02d04fe7", "7717ffc9", "6690ffc9"),
            ("0x02d4c90d", "7717ffc9", "6690ffc9"),
            ("0x02d1afbc", "7711ffc9", "6690ffc9"),
        ]),
        ("Limit grass instances to 2048", "Limitar a vegetação a 2048 instâncias", False, [
            ("0x01f04054", "e8979b1601", "b800080000"),
        ]),
    ]
    for name, note, active, writes in effects:
        patch = ET.SubElement(root, "Metadata", Title="Elden Ring", Name=name, Note=note,
                              Author="Daedalus", PatchVer="1.0", AppVer="01.00",
                              AppElf="eboot.bin", isEnabled=str(active).lower())
        lines = ET.SubElement(patch, "PatchList")
        for address, expected, value in writes:
            ET.SubElement(lines, "Line", Type="bytes", Address=address,
                          Expected=expected, Value=value)
    for patch in root.findall("Metadata"):
        patch.set("RequireAllExpected", "true")
        patch.set("StrictAppVersion", "true")
        patch.set("ExecutableSha256", ELDEN_RING_SHA256)
    ET.indent(root, space="    ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def driveclub_patches():
    source = Path(__file__).with_name("driveclub-daedalus-0128.xml")
    root = ET.parse(source).getroot()
    for patch in root.findall("Metadata"):
        if patch.get("AppVer") != "01.28" or patch.get("AppElf") != "eboot.bin":
            raise ValueError("DRIVECLUB Port patch version changed")
        if patch.get("Always") == "true":
            root.remove(patch)
            continue
        patch.set("StrictAppVersion", "true")
        lines = patch.findall("PatchList/Line")
        if lines and all(line.get("OriginalHash") for line in lines):
            patch.set("RequireAllExpected", "true")
            for line in lines:
                line.set("ExpectedRegionFnv64", line.attrib.pop("OriginalHash"))
                line.set("ExpectedRegionAddress", line.attrib["Address"])
                line.set("ExpectedRegionSize", hex(len(bytes.fromhex(line.attrib["Value"]))))
    ET.indent(root, space="    ")
    return (ET.tostring(root, encoding="utf-8", xml_declaration=True),
            [node.text for node in root.findall("TitleID/ID")])


def update_catalogs(apk, tlou_source: Path, iss_catalog: Path):
    tlou = port_catalog(runpy.run_path(str(tlou_source / "android/tlou_patches.py")))
    iss = ET.parse(iss_catalog).getroot()
    if {node.text for node in iss.findall("TitleID/ID")} != set(ISS_IDS):
        raise ValueError("ISS donor title IDs differ from the checked app profile")
    updates = order_updates(apk)
    with zipfile.ZipFile(io.BytesIO(apk.read("assets/runtime/runtime.zip"))) as runtime:
        tlou_updates, removed = merge_runtime_catalog(runtime, tlou)
        updates.update(tlou_updates)
        for directory in ("patches/bachata-official/", "user/patches/bachata-official/"):
            spider_man = directory + SPIDER_MAN_FILE
            updates[spider_man] = guard_spider_man_patches(runtime.read(spider_man))
            index_path = directory + "files.json"
            index = json.loads(updates[index_path])
            driveclub, driveclub_titles = driveclub_patches()
            updates[directory + DRIVECLUB_FILE] = driveclub
            index[DRIVECLUB_FILE] = driveclub_titles
            elden_ring = directory + ELDEN_RING_FILE
            updates[elden_ring] = elden_ring_patches(runtime.read(elden_ring))
            if "CUSA18581" not in index[ELDEN_RING_FILE]:
                index[ELDEN_RING_FILE].append("CUSA18581")
            file = "InfamousSecondSon.xml"
            root = ET.fromstring(runtime.read(directory + file))
            titles = root.find("TitleID")
            if titles is None or root.tag != "Patch":
                raise ValueError("Missing baseline ISS catalogue")
            for title in ISS_IDS:
                if title not in index[file]:
                    index[file].append(title)
                    ET.SubElement(titles, "ID").text = title
            existing = {selector(patch) for patch in root.findall("Metadata")}
            for recipe in iss.findall("Metadata"):
                if recipe.get("AppVer") != "01.00" or recipe.get("AppElf") != "eboot.bin":
                    raise ValueError("Unexpected ISS donor patch version")
                if selector(recipe) in existing:
                    continue
                patch = deepcopy(recipe)
                patch.set("isEnabled", "false")
                patch.set("StrictAppVersion", "true")
                root.append(patch)
            ET.indent(root, space="    ")
            updates[directory + file] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            updates[index_path] = (json.dumps(index, indent=2) + "\n").encode("utf-8")
    return updates, removed
