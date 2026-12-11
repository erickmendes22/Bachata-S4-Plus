"""Verify Daedalus recipes in Bachata's existing native XML patch transaction."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(file: str, old: str, new: str, count: int = 1) -> None:
        path = src / file
        text = path.read_text()
        if text.count(old) != count:
            raise ValueError(f"Daedalus patch verification anchor changed in {file}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    header = "common/memory_patcher.h"
    cpp = "common/memory_patcher.cpp"
    module = "core/module.cpp"
    edit(header, "extern uint64_t g_eboot_image_size;",
         "extern uint64_t g_eboot_image_size;\nextern std::string g_eboot_digest;")
    edit(header, "    std::string expected;", """    std::string expected;
    std::string expected_digest;
    std::string expected_fnv;
    std::string expected_address;
    std::string expected_size;""")
    edit(header, "    bool require_verified_executable{false};",
         "    bool require_verified_executable{false};\n    std::string executable_digest;")

    edit(module, """    std::string tlou_digest;
    if (name == "eboot.bin" && source &&
        BachataCompat::IsTlou(Common::ElfInfo::Instance().GameSerial())) {
        BachataTlouBoot::active_profile = 0;""",
         """    const auto game_serial = Common::ElfInfo::Instance().GameSerial();
    const bool tlou = BachataCompat::IsTlou(game_serial);
    const bool elden = BachataCompat::IsEldenRing(game_serial);
    std::string tlou_digest;
    if (name == "eboot.bin" && source && (tlou || elden)) {
        if (tlou) BachataTlouBoot::active_profile = 0;
        if (elden) MemoryPatcher::g_eboot_digest.clear();""")
    edit(module, "        if (ok && restored) tlou_digest = sha256::SHA256::Hex(sha.final());",
         """        if (ok && restored) {
            auto digest = sha256::SHA256::Hex(sha.final());
            if (tlou) tlou_digest = std::move(digest);
            if (elden) MemoryPatcher::g_eboot_digest = std::move(digest);
        }""")

    edit(cpp, '#include "common/elf_info.h"',
         '#include "common/elf_info.h"\n#include "common/sha256.h"')
    edit(cpp, "uint64_t g_eboot_image_size;", "uint64_t g_eboot_image_size;\nstd::string g_eboot_digest;")
    edit(cpp, '    line.expected = node.attribute("Expected").value();',
         '''    line.expected = node.attribute("Expected").value();
    line.expected_digest = node.attribute("ExpectedRegionSha256").value();
    line.expected_fnv = node.attribute("ExpectedRegionFnv64").value();
    line.expected_address = node.attribute("ExpectedRegionAddress").value();
    line.expected_size = node.attribute("ExpectedRegionSize").value();''')
    edit(cpp, 'def.require_verified_executable = it->attribute("RequireVerifiedExecutable").as_bool(false);',
         '''def.require_verified_executable = it->attribute("RequireVerifiedExecutable").as_bool(false);
        def.executable_digest = it->attribute("ExecutableSha256").value();''', count=2)
    edit(cpp, '            def.require_verified_executable = it->attribute("RequireVerifiedExecutable").as_bool(false);\n        def.executable_digest',
         '            def.require_verified_executable = it->attribute("RequireVerifiedExecutable").as_bool(false);\n            def.executable_digest')
    edit(cpp, 'return reject("select one TLOU internal resolution");', 'return reject("select one internal resolution");')
    edit(cpp, "    if (!g_eboot_address || !g_eboot_image_size ||",
         """    const bool verified_executable = !def.executable_digest.empty();
    if (verified_executable && g_eboot_digest != def.executable_digest)
        return reject("executable digest mismatch");
    if (!g_eboot_address || !g_eboot_image_size ||""")
    edit(cpp, """    std::vector<GuardedGroup::Write> writes;
    writes.reserve(def.lines.size());""",
         """    auto* memory = Common::Singleton<Core::MemoryManager>::Instance();
    const auto mapped = [&](std::size_t offset, std::size_t size) {
        return size != 0 && offset <= g_eboot_image_size && size <= g_eboot_image_size - offset &&
               memory->ClampGpuRangeSize(g_eboot_address + offset, size) == size;
    };
    const auto* image = reinterpret_cast<const u8*>(g_eboot_address);
    std::vector<GuardedGroup::Write> writes;
    writes.reserve(def.lines.size());""")
    edit(cpp, """        if (!ParseStrictHexAddress(line.address, address) || address < 0x400000 ||
            address - 0x400000 > g_eboot_image_size ||
            !ParseStrictHexBytes(line.expected, write.expected) ||
            !ParseStrictHexBytes(line.value, write.value)) {
            return reject("invalid fixed address or expected/value bytes");
        }
        write.offset = static_cast<std::size_t>(address - 0x400000);
        writes.push_back(std::move(write));
    }
    auto* memory = Common::Singleton<Core::MemoryManager>::Instance();
    const auto mapped = [&](std::size_t offset, std::size_t size) {
        // Unlike ClampRangeSize's <1 GiB fast path, this validates every VMA.
        // PS4 executable mappings share the guest's 40-bit address space.
        return memory->ClampGpuRangeSize(g_eboot_address + offset, size) == size;
    };""",
         """        if (!ParseStrictHexAddress(line.address, address) || address < 0x400000 ||
            address - 0x400000 > g_eboot_image_size) {
            return reject("invalid fixed address");
        }
        write.offset = static_cast<std::size_t>(address - 0x400000);
        const bool verified_region = !line.expected_digest.empty() || !line.expected_fnv.empty();
        u64 guard_start{}, guard_size{};
        if (verified_region) {
            if (!ParseStrictHexAddress(line.expected_address, guard_start) || guard_start < 0x400000 ||
                !ParseStrictHexAddress(line.expected_size, guard_size) || guard_size > 4096 ||
                !mapped(guard_start - 0x400000, guard_size)) {
                return reject("invalid expected region");
            }
            const auto bytes = std::string_view{
                reinterpret_cast<const char*>(image + (guard_start - 0x400000)),
                static_cast<std::size_t>(guard_size)};
            if (!line.expected_digest.empty() &&
                sha256::SHA256::Hex(bytes) != line.expected_digest)
                return reject("expected region digest mismatch");
            if (!line.expected_fnv.empty()) {
                u64 expected{};
                if (!ParseStrictHexAddress(line.expected_fnv, expected))
                    return reject("invalid expected region FNV");
                u64 hash = 0xcbf29ce484222325ULL;
                for (const unsigned char byte : bytes) hash = (hash ^ byte) * 0x100000001b3ULL;
                if (hash != expected) return reject("expected region FNV mismatch");
            }
            if (line.value.empty()) continue; // Guard-only source region in the Port.
        }
        if (!ParseStrictHexBytes(line.value, write.value))
            return reject("invalid patch value bytes");
        if (!line.expected.empty()) {
            if (!ParseStrictHexBytes(line.expected, write.expected))
                return reject("invalid expected bytes");
        } else if (verified_region || verified_executable) {
            if (!mapped(write.offset, write.value.size()) ||
                (verified_region &&
                 (address < guard_start || address - guard_start > guard_size ||
                  write.value.size() > guard_size - (address - guard_start)))) {
                return reject("write outside verified region");
            }
            write.expected.assign(image + write.offset, image + write.offset + write.value.size());
        } else {
            return reject("missing expected bytes");
        }
        writes.push_back(std::move(write));
    }""")
    # Reset with the same launch state that owns the selected XML groups.
    edit(cpp, "void ResetSession() {\n    ResetAppliedXmlFiles();",
         "void ResetSession() {\n    ResetAppliedXmlFiles();\n    g_eboot_digest.clear();")
