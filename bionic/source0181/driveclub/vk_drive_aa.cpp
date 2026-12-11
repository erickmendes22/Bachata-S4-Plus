// SPDX-License-Identifier: GPL-2.0-or-later
// Based on DRIVECLUB Android Port vk_drive_aa.cpp, revision 5547c1d.
#ifdef BACHATA_DRIVE_FSR31
#include "video_core/renderer_vulkan/vk_drive_aa.h"

#include <cmath>

#include "ffx_vk_portable.h"
#include "video_core/host_shaders/dc_motion_comp.h"
#include "video_core/host_shaders/drive_aa_copy_comp.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_runtime.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/renderer_vulkan/vk_shader_util.h"
#include "video_core/texture_cache/texture_cache.h"

namespace Vulkan {
namespace {

constexpr auto Hdr = vk::Format::eB10G11R11UfloatPack32;
constexpr auto Compute = vk::PipelineStageFlagBits2::eComputeShader;
constexpr auto Read = vk::AccessFlagBits2::eShaderRead;
constexpr auto Write = vk::AccessFlagBits2::eShaderWrite;
constexpr auto General = vk::ImageLayout::eGeneral;
constexpr auto Color = vk::ImageAspectFlagBits::eColor;
constexpr auto Depth = vk::ImageAspectFlagBits::eDepth;
constexpr auto Sampled = vk::ImageUsageFlagBits::eSampled;
constexpr auto Storage = vk::ImageUsageFlagBits::eStorage;
constexpr u32 ContextFlags = FFX_VK_PORTABLE_CONTEXT_HDR_COLOR_INPUT |
                             FFX_VK_PORTABLE_CONTEXT_AUTO_EXPOSURE |
                             FFX_VK_PORTABLE_CONTEXT_DEPTH_INVERTED |
                             FFX_VK_PORTABLE_CONTEXT_DEPTH_INFINITE;

float Halton(u32 index, const u32 base) {
    float fraction = 1.0f;
    float result = 0.0f;
    for (; index; index /= base) {
        fraction /= float(base);
        result += fraction * float(index % base);
    }
    return result;
}

vk::Extent2D Size(const VideoCore::Image& image) {
    return {image.info.size.width, image.info.size.height};
}

bool SingleSurface(const VideoCore::Image& image, vk::Extent2D size) {
    const auto& info = image.backing->image.image_ci;
    return info.imageType == vk::ImageType::e2D &&
           info.samples == vk::SampleCountFlagBits::e1 &&
           info.extent == vk::Extent3D{size.width, size.height, 1} &&
           info.mipLevels == 1 && info.arrayLayers == 1;
}

vk::ImageView BaseView(VideoCore::Image& image, bool storage) {
    VideoCore::ImageViewInfo info;
    info.format = image.info.pixel_format;
    info.is_storage = storage;
    return *image.FindView(info, false).image_view;
}

FfxVkPortableImage Describe(vk::Image image, vk::Format format, vk::Extent2D size,
                            vk::ImageUsageFlags usage, vk::ImageAspectFlags aspect,
                            FfxVkPortableResourceState state) {
    FfxVkPortableImage info{};
    info.structSize = sizeof(info);
    info.image = image;
    info.format = static_cast<VkFormat>(format);
    info.extent = {size.width, size.height};
    info.mipCount = 1;
    info.arrayLayers = 1;
    info.usage = static_cast<VkImageUsageFlags>(usage);
    info.aspect = static_cast<VkImageAspectFlags>(aspect);
    info.state = state;
    return info;
}

void Barrier(vk::CommandBuffer cmd, vk::Image image, vk::ImageLayout previous,
             vk::PipelineStageFlags2 source_stage, vk::AccessFlags2 source,
             vk::PipelineStageFlags2 destination_stage, vk::AccessFlags2 destination) {
    const vk::ImageMemoryBarrier2 barrier{
        .srcStageMask = source_stage,
        .srcAccessMask = source,
        .dstStageMask = destination_stage,
        .dstAccessMask = destination,
        .oldLayout = previous,
        .newLayout = General,
        .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
        .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
        .image = image,
        .subresourceRange = {Color, 0, 1, 0, 1},
    };
    cmd.pipelineBarrier2({.imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &barrier});
}

} // namespace

DriveAA::DriveAA(const Instance& instance_, Scheduler& scheduler_, Runtime& runtime_,
                 VideoCore::TextureCache& texture_cache_)
    : instance{instance_}, scheduler{scheduler_}, runtime{runtime_}, texture_cache{texture_cache_} {}

DriveAA::~DriveAA() {
    ReleaseResources();
}

void DriveAA::ReleaseResources() {
    for (auto& [mapping, view] : swizzled_views) {
        view.reset();
    }
    result_view.reset();
    motion_view.reset();
    result_image.Destroy();
    motion_image.Destroy();
    if (context) {
        ffxVkPortableUpscaleContextDestroy(context);
        context = nullptr;
    }
}

void DriveAA::CreatePipelines() {
    if (motion_pipeline.handle) {
        return;
    }
    const auto device = instance.GetDevice();
    const auto create = [&](Pipeline& pipeline, std::span<const vk::DescriptorType> types,
                            u32 constant_size, std::span<const u32> code) {
        std::array<vk::DescriptorSetLayoutBinding, 6> bindings{};
        for (u32 i = 0; i < types.size(); ++i) {
            bindings[i] = {i, types[i], 1, vk::ShaderStageFlagBits::eCompute};
        }
        pipeline.descriptors = Check(device.createDescriptorSetLayoutUnique({
            .flags = vk::DescriptorSetLayoutCreateFlagBits::ePushDescriptorKHR,
            .bindingCount = static_cast<u32>(types.size()),
            .pBindings = bindings.data(),
        }));
        const vk::PushConstantRange range{vk::ShaderStageFlagBits::eCompute, 0, constant_size};
        pipeline.layout = Check(device.createPipelineLayoutUnique({
            .setLayoutCount = 1,
            .pSetLayouts = &*pipeline.descriptors,
            .pushConstantRangeCount = 1,
            .pPushConstantRanges = &range,
        }));
        const auto shader = CompileSPV(code, device);
        pipeline.handle = Check(device.createComputePipelineUnique({}, {
            .stage = {.stage = vk::ShaderStageFlagBits::eCompute, .module = shader, .pName = "main"},
            .layout = *pipeline.layout,
        }));
        device.destroyShaderModule(shader);
    };
    using Type = vk::DescriptorType;
    constexpr std::array motion_types{Type::eStorageBuffer, Type::eStorageBuffer,
        Type::eStorageBuffer, Type::eSampledImage, Type::eSampledImage, Type::eStorageImage};
    constexpr std::array copy_types{Type::eStorageImage, Type::eStorageImage};
    create(motion_pipeline, motion_types, 8 * sizeof(u32), DC_MOTION_COMP);
    create(copy_pipeline, copy_types, 2 * sizeof(float), DRIVE_AA_COPY_COMP);
}

bool DriveAA::EnsureResources(vk::Extent2D render, vk::Extent2D output) {
    if (context && render == render_size && output == output_size) {
        return true;
    }
    if (context) {
        scheduler.Finish();
        ReleaseResources();
    }
    FfxVkPortableDeviceInfo device{};
    device.structSize = sizeof(device);
    device.instance = instance.GetInstance();
    device.device = instance.GetDevice();
    device.physicalDevice = instance.GetPhysicalDevice();
    device.getDeviceProcAddr = VULKAN_HPP_DEFAULT_DISPATCHER.vkGetDeviceProcAddr;
    device.queue = instance.GetGraphicsQueue();
    device.queueFamilyIndex = instance.GetGraphicsQueueFamilyIndex();
    device.shaderFloat16Enabled = instance.IsShaderFloat16Supported();
    device.subgroupSizeControlEnabled = instance.IsSubgroupSizeControlEnabled();
    device.shaderStorageImageWriteWithoutFormatEnabled =
        instance.IsStorageImageWriteWithoutFormatSupported();
    device.synchronization2Enabled = VK_TRUE;

    FfxVkPortableUpscaleCreateInfo create{};
    create.structSize = sizeof(create);
    create.flags = ContextFlags;
    create.maxRenderSize = {render.width, render.height};
    create.maxOutputSize = {output.width, output.height};
    const auto status = ffxVkPortableUpscaleContextCreate(&device, &create, &context);
    if (status != FFX_VK_PORTABLE_OK) {
        LOG_WARNING(Render_Vulkan, "DRIVECLUB FSR 3.1 context unavailable, status={}", int(status));
        failed = true;
        return false;
    }

    const auto make = [&](VideoCore::UniqueImage& image, vk::UniqueImageView& view,
                          vk::Format format, vk::Extent2D size) {
        image = VideoCore::UniqueImage(instance.GetDevice(), instance.GetAllocator());
        image.Create({
            .imageType = vk::ImageType::e2D,
            .format = format,
            .extent = {size.width, size.height, 1},
            .mipLevels = 1,
            .arrayLayers = 1,
            .samples = vk::SampleCountFlagBits::e1,
            .tiling = vk::ImageTiling::eOptimal,
            .usage = Sampled | Storage,
            .initialLayout = vk::ImageLayout::eUndefined,
        });
        view = Check(instance.GetDevice().createImageViewUnique({
            .image = vk::Image(image),
            .viewType = vk::ImageViewType::e2D,
            .format = format,
            .subresourceRange = {Color, 0, 1, 0, 1},
        }));
    };
    make(motion_image, motion_view, vk::Format::eR16G16Sfloat, render);
    make(result_image, result_view, vk::Format::eR16G16B16A16Sfloat, output);
    CreatePipelines();
    render_size = render;
    output_size = output;
    reset = true;
    frame_id = 0;
    LOG_INFO(Render_Vulkan, "DRIVECLUB FSR 3.1 render {}x{} output {}x{}",
             render.width, render.height, output.width, output.height);
    return true;
}

void DriveAA::SetDepth(VideoCore::ImageId id, const VideoCore::Image& image) {
    const auto size = Size(image);
    const u64 area = u64{size.width} * size.height;
    if (!size.width || size.height < 360 || size.width <= size.height ||
        !SingleSurface(image, size) || !(image.usage_flags & Sampled) ||
        !(image.aspect_mask & Depth)) {
        return;
    }
    if (auto* previous = texture_cache.FindLiveImage(scene.depth, scene.depth_uid)) {
        const auto old_size = Size(*previous);
        if (area < u64{old_size.width} * old_size.height) {
            return;
        }
    }
    scene.depth = id;
    scene.depth_uid = image.image_uid;
}

void DriveAA::BeginDraw(bool display, vk::Extent2D output) {
    composite_draw = display;
    composite_color = nullptr;
    if (display) {
        display_size = output;
    }
}

void DriveAA::AdvanceJitter() {
    const float factor = render_size.width && output_size.width > render_size.width
        ? float(output_size.width) / float(render_size.width) : 1.0f;
    const u32 phases = factor > 1.0f ? u32(std::ceil(8.0f * factor * factor)) : 16u;
    jitter_index = jitter_index % phases + 1;
    jitter = {(Halton(jitter_index, 2) - 0.5f) / factor,
              (Halton(jitter_index, 3) - 0.5f) / factor};
}

void DriveAA::CompositeDrawComplete() {
    if (composite_draw && jitter_due) {
        scene = {};
        pending = {};
        AdvanceJitter();
        jitter_due = false;
    }
    composite_draw = false;
    composite_color = nullptr;
}

std::array<float, 2> DriveAA::Jitter(VideoCore::ImageId id, u64 uid) const {
    return !failed && context && id && scene.depth == id && scene.depth_uid == uid
        ? jitter : std::array<float, 2>{};
}

bool DriveAA::HandleTemporal(VideoCore::Image& color, VideoCore::ImageId gbuffer_id,
                            VideoCore::Image& output, const CameraInputs& camera,
                            bool replace_dispatch) {
    auto* depth = texture_cache.FindLiveImage(scene.depth, scene.depth_uid);
    auto& gbuffer = texture_cache.GetImage(gbuffer_id);
    const auto size = Size(color);
    if (!depth || Size(*depth) != size || Size(output) != size || Size(gbuffer) != size ||
        !SingleSurface(color, size) || !SingleSurface(output, size) ||
        !SingleSurface(gbuffer, size) || !(output.usage_flags & Storage) ||
        !(color.usage_flags & Sampled) || !(gbuffer.usage_flags & Sampled)) {
        reset = true;
        return false;
    }
    const Scene input{scene.depth, scene.depth_uid, gbuffer_id, gbuffer.image_uid, camera};
    const bool late = display_size.width > size.width && display_size.height > size.height;
    const auto target = late ? display_size : size;
    if (replace_dispatch && !late) {
        return false;
    }
    const auto& src = color.backing->image.image_ci;
    const auto& dst = output.backing->image.image_ci;
    const bool copy = late && color.GetImage() != output.GetImage() &&
        src.format == Hdr && dst.format == Hdr &&
        (src.usage & vk::ImageUsageFlagBits::eTransferSrc) &&
        (dst.usage & vk::ImageUsageFlagBits::eTransferDst);
    if (replace_dispatch && !copy) {
        return false;
    }
    if (!EnsureResources(size, target)) {
        return false;
    }
    jitter_due = true;
    if (!late) {
        Reconstruct(color, input, &output, size);
        return false;
    }
    if (copy) {
        runtime.CopyImage(&color, &output);
    }
    pending = input;
    pending_size = size;
    return replace_dispatch;
}

vk::ImageView DriveAA::Composite(VideoCore::Image& color, const vk::ComponentMapping& mapping) {
    if (!composite_draw || failed || color.info.pixel_format != Hdr || Size(color) != pending_size ||
        !SingleSurface(color, pending_size) || !(color.usage_flags & Sampled)) {
        return {};
    }
    if (pending.depth) {
        const Scene input = std::exchange(pending, {});
        if (Reconstruct(color, input, nullptr, display_size)) {
            composite_color = color.GetImage();
        }
    }
    if (color.GetImage() != composite_color) {
        return {};
    }
    if (mapping == vk::ComponentMapping{}) {
        return *result_view;
    }
    for (const auto& [key, view] : swizzled_views) {
        if (view && key == mapping) {
            return *view;
        }
    }
    auto& [key, view] = swizzled_views[next_swizzle++ % swizzled_views.size()];
    if (view) {
        auto prior = std::make_shared<vk::UniqueImageView>(std::move(view));
        scheduler.DeferOperation([prior] {});
    }
    key = mapping;
    view = Check(instance.GetDevice().createImageViewUnique({
        .image = vk::Image(result_image),
        .viewType = vk::ImageViewType::e2D,
        .format = vk::Format::eR16G16B16A16Sfloat,
        .components = mapping,
        .subresourceRange = {Color, 0, 1, 0, 1},
    }));
    return *view;
}

bool DriveAA::Reconstruct(VideoCore::Image& color, const Scene& input,
                          VideoCore::Image* output, vk::Extent2D target) {
    auto* depth = texture_cache.FindLiveImage(input.depth, input.depth_uid);
    auto* gbuffer = texture_cache.FindLiveImage(input.gbuffer, input.gbuffer_uid);
    const auto size = Size(color);
    if (!depth || !gbuffer || Size(*depth) != size || Size(*gbuffer) != size ||
        !SingleSurface(*depth, size) || !SingleSurface(*gbuffer, size) ||
        !EnsureResources(size, target)) {
        reset = true;
        return false;
    }

    scheduler.EndRendering();
    runtime.Transit(&color, General, Compute, Read);
    runtime.Transit(depth, General, Compute, Read);
    runtime.Transit(gbuffer, General, Compute, Read);
    runtime.FlushBarriers();
    const auto cmd = scheduler.CommandBuffer();

    constexpr auto all = vk::PipelineStageFlagBits2::eAllCommands;
    Barrier(cmd, motion_image, vk::ImageLayout::eUndefined, all, {}, Compute, Write);
    Barrier(cmd, result_image, vk::ImageLayout::eUndefined, all, {}, Compute, Write);

    const std::array<vk::DescriptorImageInfo, 3> images{{
        {.imageView = BaseView(*gbuffer, false), .imageLayout = General},
        {.imageView = BaseView(*depth, false), .imageLayout = General},
        {.imageView = *motion_view, .imageLayout = General},
    }};
    std::array<vk::WriteDescriptorSet, 6> writes{};
    using Type = vk::DescriptorType;
    for (u32 i = 0; i < input.camera.buffers.size(); ++i) {
        writes[i] = {.dstBinding = i, .descriptorCount = 1,
                    .descriptorType = Type::eStorageBuffer,
                    .pBufferInfo = &input.camera.buffers[i]};
        writes[i + 3] = {.dstBinding = i + 3, .descriptorCount = 1,
                        .descriptorType = i == 2 ? Type::eStorageImage : Type::eSampledImage,
                        .pImageInfo = &images[i]};
    }
    const struct {
        float width, height;
        std::array<float, 2> jitter;
        std::array<u32, 3> offsets;
        u32 pad{};
    } constants{float(size.width), float(size.height), jitter, {}};
    cmd.bindPipeline(vk::PipelineBindPoint::eCompute, *motion_pipeline.handle);
    cmd.pushDescriptorSetKHR(vk::PipelineBindPoint::eCompute, *motion_pipeline.layout, 0, writes);
    cmd.pushConstants(*motion_pipeline.layout, vk::ShaderStageFlagBits::eCompute,
                      0, sizeof(constants), &constants);
    cmd.dispatch((size.width + 7) / 8, (size.height + 7) / 8, 1);
    Barrier(cmd, motion_image, General, Compute, Write, Compute, Read);

    const auto now = std::chrono::steady_clock::now();
    float frame_time = std::chrono::duration<float, std::milli>(now - last_frame).count();
    if (!(frame_time > 0.0f && frame_time < 200.0f)) {
        reset = true;
        frame_time = 16.6f;
    }
    last_frame = now;

    constexpr auto read_state = FFX_VK_PORTABLE_RESOURCE_STATE_GENERIC_READ;
    FfxVkPortableUpscaleDispatchInfo info{};
    info.structSize = sizeof(info);
    info.commandBuffer = cmd;
    info.color = Describe(color.GetImage(), color.info.pixel_format, size,
                          color.usage_flags, Color, read_state);
    info.depth = Describe(depth->GetImage(), depth->info.pixel_format, size,
                          depth->usage_flags, Depth, read_state);
    info.motionVectors = Describe(motion_image, vk::Format::eR16G16Sfloat, size,
                                   Sampled | Storage, Color, read_state);
    info.output = Describe(result_image, vk::Format::eR16G16B16A16Sfloat, target,
                            Sampled | Storage, Color,
                            FFX_VK_PORTABLE_RESOURCE_STATE_UNORDERED_ACCESS);
    info.exposure.structSize = sizeof(info.exposure);
    info.reactiveMask.structSize = sizeof(info.reactiveMask);
    info.transparencyAndCompositionMask.structSize = sizeof(info.transparencyAndCompositionMask);
    // The game's viewport and motion pass use the Android Port's convention.
    info.jitterOffset = {-jitter[0], -jitter[1]};
    info.motionVectorScale = {1.0f, 1.0f};
    info.renderSize = {size.width, size.height};
    info.outputSize = {target.width, target.height};
    info.frameTimeMilliseconds = frame_time;
    info.preExposure = 1.0f;
    info.cameraNear = input.camera.near_plane;
    info.cameraFar = 1.0e6f;
    info.cameraVerticalFovRadians = input.camera.vertical_fov;
    info.viewSpaceToMeters = 1.0f;
    info.reset = reset ? VK_TRUE : VK_FALSE;
    info.frameId = frame_id++;
    const auto status = ffxVkPortableUpscaleContextRecordDispatch(context, &info);
    if (status != FFX_VK_PORTABLE_OK) {
        LOG_WARNING(Render_Vulkan, "DRIVECLUB FSR 3.1 dispatch unavailable, status={}", int(status));
        failed = true;
        return false;
    }
    reset = false;
    Barrier(cmd, result_image, General, Compute, Write, all, Read);
    if (!output) {
        return true;
    }

    runtime.Transit(output, General, Compute, Write);
    runtime.FlushBarriers();
    const vk::DescriptorImageInfo source{.imageView = *result_view, .imageLayout = General};
    const vk::DescriptorImageInfo destination{.imageView = BaseView(*output, true),
                                               .imageLayout = General};
    const std::array<vk::WriteDescriptorSet, 2> copy{{
        {.dstBinding = 0, .descriptorCount = 1, .descriptorType = Type::eStorageImage,
         .pImageInfo = &source},
        {.dstBinding = 1, .descriptorCount = 1, .descriptorType = Type::eStorageImage,
         .pImageInfo = &destination},
    }};
    const std::array extent{float(size.width), float(size.height)};
    cmd.bindPipeline(vk::PipelineBindPoint::eCompute, *copy_pipeline.handle);
    cmd.pushDescriptorSetKHR(vk::PipelineBindPoint::eCompute, *copy_pipeline.layout, 0, copy);
    cmd.pushConstants(*copy_pipeline.layout, vk::ShaderStageFlagBits::eCompute, 0,
                      sizeof(extent), extent.data());
    cmd.dispatch((size.width + 7) / 8, (size.height + 7) / 8, 1);
    return true;
}

} // namespace Vulkan
#endif
