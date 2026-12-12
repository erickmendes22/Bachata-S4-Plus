"""Exercise the effective AVPlayer mount adapter, lifetime and Driveclub intro cap."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--driveclub-port", type=Path)
    args = parser.parse_args()
    src = args.source.resolve() / "src"
    libs = src / "core/libraries"
    player = libs / "avplayer"
    entry = (libs / "libs.cpp").read_text()
    assert re.search(r'IsDriveclub\(game_info->GameSerial\(\)\) &&\s+'
                     r'!std::filesystem::exists\(game_specific_modules_path / "libSceAvPlayer.sprx"\)\) \{\s+'
                     r'AvPlayer::RegisterLib\(sym\);', entry)
    exports = (player / "avplayer.cpp").read_text()
    if args.driveclub_port:
        donor = (args.driveclub_port / "gpu/shadps4/core/libraries/avplayer/avplayer.cpp").read_text()
        pattern = r'(?m)^\s+LIB_FUNCTION\("([^"]+)", "libSceAvPlayer"'
        assert set(re.findall(pattern, donor)) <= set(re.findall(pattern, exports))
    source = (player / "avplayer_source.cpp").read_text()
    start = source.index("bool AvPlayerSource::Init(")
    init = source[start:source.index("\nbool AvPlayerSource::FindStreamInfo", start)]
    assert init.index("init_data.file_replacement.open != nullptr") < init.index("else if (driveclub)")
    assert "AvPlayerNormalizeGuestPath(path)" in init
    assert "AvPlayerHandleStreamer>(mounts->Open(mounted_path))" in init
    assert init.index("AVFMT_FLAG_CUSTOM_IO") < init.index("avformat_open_input")
    assert "m_intro_pacing.SetActive(m_is_driveclub_intro" in source
    assert source.index("m_demuxer_thread.Stop();") < source.index("m_up_data_streamer->Reset();")
    impl = (player / "avplayer_impl.cpp").read_text()
    assert "AvPlayer::~AvPlayer() {\n    // The source and its decoder threads can still use the file callbacks.\n    m_state.reset();" in impl
    output = (libs / "videoout/driver.cpp").read_text()
    assert "DriveclubIntro::EffectiveLimit(limit)" in output and "1000000000 / vblank_hz" in output

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for name, text in SHIMS.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        fixture, binary = root / "test.cpp", root / "test"
        fixture.write_text(TEST)
        subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-I", str(root), "-I", str(src),
                        str(fixture), str(player / "avplayer_handle_streamer.cpp"),
                        "-o", str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
    print("BACHATA_DRIVECLUB_AVPLAYER_PASS")


SHIMS = {
    "core/file_sys/ifile.h": """#pragma once
#include "common/types.h"
namespace Common::FS { enum class SeekOrigin { SetOrigin }; }
namespace Core::FileSys {
struct IFile {
    virtual ~IFile() = default;
    virtual u64 Size() const = 0;
    virtual bool IsOpen() const = 0;
    virtual s64 Read(void*, u64) = 0;
    virtual bool Seek(s64, Common::FS::SeekOrigin) = 0;
};
}
""",
    "libavformat/avio.h": """#pragma once
#include <stdint.h>
#include <cstdio>
enum { AVSEEK_SIZE = 0x10000, AVSEEK_FORCE = 0x20000 };
struct AVIOContext {
    uint8_t* buffer;
    void* opaque;
    int (*read_packet)(void*, uint8_t*, int);
    int64_t (*seek)(void*, int64_t, int);
};
AVIOContext* avio_alloc_context(uint8_t*, int, int, void*, int (*)(void*, uint8_t*, int),
                                int (*)(void*, const uint8_t*, int), int64_t (*)(void*, int64_t, int));
void avio_context_free(AVIOContext**);
""",
    "libavutil/error.h": """#pragma once
#include <cerrno>
#define AVERROR(e) (-(e))
#define AVERROR_EOF (-5'000)
""",
    "libavutil/mem.h": """#pragma once
#include <stddef.h>
void* av_malloc(size_t);
void av_free(void*);
void av_freep(void*);
""",
}


TEST = r'''
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <limits>
#include "common/driveclub_intro_pacing.h"
#include "core/libraries/avplayer/avplayer_handle_streamer.h"
extern "C" {
#include <libavformat/avio.h>
#include <libavutil/error.h>
#include <libavutil/mem.h>
}

unsigned buffers{}, contexts{};
bool fail_context{};
void* av_malloc(size_t size) { ++buffers; return malloc(size); }
void av_free(void* p) { if (p) { --buffers; free(p); } }
void av_freep(void* p) {
    auto** address = static_cast<u8**>(p);
    av_free(*address);
    *address = nullptr;
}

AVIOContext* avio_alloc_context(u8* buffer, int, int, void* opaque, int (*read)(void*, u8*, int),
                               int (*)(void*, const u8*, int), s64 (*seek)(void*, s64, int)) {
    if (fail_context) return nullptr;
    ++contexts;
    return new AVIOContext{buffer, opaque, read, seek};
}

void avio_context_free(AVIOContext** ctx) {
    assert(*ctx && !(*ctx)->buffer);
    --contexts;
    delete *ctx;
    *ctx = nullptr;
}

struct Source final : Core::FileSys::IFile {
    u64 position{};
    bool read_error{}, seek_error{};
    u32 seeks{};
    u64 Size() const override { return 8; }
    bool IsOpen() const override { return true; }
    s64 Read(void* data, u64 bytes) override {
        if (read_error) return 0;
        assert(position + bytes <= Size());
        std::memcpy(data, "12345678" + position, bytes);
        position += bytes;
        return bytes;
    }
    bool Seek(s64 offset, Common::FS::SeekOrigin) override {
        if (seek_error) return false;
        assert(offset >= 0 && static_cast<u64>(offset) <= Size());
        ++seeks;
        position = offset;
        return true;
    }
};

int main() {
    using namespace Common::DriveclubIntro;
    using Libraries::AvPlayer::AvPlayerHandleStreamer;
    assert(IsIntro("/app0/movies/dc_attract_video_30fps_11.v3_256.mp4"));
    assert(!IsIntro("/app0/movies/loop.mp4") && EffectiveLimit(0) == 0);
    {
        Playback first, second;
        first.SetActive(true);
        first.SetActive(true);
        second.SetActive(true);
        first.SetActive(false);
        assert(EffectiveLimit(0) == 30 && EffectiveLimit(60) == 30 && EffectiveLimit(24) == 24);
    }
    assert(!Active() && EffectiveLimit(60) == 60);
    {
        auto file = std::make_unique<Source>();
        auto* disk = file.get();
        AvPlayerHandleStreamer stream(std::move(file));
        assert(stream.Init("/app0/intro.mp4"));
        auto* io = stream.GetContext();
        const auto seek = [io](s64 offset, int mode) { return io->seek(io->opaque, offset, mode); };
        std::array<u8, 8> bytes{};
        const auto read = [&](int size) { return io->read_packet(io->opaque, bytes.data(), size); };
        assert(seek(0, AVSEEK_SIZE) == 8 && disk->seeks == 0);
        assert(read(3) == 3 && bytes[0] == '1' && disk->seeks == 0);
        assert(seek(-1, SEEK_END) == 7 && read(8) == 1 && bytes[0] == '8');
        assert(read(1) == AVERROR_EOF);
        assert(seek(std::numeric_limits<s64>::max(), SEEK_END) == 8);
        assert(seek(std::numeric_limits<s64>::min(), SEEK_CUR) == 0);
        disk->seek_error = true;
        assert(seek(5, SEEK_SET) == AVERROR(EIO));
        assert(read(1) == 1 && bytes[0] == '1');
        disk->read_error = true;
        assert(read(1) == AVERROR(EIO));
    }
    assert(!buffers && !contexts);
    fail_context = true;
    AvPlayerHandleStreamer rejected(std::make_unique<Source>());
    assert(!rejected.Init("/app0/intro.mp4") && !buffers && !contexts);
}
'''


if __name__ == "__main__":
    main()
