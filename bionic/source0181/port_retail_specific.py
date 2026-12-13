# SPDX-License-Identifier: GPL-2.0-or-later
"""Apply title policies to the final unified source, after all generic overlays."""
from pathlib import Path
from shutil import copyfile


def change(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise RuntimeError(f"{path}: ambiguous or missing anchor {before}")
    path.write_text(text.replace(before, after))


def apply(root):
    src = root / "src"
    base = src / "video_core/buffer_cache"
    copyfile(Path(__file__).with_name("retail_memory.h"), base / "retail_memory.h")
    hdr, cpp = base / "buffer_cache.h", base / "buffer_cache.cpp"
    change(hdr, "#pragma once", '#pragma once\n#include "video_core/buffer_cache/retail_memory.h"')
    change(hdr, "u32 block_shift{};", """u32 block_shift{};
    BachataCompat::RetailMemory retail_memory{""};
    BachataCompat::ResidentBlocks resident_blocks_index;""")
    change(cpp, "blocks_per_arena_page = ARENA_PAGE_SIZE / block_size;", """const auto serial = Common::ElfInfo::Instance().GameSerial();
    retail_memory = BachataCompat::RetailMemory(serial);
    if (BachataCompat::IsSpiderMan(serial)) {
        resident_blocks_index.Init(u64{1} << (ADDRESS_SPACE_BITS - block_shift));
    }
    blocks_per_arena_page = ARENA_PAGE_SIZE / block_size;""")
    change(cpp, "constexpr u64 WindowSize = 512_KB;",
           "const u64 WindowSize = is_write ? retail_memory.write : retail_memory.read;")
    change(cpp, "is_texel_buffer && !is_written && !BachataCompat::Order1886()",
           "is_texel_buffer && !is_written && !retail_memory.single_refresh && !BachataCompat::Order1886()")
    change(cpp, "u32 resident_blocks{};", """if (resident_blocks_index.Contains(first_block, last_block + 1)) return;
    u32 resident_blocks{};""")
    change(cpp, "resident_ranges.Add(backing);", """resident_ranges.Add(backing);
        resident_blocks_index.Set(backing.start, backing.end, true);""")
    change(cpp, "resident_ranges=std::move(retained);", """resident_ranges=std::move(retained);
    resident_blocks_index.Set(first, end, false);""")
    change(src / "video_core/renderer_vulkan/vk_rasterizer.cpp",
           'if(guest_fault && !assume_locks && Common::ElfInfo::Instance().GameSerial()=="CUSA00785") {',
           '''if (guest_fault && !assume_locks &&
        (Common::ElfInfo::Instance().GameSerial()=="CUSA00785" ||
         BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial()))) {''')
    adapt_pad(src)
    adapt_unwind(src)
    adapt_pending(src)
    adapt_costs(src)


def adapt_unwind(src):
    cpu = src / "core/guest_cpu"
    copyfile(Path(__file__).parent / "drive_unwind/guest_setcontext_code.h",
             cpu / "guest_setcontext_code.h")
    ex = src / "core/libraries/kernel/threads/exception.cpp"
    anchor = "void RegisterException(Core::Loader::SymbolsResolver* sym) {"
    change(ex, anchor, '''// Called by the invalid-context tail only. A valid guest continuation never returns.
static s32 PS4_SYSV_ABI DriveInvalidContext(u64 context, u64 reason) {
    LOG_CRITICAL(Lib_Kernel, "DRIVECLUB invalid unwind context {:#x} reason={}", context, reason);
    return ORBIS_FAIL;
}

''' + anchor + '''
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    if (BachataCompat::Driveclub()) {
        LIB_FUNCTION("OjWstbIRPUo", "libkernel", 1, "libkernel", DriveInvalidContext);
    }
#endif''')
    adapter = cpu / "hle_call_adapter.cpp"
    change(adapter, "    if (do_memcpy) {", '''    if (full == "OjWstbIRPUo#libkernel#1#libkernel#Function" && BachataCompat::Driveclub()) {
        // This is guest x86-64 code. Keep it in the existing FEX execution ranges.
        // The failure target is itself a guest syscall, never an ARM function pointer.
        constexpr u8 invalid_tail[]{0x48, 0xb8, 0,0,0,0,0,0,0,0, 0x0f,0x05, 0x0f,0x0b};
        written = sizeof(guest_setcontext_code) + sizeof(invalid_tail);
        if (written > size) {
            munmap(page, size);
            return HleVeneerFailure{ENOSPC};
        }
        auto* tail = code + sizeof(guest_setcontext_code);
        const u64 target = reinterpret_cast<u64>(tail);
        const u64 operation = adapter.Operation();
        std::memcpy(code, guest_setcontext_code, sizeof(guest_setcontext_code));
        std::memcpy(code + GUEST_SETCONTEXT_FAILURE_OFFSET, &target, sizeof(target));
        std::memcpy(tail, invalid_tail, sizeof(invalid_tail));
        std::memcpy(tail + 2, &operation, sizeof(operation));
    } else if (do_memcpy) {''')
    adapter.write_text('#include "core/guest_cpu/guest_setcontext_code.h"\n' + adapter.read_text())


def adapt_pad(src):
    pad = src / "core/libraries/pad/pad.cpp"
    copyfile(Path(__file__).with_name("drive_pad.h"), pad.with_name("drive_pad.h"))
    text = pad.read_text()
    lookup = """auto it = handle_to_controller_map.find(handle);
    if (it == handle_to_controller_map.end()) {"""
    if text.count(lookup) != 8:
        raise RuntimeError("pad handle consumer count changed")
    text = text.replace(lookup, """auto* physical_pad = LookupController(handle);
    if (!physical_pad) {""")
    text = text.replace("*it->second;", "*physical_pad;").replace(
        "it->second->ReadState()", "physical_pad->ReadState()")
    pad.write_text('#include "common/bachata_compat_profile.h"\n#include "drive_pad.h"\n' + text)
    start = "int PS4_SYSV_ABI scePadClose(s32 handle) {"
    change(pad, start, '''static BachataCompat::DrivePad drive_pad;

static GameController* LookupController(s32 handle) {
    if (BachataCompat::Driveclub()) {
        if (!drive_pad.Valid(handle)) return nullptr;
        return (*Common::Singleton<GameControllers>::Instance())[0];
    }
    auto it = handle_to_controller_map.find(handle);
    return it == handle_to_controller_map.end() ? nullptr : it->second;
}

''' + start + '''
    if (BachataCompat::Driveclub()) return drive_pad.Close(handle);''')

    def branch(name, body):
        text = pad.read_text()
        begin = text.index("int PS4_SYSV_ABI scePad" + name + "(")
        end = text.index("{", begin) + 1
        pad.write_text(text[:end] + "\n    if (BachataCompat::Driveclub()) {\n        " +
                       body + "\n    }" + text[end:])

    branch("Init", "drive_pad.Init();\n        return ORBIS_OK;")
    branch("Open", "return drive_pad.Open(userId, type, index, false);")
    branch("OpenExt", "return drive_pad.Open(userId, type, index, true);")
    branch("GetHandle", """const auto id = drive_pad.Open(userId, type, index, false, true);
        return id == BachataCompat::DrivePad::BadHandle ? ORBIS_PAD_ERROR_DEVICE_NO_HANDLE : id;""")
    branch("GetExtControllerInformation",
           "return drive_pad.Valid(handle) ? ORBIS_PAD_ERROR_INVALID_ARG : ORBIS_PAD_ERROR_INVALID_HANDLE;")
    branch("GetControllerInformation", """if (!drive_pad.Valid(handle)) return ORBIS_PAD_ERROR_INVALID_HANDLE;
        if (!pInfo) return ORBIS_PAD_ERROR_INVALID_ARG;
        *pInfo = {};
        pInfo->touchPadInfo.pixelDensity = 44.86f;
        pInfo->touchPadInfo.resolution.x = 1920;
        pInfo->touchPadInfo.resolution.y = 943;
        pInfo->stickInfo.deadZoneLeft = pInfo->stickInfo.deadZoneRight = 2;
        pInfo->connectedCount = 1;
        pInfo->connected = true;
        pInfo->deviceClass = OrbisPadDeviceClass::Standard;
        return ORBIS_OK;""")
    for name, ptr, length, condition in [
            ("DeviceClassGetExtendedInformation", "pExtInfo", 20, "!pExtInfo"),
            ("DeviceClassParseData", "pDeviceClassData", 24, "!pData || !pDeviceClassData")]:
        branch(name, f"""if (!drive_pad.Valid(handle)) return ORBIS_PAD_ERROR_INVALID_HANDLE;
        if ({condition}) return ORBIS_PAD_ERROR_INVALID_ARG;
        static_assert(sizeof(*{ptr}) == {length});
        std::memset({ptr}, 0, sizeof(*{ptr}));
        return ORBIS_OK;""")
    branch("Read", """if (!pData || num < 1 || num > 64) return ORBIS_PAD_ERROR_INVALID_ARG;
        auto* pad = LookupController(handle);
        if (!pad) return ORBIS_PAD_ERROR_INVALID_HANDLE;
        auto state = pad->ReadState();
        state.connected = true;
        state.connected_count = 1;
        return ProcessStates(pData, &state, 1);""")


def adapt_pending(src):
    directory = src / "video_core/renderer_vulkan"
    hdr, cpp = directory / "vk_scheduler.h", directory / "vk_scheduler.cpp"
    change(hdr, "    std::queue<PendingOp> pending_ops;", """    std::queue<PendingOp> pending_ops;
    std::atomic<bool> has_pending_ops{false};""")
    change(hdr, "        pending_ops.emplace(std::move(func), CurrentTick());", """        pending_ops.emplace(std::move(func), CurrentTick());
        has_pending_ops.store(true, std::memory_order_release);""")
    change(cpp, "        pending_ops.pop();", """        pending_ops.pop();
        // The callback can recursively submit or retire work. Publish before invoking it.
        if (pending_ops.empty()) has_pending_ops.store(false, std::memory_order_release);""")
    change(cpp, 'return serial == "CUSA00785" || serial == "CUSA08809" || serial == "CUSA08034";',
           '''return serial == "CUSA00785" || serial == "CUSA08809" || serial == "CUSA08034" ||
           BachataCompat::IsRetailPort(serial);''')
    change(cpp, "    DrainDrawPipe();\n    std::unique_lock lk(pending_ops_mutex);\n    if (pending_ops.empty())",
           """    if (!has_pending_ops.load(std::memory_order_acquire) &&
        BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial())) return;
    DrainDrawPipe();
    std::unique_lock lk(pending_ops_mutex);
    if (pending_ops.empty())""")


def adapt_costs(src):
    vc = src / "video_core"
    vk = vc / "renderer_vulkan"
    copyfile(Path(__file__).with_name("retail_cost.h"), vc / "retail_cost.h")
    cp = vc / "amdgpu/liverpool.cpp"
    cache = vc / "buffer_cache/buffer_cache.cpp"
    scheduler = vk / "vk_scheduler.cpp"
    presenter = vk / "vk_presenter.cpp"
    raster = vk / "vk_rasterizer.cpp"
    for unit in (cp, cache, scheduler, presenter, raster):
        unit.write_text('#include "video_core/retail_cost.h"\n' + unit.read_text())

    def before(unit, anchor, code):
        change(unit, anchor, '#ifdef BACHATA_RETAIL_COSTS\n' + code + '\n#endif\n' + anchor)

    before(cp, '    // Register before rechecking. A completion racing registration must',
           '    RetailCost::Sample timing{capacity ? RetailCost::queue_full : RetailCost::drain};')
    before(cp, '            Common::CondvarWait(submit_cv, lk, stoken,',
           '            RetailCost::Sample idle{RetailCost::cp_idle};')
    before(cp, '        if (spider) cp_parking.store(true, std::memory_order_seq_cst);',
           '        RetailCost::Sample parked{RetailCost::park};')
    before(scheduler, '    WaitSubmitted(tick);\n    work_semaphore.Wait(tick);',
           '    RetailCost::Sample timing{RetailCost::timeline};')
    before(scheduler, '        PopPendingOperations();\n        return;\n    }\n    // A Wait/Submit',
           '        if (RetailCost::Active()) ++RetailCost::timeline_queries;')
    before(cache, '    const auto download = staging_pool.Request(total_size_bytes, VideoCore::MemoryType::HostCached);',
           '''    RetailCost::Sample timing{RetailCost::download};
    if (timing.enabled) RetailCost::bytes.fetch_add(total_size_bytes, std::memory_order_relaxed);''')
    before(raster, '        constexpr u64 span=256_KB;',
           '        if (RetailCost::Active()) ++RetailCost::write_faults;')
    before(presenter, '        static bool first=false;\n        if(!first) {first=true;LOG_INFO(Render_Vulkan,"BACHATA_FIRST_GAME_PRESENT_OK");}',
           '''        if (RetailCost::Active()) {
            static std::atomic<u64> observed{};
            const auto n = ++observed;
            if (n % 60 == 0) {
                const auto us = [](const auto& cost) { return cost.ns.load(std::memory_order_relaxed)/1000; };
                LOG_INFO(Render_Vulkan,
                    "BACHATA_RETAIL_COST presented={} cp_idle_us={} park_us={} queue_full_us={} "
                    "drain_us={} timeline_us={} downloads={} download_us={} download_bytes={} "
                    "write_faults={} hot_queries={}",
                    n, us(RetailCost::cp_idle), us(RetailCost::park), us(RetailCost::queue_full),
                    us(RetailCost::drain), us(RetailCost::timeline), RetailCost::download.calls.load(),
                    us(RetailCost::download), RetailCost::bytes.load(), RetailCost::write_faults.load(),
                    RetailCost::timeline_queries.load());
            }
        }''')
