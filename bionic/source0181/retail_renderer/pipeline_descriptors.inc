// SPDX-License-Identifier: GPL-2.0-or-later
// Graphics push-template construction follows the Elden Ring and Spider-Man Android renderers.
void Pipeline::CreatePortPushTemplate(std::span<const vk::DescriptorSetLayoutBinding> bindings) {
    if ((!BachataCompat::SpiderMan() && !BachataCompat::EldenRing()) ||
        !scheduler.HasRecordThread() || !uses_push_descriptors || bindings.empty() ||
        !VULKAN_HPP_DEFAULT_DISPATCHER.vkCreateDescriptorUpdateTemplate ||
        !VULKAN_HPP_DEFAULT_DISPATCHER.vkDestroyDescriptorUpdateTemplate ||
        !VULKAN_HPP_DEFAULT_DISPATCHER.vkCmdPushDescriptorSetWithTemplateKHR) return;

    std::vector<vk::DescriptorUpdateTemplateEntry> entries;
    entries.reserve(bindings.size());
    for (const auto& binding : bindings) {
        const auto type = binding.descriptorType;
        if (binding.binding != entries.size() || binding.descriptorCount != 1 ||
            binding.pImmutableSamplers ||
            (type != vk::DescriptorType::eStorageBuffer && type != vk::DescriptorType::eSampledImage &&
             type != vk::DescriptorType::eStorageImage && type != vk::DescriptorType::eSampler)) return;
        entries.push_back({
            .dstBinding = binding.binding,
            .descriptorCount = 1,
            .descriptorType = type,
            .offset = entries.size() * DescriptorRecording::TemplateStride,
            .stride = DescriptorRecording::TemplateStride,
        });
    }
    const vk::DescriptorUpdateTemplateCreateInfo info{
        .descriptorUpdateEntryCount = static_cast<u32>(entries.size()),
        .pDescriptorUpdateEntries = entries.data(),
        .templateType = vk::DescriptorUpdateTemplateType::ePushDescriptorsKHR,
        .pipelineBindPoint = vk::PipelineBindPoint::eGraphics,
        .pipelineLayout = *pipeline_layout,
    };
    auto [result, update] = instance.GetDevice().createDescriptorUpdateTemplateUnique(info);
    if (result != vk::Result::eSuccess) return;
    port_push_template = std::move(update);
    port_push_template_types.reserve(entries.size());
    std::ranges::transform(entries, std::back_inserter(port_push_template_types),
                           &vk::DescriptorUpdateTemplateEntry::descriptorType);
}
