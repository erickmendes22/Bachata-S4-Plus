// SPDX-License-Identifier: GPL-2.0-or-later
namespace {

// The Port's descriptor data and the command consuming it live in one recorder
// block. They cannot land in different chunks across a producer rollover.
struct alignas(DescriptorRecording::Alignment) PortDescriptorCommand {
    CommandRecorder* recorder;
    vk::CommandBuffer fake;
    vk::PipelineLayout layout;
    vk::PipelineBindPoint bind_point;
    vk::ShaderStageFlags stages;
    Shader::PushData push;
    vk::DescriptorUpdateTemplate update{};
    const void* template_data{};
    std::span<const vk::WriteDescriptorSet> writes{};
};

void ReplayPortDescriptors(void* storage) {
    const auto& command = *static_cast<const PortDescriptorCommand*>(storage);
    const vk::CommandBuffer real{command.recorder->Real(command.fake)};
    real.pushConstants(command.layout, command.stages, 0u, sizeof(command.push), &command.push);
    if (command.template_data) {
        real.pushDescriptorSetWithTemplateKHR(command.update, command.layout, 0, command.template_data);
    } else {
        real.pushDescriptorSetKHR(command.bind_point, command.layout, 0, command.writes);
    }
}

} // namespace

bool Scheduler::RecordPortPushDescriptors(vk::PipelineLayout layout, vk::PipelineBindPoint point,
    vk::ShaderStageFlags stages, const Shader::PushData& push,
    std::span<const vk::WriteDescriptorSet> writes, vk::DescriptorUpdateTemplate update,
    std::span<const vk::DescriptorType> types) {
    if (!recorder || writes.empty()) return false;
    static_assert(alignof(PortDescriptorCommand) <= CommandRecorder::BlockAlign);
    static_assert(std::is_trivially_destructible_v<PortDescriptorCommand>);
    const auto cmdbuf = CommandBuffer();
    if (!CommandRecorder::IsFake(cmdbuf)) return false;
    PortDescriptorCommand* command{};
    const auto allocate = [&](size_t bytes, size_t alignment) -> void* {
        ASSERT(alignment <= alignof(PortDescriptorCommand));
        auto* storage = recorder->AllocateCommand(sizeof(PortDescriptorCommand) + bytes,
                                                   &ReplayPortDescriptors);
        command = new (storage) PortDescriptorCommand{recorder.get(), cmdbuf, layout, point, stages, push};
        return command + 1;
    };
    if (update) {
        if (const auto* data = DescriptorRecording::PackTemplate(writes, types, allocate)) {
            command->update = update;
            command->template_data = data;
        }
    }
    if (!command) {
        // The ordinary Port packet handles arrays and texel buffers as well.
        const auto packed = DescriptorRecording::Pack(writes, allocate);
        if (packed.layout.error != DescriptorRecording::Error::None) return false;
        command->writes = packed.writes;
    }
    recorder->CountCommand();
    recorder->Commit();
    return true;
}
