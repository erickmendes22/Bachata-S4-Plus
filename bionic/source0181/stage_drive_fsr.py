"""Stage DRIVECLUB's pinned FSR 3.1 source and route its Vulkan C ABI to shadPS4."""
from argparse import ArgumentParser
from pathlib import Path
import re


VULKAN_ENTRY_POINTS = (
    "vkAllocateDescriptorSets", "vkAllocateMemory", "vkBindImageMemory",
    "vkCreateBuffer", "vkCreateComputePipelines", "vkCreateDescriptorPool",
    "vkCreateDescriptorSetLayout", "vkCreateImage", "vkCreatePipelineLayout",
    "vkCreateSampler", "vkCreateShaderModule", "vkDestroyDescriptorPool",
    "vkDestroyDescriptorSetLayout", "vkDestroyImage", "vkDestroyPipeline",
    "vkDestroyPipelineLayout", "vkDestroySampler", "vkDestroyShaderModule",
    "vkEnumerateDeviceExtensionProperties", "vkFreeMemory", "vkGetDeviceProcAddr",
    "vkGetImageMemoryRequirements", "vkGetPhysicalDeviceFeatures",
    "vkGetPhysicalDeviceFeatures2", "vkGetPhysicalDeviceFormatProperties",
    "vkGetPhysicalDeviceMemoryProperties", "vkGetPhysicalDeviceProperties",
    "vkGetPhysicalDeviceProperties2", "vkGetPhysicalDeviceQueueFamilyProperties",
    "vkUpdateDescriptorSets",
)


def prepare(sdk: Path, vulkan_header: Path, bridge: Path) -> None:
    vulkan = vulkan_header.read_text()
    forwarding = ['#include "video_core/renderer_vulkan/vk_common.h"', 'extern "C" {']
    for entry in VULKAN_ENTRY_POINTS:
        call = re.search(rf"VKAPI_ATTR (\w+) VKAPI_CALL {entry}\(([^;]+)\);", vulkan)
        if not call:
            raise ValueError(f"Missing header prototype for {entry}")
        result, params = call.groups()
        names = (re.search(r"\w+$", param.strip()).group() for param in params.split(","))
        invocation = f"VULKAN_HPP_DEFAULT_DISPATCHER.{entry}({', '.join(names)})"
        forwarding.append(f"VKAPI_ATTR {result} VKAPI_CALL BachataFfx_{entry}({params}) {{")
        forwarding.append(f"    {'return ' if result != 'void' else ''}{invocation};")
        forwarding.append("}")
    generated = "\n".join([*forwarding, "}", ""])
    if not bridge.exists() or bridge.read_text() != generated:
        bridge.write_text(generated)

    cmake = sdk / "CMakeLists.txt"
    code = cmake.read_text()
    anchor = "find_package(Vulkan REQUIRED)"
    replacement = "# The embedding renderer supplies the private Vulkan dispatch."
    if replacement not in code:
        if code.count(anchor) != 1:
            raise ValueError("Pinned DRIVECLUB FFX CMake loader declaration changed")
        code = code.replace(anchor, replacement)
        code = code.replace("Vulkan::Vulkan", "bachata_drive_vulkan_dispatch")
        cmake.write_text(code)

    definitions = sdk / "bachata_dispatch.cmake"
    aliases = "\n".join(f"    {entry}=BachataFfx_{entry}" for entry in VULKAN_ENTRY_POINTS)
    definitions_code = ("foreach(component ffx_vulkan_portable ffx_vulkan_fsr3_vk_backend_1_1_4)\n"
                        "  target_compile_definitions(${component} PRIVATE\n"
                        f"{aliases})\nendforeach()\n")
    if not definitions.exists() or definitions.read_text() != definitions_code:
        definitions.write_text(definitions_code)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--sdk", required=True, type=Path)
    parser.add_argument("--vulkan-header", required=True, type=Path)
    parser.add_argument("--bridge", required=True, type=Path)
    args = parser.parse_args()
    prepare(args.sdk, args.vulkan_header, args.bridge)
