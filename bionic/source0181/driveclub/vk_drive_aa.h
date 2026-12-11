// SPDX-License-Identifier: GPL-2.0-or-later
// DRIVECLUB Android Port FSR 3.1 integration, adapted to the shared FEX renderer.
#pragma once

#include <array>
#include <chrono>

#include "video_core/renderer_vulkan/vk_staging_buffer_pool.h"
#include "video_core/texture_cache/image.h"

struct FfxVkPortableUpscaleContext;

namespace VideoCore {
class TextureCache;
}

namespace Vulkan {
class Instance;
class Runtime;
class Scheduler;

class DriveAA {
public:
    struct CameraInputs {
        std::array<vk::DescriptorBufferInfo, 3> buffers{};
        std::shared_ptr<StagingBufferRef> constants;
        float near_plane{};
        float vertical_fov{};
    };

    struct Scene {
        VideoCore::ImageId depth{};
        u64 depth_uid{};
        VideoCore::ImageId gbuffer{};
        u64 gbuffer_uid{};
        CameraInputs camera{};
    };

    DriveAA(const Instance& instance, Scheduler& scheduler, Runtime& runtime,
            VideoCore::TextureCache& texture_cache);
    ~DriveAA();

    void SetDepth(VideoCore::ImageId id, const VideoCore::Image& image);
    void BeginDraw(bool display, vk::Extent2D output);
    void CompositeDrawComplete();
    bool HandleTemporal(VideoCore::Image& color, VideoCore::ImageId gbuffer,
                        VideoCore::Image& output, const CameraInputs& camera,
                        bool replace_dispatch);
    vk::ImageView Composite(VideoCore::Image& color, const vk::ComponentMapping& mapping);
    std::array<float, 2> Jitter(VideoCore::ImageId id, u64 uid) const;
    bool IsCapturingDepth() const { return !failed && !composite_draw; }
    bool CanReplaceTemporal() const { return !failed && bool(scene.depth); }
    bool IsCompositeDraw() const { return composite_draw; }

private:
    struct Pipeline {
        vk::UniqueDescriptorSetLayout descriptors;
        vk::UniquePipelineLayout layout;
        vk::UniquePipeline handle;
    };
    bool EnsureResources(vk::Extent2D render, vk::Extent2D output);
    bool Reconstruct(VideoCore::Image& color, const Scene& input,
                     VideoCore::Image* output, vk::Extent2D target);
    void CreatePipelines();
    void ReleaseResources();
    void AdvanceJitter();

    const Instance& instance;
    Scheduler& scheduler;
    Runtime& runtime;
    VideoCore::TextureCache& texture_cache;
    FfxVkPortableUpscaleContext* context{};
    VideoCore::UniqueImage motion_image;
    VideoCore::UniqueImage result_image;
    vk::UniqueImageView motion_view;
    vk::UniqueImageView result_view;
    std::array<std::pair<vk::ComponentMapping, vk::UniqueImageView>, 4> swizzled_views{};
    u32 next_swizzle{};
    Pipeline motion_pipeline;
    Pipeline copy_pipeline;
    Scene scene{};
    Scene pending{};
    vk::Extent2D render_size{};
    vk::Extent2D output_size{};
    vk::Extent2D display_size{};
    vk::Extent2D pending_size{};
    vk::Image composite_color{};
    std::array<float, 2> jitter{};
    std::chrono::steady_clock::time_point last_frame{};
    u32 frame_id{};
    u32 jitter_index{};
    bool composite_draw{};
    bool jitter_due{};
    bool reset{true};
    bool failed{};
};
} // namespace Vulkan
