"""Adapt the TLOU, DRIVECLUB, Elden and Spider draw pipe publication to owned FEX slots."""
from pathlib import Path


def apply(root: Path):
    base = root / "src/video_core/amdgpu"
    cpp, header = base / "liverpool.cpp", base / "liverpool.h"

    def replace(file, old, new, n=1):
        text = file.read_text()
        if text.count(old) != n:
            raise RuntimeError((file, old, text.count(old)))
        file.write_text(text.replace(old, new))

    replace(header, "    u64 draw_head{},draw_tail{};", """    // One CP producer and one recording consumer. Only the owner touches
    // its local cursor. Notifications use the same SC order as publication.
    u64 draw_head{},draw_tail{};
    alignas(64) std::atomic<u64> published_draws{};
    std::atomic<bool> draw_sleeping{};
    alignas(64) std::atomic<u64> cp_wait_ticket{};
    bool retail_publication{};
    void CommitDraw();
    void WaitDrawTicket(u64 target, bool capacity);""")
    replace(cpp, "        draw_worker.request_stop();", """        std::unique_lock stop_lock{draw_mutex};
        draw_worker.request_stop();
        stop_lock.unlock();""")
    replace(cpp, "    draw_worker=std::jthread(", """    retail_publication=BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial());
    draw_worker=std::jthread(""")
    replace(cpp, """        std::unique_lock lk{draw_mutex};
        draw_cv.wait(lk,[&]{return draw_head!=draw_tail||stop.stop_requested();});
        if(draw_head==draw_tail)break;
        auto& op=draw_ring[draw_tail%DrawQueueCapacity];
        lk.unlock();""", """        if (retail_publication) {
            if (published_draws.load(std::memory_order_acquire)==draw_tail) {
                std::unique_lock lk{draw_mutex};
                draw_sleeping.store(true,std::memory_order_seq_cst);
                draw_cv.wait(lk,[&]{
                    return published_draws.load(std::memory_order_seq_cst)!=draw_tail ||
                           stop.stop_requested();
                });
                draw_sleeping.store(false,std::memory_order_seq_cst);
                if (published_draws.load(std::memory_order_acquire)==draw_tail) break;
            }
        } else {
            std::unique_lock lk{draw_mutex};
            draw_cv.wait(lk,[&]{return draw_head!=draw_tail||stop.stop_requested();});
            if(draw_head==draw_tail)break;
        }
        auto& op=draw_ring[draw_tail%DrawQueueCapacity];""")
    replace(cpp, """        lk.lock();
        ++draw_tail;
        recorded_draws.store(draw_tail, std::memory_order_release);
        lk.unlock();
        draw_cv.notify_all();""", """        if (retail_publication) {
            recorded_draws.store(++draw_tail,std::memory_order_seq_cst);
            const auto target=cp_wait_ticket.load(std::memory_order_seq_cst);
            if (target && (draw_mask<1023 || target==draw_tail)) {
                std::scoped_lock lk{draw_mutex};
                draw_cv.notify_all();
            }
        } else {
            std::scoped_lock lk{draw_mutex};
            recorded_draws.store(++draw_tail,std::memory_order_release);
            draw_cv.notify_all();
        }""")
    anchor = "void Liverpool::WaitDrawProgress("
    replace(cpp, anchor, """void Liverpool::CommitDraw() {
    published_draws.store(draw_head,std::memory_order_seq_cst);
    if (draw_sleeping.load(std::memory_order_seq_cst)) {
        std::scoped_lock lk{draw_mutex};
        draw_cv.notify_all();
    }
}

void Liverpool::WaitDrawTicket(u64 target, bool capacity) {
    if (recorded_draws.load(std::memory_order_acquire)>=target) return;
    // Register before rechecking. A completion racing registration must
    // either be visible to the predicate or observe the registered waiter.
    std::unique_lock lk{draw_mutex};
    cp_wait_ticket.store(target,std::memory_order_seq_cst);
    Common::BachataProgress::WaitOnce(draw_cv,lk,
        [&]{return recorded_draws.load(std::memory_order_seq_cst)>=target;},
        [&]{
            (void)capacity;
            LOG_WARNING(Render_Vulkan,"BACHATA_GPU_WAIT capacity={} target={} recorded={}",
                        capacity,target,recorded_draws.load(std::memory_order_acquire));
        });
    cp_wait_ticket.store(0,std::memory_order_seq_cst);
}
""" + anchor)
    replace(cpp, """    {
        std::unique_lock lk{draw_mutex};
        WaitDrawProgress(lk,true);""", """    if (retail_publication) {
        WaitDrawTicket(draw_head,false);
    } else {
        std::unique_lock lk{draw_mutex};
        WaitDrawProgress(lk,true);""")
    replace(cpp, "    std::unique_lock lk{draw_mutex};\n    Common::BachataProgress::WaitOnce(draw_cv, lk, [&]{ return draw_tail >= ticket; },",
            """    if (retail_publication) {
        WaitDrawTicket(ticket,false);
        PruneDrawWrites();
        return;
    }
    std::unique_lock lk{draw_mutex};
    Common::BachataProgress::WaitOnce(draw_cv, lk, [&]{ return draw_tail >= ticket; },""")
    replace(cpp, """    std::unique_lock lk{draw_mutex};
    WaitDrawProgress(lk,false);""", """    std::unique_lock lk{draw_mutex,std::defer_lock};
    if (retail_publication) {
        if (draw_head>=DrawQueueCapacity) WaitDrawTicket(draw_head-DrawQueueCapacity+1,true);
    } else {
        lk.lock();
        WaitDrawProgress(lk,false);
    }""", 2)
    replace(cpp, '    lk.unlock();draw_cv.notify_one();',
            '''    if (retail_publication) CommitDraw();
    else { lk.unlock();draw_cv.notify_one(); }''', 2)

    # The Port's 16 MiB byte ring can still hold 952 packets at submission end
    # in the Elden capture. FEX uses typed slots, allocated only for active pipes.
    replace(header, '    std::array<DrawPacket,DrawQueueCapacity> draw_ring{};',
            '''    std::vector<DrawPacket> draw_ring;
    u32 draw_mask{DrawQueueCapacity-1};''')
    anchor='    retail_publication=BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial());'
    replace(cpp,anchor,anchor+'''
    const auto& title=Common::ElfInfo::Instance().GameSerial();
    constexpr u32 large_capacity=1024;
    static_assert(std::has_single_bit(large_capacity) && std::has_single_bit(DrawQueueCapacity));
    const u32 slots=BachataCompat::IsEldenRing(title) || BachataCompat::IsSpiderMan(title)
        ? large_capacity : DrawQueueCapacity;
    draw_ring=std::vector<DrawPacket>(slots);
    draw_mask=slots-1;''')
    replace(cpp,'draw_tail%DrawQueueCapacity','draw_tail & draw_mask',2)
    replace(cpp,'draw_head%DrawQueueCapacity','draw_head & draw_mask',2)
    replace(cpp,'if (draw_head>=DrawQueueCapacity) WaitDrawTicket(draw_head-DrawQueueCapacity+1,true);',
            'if (draw_head>draw_mask) WaitDrawTicket(draw_head-draw_mask,true);',2)
    replace(cpp,'draw_head-draw_tail<DrawQueueCapacity','draw_head-draw_tail<=draw_mask')
