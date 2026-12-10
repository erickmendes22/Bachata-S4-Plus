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

from catalog import TEST_SELF


def psf(title="CUSA00556", version="01.00"):
    items = (b"TITLE_ID\0", title.encode() + b"\0", b"APP_VER\0", version.encode() + b"\0")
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


catalog = ET.parse(sys.argv[3]).getroot()
ET.SubElement(ET.SubElement(catalog, "TitleID"), "ID").text = "CUSA00552"
groups = catalog.findall("Metadata")
assert len(groups) == 15 and all(m.get("AppVer") == "01.11" for m in groups)
resolutions = [m for m in groups if m.get("GuestResolution")]


def writes(group):
    for line in group.findall("./PatchList/Line"):
        yield (int(line.get("Address"), 16) - 0x400000,
               bytes.fromhex(line.get("Expected")), bytes.fromhex(line.get("Value")))


builtins = []
with zipfile.ZipFile(sys.argv[4]) as tools:
    for name in ("stability-01.11.xml", "jobs-01.11.xml"):
        data = tools.read("stability/" + name)
        builtins.append((name, data, ET.fromstring(data).findall("Metadata")))
builtin_groups = [group for _, _, patches in builtins for group in patches]
image = ctypes.create_string_buffer(max(offset + len(expected) for group in groups + builtin_groups
                                        for offset, expected, _ in writes(group)))
mapped = mapped_callback(lambda _, offset, length: offset + length <= len(image))
libc = ctypes.CDLL(None)
libc.getenv.argtypes = [ctypes.c_char_p]
libc.getenv.restype = ctypes.c_char_p

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    (root / "sce_sys").mkdir()
    (root / "sce_sys/param.sfo").write_bytes(psf("CUSA00552", "01.11"))
    executable = root / "eboot.bin"
    executable.write_bytes(TEST_SELF)
    legacy = root / "user/patches/bachata-official"
    legacy.mkdir(parents=True)
    xml = legacy / "TheLastOfUsRemastered_CUSA00552.xml"
    os.environ["BACHATA_PATCH_RUNTIME"] = directory

    def start(selected, corrupt=None):
        for group in groups:
            group.set("isEnabled", str(group in selected).lower())
            for offset, before, _ in writes(group):
                image[offset:offset + len(before)] = before
        for group in builtin_groups:
            for offset, before, _ in writes(group):
                image[offset:offset + len(before)] = before
        if corrupt is not None:
            image[corrupt] = bytes([image[corrupt][0] ^ 0x01])
        xml.write_bytes(ET.tostring(catalog))
        for key in ("GOW3_MOVIE_SIZE", "TLOU_EXPECT_SCENE_SIZE"):
            os.putenv(key, "1920x1080")
        os.unsetenv("TLOU_MOVIE_NV12_LAYOUT")
        apply(image, len(image), os.fsencode(root), mapped, None)

    for group in groups:
        start([group])
        for offset, _, after in writes(group):
            assert image[offset:offset + len(after)] == after, group.get("Name")
        requested = group.get("GuestResolution", "1920x1080").encode()
        assert libc.getenv(b"TLOU_EXPECT_SCENE_SIZE") == requested, group.get("Name")
        assert libc.getenv(b"GOW3_MOVIE_SIZE") == requested, group.get("Name")
        assert libc.getenv(b"TLOU_MOVIE_NV12_LAYOUT") == (b"1" if group in resolutions else None)

    selected = [resolutions[0], *[group for group in groups if group not in resolutions]]
    start(selected)
    for group in selected:
        for offset, _, after in writes(group):
            assert image[offset:offset + len(after)] == after, group.get("Name")

    start(resolutions)
    assert libc.getenv(b"TLOU_EXPECT_SCENE_SIZE") == b"1280x720"
    for offset, _, after in writes(resolutions[0]):
        assert image[offset:offset + len(after)] == after

    group = resolutions[0]
    last_offset, _, _ = list(writes(group))[-1]
    start([group], corrupt=last_offset)
    for offset, before, _ in list(writes(group))[:-1]:
        assert image[offset:offset + len(before)] == before
    assert libc.getenv(b"TLOU_EXPECT_SCENE_SIZE") == b"1920x1080"

    executable.write_bytes(b"unverified alternate SELF")
    start([group])
    for offset, before, _ in writes(group):
        assert image[offset:offset + len(before)] == before

    builtin_path = root / "stability"
    builtin_path.mkdir()
    for name, data, _ in builtins:
        (builtin_path / name).write_bytes(data)
    os.environ["BACHATA_PORT_STABILITY"] = str(builtin_path)
    for verified, job_sleep in ((True, False), (True, True), (False, True)):
        os.environ["BACHATA_PORT_JOB_SLEEP"] = "1" if job_sleep else "0"
        executable.write_bytes(TEST_SELF if verified else b"unverified alternate SELF")
        start([])
        for builtin in builtin_groups:
            expected_write = verified and (builtin.get("Name") != "job-sleep" or job_sleep)
            for offset, before, after in writes(builtin):
                assert image[offset:offset + len(before)] == (after if expected_write else before)

print("All 15 Bachata TLOU 01.11 XML choices applied in memory, including all resolution and movie modes")
