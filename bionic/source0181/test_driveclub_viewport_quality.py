"""Compare the effective DriveClub RPK editor with the Android Port's contracts."""
import argparse
from pathlib import Path
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from test_pending_poll import function


OPTIONS = ("distant_casters", "mirror_lod", "distant_filter", "local_spots")

BASE = b"""<ViewportQuality>
<!-- reserve spaces for newly inherited settings and overrides -->
<Configuration name='default'>
  <SolQualityTag name='static_objects'><Settings shadowCullThreshold='0.02' lodBias='-2.0'/></SolQualityTag>
  <SolQualityTag name='ground'><Settings lodBias='+1.000e+0'/></SolQualityTag>
  <SolQualityTag name='transient'><Settings lodBias='.25'/></SolQualityTag>
  <ShadowSplit split='0' numLookups='32'/><ShadowSplit split='1' numLookups='8'/>
  <ShadowSplit split='2'/><ShadowSplit split='3' numLookups='16.00'/>
  <Lighting maxShadowCastingSpots='8'/>
</Configuration>
<Configuration name='OnePlayer2D' parent='default'>
  <SolQualityTag name='static_objects'><Settings shadowCullThreshold='.080'/></SolQualityTag>
  <Lighting maxShadowCastingSpots='9'/>
</Configuration>
<Configuration name='RearView' parent='default'>
  <SolQualityTag name='static_objects'><Settings lodBias='-2.0'/></SolQualityTag>
  <SolQualityTag name='viewed_vehicle'><Settings lodBias='-3.0'/></SolQualityTag>
</Configuration>
<Configuration name='RearViewTunnel' parent='RearView'/>
<Configuration name='PhotoMode'><Lighting maxShadowCastingSpots='12'/></Configuration>
</ViewportQuality>""".replace(b"<!-- reserve", b" " * 512 + b"<!-- reserve")
PROLOG = b"\xef\xbb\xbf<?xml version='1.0'?>\r\n<!-- <ViewportQuality> is documentation -->"
TAIL = b"\0\xffEND"
DECOY = b"<ViewportQuality><Configuration name='default'><Lighting maxShadowCastingSpots='99'/></Configuration></ViewportQuality>"


def rpk(xml, name=b"other.xml", declared_adjust=0):
    payload = PROLOG + xml + TAIL
    uid, other = (39 << 48) + 7, (39 << 48) + 9
    def record(id_, doc):
        return b"EVOSLITL" + struct.pack("<QII", id_, 1, len(doc)) + doc
    header = b"EVOSLITL" + struct.pack("<I", 18) + b"Resource PacK file"
    decoy_offset = len(header) + 8
    decoy = record(other, DECOY)
    target_offset = decoy_offset + len(decoy)
    target = record(uid, payload)
    toc = target_offset + len(target)
    target_name = b"data/viewportquality.xml\0"
    names = target_name + name + b"\0"
    table = b"EVOSLITL" + struct.pack(
        "<Q9IQ", 1 << 48, 0x40002, 0x11111111, 2, 0, 0, len(names), 0, 0, 0, uid)
    table += names
    table += struct.pack("<QIIHHIH", uid, len(target) + declared_adjust, target_offset, 0, 1, 0, 0)
    table += struct.pack("<QIIHHIH", other, len(decoy), decoy_offset, 0, 1, len(target_name), 0)
    return header + struct.pack("<II", len(table), toc) + decoy + target + table


CPP = r'''
#include <cassert>
#include <fstream>
#include <iostream>
#include <iterator>
#include <mutex>
#include <string>
#include <vector>
#include "core/file_sys/driveclub_viewport_quality.h"
#define LOG_INFO(...)
namespace Core::FileSys {
class MntPoints {
public:
    std::shared_ptr<const std::vector<u8>> base;
    std::shared_ptr<const std::vector<u8>> driveclub_quality_pack;
    u8 driveclub_quality_mask{};
    u64 driveclub_mount_generation{};
    std::mutex m_mutex;
    bool ApplyDriveclubQualityPatch(std::string_view name, std::string& error);
    bool loose{true};
    std::unique_ptr<IFile> OpenDriveclubPack(std::string_view path) {
        assert(!loose && DriveclubArchive::IsGlobalPackPath(path));
        return std::make_unique<DriveclubArchive::Entry>(base);
    }
    std::unique_ptr<IFile> Open(std::string_view path) {
        if (!loose && !driveclub_quality_pack) return {};
        assert(DriveclubArchive::IsGlobalPackPath(path));
        return std::make_unique<DriveclubArchive::Entry>(
            driveclub_quality_pack ? driveclub_quality_pack : base);
    }
};
@MOUNT@
}
int main(int argc, char** argv) {
    assert(argc == 3);
    using namespace Core::FileSys;
    using namespace Core::FileSys::DriveclubArchive;
    assert(IsGlobalPackPath("/app0/global.rpk"));
    assert(IsGlobalPackPath("/hostapp/Global.RPK"));
    assert(!IsGlobalPackPath("/savedata/global.rpk"));
    assert(!IsGlobalPackPath("/app0/models/global.rpk"));
    std::ifstream file(argv[1], std::ios::binary);
    std::vector<u8> original(std::istreambuf_iterator<char>{file}, {});
    MntPoints mount;
    mount.base = std::make_shared<const std::vector<u8>>(original);
    auto before = mount.Open("/app0/global.rpk");
    const std::string_view names[]{"distant_casters", "mirror_lod", "distant_filter", "local_spots"};
    const unsigned mask = std::stoi(argv[2]);
    mount.loose = (mask & 1) != 0;
    std::string error;
    for (unsigned bit = 0; bit < 4; ++bit) {
        if (!(mask & (1 << bit))) continue;
        if (!mount.ApplyDriveclubQualityPatch(names[bit], error)) {
            assert(!error.empty());
            continue;
        }
        const auto edited = mount.driveclub_quality_pack;
        assert(mount.ApplyDriveclubQualityPatch(names[bit], error)); // duplicate must be idempotent
        assert(mount.driveclub_quality_pack == edited);
    }
    std::vector<u8> unchanged(before->Size());
    assert(ReadExactly(*before, unchanged) && unchanged == original);
    assert(!mount.ApplyDriveclubQualityPatch("personal_path", error));
    auto after = mount.Open("/hostapp/GLOBAL.RPK");
    if (!mount.loose && !mount.driveclub_quality_mask) {
        assert(!after); // Rejected patches cannot publish a loose override.
        after = mount.OpenDriveclubPack("/app0/global.rpk");
    }
    assert(after);
    std::vector<u8> changed(after->Size());
    assert(ReadExactly(*after, changed) && changed.size() == original.size());
    std::cout << unsigned(mount.driveclub_quality_mask) << '\n';
    std::cout.write(reinterpret_cast<const char*>(changed.data()), changed.size());
}
'''

JAVA = '''
class Reference {
    public static void main(String[] args) throws Exception {
        byte[] pack = java.nio.file.Files.readAllBytes(java.nio.file.Path.of(args[0]));
        int applied = 0;
        try {
            applied = RpkViewportResource.apply(pack, Integer.parseInt(args[1]), ignored -> {});
        } catch (java.io.IOException ignored) {}
        System.out.println(applied);
        System.out.write(pack);
    }
}
class ArchiveQuality {
    static final int DISTANT_CASTERS=1, MIRROR_LOD=2, DISTANT_FILTER=4, LOCAL_SPOTS=8;
}
'''


def reference_source(port: Path) -> str:
    package = port / "android/src/main/java/org/driveclub/port"
    sources = [(package / name).read_text() for name in
               ("ArchiveQualityEditor.java", "RpkViewportResource.java")]
    imports = sorted({line for s in sources for line in s.splitlines() if line.startswith("import ")})
    body = ["\n".join(line for line in s.splitlines()
                      if not line.startswith(("import ", "package "))) for s in sources]
    return "\n".join(imports + [JAVA] + body)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True)
    cli.add_argument("--driveclub-port", type=Path)
    args = cli.parse_args()
    src = (args.source / "src").resolve()
    emulator = (src / "emulator.cpp").read_text()
    assert "BachataSaf::SetDirectorySnapshots(BachataCompat::IsDriveclub(id));" in emulator
    mount = (src / "core/file_sys/fs.cpp").read_text()
    apply = function(mount, "bool MntPoints::ApplyDriveclubQualityPatch(")
    opened = function(mount, "std::unique_ptr<IFile> MntPoints::Open(std::string_view guest_path,\n")
    reset = function(mount, "void MntPoints::ResetDriveclubArchive()")
    assert "driveclub_quality_pack.reset()" in reset
    assert opened.index("DriveclubArchive::IsGlobalPackPath") < opened.index("OpenSafGuestFile")
    patcher = (src / "common/memory_patcher.cpp").read_text()
    parser = function(patcher, "std::optional<PatchLineType> PatchLineTypeFromString(")
    assert 'type == "driveclub_viewport_quality"' in parser
    apply_line = function(patcher, "bool ApplyLine(")
    assert 'CurrentAppVersion() != "01.28"' in apply_line
    assert "ApplyDriveclubQualityPatch" in apply_line
    for entry in ("PatchApplyResult ApplyManagedPatches(", "void ApplyLegacyPatchesFromXML("):
        assert "ApplyLine(def, line, version_matches, error)" in function(patcher, entry)
    catalogue = Path(__file__).resolve().parents[1] / "apk/driveclub-daedalus-0128.xml"
    definitions = ET.parse(catalogue).getroot().findall("Metadata")
    quality = [node for node in definitions
               if node.find("PatchList/Line[@Type='driveclub_viewport_quality']") is not None]
    assert len(quality) == 4
    for option, node in zip(OPTIONS, quality):
        assert node.get("isEnabled") == "false" and node.get("AppVer") == "01.28"
        assert node.find("PatchList/Line").get("Value") == option

    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        binary = tmp / "test"
        code = tmp / "test.cpp"
        code.write_text(CPP.replace("@MOUNT@", apply))
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-I", str(src), str(code), "-o", str(binary)],
                       check=True)
        if args.driveclub_port:
            java = tmp / "Reference.java"
            java.write_text(reference_source(args.driveclub_port))
            subprocess.run(["java", "-m", "jdk.compiler/com.sun.tools.javac.Main",
                            "-d", str(tmp), str(java)], check=True)
        def compare(pack, requested, expected):
            path = tmp / "test.rpk"
            path.write_bytes(pack)
            result = subprocess.check_output([str(binary), str(path), str(requested)])
            mask, result_pack = result.split(b"\n", 1)
            assert int(mask) == expected, (requested, expected, mask)
            if args.driveclub_port:
                reference = subprocess.check_output(["java", "-cp", str(tmp), "Reference", str(path), str(requested)])
                assert reference == result, ("Port result differs", requested)
            assert len(result_pack) == len(pack)
            assert PROLOG in result_pack and TAIL in result_pack and DECOY in result_pack
            if not expected:
                assert result_pack == pack
            return result_pack
        for mask in (1, 2, 4, 8, 15):
            result = compare(rpk(BASE), mask, mask)
            assert (b"shadowCullThreshold='0.025'" in result) == bool(mask & 1)
            assert (b"lodBias='-1.5'" in result) == bool(mask & 2)
            assert (b"split='1' numLookups='4'" in result) == bool(mask & 4)
            assert (b"maxShadowCastingSpots='6'" in result) == bool(mask & 8)
            assert b"split='0' numLookups='32'" in result
            assert b"lodBias='-3.0'" in result
            assert b"maxShadowCastingSpots='12'" in result
        compare(rpk(BASE, name=b"viewportquality.xml"), 15, 0)
        compare(rpk(BASE, declared_adjust=-1), 8, 0)
        invalid = bytearray(rpk(BASE))
        invalid[0] = 0
        compare(invalid, 8, 0)
        compare(rpk(b"<ViewportQuality><Configuration name='default'/></ViewportQuality>"), 15, 0)
        legacy = (b"<ViewportQuality><!-- </ViewportQuality> -->"
                  b"<Configuration name='default'><Lighting maxShadowCastingSpots='8'/>"
                  b"</Configuration><Unknown> </ViewportQuality>")
        changed = compare(rpk(legacy), 8, 8)
        assert sum(a != b for a, b in zip(rpk(legacy), changed)) == 1

    print("BACHATA_DRIVECLUB_VIEWPORT_QUALITY_PASS")


if __name__ == "__main__":
    main()
