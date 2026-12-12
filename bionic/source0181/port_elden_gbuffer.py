"""Connect the Elden Ring Port's scene streaming and post-clear G-buffer rules."""
from pathlib import Path


def apply(root: Path) -> None:
    video = root / "src/video_core"

    def edit(name, old, new):
        path = video / name if "/" in name else video / "renderer_vulkan" / name
        source = path.read_text()
        if source.count(old) != 1:
            raise ValueError(f"Elden G-buffer anchor changed in {name}: {old[:90]!r}")
        path.write_text(source.replace(old, new))

    edit("vk_graphics_pipeline.h", "    const GraphicsPipelineKey& GetGraphicsKey() const {",
         """    bool IsEldenGbuffer() const { return elden_gbuffer; }

    const GraphicsPipelineKey& GetGraphicsKey() const {""")
    edit("vk_graphics_pipeline.h", "    GraphicsPipelineKey key;",
         "    GraphicsPipelineKey key;\n    bool elden_gbuffer{};")
    edit("vk_graphics_pipeline.cpp", """    const auto fs = u32(Shader::SwStage::Fragment);
    const bool coarse = instance.IsEldenVrsEnabled() && infos[fs] && key.num_samples == 1 &&
        key.depth_samples == 1 && !color_blending.logicOpEnable &&
        !sdata.multisampling.alphaToCoverageEnable &&
        pipeline_rendering_ci.depthAttachmentFormat == vk::Format::eD32SfloatS8Uint &&
        key.num_color_attachments >= 3 && color_formats[0] == vk::Format::eA2B10G10R10UnormPack32 &&
        color_formats[1] == vk::Format::eR8G8B8A8Unorm && color_formats[2] == vk::Format::eR8G8B8A8Srgb &&
        std::ranges::none_of""", """    elden_gbuffer = key.num_color_attachments >= 3 &&
        color_formats[0] == vk::Format::eA2B10G10R10UnormPack32 &&
        color_formats[1] == vk::Format::eR8G8B8A8Unorm &&
        color_formats[2] == vk::Format::eR8G8B8A8Srgb &&
        pipeline_rendering_ci.depthAttachmentFormat == vk::Format::eD32SfloatS8Uint;
    const auto fs = u32(Shader::SwStage::Fragment);
    const bool coarse = instance.IsEldenVrsEnabled() && elden_gbuffer && infos[fs] &&
        key.num_samples == 1 && key.depth_samples == 1 && !color_blending.logicOpEnable &&
        !sdata.multisampling.alphaToCoverageEnable &&
        std::ranges::none_of""")
    edit("vk_scheduler.h", "struct SubmitInfo {", RENDERING_RULE + "\nstruct SubmitInfo {")
    edit("vk_scheduler.h", "    void BeginRendering(const RenderState& new_state, bool metadata_clear_consumed = false);",
         """    void BeginRendering(const RenderState& new_state, bool metadata_clear_consumed = false);
    bool ContinueEldenClearedRendering(const RenderState& new_state);""")
    edit("vk_scheduler.cpp", "void Scheduler::BeginRendering(const RenderState& new_state, bool metadata_clear_consumed) {",
         """bool Scheduler::ContinueEldenClearedRendering(const RenderState& new_state) {
    DrainDrawPipe();
    return is_rendering && ContinueClearedRenderState(render_state, new_state);
}

void Scheduler::BeginRendering(const RenderState& new_state, bool metadata_clear_consumed) {""")
    edit("vk_rasterizer.h", "    bool use_daedalus_constants{};",
         """    bool use_daedalus_constants{};
    bool stream_elden_scene{};
    u64 elden_scene_bytes{};""")
    edit("vk_rasterizer.h", "    void OnFence();", "    void OnFence();\n    void OnGuestFlip();")
    edit("vk_rasterizer.cpp", "void Rasterizer::OnFence() {", FLIP_METHOD + "\n\nvoid Rasterizer::OnFence() {")
    edit("amdgpu/liverpool.cpp", """                case PM4CmdNop::PayloadType::PatchedFlip: {
                    DrainDrawQueue();""", """                case PM4CmdNop::PayloadType::PatchedFlip: {
                    DrainDrawQueue();
                    const auto serial = Common::ElfInfo::Instance().GameSerial();
                    if (rasterizer &&
                        (BachataCompat::IsEldenRing(serial) || BachataCompat::IsSpiderMan(serial))) {
                        rasterizer->OnGuestFlip();
                    }""")
    edit("vk_rasterizer.h", """                            Shader::PushData& push_data);
    ConstantRing& DaedalusConstantRing();""", """                            Shader::PushData& push_data, u64 original_size);
    bool BindEldenSceneData(VAddr address, u64 size, u64 alignment,
                            Shader::Backend::Bindings& binding, Shader::PushData& push_data);
    ConstantRing& DaedalusConstantRing();""")
    edit("vk_rasterizer.cpp", "void Rasterizer::Draw(bool is_indexed",
         DRAW_RULE + "\n\nvoid Rasterizer::Draw(bool is_indexed")
    edit("vk_rasterizer.cpp", """    UpdateDynamicState(pipeline, is_indexed);
    scheduler.BeginRendering(state, metadata_clear_consumed);

    const auto& vs_info""", """    UpdateDynamicState(pipeline, is_indexed);
    if (stream_elden_scene && !attachment_feedback_loop && !metadata_clear_consumed) {
        scheduler.ContinueEldenClearedRendering(state);
    }
    scheduler.BeginRendering(state, metadata_clear_consumed);

    const auto& vs_info""")
    edit("vk_rasterizer.cpp", """    ++retail_stream_draw;
    use_daedalus_constants""", """    ++retail_stream_draw;
    stream_elden_scene =
        !pipeline->IsCompute() && IsEldenGbufferDraw(*static_cast<const GraphicsPipeline*>(pipeline));
    use_daedalus_constants""")
    edit("vk_rasterizer.cpp", """                                    Shader::PushData& push_data) {
    if (!use_daedalus_constants""", """                                    Shader::PushData& push_data, u64 original_size) {
    if (stream_elden_scene && !desc.is_written && !desc.is_formatted && size == original_size &&
        size > VideoCore::BufferCache::ReadConstStreamThreshold()) {
        return BindEldenSceneData(address, size, alignment, binding, push_data);
    }
    if (!use_daedalus_constants""")
    edit("vk_rasterizer.cpp", """                                           alignment, binding, push_data)) {""",
         """                                           alignment, binding, push_data, vsharp.GetSize())) {""")
    edit("vk_rasterizer.cpp", "bool Rasterizer::BindDaedalusConstants(", STREAM_METHOD +
         "\nbool Rasterizer::BindDaedalusConstants(")


RENDERING_RULE = r'''// The previous render pass has already applied its loadOp clears.
inline bool ContinueClearedRenderState(RenderState& current, const RenderState& next) {
    if (current == next || current.num_color_attachments != next.num_color_attachments ||
        next.depth_stencil_attachment.depth_clear || next.depth_stencil_attachment.stencil_clear) {
        return false;
    }
    RenderState continued = current;
    for (u32 i = 0; i < continued.num_color_attachments; ++i) {
        if (next.color_attachments[i].is_clear) return false;
        continued.color_attachments[i].is_clear = 0;
        continued.color_attachments[i].clear_value = next.color_attachments[i].clear_value;
    }
    continued.depth_stencil_attachment.depth_clear = false;
    continued.depth_stencil_attachment.stencil_clear = false;
    continued.depth_stencil_attachment.clear_value = next.depth_stencil_attachment.clear_value;
    if (continued != next) return false;
    current = next;
    return true;
}
'''


DRAW_RULE = r'''static bool IsEldenGbufferDraw(const GraphicsPipeline& pipeline) {
    if (!BachataCompat::EldenRing()) return false;
    static const bool enabled = [] {
        const char* setting = std::getenv("BB_ELDEN_GBUFFER");
        return !setting || setting[0] != '0';
    }();
    if (!enabled) return false;
    if (pipeline.IsEldenGbuffer()) return true;
    const auto& stages = pipeline.GetStages();
    const auto* vs = stages[u32(Shader::SwStage::Vertex)];
    const auto* ps = stages[u32(Shader::SwStage::Fragment)];
    return vs && ps && EldenEffects::IsGbufferDraw(vs->pgm_hash, ps->pgm_hash);
}'''


FLIP_METHOD = r'''void Rasterizer::OnGuestFlip() {
    // PM4 flip follows prior draws and precedes the video-out interrupt.
    elden_scene_bytes = 0;
    scheduler.NoteSpiderFlip();
}'''


STREAM_METHOD = r'''bool Rasterizer::BindEldenSceneData(VAddr address, u64 size, u64 alignment,
                                    Shader::Backend::Bindings& binding, Shader::PushData& push_data) {
    constexpr u64 max_span = 64 * 1024;
    static const u64 budget = [] {
        const auto* setting = std::getenv("BB_ELDEN_STREAM_BUDGET_KB");
        if (setting && setting[0] >= '0' && setting[0] <= '9') {
            char* end = nullptr;
            const auto kib = std::strtoull(setting, &end, 10);
            if (end != setting && *end == '\0') return std::min<u64>(kib, 8192) * 1024;
        }
        return u64{1024 * 1024};
    }();
    if (size > max_span || elden_scene_bytes > budget || size > budget - elden_scene_bytes ||
        !buffer_cache.IsRegionCpuModified(address, size)) return false;
    texture_cache.ResolveImageReadbacks(address, size, true);
    if (buffer_cache.IsRegionGpuModified(address, size)) return false;

    const u64 generation = memory->MappingGeneration();
    if (generation & 1) return false;
    auto& stream = buffer_cache.GetStreamBuffer();
    const u64 stream_alignment =
        std::max({alignment, u64(instance.UniformMinAlignment()), u64(instance.NonCoherentAtomSize())});
    const auto [data, offset] = stream.Map(size, stream_alignment, false);
    if (!data || !memory->TryReadBacking(address, data, size) ||
        generation != memory->MappingGeneration()) return false;
    stream.Commit();
    elden_scene_bytes += size;
    push_data.AddOffset(binding.buffer, 0);
    buffer_infos.emplace_back(stream.Handle(), offset, size);
    return true;
}
'''
