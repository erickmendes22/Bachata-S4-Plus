"""Prevent stale duplicated revisions before downloading APK build artifacts."""
import json
import tempfile
from pathlib import Path
from core_pins import read_pins, require_revision

def reject(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("Invalid core artifact identity accepted")

def test():
    p = read_pins()
    raw = b"ELF fixture\x00BACHATA_CORE_REVISION=" + p["sotc_revision"].encode() + b"\x00"
    require_revision(raw, p["sotc_revision"], "SotC")
    reject(lambda: require_revision(raw, p["revision"], "SotC"))
    reject(lambda: require_revision(b"ELF fixture", p["sotc_revision"], "SotC"))
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)/"reuse.json"
        for change in ({"sotc_revision": p["revision"]}, {"sotc_run": p["run"]},
                       {"sotc_revision": "stale"}, {"run": True}, {"sotc_run": -1}):
            path.write_text(json.dumps({**p, **change}), encoding="utf-8")
            reject(lambda: read_pins(path))
    print("BACHATA_HISTORICAL_CORE_PINS_PASS", p["revision"], p["sotc_revision"])

if __name__ == "__main__":
    test()
