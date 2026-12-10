#!/usr/bin/env python3
"""Link the Bachata patch engine to the port's mapped game image."""
import argparse
import hashlib
from pathlib import Path
import runpy
import shutil
import sys
import xml.etree.ElementTree as ET
import zipfile

from catalog import TEST_SELF, guarded_spans, port_catalog


HERE = Path(__file__).resolve().parent
OVERLAYS = HERE.parents[2] / "bionic/source0181"
sys.path.insert(0, str(OVERLAYS))
from port_guarded_patch_groups import apply as guarded_groups


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Missing pinned source anchor {old!r}")
    return text.replace(old, new, 1)


def adapt_engine(donor, staging):
    common = staging / "src/common"
    common.mkdir(parents=True, exist_ok=True)
    for name in ("memory_patcher", "patch_repository", "patch_session", "patch_state", "patch_preset",
                 "patch_domain", "patch_domain_jni"):
        for source in (donor / "src/common").glob(f"{name}.*"):
            shutil.copyfile(source, common / source.name)
    guarded_groups(staging)
    header = common / "memory_patcher.h"
    header.write_text(replace(header.read_text(), "    bool require_all_expected{false};", """    bool require_all_expected{false};
    bool require_verified_executable{false};
    std::string guest_resolution;"""))
    source = common / "memory_patcher.cpp"
    text = source.read_text()
    for name in ("common/elf_info.h", "common/path_util.h", "core/emulator_state.h",
                 "core/file_format/psf.h", "core/memory.h"):
        text = replace(text, f'#include "{name}"\n', "")
    text = replace(text, '#include "memory_patcher.h"', '''#include <bit>
#include <string_view>
#include "common/types.h"
#include "memory_patcher.h"
std::string BachataPortAppVersion();
bool BachataPortMapped(uint64_t offset, uint64_t size);
bool BachataPortVerifiedExecutable();
bool BachataPortCanApplyResolution(std::string_view resolution);
void BachataPortSetResolution(std::string_view resolution);''')
    text = replace(text, '''    auto* param_sfo = Common::Singleton<PSF>::Instance();
    return std::string{param_sfo->GetString("APP_VER").value_or("Unknown version")};''',
                   "    return BachataPortAppVersion();")
    start = text.index("void OnGameLoaded() {")
    end = text.index("void AddPatchToQueue(", start)
    text = text[:start] + text[end:]
    start = text.index("    auto* memory = Common::Singleton<Core::MemoryManager>::Instance();")
    end = text.index("    if (!GuardedGroup::Apply(", start)
    text = text[:start] + "    const auto mapped = BachataPortMapped;\n" + text[end:]
    text = replace(text, "    return true;\n}\n\n} // namespace",
                   "    return BachataPortMapped(addr - eboot_start, len);\n}\n\n} // namespace")
    text = replace(text, '        def.require_all_expected = it->attribute("RequireAllExpected").as_bool(false);', '''        def.require_all_expected = it->attribute("RequireAllExpected").as_bool(false);
        def.require_verified_executable = it->attribute("RequireVerifiedExecutable").as_bool(false);
        def.guest_resolution = it->attribute("GuestResolution").value();''')
    text = replace(text, '            def.require_all_expected = true;', '''            def.require_all_expected = true;
            def.require_verified_executable = it->attribute("RequireVerifiedExecutable").as_bool(false);
            def.guest_resolution = it->attribute("GuestResolution").value();''')
    text = replace(text, '    if (!version_matches) return reject("app version mismatch");', '''    if (!version_matches) return reject("app version mismatch");
    if (def.require_verified_executable && !BachataPortVerifiedExecutable())
        return reject("unverified TLOU executable");
    if (!def.guest_resolution.empty() && !BachataPortCanApplyResolution(def.guest_resolution))
        return reject("select only one supported guest resolution");''')
    text = replace(text, '    LOG_INFO(Loader, "BACHATA_PATCH_GROUP_APPLIED name={} writes={} expected=verified",', '''    if (!def.guest_resolution.empty()) BachataPortSetResolution(def.guest_resolution);
    LOG_INFO(Loader, "BACHATA_PATCH_GROUP_APPLIED name={} writes={} expected=verified",''')
    source.write_text(text)
    # Keep the stock save/state schema and atomic commit. Adapt its file device only.
    source = common / "patch_state.cpp"
    text = replace(source.read_text(), '#include "common/io_file.h"', '#include <unistd.h>\n#include <cstdio>')
    start = text.index('    {\n        Common::FS::IOFile out(tmp_path')
    end = text.index('    std::filesystem::rename(tmp_path', start)
    text = text[:start] + '''    auto* out = std::fopen(tmp_path.c_str(), "wb");
    if (!out) return false;
    const bool written = std::fwrite(body.data(), 1, body.size(), out) == body.size() &&
                         std::fflush(out) == 0 && fsync(fileno(out)) == 0;
    if (std::fclose(out) != 0 || !written) {
        std::filesystem::remove(tmp_path, ec);
        return false;
    }

''' + text[end:]
    source.write_text(text)
    logging = common / "logging"
    logging.mkdir(exist_ok=True)
    (logging / "log.h").write_text('''#pragma once
#include <cstdio>
#include <format>
#include <utility>
template <class... Args>
void BachataPatchLog(std::format_string<Args...> message, Args&&... values) {
    const auto line = std::format(message, std::forward<Args>(values)...);
    std::fprintf(stderr, "%s\\n", line.c_str());
}
#define LOG_INFO(category, ...) BachataPatchLog(__VA_ARGS__)
#define LOG_WARNING(category, ...) BachataPatchLog(__VA_ARGS__)
#define LOG_ERROR(category, ...) BachataPatchLog(__VA_ARGS__)
''')


def connect_probe(port):
    target = port / "gow3_pc/src/probe.c"
    shutil.copyfile(HERE / "port_patches.h", target.with_name("port_patches.h"))
    text = replace(target.read_text(), '#include "runtime.h"', '#include "runtime.h"\n#include "port_patches.h"')
    start = text.index("/* G3PATCH2 (patches.py):")
    end = text.index("/* Restarts the game", start)
    text = text[:start] + '''struct PatchImage { Segment* segments; uint64_t count; };
static int patch_mapped(void* data, uint64_t offset, uint64_t size) {
    struct PatchImage* loaded = data;
    return mapped(loaded->segments, loaded->count, offset, size);
}

''' + text[end:]
    text = replace(text, ", *patch_file=NULL", "")
    text = replace(text, '        else if (!strcmp(argv[i], "--patches") && i+1<argc) patch_file=argv[++i];\n', "")
    text = replace(text, " [--patches file]", "")
    text = replace(text, "    if (patch_file) apply_patches(patch_file, segments, ns, relocs, nr);",
                   "    struct PatchImage patch_image = {segments, ns};\n"
                   "    bachata_apply_port_patches(image, size, app0, patch_mapped, &patch_image);")
    target.write_text(text)
    target = port / "android/bionic/build_runtime.sh"
    target.write_text(replace(target.read_text(), "-lbachata_port_saf ",
                              "-lbachata_port_saf -lbachata_patch_domain "))
    target = port / "android/bionic/verify_bionic.py"
    text = replace(target.read_text(), "'libbachata_port_saf.so', 'libgow3cpu.so'",
                   "'libbachata_port_saf.so', 'libbachata_patch_domain.so', 'libgow3cpu.so'")
    target.write_text(replace(text, "args.root/'lib/libbachata_port_saf.so']",
                             "args.root/'lib/libbachata_port_saf.so', args.root/'lib/libbachata_patch_domain.so']"))


def adapt_tools(port, staging, tools):
    profiles = runpy.run_path(str(port / "android/tlou_patches.py"))
    (staging / "tlou-01.11.xml").write_bytes(port_catalog(profiles))
    entries = []
    xml_files = {}
    known_profiles = {}
    for version, hashes, patches, names in (
        ("01.00", [profiles["BASE_SELF_SHA256"]], profiles["BASE_PATCHES"],
         ("null-component-transforms", "static-ray-hit-submesh-bounds", "frame-timeout")),
        ("01.11", sorted(profiles["SELF_SHA256_111"]), profiles["BASE_PATCHES_111"],
         ("invalid-animation-output-pointer", "frame-timeout")),
    ):
        root = ET.Element("Patch")
        for name in (*names, "job-sleep"):
            meta = ET.SubElement(root, "Metadata", Name=name, AppVer=version, AppElf="eboot.bin",
                                 isEnabled="true", RequireAllExpected="true")
            group = ET.SubElement(meta, "PatchList")
            for address, expected, replacement in guarded_spans(patches[name]):
                ET.SubElement(group, "Line", Type="bytes", Address=hex(0x400000 + address),
                              Expected=expected, Value=replacement)
        xml = f"stability-{version}.xml"
        job_sleep = root.find("./Metadata[@Name='job-sleep']")
        root.remove(job_sleep)
        jobs = ET.Element("Patch")
        jobs.append(job_sleep)
        xml_files[f"stability/jobs-{version}.xml"] = ET.tostring(jobs, encoding="utf-8")
        xml_files["stability/" + xml] = ET.tostring(root, encoding="utf-8")
        entries.extend(f'    StabilityProfile{{"{digest}", "{version}"}},\n' for digest in hashes)
        known_profiles.update(dict.fromkeys(hashes, version))
    (staging / "stability_profiles.h").write_text(
        "struct StabilityProfile { std::string_view hash, version; };\n"
        "constexpr std::array stability_profiles{\n" + "".join(entries) +
        "#ifdef BACHATA_PATCH_TEST_FIXTURE\n"
        f'    StabilityProfile{{"{hashlib.sha256(TEST_SELF).hexdigest()}", "01.11"}},\n'
        "#endif\n};\n")
    # Device preparation only links the game. Run the three official scripts in the same
    # interpreter so stopping the Android session leaves no write-capable subprocess behind.
    name = "source/android/tlou_bionic.py"
    with zipfile.ZipFile(tools) as original, zipfile.ZipFile(tools.with_suffix(".new"), "w", zipfile.ZIP_DEFLATED) as out:
        for item in original.infolist():
            if item.filename in ("source/android/tlou_patches.py", "source/tools/probe_tlou.py"):
                continue
            if item.filename.startswith("source/"):
                content = (port / item.filename.removeprefix("source/")).read_bytes()
            else:
                content = original.read(item)
            if item.filename == name:
                text = content.decode()
                start = text.index("def load_patch_module(")
                end = text.index("def prepare(", start)
                text = text[:start] + text[end:]
                start = text.index("    from_module = load_patch_module(source)\n")
                end = text.index("    return {", start)
                text = text[:start] + text[end:]
                text = replace(text, '        "patches": str(patched) if patched else None,\n'
                               '        "version_specific_patches_verified": bool(patched),\n', "")
                text = replace(text, '''        command = [sys.executable, str(scripts / name), str(game_view), "--out", str(out)]
        subprocess.run(command, check=True)''', '''        import runpy
        old_argv = sys.argv
        try:
            sys.argv = [str(scripts / name), str(game_view), "--out", str(out)]
            sys.path.insert(0, str(scripts))
            runpy.run_path(str(scripts / name), run_name="__main__")
        finally:
            sys.path.remove(str(scripts))
            sys.argv = old_argv''')
                content = text.encode()
            elif item.filename == "source/android/device_prepare.py":
                text = content.decode()
                text = replace(text, "from tlou_patches import write_selected, known_profile",
                               "\n\ndef known_profile(digest):\n    return " + repr(known_profiles) + ".get(digest)")
                text = replace(text, "def ensure(source, game, out, options=None, update=None):",
                               "def ensure(source, game, out, update=None):")
                for target in ("out", "stage"):
                    text = replace(text, f"        if options is not None:\n            write_selected(source, {target}, options)\n", "")
                start = text.index('    parser.add_argument("--options"')
                text = text[:start] + '''    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1]
    ensure(source, args.game, args.out, args.update)
'''
                content = text.encode()
            out.writestr(item, content)
        for path, content in xml_files.items():
            out.writestr(path, content)
    tools.with_suffix(".new").replace(tools)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("donor", "port", "staging", "tools"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    adapt_engine(args.donor, args.staging)
    adapt_tools(args.port, args.staging, args.tools)
    connect_probe(args.port)
