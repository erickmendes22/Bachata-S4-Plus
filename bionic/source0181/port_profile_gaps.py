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
