"""Use the Daedalus ports' immutable constants and ring epochs."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    vk = root / "src/video_core/renderer_vulkan"
    donor = Path(__file__).parent / "retail_renderer/vk_constant_ring.h"
    shutil.copyfile(donor, vk / donor.name)

    def edit(name, old, new):
        path = vk / name
        code = path.read_text()
        if code.count(old) != 1:
            raise ValueError(f"Daedalus constant ring anchor changed in {name}: {old[:90]!r}")
        path.write_text(code.replace(old, new))

    header = "vk_rasterizer.h"
    edit(header, "    void ResetBindings(bool is_compute);", """    void ResetBindings(bool is_compute);
    bool BindDaedalusConstants(const Shader::BufferResource& desc, VAddr address, u64 size,
                            u64 alignment, Shader::Backend::Bindings& binding,
                            Shader::PushData& push_data);
    ConstantRing& DaedalusConstantRing();
    bool use_daedalus_constants{};
    std::unique_ptr<ConstantRing> daedalus_constants;""")
    edit(header, "class Runtime;", "class Runtime;\nclass ConstantRing;")

    raster = "vk_rasterizer.cpp"
    edit(raster, '#include "video_core/renderer_vulkan/vk_instance.h"',
         '#include "video_core/renderer_vulkan/vk_instance.h"\n'
         '#include "video_core/renderer_vulkan/vk_constant_ring.h"')
    edit(raster, "    ++retail_stream_draw;", """    ++retail_stream_draw;
    use_daedalus_constants = (BachataCompat::EldenRing() || BachataCompat::SpiderMan()) &&
                             liverpool->DrawPipelineEnabled();
    if (daedalus_constants) daedalus_constants->NextEpochIfFull();""")
    edit(raster, "void Rasterizer::ResetBindings(bool is_compute) {", """void Rasterizer::ResetBindings(bool is_compute) {
    if (daedalus_constants) daedalus_constants->Stamp();""")
    edit(raster, "void Rasterizer::BindBuffers(const Shader::Info& stage,", """ConstantRing& Rasterizer::DaedalusConstantRing() {
    if (!daedalus_constants) {
        daedalus_constants = std::make_unique<ConstantRing>(instance, scheduler);
    }
    return *daedalus_constants;
}

bool Rasterizer::BindDaedalusConstants(const Shader::BufferResource& desc, VAddr address, u64 size,
                                    u64 alignment, Shader::Backend::Bindings& binding,
                                    Shader::PushData& push_data) {
    if (!use_daedalus_constants || desc.is_written || desc.is_formatted || !size ||
        size > VideoCore::BufferCache::ReadConstStreamThreshold()) {
        return false;
    }
    texture_cache.ResolveImageReadbacks(address, size, true);
    if (buffer_cache.IsRegionGpuModified(address, size)) {
        return false;
    }
    const u64 generation = memory->MappingGeneration();
    std::array<u8, VideoCore::BufferCache::ReadConstStreamThreshold()> snapshot;
    if ((generation & 1) || !memory->TryReadBacking(address, snapshot.data(), size) ||
        generation != memory->MappingGeneration()) {
        return false;
    }
    auto& ring = DaedalusConstantRing();
    const auto offset = ring.Copy(address, std::span(snapshot).first(size), alignment);
    if (!offset) {
        return false;
    }
    push_data.AddOffset(binding.buffer, 0);
    buffer_infos.emplace_back(ring.Buffer().Handle(), *offset, size);
    return true;
}

void Rasterizer::BindBuffers(const Shader::Info& stage,""")
    edit(raster, """                } else {
                    const auto offset = vk_buffer.Copy(stage.flattened_ud_buf.data(), ubo_size, alignment);
                    buffer_infos.emplace_back(vk_buffer.Handle(), offset, ubo_size);
                }
            } else if (desc.buffer_type == Shader::BufferType::ClipPlanes) {""", """                } else {
                    std::optional<u64> ring_offset;
                    if (use_daedalus_constants && ubo_size) {
                        const auto* bytes = reinterpret_cast<const u8*>(stage.flattened_ud_buf.data());
                        ring_offset = DaedalusConstantRing().Copy(0, {bytes, ubo_size}, alignment);
                    }
                    if (ring_offset) {
                        buffer_infos.emplace_back(DaedalusConstantRing().Buffer().Handle(),
                                                  *ring_offset, ubo_size);
                    } else {
                        const auto offset = vk_buffer.Copy(stage.flattened_ud_buf.data(), ubo_size, alignment);
                        buffer_infos.emplace_back(vk_buffer.Handle(), offset, ubo_size);
                    }
                }
            } else if (desc.buffer_type == Shader::BufferType::ClipPlanes) {""")
    edit(raster, """            } else {
                const u64 size = readconst ? (bounded & ~u64{3}) : bounded;
                if (size != vsharp.GetSize()) {""", """            } else if (!BindDaedalusConstants(desc, vsharp.base_address,
                                           readconst ? (bounded & ~u64{3}) : bounded,
                                           alignment, binding, push_data)) {
                const u64 size = readconst ? (bounded & ~u64{3}) : bounded;
                if (size != vsharp.GetSize()) {""")
