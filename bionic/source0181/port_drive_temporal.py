"""Integrate the DRIVECLUB Port's temporal reconstruction within the FEX renderer."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    donor = Path(__file__).parent / "driveclub"
    renderer = root / "src/video_core/renderer_vulkan"
    shaders = root / "src/video_core/host_shaders"

    def edit(path, old, new, count=1):
        content = path.read_text()
        if content.count(old) != count:
            raise ValueError(f"DRIVECLUB temporal anchor changed in {path}: {old[:90]!r}")
        path.write_text(content.replace(old, new))

    for name in ("vk_drive_aa.h", "vk_drive_aa.cpp", "vk_drive_aa_bindings.inc", "ffx_android.cmake"):
        shutil.copyfile(donor / name, renderer / name)
    for name in ("dc_motion", "drive_aa_copy"):
        shutil.copyfile(donor / f"{name}.comp", shaders / f"{name}.comp")
        edit(shaders / "CMakeLists.txt", "add_host_shader(fs_tri.vert fs_tri_vert)",
             f"""if(ANDROID AND BACHATA_DRIVE_FSR_SOURCE)
    add_host_shader({name}.comp {name}_comp)
endif()
add_host_shader(fs_tri.vert fs_tri_vert)""")
    edit(root / "CMakeLists.txt", "add_dependencies(shadps4 host_shaders)",
         """add_dependencies(shadps4 host_shaders)
if(ANDROID AND BACHATA_DRIVE_FSR_SOURCE)
    include(src/video_core/renderer_vulkan/ffx_android.cmake)
endif()""")

    header = renderer / "vk_rasterizer.h"
    cpp = renderer / "vk_rasterizer.cpp"
    edit(header, "#pragma once", """#pragma once
#ifdef BACHATA_DRIVE_FSR31
#include "video_core/renderer_vulkan/vk_drive_aa.h"
#endif""")
    edit(header, "    void PrepareRenderState(", """#ifdef BACHATA_DRIVE_FSR31
    std::unique_ptr<DriveAA> drive_aa;
    std::array<float, 2> drive_geometry_jitter{};
    void BindDriveclubScene(const GraphicsPipeline* pipeline);
    u32 DriveclubTemporalOutput(const Shader::Info& stage);
    std::optional<DriveAA::CameraInputs> CaptureDriveclubCamera(const Shader::Info& cs);
    bool RecordDriveclubTemporal(u32 output, const DriveAA::CameraInputs& camera,
                                 bool replace_dispatch);
#endif
    void PrepareRenderState(""")
    edit(cpp, "namespace Vulkan {\nstatic bool UsesOrderIndirectProtocol()", """#ifdef BACHATA_DRIVE_FSR31
#include "common/singleton.h"
#include "core/file_format/psf.h"
#include "video_core/renderer_vulkan/vk_presenter.h"
extern std::unique_ptr<Vulkan::Presenter> presenter;
#endif
namespace Vulkan {
#ifdef BACHATA_DRIVE_FSR31
#include "video_core/renderer_vulkan/vk_drive_aa_bindings.inc"
#endif
static bool UsesOrderIndirectProtocol()""")
    edit(cpp, "    scheduler.SetDrawPipeDrain([this]{liverpool->DrainDrawQueue();});", """    scheduler.SetDrawPipeDrain([this]{liverpool->DrainDrawQueue();});
#ifdef BACHATA_DRIVE_FSR31
    if (BachataCompat::Driveclub() && EmulatorSettings.IsFsrEnabled() &&
        Common::Singleton<PSF>::Instance()->GetString("APP_VER") == "01.28") {
        drive_aa = std::make_unique<DriveAA>(instance, scheduler, runtime, texture_cache);
    }
#endif""")
    edit(cpp, "    PrepareRenderState(pipeline);", """    PrepareRenderState(pipeline);
#ifdef BACHATA_DRIVE_FSR31
    BindDriveclubScene(pipeline);
#endif""", 2)
    edit(cpp, "    ResetBindings(false);", """#ifdef BACHATA_DRIVE_FSR31
    if (drive_aa) {
        drive_aa->CompositeDrawComplete();
    }
#endif
    ResetBindings(false);""", 2)
    edit(cpp, """    scheduler.EndRendering(Vulkan::OrderPassEndReason::Dispatch);
    pipeline->BindResources(set_writes, push_data);

    const auto cmdbuf = scheduler.CommandBuffer();
    cmdbuf.bindPipeline(vk::PipelineBindPoint::eCompute, pipeline->Handle());
    cmdbuf.dispatch(cs_program.dim_x, cs_program.dim_y, cs_program.dim_z);""",
         """#ifdef BACHATA_DRIVE_FSR31
    const u32 temporal_output = DriveclubTemporalOutput(cs);
    const auto camera = temporal_output ? CaptureDriveclubCamera(cs) : std::nullopt;
    const bool safe_replace = camera && cs_program.dim_x && cs_program.dim_y &&
        cs_program.dim_z == 1 && !cs.uses_dma &&
        std::ranges::count_if(cs.images, [](const auto& image) { return image.is_written; }) == 1 &&
        std::ranges::none_of(cs.buffers, [](const auto& buffer) {
            return buffer.is_written || buffer.buffer_type == Shader::BufferType::GdsBuffer;
        });
    if (safe_replace && RecordDriveclubTemporal(temporal_output, *camera, true)) {
        ResetBindings(true);
        return;
    }
#endif
    scheduler.EndRendering(Vulkan::OrderPassEndReason::Dispatch);
    pipeline->BindResources(set_writes, push_data);

    const auto cmdbuf = scheduler.CommandBuffer();
    cmdbuf.bindPipeline(vk::PipelineBindPoint::eCompute, pipeline->Handle());
    cmdbuf.dispatch(cs_program.dim_x, cs_program.dim_y, cs_program.dim_z);""")
    edit(cpp, """    DebugState.IncDispatch();

    ResetBindings(true);
    if (BachataCompat::Order1886()""", """    DebugState.IncDispatch();
#ifdef BACHATA_DRIVE_FSR31
    if (camera) {
        RecordDriveclubTemporal(temporal_output, *camera, false);
    }
#endif

    ResetBindings(true);
    if (BachataCompat::Order1886()""")
    edit(cpp, """            const auto binding = image.binding;
            if (is_storage && stage.sw_stage""", """            const auto binding = image.binding;
#ifdef BACHATA_DRIVE_FSR31
            if (drive_aa && drive_aa->IsCompositeDraw() &&
                stage.sw_stage == Shader::SwStage::Fragment && !is_storage &&
                !binding.force_general && !binding.is_target && IsDriveTemporalBase(desc)) {
                if (const auto redirected = drive_aa->Composite(image, image_view.info.mapping)) {
                    image.usage.texture = 1u;
                    image_infos.emplace_back(VK_NULL_HANDLE, redirected, vk::ImageLayout::eGeneral);
                    continue;
                }
            }
#endif
            if (is_storage && stage.sw_stage""")
    edit(cpp, "            viewport.y = yoffset - yscale;", """            viewport.y = yoffset - yscale;
#ifdef BACHATA_DRIVE_FSR31
            if (drive_aa) {
                viewport.x += drive_geometry_jitter[0];
                viewport.y += drive_geometry_jitter[1];
            }
#endif""")

    cache = root / "src/video_core/texture_cache/texture_cache.h"
    edit(cache, "    /// Retrieves the image view with the specified id.", """    /// Validates a previously captured image even when its slot has been reused.
    [[nodiscard]] Image* FindLiveImage(ImageId id, u64 uid) {
        return IsLiveImage(id, uid) ? &GetImage(id) : nullptr;
    }

    /// Retrieves the image view with the specified id.""")
    instance = renderer / "vk_instance.h"
    edit(instance, "    /// Returns true if 64-bit floats", """#ifdef BACHATA_DRIVE_FSR31
    bool IsSubgroupSizeControlEnabled() const { return vk13_features.subgroupSizeControl; }
    bool IsStorageImageWriteWithoutFormatSupported() const {
        return features.shaderStorageImageWriteWithoutFormat;
    }
#endif

    /// Returns true if 64-bit floats""")
    edit(renderer / "vk_instance.cpp", '#include "video_core/renderer_vulkan/vk_instance.h"',
         '#include "video_core/renderer_vulkan/vk_instance.h"\n#include "common/bachata_compat_profile.h"')
    edit(renderer / "vk_instance.cpp",
         "                .shaderStorageImageMultisample = features.shaderStorageImageMultisample,",
         """                .shaderStorageImageMultisample = features.shaderStorageImageMultisample,
#ifdef BACHATA_DRIVE_FSR31
                .shaderStorageImageWriteWithoutFormat =
                    BachataCompat::Driveclub() && features.shaderStorageImageWriteWithoutFormat,
#endif""")
    presenter = renderer / "vk_presenter.h"
    edit(presenter, "        vo_buffers_addr.emplace_back(cpu_address);", """        {
            std::scoped_lock lock{vo_buffers_mutex};
            vo_buffers_addr.emplace_back(cpu_address);
        }""")
    edit(presenter, "    std::vector<VAddr> vo_buffers_addr;",
         "    mutable std::mutex vo_buffers_mutex;\n    std::vector<VAddr> vo_buffers_addr;")
    edit(renderer / "vk_presenter.cpp",
         "bool Presenter::IsVideoOutSurface(const AmdGpu::ColorBuffer& color_buffer) const {",
         """bool Presenter::IsVideoOutSurface(const AmdGpu::ColorBuffer& color_buffer) const {
    std::scoped_lock lock{vo_buffers_mutex};""")
