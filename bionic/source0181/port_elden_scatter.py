"""Adapt the Daedalus Elden scatter and neutral-volume dispatches to shared Vulkan."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src/video_core"
    shader = src / "renderer_vulkan/vk_shader_hle.cpp"
    source = shader.read_text()

    def replace(old: str, new: str) -> None:
        nonlocal source
        if source.count(old) != 1:
            raise ValueError(f"Elden scatter anchor changed: {old[:90]!r}")
        source = source.replace(old, new)

    (src / "renderer_vulkan/elden_copy.h").write_text(COPY_RULES)
    replace('#include "shader_recompiler/info.h"',
            """#include <bit>
#include <functional>
#include "common/bachata_compat_profile.h"
#include "core/memory.h"
#include "shader_recompiler/info.h"
#include "video_core/amdgpu/liverpool.h"
#include "video_core/renderer_vulkan/elden_copy.h"
""".rstrip())
    replace("bool ExecuteShaderHLE(const Shader::Info& info,", SCATTER + "\n\nbool ExecuteShaderHLE(const Shader::Info& info,")
    replace("    case COPY_SHADER_HASH:", """    case EldenCopy::ShaderHash:
        return ExecuteEldenScatterCopy(info, cs_program, rasterizer);
    case 0x41db471c:
        return ExecuteEldenNeutralVolume(info, cs_program, rasterizer);
    case COPY_SHADER_HASH:""")
    shader.write_text(source)

    header = src / "texture_cache/texture_cache.h"
    text = header.read_text()
    old = "    void InvalidateMemoryFromGPU(VAddr address, size_t max_size);"
    if text.count(old) != 1:
        raise ValueError("Elden scatter texture invalidation anchor changed")
    header.write_text(text.replace(old, "    void InvalidateMemoryFromGPU(VAddr address, size_t max_size);\n"
                                       "    void InvalidateScatterDestination(VAddr address, size_t size);"))
    metadata = src / "texture_cache/surface_metadata.h"
    text = metadata.read_text()
    anchor = "    std::optional<Type> TypeAt(std::uint64_t address) const {"
    if text.count(anchor) != 1:
        raise ValueError("Elden scatter metadata lookup anchor changed")
    metadata.write_text(text.replace(anchor, """    bool Overlaps(std::uint64_t address, std::uint64_t size) const {
        if (!size) return false;
        std::scoped_lock lock{mutex};
        for (const auto& [base, entry] : entries) {
            if (base >= address) return base - address < size;
            if (address - base < entry.size) return true;
        }
        return false;
    }

""" + anchor))
    texture = src / "texture_cache/texture_cache.cpp"
    text = texture.read_text()
    anchor = "void TextureCache::InvalidateMemoryFromGPU(VAddr address, size_t max_size) {"
    if text.count(anchor) != 1:
        raise ValueError("Elden scatter texture ownership anchor changed")
    texture.write_text(text.replace(anchor, """bool TextureCache::HasImageOrMetadataInRange(VAddr address, size_t size) {
    if (!size) return false;
    std::scoped_lock lock{mutex};
    bool found = false;
    ForEachImageInRegion(address, size, [&](ImageId, Image&) {
        found = true;
        return true;
    });
    return found || surface_metadata.Overlaps(address, size);
}

void TextureCache::InvalidateScatterDestination(VAddr address, size_t size) {
    std::scoped_lock lock{mutex};
    CancelImageReadbacks(address, size);
    ForEachImageInRegion(address, size, [&](ImageId, Image& image) {
        if (image.Overlaps(address, size)) image.flags |= ImageFlagBits::GpuDirty;
    });
}

""" + anchor))
    text = header.read_text()
    anchor = "    void InvalidateScatterDestination(VAddr address, size_t size);"
    if text.count(anchor) != 1:
        raise ValueError("Elden scatter alias guard anchor changed")
    header.write_text(text.replace(anchor, anchor + """
    bool HasImageOrMetadataInRange(VAddr address, size_t size);"""))


def apply_destination_bound(root: Path) -> None:
    renderer = root / "src/video_core/renderer_vulkan"
    declarations = renderer / "vk_rasterizer.h"
    text = declarations.read_text()
    binding = "    void BindBuffers(const Shader::Info& stage, Shader::Backend::Bindings& binding,"
    if text.count(binding) != 1:
        raise ValueError("Elden scatter fallback declaration changed")
    declarations.write_text(text.replace(binding, """    std::pair<u32, u64> BoundEldenCopyDestination(const Shader::Info& stage);
""" + binding))
    rasterizer = renderer / "vk_rasterizer.cpp"
    text = rasterizer.read_text()
    header = '#include "video_core/renderer_vulkan/vk_rasterizer.h"'
    binding = "void Rasterizer::BindBuffers(const Shader::Info& stage,"
    if text.count(header) != 1 or text.count(binding) != 1:
        raise ValueError("Elden scatter fallback definition changed")
    text = text.replace(header, header + '\n#include "video_core/renderer_vulkan/elden_copy.h"')
    text = text.replace(binding, BOUND_DESTINATION + "\n\n" + binding)
    start = text.index(binding)
    end = text.index("\n}", start)
    bind = text[start:end]
    anchor = "    for (const auto& desc : stage.buffers) {"
    assert bind.count(anchor) == 1
    bind = bind.replace(anchor, """    const auto [copy_slot, copy_bytes] = BoundEldenCopyDestination(stage);
""" + anchor)
    anchor = """            const u64 mapped = vsharp.base_address
                ? ((readconst || shadow || order_readconst) ? memory->ClampGpuRangeSize(vsharp.base_address, vsharp.GetSize())
                                        : memory->ClampRangeSize(vsharp.base_address, vsharp.GetSize())) : 0;"""
    if bind.count(anchor) != 1:
        raise ValueError("Elden scatter fallback range selection changed")
    bind = bind.replace(anchor, """            const bool use_copy_range = copy_bytes && slot == copy_slot;
            const u64 declared = use_copy_range ? copy_bytes : vsharp.GetSize();
            const u64 mapped = use_copy_range ? copy_bytes :
                vsharp.base_address ? ((readconst || shadow || order_readconst)
                    ? memory->ClampGpuRangeSize(vsharp.base_address, vsharp.GetSize())
                    : memory->ClampRangeSize(vsharp.base_address, vsharp.GetSize())) : 0;""")
    bind = bind.replace("if (size != vsharp.GetSize()) {", "if (size != declared) {", 1)
    bind = bind.replace("                                    vsharp.GetSize(),size,stage.pgm_hash,n);",
                        "                                    declared,size,stage.pgm_hash,n);", 1)
    rasterizer.write_text(text[:start] + bind + text[end:])


BOUND_DESTINATION = r'''
// Bound the compute fallback with the destination indices of the exact Port shader.
// This is only used if the dispatch could not be replaced by exact Vulkan copies.
std::pair<u32, u64> Rasterizer::BoundEldenCopyDestination(const Shader::Info& stage) {
    if (stage.pgm_hash != EldenCopy::ShaderHash || !BachataCompat::EldenRing() ||
        stage.buffers.size() > Shader::NUM_BUFFERS || stage.user_data.size() < 12) return {};
    const auto& cs = liverpool->GetCsRegs();
    const auto code = AmdGpu::GetParams(cs).code;
    if (!std::ranges::equal(code, EldenCopy::ShaderCode) || cs.start_x || cs.start_y ||
        cs.start_z || !cs.dim_x || !cs.dim_y || !cs.dim_z) return {};

    std::array<u32, 4> parameter_words{}, destination_words{};
    std::copy_n(stage.user_data.begin() + EldenCopy::ParameterSgpr, 4, parameter_words.begin());
    std::copy_n(stage.user_data.begin() + EldenCopy::DestinationSgpr, 4, destination_words.begin());
    std::array<EldenCopy::BoundDescriptor, Shader::NUM_BUFFERS> bindings{};
    for (u32 index = 0; index < stage.buffers.size(); ++index) {
        const auto& resource = stage.buffers[index];
        if (resource.IsSpecial() || !resource.is_formatted) continue;
        const auto sharp = stage.order_sharps.GetBuffer(stage, resource);
        bindings[index] = {std::bit_cast<std::array<u32, 4>>(sharp), true, resource.is_written};
    }
    const auto active = std::span{bindings}.first(stage.buffers.size());
    const u32 parameter_slot = EldenCopy::FindSlot(active, parameter_words, false);
    const u32 destination_slot = EldenCopy::FindSlot(active, destination_words, true);
    if (parameter_slot == EldenCopy::InvalidSlot || destination_slot == EldenCopy::InvalidSlot) return {};
    const auto input = std::bit_cast<AmdGpu::Buffer>(parameter_words);
    const auto output = std::bit_cast<AmdGpu::Buffer>(destination_words);
    const auto linear = [](const AmdGpu::Buffer& buffer) {
        return buffer.base_address && !(buffer.base_address & 3) && !buffer.swizzle_enable &&
               !buffer.cache_swizzle && buffer.Valid();
    };
    const u32 stride = input.GetStride();
    if (!linear(input) || !linear(output) || output.GetStride() != 4 ||
        output.num_records < 0x04000000 || !EldenCopy::IsLinearU32Word(destination_words[3]) ||
        !((stride == 12 && EldenCopy::IsLinearU32XYZWord(parameter_words[3])) ||
          (stride == 4 && EldenCopy::IsLinearU32Word(parameter_words[3])))) return {};

    u32 first = 0, groups = 1;
    if (cs.settings.num_user_regs >= 13 && stage.user_data.size() >= 13) {
        first = stage.user_data[12];
    } else if (cs.settings.num_user_regs == 12 && cs.settings.tgid_enable) {
        const std::array dimensions{cs.dim_x, cs.dim_y, cs.dim_z};
        const auto axis = static_cast<u32>(std::countr_zero(u32(cs.settings.tgid_enable)));
        if (axis >= dimensions.size()) return {};
        groups = dimensions[axis];
    } else {
        return {};
    }
    const u32 stride_words = stride / sizeof(u32);
    if (!EldenCopy::FitsParameterWindow(first, groups, input.num_records, stride_words)) return {};
    const u64 parameter_offset = u64(first) * stride;
    const VAddr address = input.base_address + parameter_offset;
    const u32 words = (groups - 1) * stride_words + 3;
    const u64 bytes = u64(words) * sizeof(u32);
    if (memory->ClampGpuRangeSize(address, bytes) != bytes) return {};

    std::vector<u32> table(words);
    texture_cache.ResolveImageReadbacks(address, bytes, true);
    if (buffer_cache.IsRegionGpuModified(address, bytes)) {
        const u64 input_bytes = u64(input.num_records) * stride;
        if (input_bytes > 4_MB || input_bytes != input.GetSize() ||
            memory->ClampGpuRangeSize(input.base_address, input_bytes) != input_bytes) return {};
        const auto [buffer, offset] =
            buffer_cache.ObtainBuffer(input.base_address, static_cast<u32>(input_bytes), false, true);
        const auto scratch = runtime.GetStagingPool().Request(bytes, VideoCore::MemoryType::HostCached, 16);
        const vk::BufferCopy copy{offset + parameter_offset, scratch.offset, bytes};
        runtime.CopyBuffer(buffer, scratch.buffer, std::span{&copy, 1});
        scheduler.Finish();
        scratch.Invalidate();
        std::memcpy(table.data(), scratch.mapped, bytes);
    } else if (!memory->TryReadBacking(address, table.data(), bytes)) {
        return {};
    }

    const u32 records = EldenCopy::DestinationRecords(table, cs.num_thread_x.full, output.num_records,
                                                      stride_words);
    const u64 written = u64(records) * sizeof(u32);
    if (records >= output.num_records || EldenCopy::Overlaps(output.base_address, written, address, bytes) ||
        memory->ClampGpuRangeSize(output.base_address, written) != written) return {};
    return {destination_slot, written};
}
'''


SCATTER = r'''
static bool ExecuteEldenScatterCopy(const Shader::Info& info, const AmdGpu::ComputeProgram& cs,
                                    Rasterizer& rasterizer) {
    if (!BachataCompat::EldenRing()) return false;
    if (cs.start_x || cs.start_y || cs.start_z || cs.dim_y != 1 || cs.dim_z != 1 ||
        cs.num_thread_y.full != 1 || cs.num_thread_z.full != 1 ||
        cs.num_thread_x.full == 0 || cs.num_thread_x.full > 1024 ||
        cs.dim_x == 0 || cs.dim_x > EldenCopy::MaxGroups) return false;
    const auto code = AmdGpu::GetParams(cs).code;
    if (!EldenCopy::MatchesCode(code)) return false;

    std::array<AmdGpu::Buffer, 3> descriptors{};
    std::array<bool, 3> seen{};
    for (const auto& resource : info.buffers) {
        if (resource.IsSpecial()) continue;
        const auto b = info.order_sharps.GetBuffer(info, resource);
        if (!resource.is_formatted || !b.Valid() || !b.base_address || (b.base_address & 3) ||
            b.swizzle_enable || b.cache_swizzle ||
            b.GetNumberFmt() != AmdGpu::NumberFormat::Uint) return false;
        const u32 slot = resource.is_written ? 2 : (b.GetStride() == 12 ? 1 : 0);
        const auto word = std::bit_cast<std::array<u32, 4>>(b)[3];
        const bool valid = slot == 1 ?
            b.GetStride() == 12 && b.GetDataFmt() == AmdGpu::DataFormat::Format32_32_32 &&
                EldenCopy::IsLinearU32XYZWord(word) :
            b.GetStride() == 4 && b.GetDataFmt() == AmdGpu::DataFormat::Format32 &&
                EldenCopy::IsLinearU32Word(word);
        if (seen[slot] || !valid) return false;
        const auto user = info.user_data;
        if (user.size() < slot * 4 + 4 ||
            !std::ranges::equal(std::bit_cast<std::array<u32, 4>>(b),
                                user.subspan(slot * 4, 4))) return false;
        descriptors[slot] = b;
        seen[slot] = true;
    }
    if (!std::ranges::all_of(seen, std::identity{})) return false;
    const auto& [source, control, dest] = descriptors;

    u32 first = 0;
    const u32 groups = cs.dim_x;
    if (cs.settings.num_user_regs == 12 && (u32(cs.settings.tgid_enable) & 1)) {
        // s12 is the X workgroup number.
    } else if (cs.settings.num_user_regs >= 13 && groups == 1 && info.user_data.size() > 12) {
        first = info.user_data[12];
    } else {
        return false;
    }
    if (!EldenCopy::FitsParameterWindow(first, groups, control.num_records, 3)) return false;
    auto* memory = Core::Memory::Instance();
    auto& cache = rasterizer.GetBufferCache();
    auto& runtime = rasterizer.GetRuntime();
    auto& textures = rasterizer.GetTextureCache();
    const VAddr control_address = control.base_address + u64(first) * 12;
    const u64 control_size = u64(groups) * 12;
    if (memory->ClampGpuRangeSize(control_address, control_size) != control_size) return false;
    std::vector<u32> table(groups * 3);
    if (cache.IsRegionGpuModified(control_address, control_size)) {
        const auto [buffer, offset] = cache.ObtainBuffer(control_address, control_size, false);
        auto scratch = runtime.GetStagingPool().Request(control_size, VideoCore::MemoryType::HostCached, 16);
        const vk::BufferCopy copy{offset, scratch.offset, control_size};
        runtime.CopyBuffer(buffer, scratch.buffer, std::span{&copy, 1});
        rasterizer.Finish();
        scratch.Invalidate();
        std::memcpy(table.data(), scratch.mapped, control_size);
    } else if (!memory->TryReadBacking(control_address, table.data(), control_size)) {
        return false;
    }

    std::vector<EldenCopy::CopyRange> ranges;
    ranges.reserve(groups);
    for (u32 i = 0; i < groups; ++i) {
        const auto* xyz = table.data() + 3 * i;
        const u64 count = std::min(u64(xyz[2]) + 1, u64(cs.num_thread_x.full));
        if (u64(xyz[0]) + count > dest.num_records || u64(xyz[1]) + count > source.num_records)
            return false;
        auto range = EldenCopy::RecordRange(xyz[0], xyz[1], xyz[2], cs.num_thread_x.full,
                                            source.num_records, dest.num_records);
        if (range.size == 0) continue;
        range.src += source.base_address;
        range.dst += dest.base_address;
        if (memory->ClampGpuRangeSize(range.src, range.size) != range.size ||
            memory->ClampGpuRangeSize(range.dst, range.size) != range.size ||
            EldenCopy::Overlaps(range.dst, range.size, control_address, control_size)) return false;
        if (!ranges.empty() && EldenCopy::Contiguous(ranges.back(), range)) {
            ranges.back().size += range.size;
        } else {
            ranges.push_back(range);
        }
    }
    if (!EldenCopy::ValidateDisjointWrites(ranges)) return false;
    // Elden's Port only coalesces ranges that can use the CPU-backed stream.
    EldenCopy::CoalesceCpuRanges(ranges, cache.ReadConstStreamThreshold(),
        [&](VAddr address, u64 size) {
            return !cache.IsRegionGpuModified(address, size) &&
                   !textures.HasImageOrMetadataInRange(address, size);
        });
    for (const auto& range : ranges) {
        const auto [src_buf, src_offset] = cache.ObtainBuffer(range.src, range.size, false, true);
        const auto [dst_buf, dst_offset] = cache.ObtainBuffer(range.dst, range.size, true);
        const vk::BufferCopy copy{src_offset, dst_offset, range.size};
        runtime.CopyBuffer(src_buf, dst_buf, std::span{&copy, 1});
        textures.InvalidateScatterDestination(range.dst, range.size);
    }
    return true;
}

static bool ExecuteEldenNeutralVolume(const Shader::Info& info, const AmdGpu::ComputeProgram& cs,
                                     Rasterizer& rasterizer) {
    if (!BachataCompat::EldenRing() || cs.dim_z != 1) return false;
    const Shader::ImageResource* output = nullptr;
    for (const auto& resource : info.images) {
        if (!resource.is_written) continue;
        if (output || resource.array_size || resource.is_array || resource.is_atomic) return false;
        output = &resource;
    }
    if (!output) return false;
    const auto sharp = info.order_sharps.GetImage(info, *output, Shader::IsBachataMappedImageBase);
    VideoCore::TextureCache::ImageDesc desc{sharp, *output};
    const auto& image = desc.info;
    if (!image.guest_address || !image.props.is_volume ||
        image.pixel_format != vk::Format::eR16G16B16A16Sfloat ||
        image.size != VideoCore::Extent3D{96, 56, 26} ||
        image.resources != VideoCore::SubresourceExtent{} || image.num_samples != 1) return false;
    auto& cache = rasterizer.GetTextureCache();
    const auto id = cache.FindImage(desc, true);
    auto& resolved = cache.GetImage(id);
    if (resolved.info.guest_address != image.guest_address ||
        resolved.info.pixel_format != image.pixel_format || resolved.info.size != image.size)
        return false;
    cache.UpdateImage(id);
    vk::ClearValue clear{};
    clear.color = vk::ClearColorValue(std::array{0.f, 0.f, 0.f, 1.f});
    rasterizer.GetRuntime().ClearImage(&resolved, desc.view_info.range, clear);
    cache.PublishAliasWrite(id);
    return true;
}
'''

COPY_RULES = r'''// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <algorithm>
#include <array>
#include <limits>
#include <span>
#include <utility>
#include <vector>
#include "common/types.h"

namespace Vulkan::EldenCopy {

constexpr u64 ShaderHash = 0xa3dcd95b;
// Exact Elden Ring Port shader code before the binary footer.
constexpr std::array<u32, 20> ShaderCode{
    0xbeeb03ff, 13,         0x7e02020c, 0xe0082000, 0x80010101,
    0xbf8c0f70, 0x7dac0103, 0xbf88000b, 0xd2ba0002, 0x04010102,
    0xe0002000, 0x80000202, 0xd2ba0000, 0x04010101, 0xd1a80000,
    0x0002000a, 0xbf8c0f70, 0xe0102000, 0x80020200, 0xbf810000,
};
constexpr u32 MaxGroups = 4096;

constexpr bool MatchesCode(std::span<const u32> code) {
    return code.size() >= ShaderCode.size() &&
           std::ranges::equal(ShaderCode, code.first(ShaderCode.size()));
}

struct CopyRange {
    u64 src{}, dst{}, size{};
};
constexpr CopyRange RecordRange(u32 dst, u32 src, u32 last, u32 threads,
                                u32 src_records, u32 dst_records) {
    if (src >= src_records || dst >= dst_records || !threads) return {};
    const u64 count = std::min({u64(last) + 1, u64(threads),
                               u64(src_records) - src, u64(dst_records) - dst});
    return {u64(src)*4, u64(dst)*4, count*4};
}
constexpr bool Overlaps(u64 a, u64 as, u64 b, u64 bs) {
    return a < b + bs && b < a + as;
}
constexpr bool Contiguous(const CopyRange& a, const CopyRange& b) {
    return a.src + a.size == b.src && a.dst + a.size == b.dst;
}
// Replacement copies require disjoint writes and no reads that alias a write.
inline bool ValidateDisjointWrites(std::span<const CopyRange> ranges) {
    if (ranges.size() <= 1) {
        return ranges.empty() ||
               !Overlaps(ranges[0].src, ranges[0].size, ranges[0].dst, ranges[0].size);
    }

    std::vector<CopyRange> reads(ranges.begin(), ranges.end());
    std::ranges::sort(reads, {}, &CopyRange::src);
    std::vector<CopyRange> writes(ranges.begin(), ranges.end());
    std::ranges::sort(writes, {}, &CopyRange::dst);
    size_t read = 0;
    u64 last_write_end = 0;
    u64 last_read_end = 0;
    for (const auto& write : writes) {
        const u64 write_end = write.dst + write.size;
        while (read < reads.size() && reads[read].src < write_end) {
            last_read_end = std::max(last_read_end, reads[read].src + reads[read].size);
            ++read;
        }
        if (last_write_end > write.dst || last_read_end > write.dst) {
            return false;
        }
        last_write_end = write_end;
    }
    return true;
}

// Call after validating both disjoint guest writes and read/write overlap.
inline void CoalesceCpuRanges(std::vector<CopyRange>& ranges, u64 max_size,
                              auto&& is_cpu_source) {
    if (ranges.size() < 8) return;
    u64 src_begin = ~0ull, src_end = 0, dst_begin = ~0ull, dst_end = 0;
    for (const auto& range : ranges) {
        src_begin = std::min(src_begin, range.src);
        src_end = std::max(src_end, range.src + range.size);
        dst_begin = std::min(dst_begin, range.dst);
        dst_end = std::max(dst_end, range.dst + range.size);
    }
    const bool separate_pages = ((src_end - 1) >> 12) < (dst_begin >> 12) ||
                                ((dst_end - 1) >> 12) < (src_begin >> 12);
    const u64 size = src_end - src_begin;
    if (!separate_pages || size > 1024 * 1024 || !is_cpu_source(src_begin, size)) return;

    auto merged = ranges;
    std::ranges::sort(merged, {}, &CopyRange::dst);
    size_t count = 0;
    for (const auto& range : merged) {
        if (count && range.size <= max_size && merged[count - 1].size <= max_size - range.size &&
            Contiguous(merged[count - 1], range)) {
            merged[count - 1].size += range.size;
        } else {
            merged[count++] = range;
        }
    }
    if (count < ranges.size()) {
        merged.resize(count);
        ranges = std::move(merged);
    }
}

constexpr u32 InvalidSlot = ~0u;
constexpr u32 ParameterSgpr = 4; // BUFFER_LOAD_FORMAT_XYZ: s[4:7]
constexpr u32 DestinationSgpr = 8; // BUFFER_STORE_FORMAT_X: s[8:11]

struct BoundDescriptor {
    std::array<u32, 4> words{};
    bool valid{};
    bool written{};
};

// The recompiler may number the two read descriptors in instruction-use order,
// not SGPR order. Match the descriptor actually used by the known shader.
constexpr u32 FindSlot(std::span<const BoundDescriptor> bindings,
                       const std::array<u32, 4>& expected, bool written) {
    u32 result = InvalidSlot;
    for (u32 i = 0; i < bindings.size(); ++i) {
        if (!bindings[i].valid || bindings[i].written != written ||
            bindings[i].words != expected) continue;
        if (result != InvalidSlot) return InvalidSlot;
        result = i;
    }
    return result;
}

// V# fields used by BUFFER_LOAD_FORMAT_X/XYZ and BUFFER_STORE_FORMAT_X.
// Memory type and inactive swizzle/element/index fields do not change a linear
// R32_UINT access. Keep the destination selection, numeric/data formats, ADD_TID
// and buffer type exact (the caller checks stride and the swizzle enable bits).
constexpr bool IsLinearU32Word(u32 word) {
    return (word & 0xc087ffffu) == 0x00024004u;
}

constexpr bool FitsParameterWindow(u32 first, u32 groups, u32 records, u32 stride_words = 1) {
    if (!groups || groups > MaxGroups || (stride_words != 1 && stride_words != 3)) return false;
    return u64(first) + groups + (stride_words == 1 ? 2 : 0) <= records;
}

// BUFFER_LOAD_FORMAT_XYZ accepts a linear UINT XYZ record. Only the first
// three destination selectors matter; the unused W selector may vary.
constexpr bool IsLinearU32XYZWord(u32 word) {
    return (word & 0xc087f1ffu) == (0x0006c000u | 4u | (5u << 3) | (6u << 6));
}

// The three components are destination index, source index and inclusive
// local-thread limit. A stride-12 V# reads non-overlapping XYZ records.
constexpr u32 DestinationRecords(std::span<const u32> table, u32 threads, u32 original,
                                 u32 stride_words = 1) {
    if ((stride_words != 1 && stride_words != 3) || table.size() < 3 ||
        table.size() > MaxGroups * stride_words + (stride_words == 1 ? 2 : 0) ||
        (stride_words == 3 && table.size() % 3 != 0) || threads == 0 || threads > 1024) {
        return original;
    }
    u64 records = 0;
    for (size_t group = 0; group + 2 < table.size(); group += stride_words) {
        const u32 first = table[group];
        const u64 count = std::min(u64(table[group + 2]) + 1, u64(threads));
        const u64 end = first + count;
        if (end > std::numeric_limits<u32>::max()) {
            return original;
        }
        if (first < original) {
            records = std::max(records, std::min(end, u64(original)));
        }
    }
    return records != 0 ? static_cast<u32>(records) : original;
}

} // namespace Vulkan::EldenCopy
'''
