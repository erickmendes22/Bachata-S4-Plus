"""Verify actual helper, source wiring and exact 64-bit language masks."""
import argparse,subprocess,tempfile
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
#include <cassert>
#include <cstring>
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
    parsed.driveclub_unknown_count = true;
    assert(parsed.HasChunk(300));
}
'''
with tempfile.TemporaryDirectory() as d:
    p=Path(d)/"test.cpp";p.write_text(cpp);exe=Path(d)/"test"
    subprocess.run(["c++","-std=c++20","-Wall","-Wextra","-Werror","-fsanitize=undefined","-I",str(r),str(p),
                    str(r/"core/file_format/playgo_chunk.cpp"),"-o",str(exe)],check=True)
    subprocess.run([str(exe)],check=True)
print("BACHATA_PLAYGO_DONOR_CONTRACT_PASS")
