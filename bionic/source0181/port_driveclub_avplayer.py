"""Connect DRIVECLUB's registered AVPlayer, file input and intro pacing to FEX."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    src = root / "src"
    libraries = src / "core/libraries"
    player = libraries / "avplayer"
    shutil.copyfile(Path(__file__).with_name("driveclub") / "intro_pacing.h",
                    src / "common/driveclub_intro_pacing.h")

    def edit(file: Path, old: str, new: str) -> None:
        contents = file.read_text()
        if contents.count(old) != 1:
            raise ValueError(f"DRIVECLUB AVPlayer anchor changed in {file.name}: {old[:90]!r}")
        file.write_text(contents.replace(old, new))

    edit(libraries / "libs.cpp", '#include "common/elf_info.h"',
         '#include "common/bachata_title_ids.h"\n#include "common/elf_info.h"')
    edit(libraries / "libs.cpp", """            FontFt::RegisterLib(sym);
        }
        // BACHATA_FIOS2_EARLY_HLE_READY""", """            FontFt::RegisterLib(sym);
        }
        if (BachataCompat::IsDriveclub(game_info->GameSerial()) &&
            !std::filesystem::exists(game_specific_modules_path / "libSceAvPlayer.sprx")) {
            AvPlayer::RegisterLib(sym);
        }
        // BACHATA_FIOS2_EARLY_HLE_READY""")
    include = '#include "common/assert.h"'
    edit(player / "avplayer_source.h", include,
         include + '\n#include "common/driveclub_intro_pacing.h"')
    edit(player / "avplayer_source.h", "    bool m_use_vdec2 = false;",
         """    bool m_use_vdec2 = false;
    bool m_is_driveclub_intro{};
    Common::DriveclubIntro::Playback m_intro_pacing;""")

    source = player / "avplayer_source.cpp"
    edit(source, '#include "common/alignment.h"',
         '#include <cstdlib>\n\n#include "common/alignment.h"\n#include "common/bachata_compat_profile.h"')
    edit(source, '#include "core/libraries/avplayer/avplayer_file_streamer.h"',
         '#include "core/libraries/avplayer/avplayer_file_streamer.h"\n'
         '#include "core/libraries/avplayer/avplayer_handle_streamer.h"\n'
         '#include "core/libraries/avplayer/avplayer_path.h"')
    edit(source, """    AVFormatContext* context = avformat_alloc_context();
    if (init_data.file_replacement.open != nullptr) {""", """    AVFormatContext* context = avformat_alloc_context();
    if (!context) return false;
    const bool driveclub = BachataCompat::Driveclub();
    if (init_data.file_replacement.open != nullptr) {""")
    edit(source, """        if (!m_up_data_streamer->Init(path)) {
            LOG_ERROR(Lib_AvPlayer, "Guest file streamer failed to open {}", path);
            return false;
        }
        context->pb = m_up_data_streamer->GetContext();""", """    } else if (driveclub) {
        auto* mounts = Common::Singleton<Core::FileSys::MntPoints>::Instance();
        const auto mounted_path = AvPlayerNormalizeGuestPath(path);
        m_up_data_streamer = std::make_unique<AvPlayerHandleStreamer>(mounts->Open(mounted_path));
    }
    if (m_up_data_streamer) {
        if (!m_up_data_streamer->Init(path)) {
            LOG_ERROR(Lib_AvPlayer, "Guest file streamer failed to open {}", path);
            avformat_free_context(context);
            m_up_data_streamer.reset();
            return false;
        }
        context->pb = m_up_data_streamer->GetContext();
        context->flags |= AVFMT_FLAG_CUSTOM_IO;""")
    edit(source, """        if (AVPLAYER_IS_ERROR(avformat_open_input(&context, nullptr, nullptr, nullptr))) {
            return false;
        }""", """        if (AVPLAYER_IS_ERROR(avformat_open_input(&context, nullptr, nullptr, nullptr))) {
            m_up_data_streamer.reset();
            return false;
        }""")
    edit(source, """    m_avformat_context = AVFormatContextPtr(context, &ReleaseAVFormatContext);
    return true;""", """    m_avformat_context = AVFormatContextPtr(context, &ReleaseAVFormatContext);
    const auto* pacing = std::getenv("BB_INTRO_PACING");
    m_is_driveclub_intro = driveclub && Common::DriveclubIntro::IsIntro(path) &&
                           (!pacing || pacing[0] != '0');
    return true;""")
    edit(source, """    m_start_time = std::chrono::high_resolution_clock::now();
    return true;""", """    m_start_time = std::chrono::high_resolution_clock::now();
    m_intro_pacing.SetActive(m_is_driveclub_intro && m_video_stream_index.has_value());
    return true;""")
    edit(source, """bool AvPlayerSource::Stop() {
    std::unique_lock lock(m_state_mutex);""", """bool AvPlayerSource::Stop() {
    m_intro_pacing.SetActive(false);
    std::unique_lock lock(m_state_mutex);""")
    edit(source, """    if (m_up_data_streamer) {
        m_up_data_streamer->Reset();
    }

    m_video_decoder_thread.Stop();
    m_audio_decoder_thread.Stop();
    m_demuxer_thread.Stop();""", """    m_video_decoder_thread.Stop();
    m_audio_decoder_thread.Stop();
    m_demuxer_thread.Stop();

    if (m_up_data_streamer) {
        m_up_data_streamer->Reset();
    }""")
    edit(source, """void AvPlayerSource::Pause() {
    m_pause_time""", """void AvPlayerSource::Pause() {
    m_intro_pacing.SetActive(false);
    m_pause_time""")
    edit(source, """    m_pause_duration += std::chrono::high_resolution_clock::now() - m_pause_time;
    m_is_paused = false;""", """    m_pause_duration += std::chrono::high_resolution_clock::now() - m_pause_time;
    m_is_paused = false;
    m_intro_pacing.SetActive(m_is_driveclub_intro && m_video_stream_index.has_value() &&
                            m_start_time.has_value());""")
    edit(source, """    return !m_is_eof || m_audio_packets.Size() != 0 || m_video_packets.Size() != 0 ||
           m_video_frames.Size() != 0 || m_audio_frames.Size() != 0;""", """    const bool active = !m_is_eof || m_audio_packets.Size() != 0 || m_video_packets.Size() != 0 ||
                        m_video_frames.Size() != 0 || m_audio_frames.Size() != 0;
    if (!active) m_intro_pacing.SetActive(false);
    return active;""")

    impl = player / "avplayer_impl.cpp"
    edit(impl, """AvPlayer::~AvPlayer() {
    if (m_file_read_bounce""", """AvPlayer::~AvPlayer() {
    // The source and its decoder threads can still use the file callbacks.
    m_state.reset();
    if (m_file_read_bounce""")
    edit(impl, """    if (IsGuestCallback(open)) {
        const auto normalized""", """    if (IsGuestCallback(open)) {
        self->m_file_cache.clear();
        self->m_file_cache_ready = false;
        const auto normalized""")
    for name in ("avplayer_file_streamer.cpp", "avplayer_handle_streamer.cpp"):
        streamer = player / name
        edit(streamer, "        avio_context_free(&m_avio_context);",
             "        av_freep(&m_avio_context->buffer);\n        avio_context_free(&m_avio_context);")
        edit(streamer,
             "    const auto avio_buffer = reinterpret_cast<u8*>(av_malloc(AVPLAYER_AVIO_BUFFER_SIZE));",
             """    const auto avio_buffer = reinterpret_cast<u8*>(av_malloc(AVPLAYER_AVIO_BUFFER_SIZE));
    if (!avio_buffer) return false;""")
        if name == "avplayer_file_streamer.cpp":
            edit(streamer, """&AvPlayerFileStreamer::Seek);
    return true;""", """&AvPlayerFileStreamer::Seek);
    if (!m_avio_context) av_free(avio_buffer);
    return m_avio_context != nullptr;""")
        else:
            edit(streamer, """/*write_packet=*/nullptr, &AvPlayerHandleStreamer::Seek);
    return m_avio_context""", """/*write_packet=*/nullptr, &AvPlayerHandleStreamer::Seek);
    if (!m_avio_context) av_free(avio_buffer);
    return m_avio_context""")
    handle = player / "avplayer_handle_streamer.cpp"
    edit(player / "avplayer_file_streamer.cpp", "    // avio_buffer is deallocated in `avio_context_free`\n", "")
    edit(handle, "#include <algorithm>", "#include <algorithm>\n#include <limits>")
    edit(handle, "    m_file_size = m_handle->Size();",
         """    m_file_size = m_handle->Size();
    if (m_file_size > static_cast<u64>(std::numeric_limits<s64>::max())) return false;""")
    edit(handle, """    if (self->m_position + static_cast<u64>(size) > self->m_file_size) {
        size = static_cast<s32>(self->m_file_size - self->m_position);
    }
    self->m_handle->Seek(static_cast<s64>(self->m_position), Common::FS::SeekOrigin::SetOrigin);
    const s64 got = self->m_handle->Read(buffer, static_cast<u64>(size));
    if (got <= 0) {
        return AVERROR_EOF;
    }""", """    if (size <= 0) return AVERROR(EINVAL);
    const u64 bytes = std::min(static_cast<u64>(size), self->m_file_size - self->m_position);
    const s64 got = self->m_handle->Read(buffer, bytes);
    if (got <= 0 || static_cast<u64>(got) > bytes) return AVERROR(EIO);""")
    edit(handle, """    u64 new_pos = self->m_position;
    if (base == SEEK_SET) {
        new_pos = static_cast<u64>(std::max<s64>(0, offset));
    } else if (base == SEEK_CUR) {
        new_pos = static_cast<u64>(std::max<s64>(0, static_cast<s64>(self->m_position) + offset));
    } else if (base == SEEK_END) {
        new_pos = static_cast<u64>(std::max<s64>(0, static_cast<s64>(self->m_file_size) + offset));
    } else {
        return -1;
    }
    new_pos = std::min(new_pos, self->m_file_size);
    self->m_position = new_pos;""", """    u64 new_pos{};
    switch (base) {
    case SEEK_SET: break;
    case SEEK_CUR: new_pos = self->m_position; break;
    case SEEK_END: new_pos = self->m_file_size; break;
    default: return AVERROR(EINVAL);
    }
    if (offset < 0) {
        const u64 distance = static_cast<u64>(-(offset + 1)) + 1;
        new_pos -= std::min(new_pos, distance);
    } else {
        new_pos += std::min(static_cast<u64>(offset), self->m_file_size - new_pos);
    }
    if (!self->m_handle->Seek(static_cast<s64>(new_pos), Common::FS::SeekOrigin::SetOrigin)) {
        return AVERROR(EIO);
    }
    self->m_position = new_pos;""")

    output = libraries / "videoout/driver.cpp"
    edit(output, '#include "common/order_frame_pacing.h"',
         '#include "common/driveclub_intro_pacing.h"\n#include "common/order_frame_pacing.h"')
    edit(output, """        return retail_limit ? retail_limit : Common::OrderFramePacing::FrameLimit();
    };
    const u32 vblank_hz""", """        const auto limit = retail_limit ? retail_limit : Common::OrderFramePacing::FrameLimit();
        return Common::DriveclubIntro::EffectiveLimit(limit);
    };
    const auto current_flip_rate = [this] {
        return Common::DriveclubIntro::Active() ? 0u :
               u32(main_port.flip_rate.load(std::memory_order_relaxed));
    };
    const u32 vblank_hz""")
    contents = output.read_text()
    begin = contents.index("    while (!token.stop_requested()) {\n        if (const u32 limit = current_limit();")
    rebased = contents[begin:].replace("next_flip = std::chrono::steady_clock::now();",
                                      """next_flip = std::chrono::steady_clock::now();
            if (Common::DriveclubIntro::Active()) next_flip += frame_period;""", 1)
    if rebased.count("main_port.flip_rate.load(std::memory_order_relaxed)") != 5:
        raise ValueError("DRIVECLUB intro flip pacing anchors changed")
    rebased = rebased.replace("main_port.flip_rate.load(std::memory_order_relaxed)", "current_flip_rate()")
    output.write_text(contents[:begin] + rebased)
