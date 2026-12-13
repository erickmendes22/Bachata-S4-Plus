    // The process shares physical RAM with the GPU. Driver heap usage includes
    // non-texture allocations, so compare to a live budget in the same domain.
    const auto serial=Common::ElfInfo::Instance().GameSerial();
    const bool retail=BachataCompat::IsRetailPort(serial);
    const bool drive=BachataCompat::IsDriveclub(serial);
    const bool spider=BachataCompat::IsSpiderMan(serial);
    const auto now=std::chrono::steady_clock::now();
    if (retail) {
        if (!drive && now>=retail_gc.next_sample) {
            retail_gc.SampleRam(RetailGc::Read(),total_used_memory);
            retail_gc.next_sample=now+std::chrono::seconds(2);
        }
        const bool retain=spider && !retail_gc.tight;
        if (retain && now<retail_gc.next_scan && total_used_memory<critical_gc_memory) return;
        if (retain) retail_gc.next_scan=now+std::chrono::milliseconds(100);
        if (instance.CanReportMemoryUsage()) {
            total_used_memory=instance.GetDeviceMemoryUsage();
            const u64 budget=drive || !retail_gc.current ? instance.GetDeviceMemoryBudgetNow()
                                                         : retail_gc.current;
            if (budget) {
                trigger_gc_memory=budget/10*7;
                pressure_gc_memory=budget/100*85;
                critical_gc_memory=budget/100*95;
            }
        }
        if (!drive) retail_gc.Record(std::chrono::duration_cast<std::chrono::seconds>(
            now.time_since_epoch()).count(),gc_tick);
        if (retain && total_used_memory>=pressure_gc_memory) {
            const u64 target=total_used_memory>=critical_gc_memory ? UINT64_MAX :
                             total_used_memory-pressure_gc_memory+32*RetailGc::MiB;
            if (runtime.GetStagingPool().TrimForTexturePressure(target) &&
                instance.CanReportMemoryUsage()) total_used_memory=instance.GetDeviceMemoryUsage();
        }
    }
