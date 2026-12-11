"""Exercise the effective DRIVECLUB archive and lock paths without game assets."""
from pathlib import Path
import subprocess
import tempfile

from test_pending_poll import function


def verify(src: Path) -> None:
    mount = (src / "core/file_sys/fs.cpp").read_text()
    opened = function(mount, "std::unique_ptr<IFile> MntPoints::Open(std::string_view guest_path,\n")
    assert opened.index("OpenSafGuestFile") < opened.index("DriveclubArchive::ReadPack")
    assert "!writable && UsesDriveclubArchive" in opened
    rwlock = (src / "core/libraries/kernel/threads/rwlock.cpp").read_text()
    assert "driveclub_locks.Unlock(rwlock)" in function(rwlock, "int PS4_SYSV_ABI posix_pthread_rwlock_unlock(")
    draw = (src / "video_core/amdgpu/liverpool.cpp").read_text()
    draw_policy = function(draw, "bool Liverpool::DrawPipelineEnabled(")
    port_policy = draw_policy[draw_policy.index('std::getenv("BB_DRAW_PIPE")'):]
    assert "enabled = option && option[0] == '1';" in port_policy
    assert "cpus >= 8" not in port_policy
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
                        "-I", path, "-I", str(src), "-x", "c++", "-", "-o", str(binary)],
                       input=PROGRAM.replace("@RETIREMENT@", retirement).replace("@UNLOCK@", unlock),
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

void TestArchive() {
    std::vector<u8> index(0x45 + 32), volume(56 + 16 + 8);
    std::memcpy(index.data(), "DATX", 4);
    Put(index, 8, 100000000000000000, 8);
    Put(index, 0x18, 173);
    Put(index, 0x1c, 193);
    Put(index, 0x24, 16);
    Put(index, 0x38, 1);
    Put(index, 0x41, 0x12345678);
    Put(index, 0x45, (13 << 8) | 12, 8);
    Put(index, 0x4d, 22);
    Put(index, 0x51, PackNameHash("GLOBAL.RPK", 173, 193));
    std::memcpy(volume.data(), "DATF", 4);
    Put(volume, 0x18, 3);
    Put(volume, 0x1c, 16);
    std::memcpy(volume.data() + 0x20, "CHNK", 4);
    Put(volume, 0x24, 16);
    Put(volume, 0x28, 8);
    std::memcpy(volume.data() + 0x30, "DATA", 4);
    volume.resize(52 + 16 + 8);
    std::fill_n(volume.begin() + 52, 16, 'A');
    Put(volume, 68, 16);
    volume[72] = 0x1b; volume[73] = 'Q'; volume[74] = 1; volume[75] = 0;
    auto open = [&](std::string_view name) -> std::unique_ptr<Core::FileSys::IFile> {
        if (name == "game.ndx") return std::make_unique<Entry>(std::make_shared<const std::vector<u8>>(index));
        if (name == "game012.dat") return std::make_unique<Entry>(std::make_shared<const std::vector<u8>>(volume));
        return {};
    };
    std::vector<u8> expected(3, 'A');
    expected.insert(expected.end(), 16, 'Q');
    expected.resize(22);
    assert(ReadPack("global.rpk", open) == expected);
    assert(!ReadPack("post.rpk", open));
    Put(index, 8, 134000000000000000, 8);
    Put(index, 0x45, (13 << 16) | 12, 8);
    Put(index, 0x51, PackNameHash("POST.RPK", 173, 193));
    assert(ReadPack("post.rpk", open) == expected);
    const auto corrupt = volume[74];
    volume[74] = 0;
    assert(!ReadPack("post.rpk", open));
    volume[74] = corrupt;
    volume.pop_back();
    assert(!ReadPack("post.rpk", open));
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


