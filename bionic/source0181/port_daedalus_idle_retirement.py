"""Publish GPU retirement only after the owning submission has flushed."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(file: str, old: str, new: str, count: int = 1) -> None:
        path = src / file
        source = path.read_text()
        if source.count(old) != count:
            raise ValueError(f"Daedalus GPU retirement anchor changed in {file}: {old[:90]!r}")
        path.write_text(source.replace(old, new))

    header = "video_core/amdgpu/liverpool.h"
    edit(header, "        submit_done = true;", """        work_retired.store(false, std::memory_order_release);
        submit_done = true;""")
    edit(header, """    bool IsGpuIdle() const {
        return num_submits == 0;
    }""", """    bool IsGpuIdle() const {
        return work_retired.load(std::memory_order_acquire);
    }""")
    edit(header, "    std::atomic<bool> submit_done{};",
         "    std::atomic<bool> submit_done{};\n    std::atomic<bool> work_retired{true};")

    cpp = "video_core/amdgpu/liverpool.cpp"
    edit(cpp, """        DrainDrawQueue();
        if (submit_done) {
            VideoCore::EndCapture();""", """        DrainDrawQueue();
        if (submit_done.exchange(false)) {
            VideoCore::EndCapture();""")
    edit(cpp, """            submit_done = false;
        }

        Platform::IrqC::Instance()->Signal(Platform::InterruptId::GpuIdle);""", """        }

        // A producer can queue its next batch while the previous one flushes.
        // Publish retirement under the same lock used to publish that batch.
        bool retired;
        {
            std::scoped_lock lock{submit_mutex};
            retired = num_submits == 0 && !submit_done;
            if (retired) work_retired.store(true, std::memory_order_release);
        }
        if (retired) Platform::IrqC::Instance()->Signal(Platform::InterruptId::GpuIdle);""")
    edit(cpp, "        queue.submits.emplace(task.handle);\n        ++num_submits;",
         "        queue.submits.emplace(task.handle);\n        ++num_submits;\n"
         "        work_retired.store(false, std::memory_order_release);")
    edit(cpp, "    queue.submits.emplace(task.handle);\n    ++num_submits;",
         "    queue.submits.emplace(task.handle);\n    ++num_submits;\n"
         "    work_retired.store(false, std::memory_order_release);")

    gnm = "core/libraries/gnmdriver/gnmdriver.cpp"
    edit(gnm, '#include "gnm_error.h"', '#include <atomic>\n\n#include "gnm_error.h"')
    edit(gnm, "static u32 submission_lock{};", "static std::atomic<bool> submission_lock{};")
    edit(gnm, """    std::unique_lock lock{m_wait_idle};
    submission_lock = 0;
    cv_lock.notify_all();""", """    std::scoped_lock lock{m_wait_idle};
    if (liverpool->IsGpuIdle()) {
        submission_lock.store(false, std::memory_order_release);
        cv_lock.notify_all();
    }""")
    edit(gnm, "return submission_lock == 0;",
         "return !submission_lock.load(std::memory_order_acquire);", count=2)
    edit(gnm, """    if (!liverpool->IsGpuIdle()) {
        submission_lock = true;
    }
    liverpool->SubmitDone();""", """    {
        std::scoped_lock idle_lock{m_wait_idle};
        submission_lock.store(!liverpool->IsGpuIdle(), std::memory_order_release);
        liverpool->SubmitDone();
    }""")
