"""Keep the retail Android shader cache usable across launches and driver updates."""
from pathlib import Path
import re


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
    profile = (src.parent / "shader_recompiler/profile.h").read_text()
    profile_fields = re.findall(r"^    (?:u32|bool) (\w+)\{", profile, flags=re.M)
    if "subgroup_size" not in profile_fields or "supports_nonuniform_image_arrays" not in profile_fields:
        raise ValueError("Retail shader profile layout changed")
    field_values = ",\n        ".join(f"u32(profile.{field})" for field in profile_fields)
    field_matches = " &&\n            ".join(
        f"same(offsetof(Shader::Profile, {field}), profile.{field})" for field in profile_fields
    )
    edit(serialization, '#include "common/serdes.h"',
         '#include <xxhash.h>\n#include "common/serdes.h"')
    edit(serialization, "void PipelineCache::WarmUp() {", f"""static std::string RetailProfileSuffix(const Shader::Profile& profile) {{
    // Include every value used by Profile::operator== without hashing padding.
    const std::array values{{
        {field_values},
    }};
    return fmt::format("-profile{{:016x}}", XXH3_64bits(values.data(), sizeof(values)));
}}

static bool OpenCompatibleRetailProfile(Storage::DataBase& cache, const std::string& generation,
                                        const Shader::Profile& profile, std::vector<u8>& bytes) {{
    const auto compatible = [&] {{
        if (bytes.empty()) return true;
        if (bytes.size() != sizeof(profile)) return false;
        const auto same = [&](size_t offset, const auto& value) {{
            return std::memcmp(bytes.data() + offset, &value, sizeof(value)) == 0;
        }};
        return {field_matches};
    }};
    if (compatible()) return true;
    // A different build or GPU feature set must not leave caching off at every launch.
    // Keep the original namespace while regenerating for the current profile.
    cache.Close();
    cache.Open(generation + RetailProfileSuffix(profile));
    bytes.clear();
    cache.Load(Storage::BlobType::ShaderProfile, "profile", bytes);
    return compatible();
}}

void PipelineCache::WarmUp() {{""")
    edit(serialization, '''    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderProfile, "profile", profile_data);
    if (profile_data.empty()) {''', '''    auto& storage = Storage::DataBase::Instance();
    storage.Load(Storage::BlobType::ShaderProfile, "profile", profile_data);
    if (!generation.empty() && !OpenCompatibleRetailProfile(storage, generation, profile, profile_data)) {
        LOG_WARNING(Render, "Incompatible retail shader profile in both cache namespaces");
        storage.Close();
        return;
    }
    if (profile_data.empty()) {''')
    edit("cache_storage.cpp", """        mz_zip_zero_struct(&zip_ar);""",
         """        mz_zip_zero_struct(&zip_ar);
        ar_is_read_only = true;""")
    edit("cache_storage.cpp", """        mz_zip_writer_finalize_archive(&zip_ar);
        mz_zip_writer_end(&zip_ar);""", """        if (mz_zip_get_mode(&zip_ar) == MZ_ZIP_MODE_READING) {
            mz_zip_reader_end(&zip_ar);
        } else {
            mz_zip_writer_finalize_archive(&zip_ar);
            mz_zip_writer_end(&zip_ar);
        }""")
    edit("cache_storage.cpp", """        mz_zip_writer_init_from_reader(&zip_ar, cache_path.string().c_str());
        ar_is_read_only = false;""", """        if (mz_zip_get_mode(&zip_ar) == MZ_ZIP_MODE_READING &&
            !mz_zip_writer_init_from_reader(&zip_ar, cache_path.string().c_str())) {
            LOG_WARNING(Render, "Could not reopen shader cache archive for writing");
            Close();
            return;
        }
        ar_is_read_only = false;""")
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
