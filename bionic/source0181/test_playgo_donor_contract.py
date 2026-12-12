"""Verify actual helper, source wiring and exact 64-bit language masks."""
import argparse,re,subprocess,tempfile
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument("--source",type=Path,required=True)
r=p.parse_args().source/"src"
s=(r/"core/libraries/playgo/playgo.cpp").read_text()
assert "return BachataBoot::LanguageMask(systemLang)" in s
assert "*outSpeed=OrbisPlayGoInstallSpeed::Full" in s
assert "playgo->HasMetadata() && !playgo->chunks.empty()" in s
assert "total_size=BachataBoot::CompletedSize(total_size)" in s
assert 'mnt->Open("/app0/sce_sys/playgo-chunk.dat")' in s
cpp=r'''
#include "core/libraries/playgo/bachata_installed_package.h"
#include "core/file_format/playgo_chunk.h"
#include "core/libraries/playgo/playgo.h"
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstring>
#include <memory>
#include <string_view>
using namespace BachataBoot;
class MountedFile : public Core::FileSys::IFile {
public:
    std::vector<u8> bytes;
    size_t pos{};
    u64 Tell() const override { return pos; }
    u64 Size() const override { return bytes.size(); }
    bool Flush() override { return true; }
    bool IsOpen() const override { return true; }
    s64 Write(const void*, u64) override { return -1; }
    s64 Read(void* data, u64 size) override {
        const auto n = std::min<u64>(size, bytes.size() - pos);
        if (n) std::memcpy(data, bytes.data() + pos, n);
        pos += n;
        return n;
    }
    bool Seek(s64 offset, Common::FS::SeekOrigin whence) override {
        if (whence != Common::FS::SeekOrigin::SetOrigin || offset < 0 || u64(offset) > Size())
            return false;
        pos = offset;
        return true;
    }
    template <class T> void Add(const T& value) {
        const auto* p = reinterpret_cast<const u8*>(&value);
        bytes.insert(bytes.end(), p, p + sizeof(value));
    }
};
namespace Core::FileSys {
struct MntPoints {
    static inline bool drive{};
    static inline u16 count{};
    std::unique_ptr<IFile> Open(std::string_view path) {
        if (!drive) return {};
        auto file = std::make_unique<MountedFile>();
        file->bytes.resize(12);
        if (path == "/app0/sce_sys/playgo-chunk.dat") {
            file->bytes[10] = count & 255;
            file->bytes[11] = count >> 8;
        } else if (path != "/app0/game.ndx" && path != "/app0/game000.dat") {
            return {};
        }
        return file;
    }
};
}
namespace Common {
template<class T> struct Singleton {
    static T* Instance() {
        static T instance;
        return &instance;
    }
};
struct ElfInfo {
    std::string_view serial{};
    static ElfInfo& Instance() { return *Singleton<ElfInfo>::Instance(); }
    std::string_view GameSerial() const { return serial; }
};
}
namespace Libraries::SystemService {
enum class OrbisSystemServiceParamId { Lang };
void sceSystemServiceParamGetInt(OrbisSystemServiceParamId, s32* lang) { *lang = 1; }
}
constexpr s32 ORBIS_OK = 0;
#define LOG_INFO(...)
#define LOG_DEBUG(...)
#define LOG_WARNING(...)
#define LOG_ERROR(...)
int main(){
    static_assert(LanguageMask(1)==0x4000000000000000ULL);
    static_assert(LanguageMask(0)==0x8000000000000000ULL);
    for(unsigned i=0;i<48;++i) assert(LanguageMask(i)==(1ULL<<(63-i)));
    assert(!LanguageMask(48) && !LanguageMask(~0ULL));
    assert(CompletedSize(0)==1 && CompletedSize(100)==100);
    assert(InstalledPackageTitle("CUSA00552") && InstalledPackageTitle("CUSA00004"));
    assert(!InstalledPackageTitle("CUSA00785") && !InstalledPackageTitle("CUSA08809"));
    MountedFile file;
    PlaygoHeader header{};
    header.magic = PLAYGO_MAGIC;
    header.chunk_count = header.mchunk_count = 1;
    u32 offset = sizeof(header);
    playgo_chunk_attr_entry_t attr{};
    attr.mchunk_count = 1;
    const char label[] = "Game data";
    playgo_mchunk_attr_entry_t extent{};
    extent.size.size = 12345;
    header.chunk_attrs = {offset, sizeof(attr)};
    offset += sizeof(attr);
    header.chunk_mchunks = {offset, sizeof(u16)};
    offset += sizeof(u16);
    header.chunk_labels = {offset, sizeof(label)};
    offset += sizeof(label);
    header.mchunk_attrs = {offset, sizeof(extent)};
    header.file_size = offset + sizeof(extent);
    file.Add(header);
    file.Add(attr);
    file.Add(u16{0});
    file.Add(label);
    file.Add(extent);
    PlaygoFile parsed;
    assert(parsed.Open(file) && parsed.ChunkCount() == 1 && parsed.chunks[0].total_size == 12345);
    assert(parsed.chunks[0].label_name == label && !parsed.HasChunk(1));
    file.pos = 0;
    file.bytes[header.chunk_mchunks.offset] = 1;
    assert(!parsed.Open(file) && !parsed.HasMetadata() && parsed.chunks.empty());
    file.pos = 0;
    file.bytes[header.chunk_mchunks.offset] = 0;
    file.bytes[header.chunk_labels.offset + sizeof(label) - 1] = 'x';
    assert(!parsed.Open(file));
    file.pos = 0;
    file.bytes.pop_back();
    assert(!parsed.Open(file));
    parsed.installed_locally = true;
    assert(parsed.ChunkCount() == 1 && parsed.HasChunk(0) && !parsed.HasChunk(1));
    PlaygoFile drive;
    file.bytes.resize(12);
    file.bytes[10] = 96;
    file.bytes[11] = 1;
    file.pos = 0;
    drive.LoadDriveclubChunks(&file);
    assert(drive.IsDriveclubPackage() && drive.ChunkCount() == 352);
    assert(drive.HasChunk(351) && !drive.HasChunk(352));
    file.pos = 0;
    file.bytes.resize(11);
    drive.LoadDriveclubChunks(&file);
    assert(drive.ChunkCount() == 1 && drive.HasChunk(65535));

    using namespace Libraries::PlayGo;
    Core::FileSys::MntPoints::drive = true;
    Core::FileSys::MntPoints::count = 96;
    Common::ElfInfo::Instance().serial = "CUSA00093";
    assert(scePlayGoInitialize(nullptr) == 0);
    OrbisPlayGoHandle handle{};
    assert(scePlayGoGetInstallSpeed(1, nullptr) == ORBIS_PLAYGO_ERROR_BAD_HANDLE);
    assert(scePlayGoTerminate() == ORBIS_PLAYGO_ERROR_NOT_INITIALIZED);
    assert(scePlayGoOpen(&handle, &header) == 0 && handle == 1);
    u32 entries{};
    assert(scePlayGoGetChunkId(handle, nullptr, 0, &entries) == 0 && entries == 96);
    OrbisPlayGoInstallSpeed speed{};
    assert(scePlayGoSetInstallSpeed(handle, OrbisPlayGoInstallSpeed(9)) == 0);
    assert(scePlayGoGetInstallSpeed(handle, &speed) == 0 && speed == OrbisPlayGoInstallSpeed::Full);
    assert(scePlayGoGetInstallSpeed(handle, nullptr) == 0);
    assert(scePlayGoPrefetch(handle, nullptr, 0, OrbisPlayGoLocus(99)) == 0);
    const OrbisPlayGoChunkId ids[] = {0, 95, 96};
    OrbisPlayGoProgress progress{2, 3};
    assert(scePlayGoGetProgress(handle, ids, 3, &progress) == ORBIS_PLAYGO_ERROR_BAD_CHUNK_ID);
    assert(progress.progressSize == 2 && progress.totalSize == 3);
    assert(scePlayGoGetProgress(handle, ids, 2, &progress) == 0);
    assert(progress.progressSize == 1 && progress.totalSize == 1);
    OrbisPlayGoLocus loci[3]{};
    loci[2] = OrbisPlayGoLocus::LocalSlow;
    assert(scePlayGoGetLocus(handle, ids, 3, loci) == ORBIS_PLAYGO_ERROR_BAD_CHUNK_ID);
    assert(loci[0] == OrbisPlayGoLocus::LocalFast && loci[1] == loci[0]);
    assert(loci[2] == OrbisPlayGoLocus::LocalSlow);
    assert(scePlayGoSetLanguageMask(handle, 0) == 0);
    u64 mask{};
    assert(scePlayGoGetLanguageMask(handle, &mask) == 0 && mask == LanguageMask(1));
    assert(scePlayGoClose(handle) == 0 && scePlayGoGetInstallSpeed(handle, nullptr) == 0);
    assert(scePlayGoTerminate() == 0);
    Core::FileSys::MntPoints::drive = false;
    assert(scePlayGoInitialize(nullptr) == ORBIS_PLAYGO_ERROR_BAD_POINTER);
    OrbisPlayGoInitParams params{&header, 0x200000, 0};
    assert(scePlayGoInitialize(&params) == 0);
    assert(scePlayGoOpen(&handle, &header) == ORBIS_PLAYGO_ERROR_INVALID_ARGUMENT);
    assert(scePlayGoOpen(&handle, nullptr) == ORBIS_PLAYGO_ERROR_NOT_SUPPORT_PLAYGO);
    assert(scePlayGoTerminate() == 0);
}
'''
source = re.sub(r"^#include .*\n", "", s, flags=re.MULTILINE)
source = source[:source.index("void RegisterLib(")] + "} // namespace Libraries::PlayGo"
cpp = cpp.replace("int main(){", source + "\nint main(){")
with tempfile.TemporaryDirectory() as d:
    p=Path(d)/"test.cpp";p.write_text(cpp);exe=Path(d)/"test"
    subprocess.run(["c++","-std=c++20","-Wall","-Wextra","-Werror","-Wno-sign-compare",
                    "-Wno-type-limits","-fsanitize=undefined","-I",str(r),str(p),
                    str(r/"core/file_format/playgo_chunk.cpp"),"-o",str(exe)],check=True)
    subprocess.run([str(exe)],check=True)
print("BACHATA_PLAYGO_DONOR_CONTRACT_PASS")
