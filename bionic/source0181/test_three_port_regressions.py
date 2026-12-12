"""Exercise the effective DRIVECLUB archive and lock paths without game assets."""
from pathlib import Path
import subprocess
import tempfile

from test_pending_poll import function


def verify(src: Path) -> None:
    mount = (src / "core/file_sys/fs.cpp").read_text()
    policy = function(mount, "static bool UsesDriveclubArchive(std::string_view path) {")
    opened = function(mount, "std::unique_ptr<IFile> MntPoints::Open(std::string_view guest_path,\n")
    assert opened.index("OpenSafGuestFile") < opened.index("OpenDriveclubPack")
    assert "!writable && UsesDriveclubArchive" in opened
    rwlock = (src / "core/libraries/kernel/threads/rwlock.cpp").read_text()
    assert "driveclub_locks.Unlock(rwlock)" in function(rwlock, "int PS4_SYSV_ABI posix_pthread_rwlock_unlock(")
    draw = (src / "video_core/amdgpu/liverpool.cpp").read_text()
    draw_policy = function(draw, "bool Liverpool::DrawPipelineEnabled(")
    port_policy = function(draw_policy, "else if (BachataCompat::IsDriveclub(serial))")
    assert 'std::getenv("BB_DRAW_PIPE")' in port_policy
    assert "option && option[0] ? option[0] == '1' : cpus >= 8" in port_policy
    assert "sched_getaffinity(0, sizeof(allowed), &allowed)" in port_policy
    assert "CPU_COUNT(&allowed)" in port_policy
    assert draw_policy.index("else if(uffd)") < draw_policy.index(port_policy)
    cp = function(draw, "void Liverpool::Process(std::stop_token stoken)")
    gnm = (src / "core/libraries/gnmdriver/gnmdriver.cpp").read_text()
    unlock = function(gnm, "static void ResetSubmissionLock(")
    retirement = cp[cp.rindex("        DrainDrawQueue();"):cp.rindex("    }")]

    with tempfile.TemporaryDirectory() as path:
        directory = Path(path)
        stub = directory / "core/file_sys/ifile.h"
        stub.parent.mkdir(parents=True)
        stub.write_text(IFILE)
        binary = directory / "port-regressions"
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-I", path, "-I", str(src), "-x", "c++", "-", "-o", str(binary), "-lcrypto"],
                       input=PROGRAM.replace("@POLICY@", policy).replace("@RETIREMENT@", retirement).replace("@UNLOCK@", unlock),
                       text=True, check=True)
        subprocess.run([str(binary)], check=True, timeout=10)
    print("BACHATA_DATX_RWLOCK_AND_GPU_RETIREMENT_PASS")


IFILE = r'''
#pragma once
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include "common/types.h"
namespace Common::FS { enum class SeekOrigin { SetOrigin, CurrentPosition, End }; }
namespace Core::FileSys {
struct IFile {
    virtual ~IFile() = default;
    virtual s64 Read(void*, u64) = 0;
    virtual s64 Write(const void*, u64) = 0;
    virtual bool Seek(s64, Common::FS::SeekOrigin) = 0;
    virtual u64 Tell() const = 0;
    virtual u64 Size() const = 0;
    virtual bool Flush() = 0;
    virtual bool IsOpen() const = 0;
};
}
'''


PROGRAM = r'''
#include <barrier>
#include <cassert>
#include <atomic>
#include <functional>
#include "core/file_sys/driveclub_archive.h"
#include "core/libraries/kernel/threads/driveclub_rwlock.h"

using namespace Core::FileSys::DriveclubArchive;

void Put(std::vector<u8>& bytes, size_t at, u64 value, size_t length = 4) {
    for (size_t i = 0; i < length; ++i) bytes[at + i] = value >> (i * 8);
}

namespace Core::FileSys {
namespace BachataCompat { bool IsDriveclub(bool value) { return value; } }
namespace Common {
struct ElfInfo {
    static ElfInfo& Instance() { static ElfInfo info; return info; }
    bool enabled = true;
    bool GameSerial() { return enabled; }
};
}
@POLICY@
}
void TestArchive() {
    using Core::FileSys::UsesDriveclubArchive;
    assert(UsesDriveclubArchive("/app0/stm/gamestate/gamestate.smd"));
    assert(!UsesDriveclubArchive("/app0/game.ndx"));
    assert(!UsesDriveclubArchive("/app0/game012.dat"));
    assert(!UsesDriveclubArchive("/savedata0/state.smd"));
    Core::FileSys::Common::ElfInfo::Instance().enabled = false;
    assert(!UsesDriveclubArchive("/app0/stm/gamestate/gamestate.smd"));
    const std::vector<u8> expected{'A', 'A', 'A', 'Q', 'Q', 'Q', 'Q', 'Q', 'Q', 'Q', 'Q',
                                    'Q', 'Q', 'Q', 'Q', 'Q', 'Q', 'Q', 'Q', 0, 0, 0};
    const std::array<u8, 16> checksum{0xf0, 0xf0, 0x8f, 0x9b, 0x28, 0x92, 0xc4, 0x80, 0x7c, 0x51, 0x87, 0x8b, 0x7a, 0x2f, 0x3c, 0x5a};
    const std::array<std::string_view, 5> names{
        "stm/gamestate/gamestate.smd",
        "fonts.rpk", "post.rpk", "global.rpk", "UI/NESTED.rpk"
    };
    std::vector<std::pair<u32, std::string_view>> entries;
    for (const auto name : names) entries.emplace_back(PackNameHash(name, 173, 193), name);
    std::ranges::sort(entries);
    // Include two encoded dictionary tokens in the name stream. The dictionary may
    // cross an entry terminator rather than starting a new byte-aligned record.
    constexpr size_t dictionary_end = 0x3d + 2 * 128;
    std::vector<u8> index(dictionary_end + 4);
    std::memcpy(index.data(), "DATX", 4);
    Put(index, 4, 4300);
    Put(index, 8, 100000000000000000, 8);
    Put(index, 0x18, 173);
    Put(index, 0x1c, 193);
    Put(index, 0x24, 16);
    Put(index, 0x38, entries.size());
    index[0x3c] = 128;
    index[0x3d] = 'r';
    index[0x3d + 128] = 'p';
    for (const auto& [hash, name] : entries) {
        if (name.ends_with(".smd")) {
            index.insert(index.end(), name.begin(), name.end());
            index.push_back(0);
            continue;
        }
        index.insert(index.end(), name.begin(), name.end() - 3);
        index.insert(index.end(), {128, 'k', 0});
    }
    Put(index, dictionary_end, index.size() - dictionary_end - 4);
    const auto marker = index.size();
    index.resize(marker + 4 + 32 * entries.size());
    Put(index, marker, 0x12345678);
    for (size_t i = 0; i < entries.size(); ++i) {
        const auto row = marker + 4 + 32 * i;
        Put(index, row, (13 << 8) | 12, 8);
        Put(index, row + 8, expected.size());
        Put(index, row + 12, entries[i].first);
        std::ranges::copy(checksum, index.begin() + row + 16);
    }

    std::vector<u8> volume(52 + 16 + 8);
    std::memcpy(volume.data(), "DATF", 4);
    Put(volume, 0x18, 3);
    Put(volume, 0x1c, 16);
    std::memcpy(volume.data() + 0x20, "CHNK", 4);
    Put(volume, 0x24, 16);
    Put(volume, 0x28, 8);
    std::memcpy(volume.data() + 0x30, "DATA", 4);
    std::fill_n(volume.begin() + 52, 16, 'A');
    Put(volume, 68, 16);
    volume[72] = 0x1b; volume[73] = 'Q'; volume[74] = 1; volume[75] = 0;

    const auto load = [&] {
        Entry file(std::make_shared<const std::vector<u8>>(index));
        return DatxIndex::Read(file);
    };
    const auto extract = [&](const DatxIndex& parsed, std::string_view name) {
        auto* entry = parsed.Find(name);
        assert(entry && entry->volume == 12 && entry->offset == 13);
        Entry pack(std::make_shared<const std::vector<u8>>(volume));
        return ReadPack(pack, parsed.ChunkSize(), *entry);
    };
    auto parsed = load();
    assert(parsed && !parsed->Find("missing.rpk"));
    assert(extract(*parsed, "FONTS.RPK") == expected);
    assert(extract(*parsed, "STM/GAMESTATE/gamestate.smd") == expected);
    assert(!parsed->Find("gamestate.smd"));
    assert(extract(*parsed, "ui\\nested.rpk") == expected);
    Put(index, 8, 134000000000000000, 8);
    for (size_t i = 0; i < entries.size(); ++i)
        Put(index, marker + 4 + 32 * i, (13 << 16) | 12, 8);
    parsed = load();
    assert(parsed && extract(*parsed, "post.rpk") == expected);
    volume[73] = 'Z'; // Valid LZ4 whose result fails the Port's MD5 check.
    assert(!extract(*parsed, "post.rpk"));
    volume[73] = 'Q';
    volume[74] = 0;
    assert(!extract(*parsed, "post.rpk"));
    volume[74] = 1;
    volume.pop_back();
    assert(!extract(*parsed, "post.rpk"));

    Put(index, marker + 4 + 32 + 12, entries[0].first);
    parsed = load();
    assert(parsed && !parsed->Find(entries[0].second));
    index[0x3d] = 128; // Cyclic dictionary pairs must terminate.
    assert(!load());
}

void TestRwlocks() {
    Libraries::Kernel::DriveclubRwlocks<void*> table;
    assert(table.Unlock(nullptr) == POSIX_EINVAL);
    void* handle{};
    assert(table.Acquire(&handle, false, false) == 0);
    assert(table.Acquire(&handle, true, false) == POSIX_EDEADLK);
    std::barrier can_wait{2};
    std::jthread writer([&] {
        assert(table.Unlock(&handle) == POSIX_EPERM);
        assert(table.Acquire(&handle, true, true) == POSIX_EBUSY);
        auto deadline = std::chrono::system_clock::now();
        assert(table.Acquire(&handle, true, false, deadline) == POSIX_ETIMEDOUT);
        can_wait.arrive_and_wait();
        assert(table.Acquire(&handle, true, false) == 0);
        assert(table.Unlock(&handle) == 0);
    });
    can_wait.arrive_and_wait();
    assert(table.Acquire(&handle, false, false) == 0);
    assert(table.Destroy(&handle) == POSIX_EBUSY);
    assert(table.Unlock(&handle) == 0);
    assert(table.Unlock(&handle) == 0);
    writer.join();
    assert(table.Destroy(&handle) == 0);
    assert(table.Unlock(&handle) == POSIX_EINVAL);
    assert(table.Init(&handle) == 0 && table.Destroy(&handle) == 0);
}

namespace VideoCore { void EndCapture() {} }
namespace Platform {
enum class InterruptId { GpuIdle };
struct Irq {
    unsigned count{};
    void Signal(InterruptId) { ++count; }
};
struct IrqC { static Irq* Instance() { static Irq irq; return &irq; } };
}
struct Rasterizer {
    std::function<void()> during_flush;
    void OnSubmit() {}
    void Flush() { if (during_flush) during_flush(); }
};
struct Processor {
    std::mutex submit_mutex;
    std::atomic<bool> submit_done{true};
    std::atomic<bool> work_retired{false};
    u32 num_submits{};
    Rasterizer* rasterizer{};
    bool IsGpuIdle() const { return work_retired.load(std::memory_order_acquire); }
    void DrainDrawQueue() {}
    void Finish() {
        @RETIREMENT@
    }
};
std::atomic<bool> submission_lock{true};
std::mutex m_wait_idle;
std::condition_variable cv_lock;
Processor* liverpool;
#pragma GCC diagnostic ignored "-Wunused-parameter"
@UNLOCK@

void TestRetirement() {
    auto& irq = *Platform::IrqC::Instance();
    Processor cp;
    liverpool = &cp;
    Rasterizer rasterizer;
    cp.rasterizer = &rasterizer;
    rasterizer.during_flush = [&] { cp.submit_done = true; };
    cp.Finish();
    assert(cp.submit_done && irq.count == 0 && !cp.IsGpuIdle());
    ResetSubmissionLock(Platform::InterruptId::GpuIdle);
    assert(submission_lock);
    rasterizer.during_flush = [&] { cp.num_submits = 1; };
    cp.Finish();
    assert(!cp.submit_done && irq.count == 0 && !cp.IsGpuIdle());
    cp.num_submits = 0;
    cp.Finish();
    assert(irq.count == 1 && cp.IsGpuIdle());
    ResetSubmissionLock(Platform::InterruptId::GpuIdle);
    assert(!submission_lock);
}

int main() { TestArchive(); TestRwlocks(); TestRetirement(); }
'''


