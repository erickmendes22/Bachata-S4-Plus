# SPDX-License-Identifier: GPL-2.0-or-later
"""Apply per-title readback policy after the generic memory and scheduling overlays."""
from pathlib import Path
from port_retail_specific import change


def apply(root):
    src = root / "src"
    settings = src / "core/emulator_settings.h"
    change(settings, '    SETTING_FORWARD(m_gpu, ReadbacksMode, readbacks_mode)', '''    u32 GetReadbacksMode() const;
    void SetReadbacksMode(const u32& value, bool specific = false) {
        m_gpu.readbacks_mode.set(value, specific);
    }''')
    cpp = src / "core/emulator_settings.cpp"
    change(cpp, '#include "emulator_settings.h"', '''#include "emulator_settings.h"
#include "common/bachata_compat_profile.h"

u32 EmulatorSettingsImpl::GetReadbacksMode() const {
    const u32 configured = m_gpu.readbacks_mode.get(m_configMode);
    // Use the Android Ports' buffer policy. Preserve disabled mode and
    // explicit per-game overrides. Never rewrite the user's config.
    if (configured == GpuReadbacksMode::Precise && !m_gpu.readbacks_mode.game_specific_value &&
        (BachataCompat::EldenRing() || BachataCompat::SpiderMan()))
        return GpuReadbacksMode::Relaxed;
    return configured;
}''')
    base = src / 'video_core/texture_cache'
    hdr, tex = base / 'texture_cache.h', base / 'texture_cache.cpp'
    change(hdr, '    std::unordered_set<ImageId> elden_exposure_downloads;', '''    std::vector<ImageId> elden_exposure_downloads;
    struct ExposureSample {
        std::array<float, 2> value{};
        u32 frame{};
        u64 sequence{};
    };
    struct ExposureState {
        std::mutex lock;
        ExposureSample completed;
        std::atomic<u32> pending{};
    };
    std::shared_ptr<ExposureState> exposure_state;
    u64 exposure_sequence{};
    void DownloadEldenExposure();''')
    change(tex, 'TextureCache::~TextureCache() {', '''TextureCache::~TextureCache() {
    if (exposure_state && exposure_state->pending.load()) scheduler.Finish();''')
    old = tex.read_text()
    a = old.index("void TextureCache::QueueEldenExposure(")
    b = old.index("static bool IsSpiderSceneReadbackImage(", a)
    replacements = Path(__file__).with_name("elden_exposure.inc").read_text()
    text = old[:a] + replacements + old[b:]
    text = text.replace('elden_exposure_downloads.erase(image_id);', 'std::erase(elden_exposure_downloads, image_id);')
    tex.write_text('#include "core/debug_state.h"\n' + text)
    change(tex, '    if (spider) {\n        ProcessSpiderLinearDownloads();',
           '''    if (!elden_exposure_downloads.empty()) DownloadEldenExposure();
    if (spider) {
        ProcessSpiderLinearDownloads();''')
    change(tex, '''        const bool exposure = elden_exposure_downloads.contains(image_id);
        const u64 bytes = exposure ? 2 * sizeof(float) :''', '        const u64 bytes =')
    change(tex, 'exposure ? 0 : image.info.pitch', 'image.info.pitch')
    change(tex, 'exposure ? 0 : image.info.size.height', 'image.info.size.height')
    change(tex, '    elden_exposure_downloads.clear();\n    flush();', '    flush();')

    cp = src / 'video_core/amdgpu/liverpool.cpp'
    for name in ('DebugMarkerPush', 'DebugColorMarkerPush', 'DebugMarkerPop'):
        start = 'case PM4CmdNop::PayloadType::' + name + ': {\n'
        change(cp, start + '                    DrainDrawQueue();',
               start + '                    if (!port_registers || guest_markers_enabled) DrainDrawQueue();')

    # FEX CPU faults are serialized via Liverpool. Never capture writes from
    # the command processor, DMA, explicit invalidations, teardown or unmaps.
    folder = src / 'video_core/buffer_cache'
    h, c = folder / 'buffer_cache.h', folder / 'buffer_cache.cpp'
    (folder / 'retail_shadow.h').write_bytes(Path(__file__).with_name('retail_shadow.h').read_bytes())
    change(h, '#include "video_core/buffer_cache/retail_memory.h"',
           '#include "video_core/buffer_cache/retail_memory.h"\n#include "video_core/buffer_cache/retail_shadow.h"')
    change(h, '    SynchronizedRanges gpu_modified_ranges;', '''    SynchronizedRanges gpu_modified_ranges;
    BachataCompat::RetailShadow retail_shadow;
    bool merge_guest_faults{};''')
    change(h, '    void InvalidateMemory(VAddr device_addr, u64 size, bool assume_locks = false);',
           '''    void InvalidateMemory(VAddr device_addr, u64 size, bool assume_locks = false);
    void GuestStore(VAddr address, u64 size);''')
    change(c, '      memory_semaphore{instance} {', '''      memory_semaphore{instance} {
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    merge_guest_faults = (BachataCompat::SpiderMan() || BachataCompat::EldenRing()) &&
                         EmulatorSettings.GetReadbacksMode()==GpuReadbacksMode::Relaxed;
#endif''')
    anchor = 'void BufferCache::InvalidateMemory(VAddr device_addr, u64 size, bool assume_locks) {'
    change(c, anchor, '''void BufferCache::GuestStore(VAddr address, u64 size) {
    if (!merge_guest_faults) return InvalidateMemory(address,size,false);
    memory_tracker->InvalidateRegion(address,size,[this,address,size] {
        liverpool->SendCommand<true>([this,address,size] {
            if (retail_shadow.Capture(*memory,gpu_modified_ranges,address,size))
                memory_tracker->MarkRegionAsCpuModified(address,size);
            else
                ReadMemory(address,size,true,true);
        });
    });
}

''' + anchor)
    raster = src / 'video_core/renderer_vulkan/vk_rasterizer.cpp'
    change(raster,'    buffer_cache.InvalidateMemory(addr, size, assume_locks);',
           '''    if (guest_fault && !assume_locks) buffer_cache.GuestStore(addr,size);
    else buffer_cache.InvalidateMemory(addr, size, assume_locks);''')
    anchor = '    cpu_upload_bytes.fetch_add(total_size_bytes, std::memory_order_relaxed);'
    change(c,anchor,'''#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    // Only compare after all upload pages have their write watchers installed.
    if (merge_guest_faults && !copies.empty() && !retail_shadow.Empty()) {
        const auto ranges=std::move(copies);
        copies.clear();
        total_size_bytes=0;
        for (const auto& range:ranges) {
            retail_shadow.Upload(*memory,gpu_modified_ranges,range.dstOffset,range.size,
                [&](VAddr address,u64 bytes) {
                    copies.emplace_back(total_size_bytes,address,bytes);
                    total_size_bytes+=bytes;
                });
        }
    }
#endif
'''+anchor)
    for start, data in [('reinterpret_cast<VAddr>(dst_addr)', 'download.mapped + (copy.dstOffset-download.offset)'),
                        ('batch.arena->cpu_addr+copy.srcOffset', 'download.mapped+copy.dstOffset-download.offset')]:
        anchor = 'memory->WriteSparseBacking(' + start + ',\n' + (' '*12 if start.startswith('reinterpret') else ' '*16) + data + ',copy.size);'
        change(c,anchor,'''{
#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
            if (merge_guest_faults) retail_shadow.Publish(*memory,'''+start+','+data+''',copy.size);
            else
#endif
            '''+anchor+'''
        }''')
    for start,length in [('device_addr','size'),('page','4096')]:
        anchor='        memory_tracker->UnmarkRegionAsGpuModified('+start+','+length+',false);'
        change(c,anchor,'''#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
        if (merge_guest_faults) retail_shadow.Release('''+start+','+length+''');
#endif
'''+anchor)
    anchor='    memory_tracker->UnmarkRegionAsGpuModified(device_addr, size, false);'
    change(c,anchor,'''#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    if (merge_guest_faults) retail_shadow.Release(device_addr,size);
#endif
'''+anchor)

    kernel = src / 'core/libraries/sysmodule/sysmodule_internal.cpp'
    loader = src / 'core/linker.cpp'
    (kernel.parent / 'retail_boot.h').write_bytes(Path(__file__).with_name('retail_boot.h').read_bytes())
    for path in (kernel,loader):
        change(path,'#include "core/libraries/playgo/bachata_installed_package.h"',
               '#include "core/libraries/sysmodule/retail_boot.h"')
    change(loader, 'm_donor_mspace_active = BachataBoot::InstalledPackageTitle(',
                   'm_donor_mspace_active = BachataBoot::LinkedBoot(')
    change(kernel, '    if (BachataBoot::InstalledPackageTitle(serial)) {',
           '''    BachataBoot::ApplicationModules applications;
    if (BachataBoot::LinkedBoot(serial)) {''')
    text = kernel.read_text()
    a = text.index('        const auto libc = linker->PrepareBootModule(')
    b = text.index('    }\n#endif',a)
    text = text[:a]+'''        applications.Link(*linker,serial,fios,use_hle,preload,[&](s32 libc,s32 fios_handle) {
            LOG_INFO(Lib_SysModule, "BACHATA_DONOR_LINKED_BOOT libc={} fios={} forced_hle={}",
                     libc, fios_handle, use_hle);
        });
'''+text[b:]
    a = text.index('    return ORBIS_OK;',text.index('s32 preloadModulesForLibkernel()'))
    kernel.write_text(text[:a]+'''#ifdef SHADPS4_ENABLE_FEX_GUEST_CPU
    if (applications.count) {
        applications.Start(*Common::Singleton<Core::Linker>::Instance(),
            [](const char* path,s32 handle,int result) {
                LOG_INFO(Lib_SysModule, "BACHATA_APP_MODULE path={} handle={} result={}",path,handle,result);
            });
    }
#endif
'''+text[a:])

    import port_retail_tracker
    port_retail_tracker.apply(src)

    drive = 'drive_linked_modules.h'
    (kernel.parent / drive).write_bytes(Path(__file__).with_name(drive).read_bytes())
    link_h = src / 'core/linker.h'
    change(link_h, '#include "core/module.h"',
           '#include "core/module.h"\n#include "core/libraries/sysmodule/drive_linked_modules.h"')
    change(link_h, '    explicit Linker();',
           '    BachataBoot::DriveModules drive_modules;\n    explicit Linker();')
    anchor='    s32 ret = module->Start(args, argp, param);'
    change(src / 'core/linker.cpp',anchor,anchor+'\n    if (prepared) drive_modules.CompleteBoot(handle,ret);')
    process = src / 'core/libraries/kernel/process.cpp'
    change(process, '#include "core/linker.h"',
           '#include "core/linker.h"\n#include "common/bachata_compat_profile.h"')
    start='s32 PS4_SYSV_ABI sceKernelLoadStartModule('
    change(process,start,'''static s32 PS4_SYSV_ABI DriveStopModule(s32 handle,u64 args,const void* argp,
                                       u32 flags,const void* options,s32*) {
    return Common::Singleton<Core::Linker>::Instance()->drive_modules.Stop(handle,args,argp,flags,options);
}

'''+start)
    anchor='    LOG_INFO(Lib_Kernel, "called filename = {}, args = {}", moduleFileName, args);'
    change(process, anchor, '''    if (BachataCompat::Driveclub() && Common::Singleton<Core::Linker>::Instance()->drive_modules.Active()) {
        auto* owner=Common::Singleton<Core::Linker>::Instance();
        return owner->drive_modules.Load(moduleFileName,args,argp,flags,pOpt,pRes,
            [owner](std::string_view path,u64 bytes,const void* data,int* result) {
                return owner->LoadAndStartModule(std::filesystem::path(path),bytes,data,result);
            });
    }
'''+anchor)
    anchor='    LIB_FUNCTION("wzvqT4UqKX8", "libkernel", 1, "libkernel", sceKernelLoadStartModule);'
    change(process,anchor,anchor+'''
    if (BachataCompat::Driveclub()) {
        LIB_FUNCTION("QKd0qM58Qes", "libkernel", 1, "libkernel", DriveStopModule);
    }''')

    # Match the two Ports' graphics decode policy. An IB enters the same guarded
    # decode loop (including OrderGuestRead); it is not a recorder hand-off.
    cp = src / 'video_core/amdgpu/liverpool.cpp'
    anchor='    const bool port_registers = BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial());'
    change(cp,anchor,anchor+'''
    const bool pipelined_control = BachataCompat::EldenRing() || BachataCompat::SpiderMan();''')
    anchor='''            switch(opcode) {
            case PM4ItOpcode::Nop:'''
    change(cp,anchor,'''            switch(opcode) {
            case PM4ItOpcode::AcquireMem:
            case PM4ItOpcode::PfpSyncMe:
            case PM4ItOpcode::IncrementDeCounter:
            case PM4ItOpcode::IndirectBuffer:
                if (!pipelined_control) DrainDrawQueue();
                break;
            case PM4ItOpcode::WaitOnCeCounter:
                if (!pipelined_control || (cblock.ce_count <= cblock.de_count &&
                    (has_ce_commands || !BachataCompat::EldenRing()))) DrainDrawQueue();
                break;
            case PM4ItOpcode::WaitRegMem:
                if (pipelined_control && packet.size_bytes() == sizeof(PM4CmdWaitRegMem)) {
                    const auto* wait = reinterpret_cast<const PM4CmdWaitRegMem*>(header);
                    if (wait->mem_space.Value() == PM4CmdWaitRegMem::MemSpace::Memory)
                        OrderGuestRead(wait->Address<VAddr>(),sizeof(u32));
                    // Consume a satisfied predicate once. Retesting after a producer
                    // resets the label would wait on the next generation.
                    if (wait->Test(regs.reg_array)) {
                        dcb = dcb.subspan(packet.size());
                        continue;
                    }
                }
                DrainDrawQueue();
                break;
            case PM4ItOpcode::Nop:''')

    # Spider's priority waiter may outlive the draw thread. Retire guest-visible
    # bytes and labels only on the command owner, after its own timeline check.
    gpu = src / "video_core"
    lp = gpu / "amdgpu/liverpool.cpp"
    lh = gpu / "amdgpu/liverpool.h"
    vk = gpu / "renderer_vulkan"
    change(lh, "    std::atomic<u32> cp_fence_epoch{};", """    struct FenceWake {
        std::mutex guard;
        bool live{true};
    };
    std::shared_ptr<FenceWake> fence_wake = std::make_shared<FenceWake>();
    std::atomic<u32> cp_fence_epoch{};""")
    change(lh, "    void DrainDrawQueue();", """    void DrainDrawQueue();
    void WakeOnSpiderCompletion(u64 tick);""")
    change(lp, "Liverpool::~Liverpool() {", """Liverpool::~Liverpool() {
    {
        std::scoped_lock lock{fence_wake->guard};
        fence_wake->live=false;
    }""")
    change(lp, "void Liverpool::ProcessCommands() {", """void Liverpool::WakeOnSpiderCompletion(u64 tick) {
    rasterizer->GetScheduler().DeferPriorityAt(tick,[this, state=fence_wake] {
        std::scoped_lock lifetime{state->guard};
        if (!state->live) return;
        cp_fence_epoch.fetch_add(1,std::memory_order_seq_cst);
        if (cp_parking.load(std::memory_order_seq_cst)) {
            std::scoped_lock lock{submit_mutex};
            submit_cv.notify_all();
        }
    });
}

void Liverpool::ProcessCommands() {""")
    change(vk / "vk_scheduler.h", """        {
            std::unique_lock lk(priority_pending_ops_mutex);
            priority_pending_ops.emplace(std::move(func), CurrentTick());""", """        DeferPriorityAt(CurrentTick(),std::move(func));
    }
    void DeferPriorityAt(u64 tick, Common::UniqueFunction<void>&& func) {
        {
            std::unique_lock lk(priority_pending_ops_mutex);
            priority_pending_ops.emplace(std::move(func), tick);""")
    change(vk / "vk_rasterizer.cpp", "    if (tick) scheduler.Flush();", """    if (tick) {
        scheduler.Flush();
        liverpool->WakeOnSpiderCompletion(*tick);
    }""")
    change(tex, "download_images.size() != 1 || (early && spider_scene_readback.staging.buffer)",
           "download_images.size() != 1")
    change(tex, "staged.staging.buffer && staged.tick < scheduler.CurrentTick() &&",
           "staged.staging.buffer && (early || staged.tick < scheduler.CurrentTick()) &&")
    # Short handoffs stay runnable. Don't spin on a full ring or a deep drain.
    change(lp, "    // Register before rechecking. A completion racing registration must", """    if (!capacity && draw_mask>=1023 && draw_head-recorded_draws.load(std::memory_order_acquire)<16) {
        const auto deadline=std::chrono::steady_clock::now()+std::chrono::microseconds(50);
        do {
            for (unsigned n=0;n<32;++n) {
                if (recorded_draws.load(std::memory_order_acquire)>=target) return;
#if defined(__aarch64__)
                asm volatile("yield");
#endif
            }
        } while (std::chrono::steady_clock::now()<deadline);
    }
    // Register before rechecking. A completion racing registration must""")

    import shutil
    shutil.copyfile(Path(__file__).with_name("retail_hints.h"), src/"common/retail_hints.h")
    thread = src/"common/thread.cpp"
    change(thread, '#include "common/thread.h"', '#include "common/thread.h"\n#include "common/retail_hints.h"')
    emulator = src/"emulator.cpp"
    change(emulator, '#include "common/thread.h"', '#include "common/thread.h"\n#include "common/retail_hints.h"')
    change(emulator, '    game_info.game_serial = id;', '''    game_info.game_serial = id;
#ifdef __ANDROID__
    RetailHints::Select(id);
#endif''')
    change(emulator, '    Common::SetCurrentThreadName("shadPS4:Main");', '''#ifdef __ANDROID__
    RetailHints::Select({});
#endif
    Common::SetCurrentThreadName("shadPS4:Main");''')
    change(thread, '!(BachataCompat::SpiderMan() || BachataCompat::EldenRing())',
           'RetailHints::Current() == RetailHints::Profile::Off')
    change(thread, '    ApplyDaedalusRenderAffinity(name);', '''    ApplyDaedalusRenderAffinity(name);
    RetailHints::Name(name);''')
    presenter=vk/"vk_presenter.cpp"
    change(presenter, '#include "video_core/retail_cost.h"', '''#include "video_core/retail_cost.h"
#include "common/retail_hints.h"
#include "common/bachata_compat_profile.h"''')
    change(presenter, '    if(presented && !is_reusing_frame && is_game_frame) {',
           '''    if(presented && !is_reusing_frame && is_game_frame) {
#ifdef __ANDROID__
        if (RetailHints::Current() != RetailHints::Profile::Off) RetailHints::State().Frame();
#endif''')
    from port_retail_residency import apply as residency
    residency(src)
