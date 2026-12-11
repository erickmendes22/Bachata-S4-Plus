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
    resolutions = {"Resolution 1280x720": "1280x720", "Resolution 1600x900": "1600x900"}
    for patch in patches:
        if patch.get("AppElf") != "eboot.bin" or patch.get("AppVer") != "01.00":
            raise ValueError("Spider-Man R26 patch executable changed")
        lines = patch.findall("PatchList/Line")
        if not lines or any(line.get("Type") != "bytes" or not line.get("Expected") or
                            len(line.get("Expected")) != len(line.get("Value", "")) for line in lines):
            raise ValueError("Spider-Man R26 patch lost its original-byte validation")
        patch.set("RequireAllExpected", "true")
        patch.set("StrictAppVersion", "true")
        resolution = resolutions.get(patch.get("Name"))
        if resolution:
            patch.set("GuestResolution", resolution)
    ET.indent(root, space="    ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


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
