"""Execute final FEX veneer bytes and compare sparse lookups to the actual interval implementation."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def check_specific(src, log=None):
    here = Path(__file__).resolve().parent
    adapter = (src / "core/guest_cpu/hle_call_adapter.cpp").read_text()
    alloc = adapter[adapter.index("HleVeneerResult HleVeneerAllocator::Allocate("):]
    alloc = alloc[:alloc.index("\n}") + 2]
    data = ""
    if log:
        import re
        data = "".join(f"{a} {b}\n" for a, b in re.findall(
            r"Making range start=(\d+), end=(\d+) resident", log.read_text(errors="replace")))
        assert data
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        test = (here / "retail_synthetic.cpp.in").read_text().replace("@ALLOCATE@", alloc)
        (p / "test.cpp").write_text(test)
        subprocess.run(["c++", "-std=c++23", "-O2", "-pthread", "-I", str(src),
                        "-I", str(here), str(p / "test.cpp"), "-o", str(p / "test")], check=True)
        subprocess.run([str(p / "test")], input=data, text=True, check=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--source", type=Path, required=True)
    cli.add_argument("--log", type=Path)
    args = cli.parse_args()
    check_specific(args.source / "src", args.log)
