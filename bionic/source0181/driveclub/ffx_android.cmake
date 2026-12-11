# Use the DRIVECLUB Port's pinned source FSR 3.1 backend in the single core.
add_library(bachata_drive_vulkan_dispatch STATIC "${BACHATA_DRIVE_FSR_DISPATCH}")
target_include_directories(bachata_drive_vulkan_dispatch PRIVATE "${PROJECT_SOURCE_DIR}/src")
target_link_libraries(bachata_drive_vulkan_dispatch PUBLIC Vulkan::Headers)
target_compile_options(bachata_drive_vulkan_dispatch PRIVATE -fvisibility=hidden)

# The embedded SDK uses the same headers and the renderer's initialized
# dispatch. Its C entry points never resolve against a second Vulkan loader.
set(FFX_VK_PORTABLE_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(FFX_VK_PORTABLE_BUILD_PROBE OFF CACHE BOOL "" FORCE)
set(FFX_VK_PORTABLE_BUILD_FSR3_3_1_5_SCAFFOLD OFF CACHE BOOL "" FORCE)
set(FFX_VK_PORTABLE_BUILD_FSR4_V07_VULKAN OFF CACHE BOOL "" FORCE)
set(FFX_VK_PORTABLE_INSTALL OFF CACHE BOOL "" FORCE)
add_subdirectory("${BACHATA_DRIVE_FSR_SOURCE}" driveclub-ffx EXCLUDE_FROM_ALL)
include("${BACHATA_DRIVE_FSR_SOURCE}/bachata_dispatch.cmake")
# The rasterizer calls DriveAA directly. Its implementation belongs to the
# same core target, not the external FFX SDK or the Vulkan dispatch library.
target_sources(shadps4 PRIVATE "${CMAKE_CURRENT_LIST_DIR}/vk_drive_aa.cpp")
target_link_libraries(shadps4 PRIVATE ffx-vulkan::portable)
target_compile_definitions(shadps4 PRIVATE BACHATA_DRIVE_FSR31=1)
