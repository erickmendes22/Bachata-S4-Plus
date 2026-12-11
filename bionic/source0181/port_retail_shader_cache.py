"""Keep the retail Android shader cache usable across launches and driver updates."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src/video_core"

    def edit(name: str, old: str, new: str, count: int = 1) -> None:
        path = src / name
        data = path.read_text()
        if data.count(old) != count:
            raise ValueError(f"Retail pipeline cache anchor changed in {name}: {old[:90]!r}")
        path.write_text(data.replace(old, new))

    edit("cache_storage.h", "    void Open();", "    void Open(std::string_view generation = {});")
    edit("cache_storage.cpp", "void DataBase::Open() {", "void DataBase::Open(std::string_view generation) {")
    edit("cache_storage.cpp", """    const auto& game_info = Common::ElfInfo::Instance();

    using namespace Common::FS;""",
         """    const auto& game_info = Common::ElfInfo::Instance();
    const std::string name = std::string(game_info.GameSerial()) + std::string(generation);

    using namespace Common::FS;""")
    edit("cache_storage.cpp", 'std::filesystem::path{game_info.GameSerial()}.replace_extension(".zip");',
         'std::filesystem::path{name + ".zip"};')
    edit("cache_storage.cpp", "GetUserPath(PathType::CacheDir) / game_info.GameSerial();",
         "GetUserPath(PathType::CacheDir) / name;")

    pipeline_cache = "renderer_vulkan/vk_pipeline_cache.cpp"
    edit(pipeline_cache, "        .subgroup_size = instance.SubgroupSize(),", """        // Match the executable subgroup requested by ComputePipeline. On
        // Turnip, the physical default can be 128 while this pipeline runs
        // on wave64. Selecting the wrong lowering also changes LDS sizing.
        .subgroup_size =
            BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial()) &&
                    instance.IsSubgroupSize64Supported(vk::ShaderStageFlagBits::eCompute)
                ? 64u : instance.SubgroupSize(),""")

    serialization = "renderer_vulkan/vk_pipeline_serialization.cpp"
    edit(serialization, '#include "common/serdes.h"',
         '#include "common/serdes.h"\n#include "common/bachata_compat_profile.h"')
    edit(serialization, "    Storage::DataBase::Instance().Open();", """    std::string generation;
    if (BachataCompat::Driveclub() || BachataCompat::SpiderMan() || BachataCompat::EldenRing()) {
        generation = fmt::format("-bin{}-meta{}-key{}-drv{:08x}-coarse{}",
            Serialization::ShaderBinaryVersion, Serialization::ShaderMetaVersion,
            Serialization::PipelineKeyVersion, instance.GetDriverVersion(), instance.IsEldenVrsEnabled());
        for (const auto byte : instance.GetPipelineCacheUUID()) generation += fmt::format("{:02x}", byte);
    }
    Storage::DataBase::Instance().Open(generation);""")
    edit(serialization, "    const auto [it, is_new] = graphics_pipelines.try_emplace(graphics_key);\n    ASSERT(is_new);",
         "    const auto [it, is_new] = graphics_pipelines.try_emplace(graphics_key);\n    if (!is_new) return false;")
    edit(serialization, "    const auto [it, is_new] = compute_pipelines.try_emplace(compute_key);\n    ASSERT(is_new);",
         "    const auto [it, is_new] = compute_pipelines.try_emplace(compute_key);\n    if (!is_new) return false;")
    edit(serialization, "    Serialization::Archive meta_ar{std::move(meta_blob)};",
         "    Serialization::Archive meta_ar{std::move(meta_blob), true};", count=2)
    edit(serialization, "    if (!LoadPipelineStage(meta_ar, 0)) {",
         "    if (!LoadPipelineStage(meta_ar, 0) || infos[0]->hw_stage != Shader::HwStage::Compute) {")
    edit(serialization, "        if (!LoadPipelineStage(meta_ar, stage_idx)) {",
         "        if (!LoadPipelineStage(meta_ar, stage_idx) || u32(infos[stage_idx]->sw_stage) != u32(stage_idx)) {")
    edit(serialization, "    graphics_key.Deserialize(ar);",
         "    graphics_key.Deserialize(ar);\n    if (graphics_key.num_color_attachments > AmdGpu::NUM_COLOR_BUFFERS) return false;")
    edit(serialization, """    u32 num_pipelines{};
    u32 num_total_pipelines{};

    Storage::DataBase::Instance().ForEachBlob(""",
         """    u32 num_pipelines{};
    u32 num_total_pipelines{};
    // A failed partial pipeline can leave a stage or fetch shader selected.
    // Clear every temporary slot before live graphics or compute selection.
    const auto clear_selection = [&] {
        infos.fill(nullptr);
        modules.fill(nullptr);
        runtime_infos.fill({});
        fetch_shader = nullptr;
    };

    Storage::DataBase::Instance().ForEachBlob(""")
    edit(serialization, """            infos.fill(nullptr);
            modules.fill(nullptr);
            runtime_infos.fill({});
            fetch_shader=nullptr;
            bool result{};
            if (is_compute) {
                result = LoadComputePipeline(ar);
            } else if (!AmdGpu::BachataOrderNoMsaa()) {
                result = LoadGraphicsPipeline(ar);
            }""",
         """            clear_selection();
            bool result{};
            try {
                if (is_compute == 1) {
                    result = LoadComputePipeline(ar);
                } else if (is_compute == 0 && !AmdGpu::BachataOrderNoMsaa()) {
                    result = LoadGraphicsPipeline(ar);
                }
            } catch (const std::exception&) {
                return; // A partial cache entry is recompiled on the live path.
            }""")
    edit(serialization, "            Serialization::Archive ar{std::move(data)};\n            Serialization::Reader pldata{ar};",
         "            if (data.size() < 2 * sizeof(u32)) return;\n"
         "            Serialization::Archive ar{std::move(data), true};\n            Serialization::Reader pldata{ar};")
    edit(serialization, '    LOG_INFO(Render, "Preloaded {} pipelines", num_pipelines);',
         '    clear_selection();\n    LOG_INFO(Render, "Preloaded {} pipelines", num_pipelines);')
