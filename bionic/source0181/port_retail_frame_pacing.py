"""Keep Daedalus guest vblank, host pacing and movie cadence together."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    src = root / "src"
    pacing = Path(__file__).parent / "retail_renderer/retail_frame_pacing.h"
    shutil.copyfile(pacing, src / "common" / pacing.name)

    def edit(name, old, new, count=1):
        path = src / name
        code = path.read_text()
        if code.count(old) != count:
            raise ValueError(f"Retail frame pacing anchor changed in {name}: {old[:90]!r}")
        path.write_text(code.replace(old, new))

    window = "sdl_window.cpp"
    edit(window, '#include "core/emulator_settings.h"',
         '#include "core/emulator_settings.h"\n'
         '#include "common/bachata_compat_profile.h"\n'
         '#include "common/retail_frame_pacing.h"')
    edit(window, "    SDL_SyncWindow(window);", """    SDL_SyncWindow(window);
    const bool fast_vblank = BachataCompat::SpiderMan() || BachataCompat::EldenRing();
    const auto* pacing_mode = fast_vblank
        ? SDL_GetCurrentDisplayMode(SDL_GetDisplayForWindow(window)) : nullptr;
    Common::RetailFramePacing::Configure(fast_vblank, pacing_mode ? pacing_mode->refresh_rate : 0.0f);""")

    decode = "core/libraries/videodec/videodec2.cpp"
    edit(decode, '#include "core/libraries/videodec/videodec2.h"',
         '#include "core/libraries/videodec/videodec2.h"\n#include "common/retail_frame_pacing.h"')
    edit(decode, "    return decoder->Decode(*input_data, *frame_buffer, *output_info);",
         "    Common::RetailFramePacing::NoteMovieFrame();\n"
         "    return decoder->Decode(*input_data, *frame_buffer, *output_info);")

    driver = "core/libraries/videoout/driver.cpp"
    edit(driver, '#include "common/order_frame_pacing.h"',
         '#include "common/order_frame_pacing.h"\n#include "common/retail_frame_pacing.h"')
    edit(driver, """    const std::chrono::nanoseconds vblank_period(1000000000 /
                                                 EmulatorSettings.GetVblankFrequency());""",
         """    const u32 retail_limit = Common::RetailFramePacing::FrameLimit();
    const auto current_limit = [retail_limit]() {
        return retail_limit ? retail_limit : Common::OrderFramePacing::FrameLimit();
    };
    const u32 vblank_hz = retail_limit ? Common::RetailFramePacing::FastVblankHz
                                      : EmulatorSettings.GetVblankFrequency();
    const std::chrono::nanoseconds vblank_period(1000000000 / vblank_hz);
    if (retail_limit) {
        LOG_INFO(Lib_VideoOut, "Daedalus timing: guest vblank {} Hz, host limit {} FPS",
                 vblank_hz, retail_limit);
    }""")
    edit(driver, "    u32 frame_limit = Common::OrderFramePacing::FrameLimit();",
         "    u32 frame_limit = current_limit();")
    edit(driver, "    auto next_flip = std::chrono::steady_clock::now();",
         """    auto next_flip = std::chrono::steady_clock::now();
    auto next_movie_vblank = next_flip;
    const auto advance_slot = [&](auto now) {
        next_flip = retail_limit ? Common::RetailFramePacing::NextFlip(next_flip, now, frame_period)
                                 : std::max(next_flip + frame_period, now - frame_period);
    };""")
    edit(driver, "const u32 limit = Common::OrderFramePacing::FrameLimit();",
         "const u32 limit = current_limit();")
    edit(driver, "        const bool flip_slot = !frame_limit || now >= next_flip;",
         """        const bool movie = retail_limit && Common::RetailFramePacing::MovieActive(now);
        if (movie) {
            if (now + vblank_period / 2 < next_movie_vblank) {
                timer.End();
                continue;
            }
            constexpr auto movie_period = Common::RetailFramePacing::MovieVblankPeriod;
            next_movie_vblank = std::max(next_movie_vblank + movie_period, now - movie_period);
        }
        const bool flip_slot = movie || !frame_limit || now >= next_flip;""")
    edit(driver, "                next_flip = std::max(next_flip + frame_period, now - frame_period);",
         "                advance_slot(now);", count=2)
    edit(driver, """        if (!frame_limit || main_port.flip_rate.load(std::memory_order_relaxed) != 0) {
            timer.End();""", """        if (!frame_limit || main_port.flip_rate.load(std::memory_order_relaxed) != 0 || movie) {
            timer.End();""")
    edit(driver, "while (!token.stop_requested() && Common::OrderFramePacing::FrameLimit() &&",
         "while (!token.stop_requested() && current_limit() &&")
    edit(driver, "if (token.stop_requested() || !Common::OrderFramePacing::FrameLimit() ||",
         "if (token.stop_requested() || !current_limit() ||", count=2)
