"""Check the compiled Driveclub font exports, handle lifetime and glyph rendering."""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--imgui", type=Path)
    parser.add_argument("--font", type=Path)
    parser.add_argument("--driveclub-port", type=Path)
    args = parser.parse_args()
    src = args.source.resolve() / "src"
    folder = src / "core/libraries/font"
    runtime = (folder / "driveclub_font_runtime.h").read_text()
    register_pattern = re.compile(
        r'LIB_FUNCTION\("([^"]+)", "(libSceFont(?:Ft)?)", 1, "\2",\s*(\w+)\);')
    registered = {(nid, lib) for nid, lib, _ in register_pattern.findall(runtime)}
    assert len(registered) == 23
    normal = (folder / "font.cpp").read_text() + (folder / "fontft.cpp").read_text()
    names_by_import = {(nid, lib): name for nid, lib, name in register_pattern.findall(normal)}
    assert registered <= names_by_import.keys()
    if args.driveclub_port:
        donor = (args.driveclub_port / "src/runtime_font.c").read_text()
        block = donor.split("static const RuntimeExport exports[]=", 1)[1]
        assert {names_by_import[key] for key in registered} == set(re.findall(r'"(sceFont\w+)"', block))
    libs = (src / "core/libraries/libs.cpp").read_text()
    assert "if (DriveclubFont::Use()) {\n            Font::RegisterLib(sym);\n            FontFt::RegisterLib(sym);" in libs
    assert "DriveclubFont::RegisterFont(sym);" in normal and "DriveclubFont::RegisterFontFt(sym);" in normal

    imgui = (args.imgui or args.source / "externals/imgui").resolve()
    assert (imgui / "imstb_truetype.h").is_file(), "The pinned Dear ImGui source is required"
    font = args.font or Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for name, contents in SHIMS.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        shutil.copyfile(folder / "driveclub_font_runtime.h", root / "driveclub_font_runtime.h")
        (root / "core/libraries/font").mkdir(parents=True)
        shutil.copyfile(folder / "font.h", root / "core/libraries/font/font.h")
        fixture = root / "test.cpp"
        fixture.write_text(CPP)
        binary = root / "test"
        subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-I", str(root), "-I", str(imgui),
                        str(fixture), "-o", str(binary)], check=True)
        subprocess.run([str(binary)] + ([str(font.resolve())] if font.is_file() else []), check=True)
    print("BACHATA_DRIVECLUB_FONT_PASS")


SHIMS = {
    "common/types.h": """#pragma once
#include <cstdint>
using u8 = uint8_t;
using u16 = uint16_t;
using u32 = uint32_t;
using u64 = uint64_t;
using s8 = int8_t;
using s16 = int16_t;
using s32 = int32_t;
using s64 = int64_t;
#define PS4_SYSV_ABI
""",
    "common/elf_info.h": """#pragma once
#include <string_view>
namespace Common {
struct ElfInfo {
    static ElfInfo& Instance() { static ElfInfo elf; return elf; }
    std::string_view serial = "CUSA00093";
    std::string_view GameSerial() const { return serial; }
};
}
""",
    "common/bachata_title_ids.h": """#pragma once
#include <string_view>
namespace BachataCompat {
inline bool IsDriveclub(std::string_view id) { return id == "CUSA00093"; }
}
""",
    "common/singleton.h": """#pragma once
namespace Common {
template <class T> struct Singleton { static T* Instance() { static T state; return &state; } };
}
""",
    "core/emulator_settings.h": """#pragma once
#include <filesystem>
inline struct Settings {
    std::filesystem::path directory;
    auto GetSysModulesDir() const { return directory; }
} EmulatorSettings;
""",
    "core/file_sys/fs.h": """#pragma once
#include <algorithm>
#include <cstring>
#include <memory>
#include <string_view>
#include <vector>
#include "common/types.h"
namespace Core::FileSys {
struct File {
    std::vector<u8> data;
    size_t pos{};
    u64 Size() const { return data.size(); }
    s64 Read(void* out, u64 size) {
        const size_t count = std::min<size_t>({size, data.size() - pos, 4096});
        std::memcpy(out, data.data() + pos, count);
        pos += count;
        return count;
    }
};
struct MntPoints {
    std::vector<u8> data;
    std::unique_ptr<File> Open(std::string_view path) {
        if (path != "/app0/newui/fonts/tradchinese-dfheistdw7-gb.ttf" &&
            path != "/app0/font_override.ttf") return {};
        return std::make_unique<File>(File{data});
    }
};
}
""",
    "core/guest_cpu/hle_call_adapter.h": """#pragma once
#include <cstring>
namespace Core::GuestCpu {
inline bool ReadActiveGuestHleMemory(uintptr_t address, void* out, std::size_t size) {
    if (address <= 4096) return false;
    std::memcpy(out, reinterpret_cast<const void*>(address), size);
    return true;
}
}
""",
    "core/memory.h": """#pragma once
namespace Core {
enum class MemoryProt : u32 { CpuWrite = 2 };
struct Memory {
    static Memory* Instance() { static Memory memory; return &memory; }
    u8* pixels{};
    size_t size{};
    s32 QueryProtection(uintptr_t, void** start, void** end, u32* flags) {
        if (!pixels) return -1;
        *start = pixels;
        *end = pixels + size;
        *flags = 2;
        return 0;
    }
};
}
""",
    "core/libraries/libs.h": """#pragma once
#include <set>
#include <string>
namespace Core::Loader { struct SymbolsResolver { std::set<std::string> exports; }; }
#define LIB_FUNCTION(nid, lib, libversion, mod, function) do { \
    sym->exports.emplace(nid); static_cast<void>(&function); \
} while (false)
""",
}


CPP = r'''
#include <cassert>
#include <fstream>
#include <iterator>
#include "driveclub_font_runtime.h"

namespace Libraries::LibcInternal {
void* FexLibcGuestAllocate(std::size_t n) { return std::calloc(1, n); }
void FexLibcGuestFree(void* ptr) { std::free(ptr); }
}

int main(int argc, char** argv) {
    using namespace Libraries::DriveclubFont;
    using namespace Libraries::Font;
    assert(Use());
    Common::ElfInfo::Instance().serial = "CUSA00552";
    assert(!Use());
    Core::Loader::SymbolsResolver sym;
    RegisterFont(&sym);
    RegisterFontFt(&sym);
    assert(sym.exports.size() == 23);

    void *library{}, *renderer{}, *face{};
    assert(CreateLibrary(nullptr, nullptr, 0, &library) == 0 && library);
    assert(CreateRenderer(nullptr, nullptr, 0, &renderer) == 0 && renderer);
    std::array<u8, 20> invalid{};
    assert(OpenMemory(library, invalid.data(), invalid.size(), nullptr, &face) == InvalidParameter);
    assert(!face && CloseFont(face) == InvalidHandle);
    assert(OpenFontSet(library, 0, 0, nullptr, &face) == Fatal && !face);
    if (argc == 2) {
        std::ifstream input(argv[1], std::ios::binary);
        const std::vector<u8> font{std::istreambuf_iterator<char>(input), {}};
        auto* mount = Common::Singleton<Core::FileSys::MntPoints>::Instance();
        mount->data = font;
        assert(setenv("BB_FONT_CJK_FALLBACK", "/app0/missing_override.ttf", 1) == 0);
        LoadFallback();
        assert(tried_fallback && !fallback);
        tried_fallback = false;
        assert(setenv("BB_FONT_CJK_FALLBACK", "/app0/font_override.ttf", 1) == 0);
        LoadFallback();
        assert(fallback && stbtt_FindGlyphIndex(&fallback->info, 'A'));
        fallback.reset();
        tried_fallback = false;
        assert(setenv("BB_FONT_CJK_FALLBACK", argv[1], 1) == 0);
        LoadFallback();
        assert(fallback && stbtt_FindGlyphIndex(&fallback->info, 'A'));
        fallback.reset();
        tried_fallback = false;
        assert(setenv("BB_FONT_CJK_FALLBACK", "off", 1) == 0);
        LoadFallback();
        assert(!fallback);
        tried_fallback = false;
        assert(unsetenv("BB_FONT_CJK_FALLBACK") == 0);
        LoadFallback();
        assert(fallback && stbtt_FindGlyphIndex(&fallback->info, 'A'));
        assert(OpenMemory(library, font.data(), font.size(), nullptr, &face) == 0);
        assert(BindRenderer(face, renderer) == 0);
        assert(SetScale(face, 24, 24) == 0 && SetRenderScale(face, 24, 24) == 0);
        OrbisFontGlyphMetrics metrics{};
        assert(GlyphMetrics(face, 'A', &metrics) == 0 && metrics.Horizontal.advance > 0);
        OrbisFontHorizontalLayout layout{};
        assert(HorizontalLayout(face, &layout) == 0 && layout.lineAdvance > 0);
        OrbisFontKerning kerning{};
        assert(Kerning(face, 'A', 'V', &kerning) == 0);
        std::array<u8, 64 * 64 + 8> pixels{};
        std::fill(pixels.end() - 8, pixels.end(), 0xa5);
        Core::Memory::Instance()->pixels = pixels.data();
        Core::Memory::Instance()->size = pixels.size() - 8;
        OrbisFontRenderSurface surface{};
        InitSurface(&surface, pixels.data(), 64, 1, 64, 64);
        OrbisFontRenderOutput output{};
        assert(RenderGlyph(face, 'A', &surface, 4, 30, &metrics, &output) == 0);
        assert(output.UpdateRect.w > 0 && output.UpdateRect.h > 0);
        assert(std::any_of(pixels.begin(), pixels.end() - 8, [](u8 p) { return p != 0; }));
        assert(std::all_of(pixels.end() - 8, pixels.end(), [](u8 p) { return p == 0xa5; }));
        Core::Memory::Instance()->size = 8;
        assert(RenderGlyph(face, 'A', &surface, 4, 30, &metrics, &output) == InvalidParameter);
        assert(UnbindRenderer(face) == 0 && CloseFont(face) == 0);
        assert(CloseFont(face) == InvalidHandle);
    }
    assert(DestroyRenderer(&renderer) == 0 && !renderer);
    assert(DestroyLibrary(&library) == 0 && !library);
}
'''


if __name__ == "__main__":
    main()
