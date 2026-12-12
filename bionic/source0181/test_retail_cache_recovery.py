"""Exercise source profile validation and cache recovery for the retail ports."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from test_pending_poll import function


CPP = r'''
#include <array>
#include <cassert>
#include <cstddef>
#include <cstring>
#include <map>
#include <string>
#include <vector>
#include "shader_recompiler/profile.h"

namespace fmt {
std::string format(const char*, u64 value) { return "-profile" + std::to_string(value); }
}
u64 XXH3_64bits(const void* source, size_t length) {
    const auto* bytes = static_cast<const u8*>(source);
    u64 hash = 14695981039346656037ull;
    for (size_t i = 0; i < length; ++i) hash = (hash ^ bytes[i]) * 1099511628211ull;
    return hash;
}
namespace Storage {
enum class BlobType { ShaderProfile };
struct DataBase {
    std::map<std::string, std::vector<u8>> profiles;
    std::string open;
    unsigned switches{};
    void Open(const std::string& name) { assert(open.empty()); open = name; ++switches; }
    void Close() { open.clear(); }
    void Load(BlobType, const char*, std::vector<u8>& result) { result = profiles[open]; }
};
}
@SUFFIX@
@RECOVER@

int main() {
    Shader::Profile profile{};
    profile.subgroup_size = 64;
    profile.supports_image_load_store_lod = true;
    auto stale = profile;
    stale.subgroup_size = 128;
    assert(RetailProfileSuffix(profile) != RetailProfileSuffix(stale));
    Storage::DataBase cache;
    constexpr auto base = "-drv";
    const auto refreshed = base + RetailProfileSuffix(profile);
    std::vector<u8> good(sizeof(profile)), old(sizeof(stale));
    std::memcpy(good.data(), &profile, good.size());
    std::memcpy(old.data(), &stale, old.size());
    const auto start = [&](const std::vector<u8>& bytes) {
        cache.Close();
        cache.profiles[base] = bytes;
        cache.Open(base);
        auto data = bytes;
        const auto result = OpenCompatibleRetailProfile(cache, base, profile, data);
        assert(cache.profiles[base] == bytes);
        return std::pair{result, data};
    };
    assert(start({}).first && cache.open == base);
    assert(start(good).second == good && cache.open == base);
    assert(start(old).second.empty() && cache.open == refreshed);
    cache.profiles[refreshed] = good; // Shader writes go to the recovered namespace.
    assert(start(old).second == good && cache.open == refreshed);
    assert(start(std::vector<u8>{1}).second == good && cache.open == refreshed);
    auto damaged = good;
    damaged[offsetof(Shader::Profile, supports_image_load_store_lod)] = 0xff;
    assert(start(damaged).second == good && cache.open == refreshed);
    cache.profiles[refreshed] = old;
    assert(!start(old).first && cache.open == refreshed);
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    src = parser.parse_args().source / "src"
    serial = (src / "video_core/renderer_vulkan/vk_pipeline_serialization.cpp").read_text()
    warmup = function(serial, "void PipelineCache::WarmUp(")
    assert warmup.index("OpenCompatibleRetailProfile") < warmup.index("FinishPreload")
    suffix = function(serial, "static std::string RetailProfileSuffix(")
    recover = function(serial, "static bool OpenCompatibleRetailProfile(")
    storage = (src / "video_core/cache_storage.cpp").read_text()
    assert "mz_zip_reader_end" in function(storage, "void DataBase::Close(")
    with tempfile.TemporaryDirectory() as path:
        path = Path(path)
        source = path / "test.cpp"
        binary = path / "test"
        source.write_text(CPP.replace("@SUFFIX@", suffix).replace("@RECOVER@", recover))
        subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-I", str(src), str(source), "-o", str(binary)],
                       check=True)
        subprocess.run([str(binary)], check=True)
    print("BACHATA_RETAIL_SHADER_CACHE_RECOVERY_PASS")


if __name__ == "__main__":
    main()
