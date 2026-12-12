"""Compare the effective source trees and read local Bachata diagnostics without game assets."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from statistics import median
from zipfile import ZipFile


def compare(src, port):
    # Only the two recursive CMake globs common to all three Ports.
    # Files included by another unit or a CMake fragment need manual review.
    cmake = (port / "gpu/CMakeLists.txt").read_text()
    for target in ("VIDEO_CORE", "RECOMPILER"):
        if f"GLOB_RECURSE {target} " not in cmake:
            raise ValueError(f"Review {target} source selection in {port}")
    root = port / "gpu/shadps4"
    result = {}
    for module in ("video_core", "shader_recompiler"):
        for donor in sorted((root / module).rglob("*.cpp")):
            if donor.name == "renderdoc.cpp":
                continue
            rel = donor.relative_to(root)
            actual = src / rel
            result[str(rel)] = ("other_path_or_absent" if not actual.exists() else
                                "identical" if donor.read_bytes() == actual.read_bytes() else "different")
    if not result:
        raise ValueError(f"Missing Port tree under {root}")
    return {"counts": dict(Counter(result.values())), "paths": result}


def parse(file):
    def load(name):
        if file.is_dir():
            return (file / name).read_text(errors="replace")
        with ZipFile(file) as archive:
            member, = [item for item in archive.namelist() if Path(item).name == name]
            return archive.read(member).decode(errors="replace")

    native = re.sub(r"\x1b\[[0-9;]*m", "", load("shadps4.log"))
    app = load("application.log")
    report = json.loads(load("report.json"))
    samples = re.findall(r"fps=([\d.]+) frameTimeMs=([\d.]+)", app)
    matches = re.findall(r"image view type Cube is incompatible with image type Color2D[^\n]*"
                         r"\n(?:Skipped (\d+) duplicate messages)?", native)
    pso = defaultdict(list)
    ticks = Counter()
    for shaders, tick, us in re.findall(r"phase=create_graphics_pso event=end shaders=(\S+) "
                                        r"tick=(\d+) .*?elapsed_us=(\d+)", native):
        pso[shaders].append(int(us))
        ticks[tick] += int(us)
    times = sorted(t for group in pso.values() for t in group)
    return {
        "title": report["game"]["cusaId"],
        "core": re.findall(r"BACHATA_CORE_REVISION=(\w+)", native)[:1],
        "patches": re.findall(r"BACHATA_PATCH_GROUP_APPLIED name=(.*?) writes=(\d+) expected=verified", native),
        "cube_lines": len(matches), "cube_with_repeats": sum(1 + int(n or 0) for n in matches),
        "munmap_lines": native.count("sceKernelMunmap:"),
        "last_fps": [float(f) for f, _ in samples[-7:]],
        "largest_frame_ms": max((float(t) for _, t in samples), default=None),
        "pso_count": len(times), "pso_sum_us": sum(times),
        "pso_p95_us": times[int(.95 * len(times))] if times else None,
        "pso_heaviest_tick_us": ticks.most_common(1),
        "stage_counters": re.findall(r"BACHATA_RETAIL_PREPARATION attempts=(\d+) accepted=(\d+) rejected=(\d+)", native)[-1:],
    }, pso


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Generated Bachata root after all overlays")
    parser.add_argument("--port", type=Path, action="append", default=[])
    parser.add_argument("logs", type=Path, nargs="*")
    args = parser.parse_args()
    if args.port and not args.source:
        parser.error("--port needs --source")
    out = {"trees": {str(p): compare(args.source / "src", p) for p in args.port},
           "runs": {}, "common_shader_medians_us": []}
    previous = {}
    for file in args.logs:
        data, groups = parse(file)
        out["runs"][file.name] = data
        for name, (title, prior) in previous.items():
            common = prior.keys() & groups.keys()
            if data["title"] == title and common:
                out["common_shader_medians_us"].append({
                    "runs": [name, file.name], "shared_labels": len(common),
                    "medians": [median(median(g[key]) for key in common) for g in (prior, groups)]})
        previous[file.name] = data["title"], groups
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
