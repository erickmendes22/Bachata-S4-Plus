// DRIVECLUB Android Port 5547c1d, src/runtime_font.c and runtime_font_fallback.inc.
// Use the Port's memory font and grayscale glyph behavior through the FEX HLE ABI.
#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <mutex>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include "common/bachata_title_ids.h"
#include "common/elf_info.h"
#include "common/singleton.h"
#include "core/emulator_settings.h"
#include "core/file_sys/fs.h"
#include "core/guest_cpu/hle_call_adapter.h"
#include "core/libraries/font/font.h"
#include "core/libraries/libs.h"
#include "core/memory.h"

#define STBTT_STATIC
#define STB_TRUETYPE_IMPLEMENTATION
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-function"
#include <imstb_truetype.h>
#pragma GCC diagnostic pop
#undef STB_TRUETYPE_IMPLEMENTATION
#undef STBTT_STATIC

namespace Libraries::LibcInternal {
void* FexLibcGuestAllocate(std::size_t size);
void FexLibcGuestFree(void* pointer);
}

namespace Libraries::DriveclubFont {
namespace {

using namespace Libraries::Font;

constexpr s32 InvalidHandle = static_cast<s32>(0x80460001);
constexpr s32 InvalidParameter = static_cast<s32>(0x80460002);
constexpr s32 Fatal = static_cast<s32>(0x80460009);
constexpr u32 MaxFontBytes = 64 * 1024 * 1024;
constexpr u32 GuestHandleBytes = 256;

struct Face {
    std::vector<u8> bytes;
    stbtt_fontinfo info{};
    float scale_x{16}, scale_y{16};
    float render_x{16}, render_y{16};

    bool Open(std::vector<u8> source) {
        if (source.size() < 16 || source.size() > MaxFontBytes) return false;
        const int offset = stbtt_GetFontOffsetForIndex(source.data(), 0);
        if (offset < 0 || u64(offset) > source.size() - 12) return false;
        const u32 tables = u32(source[offset + 4]) << 8 | source[offset + 5];
        if (tables > (source.size() - offset - 12) / 16) return false;
        const auto read_be32 = [](const u8* p) {
            return u32(p[0]) << 24 | u32(p[1]) << 16 | u32(p[2]) << 8 | p[3];
        };
        for (u32 i = 0; i < tables; ++i) {
            const auto* row = source.data() + offset + 12 + i * 16;
            const u32 start = read_be32(row + 8);
            const u32 size = read_be32(row + 12);
            if (start > source.size() || size > source.size() - start) return false;
        }
        bytes = std::move(source);
        return stbtt_InitFont(&info, bytes.data(), offset) != 0;
    }
};

std::mutex font_mutex;
std::unordered_map<void*, std::unique_ptr<Face>> fonts;
std::unordered_set<void*> libraries, renderers;
std::unique_ptr<Face> fallback;
bool tried_fallback{};

Face* FindFace(void* handle) {
    const auto found = fonts.find(handle);
    return found == fonts.end() ? nullptr : found->second.get();
}

void LoadFallback() {
    if (tried_fallback) return;
    tried_fallback = true;
    auto* mnt = Common::Singleton<Core::FileSys::MntPoints>::Instance();
    constexpr std::array paths{
        "/app0/newui/fonts/tradchinese-dfheistdw7-gb.ttf",
        "/app0/newui/fonts/dfheistdw7-webfont.ttf",
        "/app0/newui/fonts/tradchinese-dfheistdw9-gb.ttf",
        "/app0/newui/fonts/asia-kgde-webfont.ttf",
        "/app0/newui/fonts/sce-shingo-medium.ttf",
    };
    const auto install = [](u64 size, auto&& read) {
        if (size < 16 || size > MaxFontBytes) return false;
        std::vector<u8> bytes(size);
        u64 offset{};
        while (offset < bytes.size()) {
            const auto count = read(bytes.data() + offset, bytes.size() - offset);
            if (count <= 0 || u64(count) > bytes.size() - offset) return false;
            offset += count;
        }
        auto face = std::make_unique<Face>();
        if (!face->Open(std::move(bytes))) return false;
        fallback = std::move(face);
        return true;
    };
    const auto open_mounted = [&](std::string_view path) {
        const auto file = mnt->Open(path);
        return file && install(file->Size(), [&](u8* bytes, u64 size) {
            return file->Read(bytes, size);
        });
    };
    const char* option = std::getenv("BB_FONT_CJK_FALLBACK");
    if (option && *option) {
        const std::string_view choice{option};
        if (choice == "0" || choice == "off") return;
        if (choice.starts_with("/app0/")) {
            open_mounted(choice);
        } else {
            std::ifstream file(std::filesystem::path{choice}, std::ios::binary | std::ios::ate);
            const auto size = file.tellg();
            if (size > 0 && file.seekg(0)) {
                install(static_cast<u64>(size), [&](u8* bytes, u64 count) {
                    file.read(reinterpret_cast<char*>(bytes), count);
                    return file.gcount();
                });
            }
        }
        return;
    }
    for (auto* path : paths) {
        if (open_mounted(path)) return;
    }
}

float Scale(const stbtt_fontinfo& font, float pixels) {
    return pixels > 0.f ? stbtt_ScaleForMappingEmToPixels(&font, pixels) : 0.f;
}

struct Glyph {
    const stbtt_fontinfo* font;
    int index;
    int x0{}, y0{}, x1{}, y1{};
};

Glyph Measure(Face& face, u32 code, float width, float height, OrbisFontGlyphMetrics& metrics) {
    if (code > 0x10ffff) code = 0;
    Glyph glyph{&face.info, stbtt_FindGlyphIndex(&face.info, static_cast<int>(code))};
    if (!glyph.index) {
        LoadFallback();
        if (fallback) {
            const auto index = stbtt_FindGlyphIndex(&fallback->info, static_cast<int>(code));
            if (index) glyph = {&fallback->info, index};
        }
    }
    const auto sx = Scale(*glyph.font, width);
    const auto sy = Scale(*glyph.font, height);
    int advance{}, bearing{};
    stbtt_GetGlyphHMetrics(glyph.font, glyph.index, &advance, &bearing);
    stbtt_GetGlyphBitmapBox(glyph.font, glyph.index, sx, sy,
                          &glyph.x0, &glyph.y0, &glyph.x1, &glyph.y1);
    metrics = {};
    metrics.width = static_cast<float>(glyph.x1 - glyph.x0);
    metrics.height = static_cast<float>(glyph.y1 - glyph.y0);
    metrics.Horizontal = {static_cast<float>(glyph.x0), static_cast<float>(-glyph.y0),
                          advance * sx};
    return glyph;
}

s32 CreateObject(void** out, std::unordered_set<void*>& objects) {
    if (!out) return InvalidParameter;
    std::scoped_lock lock{font_mutex};
    *out = LibcInternal::FexLibcGuestAllocate(GuestHandleBytes);
    if (!*out) return Fatal;
    objects.insert(*out);
    return 0;
}

s32 DestroyObject(void** object, std::unordered_set<void*>& objects) {
    if (!object) return InvalidParameter;
    std::scoped_lock lock{font_mutex};
    if (*object && !objects.erase(*object)) return InvalidHandle;
    LibcInternal::FexLibcGuestFree(*object);
    *object = nullptr;
    return 0;
}

s32 PS4_SYSV_ABI MemoryInit(void* mem, void*, u32, const void*, void*, void*, void*) {
    if (mem) std::memset(mem, 0, 32);
    return 0;
}

s32 PS4_SYSV_ABI CreateLibrary(const void*, void*, u64, void** out) {
    return CreateObject(out, libraries);
}

s32 PS4_SYSV_ABI CreateRenderer(const void*, void*, u64, void** out) {
    return CreateObject(out, renderers);
}

s32 PS4_SYSV_ABI DestroyLibrary(void** library) { return DestroyObject(library, libraries); }
s32 PS4_SYSV_ABI DestroyRenderer(void** renderer) { return DestroyObject(renderer, renderers); }

s32 PS4_SYSV_ABI SupportSystem(void*) { return 0; }
s32 PS4_SYSV_ABI SupportExternal(void*, u32, u32) { return 0; }
s32 PS4_SYSV_ABI AttachCache(void*, void*, u32) { return 0; }
s32 PS4_SYSV_ABI SelectLibraryFt(s32) { return 0; }
void* PS4_SYSV_ABI SelectRendererFt(s32) { return nullptr; }

void PS4_SYSV_ABI InitSurface(OrbisFontRenderSurface* surface, void* buffer,
                            s32 stride, s32 pixel_size, s32 width, s32 height) {
    if (!surface) return;
    *surface = {};
    surface->buffer = buffer;
    surface->widthByte = stride;
    surface->pixelSizeByte = static_cast<s8>(pixel_size);
    surface->width = width;
    surface->height = height;
    surface->sc_x1 = static_cast<u32>(std::max(width, 0));
    surface->sc_y1 = static_cast<u32>(std::max(height, 0));
}

s32 PS4_SYSV_ABI OpenMemory(void*, const void* data, u32 size, const void*, void** out) {
    if (!out || !data) return InvalidParameter;
    *out = nullptr;
    if (size < 16 || size > MaxFontBytes) return InvalidParameter;
    std::vector<u8> bytes(size);
    if (!Core::GuestCpu::ReadActiveGuestHleMemory(reinterpret_cast<std::uintptr_t>(data),
                                                bytes.data(), bytes.size())) return InvalidParameter;
    auto face = std::make_unique<Face>();
    if (!face->Open(std::move(bytes))) return InvalidParameter;
    std::scoped_lock lock{font_mutex};
    void* handle = LibcInternal::FexLibcGuestAllocate(GuestHandleBytes);
    if (!handle) return Fatal;
    fonts.emplace(handle, std::move(face));
    *out = handle;
    return 0;
}

s32 PS4_SYSV_ABI OpenFontSet(void*, u32, u32, const void*, void** out) {
    if (out) *out = nullptr;
    return Fatal;
}

s32 PS4_SYSV_ABI CloseFont(void* handle) {
    std::scoped_lock lock{font_mutex};
    if (!fonts.erase(handle)) return InvalidHandle;
    LibcInternal::FexLibcGuestFree(handle);
    return 0;
}

s32 PS4_SYSV_ABI UnbindRenderer(void* handle) {
    std::scoped_lock lock{font_mutex};
    return FindFace(handle) ? 0 : InvalidHandle;
}

s32 PS4_SYSV_ABI BindRenderer(void* handle, void*) { return UnbindRenderer(handle); }

bool ValidPixelScale(float scale) {
    return std::isfinite(scale) && std::abs(scale) <= 4096;
}

s32 PS4_SYSV_ABI SetScale(void* handle, float width, float height) {
    std::scoped_lock lock{font_mutex};
    auto* face = FindFace(handle);
    if (!face) return InvalidHandle;
    if (!ValidPixelScale(width) || !ValidPixelScale(height)) return InvalidParameter;
    face->scale_x = width;
    face->scale_y = height;
    return 0;
}

s32 PS4_SYSV_ABI SetRenderScale(void* handle, float width, float height) {
    std::scoped_lock lock{font_mutex};
    auto* face = FindFace(handle);
    if (!face) return InvalidHandle;
    if (!ValidPixelScale(width) || !ValidPixelScale(height)) return InvalidParameter;
    face->render_x = width;
    face->render_y = height;
    return 0;
}

s32 PS4_SYSV_ABI HorizontalLayout(void* handle, OrbisFontHorizontalLayout* out) {
    std::scoped_lock lock{font_mutex};
    auto* face = FindFace(handle);
    if (!face) return InvalidHandle;
    if (!out) return InvalidParameter;
    int asc{}, desc{}, gap{};
    stbtt_GetFontVMetrics(&face->info, &asc, &desc, &gap);
    const float scale = Scale(face->info, face->scale_y);
    *out = {asc * scale, (asc - desc + gap) * scale, 0.f};
    return 0;
}

s32 PS4_SYSV_ABI GlyphMetrics(void* handle, u32 code, OrbisFontGlyphMetrics* out) {
    std::scoped_lock lock{font_mutex};
    auto* face = FindFace(handle);
    if (!face) return InvalidHandle;
    if (!out) return InvalidParameter;
    Measure(*face, code, face->scale_x, face->scale_y, *out);
    return 0;
}

s32 PS4_SYSV_ABI Kerning(void* handle, u32 first, u32 second, OrbisFontKerning* out) {
    std::scoped_lock lock{font_mutex};
    auto* face = FindFace(handle);
    if (!face) return InvalidHandle;
    if (!out) return InvalidParameter;
    *out = {};
    if (first <= 0x10ffff && second <= 0x10ffff &&
        stbtt_FindGlyphIndex(&face->info, static_cast<int>(first)) &&
        stbtt_FindGlyphIndex(&face->info, static_cast<int>(second))) {
        out->positionX = stbtt_GetCodepointKernAdvance(&face->info, first, second) *
                         Scale(face->info, face->scale_x);
    }
    return 0;
}

bool CanWriteSurface(u8* pixels, u64 first, u64 end) {
    const auto address = reinterpret_cast<std::uintptr_t>(pixels);
    if (end > UINTPTR_MAX - address) return false;
    void* begin{};
    void* limit{};
    u32 permission{};
    return Core::Memory::Instance()->QueryProtection(address + first, &begin, &limit,
                                                       &permission) == 0 &&
           reinterpret_cast<std::uintptr_t>(begin) <= address + first &&
           address + end <= reinterpret_cast<std::uintptr_t>(limit) &&
           (permission & u32(Core::MemoryProt::CpuWrite)) != 0;
}

s32 PS4_SYSV_ABI RenderGlyph(void* handle, u32 code, OrbisFontRenderSurface* surface,
                            float x, float y, OrbisFontGlyphMetrics* out,
                            OrbisFontRenderOutput* result) {
    std::scoped_lock lock{font_mutex};
    auto* face = FindFace(handle);
    if (!face) return InvalidHandle;
    if (!surface || !result || !std::isfinite(x) || !std::isfinite(y) ||
        std::abs(x) > 0x100000 || std::abs(y) > 0x100000) return InvalidParameter;

    OrbisFontGlyphMetrics local{};
    auto& metrics = out ? *out : local;
    const Glyph glyph = Measure(*face, code, face->render_x, face->render_y, metrics);
    const int width = glyph.x1 - glyph.x0, height = glyph.y1 - glyph.y0;
    const int dx = static_cast<int>(std::floor(x)) + glyph.x0;
    const int dy = static_cast<int>(std::floor(y)) + glyph.y0;
    const int pixel_size = surface->pixelSizeByte;
    const int stride = surface->widthByte;
    if (surface->width < 0 || surface->height < 0 || stride < 0 || pixel_size < 0 ||
        u64(surface->width) * pixel_size > u64(stride)) return InvalidParameter;
    const auto limit_x = static_cast<u32>(surface->width);
    const auto limit_y = static_cast<u32>(surface->height);
    const int left = std::max(dx, static_cast<int>(std::min(surface->sc_x0, limit_x)));
    const int top = std::max(dy, static_cast<int>(std::min(surface->sc_y0, limit_y)));
    const int right = std::min(dx + width, static_cast<int>(std::min(surface->sc_x1, limit_x)));
    const int bottom = std::min(dy + height, static_cast<int>(std::min(surface->sc_y1, limit_y)));
    const bool visible = width > 0 && height > 0 && left < right && top < bottom &&
                         pixel_size && surface->buffer;
    auto* pixels = static_cast<u8*>(surface->buffer);
    if (visible) {
        const u64 first = u64(top) * stride + u64(left) * pixel_size;
        const u64 end = u64(bottom - 1) * stride + u64(right) * pixel_size;
        if (!CanWriteSurface(pixels, first, end)) return InvalidParameter;
        if (u64(width) * height > MaxFontBytes) return Fatal;
        std::vector<u8> bitmap(u64(width) * height);
        stbtt_MakeGlyphBitmap(glyph.font, bitmap.data(), width, height, width,
                              Scale(*glyph.font, face->render_x),
                              Scale(*glyph.font, face->render_y), glyph.index);
        for (int row = top; row < bottom; ++row) {
            auto* destination = pixels + u64(row) * stride + u64(left) * pixel_size;
            const auto* coverage = bitmap.data() + u64(row - dy) * width + left - dx;
            for (int col = left; col < right; ++col, destination += pixel_size) {
                std::memset(destination, *coverage++, pixel_size);
            }
        }
    }

    *result = {};
    result->SurfaceImage.widthByte = stride;
    result->SurfaceImage.pixelSizeByte = pixel_size;
    const int update_x = std::clamp(visible ? left : dx, 0, surface->width);
    const int update_y = std::clamp(visible ? top : dy, 0, surface->height);
    result->UpdateRect = {u32(update_x), u32(update_y), visible ? u32(right - left) : 0,
                          visible ? u32(bottom - top) : 0};
    if (pixels) {
        const auto position = std::min(u64(update_y) * stride + u64(update_x) * pixel_size,
                                       u64(surface->height) * stride);
        result->SurfaceImage.address = pixels + position;
    }
    const float image_left = std::floor(x + metrics.Horizontal.bearingX);
    const float image_top = std::ceil(y + metrics.Horizontal.bearingY);
    const float image_right = std::ceil(x + metrics.Horizontal.bearingX + metrics.width);
    const float image_bottom = std::floor(y + metrics.Horizontal.bearingY - metrics.height);
    const float advance = std::ceil(x + metrics.Horizontal.advance);
    result->ImageMetrics = {image_left - x, image_top - y, advance - x,
                            std::max(image_right, advance) - x,
                            u32(std::max(0.f, image_right - image_left)),
                            u32(std::max(0.f, image_top - image_bottom))};
    return 0;
}

} // namespace

bool Use() {
    const auto serial = Common::ElfInfo::Instance().GameSerial();
    if (!BachataCompat::IsDriveclub(serial)) return false;
    const auto& modules = EmulatorSettings.GetSysModulesDir();
    const auto title_modules = modules / serial;
    for (const auto* name : {"libSceFont.sprx", "libSceFontFt.sprx"}) {
        if (std::filesystem::exists(title_modules / name) || std::filesystem::exists(modules / name)) {
            return false;
        }
    }
    return true;
}

void RegisterFont(Core::Loader::SymbolsResolver* sym) {
    LIB_FUNCTION("whrS4oksXc4", "libSceFont", 1, "libSceFont", MemoryInit);
    LIB_FUNCTION("n590hj5Oe-k", "libSceFont", 1, "libSceFont", CreateLibrary);
    LIB_FUNCTION("FXP359ygujs", "libSceFont", 1, "libSceFont", DestroyLibrary);
    LIB_FUNCTION("SsRbbCiWoGw", "libSceFont", 1, "libSceFont", SupportSystem);
    LIB_FUNCTION("mz2iTY0MK4A", "libSceFont", 1, "libSceFont", SupportExternal);
    LIB_FUNCTION("CUKn5pX-NVY", "libSceFont", 1, "libSceFont", AttachCache);
    LIB_FUNCTION("gdUCnU0gHdI", "libSceFont", 1, "libSceFont", InitSurface);
    LIB_FUNCTION("WaSFJoRWXaI", "libSceFont", 1, "libSceFont", CreateRenderer);
    LIB_FUNCTION("exAxkyVLt0s", "libSceFont", 1, "libSceFont", DestroyRenderer);
    LIB_FUNCTION("KXUpebrFk1U", "libSceFont", 1, "libSceFont", OpenMemory);
    LIB_FUNCTION("cKYtVmeSTcw", "libSceFont", 1, "libSceFont", OpenFontSet);
    LIB_FUNCTION("vzHs3C8lWJk", "libSceFont", 1, "libSceFont", CloseFont);
    LIB_FUNCTION("3OdRkSjOcog", "libSceFont", 1, "libSceFont", BindRenderer);
    LIB_FUNCTION("1QjhKxrsOB8", "libSceFont", 1, "libSceFont", UnbindRenderer);
    LIB_FUNCTION("N1EBMeGhf7E", "libSceFont", 1, "libSceFont", SetScale);
    LIB_FUNCTION("6vGCkkQJOcI", "libSceFont", 1, "libSceFont", SetRenderScale);
    LIB_FUNCTION("imxVx8lm+KM", "libSceFont", 1, "libSceFont", HorizontalLayout);
    LIB_FUNCTION("L97d+3OgMlE", "libSceFont", 1, "libSceFont", GlyphMetrics);
    LIB_FUNCTION("sDuhHGNhHvE", "libSceFont", 1, "libSceFont", Kerning);
    LIB_FUNCTION("3G4zhgKuxE8", "libSceFont", 1, "libSceFont", RenderGlyph);
    LIB_FUNCTION("kAenWy1Zw5o", "libSceFont", 1, "libSceFont", RenderGlyph);
}

void RegisterFontFt(Core::Loader::SymbolsResolver* sym) {
    LIB_FUNCTION("oM+XCzVG3oM", "libSceFontFt", 1, "libSceFontFt", SelectLibraryFt);
    LIB_FUNCTION("Xx974EW-QFY", "libSceFontFt", 1, "libSceFontFt", SelectRendererFt);
}

} // namespace Libraries::DriveclubFont
