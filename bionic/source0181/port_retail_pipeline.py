"""Use one graphics key builder for live draws and Android Port PM4 checkpoints."""
from pathlib import Path


def apply(root):
    src = Path(root) / "src/video_core"
    cpp = src / "renderer_vulkan/vk_pipeline_cache.cpp"
    header = cpp.with_suffix(".h")
    lp = src / "amdgpu/liverpool.cpp"

    def edit(path, before, after):
        s = path.read_text()
        if s.count(before) != 1:
            raise ValueError((path, before[:100], s.count(before)))
        path.write_text(s.replace(before, after))

    # Keep the native runtime rules, including the VRS and distance overlays,
    # in a single implementation. Only VS/PS enter this from a worker.
    anchor = '    struct PreparedDraw;'
    edit(header, anchor, '''    struct PreparedDraw;
    const GraphicsPipeline* TryRetailPipeline();
    struct RetailScratch;
    bool BuildRetailKey(PreparedDraw&, const AmdGpu::Regs&, RetailScratch&);
    const Shader::RuntimeInfo& DescribeStage(Shader::HwStage, Shader::SwStage,
        Shader::RuntimeInfo&, const AmdGpu::Regs&, const GraphicsPipelineKey&, DrawIndirectParams);
''')
    edit(cpp, '''    auto& info = runtime_infos[u32(l_stage)];
    const auto& regs = liverpool->DrawRegs();''', '''    return DescribeStage(stage,l_stage,runtime_infos[u32(l_stage)],liverpool->DrawRegs(),
                         graphics_key,draw_indirect_params);
}

const Shader::RuntimeInfo& PipelineCache::DescribeStage(HwStage stage, SwStage l_stage,
        Shader::RuntimeInfo& info, const AmdGpu::Regs& regs,
        const GraphicsPipelineKey& graphics_key, DrawIndirectParams draw_indirect_params) {''')
    contents = cpp.read_text()
    begin = contents.index("bool PipelineCache::RefreshGraphicsKey() {")
    end = contents.index("bool PipelineCache::RefreshGraphicsStages()", begin)
    shared = contents[begin:end]
    preamble = shared[:shared.index("    const bool db_enabled")]
    shared = shared.replace(preamble, """template<class Bind>
static bool BuildGraphicsKey(GraphicsPipelineKey& key, const AmdGpu::Regs& regs,
                             const Instance& instance, Bind&& bind) {
    key = GraphicsPipelineKey{};
""").replace('if (!RefreshGraphicsStages())', 'if (!bind())')
    if shared.count("if (!bind())") != 1:
        raise ValueError("graphics stage callback changed")
    edit(cpp, contents[begin:end], """bool PipelineCache::RefreshGraphicsKey() {
    return BuildGraphicsKey(graphics_key, liverpool->DrawRegs(), instance,
                            [this] { return RefreshGraphicsStages(); });
}

""")
    anchor = "struct PipelineCache::RetailPreparation {"
    edit(cpp, anchor, shared + anchor)
    edit(cpp, "    const bool key_valid=RefreshGraphicsKey();", """    if (active_retail_draw && !params.indirect && !params.vertex_sgpr_offset &&
        !params.instance_sgpr_offset && pending_shaders.empty()) {
        const auto* selected = TryRetailPipeline();
        auto& prep = *retail_preparation;
        ++prep.draws;
        if (selected) ++prep.hits;
        if (prep.draws % 16384 == 0)
            LOG_INFO(Render_Vulkan,"BACHATA_RETAIL_PIPELINES ready_draws={} complete_hits={} fallback={} input_reuses={} merged_ranges={}",
                     prep.draws,prep.hits,prep.draws-prep.hits,prep.input_reuses,prep.merged_ranges);
        if (selected) return selected;
    }
    const bool key_valid=RefreshGraphicsKey();""")
    # Both replays start from the identical owned baseline. Carry the prefix
    # checksum through arbitrary 24-draw scan boundaries, never through IBs.
    edit(lp, '    const auto apply_port_registers = [this]', '''    u64 retail_checksum = 0;
    bool track_retail = false;
    const auto apply_port_registers = [this,&retail_checksum,&track_retail]''')
    edit(lp, '        u64 unused_checksum = 0;\n        if (!draw_snapshot_valid)', '''        u64 unused_checksum = 0;
        if (track_retail && !draw_snapshot_valid)
            return ApplyGraphicsRegisterPacket<true>(regs, words, retail_checksum);
        if (!draw_snapshot_valid)''')
    edit(lp, '        if (!ApplyGraphicsRegisterPacket<false>(regs, words, unused_checksum, &dirty)) {',
         '''        const bool applied = track_retail
            ? ApplyGraphicsRegisterPacket<true>(regs, words, retail_checksum, &dirty)
            : ApplyGraphicsRegisterPacket<false>(regs, words, unused_checksum, &dirty);
        if (!applied) {''')
    anchor = '                preparation = rasterizer->GetPipelineCache().PrepareRetailSubmission(dcb,regs);'
    edit(lp, anchor, anchor + '\n                track_retail = bool(preparation);')
    edit(lp, 'static_cast<const u32*>(address)-preparation_base);',
         'static_cast<const u32*>(address)-preparation_base,retail_checksum);')
    edit(lp, '                    preparation.reset();', '                    preparation.reset();\n                    track_retail = false;')
    edit(header, 'void ActivateRetailDraw(const std::shared_ptr<PreparationBatch>&,size_t);',
         'void ActivateRetailDraw(const std::shared_ptr<PreparationBatch>&,size_t,u64);')
