"""Use the Daedalus sampled-depth scope and Spider-Man layer barrier coalescing."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src/video_core"

    def edit(file: str, old: str, new: str) -> None:
        path = src / file
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f"Daedalus render scope anchor changed in {file}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    header = "renderer_vulkan/vk_scheduler.h"
    scheduler = "renderer_vulkan/vk_scheduler.cpp"
    raster = "renderer_vulkan/vk_rasterizer.cpp"

    edit(header, """    u16 num_color_attachments;

    bool operator==(const RenderState&""",
         """    u16 num_color_attachments;
    vk::AttachmentStoreOp depth_store_op = vk::AttachmentStoreOp::eStore;
    vk::AttachmentStoreOp stencil_store_op = vk::AttachmentStoreOp::eStore;

    bool operator==(const RenderState&""")
    for aspect in ("depth", "stencil"):
        edit(scheduler, f"""        .loadOp = db.{aspect}_clear ? vk::AttachmentLoadOp::eClear : vk::AttachmentLoadOp::eLoad,
        .storeOp = vk::AttachmentStoreOp::eStore,""",
             f"""        .loadOp = db.{aspect}_clear ? vk::AttachmentLoadOp::eClear : vk::AttachmentLoadOp::eLoad,
        .storeOp = render_state.{aspect}_store_op,""")

    edit(raster, """                    const auto new_layout = image.info.props.is_depth
                                                ? vk::ImageLayout::eDepthStencilReadOnlyOptimal
                                                : vk::ImageLayout::eShaderReadOnlyOptimal;
                    needs_barrier |= runtime.Transit(
                        &image, new_layout, vk::PipelineStageFlagBits2::eAllCommands,
                        vk::AccessFlagBits2::eShaderRead, desc.view_info.range);""",
         """                    auto new_layout = image.info.props.is_depth
                                          ? vk::ImageLayout::eDepthStencilReadOnlyOptimal
                                          : vk::ImageLayout::eShaderReadOnlyOptimal;
                    vk::AccessFlags2 access{vk::AccessFlagBits2::eShaderRead};
                    if (BachataCompat::EldenRing() && image.info.props.is_depth &&
                        binding.is_target && db_desc.first == image_id &&
                        !db_desc.second.view_info.is_storage) {
                        const auto& regs = liverpool->DrawRegs();
                        const bool stencil_write =
                            image.info.props.has_stencil && regs.depth_control.stencil_enable;
                        new_layout = !image.info.props.has_stencil
                            ? vk::ImageLayout::eDepthReadOnlyOptimal : stencil_write
                            ? vk::ImageLayout::eDepthReadOnlyStencilAttachmentOptimal
                            : vk::ImageLayout::eDepthStencilReadOnlyOptimal;
                        const bool clear = regs.depth_render_control.depth_clear_enable ||
                            texture_cache.IsMetaCleared(regs.depth_htile_data_base.GetAddress(),
                                                        db_desc.second.view_info.range.base.layer);
                        if (!stencil_write && !clear && regs.depth_buffer.DepthValid() &&
                            !regs.depth_render_control.stencil_clear_enable && !binding.force_general &&
                            image.info.resources == VideoCore::SubresourceExtent{} &&
                            image.backing->subresource_states.empty()) {
                            // One producer barrier covers both readers before the draw.
                            access |= vk::AccessFlagBits2::eDepthStencilAttachmentRead;
                        }
                    }
                    needs_barrier |= runtime.Transit(
                        &image, new_layout, vk::PipelineStageFlagBits2::eAllCommands,
                        access, image_view.info.range);""")
    edit(raster, """        needs_barrier |= runtime.Transit(&image, new_layout,
                                         vk::PipelineStageFlagBits2::eEarlyFragmentTests |
                                             vk::PipelineStageFlagBits2::eLateFragmentTests,
                                         vk::AccessFlagBits2::eDepthStencilAttachmentWrite |
                                             vk::AccessFlagBits2::eDepthStencilAttachmentRead,
                                         desc.view_info.range);""",
         """        auto stages = vk::PipelineStageFlagBits2::eEarlyFragmentTests |
                      vk::PipelineStageFlagBits2::eLateFragmentTests;
        vk::AccessFlags2 access = vk::AccessFlagBits2::eDepthStencilAttachmentRead |
                                  vk::AccessFlagBits2::eDepthStencilAttachmentWrite;
        if (BachataCompat::EldenRing()) {
            constexpr auto both_reads = vk::AccessFlagBits2::eShaderRead |
                                        vk::AccessFlagBits2::eDepthStencilAttachmentRead;
            const auto& backing = *image.backing;
            const bool sampled_scope_ready = !image.binding.is_bound ||
                (image.info.resources == VideoCore::SubresourceExtent{} &&
                 backing.subresource_states.empty() && backing.state.layout == new_layout &&
                 backing.state.access_mask == both_reads &&
                 bool(backing.state.pl_stage & vk::PipelineStageFlagBits2::eAllCommands));
            if (sampled_scope_ready && !image.binding.force_general &&
                regs.depth_buffer.DepthValid() && !desc.view_info.is_storage && !stencil_write &&
                !is_depth_clear && !is_stencil_clear) {
                state.depth_store_op = state.stencil_store_op = vk::AttachmentStoreOp::eNone;
                access = vk::AccessFlagBits2::eDepthStencilAttachmentRead;
            }
            if (image.binding.is_bound) {
                stages |= vk::PipelineStageFlagBits2::eAllGraphics;
                access |= vk::AccessFlagBits2::eShaderRead;
            }
        }
        needs_barrier |= runtime.Transit(&image, new_layout, stages, access, image_view.info.range);""")

    image = "texture_cache/image.cpp"
    edit(image, """        for (u32 mip : mips) {
            for (u32 layer : layers) {
                // NOTE: these loops may produce a lot of small barriers.
                // If this becomes a problem, we can optimize it by merging adjacent barriers.""",
         """        const bool merge_layers = BachataCompat::SpiderMan() || BachataCompat::EldenRing();
        const size_t first_barrier = barriers.size();
        for (u32 mip : mips) {
            for (u32 layer : layers) {""")
    edit(image, """                if (state.layout != dst_layout || state.access_mask != dst_mask || is_write) {
                    barriers.emplace_back(vk::ImageMemoryBarrier2{""",
         """                if (state.layout != dst_layout || state.access_mask != dst_mask || is_write) {
                    const auto src_stage = depth_source_scope(state);
                    if (merge_layers && barriers.size() > first_barrier) {
                        auto& previous = barriers.back();
                        auto& range = previous.subresourceRange;
                        if (range.baseMipLevel == mip &&
                            range.baseArrayLayer + range.layerCount == layer &&
                            previous.oldLayout == state.layout && previous.srcStageMask == src_stage &&
                            previous.srcAccessMask == state.access_mask) {
                            ++range.layerCount;
                            state = {dst_stage, dst_mask, dst_layout};
                            continue;
                        }
                    }
                    barriers.emplace_back(vk::ImageMemoryBarrier2{""")
