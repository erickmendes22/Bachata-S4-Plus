"""Use the Android Port's complete descriptor packing and binding path in the shared recorder."""
from pathlib import Path
import shutil


def apply(root: Path) -> None:
    renderer = root / "src/video_core/renderer_vulkan"
    donor = Path(__file__).with_name("retail_renderer")
    shutil.copyfile(donor / "vk_descriptor_recording.h", renderer / "vk_descriptor_recording.h")

    def edit(name: str, anchor: str, replacement: str) -> None:
        path = renderer / name
        text = path.read_text()
        if text.count(anchor) != 1:
            raise ValueError(f"Port descriptor binding anchor changed in {name}: {anchor[:100]!r}")
        path.write_text(text.replace(anchor, replacement))

    edit("vk_scheduler.h", "namespace Vulkan {", "namespace Shader { struct PushData; }\n\nnamespace Vulkan {")
    edit("vk_scheduler.h", "    bool HasRecordThread() const", """    bool RecordPortPushDescriptors(vk::PipelineLayout layout, vk::PipelineBindPoint point,
        vk::ShaderStageFlags stages, const Shader::PushData& push,
        std::span<const vk::WriteDescriptorSet> writes, vk::DescriptorUpdateTemplate update,
        std::span<const vk::DescriptorType> types);
    bool HasRecordThread() const""")
    edit("vk_scheduler.cpp", '#include "video_core/renderer_vulkan/vk_recorder.h"',
         '#include "video_core/renderer_vulkan/vk_recorder.h"\n'
         '#include "video_core/renderer_vulkan/vk_descriptor_recording.h"\n'
         '#include "shader_recompiler/resource.h"')
    edit("vk_scheduler.cpp", "void Scheduler::BeginRecorded(", (donor / "record_descriptors.inc").read_text() +
         "\nvoid Scheduler::BeginRecorded(")

    edit("vk_pipeline_common.h", "    [[nodiscard]] std::string GetDebugString() const;", """    [[nodiscard]] std::string GetDebugString() const;
    void CreatePortPushTemplate(std::span<const vk::DescriptorSetLayoutBinding> bindings);""")
    edit("vk_pipeline_common.h", "    vk::UniqueDescriptorSetLayout desc_layout;", """    vk::UniqueDescriptorSetLayout desc_layout;
    vk::UniqueDescriptorUpdateTemplate port_push_template;
    std::vector<vk::DescriptorType> port_push_template_types;""")
    edit("vk_pipeline_common.h", "    bool is_compute;", "    bool is_compute;\n    const bool port_descriptors;")
    edit("vk_pipeline_common.cpp", '#include "video_core/renderer_vulkan/vk_scheduler.h"',
         '#include "video_core/renderer_vulkan/vk_scheduler.h"\n'
         '#include "video_core/renderer_vulkan/vk_descriptor_recording.h"\n'
         '#include "common/bachata_compat_profile.h"')
    edit("vk_pipeline_common.cpp", "void Pipeline::BindResources(", (donor / "pipeline_descriptors.inc").read_text() +
         "\nvoid Pipeline::BindResources(")
    edit("vk_pipeline_common.cpp", "      is_compute{is_compute_} {}",
         """      is_compute{is_compute_}, port_descriptors{scheduler.HasRecordThread() &&
          (BachataCompat::SpiderMan() || BachataCompat::EldenRing())} {}""")
    edit("vk_pipeline_common.cpp", "    const auto cmdbuf = scheduler.CommandBuffer();\n", "")
    edit("vk_pipeline_common.cpp", """    cmdbuf.pushConstants(*pipeline_layout, stage_flags, 0u, sizeof(push_data), &push_data);""",
         """    if (uses_push_descriptors && port_descriptors &&
        scheduler.RecordPortPushDescriptors(*pipeline_layout, bind_point, stage_flags, push_data,
            set_writes, port_push_template ? *port_push_template : vk::DescriptorUpdateTemplate{},
            port_push_template_types)) return;

    const auto cmdbuf = scheduler.CommandBuffer();
    cmdbuf.pushConstants(*pipeline_layout, stage_flags, 0u, sizeof(push_data), &push_data);""")

    edit("vk_graphics_pipeline.h", "#include <boost/container/static_vector.hpp>",
         "#include <boost/container/small_vector.hpp>\n#include <boost/container/static_vector.hpp>")
    edit("vk_graphics_pipeline.h", "    void BuildDescSetLayout(bool preloading);",
         "    boost::container::small_vector<vk::DescriptorSetLayoutBinding, 32> BuildDescSetLayout(bool preloading);")
    edit("vk_graphics_pipeline.cpp", "    BuildDescSetLayout(preloading);",
         "    const auto bindings = BuildDescSetLayout(preloading);")
    edit("vk_graphics_pipeline.cpp", "    pipeline_layout = std::move(layout);",
         "    pipeline_layout = std::move(layout);\n    CreatePortPushTemplate(bindings);")
    edit("vk_graphics_pipeline.cpp", """void GraphicsPipeline::BuildDescSetLayout(bool /*preloading*/) {
    boost::container::small_vector<vk::DescriptorSetLayoutBinding, 32> bindings;""",
         """boost::container::small_vector<vk::DescriptorSetLayoutBinding, 32>
GraphicsPipeline::BuildDescSetLayout(bool /*preloading*/) {
    boost::container::small_vector<vk::DescriptorSetLayoutBinding, 32> bindings;""")
    edit("vk_graphics_pipeline.cpp", "    desc_layout = std::move(layout);\n}",
         "    desc_layout = std::move(layout);\n    return bindings;\n}")
