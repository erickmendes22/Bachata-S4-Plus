"""Check that the stock Android selector can find the verified port patches in the actual APK."""
import hashlib
import io
import json
import sys
import xml.etree.ElementTree as ET
import zipfile

from catalog import AUTHOR, TITLES


with zipfile.ZipFile(sys.argv[1]) as apk:
    manifest = json.loads(apk.read("assets/runtime/manifest.json"))
    files = {entry["path"]: entry for entry in manifest["files"]}
    with zipfile.ZipFile(io.BytesIO(apk.read("assets/runtime/runtime.zip"))) as runtime:
        names = runtime.namelist()
        assert len(names) == len(set(names))
        for prefix in ("patches/bachata-official/", "user/patches/bachata-official/"):
            index = json.loads(runtime.read(prefix + "files.json"))
            matches = {title: [] for title in TITLES}
            for file in names:
                if not file.startswith(prefix) or not file.endswith(".xml"):
                    continue
                root = ET.fromstring(runtime.read(file))
                for declared in root.findall("TitleID/ID"):
                    if declared.text in matches:
                        matches[declared.text].append(file)
            for title, found in matches.items():
                assert len(found) == 1, (title, found)
                file = found[0]
                assert index[file.removeprefix(prefix)] == [title]
                data = runtime.read(file)
                assert files[file]["size"] == len(data)
                assert files[file]["sha256"] == hashlib.sha256(data).hexdigest()
                root = ET.fromstring(data)
                supported = [p for p in root.findall("Metadata") if p.get("Author") == AUTHOR]
                assert len(supported) == 15 and all(p.get("AppVer") == "01.11" for p in supported), title
                assert not any(p.get("Name") == "Remove 2-second frame time assert"
                               and p.get("AppVer") in ("01.00", "01.11")
                               for p in root.findall("Metadata")), title
                assert all(p.get("RequireAllExpected") == p.get("RequireVerifiedExecutable") == "true"
                           and p.get("isEnabled") == "false" for p in supported), title
                assert {p.get("GuestResolution") for p in supported} == {"1280x720", "960x540", "640x360", None}

print("Stock patch selectors see a single verified 01.11 catalogue per TLOU serial in the actual APK")
