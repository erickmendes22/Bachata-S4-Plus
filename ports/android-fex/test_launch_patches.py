"""Exercise the donor preparer, generated FEX patch writes, and cached launch path."""

import json
from pathlib import Path
import struct
import sys
import tempfile
from unittest.mock import patch


port = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(port / "android"))
import device_prepare
import tlou_patches as patches


def read_writes(path):
    blob = path.read_bytes()
    assert blob.startswith(b"G3PATCH2")
    base, count = struct.unpack_from("<QQ", blob, 8)
    assert base == 0
    offset = 24
    writes = {}
    for _ in range(count):
        address, length = struct.unpack_from("<QQ", blob, offset)
        offset += 16
        assert address not in writes and length > 0
        writes[address] = blob[offset:offset + length]
        offset += length
    assert offset == len(blob)
    return writes


def check_cached_launch(digest, version, crash_guard):
    effects = ("ssao", "motion_blur", "depth_of_field", "bloom", "sunlight_shadows", "subsurface")
    defaults = {"resolution": "720", "job_sleep": True, **dict.fromkeys(effects, True)}
    optional = patches.selected_options(defaults, version, digest)
    assert set(optional) == {"resolution-720", *("disable-" + key for key in effects)}
    groups = patches.base_patches_for(defaults, version) | optional
    offset = 4096
    end = max(address + len(guard) // 2 for group in groups.values() for address, guard, _ in group)
    elf = bytearray(offset + end)
    struct.pack_into("<Q", elf, 0x20, 0x40)
    struct.pack_into("<HH", elf, 0x36, 56, 1)
    struct.pack_into("<IIQQQQQQ", elf, 0x40, 1, 5, offset, 0, 0, end, end, offset)
    expected = {}
    for group in groups.values():
        for address, guard, replacement in group:
            elf[offset + address:offset + address + len(guard) // 2] = bytes.fromhex(guard)
            if replacement:
                assert address not in expected
                expected[address] = bytes.fromhex(replacement)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        game, prepared = root / "game", root / "prepared"
        game.mkdir()
        view = prepared / "tlou-view"
        view.mkdir(parents=True)
        (view / "eboot.bin").write_bytes(b"synthetic executable identity")
        (prepared / "eboot.elf").write_bytes(elf)
        (prepared / "boot-linked.bin").write_bytes(b"already linked")
        (prepared / "content.bin").touch()
        (prepared / "device-ready.json").write_text('{"fingerprint":"cached"}')
        result = prepared / "patches.bin"
        result.write_bytes(b"old patches")
        with patch.object(device_prepare, "fingerprint", return_value="cached"), \
                patch.object(patches.hashlib, "sha256") as hasher:
            hasher.return_value.hexdigest.return_value = digest
            device_prepare.ensure(port, game, prepared, defaults)
            report = json.loads((prepared / "patch-validation.json").read_text())
            assert report["validated"] and report["resolution"] == "720" and report["game_version"] == version
            assert read_writes(result) == expected
            device_prepare.ensure(port, game, prepared, {"resolution": "original"})
            actual = read_writes(result)
            stable = {address: bytes.fromhex(replacement)
                      for group in patches.base_patches_for({}, version).values()
                      for address, _, replacement in group if replacement}
            assert actual == stable
            assert any(address in actual for address, _, replacement
                       in groups[crash_guard] if replacement)
        assert (prepared / "boot-linked.bin").read_bytes() == b"already linked"
        assert (view / "eboot.bin").read_bytes() == b"synthetic executable identity"


check_cached_launch(patches.BASE_SELF_SHA256, "01.00", "null-component-transforms")
for digest in sorted(patches.SELF_SHA256_111):
    check_cached_launch(digest, "01.11", "invalid-animation-output-pointer")
