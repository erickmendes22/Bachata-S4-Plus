"""Prove writes in the real Bachata loader against a stock TLOU patch and frozen IDs."""
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile


def psf():
    items = (b"TITLE_ID\0", b"CUSA00556\0", b"APP_VER\0", b"01.00\0")
    keys = 20 + 2 * 16
    table = keys + len(items[0]) + len(items[2])
    return (struct.pack("<4sIIII", b"\0PSF", 0x101, keys, table, 2)
            + struct.pack("<HHIII", 0, 0x204, len(items[1]), len(items[1]), 0)
            + struct.pack("<HHIII", len(items[0]), 0x204, len(items[3]), len(items[3]), len(items[1]))
            + items[0] + items[2] + items[1] + items[3])


with zipfile.ZipFile(sys.argv[2]) as apk:
    with zipfile.ZipFile(io.BytesIO(apk.read("assets/runtime/runtime.zip"))) as runtime:
        document = runtime.read("patches/bachata-official/TheLastOfUsRemastered.xml")
root = ET.fromstring(document)
metadata = next(group for group in root.findall("Metadata") if group.get("Name") == "Disable SSAO")
site = metadata.find("./PatchList/Line")
address = int(site.get("Address"), 16) - 0x400000
selector = dict(title=metadata.get("Title"), name=metadata.get("Name"), author=metadata.get("Author"),
                app_ver=metadata.get("AppVer"), app_elf=metadata.get("AppElf"))

library = ctypes.CDLL(str(Path(sys.argv[1]).resolve()))
mapped_callback = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64)
apply = library.bachata_apply_port_patches
apply.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_char_p, mapped_callback, ctypes.c_void_p]
apply.restype = None
image = ctypes.create_string_buffer(address + 16)
mapped = mapped_callback(lambda _, offset, length: offset == address and length == 1)
unmapped = mapped_callback(lambda *_: 0)

with tempfile.TemporaryDirectory() as directory:
    storage = Path(directory)
    app = storage / "app0"
    (app / "sce_sys").mkdir(parents=True)
    (app / "sce_sys/param.sfo").write_bytes(psf())
    repo = storage / "patches/repository/bachata-official"
    repo.mkdir(parents=True)
    (repo / "tlou.xml").write_bytes(document)
    revision = "test-cat"
    digest = hashlib.sha256(document).hexdigest()
    game = {"patch_file": "tlou.xml", "sha256": digest,
            "patches": [{"id": "ssao", "xml_selector": selector, "app_versions": ["01.00"]}]}
    (repo / "manifest-v1.json").write_text(json.dumps(dict(schema=1, repository_id="bachata-official",
                                                           revision=revision, games={"CUSA00556": game})))
    session = storage / "session.json"
    launch = dict(schema=1, repository_id="bachata-official", repository_revision=revision,
                  serial="CUSA00556", app_version="01.00", patch_file="tlou.xml", patch_sha256=digest,
                  enabled_patch_ids=["ssao"], identities=[{"id": "ssao", "xml_selector": selector}])
    os.environ.update(BACHATA_PATCH_STORAGE=directory, BACHATA_MANAGED_PATCH_SESSION=str(session))
    for payload, accepted, bounds in [(launch, True, mapped),
                                      (launch | {"enabled_patch_ids": []}, False, mapped),
                                      (launch | {"patch_sha256": "0" * 64}, False, mapped),
                                      (launch | {"app_version": "01.11"}, False, mapped),
                                      (launch, False, unmapped)]:
        session.write_text(json.dumps(payload))
        image[address] = b"\x01"
        apply(image, len(image), os.fsencode(app), bounds, None)
        assert image[address] == (b"\x00" if accepted else b"\x01"), payload

    os.environ.pop("BACHATA_MANAGED_PATCH_SESSION")
    os.environ["BACHATA_PATCH_RUNTIME"] = directory
    legacy = storage / "user/patches/bachata-official"
    legacy.mkdir(parents=True)
    metadata.set("isEnabled", "true")
    (legacy / "tlou.xml").write_bytes(ET.tostring(root))
    apply(image, len(image), os.fsencode(app), mapped, None)
    assert image[address] == b"\0"

print("Stock TLOU patch wrote guest memory only for the Bachata selection, actual version, hash and mapping")
